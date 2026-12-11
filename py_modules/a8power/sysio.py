"""Every sysfs / subprocess / network access goes through here so tests can swap it."""

import os
import ssl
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


def read_bytes(path: str, size: int | None = None) -> bytes:
    """Raw file contents (or up to `size` bytes), b"" when unreadable."""
    try:
        if size is None:
            return _p(path).read_bytes()
        with _p(path).open("rb") as fh:
            return fh.read(size)
    except OSError:
        return b""


def read_int(path: str) -> int | None:
    raw = read(path)
    try:
        return int(raw) if raw is not None else None
    except ValueError:
        return None


def write(path: str, value: str | int) -> None:
    """Raises OSError (e.g. EINVAL) to the caller."""
    _p(path).write_text(str(value))


def write_bytes(path: str, data: bytes) -> None:
    """Raises OSError to the caller."""
    _p(path).write_bytes(data)


def rename(src: str, dst: str) -> None:
    """Atomic replace. Raises OSError to the caller."""
    os.replace(_p(src), _p(dst))


def remove(path: str) -> None:
    """Delete a file; fine when it is already gone. Raises OSError otherwise."""
    _p(path).unlink(missing_ok=True)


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


_CA_BUNDLES = (
    "/etc/ssl/certs/ca-certificates.crt",
    "/etc/ssl/cert.pem",
    "/etc/pki/tls/certs/ca-bundle.crt",
    "/etc/ssl/ca-bundle.pem",
)


def _ssl_context() -> ssl.SSLContext:
    # Decky's bundled Python (PyInstaller) may point OpenSSL at a missing build-host CA path.
    ctx = ssl.create_default_context()
    if ctx.cert_store_stats().get("x509_ca", 0) > 0:
        return ctx
    for path in _CA_BUNDLES:
        if os.path.isfile(path):
            ctx.load_verify_locations(cafile=path)
            return ctx
    try:
        import certifi

        ctx.load_verify_locations(cafile=certifi.where())
    except ImportError:
        pass
    return ctx


def download(url: str, timeout: float = 60, max_bytes: int | None = None) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "A8Power"})
    ctx = _ssl_context() if url.startswith("https://") else None
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:  # noqa: S310 (pinned https URL)
        if max_bytes is not None:
            cl = resp.headers.get("Content-Length")
            if cl is not None and int(cl) > max_bytes:
                raise ValueError(f"Download exceeds {max_bytes} bytes")
            data = resp.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise ValueError(f"Download exceeds {max_bytes} bytes")
            return data
        return resp.read()


def spawn_detached(cmd: list[str]) -> None:
    subprocess.Popen(
        cmd,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def clocks() -> tuple[float, float]:
    """(monotonic, boottime): they drift apart by the time spent suspended."""
    return time.monotonic(), time.clock_gettime(time.CLOCK_BOOTTIME)


def glob(pattern: str) -> list[str]:
    """Absolute (device-side) paths matching a pattern, sorted."""
    return sorted("/" + str(p.relative_to(ROOT)) for p in ROOT.glob(pattern.lstrip("/")))


def wmi_call(path: str, payload: bytes) -> bytes:
    """One msi-wmi-platform debugfs call: write 32 bytes, then read the 32-byte answer. Raises OSError."""
    target = _p(path)
    with open(target, "wb", buffering=0) as fh:
        fh.write(payload.ljust(32, b"\0")[:32])
    with open(target, "rb") as fh:
        return fh.read(32)
