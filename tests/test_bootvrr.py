import logging
from pathlib import Path

import pytest

from a8power import bootvrr, sysio, vrr
from a8power.manager import Controller

FIXTURE = Path(__file__).parent / "fixtures" / "a8_edid.bin"
EDID = "sys/class/drm/card1-eDP-1/edid"
DIR = "sys/kernel/debug/dri/1/eDP-1"
ENTRIES = "boot/loader/entries"
ENTRY = f"{ENTRIES}/a8power-vrr.conf"
IMG = "boot/a8power-edid.img"
DECKY = "/nonexistent-decky"

DECKY_ENTRY = """title Linux CachyOS Deckify
options quiet splash splash rw rootflags=subvol=/@ root=UUID=abc usbcore.autosuspend=-1
linux /vmlinuz-linux-cachyos-deckify
initrd /initramfs-linux-cachyos-deckify.img
"""
BASE = "linux-cachyos-deckify.conf"


def factory() -> bytes:
    return FIXTURE.read_bytes()


def var(name: str, text: str) -> bytes:
    return b"\x07\x00\x00\x00" + text.encode("utf-16-le") + b"\0\0"


class Boot:
    """systemd-boot as seen from the plugin: efivars, entry files and a scripted bootctl."""

    def __init__(self, dev, monkeypatch):
        self.dev = dev
        self.ctl: list[list[str]] = []
        self.ctl_fail = False
        monkeypatch.setattr(vrr, "_mount_tried", True)
        (dev.root / EDID).parent.mkdir(parents=True, exist_ok=True)
        (dev.root / EDID).write_bytes(factory())
        dev.put(f"{DIR}/edid_override", "")
        self.set_range(48, 120)
        self.efi("LoaderInfo", "systemd-boot 262.2-1-arch")
        self.efi("LoaderEntrySelected", BASE)
        dev.put(f"{ENTRIES}/{BASE}", DECKY_ENTRY)
        real = dev.run

        def run(cmd, timeout=10):
            if cmd[0] != "bootctl":
                return real(cmd, timeout)
            self.ctl.append(list(cmd))
            return (1, "", "boom") if self.ctl_fail else (0, "", "")

        monkeypatch.setattr(sysio, "run", run)

    def efi(self, name, text):
        path = self.dev.root / "sys/firmware/efi/efivars" / f"{name}-{bootvrr.LOADER_GUID}"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(var(name, text))

    def set_range(self, lo, hi):
        self.dev.put(f"{DIR}/vrr_range", f"Min: {lo}\nMax: {hi}\n")

    def entry(self) -> str:
        return (self.dev.root / ENTRY).read_text()

    def files(self) -> bool:
        return (self.dev.root / ENTRY).exists() and (self.dev.root / IMG).exists()


@pytest.fixture
def boot(dev, monkeypatch):
    return Boot(dev, monkeypatch)


def parse_cpio(raw: bytes):
    out, pos = [], 0
    while True:
        assert raw[pos : pos + 6] == b"070701"
        f = [int(raw[pos + 6 + 8 * i : pos + 14 + 8 * i], 16) for i in range(13)]
        ino, mode, nlink, size, namesize = f[0], f[1], f[4], f[6], f[11]
        name_end = pos + 110 + namesize
        name = raw[pos + 110 : name_end - 1].decode()
        assert raw[name_end - 1] == 0
        data_at = name_end + (-name_end % 4)
        assert data_at % 4 == 0
        data = raw[data_at : data_at + size]
        pos = data_at + size + (-size % 4)
        out.append((name, mode, nlink, ino, data))
        if name == "TRAILER!!!":
            assert pos == len(raw)
            return out


def test_cpio_roundtrip():
    payload = b"abcde"  # not a multiple of 4: exercises the padding
    entries = parse_cpio(bootvrr.cpio_newc({"usr/lib/firmware/edid/x.bin": payload}))
    assert [e[0] for e in entries] == ["usr", "usr/lib", "usr/lib/firmware", "usr/lib/firmware/edid",
                                       "usr/lib/firmware/edid/x.bin", "TRAILER!!!"]
    assert [e[1] for e in entries] == [0o040755] * 4 + [0o100644, 0]
    assert entries[4][4] == payload and entries[4][2] == 1
    assert [e[3] for e in entries[:5]] == [1, 2, 3, 4, 5]


def test_render_entry_from_deckify():
    out = bootvrr.render_entry(DECKY_ENTRY, BASE, "eDP-1")
    lines = out.splitlines()
    assert lines[0].startswith("# A8Power: VRR 30-120 Hz, from linux-cachyos-deckify.conf.")
    assert "title Linux CachyOS Deckify + VRR 30-120 Hz" in lines
    assert lines.index("initrd /a8power-edid.img") == lines.index("initrd /initramfs-linux-cachyos-deckify.img") + 1
    opts = [ln for ln in lines if ln.startswith("options")]
    assert len(opts) == 1
    assert opts[0].endswith("usbcore.autosuspend=-1 drm.edid_firmware=eDP-1:edid/a8power-30-120.bin")
    assert "linux /vmlinuz-linux-cachyos-deckify" in lines
    assert out.count("drm.edid_firmware=") == 1


