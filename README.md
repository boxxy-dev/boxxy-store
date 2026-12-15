# Boxxy Store

Official community store repository for [Boxxy Terminal](https://boxxy.dev), powering **`boxxy.dev/store/`** and future 1-click installs inside Boxxy.

## Categories

| Category | Directory | Status |
|---|---|---|
| **Characters** | [`characters/`](./characters/) | Active (Characters v2) |
| **Themes** | [`themes/`](./themes/) | Active (Themes v2) |
| **Skills** | [`skills/`](./skills/) | Active (Skills v2) |
| **Shaders** | [`shaders/`](./shaders/) | Coming Soon |

## How It Works

1. Community creators submit packages via Pull Request into the appropriate category folder (e.g. `characters/<slug>/`, `themes/<slug>/`, or `skills/<slug>/`).
2. GitHub Actions validates schemas, asset dimensions, UUID uniqueness, and safety rules on every PR.
3. On merge to `main`, CI builds a static JSON registry (`v1/store.json`, `v1/characters.json`, `v1/themes.json`, `v1/skills.json`) plus SHA-256-verified `.tar.gz` and `.zip` bundles and publishes them for `boxxy.dev/store/` and Boxxy Terminal.

## Local Validation & Build

Requires Python 3.11+ (standard library only, no third-party packages needed):

```bash
# Validate all store packages
python3 scripts/validate.py

# Validate and build dist/ (registry JSON, copied assets, and downloadable bundles)
python3 scripts/build_index.py
```

## Contributing

See [CONTRIBUTING.md](./CONTRIBUTING.md) for package requirements, asset dimensions, and submission guidelines.

## License

Store tooling and scripts are licensed under the [MIT License](./LICENSE). Each community package declares its own license in its `manifest.toml`.
