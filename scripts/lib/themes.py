"""Validator and static registry/bundle builder for Boxxy Store Themes (v2)."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import re
import subprocess
import tarfile
import tomllib
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)
HEX_6_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
TAG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

RESERVED_THEME_SLUGS = frozenset({"boxxy-dark", "boxxy-light"})
RESERVED_THEME_IDS = frozenset(
    {
        "00000002-0000-4000-8000-000000000001",  # cotton-candy (seeded)
        "00000002-0000-4000-8000-000000000002",  # bauhaus (seeded)
    }
)

REQUIRED_COLOR_KEYS = (
    "window_bg",
    "window_fg",
    "accent",
    "secondary",
    "highlight",
)

OPTIONAL_COLOR_KEYS = (
    "sidebar_bg",
    "sidebar_fg",
    "card_bg",
    "card_fg",
    "headerbar_bg",
    "headerbar_fg",
    "popover_bg",
    "popover_fg",
    "accent_fg",
    "secondary_fg",
    "highlight_fg",
    "ink_border",
    "shadow",
)

ALL_COLOR_KEYS = frozenset(REQUIRED_COLOR_KEYS + OPTIONAL_COLOR_KEYS)

MAX_DESCRIPTION_LEN = 160
MAX_SLUG_LEN = 48
MAX_TAGS = 6


def _relative_luminance_hex(hex_color: str) -> float:
    """Compute WCAG 2.1 linearized relative luminance for #rrggbb."""
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4))

    def _lin(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def _contrast_fg_for_hex(hex_color: str) -> str:
    """Match boxxy_themes::app_theme::oklch::contrast_fg_for_hex."""
    return "#ffffff" if _relative_luminance_hex(hex_color) < 0.22 else "#111418"


def _resolve_colors(raw_colors: dict[str, str], is_dark: bool) -> dict[str, str]:
    """Derive all 18 resolved #rrggbb color tokens using Boxxy's fallback chain."""
    window_bg = raw_colors["window_bg"]
    window_fg = raw_colors["window_fg"]
    accent = raw_colors["accent"]
    secondary = raw_colors["secondary"]
    highlight = raw_colors["highlight"]

    sidebar_bg = raw_colors.get("sidebar_bg", window_bg)
    sidebar_fg = raw_colors.get("sidebar_fg", window_fg)
    card_bg = raw_colors.get("card_bg", window_bg)
    card_fg = raw_colors.get("card_fg", window_fg)
    headerbar_bg = raw_colors.get("headerbar_bg", sidebar_bg)
    headerbar_fg = raw_colors.get("headerbar_fg", sidebar_fg)
    popover_bg = raw_colors.get("popover_bg", sidebar_bg)
    popover_fg = raw_colors.get("popover_fg", sidebar_fg)

    accent_fg = raw_colors.get("accent_fg", _contrast_fg_for_hex(accent))
    secondary_fg = raw_colors.get("secondary_fg", _contrast_fg_for_hex(secondary))
    highlight_fg = raw_colors.get("highlight_fg", _contrast_fg_for_hex(highlight))

    default_ink = "#07080c" if is_dark else "#111418"
    ink_border = raw_colors.get("ink_border", default_ink)
    shadow = raw_colors.get("shadow", ink_border)

    return {
        "window_bg": window_bg,
        "window_fg": window_fg,
        "sidebar_bg": sidebar_bg,
        "sidebar_fg": sidebar_fg,
        "card_bg": card_bg,
        "card_fg": card_fg,
        "headerbar_bg": headerbar_bg,
        "headerbar_fg": headerbar_fg,
        "popover_bg": popover_bg,
        "popover_fg": popover_fg,
        "accent": accent,
        "accent_fg": accent_fg,
        "secondary": secondary,
        "secondary_fg": secondary_fg,
        "highlight": highlight,
        "highlight_fg": highlight_fg,
        "ink_border": ink_border,
        "shadow": shadow,
    }


@dataclass
class ValidatedTheme:
    slug: str
    dir_path: Path
    theme_id: str
    name: str
    mode: str
    version: str
    authors: list[str]
    description: str
    license: str
    tags: list[str]
    colors: dict[str, str]
    homepage: str | None = None
    min_boxxy_version: str | None = None
    recommended_palette: str | None = None


@dataclass
class ThemeValidationReport:
    themes: list[ValidatedTheme] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def validate_themes(repo_root: Path) -> ThemeValidationReport:
    """Validate all Themes v2 packages under themes/<slug>/."""
    report = ThemeValidationReport()
    themes_root = repo_root / "themes"
    if not themes_root.exists():
        return report

    seen_ids: dict[str, str] = {}

    for child in sorted(themes_root.iterdir()):
        if child.is_file() and child.name == "README.md":
            continue
        if child.is_symlink():
            report.errors.append(f"themes/{child.name}: symlinks are not allowed")
            continue
        if not child.is_dir():
            report.errors.append(f"themes/{child.name}: unexpected top-level file in themes/")
            continue

        slug = child.name
        ctx = f"themes/{slug}"

        if not SLUG_RE.match(slug) or len(slug) > MAX_SLUG_LEN:
            report.errors.append(
                f"{ctx}: invalid slug '{slug}' (lowercase kebab-case, max {MAX_SLUG_LEN} chars)"
            )
            continue
        if slug in RESERVED_THEME_SLUGS:
            report.errors.append(f"{ctx}: slug '{slug}' is reserved by Boxxy Terminal")
            continue

        theme_errors: list[str] = []

        manifest_path = child / "manifest.toml"
        theme_path = child / "THEME.toml"
        if not manifest_path.is_file():
            theme_errors.append(f"{ctx}: missing required manifest.toml")
        if not theme_path.is_file():
            theme_errors.append(f"{ctx}: missing required THEME.toml")
        if theme_errors:
            report.errors.extend(theme_errors)
            continue

        try:
            manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception as exc:
            report.errors.append(f"{ctx}/manifest.toml: invalid TOML: {exc}")
            continue

        try:
            theme_doc = tomllib.loads(theme_path.read_text(encoding="utf-8"))
        except Exception as exc:
            report.errors.append(f"{ctx}/THEME.toml: invalid TOML: {exc}")
            continue

        # --- Validate manifest.toml ---
        schema_version = manifest.get("schema_version")
        if schema_version != 2:
            theme_errors.append(
                f"{ctx}/manifest.toml: schema_version must be 2 (got {schema_version!r})"
            )

        pkg = manifest.get("package")
        if not isinstance(pkg, dict):
            theme_errors.append(f"{ctx}/manifest.toml: missing [package] table")
            pkg = {}

        version = pkg.get("version")
        if not isinstance(version, str) or not SEMVER_RE.match(version):
            theme_errors.append(f"{ctx}/manifest.toml: [package].version must be valid SemVer")
            version = ""

        authors = pkg.get("authors")
        if (
            not isinstance(authors, list)
            or not authors
            or not all(isinstance(a, str) and a.strip() for a in authors)
        ):
            theme_errors.append(
                f"{ctx}/manifest.toml: [package].authors must be a non-empty list of strings"
            )
            authors = []
        else:
            authors = [a.strip() for a in authors]

        description = pkg.get("description")
        if not isinstance(description, str) or not description.strip():
            theme_errors.append(
                f"{ctx}/manifest.toml: [package].description must be a non-empty string"
            )
            description = ""
        else:
            description = description.strip()
            if len(description) > MAX_DESCRIPTION_LEN:
                theme_errors.append(
                    f"{ctx}/manifest.toml: [package].description exceeds {MAX_DESCRIPTION_LEN} chars ({len(description)})"
                )

        license_str = pkg.get("license")
        if not isinstance(license_str, str) or not license_str.strip():
            theme_errors.append(f"{ctx}/manifest.toml: [package].license is required")
            license_str = ""
        else:
            license_str = license_str.strip()

        tags = pkg.get("tags")
        if (
            not isinstance(tags, list)
            or not (1 <= len(tags) <= MAX_TAGS)
            or not all(isinstance(t, str) and TAG_RE.match(t) for t in tags)
        ):
            theme_errors.append(
                f"{ctx}/manifest.toml: [package].tags must contain 1..={MAX_TAGS} lowercase kebab-case strings"
            )
            tags = []

        homepage = pkg.get("homepage")
        if homepage is not None:
            if not isinstance(homepage, str) or not homepage.startswith("https://"):
                theme_errors.append(
                    f"{ctx}/manifest.toml: [package].homepage must start with 'https://'"
                )
                homepage = None

        min_boxxy_version = pkg.get("min_boxxy_version")
        if min_boxxy_version is not None:
            if not isinstance(min_boxxy_version, str) or not SEMVER_RE.match(min_boxxy_version):
                theme_errors.append(
                    f"{ctx}/manifest.toml: [package].min_boxxy_version must be valid SemVer"
                )
                min_boxxy_version = None

        recommended_palette: str | None = None
        pairing = manifest.get("pairing")
        if pairing is not None:
            if not isinstance(pairing, dict):
                theme_errors.append(f"{ctx}/manifest.toml: [pairing] must be a table")
            else:
                rec = pairing.get("recommended_palette")
                if rec is not None:
                    if not isinstance(rec, str) or not rec.strip():
                        theme_errors.append(
                            f"{ctx}/manifest.toml: [pairing].recommended_palette must be a non-empty string"
                        )
                    else:
                        recommended_palette = rec.strip()

        # --- Validate THEME.toml ---
        raw_id = theme_doc.get("id")
        theme_id = ""
        if not isinstance(raw_id, str):
            theme_errors.append(f"{ctx}/THEME.toml: id (UUIDv4) is required")
        else:
            try:
                parsed_uuid = uuid.UUID(raw_id.strip())
                if parsed_uuid.version != 4:
                    theme_errors.append(f"{ctx}/THEME.toml: id '{raw_id}' must be a UUIDv4")
                else:
                    theme_id = str(parsed_uuid)
                    if theme_id in RESERVED_THEME_IDS:
                        theme_errors.append(
                            f"{ctx}/THEME.toml: id '{theme_id}' is reserved by a built-in Boxxy Terminal theme"
                        )
                    elif theme_id in seen_ids:
                        theme_errors.append(
                            f"{ctx}/THEME.toml: duplicate id '{theme_id}' (already used by themes/{seen_ids[theme_id]})"
                        )
                    else:
                        seen_ids[theme_id] = slug
            except ValueError:
                theme_errors.append(f"{ctx}/THEME.toml: id '{raw_id}' is not a valid UUID")

        name = theme_doc.get("name")
        if not isinstance(name, str) or not name.strip():
            theme_errors.append(f"{ctx}/THEME.toml: name must be a non-empty string")
            name = ""
        else:
            name = name.strip()

        mode = theme_doc.get("mode")
        if mode not in ("light", "dark"):
            theme_errors.append(f"{ctx}/THEME.toml: mode must be 'light' or 'dark' (got {mode!r})")
            mode = "dark"

        raw_colors_table = theme_doc.get("colors")
        parsed_colors: dict[str, str] = {}
        if not isinstance(raw_colors_table, dict):
            theme_errors.append(f"{ctx}/THEME.toml: missing [colors] table")
        else:
            for key, val in raw_colors_table.items():
                if key not in ALL_COLOR_KEYS:
                    theme_errors.append(f"{ctx}/THEME.toml: unknown [colors] key '{key}'")
                    continue
                if not isinstance(val, str) or not HEX_6_RE.match(val.strip()):
                    theme_errors.append(
                        f"{ctx}/THEME.toml: [colors].{key} must be a strict #RRGGBB hex color (got {val!r})"
                    )
                else:
                    parsed_colors[key] = val.strip().lower()

            for req_key in REQUIRED_COLOR_KEYS:
                if req_key not in parsed_colors:
                    theme_errors.append(
                        f"{ctx}/THEME.toml: missing required [colors].{req_key}"
                    )

        # --- Strict file allowlist & symlink guard ---
        allowed_files = {"manifest.toml", "THEME.toml", "LICENSE"}
        for entry in sorted(child.iterdir()):
            if entry.is_symlink():
                theme_errors.append(f"{ctx}/{entry.name}: symlinks are not allowed")
            elif entry.is_dir():
                theme_errors.append(f"{ctx}/{entry.name}/: unexpected subdirectory in theme package")
            elif entry.name not in allowed_files:
                theme_errors.append(
                    f"{ctx}/{entry.name}: unexpected file (only manifest.toml, THEME.toml, and optional LICENSE are allowed)"
                )

        if theme_errors:
            report.errors.extend(theme_errors)
            continue

        resolved = _resolve_colors(parsed_colors, is_dark=(mode == "dark"))

        # Warn if declared mode contradicts window_bg luminance
        detected_dark = _relative_luminance_hex(resolved["window_bg"]) < 0.22
        if detected_dark != (mode == "dark"):
            report.warnings.append(
                f"{ctx}/THEME.toml: mode is '{mode}' but window_bg ({resolved['window_bg']}) luminance suggests '{'dark' if detected_dark else 'light'}'"
            )

        report.themes.append(
            ValidatedTheme(
                slug=slug,
                dir_path=child,
                theme_id=theme_id,
                name=name,
                mode=mode,
                version=version,
                authors=authors,
                description=description,
                license=license_str,
                tags=tags,
                colors=resolved,
                homepage=homepage,
                min_boxxy_version=min_boxxy_version,
                recommended_palette=recommended_palette,
            )
        )

    return report


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _package_inventory(theme_dir: Path) -> tuple[list[str], dict[str, str], str, int]:
    """Return (files, file_sha256, package_sha256, uncompressed_size) for a theme folder."""
    files: list[str] = []
    file_sha256: dict[str, str] = {}
    uncompressed_size = 0
    pkg_hash = hashlib.sha256()

    for entry in sorted(theme_dir.iterdir()):
        if not entry.is_file():
            continue
        digest = _sha256_file(entry)
        files.append(entry.name)
        file_sha256[entry.name] = digest
        uncompressed_size += entry.stat().st_size
        pkg_hash.update(f"{entry.name}\0{digest}\n".encode("utf-8"))

    return files, file_sha256, pkg_hash.hexdigest(), uncompressed_size


def _git_last_updated_iso(target_dir: Path, repo_root: Path, fallback: str) -> str:
    try:
        rel = target_dir.resolve().relative_to(repo_root.resolve())
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "log", "-1", "--format=%cI", "--", str(rel)],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        raw = proc.stdout.strip()
        if proc.returncode == 0 and raw:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        pass
    return fallback


