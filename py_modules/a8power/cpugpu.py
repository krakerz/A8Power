"""CPU boost, SMT, core parking and the amdgpu clock range (sysfs, see NOTES)."""

import math
from pathlib import Path
import re

from . import sysio

CPU = "/sys/devices/system/cpu"
BOOST = f"{CPU}/cpufreq/boost"
SMT = f"{CPU}/smt/control"
DRM = "/sys/class/drm"
OD = "pp_od_clk_voltage"
LEVEL = "power_dpm_force_performance_level"
_CPU = re.compile(r"cpu(\d+)$")
_CARD = re.compile(r"card\d+$")
_MHZ = re.compile(r"(\d+)\s*mhz", re.IGNORECASE)
_CORE_GROUPS_CACHE: dict[Path, list[tuple[int, ...]]] = {}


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


def _parse_cpu_list(text: str) -> list[int]:
    cpus: list[int] = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            lo, hi = part.split("-", 1)
            cpus.extend(range(int(lo), int(hi) + 1))
        else:
            cpus.append(int(part))
    return cpus


def _cpu_online(cpu: int) -> bool:
    path = f"{CPU}/cpu{cpu}/online"
    return (not sysio.exists(path)) or sysio.read_int(path) == 1


def _core_groups() -> list[tuple[int, ...]]:
    root = sysio.ROOT
    if root in _CORE_GROUPS_CACHE:
        return _CORE_GROUPS_CACHE[root]
    cpus = sorted(int(m.group(1)) for name in sysio.listdir(CPU) if (m := _CPU.match(name)))
    if not cpus:
        return []
    groups: list[tuple[int, ...]] = []
    seen: set[int] = set()
    for c in cpus:
        if c in seen or not _cpu_online(c):
            continue
        raw = sysio.read(f"{CPU}/cpu{c}/topology/thread_siblings_list")
        if not raw:
            continue
        try:
            sibs = tuple(sorted(set(_parse_cpu_list(raw))))
        except ValueError:
            continue
        if sibs:
            groups.append(sibs)
            seen.update(sibs)
    for c in cpus:
        if c not in seen:
            groups.append((c,))
            seen.add(c)
    groups.sort(key=lambda g: g[0])
    if groups:
        _CORE_GROUPS_CACHE[root] = groups
    return groups


def core_counts() -> tuple[int, int] | None:
    """(online_physical_cores, total_physical_cores), or None when core parking is unavailable."""
    groups = _core_groups()
    total = len(groups)
    if total < 2 or not any(sysio.exists(f"{CPU}/cpu{g[0]}/online") for g in groups):
        return None
    online = sum(1 for g in groups if _cpu_online(g[0]))
    return online, total


def set_cores(count: int | None, smt_on: bool | None = None) -> None:
    """Keep the first `count` physical cores online (2..total, None = all) and park the rest."""
    groups = _core_groups()
    total = len(groups)
    if total < 2:
        return
    target = total if count is None else max(2, min(total, count))
    if smt_on is None:
        cur_smt = smt()
        want_smt = True if cur_smt is None else cur_smt
    else:
        want_smt = smt_on
    for idx, group in enumerate(groups):
        p, sibs = group[0], group[1:]
        p_path = f"{CPU}/cpu{p}/online"
        if idx < target:
            if sysio.exists(p_path) and sysio.read_int(p_path) != 1:
                sysio.write(p_path, 1)
            sib_val = 1 if want_smt else 0
            for s in sibs:
                s_path = f"{CPU}/cpu{s}/online"
                if sysio.exists(s_path) and sysio.read_int(s_path) != sib_val:
                    sysio.write(s_path, sib_val)
        else:
            for s in sibs:
                s_path = f"{CPU}/cpu{s}/online"
                if sysio.exists(s_path) and sysio.read_int(s_path) != 0:
                    sysio.write(s_path, 0)
            if sysio.exists(p_path) and sysio.read_int(p_path) != 0:
                sysio.write(p_path, 0)


def _cpu_ids() -> list[int]:
    return sorted(int(m.group(1)) for name in sysio.listdir(CPU) if (m := _CPU.match(name)))


def freq_range() -> tuple[int, int] | None:
    """(min_mhz, max_mhz) in 100 MHz steps across online CPUs, or None if unavailable."""
    lo_khz: int | None = None
    hi_khz: int | None = None
    for c in _cpu_ids():
        if not _cpu_online(c):
            continue
        if sysio.read_int(f"{CPU}/cpu{c}/cpufreq/scaling_max_freq") is None:
            continue
        c_lo = sysio.read_int(f"{CPU}/cpu{c}/cpufreq/cpuinfo_min_freq")
        c_hi = sysio.read_int(f"{CPU}/cpu{c}/cpufreq/amd_pstate_max_freq")
        if c_hi is None:
            c_hi = sysio.read_int(f"{CPU}/cpu{c}/cpufreq/cpuinfo_max_freq")
        if c_lo is None or c_hi is None:
            continue
        lo_khz = c_lo if lo_khz is None else min(lo_khz, c_lo)
        hi_khz = c_hi if hi_khz is None else max(hi_khz, c_hi)
    if lo_khz is None or hi_khz is None:
        return None
    return math.ceil(lo_khz / 100_000) * 100, math.ceil(hi_khz / 100_000) * 100


def max_freq_mhz() -> int | None:
    """Highest scaling_max_freq (MHz) across online CPUs, or None."""
    vals = [
        v // 1000
        for c in _cpu_ids()
        if _cpu_online(c) and (v := sysio.read_int(f"{CPU}/cpu{c}/cpufreq/scaling_max_freq")) is not None
    ]
    return max(vals) if vals else None


def set_max_freq(mhz: int | None) -> None:
    """Cap scaling_max_freq on online CPUs (clamped per core); None restores cpuinfo_max_freq."""
    for c in _cpu_ids():
        if not _cpu_online(c):
            continue
        path = f"{CPU}/cpu{c}/cpufreq/scaling_max_freq"
        cur = sysio.read_int(path)
        if cur is None:
            continue
        lo = sysio.read_int(f"{CPU}/cpu{c}/cpufreq/cpuinfo_min_freq")
        hi = sysio.read_int(f"{CPU}/cpu{c}/cpufreq/cpuinfo_max_freq")
        if lo is None or hi is None:
            continue
        target = hi if mhz is None else max(lo, min(hi, mhz * 1000))
        if cur == target:
            continue
        try:
            sysio.write(path, target)
        except OSError:
            if not _cpu_online(c):
                continue
            raise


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