def test_render_replaces_existing_firmware_and_rerender():
    base = DECKY_ENTRY.replace("quiet", "quiet drm.edid_firmware=eDP-1:edid/other.bin")
    out = bootvrr.render_entry(base, BASE, "eDP-1")
    assert out.count("drm.edid_firmware=") == 1 and "other.bin" not in out
    # re-rendering our own output (marker stripped) keeps one parameter
    again = bootvrr.render_entry(out, BASE, "eDP-1")
    assert again.count("drm.edid_firmware=") == 1


def test_render_two_initrds_goes_after_last():
    base = DECKY_ENTRY.replace("initrd /init", "initrd /amd-ucode.img\ninitrd /init")
    lines = bootvrr.render_entry(base, BASE, "eDP-1").splitlines()
    assert lines.index("initrd /a8power-edid.img") == lines.index("initrd /initramfs-linux-cachyos-deckify.img") + 1


def test_marker_round_trip(dev, boot):
    assert bootvrr.install() is None
    boot.efi("LoaderEntrySelected", "a8power-vrr.conf")
    assert bootvrr.base_entry() == BASE


def test_render_needs_options_and_linux():
    with pytest.raises(ValueError):
        bootvrr.render_entry("title x\nlinux /v\n", BASE, "eDP-1")
    with pytest.raises(ValueError):
        bootvrr.render_entry("title x\noptions a\n", BASE, "eDP-1")


def test_install_writes_files_and_sets_oneshot(dev, boot):
    assert bootvrr.install() is None
    assert boot.files()
    assert boot.ctl == [["bootctl", "set-oneshot", "a8power-vrr.conf"]]
    assert boot.entry() == bootvrr.render_entry(DECKY_ENTRY, BASE, "eDP-1")
    img = parse_cpio((dev.root / IMG).read_bytes())
    assert img[4][0] == "usr/lib/firmware/edid/a8power-30-120.bin" and img[4][4] == vrr.patch(factory())
    assert not (dev.root / f"{ENTRY}.tmp").exists()


def test_install_failure_removes_files(dev, boot):
    boot.ctl_fail = True
    assert bootvrr.install() == "boom"
    assert not (dev.root / ENTRY).exists() and not (dev.root / IMG).exists()


def test_install_base_without_options_is_an_error(dev, boot):
    dev.put(f"{ENTRIES}/{BASE}", "title x\nlinux /v\n")
    assert "no kernel or no options" in bootvrr.install()
    assert not boot.files()


def test_unsupported_cases(dev, boot):
    assert bootvrr.support() == (True, None)
    boot.efi("LoaderInfo", "GRUB 2.12")
    ok, reason = bootvrr.support()
    assert not ok and "systemd-boot" in reason
    assert bootvrr.install() == reason
    boot.efi("LoaderInfo", "systemd-boot 262.2-1-arch")
    (dev.root / EDID).write_bytes(b"\x00" * 256)
    ok, reason = bootvrr.support()
    assert not ok and "A8" in reason


def test_no_entries_dir(dev, boot):
    (dev.root / ENTRIES / BASE).unlink()
    (dev.root / ENTRIES).rmdir()
    ok, reason = bootvrr.support()
    assert not ok and "systemd-boot" in reason


def test_efivar_decoding(dev, boot):
    assert bootvrr.efivar("LoaderInfo") == "systemd-boot 262.2-1-arch"
    assert bootvrr.efivar("LoaderEntryOneShot") is None
    boot.efi("LoaderEntryOneShot", "")
    assert bootvrr.efivar("LoaderEntryOneShot") is None


def test_sync_rewrites_stale_entry(dev, boot):
    assert bootvrr.install() is None
    dev.put(f"{ENTRIES}/{BASE}", DECKY_ENTRY.replace("autosuspend=-1", "autosuspend=2"))
    assert bootvrr.status()["stale"]
    bootvrr.sync(logging.getLogger("t"))
    assert "autosuspend=2" in boot.entry() and not bootvrr.status()["stale"]


def test_sync_promotes_working_boot(dev, boot):
    assert bootvrr.install() is None
    boot.ctl.clear()
    boot.efi("LoaderEntrySelected", "a8power-vrr.conf")
    boot.set_range(30, 120)
    bootvrr.sync(logging.getLogger("t"))
    assert boot.ctl == [["bootctl", "set-default", "a8power-vrr.conf"]]
    boot.ctl.clear()
    boot.efi("LoaderEntryDefault", "a8power-vrr.conf")
    bootvrr.sync(logging.getLogger("t"))
    assert boot.ctl == []


