"""Boot-time 30-120 Hz VRR: the patched EDID goes to the kernel through `drm.edid_firmware=`.

amdgpu reads the eDP VRR range only at boot (see vrr.py). So a tiny extra initrd carries the patched EDID as a
firmware file and an own boot entry, copied from the booted one, adds that initrd and the kernel parameter. The
distro's entry files are never edited: the kernel-update tooling regenerates them.

Safety: the entry is used for the next boot only (one-shot). It becomes the default once a boot with it really
shows the wide range; if that boot fails, the next boot is the normal entry again.
Backends in BACKENDS (first whose detect() is true wins) implement detect, problem, install, status, sync, remove
and the attrs name and experimental.
"""

import os
import re

from . import bootgrub, bootlimine, bootostree, bootrefind, sysio, vrr
from .bootkit import FIRMWARE, IMG, LOADER_GUID, TITLE_SUFFIX, cpio_newc, efivar, os_release  # noqa: F401 (tests use bootvrr.*)

ESP = "/boot"
ENTRIES = f"{ESP}/loader/entries"
ENTRY_ID = "a8power-vrr.conf"
MARKER = "# A8Power: VRR 30-120 Hz, from {base}. Remove it in A8Power, or delete this file and /boot/a8power-edid.img"
MARKER_RE = re.compile(r"^# A8Power: VRR 30-120 Hz, from (\S+\.conf)\. Remove it")


def _conf_id(entry_id: str) -> str:
    return entry_id if entry_id.endswith(".conf") else f"{entry_id}.conf"


def _key(line: str) -> str:
    return line.split(None, 1)[0] if line.strip() else ""


def render_entry(base_text: str, base_id: str, connector: str, img_path: str = f"/{IMG}") -> str:
    """Our entry from the base entry's text; raises ValueError when the base can't be booted with a new initrd."""
    base_id = _conf_id(base_id)
    lines = [ln for ln in base_text.splitlines() if not MARKER_RE.match(ln)]
    keys = [_key(ln) for ln in lines]
    if "linux" not in keys or "options" not in keys:
        raise ValueError("The boot entry has no kernel or no options line")
    param = f"drm.edid_firmware={connector}:{FIRMWARE}"
    out = list(lines)
    last_opt = max(i for i, k in enumerate(keys) if k == "options")
    cleaned = [t for t in out[last_opt].split()[1:] if not t.startswith("drm.edid_firmware=")]
    out[last_opt] = " ".join(["options", *cleaned, param])
    if "title" in keys:
        i = keys.index("title")
        out[i] = f"{out[i].rstrip()}{TITLE_SUFFIX}"
    else:
        out.insert(0, f"title {base_id.removesuffix('.conf')}{TITLE_SUFFIX}")
        keys.insert(0, "title")
    after = max((i for i, k in enumerate(keys) if k == "initrd"), default=keys.index("linux"))
    out.insert(after + 1, f"initrd {img_path}")
    return "\n".join([MARKER.format(base=base_id), *out]) + "\n"


