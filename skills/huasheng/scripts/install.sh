#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
REPO_DIR="$(cd "${SKILL_DIR}/../.." && pwd)"

DEFAULT_REMOTE_SOURCE="git+https://github.com/22-ai-00/huasheng.git"

SKILL_ONLY=0
CLI_ONLY=0
TARGET="all"
CUSTOM_DIR=""
PACKAGE_SOURCE=""
WITH_GATEWAY=0
DRY_RUN=0

usage() {
  cat <<'EOF'
Usage: install.sh [OPTIONS]

Install the Huasheng (华盛通) AI skill symlinks and/or the `huasheng` CLI.

Options:
  --skill-only            Install AI skill symlinks only (skip CLI package install)
  --cli-only              Install the `huasheng` CLI only (skip skill symlinks)
  --target <TARGET>       Skill target: all | agents | gemini | claude | custom (default: all)
  --custom-dir <PATH>     Parent directory for custom target (required when --target custom)
  --source <PATH_OR_URL>  Python package path or git URL for CLI install
                          (default: local repo if pyproject.toml exists, else GitHub repo)
  --with-gateway          Also download and install HSOpenAPIGateway via `huasheng setup gateway-install`
  --dry-run               Print planned actions and exit 0 without modifying the filesystem
  -h, --help              Show this help message and exit

Skill symlink destinations:
  agents  -> ${HOME}/.agents/skills/huasheng
  gemini  -> ${HOME}/.gemini/config/skills/huasheng
  claude  -> ${HOME}/.claude/skills/huasheng
  custom  -> <PATH>/huasheng

CLI installation:
  Resolution order: --source > HUASHENG_PACKAGE_SOURCE > local repo > GitHub remote.
  Installer chain: uv tool install --force -> pipx install --force -> pip/pip3 install --user.
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --skill-only)
      SKILL_ONLY=1
      shift
      ;;
    --cli-only)
      CLI_ONLY=1
      shift
      ;;
    --target)
      if [ "$#" -lt 2 ]; then
        echo "Error: --target requires a value" >&2
        exit 2
      fi
      TARGET="$2"
      shift 2
      ;;
    --target=*)
      TARGET="${1#*=}"
      shift
      ;;
    --custom-dir)
      if [ "$#" -lt 2 ]; then
        echo "Error: --custom-dir requires a path" >&2
        exit 2
      fi
      CUSTOM_DIR="$2"
      shift 2
      ;;
    --custom-dir=*)
      CUSTOM_DIR="${1#*=}"
      shift
      ;;
    --source)
      if [ "$#" -lt 2 ]; then
        echo "Error: --source requires a path or URL" >&2
        exit 2
      fi
      PACKAGE_SOURCE="$2"
      shift 2
      ;;
    --source=*)
      PACKAGE_SOURCE="${1#*=}"
      shift
      ;;
    --with-gateway)
      WITH_GATEWAY=1
      shift
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Error: Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [ "$SKILL_ONLY" -eq 1 ] && [ "$CLI_ONLY" -eq 1 ]; then
  echo "Error: --skill-only and --cli-only cannot be used together" >&2
  exit 2
fi

case "$TARGET" in
  all|agents|gemini|claude|custom)
    ;;
  *)
    echo "Error: Invalid --target '$TARGET' (expected: all, agents, gemini, claude, custom)" >&2
    exit 2
    ;;
esac

if [ "$TARGET" = "custom" ] && [ -z "$CUSTOM_DIR" ]; then
  echo "Error: --custom-dir <PATH> is required when --target custom is specified" >&2
  exit 2
fi

if [ ! -f "${SKILL_DIR}/SKILL.md" ]; then
  echo "Error: Skill definition not found at ${SKILL_DIR}/SKILL.md" >&2
  exit 1
fi

run_cmd() {
  if [ "$DRY_RUN" -eq 1 ]; then
    echo "[dry-run] $*"
  else
    "$@"
  fi
}

