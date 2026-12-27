import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "py_modules"))

from a8power import ppd, sysio  # noqa: E402

PPT = "sys/class/firmware-attributes/msi-wmi-platform/attributes"
GPU = "sys/class/drm/card1/device"
BAT = "sys/class/power_supply/BAT1"


class Dev:
    """A fake device: a temp root for sysfs plus a scripted command runner."""

    def __init__(self, root: Path):
        self.root = root
        self.cmds: list[list[str]] = []
        self.ppd_profile = "balanced"
        self.ppd_fail = False
        self.ryzenadj_ok = True
        self.ryzenadj_info = ""
        self.downloads: bytes | None = None

    def put(self, path: str, value) -> None:
        f = self.root / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(str(value))

    def get(self, path: str) -> str:
        return (self.root / path).read_text()

    def run(self, cmd, timeout=10):
        self.cmds.append(list(cmd))
        if cmd[0] == "busctl" and any("PowerProfiles" in a for a in cmd):
            if "get-property" in cmd:
                return 0, f's "{self.ppd_profile}"\n', ""
            if "set-property" in cmd:
                if self.ppd_fail:
                    return 1, "", "denied"
                self.ppd_profile = cmd[-1]
                return 0, "", ""
        if cmd[0].endswith("ryzenadj"):
            return (0, self.ryzenadj_info, "") if self.ryzenadj_ok else (1, "", "boom")
        return -1, "", "unknown"


@pytest.fixture
def dev(tmp_path, monkeypatch):
    root = tmp_path / "root"
    d = Dev(root)
    for attr, lo, hi in (("ppt_pl1_spl", 7, 35), ("ppt_pl2_sppt", 7, 40), ("ppt_pl3_fppt", 7, 48)):
        d.put(f"{PPT}/{attr}/current_value", 0)
        d.put(f"{PPT}/{attr}/min_value", lo)
        d.put(f"{PPT}/{attr}/max_value", hi)
    d.put(f"{BAT}/charge_control_end_threshold", 100)
    d.put(f"{BAT}/capacity", 50)
    d.put(f"{BAT}/status", "Discharging")
    d.put("sys/class/power_supply/ADP1/online", 0)
    d.put("sys/devices/system/cpu/cpufreq/boost", 1)
    d.put("sys/devices/system/cpu/smt/control", "on")
    d.put("sys/class/drm/card1-DP-1/status", "disconnected")
    d.put(f"{GPU}/power_dpm_force_performance_level", "auto")
    d.put(
        f"{GPU}/pp_od_clk_voltage",
        "OD_SCLK:\n0:        600Mhz\n1:       2900Mhz\nOD_RANGE:\nSCLK:     600Mhz       2900Mhz\n",
    )
    monkeypatch.setattr(sysio, "ROOT", root)
    monkeypatch.setattr(sysio, "run", d.run)
    monkeypatch.setattr(sysio, "download", lambda url, timeout=60, max_bytes=None: d.downloads)
    monkeypatch.setattr(sysio, "clocks", lambda: (100.0, 100.0))
    monkeypatch.setattr(ppd, "_working", None)
    monkeypatch.setenv("A8POWER_SESSION_MODE", "game")
    return d