class SystemdBoot:
    """Entry files, loader variables and bootctl of systemd-boot."""

    name = "systemd-boot"
    experimental = False

    def detect(self) -> bool:
        return (efivar("LoaderInfo") or "").startswith("systemd-boot") and sysio.exists(ENTRIES)

    def problem(self) -> str | None:
        return None

    def booted(self) -> str | None:
        return efivar("LoaderEntrySelected")

    def default(self) -> str | None:
        return efivar("LoaderEntryDefault")

    def oneshot(self) -> str | None:
        return efivar("LoaderEntryOneShot")

    def entry_path(self, entry_id: str) -> str:
        return f"{ENTRIES}/{entry_id}"

    def read_entry(self, entry_id: str) -> str | None:
        return sysio.read(self.entry_path(entry_id))

    def write_atomic(self, path: str, data: bytes) -> None:
        tmp = f"{path}.tmp"
        sysio.write_bytes(tmp, data)
        sysio.rename(tmp, path)

    def write_entry(self, text: str) -> None:
        self.write_atomic(self.entry_path(ENTRY_ID), text.encode())

    def write_img(self, data: bytes) -> None:
        self.write_atomic(f"{ESP}/{IMG}", data)

    def delete_files(self) -> None:
        for path in (self.entry_path(ENTRY_ID), f"{ESP}/{IMG}"):
            sysio.remove(path)
            sysio.remove(f"{path}.tmp")

    def installed(self) -> bool:
        return sysio.exists(self.entry_path(ENTRY_ID)) and sysio.exists(f"{ESP}/{IMG}")

    def bootctl(self, *args: str) -> str | None:
        """Error text, None on success."""
        code, _, err = sysio.run(["bootctl", *args])
        return None if code == 0 else (err.strip() or "bootctl failed")

    def _marker_base(self) -> str | None:
        text = self.read_entry(ENTRY_ID)
        found = MARKER_RE.match(text.splitlines()[0]) if text else None
        return found.group(1) if found else None

    def _fallback_entry(self) -> str | None:
        """Pick a non-VRR base entry when booted into ENTRY_ID and its marker file is gone."""
        default = self.default()
        if default and _conf_id(default) != ENTRY_ID:
            cand = _conf_id(default)
            text = self.read_entry(cand)
            if text is not None:
                keys = {_key(ln) for ln in text.splitlines()}
                if "linux" in keys and "options" in keys:
                    return cand
        release = os.uname().release
        candidates: list[tuple[int, int, str]] = []
        for name in sorted(sysio.listdir(ENTRIES)):
            if not name.endswith(".conf") or name == ENTRY_ID:
                continue
            text = self.read_entry(name)
            if text is None:
                continue
            keys = {_key(ln) for ln in text.splitlines()}
            if "linux" not in keys or "options" not in keys:
                continue
            is_fallback = 1 if "fallback" in name.lower() else 0
            kernel_match = 0 if release and release in text else 1
            candidates.append((is_fallback, kernel_match, name))
        if not candidates:
            return None
        candidates.sort()
        return candidates[0][2]

    def base_entry(self) -> str | None:
        """The entry ours is made from: the booted one, our marker's base, or a fallback non-VRR entry."""
        booted = self.booted()
        if booted and _conf_id(booted) != ENTRY_ID:
            return _conf_id(booted)
        marker = self._marker_base()
        if marker:
            return marker
        return self._fallback_entry()

    def _render(self, base: str, connector: str | None) -> str:
        text = self.read_entry(base)
        if text is None:
            raise ValueError(f"The boot entry {base} was not found")
        if not connector:
            raise ValueError("No built-in screen found")
        return render_entry(text, base, connector)

    def install(self, edid: bytes, connector: str) -> str | None:
        """Write the initrd and the entry, boot with them once. Returns an error string, None on success."""
        base = self.base_entry()
        if not base:
            return "Could not tell which boot entry is running"
        try:
            entry = self._render(base, connector)
            self.write_img(cpio_newc({f"usr/lib/firmware/{FIRMWARE}": edid}))
            self.write_entry(entry)
            err = self.bootctl("set-oneshot", ENTRY_ID)
        except (ValueError, OSError) as exc:
            err = str(getattr(exc, "strerror", None) or exc)
        if err:
            self.delete_files()
            return err
        return None

    def status(self) -> dict:
        installed = self.installed()
        base = self.base_entry() if installed else None
        base_text = self.read_entry(base) if base else None
        stale = False
        if installed and base_text is not None:
            try:
                stale = self.read_entry(ENTRY_ID) != self._render(base, vrr.connector()).rstrip()
            except ValueError:
                stale = False
        return {
            "installed": installed,
            "base": base,
            "booted_with": self.booted() == ENTRY_ID,
            "is_default": self.default() == ENTRY_ID,
            "base_missing": installed and base_text is None,
            "stale": stale,
            "loader": self.name,
            "experimental": self.experimental,
            "first_boot": "oneshot",
            "can_default": True,
            "menu_title": None,
            "notice": None,
        }

    def sync(self, log) -> None:
        """At plugin start: refresh our entry after a kernel update, keep it as default once a boot with it worked."""
        st = self.status()
        if not st["installed"]:
            return
        if st["stale"]:
            try:
                self.write_entry(self._render(st["base"], vrr.connector()))
                log.info("VRR boot entry updated from %s", st["base"])
            except (ValueError, OSError) as exc:
                log.warning("VRR boot entry not updated: %s", exc)
        if st["booted_with"]:
            if vrr.active_range() == vrr.WIDE:
                if not st["is_default"]:
                    err = self.bootctl("set-default", ENTRY_ID)
                    if err:
                        log.warning("VRR boot entry could not be made the default: %s", err)
                    else:
                        log.info("VRR boot entry is now the default")
            else:
                log.warning("Booted with the VRR entry but the range is %s: not making it the default", vrr.active_range())

    def remove(self) -> str | None:
        """Back to the normal boot entry and delete our files. Idempotent. Returns an error string, None on success."""
        base = self.base_entry()
        if self.default() == ENTRY_ID:
            err = self.bootctl("set-default", "")
            if err:
                return err
        if self.oneshot() == ENTRY_ID:
            self.bootctl("set-oneshot", "")
        if self.booted() == ENTRY_ID and base:
            self.bootctl("set-oneshot", base)
        try:
            self.delete_files()
        except OSError as exc:
            return f"Could not delete the boot files: {exc.strerror or exc}"
        return None


