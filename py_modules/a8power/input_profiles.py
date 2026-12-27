"""Curated Desktop Mode InputPlumber controller profiles and deterministic YAML emitter."""

from __future__ import annotations

import copy
import json
import os
import re
import tempfile
from pathlib import Path

from . import session

LEFT_STICK_MODES: tuple[tuple[str, str], ...] = (
    ("default", "Gamepad"),
    ("wasd", "WASD"),
    ("arrows", "Arrow Keys"),
    ("mouse", "Mouse Cursor"),
    ("scroll", "Scroll Wheel"),
)

RIGHT_STICK_MODES: tuple[tuple[str, str], ...] = (
    ("default", "Gamepad"),
    ("mouse", "Mouse Cursor"),
    ("scroll", "Scroll Wheel"),
    ("arrows", "Arrow Keys"),
    ("wasd", "WASD"),
)

DPAD_MODES: tuple[tuple[str, str], ...] = (
    ("default", "Gamepad"),
    ("arrows", "Arrow Keys"),
    ("wasd", "WASD"),
)

MOUSE_SENSITIVITY_MIN = 200
MOUSE_SENSITIVITY_MAX = 2400
MOUSE_SENSITIVITY_STEP = 50
MOUSE_SENSITIVITY_DEFAULT = 800

ACTION_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("presets", "Presets"),
    ("mouse", "Mouse"),
    ("letters", "Letters"),
    ("numbers", "Numbers"),
    ("function", "Function"),
    ("navigation", "Navigation"),
    ("symbols", "Symbols"),
    ("numpad", "Numpad"),
    ("media", "Media"),
    ("modifiers", "Modifiers"),
    ("gamepad", "Gamepad"),
)

# (slot_id, ui_label, inputplumber_name)
BUTTON_SLOTS: tuple[tuple[str, str, str], ...] = (
    ("a", "A", "South"),
    ("b", "B", "East"),
    ("x", "X", "North"),
    ("y", "Y", "West"),
    ("lb", "LB", "LeftBumper"),
    ("rb", "RB", "RightBumper"),
    ("lt", "LT", "LeftTrigger"),
    ("rt", "RT", "RightTrigger"),
    ("l3", "L3", "LeftStick"),
    ("r3", "R3", "RightStick"),
    ("m1", "M1 (Right Back)", "RightPaddle1"),
    ("m2", "M2 (Left Back)", "LeftPaddle1"),
    ("start", "Start", "Start"),
    ("select", "Select", "Select"),
)

_TRIGGER_SLOTS = frozenset({"lt", "rt"})
_TRIGGER_DEADZONE = 0.2
_AXIS_KEY_DEADZONE = 0.3
_SCROLL_DEADZONE = 0.35

_LEGACY_MOUSE_SPEEDS: dict[str, int] = {
    "mouse_slow": 450,
    "mouse_medium": 800,
    "mouse_fast": 1300,
}

_DIR_KEYS: dict[str, tuple[tuple[str, str], ...]] = {
    "wasd": (("left", "KeyA"), ("right", "KeyD"), ("up", "KeyW"), ("down", "KeyS")),
    "arrows": (("left", "KeyLeft"), ("right", "KeyRight"), ("up", "KeyUp"), ("down", "KeyDown")),
}

_DPAD_KEYS: dict[str, tuple[tuple[str, str], ...]] = {
    "arrows": (
        ("DPadUp", "KeyUp"),
        ("DPadDown", "KeyDown"),
        ("DPadLeft", "KeyLeft"),
        ("DPadRight", "KeyRight"),
    ),
    "wasd": (
        ("DPadUp", "KeyW"),
        ("DPadDown", "KeyS"),
        ("DPadLeft", "KeyA"),
        ("DPadRight", "KeyD"),
    ),
}

