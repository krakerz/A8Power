"""InputPlumber controller emulation target over the system bus via busctl."""

import re
import shutil
from pathlib import Path

from . import sysio

BUS = "org.shadowblip.InputPlumber"
COMPOSITE_PATH = "/org/shadowblip/InputPlumber/CompositeDevice0"
COMPOSITE_IFACE = "org.shadowblip.Input.CompositeDevice"
TARGET_IFACE = "org.shadowblip.Input.Target"
_BIN_DIRS = ("/usr/bin", "/usr/local/bin", "/bin", "/usr/sbin", "/sbin")

TARGETS = ("xbox-elite", "ds5-edge", "deck")
DEFAULT_PROFILE_PATH = "/usr/share/inputplumber/profiles/default.yaml"
PROFILES = (
    ("gamepad", "Gamepad", DEFAULT_PROFILE_PATH),
    ("mouse", "Mouse & Keyboard", "/usr/share/inputplumber/profiles/mouse_keyboard_wasd.yaml"),
)
_NON_GAMEPAD = ("keyboard", "mouse", "touchpad", "touchscreen", "dbus", "null", "debug")

_UNAVAILABLE = {"available": False, "current": None, "targets": []}


def _get_prop(path: str, iface: str, prop: str) -> str | None:
    rc, out, _ = sysio.run(["busctl", "--system", "get-property", BUS, path, iface, prop])
    return out if rc == 0 else None


def _parse_str(out: str | None) -> str | None:
    if not out:
        return None
    m = re.search(r'"([^"]*)"', out)
    return m.group(1) if m else None


def _parse_str_list(out: str | None) -> list[str]:
    return re.findall(r'"([^"]*)"', out) if out else []


def _has_binary(name: str) -> bool:
    for d in _BIN_DIRS:
        if sysio.exists(f"{d}/{name}"):
            return True
    return sysio.ROOT == Path("/") and shutil.which(name) is not None


def _target_types() -> list[str] | None:
    if not _has_binary("inputplumber"):
        return None
    paths = _parse_str_list(_get_prop(COMPOSITE_PATH, COMPOSITE_IFACE, "TargetDevices"))
    if not paths:
        return None
    types: list[str] = []
    for path in paths:
        dt = _parse_str(_get_prop(path, TARGET_IFACE, "DeviceType"))
        if dt:
            types.append(dt)
    return types


def read_state() -> dict:
    types = _target_types()
    if types is None:
        return dict(_UNAVAILABLE)
    current = next((t for t in types if t not in _NON_GAMEPAD), None)
    return {"available": True, "current": current, "targets": list(TARGETS)}


def set_target(target: str) -> str | None:
    """None on success, otherwise an error message."""
    if target not in TARGETS:
        return f"Unknown controller target {target}"
    types = _target_types()
    if types is None:
        return "InputPlumber is not reachable"
    non_gamepad = [t for t in types if t in _NON_GAMEPAD]
    if not non_gamepad:
        non_gamepad = ["mouse", "keyboard"]
    args = [target, *non_gamepad]
    rc, _, err = sysio.run(
        [
            "busctl",
            "--system",
            "call",
            BUS,
            COMPOSITE_PATH,
            COMPOSITE_IFACE,
            "SetTargetDevices",
            "as",
            str(len(args)),
            *args,
        ]
    )
    return None if rc == 0 else f"Could not set controller target: {err.strip() or rc}"


def read_profile_state(steam_running: bool = False) -> dict:
    if not _has_binary("inputplumber"):
        return {
            "available": False,
            "current": None,
            "profiles": [],
            "steam_running": steam_running,
        }
    cur_path = _parse_str(_get_prop(COMPOSITE_PATH, COMPOSITE_IFACE, "ProfilePath"))
    avail_keys = [key for key, _label, path in PROFILES if sysio.exists(path)]
    current = next((key for key, _label, path in PROFILES if path == cur_path), None)
    available = bool(avail_keys) and cur_path is not None
    return {
        "available": available,
        "current": current,
        "profiles": avail_keys,
        "steam_running": steam_running,
    }


def load_profile_path(path: str) -> str | None:
    """None on success, otherwise an error message."""
    if not _has_binary("inputplumber"):
        return "InputPlumber is not reachable"
    if not sysio.exists(path):
        return f"Controller profile not found: {path}"
    rc, _, err = sysio.run(
        [
            "busctl",
            "--system",
            "call",
            BUS,
            COMPOSITE_PATH,
            COMPOSITE_IFACE,
            "LoadProfilePath",
            "s",
            path,
        ]
    )
    return None if rc == 0 else f"Could not set controller profile: {err.strip() or rc}"


def load_default_profile() -> str | None:
    return load_profile_path(DEFAULT_PROFILE_PATH)


def set_profile(profile: str) -> str | None:
    """None on success, otherwise an error message."""
    entry = next(((key, path) for key, _label, path in PROFILES if key == profile), None)
    if entry is None:
        return f"Unknown controller profile {profile}"
    _, path = entry
    return load_profile_path(path)
