"""Every sysfs / subprocess / network access goes through here so tests can swap it."""

import os
import subprocess
import time
import urllib.request
from pathlib import Path

# Tests point this at a temp dir that mimics the device's filesystem.
ROOT = Path("/")


def _p(path: str) -> Path:
    return ROOT / str(path).lstrip("/")


def read(path: str) -> str | None:
    try:
        return _p(path).read_text().strip()
    except (OSError, UnicodeDecodeError):
        return None


def read_int(path: str) -> int | None:
    raw = read(path)
    try:
        return int(raw) if raw is not None else None
    except ValueError:
        return None


def write(path: str, value: str | int) -> None:
    """Raises OSError (e.g. EINVAL) to the caller."""
    _p(path).write_text(str(value))


def exists(path: str) -> bool:
    return _p(path).exists()


def link_name(path: str) -> str | None:
    """Basename of a symlink's target (e.g. a device's bound driver), None when missing."""
    try:
        return os.path.basename(os.readlink(_p(path)))
    except OSError:
        return None


def listdir(path: str) -> list[str]:
    try:
        return sorted(os.listdir(_p(path)))
    except OSError:
        return []


def run(cmd: list[str], timeout: float = 10) -> tuple[int, str, str]:
    """(returncode, stdout, stderr); returncode -1 when the command can't run."""
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return res.returncode, res.stdout, res.stderr
    except (OSError, subprocess.SubprocessError) as exc:
        return -1, "", str(exc)


def download(url: str, timeout: float = 60) -> bytes:
    with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310 (pinned https URL)
        return resp.read()


def clocks() -> tuple[float, float]:
    """(monotonic, boottime): they drift apart by the time spent suspended."""
    return time.monotonic(), time.clock_gettime(time.CLOCK_BOOTTIME)
