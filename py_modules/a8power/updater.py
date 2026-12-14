"""Plugin self-updater: checks GitHub releases, verifies SHA-256 & zip, swaps atomically."""

import hashlib
import io
import json
import os
import re
import shutil
import zipfile
from pathlib import Path, PurePosixPath

from . import sysio

DEFAULT_API_URL = "https://api.github.com/repos/krakerz/A8Power/releases/latest"
DOWNLOAD_PREFIX = "https://github.com/krakerz/A8Power/releases/download/"
MAX_JSON = 1 * 1024 * 1024
MAX_ZIP = 20 * 1024 * 1024
_REQUIRED_FILES = ("main.py", "plugin.json", "package.json", "dist/index.js")


class UpdateError(Exception):
    pass


def api_url() -> str:
    return os.environ.get("A8POWER_UPDATE_URL") or DEFAULT_API_URL


def allowed_download_url(url: str) -> bool:
    if os.environ.get("A8POWER_UPDATE_URL"):
        return url.startswith(("https://", "http://127.0.0.1", "http://localhost"))
    return url.startswith(DOWNLOAD_PREFIX)


def parse_version(raw: str) -> tuple[int, ...]:
    core = raw.strip().lstrip("vV").split("-", 1)[0].split("+", 1)[0]
    parts = core.split(".")
    if not parts or any(not p.isdigit() for p in parts):
        raise ValueError(f"Invalid version: {raw!r}")
    return tuple(int(p) for p in parts)


def check(current_version: str) -> dict:
    raw = sysio.download(api_url(), timeout=15, max_bytes=MAX_JSON)
    release = json.loads(raw.decode("utf-8"))
    tag = str(release.get("tag_name") or "").strip()
    if not tag:
        raise UpdateError("Release response missing tag_name")
    latest = tag.lstrip("vV")
    release_url = release.get("html_url")
    notes = str(release.get("body") or "").strip() or None
    if parse_version(latest) <= parse_version(current_version):
        return {
            "latest": latest,
            "available": False,
            "download_url": None,
            "digest": None,
            "release_url": release_url,
            "release_notes": notes,
        }

    asset_name = f"A8Power-{latest}.zip"
    asset = next(
        (a for a in release.get("assets", []) if a.get("name") == asset_name),
        None,
    )
    if not asset or not asset.get("browser_download_url"):
        return {
            "latest": latest,
            "available": False,
            "download_url": None,
            "digest": None,
            "release_url": release_url,
            "release_notes": notes,
        }

    dl_url = str(asset["browser_download_url"])
    if not allowed_download_url(dl_url):
        raise UpdateError(f"Refusing untrusted download URL: {dl_url}")

    return {
        "latest": latest,
        "available": True,
        "download_url": dl_url,
        "digest": asset.get("digest"),
        "release_url": release_url,
        "release_notes": notes,
    }


_CHANGELOG_HEADING_RE = re.compile(r"^## \[([^\]]+)\]")


def local_changelog(plugin_dir: Path) -> tuple[str | None, str | None]:
    try:
        text = (plugin_dir / "CHANGELOG.md").read_text(encoding="utf-8")
    except OSError:
        return (None, None)

    ver: str | None = None
    body_lines: list[str] = []
    for line in text.splitlines():
        m = _CHANGELOG_HEADING_RE.match(line)
        if m:
            if ver is not None:
                break
            candidate = m.group(1).strip()
            if candidate.lower() != "unreleased":
                ver = candidate
            continue
        if ver is not None:
            body_lines.append(line)

    body = "\n".join(body_lines).strip()
    if not ver or not body:
        return (None, None)
    return (ver, body)


def _validate_zip(zf: zipfile.ZipFile) -> None:
    names: set[str] = set()
    has_py_modules = False
    for info in zf.infolist():
        fname = info.filename
        if fname.startswith("/") or os.path.isabs(fname):
            raise UpdateError(f"Unsafe absolute path in archive: {fname}")
        parts = PurePosixPath(fname).parts
        if ".." in parts:
            raise UpdateError(f"Unsafe path traversal in archive: {fname}")
        if (info.external_attr >> 16) & 0o170000 == 0o120000:
            raise UpdateError(f"Unsafe symlink in archive: {fname}")
        if not parts or parts[0] != "A8Power":
            raise UpdateError(f"Unexpected root entry in archive: {fname}")
        rel = "/".join(parts[1:])
        if rel:
            names.add(rel)
            if rel.startswith("py_modules/"):
                has_py_modules = True

    missing = [req for req in _REQUIRED_FILES if req not in names]
    if missing or not has_py_modules:
        raise UpdateError("Archive is missing required A8Power plugin files")


def install(download_url: str, plugin_dir: Path, digest: str | None = None) -> None:
    if not allowed_download_url(download_url):
        raise UpdateError(f"Refusing untrusted download URL: {download_url}")

    try:
        data = sysio.download(download_url, timeout=60, max_bytes=MAX_ZIP)
    except Exception as exc:
        raise UpdateError(f"Download failed: {exc}") from exc

    if digest:
        expected = digest.split(":", 1)[1] if digest.startswith("sha256:") else digest
        actual = hashlib.sha256(data).hexdigest()
        if actual.lower() != expected.lower():
            raise UpdateError("Download failed the SHA-256 check, nothing was installed")

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            _validate_zip(zf)
            stage = plugin_dir.parent / ".A8Power.update-stage"
            shutil.rmtree(stage, ignore_errors=True)
            stage.mkdir(parents=True, exist_ok=True)
            try:
                zf.extractall(stage)
            except Exception as exc:
                shutil.rmtree(stage, ignore_errors=True)
                raise UpdateError(f"Extraction failed: {exc}") from exc
    except zipfile.BadZipFile as exc:
        raise UpdateError(f"Invalid zip archive: {exc}") from exc

    extracted = stage / "A8Power"
    if not (extracted / "main.py").is_file() or not (extracted / "py_modules").is_dir():
        shutil.rmtree(stage, ignore_errors=True)
        raise UpdateError("Extracted archive is incomplete")

    vrr_undo = extracted / "bin" / "vrr-undo.sh"
    if vrr_undo.is_file():
        vrr_undo.chmod(0o755)

    prev = plugin_dir.parent / ".A8Power.prev"
    try:
        if prev.exists():
            shutil.rmtree(prev)
        os.rename(plugin_dir, prev)
        try:
            os.rename(extracted, plugin_dir)
        except Exception as exc:
            if prev.exists() and not plugin_dir.exists():
                os.rename(prev, plugin_dir)
            raise UpdateError(f"Could not swap plugin directory: {exc}") from exc
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def clean_up_previous(plugin_dir: Path) -> None:
    for name in (".A8Power.prev", ".A8Power.update-stage"):
        target = plugin_dir.parent / name
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)


def restart_decky() -> None:
    sysio.spawn_detached(["sh", "-c", "sleep 0.5 && systemctl restart plugin_loader"])
