"""Fan curve of the Claw A8 through the msi-wmi-platform debugfs files (needs root).

Each WMI method is one file: write 32 bytes ([ipar] + payload), read 32 bytes back, byte 0 = 1 on success.
get_fan ipar 1/2: [live duty, d0..d6]; get_temperature ipar 1/2: [pad, t6, crit, t1..t5].
Duty d0 applies below t1, d_i from t_i up. Raw 130 is full speed; the API speaks percent.
Never touch set_ap / pwm_enable here.
"""

from . import sysio

PATTERN = "/sys/kernel/debug/msi-wmi-platform*"
DEBUGFS = "/sys/kernel/debug"
MAX_RAW = 130
TABLES = ("fan1", "fan2", "temp1", "temp2")
TEMP_MIN, TEMP_MAX = 30, 95
SAFE_LAST, SAFE_FIFTH = 80, 60  # d6 and d5 floors (thermal safety)

FACTORY_RAW = {
    "fan1": [0, 0, 74, 83, 91, 102, 115, 130],
    "fan2": [0, 0, 74, 83, 91, 102, 115, 130],
    "temp1": [0, 80, 102, 40, 48, 56, 64, 72],
    "temp2": [0, 80, 102, 40, 48, 56, 64, 72],
}
TEMPS = [40, 48, 56, 64, 72, 80]
PRESET_DUTY = {
    "quiet": [0, 40, 47, 55, 65, 80, 100],
    "cool": [45, 70, 80, 90, 100, 100, 100],
}

_mount_tried = False


class FanError(OSError):
    """A WMI call or table was not what the firmware promises."""


def pct_to_raw(pct: int) -> int:
    return round(pct * MAX_RAW / 100)


def raw_to_pct(raw: int) -> int:
    return round(raw * 100 / MAX_RAW)


def find() -> str | None:
    """The debugfs directory, mounting debugfs once if it is there but empty."""
    global _mount_tried
    found = sysio.glob(PATTERN)
    if not found and not _mount_tried and sysio.exists(DEBUGFS) and not sysio.listdir(DEBUGFS):
        _mount_tried = True
        sysio.run(["mount", "-t", "debugfs", "none", DEBUGFS])
        found = sysio.glob(PATTERN)
    return found[0] if found else None


def _call(directory: str, method: str, payload: list[int]) -> list[int]:
    out = sysio.wmi_call(f"{directory}/{method}", bytes(payload))
    if len(out) < 9 or out[0] != 1:
        raise FanError(f"{method} {payload[:1]} failed (status {out[0] if out else 'none'})")
    return list(out)


def decode_temps(table: list[int]) -> list[int]:
    return table[3:8] + [table[1]]


def decode_duty(table: list[int]) -> list[int]:
    return table[1:8]


def curve_of(tables: dict) -> dict:
    """{temps, duty} in percent from a raw table set (fan 1 and temp 1)."""
    return {
        "temps": decode_temps(tables["temp1"]),
        "duty": [raw_to_pct(v) for v in decode_duty(tables["fan1"])],
    }


def sane(tables: dict) -> bool:
    """Plausible factory tables: right sizes, temps strictly ascending, duty non-decreasing."""
    try:
        if not all(isinstance(tables.get(k), list) and len(tables[k]) == 8 for k in TABLES):
            return False
    except AttributeError:
        return False
    for t in ("temp1", "temp2"):
        temps = decode_temps(tables[t])
        if any(a >= b for a, b in zip(temps, temps[1:])) or temps[0] <= 0:
            return False
    for f in ("fan1", "fan2"):
        duty = decode_duty(tables[f])
        if any(a > b for a, b in zip(duty, duty[1:])) or duty[-1] <= 0:
            return False
    return all(0 <= v <= 255 for k in TABLES for v in tables[k])


def read_tables(directory: str) -> dict:
    """Raises OSError (FanError) when a call fails."""
    return {
        "fan1": _call(directory, "get_fan", [1])[1:9],
        "fan2": _call(directory, "get_fan", [2])[1:9],
        "temp1": _call(directory, "get_temperature", [1])[1:9],
        "temp2": _call(directory, "get_temperature", [2])[1:9],
    }


