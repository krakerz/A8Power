import hashlib
import io
import tarfile

import pytest

from a8power import battery, ryzenadj
from a8power.manager import Controller

BAT = "sys/class/power_supply/BAT1"
INFO = """
| Name                    |     Value | Parameter          |
|-------------------------|-----------|--------------------|
| STAPM LIMIT             |    28.000 | stapm-limit        |
| PPT LIMIT FAST          |    48.000 | fast-limit         |
| PPT LIMIT SLOW          |    40.000 | slow-limit         |
| THM LIMIT CORE          |    98.000 | tctl-temp          |
"""


def make_tar(members):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data, kind in members:
            info = tarfile.TarInfo(name)
            if kind == "link":
                info.type = tarfile.SYMTYPE
                info.linkname = "/etc/passwd"
                tar.addfile(info)
            else:
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


@pytest.fixture
def pinned(monkeypatch):
    """Makes a small test tarball look like the pinned release."""

    def setup(data, size=None, sha=None):
        monkeypatch.setattr(ryzenadj, "SIZE", len(data) if size is None else size)
        monkeypatch.setattr(ryzenadj, "SHA256", sha or hashlib.sha256(data).hexdigest())

    return setup


@pytest.fixture
def ctl(dev, tmp_path):
    return Controller(str(tmp_path / "settings"), str(tmp_path / "runtime"), "/decky")


def test_install_ok(dev, ctl, pinned, tmp_path):
    dev.downloads = make_tar([("ryzenadj", b"#!/bin/sh\n", "file")])
    pinned(dev.downloads)
    dev.ryzenadj_info = INFO
    res = ctl.install_ryzenadj()
    assert res["ok"], res
    exe = tmp_path / "runtime" / "bin" / "ryzenadj"
    assert exe.exists() and exe.stat().st_mode & 0o111
    info = res["state"]["backend"]["ryzenadj"]
    assert info["installed"] and info["version"] == "v0.19.0"


def test_install_hash_mismatch(dev, ctl, pinned, tmp_path):
    dev.downloads = make_tar([("ryzenadj", b"x", "file")])
    pinned(dev.downloads, sha="0" * 64)
    res = ctl.install_ryzenadj()
    assert not res["ok"] and "SHA-256" in res["error"]
    assert not (tmp_path / "runtime" / "bin" / "ryzenadj").exists()


def test_install_size_mismatch(dev, ctl, pinned):
    dev.downloads = make_tar([("ryzenadj", b"x", "file")])
    pinned(dev.downloads, size=1)
    res = ctl.install_ryzenadj()
    assert not res["ok"] and "size" in res["error"]


@pytest.mark.parametrize(
    "members",
    [
        [("../evil", b"x", "file"), ("ryzenadj", b"x", "file")],
        [("/etc/evil", b"x", "file"), ("ryzenadj", b"x", "file")],
        [("a/../../evil", b"x", "file"), ("ryzenadj", b"x", "file")],
        [("link", b"", "link"), ("ryzenadj", b"x", "file")],
    ],
)
def test_install_unsafe_tar_rejected(dev, ctl, pinned, tmp_path, members):
    dev.downloads = make_tar(members)
    pinned(dev.downloads)
    res = ctl.install_ryzenadj()
    assert not res["ok"] and "unsafe" in res["error"]
    assert not (tmp_path / "runtime" / "bin").exists()


def test_install_missing_binary_and_download_error(dev, ctl, pinned, monkeypatch):
    dev.downloads = make_tar([("readme", b"x", "file")])
    pinned(dev.downloads)
    assert "does not contain" in ctl.install_ryzenadj()["error"]

    def boom(url, timeout=60):
        raise OSError("offline")

    monkeypatch.setattr(ryzenadj.sysio, "download", boom)
    assert "Download failed" in ctl.install_ryzenadj()["error"]


def test_install_smoke_test_failure_removes_binary(dev, ctl, pinned, tmp_path):
    dev.downloads = make_tar([("ryzenadj", b"x", "file")])
    pinned(dev.downloads)
    dev.ryzenadj_ok = False
    assert not ctl.install_ryzenadj()["ok"]
    assert not (tmp_path / "runtime" / "bin" / "ryzenadj").exists()


def test_parse_info():
    vals = ryzenadj.parse_info(INFO)
    assert vals["stapm-limit"] == 28.0 and vals["tctl-temp"] == 98.0


def test_ryzenadj_backend_apply_and_leave(dev, ctl, pinned, tmp_path):
    dev.downloads = make_tar([("ryzenadj", b"x", "file")])
    pinned(dev.downloads)
    dev.ryzenadj_info = INFO
    ctl.install_ryzenadj()
    assert ctl.set_setting("tdp_backend", "ryzenadj")["ok"]
    ctl.set_mode("custom")
    assert ctl.set_custom(18)["ok"]
    apply_cmd = [c for c in dev.cmds if c[0].endswith("ryzenadj") and "--stapm-limit=18000" in c]
    assert apply_cmd and "--tctl-temp=95" in apply_cmd[-1]
    assert "--fast-limit=18000" in apply_cmd[-1] and "--slow-limit=18000" in apply_cmd[-1]
    assert ctl.s.get("ryzenadj_original")["values"]["stapm-limit"] == 28.0
    dev.cmds.clear()
    assert ctl.set_setting("tdp_backend", "firmware")["ok"]
    # saved profile (balanced) differs from the current one (performance): bounce via PPD
    assert ["busctl"] == [c[0] for c in dev.cmds if c[0] == "busctl"][:1]
    assert ctl.s.get("ryzenadj_original") is None
    assert dev.ppd_profile == "performance"


