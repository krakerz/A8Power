"""Boot-time VRR backend for Limine: our own top-level entry in a marked block of limine.conf.

No one-shot or promotion: Limine boots its own default entry (the user's config), so the first boot is a menu pick.
limine-entry-tool may rewrite the file on kernel updates; sync() re-adds the block when that drops it.
"""

import posixpath
import re

from . import sysio, vrr
from .bootkit import (
    FIRMWARE,
    IMG,
    TITLE_SUFFIX,
    booted_with_ours,
    cmdline,
    cpio_newc,
    editable_text,
    efivar,
    kernel_release,
    mount_of,
    running_release,
    with_param,
    write_atomic,
)

CONF_PATHS = (
    "/boot/limine/limine.conf",
    "/boot/limine.conf",
    "/boot/EFI/limine/limine.conf",
    "/efi/EFI/limine/limine.conf",
    "/efi/limine.conf",
    "/boot/efi/EFI/limine/limine.conf",
)
ENROLL_CONFS = ("/etc/default/limine", "/etc/limine-entry-tool.conf")
ENROLL_RE = re.compile(r'^\s*ENABLE_ENROLL_LIMINE_CONFIG\s*=\s*"?yes', re.IGNORECASE | re.MULTILINE)
BEGIN = "# A8Power VRR begin"
END = "# A8Power VRR end"
INFO = "# A8Power: from {base}. Remove it in A8Power, or delete these lines and {img}"
INFO_RE = re.compile(r"^# A8Power: from (.+?)\. Remove it")
BOOT = "boot():"
NOTICE = "Limine boots its default entry: pick the VRR entry in the menu each time"


def conf_path() -> str | None:
    return next((p for p in CONF_PATHS if sysio.exists(p)), None)


def _local(value: str) -> str | None:
    """The path inside the boot partition of a `boot():/...` resource, None for any other resource."""
    if not value.startswith(BOOT):
        return None
    return "/" + value[len(BOOT) :].split("#")[0].lstrip("/")


def parse(text: str) -> tuple[dict[str, str], list[dict]]:
    """(global options, entries) of a limine.conf without our block; an entry has name, path, keys [(key, value)]."""
    options: dict[str, str] = {}
    entries: list[dict] = []
    stack: list[str] = []
    skipping = False
    for raw in text.splitlines():
        line = raw.strip()
        if skipping:
            skipping = line != END
            continue
        if line == BEGIN:
            skipping = True
        elif not line or line.startswith("#"):
            continue
        elif line.startswith("/"):
            slashes = len(line) - len(line.lstrip("/"))
            name = line.lstrip("/").removeprefix("+").strip()
            stack = [*stack[: slashes - 1], name]
            entries.append({"name": name, "path": "/".join(stack), "keys": []})
        else:
            key, sep, value = line.partition(":")
            if not sep:
                continue
            if entries:
                entries[-1]["keys"].append((key.strip().lower(), value.strip()))
            else:
                options[key.strip().lower()] = value.strip()
    return options, entries


def _values(entry: dict, key: str) -> list[str]:
    return [v for k, v in entry["keys"] if k == key]


def _plain(tokens: list[str]) -> set[str]:
    """Cmdline tokens without our parameter, so the base entry matches whether or not we booted with ours."""
    return {t for t in tokens if not t.startswith("drm.edid_firmware=")}


def _cmdline(entry: dict) -> list[str]:
    return (_values(entry, "cmdline") or [""])[0].split()


