"""Isolated end-to-end and boundary tests for raycast-zh CLI, AST patcher, backup/restore, and inside-out re-signing."""

from __future__ import annotations

import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CLI_BIN = REPO_ROOT / "bin" / "raycast-zh"
LOCALE_DIR = REPO_ROOT / "locales" / "zh-CN"

sys.path.insert(0, str(REPO_ROOT / "scripts"))
from core import RaycastPatchError, resign_app_inside_out, resolve_sign_plan, sha256_file  # noqa: E402

INSTALL_SCRIPT = REPO_ROOT / "scripts" / "install.sh"
EXPECTED_URL_SCHEMES = ["raycast", "raycast-x", "com.raycast", "com.raycast-x"]


def _copy_clean_macho(dest: Path) -> None:
    """Copy a tiny macOS Mach-O executable without SIP restricted flags so codesign can sign it in tmp_path."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile("/usr/bin/true", dest)
    os.chmod(dest, 0o755)


def _write_plist(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps(payload))


def _codesign_fixture(target: Path, entitlements: dict | None = None, scratch: Path | None = None) -> None:
    cmd = ["/usr/bin/codesign", "--force", "--sign", "-", "--options", "runtime"]
    if entitlements and scratch is not None:
        ent_path = scratch / f"fixture-ent-{abs(hash(str(target)))}.plist"
        _write_plist(ent_path, entitlements)
        cmd += ["--entitlements", str(ent_path)]
    cmd.append(str(target))
    subprocess.run(cmd, check=True, capture_output=True, text=True)


def _build_synthetic_raycast_app(
    parent_dir: Path,
    *,
    version: str = "2.16.2.0",
    url_schemes: list[str] | None = None,
    omit_url_types: bool = False,
) -> Path:
    """Create a realistic miniature Raycast.app bundle with nested Mach-O binaries, frameworks, XPCs, and ESM resources."""
    app = parent_dir / "Raycast.app"
    contents = app / "Contents"
    res_bundle = contents / "Resources" / "macos-app_RaycastDesktopApp.bundle" / "Contents" / "Resources"

    info_payload: dict = {
        "CFBundleExecutable": "Raycast",
        "CFBundleIdentifier": "com.raycast.macos",
        "CFBundleName": "Raycast",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": version,
        "CFBundleVersion": "0",
        "CFBundleDocumentTypes": [{"CFBundleTypeName": "Raycast Config"}],
        "NSServices": [{"NSMenuItem": {"default": "Search in Raycast"}}],
    }
    if not omit_url_types:
        schemes = EXPECTED_URL_SCHEMES if url_schemes is None else list(url_schemes)
        info_payload["CFBundleURLTypes"] = [
            {
                "CFBundleURLName": "com.raycast.macos",
                "CFBundleURLSchemes": schemes,
            }
        ]

    _write_plist(contents / "Info.plist", info_payload)
    _copy_clean_macho(contents / "MacOS" / "Raycast")
    (contents / "embedded.provisionprofile").write_bytes(b"synthetic-vendor-profile")

    # Nested Mach-O targets mirroring real Raycast 2.16.2.0 layout (deepest -> shallowest)
    backend_dir = res_bundle / "backend"
    _copy_clean_macho(backend_dir / "darwin-arm64.node")
    _copy_clean_macho(backend_dir / "Raycast Content Indexer")
    _copy_clean_macho(contents / "Resources" / "ripgrep" / "rg")
    _copy_clean_macho(contents / "Resources" / "Updater")
    _copy_clean_macho(contents / "Resources" / "UpdaterDaemon")
    _copy_clean_macho(contents / "Frameworks" / "libraycast_host.dylib")

    # LaunchAgents / LaunchDaemons for --disable-updater verification
    (contents / "Library" / "LaunchAgents").mkdir(parents=True, exist_ok=True)
    (contents / "Library" / "LaunchAgents" / "com.raycast.updater.plist").write_text("{}", encoding="utf-8")
    (contents / "Library" / "LaunchDaemons").mkdir(parents=True, exist_ok=True)
    (contents / "Library" / "LaunchDaemons" / "com.raycast.daemon.plist").write_text("{}", encoding="utf-8")

    # Helper .app
    helper_app = contents / "Library" / "Helpers" / "Raycast Palette.app"
    _write_plist(
        helper_app / "Contents" / "Info.plist",
        {
            "CFBundleExecutable": "Raycast Palette",
            "CFBundleIdentifier": "com.raycast.macos.palette",
            "CFBundlePackageType": "APPL",
            "CFBundleShortVersionString": version,
        },
    )
    _copy_clean_macho(helper_app / "Contents" / "MacOS" / "Raycast Palette")

    # Framework at top level
    top_fw = contents / "Frameworks" / "Sentry.framework"
    _write_plist(
        top_fw / "Versions" / "A" / "Resources" / "Info.plist",
        {
            "CFBundleExecutable": "Sentry",
            "CFBundleIdentifier": "io.sentry.Sentry",
            "CFBundlePackageType": "FMWK",
            "CFBundleShortVersionString": "1.0",
        },
    )
    _copy_clean_macho(top_fw / "Versions" / "A" / "Sentry")
    os.symlink("A", top_fw / "Versions" / "Current")
    os.symlink("Versions/Current/Sentry", top_fw / "Sentry")
    os.symlink("Versions/Current/Resources", top_fw / "Resources")

    # XPC with nested Sentry.framework (specifically proves inside-out resign ordering!)
    xpc = contents / "XPCServices" / "Raycast Accessibility.xpc"
    _write_plist(
        xpc / "Contents" / "Info.plist",
        {
            "CFBundleExecutable": "Raycast Accessibility",
            "CFBundleIdentifier": "com.raycast.macos.accessibility",
            "CFBundlePackageType": "XPC!",
            "CFBundleShortVersionString": version,
        },
    )
    _copy_clean_macho(xpc / "Contents" / "MacOS" / "Raycast Accessibility")
    nested_fw = xpc / "Contents" / "Frameworks" / "Sentry.framework"
    _write_plist(
        nested_fw / "Versions" / "A" / "Resources" / "Info.plist",
        {
            "CFBundleExecutable": "Sentry",
            "CFBundleIdentifier": "io.sentry.Sentry",
            "CFBundlePackageType": "FMWK",
            "CFBundleShortVersionString": "1.0",
        },
    )
    _copy_clean_macho(nested_fw / "Versions" / "A" / "Sentry")
    os.symlink("A", nested_fw / "Versions" / "Current")
    os.symlink("Versions/Current/Sentry", nested_fw / "Sentry")
    os.symlink("Versions/Current/Resources", nested_fw / "Resources")

    # Realistic ESM frontend & backend fixtures covering UI props, non-UI props, CSS modules, JSX code tags, and overrides
    frontend_dir = res_bundle / "frontend"
    frontend_dir.mkdir(parents=True, exist_ok=True)
    (frontend_dir / "main-window-demo.js").write_text(
        "\n".join(
            [
                'export const menu = { title: "Delete", label: "Open Chat", value: "Delete", type: "Dark" };',
                'export const theme = { label: "Dark", subtitle: "Light", mode: x === "Dark" ? "Dark" : "Light" };',
                'export const styles = { title: "main-window__title_a1b2c" };',
                'export const codeEl = jsx("code", { children: "Delete" });',
                'export const btnEl = jsx("button", { children: "Open Setting" });',
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (frontend_dir / "emoji-picker-settings-view-demo.js").write_text(
        'export const skin = [{ label: "Light" }, { label: "Medium" }, { label: "Dark" }];\n',
        encoding="utf-8",
    )
    (backend_dir / "index.mjs").write_text(
        'export const cmd = { title: "Open Chat", description: "Please try again.", kind: "Delete" };\n',
        encoding="utf-8",
    )

    # Sign the synthetic fixture inside-out with vendor-like + local entitlements so initial bundle is validly signed
    with tempfile.TemporaryDirectory(prefix="fixture-sign-") as scratch_str:
        scratch = Path(scratch_str)
        for p in [
            backend_dir / "darwin-arm64.node",
            backend_dir / "Raycast Content Indexer",
            nested_fw,
            helper_app,
            contents / "Resources" / "ripgrep" / "rg",
            top_fw,
            contents / "Frameworks" / "libraycast_host.dylib",
        ]:
            _codesign_fixture(p)
        _codesign_fixture(xpc, {"com.apple.security.app-sandbox": True}, scratch)
        _codesign_fixture(contents / "Resources" / "Updater", {"com.apple.security.app-sandbox": True}, scratch)
        _codesign_fixture(contents / "Resources" / "UpdaterDaemon", {"com.apple.security.app-sandbox": True}, scratch)
        _codesign_fixture(
            app,
            {
                "com.apple.security.automation.apple-events": True,
                "com.apple.security.files.user-selected.read-write": True,
                "keychain-access-groups": ["EXAMPLE123.com.raycast.shared"],
                "com.apple.developer.weatherkit": True,
            },
            scratch,
        )

    return app


def _run_cli(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    return subprocess.run([str(CLI_BIN), *args], capture_output=True, text=True, env=merged_env)


class RaycastZhCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="raycast-zh-test-")
        self.tmp_dir = Path(self._tmp.name)
        self.backup_root = self.tmp_dir / "backups"
        self.app = _build_synthetic_raycast_app(self.tmp_dir)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_check_reports_version_signature_and_nested_targets(self) -> None:
        proc = _run_cli(
            "check",
            "--app",
            str(self.app),
            "--locale-dir",
            str(LOCALE_DIR),
            "--backup-dir",
            str(self.backup_root),
            "--json",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["version"], "2.16.2.0")
        self.assertTrue(data["version_supported"])
        self.assertEqual(data["patch_state"], "original")
        self.assertTrue(data["signature_valid"])
        self.assertEqual(data["url_schemes"], EXPECTED_URL_SCHEMES)
        self.assertEqual(data["required_url_schemes"], EXPECTED_URL_SCHEMES)
        self.assertEqual(data["missing_url_schemes"], [])
        self.assertTrue(data["url_schemes_complete"])
        self.assertFalse(data["backup_complete"])
        self.assertEqual(len(data["nested_code_targets"]), 10)
        # Verify inside-out ordering: nested Sentry.framework inside XPC appears BEFORE its parent XPC
        nested_fw_idx = data["nested_code_targets"].index(
            "Contents/XPCServices/Raycast Accessibility.xpc/Contents/Frameworks/Sentry.framework"
        )
        xpc_idx = data["nested_code_targets"].index("Contents/XPCServices/Raycast Accessibility.xpc")
        self.assertLess(nested_fw_idx, xpc_idx)

    def test_dry_run_reports_ast_hits_without_mutating_app_or_creating_backup(self) -> None:
        main_js = self.app / "Contents/Resources/macos-app_RaycastDesktopApp.bundle/Contents/Resources/frontend/main-window-demo.js"
        before_bytes = main_js.read_bytes()

        proc = _run_cli(
            "patch",
            "--app",
            str(self.app),
            "--locale-dir",
            str(LOCALE_DIR),
            "--backup-dir",
            str(self.backup_root),
            "--dry-run",
            "--json",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["dry_run"])
        self.assertEqual(data["ast_summary"]["filesModified"], 3)
        self.assertEqual(data["ast_summary"]["astVerified"], 3)
        self.assertEqual(data["ast_summary"]["syntaxChecked"], 3)
        self.assertGreaterEqual(data["ast_summary"]["totalLocalizedOccurrences"], 9)
        self.assertEqual(main_js.read_bytes(), before_bytes)
        self.assertFalse(self.backup_root.exists())

    def test_patch_resign_idempotency_and_lossless_restore_lifecycle(self) -> None:
        main_js = self.app / "Contents/Resources/macos-app_RaycastDesktopApp.bundle/Contents/Resources/frontend/main-window-demo.js"
        emoji_js = self.app / "Contents/Resources/macos-app_RaycastDesktopApp.bundle/Contents/Resources/frontend/emoji-picker-settings-view-demo.js"
        backend_mjs = self.app / "Contents/Resources/macos-app_RaycastDesktopApp.bundle/Contents/Resources/backend/index.mjs"
        original_main_js = main_js.read_text(encoding="utf-8")
        original_bin_sha = sha256_file(self.app / "Contents/MacOS/Raycast")

        # 1. Patch in-place with default ad-hoc signing
        patch1 = _run_cli(
            "patch",
            "--app",
            str(self.app),
            "--locale-dir",
            str(LOCALE_DIR),
            "--backup-dir",
            str(self.backup_root),
            "--json",
        )
        self.assertEqual(patch1.returncode, 0, patch1.stderr)
        res1 = json.loads(patch1.stdout)
        self.assertFalse(res1["already_patched"])
        self.assertEqual(res1["nested_targets_signed"], 10)
        self.assertEqual(res1["sign_plan"]["identity"], "-")
        self.assertEqual(res1["url_schemes"], EXPECTED_URL_SCHEMES)
        patched_info = plistlib.loads((self.app / "Contents/Info.plist").read_bytes())
        self.assertEqual(
            patched_info.get("CFBundleURLTypes"),
            [{"CFBundleURLName": "com.raycast.macos", "CFBundleURLSchemes": EXPECTED_URL_SCHEMES}],
        )

        # Verify AST precision: UI props localized, protocol/logic values & CSS modules & <code> children untouched
        patched_main = main_js.read_text(encoding="utf-8")
        self.assertIn('title: "删除"', patched_main)
        self.assertIn('label: "打开聊天"', patched_main)
        self.assertIn('value: "Delete"', patched_main)
        self.assertIn('type: "Dark"', patched_main)
        self.assertIn('label: "深色"', patched_main)
        self.assertIn('subtitle: "浅色"', patched_main)
        self.assertIn('x === "Dark"', patched_main)
        self.assertIn('title: "main-window__title_a1b2c"', patched_main)
        self.assertIn('jsx("code", { children: "Delete" })', patched_main)
        self.assertIn('jsx("button", { children: "打开设置项" })', patched_main)

        # Verify file-scoped contextual overrides for emoji skin tones
        patched_emoji = emoji_js.read_text(encoding="utf-8")
        self.assertIn('"浅肤色"', patched_emoji)
        self.assertIn('"中等肤色"', patched_emoji)
        self.assertIn('"深肤色"', patched_emoji)

        # Verify backend localization honors backend prop whitelist (kind untouched)
        patched_backend = backend_mjs.read_text(encoding="utf-8")
        self.assertIn('title: "打开聊天"', patched_backend)
        self.assertIn('description: "请重试。"', patched_backend)
        self.assertIn('kind: "Delete"', patched_backend)

        # Verify vendor provisioning profile removed & restricted vendor entitlements stripped, local entitlements kept
        self.assertFalse((self.app / "Contents/embedded.provisionprofile").exists())
        ent_proc = subprocess.run(
            ["/usr/bin/codesign", "-d", "--entitlements", ":-", str(self.app)],
            capture_output=True,
            check=True,
        )
        ent = plistlib.loads(ent_proc.stdout)
        self.assertIn("com.apple.security.automation.apple-events", ent)
        self.assertNotIn("keychain-access-groups", ent)
        self.assertNotIn("com.apple.developer.weatherkit", ent)

        # Verify deep strict signature on patched bundle
        verify_patched = subprocess.run(
            ["/usr/bin/codesign", "--verify", "--deep", "--strict", str(self.app)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(verify_patched.returncode, 0, verify_patched.stderr)

        # 2. Second patch call without --force must be an idempotent no-op
        patch2 = _run_cli(
            "patch",
            "--app",
            str(self.app),
            "--locale-dir",
            str(LOCALE_DIR),
            "--backup-dir",
            str(self.backup_root),
            "--json",
        )
        self.assertEqual(patch2.returncode, 0, patch2.stderr)
        res2 = json.loads(patch2.stdout)
        self.assertTrue(res2["already_patched"])

        # 3. Re-patching with --force restores cleanly from pristine backup before re-applying
        patch3 = _run_cli(
            "patch",
            "--app",
            str(self.app),
            "--locale-dir",
            str(LOCALE_DIR),
            "--backup-dir",
            str(self.backup_root),
            "--force",
            "--json",
        )
        self.assertEqual(patch3.returncode, 0, patch3.stderr)
        self.assertFalse(json.loads(patch3.stdout)["already_patched"])

        # 4. Restore must bring back exact original English files, provisionprofile, binary SHA, and valid signature
        restore = _run_cli(
            "restore",
            "--app",
            str(self.app),
            "--backup-dir",
            str(self.backup_root),
            "--json",
        )
        self.assertEqual(restore.returncode, 0, restore.stderr)
        restore_res = json.loads(restore.stdout)
        self.assertTrue(restore_res["signature_valid"])
        self.assertEqual(main_js.read_text(encoding="utf-8"), original_main_js)
        self.assertTrue((self.app / "Contents/embedded.provisionprofile").is_file())
        self.assertEqual(sha256_file(self.app / "Contents/MacOS/Raycast"), original_bin_sha)
        self.assertFalse((self.app / "Contents/Resources/.raycast-zh-patch.json").exists())

    def test_isolated_output_copy_with_bundle_id_and_disable_updater(self) -> None:
        isolated_dest = self.tmp_dir / "Raycast-ZH.app"
        src_main_js = self.app / "Contents/Resources/macos-app_RaycastDesktopApp.bundle/Contents/Resources/frontend/main-window-demo.js"
        src_before = src_main_js.read_bytes()

        proc = _run_cli(
            "patch",
            "--app",
            str(self.app),
            "--output",
            str(isolated_dest),
            "--bundle-id",
            "local.example.raycastzh",
            "--disable-updater",
            "--locale-dir",
            str(LOCALE_DIR),
            "--backup-dir",
            str(self.backup_root),
            "--json",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        res = json.loads(proc.stdout)
        self.assertEqual(res["mode"], "isolated-copy")
        # 10 nested targets minus Updater & UpdaterDaemon = 8
        self.assertEqual(res["nested_targets_signed"], 8)

        # Source app must remain 100% untouched
        self.assertEqual(src_main_js.read_bytes(), src_before)
        self.assertTrue((self.app / "Contents/Resources/Updater").exists())

        # Isolated copy must have updated bundle ID, preserved all 4 official CFBundleURLTypes schemes,
        # stripped document/service registrations, removed updater/launch items, and valid signature
        self.assertEqual(res["url_schemes"], EXPECTED_URL_SCHEMES)
        iso_info = plistlib.loads((isolated_dest / "Contents/Info.plist").read_bytes())
        self.assertEqual(iso_info["CFBundleIdentifier"], "local.example.raycastzh")
        self.assertEqual(
            iso_info.get("CFBundleURLTypes"),
            [{"CFBundleURLName": "com.raycast.macos", "CFBundleURLSchemes": EXPECTED_URL_SCHEMES}],
        )
        self.assertNotIn("CFBundleDocumentTypes", iso_info)
        self.assertNotIn("NSServices", iso_info)
        self.assertFalse((isolated_dest / "Contents/Resources/Updater").exists())
        self.assertFalse((isolated_dest / "Contents/Resources/UpdaterDaemon").exists())
        self.assertFalse((isolated_dest / "Contents/Library/LaunchAgents").exists())
        self.assertFalse((isolated_dest / "Contents/Library/LaunchDaemons").exists())

        verify = subprocess.run(
            ["/usr/bin/codesign", "--verify", "--deep", "--strict", str(isolated_dest)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(verify.returncode, 0, verify.stderr)

    def test_isolated_profile_auto_links_user_applications_safely(self) -> None:
        fake_home = self.tmp_dir / "fake-home"
        fake_user_apps = fake_home / "Applications"
        (fake_user_apps / "SyntheticTool.app").mkdir(parents=True)
        fake_env = {"HOME": str(fake_home)}

        isolated_dest = fake_user_apps / "Raycast-ZH.app"
        fresh_profile = fake_home / "Library" / "Application Support" / "raycast-zh" / "profile"

        # 1. Dry-run reports planned link without creating profile directory or symlink
        dry = _run_cli(
            "patch",
            "--app",
            str(self.app),
            "--output",
            str(isolated_dest),
            "--bundle-id",
            "local.example.raycastzh",
            "--profile-dir",
            str(fresh_profile),
            "--disable-updater",
            "--locale-dir",
            str(LOCALE_DIR),
            "--backup-dir",
            str(self.backup_root),
            "--dry-run",
            "--json",
            env=fake_env,
        )
        self.assertEqual(dry.returncode, 0, dry.stderr)
        dry_res = json.loads(dry.stdout)
        self.assertEqual(dry_res["profile_setup"]["applications_link_status"], "would_link")
        self.assertFalse(fresh_profile.exists())

        # 2. First isolated patch creates <profile>/Applications -> <fake_home>/Applications
        first = _run_cli(
            "patch",
            "--app",
            str(self.app),
            "--output",
            str(isolated_dest),
            "--bundle-id",
            "local.example.raycastzh",
            "--profile-dir",
            str(fresh_profile),
            "--disable-updater",
            "--locale-dir",
            str(LOCALE_DIR),
            "--backup-dir",
            str(self.backup_root),
            "--json",
            env=fake_env,
        )
        self.assertEqual(first.returncode, 0, first.stderr)
        first_res = json.loads(first.stdout)
        self.assertEqual(first_res["profile_setup"]["applications_link_status"], "linked")
        profile_apps_link = fresh_profile / "Applications"
        self.assertTrue(profile_apps_link.is_symlink())
        self.assertEqual(profile_apps_link.resolve(), fake_user_apps.resolve())
        self.assertTrue((profile_apps_link / "SyntheticTool.app").is_dir())

        # 3. Repeated run is idempotent: preserves symlink inode and existing profile data
        link_ino_before = os.lstat(profile_apps_link).st_ino
        link_target_before = os.readlink(profile_apps_link)
        marker_file = fresh_profile / "profile-state.txt"
        marker_file.write_text("keep-profile-data", encoding="utf-8")

        repeat = _run_cli(
            "patch",
            "--app",
            str(self.app),
            "--output",
            str(isolated_dest),
            "--bundle-id",
            "local.example.raycastzh",
            "--profile-dir",
            str(fresh_profile),
            "--disable-updater",
            "--locale-dir",
            str(LOCALE_DIR),
            "--backup-dir",
            str(self.backup_root),
            "--force",
            "--json",
            env=fake_env,
        )
        self.assertEqual(repeat.returncode, 0, repeat.stderr)
        repeat_res = json.loads(repeat.stdout)
        self.assertEqual(repeat_res["profile_setup"]["applications_link_status"], "already_linked")
        self.assertEqual(os.lstat(profile_apps_link).st_ino, link_ino_before)
        self.assertEqual(os.readlink(profile_apps_link), link_target_before)
        self.assertEqual(marker_file.read_text(encoding="utf-8"), "keep-profile-data")

        # Patch self.app once in-place so remaining profile edge-case checks exercise the real CLI entrypoint quickly
        base_patch = _run_cli(
            "patch",
            "--app",
            str(self.app),
            "--locale-dir",
            str(LOCALE_DIR),
            "--backup-dir",
            str(self.backup_root),
            "--json",
            env=fake_env,
        )
        self.assertEqual(base_patch.returncode, 0, base_patch.stderr)

        def _run_profile_case(profile_path: Path, env: dict[str, str]) -> dict[str, object]:
            proc = _run_cli(
                "patch",
                "--app",
                str(self.app),
                "--locale-dir",
                str(LOCALE_DIR),
                "--backup-dir",
                str(self.backup_root),
                "--profile-dir",
                str(profile_path),
                "--json",
                env=env,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout)["profile_setup"]

        # 4. Existing real directory in <profile>/Applications must never be overwritten
        dir_profile = self.tmp_dir / "profile-with-real-dir"
        (dir_profile / "Applications").mkdir(parents=True)
        (dir_profile / "Applications" / "keep.txt").write_text("do-not-clobber", encoding="utf-8")
        dir_res = _run_profile_case(dir_profile, fake_env)
        self.assertEqual(dir_res["applications_link_status"], "preserved_existing_directory")
        self.assertFalse((dir_profile / "Applications").is_symlink())
        self.assertEqual((dir_profile / "Applications" / "keep.txt").read_text(encoding="utf-8"), "do-not-clobber")

        # 5a. Existing valid symlink pointing elsewhere must never be overwritten
        other_apps = self.tmp_dir / "custom-apps"
        other_apps.mkdir()
        symlink_profile = self.tmp_dir / "profile-with-other-symlink"
        symlink_profile.mkdir()
        os.symlink(other_apps, symlink_profile / "Applications")
        sym_res = _run_profile_case(symlink_profile, fake_env)
        self.assertEqual(sym_res["applications_link_status"], "preserved_existing_symlink")
        self.assertEqual(Path(os.readlink(symlink_profile / "Applications")), other_apps)

        # 5b. Existing dangling/broken symlink must never be overwritten
        broken_profile = self.tmp_dir / "profile-with-broken-symlink"
        broken_profile.mkdir()
        missing_target = self.tmp_dir / "does-not-exist-target"
        os.symlink(missing_target, broken_profile / "Applications")
        broken_res = _run_profile_case(broken_profile, fake_env)
        self.assertEqual(broken_res["applications_link_status"], "preserved_existing_symlink")
        self.assertTrue((broken_profile / "Applications").is_symlink())
        self.assertEqual(Path(os.readlink(broken_profile / "Applications")), missing_target)

        # 5c. Existing regular file at <profile>/Applications must never be overwritten
        file_profile = self.tmp_dir / "profile-with-file"
        file_profile.mkdir()
        (file_profile / "Applications").write_text("not-a-dir", encoding="utf-8")
        file_res = _run_profile_case(file_profile, fake_env)
        self.assertEqual(file_res["applications_link_status"], "preserved_existing_path")
        self.assertEqual((file_profile / "Applications").read_text(encoding="utf-8"), "not-a-dir")

        # 6a-d. Anti-self-loop guards: profile == HOME, profile inside ~/Applications,
        # profile is ancestor of ~/Applications, and indirect symlink cycle ~/Applications -> profile/sub
        home_loop = _run_profile_case(fake_home, fake_env)
        self.assertEqual(home_loop["applications_link_status"], "skipped_self_loop")
        self.assertFalse(fake_user_apps.is_symlink())

        nested_profile = fake_user_apps / "nested-profile"
        nested_loop = _run_profile_case(nested_profile, fake_env)
        self.assertEqual(nested_loop["applications_link_status"], "skipped_self_loop")
        self.assertFalse(os.path.lexists(nested_profile / "Applications"))

        ancestor_loop = _run_profile_case(self.tmp_dir, fake_env)
        self.assertEqual(ancestor_loop["applications_link_status"], "skipped_self_loop")
        self.assertFalse(os.path.lexists(self.tmp_dir / "Applications"))

        indirect_home = self.tmp_dir / "indirect-home"
        indirect_home.mkdir()
        indirect_profile = self.tmp_dir / "indirect-profile"
        (indirect_profile / "sub").mkdir(parents=True)
        os.symlink(indirect_profile / "sub", indirect_home / "Applications")
        indirect_loop = _run_profile_case(indirect_profile, {"HOME": str(indirect_home)})
        self.assertEqual(indirect_loop["applications_link_status"], "skipped_self_loop")
        self.assertFalse(os.path.lexists(indirect_profile / "Applications"))

        # 7. Missing ~/Applications skips cleanly without creating a dangling symlink
        empty_home = self.tmp_dir / "empty-home"
        empty_home.mkdir()
        no_src_profile = self.tmp_dir / "profile-missing-source"
        missing_res = _run_profile_case(no_src_profile, {"HOME": str(empty_home)})
        self.assertEqual(missing_res["applications_link_status"], "skipped_missing_source")
        self.assertTrue(no_src_profile.is_dir())
        self.assertFalse(os.path.lexists(no_src_profile / "Applications"))

    def test_boundary_guards_reject_unsupported_version_escaping_symlink_and_corrupted_backup(self) -> None:
        # 1. Unsupported version rejected by default, allowed with --allow-unsupported-version
        unsupported_app = _build_synthetic_raycast_app(self.tmp_dir / "v99", version="2.99.0.0")
        rejected = _run_cli("patch", "--app", str(unsupported_app), "--backup-dir", str(self.backup_root), "--dry-run")
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("Unsupported Raycast version 2.99.0.0", rejected.stderr)

        allowed = _run_cli(
            "patch",
            "--app",
            str(unsupported_app),
            "--backup-dir",
            str(self.backup_root),
            "--allow-unsupported-version",
            "--dry-run",
        )
        self.assertEqual(allowed.returncode, 0, allowed.stderr)

        # 2. Escaping symlink inside bundle rejected before touching disk
        outside_file = self.tmp_dir / "outside.txt"
        outside_file.write_text("secret", encoding="utf-8")
        os.symlink(outside_file, unsupported_app / "Contents/Resources/escape-link")
        symlink_check = _run_cli("check", "--app", str(unsupported_app), "--backup-dir", str(self.backup_root))
        self.assertNotEqual(symlink_check.returncode, 0)
        self.assertIn("Symlink escapes", symlink_check.stderr)

        # 3. Stale incomplete backup (without backup-meta.json) is automatically reconciled on patch
        check_data = json.loads(
            _run_cli("check", "--app", str(self.app), "--backup-dir", str(self.backup_root), "--json").stdout
        )
        stale_slot = Path(check_data["backup_dir"])
        stale_slot.mkdir(parents=True, exist_ok=True)
        (stale_slot / "partial-junk").write_text("interrupted", encoding="utf-8")
        reconciled_patch = _run_cli("patch", "--app", str(self.app), "--backup-dir", str(self.backup_root), "--json")
        self.assertEqual(reconciled_patch.returncode, 0, reconciled_patch.stderr)
        self.assertTrue((stale_slot / "backup-meta.json").is_file())

        # 4. Corrupted backup (tampered binary) must be refused by restore without overwriting target app
        (stale_slot / "Raycast.app/Contents/MacOS/Raycast").write_bytes(b"corrupted-bytes")
        bad_restore = _run_cli("restore", "--app", str(self.app), "--backup-dir", str(self.backup_root))
        self.assertNotEqual(bad_restore.returncode, 0)
        self.assertIn("SHA-256 mismatch", bad_restore.stderr)
        # Target app must remain intact and validly signed
        self.assertTrue((self.app / "Contents/Resources/.raycast-zh-patch.json").is_file())

    def test_four_url_schemes_check_patch_and_post_resign_guards(self) -> None:
        # 1. System /bin/bash (macOS Bash 3.2) executes install.sh & bin/raycast-zh cleanly on complete 4-scheme bundle
        bash32_check = subprocess.run(
            [
                "/bin/bash",
                str(INSTALL_SCRIPT),
                "--check-only",
                "--",
                "--app",
                str(self.app),
                "--locale-dir",
                str(LOCALE_DIR),
                "--backup-dir",
                str(self.backup_root),
                "--json",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(bash32_check.returncode, 0, bash32_check.stderr)
        bash32_data = json.loads(bash32_check.stdout)
        self.assertTrue(bash32_data["url_schemes_complete"])
        self.assertEqual(bash32_data["url_schemes"], EXPECTED_URL_SCHEMES)
        self.assertEqual(bash32_data["missing_url_schemes"], [])

        # 2. Missing any individual required scheme (or omitting CFBundleURLTypes entirely) is surfaced by check
        # and blocked by patch (dry-run, in-place, and isolated --output --bundle-id) under system /bin/bash
        missing_cases: list[tuple[str, list[str] | None, bool, list[str]]] = [
            (
                f"missing_{omitted}",
                [s for s in EXPECTED_URL_SCHEMES if s != omitted],
                False,
                [omitted],
            )
            for omitted in EXPECTED_URL_SCHEMES
        ] + [("omitted_url_types", None, True, EXPECTED_URL_SCHEMES)]

        for case_name, schemes, omit_types, expected_missing in missing_cases:
            with self.subTest(case=case_name):
                case_dir = self.tmp_dir / case_name
                broken_app = _build_synthetic_raycast_app(
                    case_dir,
                    url_schemes=schemes,
                    omit_url_types=omit_types,
                )
                case_backup = case_dir / "backups"
                iso_out = case_dir / "Raycast-ZH.app"

                chk_json = subprocess.run(
                    [
                        "/bin/bash",
                        str(CLI_BIN),
                        "check",
                        "--app",
                        str(broken_app),
                        "--locale-dir",
                        str(LOCALE_DIR),
                        "--backup-dir",
                        str(case_backup),
                        "--json",
                    ],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(chk_json.returncode, 0, chk_json.stderr)
                chk_payload = json.loads(chk_json.stdout)
                self.assertFalse(chk_payload["url_schemes_complete"])
                self.assertEqual(chk_payload["missing_url_schemes"], expected_missing)

                chk_text = subprocess.run(
                    [
                        "/bin/bash",
                        str(CLI_BIN),
                        "check",
                        "--app",
                        str(broken_app),
                        "--locale-dir",
                        str(LOCALE_DIR),
                        "--backup-dir",
                        str(case_backup),
                    ],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(chk_text.returncode, 0, chk_text.stderr)
                self.assertIn("INCOMPLETE", chk_text.stdout)
                for miss in expected_missing:
                    self.assertIn(miss, chk_text.stdout)

                dry_patch = subprocess.run(
                    [
                        "/bin/bash",
                        str(INSTALL_SCRIPT),
                        "--",
                        "--app",
                        str(broken_app),
                        "--locale-dir",
                        str(LOCALE_DIR),
                        "--backup-dir",
                        str(case_backup),
                        "--dry-run",
                    ],
                    capture_output=True,
                    text=True,
                )
                self.assertNotEqual(dry_patch.returncode, 0)
                for miss in expected_missing:
                    self.assertIn(miss, dry_patch.stderr)

                iso_patch = subprocess.run(
                    [
                        "/bin/bash",
                        str(CLI_BIN),
                        "patch",
                        "--app",
                        str(broken_app),
                        "--output",
                        str(iso_out),
                        "--bundle-id",
                        "local.example.raycastzh",
                        "--locale-dir",
                        str(LOCALE_DIR),
                        "--backup-dir",
                        str(case_backup),
                    ],
                    capture_output=True,
                    text=True,
                )
                self.assertNotEqual(iso_patch.returncode, 0)
                for miss in expected_missing:
                    self.assertIn(miss, iso_patch.stderr)
                self.assertFalse(iso_out.exists())
                self.assertFalse(case_backup.exists())

        # 2b. First-time in-place patch also blocks missing schemes before creating any backup
        inplace_broken_dir = self.tmp_dir / "inplace-missing-com-raycast"
        inplace_broken_app = _build_synthetic_raycast_app(
            inplace_broken_dir,
            url_schemes=["raycast", "raycast-x", "com.raycast-x"],
        )
        inplace_backup = inplace_broken_dir / "backups"
        inplace_patch = subprocess.run(
            [
                "/bin/bash",
                str(CLI_BIN),
                "patch",
                "--app",
                str(inplace_broken_app),
                "--locale-dir",
                str(LOCALE_DIR),
                "--backup-dir",
                str(inplace_backup),
            ],
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(inplace_patch.returncode, 0)
        self.assertIn("com.raycast", inplace_patch.stderr)
        self.assertFalse(inplace_backup.exists())
        self.assertFalse((inplace_broken_app / "Contents/Resources/.raycast-zh-patch.json").exists())

        # 3. Post-resign guard directly blocks a signed bundle that lost com.raycast (OAuth callback regression)
        post_resign_app = _build_synthetic_raycast_app(
            self.tmp_dir / "post-resign-missing-oauth",
            url_schemes=["raycast", "raycast-x", "com.raycast-x"],
        )
        with self.assertRaises(RaycastPatchError) as ctx:
            resign_app_inside_out(post_resign_app, resolve_sign_plan("-"))
        self.assertIn("Post-resign", str(ctx.exception))
        self.assertIn("com.raycast", str(ctx.exception))

        # 4. Already-patched bundle with damaged URL schemes is not silently skipped, and --force repairs from pristine backup
        initial_patch = _run_cli(
            "patch",
            "--app",
            str(self.app),
            "--locale-dir",
            str(LOCALE_DIR),
            "--backup-dir",
            str(self.backup_root),
            "--json",
        )
        self.assertEqual(initial_patch.returncode, 0, initial_patch.stderr)

        info_path = self.app / "Contents/Info.plist"
        damaged_info = plistlib.loads(info_path.read_bytes())
        damaged_info["CFBundleURLTypes"] = [{"CFBundleURLName": "com.raycast.macos", "CFBundleURLSchemes": ["raycast"]}]
        info_path.write_bytes(plistlib.dumps(damaged_info))

        blocked_idempotent = _run_cli(
            "patch",
            "--app",
            str(self.app),
            "--locale-dir",
            str(LOCALE_DIR),
            "--backup-dir",
            str(self.backup_root),
        )
        self.assertNotEqual(blocked_idempotent.returncode, 0)
        self.assertIn("com.raycast", blocked_idempotent.stderr)

        repaired = _run_cli(
            "patch",
            "--app",
            str(self.app),
            "--locale-dir",
            str(LOCALE_DIR),
            "--backup-dir",
            str(self.backup_root),
            "--force",
            "--json",
        )
        self.assertEqual(repaired.returncode, 0, repaired.stderr)
        repaired_data = json.loads(repaired.stdout)
        self.assertEqual(repaired_data["url_schemes"], EXPECTED_URL_SCHEMES)
        repaired_info = plistlib.loads(info_path.read_bytes())
        self.assertEqual(
            repaired_info.get("CFBundleURLTypes"),
            [{"CFBundleURLName": "com.raycast.macos", "CFBundleURLSchemes": EXPECTED_URL_SCHEMES}],
        )

    def test_sign_plan_resolution_precedence_and_auto_detection(self) -> None:
        # Default -> ad-hoc
        default_plan = resolve_sign_plan(None, env={})
        self.assertEqual(default_plan.identity, "-")
        self.assertEqual(default_plan.mode, "adhoc")
        self.assertFalse(default_plan.use_timestamp)

        # Env var overrides default; CLI flag overrides env var
        env_plan = resolve_sign_plan(None, env={"RAYCAST_ZH_SIGN_IDENTITY": "Developer ID Application: Example Dev (SYNTHETIC)"})
        self.assertEqual(env_plan.mode, "developer-id")
        self.assertTrue(env_plan.use_timestamp)

        cli_plan = resolve_sign_plan("-", env={"RAYCAST_ZH_SIGN_IDENTITY": "Developer ID Application: Example Dev (SYNTHETIC)"})
        self.assertEqual(cli_plan.identity, "-")
        self.assertEqual(cli_plan.mode, "adhoc")

        # Auto prefers Developer ID > Apple Development > ad-hoc fallback
        auto_dev_id = resolve_sign_plan(
            "auto",
            env={},
            available_identities=[
                "Apple Development: Example Dev (SYNTHETIC)",
                "Developer ID Application: Example Org (SYNTHETIC)",
            ],
        )
        self.assertEqual(auto_dev_id.identity, "Developer ID Application: Example Org (SYNTHETIC)")
        self.assertTrue(auto_dev_id.use_timestamp)

        auto_apple_dev = resolve_sign_plan(
            "auto",
            env={},
            available_identities=["Apple Development: Example Dev (SYNTHETIC)"],
        )
        self.assertEqual(auto_apple_dev.identity, "Apple Development: Example Dev (SYNTHETIC)")
        self.assertFalse(auto_apple_dev.use_timestamp)

        auto_fallback = resolve_sign_plan("auto", env={}, available_identities=[])
        self.assertEqual(auto_fallback.identity, "-")
        self.assertEqual(auto_fallback.mode, "adhoc")


if __name__ == "__main__":
    unittest.main()
