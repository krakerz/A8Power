#!/usr/bin/env bash
set -euo pipefail

# Immutable-OS safe uninstaller for A8Power Desktop Mode.

FORCE_STANDALONE=0
NO_SYSTEMD=0
PURGE=0

usage() {
  cat <<'EOF'
Usage: uninstall-desktop.sh [OPTIONS]

Options:
  --standalone   Force standalone daemon and install directory removal
  --no-systemd   Skip stopping/disabling/removing a8powerd.service
  --purge        Also remove saved settings (a8power.json) from state dir
  -h, --help     Show this help message
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --standalone) FORCE_STANDALONE=1 ;;
    --no-systemd) NO_SYSTEMD=1 ;;
    --purge) PURGE=1 ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
  shift
done

if [ -n "${A8POWER_TARGET_USER:-}" ]; then
  TARGET_USER="$A8POWER_TARGET_USER"
elif [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != "root" ]; then
  TARGET_USER="$SUDO_USER"
else
  TARGET_USER="$(id -un)"
fi

PASSWD_ENTRY="$(getent passwd "$TARGET_USER" || true)"
if [ -n "$PASSWD_ENTRY" ]; then
  IFS=':' read -r _ _ USER_UID _ _ USER_HOME _ <<< "$PASSWD_ENTRY"
else
  USER_UID="$(id -u "$TARGET_USER" 2>/dev/null || id -u)"
  USER_HOME="${HOME:-/tmp}"
fi

if [ -n "${A8POWER_USER_HOME:-}" ]; then
  USER_HOME="$A8POWER_USER_HOME"
fi

STATE_DIR="${A8POWER_STATE_DIR:-/var/lib/a8power}"
SYSTEMD_DIR="${A8POWER_SYSTEMD_DIR:-/etc/systemd/system}"
STANDALONE_DIR="$USER_HOME/.local/share/a8power"

run_root() {
  if [ "$(id -u)" -eq 0 ]; then
    "$@"
  else
    sudo "$@"
  fi
}

# Stop any running desktop overlay process for the target user.
pkill -u "$USER_UID" -x a8power-desktop 2>/dev/null || true

rm -f \
  "$USER_HOME/.config/autostart/a8power-desktop.desktop" \
  "$USER_HOME/.local/share/applications/a8power-desktop.desktop"

if [ -f "$STATE_DIR/install.json" ] || [ -d "$STANDALONE_DIR" ] || [ "$FORCE_STANDALONE" -eq 1 ]; then
  if [ "$NO_SYSTEMD" -eq 0 ]; then
    run_root systemctl disable --now a8powerd.service 2>/dev/null || true
    run_root rm -f "$SYSTEMD_DIR/a8powerd.service"
    run_root systemctl daemon-reload 2>/dev/null || true
    run_root rm -f "$STATE_DIR/install.json"
    if [ "$PURGE" -eq 1 ]; then
      run_root rm -f "$STATE_DIR/a8power.json"
    fi
  else
    if [ -w "$STATE_DIR" ] || [ "$(id -u)" -eq 0 ]; then
      rm -f "$STATE_DIR/install.json"
      if [ "$PURGE" -eq 1 ]; then
        rm -f "$STATE_DIR/a8power.json"
      fi
    fi
  fi

  rm -rf "$STANDALONE_DIR"
fi

echo "A8Power desktop uninstall complete"
