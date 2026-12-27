import json
import os

import pytest

from a8power import info, sysio
from a8power.manager import Controller

DECKY = "/decky"
HID = "sys/bus/hid/devices/0003:0DB0:1901.0005"
LED = "sys/class/leds/go:rgb:joystick_rings"
OPTIONS = "ABS_HAT0Y_UP BTN_SOUTH KEY_A KEY_LEFTBRACE KEY_RIGHTBRACE REL_WHEEL_UP DISABLED"
FORBIDDEN = ("gamepad_mode", "mkeys_function", "reset")


@pytest.fixture
def pad(dev):
    for attr, val in (
        ("rumble_intensity_left", 100),
        ("rumble_intensity_right", 100),
        ("rumble_intensity_range", "0-100"),
        ("button_m1", "KEY_RIGHTBRACE"),
        ("button_m2", "KEY_LEFTBRACE"),
        ("button_mapping_options", OPTIONS),
        ("mkeys_function", "macro"),
        ("gamepad_mode", "xinput"),
        ("reset", ""),
    ):
        dev.put(f"{HID}/{attr}", val)
    drv = dev.root / "sys/bus/hid/drivers/hid-msi"
    drv.mkdir(parents=True)
    os.symlink(drv, dev.root / HID / "driver")
    # another HID device with another driver and no gamepad_mode
    dev.put("sys/bus/hid/devices/0003:0001:0002.0001/country", 0)
    return dev


@pytest.fixture
def led(dev):
    for attr, val in (
        ("enabled", "true"),
        ("enabled_index", "true false"),
        ("effect", "monocolor"),
        ("effect_index", "monocolor breathe chroma rainbow frostfire"),
        ("brightness", 100),
        ("max_brightness", 100),
        ("multi_intensity", "10 20 30"),
        ("multi_max_intensity", 100),
        ("speed", 5),
        ("speed_range", "0-20"),
    ):
        dev.put(f"{LED}/{attr}", val)
    return dev


@pytest.fixture
def ctl(dev, tmp_path):
    return Controller(str(tmp_path / "settings"), str(tmp_path / "runtime"), DECKY)


@pytest.fixture
def writes(monkeypatch):
    seen: list[tuple[str, str]] = []
    real = sysio.write

    def rec(path, value):
        seen.append((str(path).lstrip("/"), str(value)))
        real(path, value)

    monkeypatch.setattr(sysio, "write", rec)
    return seen


def names(writes, prefix):
    return [(p.rsplit("/", 1)[1], v) for p, v in writes if p.startswith(prefix)]


def plugin(dev, name, disabled=()):
    dev.put(f"decky/plugins/{name}/plugin.json", json.dumps({"name": name}))
    dev.put("decky/settings/loader.json", json.dumps({"disabled_plugins": list(disabled)}))


# ---- rumble ---------------------------------------------------------------
def test_rumble_per_profile_and_restore(pad, ctl):
    res = ctl.set_rumble(40, 60)
    assert res["ok"]
    assert (pad.get(f"{HID}/rumble_intensity_left"), pad.get(f"{HID}/rumble_intensity_right")) == ("40", "60")
    c = res["state"]["controller"]
    assert c["rumble"] == {"left": 40, "right": 60} and c["rumble_profile"] == {"left": 40, "right": 60}
    assert c["rumble_range"] == [0, 100]
    assert ctl.set_rumble(None, None)["ok"]
    assert pad.get(f"{HID}/rumble_intensity_left") == "100"
    assert ctl.get_state()["controller"]["rumble_profile"] is None


def test_rumble_follows_game_profile(pad, ctl):
    ctl.set_setting("per_game_profiles", True)
    ctl.set_active_game("123", "Game")
    ctl.set_rumble(10, 10)
    ctl.set_active_game(None)
    assert pad.get(f"{HID}/rumble_intensity_left") == "100"
    ctl.set_active_game("123", "Game")
    assert pad.get(f"{HID}/rumble_intensity_left") == "10"


def test_rumble_validation(pad, ctl):
    for bad in ((101, 5), (-1, 5), (5, None), ("a", 5), (True, 5), (1.5, 5)):
        assert not ctl.set_rumble(*bad)["ok"]
    assert pad.get(f"{HID}/rumble_intensity_left") == "100"


def test_rumble_not_touched_by_default(pad, ctl, writes):
    ctl.startup()
    ctl.tick()
    assert names(writes, HID) == []


