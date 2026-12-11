import shutil

import pytest

from a8power import abm, cpugpu, sysio
from a8power.manager import Controller

CPU = "sys/devices/system/cpu"
ABM_PATH = "sys/class/drm/card1-eDP-1/amdgpu/panel_power_savings"


def _setup_z2e(dev, offline_on_init: set[int] | None = None):
    """8 physical cores / 16 logical CPUs like Ryzen Z2 Extreme (cpu0 fixed, cpu1..15 hotpluggable)."""
    offline = offline_on_init or set()
    for p in range(8):
        s = p + 8
        for c in (p, s):
            if c != 0:
                dev.put(f"{CPU}/cpu{c}/online", 0 if c in offline else 1)
            if c not in offline:
                dev.put(f"{CPU}/cpu{c}/topology/thread_siblings_list", f"{p},{s}")


def _online_cpus(dev, count: int = 16) -> set[int]:
    out = {0}
    for c in range(1, count):
        if dev.get(f"{CPU}/cpu{c}/online") == "1":
            out.add(c)
    return out


def _make_ctl(dev, tmp_path) -> Controller:
    return Controller(str(tmp_path / "settings"), str(tmp_path / "runtime"), "/decky")


# ---- Display ABM --------------------------------------------------------


def test_abm_unsupported_when_missing(dev, tmp_path):
    assert abm.path() is None
    assert abm.read() is None
    ctl = _make_ctl(dev, tmp_path)
    st = ctl.get_state()
    assert st["abm"] == {"supported": False, "current": None, "saved": None}
    res = ctl.set_abm(0)
    assert not res["ok"]


def test_abm_read_write_and_validation(dev):
    dev.put(ABM_PATH, 0)
    assert abm.path() == f"/{ABM_PATH}"
    assert abm.read() == 0
    for lvl in (0, 1, 2, 3, 4):
        abm.write(lvl)
        assert abm.read() == lvl
    for bad in (-1, 5, True, "2"):
        with pytest.raises(ValueError):
            abm.write(bad)


def test_abm_controller_persists_and_survives_ppd_switch(dev, tmp_path, monkeypatch):
    dev.put(ABM_PATH, 0)
    run = dev.run

    def ppd_with_abm(cmd, timeout=10):
        out = run(cmd, timeout)
        if cmd[0] == "busctl" and "set-property" in cmd:
            # PPD sets panel_power_savings to 3 in power-saver mode, 0 otherwise
            dev.put(ABM_PATH, 3 if cmd[-1] == "power-saver" else 0)
        return out

    monkeypatch.setattr(sysio, "run", ppd_with_abm)
    ctl = _make_ctl(dev, tmp_path)

    res = ctl.set_abm(0)
    assert res["ok"]
    assert res["state"]["abm"] == {"supported": True, "current": 0, "saved": 0}
    assert dev.get(ABM_PATH) == "0"

    # Switching to eco triggers PPD power-saver (which writes 3), then A8Power re-applies 0
    assert ctl.set_mode("eco")["ok"]
    assert dev.get(ABM_PATH) == "0"

    # Validation rejects invalid levels
    assert not ctl.set_abm(5)["ok"]
    assert not ctl.set_abm(True)["ok"]

    # Clearing override (Auto = None) lets PPD take over again
    res = ctl.set_abm(None)
    assert res["ok"]
    assert res["state"]["abm"]["saved"] is None
    assert dev.get(ABM_PATH) == "3"


# ---- CPU Core Parking ---------------------------------------------------


