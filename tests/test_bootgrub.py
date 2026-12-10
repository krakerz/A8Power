from pathlib import Path

import pytest

from a8power import bootgrub, bootvrr, sysio, vrr

FIXTURES = Path(__file__).parent / "fixtures"
EDID = "sys/class/drm/card1-eDP-1/edid"
DIR = "sys/kernel/debug/dri/1/eDP-1"
GRUBENV = "boot/grub/grubenv"
CUSTOM = "boot/grub/custom.cfg"
IMG = "boot/a8power-edid.img"
BLS = "boot/loader/entries"
BLS_FILE = f"{BLS}/a8power-vrr.conf"
OURS = "drm.edid_firmware=eDP-1:edid/a8power-30-120.bin"
ARCH_CMD = "BOOT_IMAGE=/@/boot/vmlinuz-linux-cachyos-deckify root=UUID=abc rw rootflags=subvol=/@ quiet"
MACHINE = "0123456789abcdef0123456789abcdef"


class Log:
    def __init__(self):
        self.lines: list[str] = []

    def info(self, msg, *args):
        self.lines.append(msg % args)

    warning = info


class Grub:
    """GRUB as seen from the plugin: a fake /boot, /proc and a scripted grub-editenv working on the grubenv file."""

    def __init__(self, dev, monkeypatch, cfg="grub-arch.cfg", cmd=ARCH_CMD, fs="ext4", source="/dev/nvme0n1p2"):
        self.dev = dev
        self.calls: list[list[str]] = []
        self.fail = False
        monkeypatch.setattr(vrr, "_mount_tried", True)
        (dev.root / EDID).parent.mkdir(parents=True, exist_ok=True)
        (dev.root / EDID).write_bytes((FIXTURES / "a8_edid.bin").read_bytes())
        dev.put(f"{DIR}/edid_override", "")
        self.set_range(48, 120)
        self.cfg(cfg)
        dev.put("usr/bin/grub-editenv", "")
        dev.put(GRUBENV, "# GRUB Environment Block\n" + "#" * 40)
        dev.put("proc/cmdline", cmd)
        dev.put("proc/mounts", f"{source} /boot {fs} rw 0 0\n")
        real = dev.run

        def run(cmd, timeout=10):
            if not cmd[0].endswith("grub-editenv"):
                return real(cmd, timeout)
            self.calls.append(list(cmd))
            if self.fail:
                return 1, "", "boom"
            values = self.env()
            if cmd[2] == "set":
                values.update(a.split("=", 1) for a in cmd[3:])
            else:
                for key in cmd[3:]:
                    values.pop(key, None)
            body = "".join(f"{k}={v}\n" for k, v in values.items())
            dev.put(GRUBENV, "# GRUB Environment Block\n" + body + "#" * 40)
            return 0, "", ""

        monkeypatch.setattr(sysio, "run", run)

    def cfg(self, name):
        self.dev.put("boot/grub/grub.cfg", (FIXTURES / name).read_text())

    def set_range(self, lo, hi):
        self.dev.put(f"{DIR}/vrr_range", f"Min: {lo}\nMax: {hi}\n")

    def env(self) -> dict:
        return bootgrub.env()

    def custom(self) -> str:
        return (self.dev.root / CUSTOM).read_text()

    def boot_ours(self):
        self.dev.put("proc/cmdline", ARCH_CMD + f" {OURS}")

    def kernel_files(self):
        self.dev.put("boot/initramfs-linux-cachyos-deckify.img", "x")


@pytest.fixture
def grub(dev, monkeypatch):
    g = Grub(dev, monkeypatch)
    g.kernel_files()
    return g


def install() -> str | None:
    return bootvrr.install()


def test_detects_grub_and_orders_after_others(grub):
    assert bootvrr.backend().name == "GRUB"


