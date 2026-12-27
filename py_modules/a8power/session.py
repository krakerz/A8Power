"""Session mode detection, /proc process matching, and desktop overlay control."""

from __future__ import annotations

import json
import os
import pwd
import signal
import subprocess
from pathlib import Path

STATE_DIR_ENV = "A8POWER_STATE_DIR"
DEFAULT_STATE_DIR = "/var/lib/a8power"
SESSION_MODE_ENV = "A8POWER_SESSION_MODE"
DESKTOP_BIN_NAME = "a8power-desktop"
AUTOSTART_NAME = "a8power-desktop.desktop"
MAX_PROCESS_NAMES = 16

_DESKTOP_SHELLS = frozenset(
    {
        "kwin_wayland",
        "kwin_x11",
        "plasmashell",
        "gnome-shell",
        "mutter",
        "Hyprland",
        "sway",
        "xfwm4",
    }
)


def state_dir() -> Path:
    return Path(os.environ.get(STATE_DIR_ENV) or DEFAULT_STATE_DIR)


def read_install_record(sdir: Path | None = None) -> dict | None:
    path = (sdir or state_dir()) / "install.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return ""


def _read_cmdline(path: Path) -> list[str]:
    try:
        raw = path.read_bytes()
    except OSError:
        return []
    return [tok.decode("utf-8", errors="ignore") for tok in raw.split(b"\x00") if tok]


def _basename(token: str) -> str:
    # Strip both POSIX '/' and Windows '\' prefixes so Proton/Wine exe paths match cleanly.
    name = token.replace("\\", "/").rsplit("/", 1)[-1].strip().lower()
    return name


def clean_process_names(raw: list[str] | None) -> list[str]:
    """Normalize process rules into deduplicated lowercase basenames (max 16)."""
    if not raw:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            continue
        name = _basename(item)
        if not name or name in seen:
            continue
        seen.add(name)
        out.append(name)
        if len(out) >= MAX_PROCESS_NAMES:
            break
    return out


def is_steam_gamemode(proc_root: Path = Path("/proc")) -> bool:
    """True when running under Steam Game Mode (gamescope session), not a desktop compositor."""
    override = os.environ.get(SESSION_MODE_ENV)
    if override == "game":
        return True
    if override == "desktop":
        return False

    has_gamescope = False
    has_desktop_shell = False
    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return False

    for entry in entries:
        if not entry.name.isdigit():
            continue
        comm = _read_text(entry / "comm")
        if comm == "gamescope-session":
            return True
        if comm in ("gamescope", "gamescope-wl"):
            args = _read_cmdline(entry / "cmdline")
            if "-e" in args or "--steam" in args:
                return True
            has_gamescope = True
        elif comm in _DESKTOP_SHELLS:
            has_desktop_shell = True

    return has_gamescope and not has_desktop_shell


def is_steam_running(proc_root: Path = Path("/proc")) -> bool:
    """True when a process with exact comm 'steam' is running."""
    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return False
    for entry in entries:
        if entry.name.isdigit() and _read_text(entry / "comm") == "steam":
            return True
    return False


_EXCLUDED_APP_UNITS: tuple[str, ...] = (
    "app-dbus",
    "app-a8power",
    r"app-arch\x2dupdate",
    "app-org.kde.kdeconnect",
    "app-xembedsniproxy",
    "app-gmenudbusmenuproxy",
    "app-kaccess",
    "app-polkit",
    "app-org_kde_powerdevil",
    "app-plasma",
    "app-at-spi",
)

_IGNORED_APP_NAMES = frozenset(
    {
        "sh",
        "bash",
        "zsh",
        "env",
        "cat",
        "sleep",
        "chrome_crashpad",
        "chrome_crashpad_handler",
        "chrome-sandbox",
        "exe",
        "nacl_helper",
        "zygote",
        "xdg-dbus-proxy",
        "bwrap",
        "python3",
        "python",
    }
)


def running_process_names(proc_root: Path = Path("/proc")) -> set[str]:
    """Collect lowercase basenames from /proc/<pid>/comm and non-flag cmdline tokens."""
    names: set[str] = set()
    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return names

    for entry in entries:
        if not entry.name.isdigit():
            continue
        comm = _read_text(entry / "comm")
        if comm:
            base = _basename(comm)
            if base:
                names.add(base)
        for tok in _read_cmdline(entry / "cmdline"):
            if tok.startswith("-"):
                continue
            base = _basename(tok)
            if base:
                names.add(base)
    return names


