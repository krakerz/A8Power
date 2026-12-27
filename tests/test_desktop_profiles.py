from pathlib import Path

from a8power import session
from a8power.manager import Controller


def _proc_entry(proc_root: Path, pid: int, comm: str, cmdline: list[str] | None = None) -> None:
    d = proc_root / str(pid)
    d.mkdir(parents=True, exist_ok=True)
    (d / "comm").write_text(comm + "\n", encoding="utf-8")
    if cmdline is not None:
        (d / "cmdline").write_bytes(b"\x00".join(s.encode("utf-8") for s in cmdline) + b"\x00")


def test_session_mode_detection(monkeypatch, tmp_path):
    monkeypatch.delenv("A8POWER_SESSION_MODE", raising=False)
    proc = tmp_path / "proc"
    proc.mkdir()

    # Empty /proc -> desktop
    assert session.is_steam_gamemode(proc) is False

    # Nested gamescope inside KDE Desktop stays desktop
    _proc_entry(proc, 100, "kwin_wayland", ["/usr/bin/kwin_wayland"])
    _proc_entry(proc, 101, "gamescope", ["gamescope", "-W", "1280", "-H", "720"])
    assert session.is_steam_gamemode(proc) is False

    # gamescope with --steam -> game mode even if desktop shell exists
    _proc_entry(proc, 102, "gamescope", ["gamescope", "--steam", "-w", "1280"])
    assert session.is_steam_gamemode(proc) is True

    # gamescope-session -> game mode
    proc2 = tmp_path / "proc2"
    proc2.mkdir()
    _proc_entry(proc2, 200, "gamescope-session", ["/usr/bin/gamescope-session"])
    assert session.is_steam_gamemode(proc2) is True

    # Bare gamescope with no desktop shell -> game mode
    proc3 = tmp_path / "proc3"
    proc3.mkdir()
    _proc_entry(proc3, 300, "gamescope-wl", ["gamescope-wl", "-w", "1920"])
    assert session.is_steam_gamemode(proc3) is True


def test_running_process_names_and_proton_exe_matching(tmp_path):
    proc = tmp_path / "proc"
    proc.mkdir()
    _proc_entry(
        proc,
        500,
        "wine64-preloade",
        ["wine", r"C:\Games\EldenRing\Game\eldenring.exe", "--fullscreen", "-dx12"],
    )
    _proc_entry(proc, 501, "blender", ["/usr/bin/blender"])

    running = session.running_process_names(proc)
    assert "eldenring.exe" in running
    assert "blender" in running
    assert "--fullscreen" not in running

    presets = {
        "default": {"process_names": ["blender"]},
        "gaming": {"process_names": ["eldenring.exe"]},
    }
    assert session.match_preset(presets, running) == ("gaming", "eldenring.exe")
    assert session.match_preset(presets, {"blender"}) == ("default", "blender")
    assert session.match_preset(presets, {"firefox"}) == (None, None)


def test_namespace_isolation_and_auto_revert(dev, monkeypatch, tmp_path):
    monkeypatch.delenv("A8POWER_SESSION_MODE", raising=False)
    monkeypatch.setenv("A8POWER_STATE_DIR", str(tmp_path / "state"))
    proc = tmp_path / "proc"
    proc.mkdir()
    _proc_entry(proc, 100, "kwin_wayland", ["/usr/bin/kwin_wayland"])

    ctrl = Controller(str(tmp_path / "s"), str(tmp_path / "r"), str(tmp_path / "h"), plugin_dir=tmp_path / "plugin")
    ctrl._proc_root = proc
    ctrl.startup()

    # Desktop mode uses desktop_profiles, leaving Game Mode profiles untouched
    assert ctrl.get_state()["session_mode"] == "desktop"
    res = ctrl.set_mode("eco")
    assert res["ok"] is True
    assert ctrl.s.get("profiles")["default"]["mode"] is None
    assert ctrl.s.get("desktop_profiles")["presets"]["default"]["mode"] == "eco"

    # Create a custom preset matching a Proton exe
    created = ctrl.save_desktop_preset(None, "Elden Ring", hue=4, process_names=[r"C:\Games\eldenring.exe"])
    assert created["ok"] is True
    key = created["preset_key"]
    assert key == "elden-ring"
    ctrl.set_mode("performance")
    ctrl.select_desktop_preset("default")
    assert ctrl.get_state()["desktop_profiles"]["effective"] == "default"

    # Launch process -> tick switches effective preset automatically
    _proc_entry(proc, 900, "eldenring.exe", [r"C:\Games\eldenring.exe"])
    ctrl.tick()
    dp = ctrl.get_state()["desktop_profiles"]
    assert dp["effective"] == key
    assert dp["matched_process"] == "eldenring.exe"

    # Exit process -> tick reverts to active preset
    for f in (proc / "900").iterdir():
        f.unlink()
    (proc / "900").rmdir()
    ctrl.tick()
    dp = ctrl.get_state()["desktop_profiles"]
    assert dp["effective"] == "default"
    assert dp["matched_process"] is None

    # Default cannot be deleted; custom preset can be deleted
    assert ctrl.delete_desktop_preset("default")["ok"] is False
    assert ctrl.delete_desktop_preset(key)["ok"] is True
    assert key not in ctrl.s.get("desktop_profiles")["presets"]


