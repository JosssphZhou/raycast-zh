#!/usr/bin/env python3
"""Command-line interface for raycast-zh."""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path

from core import (
    DEFAULT_APP_PATH,
    PatchOptions,
    RaycastPatchError,
    check_app,
    default_backup_root,
    default_locale_dir,
    patch_app,
    restore_app,
)


def _add_common_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--app",
        type=Path,
        default=DEFAULT_APP_PATH,
        help="Path to Raycast.app (default: /Applications/Raycast.app)",
    )
    parser.add_argument(
        "--locale-dir",
        type=Path,
        default=default_locale_dir(),
        help="Path to locale dictionary directory (default: locales/zh-CN)",
    )
    parser.add_argument(
        "--backup-dir",
        type=Path,
        default=default_backup_root(),
        help="Backup root directory (override via RAYCAST_ZH_BACKUP_DIR)",
    )
    parser.add_argument("--json", action="store_true", help="Emit structured JSON output")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="raycast-zh",
        description="AST-based Simplified Chinese localization & macOS 26/27 inside-out re-signing tool for Raycast.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="Inspect Raycast version, patch state, URL schemes, backup, and code signature")
    _add_common_args(p_check)

    p_patch = sub.add_parser("patch", help="Back up, apply zh-CN AST localization, and re-sign Raycast")
    _add_common_args(p_patch)
    p_patch.add_argument(
        "--sign",
        default=None,
        help="Signing identity: '-' (default ad-hoc), 'auto' (detect local cert), or exact certificate name (env: RAYCAST_ZH_SIGN_IDENTITY)",
    )
    p_patch.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Write localized copy to a separate .app path without modifying --app",
    )
    p_patch.add_argument(
        "--bundle-id",
        default=None,
        help="Override CFBundleIdentifier (preserving all 4 official CFBundleURLTypes schemes for deep links and browser OAuth callbacks while stripping document/service registrations) for isolated side-by-side copies",
    )
    p_patch.add_argument(
        "--profile-dir",
        type=Path,
        default=None,
        help="Prepare an isolated profile HOME directory and safely symlink real user ~/Applications into it",
    )
    p_patch.add_argument(
        "--disable-updater",
        action="store_true",
        help="Remove Updater/UpdaterDaemon/LaunchAgents before re-signing to prevent silent overwrites",
    )
    p_patch.add_argument(
        "--allow-unsupported-version",
        action="store_true",
        help="Allow AST patching on Raycast versions not listed in manifest.json",
    )
    p_patch.add_argument("--dry-run", action="store_true", help="Simulate AST patch and show signing plan without modifying files")
    p_patch.add_argument("--force", action="store_true", help="Re-apply patch from backup or overwrite existing --output")

    p_restore = sub.add_parser("restore", help="Losslessly restore the original backed-up Raycast.app")
    _add_common_args(p_restore)
    p_restore.add_argument("--dry-run", action="store_true", help="Verify backup and preview restore without modifying files")

    return parser


def _print_check(status: object) -> None:
    data = dataclasses.asdict(status)
    print(f"App:            {data['app_path']}")
    print(f"Version:        {data['version']} ({'supported' if data['version_supported'] else 'unsupported'})")
    print(f"Architecture:   {data['architecture']}")
    print(f"Bundle ID:      {data['bundle_id']}")
    print(f"Running:        {'yes' if data['is_running'] else 'no'}")
    print(f"Patch State:    {data['patch_state']}")
    print(f"Signature:      {'valid' if data['signature_valid'] else 'INVALID'}")
    if data["signature_authorities"]:
        print(f"Authority:      {', '.join(data['signature_authorities'])}")
    if data["team_identifier"]:
        print(f"Team ID:        {data['team_identifier']}")
    if data["signature_error"]:
        print(f"Signature Err:  {data['signature_error']}")
    if data["url_schemes_complete"]:
        print(f"URL Schemes:    complete ({', '.join(data['url_schemes'])})")
    else:
        found = ", ".join(data["url_schemes"]) if data["url_schemes"] else "(none)"
        missing = ", ".join(data["missing_url_schemes"])
        print(f"URL Schemes:    INCOMPLETE (missing: {missing}; found: {found})")
    print(f"Nested Targets: {len(data['nested_code_targets'])}")
    print(f"Backup:         {'complete' if data['backup_complete'] else 'none'} ({data['backup_dir']})")
    print(f"Local Certs:    {len(data['available_identities'])} detected")


