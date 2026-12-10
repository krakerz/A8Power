import json

import pytest

from a8power import interlock, ppt
from a8power.manager import Controller

DECKY = "/decky"


@pytest.fixture
def ctl(dev, tmp_path):
    return Controller(str(tmp_path / "settings"), str(tmp_path / "runtime"), DECKY)


def ppt_values(dev):
    return [int(dev.get(f"{ppt_dir(a)}/current_value")) for a in ("ppt_pl1_spl", "ppt_pl2_sppt", "ppt_pl3_fppt")]


def ppt_dir(attr):
    return f"sys/class/firmware-attributes/msi-wmi-platform/attributes/{attr}"


def add_plugin(dev, folder, name, disabled=None):
    dev.put(f"decky/plugins/{folder}/plugin.json", json.dumps({"name": name}))
    if disabled is not None:
        dev.put("decky/settings/loader.json", json.dumps({"disabled_plugins": disabled}))


# ---- PPT write ordering ----------------------------------------------------
@pytest.mark.parametrize(
    "old,new",
    [
        ((10, 12, 14), (13, 13, 13)),
        ((10, 20, 30), (25, 26, 27)),
        ((20, 25, 30), (5, 6, 7)),
        ((28, 40, 48), (9, 11, 13)),
        ((9, 11, 13), (28, 40, 48)),
        ((10, 11, 40), (30, 35, 36)),
    ],
)
def test_write_order_keeps_sorted(old, new):
    o = dict(zip(ppt.ATTRS, old))
    n = dict(zip(ppt.ATTRS, new))
    cur = dict(o)
    for attr in ppt.write_order(o, n):
        cur[attr] = n[attr]
        assert cur["pl1"] <= cur["pl2"] <= cur["pl3"]
    assert cur == n


def test_write_treats_zero_as_stock(dev):
    # never written: assumed stock 28/40/48, so lowering must write pl1 first
    seen = []
    orig = ppt.sysio.write
    ppt.sysio.write = lambda p, v: (seen.append(p.split("/")[-2]), orig(p, v))
    try:
        ppt.write({"pl1": 9, "pl2": 11, "pl3": 13})
    finally:
        ppt.sysio.write = orig
    assert seen[0] == "ppt_pl1_spl"
    assert ppt_values(dev) == [9, 11, 13]


# ---- modes and clamping ----------------------------------------------------
def test_performance_writes_stock_ppt(dev, ctl):
    res = ctl.set_mode("performance")
    assert res["ok"]
    assert dev.ppd_profile == "performance"
    assert ppt_values(dev) == [28, 40, 48]


def test_eco_and_balanced_only_touch_ppd(dev, ctl):
    assert ctl.set_mode("eco")["ok"]
    assert dev.ppd_profile == "power-saver"
    assert ppt_values(dev) == [0, 0, 0]
    assert ctl.set_mode("balanced")["ok"]
    assert dev.ppd_profile == "balanced"


def test_custom_low_power_scales_pl2_pl3(dev, ctl):
    ctl.set_mode("custom")
    assert ctl.set_custom(10)["ok"]
    assert ppt_values(dev) == [10, 14, 17]
    assert dev.ppd_profile == "performance"


def test_custom_auto_limits_have_no_step_at_15w(dev, ctl):
    ctl.set_mode("custom")
    ctl.set_custom(14)
    assert ppt_values(dev) == [14, 20, 24]
    ctl.set_custom(15)
    assert ppt_values(dev) == [15, 21, 26]


def test_custom_auto_limits_cap_at_stock(dev, ctl):
    ctl.set_mode("custom")
    ctl.set_custom(28)
    assert ppt_values(dev) == [28, 39, 48]
    ctl.set_custom(35)
    assert ppt_values(dev) == [35, 40, 48]


def test_custom_pl1_clamped_to_sysfs_max(dev, ctl):
    ctl.set_mode("custom")
    ctl.set_setting("allow_40w", True)
    res = ctl.set_custom(40)
    assert res["ok"]
    assert ppt_values(dev)[0] == 35
    assert res["state"]["bounds"]["pl1"] == [7, 35]
    assert ctl.set_custom(3)["state"]["custom"]["pl1"] == 7


