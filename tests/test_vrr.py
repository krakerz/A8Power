from pathlib import Path

import pytest

from a8power import vrr
from a8power.manager import Controller

FIXTURE = Path(__file__).parent / "fixtures" / "a8_edid.bin"
EDID = "sys/class/drm/card1-eDP-1/edid"
DIR = "sys/kernel/debug/dri/1/eDP-1"
DECKY = "/nonexistent-decky"


def factory() -> bytes:
    return FIXTURE.read_bytes()


def ctl(tmp_path):
    return Controller(str(tmp_path / "settings"), str(tmp_path / "runtime"), DECKY)


def test_factory_checksums_are_valid():
    raw = factory()
    assert len(raw) == 256
    assert vrr.sha256(raw) == vrr.FACTORY_SHA256
    assert vrr.block_ok(raw, 0) and vrr.block_ok(raw, 1)
    assert vrr.displayid_ok(raw)
    assert vrr.displayid_span(raw) == (129, 254)
    assert vrr.checksums_ok(raw)
    assert [raw[i] for i in (95, 96, 142, 143)] == [48, 120, 48, 120]


def test_patch_sets_range_and_keeps_checksums_valid():
    raw, out = factory(), vrr.patch(factory())
    assert [out[i] for i in (95, 96, 142, 143)] == [30, 120, 30, 120]
    assert vrr.checksums_ok(out)
    changed = {i for i in range(256) if raw[i] != out[i]}
    assert changed <= {95, 142, 127, 254, 255}  # the range byte(s) that differ plus the three checksums
    assert {95, 142} <= changed


def test_broken_displayid_checksum_is_detected():
    out = bytearray(vrr.patch(factory()))
    out[254] ^= 1
    assert not vrr.displayid_ok(bytes(out))


def test_other_panels_are_refused():
    other = bytearray(factory())
    other[10] ^= 0xFF
    with pytest.raises(ValueError):
        vrr.patch(bytes(other))
    assert vrr.factory_of(bytes(other)) is None
    assert vrr.factory_of(vrr.patch(factory())) == factory()


def test_connector_name():
    assert vrr.connector_of("/sys/class/drm/card1-eDP-1/edid") == "eDP-1"


def test_active_range_reads_debugfs(dev, monkeypatch):
    monkeypatch.setattr(vrr, "_mount_tried", True)
    (dev.root / EDID).parent.mkdir(parents=True, exist_ok=True)
    (dev.root / EDID).write_bytes(factory())
    assert vrr.connector() == "eDP-1" and vrr.active_range() is None
    dev.put(f"{DIR}/edid_override", "")
    dev.put(f"{DIR}/vrr_range", "Min: 48\nMax: 120\n")
    assert vrr.active_range() == (48, 120) and not vrr.is_active()
    dev.put(f"{DIR}/vrr_range", "Min: 30\nMax: 120\n")
    assert vrr.is_active()


def test_patched_edid_maps_back_to_factory():
    assert vrr.factory_of(vrr.patch(factory())) == factory()


BOOT = {"installed": True, "booted_with": False, "is_default": False, "base_missing": False}


def test_state_shape(dev, monkeypatch):
    monkeypatch.setattr(vrr, "_mount_tried", True)
    st = vrr.state(True, None, BOOT)
    assert st == {"supported": True, "reason": None, "installed": True, "pending": True, "booted_with": False,
                  "is_default": False, "active": False, "range": None, "base_missing": False,
                  "panel": "PN8007QB1-2", "loader": None, "experimental": False, "first_boot": "oneshot",
                  "can_default": False, "menu_title": None, "notice": None}
    st = vrr.state(False, "nope", BOOT)
    assert not st["supported"] and not st["installed"] and not st["pending"] and st["panel"] is None
    assert vrr.state(True, None, {**BOOT, "booted_with": True})["pending"] is False


def test_old_saved_setting_is_ignored(dev, tmp_path):
    (tmp_path / "settings").mkdir()
    (tmp_path / "settings" / "a8power.json").write_text('{"vrr_wide": true}')
    c = ctl(tmp_path)
    assert "vrr_wide" not in c.s.data
