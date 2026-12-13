# Contributing to raycast-zh

Thank you for helping improve Simplified Chinese localization for Raycast on macOS.

## Strict Repository Rules

Before opening a pull request, make sure your changes follow every rule below:

1. **Never commit proprietary Raycast files**: No `.app`, `.dmg`, `.zip`, `.node`, `.dylib`, `.framework`, `.provisionprofile`, or Raycast's original minified JS bundles.
2. **Never commit personal or machine-specific information**: No `/Users/<name>` paths, Apple Developer certificate names, Team IDs, personal emails, or tokens.
3. **Keep dictionaries clean and sorted**: Sort keys alphabetically inside `locales/zh-CN/static.json` so diffs remain minimal and easy to review.

## Adding or Refining Translations

All localization data lives under `locales/zh-CN/`:

- `static.json`:
  - `core`: High-confidence UI strings applied broadly across frontend views and core backend properties.
  - `extended`: Additional UI strings applied to standard frontend views and conservative backend properties (`title`, `label`, `placeholder`, `subtitle`).
- `templates.json`:
  - Template-literal quasi mappings (`{"from": [...], "to": [...]}`). The `to` array must have the exact same length as `from` so embedded JS expressions keep their original evaluation order.
- `overrides.json`:
  - File-prefix overrides for polysemous English strings whose meaning depends on context (for example, `Light` / `Medium` / `Dark` inside `emoji-picker-settings-view-`).
- `manifest.json`:
  - Lists `supportedVersions`, whitelisted UI properties, skipped third-party bundle prefixes, and dictionary stats.

### Translation Guidelines

- Keep product names, model names, keyboard glyphs, and `@mentions` in English.
- Preserve leading/trailing whitespace and format placeholders (`%s`, `%d`, `{0}`, etc.) verbatim.
- Avoid translating short ambiguous words (`Go`, `Mono`, `Hyper`, `Streaming`) globally unless scoped via `overrides.json`.

## Adapting a New Raycast Version

1. Test the existing dictionary safely with zero disk changes:
   ```bash
   ./bin/raycast-zh patch --allow-unsupported-version --dry-run
   ```
2. Add missing UI strings to `locales/zh-CN/static.json` or `templates.json`.
3. Update `supportedVersions` and `stats` in `locales/zh-CN/manifest.json`.
4. Verify on an isolated copy (`--output "$HOME/Applications/Raycast-ZH.app"`) before submitting your PR.

## Required Checks Before Opening a PR

Run both checks from the repository root and confirm they exit with code `0`:

```bash
python3 -m unittest discover -s tests -v
python3 scripts/audit_repo.py
```
