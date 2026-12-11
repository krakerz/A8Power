"""sched_ext CPU scheduler control via scx_loader D-Bus + /etc/scx_loader.toml."""

import re
import shutil
from pathlib import Path

from . import sysio

TARGET = ("org.scx.Loader", "/org/scx/Loader", "org.scx.Loader")
TOML_PATH = "/etc/scx_loader.toml"
_BIN_DIRS = ("/usr/bin", "/usr/local/bin", "/bin", "/usr/sbin", "/sbin")
MODES = {0: "Auto", 1: "Gaming", 2: "PowerSave", 3: "LowLatency", 4: "Server"}
MODE_IDS = {name: idx for idx, name in MODES.items()}
_INACTIVE = ("", "unknown", "none")

_UNSUPPORTED = {
    "supported": False,
    "current": None,
    "mode": None,
    "schedulers": [],
    "modes": [],
    "default_sched": None,
    "default_mode": None,
}


def _has_binary(name: str) -> bool:
    for d in _BIN_DIRS:
        if sysio.exists(f"{d}/{name}"):
            return True
    return sysio.ROOT == Path("/") and shutil.which(name) is not None


def _installed_schedulers() -> list[str]:
    if not _has_binary("scx_loader"):
        return []
    return [s for s in _parse_str_list(_get_prop("SupportedSchedulers")) if _has_binary(s)]


def _get_prop(prop: str) -> str | None:
    rc, out, _ = sysio.run(["busctl", "--system", "get-property", *TARGET, prop])
    return out if rc == 0 else None


def _parse_str(out: str | None) -> str | None:
    if not out:
        return None
    m = re.search(r'"([^"]*)"', out)
    return m.group(1) if m else None


def _parse_str_list(out: str | None) -> list[str]:
    return re.findall(r'"([^"]*)"', out) if out else []


def _parse_uint(out: str | None) -> int | None:
    if not out:
        return None
    m = re.search(r"\bu\s+(\d+)", out)
    return int(m.group(1)) if m else None


def _scheduler_modes(sched: str) -> list[int]:
    rc, out, _ = sysio.run(["busctl", "--system", "call", *TARGET, "SchedulerModes", "s", sched])
    if rc != 0:
        return []
    tokens = out.split()
    if len(tokens) < 2 or tokens[0] != "au":
        return []
    ids: list[int] = []
    for tok in tokens[2:]:
        try:
            ids.append(int(tok))
        except ValueError:
            continue
    return ids


def _read_toml() -> tuple[str | None, str | None]:
    raw = sysio.read(TOML_PATH)
    if raw is None:
        return None, None
    sched: str | None = None
    mode: str | None = None
    for line in raw.splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            break
        m = re.match(r'^default_sched\s*=\s*"([^"]*)"', stripped)
        if m:
            val = m.group(1).strip()
            sched = None if val in _INACTIVE else val
            continue
        m = re.match(r'^default_mode\s*=\s*"([^"]*)"', stripped)
        if m:
            mode = m.group(1).strip() or None
    return sched, mode


