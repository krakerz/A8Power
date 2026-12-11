from a8power import scx, sysio
from a8power.manager import Controller


class FakeScxDbus:
    def __init__(self):
        self.reachable = True
        self.supported = ["scx_bpfland", "scx_lavd", "scx_rusty"]
        self.current = "scx_rusty"
        self.mode = 1
        self.default_sched = "scx_rusty"
        self.default_mode = 1
        self.modes_by_sched = {
            "scx_bpfland": [0],
            "scx_lavd": [0, 1, 2, 3, 4],
            "scx_rusty": [0],
        }
        self.fail_switch = False
        self.fail_stop = False
        self.calls: list[list[str]] = []

    def run(self, cmd, timeout=10):
        self.calls.append(list(cmd))
        if cmd[:3] != ["busctl", "--system", "get-property"] and cmd[:3] != ["busctl", "--system", "call"]:
            return -1, "", "unknown"
        if not self.reachable:
            return 1, "", "Failed to get property: Unit scx_loader.service not found"

        if cmd[2] == "get-property":
            prop = cmd[-1]
            if prop == "SupportedSchedulers":
                quoted = " ".join(f'"{s}"' for s in self.supported)
                return 0, f"as {len(self.supported)} {quoted}\n", ""
            if prop == "CurrentScheduler":
                return 0, f's "{self.current}"\n', ""
            if prop == "SchedulerMode":
                return 0, f"u {self.mode}\n", ""
            if prop == "DefaultScheduler":
                return 0, f's "{self.default_sched}"\n', ""
            if prop == "DefaultMode":
                return 0, f"u {self.default_mode}\n", ""
        elif cmd[2] == "call":
            method = cmd[6]
            if method == "SchedulerModes":
                sched = cmd[8]
                ids = self.modes_by_sched.get(sched, [0])
                return 0, f"au {len(ids)} " + " ".join(str(i) for i in ids) + "\n", ""
            if method == "SwitchScheduler":
                if self.fail_switch:
                    return 1, "", "SwitchScheduler failed"
                self.current = cmd[8]
                self.mode = int(cmd[9])
                return 0, "", ""
            if method == "StopScheduler":
                if self.fail_stop:
                    return 1, "", "StopScheduler failed"
                self.current = ""
                return 0, "", ""
        return 1, "", "unhandled"


def _setup_scx(dev, monkeypatch, *, install_bins=True):
    fake = FakeScxDbus()
    if install_bins:
        dev.put("usr/bin/scx_loader", "")
        for name in fake.supported:
            dev.put(f"usr/bin/{name}", "")
    orig_run = dev.run

    def combined_run(cmd, timeout=10):
        if len(cmd) >= 4 and cmd[0] == "busctl" and "org.scx.Loader" in cmd:
            return fake.run(cmd, timeout)
        return orig_run(cmd, timeout)

    monkeypatch.setattr(sysio, "run", combined_run)
    return fake


def test_scx_missing_loader_binary_skips_dbus(dev, monkeypatch):
    fake = _setup_scx(dev, monkeypatch, install_bins=False)
    st = scx.read_state()
    assert st["supported"] is False
    assert fake.calls == []


def test_scx_filters_uninstalled_scheduler_binaries(dev, monkeypatch):
    fake = _setup_scx(dev, monkeypatch)
    fake.supported = ["scx_bpfland", "scx_rburst", "scx_lavd", "scx_rusty"]
    st = scx.read_state()
    assert st["supported"] is True
    assert "scx_rburst" not in st["schedulers"]
    assert st["schedulers"] == ["scx_bpfland", "scx_lavd", "scx_rusty"]
    assert scx.apply("scx_rburst") is not None


def test_scx_unreachable(dev, monkeypatch):
    fake = _setup_scx(dev, monkeypatch)
    fake.reachable = False
    st = scx.read_state()
    assert st["supported"] is False
    assert st["current"] is None
    assert st["schedulers"] == []


def test_scx_read_state_and_modes(dev, monkeypatch):
    fake = _setup_scx(dev, monkeypatch)
    fake.current = "scx_lavd"
    fake.mode = 1
    dev.put("etc/scx_loader.toml", 'default_sched = "scx_lavd"\ndefault_mode = "Gaming"\n\n[scheds]\n')

    st = scx.read_state()
    assert st["supported"] is True
    assert st["current"] == "scx_lavd"
    assert st["mode"] == "Gaming"
    assert st["schedulers"] == ["scx_bpfland", "scx_lavd", "scx_rusty"]
    assert st["modes"] == ["Auto", "Gaming", "PowerSave", "LowLatency", "Server"]
    assert st["default_sched"] == "scx_lavd"
    assert st["default_mode"] == "Gaming"


def test_scx_switch_and_toml_preserves_scheds(dev, monkeypatch):
    fake = _setup_scx(dev, monkeypatch)
    fake.current = "unknown"
    dev.put(
        "etc/scx_loader.toml",
        '# header comment\ndefault_mode = "Auto"\n\n[scheds]\n[scheds.scx_lavd]\nauto_mode = ["--autopilot"]\n',
    )

    err = scx.apply("scx_lavd", "LowLatency")
    assert err is None
    assert fake.current == "scx_lavd"
    assert fake.mode == 3

    written = dev.get("etc/scx_loader.toml")
    assert 'default_sched = "scx_lavd"' in written
    assert 'default_mode = "LowLatency"' in written
    assert "[scheds.scx_lavd]" in written
    assert 'auto_mode = ["--autopilot"]' in written
    assert "# header comment" in written


def test_scx_switch_auto_only_scheduler(dev, monkeypatch):
    fake = _setup_scx(dev, monkeypatch)
    fake.current = "scx_lavd"
    fake.mode = 1  # Gaming, not supported by scx_bpfland

    err = scx.apply("scx_bpfland")
    assert err is None
    assert fake.current == "scx_bpfland"
    assert fake.mode == 0  # Auto fallback
    assert 'default_mode = "Auto"' in dev.get("etc/scx_loader.toml")


def test_scx_stop_removes_default_sched(dev, monkeypatch):
    fake = _setup_scx(dev, monkeypatch)
    dev.put("etc/scx_loader.toml", 'default_sched = "scx_rusty"\ndefault_mode = "Gaming"\n\n[scheds]\n')

    err = scx.apply(None)
    assert err is None
    assert fake.current == ""
    written = dev.get("etc/scx_loader.toml")
    assert "default_sched" not in written
    assert 'default_mode = "Gaming"' in written
    assert "[scheds]" in written


def test_scx_dbus_error_leaves_toml_untouched(dev, monkeypatch):
    fake = _setup_scx(dev, monkeypatch)
    original = 'default_sched = "scx_rusty"\ndefault_mode = "Gaming"\n\n[scheds]\n'
    dev.put("etc/scx_loader.toml", original)
    fake.fail_switch = True

    err = scx.apply("scx_lavd", "Gaming")
    assert err is not None
    assert dev.get("etc/scx_loader.toml") == original

    fake.fail_stop = True
    err2 = scx.apply("off")
    assert err2 is not None
    assert dev.get("etc/scx_loader.toml") == original


def test_manager_set_scx(dev, tmp_path, monkeypatch):
    fake = _setup_scx(dev, monkeypatch)
    ctrl = Controller(str(tmp_path / "s"), str(tmp_path / "r"), str(tmp_path / "h"))
    res = ctrl.set_scx("scx_lavd", "PowerSave")
    assert res["ok"] is True
    assert res["state"]["scx"]["current"] == "scx_lavd"
    assert res["state"]["scx"]["mode"] == "PowerSave"
    assert fake.current == "scx_lavd"