def test_install_adds_block_and_keeps_user_lines(grub, dev):
    dev.put(CUSTOM, "# my own stuff\nmenuentry 'Mine' {\n  true\n}\n")
    assert install() is None
    text = grub.custom()
    assert text.startswith("# my own stuff\nmenuentry 'Mine' {\n  true\n}\n")
    assert text.count(bootgrub.BEGIN) == 1 and text.count(bootgrub.END) == 1
    block = text[text.index(bootgrub.BEGIN) :]
    assert "from 'Arch Linux'" in block  # the top-level entry, not the submenu one
    assert "menuentry 'Arch Linux + VRR 30-120 Hz' --id a8power-vrr {" in block
    assert (dev.root / IMG).exists()
    assert bootvrr.status()["menu_title"] == "Arch Linux + VRR 30-120 Hz"


def test_linux_param_once_and_initrd_in_same_dir(grub, dev):
    assert install() is None
    block = grub.custom()
    linux = next(ln for ln in block.splitlines() if ln.strip().startswith("linux"))
    assert linux.split().count(OURS) == 1 and linux.split()[1] == "/@/boot/vmlinuz-linux-cachyos-deckify"
    initrd = next(ln for ln in block.splitlines() if ln.strip().startswith("initrd"))
    assert initrd.split()[-2:] == ["/@/boot/initramfs-linux-cachyos-deckify.img", "/@/boot/a8power-edid.img"]


def test_rerender_is_idempotent_and_replaces_foreign_edid_param(grub, dev):
    dev.put("proc/cmdline", ARCH_CMD + " drm.edid_firmware=eDP-1:other.bin")
    assert install() is None
    first = grub.custom()
    assert install() is None
    assert grub.custom() == first
    st = bootvrr.status()
    assert st["installed"] and not st["stale"] and not st["base_missing"]
    assert "other.bin" not in first


def test_oneshot_on_plain_filesystem(grub):
    assert install() is None
    assert grub.env()["next_entry"] == "a8power-vrr"
    assert bootvrr.status()["first_boot"] == "oneshot"
    assert grub.calls[-1][1:3] == ["/boot/grub/grubenv", "set"]


def test_menu_mode_on_btrfs(dev, monkeypatch):
    g = Grub(dev, monkeypatch, fs="btrfs")
    g.kernel_files()
    assert install() is None
    assert "next_entry" not in g.env()
    assert not g.calls
    assert bootvrr.status()["first_boot"] == "menu"


def test_menu_mode_on_lvm(dev, monkeypatch):
    g = Grub(dev, monkeypatch, source="/dev/mapper/vg-root")
    g.kernel_files()
    assert bootvrr.backend().oneshot_ok() is False


def test_install_failure_rolls_back_and_keeps_user_lines(grub, dev):
    dev.put(CUSTOM, "# mine\n")
    grub.fail = True
    assert install() == "boom"
    assert grub.custom() == "# mine\n"
    assert not (dev.root / IMG).exists()


def test_install_failure_without_custom_cfg_leaves_nothing(grub, dev):
    grub.fail = True
    assert install() == "boom"
    assert not (dev.root / CUSTOM).exists() and not (dev.root / IMG).exists()


def test_install_refuses_without_initrd_in_boot(dev, monkeypatch):
    Grub(dev, monkeypatch)  # no initramfs file in /boot
    assert install() == "The kernel's initrd isn't in /boot"


def test_sync_promotes_only_on_wide_range(grub, dev):
    assert install() is None
    log = Log()
    bootvrr.sync(log)  # not booted with ours
    assert "saved_entry" not in grub.env()
    grub.boot_ours()
    grub.set_range(48, 120)
    bootvrr.sync(log)
    assert "saved_entry" not in grub.env() and "not making it the default" in log.lines[-1]
    grub.set_range(30, 120)
    dev.put(GRUBENV, "# GRUB Environment Block\nsaved_entry=Arch Linux\n" + "#" * 40)
    bootvrr.sync(log)
    env = grub.env()
    assert env["saved_entry"] == "a8power-vrr" and env[bootgrub.PREV_KEY] == "Arch Linux"
    assert bootvrr.status()["is_default"]
    calls = len(grub.calls)
    bootvrr.sync(log)  # already the default: no second write
    assert len(grub.calls) == calls


