"""Detects another TDP owner so two tools never fight over the same limits."""

import json

from . import sysio

# normalised plugin.json name / folder name -> display name (ClawPower: this plugin's old name)
PLUGINS = {
    "simpledeckytdp": "SimpleDeckyTDP",
    "powertools": "PowerTools",
    "clawdeck": "ClawDeck",
    "clawpower": "ClawPower",
}
RGB_PLUGINS = {"huesync": "HueSync"}
PROCESSES = {"hhd": "hhd", "powerstation": "PowerStation"}


def _norm(name: str) -> str:
    return "".join(ch for ch in name.lower() if ch.isalnum())


def _disabled(decky_home: str) -> set[str]:
    raw = sysio.read(f"{decky_home}/settings/loader.json")
    try:
        items = json.loads(raw).get("disabled_plugins", []) if raw else []
    except (ValueError, AttributeError):
        return set()
    names = set()
    for item in items if isinstance(items, list) else []:
        name = item.get("name") if isinstance(item, dict) else item
        if isinstance(name, str):
            names.add(_norm(name))
    return names


def _enabled_plugins(decky_home: str) -> list[set[str]]:
    """Normalised {plugin.json name, folder name} of every installed plugin that isn't disabled."""
    disabled = _disabled(decky_home)
    plugins_dir = f"{decky_home}/plugins"
    found = []
    for folder in sysio.listdir(plugins_dir):
        name = folder
        raw = sysio.read(f"{plugins_dir}/{folder}/plugin.json")
        try:
            name = json.loads(raw).get("name", folder) if raw else folder
        except (ValueError, AttributeError):
            pass
        keys = {_norm(name), _norm(folder)}
        if not keys & disabled:
            found.append(keys)
    return found


def rgb_owner(decky_home: str) -> str | None:
    """Display name of an enabled plugin that owns the RGB lights, or None."""
    for keys in _enabled_plugins(decky_home):
        for key, display in RGB_PLUGINS.items():
            if key in keys:
                return display
    return None


def active_owner(decky_home: str) -> str | None:
    """Display name of the first active conflicting TDP owner, or None."""
    for keys in _enabled_plugins(decky_home):
        for key, display in PLUGINS.items():
            if key in keys:
                return display
    for pid in sysio.listdir("/proc"):
        if pid.isdigit():
            comm = _norm(sysio.read(f"/proc/{pid}/comm") or "")
            if comm in PROCESSES:
                return PROCESSES[comm]
    return None