# (action_id, ui_label, category, target_events | None). None omits mapping for native passthrough.
BUTTON_ACTIONS: tuple[tuple[str, str, str, list[dict] | None], ...] = (
    # Presets
    ("default", "Default (Gamepad)", "presets", None),
    ("disabled", "Disabled", "presets", []),
    ("browser_back", "Back (Alt+Left)", "presets", [{"keyboard": "KeyLeftAlt"}, {"keyboard": "KeyLeft"}]),
    ("browser_forward", "Forward (Alt+Right)", "presets", [{"keyboard": "KeyLeftAlt"}, {"keyboard": "KeyRight"}]),
    ("next_tab", "Next Tab (Ctrl+Tab)", "presets", [{"keyboard": "KeyLeftCtrl"}, {"keyboard": "KeyTab"}]),
    (
        "prev_tab",
        "Prev Tab (Ctrl+Shift+Tab)",
        "presets",
        [{"keyboard": "KeyLeftCtrl"}, {"keyboard": "KeyLeftShift"}, {"keyboard": "KeyTab"}],
    ),
    ("close_tab", "Close Tab (Ctrl+W)", "presets", [{"keyboard": "KeyLeftCtrl"}, {"keyboard": "KeyW"}]),
    ("refresh", "Refresh (F5)", "presets", [{"keyboard": "KeyF5"}]),
    ("copy", "Copy (Ctrl+C)", "presets", [{"keyboard": "KeyLeftCtrl"}, {"keyboard": "KeyC"}]),
    ("paste", "Paste (Ctrl+V)", "presets", [{"keyboard": "KeyLeftCtrl"}, {"keyboard": "KeyV"}]),
    ("screenshot", "Screenshot", "presets", [{"dbus": "a8_screenshot"}]),
    ("osk", "On-Screen Keyboard", "presets", [{"dbus": "a8_osk"}]),
    # Mouse
    ("mouse_left", "Left Click", "mouse", [{"mouse": {"button": "Left"}}]),
    ("mouse_right", "Right Click", "mouse", [{"mouse": {"button": "Right"}}]),
    ("mouse_middle", "Middle Click", "mouse", [{"mouse": {"button": "Middle"}}]),
    ("mouse_side", "Side / Back", "mouse", [{"mouse": {"button": "Extra1"}}]),
    ("mouse_extra", "Extra / Forward", "mouse", [{"mouse": {"button": "Extra2"}}]),
    ("wheel_up", "Scroll Up", "mouse", [{"mouse": {"button": "WheelUp"}}]),
    ("wheel_down", "Scroll Down", "mouse", [{"mouse": {"button": "WheelDown"}}]),
    ("wheel_left", "Scroll Left", "mouse", [{"mouse": {"button": "WheelLeft"}}]),
    ("wheel_right", "Scroll Right", "mouse", [{"mouse": {"button": "WheelRight"}}]),
    # Letters
    *tuple((f"key:Key{ch}", ch, "letters", [{"keyboard": f"Key{ch}"}]) for ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"),
    # Numbers
    *tuple((f"key:Key{d}", d, "numbers", [{"keyboard": f"Key{d}"}]) for d in "0123456789"),
    # Function
    *tuple((f"key:KeyF{n}", f"F{n}", "function", [{"keyboard": f"KeyF{n}"}]) for n in range(1, 13)),
    # Navigation
    ("enter", "Enter", "navigation", [{"keyboard": "KeyEnter"}]),
    ("esc", "Escape", "navigation", [{"keyboard": "KeyEsc"}]),
    ("space", "Space", "navigation", [{"keyboard": "KeySpace"}]),
    ("tab", "Tab", "navigation", [{"keyboard": "KeyTab"}]),
    ("backspace", "Backspace", "navigation", [{"keyboard": "KeyBackspace"}]),
    ("key:KeyDelete", "Delete", "navigation", [{"keyboard": "KeyDelete"}]),
    ("key:KeyInsert", "Insert", "navigation", [{"keyboard": "KeyInsert"}]),
    ("key:KeyHome", "Home", "navigation", [{"keyboard": "KeyHome"}]),
    ("key:KeyEnd", "End", "navigation", [{"keyboard": "KeyEnd"}]),
    ("key:KeyPageUp", "Page Up", "navigation", [{"keyboard": "KeyPageUp"}]),
    ("key:KeyPageDown", "Page Down", "navigation", [{"keyboard": "KeyPageDown"}]),
    ("key:KeyUp", "Up Arrow", "navigation", [{"keyboard": "KeyUp"}]),
    ("key:KeyDown", "Down Arrow", "navigation", [{"keyboard": "KeyDown"}]),
    ("key:KeyLeft", "Left Arrow", "navigation", [{"keyboard": "KeyLeft"}]),
    ("key:KeyRight", "Right Arrow", "navigation", [{"keyboard": "KeyRight"}]),
    ("key:KeySysrq", "Print Screen", "navigation", [{"keyboard": "KeySysrq"}]),
    ("key:KeyPause", "Pause", "navigation", [{"keyboard": "KeyPause"}]),
    # Symbols
    ("key:KeyMinus", "-", "symbols", [{"keyboard": "KeyMinus"}]),
    ("key:KeyEqual", "=", "symbols", [{"keyboard": "KeyEqual"}]),
    ("key:KeyLeftBrace", "[", "symbols", [{"keyboard": "KeyLeftBrace"}]),
    ("key:KeyRightBrace", "]", "symbols", [{"keyboard": "KeyRightBrace"}]),
    ("key:KeyBackslash", "\\", "symbols", [{"keyboard": "KeyBackslash"}]),
    ("key:KeySemicolon", ";", "symbols", [{"keyboard": "KeySemicolon"}]),
    ("key:KeyApostrophe", "'", "symbols", [{"keyboard": "KeyApostrophe"}]),
    ("key:KeyGrave", "`", "symbols", [{"keyboard": "KeyGrave"}]),
    ("key:KeyComma", ",", "symbols", [{"keyboard": "KeyComma"}]),
    ("key:KeyDot", ".", "symbols", [{"keyboard": "KeyDot"}]),
    ("key:KeySlash", "/", "symbols", [{"keyboard": "KeySlash"}]),
    # Numpad
    *tuple((f"key:KeyKp{d}", f"Numpad {d}", "numpad", [{"keyboard": f"KeyKp{d}"}]) for d in "0123456789"),
    ("key:KeyKpEnter", "Numpad Enter", "numpad", [{"keyboard": "KeyKpEnter"}]),
    ("key:KeyKpPlus", "Numpad +", "numpad", [{"keyboard": "KeyKpPlus"}]),
    ("key:KeyKpMinus", "Numpad -", "numpad", [{"keyboard": "KeyKpMinus"}]),
    ("key:KeyKpAsterisk", "Numpad *", "numpad", [{"keyboard": "KeyKpAsterisk"}]),
    ("key:KeyKpSlash", "Numpad /", "numpad", [{"keyboard": "KeyKpSlash"}]),
    ("key:KeyKpDot", "Numpad .", "numpad", [{"keyboard": "KeyKpDot"}]),
    # Media
    ("vol_up", "Volume Up", "media", [{"keyboard": "KeyVolumeUp"}]),
    ("vol_down", "Volume Down", "media", [{"keyboard": "KeyVolumeDown"}]),
    ("mute", "Mute", "media", [{"keyboard": "KeyMute"}]),
    ("key:KeyPlayPause", "Play / Pause", "media", [{"keyboard": "KeyPlayPause"}]),
    ("key:KeyStopCD", "Stop Media", "media", [{"keyboard": "KeyStopCD"}]),
    ("key:KeyNextSong", "Next Track", "media", [{"keyboard": "KeyNextSong"}]),
    ("key:KeyPreviousSong", "Previous Track", "media", [{"keyboard": "KeyPreviousSong"}]),
    ("key:KeyBrightnessUp", "Brightness Up", "media", [{"keyboard": "KeyBrightnessUp"}]),
    ("key:KeyBrightnessDown", "Brightness Down", "media", [{"keyboard": "KeyBrightnessDown"}]),
    # Modifiers
    ("key:KeyLeftCtrl", "Left Ctrl", "modifiers", [{"keyboard": "KeyLeftCtrl"}]),
    ("key:KeyRightCtrl", "Right Ctrl", "modifiers", [{"keyboard": "KeyRightCtrl"}]),
    ("key:KeyLeftShift", "Left Shift", "modifiers", [{"keyboard": "KeyLeftShift"}]),
    ("key:KeyRightShift", "Right Shift", "modifiers", [{"keyboard": "KeyRightShift"}]),
    ("key:KeyLeftAlt", "Left Alt", "modifiers", [{"keyboard": "KeyLeftAlt"}]),
    ("key:KeyRightAlt", "Right Alt", "modifiers", [{"keyboard": "KeyRightAlt"}]),
    ("meta", "Super / Meta", "modifiers", [{"keyboard": "KeyLeftMeta"}]),
    ("key:KeyRightMeta", "Right Super", "modifiers", [{"keyboard": "KeyRightMeta"}]),
    ("key:KeyCapslock", "Caps Lock", "modifiers", [{"keyboard": "KeyCapslock"}]),
    # Gamepad
    ("gamepad:South", "Gamepad A", "gamepad", [{"gamepad": {"button": "South"}}]),
    ("gamepad:East", "Gamepad B", "gamepad", [{"gamepad": {"button": "East"}}]),
    ("gamepad:North", "Gamepad X", "gamepad", [{"gamepad": {"button": "North"}}]),
    ("gamepad:West", "Gamepad Y", "gamepad", [{"gamepad": {"button": "West"}}]),
    ("gamepad:LeftBumper", "Gamepad LB", "gamepad", [{"gamepad": {"button": "LeftBumper"}}]),
    ("gamepad:RightBumper", "Gamepad RB", "gamepad", [{"gamepad": {"button": "RightBumper"}}]),
    ("gamepad:LeftTrigger", "Gamepad LT", "gamepad", [{"gamepad": {"button": "LeftTrigger"}}]),
    ("gamepad:RightTrigger", "Gamepad RT", "gamepad", [{"gamepad": {"button": "RightTrigger"}}]),
    ("gamepad:LeftStick", "Gamepad L3", "gamepad", [{"gamepad": {"button": "LeftStick"}}]),
    ("gamepad:RightStick", "Gamepad R3", "gamepad", [{"gamepad": {"button": "RightStick"}}]),
    ("gamepad:Start", "Gamepad Start", "gamepad", [{"gamepad": {"button": "Start"}}]),
    ("gamepad:Select", "Gamepad Select", "gamepad", [{"gamepad": {"button": "Select"}}]),
    ("gamepad:DPadUp", "Gamepad D-Pad Up", "gamepad", [{"gamepad": {"button": "DPadUp"}}]),
    ("gamepad:DPadDown", "Gamepad D-Pad Down", "gamepad", [{"gamepad": {"button": "DPadDown"}}]),
    ("gamepad:DPadLeft", "Gamepad D-Pad Left", "gamepad", [{"gamepad": {"button": "DPadLeft"}}]),
    ("gamepad:DPadRight", "Gamepad D-Pad Right", "gamepad", [{"gamepad": {"button": "DPadRight"}}]),
)

_COMBO_MOUSE_BUTTONS: dict[str, str] = {
    "MouseLeft": "Left",
    "MouseRight": "Right",
    "MouseMiddle": "Middle",
    "MouseWheelUp": "WheelUp",
    "MouseWheelDown": "WheelDown",
    "MouseWheelLeft": "WheelLeft",
    "MouseWheelRight": "WheelRight",
    "MouseExtra1": "Extra1",
    "MouseExtra2": "Extra2",
}

LEFT_STICK_IDS = frozenset(k for k, _ in LEFT_STICK_MODES)
RIGHT_STICK_IDS = frozenset(k for k, _ in RIGHT_STICK_MODES)
DPAD_IDS = frozenset(k for k, _ in DPAD_MODES)
BUTTON_SLOT_IDS = frozenset(k for k, _, _ in BUTTON_SLOTS)
_ACTION_MAP = {k: events for k, _, _, events in BUTTON_ACTIONS}
BUTTON_ACTION_IDS = frozenset(_ACTION_MAP)
VALID_COMBO_KEYS = frozenset(
    events[0]["keyboard"]
    for _, _, _, events in BUTTON_ACTIONS
    if events and len(events) == 1 and "keyboard" in events[0]
)


def _parse_combo_events(action: str) -> list[dict] | None:
    if not isinstance(action, str) or not action.startswith("combo:"):
        return None
    parts = action[6:].split("+")
    if len(parts) < 2 or len(parts) > 4:
        return None
    if len(set(parts)) != len(parts):
        return None
    events: list[dict] = []
    for token in parts:
        if token in _COMBO_MOUSE_BUTTONS:
            events.append({"mouse": {"button": _COMBO_MOUSE_BUTTONS[token]}})
        elif token in VALID_COMBO_KEYS:
            events.append({"keyboard": token})
        else:
            return None
    return events


def is_valid_action(action: str) -> bool:
    if not isinstance(action, str):
        return False
    return action in _ACTION_MAP or _parse_combo_events(action) is not None


def resolve_action_events(action: str) -> list[dict] | None:
    if not isinstance(action, str):
        return None
    if action in _ACTION_MAP:
        return copy.deepcopy(_ACTION_MAP[action])
    return _parse_combo_events(action)


def clamp_mouse_sensitivity(value: int) -> int:
    return max(MOUSE_SENSITIVITY_MIN, min(MOUSE_SENSITIVITY_MAX, int(value)))


def _default_buttons() -> dict[str, str]:
    return {slot_id: "default" for slot_id, _, _ in BUTTON_SLOTS}


def builtin_default() -> dict:
    return {
        "name": "Gamepad",
        "builtin": True,
        "process_names": [],
        "left_stick": "default",
        "right_stick": "default",
        "dpad": "default",
        "mouse_sensitivity": MOUSE_SENSITIVITY_DEFAULT,
        "buttons": _default_buttons(),
    }


def builtin_mouse() -> dict:
    buttons = _default_buttons()
    buttons.update(
        {
            "a": "enter",
            "b": "esc",
            "x": "mouse_middle",
            "y": "space",
            "lb": "key:KeyPageUp",
            "rb": "key:KeyPageDown",
            "lt": "mouse_right",
            "rt": "mouse_left",
            "l3": "osk",
            "r3": "screenshot",
            "m1": "browser_forward",
            "m2": "browser_back",
            "start": "esc",
            "select": "tab",
        }
    )
    return {
        "name": "Desktop Mouse",
        "builtin": True,
        "process_names": [],
        "left_stick": "scroll",
        "right_stick": "mouse",
        "dpad": "arrows",
        "mouse_sensitivity": 1400,
        "buttons": buttons,
    }


def default_store() -> dict:
    return {
        "active": "default",
        "profiles": {
            "default": builtin_default(),
            "mouse": builtin_mouse(),
        },
    }


def _normalize_profile(key: str, raw: object) -> dict:
    base = builtin_mouse() if key == "mouse" else builtin_default()
    if not isinstance(raw, dict):
        return base
    name = str(raw.get("name") or base["name"]).strip() or base["name"]
    migrated_speed: int | None = None
    left_stick = raw.get("left_stick")
    if left_stick in _LEGACY_MOUSE_SPEEDS:
        migrated_speed = _LEGACY_MOUSE_SPEEDS[left_stick]
        left_stick = "mouse"
    elif left_stick not in LEFT_STICK_IDS:
        left_stick = base["left_stick"]
    right_stick = raw.get("right_stick")
    if right_stick in _LEGACY_MOUSE_SPEEDS:
        migrated_speed = _LEGACY_MOUSE_SPEEDS[right_stick]
        right_stick = "mouse"
    elif right_stick not in RIGHT_STICK_IDS:
        right_stick = base["right_stick"]
    dpad = raw.get("dpad")
    if dpad not in DPAD_IDS:
        dpad = base["dpad"]
    if "mouse_sensitivity" in raw:
        raw_sens = raw.get("mouse_sensitivity")
        if isinstance(raw_sens, bool) or not isinstance(raw_sens, int):
            mouse_sensitivity = MOUSE_SENSITIVITY_DEFAULT
        else:
            mouse_sensitivity = clamp_mouse_sensitivity(raw_sens)
    elif migrated_speed is not None:
        mouse_sensitivity = migrated_speed
    else:
        mouse_sensitivity = base["mouse_sensitivity"]
    raw_buttons = raw.get("buttons") if isinstance(raw.get("buttons"), dict) else {}
    buttons = _default_buttons()
    for slot_id, _, _ in BUTTON_SLOTS:
        val = raw_buttons.get(slot_id, "default")
        buttons[slot_id] = val if is_valid_action(val) else "default"
    return {
        "name": name,
        "builtin": key in ("default", "mouse") or bool(raw.get("builtin")),
        "process_names": session.clean_process_names(raw.get("process_names")),
        "left_stick": left_stick,
        "right_stick": right_stick,
        "dpad": dpad,
        "mouse_sensitivity": mouse_sensitivity,
        "buttons": buttons,
    }


def normalize_store(raw: object) -> dict:
    if not isinstance(raw, dict):
        return default_store()
    raw_profiles = raw.get("profiles")
    profiles: dict[str, dict] = {}
    if isinstance(raw_profiles, dict):
        for key, prof in raw_profiles.items():
            if not isinstance(key, str) or not key.strip():
                continue
            profiles[key] = _normalize_profile(key, prof)
    if "default" not in profiles:
        profiles["default"] = builtin_default()
    if "mouse" not in profiles:
        profiles["mouse"] = builtin_mouse()
    active = raw.get("active")
    if not isinstance(active, str) or active not in profiles:
        active = "default"
    return {"active": active, "profiles": profiles}


def is_passthrough(profile: dict) -> bool:
    if profile.get("left_stick", "default") != "default":
        return False
    if profile.get("right_stick", "default") != "default":
        return False
    if profile.get("dpad", "default") != "default":
        return False
    buttons = profile.get("buttons") or {}
    return all(buttons.get(slot_id, "default") == "default" for slot_id, _, _ in BUTTON_SLOTS)


def _yaml_scalar(value: str | int | float) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return json.dumps(str(value))


def _emit_dict(lines: list[str], obj: dict, indent: int) -> None:
    pad = " " * indent
    for key, val in obj.items():
        if isinstance(val, dict):
            lines.append(f"{pad}{key}:")
            _emit_dict(lines, val, indent + 2)
        else:
            lines.append(f"{pad}{key}: {_yaml_scalar(val)}")


def _emit_mapping(lines: list[str], name: str, source_event: dict, target_events: list[dict]) -> None:
    lines.append(f"  - name: {_yaml_scalar(name)}")
    lines.append("    source_event:")
    _emit_dict(lines, source_event, 6)
    if not target_events:
        lines.append("    target_events: []")
        return
    lines.append("    target_events:")
    for event in target_events:
        items = list(event.items())
        first_k, first_v = items[0]
        if isinstance(first_v, dict):
            lines.append(f"      - {first_k}:")
            _emit_dict(lines, first_v, 10)
        else:
            lines.append(f"      - {first_k}: {_yaml_scalar(first_v)}")
        for k, v in items[1:]:
            if isinstance(v, dict):
                lines.append(f"        {k}:")
                _emit_dict(lines, v, 10)
            else:
                lines.append(f"        {k}: {_yaml_scalar(v)}")


def _append_stick_mappings(lines: list[str], stick_name: str, mode: str, mouse_sensitivity: int) -> None:
    if mode == "default":
        return
    if mode == "mouse":
        _emit_mapping(
            lines,
            f"{stick_name} Mouse",
            {"gamepad": {"axis": {"name": stick_name}}},
            [{"mouse": {"motion": {"speed_pps": int(mouse_sensitivity)}}}],
        )
        return
    if mode in _DIR_KEYS:
        for direction, key in _DIR_KEYS[mode]:
            _emit_mapping(
                lines,
                f"{stick_name} {direction.title()}",
                {"gamepad": {"axis": {"name": stick_name, "direction": direction, "deadzone": _AXIS_KEY_DEADZONE}}},
                [{"keyboard": key}],
            )
        return
    if mode == "scroll":
        for direction, btn in (("up", "WheelUp"), ("down", "WheelDown")):
            _emit_mapping(
                lines,
                f"{stick_name} Scroll {direction.title()}",
                {"gamepad": {"axis": {"name": stick_name, "direction": direction, "deadzone": _SCROLL_DEADZONE}}},
                [{"mouse": {"button": btn}}],
            )


def render_profile_yaml(profile: dict) -> str:
    """Render an InputPlumber device_profile_v1 YAML string for the given profile dict."""
    norm_name = str(profile.get("name") or "Custom").strip() or "Custom"
    lines = [
        "version: 1",
        "kind: DeviceProfile",
        f"name: {_yaml_scalar(norm_name)}",
        "mapping:",
    ]

    # Always keep Guide, QuickAccess (QAM toggle for A8Power) and QuickAccess2 (Screenshot) working.
    _emit_mapping(lines, "Guide", {"gamepad": {"button": "Guide"}}, [{"dbus": "ui_guide"}])
    _emit_mapping(lines, "QuickAccess", {"gamepad": {"button": "QuickAccess"}}, [{"dbus": "ui_quick"}])
    _emit_mapping(lines, "QuickAccess2", {"gamepad": {"button": "QuickAccess2"}}, [{"gamepad": {"button": "Screenshot"}}])

    raw_sens = profile.get("mouse_sensitivity", MOUSE_SENSITIVITY_DEFAULT)
    if isinstance(raw_sens, bool) or not isinstance(raw_sens, int):
        mouse_sensitivity = MOUSE_SENSITIVITY_DEFAULT
    else:
        mouse_sensitivity = clamp_mouse_sensitivity(raw_sens)

    _append_stick_mappings(lines, "LeftStick", str(profile.get("left_stick") or "default"), mouse_sensitivity)
    _append_stick_mappings(lines, "RightStick", str(profile.get("right_stick") or "default"), mouse_sensitivity)

    dpad_mode = str(profile.get("dpad") or "default")
    if dpad_mode in _DPAD_KEYS:
        for dpad_btn, key in _DPAD_KEYS[dpad_mode]:
            _emit_mapping(lines, dpad_btn, {"gamepad": {"button": dpad_btn}}, [{"keyboard": key}])

    buttons = profile.get("buttons") if isinstance(profile.get("buttons"), dict) else {}
    for slot_id, label, ip_name in BUTTON_SLOTS:
        action = buttons.get(slot_id, "default")
        if action == "default":
            continue
        target_events = resolve_action_events(action)
        if target_events is None:
            continue
        if slot_id in _TRIGGER_SLOTS:
            source = {"gamepad": {"trigger": {"name": ip_name, "deadzone": _TRIGGER_DEADZONE}}}
        else:
            source = {"gamepad": {"button": ip_name}}
        _emit_mapping(lines, f"{label} ({action})", source, target_events)

    return "\n".join(lines) + "\n"


def _safe_filename(key: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", str(key or "profile")).strip("-") or "profile"
    return f"{slug}.yaml"


def write_profile_yaml(key: str, profile: dict, profile_dir: Path | None = None) -> Path:
    """Atomically write <key>.yaml with 0644 permissions so InputPlumber can read it."""
    target_dir = Path(profile_dir) if profile_dir is not None else (session.state_dir() / "input-profiles")
    target_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(target_dir, 0o755)
    except OSError:
        pass
    dest = target_dir / _safe_filename(key)
    text = render_profile_yaml(profile)
    fd, tmp = tempfile.mkstemp(dir=target_dir, prefix=".profile-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, dest)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return dest