def test_sync_without_saved_default_only_logs(dev, monkeypatch):
    g = Grub(dev, monkeypatch, cfg="grub-ubuntu.cfg", cmd="BOOT_IMAGE=/boot/vmlinuz-6.8.0-45-generic root=UUID=xyz ro")
    dev.put("boot/initrd.img-6.8.0-45-generic", "x")
    assert install() is None
    g.dev.put("proc/cmdline", f"BOOT_IMAGE=/boot/vmlinuz-6.8.0-45-generic ro {OURS}")
    g.set_range(30, 120)
    log = Log()
    bootvrr.sync(log)
    assert "saved_entry" not in g.env()
    assert "pick the entry each boot" in log.lines[-1]
    st = bootvrr.status()
    assert st["can_default"] is False and st["is_default"] is False


def test_sync_updates_stale_block(grub, dev):
    assert install() is None
    cfg = (FIXTURES / "grub-arch.cfg").read_text().replace("quiet\n", "quiet loglevel=3\n", 1)
    dev.put("boot/grub/grub.cfg", cfg)
    assert bootvrr.status()["stale"]
    log = Log()
    bootvrr.sync(log)
    assert "loglevel=3" in grub.custom()
    assert not bootvrr.status()["stale"]


def test_status_base_from_marker_when_booted_with_ours(grub):
    assert install() is None
    grub.boot_ours()
    st = bootvrr.status()
    assert st["base"] == "Arch Linux" and st["booted_with"] and not st["base_missing"]


def test_base_missing_when_title_is_gone(grub, dev):
    assert install() is None
    dev.put("boot/grub/grub.cfg", (FIXTURES / "grub-arch.cfg").read_text().replace("'Arch Linux' --class", "'Renamed' --class"))
    grub.boot_ours()
    st = bootvrr.status()
    assert st["base_missing"] and not st["stale"]


def test_remove_restores_previous_default_and_deletes_files(grub, dev):
    dev.put(CUSTOM, "# mine\n")
    assert install() is None
    grub.boot_ours()
    dev.put(GRUBENV, f"# GRUB Environment Block\nsaved_entry=a8power-vrr\n{bootgrub.PREV_KEY}=Arch Linux\nnext_entry=a8power-vrr\n" + "#" * 40)
    assert bootvrr.remove() is None
    env = grub.env()
    assert env["saved_entry"] == "Arch Linux"
    assert "next_entry" not in env and bootgrub.PREV_KEY not in env
    assert grub.custom() == "# mine\n"
    assert not (dev.root / IMG).exists()
    assert bootvrr.remove() is None  # idempotent
    assert not bootvrr.status()["installed"]


def test_remove_unsets_saved_entry_when_there_was_none(grub, dev):
    assert install() is None
    dev.put(GRUBENV, f"# GRUB Environment Block\nsaved_entry=a8power-vrr\n{bootgrub.PREV_KEY}=\n" + "#" * 40)
    assert bootvrr.remove() is None
    assert grub.env() == {}
    assert not (dev.root / CUSTOM).exists()  # only our block was in it


def test_remove_keeps_files_when_restoring_the_default_fails(grub, dev):
    assert install() is None
    dev.put(GRUBENV, f"# GRUB Environment Block\nsaved_entry=a8power-vrr\n{bootgrub.PREV_KEY}=Arch Linux\n" + "#" * 40)
    grub.fail = True
    assert bootvrr.remove() == "boom"
    assert (dev.root / IMG).exists() and bootgrub.BEGIN in grub.custom()


def test_problem_without_custom_cfg_part(grub, dev):
    dev.put("boot/grub/grub.cfg", (FIXTURES / "grub-arch.cfg").read_text().replace("custom.cfg", "other.cfg"))
    ok, reason = bootvrr.support()
    assert not ok and "custom.cfg" in reason


def test_problem_without_editenv(grub, dev):
    (dev.root / "usr/bin/grub-editenv").unlink()
    ok, reason = bootvrr.support()
    assert not ok and "grub-editenv" in reason