def test_ryzenadj_backend_needs_install(dev, ctl):
    assert not ctl.set_setting("tdp_backend", "ryzenadj")["ok"]


# ---- battery -----------------------------------------------------------------------
def charge_battery(dev):
    dev.put(f"{BAT}/charge_full", 6000000)
    dev.put(f"{BAT}/charge_full_design", 6400000)
    dev.put(f"{BAT}/charge_now", 3000000)
    dev.put(f"{BAT}/current_now", 1500000)
    dev.put(f"{BAT}/voltage_now", 15000000)


def test_health_charge_variant(dev):
    charge_battery(dev)
    h = battery.health()
    assert h["health_pct"] == 93.8
    assert h["watts"] == -22.5 and h["voltage"] == 15.0
    assert h["seconds_remaining"] == 7200
    assert h["cycles"] is None and h["temp_c"] is None


def test_health_charging_and_cycles_temp(dev):
    charge_battery(dev)
    dev.put(f"{BAT}/status", "Charging")
    dev.put(f"{BAT}/cycle_count", 42)
    dev.put(f"{BAT}/temp", 305)
    h = battery.health()
    assert h["watts"] == 22.5 and h["seconds_remaining"] == 7200
    assert h["cycles"] == 42 and h["temp_c"] == 30.5


def test_health_energy_variant(dev):
    dev.put(f"{BAT}/energy_full", 50000000)
    dev.put(f"{BAT}/energy_full_design", 50000000)
    dev.put(f"{BAT}/energy_now", 25000000)
    dev.put(f"{BAT}/power_now", 12500000)
    dev.put(f"{BAT}/voltage_now", 15000000)
    dev.put(f"{BAT}/cycle_count", 0)
    h = battery.health()
    assert h["health_pct"] == 100.0 and h["watts"] == -12.5
    assert h["seconds_remaining"] == 7200 and h["cycles"] is None


def test_health_missing_everything(dev):
    h = battery.health()
    assert h["health_pct"] is None and h["watts"] is None and h["seconds_remaining"] is None


def test_limit_end_only(dev, ctl):
    assert ctl.set_charge_limit(80)["ok"]
    assert dev.get(f"{BAT}/charge_control_end_threshold") == "80"


def test_limit_with_start_threshold(dev, ctl):
    dev.put(f"{BAT}/charge_control_start_threshold", 95)
    assert ctl.set_charge_limit(80)["ok"]
    assert dev.get(f"{BAT}/charge_control_start_threshold") == "75"
    assert ctl.set_charge_limit(100)["ok"]
    assert dev.get(f"{BAT}/charge_control_start_threshold") == "95"


def test_limit_validation(dev, ctl):
    assert not ctl.set_charge_limit(10)["ok"]
    assert not ctl.set_charge_limit("x")["ok"]


def test_limit_reapplied_at_startup(dev, ctl, tmp_path):
    ctl.set_charge_limit(80)
    dev.put(f"{BAT}/charge_control_end_threshold", 100)
    Controller(str(tmp_path / "settings"), str(tmp_path / "runtime"), "/decky").startup()
    assert dev.get(f"{BAT}/charge_control_end_threshold") == "80"


def test_full_once_restores_at_100(dev, ctl):
    ctl.set_charge_limit(80)
    dev.put("sys/class/power_supply/ADP1/online", 1)
    res = ctl.charge_full_once()
    assert res["state"]["battery"]["full_once_pending"]
    assert dev.get(f"{BAT}/charge_control_end_threshold") == "100"
    ctl.tick()
    assert dev.get(f"{BAT}/charge_control_end_threshold") == "100"  # still charging
    dev.put(f"{BAT}/capacity", 100)
    ctl.tick()
    assert dev.get(f"{BAT}/charge_control_end_threshold") == "80"
    assert not ctl.get_state()["battery"]["full_once_pending"]


def test_full_once_restores_on_unplug(dev, ctl):
    ctl.set_charge_limit(90)
    dev.put("sys/class/power_supply/ADP1/online", 1)
    ctl.tick()
    ctl.charge_full_once()
    dev.put("sys/class/power_supply/ADP1/online", 0)
    ctl.tick()
    assert dev.get(f"{BAT}/charge_control_end_threshold") == "90"


def test_full_once_pending_persists_and_clears_when_unplugged(dev, ctl, tmp_path):
    ctl.set_charge_limit(80)
    dev.put("sys/class/power_supply/ADP1/online", 1)
    ctl.charge_full_once()
    again = Controller(str(tmp_path / "settings"), str(tmp_path / "runtime"), "/decky")
    assert again.s.get("full_once_pending")
    dev.put("sys/class/power_supply/ADP1/online", 0)
    again.startup()
    assert dev.get(f"{BAT}/charge_control_end_threshold") == "80"


def test_full_once_without_saved_limit_remembers_current(dev, ctl):
    dev.put(f"{BAT}/charge_control_end_threshold", 85)
    ctl.charge_full_once()
    ctl.cancel_full_once()
    assert dev.get(f"{BAT}/charge_control_end_threshold") == "85"