def test_custom_validation(dev, ctl):
    ctl.set_mode("custom")
    assert not ctl.set_custom(20, pl2=15)["ok"]
    assert not ctl.set_custom(20, pl2=30, pl3=25)["ok"]
    assert not ctl.set_custom(20, pl2=99)["ok"]
    assert ctl.set_custom(20, pl2=30, pl3=40)["ok"]
    assert ppt_values(dev) == [20, 30, 40]


def test_apply_error_is_returned_not_raised(dev, ctl):
    dev.ppd_fail = True
    res = ctl.set_mode("eco")
    assert res["ok"] is False and "power profile" in res["error"]


def test_unknown_mode(ctl):
    assert ctl.set_mode("turbo")["ok"] is False


# ---- interlock ---------------------------------------------------------------
def test_interlock_blocks_performance(dev, ctl):
    add_plugin(dev, "SimpleDeckyTDP", "SimpleDeckyTDP", disabled=[])
    res = ctl.set_mode("performance")
    assert not res["ok"] and "SimpleDeckyTDP" in res["error"]
    assert ctl.set_mode("eco")["ok"]
    assert ctl.get_state()["locked_by"] == "SimpleDeckyTDP"


def test_interlock_disabled_by_plugin_name(dev):
    add_plugin(dev, "weird-folder", "SimpleDeckyTDP", disabled=["SimpleDeckyTDP"])
    assert interlock.active_owner(DECKY) is None


def test_interlock_old_clawpower_install(dev):
    add_plugin(dev, "ClawPower", "ClawPower", disabled=[])
    assert interlock.active_owner(DECKY) == "ClawPower"
    add_plugin(dev, "ClawPower", "ClawPower", disabled=["ClawPower"])
    assert interlock.active_owner(DECKY) is None


def test_interlock_disabled_dict_entries(dev):
    add_plugin(dev, "ClawDeck", "ClawDeck", disabled=[{"name": "ClawDeck"}])
    assert interlock.active_owner(DECKY) is None


def test_interlock_matches_folder_name_and_other_plugins_ignored(dev):
    add_plugin(dev, "PowerTools", "Something Else")
    add_plugin(dev, "Other", "Other")
    assert interlock.active_owner(DECKY) == "PowerTools"


def test_interlock_running_process(dev):
    dev.put("proc/123/comm", "hhd\n")
    dev.put("proc/456/comm", "bash")
    assert interlock.active_owner(DECKY) == "hhd"


def test_interlock_appearing_stops_writes(dev, ctl):
    ctl.set_mode("custom")
    ctl.set_custom(20)
    add_plugin(dev, "PowerTools", "PowerTools", disabled=[])
    dev.put(f"{ppt_dir('ppt_pl1_spl')}/current_value", 20)
    assert ctl.set_custom(12)["ok"]
    assert ppt_values(dev)[0] == 20  # nothing written while locked
    assert ctl.get_state()["locked_by"] == "PowerTools"


# ---- external PPD changes ----------------------------------------------------
def test_external_ppd_change_switches_mode(dev, ctl):
    ctl.set_mode("performance")
    dev.ppd_profile = "power-saver"
    ctl.tick()
    state = ctl.get_state()
    assert state["mode"] == "eco" and state["notice"]
    assert dev.ppd_profile == "power-saver"  # not fought


def test_external_change_to_balanced(dev, ctl):
    ctl.set_mode("custom")
    dev.ppd_profile = "balanced"
    ctl.tick()
    assert ctl.get_state()["mode"] == "balanced"


def test_reapply_on_ac_change_and_resume(dev, ctl, monkeypatch):
    from a8power import sysio

    ctl.set_mode("performance")
    dev.put(f"{ppt_dir('ppt_pl1_spl')}/current_value", 0)
    dev.put("sys/class/power_supply/ADP1/online", 1)
    ctl.tick()
    assert ppt_values(dev)[0] == 28
    dev.put(f"{ppt_dir('ppt_pl1_spl')}/current_value", 0)
    monkeypatch.setattr(sysio, "clocks", lambda: (110.0, 200.0))  # suspended ~90 s
    ctl.tick()
    assert ppt_values(dev)[0] == 28


