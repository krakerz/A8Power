"""Plugin self-updater: checks GitHub releases, verifies SHA-256 & zip, swaps atomically."""

import hashlib
import io
import json
import os
import re
import shutil
import zipfile
from pathlib import Path, PurePosixPath

from . import session, sysio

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


def read_target_version(target_dir: Path, fallback: str = "0.0.0") -> str:
    try:
        data = json.loads((target_dir / "package.json").read_text(encoding="utf-8"))
        ver = data.get("version")
        if isinstance(ver, str) and ver.strip():
            return ver.strip()
    except (OSError, ValueError):
        pass
    return fallback


def discover_targets(plugin_dir: Path, decky_home: str = "", fallback_version: str = "0.0.0") -> list[dict]:
    """Discover installed A8Power targets (decky / desktop) without creating missing directories."""
    found: list[dict] = []
    seen: set[Path] = set()

    def _add(kind: str, path: Path) -> None:
        try:
            resolved = path.resolve()
        except OSError:
            return
        if resolved in seen:
            return
        seen.add(resolved)
        found.append({"kind": kind, "path": path, "version": read_target_version(path, fallback_version)})

    if decky_home:
        decky_candidate = Path(decky_home) / "plugins" / "A8Power"
        if decky_candidate.is_dir() and (
            (decky_candidate / "main.py").is_file() or (decky_candidate / "package.json").is_file()
        ):
            _add("decky", decky_candidate)

    if (
        plugin_dir.is_dir()
        and plugin_dir.name == "A8Power"
        and plugin_dir.parent.name == "plugins"
        and (plugin_dir / "main.py").is_file()
    ):
        _add("decky", plugin_dir)

    desktop_candidates: list[Path] = []
    rec = session.read_install_record()
    if rec and isinstance(rec.get("desktop_dir"), str) and rec["desktop_dir"]:
        desktop_candidates.append(Path(rec["desktop_dir"]))
    user = session.resolve_desktop_user(decky_home)
    if user is not None:
        desktop_candidates.append(user[2] / ".local" / "share" / "a8power")

    for candidate in desktop_candidates:
        if candidate.is_dir() and (
            (candidate / "package.json").is_file()
            or (candidate / "bin" / session.DESKTOP_BIN_NAME).is_file()
            or (candidate / "py_modules").is_dir()
        ):
            _add("desktop", candidate)

    if plugin_dir.is_dir() and plugin_dir.name == "a8power":
        try:
            if plugin_dir.resolve() not in seen:
                _add("desktop", plugin_dir)
        except OSError:
            pass

    if not found:
        _add("decky", plugin_dir)
    return found


def effective_version_info(targets: list[dict], fallback: str) -> tuple[str, bool]:
    """Return (lowest_version_str, version_drift_bool) across discovered targets."""
    if not targets:
        return (fallback, False)
    parsed: list[tuple[tuple[int, ...], str]] = []
    for target in targets:
        raw = str(target.get("version") or fallback)
        try:
            parsed.append((parse_version(raw), raw))
        except ValueError:
            parsed.append((parse_version(fallback), fallback))
    parsed.sort(key=lambda item: item[0])
    min_ver = parsed[0][1]
    drift = len({item[0] for item in parsed}) > 1
    return (min_ver, drift)


def check(current_version: str, *, version_drift: bool = False) -> dict:
    raw = sysio.download(api_url(), timeout=15, max_bytes=MAX_JSON)
    release = json.loads(raw.decode("utf-8"))
    tag = str(release.get("tag_name") or "").strip()
    if not tag:
        raise UpdateError("Release response missing tag_name")
    latest = tag.lstrip("vV")
    release_url = release.get("html_url")
    notes = str(release.get("body") or "").strip() or None
    cmp_latest = parse_version(latest)
    cmp_current = parse_version(current_version)
    if cmp_latest < cmp_current or (cmp_latest == cmp_current and not version_drift):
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


def _prev_name(target_dir: Path) -> str:
    return ".A8Power.prev" if target_dir.name == "A8Power" else f".{target_dir.name}.prev"


