import json
import os
import shutil
import tempfile
from pathlib import Path

from .input_profiles import default_store as default_controller_store
from .rgb import DEFAULT_POINTS


def new_profile() -> dict:
    return {
        "mode": None,  # None = never chosen: the plugin applies nothing
        "custom": {"pl1": 15, "pl2": None, "pl3": None},  # None = derived from pl1
        "advanced": False,
        # None / auto = A8Power leaves it alone (restoring stock if it had changed it)
        "cpu_boost": None,
        "smt": None,
        "cpu_cores": None,
        "cpu_max_mhz": None,
        "gpu": {"mode": "auto", "min": None, "max": None},
        "rumble": None,  # {"left": int, "right": int}; None = leave the driver's value alone
    }


def new_desktop_preset(name: str = "Desktop", hue: int = 0, process_names: list[str] | None = None) -> dict:
    return {
        **new_profile(),
        "name": name,
        "hue": int(hue) % 8,
        "process_names": list(process_names or []),
    }


def resolve_shared_settings_dir(fallback_dir: str) -> str:
    """Use shared /var/lib/a8power state dir when writable, migrating fallback a8power.json once."""
    state_dir = Path(os.environ.get("A8POWER_STATE_DIR") or "/var/lib/a8power")
    try:
        state_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(state_dir, 0o755)
        except OSError:
            pass
        if not os.access(state_dir, os.W_OK):
            return fallback_dir
    except OSError:
        return fallback_dir

    dest = state_dir / "a8power.json"
    src = Path(fallback_dir) / "a8power.json"
    if not dest.exists() and src.is_file() and src.resolve() != dest.resolve():
        fd, tmp = tempfile.mkstemp(dir=state_dir, prefix=".a8power-migrate-")
        try:
            os.close(fd)
            shutil.copy2(src, tmp)
            os.replace(tmp, dest)
        except OSError:
            Path(tmp).unlink(missing_ok=True)
    return str(state_dir)


DEFAULTS = {
    "profiles": {"default": new_profile()},  # "<appid>" entries also carry a "name"
    "desktop_profiles": {
        "active": "default",
        "presets": {
            "default": new_desktop_preset("Desktop", hue=0),
            "quiet": {**new_desktop_preset("Quiet", hue=3), "mode": "eco"},
            "gaming": {**new_desktop_preset("Gaming", hue=5), "mode": "performance"},
        },
    },
    "desktop_controller_profiles": default_controller_store(),
    "per_game_profiles": False,
    "ac_profiles": False,  # profiles may then carry an "ac" sub-profile used while plugged in
    "experimental_controls": False,
    "allow_40w": False,
    "tdp_backend": "firmware",
    "use_system_ryzenadj": False,
    "charge_end": None,  # None = never chosen: leave the firmware value alone
    "full_once_pending": False,
    "ryzenadj_version": None,
    "ryzenadj_original": None,
    "cpugpu_changed": {"boost": False, "smt": False, "gpu": False},  # what A8Power wrote, to restore
    "rumble_changed": False,  # A8Power wrote a rumble value, so None must restore the default
    "buttons": {"m1": None, "m2": None},  # wanted remaps (global: the hardware has one mapping); None = untouched
    "buttons_original": {"m1": None, "m2": None},  # mapping before A8Power's first change, for Restore
    "controller_target": None,  # InputPlumber emulated gamepad target; None = leave untouched
    "rgb_control": False,  # off: A8Power never touches the LEDs
    "rgb": None,  # {enabled, effect, brightness, color, speed}, seeded from the hardware when control is first enabled
    "rgb_mode": "static",  # static | battery | power: the last two take the colour from rgb_points
    "rgb_points": DEFAULT_POINTS,  # {"battery": [{at, color}], "power": [...]}, sorted by at
    "rgb_blend": False,  # interpolate between points instead of stepping
    "fan_profile": "default",  # default = firmware factory curve; quiet | cool = preset curve (unknown names, e.g. a retired "custom", read as default)
    "epp_by_mode": {"eco": None, "balanced": None, "performance": None, "custom": None},  # CPU energy preference override per TDP mode; None = follows the mode
    "abm": None,  # Display panel_power_savings (0..4); None = Auto / leave to system
    "fan_factory": None,  # raw snapshot {fan1, fan2, temp1, temp2} of the factory tables, taken in default profile
    "fan_applied": False,  # A8Power wrote tables that are not the factory ones, so default must restore them
    "check_updates": True,
}


class Settings:
    def __init__(self, directory: str):
        self.path = Path(directory) / "a8power.json"
        self.data = json.loads(json.dumps(DEFAULTS))
        self._load()

    def _load(self) -> None:
        try:
            saved = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return
        if isinstance(saved, dict):
            for key in DEFAULTS:
                if key in saved:
                    self.data[key] = saved[key]
        self._ensure_desktop_profiles()

    def _ensure_desktop_profiles(self) -> None:
        dp = self.data.get("desktop_profiles")
        if not isinstance(dp, dict):
            dp = json.loads(json.dumps(DEFAULTS["desktop_profiles"]))
            self.data["desktop_profiles"] = dp
        presets = dp.get("presets")
        if not isinstance(presets, dict):
            presets = json.loads(json.dumps(DEFAULTS["desktop_profiles"]["presets"]))
            dp["presets"] = presets
        if "default" not in presets or not isinstance(presets["default"], dict):
            presets["default"] = new_desktop_preset("Desktop", hue=0)
        if not isinstance(dp.get("active"), str) or dp["active"] not in presets:
            dp["active"] = "default"

    def get(self, key: str):
        return self.data[key]

    def set(self, **values) -> None:
        for key in values:
            if key not in DEFAULTS:
                raise KeyError(key)
        self.data.update(values)
        self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".a8power-")
        try:
            with os.fdopen(fd, "w") as fh:
                json.dump(self.data, fh, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
