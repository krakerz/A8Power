import logging

import pytest

from a8power import bootostree, sysio, vrr
from a8power.bootkit import param

FILE = "etc/a8power/firmware/edid/a8power-30-120.bin"
OURS = param("eDP-1")


class Rpm:
    """A scripted rpm-ostree on a fake root."""

    def __init__(self, dev, monkeypatch):
        self.dev = dev
        self.calls: list[tuple[list[str], float]] = []
        self.kargs = "root=UUID=abc rw quiet"
        self.fail_on: str | None = None
        dev.put("run/ostree-booted", "")
        dev.put("usr/bin/rpm-ostree", "")
        dev.put("proc/cmdline", "root=UUID=abc rw quiet")
        real = dev.run

        def run(cmd, timeout=10):
            if cmd[0] != "rpm-ostree":
                return real(cmd, timeout)
            self.calls.append((list(cmd), timeout))
            if cmd[1] == "kargs" and cmd[2] == "--deploy-index=0":
                return 0, self.kargs + "\n", ""
            if self.fail_on and cmd[1] == self.fail_on:
                return 1, "", "busy"
            if cmd[1] == "kargs":
                for a in cmd[2:]:
                    key, _, val = a.partition("=")
                    if key == "--append-if-missing" and val not in self.kargs.split():
                        self.kargs += f" {val}"
                    if key == "--delete-if-present":
                        self.kargs = " ".join(t for t in self.kargs.split() if t != val)
            return 0, "", ""

        monkeypatch.setattr(sysio, "run", run)

    def cmds(self) -> list[list[str]]:
        return [c for c, _ in self.calls if c[2:3] != ["--deploy-index=0"]]


@pytest.fixture
def rpm(dev, monkeypatch):
    return Rpm(dev, monkeypatch)


def test_detect_and_problem(dev, rpm):
    ost = bootostree.Ostree()
    assert ost.detect() and ost.problem() is None
    (dev.root / "usr/bin/rpm-ostree").unlink()
    assert "rpm-ostree" in ost.problem()


def test_foreign_firmware_path_refused(dev, rpm):
    dev.put("proc/cmdline", "root=UUID=abc firmware_class.path=/lib/x")
    assert "firmware_class.path" in bootostree.Ostree().problem()
    dev.put("proc/cmdline", f"root=UUID=abc {bootostree.PATH_ARG}")
    assert bootostree.Ostree().problem() is None


def test_install_order_args_and_timeout(dev, rpm):
    dev.put("proc/cmdline", "root=UUID=abc drm.edid_firmware=DP-1:other.bin")
    assert bootostree.Ostree().install(b"EDID", "eDP-1") is None
    assert (dev.root / FILE).read_bytes() == b"EDID"
    assert rpm.cmds() == [
        ["rpm-ostree", "initramfs-etc", f"--track=/{FILE}"],
        ["rpm-ostree", "kargs", f"--append-if-missing={bootostree.PATH_ARG}", f"--append-if-missing={OURS}",
         "--delete-if-present=drm.edid_firmware=DP-1:other.bin"],
    ]
    assert all(t == 900 for _, t in rpm.calls)


def test_install_kargs_failure_untracks(dev, rpm):
    rpm.fail_on = "kargs"
    assert bootostree.Ostree().install(b"EDID", "eDP-1") == "busy"
    assert rpm.cmds()[-1] == ["rpm-ostree", "initramfs-etc", f"--untrack=/{FILE}"]
    assert not (dev.root / FILE).exists()


def test_install_track_failure_keeps_nothing(dev, rpm):
    rpm.fail_on = "initramfs-etc"
    assert bootostree.Ostree().install(b"EDID", "eDP-1") == "busy"
    assert [c[1] for c in rpm.cmds()] == ["initramfs-etc"]
    assert not (dev.root / FILE).exists()


def test_status_pending_then_booted(dev, rpm):
    ost = bootostree.Ostree()
    st = ost.status()
    assert not st["installed"] and st["first_boot"] == "deploy" and st["experimental"] is True
    assert ost.install(b"EDID", "eDP-1") is None
    st = ost.status()
    assert st["installed"] and st["is_default"] and not st["booted_with"] and not st["can_default"]
    assert "rollback" in st["notice"]
    dev.put("proc/cmdline", f"root=UUID=abc {OURS}")
    assert ost.status()["booted_with"]


def test_remove_commands_and_idempotent(dev, rpm):
    ost = bootostree.Ostree()
    assert ost.install(b"EDID", "eDP-1") is None
    rpm.calls.clear()
    assert ost.remove() is None
    assert rpm.cmds() == [
        ["rpm-ostree", "kargs", f"--delete-if-present={OURS}", f"--delete-if-present={bootostree.PATH_ARG}"],
        ["rpm-ostree", "initramfs-etc", f"--untrack=/{FILE}"],
    ]
    assert not (dev.root / FILE).exists()
    rpm.calls.clear()
    assert ost.remove() is None
    assert rpm.cmds() == []


def test_remove_failure_keeps_file(dev, rpm):
    ost = bootostree.Ostree()
    ost.install(b"EDID", "eDP-1")
    rpm.fail_on = "kargs"
    assert ost.remove() == "busy"
    assert (dev.root / FILE).exists()


def test_sync_warns_when_booted_but_not_wide(dev, rpm, monkeypatch, caplog):
    monkeypatch.setattr(vrr, "active_range", lambda: (48, 120))
    dev.put("proc/cmdline", f"root=UUID=abc {OURS}")
    with caplog.at_level(logging.WARNING):
        bootostree.Ostree().sync(logging.getLogger("t"))
    assert "range" in caplog.text
    caplog.clear()
    dev.put("proc/cmdline", "root=UUID=abc")
    bootostree.Ostree().sync(logging.getLogger("t"))
    assert not caplog.text