def test_controller_unavailable(dev, ctl):
    assert not ctl.set_rumble(1, 1)["ok"]
    assert not ctl.set_button("m1", "KEY_A")["ok"]
    assert ctl.get_state()["controller"]["available"] is False


def test_driver_name_accepts_underscore_spelling(pad, ctl):
    drv = pad.root / "sys/bus/hid/drivers/hid_msi"
    drv.mkdir(parents=True)
    link = pad.root / HID / "driver"
    link.unlink()
    os.symlink(drv, link)
    assert ctl.get_state()["controller"]["available"] is True


# ---- buttons --------------------------------------------------------------
def test_button_remap_original_once_and_restore(pad, ctl):
    assert not ctl.set_button("m1", "KEY_NOPE")["ok"]
    assert not ctl.set_button("m3", "KEY_A")["ok"]
    assert ctl.set_button("m1", "KEY_A")["ok"]
    assert ctl.set_button("m1", "BTN_SOUTH")["ok"]
    assert pad.get(f"{HID}/button_m1") == "BTN_SOUTH"
    c = ctl.get_state()["controller"]
    assert c["buttons_original"]["m1"] == "KEY_RIGHTBRACE" and c["buttons_saved"]["m1"] == "BTN_SOUTH"
    assert c["buttons_original"]["m2"] is None and "DISABLED" in c["options"]
    assert ctl.set_button("m1", None)["ok"]
    assert pad.get(f"{HID}/button_m1") == "KEY_RIGHTBRACE"
    c = ctl.get_state()["controller"]
    assert c["buttons_saved"]["m1"] is None and c["buttons_original"]["m1"] is None


def test_tick_reapplies_after_driver_reset_and_is_quiet_when_matching(pad, ctl, writes):
    ctl.set_button("m2", "KEY_A")
    ctl.set_rumble(30, 30)
    writes.clear()
    ctl.tick()
    assert names(writes, HID) == []
    pad.put(f"{HID}/button_m2", "KEY_LEFTBRACE")
    pad.put(f"{HID}/rumble_intensity_left", 100)
    ctl.tick()
    assert pad.get(f"{HID}/button_m2") == "KEY_A"
    assert pad.get(f"{HID}/rumble_intensity_left") == "30"


def test_disabled_button_not_set_readback_does_not_rewrite(pad, ctl, writes):
    ctl.set_button("m1", "DISABLED")
    assert pad.get(f"{HID}/button_m1") == "DISABLED"
    # Simulate hid-msi reporting "(not set)" after writing "DISABLED"
    pad.put(f"{HID}/button_m1", "(not set)")
    writes.clear()
    ctl.tick()
    assert names(writes, HID) == []
    assert pad.get(f"{HID}/button_m1") == "(not set)"


def test_startup_applies_saved_controller_settings(pad, tmp_path):
    first = Controller(str(tmp_path / "settings"), str(tmp_path / "runtime"), DECKY)
    first.set_rumble(20, 20)
    first.set_button("m1", "KEY_A")
    pad.put(f"{HID}/rumble_intensity_left", 100)
    pad.put(f"{HID}/button_m1", "KEY_RIGHTBRACE")
    Controller(str(tmp_path / "settings"), str(tmp_path / "runtime"), DECKY).startup()
    assert pad.get(f"{HID}/rumble_intensity_left") == "20"
    assert pad.get(f"{HID}/button_m1") == "KEY_A"


def test_never_writes_protected_attributes(pad, led, ctl, writes):
    ctl.set_rumble(5, 5)
    ctl.set_button("m1", "KEY_A")
    ctl.set_button("m1", None)
    ctl.set_setting("rgb_control", True)
    ctl.set_rgb({"brightness": 3})
    ctl.startup()
    ctl.tick()
    assert not [p for p, _ in writes if p.rsplit("/", 1)[1] in FORBIDDEN]


# ---- rgb ------------------------------------------------------------------
def test_rgb_off_never_writes(led, ctl, writes):
    ctl.startup()
    ctl.tick()
    assert not ctl.set_rgb({"brightness": 5})["ok"]
    assert names(writes, LED) == []
    rgb = ctl.get_state()["rgb"]
    assert rgb["available"] and rgb["control"] is False and rgb["saved"] is None
    assert rgb["current"]["color"] == [10, 20, 30]


def test_rgb_enable_seeds_from_hardware(led, ctl, writes):
    res = ctl.set_setting("rgb_control", True)
    assert res["ok"] and res["state"]["rgb"]["saved"] == {
        "enabled": True, "effect": "monocolor", "brightness": 100, "color": [10, 20, 30], "speed": 5,
    }
    assert names(writes, LED) == []