class SteamOS:
    """Detected only to be refused: its system is read-only and A/B-updated."""

    name = "SteamOS"
    experimental = False

    def detect(self) -> bool:
        return os_release().get("ID") == "steamos"

    def problem(self) -> str | None:
        return "SteamOS keeps its system read-only and A/B-updated: A8Power can't add a boot entry there"


BACKENDS = (
    SteamOS(),
    SystemdBoot(),
    bootostree.Ostree(),
    bootlimine.Limine(),
    bootrefind.Refind(),
    bootgrub.GrubBls(),
    bootgrub.Grub(),
)


def backend():
    """The first backend that detects its boot loader, None when there is none."""
    return next((b for b in BACKENDS if b.detect()), None)


def support() -> tuple[bool, str | None]:
    """(supported, reason when not)."""
    if vrr.factory_of(vrr.read_edid()) is None:
        return False, "Only the A8's own screen is supported"
    b = backend()
    if b is None:
        return False, "No supported boot loader found (systemd-boot, GRUB, Limine, rEFInd, Fedora Atomic)"
    reason = b.problem()
    return (False, reason) if reason is not None else (True, None)


def base_entry() -> str | None:
    """The systemd-boot entry ours is made from (None for other backends)."""
    b = backend()
    return b.base_entry() if isinstance(b, SystemdBoot) else None


def install() -> str | None:
    """Write the initrd and the entry, boot with them once. Returns an error string, None on success."""
    ok, reason = support()
    if not ok:
        return reason
    connector = vrr.connector()
    if not connector:
        return "No built-in screen found"
    edid = vrr.patch(vrr.factory_of(vrr.read_edid()))
    return backend().install(edid, connector)


def status() -> dict:
    b = backend()
    if b is None or isinstance(b, SteamOS):
        return {
            "installed": False,
            "base": None,
            "booted_with": False,
            "is_default": False,
            "base_missing": False,
            "stale": False,
            "loader": None,
            "experimental": False,
            "first_boot": "oneshot",
            "can_default": False,
            "menu_title": None,
            "notice": None,
        }
    return b.status()


def sync(log) -> None:
    b = backend()
    if b is not None and not isinstance(b, SteamOS):
        b.sync(log)


def remove() -> str | None:
    """Back to the normal boot entry and delete our files. Idempotent. Returns an error string, None on success."""
    b = backend()
    if b is None or isinstance(b, SteamOS):
        return None
    return b.remove()