def test_is_steam_running(tmp_path):
    proc = tmp_path / "proc"
    proc.mkdir()
    assert session.is_steam_running(proc) is False

    _proc_entry(proc, 100, "steamwebhelper", ["/usr/bin/steamwebhelper"])
    _proc_entry(proc, 101, "Steam", ["/usr/bin/Steam"])
    assert session.is_steam_running(proc) is False

    _proc_entry(proc, 102, "steam", ["/usr/bin/steam"])
    assert session.is_steam_running(proc) is True


def test_input_profile_switch_and_steam_restore(dev, monkeypatch, tmp_path):
    from a8power import inputplumber, sysio

    monkeypatch.delenv("A8POWER_SESSION_MODE", raising=False)
    monkeypatch.setenv("A8POWER_STATE_DIR", str(tmp_path / "state"))
    proc = tmp_path / "proc"
    proc.mkdir()
    _proc_entry(proc, 100, "kwin_wayland", ["/usr/bin/kwin_wayland"])

    default_profile = "/usr/share/inputplumber/profiles/default.yaml"
    mouse_profile = "/usr/share/inputplumber/profiles/mouse_keyboard_wasd.yaml"
    current_profile = {"path": default_profile}
    calls: list[list[str]] = []

    def fake_exists(path: str) -> bool:
        return path in (
            "/usr/bin/inputplumber",
            default_profile,
            mouse_profile,
        )

    def fake_run(cmd: list[str], timeout: float = 5.0):
        calls.append(cmd)
        if cmd[:4] == ["busctl", "--system", "get-property", inputplumber.BUS] and cmd[-1] == "ProfilePath":
            return 0, f's "{current_profile["path"]}"\n', ""
        if cmd[:4] == ["busctl", "--system", "call", inputplumber.BUS] and "LoadProfilePath" in cmd:
            current_profile["path"] = cmd[-1]
            return 0, "", ""
        return 0, "", ""

    monkeypatch.setattr(sysio, "exists", fake_exists)
    monkeypatch.setattr(sysio, "run", fake_run)

    ctrl = Controller(str(tmp_path / "s"), str(tmp_path / "r"), str(tmp_path / "h"), plugin_dir=tmp_path / "plugin")
    ctrl._proc_root = proc
    ctrl.startup()

    # Allowed when Steam is closed
    res = ctrl.set_controller_profile("mouse")
    assert res["ok"] is True
    assert any("LoadProfilePath" in c and c[-1] == mouse_profile for c in calls)
    assert ctrl._custom_input_profile_active is True
    ip_state = ctrl.get_state()["controller"]["input_profile"]
    assert ip_state == {
        "available": True,
        "current": "mouse",
        "profiles": ["gamepad", "mouse"],
        "steam_running": False,
    }

    # Refused when Steam is running
    _proc_entry(proc, 200, "steam", ["/usr/bin/steam"])
    refused = ctrl.set_controller_profile("mouse")
    assert refused["ok"] is False
    assert "Steam" in refused["error"]

    # Tick while Steam runs restores gamepad profile automatically
    ctrl.tick()
    assert current_profile["path"] == default_profile
    assert any("LoadProfilePath" in c and c[-1] == default_profile for c in calls)
    assert ctrl._custom_input_profile_active is False

    # Refused in Game Mode even without a process named 'steam'
    for f in (proc / "200").iterdir():
        f.unlink()
    (proc / "200").rmdir()
    _proc_entry(proc, 300, "gamescope-session", ["/usr/bin/gamescope-session"])
    refused_gm = ctrl.set_controller_profile("mouse")
    assert refused_gm["ok"] is False
    assert "Steam" in refused_gm["error"]


def test_ensure_bin_executable_and_wayland_display_detection(tmp_path):
    from a8power import session

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    overlay = bin_dir / "a8power-desktop"
    overlay.write_text("#!/bin/sh\n", encoding="utf-8")
    overlay.chmod(0o644)

    session.ensure_bin_executable(tmp_path)
    assert (overlay.stat().st_mode & 0o777) == 0o755

    rt = tmp_path / "runtime"
    rt.mkdir()
    (rt / "wayland-1.lock").write_text("", encoding="utf-8")
    assert session._detect_wayland_display(rt) is None
    (rt / "wayland-1").write_text("", encoding="utf-8")
    assert session._detect_wayland_display(rt) == "wayland-1"
    (rt / "wayland-0").write_text("", encoding="utf-8")
    assert session._detect_wayland_display(rt) == "wayland-0"