def running_desktop_apps(proc_root: Path = Path("/proc")) -> list[str]:
    """Return deduplicated, sorted normalized names of running foreground desktop apps."""
    apps: set[str] = set()
    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return []

    for entry in entries:
        if not entry.name.isdigit():
            continue
        cgroup = _read_text(entry / "cgroup")
        if "/app.slice/app-" not in cgroup:
            continue
        unit = ""
        for line in cgroup.splitlines():
            if "/app.slice/app-" in line:
                unit = line.split("/app.slice/", 1)[1].split("/", 1)[0].strip()
                break
        if not unit or any(excluded in unit for excluded in _EXCLUDED_APP_UNITS):
            continue

        cmdline = _read_cmdline(entry / "cmdline")
        name = ""
        if cmdline and not cmdline[0].startswith("-"):
            # Chromium/Electron processes often join argv with spaces instead of NUL bytes.
            argv0 = cmdline[0].split(None, 1)[0] if " " in cmdline[0] else cmdline[0]
            name = _basename(argv0)
        if not name:
            comm = _read_text(entry / "comm")
            if comm:
                name = _basename(comm)
        if name and name not in _IGNORED_APP_NAMES:
            apps.add(name)

    return sorted(apps)


def match_preset(presets: dict[str, dict], running: set[str]) -> tuple[str | None, str | None]:
    """Match the first preset whose process_names intersect running (non-default keys first)."""
    order = sorted(k for k in presets if k != "default")
    if "default" in presets and presets["default"].get("process_names"):
        order.append("default")
    for key in order:
        rules = presets[key].get("process_names") or []
        for raw_name in rules:
            if not isinstance(raw_name, str):
                continue
            target = raw_name.strip().lower()
            if target and target in running:
                return (key, target)
    return (None, None)


def _gid_for_uid(uid: int) -> int:
    try:
        return pwd.getpwuid(uid).pw_gid
    except KeyError:
        return uid


def resolve_desktop_user(decky_home: str, sdir: Path | None = None) -> tuple[int, int, Path] | None:
    """Resolve (uid, gid, home_path) for the desktop user (uid >= 1000)."""
    rec = read_install_record(sdir)
    if rec:
        uid = rec.get("uid")
        home = rec.get("home")
        if isinstance(uid, int) and not isinstance(uid, bool) and uid >= 1000 and isinstance(home, str) and home:
            return (uid, _gid_for_uid(uid), Path(home))

    if decky_home:
        for candidate in (Path(decky_home), Path(decky_home).parent):
            try:
                st = os.stat(candidate)
            except OSError:
                continue
            if st.st_uid >= 1000:
                try:
                    home = Path(pwd.getpwuid(st.st_uid).pw_dir)
                except KeyError:
                    home = candidate.parent if candidate == Path(decky_home) else candidate
                return (st.st_uid, st.st_gid, home)

    run_user = Path("/run/user")
    if run_user.is_dir():
        try:
            uids = sorted(int(p.name) for p in run_user.iterdir() if p.name.isdigit() and int(p.name) >= 1000)
        except OSError:
            uids = []
        for uid in uids:
            try:
                pw = pwd.getpwuid(uid)
                return (uid, pw.pw_gid, Path(pw.pw_dir))
            except KeyError:
                continue

    euid = os.geteuid()
    if euid >= 1000:
        return (euid, os.getegid(), Path.home())
    return None


def find_overlay_binary(
    plugin_dir: Path,
    decky_home: str,
    sdir: Path | None = None,
    *,
    prefer_standalone: bool = True,
) -> Path | None:
    """Locate the compiled a8power-desktop binary."""
    candidates: list[Path] = []
    rec = read_install_record(sdir)
    standalone_dirs: list[Path] = []
    if rec and isinstance(rec.get("desktop_dir"), str) and rec["desktop_dir"]:
        standalone_dirs.append(Path(rec["desktop_dir"]))
    user = resolve_desktop_user(decky_home, sdir)
    if user is not None:
        standalone_dirs.append(user[2] / ".local" / "share" / "a8power")

    standalone_bins = [d / "bin" / DESKTOP_BIN_NAME for d in standalone_dirs]
    plugin_bin = plugin_dir / "bin" / DESKTOP_BIN_NAME
    if prefer_standalone:
        candidates.extend(standalone_bins)
        candidates.append(plugin_bin)
    else:
        candidates.append(plugin_bin)
        candidates.extend(standalone_bins)

    for path in candidates:
        if path.is_file():
            return path
    return None


def is_overlay_running(proc_root: Path = Path("/proc")) -> bool:
    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return False
    for entry in entries:
        if entry.name.isdigit() and _read_text(entry / "comm") == DESKTOP_BIN_NAME:
            return True
    return False


