"""Display Adaptive Backlight Management (amdgpu panel_power_savings)."""

from . import sysio

ABM_LEVELS = (0, 1, 2, 3, 4)
_PATTERN = "/sys/class/drm/card*-eDP-*/amdgpu/panel_power_savings"


def path() -> str | None:
    matches = sysio.glob(_PATTERN)
    return matches[0] if matches else None


def read() -> int | None:
    p = path()
    if p is None:
        return None
    val = sysio.read_int(p)
    return val if val in ABM_LEVELS else None


def write(level: int) -> None:
    if isinstance(level, bool) or not isinstance(level, int) or level not in ABM_LEVELS:
        raise ValueError(f"Invalid ABM level: {level}")
    p = path()
    if p is None:
        raise FileNotFoundError("panel_power_savings sysfs path not found")
    sysio.write(p, level)
