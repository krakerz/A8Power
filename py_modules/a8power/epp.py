"""CPU energy_performance_preference (EPP) override; power-profiles-daemon rewrites it on every profile switch."""

import re

from . import sysio

CPU_DIR = "/sys/devices/system/cpu"
STATUS = f"{CPU_DIR}/amd_pstate/status"
CHOICES = ("performance", "balance_performance", "balance_power", "power")
# What the daemon sets per profile, used to hand EPP back when the override is dropped.
PPD_EPP = {"power-saver": "power", "balanced": "balance_performance", "performance": "performance"}


def _file(cpu: str, name: str = "energy_performance_preference") -> str:
    return f"{CPU_DIR}/{cpu}/cpufreq/{name}"


def support() -> tuple[bool, str | None]:
    if sysio.read(STATUS) != "active":
        return False, "Needs the amd-pstate driver in active mode"
    available = (sysio.read(_file("cpu0", "energy_performance_available_preferences")) or "").split()
    if not sysio.exists(_file("cpu0")) or not all(c in available for c in CHOICES):
        return False, "The CPU does not offer these energy preferences"
    return True, None


def current() -> str | None:
    return sysio.read(_file("cpu0"))


def _online(cpu: str) -> bool:
    path = f"{CPU_DIR}/{cpu}/online"
    return (not sysio.exists(path)) or sysio.read_int(path) == 1


def write(value: str) -> None:
    """Every online cpu; amd-pstate keeps cpufreq dirs for offline CPUs (EBUSY), so check online too."""
    if value not in CHOICES:
        raise OSError(f"Unknown energy preference {value}")
    cpus = [n for n in sysio.listdir(CPU_DIR) if re.fullmatch(r"cpu\d+", n)]
    written = 0
    for cpu in cpus:
        if not _online(cpu) or not sysio.exists(_file(cpu)):
            continue
        try:
            sysio.write(_file(cpu), value)
            written += 1
        except OSError as exc:
            if _online(cpu) and sysio.exists(_file(cpu)):  # still online: a real failure, not a cpu that just went offline
                raise OSError(f"Could not set the CPU energy preference on {cpu}: {exc}") from exc
    if not written:
        raise OSError("No CPU accepts an energy preference")
