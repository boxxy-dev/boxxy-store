"""Validator and static registry/bundle builder for Boxxy Store Skills (v2)."""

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
TAG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

RESERVED_SKILL_SLUGS = frozenset(
    {
        "boxxy-theme-creator",
        "boxxy-shader-creator",
        "boxxy-character-creator",
        "boxxy-self-dev",
    }
)
RESERVED_SKILL_IDS: frozenset[str] = frozenset()

SKILL_CATEGORIES: dict[str, str] = {
    "development": "Development",
    "devops": "DevOps",
    "linux": "Linux",
    "workflow": "Workflow",
    "productivity": "Productivity",
    "security": "Security",
    "creative": "Creative",
}

KNOWN_FRONTMATTER_KEYS = frozenset({"name", "description", "triggers", "pinned"})

MAX_MANIFEST_BYTES = 16 * 1024  # 16 KiB
MAX_SKILL_MD_BYTES = 128 * 1024  # 128 KiB
MAX_LICENSE_BYTES = 64 * 1024  # 64 KiB
MAX_FRONTMATTER_SCAN_BYTES = 4096  # Matches boxxy-claw-protocol's 4 KiB header scanner
MAX_DESCRIPTION_LEN = 160
MAX_SKILL_NAME_LEN = 80
MAX_SKILL_DESCRIPTION_LEN = 280
MAX_SLUG_LEN = 48
MAX_TAGS = 6
MAX_TRIGGERS = 24
MAX_TRIGGER_LEN = 64
MIN_BODY_CHARS = 20
MAX_INSTRUCTIONS_PREVIEW_CHARS = 4000


def _unquote_yaml_scalar(raw: str) -> str:
    """Unquote a single- or double-quoted YAML scalar, or return trimmed plain text."""
    s = raw.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        inner = s[1:-1]
        return (
            inner.replace('\\"', '"')
            .replace("\\n", "\n")
            .replace("\\t", "\t")
            .replace("\\\\", "\\")
        )
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        return s[1:-1].replace("''", "'")
    return s


def _parse_inline_yaml_list(raw: str) -> list[str]:
    """Parse a single-line YAML sequence like `["git", "commit"]` or `[git, commit]`."""
    inner = raw.strip()
    if not (inner.startswith("[") and inner.endswith("]")):
        raise ValueError("inline list must be enclosed in '[' and ']'")
    content = inner[1:-1].strip()
    if not content:
        return []

    items: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    escape = False

    for ch in content:
        if escape:
            buf.append(ch)
            escape = False
            continue
        if quote == '"' and ch == "\\":
            buf.append(ch)
            escape = True
            continue
        if quote is not None:
            buf.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in ('"', "'"):
            quote = ch
            buf.append(ch)
            continue
        if ch == ",":
            token = "".join(buf).strip()
            if token:
                items.append(_unquote_yaml_scalar(token))
            buf = []
            continue
        buf.append(ch)

    if quote is not None:
        raise ValueError("unterminated quoted string in inline YAML list")

    tail = "".join(buf).strip()
    if tail:
        items.append(_unquote_yaml_scalar(tail))
    return items


