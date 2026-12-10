"""MSI firmware power limits (platform_profile `performance` only, see NOTES)."""

from itertools import permutations

from . import sysio

BASE = "/sys/class/firmware-attributes/msi-wmi-platform/attributes"
ATTRS = ("pl1", "pl2", "pl3")
_NAMES = {"pl1": "ppt_pl1_spl", "pl2": "ppt_pl2_sppt", "pl3": "ppt_pl3_fppt"}
# Firmware limits while the attribute reads 0 (never written since boot).
STOCK = {"pl1": 28, "pl2": 40, "pl3": 48}


def _file(attr: str, field: str) -> str:
    return f"{BASE}/{_NAMES[attr]}/{field}"


def read() -> dict | None:
    """{pl1: {current, min, max}, ...}, or None when the driver isn't there."""
    out = {}
    for attr in ATTRS:
        vals = {f: sysio.read_int(_file(attr, f"{f}_value")) for f in ("current", "min", "max")}
        if vals["min"] is None or vals["max"] is None:
            return None
        out[attr] = vals
    return out


def write_order(old: dict[str, int], new: dict[str, int]) -> list[str]:
    """Order of attribute writes keeping pl1 <= pl2 <= pl3 after every step."""
    def ok(vals):
        return vals["pl1"] <= vals["pl2"] <= vals["pl3"]

    for perm in permutations(ATTRS):
        cur = dict(old)
        good = True
        for attr in perm:
            cur[attr] = new[attr]
            if not ok(cur):
                good = False
                break
        if good:
            return list(perm)
    return list(ATTRS)


def write(new: dict[str, int]) -> None:
    """Writes the three limits in a safe order. Raises OSError on a rejected write."""
    cur = read() or {}
    old = {}
    for attr in ATTRS:
        value = (cur.get(attr) or {}).get("current") or 0
        old[attr] = value if value > 0 else STOCK[attr]
    for attr in write_order(old, new):
        sysio.write(_file(attr, "current_value"), new[attr])
