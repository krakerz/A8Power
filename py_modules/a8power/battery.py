from . import sysio

BAT = "/sys/class/power_supply/BAT1"
AC = "/sys/class/power_supply/ADP1/online"
MIN_END = 80


def ac_online() -> bool | None:
    val = sysio.read_int(AC)
    return None if val is None else val == 1


def capacity() -> int | None:
    return sysio.read_int(f"{BAT}/capacity")


def read_limit() -> int | None:
    return sysio.read_int(f"{BAT}/charge_control_end_threshold")


def set_limit(end: int) -> None:
    """Raises OSError. The start threshold exists on some firmwares only (end - 5)."""
    end = max(MIN_END, min(100, int(end)))
    start_file = f"{BAT}/charge_control_start_threshold"
    cur_end = read_limit()
    if sysio.exists(start_file):
        start = max(0, end - 5)
        # keep start < end at every step
        if cur_end is not None and end > cur_end:
            sysio.write(f"{BAT}/charge_control_end_threshold", end)
            sysio.write(start_file, start)
        else:
            sysio.write(start_file, start)
            sysio.write(f"{BAT}/charge_control_end_threshold", end)
    else:
        sysio.write(f"{BAT}/charge_control_end_threshold", end)


def _uint(name: str) -> int | None:
    return sysio.read_int(f"{BAT}/{name}")


def _mah(name: str) -> int | None:
    val = _uint(name)
    return None if val is None else val // 1000


def health() -> dict:
    """Battery summary from sysfs; supports charge_* (uAh) and energy_* (uWh) variants."""
    for unit in ("energy", "charge"):
        full, design, now = (_uint(f"{unit}_{n}") for n in ("full", "full_design", "now"))
        if full and design:
            break
    else:
        full = design = now = None
    status = sysio.read(f"{BAT}/status")
    voltage_uv = _uint("voltage_now")
    current_ua = _uint("current_now")
    power_uw = _uint("power_now")
    watts = None
    if power_uw is not None:
        watts = power_uw / 1e6
    elif current_ua is not None and voltage_uv is not None:
        watts = abs(current_ua) * voltage_uv / 1e12
    if watts is not None and status == "Discharging":
        watts = -watts
    elif status not in ("Charging", "Discharging"):
        watts = 0.0 if watts is not None else None

    # `rate` is in the same unit as now/full per hour (power for energy_*, current for charge_*)
    rate = (abs(watts) * 1e6 if watts else None) if unit == "energy" else current_ua
    seconds = None
    if now is not None and full and rate:
        rate = abs(rate)
        if status == "Discharging":
            seconds = int(now / rate * 3600)
        elif status == "Charging":
            seconds = int(max(full - now, 0) / rate * 3600)

    cycles = _uint("cycle_count")
    temp = _uint("temp")
    return {
        "health_pct": round(full / design * 100, 1) if full and design else None,
        "charge_now_mah": _mah("charge_now"),
        "charge_full_mah": _mah("charge_full"),
        "charge_design_mah": _mah("charge_full_design"),
        "capacity": capacity(),
        "status": status,
        "watts": None if watts is None else round(watts, 2),
        "voltage": None if voltage_uv is None else round(voltage_uv / 1e6, 2),
        "seconds_remaining": seconds,
        "cycles": cycles if cycles else None,  # 0 / N/A / unreadable: hidden
        "temp_c": None if temp is None else round(temp / 10, 1),
    }