def test_startup_applies_saved_mode_only(dev, ctl, tmp_path):
    ctl.startup()
    assert dev.ppd_profile == "balanced" and ppt_values(dev) == [0, 0, 0]
    ctl.set_mode("performance")
    dev.put(f"{ppt_dir('ppt_pl1_spl')}/current_value", 0)
    dev.ppd_profile = "balanced"
    again = Controller(str(tmp_path / "settings"), str(tmp_path / "runtime"), DECKY)
    again.startup()
    assert dev.ppd_profile == "performance" and ppt_values(dev)[0] == 28


# ---- per-game profiles ---------------------------------------------------------
def test_per_game_off_uses_default_only(dev, ctl):
    ctl.set_mode("eco")
    res = ctl.set_active_game("123", "Game")
    assert res["profile_changed"] is False
    ctl.set_mode("balanced")
    state = ctl.get_state()
    assert state["active_profile_key"] == "default" and state["game_profiles"] == []


def test_per_game_missing_profile_uses_default(dev, ctl):
    ctl.set_mode("eco")
    ctl.set_setting("per_game_profiles", True)
    res = ctl.set_active_game("123", "Game")
    assert res["profile_key"] == "default" and res["profile_changed"] is False
    assert dev.ppd_profile == "power-saver"


def test_per_game_first_edit_creates_profile_and_exit_returns_default(dev, ctl):
    ctl.set_mode("eco")
    ctl.set_setting("per_game_profiles", True)
    ctl.set_active_game("123", "Game")
    res = ctl.set_mode("balanced")
    state = res["state"]
    assert state["active_profile_key"] == "123"
    assert state["game_profiles"] == [{"appid": "123", "name": "Game"}]
    assert dev.ppd_profile == "balanced"
    # default untouched, copy was made from it
    exit_res = ctl.set_active_game(None)
    assert exit_res["profile_changed"] and exit_res["profile_key"] == "default"
    assert dev.ppd_profile == "power-saver"
    launch = ctl.set_active_game("123", "Game")
    assert launch["profile_changed"] and dev.ppd_profile == "balanced"


def test_per_game_custom_values_are_separate(dev, ctl):
    ctl.set_setting("per_game_profiles", True)
    ctl.set_mode("custom")
    ctl.set_custom(20)
    ctl.set_active_game("9", "G")
    ctl.set_custom(10)
    assert ctl.get_state()["custom"]["pl1"] == 10
    assert ppt_values(dev)[0] == 10
    ctl.set_active_game(None)
    assert ctl.get_state()["custom"]["pl1"] == 20
    assert ppt_values(dev)[0] == 20


def test_delete_game_profile_falls_back(dev, ctl):
    ctl.set_setting("per_game_profiles", True)
    ctl.set_mode("eco")
    ctl.set_active_game("5", "G")
    ctl.set_mode("balanced")
    res = ctl.delete_game_profile("5")
    assert res["ok"] and res["state"]["active_profile_key"] == "default"
    assert dev.ppd_profile == "power-saver"
    assert not ctl.delete_game_profile("5")["ok"]
    assert not ctl.delete_game_profile("default")["ok"]


def test_game_profile_respects_interlock(dev, ctl):
    ctl.set_setting("per_game_profiles", True)
    ctl.set_active_game("5", "G")
    ctl.set_mode("performance")
    ctl.set_active_game(None)
    ctl.set_mode("eco")
    add_plugin(dev, "ClawDeck", "ClawDeck", disabled=[])
    dev.put(f"{ppt_dir('ppt_pl1_spl')}/current_value", 0)
    ctl.set_active_game("5", "G")
    assert ppt_values(dev)[0] == 0
    assert dev.ppd_profile == "power-saver"