def _print_patch(result: object) -> None:
    data = dataclasses.asdict(result)
    profile = data.get("profile_setup")
    if data["already_patched"] and not data["dry_run"]:
        print(f"Already localized ({data['version']}): {data['target_app']} (use --force to re-apply from backup).")
        if data.get("url_schemes"):
            print(f"URL Schemes:    {', '.join(data['url_schemes'])}")
        if profile:
            print(
                f"Profile Apps:   {profile['applications_link_status']} "
                f"({profile['applications_link']} -> {profile['applications_target']})"
            )
        return
    prefix = "[dry-run] " if data["dry_run"] else ""
    ast_info = data["ast_summary"]
    print(f"{prefix}Mode:           {data['mode']}")
    print(f"{prefix}Target:         {data['target_app']}")
    print(f"{prefix}Version:        {data['version']}")
    print(f"{prefix}Localized:      {ast_info.get('totalLocalizedOccurrences', 0)} UI strings across {ast_info.get('filesModified', 0)} files")
    print(f"{prefix}AST Verified:   {ast_info.get('astVerified', 0)}/{ast_info.get('filesModified', 0)} (syntax checked: {ast_info.get('syntaxChecked', 0)})")
    print(f"{prefix}Signing Plan:   {data['sign_plan']['display_label']} ({data['nested_targets_signed']} nested targets + main app)")
    if data.get("url_schemes"):
        print(f"{prefix}URL Schemes:    {', '.join(data['url_schemes'])}")
    if data["backup_dir"]:
        print(f"{prefix}Backup:         {data['backup_dir']}")
    if profile:
        print(
            f"{prefix}Profile Apps:   {profile['applications_link_status']} "
            f"({profile['applications_link']} -> {profile['applications_target']})"
        )


def _print_restore(result: object) -> None:
    data = dataclasses.asdict(result)
    prefix = "[dry-run] " if data["dry_run"] else ""
    print(f"{prefix}Restored:       {data['target_app']} ({data['version']})")
    print(f"{prefix}Signature:      {'valid' if data['signature_valid'] else 'INVALID'}")
    print(f"{prefix}Backup Used:    {data['backup_dir']}")
    if data["archived_backup_dir"]:
        print(f"{prefix}Archived To:    {data['archived_backup_dir']}")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "check":
            status = check_app(args.app, args.locale_dir, args.backup_dir)
            if args.json:
                print(json.dumps(dataclasses.asdict(status), ensure_ascii=False, indent=2))
            else:
                _print_check(status)
            return 0

        if args.command == "patch":
            opts = PatchOptions(
                app_path=args.app,
                locale_dir=args.locale_dir,
                backup_root=args.backup_dir,
                sign_arg=args.sign,
                output_app=args.output,
                bundle_id=args.bundle_id,
                profile_dir=args.profile_dir,
                disable_updater=args.disable_updater,
                allow_unsupported_version=args.allow_unsupported_version,
                dry_run=args.dry_run,
                force=args.force,
            )
            result = patch_app(opts)
            if args.json:
                print(json.dumps(dataclasses.asdict(result), ensure_ascii=False, indent=2))
            else:
                _print_patch(result)
            return 0

        if args.command == "restore":
            result = restore_app(args.app, args.backup_dir, dry_run=args.dry_run)
            if args.json:
                print(json.dumps(dataclasses.asdict(result), ensure_ascii=False, indent=2))
            else:
                _print_restore(result)
            return 0

        parser.error(f"Unknown command: {args.command}")
        return 2
    except RaycastPatchError as err:
        if getattr(args, "json", False):
            print(json.dumps({"error": str(err)}, ensure_ascii=False, indent=2), file=sys.stderr)
        else:
            print(f"Error: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
