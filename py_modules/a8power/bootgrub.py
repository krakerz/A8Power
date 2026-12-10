"""Boot-time VRR backends for GRUB: our menuentry in a marked block of custom.cfg (classic grub.cfg) or our own
BLS entry file (Fedora's blscfg). The distro's grub.cfg and entry files are never edited.

One-shot is GRUB's `next_entry` (cleared by GRUB itself on the next boot), only where GRUB can write grubenv back;
otherwise the entry is picked in the boot menu. Promotion to the default goes through `saved_entry`, only when
grub.cfg honours `${saved_entry}` (GRUB_DEFAULT=saved).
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
    kernel_release,
    mount_of,
    running_release,
    with_param,
    write_atomic,
)

CFG_DIRS = ("/boot/grub", "/boot/grub2")
EDITENVS = ("/usr/bin/grub-editenv", "/usr/bin/grub2-editenv", "/usr/sbin/grub2-editenv")
ENTRY_ID = "a8power-vrr"
PREV_KEY = "a8power_prev_default"
BEGIN = "### BEGIN A8Power VRR ###"
END = "### END A8Power VRR ###"
BOOT = "/boot"
BLS_DIR = f"{BOOT}/loader/entries"
BLS_FILE = f"{BLS_DIR}/{ENTRY_ID}.conf"
# GRUB can't write its environment block back on these (manual: "Environment block").
NO_ENVBLOCK_FS = {"btrfs", "zfs", "f2fs"}
HIDDEN = ("timeout_style=hidden", "set timeout=0")
LINUX_KEYS = ("linux", "linuxefi", "linux16")
INITRD_KEYS = ("initrd", "initrdefi", "initrd16")

ENTRY_RE = re.compile(r"""^\s*menuentry\s+(?:'((?:[^']|'\\'')*)'|"((?:[^"\\]|\\.)*)")(.*)\{\s*$""")
MARKER_RE = re.compile(r"^# A8Power: VRR 30-120 Hz, from '(.*)'\. Remove it")
MARKER = "# A8Power: VRR 30-120 Hz, from '{base}'. Remove it in A8Power, or delete this block and /boot/" + IMG
DEV_RE = re.compile(r"^\([^)]*\)")


def grub_dir() -> str | None:
    return next((d for d in CFG_DIRS if sysio.exists(f"{d}/grub.cfg")), None)


def editenv() -> str | None:
    return next((p for p in EDITENVS if sysio.exists(p)), None)


def cfg_text() -> str:
    d = grub_dir()
    return (sysio.read(f"{d}/grub.cfg") or "") if d else ""


def env() -> dict[str, str]:
    d = grub_dir()
    out: dict[str, str] = {}
    for line in (sysio.read(f"{d}/grubenv") or "").splitlines() if d else []:
        key, sep, value = line.partition("=")
        if sep and not key.startswith("#"):
            out[key] = value
    return out


def run_env(*args: str) -> str | None:
    """Error text, None on success."""
    tool, d = editenv(), grub_dir()
    if not tool or not d:
        return "grub-editenv not found"
    code, _, err = sysio.run([tool, f"{d}/grubenv", *args])
    return None if code == 0 else (err.strip() or "grub-editenv failed")


def setenv(**kv: str) -> str | None:
    return run_env("set", *(f"{k}={v}" for k, v in kv.items()))


def unsetenv(*keys: str) -> str | None:
    return run_env("unset", *keys)


def strip_dev(path: str) -> str:
    return DEV_RE.sub("", path)


def boot_image() -> str | None:
    """The booted kernel's path from the cmdline, without GRUB's `(hd0,gpt2)` device prefix."""
    return next((strip_dev(t.partition("=")[2]) for t in cmdline() if t.startswith("BOOT_IMAGE=")), None)


def esc(title: str) -> str:
    return title.replace("'", "'\\''")


def unesc(title: str) -> str:
    return title.replace("'\\''", "'")


def img_ref(initrd_path: str) -> str:
    """Our image's path as GRUB sees it: next to the base's initrd."""
    return f"{posixpath.dirname(initrd_path).rstrip('/')}/{IMG}"


