"""Core domain logic for raycast-zh: inspection, AST patching, backup/restore, and macOS 26/27 inside-out re-signing."""

from __future__ import annotations

import dataclasses
import enum
import hashlib
import json
import os
import plistlib
import re
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


PATCH_MARKER_REL = Path("Contents/Resources/.raycast-zh-patch.json")
BACKUP_META_NAME = "backup-meta.json"
DEFAULT_APP_PATH = Path("/Applications/Raycast.app")
DEFAULT_BACKUP_ROOT = Path.home() / "Library" / "Application Support" / "raycast-zh" / "backups"
ENV_SIGN_IDENTITY = "RAYCAST_ZH_SIGN_IDENTITY"
ENV_BACKUP_DIR = "RAYCAST_ZH_BACKUP_DIR"

REQUIRED_URL_SCHEMES: tuple[str, ...] = (
    "raycast",
    "raycast-x",
    "com.raycast",
    "com.raycast-x",
)

IDENTITY_LINE_RE = re.compile(r'^\s*\d+\)\s+([0-9A-Fa-f]{40})\s+"([^"]+)"\s*$')


class RaycastPatchError(RuntimeError):
    """Raised when a preflight, patch, resign, or restore invariant fails."""


class AppPatchState(str, enum.Enum):
    ORIGINAL = "original"
    PATCHED = "patched"


@dataclasses.dataclass(frozen=True)
class SignPlan:
    identity: str
    mode: str  # "adhoc" | "developer-id" | "custom"
    use_timestamp: bool
    hardened_runtime: bool
    display_label: str


@dataclasses.dataclass(frozen=True)
class AppStatus:
    app_path: str
    version: str
    bundle_id: str
    architecture: str
    supported_versions: list[str]
    version_supported: bool
    is_running: bool
    patch_state: str
    patch_metadata: dict[str, Any] | None
    backup_dir: str
    backup_exists: bool
    backup_complete: bool
    signature_valid: bool
    signature_error: str | None
    signature_authorities: list[str]
    team_identifier: str | None
    url_schemes: list[str]
    required_url_schemes: list[str]
    missing_url_schemes: list[str]
    url_schemes_complete: bool
    nested_code_targets: list[str]
    available_identities: list[str]


@dataclasses.dataclass(frozen=True)
class ProfileSetupResult:
    profile_dir: str
    applications_link: str
    applications_target: str
    applications_link_status: str


@dataclasses.dataclass(frozen=True)
class PatchOptions:
    app_path: Path
    locale_dir: Path
    backup_root: Path
    sign_arg: str | None = None
    output_app: Path | None = None
    bundle_id: str | None = None
    profile_dir: Path | None = None
    disable_updater: bool = False
    allow_unsupported_version: bool = False
    dry_run: bool = False
    force: bool = False


@dataclasses.dataclass(frozen=True)
class PatchResult:
    mode: str
    source_app: str
    target_app: str
    version: str
    already_patched: bool
    dry_run: bool
    backup_dir: str | None
    sign_plan: dict[str, Any]
    nested_targets_signed: int
    ast_summary: dict[str, Any]
    profile_setup: dict[str, Any] | None = None
    url_schemes: list[str] = dataclasses.field(default_factory=list)


@dataclasses.dataclass(frozen=True)
class RestoreResult:
    target_app: str
    version: str
    dry_run: bool
    backup_dir: str
    archived_backup_dir: str | None
    signature_valid: bool


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def default_locale_dir() -> Path:
    return repo_root() / "locales" / "zh-CN"


def default_backup_root() -> Path:
    env_dir = os.environ.get(ENV_BACKUP_DIR, "").strip()
    return Path(env_dir).expanduser() if env_dir else DEFAULT_BACKUP_ROOT


def load_manifest(locale_dir: Path) -> dict[str, Any]:
    manifest_path = locale_dir / "manifest.json"
    if not manifest_path.is_file():
        raise RaycastPatchError(f"Locale manifest not found: {manifest_path}")
    return json.loads(manifest_path.read_text(encoding="utf-8"))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_app_bundle(app_path: Path) -> tuple[Path, dict[str, Any]]:
    if not app_path.exists():
        raise RaycastPatchError(f"Raycast app bundle not found: {app_path}")
    if app_path.is_symlink():
        raise RaycastPatchError(f"Refusing to operate on symlinked app bundle: {app_path}")
    resolved = app_path.resolve()
    if resolved == Path("/") or not resolved.is_dir():
        raise RaycastPatchError(f"Invalid app bundle path: {app_path}")
    info_plist = resolved / "Contents" / "Info.plist"
    main_binary = resolved / "Contents" / "MacOS" / "Raycast"
    if not info_plist.is_file() or not main_binary.is_file():
        raise RaycastPatchError(f"Not a valid Raycast.app bundle (missing Info.plist or Raycast binary): {resolved}")
    assert_no_escaping_symlinks(resolved)
    info = plistlib.loads(info_plist.read_bytes())
    return resolved, info


