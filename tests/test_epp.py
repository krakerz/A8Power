import json

import pytest

from a8power import epp, sysio
from a8power.manager import Controller

CPU = "sys/devices/system/cpu"
ALL = "performance balance_performance balance_power power"
DECKY = "/decky"


def cpu_file(n):
    return f"{CPU}/cpu{n}/cpufreq/energy_performance_preference"


@pytest.fixture
def pstate(dev, monkeypatch):
    """An active amd-pstate with 4 cpus (cpu3 offline); the fake daemon rewrites EPP on every profile switch."""
    dev.put(f"{CPU}/amd_pstate/status", "active")
    for n in range(3):
        dev.put(cpu_file(n), "balance_performance")
    dev.put(f"{CPU}/cpu0/cpufreq/energy_performance_available_preferences", f"default {ALL} custom dynamic")
    dev.put(f"{CPU}/cpu3/online", 0)
    run = dev.run

    def daemon_run(cmd, timeout=10):
        out = run(cmd, timeout)
        if cmd[0] == "busctl" and "set-property" in cmd:
            for n in range(3):
                dev.put(cpu_file(n), epp.PPD_EPP[cmd[-1]])
        return out

    monkeypatch.setattr(sysio, "run", daemon_run)
    return dev


@pytest.fixture
def ctl(pstate, tmp_path):
    return Controller(str(tmp_path / "settings"), str(tmp_path / "runtime"), DECKY)


def values(dev):
    return [dev.get(cpu_file(n)) for n in range(3)]


def test_support_ok(pstate):
    assert epp.support() == (True, None)
    assert epp.current() == "balance_performance"


@pytest.mark.parametrize("status", ["passive", "guided", None])
def test_unsupported_driver_mode(pstate, status):
    if status is None:
        (pstate.root / CPU / "amd_pstate/status").unlink()
    else:
        pstate.put(f"{CPU}/amd_pstate/status", status)
    ok, reason = epp.support()
    assert not ok and "amd-pstate" in reason


def test_unsupported_missing_choice_or_file(pstate):
    pstate.put(f"{CPU}/cpu0/cpufreq/energy_performance_available_preferences", "performance power")
    assert epp.support()[0] is False
    pstate.put(f"{CPU}/cpu0/cpufreq/energy_performance_available_preferences", ALL)
    (pstate.root / cpu_file(0)).unlink()
    assert epp.support()[0] is False


def test_write_all_online_cpus_skips_offline(pstate):
    epp.write("power")
    assert values(pstate) == ["power"] * 3
    assert not (pstate.root / cpu_file(3)).exists()


def test_write_skips_offline_cpu_with_leftover_cpufreq_dir(pstate):
    # amd-pstate keeps cpufreq/ on offline CPUs and returns EBUSY on write.
    (pstate.root / cpu_file(3)).parent.mkdir(parents=True, exist_ok=True)
    (pstate.root / cpu_file(3)).mkdir()  # would raise IsADirectoryError if touched
    epp.write("power")
    assert values(pstate) == ["power"] * 3


def test_write_rejects_unknown_and_reports_failure(pstate):
    with pytest.raises(OSError, match="Unknown"):
        epp.write("turbo")
    (pstate.root / cpu_file(1)).unlink()
    (pstate.root / cpu_file(1)).mkdir()  # writing a directory fails
    with pytest.raises(OSError, match="cpu1"):
        epp.write("power")


def test_set_epp_validation(ctl, pstate):
    assert not ctl.set_epp("turbo", "power")["ok"]
    assert not ctl.set_epp("eco", "turbo")["ok"]
    assert values(pstate) == ["balance_performance"] * 3
    assert ctl.s.get("epp_by_mode")["eco"] is None


def test_set_epp_unsupported(dev, tmp_path):
    c = Controller(str(tmp_path / "settings"), str(tmp_path / "runtime"), DECKY)
    r = c.set_epp("eco", "power")
    assert not r["ok"] and "amd-pstate" in r["error"]
    assert c.get_state()["epp"]["supported"] is False


def test_override_applied_with_mode_and_state(ctl, pstate):
    assert ctl.set_mode("balanced")["ok"]
    r = ctl.set_epp("balanced", "power")
    assert r["ok"] and values(pstate) == ["power"] * 3
    st = r["state"]["epp"]
    assert st["supported"] and st["current"] == "power" and st["overrides"]["balanced"] == "power"
    assert st["choices"] == list(epp.CHOICES) and st["auto_value"] == "balance_performance"
    ctl.set_mode("eco")  # eco is Auto: the daemon's value stands
    assert values(pstate) == ["power"] * 3
    ctl.set_mode("balanced")  # the daemon rewrote EPP on the switch; the override is back
    assert values(pstate) == ["power"] * 3


def test_override_for_other_mode_not_written(ctl, pstate):
    ctl.set_mode("balanced")
    ctl.set_epp("performance", "performance")
    assert values(pstate) == ["balance_performance"] * 3
    ctl.set_mode("performance")
    assert values(pstate) == ["performance"] * 3


def test_tick_reapplies_after_daemon_rewrite(ctl, pstate, caplog):
    ctl.set_mode("balanced")
    ctl.set_epp("balanced", "balance_power")
    for n in range(3):
        pstate.put(cpu_file(n), "balance_performance")
    ctl.tick()
    assert values(pstate) == ["balance_power"] * 3
    caplog.clear()
    ctl.tick()
    assert caplog.records == [] and values(pstate) == ["balance_power"] * 3


def test_auto_hands_back_ppd_value_once(ctl, pstate):
    ctl.set_mode("eco")
    ctl.set_epp("eco", "balance_performance")
    assert values(pstate) == ["balance_performance"] * 3
    r = ctl.set_epp("eco", None)
    assert r["ok"] and values(pstate) == ["power"] * 3  # eco's profile value
    pstate.put(cpu_file(0), "performance")  # someone else: Auto leaves it alone
    ctl.tick()
    assert values(pstate)[0] == "performance"


def test_shutdown_restores_ppd_value(ctl, pstate):
    ctl.set_mode("balanced")
    ctl.set_epp("balanced", "power")
    ctl.shutdown()
    assert values(pstate) == ["balance_performance"] * 3
    pstate.put(cpu_file(0), "power")
    ctl.shutdown()  # nothing of ours left: untouched
    assert values(pstate)[0] == "power"


def test_shutdown_without_override_writes_nothing(ctl, pstate):
    ctl.set_mode("balanced")
    pstate.put(cpu_file(1), "power")
    ctl.shutdown()
    assert values(pstate)[1] == "power"


def test_old_settings_file_loads(pstate, tmp_path):
    d = tmp_path / "settings"
    d.mkdir()
    (d / "a8power.json").write_text(json.dumps({"fan_profile": "quiet"}))
    c = Controller(str(d), str(tmp_path / "runtime"), DECKY)
    st = c.get_state()["epp"]
    assert st["overrides"] == {"eco": None, "balanced": None, "performance": None, "custom": None}
    assert c.set_epp("eco", "power")["ok"]