def _git_last_commit_subject(target_dir: Path, repo_root: Path) -> str | None:
    try:
        rel = target_dir.resolve().relative_to(repo_root.resolve())
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "log", "-1", "--pretty=%s", "--", str(rel)],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        raw = proc.stdout.strip()
        if proc.returncode == 0 and raw:
            return raw
    except Exception:
        pass
    return None


def _create_deterministic_tar_gz(theme_dir: Path, slug: str, out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("wb") as raw_f:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw_f, mtime=0) as gz_f:
            with tarfile.open(fileobj=gz_f, mode="w", format=tarfile.PAX_FORMAT) as tar:
                for entry in sorted(theme_dir.iterdir()):
                    if not entry.is_file():
                        continue
                    data = entry.read_bytes()
                    info = tarfile.TarInfo(name=f"{slug}/{entry.name}")
                    info.size = len(data)
                    info.mtime = 0
                    info.mode = 0o644
                    info.uid = 0
                    info.gid = 0
                    info.uname = ""
                    info.gname = ""
                    tar.addfile(info, io.BytesIO(data))


def _create_deterministic_zip(theme_dir: Path, slug: str, out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for entry in sorted(theme_dir.iterdir()):
            if not entry.is_file():
                continue
            zinfo = zipfile.ZipInfo(filename=f"{slug}/{entry.name}", date_time=(2026, 1, 1, 0, 0, 0))
            zinfo.compress_type = zipfile.ZIP_DEFLATED
            zinfo.external_attr = 0o644 << 16
            zf.writestr(zinfo, entry.read_bytes())


def build_themes_dist(
    *,
    report: ThemeValidationReport,
    dist_dir: Path,
    base_url: str,
    repo_url: str,
    repo_root: Path | None = None,
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Create deterministic theme bundles and write dist/v1/themes.json."""
    base = base_url.rstrip("/")
    repo = repo_url.rstrip("/")
    ts = generated_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    root = repo_root or Path(__file__).resolve().parent.parent.parent

    items: list[dict[str, Any]] = []

    for theme in sorted(report.themes, key=lambda t: t.slug):
        files, file_sha256, package_sha256, uncompressed_size = _package_inventory(theme.dir_path)
        short_hash = package_sha256[:8]

        bundles_dir = dist_dir / "bundles" / "themes"
        tar_name = f"{theme.slug}-{theme.version}-{short_hash}.tar.gz"
        zip_name = f"{theme.slug}-{theme.version}-{short_hash}.zip"
        tar_path = bundles_dir / tar_name
        zip_path = bundles_dir / zip_name

        _create_deterministic_tar_gz(theme.dir_path, theme.slug, tar_path)
        _create_deterministic_zip(theme.dir_path, theme.slug, zip_path)

        updated_at = _git_last_updated_iso(theme.dir_path, root, ts)
        change_summary = _git_last_commit_subject(theme.dir_path, root)

        item: dict[str, Any] = {
            "slug": theme.slug,
            "id": theme.theme_id,
            "display_name": theme.name,
            "name": theme.name,
            "mode": theme.mode,
            "description": theme.description,
            "version": theme.version,
            "package_sha256": package_sha256,
            "authors": theme.authors,
            "license": theme.license,
            "tags": theme.tags,
            "colors": theme.colors,
            "preview_dots": [
                theme.colors["window_bg"],
                theme.colors["accent"],
                theme.colors["secondary"],
                theme.colors["highlight"],
            ],
            "download": {
                "tar_gz_url": f"{base}/bundles/themes/{tar_name}",
                "tar_gz_sha256": _sha256_file(tar_path),
                "tar_gz_size": os.path.getsize(tar_path),
                "zip_url": f"{base}/bundles/themes/{zip_name}",
                "zip_sha256": _sha256_file(zip_path),
                "zip_size": os.path.getsize(zip_path),
                "uncompressed_size": uncompressed_size,
                "files": files,
                "file_sha256": file_sha256,
            },
            "source_url": f"{repo}/tree/main/themes/{theme.slug}",
            "updated_at": updated_at,
        }
        if theme.homepage:
            item["homepage"] = theme.homepage
        if theme.min_boxxy_version:
            item["min_boxxy_version"] = theme.min_boxxy_version
        if theme.recommended_palette:
            item["recommended_palette"] = theme.recommended_palette
        if change_summary:
            item["change_summary"] = change_summary

        items.append(item)

    canonical_content = json.dumps(
        {"items": items},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    catalog_sha256 = hashlib.sha256(canonical_content).hexdigest()

    payload = {
        "schema_version": 1,
        "generated_at": ts,
        "catalog_sha256": catalog_sha256,
        "items": items,
    }

    out_json = dist_dir / "v1" / "themes.json"
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return payload