def check_initrd(initrd_path: str) -> None:
    if not sysio.exists(f"{BOOT}/{posixpath.basename(initrd_path)}"):
        raise ValueError("The kernel's initrd isn't in /boot")


def last_initrd(lines: list[str]) -> tuple[int, str] | None:
    """(index of the last initrd line, its last path) over `lines`; `$var` words are skipped."""
    found = None
    for i, line in enumerate(lines):
        toks = line.split()
        paths = [t for t in toks[1:] if not t.startswith("$")] if toks and toks[0] in INITRD_KEYS else []
        if paths:
            found = (i, strip_dev(paths[-1]))
    return found


def parse_entries(text: str) -> list[dict]:
    """The menuentries of a grub.cfg: title, id, linux (first arg of the kernel line), body lines, top_level."""
    lines = text.splitlines()
    out: list[dict] = []
    stack: list[bool] = []  # open blocks outside menuentries, True for a submenu
    skipping = False
    i = 0
    while i < len(lines):
        line = lines[i]
        s = line.strip()
        i += 1
        if skipping:
            skipping = s != END
            continue
        if s == BEGIN:
            skipping = True
            continue
        m = ENTRY_RE.match(line)
        if m:
            depth, body = 1, []
            while i < len(lines):
                inner = lines[i]
                t = inner.strip()
                i += 1
                if t.endswith("{"):
                    depth += 1
                elif t == "}":
                    depth -= 1
                if depth == 0:
                    break
                body.append(inner)
            title = unesc(m.group(1)) if m.group(1) is not None else m.group(2).replace('\\"', '"')
            found = re.search(r"""(?:--id\s+|\$menuentry_id_option\s+)['"]?([^'"\s]+)""", m.group(3))
            kernel = next((ln.split() for ln in body if ln.split()[:1] and ln.split()[0] in LINUX_KEYS), [])
            out.append(
                {
                    "title": title,
                    "id": found.group(1) if found else None,
                    "linux": strip_dev(kernel[1]) if len(kernel) > 1 else None,
                    "body": body,
                    "top_level": not any(stack),
                }
            )
        elif s.endswith("{"):
            stack.append(bool(re.match(r"submenu\b", s)))
        elif s == "}" and stack:
            stack.pop()
    return out