def extract_url_schemes(info: dict[str, Any]) -> list[str]:
    """Extract deduplicated URL schemes declared under Info.plist CFBundleURLTypes."""
    raw_types = info.get("CFBundleURLTypes")
    if not isinstance(raw_types, list):
        return []
    schemes: list[str] = []
    seen: set[str] = set()
    for entry in raw_types:
        if not isinstance(entry, dict):
            continue
        raw_schemes = entry.get("CFBundleURLSchemes")
        if not isinstance(raw_schemes, list):
            continue
        for item in raw_schemes:
            if not isinstance(item, str):
                continue
            cleaned = item.strip()
            if not cleaned:
                continue
            lowered = cleaned.lower()
            if lowered not in seen:
                seen.add(lowered)
                schemes.append(cleaned)
    return schemes


def missing_required_url_schemes(schemes: list[str] | tuple[str, ...]) -> list[str]:
    present = {scheme.strip().lower() for scheme in schemes if isinstance(scheme, str) and scheme.strip()}
    return [scheme for scheme in REQUIRED_URL_SCHEMES if scheme not in present]


def assert_required_url_schemes(
    app_path: Path,
    *,
    stage: str,
    info: dict[str, Any] | None = None,
    hint: str | None = None,
) -> list[str]:
    if info is None:
        info_path = app_path / "Contents" / "Info.plist"
        if not info_path.is_file():
            raise RaycastPatchError(f"{stage}: Info.plist not found at {info_path}")
        info = plistlib.loads(info_path.read_bytes())
    schemes = extract_url_schemes(info)
    missing = missing_required_url_schemes(schemes)
    if missing:
        found_display = ", ".join(schemes) if schemes else "(none)"
        suffix = f" {hint}" if hint else ""
        raise RaycastPatchError(
            f"{stage}: Info.plist CFBundleURLTypes is missing required Raycast URL scheme(s): "
            f"{', '.join(missing)} (found: {found_display}; required: {', '.join(REQUIRED_URL_SCHEMES)}). "
            "Browser OAuth callbacks for extensions such as Linear and GitHub require all 4 official schemes."
            f"{suffix}"
        )
    return schemes


def assert_no_escaping_symlinks(bundle_root: Path) -> None:
    resolved_root = bundle_root.resolve()
    for current_root, dirs, files in os.walk(resolved_root, followlinks=False):
        current = Path(current_root)
        for name in [*dirs, *files]:
            candidate = current / name
            if candidate.is_symlink():
                target = candidate.resolve()
                if not target.is_relative_to(resolved_root):
                    raise RaycastPatchError(
                        f"Symlink escapes application bundle boundary: {candidate.relative_to(resolved_root)} -> {target}"
                    )


def detect_architecture(binary_path: Path) -> str:
    proc = subprocess.run(["/usr/bin/lipo", "-archs", str(binary_path)], capture_output=True, text=True)
    if proc.returncode == 0 and proc.stdout.strip():
        return proc.stdout.strip()
    return "unknown"


def is_app_running(app_path: Path) -> bool:
    prefix = f"{app_path.resolve()}/Contents/"
    proc = subprocess.run(["/bin/ps", "-axo", "comm="], capture_output=True, text=True)
    if proc.returncode != 0:
        return False
    return any(prefix in line for line in proc.stdout.splitlines())


