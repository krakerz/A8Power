"""Boot-time VRR backend for rEFInd: our own line in /boot/refind_linux.conf, shown in the kernel's sub-menu.

No one-shot: the first boot is a menu pick. After a boot that shows the wide range, sync() moves our line first,
which makes it rEFInd's default for the kernel. Only our two lines (a marker comment and the entry) are ever moved or removed.
"""

import re
import shlex

from . import sysio, vrr
from .bootkit import (
    CMDLINE,
    FIRMWARE,
    IMG,
    TITLE_SUFFIX,
    booted_with_ours,
    cmdline,
    cpio_newc,
    kernel_release,
    running_release,
    with_param,
    write_atomic,
)

CONF = "/boot/refind_linux.conf"
IMG_PATH = f"/boot/{IMG}"
REFIND_DIRS = ("/boot/efi/EFI/refind", "/efi/EFI/refind", "/boot/EFI/refind")
MARKER = '# A8Power VRR: from "{base}". Remove it in A8Power, or delete this line, the next one and ' + IMG_PATH
MARKER_RE = re.compile(r'^# A8Power VRR: from "(.*)"\. Remove it')
NOTICE = "Pick it from the kernel's sub-menu in rEFInd (F2 or Insert on the entry)"


def _sep(path: str) -> int:
    return max(path.rfind("\\"), path.rfind("/"))


def _entry(line: str) -> tuple[str, list[str]] | None:
    """(label, option tokens) of a refind_linux.conf line, None for comments, blanks and what doesn't parse."""
    if not line.strip() or line.lstrip().startswith("#"):
        return None
    try:
        parts = shlex.split(line)
    except ValueError:
        return None
    return (parts[0], parts[1].split() if len(parts) > 1 else []) if parts else None