class _GrubBackend:
    """What Grub and GrubBls share: the grubenv one-shot/default handling and the install/status/sync/remove flow."""

    name = ""
    experimental = True

    def oneshot_ok(self) -> bool:
        d = grub_dir()
        mount = mount_of(f"{d}/grubenv") if d else None
        return (
            "next_entry" in cfg_text()
            and mount is not None
            and mount[1] not in NO_ENVBLOCK_FS
            and not mount[2].startswith(("/dev/mapper/", "/dev/md"))
        )

    def default_ok(self) -> bool:
        return "${saved_entry}" in cfg_text()

    def notice(self) -> str | None:
        cfg = cfg_text()
        if any(h in cfg for h in HIDDEN):
            return "The GRUB menu is hidden: hold Shift (BIOS) or press Esc (UEFI) right after power-on to see it"
        return None

    def img_installed(self) -> bool:
        return sysio.exists(f"{BOOT}/{IMG}")

    def delete_img(self) -> None:
        for path in (f"{BOOT}/{IMG}", f"{BOOT}/{IMG}.tmp"):
            sysio.remove(path)

    def delete_files(self) -> None:
        self._unstore()
        self.delete_img()

    # entry specifics, per backend
    def _running(self) -> str | None:
        raise NotImplementedError

    def _marker_base(self) -> str | None:
        raise NotImplementedError

    def _exists(self, base: str) -> bool:
        raise NotImplementedError

    def _make(self, base: str, connector: str) -> str:
        raise NotImplementedError

    def _has(self) -> bool:
        raise NotImplementedError

    def _current(self) -> str | None:
        raise NotImplementedError

    def _title(self) -> str | None:
        raise NotImplementedError

    def _store(self, content: str) -> None:
        raise NotImplementedError

    def _unstore(self) -> None:
        raise NotImplementedError

    def base_entry(self) -> str | None:
        """The entry ours is made from: the booted one, or (when booted with ours) the one in our marker."""
        if not booted_with_ours():
            running = self._running()
            if running:
                return running
        return self._marker_base()

    def _render(self, base: str, connector: str | None) -> str:
        if not connector:
            raise ValueError("No built-in screen found")
        return self._make(base, connector)

    def install(self, edid: bytes, connector: str) -> str | None:
        """Write the image and the entry, boot with them once if GRUB can. Returns an error string, None on success."""
        base = self.base_entry()
        if not base:
            return "Could not find the running kernel in the GRUB entries"
        try:
            content = self._render(base, connector)
            write_atomic(f"{BOOT}/{IMG}", cpio_newc({f"usr/lib/firmware/{FIRMWARE}": edid}))
            self._store(content)
            err = setenv(next_entry=ENTRY_ID) if self.oneshot_ok() else None
        except (ValueError, OSError) as exc:
            err = str(getattr(exc, "strerror", None) or exc)
        if err:
            self.delete_files()
            return err
        return None

    def status(self) -> dict:
        installed = self._has() and self.img_installed()
        base = self.base_entry() if installed else None
        base_ok = base is not None and self._exists(base)
        stale = False
        if installed and base_ok:
            try:
                stale = self._current() != self._render(base, vrr.connector()).rstrip()
            except ValueError:
                stale = False
        can_default = self.default_ok()
        return {
            "installed": installed,
            "base": base,
            "booted_with": booted_with_ours(),
            "is_default": env().get("saved_entry") == ENTRY_ID and can_default,
            "base_missing": installed and not base_ok,
            "stale": stale,
            "loader": self.name,
            "experimental": self.experimental,
            "first_boot": "oneshot" if self.oneshot_ok() else "menu",
            "can_default": can_default,
            "menu_title": self._title() if installed else None,
            "notice": self.notice(),
        }

    def sync(self, log) -> None:
        """At plugin start: refresh our entry after a kernel update, keep it as default once a boot with it worked."""
        st = self.status()
        if not st["installed"]:
            return
        if st["stale"]:
            try:
                self._store(self._render(st["base"], vrr.connector()))
                log.info("VRR boot entry updated from %s", st["base"])
            except (ValueError, OSError) as exc:
                log.warning("VRR boot entry not updated: %s", exc)
        if not st["booted_with"]:
            return
        if vrr.active_range() != vrr.WIDE:
            log.warning("Booted with the VRR entry but the range is %s: not making it the default", vrr.active_range())
        elif st["is_default"]:
            return
        elif not st["can_default"]:
            log.info("GRUB isn't set to GRUB_DEFAULT=saved: pick the entry each boot")
        else:
            err = setenv(**{PREV_KEY: env().get("saved_entry", ""), "saved_entry": ENTRY_ID})
            if err:
                log.warning("VRR boot entry could not be made the default: %s", err)
            else:
                log.info("VRR boot entry is now the default")

    def remove(self) -> str | None:
        """Back to the normal boot entry and delete our files. Idempotent. Returns an error string, None on success."""
        current = env()
        if current.get("saved_entry") == ENTRY_ID:
            prev = current.get(PREV_KEY, "")
            err = setenv(saved_entry=prev) if prev else unsetenv("saved_entry")
            if err:
                return err
        if current.get("next_entry") == ENTRY_ID:
            unsetenv("next_entry")
        if PREV_KEY in current:
            unsetenv(PREV_KEY)
        try:
            self.delete_files()
        except OSError as exc:
            return f"Could not delete the boot files: {exc.strerror or exc}"
        return None


