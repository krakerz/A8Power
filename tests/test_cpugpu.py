import json

import pytest
from conftest import GPU

from a8power import cpugpu, sysio
from a8power.manager import Controller

DECKY = "/decky"
BOOST = "sys/devices/system/cpu/cpufreq/boost"
SMT = "sys/devices/system/cpu/smt/control"
RANGE = {"mode": "range", "min": 800, "max": 2000}
AUTO_SEQ = [("pp_od_clk_voltage", "r"), ("pp_od_clk_voltage", "c"), ("power_dpm_force_performance_level", "auto")]


@pytest.fixture
def ctl(dev, tmp_path):
    return Controller(str(tmp_path / "settings"), str(tmp_path / "runtime"), DECKY)


@pytest.fixture
def writes(monkeypatch):
    """Records every sysfs write; the OD file keeps its content (the kernel does not echo commands)."""
    seen: list[tuple[str, str]] = []
    real = sysio.write

    def rec(path, value):
        seen.append((str(path).lstrip("/"), str(value)))
        if not str(path).endswith("pp_od_clk_voltage"):
            real(path, value)

    monkeypatch.setattr(sysio, "write", rec)
    return seen


def gpu_writes(writes):
    return [(p.rsplit("/", 1)[1], v) for p, v in writes if p.startswith(GPU)]


def lock(dev):
    dev.put("decky/plugins/SimpleDeckyTDP/plugin.json", json.dumps({"name": "SimpleDeckyTDP"}))
    dev.put("decky/settings/loader.json", json.dumps({"disabled_plugins": []}))


def test_boost_and_smt_write_and_state(dev, ctl):
    assert ctl.set_cpu_gpu("cpu_boost", False)["ok"]
    assert dev.get(BOOST) == "0"
    res = ctl.set_cpu_gpu("smt", False)
    assert dev.get(SMT) == "off"
    cg = res["state"]["cpu_gpu"]
    assert cg["boost"] is False and cg["smt"] is False
    assert cg["profile"]["cpu_boost"] is False and cg["profile"]["smt"] is False
    assert cg["boost_available"] and cg["smt_available"] and cg["gpu_available"]
    assert cg["gpu_range"] == [600, 2900] and cg["gpu_sclk"] == [600, 2900] and cg["gpu_level"] == "auto"


def test_applies_in_every_mode(dev, ctl):
    ctl.set_cpu_gpu("cpu_boost", False)
    for mode in ("eco", "balanced", "performance", "custom"):
        dev.put(BOOST, 1)
        assert ctl.set_mode(mode)["ok"]
        assert dev.get(BOOST) == "0", mode


def test_restore_when_back_to_none(dev, ctl):
    ctl.set_cpu_gpu("cpu_boost", False)
    ctl.set_cpu_gpu("smt", False)
    ctl.set_cpu_gpu("cpu_boost", None)
    assert dev.get(BOOST) == "1" and dev.get(SMT) == "off"
    ctl.set_cpu_gpu("smt", None)
    assert dev.get(SMT) == "on"


def test_untouched_when_never_set(dev, ctl, writes):
    ctl.set_mode("eco")
    ctl.set_cpu_gpu("cpu_boost", None)
    assert not [w for w in writes if w[0] in (BOOST, SMT) or w[0].startswith(GPU)]


def test_gpu_range_sequence_and_order(dev, ctl, writes):
    assert ctl.set_cpu_gpu("gpu", RANGE)["ok"]
    assert gpu_writes(writes) == [
        ("power_dpm_force_performance_level", "manual"),
        ("pp_od_clk_voltage", "s 0 800"),
        ("pp_od_clk_voltage", "s 1 2000"),
        ("pp_od_clk_voltage", "c"),
    ]


def test_gpu_back_to_auto_sequence(dev, ctl, writes):
    ctl.set_cpu_gpu("gpu", RANGE)
    writes.clear()
    assert ctl.set_cpu_gpu("gpu", {"mode": "auto"})["ok"]
    assert gpu_writes(writes) == AUTO_SEQ
    writes.clear()
    ctl.set_mode("eco")
    assert gpu_writes(writes) == []  # already restored


def test_gpu_rounds_to_whole_mhz(dev, ctl):
    assert ctl.set_cpu_gpu("gpu", {"mode": "range", "min": 800.4, "max": 1999.6})["ok"]
    assert ctl.get_state()["cpu_gpu"]["profile"]["gpu"] == RANGE