class Refind:
    """A marked pair of lines in refind_linux.conf."""

    name = "rEFInd"
    experimental = True

    def detect(self) -> bool:
        return (
            any(sysio.exists(f"{d}/refind.conf") for d in REFIND_DIRS)
            and sysio.exists(CONF)
            and "BOOT_IMAGE=" not in (sysio.read(CMDLINE) or "")
        )

    def _kernels(self) -> list[str]:
        return [f for f in sysio.listdir("/boot") if f.startswith("vmlinuz-")]

    def _booted_kernel(self) -> str | None:
        kernels = self._kernels()
        if len(kernels) == 1:
            return kernels[0]
        return next((k for k in kernels if kernel_release(f"/boot/{k}") == running_release()), None)

    def _lines(self) -> list[str]:
        return (sysio.read(CONF) or "").splitlines()

    def _split(self, lines: list[str]) -> tuple[int | None, list[str]]:
        """(index of our marker, the lines without our pair)."""
        idx = next((i for i, ln in enumerate(lines) if MARKER_RE.match(ln)), None)
        if idx is None:
            return None, lines
        return idx, lines[:idx] + lines[idx + 2 :]

    def _base(self, others: list[str], label: str | None) -> tuple[int, str, list[str]] | None:
        """(index, label, options) of the line ours is made from: the marker's label, else the first entry."""
        entries = [(i, e) for i, ln in enumerate(others) if (e := _entry(ln))]
        pick = next(((i, e) for i, e in entries if label is not None and e[0] == label), entries[0] if entries else None)
        return (pick[0], pick[1][0], pick[1][1]) if pick else None

    def _initrds(self, options: list[str]) -> list[str]:
        """The base's own initrd= tokens, else the booted ones (versioned with %v when the kernel file has a version)."""
        own = [t for t in options if t.startswith("initrd=")]
        if own:
            return own
        found = [t for t in cmdline() if t.startswith("initrd=") and not t.endswith(IMG)]
        kernel = self._booted_kernel() or ""
        version = kernel.removeprefix("vmlinuz-")
        if kernel.startswith("vmlinuz-") and version[:1].isdigit():
            found = [t.replace(version, "%v") for t in found]
        return found

    def problem(self) -> str | None:
        st = self._state()
        base = self._base(st["others"], st["label"])
        if base is None or any(t.startswith("initrd=") for t in base[2]) or len(self._kernels()) < 2:
            return None
        if not any("%v" in t for t in self._initrds(base[2])):
            return (
                "rEFInd uses one refind_linux.conf for every kernel in /boot: with several kernels "
                "the entry could start the wrong initrd"
            )
        return None

    def _render(self, label: str, options: list[str], connector: str | None) -> list[str]:
        """Our marker and entry lines; raises ValueError when the base can't be booted with a new initrd."""
        if not connector:
            raise ValueError("No built-in screen found")
        initrds = self._initrds(options)
        if not initrds:
            raise ValueError("The rEFInd entry has no initrd= option to put ours after")
        last = initrds[-1].removeprefix("initrd=")
        cut = _sep(last)
        version = (self._booted_kernel() or "").removeprefix("vmlinuz-")
        if not sysio.exists(f"/boot/{last[cut + 1 :].replace('%v', version)}"):
            raise ValueError("The kernel's initrd isn't in /boot")
        ours = f"initrd={last[: cut + 1]}{IMG}"  # keeps the separator style of the base
        if any(t.startswith("initrd=") for t in options):
            at = max(i for i, t in enumerate(options) if t.startswith("initrd=")) + 1
            tokens = [*options[:at], ours, *options[at:]]
        else:
            tokens = [*options, *initrds, ours]
        text = " ".join(with_param(tokens, connector))
        new_label = f"{label}{TITLE_SUFFIX}"
        if '"' in new_label or '"' in text:
            raise ValueError("The rEFInd entry has a quote in it")
        return [MARKER.format(base=label), f'"{new_label}" "{text}"']

    def _write(self, lines: list[str]) -> None:
        write_atomic(CONF, ("\n".join(lines) + "\n").encode())

    def _state(self) -> dict:
        lines = self._lines()
        idx, others = self._split(lines)
        pair = lines[idx : idx + 2] if idx is not None else []
        label = MARKER_RE.match(pair[0]).group(1) if pair and MARKER_RE.match(pair[0]) else None
        entries = [i for i, ln in enumerate(lines) if _entry(ln)]
        return {
            "idx": idx,
            "others": others,
            "pair": pair,
            "label": label,
            "first": bool(entries) and idx is not None and entries[0] == idx + 1,
        }

    def install(self, edid: bytes, connector: str) -> str | None:
        """Write the image and our two lines after the base line. Returns an error string, None on success."""
        st = self._state()
        base = self._base(st["others"], st["label"])
        if base is None:
            return "Could not find a boot line in refind_linux.conf"
        had_img = sysio.exists(IMG_PATH)
        try:
            pair = self._render(base[1], base[2], connector)
            write_atomic(IMG_PATH, cpio_newc({f"usr/lib/firmware/{FIRMWARE}": edid}))
            at = st["idx"] if st["idx"] is not None else base[0] + 1
            self._write([*st["others"][:at], *pair, *st["others"][at:]])
        except (ValueError, OSError) as exc:
            if not had_img:
                sysio.remove(IMG_PATH)
            sysio.remove(f"{IMG_PATH}.tmp")
            sysio.remove(f"{CONF}.tmp")
            return str(getattr(exc, "strerror", None) or exc)
        return None

    def _stale(self, st: dict) -> bool:
        base = self._base(st["others"], st["label"])
        if base is None:
            return False
        try:
            return st["pair"] != self._render(base[1], base[2], vrr.connector())
        except ValueError:
            return False

    def status(self) -> dict:
        st = self._state()
        installed = bool(st["pair"]) and sysio.exists(IMG_PATH)
        base = self._base(st["others"], st["label"]) if installed else None
        found = _entry(st["pair"][1]) if installed and len(st["pair"]) > 1 else None
        return {
            "installed": installed,
            "base": st["label"] if installed else None,
            "booted_with": booted_with_ours(),
            "is_default": installed and st["first"],
            "base_missing": installed and (base is None or base[1] != st["label"]),
            "stale": installed and self._stale(st),
            "loader": self.name,
            "experimental": self.experimental,
            "first_boot": "menu",
            "can_default": True,
            "menu_title": found[0] if found else None,
            "notice": NOTICE,
        }

    def sync(self, log) -> None:
        """At plugin start: refresh our line after a base change, move it first once a boot with it worked."""
        st = self.status()
        if not st["installed"]:
            return
        state = self._state()
        if st["stale"]:
            base = self._base(state["others"], state["label"])
            try:
                pair = self._render(base[1], base[2], vrr.connector())
                self._write([*state["others"][: state["idx"]], *pair, *state["others"][state["idx"] :]])
                log.info("VRR boot entry updated from %s", base[1])
            except (ValueError, OSError) as exc:
                log.warning("VRR boot entry not updated: %s", exc)
        if st["booted_with"]:
            if vrr.active_range() == vrr.WIDE:
                if not st["is_default"]:
                    state = self._state()
                    try:
                        self._write([*state["pair"], *state["others"]])
                        log.info("VRR boot entry is now the default")
                    except OSError as exc:
                        log.warning("VRR boot entry could not be made the default: %s", exc)
            else:
                log.warning("Booted with the VRR entry but the range is %s: not making it the default", vrr.active_range())

    def remove(self) -> str | None:
        """Delete our two lines and the image. Idempotent. Returns an error string, None on success."""
        try:
            st = self._state()
            if st["pair"]:
                self._write(st["others"])
            sysio.remove(IMG_PATH)
            sysio.remove(f"{IMG_PATH}.tmp")
        except OSError as exc:
            return f"Could not update the rEFInd files: {exc.strerror or exc}"
        return None
