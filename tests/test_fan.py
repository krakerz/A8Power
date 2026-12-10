import pytest

from a8power import battery, fan, sysio
from a8power.manager import FAN_PROFILES, Controller

DECKY = "/nonexistent-decky"
DBG = "sys/kernel/debug/msi-wmi-platform-0"
FACTORY_FAN = [0, 74, 83, 91, 102, 115, 130]


class FakeEc:
    """The WMI methods behind the debugfs files: get/set for fan and temperature tables."""

    def __init__(self):
        self.fans = {1: [60] + FACTORY_FAN, 2: [61] + FACTORY_FAN}
        self.temps = {1: [7, 80, 99, 40, 48, 56, 64, 72], 2: [7, 80, 99, 40, 48, 56, 64, 72]}
        self.status = 1
        self.writes: list[tuple[str, int]] = []
        self.cpu = 55
        self.rpm = 480000 // 3000

    def __call__(self, path, payload):
        method = path.rsplit("/", 1)[1]
        payload = list(payload.ljust(32, b"\0"))
        out = [self.status] + [0] * 31
        ipar = payload[0]
        if method == "get_fan":
            if ipar == 0:
                out[1:5] = [self.rpm >> 8, self.rpm & 255, 0, 0]
            else:
                out[1:9] = self.fans[ipar]
        elif method == "get_temperature":
            if ipar == 0:
                out[1] = self.cpu
            else:
                out[1:9] = self.temps[ipar]
        elif method == "set_fan":
            self.fans[ipar] = payload[1:9]
            self.writes.append(("fan", ipar))
        elif method == "set_temperature":
            self.temps[ipar] = payload[1:9]
            self.writes.append(("temp", ipar))
        else:
            raise AssertionError(method)
        return bytes(out)


@pytest.fixture
def ec(dev, monkeypatch):
    dev.put(f"{DBG}/get_fan", "")
    e = FakeEc()
    monkeypatch.setattr(sysio, "wmi_call", e)
    monkeypatch.setattr(fan, "_mount_tried", True)
    return e


def ctl(tmp_path):
    return Controller(str(tmp_path / "settings"), str(tmp_path / "runtime"), DECKY)


SAMPLE = {"temps": [35, 45, 55, 65, 75, 85], "duty": [10, 50, 60, 70, 80, 90, 100]}


def test_percent_raw():
    assert [fan.pct_to_raw(v) for v in (0, 57, 64, 70, 78, 88, 100)] == [0, 74, 83, 91, 101, 114, 130]
    assert [fan.raw_to_pct(v) for v in FACTORY_FAN] == [0, 57, 64, 70, 78, 88, 100]
    assert all(fan.raw_to_pct(fan.pct_to_raw(p)) == p for p in range(101))


@pytest.mark.parametrize(
    "curve, text",
    [
        ({"temps": [40] * 6, "duty": SAMPLE["duty"]}, "strictly ascending"),
        ({"temps": [20, 48, 56, 64, 72, 80], "duty": SAMPLE["duty"]}, "between 30 and 95"),
        ({"temps": [40, 48, 56, 64, 72, 96], "duty": SAMPLE["duty"]}, "between 30 and 95"),
        ({"temps": [40, 48], "duty": SAMPLE["duty"]}, "6 temperatures"),
        ({"temps": SAMPLE["temps"], "duty": [0, 50]}, "7 fan speeds"),
        ({"temps": SAMPLE["temps"], "duty": [0, 50, 60, 55, 80, 90, 100]}, "must not decrease"),
        ({"temps": SAMPLE["temps"], "duty": [0, 50, 60, 70, 80, 90, 101]}, "between 0 and 100"),
        ({"temps": SAMPLE["temps"], "duty": [0, 10, 20, 30, 40, 70, 70]}, "at least 80"),
        ({"temps": SAMPLE["temps"], "duty": [0, 10, 20, 30, 40, 50, 100]}, "at least 60"),
        ({"temps": SAMPLE["temps"], "duty": [0, 50, 60, 70, 80, 90, "x"]}, "whole numbers"),
        ({"temps": SAMPLE["temps"], "duty": [0, 50, 60, 70, 80, 90, True]}, "whole numbers"),
        ("nope", "6 temperatures"),
    ],
)
def test_validate_errors(curve, text):
    assert text in fan.validate(curve)