def tables_for(current: dict, curve: dict) -> dict:
    """Raw tables that carry a percent curve; live, pad and crit bytes come from `current`."""
    duty = [pct_to_raw(v) for v in curve["duty"]]
    t = curve["temps"]
    out = {}
    for n in (1, 2):
        out[f"fan{n}"] = [current[f"fan{n}"][0]] + duty
        cur = current[f"temp{n}"]
        out[f"temp{n}"] = [cur[0], t[5], cur[2], *t[:5]]
    return out


def factory_tables(current: dict, factory: dict) -> dict:
    """The factory snapshot, keeping the live duty byte of `current`."""
    return {
        "fan1": [current["fan1"][0]] + factory["fan1"][1:],
        "fan2": [current["fan2"][0]] + factory["fan2"][1:],
        "temp1": list(factory["temp1"]),
        "temp2": list(factory["temp2"]),
    }


def differing(current: dict, wanted: dict) -> list[str]:
    """Names of the tables that differ (the live duty byte is ignored)."""
    out = []
    for name in TABLES:
        a, b = current[name], wanted[name]
        if (a[1:] if name.startswith("fan") else a) != (b[1:] if name.startswith("fan") else b):
            out.append(name)
    return out


def write_tables(directory: str, wanted: dict, names: list[str]) -> None:
    """Writes the named tables. Raises OSError."""
    for name in names:
        kind, ipar = ("fan", int(name[3:])) if name.startswith("fan") else ("temperature", int(name[4:]))
        _call(directory, f"set_{kind}", [ipar, *wanted[name]])


def live(directory: str) -> dict:
    """{cpu_temp, duty_pct, rpm: [a, b]}. Raises OSError."""
    temp = _call(directory, "get_temperature", [0])
    duty = _call(directory, "get_fan", [1])
    rpm = _call(directory, "get_fan", [0])
    speeds = [480000 // v if v else 0 for v in (rpm[1] << 8 | rpm[2], rpm[3] << 8 | rpm[4])]
    return {"cpu_temp": temp[1], "duty_pct": raw_to_pct(duty[1]), "rpm": speeds}


def _whole(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value if isinstance(value, int) else None


def validate(curve) -> dict | str:
    """Clean {temps, duty} or an error string."""
    temps = curve.get("temps") if isinstance(curve, dict) else None
    duty = curve.get("duty") if isinstance(curve, dict) else None
    if not isinstance(temps, list) or len(temps) != 6:
        return "The fan curve needs 6 temperatures"
    if not isinstance(duty, list) or len(duty) != 7:
        return "The fan curve needs 7 fan speeds"
    t = [_whole(v) for v in temps]
    d = [_whole(v) for v in duty]
    if None in t or None in d:
        return "Temperatures and fan speeds must be whole numbers"
    if any(not TEMP_MIN <= v <= TEMP_MAX for v in t):
        return f"Temperatures must be between {TEMP_MIN} and {TEMP_MAX} °C"
    if any(a >= b for a, b in zip(t, t[1:])):
        return "Temperatures must be strictly ascending"
    if any(not 0 <= v <= 100 for v in d):
        return "Fan speeds must be between 0 and 100 %"
    if any(a > b for a, b in zip(d, d[1:])):
        return "Fan speeds must not decrease as the temperature rises"
    if d[6] < SAFE_LAST:
        return f"The top fan speed must be at least {SAFE_LAST} %"
    if d[5] < SAFE_FIFTH:
        return f"The second-highest fan speed must be at least {SAFE_FIFTH} %"
    return {"temps": t, "duty": d}


def presets(factory: dict) -> dict:
    """Preset curves in percent; `default` is the given factory curve."""
    out = {"default": {"temps": list(factory["temps"]), "duty": list(factory["duty"])}}
    for name, duty in PRESET_DUTY.items():
        out[name] = {"temps": list(TEMPS), "duty": list(duty)}
    return out
