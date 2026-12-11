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
