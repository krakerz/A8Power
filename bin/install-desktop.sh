#!/usr/bin/env bash
set -euo pipefail

# Immutable-OS safe installer for A8Power Desktop Mode (CachyOS, Bazzite, SteamOS).
# Zero writes under /usr; keeps all binaries under the user home and service metadata
# under /etc/systemd/system and /var/lib/a8power (or overridden test paths).

MODE=""
NO_SYSTEMD=0
NO_LAUNCH=0
ALLOW_MISSING_BINARY=0

usage() {
  cat <<'EOF'
Usage: install-desktop.sh [OPTIONS]

Options:
  --standalone            Install bundle to ~/.local/share/a8power and register a8powerd.service
  --decky                 Use the existing Decky plugin directory (no a8powerd.service)
  --no-systemd            Skip /var/lib/a8power and systemd unit setup
  --no-launch             Do not start or restart a8power-desktop after install
  --allow-missing-binary  Warn instead of failing when bin/a8power-desktop is absent
  -h, --help              Show this help message
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --standalone) MODE="standalone" ;;
    --decky) MODE="decky" ;;
    --no-systemd) NO_SYSTEMD=1 ;;
    --no-launch) NO_LAUNCH=1 ;;
    --allow-missing-binary) ALLOW_MISSING_BINARY=1 ;;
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

BUNDLE_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [ -n "${A8POWER_TARGET_USER:-}" ]; then
  TARGET_USER="$A8POWER_TARGET_USER"
elif [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != "root" ]; then
  TARGET_USER="$SUDO_USER"
else
  TARGET_USER="$(id -un)"
fi

PASSWD_ENTRY="$(getent passwd "$TARGET_USER" || true)"
if [ -n "$PASSWD_ENTRY" ]; then
  IFS=':' read -r _ _ USER_UID USER_GID _ USER_HOME _ <<< "$PASSWD_ENTRY"
else
  USER_UID="$(id -u "$TARGET_USER" 2>/dev/null || id -u)"
  USER_GID="$(id -g "$TARGET_USER" 2>/dev/null || id -g)"
  USER_HOME="${HOME:-/tmp}"
fi

if [ -n "${A8POWER_USER_HOME:-}" ]; then
  USER_HOME="$A8POWER_USER_HOME"
fi

STATE_DIR="${A8POWER_STATE_DIR:-/var/lib/a8power}"
SYSTEMD_DIR="${A8POWER_SYSTEMD_DIR:-/etc/systemd/system}"

if [ -z "$MODE" ]; then
  if [[ "$BUNDLE_ROOT" == */plugins/A8Power ]] && [ -f "$BUNDLE_ROOT/main.py" ]; then
    MODE="decky"
  else
    MODE="standalone"
  fi
fi

if [ "$MODE" = "decky" ]; then
  INSTALL_DIR="$BUNDLE_ROOT"
else
  INSTALL_DIR="$USER_HOME/.local/share/a8power"
fi

run_root() {
  if [ "$(id -u)" -eq 0 ]; then
    "$@"
  else
    sudo "$@"
  fi
}

maybe_chown() {
  if [ "$(id -u)" -eq 0 ]; then
    chown "$@"
  fi
}

if [ "$MODE" = "standalone" ]; then
  if [ ! -f "$BUNDLE_ROOT/bin/a8powerd" ] || [ ! -d "$BUNDLE_ROOT/py_modules/a8power" ]; then
    echo "Error: bundle is missing bin/a8powerd or py_modules/a8power under $BUNDLE_ROOT" >&2
    exit 1
  fi

  if [ ! -f "$BUNDLE_ROOT/bin/a8power-desktop" ]; then
    if [ "$ALLOW_MISSING_BINARY" -eq 1 ]; then
      echo "Warning: bin/a8power-desktop not found in $BUNDLE_ROOT (continuing due to --allow-missing-binary)" >&2
    else
      echo "Error: bin/a8power-desktop not found in $BUNDLE_ROOT (build it first or pass --allow-missing-binary)" >&2
      exit 1
    fi
  fi

  INSTALL_PARENT="$USER_HOME/.local/share"
  STAGE_DIR="$INSTALL_PARENT/.a8power.install-stage"
  PREV_DIR="$INSTALL_PARENT/.a8power.prev"

  mkdir -p "$INSTALL_PARENT"
  rm -rf "$STAGE_DIR"
  mkdir -p "$STAGE_DIR"

  for item in main.py package.json plugin.json CHANGELOG.md LICENSE LICENSES py_modules bin dist; do
    if [ -e "$BUNDLE_ROOT/$item" ]; then
      cp -a "$BUNDLE_ROOT/$item" "$STAGE_DIR/$item"
    fi
  done

  find "$STAGE_DIR" -name '__pycache__' -type d -exec rm -rf {} + 2>/dev/null || true
  find "$STAGE_DIR" -name '*.pyc' -type f -delete 2>/dev/null || true

  if [ -d "$STAGE_DIR/bin" ]; then
    find "$STAGE_DIR/bin" -maxdepth 1 -type f -exec chmod 0755 {} +
  fi

  maybe_chown -R "$USER_UID:$USER_GID" "$STAGE_DIR"

  rm -rf "$PREV_DIR"
  if [ -d "$INSTALL_DIR" ]; then
    mv "$INSTALL_DIR" "$PREV_DIR"
  fi

  if ! mv "$STAGE_DIR" "$INSTALL_DIR"; then
    if [ -d "$PREV_DIR" ]; then
      mv "$PREV_DIR" "$INSTALL_DIR"
    fi
    rm -rf "$STAGE_DIR"
    echo "Error: failed to swap staged install into $INSTALL_DIR" >&2
    exit 1
  fi
  rm -rf "$PREV_DIR"
  maybe_chown -R "$USER_UID:$USER_GID" "$INSTALL_DIR"

  if [ "$NO_SYSTEMD" -eq 0 ]; then
    TMP_META="$(mktemp -d)"
    trap 'rm -rf "$TMP_META"' EXIT

    run_root mkdir -p "$STATE_DIR"
    run_root chmod 0755 "$STATE_DIR"

    if [ ! -f "$STATE_DIR/a8power.json" ]; then
      for legacy in \
        "$USER_HOME/homebrew/settings/A8Power/a8power.json" \
        "$USER_HOME/homebrew/settings/ClawPower/a8power.json"; do
        if [ -f "$legacy" ]; then
          run_root cp -a "$legacy" "$STATE_DIR/a8power.json"
          run_root chmod 0644 "$STATE_DIR/a8power.json"
          break
        fi
      done
    fi

    python3 - "$TMP_META/install.json" "$INSTALL_DIR" "$TARGET_USER" "$USER_UID" "$USER_HOME" <<'PY'