@pytest.mark.parametrize(
    "value",
    [
        {"mode": "range", "min": 500, "max": 2000},
        {"mode": "range", "min": 800, "max": 3000},
        {"mode": "range", "min": 2000, "max": 800},
        {"mode": "range", "min": None, "max": 800},
        {"mode": "turbo"},
        None,
    ],
)
def test_gpu_validation(dev, ctl, writes, value):
    assert ctl.set_cpu_gpu("gpu", value)["ok"] is False
    assert gpu_writes(writes) == []


def test_unknown_key(ctl):
    assert ctl.set_cpu_gpu("fan", 1)["ok"] is False


def test_per_game_switch_and_restore(dev, ctl, writes):
    ctl.set_setting("per_game_profiles", True)
    ctl.set_active_game("10", "Game")
    ctl.set_cpu_gpu("cpu_boost", False)
    ctl.set_cpu_gpu("gpu", RANGE)
    assert dev.get(BOOST) == "0"
    writes.clear()
    ctl.set_active_game(None)  # default profile has nothing set: back to stock
    assert dev.get(BOOST) == "1"
    assert gpu_writes(writes) == AUTO_SEQ
    ctl.set_active_game("10", "Game")
    assert dev.get(BOOST) == "0"


def test_reapply_on_resume(dev, ctl, monkeypatch):
    ctl.set_cpu_gpu("cpu_boost", False)
    dev.put(BOOST, 1)  # firmware reset it during suspend
    monkeypatch.setattr(sysio, "clocks", lambda: (110.0, 200.0))
    ctl.tick()
    assert dev.get(BOOST) == "0"


def test_locked_writes_nothing(dev, ctl, writes):
    ctl.set_cpu_gpu("cpu_boost", False)
    lock(dev)
    writes.clear()
    dev.put(BOOST, 1)
    for call in (("cpu_boost", True), ("smt", False), ("gpu", RANGE)):
        res = ctl.set_cpu_gpu(*call)
        assert res["ok"] is False and "SimpleDeckyTDP" in res["error"]
    assert ctl.set_mode("eco")["ok"]
    ctl.tick()
    assert dev.get(BOOST) == "1" and dev.get(SMT) == "on"
    assert gpu_writes(writes) == []


def test_smt_unavailable_states(dev, ctl):
    for state in ("forceoff", "notsupported"):
        dev.put(SMT, state)
        cg = ctl.get_state()["cpu_gpu"]
        assert cg["smt_available"] is False and cg["smt"] is None
        assert ctl.set_cpu_gpu("smt", False)["ok"] is False


def test_missing_files_unavailable(dev, ctl):
    (dev.root / BOOST).unlink()
    (dev.root / SMT).unlink()
    (dev.root / GPU / "pp_od_clk_voltage").unlink()
    cg = ctl.get_state()["cpu_gpu"]
    assert not (cg["boost_available"] or cg["smt_available"] or cg["gpu_available"])
    assert ctl.set_cpu_gpu("cpu_boost", False)["ok"] is False
    assert ctl.set_cpu_gpu("gpu", RANGE)["ok"] is False
    assert ctl.set_mode("eco")["ok"]  # nothing available is not an apply error


def test_od_without_range_is_unavailable(dev):
    dev.put(f"{GPU}/pp_od_clk_voltage", "OD_SCLK:\n0: 600Mhz\n1: 2900Mhz\n")
    assert cpugpu.gpu() is None


def test_old_profile_without_fields_loads(dev, tmp_path):
    settings = tmp_path / "settings"
    settings.mkdir()
    old = {"profiles": {"default": {"mode": "eco", "custom": {"pl1": 15, "pl2": None, "pl3": None}, "advanced": False}}}
    (settings / "a8power.json").write_text(json.dumps(old))
    c = Controller(str(settings), str(tmp_path / "runtime"), DECKY)
    cg = c.get_state()["cpu_gpu"]["profile"]
    assert cg == {
        "cpu_boost": None,
        "smt": None,
        "cpu_cores": None,
        "cpu_max_mhz": None,
        "gpu": {"mode": "auto", "min": None, "max": None},
    }
    assert c.set_mode("balanced")["ok"]
    assert c.set_cpu_gpu("smt", False)["ok"]


def od(dev, lo, hi):
    dev.put(
        f"{GPU}/pp_od_clk_voltage",
        f"OD_SCLK:\n0:        {lo}Mhz\n1:       {hi}Mhz\nOD_RANGE:\nSCLK:     600Mhz       2900Mhz\n",
    )