def test_hidden_menu_notice(dev, monkeypatch):
    Grub(dev, monkeypatch, cfg="grub-ubuntu.cfg", cmd="BOOT_IMAGE=/boot/vmlinuz-6.8.0-45-generic ro")
    assert "hold Shift" in bootvrr.status()["notice"]
    assert bootvrr.status()["first_boot"] == "oneshot"


def test_no_notice_when_menu_is_shown(grub):
    assert bootvrr.status()["notice"] is None


def test_ubuntu_entry_keeps_var_words_and_dev_prefix(dev, monkeypatch):
    g = Grub(dev, monkeypatch, cfg="grub-ubuntu.cfg", cmd="BOOT_IMAGE=(hd0,gpt2)/boot/vmlinuz-6.8.0-45-generic root=UUID=xyz ro")
    dev.put("boot/initrd.img-6.8.0-45-generic", "x")
    assert install() is None
    text = g.custom()
    assert "$vt_handoff" in text and "if [ x$grub_platform = xxen ]; then insmod xzio; insmod lzopio; fi" in text
    assert "/boot/initrd.img-6.8.0-45-generic /boot/a8power-edid.img" in text
    assert "menuentry 'Ubuntu + VRR 30-120 Hz' --id a8power-vrr {" in text


def test_title_with_quote_round_trips(grub, dev):
    cfg = (FIXTURES / "grub-arch.cfg").read_text().replace("'Arch Linux' --class", "'Arch '\\''Zen'\\'' Linux' --class")
    dev.put("boot/grub/grub.cfg", cfg)
    assert install() is None
    assert "--id a8power-vrr" in grub.custom() and "Arch '\\''Zen'\\'' Linux + VRR" in grub.custom()
    st = bootvrr.status()
    assert st["base"] == "Arch 'Zen' Linux" and not st["stale"] and not st["base_missing"]


def test_parse_entries_marks_submenu_entries():
    entries = bootgrub.parse_entries((FIXTURES / "grub-arch.cfg").read_text())
    assert [(e["title"], e["top_level"]) for e in entries] == [
        ("Arch Linux", True),
        ("Arch Linux, with Linux linux-cachyos-deckify", False),
    ]
    assert entries[0]["id"] == "gnulinux-simple-abc"
    assert entries[0]["linux"] == "/@/boot/vmlinuz-linux-cachyos-deckify"


def test_no_kernel_found_in_cfg(dev, monkeypatch):
    Grub(dev, monkeypatch, cmd="BOOT_IMAGE=/boot/vmlinuz-other root=UUID=abc")
    assert install() == "Could not find the running kernel in the GRUB entries"


# GRUB (BLS)

def bls_entry(version, title="Fedora Linux", extra=""):
    return (
        f"title {title} ({version}) 40 (Workstation Edition)\n"
        f"version {version}\n"
        f"linux /vmlinuz-{version}\n"
        f"initrd /initramfs-{version}.img\n"
        f"options root=UUID=abc ro rootflags=subvol=root rhgb quiet{extra}\n"
        "grub_users $grub_users\n"
        "grub_arg --unrestricted\n"
        "grub_class fedora\n"
    )


def add_kernel(dev, version, flavour="", **kw):
    full = version + flavour
    dev.put(f"{BLS}/{MACHINE}-{full}.conf", bls_entry(full, **kw))
    dev.put(f"boot/vmlinuz-{full}", "k")
    dev.put(f"boot/initramfs-{full}.img", "i")
    return f"{MACHINE}-{full}.conf"


@pytest.fixture
def bls(dev, monkeypatch):
    g = Grub(dev, monkeypatch, cfg="grub-fedora-bls.cfg", cmd="BOOT_IMAGE=(hd0,gpt2)/vmlinuz-6.8.9-300.fc40.x86_64 root=UUID=abc ro")
    dev.put("boot/grub/grub.cfg", (FIXTURES / "grub-fedora-bls.cfg").read_text())
    g.old = add_kernel(dev, "6.8.9-300.fc40.x86_64")
    return g


