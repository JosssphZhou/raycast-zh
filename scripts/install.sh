#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: install.sh [options]

Options:
  --repo-url <url>     Git clone URL when running outside a local checkout (or set RAYCAST_ZH_REPO_URL)
  --dir <path>         Target clone directory (default: ~/.local/share/raycast-zh)
  --ref <git-ref>      Git branch or tag to clone (default: main)
  --check-only         Only run `raycast-zh check` without patching
  -- [args...]         Extra arguments forwarded directly to `raycast-zh patch`

Examples:
  ./scripts/install.sh -- --dry-run
  ./scripts/install.sh -- --sign auto
  ./scripts/install.sh -- --output "$HOME/Applications/Raycast-ZH.app" --disable-updater
EOF
}

INSTALL_DIR="${RAYCAST_ZH_INSTALL_DIR:-$HOME/.local/share/raycast-zh}"
REPO_URL="${RAYCAST_ZH_REPO_URL:-}"
GIT_REF="${RAYCAST_ZH_REF:-main}"
CHECK_ONLY=0
FORWARD_ARGS=()

while [ $# -gt 0 ]; do
  case "$1" in
    --repo-url) REPO_URL="$2"; shift 2 ;;
    --dir) INSTALL_DIR="$2"; shift 2 ;;
    --ref) GIT_REF="$2"; shift 2 ;;
    --check-only) CHECK_ONLY=1; shift ;;
    -h|--help) usage; exit 0 ;;
    --) shift; FORWARD_ARGS+=("$@"); break ;;
    *) FORWARD_ARGS+=("$1"); shift ;;
  esac
done

CANDIDATE_ROOT=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
  SCRIPT_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  CANDIDATE_ROOT="$(cd -P "$SCRIPT_DIR/.." && pwd)"
fi

if [ -n "$CANDIDATE_ROOT" ] && [ -x "$CANDIDATE_ROOT/bin/raycast-zh" ] && [ -f "$CANDIDATE_ROOT/locales/zh-CN/manifest.json" ]; then
  REPO_ROOT="$CANDIDATE_ROOT"
else
  if [ -z "$REPO_URL" ]; then
    echo "Error: set --repo-url <git-url> or RAYCAST_ZH_REPO_URL when running install.sh outside a local checkout." >&2
    exit 1
  fi
  if [ -d "$INSTALL_DIR/.git" ]; then
    git -C "$INSTALL_DIR" fetch --depth 1 origin "$GIT_REF"
    git -C "$INSTALL_DIR" checkout -q FETCH_HEAD
  else
    mkdir -p "$(dirname "$INSTALL_DIR")"
    git clone --depth 1 --branch "$GIT_REF" "$REPO_URL" "$INSTALL_DIR"
  fi
  REPO_ROOT="$INSTALL_DIR"
fi

if ! command -v node >/dev/null 2>&1; then
  echo "Error: Node.js is required on PATH (e.g., brew install node)." >&2
  exit 1
fi
if ! command -v python3 >/dev/null 2>&1; then
  echo "Error: python3 is required on PATH." >&2
  exit 1
fi

SUBCOMMAND="patch"
if [ "$CHECK_ONLY" -eq 1 ]; then
  SUBCOMMAND="check"
fi

if [ "${#FORWARD_ARGS[@]}" -gt 0 ]; then
  exec "$REPO_ROOT/bin/raycast-zh" "$SUBCOMMAND" "${FORWARD_ARGS[@]}"
else
  exec "$REPO_ROOT/bin/raycast-zh" "$SUBCOMMAND"
fi
