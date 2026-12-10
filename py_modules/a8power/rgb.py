"""Joystick-ring RGB lights (LED class device, see NOTES)."""

from . import sysio

LEDS = "/sys/class/leds"
MATCH = "joystick_rings"
EFFECT_FALLBACK = ["monocolor", "breathe", "chroma", "rainbow", "frostfire"]

MODES = ("static", "battery", "power")  # static: the saved colour; the others: colour follows a live value
COLOR_EFFECTS = ("monocolor", "breathe")  # the effects that show the chosen colour
POINT_MAX = {"battery": 100, "power": 60}  # battery in %, power in W
MAX_POINTS = 8
BLEND_STEP = 2  # blended colours are rewritten only when a channel moved this much
DEFAULT_POINTS = {
    "battery": [
        {"at": 0, "color": [100, 0, 0]},
        {"at": 15, "color": [100, 40, 0]},
        {"at": 30, "color": [100, 100, 0]},
        {"at": 60, "color": [0, 100, 0]},
    ],
    "power": [
        {"at": 0, "color": [0, 100, 0]},
        {"at": 12, "color": [100, 100, 0]},
        {"at": 18, "color": [100, 40, 0]},
        {"at": 25, "color": [100, 0, 0]},
    ],
}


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


def validate_points(mode, points, max_color: int) -> list | str:
    """Points cleaned and sorted by `at`, or an error string."""
    if mode not in POINT_MAX:
        return f"Unknown light mode {mode}"
    if not isinstance(points, (list, tuple)) or not 1 <= len(points) <= MAX_POINTS:
        return f"Give between 1 and {MAX_POINTS} colour points"
    out = []
    for point in points:
        if not isinstance(point, dict) or "at" not in point or "color" not in point:
            return "Each colour point needs a value and a colour"
        at = _int(point["at"], 0, POINT_MAX[mode], "Point value")
        if isinstance(at, str):
            return at
        color = point["color"]
        if not isinstance(color, (list, tuple)) or len(color) != 3:
            return "Colour must be three values (red, green, blue)"
        vals = [_int(v, 0, max_color, "Colour") for v in color]
        errs = [v for v in vals if isinstance(v, str)]
        if errs:
            return errs[0]
        out.append({"at": at, "color": vals})
    if len({p["at"] for p in out}) != len(out):
        return "Colour points must have different values"
    return sorted(out, key=lambda p: p["at"])


def color_for(points: list, value: float, blend: bool) -> list[int] | None:
    """Colour of the point with the largest `at` <= value (the lowest point below all of them);
    with blend, each channel is interpolated between the two surrounding points."""
    pts = sorted(points or [], key=lambda p: p["at"])
    if not pts:
        return None
    if value <= pts[0]["at"]:
        return list(pts[0]["color"])
    if value >= pts[-1]["at"]:
        return list(pts[-1]["color"])
    for lo, hi in zip(pts, pts[1:]):
        if lo["at"] <= value < hi["at"]:
            if not blend:
                return list(lo["color"])
            t = (value - lo["at"]) / (hi["at"] - lo["at"])
            return [round(a + (b - a) * t) for a, b in zip(lo["color"], hi["color"])]
    return None
