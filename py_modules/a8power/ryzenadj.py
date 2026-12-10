"""Optional advanced TDP backend: upstream ryzenadj, downloaded at runtime (never bundled)."""

import hashlib
import io
import os
import re
import shutil
import tarfile
from pathlib import Path

from . import sysio

VERSION = "v0.19.0"
URL = f"https://github.com/FlyGoat/RyzenAdj/releases/download/{VERSION}/ryzenadj-linux-musl-static-x86_64.tar.gz"
SIZE = 449146
SHA256 = "5acbcbbadf3db2b48e7904e4ae13e0924b53ae45564a4cf4f4b0b939d25ce1a5"
LICENSE_URL = "https://github.com/FlyGoat/RyzenAdj/blob/master/LICENSE"
SOURCE_URL = "https://github.com/FlyGoat/RyzenAdj"
TCTL_TEMP = 95
MAX_BINARY = 64 * 1024 * 1024
# parameters read by `ryzenadj -i` that we save before the first write
_RESTORE = ("stapm-limit", "fast-limit", "slow-limit", "apu-slow-limit", "tctl-temp")


class RyzenadjError(Exception):
    pass


def local_path(runtime_dir: str) -> str:
    return f"{runtime_dir}/bin/ryzenadj"


def binary(runtime_dir: str, use_system: bool) -> str | None:
    if use_system:
        found = shutil.which("ryzenadj")
        if found:
            return found
    path = local_path(runtime_dir)
    return path if os.access(path, os.X_OK) else None


def parse_info(text: str) -> dict[str, float]:
    """Parses the `| NAME | value | parameter |` table of `ryzenadj -i`."""
    out = {}
    for m in re.finditer(r"\|\s*[^|]+?\s*\|\s*(-?[\d.]+)\s*\|\s*([\w-]+)\s*\|", text):
        try:
            out[m.group(2)] = float(m.group(1))
        except ValueError:
            continue
    return out


def read_info(path: str) -> dict[str, float] | None:
    rc, out, _ = sysio.run([path, "-i"], timeout=20)
    return parse_info(out) if rc == 0 else None


def _safe_member(member: tarfile.TarInfo) -> bool:
    parts = Path(member.name).parts
    return (
        not os.path.isabs(member.name)
        and ".." not in parts
        and (member.isfile() or member.isdir())
    )


def extract_binary(data: bytes) -> bytes:
    """Returns the `ryzenadj` executable from the tarball; rejects unsafe archives."""
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
            members = tar.getmembers()
            if not all(_safe_member(m) for m in members):
                raise RyzenadjError("The archive contains unsafe paths, install aborted")
            for m in members:
                if m.isfile() and Path(m.name).name == "ryzenadj":
                    if m.size > MAX_BINARY:
                        raise RyzenadjError("The ryzenadj binary is unexpectedly large")
                    fh = tar.extractfile(m)
                    if fh is not None:
                        return fh.read()
    except tarfile.TarError as exc:
        raise RyzenadjError(f"The archive is not valid: {exc}") from exc
    raise RyzenadjError("The archive does not contain ryzenadj")


def install(runtime_dir: str) -> None:
    """Download, verify size and hash, extract, smoke-test. Raises RyzenadjError."""
    try:
        data = sysio.download(URL, timeout=60)
    except Exception as exc:  # network errors vary widely; the message is for the user
        raise RyzenadjError(f"Download failed: {exc}") from exc
    if len(data) != SIZE:
        raise RyzenadjError(f"Download has the wrong size ({len(data)} bytes, expected {SIZE})")
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise RyzenadjError("Download failed the SHA-256 check, nothing was installed")
    exe = extract_binary(data)
    target = Path(local_path(runtime_dir))
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name("ryzenadj.part")
    tmp.write_bytes(exe)
    tmp.chmod(0o755)
    os.replace(tmp, target)
    if read_info(str(target)) is None:
        target.unlink(missing_ok=True)
        raise RyzenadjError("ryzenadj did not run on this device, it was removed")


def remove(runtime_dir: str) -> None:
    Path(local_path(runtime_dir)).unlink(missing_ok=True)


def snapshot(path: str) -> dict[str, float] | None:
    info = read_info(path)
    if info is None:
        return None
    return {k: v for k, v in info.items() if k in _RESTORE}


def _args(values: dict[str, float]) -> list[str]:
    out = []
    for key, val in values.items():
        out.append(f"--{key}={int(val if key == 'tctl-temp' else round(val * 1000))}")
    return out


def apply_tdp(path: str, watts: int) -> str | None:
    """Same limit for STAPM, fast and slow (as SimpleDeckyTDP). None on success."""
    args = [f"--{k}={watts * 1000}" for k in ("stapm-limit", "fast-limit", "slow-limit")]
    rc, _, err = sysio.run([path, *args, f"--tctl-temp={TCTL_TEMP}"], timeout=20)
    return None if rc == 0 else f"ryzenadj failed: {err.strip() or rc}"


def restore(path: str, values: dict[str, float]) -> str | None:
    rc, _, err = sysio.run([path, *_args(values)], timeout=20)
    return None if rc == 0 else f"ryzenadj failed: {err.strip() or rc}"