def test_tick_reapplies_gpu_range_after_external_reset(dev, ctl, writes):
    assert ctl.set_cpu_gpu("gpu", RANGE)["ok"]
    assert dev.get(f"{GPU}/power_dpm_force_performance_level") == "manual"
    dev.put(f"{GPU}/power_dpm_force_performance_level", "auto")  # something else reset it
    od(dev, 600, 2900)
    writes.clear()
    ctl.tick()
    assert dev.get(f"{GPU}/power_dpm_force_performance_level") == "manual"
    assert gpu_writes(writes) == [
        ("power_dpm_force_performance_level", "manual"),
        ("pp_od_clk_voltage", "s 0 800"),
        ("pp_od_clk_voltage", "s 1 2000"),
        ("pp_od_clk_voltage", "c"),
    ]


def test_tick_reapplies_boost_after_external_reset(dev, ctl):
    ctl.set_cpu_gpu("cpu_boost", False)
    dev.put(BOOST, 1)
    ctl.tick()
    assert dev.get(BOOST) == "0"


def test_tick_writes_nothing_when_everything_matches(dev, ctl, writes):
    ctl.set_cpu_gpu("cpu_boost", False)
    ctl.set_cpu_gpu("smt", False)
    ctl.set_cpu_gpu("gpu", RANGE)
    od(dev, 800, 2000)  # the driver now reports the wanted range
    writes.clear()
    ctl.tick()
    assert writes == []


def test_tick_writes_nothing_while_locked(dev, ctl, writes):
    ctl.set_cpu_gpu("cpu_boost", False)
    ctl.set_cpu_gpu("gpu", RANGE)
    lock(dev)
    dev.put(BOOST, 1)
    dev.put(f"{GPU}/power_dpm_force_performance_level", "auto")
    writes.clear()
    ctl.tick()
    assert writes == []
    assert dev.get(BOOST) == "1"


def setup_z2e_freq(dev, *, boost_on: bool = True, offline: tuple[int, ...] = ()):
    # Zen 5 (cpu0..2): 623377..5090910, Zen 5c (cpu3..7): 623377..3324676; boost=0 caps cpuinfo_max_freq at 2000000.
    for c in range(8):
        base = f"sys/devices/system/cpu/cpu{c}"
        if c > 0:
            dev.put(f"{base}/online", 0 if c in offline else 1)
        amd_max = 5090910 if c < 3 else 3324676
        info_max = amd_max if boost_on else 2000000
        dev.put(f"{base}/cpufreq/cpuinfo_min_freq", 623377)
        dev.put(f"{base}/cpufreq/cpuinfo_max_freq", info_max)
        dev.put(f"{base}/cpufreq/amd_pstate_max_freq", amd_max)
        dev.put(f"{base}/cpufreq/scaling_max_freq", info_max)


def test_freq_range_and_max_freq_mhz(dev):
    assert cpugpu.freq_range() is None
    assert cpugpu.max_freq_mhz() is None

    setup_z2e_freq(dev, offline=(1, 4))
    assert cpugpu.freq_range() == (700, 5100)
    assert cpugpu.max_freq_mhz() == 5090

    # Fallback to cpuinfo_max_freq when amd_pstate_max_freq is absent, and offline CPUs are ignored.
    for c in range(8):
        (dev.root / f"sys/devices/system/cpu/cpu{c}/cpufreq/amd_pstate_max_freq").unlink()
    dev.put("sys/devices/system/cpu/cpu0/cpufreq/cpuinfo_max_freq", 2000000)
    dev.put("sys/devices/system/cpu/cpu2/cpufreq/cpuinfo_max_freq", 2000000)
    assert cpugpu.freq_range() == (700, 3400)


