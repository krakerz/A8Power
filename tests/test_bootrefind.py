import logging
from pathlib import Path

import pytest

from a8power import bootrefind, vrr
from a8power.bootkit import param

FIXTURE = Path(__file__).parent / "fixtures" / "refind_linux.conf"
CONF = "boot/refind_linux.conf"
IMG = "boot/a8power-edid.img"
OURS = param("eDP-1")
STD = '"Boot with standard options"  "root=UUID=abc rw quiet"'
SINGLE = '"Boot to single-user mode"    "root=UUID=abc rw single"'
VRR_LABEL = '"Boot with standard options + VRR 30-120 Hz"'


def bzimage(release: str) -> bytes:
    data = bytearray(0x400)
    data[0x202:0x206] = b"HdrS"
    data[0x20E:0x210] = (0x100).to_bytes(2, "little")
    data[0x300 : 0x300 + len(release)] = release.encode()
    return bytes(data)


@pytest.fixture
def ref(dev, monkeypatch):
    monkeypatch.setattr(vrr, "connector", lambda: "eDP-1")
    dev.put(CONF, FIXTURE.read_text())
    dev.put("boot/efi/EFI/refind/refind.conf", "")
    dev.put("proc/cmdline", r"initrd=\initramfs-linux.img root=UUID=abc rw quiet")
    dev.put("boot/vmlinuz-linux", "k")
    dev.put("boot/initramfs-linux.img", "i")
    return bootrefind.Refind()


def lines(dev) -> list[str]:
    return (dev.root / CONF).read_text().splitlines()


def test_detect(dev, ref):
    assert ref.detect()
    dev.put("proc/cmdline", "BOOT_IMAGE=/vmlinuz-linux root=UUID=abc")
    assert not ref.detect()


def test_install_inserts_after_base_with_cmdline_initrd(dev, ref):
    assert ref.install(b"EDID", "eDP-1") is None
    out = lines(dev)
    assert out[0] == STD and out[3] == SINGLE
    assert out[1].startswith('# A8Power VRR: from "Boot with standard options". Remove it')
    assert out[2] == (
        f'{VRR_LABEL} "root=UUID=abc rw quiet initrd=\\initramfs-linux.img initrd=\\a8power-edid.img {OURS}"'
    )
    assert (dev.root / IMG).exists()


def test_install_uses_base_initrd_tokens(dev, ref):
    dev.put(CONF, '"Boot" "root=UUID=abc initrd=/boot/initramfs-linux.img rw"\n')
    dev.put("proc/cmdline", "root=UUID=abc")
    assert ref.install(b"EDID", "eDP-1") is None
    assert lines(dev)[2] == f'"Boot + VRR 30-120 Hz" "root=UUID=abc initrd=/boot/initramfs-linux.img initrd=/boot/a8power-edid.img rw {OURS}"'


def test_versioned_kernel_uses_percent_v(dev, ref):
    (dev.root / "boot/vmlinuz-linux").unlink()
    dev.put("boot/vmlinuz-6.8.0-45-generic", "k")
    dev.put("boot/initramfs-6.8.0-45-generic.img", "i")
    dev.put("proc/cmdline", r"initrd=\initramfs-6.8.0-45-generic.img root=UUID=abc rw quiet")
    assert ref.install(b"EDID", "eDP-1") is None
    assert r"initrd=\initramfs-%v.img initrd=\a8power-edid.img" in lines(dev)[2]


def test_multi_kernel_refused_unless_versioned(dev, ref):
    assert ref.problem() is None
    dev.put("boot/vmlinuz-linux-lts", "k")
    assert "several kernels" in ref.problem()
    (dev.root / "boot/vmlinuz-linux").unlink()
    (dev.root / "boot/vmlinuz-linux-lts").unlink()
    (dev.root / "boot/vmlinuz-6.8.0-45-generic").write_bytes(bzimage("6.8.0-45-generic (b) #1"))
    (dev.root / "boot/vmlinuz-6.8.1-1-generic").write_bytes(bzimage("6.8.1-1-generic (b) #1"))
    dev.put("boot/initramfs-6.8.0-45-generic.img", "i")
    dev.put("proc/sys/kernel/osrelease", "6.8.0-45-generic")
    dev.put("proc/cmdline", r"initrd=\initramfs-6.8.0-45-generic.img root=UUID=abc")
    assert ref.problem() is None