def parse_skill_markdown(raw_bytes: bytes) -> tuple[dict[str, Any], str]:
    """Parse a SKILL.md document into (frontmatter_dict, body_markdown).

    Uses pure Python stdlib and enforces the same 4 KiB frontmatter boundary as
    `boxxy_claw_protocol::skill_loader::read_skill_summary`.
    """
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"not valid UTF-8: {exc}") from exc

    if text.startswith("\ufeff"):
        text = text[1:]

    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip("\r\n \t") != "---":
        raise ValueError("missing opening YAML frontmatter delimiter ('---') on line 1")

    close_idx: int | None = None
    byte_pos = len(lines[0].encode("utf-8"))
    for idx in range(1, len(lines)):
        byte_pos += len(lines[idx].encode("utf-8"))
        if lines[idx].rstrip("\r\n \t") == "---":
            close_idx = idx
            break

    if close_idx is None:
        raise ValueError("missing closing YAML frontmatter delimiter ('---')")

    if byte_pos > MAX_FRONTMATTER_SCAN_BYTES:
        raise ValueError(
            f"YAML frontmatter exceeds {MAX_FRONTMATTER_SCAN_BYTES} bytes "
            f"({byte_pos} bytes); Boxxy's fast header scanner reads at most 4 KiB"
        )

    fm_lines = [line.rstrip("\r\n") for line in lines[1:close_idx]]
    body = "".join(lines[close_idx + 1 :]).lstrip()

    data: dict[str, Any] = {}
    i = 0
    while i < len(fm_lines):
        line = fm_lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue

        if line[0] in (" ", "\t"):
            raise ValueError(f"unexpected indentation in frontmatter at line {i + 2}: {line!r}")

        if ":" not in line:
            raise ValueError(f"invalid frontmatter line {i + 2} (expected 'key: value'): {line!r}")

        key, raw_val = line.split(":", 1)
        key = key.strip()
        val = raw_val.strip()
        if not key:
            raise ValueError(f"empty frontmatter key at line {i + 2}")

        # Multiline block scalar (`|` or `>`)
        if val in ("|", "|-", "|+", ">", ">-", ">+"):
            block_lines: list[str] = []
            i += 1
            while i < len(fm_lines):
                sub = fm_lines[i]
                if not sub.strip():
                    block_lines.append("")
                    i += 1
                    continue
                if sub[0] in (" ", "\t"):
                    block_lines.append(sub.lstrip(" \t"))
                    i += 1
                    continue
                break
            joiner = "\n" if val.startswith("|") else " "
            data[key] = joiner.join(block_lines).strip()
            continue

        # Block list (`key:` followed by indented `- item` lines)
        if val == "":
            items: list[str] = []
            i += 1
            while i < len(fm_lines):
                sub = fm_lines[i]
                sub_s = sub.strip()
                if not sub_s or sub_s.startswith("#"):
                    i += 1
                    continue
                if sub[0] in (" ", "\t") or sub_s.startswith("- "):
                    if not sub_s.startswith("-"):
                        raise ValueError(
                            f"expected list item starting with '-' under '{key}' at line {i + 2}"
                        )
                    item_raw = sub_s[1:].strip()
                    if item_raw:
                        items.append(_unquote_yaml_scalar(item_raw))
                    i += 1
                    continue
                break
            data[key] = items
            continue

        # Inline list (`triggers: ["a", "b"]`)
        if val.startswith("["):
            data[key] = _parse_inline_yaml_list(val)
            i += 1
            continue

        # Boolean scalar for `pinned`
        lower_val = val.lower()
        if key == "pinned":
            if lower_val == "true":
                data[key] = True
            elif lower_val == "false":
                data[key] = False
            else:
                raise ValueError(f"'pinned' must be true or false (got {val!r})")
            i += 1
            continue

        data[key] = _unquote_yaml_scalar(val)
        i += 1

    return data, body


@dataclass
class ValidatedSkill:
    slug: str
    dir_path: Path
    skill_id: str
    name: str
    category: str
    version: str
    authors: list[str]
    description: str
    skill_description: str
    license: str
    tags: list[str]
    triggers: list[str]
    pinned: bool
    instructions_body: str
    instructions_lines: int
    instructions_bytes: int
    homepage: str | None = None
    min_boxxy_version: str | None = None


