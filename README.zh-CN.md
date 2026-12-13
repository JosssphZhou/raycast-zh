<p align="center">
  <a href="https://github.com/JosssphZhou/raycast-zh/releases/tag/v0.1.0"><img src="docs/images/hero.svg" width="100%" alt="raycast-zh 将 Clipboard History 显示为剪贴板历史"></a>
</p>

<p align="center"><a href="https://github.com/JosssphZhou/raycast-zh/releases/download/v0.1.0/raycast-zh-demo.mp4"><strong>▶ 下载演示视频（22 秒，MP4）</strong></a></p>

<h3 align="center">复制这段话，发给你的编码智能体</h3>

```text
用 https://github.com/JosssphZhou/raycast-zh 创建独立的 Raycast 中文副本，保留官方原版。
```

<p align="center"><sub>适用于 Apple 芯片 Mac 上的 Raycast 2.16.2.0。请先导出设置并退出 Raycast。</sub></p>

<!-- badges:start -->
<p align="center">
  <a href="https://github.com/JosssphZhou/raycast-zh/stargazers"><img src="https://img.shields.io/github/stars/JosssphZhou/raycast-zh" alt="GitHub stars"></a>
  <a href="https://github.com/JosssphZhou/raycast-zh/releases/tag/v0.1.0"><img src="https://img.shields.io/badge/raycast--zh-0.1.0-blue" alt="raycast-zh 0.1.0"></a>
  <img src="https://img.shields.io/badge/platform-macOS-lightgrey" alt="macOS">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT"></a>
</p>
<!-- badges:end -->

<p align="center">
  <a href="README.md">English</a> | 简体中文
</p>

<p align="center">
  <strong>如果 raycast-zh 对你有帮助，请点击 ★ Star 支持这个项目。</strong>
</p>

## raycast-zh 是什么

raycast-zh 是一款非官方的开源简体中文补丁。它在你的 Mac 上为已安装的 Raycast 汉化搜索、命令、设置和扩展商店等界面。仓库只提供补丁工具和词典，需自备官方应用。

## 为什么用 raycast-zh

<p align="center">
  <img src="docs/images/files.svg" width="32%" alt="Search Files → 搜索文件">
  <img src="docs/images/windows.svg" width="32%" alt="Window Management → 窗口管理">
  <img src="docs/images/snippets.svg" width="32%" alt="Create Snippet → 创建文本片段">
</p>

- **先看能翻译多少。** 预览命令会列出匹配的界面文字数量和涉及的文件数，应用保持原样。
- **保留官方原版。** 可以另建一个有独立应用标识的中文副本，也可以先备份再原位汉化。
- **检查扩展登录回调。** 工具在汉化前和重签后逐项核对 Raycast 的四个网址协议，缺少任一项就停止安装。

## 怎么用

### 在 Mac 上安装 raycast-zh

1. **导出设置。** 在 Raycast 里运行 **Export Settings & Data**，保存导出文件后退出应用。本地重签后，中文副本可能无法读取原有钥匙串项目和加密数据。
2. **预览汉化结果。** 把上面的安装提示发给编码智能体，或在终端运行以下命令。

   ```bash
   git clone https://github.com/JosssphZhou/raycast-zh.git && cd raycast-zh
   ./bin/raycast-zh check
   ./bin/raycast-zh patch --dry-run
   ```

   确认版本为 `2.16.2.0`、签名有效、四个协议齐全。
3. **生成独立副本。** 在仓库目录运行以下命令，保留 `/Applications/Raycast.app` 原版。

   ```bash
   ./bin/raycast-zh patch \
     --app /Applications/Raycast.app \
     --output "$HOME/Applications/Raycast-ZH.app" \
     --bundle-id local.raycast-zh.app \
     --profile-dir "$HOME/Library/Application Support/raycast-zh/profile" \
     --disable-updater
   ```

   用以下命令启动中文副本，再运行**导入设置与数据**。

   ```bash
   HOME="$HOME/Library/Application Support/raycast-zh/profile" "$HOME/Applications/Raycast-ZH.app/Contents/MacOS/Raycast"
   ```

<details>
<summary>环境要求、签名与更新</summary>

| 项目 | 要求 |
| --- | --- |
| Mac | Apple 芯片，macOS 26 或 27 |
| Raycast | 安装在 `/Applications` 的官方 2.16.2.0 版 |
| 工具 | Git、Python 3.9 或更高版本、Node.js 和 Xcode 命令行工具 |