class Limine:
    """Our entry block in limine.conf."""

    name = "Limine"
    experimental = True

    def detect(self) -> bool:
        if (efivar("LoaderInfo") or "").lower().startswith("limine"):
            return True
        return (
            conf_path() is not None
            and not any(sysio.exists(p) for p in ("/boot/grub/grub.cfg", "/boot/grub2/grub.cfg"))
            and not sysio.exists("/boot/loader/entries")
        )

    def problem(self) -> str | None:
        for path in ENROLL_CONFS:
            if ENROLL_RE.search(sysio.read(path) or ""):
                return "Limine's config is hash-locked (enrolled): A8Power can't add an entry"
        conf = conf_path()
        if conf is None:
            return "limine.conf was not found"
        for entry in parse(sysio.read(conf) or "")[1]:
            if any(_local(m) is None for m in _values(entry, "module_path")):
                return "Limine loads files from somewhere other than the boot partition: A8Power can't copy those entries"
        return None

    def _mountpoint(self, conf: str) -> str:
        found = mount_of(conf)
        return found[0] if found else "/boot"

    def _device_path(self, conf: str, local: str) -> str:
        return self._mountpoint(conf).rstrip("/") + local

    def _entries(self, conf: str) -> list[dict]:
        return parse(sysio.read(conf) or "")[1]

    def _block(self, conf: str) -> list[str]:
        """Our block's lines, [] when it isn't in the file."""
        lines = (sysio.read(conf) or "").splitlines()
        if BEGIN not in (ln.strip() for ln in lines):
            return []
        start = next(i for i, ln in enumerate(lines) if ln.strip() == BEGIN)
        end = next((i for i, ln in enumerate(lines[start:], start) if ln.strip() == END), len(lines) - 1)
        return lines[start : end + 1]

    def _marker_base(self, block: list[str]) -> str | None:
        found = INFO_RE.match(block[1]) if len(block) > 1 else None
        return found.group(1) if found else None

    def _img_paths(self, conf: str, block: list[str]) -> list[str]:
        """Where our initrd image is or may be: from our block, else the partition's root."""
        paths = []
        for line in block:
            key, _, value = line.strip().partition(":")
            local = _local(value.strip()) if key.strip() == "module_path" else None
            if local and local.endswith(f"/{IMG}"):
                paths.append(self._device_path(conf, local))
        paths.append(self._device_path(conf, f"/{IMG}"))
        return list(dict.fromkeys(paths))

    def _base(self, conf: str, block: list[str]) -> dict | None:
        """The entry ours is made from: the one matching the running cmdline (and kernel), else the one in our block."""
        entries = self._entries(conf)
        booted = _plain(cmdline())
        found = [e for e in entries if booted and _values(e, "protocol") == ["linux"] and _plain(_cmdline(e)) == booted]
        if len(found) > 1:
            found.sort(key=lambda e: self._release(conf, e) != running_release())
        if found:
            return found[0]
        marked = self._marker_base(block)
        return next((e for e in entries if e["path"] == marked), None) if marked else None

    def _release(self, conf: str, entry: dict) -> str | None:
        local = _local((_values(entry, "path") or [""])[0])
        return kernel_release(self._device_path(conf, local)) if local else None

    def _render(self, conf: str, base: dict, connector: str | None) -> tuple[str, str]:
        """(block text, device path of the image); raises ValueError when the entry can't take a new initrd."""
        if not connector:
            raise ValueError("No built-in screen found")
        paths = _values(base, "path")
        modules = _values(base, "module_path")
        if not paths or _local(paths[0]) is None:
            raise ValueError("The Limine entry doesn't load its kernel from the boot partition")
        if not modules:
            raise ValueError("The Limine entry has no initrd module")
        last = _local(modules[-1])
        if last is None:
            raise ValueError("The Limine entry's initrd isn't on the boot partition")
        if not sysio.exists(self._device_path(conf, last)):
            raise ValueError("The kernel's initrd isn't on the boot partition")
        img_local = posixpath.join(posixpath.dirname(last), IMG)
        img = self._device_path(conf, img_local)
        tokens = with_param(_cmdline(base), connector)
        leaf = base["name"]
        lines = [
            BEGIN,
            INFO.format(base=base["path"], img=img),
            f"/{leaf}{TITLE_SUFFIX}",
            "    protocol: linux",
            f"    path: {paths[0]}",
            f"    cmdline: {' '.join(tokens)}",
            *(f"    module_path: {m}" for m in modules),
            f"    module_path: {BOOT}{img_local}",
            END,
        ]
        return "\n".join(lines), img

    def _write_block(self, conf: str, block: str | None) -> None:
        write_atomic(conf, editable_text(conf, BEGIN, END, block).encode())

    def _attempt(self, conf: str, block: list[str]) -> tuple[str, str] | None:
        base = self._base(conf, block)
        if base is None:
            return None
        try:
            return self._render(conf, base, vrr.connector())
        except ValueError:
            return None

    def install(self, edid: bytes, connector: str) -> str | None:
        """Write the image and our block. Returns an error string, None on success."""
        conf = conf_path()
        if conf is None:
            return "limine.conf was not found"
        block = self._block(conf)
        base = self._base(conf, block)
        if base is None:
            return "Could not find the running kernel in limine.conf"
        img = None
        try:
            text, img = self._render(conf, base, connector)
            write_atomic(img, cpio_newc({f"usr/lib/firmware/{FIRMWARE}": edid}))
            self._write_block(conf, text)
        except (ValueError, OSError) as exc:
            if img:
                sysio.remove(img)
                sysio.remove(f"{img}.tmp")
            sysio.remove(f"{conf}.tmp")
            return str(getattr(exc, "strerror", None) or exc)
        return None

    def status(self) -> dict:
        conf = conf_path()
        block = self._block(conf) if conf else []
        remember = bool(conf) and parse(sysio.read(conf) or "")[0].get("remember_last_entry", "").lower() == "yes"
        img_exists = bool(conf) and any(sysio.exists(p) for p in self._img_paths(conf, block))
        rendered = self._attempt(conf, block) if conf and img_exists else None
        installed = img_exists and (bool(block) or rendered is not None)
        booted_with = booted_with_ours()
        stale = bool(block) and rendered is not None and "\n".join(block) != rendered[0]
        shown = block or (rendered[0].splitlines() if rendered else [])
        title = next((ln.strip()[1:] for ln in shown if ln.strip().startswith("/")), None) if installed else None
        base = (self._marker_base(block) or (self._base(conf, block) or {}).get("path")) if installed else None
        return {
            "installed": installed,
            "base": base,
            "booted_with": booted_with,
            "is_default": installed and remember and booted_with,
            "base_missing": installed and bool(block) and rendered is None,
            "stale": stale,
            "loader": self.name,
            "experimental": self.experimental,
            "first_boot": "menu",
            "can_default": remember,
            "menu_title": title,
            "notice": None if remember else NOTICE,
        }

    def sync(self, log) -> None:
        """At plugin start: re-add or refresh our block after the distro tooling rewrote limine.conf."""
        conf = conf_path()
        if conf is None:
            return
        block = self._block(conf)
        if not any(sysio.exists(p) for p in self._img_paths(conf, block)):
            return
        rendered = self._attempt(conf, block)
        if rendered is not None and "\n".join(block) != rendered[0]:
            try:
                self._write_block(conf, rendered[0])
                log.info("VRR boot entry %s in limine.conf", "updated" if block else "re-added")
            except OSError as exc:
                log.warning("VRR boot entry not updated: %s", exc)
        elif rendered is None and not block:
            log.warning("VRR boot entry could not be re-added to limine.conf: its base entry was not found")
        if booted_with_ours() and vrr.active_range() != vrr.WIDE:
            log.warning("Booted with the VRR entry but the range is %s", vrr.active_range())

    def remove(self) -> str | None:
        """Delete our block and image. Idempotent. Returns an error string, None on success."""
        conf = conf_path()
        paths: list[str] = []
        try:
            if conf is not None:
                block = self._block(conf)
                paths = self._img_paths(conf, block)
                if block:
                    self._write_block(conf, None)
            for path in paths:
                sysio.remove(path)
                sysio.remove(f"{path}.tmp")
        except OSError as exc:
            return f"Could not update the Limine files: {exc.strerror or exc}"
        return None
