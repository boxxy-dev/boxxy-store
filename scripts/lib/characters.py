"""Validator and static registry/bundle builder for Boxxy Store Characters (v2)."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import tomllib
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .image_info import inspect_image

SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)
HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})$")
TAG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

RESERVED_SLUGS = frozenset({"inco-gnito", "niko-una", "levi-kujo", "kuro"})
RESERVED_CHARACTER_IDS = frozenset(
    {
        "00000001-0000-4000-8000-000000000001",  # niko-una
        "00000002-0000-4000-8000-000000000002",  # levi-kujo
        "00000003-0000-4000-8000-000000000003",  # kuro
    }
)
ALLOWED_EXT_MAP = {
    ".png": "png",
    ".webp": "webp",
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
}
AVATAR_ALLOWED_FORMATS = frozenset({"png", "webp"})
PORTRAIT_ALLOWED_FORMATS = frozenset({"webp"})

MAX_AVATAR_BYTES = 512 * 1024  # 512 KiB
MAX_PORTRAIT_BYTES = 1024 * 1024  # 1 MiB
MAX_DESCRIPTION_LEN = 160
MAX_SLUG_LEN = 48
MAX_TAGS = 6


@dataclass
class UniverseMeta:
    slug: str
    name: str
    description: str = ""


@dataclass
class ValidatedCharacter:
    slug: str
    dir_path: Path
    char_id: str
    display_name: str
    duties: str
    personality: str
    greetings: list[str]
    version: str
    authors: list[str]
    description: str
    license: str
    tags: list[str]
    accent_color: str
    avatar_rel: str
    portrait_rel: str
    universe: str | None = None
    universe_slug: str | None = None
    homepage: str | None = None
    min_boxxy_version: str | None = None


@dataclass
class ValidationReport:
    characters: list[ValidatedCharacter] = field(default_factory=list)
    universes: dict[str, UniverseMeta] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def load_universes(characters_root: Path, report: ValidationReport) -> dict[str, UniverseMeta]:
    """Load store-only characters/universes.toml catalog (keyed by canonical display name)."""
    universes_path = characters_root / "universes.toml"
    by_slug: dict[str, UniverseMeta] = {}
    if not universes_path.exists():
        return by_slug

    try:
        raw = tomllib.loads(universes_path.read_text(encoding="utf-8"))
    except Exception as exc:
        report.errors.append(f"characters/universes.toml: failed to parse TOML: {exc}")
        return by_slug

    seen_names: dict[str, str] = {}
    for slug, entry in raw.items():
        if not SLUG_RE.match(slug) or len(slug) > MAX_SLUG_LEN:
            report.errors.append(
                f"characters/universes.toml: invalid universe slug '{slug}' (must be lowercase kebab-case)"
            )
            continue
        if not isinstance(entry, dict):
            report.errors.append(f"characters/universes.toml: [{slug}] must be a table")
            continue
        name = entry.get("name")
        if not isinstance(name, str) or not name.strip():
            report.errors.append(f"characters/universes.toml: [{slug}].name must be a non-empty string")
            continue
        name = name.strip()
        lower_name = name.casefold()
        if lower_name in seen_names:
            report.errors.append(
                f"characters/universes.toml: duplicate universe name '{name}' in [{slug}] and [{seen_names[lower_name]}]"
            )
            continue
        seen_names[lower_name] = slug

        desc = entry.get("description", "")
        if not isinstance(desc, str):
            report.errors.append(f"characters/universes.toml: [{slug}].description must be a string")
            desc = ""

        by_slug[slug] = UniverseMeta(slug=slug, name=name, description=desc.strip())

    report.universes = by_slug
    return by_slug


def _validate_rel_asset(raw: Any, field_name: str, ctx: str, errors: list[str]) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        errors.append(f"{ctx}: [assets].{field_name} is required and must be a non-empty string")
        return None
    rel = raw.strip()
    if "\x00" in rel or "\\" in rel or rel.startswith("/"):
        errors.append(f"{ctx}: [assets].{field_name} ('{rel}') must be a clean relative path")
        return None
    parts = Path(rel).parts
    if not parts or any(p in (".", "..") for p in parts):
        errors.append(f"{ctx}: [assets].{field_name} ('{rel}') cannot contain '.' or '..'")
        return None
    if len(parts) != 1:
        errors.append(f"{ctx}: [assets].{field_name} ('{rel}') must be a top-level file in the character folder")
        return None
    return rel


def validate_characters(repo_root: Path) -> ValidationReport:
    """Validate all character packages under characters/<slug>/."""
    report = ValidationReport()
    characters_root = repo_root / "characters"
    if not characters_root.exists():
        return report

    universes_by_slug = load_universes(characters_root, report)
    universe_name_to_meta = {meta.name: meta for meta in universes_by_slug.values()}

    seen_ids: dict[str, str] = {}

    for child in sorted(characters_root.iterdir()):
        # Ignore store-level files like universes.toml or README.md
        if child.is_file() and child.name in {"universes.toml", "README.md"}:
            continue
        if child.is_symlink():
            report.errors.append(f"characters/{child.name}: symlinks are not allowed")
            continue
        if not child.is_dir():
            report.errors.append(f"characters/{child.name}: unexpected top-level file in characters/")
            continue

        slug = child.name
        ctx = f"characters/{slug}"

        if not SLUG_RE.match(slug) or len(slug) > MAX_SLUG_LEN:
            report.errors.append(
                f"{ctx}: invalid slug '{slug}' (lowercase kebab-case, max {MAX_SLUG_LEN} chars)"
            )
            continue
        if slug in RESERVED_SLUGS:
            report.errors.append(f"{ctx}: slug '{slug}' is reserved by Boxxy Terminal")
            continue

        char_errors: list[str] = []

        manifest_path = child / "manifest.toml"
        character_path = child / "CHARACTER.toml"
        if not manifest_path.is_file():
            char_errors.append(f"{ctx}: missing required manifest.toml")
        if not character_path.is_file():
            char_errors.append(f"{ctx}: missing required CHARACTER.toml")
        if char_errors:
            report.errors.extend(char_errors)
            continue

        try:
            manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception as exc:
            report.errors.append(f"{ctx}/manifest.toml: invalid TOML: {exc}")
            continue

        try:
            character = tomllib.loads(character_path.read_text(encoding="utf-8"))
        except Exception as exc:
            report.errors.append(f"{ctx}/CHARACTER.toml: invalid TOML: {exc}")
            continue

        # --- Validate manifest.toml ---
        schema_version = manifest.get("schema_version")
        if schema_version != 2:
            char_errors.append(f"{ctx}/manifest.toml: schema_version must be 2 (got {schema_version!r})")

        pkg = manifest.get("package")
        if not isinstance(pkg, dict):
            char_errors.append(f"{ctx}/manifest.toml: missing [package] table")
            pkg = {}

        version = pkg.get("version")
        if not isinstance(version, str) or not SEMVER_RE.match(version):
            char_errors.append(f"{ctx}/manifest.toml: [package].version must be valid SemVer")
            version = ""

        authors = pkg.get("authors")
        if (
            not isinstance(authors, list)
            or not authors
            or not all(isinstance(a, str) and a.strip() for a in authors)
        ):
            char_errors.append(f"{ctx}/manifest.toml: [package].authors must be a non-empty list of strings")
            authors = []
        else:
            authors = [a.strip() for a in authors]

        description = pkg.get("description")
        if not isinstance(description, str) or not description.strip():
            char_errors.append(f"{ctx}/manifest.toml: [package].description must be a non-empty string")
            description = ""
        else:
            description = description.strip()
            if len(description) > MAX_DESCRIPTION_LEN:
                char_errors.append(
                    f"{ctx}/manifest.toml: [package].description exceeds {MAX_DESCRIPTION_LEN} chars ({len(description)})"
                )

        license_str = pkg.get("license")
        if not isinstance(license_str, str) or not license_str.strip():
            char_errors.append(f"{ctx}/manifest.toml: [package].license is required")
            license_str = ""
        else:
            license_str = license_str.strip()

        tags = pkg.get("tags")
        if (
            not isinstance(tags, list)
            or not (1 <= len(tags) <= MAX_TAGS)
            or not all(isinstance(t, str) and TAG_RE.match(t) for t in tags)
        ):
            char_errors.append(
                f"{ctx}/manifest.toml: [package].tags must contain 1..={MAX_TAGS} lowercase kebab-case strings"
            )
            tags = []

        homepage = pkg.get("homepage")
        if homepage is not None:
            if not isinstance(homepage, str) or not homepage.startswith("https://"):
                char_errors.append(f"{ctx}/manifest.toml: [package].homepage must start with 'https://'")
                homepage = None

        min_boxxy_version = pkg.get("min_boxxy_version")
        if min_boxxy_version is not None:
            if not isinstance(min_boxxy_version, str) or not SEMVER_RE.match(min_boxxy_version):
                char_errors.append(f"{ctx}/manifest.toml: [package].min_boxxy_version must be valid SemVer")
                min_boxxy_version = None

        universe_val = pkg.get("universe")
        universe_slug: str | None = None
        if universe_val is not None:
            if not isinstance(universe_val, str) or not universe_val.strip():
                char_errors.append(f"{ctx}/manifest.toml: [package].universe must be a non-empty string if set")
                universe_val = None
            else:
                universe_val = universe_val.strip()
                meta = universe_name_to_meta.get(universe_val)
                if meta is None:
                    char_errors.append(
                        f"{ctx}/manifest.toml: [package].universe '{universe_val}' is not listed in characters/universes.toml"
                    )
                else:
                    universe_slug = meta.slug

        assets = manifest.get("assets")
        if not isinstance(assets, dict):
            char_errors.append(f"{ctx}/manifest.toml: missing [assets] table")
            assets = {}

        avatar_rel = _validate_rel_asset(assets.get("avatar"), "avatar", f"{ctx}/manifest.toml", char_errors)
        portrait_rel = _validate_rel_asset(assets.get("portrait"), "portrait", f"{ctx}/manifest.toml", char_errors)

        theme = manifest.get("theme")
        if not isinstance(theme, dict):
            char_errors.append(f"{ctx}/manifest.toml: missing [theme] table")
            theme = {}
        accent_color = theme.get("accent_color")
        if not isinstance(accent_color, str) or not HEX_COLOR_RE.match(accent_color.strip()):
            char_errors.append(f"{ctx}/manifest.toml: [theme].accent_color must be a valid #RRGGBB hex color")
            accent_color = "#8035D4"
        else:
            accent_color = accent_color.strip()

        # --- Validate CHARACTER.toml ---
        raw_id = character.get("id")
        char_id = ""
        if not isinstance(raw_id, str):
            char_errors.append(f"{ctx}/CHARACTER.toml: id (UUIDv4) is required")
        else:
            try:
                parsed_uuid = uuid.UUID(raw_id.strip())
                if parsed_uuid.version != 4:
                    char_errors.append(f"{ctx}/CHARACTER.toml: id '{raw_id}' must be a UUIDv4")
                else:
                    char_id = str(parsed_uuid)
                    if char_id in RESERVED_CHARACTER_IDS:
                        char_errors.append(
                            f"{ctx}/CHARACTER.toml: id '{char_id}' is reserved by a built-in Boxxy Terminal character"
                        )
                    elif char_id in seen_ids:
                        char_errors.append(
                            f"{ctx}/CHARACTER.toml: duplicate id '{char_id}' (already used by characters/{seen_ids[char_id]})"
                        )
                    else:
                        seen_ids[char_id] = slug
            except ValueError:
                char_errors.append(f"{ctx}/CHARACTER.toml: id '{raw_id}' is not a valid UUID")

        display_name = character.get("display_name")
        if not isinstance(display_name, str) or not display_name.strip():
            char_errors.append(f"{ctx}/CHARACTER.toml: display_name must be a non-empty string")
            display_name = ""
        else:
            display_name = display_name.strip()

        duties = character.get("duties")
        if not isinstance(duties, str) or not duties.strip():
            char_errors.append(f"{ctx}/CHARACTER.toml: duties must be a non-empty string")
            duties = ""
        else:
            duties = duties.strip()

        personality = character.get("personality")
        if not isinstance(personality, str) or not personality.strip():
            char_errors.append(f"{ctx}/CHARACTER.toml: personality must be a non-empty string")
            personality = ""
        else:
            personality = personality.strip()

        char_color = character.get("color")
        if char_color is not None and (not isinstance(char_color, str) or not HEX_COLOR_RE.match(char_color.strip())):
            char_errors.append(f"{ctx}/CHARACTER.toml: color must be a valid #RRGGBB hex color")

        greetings = character.get("greetings", [])
        if not isinstance(greetings, list) or not all(isinstance(g, str) and g.strip() for g in greetings):
            char_errors.append(f"{ctx}/CHARACTER.toml: greetings must be a list of non-empty strings")
            greetings = []
        else:
            greetings = [g.strip() for g in greetings]

        # --- Strict file allowlist & symlink guard ---
        allowed_files = {"manifest.toml", "CHARACTER.toml", "LICENSE"}
        if avatar_rel:
            allowed_files.add(avatar_rel)
        if portrait_rel:
            allowed_files.add(portrait_rel)

        for entry in sorted(child.iterdir()):
            if entry.is_symlink():
                char_errors.append(f"{ctx}/{entry.name}: symlinks are not allowed")
            elif entry.is_dir():
                char_errors.append(f"{ctx}/{entry.name}/: unexpected subdirectory in character package")
            elif entry.name not in allowed_files:
                char_errors.append(f"{ctx}/{entry.name}: unexpected file (not declared in manifest.toml)")

        # --- Validate avatar & portrait image headers ---
        if avatar_rel:
            _validate_image_asset(
                path=child / avatar_rel,
                ctx=f"{ctx}/{avatar_rel}",
                allowed_formats=AVATAR_ALLOWED_FORMATS,
                max_bytes=MAX_AVATAR_BYTES,
                expected_aspect=(1, 1),
                canonical_size=(256, 256),
                min_size=(64, 64),
                max_size=(1024, 1024),
                errors=char_errors,
                warnings=report.warnings,
            )

        if portrait_rel:
            _validate_image_asset(
                path=child / portrait_rel,
                ctx=f"{ctx}/{portrait_rel}",
                allowed_formats=PORTRAIT_ALLOWED_FORMATS,
                max_bytes=MAX_PORTRAIT_BYTES,
                expected_aspect=(16, 9),
                canonical_size=(768, 432),
                min_size=(320, 180),
                max_size=(3840, 2160),
                errors=char_errors,
                warnings=report.warnings,
            )

        if char_errors:
            report.errors.extend(char_errors)
            continue

        assert avatar_rel is not None and portrait_rel is not None
        report.characters.append(
            ValidatedCharacter(
                slug=slug,
                dir_path=child,
                char_id=char_id,
                display_name=display_name,
                duties=duties,
                personality=personality,
                greetings=greetings,
                version=version,
                authors=authors,
                description=description,
                license=license_str,
                tags=tags,
                accent_color=accent_color,
                avatar_rel=avatar_rel,
                portrait_rel=portrait_rel,
                universe=universe_val,
                universe_slug=universe_slug,
                homepage=homepage,
                min_boxxy_version=min_boxxy_version,
            )
        )

    return report


def _validate_image_asset(
    *,
    path: Path,
    ctx: str,
    allowed_formats: frozenset[str],
    max_bytes: int,
    expected_aspect: tuple[int, int],
    canonical_size: tuple[int, int],
    min_size: tuple[int, int],
    max_size: tuple[int, int],
    errors: list[str],
    warnings: list[str],
) -> None:
    if not path.is_file():
        errors.append(f"{ctx}: declared asset file does not exist")
        return

    ext = path.suffix.lower()
    expected_fmt = ALLOWED_EXT_MAP.get(ext)
    if expected_fmt is None or expected_fmt not in allowed_formats:
        allowed_str = ", ".join(sorted(allowed_formats))
        errors.append(f"{ctx}: unsupported extension '{ext}' (allowed formats: {allowed_str})")
        return

    try:
        info = inspect_image(path)
    except ValueError as exc:
        errors.append(f"{ctx}: {exc}")
        return

    if info.fmt != expected_fmt:
        errors.append(f"{ctx}: file magic bytes are '{info.fmt}' but extension is '{ext}'")
        return

    if info.size_bytes > max_bytes:
        errors.append(f"{ctx}: file size {info.size_bytes} B exceeds limit of {max_bytes} B")

    if info.width < min_size[0] or info.height < min_size[1]:
        errors.append(f"{ctx}: dimensions {info.width}×{info.height} below minimum {min_size[0]}×{min_size[1]}")
    elif info.width > max_size[0] or info.height > max_size[1]:
        errors.append(f"{ctx}: dimensions {info.width}×{info.height} exceed maximum {max_size[0]}×{max_size[1]}")

    # Aspect ratio check (2% tolerance for integer rounding)
    target_ratio = expected_aspect[0] / expected_aspect[1]
    actual_ratio = info.width / info.height if info.height else 0.0
    if abs(actual_ratio - target_ratio) / target_ratio > 0.02:
        errors.append(
            f"{ctx}: aspect ratio {info.width}×{info.height} does not match expected {expected_aspect[0]}:{expected_aspect[1]}"
        )
    elif (info.width, info.height) != canonical_size:
        warnings.append(
            f"{ctx}: dimensions are {info.width}×{info.height} (recommended canonical size is {canonical_size[0]}×{canonical_size[1]})"
        )


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _package_inventory(char_dir: Path) -> tuple[list[str], dict[str, str], str, int]:
    """Return (files, file_sha256, package_sha256, uncompressed_size) for a character folder."""
    files: list[str] = []
    file_sha256: dict[str, str] = {}
    uncompressed_size = 0
    pkg_hash = hashlib.sha256()

    for entry in sorted(char_dir.iterdir()):
        if not entry.is_file():
            continue
        digest = _sha256_file(entry)
        files.append(entry.name)
        file_sha256[entry.name] = digest
        uncompressed_size += entry.stat().st_size
        pkg_hash.update(f"{entry.name}\0{digest}\n".encode("utf-8"))

    return files, file_sha256, pkg_hash.hexdigest(), uncompressed_size


def _git_last_updated_iso(target_dir: Path, repo_root: Path, fallback: str) -> str:
    """Return the last git commit timestamp (UTC ISO-8601 Z) for target_dir, or fallback."""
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
    """Return the latest git commit subject touching target_dir, or None."""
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


def _create_deterministic_tar_gz(char_dir: Path, slug: str, out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("wb") as raw_f:
        import gzip

        with gzip.GzipFile(filename="", mode="wb", fileobj=raw_f, mtime=0) as gz_f:
            with tarfile.open(fileobj=gz_f, mode="w", format=tarfile.PAX_FORMAT) as tar:
                for entry in sorted(char_dir.iterdir()):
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


def _create_deterministic_zip(char_dir: Path, slug: str, out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for entry in sorted(char_dir.iterdir()):
            if not entry.is_file():
                continue
            zinfo = zipfile.ZipInfo(filename=f"{slug}/{entry.name}", date_time=(2026, 1, 1, 0, 0, 0))
            zinfo.compress_type = zipfile.ZIP_DEFLATED
            zinfo.external_attr = 0o644 << 16
            zf.writestr(zinfo, entry.read_bytes())


def build_characters_dist(
    *,
    report: ValidationReport,
    dist_dir: Path,
    base_url: str,
    repo_url: str,
    repo_root: Path | None = None,
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Copy character assets, create deterministic bundles, and write dist/v1/characters.json."""
    base = base_url.rstrip("/")
    repo = repo_url.rstrip("/")
    ts = generated_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    root = repo_root or Path(__file__).resolve().parent.parent.parent

    universe_counts: dict[str, int] = {}
    items: list[dict[str, Any]] = []

    for char in sorted(report.characters, key=lambda c: c.slug):
        avatar_src = char.dir_path / char.avatar_rel
        portrait_src = char.dir_path / char.portrait_rel

        # Copy preview assets to dist/assets/characters/<slug>/
        asset_out_dir = dist_dir / "assets" / "characters" / char.slug
        asset_out_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(avatar_src, asset_out_dir / char.avatar_rel)
        shutil.copy2(portrait_src, asset_out_dir / char.portrait_rel)

        files, file_sha256, package_sha256, uncompressed_size = _package_inventory(char.dir_path)
        short_hash = package_sha256[:8]

        # Build deterministic, content-addressed .tar.gz and .zip bundles so metadata-only or
        # artwork-only updates (where `[package].version` is unchanged) never collide in CDN caches.
        bundles_dir = dist_dir / "bundles" / "characters"
        tar_name = f"{char.slug}-{char.version}-{short_hash}.tar.gz"
        zip_name = f"{char.slug}-{char.version}-{short_hash}.zip"
        tar_path = bundles_dir / tar_name
        zip_path = bundles_dir / zip_name

        _create_deterministic_tar_gz(char.dir_path, char.slug, tar_path)
        _create_deterministic_zip(char.dir_path, char.slug, zip_path)

        updated_at = _git_last_updated_iso(char.dir_path, root, ts)
        change_summary = _git_last_commit_subject(char.dir_path, root)

        if char.universe_slug:
            universe_counts[char.universe_slug] = universe_counts.get(char.universe_slug, 0) + 1

        item: dict[str, Any] = {
            "slug": char.slug,
            "id": char.char_id,
            "display_name": char.display_name,
            "duties": char.duties,
            "description": char.description,
            "personality": char.personality,
            "greetings": char.greetings,
            "version": char.version,
            "package_sha256": package_sha256,
            "authors": char.authors,
            "license": char.license,
            "tags": char.tags,
            "accent_color": char.accent_color,
            "assets": {
                "avatar_url": f"{base}/assets/characters/{char.slug}/{char.avatar_rel}",
                "avatar_sha256": file_sha256[char.avatar_rel],
                "avatar_size": os.path.getsize(avatar_src),
                "portrait_url": f"{base}/assets/characters/{char.slug}/{char.portrait_rel}",
                "portrait_sha256": file_sha256[char.portrait_rel],
                "portrait_size": os.path.getsize(portrait_src),
            },
            "download": {
                "tar_gz_url": f"{base}/bundles/characters/{tar_name}",
                "tar_gz_sha256": _sha256_file(tar_path),
                "tar_gz_size": os.path.getsize(tar_path),
                "zip_url": f"{base}/bundles/characters/{zip_name}",
                "zip_sha256": _sha256_file(zip_path),
                "zip_size": os.path.getsize(zip_path),
                "uncompressed_size": uncompressed_size,
                "files": files,
                "file_sha256": file_sha256,
            },
            "source_url": f"{repo}/tree/main/characters/{char.slug}",
            "updated_at": updated_at,
        }
        if char.universe and char.universe_slug:
            item["universe"] = char.universe
            item["universe_slug"] = char.universe_slug
        if char.homepage:
            item["homepage"] = char.homepage
        if char.min_boxxy_version:
            item["min_boxxy_version"] = char.min_boxxy_version
        if change_summary:
            item["change_summary"] = change_summary

        items.append(item)

    universes_payload = [
        {
            "slug": slug,
            "name": report.universes[slug].name,
            "description": report.universes[slug].description,
            "count": count,
        }
        for slug, count in sorted(
            universe_counts.items(),
            key=lambda kv: (-kv[1], report.universes[kv[0]].name.casefold()),
        )
    ]

    # Stable content hash excluding generated_at so clients only re-fetch when catalog data changes
    canonical_content = json.dumps(
        {"universes": universes_payload, "items": items},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    catalog_sha256 = hashlib.sha256(canonical_content).hexdigest()

    payload = {
        "schema_version": 1,
        "generated_at": ts,
        "catalog_sha256": catalog_sha256,
        "universes": universes_payload,
        "items": items,
    }

    out_json = dist_dir / "v1" / "characters.json"
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return payload
