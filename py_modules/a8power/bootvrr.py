"""Boot-time 30-120 Hz VRR: the patched EDID goes to the kernel through `drm.edid_firmware=`.

amdgpu reads the eDP VRR range only at boot (see vrr.py). So a tiny extra initrd carries the patched EDID as a
firmware file and an own boot entry, copied from the booted one, adds that initrd and the kernel parameter. The
distro's entry files are never edited: the kernel-update tooling regenerates them.

Safety: the entry is used for the next boot only (one-shot). It becomes the default once a boot with it really
shows the wide range; if that boot fails, the next boot is the normal entry again.
Only systemd-boot is supported; SystemdBoot is the seam for other boot loaders.
"""

import re

from . import sysio, vrr

ESP = "/boot"
ENTRIES = f"{ESP}/loader/entries"
ENTRY_ID = "a8power-vrr.conf"
IMG = "a8power-edid.img"
FIRMWARE = "edid/a8power-30-120.bin"
EFIVARS = "/sys/firmware/efi/efivars"
LOADER_GUID = "4a67b082-0a4c-41cf-b6c7-440b29bb8c4f"
TITLE_SUFFIX = " + VRR 30-120 Hz"
MARKER = "# A8Power: VRR 30-120 Hz, from {base}. Remove it in A8Power, or delete this file and /boot/a8power-edid.img"
MARKER_RE = re.compile(r"^# A8Power: VRR 30-120 Hz, from (\S+\.conf)\. Remove it")


def _pad4(n: int) -> int:
    return -n % 4


def _cpio_entry(ino: int, mode: int, nlink: int, name: str, data: bytes = b"") -> bytes:
    raw_name = name.encode() + b"\0"
    fields = (ino, mode, 0, 0, nlink, 0, len(data), 0, 0, 0, 0, len(raw_name), 0)
    head = b"070701" + b"".join(b"%08X" % f for f in fields)
    body = head + raw_name
    body += b"\0" * _pad4(len(body))
    return body + data + b"\0" * _pad4(len(data))


def cpio_newc(files: dict[str, bytes]) -> bytes:
    """A newc cpio archive of `files` (path -> bytes), with the parent directories the kernel needs."""
    out = b""
    ino = 1
    dirs: list[str] = []
    for path in files:
        parts = path.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            d = "/".join(parts[:i])
            if d not in dirs:
                dirs.append(d)
    for d in dirs:
        out += _cpio_entry(ino, 0o040755, 2, d)
        ino += 1
    for path, data in files.items():
        out += _cpio_entry(ino, 0o100644, 1, path, data)
        ino += 1
    return out + _cpio_entry(0, 0, 1, "TRAILER!!!")


def efivar(name: str) -> str | None:
    """A systemd-boot loader variable as text: 4 attribute bytes, then a UTF-16LE NUL-terminated string."""
    data = sysio.read_bytes(f"{EFIVARS}/{name}-{LOADER_GUID}")
    if len(data) <= 4:
        return None
    return data[4:].decode("utf-16-le", errors="ignore").split("\0")[0] or None


def _conf_id(entry_id: str) -> str:
    return entry_id if entry_id.endswith(".conf") else f"{entry_id}.conf"


def _key(line: str) -> str:
    return line.split(None, 1)[0] if line.strip() else ""


def render_entry(base_text: str, base_id: str, connector: str) -> str:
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
    out.insert(after + 1, f"initrd /{IMG}")
    return "\n".join([MARKER.format(base=base_id), *out]) + "\n"


class SystemdBoot:
    """Entry files, loader variables and bootctl of systemd-boot."""

    def detect(self) -> bool:
        return (efivar("LoaderInfo") or "").startswith("systemd-boot") and sysio.exists(ENTRIES)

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


BACKEND = SystemdBoot()


def support() -> tuple[bool, str | None]:
    """(supported, reason when not)."""
    if vrr.factory_of(vrr.read_edid()) is None:
        return False, "Only the A8's own screen is supported"
    if not BACKEND.detect():
        return False, "Only systemd-boot is supported for now"
    return True, None


def _marker_base() -> str | None:
    text = BACKEND.read_entry(ENTRY_ID)
    found = MARKER_RE.match(text.splitlines()[0]) if text else None
    return found.group(1) if found else None


def base_entry() -> str | None:
    """The entry ours is made from: the booted one, or (when booted with ours) the one in our marker."""
    booted = BACKEND.booted()
    if booted and _conf_id(booted) != ENTRY_ID:
        return _conf_id(booted)
    return _marker_base()


def _render(base: str) -> str:
    text = BACKEND.read_entry(base)
    if text is None:
        raise ValueError(f"The boot entry {base} was not found")
    name = vrr.connector()
    if not name:
        raise ValueError("No built-in screen found")
    return render_entry(text, base, name)


def install() -> str | None:
    """Write the initrd and the entry, boot with them once. Returns an error string, None on success."""
    ok, reason = support()
    if not ok:
        return reason
    base = base_entry()
    if not base:
        return "Could not tell which boot entry is running"
    try:
        entry = _render(base)
        edid = vrr.patch(vrr.factory_of(vrr.read_edid()))
        BACKEND.write_img(cpio_newc({f"usr/lib/firmware/{FIRMWARE}": edid}))
        BACKEND.write_entry(entry)
        err = BACKEND.bootctl("set-oneshot", ENTRY_ID)
    except (ValueError, OSError) as exc:
        err = str(getattr(exc, "strerror", None) or exc)
    if err:
        BACKEND.delete_files()
        return err
    return None


def status() -> dict:
    installed = BACKEND.installed()
    base = base_entry() if installed else None
    base_text = BACKEND.read_entry(base) if base else None
    stale = False
    if installed and base_text is not None:
        try:
            stale = BACKEND.read_entry(ENTRY_ID) != _render(base).rstrip()
        except ValueError:
            stale = False
    return {
        "installed": installed,
        "base": base,
        "booted_with": BACKEND.booted() == ENTRY_ID,
        "is_default": BACKEND.default() == ENTRY_ID,
        "base_missing": installed and base_text is None,
        "stale": stale,
    }


def sync(log) -> None:
    """At plugin start: refresh our entry after a kernel update, keep it as default once a boot with it worked."""
    st = status()
    if not st["installed"]:
        return
    if st["stale"]:
        try:
            BACKEND.write_entry(_render(st["base"]))
            log.info("VRR boot entry updated from %s", st["base"])
        except (ValueError, OSError) as exc:
            log.warning("VRR boot entry not updated: %s", exc)
    if st["booted_with"]:
        if vrr.active_range() == vrr.WIDE:
            if not st["is_default"]:
                err = BACKEND.bootctl("set-default", ENTRY_ID)
                if err:
                    log.warning("VRR boot entry could not be made the default: %s", err)
                else:
                    log.info("VRR boot entry is now the default")
        else:
            log.warning("Booted with the VRR entry but the range is %s: not making it the default", vrr.active_range())


def remove() -> str | None:
    """Back to the normal boot entry and delete our files. Idempotent. Returns an error string, None on success."""
    base = base_entry()
    if BACKEND.default() == ENTRY_ID:
        err = BACKEND.bootctl("set-default", "")
        if err:
            return err
    if BACKEND.oneshot() == ENTRY_ID:
        BACKEND.bootctl("set-oneshot", "")
    if BACKEND.booted() == ENTRY_ID and base:
        BACKEND.bootctl("set-oneshot", base)
    try:
        BACKEND.delete_files()
    except OSError as exc:
        return f"Could not delete the boot files: {exc.strerror or exc}"
    return None
