"""One-off import of the data of this plugin's old name (ClawPower)."""

import shutil
from pathlib import Path

OLD_NAME = "ClawPower"
OLD_SETTINGS_FILE = "clawpower.json"
SETTINGS_FILE = "a8power.json"


def _copy(src: Path, dst: Path, log) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)  # copy2 keeps the executable bit
    log.info("migrated %s from the %s plugin", dst.name, OLD_NAME)


def migrate_from_clawpower(settings_dir: str, runtime_dir: str, log) -> None:
    """Decky derives both dirs from the plugin name, so the renamed plugin starts empty.

    Old dirs are the same paths with the last component swapped for the old name.
    """
    new_settings = Path(settings_dir) / SETTINGS_FILE
    old_settings = Path(settings_dir).parent / OLD_NAME / OLD_SETTINGS_FILE
    if not new_settings.exists() and old_settings.is_file():
        _copy(old_settings, new_settings, log)
    new_bin = Path(runtime_dir) / "bin" / "ryzenadj"
    old_bin = Path(runtime_dir).parent / OLD_NAME / "bin" / "ryzenadj"
    if not new_bin.exists() and old_bin.is_file():
        _copy(old_bin, new_bin, log)