def overlay_status(plugin_dir: Path, decky_home: str, proc_root: Path = Path("/proc")) -> dict:
    from . import updater

    user = resolve_desktop_user(decky_home)
    binary = find_overlay_binary(plugin_dir, decky_home)
    autostart = False
    if user is not None:
        autostart = (user[2] / ".config" / "autostart" / AUTOSTART_NAME).is_file()
    targets = updater.discover_targets(plugin_dir, decky_home)
    return {
        "supported": True,
        "binary_present": binary is not None and binary.is_file(),
        "autostart": autostart,
        "running": is_overlay_running(proc_root),
        "targets": [t["kind"] for t in targets],
        "qam_shortcut": "Quick Settings (QAM)",
    }


def _desktop_entry(binary: Path) -> str:
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=A8Power Desktop Overlay\n"
        f"Exec={binary}\n"
        "Terminal=false\n"
        "NoDisplay=true\n"
        "X-KDE-autostart-phase=2\n"
    )


def _chown_if_root(path: Path, uid: int, gid: int) -> None:
    if os.geteuid() == 0:
        try:
            os.chown(path, uid, gid)
        except OSError:
            pass


def ensure_bin_executable(plugin_dir: Path, extra_binary: Path | None = None) -> None:
    """Restore +x on bin/* helpers when extracted by an older updater (e.g. 1.0.1)."""
    targets: list[Path] = []
    bin_dir = plugin_dir / "bin"
    if bin_dir.is_dir():
        try:
            targets.extend(p for p in bin_dir.iterdir() if p.is_file())
        except OSError:
            pass
    if extra_binary is not None and extra_binary.is_file():
        targets.append(extra_binary)
    for path in targets:
        try:
            mode = path.stat().st_mode & 0o7777
            if (mode & 0o111) != 0o111:
                path.chmod(mode | 0o755)
        except OSError:
            pass


def _detect_wayland_display(runtime: Path) -> str | None:
    if (runtime / "wayland-0").exists():
        return "wayland-0"
    try:
        candidates = sorted(
            p.name
            for p in runtime.iterdir()
            if p.name.startswith("wayland-") and not p.name.endswith(".lock")
        )
    except OSError:
        return None
    return candidates[0] if candidates else None


def _spawn_overlay(binary: Path, uid: int, gid: int, home: Path) -> None:
    runtime = Path(f"/run/user/{uid}")
    if not runtime.is_dir():
        return
    env = {
        "HOME": str(home),
        "XDG_RUNTIME_DIR": str(runtime),
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
    }
    wayland_display = _detect_wayland_display(runtime)
    if wayland_display:
        env["WAYLAND_DISPLAY"] = wayland_display
    if (runtime / "bus").exists():
        env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={runtime}/bus"
    if os.environ.get("DISPLAY"):
        env["DISPLAY"] = os.environ["DISPLAY"]

    preexec = None
    if os.geteuid() == 0:

        def _drop() -> None:
            os.setgid(gid)
            os.setuid(uid)

        preexec = _drop

    subprocess.Popen(
        [str(binary)],
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        preexec_fn=preexec,
    )


def _terminate_overlay(uid: int, proc_root: Path = Path("/proc")) -> None:
    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return
    for entry in entries:
        if not entry.name.isdigit():
            continue
        if _read_text(entry / "comm") != DESKTOP_BIN_NAME:
            continue
        try:
            st = os.stat(entry)
        except OSError:
            continue
        if st.st_uid not in (uid, 0):
            continue
        try:
            os.kill(int(entry.name), signal.SIGTERM)
        except OSError:
            pass


def set_overlay_enabled(
    enabled: bool,
    plugin_dir: Path,
    decky_home: str,
    proc_root: Path = Path("/proc"),
) -> str | None:
    user = resolve_desktop_user(decky_home)
    if user is None:
        return "Could not determine desktop user account"
    uid, gid, home = user
    autostart_path = home / ".config" / "autostart" / AUTOSTART_NAME

    if not enabled:
        autostart_path.unlink(missing_ok=True)
        _terminate_overlay(uid, proc_root)
        return None

    binary = find_overlay_binary(plugin_dir, decky_home, prefer_standalone=True)
    if binary is None or not binary.is_file():
        return "a8power-desktop binary is not installed"

    ensure_bin_executable(plugin_dir, binary)

    try:
        config_dir = home / ".config"
        config_dir.mkdir(parents=True, exist_ok=True)
        _chown_if_root(config_dir, uid, gid)
        autostart_path.parent.mkdir(parents=True, exist_ok=True)
        _chown_if_root(autostart_path.parent, uid, gid)
        autostart_path.write_text(_desktop_entry(binary), encoding="utf-8")
        _chown_if_root(autostart_path, uid, gid)
    except OSError as exc:
        return f"Could not write autostart entry: {exc}"

    if not is_overlay_running(proc_root):
        try:
            _spawn_overlay(binary, uid, gid, home)
        except OSError as exc:
            return f"Could not start a8power-desktop: {exc}"
    return None
