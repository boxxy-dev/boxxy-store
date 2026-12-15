#!/usr/bin/env python3
"""Validate Boxxy Store packages and build the static dist/ registry & bundles."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

from lib.characters import build_characters_dist, validate_characters
from lib.skills import build_skills_dist, validate_skills
from lib.themes import build_themes_dist, validate_themes

DEFAULT_BASE_URL = "https://boxxy-dev.github.io/boxxy-store"
DEFAULT_REPO_URL = "https://github.com/boxxy-dev/boxxy-store"


def main() -> int:
    parser = argparse.ArgumentParser(description="Build Boxxy Store static registry and bundles.")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="Public base URL where dist/ will be hosted")
    parser.add_argument("--repo-url", default=DEFAULT_REPO_URL, help="GitHub repository URL for source links")
    parser.add_argument("--out-dir", default="dist", help="Output directory (relative to repo root)")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    dist_dir = (repo_root / args.out_dir).resolve()

    char_report = validate_characters(repo_root)
    theme_report = validate_themes(repo_root)
    skill_report = validate_skills(repo_root)

    warnings = [*char_report.warnings, *theme_report.warnings, *skill_report.warnings]
    errors = [*char_report.errors, *theme_report.errors, *skill_report.errors]

    for warn in warnings:
        print(f"WARN:  {warn}", file=sys.stderr)
    for err in errors:
        print(f"ERROR: {err}", file=sys.stderr)

    if errors:
        print(f"\nBuild aborted due to {len(errors)} validation error(s).", file=sys.stderr)
        return 1

    if dist_dir.exists():
        shutil.rmtree(dist_dir)
    dist_dir.mkdir(parents=True, exist_ok=True)

    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    base = args.base_url.rstrip("/")

    characters_payload = build_characters_dist(
        report=char_report,
        dist_dir=dist_dir,
        base_url=base,
        repo_url=args.repo_url,
        repo_root=repo_root,
        generated_at=ts,
    )
    themes_payload = build_themes_dist(
        report=theme_report,
        dist_dir=dist_dir,
        base_url=base,
        repo_url=args.repo_url,
        repo_root=repo_root,
        generated_at=ts,
    )
    skills_payload = build_skills_dist(
        report=skill_report,
        dist_dir=dist_dir,
        base_url=base,
        repo_url=args.repo_url,
        repo_root=repo_root,
        generated_at=ts,
    )

    store_index = {
        "schema_version": 1,
        "generated_at": ts,
        "categories": {
            "characters": {
                "status": "active",
                "count": len(characters_payload["items"]),
                "index_url": f"{base}/v1/characters.json",
                "sha256": characters_payload["catalog_sha256"],
            },
            "skills": {
                "status": "active",
                "count": len(skills_payload["items"]),
                "index_url": f"{base}/v1/skills.json",
                "sha256": skills_payload["catalog_sha256"],
            },
            "shaders": {
                "status": "coming_soon",
                "count": 0,
            },
            "themes": {
                "status": "active",
                "count": len(themes_payload["items"]),
                "index_url": f"{base}/v1/themes.json",
                "sha256": themes_payload["catalog_sha256"],
            },
        },
    }

    store_json_path = dist_dir / "v1" / "store.json"
    store_json_path.parent.mkdir(parents=True, exist_ok=True)
    store_json_path.write_text(json.dumps(store_index, indent=2) + "\n", encoding="utf-8")

    # Prevent GitHub Pages Jekyll processing
    (dist_dir / ".nojekyll").write_text("", encoding="utf-8")

    print(
        f"Build OK -> {dist_dir}: "
        f"{len(characters_payload['items'])} character(s), "
        f"{len(characters_payload['universes'])} active universe(s), "
        f"{len(themes_payload['items'])} theme(s), "
        f"{len(skills_payload['items'])} skill(s)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