def test_missing_initrd_is_an_error_and_leaves_nothing(dev, ref):
    (dev.root / "boot/initramfs-linux.img").unlink()
    assert "initrd" in ref.install(b"EDID", "eDP-1")
    assert (dev.root / CONF).read_text() == FIXTURE.read_text() and not (dev.root / IMG).exists()


def test_reinstall_is_idempotent(dev, ref):
    ref.install(b"EDID", "eDP-1")
    first = (dev.root / CONF).read_text()
    dev.put("proc/cmdline", rf"initrd=\initramfs-linux.img initrd=\a8power-edid.img root=UUID=abc rw quiet {OURS}")
    assert ref.install(b"EDID", "eDP-1") is None
    assert (dev.root / CONF).read_text() == first
    st = ref.status()
    assert st["installed"] and st["booted_with"] and not st["stale"] and not st["is_default"]
    assert st["menu_title"] == "Boot with standard options + VRR 30-120 Hz" and st["first_boot"] == "menu"
    assert st["base"] == "Boot with standard options" and st["can_default"] and st["notice"]


def test_sync_promotes_only_at_wide_range(dev, ref, monkeypatch):
    ref.install(b"EDID", "eDP-1")
    log = logging.getLogger("t")
    ref.sync(log)  # not booted with ours: nothing moves
    assert lines(dev)[0] == STD
    dev.put("proc/cmdline", rf"initrd=\initramfs-linux.img initrd=\a8power-edid.img root=UUID=abc rw quiet {OURS}")
    monkeypatch.setattr(vrr, "active_range", lambda: (48, 120))
    ref.sync(log)
    assert lines(dev)[0] == STD
    monkeypatch.setattr(vrr, "active_range", lambda: vrr.WIDE)
    ref.sync(log)
    out = lines(dev)
    assert out[0].startswith("# A8Power VRR:") and out[1].startswith(VRR_LABEL) and out[2] == STD
    assert ref.status()["is_default"]
    ref.sync(log)
    assert lines(dev) == out


def test_remove_restores_file_byte_identical(dev, ref, monkeypatch):
    ref.install(b"EDID", "eDP-1")
    assert ref.remove() is None
    assert (dev.root / CONF).read_bytes() == FIXTURE.read_bytes() and not (dev.root / IMG).exists()
    ref.install(b"EDID", "eDP-1")
    dev.put("proc/cmdline", rf"initrd=\initramfs-linux.img root=UUID=abc rw quiet {OURS}")
    monkeypatch.setattr(vrr, "active_range", lambda: vrr.WIDE)
    ref.sync(logging.getLogger("t"))
    assert ref.remove() is None
    assert (dev.root / CONF).read_bytes() == FIXTURE.read_bytes()
    assert ref.remove() is None


def test_stale_line_is_refreshed(dev, ref):
    ref.install(b"EDID", "eDP-1")
    dev.put(CONF, (dev.root / CONF).read_text().replace("rw quiet\"", "rw quiet splash\"", 1))
    assert ref.status()["stale"]
    ref.sync(logging.getLogger("t"))
    assert not ref.status()["stale"] and "splash" in lines(dev)[2]


def test_base_line_gone_is_reported(dev, ref):
    ref.install(b"EDID", "eDP-1")
    dev.put(CONF, "\n".join(ln for ln in lines(dev) if "standard options\"" not in ln or ln.startswith("#") or "VRR" in ln) + "\n")
    assert ref.status()["base_missing"]
