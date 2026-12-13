<p align="center">
  <a href="https://github.com/JosssphZhou/raycast-zh/releases/tag/v0.1.0"><img src="docs/images/hero.svg" width="100%" alt="raycast-zh translates Clipboard History to 剪贴板历史"></a>
</p>

<p align="center"><a href="https://github.com/JosssphZhou/raycast-zh/releases/download/v0.1.0/raycast-zh-demo.mp4"><strong>▶ Download the demo (22 seconds, MP4)</strong></a></p>

<h3 align="center">Copy this prompt and send it to your coding agent</h3>

```text
Use https://github.com/JosssphZhou/raycast-zh to make a separate Chinese copy of Raycast. Keep the original.
```

<p align="center"><sub>For Raycast 2.16.2.0 on Apple silicon. Export your settings and quit Raycast first.</sub></p>

<!-- badges:start -->
<p align="center">
  <a href="https://github.com/JosssphZhou/raycast-zh/stargazers"><img src="https://img.shields.io/github/stars/JosssphZhou/raycast-zh" alt="GitHub stars"></a>
  <a href="https://github.com/JosssphZhou/raycast-zh/releases/tag/v0.1.0"><img src="https://img.shields.io/badge/raycast--zh-0.1.0-blue" alt="raycast-zh 0.1.0"></a>
  <img src="https://img.shields.io/badge/platform-macOS-lightgrey" alt="macOS">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT"></a>
</p>
<!-- badges:end -->

<p align="center">
  English | <a href="README.zh-CN.md">简体中文</a>
</p>

<p align="center">
  <strong>If raycast-zh helps you, click ★ Star to support the project.</strong>
</p>

## What raycast-zh is

raycast-zh is an unofficial, open-source Simplified Chinese patch for Raycast on macOS. It translates search, commands, settings, and the extension store locally on your Mac. You supply the official app.

## Why raycast-zh

<p align="center">
  <img src="docs/images/files.svg" width="32%" alt="Search Files → 搜索文件">
  <img src="docs/images/windows.svg" width="32%" alt="Window Management → 窗口管理">
  <img src="docs/images/snippets.svg" width="32%" alt="Create Snippet → 创建文本片段">
</p>

- **Preview the translations.** Use `--dry-run` to see how many strings match the dictionary before you change anything.
- **Keep the original app.** Create a separate Chinese copy with its own bundle ID, or patch in place with a backup.
- **Check extension sign-in links.** The patcher checks all four Raycast URL schemes before patching and again after signing.

## How to use

### Install raycast-zh on your Mac

1. **Export your settings.** Run **Export Settings & Data** in Raycast. A locally signed copy can lose access to the original Keychain items and encrypted data. Quit Raycast.
2. **Preview the patch.** Ask your coding agent to follow the prompt above, or run these commands in Terminal.

   ```bash
   git clone https://github.com/JosssphZhou/raycast-zh.git && cd raycast-zh
   ./bin/raycast-zh check
   ./bin/raycast-zh patch --dry-run
   ```

   Check for version `2.16.2.0`, a valid signature, and all four URL schemes.
3. **Create a separate copy.** Run this command from the repository directory. It leaves `/Applications/Raycast.app` in place.

   ```bash
   ./bin/raycast-zh patch \
     --app /Applications/Raycast.app \
     --output "$HOME/Applications/Raycast-ZH.app" \
     --bundle-id local.raycast-zh.app \
     --profile-dir "$HOME/Library/Application Support/raycast-zh/profile" \
     --disable-updater
   ```

   Launch the copy with the prepared home directory. Run **导入设置与数据** to import your settings.

   ```bash
   HOME="$HOME/Library/Application Support/raycast-zh/profile" "$HOME/Applications/Raycast-ZH.app/Contents/MacOS/Raycast"
   ```

<details>
<summary>Requirements, signing, and updates</summary>

| | Requirement |
| --- | --- |
| Mac | Apple silicon, macOS 26 or 27 |
| Raycast | Official version 2.16.2.0 in `/Applications` |
| Tools | Git, Python 3.9 or later, Node.js, and Xcode Command Line Tools |