def _stage_name(target_dir: Path) -> str:
    return ".A8Power.update-stage" if target_dir.name == "A8Power" else f".{target_dir.name}.update-stage"


def install(
    download_url: str,
    plugin_dir: Path,
    digest: str | None = None,
    *,
    targets: list[Path] | None = None,
) -> None:
    if not allowed_download_url(download_url):
        raise UpdateError(f"Refusing untrusted download URL: {download_url}")

    target_dirs = [p for p in (targets if targets is not None else [plugin_dir]) if p.exists()]
    if not target_dirs:
        raise UpdateError("No existing install target to update")

    try:
        data = sysio.download(download_url, timeout=60, max_bytes=MAX_ZIP)
    except Exception as exc:
        raise UpdateError(f"Download failed: {exc}") from exc

    if digest:
        expected = digest.split(":", 1)[1] if digest.startswith("sha256:") else digest
        actual = hashlib.sha256(data).hexdigest()
        if actual.lower() != expected.lower():
            raise UpdateError("Download failed the SHA-256 check, nothing was installed")

    staged: list[tuple[Path, Path, Path, Path]] = []
    try:
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                _validate_zip(zf)
                for target_dir in target_dirs:
                    stage = target_dir.parent / _stage_name(target_dir)
                    shutil.rmtree(stage, ignore_errors=True)
                    stage.mkdir(parents=True, exist_ok=True)
                    try:
                        zf.extractall(stage)
                    except Exception as exc:
                        raise UpdateError(f"Extraction failed: {exc}") from exc
                    extracted = stage / "A8Power"
                    if not (extracted / "main.py").is_file() or not (extracted / "py_modules").is_dir():
                        raise UpdateError("Extracted archive is incomplete")
                    bin_dir = extracted / "bin"
                    if bin_dir.is_dir():
                        for entry in bin_dir.iterdir():
                            if entry.is_file():
                                entry.chmod(0o755)
                    prev = target_dir.parent / _prev_name(target_dir)
                    staged.append((target_dir, stage, extracted, prev))
        except zipfile.BadZipFile as exc:
            raise UpdateError(f"Invalid zip archive: {exc}") from exc

        swapped: list[tuple[Path, Path]] = []
        try:
            for target_dir, _stage, extracted, prev in staged:
                if prev.exists():
                    shutil.rmtree(prev)
                os.rename(target_dir, prev)
                try:
                    os.rename(extracted, target_dir)
                except Exception as exc:
                    if prev.exists() and not target_dir.exists():
                        os.rename(prev, target_dir)
                    raise UpdateError(f"Could not swap plugin directory: {exc}") from exc
                swapped.append((target_dir, prev))
        except Exception as exc:
            for target_dir, prev in reversed(swapped):
                if target_dir.exists():
                    shutil.rmtree(target_dir, ignore_errors=True)
                if prev.exists() and not target_dir.exists():
                    os.rename(prev, target_dir)
            if isinstance(exc, UpdateError):
                raise
            raise UpdateError(f"Could not swap plugin directory: {exc}") from exc
    finally:
        for _target_dir, stage, _extracted, _prev in staged:
            shutil.rmtree(stage, ignore_errors=True)


def notify_updated_services(targets: list[dict], decky_home: str = "") -> None:
    """Signal running a8power-desktop to reload after a desktop target swap (never kills self)."""
    if not any(t.get("kind") == "desktop" for t in targets):
        return
    user = session.resolve_desktop_user(decky_home)
    if user is None:
        return
    session._terminate_overlay(user[0])


def clean_up_previous(plugin_dir: Path) -> None:
    for name in (".A8Power.prev", ".A8Power.update-stage", _prev_name(plugin_dir), _stage_name(plugin_dir)):
        target = plugin_dir.parent / name
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)


def restart_decky() -> None:
    sysio.spawn_detached(["sh", "-c", "sleep 0.5 && systemctl restart plugin_loader"])
