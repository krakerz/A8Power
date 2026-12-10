import logging
from pathlib import Path

import pytest

from a8power import bootlimine, vrr
from a8power.bootkit import param

FIXTURE = Path(__file__).parent / "fixtures" / "limine-cachyos.conf"
CONF = "boot/limine.conf"
IMG = "boot/a8power-edid.img"
CMDLINE = "quiet splash rw rootflags=subvol=/@ root=UUID=abc"
OURS = param("eDP-1")


def bzimage(release: str) -> bytes:
    data = bytearray(0x400)
    data[0x202:0x206] = b"HdrS"
    data[0x20E:0x210] = (0x100).to_bytes(2, "little")
    data[0x300 : 0x300 + len(release)] = release.encode()
    return bytes(data)


@pytest.fixture
def lim(dev, monkeypatch):
    monkeypatch.setattr(vrr, "connector", lambda: "eDP-1")
    dev.put(CONF, FIXTURE.read_text())
    dev.put("proc/mounts", "/dev/nvme0n1p1 /boot vfat rw 0 0\n/dev/nvme0n1p2 / btrfs rw 0 0\n")
    dev.put("proc/cmdline", CMDLINE)
    dev.put("proc/sys/kernel/osrelease", "6.12.1-deckify")
    for kernel in ("deckify", "lts"):
        (dev.root / f"boot/vmlinuz-linux-cachyos-{kernel}").write_bytes(bzimage(f"6.12.1-{kernel} (build) #1"))
        dev.put(f"boot/initramfs-linux-cachyos-{kernel}.img", "x")
    dev.put("boot/amd-ucode.img", "x")
    return bootlimine.Limine()


def conf(dev) -> str:
    return (dev.root / CONF).read_text()


def test_install_renders_block_for_running_kernel(dev, lim):
    assert lim.install(b"EDID", "eDP-1") is None
    assert (dev.root / IMG).exists()
    out = conf(dev)
    assert out.startswith(FIXTURE.read_text())
    block = out[len(FIXTURE.read_text()) :].splitlines()
    assert block[0] == "# A8Power VRR begin" and block[-1] == "# A8Power VRR end"
    assert "from CachyOS/linux-cachyos-deckify." in block[1] and block[1].endswith("/boot/a8power-edid.img")
    assert block[2:] == [
        "/linux-cachyos-deckify + VRR 30-120 Hz",
        "    protocol: linux",
        "    path: boot():/vmlinuz-linux-cachyos-deckify",
        f"    cmdline: {CMDLINE} {OURS}",
        "    module_path: boot():/amd-ucode.img",
        "    module_path: boot():/initramfs-linux-cachyos-deckify.img",
        "    module_path: boot():/a8power-edid.img",
        "# A8Power VRR end",
    ]
    assert out.count("drm.edid_firmware=") == 1


def test_ambiguous_base_resolved_by_kernel_header(dev, lim):
    dev.put("proc/sys/kernel/osrelease", "6.12.1-lts")
    assert lim.install(b"EDID", "eDP-1") is None
    assert "path: boot():/vmlinuz-linux-cachyos-lts" in conf(dev).split("# A8Power VRR begin")[1]


def test_reinstall_is_idempotent_and_booted_with_ours(dev, lim):
    assert lim.install(b"EDID", "eDP-1") is None
    first = conf(dev)
    dev.put("proc/cmdline", f"{CMDLINE} {OURS}")
    assert lim.install(b"EDID", "eDP-1") is None
    assert conf(dev) == first
    st = lim.status()
    assert st["booted_with"] and st["installed"] and not st["stale"]


def test_status_modes(dev, lim):
    assert not lim.status()["installed"]
    lim.install(b"EDID", "eDP-1")
    st = lim.status()
    assert st["installed"] and st["first_boot"] == "menu" and st["menu_title"] == "linux-cachyos-deckify + VRR 30-120 Hz"
    assert st["base"] == "CachyOS/linux-cachyos-deckify" and not st["can_default"] and st["notice"]
    assert st["experimental"] is True and not st["base_missing"]
    dev.put(CONF, "remember_last_entry: yes\n" + conf(dev))
    st = lim.status()
    assert st["can_default"] and st["notice"] is None


def test_sync_readds_block_dropped_by_tooling(dev, lim, caplog):
    lim.install(b"EDID", "eDP-1")
    with_block = conf(dev)
    dev.put(CONF, FIXTURE.read_text())
    assert lim.status()["installed"]
    with caplog.at_level(logging.INFO):
        lim.sync(logging.getLogger("t"))
    assert conf(dev) == with_block
    assert "re-added" in caplog.text


def test_sync_refreshes_stale_block(dev, lim):
    lim.install(b"EDID", "eDP-1")
    dev.put(CONF, conf(dev).replace("quiet splash rw", "quiet rw", 2))
    dev.put("proc/cmdline", "quiet rw rootflags=subvol=/@ root=UUID=abc")
    assert lim.status()["stale"]
    lim.sync(logging.getLogger("t"))
    assert not lim.status()["stale"]


def test_sync_without_image_does_nothing(dev, lim):
    lim.sync(logging.getLogger("t"))
    assert conf(dev) == FIXTURE.read_text()


def test_remove_leaves_rest_byte_identical(dev, lim):
    lim.install(b"EDID", "eDP-1")
    assert lim.remove() is None
    assert (dev.root / CONF).read_bytes() == FIXTURE.read_bytes()
    assert not (dev.root / IMG).exists()
    assert lim.remove() is None


def test_remove_when_block_already_dropped_still_deletes_image(dev, lim):
    lim.install(b"EDID", "eDP-1")
    dev.put(CONF, FIXTURE.read_text())
    assert lim.remove() is None
    assert not (dev.root / IMG).exists()


def test_enrolled_config_refused(dev, lim):
    assert lim.problem() is None
    dev.put("etc/default/limine", 'ENABLE_ENROLL_LIMINE_CONFIG="yes"\n')
    assert "hash-locked" in lim.problem()


def test_non_boot_resource_refused(dev, lim):
    dev.put(CONF, conf(dev).replace("boot():/amd-ucode.img", "guid(abc):/amd-ucode.img", 1))
    assert "boot partition" in lim.problem()


def test_missing_initrd_is_an_error_and_leaves_nothing(dev, lim):
    (dev.root / "boot/initramfs-linux-cachyos-deckify.img").unlink()
    assert "initrd" in lim.install(b"EDID", "eDP-1")
    assert conf(dev) == FIXTURE.read_text() and not (dev.root / IMG).exists()


def test_unknown_kernel_is_an_error(dev, lim):
    dev.put("proc/cmdline", "root=UUID=other")
    assert "running kernel" in lim.install(b"EDID", "eDP-1")


def test_detect(dev, lim):
    assert lim.detect()
    dev.put("boot/grub/grub.cfg", "x")
    assert not lim.detect()


def test_sync_warns_when_booted_with_ours_but_not_wide(dev, lim, monkeypatch, caplog):
    lim.install(b"EDID", "eDP-1")
    dev.put("proc/cmdline", f"{CMDLINE} {OURS}")
    monkeypatch.setattr(vrr, "active_range", lambda: (48, 120))
    with caplog.at_level(logging.WARNING):
        lim.sync(logging.getLogger("t"))
    assert "range" in caplog.text