def list_signing_identities() -> list[str]:
    proc = subprocess.run(
        ["/usr/bin/security", "find-identity", "-v", "-p", "codesigning"],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return []
    identities: list[str] = []
    for line in proc.stdout.splitlines():
        match = IDENTITY_LINE_RE.match(line)
        if match:
            identities.append(match.group(2))
    return identities


def resolve_sign_plan(sign_arg: str | None, env: dict[str, str] | None = None, available_identities: list[str] | None = None) -> SignPlan:
    env_map = os.environ if env is None else env
    raw = (sign_arg or "").strip() or env_map.get(ENV_SIGN_IDENTITY, "").strip() or "-"

    if raw in {"-", "adhoc", "ad-hoc"}:
        return SignPlan(
            identity="-",
            mode="adhoc",
            use_timestamp=False,
            hardened_runtime=True,
            display_label="ad-hoc (-)",
        )

    if raw == "auto":
        candidates = list_signing_identities() if available_identities is None else available_identities
        for label in candidates:
            if label.startswith("Developer ID Application:"):
                return SignPlan(
                    identity=label,
                    mode="developer-id",
                    use_timestamp=True,
                    hardened_runtime=True,
                    display_label="auto-detected Developer ID Application",
                )
        for label in candidates:
            if label.startswith("Apple Development:"):
                return SignPlan(
                    identity=label,
                    mode="custom",
                    use_timestamp=False,
                    hardened_runtime=True,
                    display_label="auto-detected Apple Development",
                )
        return SignPlan(
            identity="-",
            mode="adhoc",
            use_timestamp=False,
            hardened_runtime=True,
            display_label="ad-hoc (-) [auto fallback]",
        )

    is_dev_id = raw.startswith("Developer ID Application:")
    return SignPlan(
        identity=raw,
        mode="developer-id" if is_dev_id else "custom",
        use_timestamp=is_dev_id,
        hardened_runtime=True,
        display_label="Developer ID Application (custom)" if is_dev_id else "custom identity",
    )


def discover_nested_code_targets(app_path: Path) -> list[Path]:
    contents = app_path / "Contents"
    found: list[Path] = []
    seen: set[Path] = set()

    patterns = ("*.framework", "*.app", "*.xpc", "*.node", "*.dylib", "Raycast Content Indexer")
    for pattern in patterns:
        for candidate in contents.rglob(pattern):
            if candidate == app_path or candidate.is_symlink():
                continue
            resolved = candidate.resolve()
            if resolved not in seen:
                seen.add(resolved)
                found.append(candidate)

    explicit = (
        contents / "Resources" / "Updater",
        contents / "Resources" / "UpdaterDaemon",
        contents / "Resources" / "ripgrep" / "rg",
    )
    for candidate in explicit:
        if candidate.exists() and not candidate.is_symlink():
            resolved = candidate.resolve()
            if resolved not in seen:
                seen.add(resolved)
                found.append(candidate)

    # Inside-out order: deepest paths must be re-signed before their enclosing bundles.
    found.sort(key=lambda item: (-len(item.parts), str(item)))
    return found


def inspect_signature(app_path: Path) -> tuple[bool, str | None, list[str], str | None]:
    verify = subprocess.run(
        ["/usr/bin/codesign", "--verify", "--deep", "--strict", "--verbose=2", str(app_path)],
        capture_output=True,
        text=True,
    )
    valid = verify.returncode == 0
    error = None if valid else (verify.stderr.strip() or verify.stdout.strip() or f"exit {verify.returncode}")

    info = subprocess.run(["/usr/bin/codesign", "-dvv", str(app_path)], capture_output=True, text=True)
    authorities: list[str] = []
    team_id: str | None = None
    for line in info.stderr.splitlines():
        if line.startswith("Authority="):
            authorities.append(line.split("=", 1)[1].strip())
        elif line.startswith("TeamIdentifier="):
            raw_team = line.split("=", 1)[1].strip()
            team_id = None if raw_team in {"", "not set"} else raw_team
    return valid, error, authorities, team_id


def extract_local_entitlements(target_path: Path) -> dict[str, Any]:
    proc = subprocess.run(
        ["/usr/bin/codesign", "-d", "--entitlements", ":-", str(target_path)],
        capture_output=True,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return {}
    try:
        parsed = plistlib.loads(proc.stdout)
    except Exception:
        return {}
    # Strip vendor-locked capabilities (application-identifier, team-identifier,
    # WeatherKit, shared keychain groups) while keeping local security entitlements.
    return {k: v for k, v in parsed.items() if k.startswith("com.apple.security.")}


def _codesign_one(target_path: Path, sign_plan: SignPlan, entitlements: dict[str, Any] | None, scratch_dir: Path) -> None:
    cmd = ["/usr/bin/codesign", "--force", "--sign", sign_plan.identity]
    if sign_plan.hardened_runtime:
        cmd += ["--options", "runtime"]
    if sign_plan.use_timestamp:
        cmd.append("--timestamp")
    if entitlements:
        ent_file = scratch_dir / f"ent-{os.getpid()}-{abs(hash(str(target_path)))}.plist"
        ent_file.write_bytes(plistlib.dumps(entitlements))
        cmd += ["--entitlements", str(ent_file)]
    cmd.append(str(target_path))
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip() or f"exit {proc.returncode}"
        raise RaycastPatchError(f"codesign failed for {target_path}: {detail}")


def resign_app_inside_out(app_path: Path, sign_plan: SignPlan) -> int:
    assert_no_escaping_symlinks(app_path)
    provision = app_path / "Contents" / "embedded.provisionprofile"
    if provision.exists() or provision.is_symlink():
        provision.unlink()

    nested_targets = discover_nested_code_targets(app_path)
    with tempfile.TemporaryDirectory(prefix="raycast-zh-ent-") as tmp_dir:
        scratch = Path(tmp_dir)
        for target in nested_targets:
            ent = extract_local_entitlements(target) if (target.suffix == ".xpc" or target.name.startswith("Updater")) else None
            _codesign_one(target, sign_plan, ent or None, scratch)

        main_ent = extract_local_entitlements(app_path)
        _codesign_one(app_path, sign_plan, main_ent or None, scratch)

    valid, error, _, _ = inspect_signature(app_path)
    if not valid:
        raise RaycastPatchError(f"Post-resign codesign verification failed: {error}")
    assert_required_url_schemes(app_path, stage="Post-resign URL scheme verification")
    return len(nested_targets)


def apply_isolation_options(app_path: Path, bundle_id: str | None, disable_updater: bool) -> None:
    contents = app_path / "Contents"
    if bundle_id:
        info_path = contents / "Info.plist"
        info = plistlib.loads(info_path.read_bytes())
        info["CFBundleIdentifier"] = bundle_id
        # Keep CFBundleURLTypes intact so all 4 official Raycast URL schemes
        # (raycast, raycast-x, com.raycast, com.raycast-x) continue to handle deep links and browser OAuth callbacks.
        for key in ("CFBundleDocumentTypes", "NSServices"):
            info.pop(key, None)
        info_path.write_bytes(plistlib.dumps(info))

    if disable_updater:
        removable = (
            contents / "Resources" / "Updater",
            contents / "Resources" / "UpdaterDaemon",
            contents / "Library" / "LaunchAgents",
            contents / "Library" / "LaunchDaemons",
        )
        for item in removable:
            if item.is_dir() and not item.is_symlink():
                shutil.rmtree(item)
            elif item.exists() or item.is_symlink():
                item.unlink()


def prepare_isolated_profile(
    profile_dir: Path,
    *,
    user_home: Path | None = None,
    dry_run: bool = False,
) -> ProfileSetupResult:
    """Prepare an isolated profile HOME and safely symlink real user ~/Applications into it."""
    expanded_home = (Path.home() if user_home is None else user_home).expanduser()
    expanded_profile = profile_dir.expanduser()

    if os.path.lexists(expanded_profile) and not expanded_profile.is_dir():
        raise RaycastPatchError(f"Profile path exists and is not a directory: {expanded_profile}")

    real_apps = expanded_home / "Applications"
    profile_apps = expanded_profile / "Applications"

    try:
        resolved_home = expanded_home.resolve(strict=False)
        resolved_profile = expanded_profile.resolve(strict=False)
        resolved_real_apps = real_apps.resolve(strict=False)
    except (OSError, RuntimeError):
        return ProfileSetupResult(
            profile_dir=str(expanded_profile),
            applications_link=str(profile_apps),
            applications_target=str(real_apps),
            applications_link_status="skipped_self_loop",
        )

    resolved_profile_apps = resolved_profile / "Applications"
    is_self_loop = (
        resolved_profile == resolved_home
        or resolved_profile == resolved_real_apps
        or resolved_profile.is_relative_to(resolved_real_apps)
        or resolved_real_apps.is_relative_to(resolved_profile)
        or resolved_profile_apps == resolved_real_apps
    )
    if is_self_loop:
        return ProfileSetupResult(
            profile_dir=str(resolved_profile),
            applications_link=str(resolved_profile_apps),
            applications_target=str(resolved_real_apps),
            applications_link_status="skipped_self_loop",
        )

    if os.path.lexists(profile_apps):
        if profile_apps.is_symlink():
            same_target = False
            if real_apps.is_dir() and profile_apps.exists():
                try:
                    same_target = profile_apps.resolve() == resolved_real_apps
                except (OSError, RuntimeError):
                    same_target = False
            status = "already_linked" if same_target else "preserved_existing_symlink"
        elif profile_apps.is_dir():
            status = "preserved_existing_directory"
        else:
            status = "preserved_existing_path"
        return ProfileSetupResult(
            profile_dir=str(resolved_profile),
            applications_link=str(resolved_profile_apps),
            applications_target=str(resolved_real_apps),
            applications_link_status=status,
        )

    if not real_apps.is_dir():
        if not dry_run:
            expanded_profile.mkdir(parents=True, exist_ok=True)
            resolved_profile = expanded_profile.resolve()
            resolved_profile_apps = resolved_profile / "Applications"
        return ProfileSetupResult(
            profile_dir=str(resolved_profile),
            applications_link=str(resolved_profile_apps),
            applications_target=str(resolved_real_apps),
            applications_link_status="skipped_missing_source",
        )

    if dry_run:
        return ProfileSetupResult(
            profile_dir=str(resolved_profile),
            applications_link=str(resolved_profile_apps),
            applications_target=str(resolved_real_apps),
            applications_link_status="would_link",
        )

    expanded_profile.mkdir(parents=True, exist_ok=True)
    resolved_profile = expanded_profile.resolve()
    resolved_profile_apps = resolved_profile / "Applications"
    try:
        os.symlink(str(resolved_real_apps), profile_apps)
    except FileExistsError:
        return prepare_isolated_profile(profile_dir, user_home=expanded_home, dry_run=False)

    return ProfileSetupResult(
        profile_dir=str(resolved_profile),
        applications_link=str(resolved_profile_apps),
        applications_target=str(resolved_real_apps),
        applications_link_status="linked",
    )


def backup_slot_for(app_path: Path, version: str, backup_root: Path) -> Path:
    path_key = hashlib.sha256(str(app_path.resolve()).encode("utf-8")).hexdigest()[:16]
    return backup_root / version / path_key


def read_backup_meta(backup_dir: Path) -> dict[str, Any] | None:
    meta_path = backup_dir / BACKUP_META_NAME
    if not meta_path.is_file():
        return None
    try:
        return json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception:
        return None


def find_valid_backup(app_path: Path, version: str, backup_root: Path) -> tuple[Path, dict[str, Any]] | None:
    direct = backup_slot_for(app_path, version, backup_root)
    direct_meta = read_backup_meta(direct)
    if direct_meta and (direct / "Raycast.app").is_dir():
        return direct, direct_meta

    path_key = hashlib.sha256(str(app_path.resolve()).encode("utf-8")).hexdigest()[:16]
    if not backup_root.is_dir():
        return None
    candidates: list[tuple[str, Path, dict[str, Any]]] = []
    for version_dir in backup_root.iterdir():
        slot = version_dir / path_key
        meta = read_backup_meta(slot)
        if meta and (slot / "Raycast.app").is_dir():
            candidates.append((str(meta.get("createdAt", "")), slot, meta))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    _, slot, meta = candidates[0]
    return slot, meta


def clone_bundle(src: Path, dst: Path) -> None:
    if dst.exists():
        raise RaycastPatchError(f"Destination already exists before clone: {dst}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    # Prefer APFS copy-on-write clone; fall back to metadata-preserving copy on non-APFS volumes.
    cow = subprocess.run(["/bin/cp", "-cR", str(src), str(dst)], capture_output=True, text=True)
    if cow.returncode == 0:
        return
    if dst.exists():
        shutil.rmtree(dst)
    fallback = subprocess.run(["/bin/cp", "-pR", str(src), str(dst)], capture_output=True, text=True)
    if fallback.returncode != 0:
        detail = fallback.stderr.strip() or cow.stderr.strip() or f"exit {fallback.returncode}"
        raise RaycastPatchError(f"Failed to clone bundle {src} -> {dst}: {detail}")


def ensure_original_backup(app_path: Path, version: str, backup_root: Path) -> tuple[Path, dict[str, Any]]:
    slot = backup_slot_for(app_path, version, backup_root)
    existing_meta = read_backup_meta(slot)
    backup_app = slot / "Raycast.app"

    if existing_meta and backup_app.is_dir():
        expected_sha = existing_meta.get("mainBinarySha256")
        actual_sha = sha256_file(backup_app / "Contents" / "MacOS" / "Raycast")
        if expected_sha and actual_sha == expected_sha:
            return slot, existing_meta
        raise RaycastPatchError(
            f"Existing backup at {slot} failed integrity verification (SHA-256 mismatch). Refusing to overwrite."
        )

    if slot.exists():
        # Incomplete backup from an interrupted run has no committed backup-meta.json; clean it up safely.
        shutil.rmtree(slot)

    slot.mkdir(parents=True, exist_ok=True)
    clone_bundle(app_path, backup_app)
    binary_sha = sha256_file(backup_app / "Contents" / "MacOS" / "Raycast")
    source_sha = sha256_file(app_path / "Contents" / "MacOS" / "Raycast")
    if binary_sha != source_sha:
        shutil.rmtree(slot)
        raise RaycastPatchError("Backup integrity check failed immediately after cloning.")

    meta = {
        "schemaVersion": 1,
        "createdAt": datetime.now(timezone.utc).isoformat(),
        "sourceAppPath": str(app_path.resolve()),
        "version": version,
        "mainBinarySha256": binary_sha,
    }
    tmp_meta = slot / f"{BACKUP_META_NAME}.tmp.{os.getpid()}"
    tmp_meta.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_meta, slot / BACKUP_META_NAME)
    return slot, meta


def run_ast_patcher(app_path: Path, locale_dir: Path, dry_run: bool = False) -> dict[str, Any]:
    node_bin = shutil.which("node")
    if not node_bin:
        raise RaycastPatchError("Node.js (`node`) is required on PATH to run the AST localization patcher.")

    patcher_script = Path(__file__).resolve().parent / "ast_patcher.mjs"
    cmd = [node_bin, str(patcher_script), "--app", str(app_path), "--locale-dir", str(locale_dir), "--json"]
    if dry_run:
        cmd.append("--dry-run")

    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip() or f"exit {proc.returncode}"
        raise RaycastPatchError(f"AST patcher failed: {detail}")
    return json.loads(proc.stdout)


def read_patch_marker(app_path: Path) -> dict[str, Any] | None:
    marker_path = app_path / PATCH_MARKER_REL
    if not marker_path.is_file():
        return None
    try:
        return json.loads(marker_path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _atomic_swap_app(staged_app: Path, destination_app: Path) -> None:
    if not destination_app.exists():
        os.rename(staged_app, destination_app)
        return

    displaced = destination_app.parent / f".{destination_app.name}.raycast-zh-old-{os.getpid()}-{int(time.time())}"
    os.rename(destination_app, displaced)
    try:
        os.rename(staged_app, destination_app)
    except Exception:
        os.rename(displaced, destination_app)
        raise
    shutil.rmtree(displaced)


def check_app(app_path: Path, locale_dir: Path, backup_root: Path) -> AppStatus:
    manifest = load_manifest(locale_dir)
    resolved, info = validate_app_bundle(app_path)
    version = str(info.get("CFBundleShortVersionString", "unknown"))
    bundle_id = str(info.get("CFBundleIdentifier", "unknown"))
    supported = list(manifest.get("supportedVersions", []))
    marker = read_patch_marker(resolved)
    patch_state = AppPatchState.PATCHED if marker is not None else AppPatchState.ORIGINAL

    slot = backup_slot_for(resolved, version, backup_root)
    backup_lookup = find_valid_backup(resolved, version, backup_root)
    backup_exists = slot.exists() or backup_lookup is not None
    backup_complete = backup_lookup is not None
    effective_backup_dir = backup_lookup[0] if backup_lookup is not None else slot

    sig_valid, sig_error, authorities, team_id = inspect_signature(resolved)
    url_schemes = extract_url_schemes(info)
    missing_schemes = missing_required_url_schemes(url_schemes)
    nested_targets = [str(p.relative_to(resolved)) for p in discover_nested_code_targets(resolved)]

    return AppStatus(
        app_path=str(resolved),
        version=version,
        bundle_id=bundle_id,
        architecture=detect_architecture(resolved / "Contents" / "MacOS" / "Raycast"),
        supported_versions=supported,
        version_supported=version in supported,
        is_running=is_app_running(resolved),
        patch_state=patch_state.value,
        patch_metadata=marker,
        backup_dir=str(effective_backup_dir),
        backup_exists=backup_exists,
        backup_complete=backup_complete,
        signature_valid=sig_valid,
        signature_error=sig_error,
        signature_authorities=authorities,
        team_identifier=team_id,
        url_schemes=url_schemes,
        required_url_schemes=list(REQUIRED_URL_SCHEMES),
        missing_url_schemes=missing_schemes,
        url_schemes_complete=len(missing_schemes) == 0,
        nested_code_targets=nested_targets,
        available_identities=list_signing_identities(),
    )


def patch_app(opts: PatchOptions) -> PatchResult:
    manifest = load_manifest(opts.locale_dir)
    resolved_src, info = validate_app_bundle(opts.app_path)
    version = str(info.get("CFBundleShortVersionString", "unknown"))
    supported = list(manifest.get("supportedVersions", []))
    if version not in supported and not opts.allow_unsupported_version:
        raise RaycastPatchError(
            f"Unsupported Raycast version {version}. Supported versions: {', '.join(supported)}. "
            "Pass --allow-unsupported-version to test AST localization on another version."
        )

    in_place = opts.output_app is None
    final_target = resolved_src if in_place else opts.output_app.expanduser().resolve()
    sign_plan = resolve_sign_plan(opts.sign_arg)

    if not opts.dry_run and in_place and is_app_running(resolved_src):
        raise RaycastPatchError("Raycast is currently running from the target bundle. Quit Raycast and retry.")
    if not opts.dry_run and not in_place and final_target.exists() and is_app_running(final_target):
        raise RaycastPatchError(f"Target app is currently running: {final_target}. Quit it and retry.")
    if opts.profile_dir is not None:
        expanded_profile = opts.profile_dir.expanduser()
        if os.path.lexists(expanded_profile) and not expanded_profile.is_dir():
            raise RaycastPatchError(f"Profile path exists and is not a directory: {expanded_profile}")

    existing_marker = read_patch_marker(resolved_src)
    if in_place and existing_marker is not None and not opts.force and not opts.dry_run:
        if existing_marker.get("locale") == manifest.get("locale") and existing_marker.get("raycastVersion") == version:
            verified_schemes = assert_required_url_schemes(
                resolved_src,
                stage="Preflight URL scheme check",
                info=info,
                hint="Pass --force to rebuild from backup or run `raycast-zh restore`.",
            )
            backup_lookup = find_valid_backup(resolved_src, version, opts.backup_root)
            profile_setup = (
                dataclasses.asdict(prepare_isolated_profile(opts.profile_dir, dry_run=False))
                if opts.profile_dir is not None
                else None
            )
            return PatchResult(
                mode="in-place",
                source_app=str(resolved_src),
                target_app=str(final_target),
                version=version,
                already_patched=True,
                dry_run=False,
                backup_dir=str(backup_lookup[0]) if backup_lookup else None,
                sign_plan=dataclasses.asdict(sign_plan),
                nested_targets_signed=0,
                ast_summary={"skipped": True, "reason": "already_patched"},
                profile_setup=profile_setup,
                url_schemes=verified_schemes,
            )

    if opts.dry_run:
        verified_schemes = assert_required_url_schemes(
            resolved_src,
            stage="Preflight URL scheme check",
            info=info,
        )
        ast_summary = run_ast_patcher(resolved_src, opts.locale_dir, dry_run=True)
        nested = discover_nested_code_targets(resolved_src)
        profile_setup = (
            dataclasses.asdict(prepare_isolated_profile(opts.profile_dir, dry_run=True))
            if opts.profile_dir is not None
            else None
        )
        return PatchResult(
            mode="in-place" if in_place else "isolated-copy",
            source_app=str(resolved_src),
            target_app=str(final_target),
            version=version,
            already_patched=existing_marker is not None,
            dry_run=True,
            backup_dir=str(backup_slot_for(resolved_src, version, opts.backup_root)) if in_place else None,
            sign_plan=dataclasses.asdict(sign_plan),
            nested_targets_signed=len(nested),
            ast_summary=ast_summary,
            profile_setup=profile_setup,
            url_schemes=verified_schemes,
        )

    backup_dir: Path | None = None
    stage_source = resolved_src

    if in_place:
        if existing_marker is not None:
            backup_lookup = find_valid_backup(resolved_src, version, opts.backup_root)
            if backup_lookup is None:
                raise RaycastPatchError(
                    "Target app is already patched, and no complete original backup was found. "
                    "Reinstall official Raycast before re-patching."
                )
            backup_dir, _ = backup_lookup
            stage_source = backup_dir / "Raycast.app"
            assert_required_url_schemes(stage_source, stage="Preflight URL scheme check (backup source)")
        else:
            assert_required_url_schemes(resolved_src, stage="Preflight URL scheme check", info=info)
            backup_dir, _ = ensure_original_backup(resolved_src, version, opts.backup_root)
    else:
        assert_required_url_schemes(resolved_src, stage="Preflight URL scheme check", info=info)
        if final_target.exists() and not opts.force:
            raise RaycastPatchError(f"Output path already exists: {final_target}. Pass --force to replace it.")

    final_target.parent.mkdir(parents=True, exist_ok=True)
    staged_app = final_target.parent / f".{final_target.name}.raycast-zh-stage-{os.getpid()}-{int(time.time())}"
    try:
        clone_bundle(stage_source, staged_app)
        ast_summary = run_ast_patcher(staged_app, opts.locale_dir, dry_run=False)
        apply_isolation_options(staged_app, opts.bundle_id, opts.disable_updater)

        marker_payload = {
            "tool": "raycast-zh",
            "schemaVersion": 1,
            "locale": manifest.get("locale", "zh-CN"),
            "raycastVersion": version,
            "patchedAt": datetime.now(timezone.utc).isoformat(),
            "signMode": sign_plan.mode,
            "bundleId": opts.bundle_id or str(info.get("CFBundleIdentifier", "")),
            "updaterDisabled": opts.disable_updater,
            "localizedOccurrences": ast_summary.get("totalLocalizedOccurrences", 0),
        }
        marker_file = staged_app / PATCH_MARKER_REL
        marker_file.parent.mkdir(parents=True, exist_ok=True)
        marker_file.write_text(json.dumps(marker_payload, indent=2) + "\n", encoding="utf-8")

        nested_signed = resign_app_inside_out(staged_app, sign_plan)
        _atomic_swap_app(staged_app, final_target)
    except Exception:
        if staged_app.exists():
            shutil.rmtree(staged_app, ignore_errors=True)
        raise

    verified_schemes = assert_required_url_schemes(final_target, stage="Post-resign URL scheme verification")

    profile_setup = (
        dataclasses.asdict(prepare_isolated_profile(opts.profile_dir, dry_run=False))
        if opts.profile_dir is not None
        else None
    )

    return PatchResult(
        mode="in-place" if in_place else "isolated-copy",
        source_app=str(resolved_src),
        target_app=str(final_target),
        version=version,
        already_patched=False,
        dry_run=False,
        backup_dir=str(backup_dir) if backup_dir else None,
        sign_plan=dataclasses.asdict(sign_plan),
        nested_targets_signed=nested_signed,
        ast_summary=ast_summary,
        profile_setup=profile_setup,
        url_schemes=verified_schemes,
    )


def restore_app(app_path: Path, backup_root: Path, dry_run: bool = False) -> RestoreResult:
    resolved_target, info = validate_app_bundle(app_path)
    version = str(info.get("CFBundleShortVersionString", "unknown"))

    if not dry_run and is_app_running(resolved_target):
        raise RaycastPatchError("Raycast is currently running from the target bundle. Quit Raycast and retry.")

    backup_lookup = find_valid_backup(resolved_target, version, backup_root)
    if backup_lookup is None:
        raise RaycastPatchError(f"No complete backup found for {resolved_target} under {backup_root}.")

    backup_dir, meta = backup_lookup
    backup_app = backup_dir / "Raycast.app"
    expected_sha = meta.get("mainBinarySha256")
    actual_sha = sha256_file(backup_app / "Contents" / "MacOS" / "Raycast")
    if not expected_sha or actual_sha != expected_sha:
        raise RaycastPatchError(f"Backup integrity verification failed at {backup_dir} (SHA-256 mismatch).")

    backup_sig_valid, backup_sig_err, _, _ = inspect_signature(backup_app)
    if not backup_sig_valid:
        raise RaycastPatchError(f"Backup signature verification failed: {backup_sig_err}")

    if dry_run:
        return RestoreResult(
            target_app=str(resolved_target),
            version=str(meta.get("version", version)),
            dry_run=True,
            backup_dir=str(backup_dir),
            archived_backup_dir=None,
            signature_valid=True,
        )

    staged_restore = resolved_target.parent / f".{resolved_target.name}.raycast-zh-restore-{os.getpid()}-{int(time.time())}"
    try:
        clone_bundle(backup_app, staged_restore)
        _atomic_swap_app(staged_restore, resolved_target)
    except Exception:
        if staged_restore.exists():
            shutil.rmtree(staged_restore, ignore_errors=True)
        raise

    restored_valid, restored_err, _, _ = inspect_signature(resolved_target)
    if not restored_valid:
        raise RaycastPatchError(f"Restored app signature check failed: {restored_err}")

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    archived = backup_dir.with_name(f"{backup_dir.name}.restored.{timestamp}.{os.getpid()}")
    os.rename(backup_dir, archived)

    return RestoreResult(
        target_app=str(resolved_target),
        version=str(meta.get("version", version)),
        dry_run=False,
        backup_dir=str(backup_dir),
        archived_backup_dir=str(archived),
        signature_valid=True,
    )
