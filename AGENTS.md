# Boxxy Store — Agents & Architecture

`boxxy-store` is the official community content repository and static registry for **Boxxy Terminal** (`boxxy.dev/store/`). It hosts curated community packages submitted via Pull Requests and compiles them in CI into a static JSON catalog and SHA-256-verified downloadable bundles (`.tar.gz` and `.zip`) consumed by `boxxy-website` and Boxxy Terminal's native 1-click in-app **Boxxy Store** browser (`crates/boxxy_store`).

## Repository Layout

```text
boxxy-store/
├── characters/                  # Active: Characters v2 packages (`<slug>/`)
│   └── universes.toml           # Store-only universe catalog (NEVER shipped to Boxxy Terminal)
├── skills/                      # Active: Skills v2 packages (`<slug>/`)
├── shaders/                     # Planned: GLSL terminal shaders
├── themes/                      # Active: Themes v2 packages (`<slug>/`)
├── scripts/
│   ├── validate.py              # CLI entrypoint: runs all category validators
│   ├── build_index.py           # CLI entrypoint: validates & builds `dist/` registry + bundles
│   └── lib/
│       ├── image_info.py        # Pure-stdlib PNG/WebP/JPEG magic-byte & dimension parser
│       ├── characters.py        # Characters v2 validator + deterministic bundle/JSON builder
│       ├── themes.py            # Themes v2 validator + deterministic bundle/JSON builder
│       └── skills.py            # Skills v2 validator + deterministic bundle/JSON builder
├── .github/workflows/
│   ├── validate-pr.yml          # Runs `validate.py` + `build_index.py` on PRs & pushes
│   └── publish.yml              # Deploys `dist/` to GitHub Pages on push to `main`
└── DEV/                         # Gitignored local planning docs & scratchpads
```

## Characters v2 Store Contract

Every character under `characters/<slug>/` follows Boxxy Terminal's **Characters v2** format with stricter Store CI guarantees:

- **Required files:** `manifest.toml` (`schema_version = 2`), `CHARACTER.toml` (stable globally unique UUIDv4 `id`), square `avatar` (`256×256` PNG/WebP, `<= 512 KiB`), and widescreen `portrait` (`768×432` 16:9 WebP, `<= 1 MiB`).
- **Strict file allowlist:** Only `manifest.toml`, `CHARACTER.toml`, declared image assets, and an optional `LICENSE` file are permitted. No `custom.toml`, `custom_avatar.*`, `custom_portrait.*`, scripts, symlinks, subdirectories, or hidden files.
- **Reserved slugs & built-in UUIDs:** `inco-gnito`, `niko-una`, `levi-kujo`, and `kuro` (along with the three bundled character UUIDs `00000001-0000-4000-8000-000000000001`..`0003`) are reserved by Boxxy Terminal and rejected by CI.
- **Universes:**
  - Each character may declare an optional human-readable `[package].universe` in `manifest.toml` (e.g., `"Boxxy Originals"`). This travels with the character so Boxxy Terminal remains 100% self-contained offline.
  - `characters/universes.toml` is a **store-only** registry used by CI to prevent duplicate/misspelled universe names and by `build_index.py` to populate `universes` metadata in `dist/v1/characters.json`. It is never packaged into character bundles or read by Boxxy Terminal.

## Tooling & Build Output

- **Zero third-party dependencies:** All scripts under `scripts/` strictly use the **Python 3.11+ standard library** (`tomllib`, `tarfile`, `zipfile`, `hashlib`, `struct`, etc.) so CI and local checks require no `pip install`.
- **Commands:**
  ```bash
  python3 scripts/validate.py
  python3 scripts/build_index.py
  ```
