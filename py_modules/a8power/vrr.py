"""Wide VRR range for the A8's screen: 30-120 Hz instead of the 48-120 Hz its EDID announces.

The panel (PNP id CSW, product 0x0801, "PN8007QB1-2") refreshes from 30 Hz but its EDID, the description the screen
hands the GPU driver, says 48. Below 48 fps each frame is then held for a whole 48 Hz refresh, which judders.

amdgpu reads the eDP VRR range only at boot, so a live override does nothing (and re-probing the connector froze the
screen); bootvrr hands the kernel the corrected EDID at boot. This module builds that EDID and reads the active
range back from debugfs. Only the validated panel is touched: the factory EDID must match its SHA-256 exactly, and
only the four range bytes (plus the checksums that cover them) change.
"""

import hashlib
import re

from . import sysio

PANEL = "PN8007QB1-2"
FACTORY_SHA256 = "e49bc570225510b7c889ed292570f1345caa07f5840db57ea6998a403db5cef0"
EDID_LENGTH = 256
EDID_GLOB = "/sys/class/drm/card*-eDP-*/edid"
DEBUGFS = "/sys/kernel/debug"
DRI = f"{DEBUGFS}/dri"

STOCK = (48, 120)
WIDE = (30, 120)
# (min, max) byte offsets: monitor range descriptor in the base block, Adaptive-Sync range in the DisplayID block.
RANGE_OFFSETS = ((95, 96), (142, 143))
BLOCK = 128
DISPLAYID_TAG = 0x70
DISPLAYID_START = BLOCK + 1  # the section header follows the extension tag byte

_mount_tried = False


def _fix_sum(buf: bytearray, start: int, end: int) -> None:
    """Set buf[end] so that buf[start:end + 1] sums to 0 modulo 256."""
    buf[end] = -sum(buf[start:end]) % 256


def block_ok(raw: bytes, index: int) -> bool:
    """The 128-byte block's bytes sum to 0 modulo 256."""
    block = raw[index * BLOCK : (index + 1) * BLOCK]
    return len(block) == BLOCK and sum(block) % 256 == 0


def displayid_span(raw: bytes) -> tuple[int, int] | None:
    """(start, checksum offset) of the DisplayID section in the extension block, None if there is none.

    Layout from the extension tag: [0x70] [version] [payload length] [product type] [extension count]
    [payload ...] [checksum]; the section checksum covers the header, the payload and itself.
    """
    if len(raw) < 2 * BLOCK or raw[BLOCK] != DISPLAYID_TAG:
        return None
    end = DISPLAYID_START + 4 + raw[DISPLAYID_START + 1]
    return (DISPLAYID_START, end) if end < 2 * BLOCK - 1 else None


def displayid_ok(raw: bytes) -> bool:
    span = displayid_span(raw)
    return bool(span) and sum(raw[span[0] : span[1] + 1]) % 256 == 0


def checksums_ok(raw: bytes) -> bool:
    return len(raw) == EDID_LENGTH and block_ok(raw, 0) and block_ok(raw, 1) and displayid_ok(raw)


def _with_range(raw: bytes, low: int, high: int) -> bytes:
    buf = bytearray(raw)
    for lo_at, hi_at in RANGE_OFFSETS:
        buf[lo_at], buf[hi_at] = low, high
    span = displayid_span(raw)
    if span:
        _fix_sum(buf, *span)
    _fix_sum(buf, 0, BLOCK - 1)
    _fix_sum(buf, BLOCK, 2 * BLOCK - 1)
    return bytes(buf)


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def patch(factory: bytes) -> bytes:
    """The factory EDID with the 30-120 Hz range and valid checksums. Raises ValueError for any other EDID."""
    if sha256(factory) != FACTORY_SHA256:
        raise ValueError("not the validated panel's EDID")
    return _with_range(factory, *WIDE)


def factory_of(raw: bytes) -> bytes | None:
    """The factory EDID behind `raw`, which may be the factory one or our patched one; None for anything else."""
    if len(raw) != EDID_LENGTH:
        return None
    if sha256(raw) == FACTORY_SHA256:
        return raw
    restored = _with_range(raw, *STOCK)
    return restored if sha256(restored) == FACTORY_SHA256 else None


def edid_path() -> str | None:
    found = sysio.glob(EDID_GLOB)
    return found[0] if found else None


def read_edid() -> bytes:
    path = edid_path()
    return sysio.read_bytes(path) if path else b""


def _ensure_debugfs() -> None:
    """Mount debugfs once if it is there but empty."""
    global _mount_tried
    if not _mount_tried and sysio.exists(DEBUGFS) and not sysio.listdir(DEBUGFS):
        _mount_tried = True
        sysio.run(["mount", "-t", "debugfs", "none", DEBUGFS])


def connector_of(edid: str) -> str:
    """Kernel connector name from the sysfs EDID path: .../card1-eDP-1/edid -> eDP-1."""
    return edid.rsplit("/", 2)[-2].split("-", 1)[-1]


def connector() -> str | None:
    path = edid_path()
    return connector_of(path) if path else None


def _debugfs_dir(edid: str) -> str | None:
    """dri/<minor>/<connector> of the screen, read-only use (vrr_range)."""
    name = connector_of(edid)
    _ensure_debugfs()
    minor = re.search(r"card(\d+)-", edid)
    candidates = ([f"{DRI}/{minor.group(1)}/{name}"] if minor else []) + sysio.glob(f"{DRI}/*/{name}")
    return next((d for d in candidates if sysio.exists(f"{d}/edid_override")), None)


def read_range(directory: str) -> tuple[int, int] | None:
    """The driver's active range from amdgpu's vrr_range ("Min: 48\\nMax: 120")."""
    text = sysio.read(f"{directory}/vrr_range")
    lo, hi = (re.search(rf"{key}:\s*(\d+)", text or "") for key in ("Min", "Max"))
    return (int(lo.group(1)), int(hi.group(1))) if lo and hi else None


def active_range() -> tuple[int, int] | None:
    path = edid_path()
    directory = _debugfs_dir(path) if path else None
    return read_range(directory) if directory else None


def is_active() -> bool:
    return active_range() == WIDE


def state(ok: bool, reason: str | None, boot: dict) -> dict:
    """UI state: `ok`/`reason` from bootvrr.support(), `boot` from bootvrr.status()."""
    rng = active_range() if ok else None
    return {
        "supported": ok,
        "reason": reason,
        "installed": ok and boot["installed"],
        "pending": ok and boot["installed"] and not boot["booted_with"],
        "booted_with": ok and boot["booted_with"],
        "is_default": ok and boot["is_default"],
        "active": rng == WIDE,
        "range": list(rng) if rng else None,
        "base_missing": ok and boot["base_missing"],
        "panel": PANEL if ok else None,
        "loader": boot.get("loader") if ok else None,
        "experimental": ok and boot.get("experimental", False),
        "first_boot": boot.get("first_boot", "oneshot"),
        "can_default": ok and boot.get("can_default", False),
        "menu_title": boot.get("menu_title") if ok else None,
        "notice": boot.get("notice") if ok else None,
    }
