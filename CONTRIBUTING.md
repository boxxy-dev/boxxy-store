# Contributing to Boxxy Store

Thank you for sharing your creations with the Boxxy community!

Currently, **Characters** and **Themes** are open for submissions. **Skills** and **Shaders** will open in upcoming phases.

---

## Submitting a Character

Every character lives in its own lowercase kebab-case folder under `characters/<slug>/` and follows Boxxy's **Characters v2** format:

```text
characters/<slug>/
├── manifest.toml     # Required: package metadata, credits, assets & accent color
├── CHARACTER.toml    # Required: stable UUIDv4, display name, duties, personality & greetings
├── avatar.png        # Required: 256×256 (1:1) PNG or WebP (<= 512 KiB)
└── portrait.webp     # Required: 768×432 (16:9) WebP (<= 1 MiB)
```

### 1. Choose a Slug & Stable UUID

- **Slug:** Lowercase kebab-case (`a-z`, `0-9`, `-`), max 48 characters (e.g., `sora-dev`). Reserved slugs (`inco-gnito`, `niko-una`, `levi-kujo`, `kuro`) cannot be used.
- **UUID:** Generate a fresh UUIDv4 (`uuidgen` or `python3 -c "import uuid; print(uuid.uuid4())"`) for `CHARACTER.toml`'s `id`. Never change it after publishing.

### 2. Write `manifest.toml`

```toml
schema_version = 2

[package]
version = "1.0.0"
authors = ["your-github-handle"]
description = "Concise one-line summary (max 160 chars)."
license = "CC-BY-4.0"
universe = "Boxxy Originals"          # optional; must match an entry in characters/universes.toml
homepage = "https://example.com"      # optional (https:// only)
tags = ["rust", "linux", "mentor"]    # 1 to 6 lowercase kebab-case tags
min_boxxy_version = "0.1.0"           # optional

[assets]
avatar = "avatar.png"
portrait = "portrait.webp"

[theme]
accent_color = "#4E9A06"
```

### 3. Write `CHARACTER.toml`

```toml
# Stable identity — do not change once published
id = "550e8400-e29b-41d4-a716-446655440000"

display_name = "Sora"
color = "#4E9A06"
duties = "Systems & Kernel Mentor"
personality = """
Calm, encouraging, and technically exact. Explain root causes briefly before proposing fixes, and keep code blocks clean."""

greetings = [
  "Terminal is ready. What are we building today?",
  "Show me the failing trace whenever you're ready.",
]
```

### 4. Prepare Artwork

- **Avatar (`avatar.png`):** `256 × 256 px` (`1:1`), PNG or WebP, max `512 KiB`.
- **Portrait (`portrait.webp`):** `768 × 432 px` (`16:9`), WebP, max `1 MiB`.
  - Keep the character's face and eyes within the central `70%` horizontal / `75%` vertical safe area so UI badges in the corners never cover them.
- Tip: You can also enable the **Boxxy Character Creator** skill inside Boxxy Terminal to crop artwork to exact v2 dimensions automatically.

### 5. Universes (Optional)

If your character belongs to a franchise, anime, game, or original group, set `universe = "<Name>"` in `manifest.toml` matching a canonical `name` in [`characters/universes.toml`](./characters/universes.toml). If your universe isn't listed yet, add a new `[slug]` section to `characters/universes.toml` in the same PR.

### 6. Validate Locally Before Opening a PR

```bash
python3 scripts/validate.py
```

### Rules & Safety

- Only `manifest.toml`, `CHARACTER.toml`, declared image assets, and an optional `LICENSE` file are allowed inside `characters/<slug>/`.
- Do **not** commit `custom.toml`, `custom_avatar.*`, `custom_portrait.*`, scripts, symlinks, or hidden files.
- Ensure you have the right to distribute the artwork and declare an accurate `license` in `manifest.toml`.

---

## Submitting a Theme

Every theme lives in its own lowercase kebab-case folder under `themes/<slug>/` and follows Boxxy's **Themes v2** format:

```text
themes/<slug>/
├── manifest.toml     # Required: package metadata, version, credits, tags & optional pairing
├── THEME.toml        # Required: stable UUIDv4, display name, mode & [colors]
└── LICENSE           # Optional: license text
```

### 1. Choose a Slug & Stable UUID

- **Slug:** Lowercase kebab-case (`a-z`, `0-9`, `-`), max 48 characters (e.g., `yaru-dark`, `breeze-light`). Reserved slugs (`boxxy-dark`, `boxxy-light`) cannot be used.
- **UUID:** Generate a fresh UUIDv4 (`uuidgen` or `python3 -c "import uuid; print(uuid.uuid4())"`) for `THEME.toml`'s `id`. Never change it after publishing.

### 2. Write `manifest.toml`

```toml
schema_version = 2

[package]
version = "1.0.0"
authors = ["your-github-handle"]
description = "Concise one-line summary (max 160 chars)."
license = "MIT"
homepage = "https://example.com"        # optional (https:// only)
tags = ["dark", "linux", "blue"]        # 1 to 6 lowercase kebab-case tags
min_boxxy_version = "0.1.0"             # optional

[pairing]                               # optional
recommended_palette = "Dracula"         # optional terminal ANSI palette hint
```

### 3. Write `THEME.toml`

```toml
# Stable identity — do not change once published
id = "550e8400-e29b-41d4-a716-446655440000"
name = "My Theme"
mode = "dark"                           # Required: "dark" or "light"

[colors]
# Required (5 fields — strict #RRGGBB hex)
window_bg = "#202326"
window_fg = "#fcfcfc"
accent    = "#3daee9"
secondary = "#9b59b6"
highlight = "#fdbc4b"

# Optional (13 fields — auto-derived by Boxxy's fallback chain if omitted)
sidebar_bg   = "#141618"
sidebar_fg   = "#fcfcfc"
card_bg      = "#292c30"
card_fg      = "#fcfcfc"
headerbar_bg = "#292c30"
headerbar_fg = "#fcfcfc"
popover_bg   = "#141618"
popover_fg   = "#fcfcfc"
accent_fg    = "#141618"
secondary_fg = "#fcfcfc"
highlight_fg = "#141618"
ink_border   = "#0b0c0e"
shadow       = "#08090a"
```

### 4. Validate Locally Before Opening a PR

```bash
python3 scripts/validate.py
```

### Theme Rules & Safety

- Only `manifest.toml`, `THEME.toml`, and an optional `LICENSE` file are allowed inside `themes/<slug>/`.
- Do **not** commit `custom.toml`, scripts, symlinks, subdirectories, or hidden files.
- Every color must be a strict 6-digit `#RRGGBB` hex string (no alpha channels or CSS expressions).