import json, sys
out, desktop_dir, user, uid, home = sys.argv[1:]
with open(out, "w", encoding="utf-8") as fh:
    json.dump(
        {
            "mode": "standalone",
            "desktop_dir": desktop_dir,
            "user": user,
            "uid": int(uid),
            "home": home,
        },
        fh,
        indent=2,
    )
    fh.write("\n")
PY

    run_root install -m 0644 "$TMP_META/install.json" "$STATE_DIR/.install.json.tmp"
    run_root mv "$STATE_DIR/.install.json.tmp" "$STATE_DIR/install.json"

    cat > "$TMP_META/a8powerd.service" <<EOF
[Unit]
Description=A8Power hardware control daemon for MSI Claw A8
After=multi-user.target

[Service]
Type=simple
ExecStart=${INSTALL_DIR}/bin/a8powerd
RuntimeDirectory=a8power
RuntimeDirectoryMode=0755
Restart=on-failure
RestartSec=2

[Install]
WantedBy=multi-user.target
EOF

    run_root mkdir -p "$SYSTEMD_DIR"
    run_root install -m 0644 "$TMP_META/a8powerd.service" "$SYSTEMD_DIR/a8powerd.service"
    run_root systemctl daemon-reload
    run_root systemctl enable --now a8powerd.service
  fi
fi

AUTOSTART_DIR="$USER_HOME/.config/autostart"
APPS_DIR="$USER_HOME/.local/share/applications"
AUTOSTART_FILE="$AUTOSTART_DIR/a8power-desktop.desktop"
APP_FILE="$APPS_DIR/a8power-desktop.desktop"

mkdir -p "$AUTOSTART_DIR" "$APPS_DIR"

cat > "$AUTOSTART_FILE" <<EOF
[Desktop Entry]
Type=Application
Name=A8Power Desktop Overlay
Comment=Background overlay and system tray for MSI Claw A8
Exec=${INSTALL_DIR}/bin/a8power-desktop
Terminal=false
NoDisplay=true
X-GNOME-Autostart-enabled=true
EOF

cat > "$APP_FILE" <<EOF
[Desktop Entry]
Type=Application
Name=A8Power
Comment=MSI Claw A8 power, fan, battery, and controller overlay
Exec=${INSTALL_DIR}/bin/a8power-desktop --toggle
Categories=System;Settings;HardwareSettings;
Terminal=false
EOF

chmod 0644 "$AUTOSTART_FILE" "$APP_FILE"
maybe_chown "$USER_UID:$USER_GID" "$AUTOSTART_DIR" "$APPS_DIR" "$AUTOSTART_FILE" "$APP_FILE"

if [ "$NO_LAUNCH" -eq 0 ] && [ -x "$INSTALL_DIR/bin/a8power-desktop" ] && { [ -n "${WAYLAND_DISPLAY:-}" ] || [ -n "${DISPLAY:-}" ]; }; then
  pkill -u "$USER_UID" -f "$INSTALL_DIR/bin/a8power-desktop" 2>/dev/null || true
  if [ "$(id -u)" -eq 0 ] && [ "$USER_UID" -ne 0 ]; then
    env_args=()
    [ -n "${WAYLAND_DISPLAY:-}" ] && env_args+=("WAYLAND_DISPLAY=$WAYLAND_DISPLAY")
    [ -n "${DISPLAY:-}" ] && env_args+=("DISPLAY=$DISPLAY")
    [ -n "${XDG_RUNTIME_DIR:-}" ] && env_args+=("XDG_RUNTIME_DIR=$XDG_RUNTIME_DIR")
    runuser -u "$TARGET_USER" -- env "${env_args[@]}" nohup "$INSTALL_DIR/bin/a8power-desktop" >/dev/null 2>&1 &
  else
    nohup "$INSTALL_DIR/bin/a8power-desktop" >/dev/null 2>&1 &
  fi
fi

echo "A8Power desktop setup complete (mode=$MODE, install_dir=$INSTALL_DIR)"