def test_set_max_freq_heterogeneous_boost_offline_and_restore(dev, monkeypatch):
    setup_z2e_freq(dev, boost_on=True, offline=(5,))

    # 4000 MHz: Zen 5 cores get 4000000, Zen 5c cores clamp to 3324676, offline cpu5 is untouched.
    cpugpu.set_max_freq(4000)
    assert dev.get("sys/devices/system/cpu/cpu0/cpufreq/scaling_max_freq") == "4000000"
    assert dev.get("sys/devices/system/cpu/cpu3/cpufreq/scaling_max_freq") == "3324676"
    assert dev.get("sys/devices/system/cpu/cpu5/cpufreq/scaling_max_freq") == "3324676"

    # Below cpuinfo_min_freq clamps up to cpuinfo_min_freq.
    cpugpu.set_max_freq(400)
    assert dev.get("sys/devices/system/cpu/cpu0/cpufreq/scaling_max_freq") == "623377"

    # None restores cpuinfo_max_freq per core.
    cpugpu.set_max_freq(None)
    assert dev.get("sys/devices/system/cpu/cpu0/cpufreq/scaling_max_freq") == "5090910"
    assert dev.get("sys/devices/system/cpu/cpu3/cpufreq/scaling_max_freq") == "3324676"

    # boost=0: cpuinfo_max_freq is 2000000 on all cores, so 2800 MHz clamps to 2000000.
    setup_z2e_freq(dev, boost_on=False)
    cpugpu.set_max_freq(2800)
    assert dev.get("sys/devices/system/cpu/cpu0/cpufreq/scaling_max_freq") == "2000000"
    assert dev.get("sys/devices/system/cpu/cpu3/cpufreq/scaling_max_freq") == "2000000"

    # EBUSY on a CPU that went offline mid-write is skipped; OSError on an online CPU raises.
    real_write = sysio.write

    def race_offline(path, value):
        if "cpu2/cpufreq/scaling_max_freq" in str(path):
            dev.put("sys/devices/system/cpu/cpu2/online", 0)
            raise OSError(16, "Device or resource busy")
        real_write(path, value)

    monkeypatch.setattr(sysio, "write", race_offline)
    cpugpu.set_max_freq(1500)
    assert dev.get("sys/devices/system/cpu/cpu0/cpufreq/scaling_max_freq") == "1500000"

    def online_error(path, value):
        if "cpu0/cpufreq/scaling_max_freq" in str(path):
            raise OSError(13, "Permission denied")
        real_write(path, value)

    monkeypatch.setattr(sysio, "write", online_error)
    with pytest.raises(OSError):
        cpugpu.set_max_freq(1200)


def test_controller_cpu_max_mhz_validation_apply_restore_and_shutdown(dev, ctl, writes):
    # Unavailable before sysfs cpufreq files exist.
    res = ctl.set_cpu_gpu("cpu_max_mhz", 2800)
    assert not res["ok"]

    setup_z2e_freq(dev)
    for bad in (True, False, "2800", 600, 5200):
        res = ctl.set_cpu_gpu("cpu_max_mhz", bad)
        assert not res["ok"], f"expected failure for {bad!r}"

    res = ctl.set_cpu_gpu("cpu_max_mhz", 2800)
    assert res["ok"]
    cg = res["state"]["cpu_gpu"]
    assert cg["freq_available"] is True
    assert cg["cpu_freq_range"] == [700, 5100]
    assert cg["cpu_max_mhz"] == 2800
    assert cg["profile"]["cpu_max_mhz"] == 2800
    assert dev.get("sys/devices/system/cpu/cpu0/cpufreq/scaling_max_freq") == "2800000"
    assert dev.get("sys/devices/system/cpu/cpu3/cpufreq/scaling_max_freq") == "2800000"

    # Tick writes nothing when everything matches.
    writes.clear()
    ctl.tick()
    assert writes == []

    # Per-game switch to a game with a cap applies 2400; back to default restores 2800.
    ctl.set_setting("per_game_profiles", True)
    ctl.set_active_game("1234", "Game")
    assert ctl.set_cpu_gpu("cpu_max_mhz", 2400)["ok"]
    assert dev.get("sys/devices/system/cpu/cpu0/cpufreq/scaling_max_freq") == "2400000"
    ctl.set_active_game(None)
    assert dev.get("sys/devices/system/cpu/cpu0/cpufreq/scaling_max_freq") == "2800000"

    # Shutdown restores cpuinfo_max_freq and clears _freq_written.
    ctl.shutdown()
    assert dev.get("sys/devices/system/cpu/cpu0/cpufreq/scaling_max_freq") == "5090910"
    assert dev.get("sys/devices/system/cpu/cpu3/cpufreq/scaling_max_freq") == "3324676"
    writes.clear()
    ctl.shutdown()
    assert not any("scaling_max_freq" in p for p, _ in writes)

    # Setting back to None restores stock.
    assert ctl.set_cpu_gpu("cpu_max_mhz", 2400)["ok"]
    assert dev.get("sys/devices/system/cpu/cpu0/cpufreq/scaling_max_freq") == "2400000"
    res = ctl.set_cpu_gpu("cpu_max_mhz", None)
    assert res["ok"]
    assert res["state"]["cpu_gpu"]["profile"]["cpu_max_mhz"] is None
    assert dev.get("sys/devices/system/cpu/cpu0/cpufreq/scaling_max_freq") == "5090910"

    # Locked writes nothing.
    lock(dev)
    writes.clear()
    assert not ctl.set_cpu_gpu("cpu_max_mhz", 2000)["ok"]
    assert writes == []
