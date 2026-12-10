"""CPU boost, SMT and the amdgpu clock range (sysfs, see NOTES)."""

import re

from . import sysio

BOOST = "/sys/devices/system/cpu/cpufreq/boost"
SMT = "/sys/devices/system/cpu/smt/control"
DRM = "/sys/class/drm"
OD = "pp_od_clk_voltage"
LEVEL = "power_dpm_force_performance_level"
_CARD = re.compile(r"card\d+$")
_MHZ = re.compile(r"(\d+)\s*mhz", re.IGNORECASE)


def boost() -> bool | None:
    value = sysio.read_int(BOOST)
    return None if value is None else value != 0


def set_boost(on: bool) -> None:
    sysio.write(BOOST, 1 if on else 0)


def smt() -> bool | None:
    """True/False when SMT can be switched; None for forceoff/notsupported/missing."""
    state = sysio.read(SMT)
    return {"on": True, "off": False}.get(state or "")


def set_smt(on: bool) -> None:
    sysio.write(SMT, "on" if on else "off")


def gpu_dir() -> str | None:
    for name in sysio.listdir(DRM):
        path = f"{DRM}/{name}/device"
        if _CARD.match(name) and sysio.exists(f"{path}/{OD}"):
            return path
    return None


def _parse_od(text: str) -> dict:
    section = None
    sclk: dict[int, int] = {}
    rng = None
    for line in text.splitlines():
        line = line.strip()
        if line.endswith(":") and line[:-1].startswith("OD_"):
            section = line[:-1]
            continue
        vals = [int(v) for v in _MHZ.findall(line)]
        if section == "OD_SCLK" and vals and line.split(":")[0].strip().isdigit():
            sclk[int(line.split(":")[0])] = vals[0]
        elif section == "OD_RANGE" and line.startswith("SCLK:") and len(vals) >= 2:
            rng = (vals[0], vals[1])
    return {"sclk": (sclk[0], sclk[1]) if 0 in sclk and 1 in sclk else None, "range": rng}


def gpu() -> dict | None:
    """{level, sclk: (min, max) | None, range: (lo, hi)}; None when range control is unavailable."""
    path = gpu_dir()
    if path is None:
        return None
    od = _parse_od(sysio.read(f"{path}/{OD}") or "")
    if od["range"] is None:
        return None
    return {"level": sysio.read(f"{path}/{LEVEL}"), "sclk": od["sclk"], "range": od["range"]}


def set_gpu_range(path: str, lo: int, hi: int) -> None:
    sysio.write(f"{path}/{LEVEL}", "manual")
    for cmd in (f"s 0 {lo}", f"s 1 {hi}", "c"):
        sysio.write(f"{path}/{OD}", cmd)


def set_gpu_auto(path: str) -> None:
    for cmd in ("r", "c"):
        sysio.write(f"{path}/{OD}", cmd)
    sysio.write(f"{path}/{LEVEL}", "auto")