def test_rgb_set_validation_and_write_order(led, ctl, writes):
    ctl.set_setting("rgb_control", True)
    for bad in (
        {"effect": "disco"}, {"brightness": 101}, {"brightness": True}, {"color": [1, 2]}, {"color": [1, 2, 101]},
        {"speed": 21}, {"enabled": "yes"}, {"bogus": 1}, {},
    ):
        assert not ctl.set_rgb(bad)["ok"], bad
    assert names(writes, LED) == []
    led.put(f"{LED}/enabled", "false")
    res = ctl.set_rgb({"enabled": True, "speed": 9, "brightness": 50, "color": [1, 2, 3], "effect": "breathe"})
    assert res["ok"]
    assert [n for n, _ in names(writes, LED)] == ["effect", "multi_intensity", "brightness", "speed", "enabled"]
    assert led.get(f"{LED}/multi_intensity") == "1 2 3" and led.get(f"{LED}/enabled") == "true"


def test_rgb_tick_reapplies_on_mismatch_only(led, ctl, writes):
    ctl.set_setting("rgb_control", True)
    ctl.set_rgb({"brightness": 40})
    writes.clear()
    ctl.tick()
    assert names(writes, LED) == []
    led.put(f"{LED}/brightness", 100)
    ctl.tick()
    assert names(writes, LED) == [("brightness", "40")]


def test_rgb_locked_by_huesync(led, ctl, writes):
    plugin(led, "HueSync")
    assert ctl.get_state()["rgb"]["locked_by"] == "HueSync"
    assert "Locked" in ctl.set_setting("rgb_control", True)["error"]
    plugin(led, "HueSync", disabled=["HueSync"])
    assert ctl.get_state()["rgb"]["locked_by"] is None
    assert ctl.set_setting("rgb_control", True)["ok"]
    plugin(led, "HueSync")
    writes.clear()
    led.put(f"{LED}/brightness", 7)
    ctl.tick()
    assert names(writes, LED) == [] and not ctl.set_rgb({"brightness": 3})["ok"]


def test_rgb_unavailable(dev, ctl):
    assert not ctl.set_setting("rgb_control", True)["ok"]
    assert ctl.get_state()["rgb"]["available"] is False


# ---- info -----------------------------------------------------------------
def test_info_missing_sensors_are_none(dev, ctl):
    got = ctl.get_info()
    assert got["ok"] and got["cpu_temp"] is None and got["fans"] == [] and got["acpi_temps"] == []
    assert got["gpu_power"] is None and got["gpu_clock_mhz"] is None and got["epp"] is None


def test_info_values(dev, ctl):
    hw = "sys/class/hwmon"
    for i, (name, files) in enumerate(
        (
            ("k10temp", {"temp1_input": 45678}),
            ("amdgpu", {"temp1_input": 50000, "power1_average": 12345678, "freq1_input": 1234000000}),
            ("msi_wmi_platform", {"fan1_input": 3000, "fan2_input": 0}),
            ("nvme", {"temp1_input": 38850}),
            ("mt7925_phy0", {"temp1_input": 41000}),
            ("acpitz", {"temp1_input": 30000, "temp2_input": 31000}),
        )
    ):
        dev.put(f"{hw}/hwmon{i}/name", name)
        for f, v in files.items():
            dev.put(f"{hw}/hwmon{i}/{f}", v)
    dev.put(info.PLATFORM_PROFILE.lstrip("/"), "balanced")
    got = ctl.get_info()
    assert (got["cpu_temp"], got["gpu_temp"], got["gpu_power"], got["gpu_clock_mhz"]) == (45.7, 50.0, 12.3, 1234)
    assert got["fans"] == [3000, 0] and got["nvme_temp"] == 38.9 and got["wifi_temp"] == 41.0
    assert got["acpi_temps"] == [30.0, 31.0] and got["platform_profile"] == "balanced"


def test_old_settings_file_loads(pad, led, tmp_path):
    d = tmp_path / "settings"
    d.mkdir()
    old = {"profiles": {"default": {"mode": "eco", "custom": {"pl1": 15}, "advanced": False}}, "charge_end": 80}
    (d / "a8power.json").write_text(json.dumps(old))
    c = Controller(str(d), str(tmp_path / "runtime"), DECKY)
    st = c.get_state()
    assert st["ok"] and st["controller"]["rumble_profile"] is None and st["rgb"]["control"] is False
    c.startup()
