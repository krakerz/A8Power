"""Boot-time VRR backend for Fedora Atomic / Bazzite: the EDID file rides along in the initramfs, the kargs in the deployment.

rpm-ostree makes a new deployment per change; the previous one stays in the boot menu (and `rpm-ostree rollback`)
as the fallback, so there is no one-shot and no promotion.
"""

import os

from . import sysio, vrr
from .bootkit import FIRMWARE, booted_with_ours, cmdline, param, write_atomic

FW_DIR = "/etc/a8power/firmware"
FILE = f"{FW_DIR}/{FIRMWARE}"
PATH_ARG = f"firmware_class.path={FW_DIR}"
RPM_OSTREE = "/usr/bin/rpm-ostree"
TIMEOUT = 900  # a transaction can take minutes
NOTICE = "If the screen fails, pick the previous deployment in the boot menu, or run rpm-ostree rollback"


class Ostree:
    """`rpm-ostree initramfs-etc --track` for the EDID file plus `rpm-ostree kargs` for the parameters."""

    name = "Fedora Atomic (rpm-ostree)"
    experimental = True

    def detect(self) -> bool:
        return sysio.exists("/run/ostree-booted")

    def problem(self) -> str | None:
        if not sysio.exists(RPM_OSTREE):
            return "rpm-ostree was not found"
        for token in cmdline():
            if token.startswith("firmware_class.path=") and token != PATH_ARG:
                return "firmware_class.path is already set to something else"
        return None

    def _ostree(self, *args: str) -> tuple[int, str, str]:
        return sysio.run(["rpm-ostree", *args], timeout=TIMEOUT)

    def _error(self, *args: str) -> str | None:
        """Error text, None on success."""
        code, _, err = self._ostree(*args)
        return None if code == 0 else (err.strip() or "rpm-ostree failed")

    def _delete_file(self) -> None:
        sysio.remove(FILE)
        sysio.remove(f"{FILE}.tmp")

    def install(self, edid: bytes, connector: str) -> str | None:
        """Track the EDID file and add the kargs. Returns an error string, None on success."""
        ours = param(connector)
        stale = [f"--delete-if-present={t}" for t in cmdline() if t.startswith("drm.edid_firmware=") and t != ours]
        try:
            os.makedirs(sysio.ROOT / FILE.lstrip("/").rsplit("/", 1)[0], exist_ok=True)
            write_atomic(FILE, edid)
        except OSError as exc:
            self._delete_file()
            return str(exc.strerror or exc)
        err = self._error("initramfs-etc", f"--track={FILE}")
        if err:
            self._delete_file()
            return err
        err = self._error("kargs", f"--append-if-missing={PATH_ARG}", f"--append-if-missing={ours}", *stale)
        if err:
            self._error("initramfs-etc", f"--untrack={FILE}")
            self._delete_file()
            return err
        return None

    def status(self) -> dict:
        _, pending, _ = self._ostree("kargs", "--deploy-index=0")
        installed = sysio.exists(FILE) and any(
            t.startswith("drm.edid_firmware=") and t.endswith(f":{FIRMWARE}") for t in pending.split()
        )
        return {
            "installed": installed,
            "base": None,
            "booted_with": booted_with_ours(),
            "is_default": installed,
            "base_missing": False,
            "stale": False,
            "loader": self.name,
            "experimental": self.experimental,
            "first_boot": "deploy",
            "can_default": False,
            "menu_title": None,
            "notice": NOTICE,
        }

    def sync(self, log) -> None:
        """Tracked files and kargs carry over upgrades; only warn when a boot with ours didn't widen the range."""
        if booted_with_ours() and vrr.active_range() != vrr.WIDE:
            log.warning("Booted with the VRR setup but the range is %s", vrr.active_range())

    def remove(self) -> str | None:
        """Drop the kargs and the tracked file in a new deployment. Idempotent. Returns an error string, None on success."""
        if self.status()["installed"] or sysio.exists(FILE):
            _, pending, _ = self._ostree("kargs", "--deploy-index=0")
            ours = [t for t in pending.split() if t.startswith("drm.edid_firmware=") and t.endswith(f":{FIRMWARE}")]
            args = [f"--delete-if-present={t}" for t in ours]
            if PATH_ARG in pending.split():
                args.append(f"--delete-if-present={PATH_ARG}")
            if args:
                err = self._error("kargs", *args)
                if err:
                    return err
            err = self._error("initramfs-etc", f"--untrack={FILE}")
            if err:
                return err
        try:
            self._delete_file()
        except OSError as exc:
            return f"Could not delete {FILE}: {exc.strerror or exc}"
        return None
