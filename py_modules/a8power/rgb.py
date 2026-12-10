"""Joystick-ring RGB lights (LED class device, see NOTES)."""

from . import sysio

LEDS = "/sys/class/leds"
MATCH = "joystick_rings"
EFFECT_FALLBACK = ["monocolor", "breathe", "chroma", "rainbow", "frostfire"]


def device() -> str | None:
    for name in sysio.listdir(LEDS):
        if MATCH in name:
            return f"{LEDS}/{name}"
    return None


def _range(path: str, default: tuple[int, int]) -> tuple[int, int]:
    lo, _, hi = (sysio.read(path) or "").partition("-")
    try:
        return int(lo), int(hi)
    except ValueError:
        return default


def limits(path: str) -> dict:
    """Valid values: effects, brightness max, per-channel colour max, speed range (None without a speed file)."""
    return {
        "effects": (sysio.read(f"{path}/effect_index") or "").split() or list(EFFECT_FALLBACK),
        "max_brightness": sysio.read_int(f"{path}/max_brightness") or 100,
        "max_color": sysio.read_int(f"{path}/multi_max_intensity") or 100,
        "speed_range": list(_range(f"{path}/speed_range", (0, 20))) if sysio.exists(f"{path}/speed") else None,
    }


def read(path: str) -> dict:
    """Current hardware values; a field the driver doesn't expose is None."""
    raw = (sysio.read(f"{path}/multi_intensity") or "").split()
    try:
        color = [int(v) for v in raw] if len(raw) == 3 else None
    except ValueError:
        color = None
    enabled = sysio.read(f"{path}/enabled")
    return {
        "enabled": None if enabled not in ("true", "false") else enabled == "true",
        "effect": sysio.read(f"{path}/effect"),
        "brightness": sysio.read_int(f"{path}/brightness"),
        "color": color,
        "speed": sysio.read_int(f"{path}/speed"),
    }


def write(path: str, want: dict, current: dict) -> list[str]:
    """Writes the fields that differ, in the order the driver wants; returns the fields written."""
    done = []
    for key, attr, text in (
        ("effect", "effect", str),
        ("color", "multi_intensity", lambda c: " ".join(str(v) for v in c)),
        ("brightness", "brightness", str),
        ("speed", "speed", str),
        ("enabled", "enabled", lambda e: "true" if e else "false"),
    ):
        if want.get(key) is None or want[key] == current.get(key):
            continue
        if key == "speed" and not sysio.exists(f"{path}/speed"):
            continue
        sysio.write(f"{path}/{attr}", text(want[key]))
        done.append(key)
    return done


def _int(value, lo: int, hi: int, label: str) -> int | str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int):
        return f"{label} must be a whole number"
    if not lo <= value <= hi:
        return f"{label} must be between {lo} and {hi}"
    return value


def validate(partial, lim: dict) -> dict | str:
    """A cleaned copy of the changed fields, or an error string."""
    if not isinstance(partial, dict) or not partial:
        return "No light settings given"
    out: dict = {}
    for key, value in partial.items():
        if key == "enabled":
            if not isinstance(value, bool):
                return "enabled must be true or false"
            out[key] = value
        elif key == "effect":
            if value not in lim["effects"]:
                return f"Unknown effect {value}"
            out[key] = value
        elif key == "brightness":
            res = _int(value, 0, lim["max_brightness"], "Brightness")
            if isinstance(res, str):
                return res
            out[key] = res
        elif key == "color":
            if not isinstance(value, (list, tuple)) or len(value) != 3:
                return "Colour must be three values (red, green, blue)"
            vals = [_int(v, 0, lim["max_color"], "Colour") for v in value]
            errs = [v for v in vals if isinstance(v, str)]
            if errs:
                return errs[0]
            out[key] = vals
        elif key == "speed":
            if lim["speed_range"] is None:
                return "Speed is not available on this device"
            res = _int(value, *lim["speed_range"], "Speed")
            if isinstance(res, str):
                return res
            out[key] = res
        else:
            return f"Unknown light setting {key}"
    return out