def test_validate_ok_and_float_ints():
    assert fan.validate(SAMPLE) == SAMPLE
    assert fan.validate({"temps": [35.0, 45, 55, 65, 75, 85], "duty": SAMPLE["duty"]})["temps"][0] == 35


def test_round_trip_keeps_pad_crit_live(ec):
    cur = fan.read_tables(fan.find())
    assert fan.curve_of(cur) == {"temps": [40, 48, 56, 64, 72, 80], "duty": [0, 57, 64, 70, 78, 88, 100]}
    want = fan.tables_for(cur, SAMPLE)
    assert want["temp1"][0] == 7 and want["temp1"][2] == 99 and want["fan2"][0] == 61
    assert fan.decode_temps(want["temp1"]) == SAMPLE["temps"]
    assert fan.curve_of(want)["duty"] == SAMPLE["duty"]


def test_preset_applies_and_writes_only_on_change(ec, tmp_path):
    c = ctl(tmp_path)
    r = c.set_fan_profile("quiet")
    assert r["ok"] and r["state"]["fan"]["profile"] == "quiet"
    assert len(ec.writes) == 2
    assert ec.fans[1][0] == 60 and ec.fans[1][1:] == [fan.pct_to_raw(v) for v in fan.PRESET_DUTY["quiet"]]
    ec.writes.clear()
    c.tick()
    c.tick()
    assert ec.writes == []
    ec.fans[1][3] = 0  # the EC reset one table
    c.tick()
    assert ec.writes == [("fan", 1)]


def test_auto_restores_factory_once(ec, tmp_path):
    c = ctl(tmp_path)
    c.startup()
    assert ec.writes == []  # auto and untouched: hands off
    assert c.s.get("fan_factory")["temp1"] == [7, 80, 99, 40, 48, 56, 64, 72]
    c.set_fan_profile("quiet")
    ec.writes.clear()
    r = c.set_fan_profile("default")
    assert r["ok"] and len(ec.writes) == 2
    assert ec.fans[1][1:] == FACTORY_FAN and ec.temps[1] == [7, 80, 99, 40, 48, 56, 64, 72]
    ec.writes.clear()
    ec.fans[2][5] = 1  # someone else changes it: auto leaves it alone
    c.tick()
    assert ec.writes == []


def test_factory_snapshot_before_first_custom_write(ec, tmp_path):
    c = ctl(tmp_path)
    c.set_fan_profile("quiet")
    assert c.s.get("fan_factory")["fan1"][1:] == FACTORY_FAN
    assert ec.fans[1][1:] == [fan.pct_to_raw(v) for v in fan.PRESET_DUTY["quiet"]]


def test_insane_tables_not_snapshotted(ec, tmp_path):
    ec.temps[1][3:8] = [90, 40, 50, 60, 70]
    c = ctl(tmp_path)
    c.startup()
    assert c.s.get("fan_factory") is None
    assert c._fan_factory() == fan.FACTORY_RAW


def test_unload_restores_factory(ec, tmp_path):
    c = ctl(tmp_path)
    c.set_fan_profile("quiet")
    ec.writes.clear()
    c.shutdown()
    assert ec.fans[1][1:] == FACTORY_FAN and ec.temps[2][3:] == [40, 48, 56, 64, 72]
    assert len(ec.writes) == 2
    c.s.set(fan_applied=False)  # nothing of ours in the EC: unload writes nothing
    ec.writes.clear()
    c.shutdown()
    assert ec.writes == []


