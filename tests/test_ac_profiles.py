import json

import pytest

from a8power.manager import Controller

DECKY = "/decky"
AC = "sys/class/power_supply/ADP1/online"
BOOST = "sys/devices/system/cpu/cpufreq/boost"


@pytest.fixture
def ctl(dev, tmp_path):
    return Controller(str(tmp_path / "settings"), str(tmp_path / "runtime"), DECKY)


def plug(dev, ctl, on: bool):
    dev.put(AC, 1 if on else 0)
    ctl.tick()


def profiles(ctl):
    return ctl.s.get("profiles")


def test_off_ignores_ac(dev, ctl):
    dev.put(AC, 1)
    ctl.set_mode("eco")
    st = ctl.get_state()
    assert st["ac_profiles"] is False and "ac" not in profiles(ctl)["default"]
    assert st["mode"] == "eco" and st["ac_online"] is True and st["active_power_source"] == "ac"


def test_on_ac_without_ac_part_uses_base(dev, ctl):
    ctl.set_mode("eco")
    ctl.set_setting("ac_profiles", True)
    dev.put(AC, 1)
    st = ctl.get_state()
    assert st["mode"] == "eco" and st["has_ac_profile"] is False


def test_first_edit_on_ac_creates_ac_part_from_base(dev, ctl):
    ctl.set_mode("balanced")
    ctl.set_cpu_gpu("smt", False)
    ctl.set_setting("ac_profiles", True)
    dev.put(AC, 1)
    res = ctl.set_mode("performance")
    assert res["ok"]
    base = profiles(ctl)["default"]
    assert base["mode"] == "balanced"
    assert base["ac"]["mode"] == "performance" and base["ac"]["smt"] is False
    assert res["state"]["has_ac_profile"] is True and res["state"]["mode"] == "performance"


def test_battery_edits_do_not_touch_ac_part(dev, ctl):
    ctl.set_setting("ac_profiles", True)
    dev.put(AC, 1)
    ctl.set_mode("performance")
    dev.put(AC, 0)
    ctl.set_mode("eco")
    base = profiles(ctl)["default"]
    assert base["mode"] == "eco" and base["ac"]["mode"] == "performance"


def test_ac_change_applies_resolved_profile_and_restores(dev, ctl):
    ctl.set_setting("ac_profiles", True)
    dev.put(AC, 1)
    ctl.set_mode("performance")
    ctl.set_cpu_gpu("cpu_boost", False)
    dev.put(AC, 0)
    ctl.set_mode("eco")
    plug(dev, ctl, True)
    assert dev.ppd_profile == "performance" and dev.get(BOOST) == "0"
    assert "performance" in (ctl.get_state()["notice"] or "") and "plugged in" in ctl.get_state()["notice"]
    plug(dev, ctl, False)  # battery profile has boost None: stock restored
    assert dev.ppd_profile == "power-saver" and dev.get(BOOST) == "1"
    assert "eco" in ctl.get_state()["notice"]


def test_no_notice_when_mode_unchanged(dev, ctl):
    ctl.set_setting("ac_profiles", True)
    ctl.set_mode("eco")
    plug(dev, ctl, True)
    assert ctl.get_state()["notice"] is None


def test_game_profile_with_ac_part(dev, ctl):
    ctl.set_setting("per_game_profiles", True)
    ctl.set_setting("ac_profiles", True)
    ctl.set_active_game("10", "Game")
    ctl.set_mode("eco")
    dev.put(AC, 1)
    ctl.set_mode("performance")
    game = profiles(ctl)["10"]
    assert game["mode"] == "eco" and game["ac"]["mode"] == "performance"
    assert "ac" not in profiles(ctl)["default"]
    ctl.set_active_game(None)
    assert ctl.get_state()["mode_saved"] is False  # default has its own (empty) profile


def test_new_game_profile_does_not_inherit_default_ac(dev, ctl):
    ctl.set_setting("per_game_profiles", True)
    ctl.set_setting("ac_profiles", True)
    dev.put(AC, 1)
    ctl.set_mode("performance")  # default's ac part
    ctl.set_active_game("10", "Game")
    ctl.set_mode("eco")
    game = profiles(ctl)["10"]
    assert game["ac"]["mode"] == "eco"
    assert game["mode"] is None  # copy of default's battery fields


def test_reset_ac_profile_falls_back(dev, ctl):
    ctl.set_mode("eco")
    ctl.set_setting("ac_profiles", True)
    dev.put(AC, 1)
    ctl.set_mode("performance")
    res = ctl.reset_ac_profile()
    assert res["ok"] and res["state"]["mode"] == "eco" and dev.ppd_profile == "power-saver"
    assert "ac" not in profiles(ctl)["default"]
    assert ctl.reset_ac_profile()["ok"] is False


def test_delete_game_profile_removes_ac_part(dev, ctl):
    ctl.set_setting("per_game_profiles", True)
    ctl.set_setting("ac_profiles", True)
    ctl.set_active_game("10", "Game")
    dev.put(AC, 1)
    ctl.set_mode("performance")
    assert ctl.delete_game_profile("10")["ok"]
    assert "10" not in profiles(ctl)


def test_old_settings_load(dev, tmp_path):
    settings = tmp_path / "settings"
    settings.mkdir()
    old = {"per_game_profiles": True, "profiles": {"default": {"mode": "eco", "custom": {"pl1": 15, "pl2": None, "pl3": None}, "advanced": False}}}
    (settings / "a8power.json").write_text(json.dumps(old))
    c = Controller(str(settings), str(tmp_path / "runtime"), DECKY)
    st = c.get_state()
    assert st["ac_profiles"] is False and st["has_ac_profile"] is False and st["mode"] == "eco"