def test_core_parking_z2e_topology_and_smt(dev):
    _setup_z2e(dev)
    assert cpugpu.core_counts() == (8, 8)

    # Park to 4 physical cores with SMT on -> cpu0..3 + siblings 8..11 online; 4..7 + 12..15 offline
    cpugpu.set_cores(4, smt_on=True)
    assert _online_cpus(dev) == {0, 1, 2, 3, 8, 9, 10, 11}
    assert cpugpu.core_counts() == (4, 8)

    # Simulate Linux removing topology/ from offline CPUs: cached groups still work
    for c in (4, 5, 6, 7, 12, 13, 14, 15):
        topo = dev.root / CPU / f"cpu{c}" / "topology"
        if topo.exists():
            shutil.rmtree(topo)
    assert cpugpu.core_counts() == (4, 8)

    # Park to 4 cores with SMT off -> only cpu0..3 online
    cpugpu.set_cores(4, smt_on=False)
    assert _online_cpus(dev) == {0, 1, 2, 3}

    # Restore all cores (SMT on)
    cpugpu.set_cores(None, smt_on=True)
    assert _online_cpus(dev) == set(range(16))
    assert cpugpu.core_counts() == (8, 8)


def test_core_parking_range_syntax_and_clamping(dev):
    # Range syntax in thread_siblings_list (e.g. "0-1", "2-3")
    for p in range(4):
        c0, c1 = p * 2, p * 2 + 1
        for c in (c0, c1):
            if c != 0:
                dev.put(f"{CPU}/cpu{c}/online", 1)
            dev.put(f"{CPU}/cpu{c}/topology/thread_siblings_list", f"{c0}-{c1}")
    assert cpugpu.core_counts() == (4, 4)
    # Clamp minimum to 2 cores even if 1 is requested
    cpugpu.set_cores(1, smt_on=True)
    assert cpugpu.core_counts() == (2, 4)
    assert _online_cpus(dev, 8) == {0, 1, 2, 3}


def test_core_parking_controller_lifecycle_and_lock(dev, tmp_path):
    _setup_z2e(dev)
    ctl = _make_ctl(dev, tmp_path)

    st = ctl.get_state()["cpu_gpu"]
    assert st["cores_available"] is True
    assert st["cores_online"] == 8
    assert st["cores_total"] == 8
    assert st["profile"]["cpu_cores"] is None

    # Invalid values rejected
    for bad in (1, 0, -2, 9, True, "4"):
        assert not ctl.set_cpu_gpu("cpu_cores", bad)["ok"]

    # Park to 4 cores
    res = ctl.set_cpu_gpu("cpu_cores", 4)
    assert res["ok"]
    assert res["state"]["cpu_gpu"]["cores_online"] == 4
    assert res["state"]["cpu_gpu"]["profile"]["cpu_cores"] == 4
    assert _online_cpus(dev) == {0, 1, 2, 3, 8, 9, 10, 11}

    # SMT off + 4 cores -> applies smt first, then cpu_cores keeps 0..3 online and 8..15 offline
    res = ctl.set_cpu_gpu("smt", False)
    assert res["ok"]
    assert _online_cpus(dev) == {0, 1, 2, 3}

    # Switch back to None (All) -> restores all 8 physical cores (with SMT still off)
    res = ctl.set_cpu_gpu("cpu_cores", None)
    assert res["ok"]
    assert res["state"]["cpu_gpu"]["cores_online"] == 8
    assert _online_cpus(dev) == set(range(8))

    # Park again and verify shutdown() restores all cores
    assert ctl.set_cpu_gpu("cpu_cores", 3)["ok"]
    assert cpugpu.core_counts() == (3, 8)
    ctl.shutdown()
    assert cpugpu.core_counts() == (8, 8)

    # Lock check: SimpleDeckyTDP active -> set_cpu_gpu rejected
    dev.put("decky/plugins/SimpleDeckyTDP/plugin.json", '{"name": "SimpleDeckyTDP"}')
    dev.put("decky/settings/loader.json", '{"disabled_plugins": []}')
    assert not ctl.set_cpu_gpu("cpu_cores", 4)["ok"]


def test_experimental_controls_setting(dev, tmp_path):
    ctl = _make_ctl(dev, tmp_path)
    assert ctl.get_state()["experimental_controls"] is False

    res = ctl.set_setting("experimental_controls", True)
    assert res["ok"]
    assert res["state"]["experimental_controls"] is True

    ctl2 = _make_ctl(dev, tmp_path)
    assert ctl2.get_state()["experimental_controls"] is True
