#!/usr/bin/env python3
"""Validate all packages in Boxxy Store.

Runs category validators (currently `characters`; extensible for `skills`,
`shaders`, and `themes`) and exits non-zero if any validation error is found.
"""

from __future__ import annotations

import sys
from pathlib import Path

from lib.characters import validate_characters


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent

    char_report = validate_characters(repo_root)

    for warn in char_report.warnings:
        print(f"WARN:  {warn}", file=sys.stderr)

    for err in char_report.errors:
        print(f"ERROR: {err}", file=sys.stderr)

    if char_report.errors:
        print(
            f"\nValidation FAILED with {len(char_report.errors)} error(s) "
            f"and {len(char_report.warnings)} warning(s).",
            file=sys.stderr,
        )
        return 1

    print(
        f"Validation OK: {len(char_report.characters)} character(s), "
        f"{len(char_report.universes)} universe(s), "
        f"{len(char_report.warnings)} warning(s)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