@dataclass
class SkillValidationReport:
    skills: list[ValidatedSkill] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def validate_skills(repo_root: Path) -> SkillValidationReport:
    """Validate all Skills v2 packages under skills/<slug>/."""
    report = SkillValidationReport()
    skills_root = repo_root / "skills"
    if not skills_root.exists():
        return report

    seen_ids: dict[str, str] = {}

    for child in sorted(skills_root.iterdir()):
        if child.is_file() and child.name == "README.md":
            continue
        if child.is_symlink():
            report.errors.append(f"skills/{child.name}: symlinks are not allowed")
            continue
        if not child.is_dir():
            report.errors.append(f"skills/{child.name}: unexpected top-level file in skills/")
            continue

        slug = child.name
        ctx = f"skills/{slug}"

        if not SLUG_RE.match(slug) or len(slug) > MAX_SLUG_LEN:
            report.errors.append(
                f"{ctx}: invalid slug '{slug}' (lowercase kebab-case, max {MAX_SLUG_LEN} chars)"
            )
            continue
        if slug in RESERVED_SKILL_SLUGS:
            report.errors.append(f"{ctx}: slug '{slug}' is reserved by a built-in Boxxy Terminal skill")
            continue

        skill_errors: list[str] = []

        manifest_path = child / "manifest.toml"
        skill_md_path = child / "SKILL.md"
        if not manifest_path.is_file():
            skill_errors.append(f"{ctx}: missing required manifest.toml")
        if not skill_md_path.is_file():
            skill_errors.append(f"{ctx}: missing required SKILL.md")
        if skill_errors:
            report.errors.extend(skill_errors)
            continue

        # --- File size guards ---
        manifest_size = manifest_path.stat().st_size
        if manifest_size > MAX_MANIFEST_BYTES:
            skill_errors.append(
                f"{ctx}/manifest.toml: exceeds max size {MAX_MANIFEST_BYTES} bytes ({manifest_size})"
            )

        skill_md_size = skill_md_path.stat().st_size
        if skill_md_size > MAX_SKILL_MD_BYTES:
            skill_errors.append(
                f"{ctx}/SKILL.md: exceeds max size {MAX_SKILL_MD_BYTES} bytes ({skill_md_size})"
            )

        license_path = child / "LICENSE"
        if license_path.is_file() and license_path.stat().st_size > MAX_LICENSE_BYTES:
            skill_errors.append(
                f"{ctx}/LICENSE: exceeds max size {MAX_LICENSE_BYTES} bytes"
            )

        if skill_errors:
            report.errors.extend(skill_errors)
            continue

        try:
            manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception as exc:
            report.errors.append(f"{ctx}/manifest.toml: invalid TOML: {exc}")
            continue

        try:
            fm, body = parse_skill_markdown(skill_md_path.read_bytes())
        except Exception as exc:
            report.errors.append(f"{ctx}/SKILL.md: {exc}")
            continue

        # --- Validate manifest.toml ---
        schema_version = manifest.get("schema_version")
        if schema_version != 2:
            skill_errors.append(
                f"{ctx}/manifest.toml: schema_version must be 2 (got {schema_version!r})"
            )

        pkg = manifest.get("package")
        if not isinstance(pkg, dict):
            skill_errors.append(f"{ctx}/manifest.toml: missing [package] table")
            pkg = {}

        raw_id = pkg.get("id")
        skill_id = ""
        if not isinstance(raw_id, str):
            skill_errors.append(f"{ctx}/manifest.toml: [package].id (UUIDv4) is required")
        else:
            try:
                parsed_uuid = uuid.UUID(raw_id.strip())
                if parsed_uuid.version != 4:
                    skill_errors.append(
                        f"{ctx}/manifest.toml: [package].id '{raw_id}' must be a UUIDv4"
                    )
                else:
                    skill_id = str(parsed_uuid)
                    if skill_id in RESERVED_SKILL_IDS:
                        skill_errors.append(
                            f"{ctx}/manifest.toml: [package].id '{skill_id}' is reserved by Boxxy Terminal"
                        )
                    elif skill_id in seen_ids:
                        skill_errors.append(
                            f"{ctx}/manifest.toml: duplicate id '{skill_id}' (already used by skills/{seen_ids[skill_id]})"
                        )
                    else:
                        seen_ids[skill_id] = slug
            except ValueError:
                skill_errors.append(
                    f"{ctx}/manifest.toml: [package].id '{raw_id}' is not a valid UUID"
                )

        version = pkg.get("version")
        if not isinstance(version, str) or not SEMVER_RE.match(version):
            skill_errors.append(f"{ctx}/manifest.toml: [package].version must be valid SemVer")
            version = ""

        authors = pkg.get("authors")
        if (
            not isinstance(authors, list)
            or not authors
            or not all(isinstance(a, str) and a.strip() for a in authors)
        ):
            skill_errors.append(
                f"{ctx}/manifest.toml: [package].authors must be a non-empty list of strings"
            )
            authors = []
        else:
            authors = [a.strip() for a in authors]

        description = pkg.get("description")
        if not isinstance(description, str) or not description.strip():
            skill_errors.append(
                f"{ctx}/manifest.toml: [package].description must be a non-empty string"
            )
            description = ""
        else:
            description = description.strip()
            if len(description) > MAX_DESCRIPTION_LEN:
                skill_errors.append(
                    f"{ctx}/manifest.toml: [package].description exceeds {MAX_DESCRIPTION_LEN} chars ({len(description)})"
                )

        license_str = pkg.get("license")
        if not isinstance(license_str, str) or not license_str.strip():
            skill_errors.append(f"{ctx}/manifest.toml: [package].license is required")
            license_str = ""
        else:
            license_str = license_str.strip()

        category = pkg.get("category")
        if not isinstance(category, str) or category not in SKILL_CATEGORIES:
            valid_list = ", ".join(sorted(SKILL_CATEGORIES))
            skill_errors.append(
                f"{ctx}/manifest.toml: [package].category must be one of [{valid_list}] (got {category!r})"
            )
            category = "workflow"

        tags = pkg.get("tags")
        if (
            not isinstance(tags, list)
            or not (1 <= len(tags) <= MAX_TAGS)
            or not all(isinstance(t, str) and TAG_RE.match(t) for t in tags)
        ):
            skill_errors.append(
                f"{ctx}/manifest.toml: [package].tags must contain 1..={MAX_TAGS} lowercase kebab-case strings"
            )
            tags = []

        homepage = pkg.get("homepage")
        if homepage is not None:
            if not isinstance(homepage, str) or not homepage.startswith("https://"):
                skill_errors.append(
                    f"{ctx}/manifest.toml: [package].homepage must start with 'https://'"
                )
                homepage = None

        min_boxxy_version = pkg.get("min_boxxy_version")
        if min_boxxy_version is not None:
            if not isinstance(min_boxxy_version, str) or not SEMVER_RE.match(min_boxxy_version):
                skill_errors.append(
                    f"{ctx}/manifest.toml: [package].min_boxxy_version must be valid SemVer"
                )
                min_boxxy_version = None

        # --- Validate SKILL.md frontmatter & body ---
        unknown_fm_keys = sorted(set(fm.keys()) - KNOWN_FRONTMATTER_KEYS)
        if unknown_fm_keys:
            report.warnings.append(
                f"{ctx}/SKILL.md: unrecognized frontmatter key(s): {', '.join(unknown_fm_keys)}"
            )

        skill_name = fm.get("name")
        if not isinstance(skill_name, str) or not skill_name.strip():
            skill_errors.append(f"{ctx}/SKILL.md: frontmatter 'name' must be a non-empty string")
            skill_name = ""
        else:
            skill_name = skill_name.strip()
            if len(skill_name) > MAX_SKILL_NAME_LEN:
                skill_errors.append(
                    f"{ctx}/SKILL.md: frontmatter 'name' exceeds {MAX_SKILL_NAME_LEN} chars"
                )

        skill_desc = fm.get("description")
        if not isinstance(skill_desc, str) or not skill_desc.strip():
            skill_errors.append(
                f"{ctx}/SKILL.md: frontmatter 'description' must be a non-empty string"
            )
            skill_desc = ""
        else:
            skill_desc = skill_desc.strip()
            if len(skill_desc) > MAX_SKILL_DESCRIPTION_LEN:
                skill_errors.append(
                    f"{ctx}/SKILL.md: frontmatter 'description' exceeds {MAX_SKILL_DESCRIPTION_LEN} chars"
                )

        raw_triggers = fm.get("triggers", [])
        triggers: list[str] = []
        if not isinstance(raw_triggers, list) or not all(
            isinstance(t, str) and t.strip() for t in raw_triggers
        ):
            skill_errors.append(
                f"{ctx}/SKILL.md: frontmatter 'triggers' must be a list of non-empty strings"
            )
        else:
            triggers = [t.strip() for t in raw_triggers]
            if len(triggers) > MAX_TRIGGERS:
                skill_errors.append(
                    f"{ctx}/SKILL.md: frontmatter 'triggers' exceeds max {MAX_TRIGGERS} entries"
                )
            for trig in triggers:
                if len(trig) > MAX_TRIGGER_LEN:
                    skill_errors.append(
                        f"{ctx}/SKILL.md: trigger '{trig[:24]}...' exceeds {MAX_TRIGGER_LEN} chars"
                    )

        pinned = fm.get("pinned", False)
        if not isinstance(pinned, bool):
            skill_errors.append(f"{ctx}/SKILL.md: frontmatter 'pinned' must be a boolean")
            pinned = False
        elif pinned:
            report.warnings.append(
                f"{ctx}/SKILL.md: pinned=true injects this skill on every turn; prefer triggers unless strictly necessary"
            )

        if len("".join(body.split())) < MIN_BODY_CHARS:
            skill_errors.append(
                f"{ctx}/SKILL.md: markdown instructions body is too short (min {MIN_BODY_CHARS} non-whitespace chars)"
            )

        # --- Strict file allowlist & symlink guard ---
        allowed_files = {"manifest.toml", "SKILL.md", "LICENSE"}
        for entry in sorted(child.iterdir()):
            if entry.is_symlink():
                skill_errors.append(f"{ctx}/{entry.name}: symlinks are not allowed")
            elif entry.is_dir():
                skill_errors.append(
                    f"{ctx}/{entry.name}/: unexpected subdirectory in skill package"
                )
            elif entry.name not in allowed_files:
                skill_errors.append(
                    f"{ctx}/{entry.name}: unexpected file (only manifest.toml, SKILL.md, and optional LICENSE are allowed)"
                )

        if skill_errors:
            report.errors.extend(skill_errors)
            continue

        body_lines = len(body.splitlines())
        body_bytes = len(body.encode("utf-8"))

        report.skills.append(
            ValidatedSkill(
                slug=slug,
                dir_path=child,
                skill_id=skill_id,
                name=skill_name,
                category=category,
                version=version,
                authors=authors,
                description=description,
                skill_description=skill_desc,
                license=license_str,
                tags=tags,
                triggers=triggers,
                pinned=pinned,
                instructions_body=body,
                instructions_lines=body_lines,
                instructions_bytes=body_bytes,
                homepage=homepage,
                min_boxxy_version=min_boxxy_version,
            )
        )

    return report


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _package_inventory(skill_dir: Path) -> tuple[list[str], dict[str, str], str, int]:
    """Return (files, file_sha256, package_sha256, uncompressed_size) for a skill folder."""
    files: list[str] = []
    file_sha256: dict[str, str] = {}
    uncompressed_size = 0
    pkg_hash = hashlib.sha256()

    for entry in sorted(skill_dir.iterdir()):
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