工具用 Acorn 解析并替换界面文字，核对 JavaScript 结构和语法，再从内到外为各组件签名，验证通过后才安装。默认使用临时签名，无需开发者证书。可用 `--sign auto` 自动查找本地证书，也可用 `--sign` 指定签名身份。

本地签名会替换官方签名，无法沿用原版的 Apple 公证和厂商专属权限。云同步和天气功能可能不可用，部分系统菜单仍显示英文。

`--profile-dir` 会准备独立的主目录，并在用户应用目录存在时为它创建符号链接。每次都用上面的 `HOME` 命令启动，才能使用该目录。副本已关闭自动更新。升级原版后，请先确认补丁支持新版本，再重建副本。

</details>

<details>
<summary>原位汉化与恢复原版</summary>

只有希望替换 `/Applications/Raycast.app` 时，才改用这个方案。先导出设置并退出 Raycast。安装脚本会备份原版，再替换应用。

```bash
./scripts/install.sh
```

升级 Raycast 前，先退出汉化版。确认 `check` 显示备份完整后，运行以下命令验证备份并恢复原版。

```bash
./bin/raycast-zh restore --dry-run && ./bin/raycast-zh restore
```

恢复时会校验备份的主程序和签名。备份仅包含应用本身，请另行保管导出的设置。

</details>

<details>
<summary>浏览器授权后打开了错误的副本，或无法返回 Raycast</summary>

GitHub、Linear 等扩展通过网址协议从浏览器跳回应用。请检查实际启动的应用。如果按上文生成了独立副本，分别检查副本和原版。

```bash
./bin/raycast-zh check --app "$HOME/Applications/Raycast-ZH.app"
./bin/raycast-zh check --app /Applications/Raycast.app
```

确认输出包含 `raycast`、`raycast-x`、`com.raycast` 和 `com.raycast-x`。

**独立副本。** 如果副本缺少协议，先退出副本，确认官方原版的四个协议齐全。从该原版重建，保留原有的 `--output`、`--bundle-id`、`--profile-dir`、`--disable-updater` 和自定义签名选项 `--sign`（如有）。这样只会替换副本。独立副本没有原位备份，切勿省略 `--output` 或用 `restore` 修复副本。

```bash
./bin/raycast-zh patch \
  --app /Applications/Raycast.app \
  --output "$HOME/Applications/Raycast-ZH.app" \
  --bundle-id local.raycast-zh.app \
  --profile-dir "$HOME/Library/Application Support/raycast-zh/profile" \
  --disable-updater \
  --force
```

**仅限原位汉化。** 如果原位汉化的应用缺少协议，请先退出应用。只有在 `check` 显示原版备份完整时，才可运行 `./bin/raycast-zh patch --app /Applications/Raycast.app --force` 从备份重建。如用过自定义参数，请保留原有的 `--app`、`--sign`（仅限汉化）和 `--backup-dir`。要恢复官方原版，请按上面的恢复步骤操作。如果没有完整备份或可用的原版，请先重新安装官方应用。

如果四个协议齐全，请为目标应用刷新系统注册。原位安装时，将下面的路径替换为 `/Applications/Raycast.app`。

```bash
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$HOME/Applications/Raycast-ZH.app"
```

只运行目标应用，在普通浏览器标签页重新授权。多份应用注册同一协议时，macOS 仍可能打开其他副本。

</details>

- [版本说明](https://github.com/JosssphZhou/raycast-zh/releases)与[汉化词典](locales/zh-CN)

## 社区

- **提问与交流。** 欢迎加入 [GitHub Discussions](https://github.com/JosssphZhou/raycast-zh/discussions)。
- **反馈问题与建议。** 请在 [GitHub Issues](https://github.com/JosssphZhou/raycast-zh/issues) 提交，先去掉个人路径和签名信息。
- **贡献翻译或代码。** 请先阅读 [CONTRIBUTING.md](CONTRIBUTING.md)。

<br>

<p align="center"><img src="docs/images/mark.svg" width="40" height="40" alt="raycast-zh"></p>

<p align="center"><sub>Copyright (c) 2026 raycast-zh contributors. 本项目基于 <a href="LICENSE">MIT 许可证</a>开源，与 Raycast 官方无关联。详见<a href="THIRD_PARTY_NOTICES.md">第三方声明与免责声明</a>。</sub></p>
