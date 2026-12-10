"""Helpers shared by the boot loader backends of bootvrr: EDID initrd image, cmdline, mounts, marked text blocks."""

from . import sysio

IMG = "a8power-edid.img"
FIRMWARE = "edid/a8power-30-120.bin"
EFIVARS = "/sys/firmware/efi/efivars"
LOADER_GUID = "4a67b082-0a4c-41cf-b6c7-440b29bb8c4f"
TITLE_SUFFIX = " + VRR 30-120 Hz"
CMDLINE = "/proc/cmdline"
OSRELEASE = "/proc/sys/kernel/osrelease"
MOUNTS = "/proc/mounts"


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


def param(connector: str) -> str:
    return f"drm.edid_firmware={connector}:{FIRMWARE}"


def cmdline() -> list[str]:
    return (sysio.read(CMDLINE) or "").split()


def booted_with_ours() -> bool:
    return any(t.startswith("drm.edid_firmware=") and t.endswith(f":{FIRMWARE}") for t in cmdline())


def with_param(tokens: list[str], connector: str) -> list[str]:
    """`tokens` with any drm.edid_firmware replaced by ours (last)."""
    return [*(t for t in tokens if not t.startswith("drm.edid_firmware=")), param(connector)]


def write_atomic(path: str, data: bytes) -> None:
    tmp = f"{path}.tmp"
    sysio.write_bytes(tmp, data)
    sysio.rename(tmp, path)


def mount_of(path: str) -> tuple[str, str, str] | None:
    """(mountpoint, fstype, source) of the longest mountpoint containing `path`."""
    best: tuple[str, str, str] | None = None
    for line in (sysio.read(MOUNTS) or "").splitlines():
        f = [x.replace("\\040", " ") for x in line.split()]
        if len(f) < 3:
            continue
        src, mp, fstype = f[0], f[1], f[2]
        inside = mp == "/" or path == mp or path.startswith(mp.rstrip("/") + "/")
        if inside and (best is None or len(mp) >= len(best[0])):
            best = (mp, fstype, src)
    return best


def kernel_release(path: str) -> str | None:
    """Version string of a bzImage: header magic at 0x202, string offset (u16) at 0x20E, string at offset + 0x200."""
    data = sysio.read_bytes(path)
    if len(data) < 0x210 or data[0x202:0x206] != b"HdrS":
        return None
    start = int.from_bytes(data[0x20E:0x210], "little") + 0x200
    if start >= len(data):
        return None
    text = data[start : start + 256].split(b"\0")[0].decode(errors="ignore")
    return text.split()[0] if text.split() else None


def running_release() -> str | None:
    return sysio.read(OSRELEASE)


def os_release() -> dict[str, str]:
    out: dict[str, str] = {}
    for line in (sysio.read("/etc/os-release") or "").splitlines():
        key, sep, value = line.partition("=")
        if sep and not key.startswith("#"):
            out[key.strip()] = value.strip().strip("\"'")
    return out


def editable_text(path: str, begin: str, end: str, block: str | None) -> str:
    """The file's text without our block (lines `begin`..`end`), plus `block` appended when given."""
    kept: list[str] = []
    skipping = False
    for line in (sysio.read(path) or "").splitlines():
        if not skipping and line.strip() == begin:
            skipping = True
        elif skipping:
            skipping = line.strip() != end
        else:
            kept.append(line)
    if block is not None:
        kept.extend(block.rstrip("\n").splitlines())
    return "\n".join(kept) + "\n" if kept else ""
