"""Read-only sensors for the Info tab (hwmon, find by chip name; units m°C, µW, Hz)."""

import re

from . import sysio

HWMON = "/sys/class/hwmon"
PLATFORM_PROFILE = "/sys/firmware/acpi/platform_profile"
EPP = "/sys/devices/system/cpu/cpu0/cpufreq/energy_performance_preference"
_FAN = re.compile(r"fan\d+_input$")
_TEMP = re.compile(r"temp\d+_input$")


def _chips() -> dict[str, str]:
    """chip name -> hwmon path (the first one of a name, e.g. nvme)."""
    chips: dict[str, str] = {}
    for entry in sysio.listdir(HWMON):
        name = sysio.read(f"{HWMON}/{entry}/name")
        if name:
            chips.setdefault(name, f"{HWMON}/{entry}")
    return chips


def _scaled(path: str | None, divisor: float, digits: int | None = 1) -> float | int | None:
    raw = sysio.read_int(path) if path else None
    if raw is None:
        return None
    value = raw / divisor
    return round(value, digits) if digits is not None else round(value)


def _numbered(path: str | None, pattern: re.Pattern) -> list[str]:
    return [f"{path}/{f}" for f in sysio.listdir(path) if pattern.match(f)] if path else []


def power(chips: dict[str, str] | None = None) -> float | None:
    """Package power in W (the amdgpu hwmon reading the Info tab shows)."""
    gpu = (chips if chips is not None else _chips()).get("amdgpu")
    for attr in ("power1_input", "power1_average"):
        value = _scaled(f"{gpu}/{attr}" if gpu else None, 1e6)
        if value is not None:
            return value
    return None


def get_info() -> dict:
    chips = _chips()
    cpu, gpu = chips.get("k10temp"), chips.get("amdgpu")
    return {
        "cpu_temp": _scaled(f"{cpu}/temp1_input" if cpu else None, 1000),
        "gpu_temp": _scaled(f"{gpu}/temp1_input" if gpu else None, 1000),
        "gpu_power": power(chips),
        "gpu_clock_mhz": _scaled(f"{gpu}/freq1_input" if gpu else None, 1e6, None),
        "fans": [v for v in (sysio.read_int(p) for p in _numbered(chips.get("msi_wmi_platform"), _FAN)) if v is not None],
        "nvme_temp": _scaled(f"{chips['nvme']}/temp1_input" if "nvme" in chips else None, 1000),
        "wifi_temp": _scaled(f"{chips['mt7925_phy0']}/temp1_input" if "mt7925_phy0" in chips else None, 1000),
        "acpi_temps": [
            v for v in (_scaled(p, 1000) for p in _numbered(chips.get("acpitz"), _TEMP)) if v is not None
        ],
        "platform_profile": sysio.read(PLATFORM_PROFILE),
        "epp": sysio.read(EPP),
    }
