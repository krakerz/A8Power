import hashlib
import io
import json
import os
import zipfile

import pytest

from a8power import sysio, updater
from a8power.manager import Controller


def _make_zip(entries: dict[str, bytes], symlinks: list[str] | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
        for link in symlinks or []:
            info = zipfile.ZipInfo(link)
            info.create_system = 3
            info.external_attr = (0o120777 << 16)
            zf.writestr(info, "/etc/passwd")
    return buf.getvalue()


def _valid_plugin_zip() -> bytes:
    return _make_zip(
        {
            "A8Power/main.py": b"# main v0.5.0\n",
            "A8Power/plugin.json": b'{"name": "A8Power"}\n',
            "A8Power/package.json": b'{"version": "0.5.0"}\n',
            "A8Power/dist/index.js": b"// built\n",
            "A8Power/py_modules/a8power/__init__.py": b"",
            "A8Power/bin/vrr-undo.sh": b"#!/bin/sh\n",
        }
    )


def _setup_plugin_dir(tmp_path):
    parent = tmp_path / "plugins"
    pdir = parent / "A8Power"
    pdir.mkdir(parents=True)
    (pdir / "main.py").write_text("# old main\n")
    (pdir / "package.json").write_text('{"version": "0.4.0"}\n')
    return pdir


def test_parse_version_numeric():
    assert updater.parse_version("v0.10.0") > updater.parse_version("0.9.9")
    assert updater.parse_version("0.5.0-rc1") == (0, 5, 0)
    assert updater.parse_version("v0.4.0") == (0, 4, 0)


def test_check_same_or_older_returns_no_update(monkeypatch):
    payload = json.dumps(
        {
            "tag_name": "v0.4.0",
            "html_url": "https://github.com/krakerz/A8Power/releases/tag/v0.4.0",
            "assets": [
                {
                    "name": "A8Power-0.4.0.zip",
                    "browser_download_url": "https://github.com/krakerz/A8Power/releases/download/v0.4.0/A8Power-0.4.0.zip",
                }
            ],
        }
    ).encode()
    monkeypatch.setattr(sysio, "download", lambda url, timeout=15, max_bytes=None: payload)
    res = updater.check("0.4.0")
    assert res["available"] is False
    assert res["latest"] == "0.4.0"


def test_url_pinning_rejects_foreign_host(monkeypatch, tmp_path):
    monkeypatch.delenv("A8POWER_UPDATE_URL", raising=False)
    pdir = _setup_plugin_dir(tmp_path)
    with pytest.raises(updater.UpdateError, match="untrusted"):
        updater.install("https://evil.example.com/A8Power-0.5.0.zip", pdir)

    payload = json.dumps(
        {
            "tag_name": "v0.5.0",
            "assets": [
                {
                    "name": "A8Power-0.5.0.zip",
                    "browser_download_url": "https://evil.example.com/A8Power-0.5.0.zip",
                }
            ],
        }
    ).encode()
    monkeypatch.setattr(sysio, "download", lambda url, timeout=15, max_bytes=None: payload)
    with pytest.raises(updater.UpdateError, match="untrusted"):
        updater.check("0.4.0")


def test_sha256_mismatch_aborts_without_touching_install(monkeypatch, tmp_path):
    pdir = _setup_plugin_dir(tmp_path)
    zbytes = _valid_plugin_zip()
    monkeypatch.setattr(sysio, "download", lambda url, timeout=60, max_bytes=None: zbytes)

    url = "https://github.com/krakerz/A8Power/releases/download/v0.5.0/A8Power-0.5.0.zip"
    with pytest.raises(updater.UpdateError, match="SHA-256"):
        updater.install(url, pdir, digest="sha256:" + ("0" * 64))
    assert (pdir / "main.py").read_text() == "# old main\n"
    assert not (pdir.parent / ".A8Power.prev").exists()


@pytest.mark.parametrize(
    "zbytes",
    [
        _make_zip({"A8Power/../evil.txt": b"x"}),
        _make_zip({"/etc/passwd": b"x"}),
        _make_zip(
            {
                "A8Power/main.py": b"x",
                "A8Power/plugin.json": b"x",
                "A8Power/package.json": b"x",
                "A8Power/dist/index.js": b"x",
                "A8Power/py_modules/a.py": b"x",
            },
            symlinks=["A8Power/link"],
        ),
        _make_zip({"A8Power/plugin.json": b"x", "A8Power/package.json": b"x"}),
    ],
)
def test_unsafe_or_incomplete_zip_rejected(monkeypatch, tmp_path, zbytes):
    pdir = _setup_plugin_dir(tmp_path)
    monkeypatch.setattr(sysio, "download", lambda url, timeout=60, max_bytes=None: zbytes)
    url = "https://github.com/krakerz/A8Power/releases/download/v0.5.0/A8Power-0.5.0.zip"
    with pytest.raises(updater.UpdateError):
        updater.install(url, pdir)
    assert (pdir / "main.py").read_text() == "# old main\n"


def test_successful_update_and_cleanup(monkeypatch, tmp_path):
    pdir = _setup_plugin_dir(tmp_path)
    zbytes = _valid_plugin_zip()
    digest = "sha256:" + hashlib.sha256(zbytes).hexdigest()
    monkeypatch.setattr(sysio, "download", lambda url, timeout=60, max_bytes=None: zbytes)

    url = "https://github.com/krakerz/A8Power/releases/download/v0.5.0/A8Power-0.5.0.zip"
    updater.install(url, pdir, digest=digest)

    assert (pdir / "main.py").read_text() == "# main v0.5.0\n"
    assert (pdir.parent / ".A8Power.prev" / "main.py").read_text() == "# old main\n"
    assert not (pdir.parent / ".A8Power.update-stage").exists()
    assert (pdir / "bin" / "vrr-undo.sh").stat().st_mode & 0o111 == 0o111

    updater.clean_up_previous(pdir)
    assert not (pdir.parent / ".A8Power.prev").exists()


def test_rollback_restores_original_on_swap_error(monkeypatch, tmp_path):
    pdir = _setup_plugin_dir(tmp_path)
    zbytes = _valid_plugin_zip()
    monkeypatch.setattr(sysio, "download", lambda url, timeout=60, max_bytes=None: zbytes)

    real_rename = os.rename
    calls = {"n": 0}

    def flaky_rename(src, dst):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("EXDEV simulated")
        return real_rename(src, dst)

    monkeypatch.setattr(os, "rename", flaky_rename)
    url = "https://github.com/krakerz/A8Power/releases/download/v0.5.0/A8Power-0.5.0.zip"
    with pytest.raises(updater.UpdateError, match="swap"):
        updater.install(url, pdir)

    assert (pdir / "main.py").read_text() == "# old main\n"
    assert not (pdir.parent / ".A8Power.prev").exists()
    assert not (pdir.parent / ".A8Power.update-stage").exists()


def test_manager_update_flow_and_restart(dev, monkeypatch, tmp_path):
    pdir = _setup_plugin_dir(tmp_path)
    zbytes = _valid_plugin_zip()
    digest = "sha256:" + hashlib.sha256(zbytes).hexdigest()
    dl_url = "https://github.com/krakerz/A8Power/releases/download/v0.5.0/A8Power-0.5.0.zip"
    api_payload = json.dumps(
        {
            "tag_name": "v0.5.0",
            "html_url": "https://github.com/krakerz/A8Power/releases/tag/v0.5.0",
            "assets": [
                {
                    "name": "A8Power-0.5.0.zip",
                    "browser_download_url": dl_url,
                    "digest": digest,
                }
            ],
        }
    ).encode()

    def fake_download(url, timeout=60, max_bytes=None):
        if url == dl_url:
            return zbytes
        return api_payload

    spawned = []
    monkeypatch.setattr(sysio, "download", fake_download)
    monkeypatch.setattr(sysio, "spawn_detached", lambda cmd: spawned.append(cmd))

    ctrl = Controller(str(tmp_path / "s"), str(tmp_path / "r"), str(tmp_path / "h"), plugin_dir=pdir, version="0.4.0")
    chk = ctrl.check_update()
    assert chk["ok"] is True
    assert chk["state"]["update"]["available"] is True
    assert chk["state"]["update"]["latest"] == "0.5.0"

    app = ctrl.apply_update()
    assert app["ok"] is True
    assert app["state"]["update"]["installed_version"] == "0.5.0"
    assert app["state"]["update"]["available"] is False
    assert (pdir / "main.py").read_text() == "# main v0.5.0\n"

    rst = ctrl.restart_decky()
    assert rst["ok"] is True
    assert spawned == [["sh", "-c", "sleep 0.5 && systemctl restart plugin_loader"]]


def test_check_extracts_release_notes(monkeypatch):
    payload_same = json.dumps(
        {
            "tag_name": "v0.4.0",
            "html_url": "https://github.com/krakerz/A8Power/releases/tag/v0.4.0",
            "body": "  ### Fixed\n- Bug fix  \n",
            "assets": [],
        }
    ).encode()
    monkeypatch.setattr(sysio, "download", lambda url, timeout=15, max_bytes=None: payload_same)
    res = updater.check("0.4.0")
    assert res["available"] is False
    assert res["release_notes"] == "### Fixed\n- Bug fix"

    payload_missing_asset = json.dumps(
        {
            "tag_name": "v0.5.0",
            "body": "Notes for 0.5.0",
            "assets": [],
        }
    ).encode()
    monkeypatch.setattr(sysio, "download", lambda url, timeout=15, max_bytes=None: payload_missing_asset)
    res_no_asset = updater.check("0.4.0")
    assert res_no_asset["available"] is False
    assert res_no_asset["release_notes"] == "Notes for 0.5.0"

    payload_new = json.dumps(
        {
            "tag_name": "v0.5.0",
            "body": "",
            "assets": [
                {
                    "name": "A8Power-0.5.0.zip",
                    "browser_download_url": "https://github.com/krakerz/A8Power/releases/download/v0.5.0/A8Power-0.5.0.zip",
                }
            ],
        }
    ).encode()
    monkeypatch.setattr(sysio, "download", lambda url, timeout=15, max_bytes=None: payload_new)
    res_new = updater.check("0.4.0")
    assert res_new["available"] is True
    assert res_new["release_notes"] is None


def test_local_changelog_parsing(tmp_path):
    assert updater.local_changelog(tmp_path) == (None, None)

    (tmp_path / "CHANGELOG.md").write_text("# Changelog\n\n## [Unreleased]\n\n", encoding="utf-8")
    assert updater.local_changelog(tmp_path) == (None, None)

    (tmp_path / "CHANGELOG.md").write_text(
        "# Changelog\n\n"
        "## [Unreleased]\n\n"
        "## [1.0.0] — 2026-12-14\n\n"
        "### Added\n"
        "- Changelog viewer.\n\n"
        "## [0.7.0] — 2026-12-11\n\n"
        "- Older entry.\n",
        encoding="utf-8",
    )
    ver, body = updater.local_changelog(tmp_path)
    assert ver == "1.0.0"
    assert body == "### Added\n- Changelog viewer."


def test_manager_state_release_notes_fallback_and_remote(dev, monkeypatch, tmp_path):
    pdir = _setup_plugin_dir(tmp_path)
    (pdir / "CHANGELOG.md").write_text(
        "## [Unreleased]\n\n## [0.4.0] — 2026-12-10\n\n- Local release note.\n",
        encoding="utf-8",
    )
    ctrl = Controller(str(tmp_path / "s"), str(tmp_path / "r"), str(tmp_path / "h"), plugin_dir=pdir, version="0.4.0")
    initial = ctrl._state()["update"]
    assert initial["release_notes"] == "- Local release note."
    assert initial["release_notes_version"] == "0.4.0"

    api_payload = json.dumps(
        {
            "tag_name": "v0.5.0",
            "html_url": "https://github.com/krakerz/A8Power/releases/tag/v0.5.0",
            "body": "### Added\n- Remote release note.",
            "assets": [
                {
                    "name": "A8Power-0.5.0.zip",
                    "browser_download_url": "https://github.com/krakerz/A8Power/releases/download/v0.5.0/A8Power-0.5.0.zip",
                }
            ],
        }
    ).encode()
    monkeypatch.setattr(sysio, "download", lambda url, timeout=60, max_bytes=None: api_payload)
    chk = ctrl.check_update()
    assert chk["ok"] is True
    assert chk["state"]["update"]["release_notes"] == "### Added\n- Remote release note."
    assert chk["state"]["update"]["release_notes_version"] == "0.5.0"


def _setup_desktop_dir(tmp_path, version: str = "1.1.0", state_dir=None):
    ddir = tmp_path / "home" / ".local" / "share" / "a8power"
    ddir.mkdir(parents=True, exist_ok=True)
    (ddir / "main.py").write_text(f"# desktop v{version}\n")
    (ddir / "package.json").write_text(json.dumps({"version": version}))
    (ddir / "py_modules").mkdir(exist_ok=True)
    if state_dir is not None:
        state_dir.mkdir(parents=True, exist_ok=True)
        (state_dir / "install.json").write_text(
            json.dumps({"mode": "standalone", "desktop_dir": str(ddir), "user": "deck", "uid": 1000, "home": str(tmp_path / "home")})
        )
    return ddir


def test_discover_targets_decky_only_and_desktop_only(monkeypatch, tmp_path):
    state_dir = tmp_path / "state"
    monkeypatch.setenv("A8POWER_STATE_DIR", str(state_dir))
    decky_home = tmp_path / "homebrew"
    pdir = decky_home / "plugins" / "A8Power"
    pdir.mkdir(parents=True)
    (pdir / "main.py").write_text("# decky\n")
    (pdir / "package.json").write_text('{"version": "1.0.1"}')

    # Decky-only: desktop dir does not exist and is not created
    targets = updater.discover_targets(pdir, str(decky_home), "1.0.1")
    assert [t["kind"] for t in targets] == ["decky"]
    assert not (tmp_path / "home" / ".local" / "share" / "a8power").exists()

    # Desktop-only: decky dir absent and not created
    ddir = _setup_desktop_dir(tmp_path, version="1.1.0", state_dir=state_dir)
    empty_decky = tmp_path / "no-decky"
    targets = updater.discover_targets(ddir, str(empty_decky), "1.1.0")
    assert [t["kind"] for t in targets] == ["desktop"]
    assert not empty_decky.exists()


def test_desktop_first_then_older_decky_drift_and_sync(monkeypatch, tmp_path):
    state_dir = tmp_path / "state"
    monkeypatch.setenv("A8POWER_STATE_DIR", str(state_dir))
    ddir = _setup_desktop_dir(tmp_path, version="1.1.0", state_dir=state_dir)
    decky_home = tmp_path / "homebrew"
    pdir = decky_home / "plugins" / "A8Power"
    pdir.mkdir(parents=True)
    (pdir / "main.py").write_text("# decky v1.0.1\n")
    (pdir / "package.json").write_text('{"version": "1.0.1"}')

    targets = updater.discover_targets(ddir, str(decky_home), "1.1.0")
    assert sorted(t["kind"] for t in targets) == ["decky", "desktop"]
    min_ver, drift = updater.effective_version_info(targets, "1.1.0")
    assert min_ver == "1.0.1"
    assert drift is True

    payload = json.dumps(
        {
            "tag_name": "v1.1.0",
            "assets": [
                {
                    "name": "A8Power-1.1.0.zip",
                    "browser_download_url": "https://github.com/krakerz/A8Power/releases/download/v1.1.0/A8Power-1.1.0.zip",
                }
            ],
        }
    ).encode()
    monkeypatch.setattr(sysio, "download", lambda url, timeout=15, max_bytes=None: payload)
    res = updater.check(min_ver, version_drift=drift)
    assert res["available"] is True

    # Equal version with drift=True still flags available for re-sync
    res_eq = updater.check("1.1.0", version_drift=True)
    assert res_eq["available"] is True
    assert updater.check("1.1.0", version_drift=False)["available"] is False

    # Install updates both targets atomically
    zbytes = _valid_plugin_zip()
    monkeypatch.setattr(sysio, "download", lambda url, timeout=60, max_bytes=None: zbytes)
    url = "https://github.com/krakerz/A8Power/releases/download/v0.5.0/A8Power-0.5.0.zip"
    updater.install(url, ddir, targets=[t["path"] for t in targets])
    assert (pdir / "main.py").read_text() == "# main v0.5.0\n"
    assert (ddir / "main.py").read_text() == "# main v0.5.0\n"


def test_multi_target_rollback_when_second_swap_fails(monkeypatch, tmp_path):
    pdir = _setup_plugin_dir(tmp_path)
    ddir = _setup_desktop_dir(tmp_path, version="0.4.0")
    zbytes = _valid_plugin_zip()
    monkeypatch.setattr(sysio, "download", lambda url, timeout=60, max_bytes=None: zbytes)

    real_rename = os.rename
    calls = {"n": 0}

    def flaky_rename(src, dst):
        calls["n"] += 1
        # Target 1 uses 2 renames (ok), target 2 fails on its 2nd rename (call #4)
        if calls["n"] == 4:
            raise OSError("EXDEV simulated on second target")
        return real_rename(src, dst)

    monkeypatch.setattr(os, "rename", flaky_rename)
    url = "https://github.com/krakerz/A8Power/releases/download/v0.5.0/A8Power-0.5.0.zip"
    with pytest.raises(updater.UpdateError, match="swap"):
        updater.install(url, pdir, targets=[pdir, ddir])

    assert (pdir / "main.py").read_text() == "# old main\n"
    assert (ddir / "main.py").read_text() == "# desktop v0.4.0\n"
    assert not (pdir.parent / ".A8Power.update-stage").exists()
    assert not (ddir.parent / ".a8power.update-stage").exists()