def _write_toml(scheduler: str | None, mode: str | None) -> None:
    raw = sysio.read(TOML_PATH)
    if scheduler is None:
        if raw is None:
            return
        lines = raw.splitlines()
        out: list[str] = []
        in_top = True
        for line in lines:
            if in_top and line.strip().startswith("["):
                in_top = False
            if in_top and re.match(r"^\s*default_sched\s*=", line):
                continue
            out.append(line)
        text = "\n".join(out) + ("\n" if out else "")
    else:
        lines = raw.splitlines() if raw is not None else ["", "[scheds]"]
        split = next((i for i, l in enumerate(lines) if l.strip().startswith("[")), len(lines))
        top, rest = lines[:split], lines[split:]

        new_top: list[str] = []
        wrote_sched = False
        wrote_mode = False
        for line in top:
            if re.match(r"^\s*default_sched\s*=", line):
                if not wrote_sched:
                    new_top.append(f'default_sched = "{scheduler}"')
                    wrote_sched = True
            elif mode and re.match(r"^\s*default_mode\s*=", line):
                if not wrote_mode:
                    new_top.append(f'default_mode = "{mode}"')
                    wrote_mode = True
            else:
                new_top.append(line)

        # Insert any missing keys before trailing blank lines in the top-level section.
        trail: list[str] = []
        while new_top and not new_top[-1].strip():
            trail.append(new_top.pop())
        if not wrote_sched:
            new_top.append(f'default_sched = "{scheduler}"')
        if mode and not wrote_mode:
            new_top.append(f'default_mode = "{mode}"')
        new_top.extend(reversed(trail))
        if rest and new_top and new_top[-1].strip():
            new_top.append("")

        all_lines = new_top + rest
        text = "\n".join(all_lines) + "\n"

    sysio._p(TOML_PATH).parent.mkdir(parents=True, exist_ok=True)
    tmp = f"{TOML_PATH}.tmp"
    sysio.write(tmp, text)
    sysio.rename(tmp, TOML_PATH)


def read_state() -> dict:
    schedulers = _installed_schedulers()
    if not schedulers:
        return dict(_UNSUPPORTED)

    raw_cur = _parse_str(_get_prop("CurrentScheduler"))
    current = None if raw_cur is None or raw_cur.strip() in _INACTIVE else raw_cur.strip()

    mode_id = _parse_uint(_get_prop("SchedulerMode"))
    mode = MODES.get(mode_id) if (current is not None and mode_id is not None) else None

    modes: list[str] = []
    if current is not None:
        modes = [MODES[mid] for mid in _scheduler_modes(current) if mid in MODES]

    toml_sched, toml_mode = _read_toml()
    if toml_sched is None:
        dbus_def = _parse_str(_get_prop("DefaultScheduler"))
        if dbus_def and dbus_def.strip() not in _INACTIVE:
            toml_sched = dbus_def.strip()
    if toml_mode is None:
        dbus_def_mode = _parse_uint(_get_prop("DefaultMode"))
        if dbus_def_mode is not None:
            toml_mode = MODES.get(dbus_def_mode)

    return {
        "supported": True,
        "current": current,
        "mode": mode,
        "schedulers": schedulers,
        "modes": modes,
        "default_sched": toml_sched,
        "default_mode": toml_mode,
    }


def apply(scheduler: str | None, mode: str | None = None) -> str | None:
    schedulers = _installed_schedulers()
    if not schedulers:
        return "scx_loader is not reachable"

    if scheduler is None or scheduler == "" or scheduler == "off":
        rc, _, err = sysio.run(["busctl", "--system", "call", *TARGET, "StopScheduler"])
        if rc != 0:
            return f"Could not stop scheduler: {err.strip() or rc}"
        try:
            _write_toml(None, None)
        except OSError as exc:
            return f"Could not update {TOML_PATH}: {exc}"
        return None

    if scheduler not in schedulers:
        return f"Unsupported scheduler: {scheduler}"

    allowed = _scheduler_modes(scheduler) or [0]
    mode_id: int | None = None
    if mode is not None and mode in MODE_IDS and MODE_IDS[mode] in allowed:
        mode_id = MODE_IDS[mode]
    else:
        cur_mode = _parse_uint(_get_prop("SchedulerMode"))
        if cur_mode in allowed:
            mode_id = cur_mode
        elif 1 in allowed:
            mode_id = 1
        elif 0 in allowed:
            mode_id = 0
        else:
            mode_id = allowed[0]

    rc, _, err = sysio.run(
        ["busctl", "--system", "call", *TARGET, "SwitchScheduler", "su", scheduler, str(mode_id)]
    )
    if rc != 0:
        return f"Could not switch scheduler: {err.strip() or rc}"

    mode_name = MODES.get(mode_id, "Auto")
    try:
        _write_toml(scheduler, mode_name)
    except OSError as exc:
        return f"Could not update {TOML_PATH}: {exc}"
    return None