def _create_deterministic_tar_gz(skill_dir: Path, slug: str, out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("wb") as raw_f:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw_f, mtime=0) as gz_f:
            with tarfile.open(fileobj=gz_f, mode="w", format=tarfile.PAX_FORMAT) as tar:
                for entry in sorted(skill_dir.iterdir()):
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


def _create_deterministic_zip(skill_dir: Path, slug: str, out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for entry in sorted(skill_dir.iterdir()):
            if not entry.is_file():
                continue
            zinfo = zipfile.ZipInfo(filename=f"{slug}/{entry.name}", date_time=(2026, 1, 1, 0, 0, 0))
            zinfo.compress_type = zipfile.ZIP_DEFLATED
            zinfo.external_attr = 0o644 << 16
            zf.writestr(zinfo, entry.read_bytes())


def _truncate_preview(body: str) -> str:
    if len(body) <= MAX_INSTRUCTIONS_PREVIEW_CHARS:
        return body
    return body[:MAX_INSTRUCTIONS_PREVIEW_CHARS].rstrip() + "\n\n…"


def build_skills_dist(
    *,
    report: SkillValidationReport,
    dist_dir: Path,
    base_url: str,
    repo_url: str,
    repo_root: Path | None = None,
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Create deterministic skill bundles and write dist/v1/skills.json."""
    base = base_url.rstrip("/")
    repo = repo_url.rstrip("/")
    ts = generated_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    root = repo_root or Path(__file__).resolve().parent.parent.parent

    items: list[dict[str, Any]] = []
    category_counts: dict[str, int] = {}

    for skill in sorted(report.skills, key=lambda s: s.slug):
        files, file_sha256, package_sha256, uncompressed_size = _package_inventory(skill.dir_path)
        short_hash = package_sha256[:8]

        bundles_dir = dist_dir / "bundles" / "skills"
        tar_name = f"{skill.slug}-{skill.version}-{short_hash}.tar.gz"
        zip_name = f"{skill.slug}-{skill.version}-{short_hash}.zip"
        tar_path = bundles_dir / tar_name
        zip_path = bundles_dir / zip_name

        _create_deterministic_tar_gz(skill.dir_path, skill.slug, tar_path)
        _create_deterministic_zip(skill.dir_path, skill.slug, zip_path)

        updated_at = _git_last_updated_iso(skill.dir_path, root, ts)
        change_summary = _git_last_commit_subject(skill.dir_path, root)

        category_counts[skill.category] = category_counts.get(skill.category, 0) + 1

        item: dict[str, Any] = {
            "slug": skill.slug,
            "id": skill.skill_id,
            "display_name": skill.name,
            "name": skill.name,
            "category": skill.category,
            "category_name": SKILL_CATEGORIES.get(skill.category, skill.category.title()),
            "description": skill.description,
            "skill_description": skill.skill_description,
            "triggers": skill.triggers,
            "pinned": skill.pinned,
            "instructions_preview": _truncate_preview(skill.instructions_body),
            "instructions_lines": skill.instructions_lines,
            "instructions_bytes": skill.instructions_bytes,
            "version": skill.version,
            "package_sha256": package_sha256,
            "authors": skill.authors,
            "license": skill.license,
            "tags": skill.tags,
            "download": {
                "tar_gz_url": f"{base}/bundles/skills/{tar_name}",
                "tar_gz_sha256": _sha256_file(tar_path),
                "tar_gz_size": os.path.getsize(tar_path),
                "zip_url": f"{base}/bundles/skills/{zip_name}",
                "zip_sha256": _sha256_file(zip_path),
                "zip_size": os.path.getsize(zip_path),
                "uncompressed_size": uncompressed_size,
                "files": files,
                "file_sha256": file_sha256,
            },
            "source_url": f"{repo}/tree/main/skills/{skill.slug}",
            "updated_at": updated_at,
        }
        if skill.homepage:
            item["homepage"] = skill.homepage
        if skill.min_boxxy_version:
            item["min_boxxy_version"] = skill.min_boxxy_version
        if change_summary:
            item["change_summary"] = change_summary

        items.append(item)

    active_categories = [
        {
            "slug": slug,
            "name": label,
            "count": category_counts[slug],
        }
        for slug, label in SKILL_CATEGORIES.items()
        if category_counts.get(slug, 0) > 0
    ]

    canonical_content = json.dumps(
        {"categories": active_categories, "items": items},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    catalog_sha256 = hashlib.sha256(canonical_content).hexdigest()

    payload = {
        "schema_version": 1,
        "generated_at": ts,
        "catalog_sha256": catalog_sha256,
        "categories": active_categories,
        "items": items,
    }

    out_json = dist_dir / "v1" / "skills.json"
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return payload
