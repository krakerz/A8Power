from a8power import inputplumber, sysio
from a8power.manager import Controller


class FakeInputPlumberDbus:
    def __init__(self):
        self.reachable = True
        self.fail_set = False
        self.targets = {
            "/org/shadowblip/InputPlumber/devices/target/gamepad0": "xbox-elite",
            "/org/shadowblip/InputPlumber/devices/target/keyboard0": "keyboard",
            "/org/shadowblip/InputPlumber/devices/target/mouse0": "mouse",
        }
        self.calls: list[list[str]] = []

    def run(self, cmd, timeout=10):
        self.calls.append(list(cmd))
        if cmd[0] != "busctl":
            return -1, "", "unknown"
        if not self.reachable:
            return 1, "", "Failed to get property: Unit inputplumber.service not found"

        if cmd[2] == "get-property":
            path = cmd[4]
            prop = cmd[6]
            if path == inputplumber.COMPOSITE_PATH and prop == "TargetDevices":
                paths = list(self.targets.keys())
                quoted = " ".join(f'"{p}"' for p in paths)
                return 0, f"as {len(paths)} {quoted}\n", ""
            if prop == "DeviceType" and path in self.targets:
                return 0, f's "{self.targets[path]}"\n', ""
            return 1, "", f"Unknown property {prop} on {path}"

        if cmd[2] == "call" and cmd[6] == "SetTargetDevices":
            if self.fail_set:
                return 1, "", "SetTargetDevices denied"
            count = int(cmd[8])
            new_types = cmd[9 : 9 + count]
            new_targets: dict[str, str] = {}
            for i, t in enumerate(new_types):
                if t in inputplumber._NON_GAMEPAD:
                    new_targets[f"/org/shadowblip/InputPlumber/devices/target/{t}{i}"] = t
                else:
                    new_targets[f"/org/shadowblip/InputPlumber/devices/target/gamepad{i}"] = t
            self.targets = new_targets
            return 0, "", ""

        return 1, "", "unhandled"


def _setup_ip(dev, monkeypatch, *, install_bin=True):
    fake = FakeInputPlumberDbus()
    if install_bin:
        dev.put("usr/bin/inputplumber", "")
    orig_run = dev.run

    def combined_run(cmd, timeout=10):
        if len(cmd) >= 4 and cmd[0] == "busctl" and inputplumber.BUS in cmd:
            return fake.run(cmd, timeout)
        return orig_run(cmd, timeout)

    monkeypatch.setattr(sysio, "run", combined_run)
    return fake


def test_missing_binary_skips_dbus(dev, monkeypatch):
    fake = _setup_ip(dev, monkeypatch, install_bin=False)

    st = inputplumber.read_state()
    assert st == {"available": False, "current": None, "targets": []}
    assert fake.calls == []


def test_unreachable_returns_unavailable(dev, monkeypatch):
    fake = _setup_ip(dev, monkeypatch)
    fake.reachable = False

    st = inputplumber.read_state()
    assert st == {"available": False, "current": None, "targets": []}


def test_read_state_and_switch_preserves_non_gamepad(dev, monkeypatch):
    fake = _setup_ip(dev, monkeypatch)

    st = inputplumber.read_state()
    assert st == {
        "available": True,
        "current": "xbox-elite",
        "targets": list(inputplumber.TARGETS),
    }

    err = inputplumber.set_target("ds5-edge")
    assert err is None

    call_cmds = [c for c in fake.calls if len(c) > 6 and c[2] == "call" and c[6] == "SetTargetDevices"]
    assert len(call_cmds) == 1
    assert call_cmds[0][-4:] == ["3", "ds5-edge", "keyboard", "mouse"]

    st2 = inputplumber.read_state()
    assert st2["current"] == "ds5-edge"


def test_rejects_unknown_target(dev, monkeypatch):
    fake = _setup_ip(dev, monkeypatch)

    err = inputplumber.set_target("bogus-pad")
    assert err is not None and "Unknown" in err
    assert fake.calls == []


def test_dbus_failure_does_not_save_setting(dev, monkeypatch, tmp_path):
    fake = _setup_ip(dev, monkeypatch)
    fake.fail_set = True

    ctl = Controller(str(tmp_path / "settings"), str(tmp_path / "runtime"), "/decky")
    res = ctl.set_controller_target("ds5-edge")
    assert res["ok"] is False
    assert "denied" in res["error"]
    assert ctl.s.get("controller_target") is None


def test_controller_set_and_startup_reapplies(dev, monkeypatch, tmp_path):
    fake = _setup_ip(dev, monkeypatch)

    sdir = str(tmp_path / "settings")
    rdir = str(tmp_path / "runtime")
    ctl = Controller(sdir, rdir, "/decky")

    res = ctl.set_controller_target("deck")
    assert res["ok"] is True
    assert ctl.s.get("controller_target") == "deck"
    assert res["state"]["controller"]["emulation"] == {
        "available": True,
        "current": "deck",
        "saved": "deck",
        "targets": list(inputplumber.TARGETS),
    }

    # Simulate reboot / InputPlumber resetting to xbox-elite while setting has "deck".
    fake.targets["/org/shadowblip/InputPlumber/devices/target/gamepad0"] = "xbox-elite"
    ctl2 = Controller(sdir, rdir, "/decky")
    ctl2.startup()

    st = inputplumber.read_state()
    assert st["current"] == "deck"