def test_sync_does_not_promote_stock_range(dev, boot, caplog):
    assert bootvrr.install() is None
    boot.ctl.clear()
    boot.efi("LoaderEntrySelected", "a8power-vrr.conf")
    with caplog.at_level(logging.WARNING):
        bootvrr.sync(logging.getLogger("t"))
    assert boot.ctl == [] and "not making it the default" in caplog.text


def test_sync_does_nothing_when_not_installed(dev, boot):
    bootvrr.sync(logging.getLogger("t"))
    assert boot.ctl == [] and not boot.files()


def test_remove_clears_default_and_oneshot(dev, boot):
    assert bootvrr.install() is None
    boot.ctl.clear()
    boot.efi("LoaderEntryDefault", "a8power-vrr.conf")
    boot.efi("LoaderEntryOneShot", "a8power-vrr.conf")
    assert bootvrr.remove() is None
    assert boot.ctl == [["bootctl", "set-default", ""], ["bootctl", "set-oneshot", ""]]
    assert not (dev.root / ENTRY).exists() and not (dev.root / IMG).exists()


def test_remove_is_idempotent(dev, boot):
    assert bootvrr.remove() is None and bootvrr.remove() is None
    assert boot.ctl == []


def test_remove_when_booted_with_points_oneshot_at_base(dev, boot):
    assert bootvrr.install() is None
    boot.ctl.clear()
    boot.efi("LoaderEntrySelected", "a8power-vrr.conf")
    assert bootvrr.remove() is None
    assert boot.ctl == [["bootctl", "set-oneshot", BASE]]
    assert not boot.files()


def test_remove_keeps_files_when_default_cannot_be_unset(dev, boot):
    assert bootvrr.install() is None
    boot.efi("LoaderEntryDefault", "a8power-vrr.conf")
    boot.ctl_fail = True
    assert bootvrr.remove() == "boom"
    assert boot.files()


def test_controller_toggle_and_state(dev, boot, tmp_path):
    c = Controller(str(tmp_path / "settings"), str(tmp_path / "runtime"), DECKY)
    res = c.set_vrr_boot(True)
    assert res["ok"] and res["state"]["vrr"]["installed"] and res["state"]["vrr"]["pending"]
    res = c.set_vrr_boot(False)
    assert res["ok"] and not res["state"]["vrr"]["installed"]
    assert not c.set_vrr_boot("yes")["ok"]
    boot.ctl_fail = True
    assert c.set_vrr_boot(True)["error"] == "boom"


def test_startup_syncs(dev, boot, tmp_path):
    assert bootvrr.install() is None
    boot.efi("LoaderEntrySelected", "a8power-vrr.conf")
    boot.set_range(30, 120)
    boot.ctl.clear()
    Controller(str(tmp_path / "settings"), str(tmp_path / "runtime"), DECKY).startup()
    assert ["bootctl", "set-default", "a8power-vrr.conf"] in boot.ctl


def _no_systemd_boot(dev):
    (dev.root / "sys/firmware/efi/efivars" / f"LoaderInfo-{bootvrr.LOADER_GUID}").unlink()


def test_steamos_is_refused(dev, boot):
    _no_systemd_boot(dev)
    dev.put("etc/os-release", 'NAME="SteamOS"\nID=steamos\n')
    ok, reason = bootvrr.support()
    assert not ok and "SteamOS" in reason


def test_ostree_detected_without_systemd_boot(dev, boot, monkeypatch):
    _no_systemd_boot(dev)
    dev.put("run/ostree-booted", "")
    assert bootvrr.backend().name == "Fedora Atomic (rpm-ostree)"


def test_systemd_boot_wins_over_grub(dev, boot):
    dev.put("boot/grub/grub.cfg", "menuentry 'x' {\n}\n")
    assert isinstance(bootvrr.backend(), bootvrr.SystemdBoot)


def test_no_loader(dev, boot):
    _no_systemd_boot(dev)
    ok, reason = bootvrr.support()
    assert not ok and "No supported boot loader" in reason


def test_status_keys_for_systemd_boot(dev, boot):
    st = bootvrr.status()
    assert st["first_boot"] == "oneshot" and st["experimental"] is False and st["loader"] == "systemd-boot"


def test_remove_then_reinstall_while_booted_into_vrr_entry(dev, boot):
    assert bootvrr.install() is None
    boot.efi("LoaderEntrySelected", "a8power-vrr.conf")
    dev.put(f"{ENTRIES}/linux-cachyos-deckify-fallback.conf", DECKY_ENTRY.replace("Deckify", "Deckify Fallback"))
    assert bootvrr.remove() is None
    assert not boot.files()
    assert bootvrr.install() is None
    assert boot.files()
    assert f"from {BASE}." in boot.entry()