class Grub(_GrubBackend):
    """Classic grub.cfg: a marked menuentry block in custom.cfg, which 41_custom sources."""

    name = "GRUB"

    def detect(self) -> bool:
        return bool(grub_dir()) and boot_image() is not None and "blscfg" not in cfg_text()

    def problem(self) -> str | None:
        if "custom.cfg" not in cfg_text():
            return "GRUB doesn't read custom.cfg here (its 41_custom part is missing from grub.cfg)"
        if not editenv():
            return "grub-editenv not found"
        return None

    def _custom(self) -> str:
        return f"{grub_dir()}/custom.cfg"

    def _block(self) -> list[str]:
        lines = (sysio.read(self._custom()) or "").splitlines()
        stripped = [ln.strip() for ln in lines]
        if BEGIN not in stripped:
            return []
        start = stripped.index(BEGIN)
        stop = stripped.index(END, start) if END in stripped[start:] else len(lines) - 1
        return lines[start : stop + 1]

    def _running(self) -> str | None:
        image = boot_image()
        cands = [e for e in parse_entries(cfg_text()) if image and e["linux"] == image]
        cands = [e for e in cands if e["top_level"]] or cands
        if len(cands) > 1:
            release = running_release()
            same = [e for e in cands if kernel_release(f"{BOOT}/{posixpath.basename(e['linux'])}") == release]
            cands = same or cands
        return cands[0]["title"] if cands else None

    def _marker_base(self) -> str | None:
        found = next((m for ln in self._block() if (m := MARKER_RE.match(ln))), None)
        return unesc(found.group(1)) if found else None

    def _exists(self, base: str) -> bool:
        return any(e["title"] == base for e in parse_entries(cfg_text()))

    def _make(self, base: str, connector: str) -> str:
        cands = [e for e in parse_entries(cfg_text()) if e["title"] == base]
        if not cands:
            raise ValueError(f"The GRUB entry '{base}' was not found")
        entry = next((e for e in cands if e["top_level"]), cands[0])
        out: list[str] = []
        for line in entry["body"]:
            toks = line.split()
            if len(toks) > 1 and toks[0] in LINUX_KEYS:
                indent = line[: len(line) - len(line.lstrip())]
                line = indent + " ".join([*toks[:2], *with_param(toks[2:], connector)])
            out.append(line)
        if not any(ln.split()[:1] and ln.split()[0] in LINUX_KEYS for ln in out):
            raise ValueError("The GRUB entry has no kernel line")
        initrd = last_initrd(out)
        if initrd is None:
            raise ValueError("The GRUB entry has no initrd")
        check_initrd(initrd[1])
        out[initrd[0]] = f"{out[initrd[0]].rstrip()} {img_ref(initrd[1])}"
        head = f"menuentry '{esc(base)}{TITLE_SUFFIX}' --id {ENTRY_ID} {{"
        return "\n".join([BEGIN, MARKER.format(base=esc(base)), head, *out, "}", END]) + "\n"

    def _has(self) -> bool:
        return bool(self._block())

    def _current(self) -> str | None:
        return "\n".join(self._block()) or None

    def _title(self) -> str | None:
        found = next((m for ln in self._block() if (m := ENTRY_RE.match(ln))), None)
        return unesc(found.group(1)) if found and found.group(1) is not None else None

    def _store(self, content: str) -> None:
        write_atomic(self._custom(), editable_text(self._custom(), BEGIN, END, content).encode())

    def _unstore(self) -> None:
        path = self._custom()
        sysio.remove(f"{path}.tmp")
        if not self._block():
            return
        rest = editable_text(path, BEGIN, END, None)
        if rest.strip():
            write_atomic(path, rest.encode())
        else:
            sysio.remove(path)


def version_key(version: str) -> list[tuple[int, int | str]]:
    return [(0, int(p)) if p.isdigit() else (1, p) for p in re.findall(r"\d+|\D+", version)]


