from conftest import BAT
from test_controller_rgb import LED, ctl, led, names, plugin, writes  # noqa: F401

from a8power import rgb
from a8power.manager import Controller

PTS = [{"at": 0, "color": [100, 0, 0]}, {"at": 20, "color": [0, 100, 0]}, {"at": 40, "color": [0, 0, 100]}]
AMD = "sys/class/hwmon/hwmon0"


def test_point_lookup():
    def f(v):
        return rgb.color_for(PTS, v, False)

    assert f(-5) == [100, 0, 0]  # below the lowest
    assert f(20) == [0, 100, 0]  # exact
    assert f(39.9) == [0, 100, 0]  # between: the lower point
    assert f(40) == [0, 0, 100] and f(99) == [0, 0, 100]  # at / above the highest
    assert f(5) == [100, 0, 0]
    assert rgb.color_for([], 5, False) is None


def test_blend_interpolates_and_clamps():
    def f(v):
        return rgb.color_for(PTS, v, True)

    assert f(10) == [50, 50, 0]
    assert f(30) == [0, 50, 50]
    assert f(0) == [100, 0, 0] and f(-3) == [100, 0, 0] and f(60) == [0, 0, 100]
    assert f(5) == [75, 25, 0]


def test_validate_points():
    ok = rgb.validate_points("battery", [PTS[2], PTS[0]], 100)
    assert [p["at"] for p in ok] == [0, 40]  # sorted
    assert rgb.validate_points("power", [{"at": 60, "color": [1, 2, 3]}], 100)[0]["at"] == 60
    bad = (
        ("battery", []),
        ("battery", [PTS[0]] * 2),
        ("battery", [{"at": i, "color": [0, 0, 0]} for i in range(9)]),
        ("battery", [{"at": 101, "color": [0, 0, 0]}]),
        ("power", [{"at": 61, "color": [0, 0, 0]}]),
        ("battery", [{"at": -1, "color": [0, 0, 0]}]),
        ("battery", [{"at": 1.5, "color": [0, 0, 0]}]),
        ("battery", [{"at": 5, "color": [0, 0]}]),
        ("battery", [{"at": 5, "color": [0, 0, 101]}]),
        ("battery", [{"at": 5}]),
        ("battery", "x"),
        ("fps", PTS),
    )
    for mode, pts in bad:
        assert isinstance(rgb.validate_points(mode, pts, 100), str), (mode, pts)


def set_battery(dev, pct):
    dev.put(f"{BAT}/capacity", pct)


def set_power(dev, watts):
    dev.put(f"{AMD}/name", "amdgpu")
    dev.put(f"{AMD}/power1_average", int(watts * 1e6))


def test_defaults_and_state_shape(led, ctl):
    st = ctl.get_state()["rgb"]
    assert st["mode"] == "static" and st["blend"] is False and st["power_max"] == 60
    assert st["points"] == rgb.DEFAULT_POINTS and st["computed"] is None
    assert st["live"] == {"battery": 50, "power": None}


def test_battery_mode_switch_writes_and_static_restores(led, ctl, writes):
    ctl.set_setting("rgb_control", True)
    ctl.set_rgb({"effect": "chroma", "color": [1, 2, 3]})
    set_battery(led, 10)
    res = ctl.set_rgb_mode("battery")
    assert res["ok"] and res["state"]["rgb"]["computed"] == [100, 0, 0]
    assert led.get(f"{LED}/multi_intensity") == "100 0 0"
    assert led.get(f"{LED}/effect") == "monocolor"  # chroma shows no colour
    assert ctl.get_state()["rgb"]["saved"]["effect"] == "chroma"  # saved effect untouched
    assert ctl.set_rgb_mode("static")["ok"]
    assert led.get(f"{LED}/multi_intensity") == "1 2 3" and led.get(f"{LED}/effect") == "chroma"