The patcher uses Acorn to edit interface strings and checks the JavaScript structure and syntax. It signs nested components first and verifies the app before installing it. Signing defaults to ad hoc. Use `--sign auto` to look for a local certificate, or pass a signing identity with `--sign`.

Local signing replaces the vendor signature. Apple notarization and vendor-only permissions do not carry over. Cloud Sync and weather features may be unavailable. Some native menus remain in English.

`--profile-dir` prepares a home directory and links your user Applications folder when available. Launch with the `HOME` command above each time to use that directory. The copy has updates disabled. After updating the original, check version support before rebuilding the copy.

</details>

<details>
<summary>Patch in place and restore the original</summary>

Choose this option instead of the separate copy only if you want to replace `/Applications/Raycast.app`. Export your settings and quit Raycast first. The installer backs up the original app before replacing it.

```bash
./scripts/install.sh
```

Before updating Raycast, quit the patched app. If `check` shows a complete backup, verify and restore it.

```bash
./bin/raycast-zh restore --dry-run && ./bin/raycast-zh restore
```

Restoring verifies the backup’s main executable and signature. It restores the app bundle only. Keep your settings export.

</details>

<details>
<summary>Browser sign-in opens the wrong app or never returns to Raycast</summary>

Extensions such as GitHub and Linear use URL callbacks to return from the browser. Check the app you actually launch. For the separate copy above, run both checks.

```bash
./bin/raycast-zh check --app "$HOME/Applications/Raycast-ZH.app"
./bin/raycast-zh check --app /Applications/Raycast.app
```

Look for `raycast`, `raycast-x`, `com.raycast`, and `com.raycast-x`.

**Separate copy.** If the copy lacks a scheme, quit it. Confirm that the official source has all four schemes. Rebuild from that source. Keep your original `--output`, `--bundle-id`, `--profile-dir`, `--disable-updater`, and any custom `--sign` option. This replaces only the copy. The copy has no in-place backup. Never omit `--output` or use `restore` to repair it.

```bash
./bin/raycast-zh patch \
  --app /Applications/Raycast.app \
  --output "$HOME/Applications/Raycast-ZH.app" \
  --bundle-id local.raycast-zh.app \
  --profile-dir "$HOME/Library/Application Support/raycast-zh/profile" \
  --disable-updater \
  --force
```

**In-place installation only.** If the patched original lacks a scheme, quit it. Only if `check` shows a complete original backup, run `./bin/raycast-zh patch --app /Applications/Raycast.app --force` to rebuild from it. Keep any custom `--app`, `--sign` (patch only), and `--backup-dir` options. To return to the official app, follow the restore instructions above. Without a complete backup or an intact source, reinstall official Raycast first.

If all four schemes are present, refresh the registration for the intended app. For an in-place installation, replace the path below with `/Applications/Raycast.app`.

```bash
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$HOME/Applications/Raycast-ZH.app"
```

Keep only the intended app running and retry sign-in in a regular browser tab. macOS may route a link to another registered copy.

</details>

- [Release notes](https://github.com/JosssphZhou/raycast-zh/releases) and [translation dictionaries](locales/zh-CN)

## Community

- **Questions and ideas.** Join [GitHub Discussions](https://github.com/JosssphZhou/raycast-zh/discussions).
- **Bugs and requests.** Open a [GitHub issue](https://github.com/JosssphZhou/raycast-zh/issues). Remove personal paths and signing details from reports.
- **Contribute translations or code.** Read [CONTRIBUTING.md](CONTRIBUTING.md).

<br>

<p align="center"><img src="docs/images/mark.svg" width="40" height="40" alt="raycast-zh"></p>

<p align="center"><sub>Copyright (c) 2026 raycast-zh contributors. Released under the <a href="LICENSE">MIT License</a>. Unaffiliated with Raycast. See <a href="THIRD_PARTY_NOTICES.md">third-party notices and disclaimer</a>.</sub></p>