class GrubBls(_GrubBackend):
    """Fedora/Nobara blscfg: our own BLS entry file, rebased onto the newest kernel of the same family on sync."""

    name = "GRUB (BLS)"

    def detect(self) -> bool:
        return (
            bool(grub_dir())
            and "blscfg" in cfg_text()
            and sysio.exists(BLS_DIR)
            and not sysio.exists("/run/ostree-booted")
        )

    def problem(self) -> str | None:
        base = self.base_entry()
        text = sysio.read(f"{BLS_DIR}/{base}") if base else None
        if text and "$kernelopts" in text:
            return "This GRUB uses $kernelopts (old Fedora layout)"
        if not editenv():
            return "grub-editenv not found"
        return None

    def _entries(self) -> list[dict]:
        """The distro's BLS entries (never ours) with the fields the rebase needs."""
        out = []
        for name in sysio.listdir(BLS_DIR):
            text = sysio.read(f"{BLS_DIR}/{name}") if name.endswith(".conf") and name != f"{ENTRY_ID}.conf" else None
            if text is None:
                continue
            keys: dict[str, str] = {}
            for line in text.splitlines():
                key, _, value = line.strip().partition(" ")
                keys.setdefault(key, value.strip())
            linux = keys.get("linux", "")
            if not linux:
                continue
            version = keys.get("version") or posixpath.basename(linux).removeprefix("vmlinuz-")
            title = keys.get("title", name)
            machine = self._machine(name) or keys.get("machine-id", "")
            flavour = version.partition("+")[2]
            out.append(
                {
                    "id": name,
                    "linux": linux,
                    "version": version,
                    "machine": machine,
                    "flavour": flavour,
                    "family": (machine, title.replace(version, ""), flavour),
                }
            )
        return out

    @staticmethod
    def _machine(entry_id: str) -> str:
        found = re.match(r"^([0-9a-f]{32})-", entry_id)
        return found.group(1) if found else ""

    def _running(self) -> str | None:
        image = boot_image()
        name = posixpath.basename(image) if image else None
        return next((e["id"] for e in self._entries() if name and posixpath.basename(e["linux"]) == name), None)

    def _newest(self, ref_id: str) -> str:
        """The newest installed kernel's entry of the same machine, title family and flavour as `ref_id`."""
        entries = self._entries()
        ref = next((e for e in entries if e["id"] == ref_id), None)
        if ref:
            pool = [e for e in entries if e["family"] == ref["family"]]
        else:  # the base is gone (kernel removed): fall back to the machine's plain kernels
            pool = [e for e in entries if e["machine"] == self._machine(ref_id) and not e["flavour"]]
        pool = [e for e in pool if sysio.exists(f"{BOOT}/{posixpath.basename(e['linux'])}")]
        return max(pool, key=lambda e: version_key(e["version"]))["id"] if pool else ref_id

    def base_entry(self) -> str | None:
        ref = super().base_entry()
        return self._newest(ref) if ref else None

    def _marker_base(self) -> str | None:
        from .bootvrr import MARKER_RE as BLS_MARKER

        text = sysio.read(BLS_FILE)
        found = BLS_MARKER.match(text.splitlines()[0]) if text else None
        return found.group(1) if found else None

    def _exists(self, base: str) -> bool:
        return sysio.exists(f"{BLS_DIR}/{base}")

    def _make(self, base: str, connector: str) -> str:
        from .bootvrr import render_entry  # lazy: bootvrr imports this module

        text = sysio.read(f"{BLS_DIR}/{base}")
        if text is None:
            raise ValueError(f"The boot entry {base} was not found")
        initrd = last_initrd([ln.strip() for ln in text.splitlines()])
        if initrd is None:
            raise ValueError("The boot entry has no initrd")
        check_initrd(initrd[1])
        return render_entry(text, base, connector, img_path=img_ref(initrd[1]))

    def _has(self) -> bool:
        return sysio.exists(BLS_FILE)

    def _current(self) -> str | None:
        return sysio.read(BLS_FILE)

    def _title(self) -> str | None:
        text = sysio.read(BLS_FILE) or ""
        return next((ln.split(None, 1)[1].strip() for ln in text.splitlines() if ln.startswith("title ")), None)

    def _store(self, content: str) -> None:
        write_atomic(BLS_FILE, content.encode())

    def _unstore(self) -> None:
        for path in (BLS_FILE, f"{BLS_FILE}.tmp"):
            sysio.remove(path)