def test_bls_detected_before_classic(bls):
    assert bootvrr.backend().name == "GRUB (BLS)"


def test_bls_install_writes_entry_with_our_initrd_after_base_initrd(bls, dev):
    assert install() is None
    lines = (dev.root / BLS_FILE).read_text().splitlines()
    assert lines[0].startswith(f"# A8Power: VRR 30-120 Hz, from {bls.old}.")
    assert any(ln.startswith("title Fedora Linux (6.8.9-300.fc40.x86_64) 40 (Workstation Edition) + VRR") for ln in lines)
    i = lines.index("initrd /initramfs-6.8.9-300.fc40.x86_64.img")
    assert lines[i + 1] == "initrd /a8power-edid.img"
    options = next(ln for ln in lines if ln.startswith("options"))
    assert options.split().count(OURS) == 1
    assert (dev.root / IMG).exists()
    assert bls.env()["next_entry"] == "a8power-vrr"
    st = bootvrr.status()
    assert st["installed"] and st["base"] == bls.old and not st["stale"]
    assert st["menu_title"].endswith("+ VRR 30-120 Hz")


def test_bls_leaves_other_entries_alone(bls, dev):
    before = (dev.root / BLS / bls.old).read_text()
    assert install() is None
    assert (dev.root / BLS / bls.old).read_text() == before
    assert bootvrr.remove() is None
    assert not (dev.root / BLS_FILE).exists() and not (dev.root / IMG).exists()
    assert (dev.root / BLS / bls.old).read_text() == before


def test_bls_refuses_kernelopts(bls, dev):
    dev.put(f"{BLS}/{bls.old}", bls_entry("6.8.9-300.fc40.x86_64").replace("root=UUID=abc ro", "$kernelopts"))
    ok, reason = bootvrr.support()
    assert not ok and "$kernelopts" in reason


def test_bls_rebases_onto_the_newest_kernel_on_sync(bls, dev):
    assert install() is None
    new = add_kernel(dev, "6.9.1-200.fc40.x86_64")
    add_kernel(dev, "6.9.5-200.fc40.x86_64", flavour="+debug")  # another flavour: not ours
    st = bootvrr.status()
    assert st["base"] == new and st["stale"]
    log = Log()
    bootvrr.sync(log)
    text = (dev.root / BLS_FILE).read_text()
    assert f"from {new}." in text and "6.9.1-200" in text and "6.8.9" not in text
    assert "initrd /initramfs-6.9.1-200.fc40.x86_64.img\ninitrd /a8power-edid.img" in text
    assert not bootvrr.status()["stale"]


def test_bls_rebase_when_booted_with_ours_and_old_base_removed(bls, dev):
    assert install() is None
    new = add_kernel(dev, "6.9.1-200.fc40.x86_64")
    (dev.root / BLS / bls.old).unlink()
    bls.boot_ours()
    st = bootvrr.status()
    assert st["base"] == new and not st["base_missing"] and st["stale"]
    bootvrr.sync(Log())
    assert f"from {new}." in (dev.root / BLS_FILE).read_text()


def test_bls_newest_skips_entries_without_kernel_file(bls, dev):
    assert install() is None
    new = add_kernel(dev, "6.9.1-200.fc40.x86_64")
    (dev.root / "boot/vmlinuz-6.9.1-200.fc40.x86_64").unlink()
    assert bootvrr.status()["base"] == bls.old != new


def test_bls_version_order_is_numeric(bls, dev):
    add_kernel(dev, "6.10.2-100.fc40.x86_64")
    add_kernel(dev, "6.9.12-300.fc40.x86_64")
    assert bootvrr.backend().base_entry() == f"{MACHINE}-6.10.2-100.fc40.x86_64.conf"


def test_bls_sync_promotes_on_wide_range(bls, dev):
    assert install() is None
    bls.boot_ours()
    bls.set_range(30, 120)
    bootvrr.sync(Log())
    assert bls.env()["saved_entry"] == "a8power-vrr"
    assert bootvrr.remove() is None
    assert "saved_entry" not in bls.env()