install_symlink() {
  local dest="$1"
  local parent_dir
  parent_dir="$(dirname "$dest")"

  if [ -d "$dest" ] && [ ! -L "$dest" ]; then
    echo "Error: Destination exists as a non-symlink directory: $dest" >&2
    echo "Please remove or back it up manually before installing the symlink." >&2
    exit 1
  fi

  run_cmd mkdir -p "$parent_dir"
  run_cmd ln -sfn "$SKILL_DIR" "$dest"
  if [ "$DRY_RUN" -eq 0 ]; then
    echo "Installed skill symlink: $dest -> $SKILL_DIR"
  fi
}

if [ "$CLI_ONLY" -eq 0 ]; then
  case "$TARGET" in
    all)
      install_symlink "${HOME}/.agents/skills/huasheng"
      install_symlink "${HOME}/.gemini/config/skills/huasheng"
      install_symlink "${HOME}/.claude/skills/huasheng"
      ;;
    agents)
      install_symlink "${HOME}/.agents/skills/huasheng"
      ;;
    gemini)
      install_symlink "${HOME}/.gemini/config/skills/huasheng"
      ;;
    claude)
      install_symlink "${HOME}/.claude/skills/huasheng"
      ;;
    custom)
      install_symlink "${CUSTOM_DIR%/}/huasheng"
      ;;
  esac
fi

if [ "$SKILL_ONLY" -eq 0 ]; then
  if [ -n "$PACKAGE_SOURCE" ]; then
    PKG_SRC="$PACKAGE_SOURCE"
  elif [ -n "${HUASHENG_PACKAGE_SOURCE:-}" ]; then
    PKG_SRC="${HUASHENG_PACKAGE_SOURCE}"
  elif [ -f "${REPO_DIR}/pyproject.toml" ]; then
    PKG_SRC="$REPO_DIR"
  else
    PKG_SRC="$DEFAULT_REMOTE_SOURCE"
  fi

  if command -v uv >/dev/null 2>&1; then
    run_cmd uv tool install --force "$PKG_SRC"
  elif command -v pipx >/dev/null 2>&1; then
    run_cmd pipx install --force "$PKG_SRC"
  elif command -v pip >/dev/null 2>&1; then
    run_cmd pip install --user "$PKG_SRC"
  elif command -v pip3 >/dev/null 2>&1; then
    run_cmd pip3 install --user "$PKG_SRC"
  else
    if [ "$DRY_RUN" -eq 1 ]; then
      echo "[dry-run] uv tool install --force $PKG_SRC (fallback: pipx install --force / pip install --user $PKG_SRC)"
    else
      echo "Error: Neither 'uv', 'pipx', nor 'pip'/'pip3' was found on PATH." >&2
      exit 1
    fi
  fi

  if [ "$DRY_RUN" -eq 0 ] && ! command -v huasheng >/dev/null 2>&1; then
    echo "Note: 'huasheng' is not currently on PATH. Add \$HOME/.local/bin to your PATH, e.g.:"
    echo "  export PATH=\"\$HOME/.local/bin:\$PATH\""
  fi

  if [ "$WITH_GATEWAY" -eq 1 ]; then
    if [ "$DRY_RUN" -eq 1 ]; then
      echo "[dry-run] huasheng --format json setup gateway-install"
    elif command -v huasheng >/dev/null 2>&1; then
      run_cmd huasheng --format json setup gateway-install
    elif [ -x "${HOME}/.local/bin/huasheng" ]; then
      run_cmd "${HOME}/.local/bin/huasheng" --format json setup gateway-install
    else
      echo "Error: 'huasheng' binary not found after CLI install; cannot run setup gateway-install." >&2
      exit 1
    fi
  fi
fi

if [ "$DRY_RUN" -eq 1 ]; then
  echo "[dry-run] No filesystem changes were made."
else
  echo "Done. Run 'huasheng onboard' (first-time interactive setup) or 'huasheng --format json doctor' to verify."
fi