- **Generated `dist/` layout (gitignored, published to GitHub Pages):**
  - `dist/v1/store.json` — top-level category manifest and counts.
  - `dist/v1/characters.json` — character catalog, active universes, asset URLs, and bundle SHA-256 checksums.
  - `dist/v1/themes.json` — Themes v2 catalog with all 18 resolved `#rrggbb` color tokens, preview dots, and bundle SHA-256 checksums.
  - `dist/v1/skills.json` — Skills v2 catalog with categories, triggers, instructions preview, line/byte counts, and bundle SHA-256 checksums.
  - `dist/assets/characters/<slug>/` — copied avatar/portrait files for direct CDN serving.
  - `dist/bundles/characters/<slug>-<version>-<package_sha256[:8]>.{tar.gz,zip}` — deterministic, content-addressed archives containing `<slug>/...` ready to extract into `<config_dir>/boxxyclaw/characters/` without CDN cache collisions across metadata-only updates.
  - `dist/bundles/themes/<slug>-<version>-<package_sha256[:8]>.{tar.gz,zip}` — deterministic, content-addressed archives containing `<slug>/{manifest.toml,THEME.toml[,LICENSE]}` ready to extract into `<config_dir>/themes/`.
  - `dist/bundles/skills/<slug>-<version>-<package_sha256[:8]>.{tar.gz,zip}` — deterministic, content-addressed archives containing `<slug>/{manifest.toml,SKILL.md[,LICENSE]}` ready to extract into `<config_dir>/boxxyclaw/skills/`.

## Themes v2 Store Contract

Every theme under `themes/<slug>/` follows Boxxy Terminal's **Themes v2** format:

- **Required files:** `manifest.toml` (`schema_version = 2`), `THEME.toml` (stable globally unique UUIDv4 `id`, `name`, `mode` in `{"light", "dark"}`, and `[colors]` with all 5 required `#RRGGBB` tokens).
- **Strict file allowlist:** Only `manifest.toml`, `THEME.toml`, and an optional `LICENSE` file are permitted. No `custom.toml`, scripts, symlinks, subdirectories, or hidden files.
- **Reserved slugs:** `boxxy-dark` and `boxxy-light` are reserved by Boxxy Terminal and rejected by CI.
- **Zero-image live previews:** `build_themes_dist` resolves all 18 `#rrggbb` tokens using Boxxy's WCAG fallback chain so both `boxxy-website` and Boxxy Terminal's native Store UI render instant live mini-UI previews without raster downloads.

## Skills v2 Store Contract

Every skill under `skills/<slug>/` follows Boxxy Terminal's **Skills v2** format:

- **Required files:** `manifest.toml` (`schema_version = 2`, stable globally unique UUIDv4 `[package].id`, SemVer `version`, `authors`, `description`, `license`, `category`, `tags`), `SKILL.md` (UTF-8 Markdown `<= 128 KiB` with YAML frontmatter ending within the first `4 KiB` declaring `name`, `description`, optional `triggers`, and optional `pinned`).
- **Strict file allowlist:** Only `manifest.toml`, `SKILL.md`, and an optional `LICENSE` file are permitted. No executable scripts, binaries, symlinks, subdirectories, or hidden files.
- **Reserved slugs:** `boxxy-theme-creator`, `boxxy-shader-creator`, `boxxy-character-creator`, and `boxxy-self-dev` are reserved by Boxxy Terminal and rejected by CI.
- **Zero-dependency frontmatter validation:** `scripts/lib/skills.py` parses `SKILL.md` YAML frontmatter with Python 3.11+ stdlib only, emitting `instructions_preview`, `triggers`, `category`, and standardized update metadata (`package_sha256`, `file_sha256`, `change_summary`) into `dist/v1/skills.json`.

## Extending to New Categories

When opening `skills/`, `shaders/`, or `themes/`:
1. Add a dedicated module under `scripts/lib/<category>.py` implementing `validate_<category>` and `build_<category>_dist`.
2. Emit the standardized package update metadata on every item in `v1/<category>.json` (`slug`, `id`, `display_name`, `version`, `package_sha256`, `updated_at`, optional `min_boxxy_version`, optional `change_summary` from `git log -1 --pretty=%s`, and `download { tar_gz_url, tar_gz_sha256, tar_gz_size, uncompressed_size, file_sha256 }`) so Boxxy Terminal's `boxxy-asset-updater` factory can check and update all Store categories uniformly.
3. Wire it into `scripts/validate.py` and `scripts/build_index.py` (updating its `status` from `"coming_soon"` to `"active"` in `v1/store.json` and emitting `v1/<category>.json`).
4. Document submission rules in `CONTRIBUTING.md` and update this `AGENTS.md`.

## Development Protocol

- **Git (CRITICAL):** NEVER automatically commit or push changes. Git operations are performed manually by the user only.
- **Local verification:** Always run `python3 scripts/validate.py && python3 scripts/build_index.py` after modifying scripts, `universes.toml`, or any package under `characters/`.
- **Keep `DEV/` local:** Planning docs and scratchpads live in `DEV/` (gitignored).
