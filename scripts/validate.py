#!/usr/bin/env python3
"""Validate all packages in Boxxy Store.

Runs category validators (`characters`, `themes`, `skills`; extensible for
`shaders`) and exits non-zero if any validation error is found.
"""

from __future__ import annotations

import sys
from pathlib import Path

from lib.characters import validate_characters
from lib.skills import validate_skills
from lib.themes import validate_themes


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent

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
        print(
            f"\nValidation FAILED with {len(errors)} error(s) "
            f"and {len(warnings)} warning(s).",
            file=sys.stderr,
        )
        return 1

    print(
        f"Validation OK: {len(char_report.characters)} character(s), "
        f"{len(char_report.universes)} universe(s), "
        f"{len(theme_report.themes)} theme(s), "
        f"{len(skill_report.skills)} skill(s), "
        f"{len(warnings)} warning(s)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