def test_breathe_effect_kept(led, ctl):
    ctl.set_setting("rgb_control", True)
    ctl.set_rgb({"effect": "breathe"})
    ctl.set_rgb_mode("battery")
    assert led.get(f"{LED}/effect") == "breathe"


def test_no_write_when_colour_unchanged(led, ctl, writes):
    ctl.set_setting("rgb_control", True)
    set_battery(led, 70)
    ctl.set_rgb_mode("battery")
    writes.clear()
    ctl.tick()
    ctl.tick_lights()
    assert names(writes, LED) == []
    set_battery(led, 20)
    ctl.tick_lights()
    assert names(writes, LED) == [("multi_intensity", "100 40 0")]


def test_power_mode_follows_watts(led, ctl):
    ctl.set_setting("rgb_control", True)
    set_power(led, 5)
    assert ctl.set_rgb_mode("power")["ok"]
    assert led.get(f"{LED}/multi_intensity") == "0 100 0"
    set_power(led, 26.5)
    ctl.tick_lights()
    assert led.get(f"{LED}/multi_intensity") == "100 0 0"
    assert ctl.get_state()["rgb"]["live"]["power"] == 26.5


def test_unreadable_value_leaves_colour(led, ctl, writes):
    ctl.set_setting("rgb_control", True)
    writes.clear()
    ctl.set_rgb_mode("power")  # no amdgpu sensor
    assert names(writes, LED) == []


def test_blend_skips_tiny_steps(led, ctl, writes):
    ctl.set_setting("rgb_control", True)
    ctl.set_rgb_points("battery", PTS)
    assert ctl.set_rgb_blend(True)["ok"]
    set_battery(led, 10)
    ctl.set_rgb_mode("battery")
    assert led.get(f"{LED}/multi_intensity") == "50 50 0"
    writes.clear()
    set_battery(led, 11)  # 45 55 0: moved 5, written
    ctl.tick_lights()
    assert names(writes, LED) == [("multi_intensity", "45 55 0")]
    writes.clear()
    set_battery(led, 10)  # target 50 50 0, hardware 51 49 0: within 2, left alone
    led.put(f"{LED}/multi_intensity", "51 49 0")
    ctl.tick_lights()
    assert names(writes, LED) == []


def test_points_and_mode_validation(led, ctl):
    assert not ctl.set_rgb_mode("fps")["ok"]
    assert not ctl.set_rgb_points("battery", [])["ok"]
    assert not ctl.set_rgb_points("battery", [{"at": 101, "color": [0, 0, 0]}])["ok"]
    assert not ctl.set_rgb_blend("yes")["ok"]
    res = ctl.set_rgb_points("power", [PTS[2], PTS[0]])
    assert res["ok"] and [p["at"] for p in res["state"]["rgb"]["points"]["power"]] == [0, 40]
    assert res["state"]["rgb"]["points"]["battery"] == rgb.DEFAULT_POINTS["battery"]


def test_huesync_lock_and_control_off(led, ctl, writes):
    set_battery(led, 10)
    ctl.set_rgb_mode("battery")  # control off: saved, nothing written
    ctl.tick_lights()
    assert names(writes, LED) == []
    ctl.set_setting("rgb_control", True)
    assert led.get(f"{LED}/multi_intensity") == "100 0 0"
    plugin(led, "HueSync")
    writes.clear()
    set_battery(led, 90)
    ctl.tick_lights()
    ctl.tick()
    assert names(writes, LED) == []
    assert ctl.set_rgb_mode("static")["ok"] and names(writes, LED) == []


def test_old_settings_get_defaults(led, tmp_path):
    d = tmp_path / "s"
    d.mkdir()
    (d / "a8power.json").write_text('{"rgb_control": false}')
    st = Controller(str(d), str(tmp_path / "r"), "/decky").get_state()["rgb"]
    assert st["mode"] == "static" and st["points"]["power"] == rgb.DEFAULT_POINTS["power"]