def test_state_shape_and_presets(ec, tmp_path):
    fs = ctl(tmp_path).get_state()["fan"]
    assert fs["available"] is True and fs["reason"] is None and fs["profile"] == "default"
    assert fs["live"] == {"cpu_temp": 55, "duty_pct": 46, "rpm": [3000, 0]}
    assert set(fs["presets"]) == {"default", "quiet", "cool"}
    assert fs["presets"]["default"] == fs["factory"]
    assert fs["presets"]["cool"]["duty"] == [45, 70, 80, 90, 100, 100, 100]
    assert all(fan.validate(p) == p for p in fs["presets"].values())


def test_bad_inputs(ec, tmp_path):
    c = ctl(tmp_path)
    assert not c.set_fan_profile("turbo")["ok"]
    assert ec.writes == [] and c.s.get("fan_profile") == "default"


def test_unavailable_without_debugfs(dev, tmp_path, monkeypatch):
    monkeypatch.setattr(fan, "_mount_tried", True)
    c = ctl(tmp_path)
    st = c.get_state()
    assert st["ok"] and st["fan"]["available"] is False and "not available" in st["fan"]["reason"]
    assert st["fan"]["live"]["rpm"] == [None, None]
    assert not c.set_fan_profile("quiet")["ok"]
    assert c.s.get("fan_profile") == "default"
    c.startup()
    c.tick()
    c.shutdown()


def test_failing_calls_are_unavailable(ec, tmp_path):
    ec.status = 0
    c = ctl(tmp_path)
    fs = c.get_state()["fan"]
    assert fs["available"] is False and "Could not read the fan" in fs["reason"]
    assert not c.set_fan_profile("quiet")["ok"]
    c.tick()


def test_presets_are_valid():
    assert fan.PRESET_DUTY == {"quiet": [0, 40, 47, 55, 65, 80, 100], "cool": [45, 70, 80, 90, 100, 100, 100]}
    for name, duty in fan.PRESET_DUTY.items():
        assert isinstance(fan.validate({"temps": list(fan.TEMPS), "duty": duty}), dict), name


def test_profiles_write_their_curve(ec, tmp_path):
    c = ctl(tmp_path)
    for name in ("quiet", "cool"):
        r = c.set_fan_profile(name)
        assert r["ok"] and r["state"]["fan"]["profile"] == name
        assert ec.fans[1][1:] == [fan.pct_to_raw(v) for v in fan.PRESET_DUTY[name]]
        assert r["state"]["fan"]["active_curve"]["duty"] == fan.PRESET_DUTY[name]


def test_default_profile_restores_factory(ec, tmp_path):
    c = ctl(tmp_path)
    c.set_fan_profile("cool")
    c.set_fan_profile("default")
    assert ec.fans[1][1:] == FACTORY_FAN and c.s.get("fan_applied") is False


def test_no_custom_profile():
    assert FAN_PROFILES == ("default", "quiet", "cool")


@pytest.mark.parametrize("saved", [{"fan_profile": "custom"}, {"fan_mode": "custom"}, {"fan_mode": "custom", "fan_curve": SAMPLE}])
def test_saved_custom_loads_as_default(ec, tmp_path, saved):
    import json

    (tmp_path / "settings").mkdir()
    (tmp_path / "settings" / "a8power.json").write_text(json.dumps(saved))
    assert ctl(tmp_path)._fan_profile() == "default"


def test_saved_custom_restores_factory_on_apply(ec, tmp_path):
    c = ctl(tmp_path)
    c.set_fan_profile("quiet")  # the EC holds our tables, fan_applied is set
    assert ec.fans[1][1:] != FACTORY_FAN
    c.s.set(fan_profile="custom")  # what an older release saved
    c = ctl(tmp_path)
    ec.writes.clear()
    c.startup()
    c.tick()
    assert c._fan_profile() == "default"
    assert ec.fans[1][1:] == FACTORY_FAN and ec.temps[1] == [7, 80, 99, 40, 48, 56, 64, 72]
    assert c.s.get("fan_applied") is False
