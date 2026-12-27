import os
import stat
from pathlib import Path

from a8power import input_profiles, inputplumber, session, sysio
from a8power.manager import Controller


def _proc_entry(proc_root: Path, pid: int, comm: str, cmdline: list[str] | None = None) -> None:
    d = proc_root / str(pid)
    d.mkdir(parents=True, exist_ok=True)
    (d / "comm").write_text(comm + "\n", encoding="utf-8")
    if cmdline is not None:
        (d / "cmdline").write_bytes(b"\x00".join(s.encode("utf-8") for s in cmdline) + b"\x00")


def _rm_proc_entry(proc_root: Path, pid: int) -> None:
    d = proc_root / str(pid)
    for f in d.iterdir():
        f.unlink()
    d.rmdir()


class _FakeIP:
    def __init__(self, tmp_path: Path):
        self.loaded_paths: list[str] = []
        self.loaded_contents: list[str] = []
        self.calls: list[list[str]] = []
        self.targets = {
            "/org/shadowblip/InputPlumber/devices/target/gamepad0": "xbox-elite",
            "/org/shadowblip/InputPlumber/devices/target/keyboard0": "keyboard",
            "/org/shadowblip/InputPlumber/devices/target/mouse0": "mouse",
        }
        self.tmp_path = tmp_path

    def exists(self, path: str) -> bool:
        if path in ("/usr/bin/inputplumber", inputplumber.DEFAULT_PROFILE_PATH):
            return True
        return Path(path).exists()

    def run(self, cmd: list[str], timeout: float = 5.0):
        self.calls.append(list(cmd))
        if cmd[0] != "busctl" or inputplumber.BUS not in cmd:
            return 0, "", ""
        if cmd[2] == "get-property":
            path = cmd[4]
            prop = cmd[6]
            if path == inputplumber.COMPOSITE_PATH and prop == "TargetDevices":
                paths = list(self.targets.keys())
                return 0, f'as {len(paths)} {" ".join(repr(p).replace(chr(39), chr(34)) for p in paths)}\n', ""
            if prop == "DeviceType" and path in self.targets:
                return 0, f's "{self.targets[path]}"\n', ""
            if prop == "ProfilePath":
                cur = self.loaded_paths[-1] if self.loaded_paths else inputplumber.DEFAULT_PROFILE_PATH
                return 0, f's "{cur}"\n', ""
        if cmd[2] == "call" and "LoadProfilePath" in cmd:
            path = cmd[-1]
            self.loaded_paths.append(path)
            if Path(path).is_file():
                self.loaded_contents.append(Path(path).read_text(encoding="utf-8"))
            else:
                self.loaded_contents.append("")
            return 0, "", ""
        return 0, "", ""


def _make_ctrl(dev, monkeypatch, tmp_path: Path):
    monkeypatch.delenv("A8POWER_SESSION_MODE", raising=False)
    monkeypatch.setenv("A8POWER_STATE_DIR", str(tmp_path / "state"))
    proc = tmp_path / "proc"
    proc.mkdir()
    _proc_entry(proc, 100, "kwin_wayland", ["/usr/bin/kwin_wayland"])

    fake = _FakeIP(tmp_path)
    orig_exists = sysio.exists
    orig_run = dev.run

    def combined_exists(path: str) -> bool:
        if path in ("/usr/bin/inputplumber", inputplumber.DEFAULT_PROFILE_PATH):
            return True
        if str(path).startswith(str(tmp_path)):
            return Path(path).exists()
        return orig_exists(path)

    def combined_run(cmd: list[str], timeout: float = 5.0):
        if len(cmd) >= 4 and cmd[0] == "busctl" and inputplumber.BUS in cmd:
            return fake.run(cmd, timeout)
        return orig_run(cmd, timeout)

    monkeypatch.setattr(sysio, "exists", combined_exists)
    monkeypatch.setattr(sysio, "run", combined_run)

    ctrl = Controller(str(tmp_path / "s"), str(tmp_path / "r"), str(tmp_path / "h"), plugin_dir=tmp_path / "plugin")
    ctrl._proc_root = proc
    return ctrl, fake, proc


def test_render_profile_yaml_required_and_mappings():
    prof = input_profiles.builtin_mouse()
    prof["left_stick"] = "wasd"
    prof["right_stick"] = "mouse"
    prof["mouse_sensitivity"] = 1300
    prof["buttons"]["m1"] = "browser_back"
    prof["buttons"]["m2"] = "next_tab"
    prof["buttons"]["b"] = "disabled"
    prof["buttons"]["lt"] = "mouse_right"

    text = input_profiles.render_profile_yaml(prof)
    assert "version: 1" in text
    assert "kind: DeviceProfile" in text
    # Guide, QuickAccess and QuickAccess2 are always emitted.
    assert "dbus: \"ui_guide\"" in text
    assert "dbus: \"ui_quick\"" in text
    assert "button: \"QuickAccess2\"" in text
    # Mouse motion speed
    assert "speed_pps: 1300" in text
    # WASD left stick
    assert "name: \"LeftStick\"" in text
    assert "keyboard: \"KeyW\"" in text
    assert "deadzone: 0.3" in text
    # Trigger with deadzone 0.2
    assert "name: \"LeftTrigger\"" in text
    assert "deadzone: 0.2" in text
    # Paddles and chords (Alt+Left, Ctrl+Tab)
    assert "button: \"RightPaddle1\"" in text
    assert "keyboard: \"KeyLeftAlt\"" in text
    assert "keyboard: \"KeyLeft\"" in text
    assert "button: \"LeftPaddle1\"" in text
    assert "keyboard: \"KeyLeftCtrl\"" in text
    assert "keyboard: \"KeyTab\"" in text
    # Disabled slot swallows event
    assert "target_events: []" in text

    # Scroll mode on right stick
    scroll_prof = input_profiles.builtin_default()
    scroll_prof["right_stick"] = "scroll"
    scroll_yaml = input_profiles.render_profile_yaml(scroll_prof)
    assert "deadzone: 0.35" in scroll_yaml
    assert "button: \"WheelUp\"" in scroll_yaml
    assert "button: \"WheelDown\"" in scroll_yaml


def test_write_profile_yaml_permissions(tmp_path):
    prof = input_profiles.builtin_mouse()
    out = input_profiles.write_profile_yaml("my profile/1", prof, profile_dir=tmp_path / "profiles")
    assert out.is_file()
    assert out.name == "my-profile-1.yaml"
    assert stat.S_IMODE(out.stat().st_mode) == 0o644
    assert "version: 1" in out.read_text(encoding="utf-8")


def test_crud_clone_reset_delete_and_builtin_guard(dev, monkeypatch, tmp_path):
    ctrl, fake, _proc = _make_ctrl(dev, monkeypatch, tmp_path)

    # Built-ins present and undeletable
    st = ctrl.get_state()["desktop_controller_profiles"]
    assert st["active"] == "default"
    assert [p["key"] for p in st["profiles"]] == ["default", "mouse"]
    assert ctrl.delete_controller_profile("default")["ok"] is False
    assert ctrl.delete_controller_profile("mouse")["ok"] is False

    # Clone from mouse
    res = ctrl.save_controller_profile(None, "Opera Browser", process_names=["Opera"], base_key="mouse")
    assert res["ok"] is True
    key = res["profile_key"]
    assert key == "opera-browser"
    prof = next(p for p in res["state"]["desktop_controller_profiles"]["profiles"] if p["key"] == key)
    assert prof["builtin"] is False
    assert prof["process_names"] == ["opera"]
    assert prof["left_stick"] == "scroll"
    assert prof["right_stick"] == "mouse"
    assert prof["dpad"] == "arrows"
    assert prof["mouse_sensitivity"] == 1400
    assert prof["buttons"]["rt"] == "mouse_left"
    assert prof["buttons"]["lb"] == "key:KeyPageUp"
    assert prof["buttons"]["rb"] == "key:KeyPageDown"
    assert prof["buttons"]["l3"] == "osk"
    assert prof["buttons"]["r3"] == "screenshot"
    assert prof["buttons"]["m1"] == "browser_forward"
    assert prof["buttons"]["m2"] == "browser_back"

    # Update mapping
    assert ctrl.set_controller_mapping(key, "right_stick", "scroll")["ok"] is True
    assert ctrl.set_controller_mapping(key, "a", "enter")["ok"] is True
    assert ctrl.set_controller_mapping(key, "a", "nonexistent")["ok"] is False
    assert ctrl.set_controller_mapping(key, "bad_slot", "enter")["ok"] is False

    # Reset custom profile preserves name and process_names
    reset = ctrl.reset_controller_profile(key)
    assert reset["ok"] is True
    prof_after = next(p for p in reset["state"]["desktop_controller_profiles"]["profiles"] if p["key"] == key)
    assert prof_after["name"] == "Opera Browser"
    assert prof_after["process_names"] == ["opera"]
    assert prof_after["right_stick"] == "default"
    assert prof_after["buttons"]["rt"] == "default"

    # Reset built-in mouse restores defaults
    ctrl.set_controller_mapping("mouse", "right_stick", "scroll")
    ctrl.set_controller_mapping("mouse", "l3", "enter")
    ctrl.reset_controller_profile("mouse")
    mouse_prof = next(p for p in ctrl.get_state()["desktop_controller_profiles"]["profiles"] if p["key"] == "mouse")
    assert mouse_prof["left_stick"] == "scroll"
    assert mouse_prof["right_stick"] == "mouse"
    assert mouse_prof["dpad"] == "arrows"
    assert mouse_prof["mouse_sensitivity"] == 1400
    assert mouse_prof["buttons"]["a"] == "enter"
    assert mouse_prof["buttons"]["b"] == "esc"
    assert mouse_prof["buttons"]["x"] == "mouse_middle"
    assert mouse_prof["buttons"]["y"] == "space"
    assert mouse_prof["buttons"]["lb"] == "key:KeyPageUp"
    assert mouse_prof["buttons"]["rb"] == "key:KeyPageDown"
    assert mouse_prof["buttons"]["lt"] == "mouse_right"
    assert mouse_prof["buttons"]["rt"] == "mouse_left"
    assert mouse_prof["buttons"]["l3"] == "osk"
    assert mouse_prof["buttons"]["r3"] == "screenshot"
    assert mouse_prof["buttons"]["m1"] == "browser_forward"
    assert mouse_prof["buttons"]["m2"] == "browser_back"
    assert mouse_prof["buttons"]["start"] == "esc"
    assert mouse_prof["buttons"]["select"] == "tab"

    # Delete custom resets active back to default
    del_res = ctrl.delete_controller_profile(key)
    assert del_res["ok"] is True
    assert del_res["state"]["desktop_controller_profiles"]["active"] == "default"
    assert fake.loaded_paths[-1] == inputplumber.DEFAULT_PROFILE_PATH


def test_overlay_open_suspends_and_restores_custom_profile(dev, monkeypatch, tmp_path):
    ctrl, fake, _proc = _make_ctrl(dev, monkeypatch, tmp_path)

    sel = ctrl.select_controller_profile("mouse")
    assert sel["ok"] is True
    assert fake.loaded_paths[-1].endswith("mouse.yaml")

    # Opening overlay suspends custom profile and loads default.yaml
    op = ctrl.set_overlay_open(True)
    assert op["ok"] is True
    assert op["state"]["desktop_controller_profiles"]["overlay_open"] is True
    assert fake.loaded_paths[-1] == inputplumber.DEFAULT_PROFILE_PATH

    # Changing mapping while overlay is open keeps default.yaml active
    ctrl.set_controller_mapping("mouse", "right_stick", "mouse")
    ctrl.set_controller_mapping("mouse", "mouse_sensitivity", "1300")
    assert fake.loaded_paths[-1] == inputplumber.DEFAULT_PROFILE_PATH

    # Closing overlay applies the updated custom profile immediately
    cl = ctrl.set_overlay_open(False)
    assert cl["ok"] is True
    assert cl["state"]["desktop_controller_profiles"]["overlay_open"] is False
    assert fake.loaded_paths[-1].endswith("mouse.yaml")
    assert "speed_pps: 1300" in fake.loaded_contents[-1]


def test_overlay_open_does_not_reload_default_when_already_default(dev, monkeypatch, tmp_path):
    ctrl, fake, _proc = _make_ctrl(dev, monkeypatch, tmp_path)

    assert ctrl.select_controller_profile("mouse")["ok"] is True
    assert ctrl.set_overlay_open(True)["ok"] is True
    assert fake.loaded_paths[-1] == inputplumber.DEFAULT_PROFILE_PATH

    loads_before = len(fake.loaded_paths)
    assert ctrl.select_controller_profile("mouse")["ok"] is True
    assert ctrl.reset_controller_profile("mouse")["ok"] is True
    assert len(fake.loaded_paths) == loads_before


def test_steam_guard_and_auto_restore_on_launch(dev, monkeypatch, tmp_path):
    ctrl, fake, proc = _make_ctrl(dev, monkeypatch, tmp_path)

    assert ctrl.select_controller_profile("mouse")["ok"] is True
    assert fake.loaded_paths[-1].endswith("mouse.yaml")

    # Launch Steam -> select refused and tick restores default.yaml
    _proc_entry(proc, 200, "steam", ["/usr/bin/steam"])
    refused = ctrl.select_controller_profile("default")
    assert refused["ok"] is False
    assert "Steam" in refused["error"]

    ctrl.tick()
    assert fake.loaded_paths[-1] == inputplumber.DEFAULT_PROFILE_PATH
    st = ctrl.get_state()["desktop_controller_profiles"]
    assert st["steam_running"] is True
    assert st["auto_matched"] is None


def test_independent_per_app_auto_switch_power_and_controller(dev, monkeypatch, tmp_path):
    ctrl, fake, proc = _make_ctrl(dev, monkeypatch, tmp_path)
    ctrl.startup()

    # Create Desktop Power Preset A matching "opera"
    dp_res = ctrl.save_desktop_preset(None, "Opera Power", hue=2, process_names=["opera"])
    assert dp_res["ok"] is True
    power_key = dp_res["preset_key"]
    ctrl.select_desktop_preset("default")

    # Create Desktop Controller Profile B matching "opera"
    cp_res = ctrl.save_controller_profile(None, "Opera Controls", process_names=["opera"], base_key="mouse")
    assert cp_res["ok"] is True
    ctrl_key = cp_res["profile_key"]
    ctrl.select_controller_profile("default")
    assert fake.loaded_paths[-1] == inputplumber.DEFAULT_PROFILE_PATH

    # Launch opera -> both switch independently
    _proc_entry(proc, 777, "opera", ["/usr/bin/opera"])
    ctrl.tick()
    state = ctrl.get_state()
    assert state["desktop_profiles"]["effective"] == power_key
    assert state["desktop_profiles"]["matched_process"] == "opera"
    assert state["desktop_controller_profiles"]["effective"] == ctrl_key
    assert state["desktop_controller_profiles"]["auto_matched"] == ctrl_key
    assert state["desktop_controller_profiles"]["auto_process"] == "opera"
    assert fake.loaded_paths[-1].endswith(f"{ctrl_key}.yaml")

    # Exit opera -> both restore independently
    _rm_proc_entry(proc, 777)
    ctrl.tick()
    state2 = ctrl.get_state()
    assert state2["desktop_profiles"]["effective"] == "default"
    assert state2["desktop_controller_profiles"]["effective"] == "default"
    assert state2["desktop_controller_profiles"]["auto_matched"] is None
    assert fake.loaded_paths[-1] == inputplumber.DEFAULT_PROFILE_PATH


def test_paddle_keys_set_when_m1_or_m2_mapped(dev, monkeypatch, tmp_path):
    ctrl, fake, _proc = _make_ctrl(dev, monkeypatch, tmp_path)
    hid = "sys/bus/hid/devices/0003:0DB0:1901.0001"
    dev.put(f"{hid}/gamepad_mode", "xinput\n")
    dev.put(f"{hid}/button_m1", "KEY_G\n")
    dev.put(f"{hid}/button_m2", "KEY_F\n")
    dev.put(f"{hid}/button_mapping_options", "KEY_G KEY_F KEY_LEFTBRACE KEY_RIGHTBRACE\n")
    drv = dev.root / "sys/bus/hid/drivers/hid-msi"
    drv.mkdir(parents=True)
    os.symlink(drv, dev.root / hid / "driver")

    assert ctrl.select_controller_profile("mouse")["ok"] is True
    assert fake.loaded_paths[-1].endswith("mouse.yaml")
    assert dev.get(f"{hid}/button_m1") == "KEY_RIGHTBRACE"
    assert dev.get(f"{hid}/button_m2") == "KEY_LEFTBRACE"

    # Subsequent ticks must NOT overwrite m1/m2 back to DISABLED and must NOT reload mouse.yaml
    loads_before = len(fake.loaded_paths)
    ctrl.tick()
    ctrl.tick()
    assert dev.get(f"{hid}/button_m1") == "KEY_RIGHTBRACE"
    assert dev.get(f"{hid}/button_m2") == "KEY_LEFTBRACE"
    assert len(fake.loaded_paths) == loads_before


def test_tick_preserves_overlay_open_and_does_not_reload_unchanged_profile(dev, monkeypatch, tmp_path):
    ctrl, fake, _proc = _make_ctrl(dev, monkeypatch, tmp_path)
    assert ctrl.select_controller_profile("mouse")["ok"] is True
    loads_after_select = len(fake.loaded_paths)

    # Repeated ticks with no profile change should not spam LoadProfilePath
    ctrl.tick()
    ctrl.tick()
    assert len(fake.loaded_paths) == loads_after_select

    # Opening overlay suspends to default.yaml, and ticks while open must keep overlay_open=True
    assert ctrl.set_overlay_open(True)["ok"] is True
    assert fake.loaded_paths[-1] == inputplumber.DEFAULT_PROFILE_PATH
    loads_while_open = len(fake.loaded_paths)
    ctrl.tick()
    ctrl.tick()
    assert ctrl.get_state()["desktop_controller_profiles"]["overlay_open"] is True
    assert fake.loaded_paths[-1] == inputplumber.DEFAULT_PROFILE_PATH
    assert len(fake.loaded_paths) == loads_while_open


def test_legacy_mouse_preset_migration_and_clamping(dev, monkeypatch, tmp_path):
    for legacy, expected in (("mouse_slow", 450), ("mouse_medium", 800), ("mouse_fast", 1300)):
        prof = input_profiles._normalize_profile("custom", {"name": "Legacy", "right_stick": legacy})
        assert prof["right_stick"] == "mouse"
        assert prof["mouse_sensitivity"] == expected

        prof_left = input_profiles._normalize_profile("custom", {"name": "LegacyL", "left_stick": legacy})
        assert prof_left["left_stick"] == "mouse"
        assert prof_left["mouse_sensitivity"] == expected

        # Explicit sensitivity wins over migrated preset speed
        prof_exp = input_profiles._normalize_profile(
            "custom", {"name": "Explicit", "right_stick": legacy, "mouse_sensitivity": 1100}
        )
        assert prof_exp["right_stick"] == "mouse"
        assert prof_exp["mouse_sensitivity"] == 1100

    # Clamping and invalid values
    assert input_profiles._normalize_profile("c", {"mouse_sensitivity": 50})["mouse_sensitivity"] == 200
    assert input_profiles._normalize_profile("c", {"mouse_sensitivity": 9999})["mouse_sensitivity"] == 2400
    assert input_profiles._normalize_profile("c", {"mouse_sensitivity": "bad"})["mouse_sensitivity"] == 800
    assert input_profiles._normalize_profile("c", {"mouse_sensitivity": True})["mouse_sensitivity"] == 800

    # set_controller_mapping handles mouse_sensitivity
    ctrl, fake, _proc = _make_ctrl(dev, monkeypatch, tmp_path)
    assert ctrl.select_controller_profile("mouse")["ok"] is True
    res = ctrl.set_controller_mapping("mouse", "mouse_sensitivity", "1250")
    assert res["ok"] is True
    mouse_prof = next(p for p in res["state"]["desktop_controller_profiles"]["profiles"] if p["key"] == "mouse")
    assert mouse_prof["mouse_sensitivity"] == 1250
    assert "speed_pps: 1250" in fake.loaded_contents[-1]

    # Clamped via API and rejects non-int
    res_low = ctrl.set_controller_mapping("mouse", "mouse_sensitivity", "10")
    assert res_low["ok"] is True
    assert next(p for p in res_low["state"]["desktop_controller_profiles"]["profiles"] if p["key"] == "mouse")["mouse_sensitivity"] == 200
    res_high = ctrl.set_controller_mapping("mouse", "mouse_sensitivity", "5000")
    assert res_high["ok"] is True
    assert next(p for p in res_high["state"]["desktop_controller_profiles"]["profiles"] if p["key"] == "mouse")["mouse_sensitivity"] == 2400
    assert ctrl.set_controller_mapping("mouse", "mouse_sensitivity", "fast")["ok"] is False


def test_action_catalog_categories_and_schema_names(dev, monkeypatch, tmp_path):
    import json

    ctrl, _fake, _proc = _make_ctrl(dev, monkeypatch, tmp_path)
    st = ctrl.get_state()["desktop_controller_profiles"]

    expected_cats = [
        "presets",
        "mouse",
        "letters",
        "numbers",
        "function",
        "navigation",
        "symbols",
        "numpad",
        "media",
        "modifiers",
        "gamepad",
    ]
    assert [c["id"] for c in st["action_categories"]] == expected_cats
    cat_set = set(expected_cats)
    assert all(opt["category"] in cat_set for opt in st["action_options"])
    for cat in expected_cats:
        assert any(opt["category"] == cat for opt in st["action_options"])

    # Every emitted keyboard/mouse/gamepad name must exist in InputPlumber device_profile_v1 schema if present
    schema_path = Path(
        "/home/rie_zel/.gemini/antigravity-cli/brain/8aeb73a2-3c02-4d56-8fe8-cd91718c9619/scratch/device_profile_v1.json"
    )
    if schema_path.is_file():
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        defs = schema["definitions"]
        valid_keys = set(defs["Event"]["properties"]["keyboard"]["enum"])
        valid_mouse = set(defs["MouseEvent"]["properties"]["button"]["enum"])
        valid_gamepad = set(defs["GamepadEvent"]["properties"]["button"]["enum"])
        for action_id, _label, cat, events in input_profiles.BUTTON_ACTIONS:
            assert cat in cat_set
            if events is None:
                continue
            for ev in events:
                if "keyboard" in ev:
                    assert ev["keyboard"] in valid_keys, f"{action_id}: invalid key {ev['keyboard']}"
                elif "mouse" in ev:
                    assert ev["mouse"]["button"] in valid_mouse, f"{action_id}: invalid mouse {ev['mouse']}"
                elif "gamepad" in ev:
                    assert ev["gamepad"]["button"] in valid_gamepad, f"{action_id}: invalid gamepad {ev['gamepad']}"
                elif "dbus" in ev:
                    assert isinstance(ev["dbus"], str) and ev["dbus"], f"{action_id}: invalid dbus {ev['dbus']}"
                else:
                    raise AssertionError(f"{action_id}: unexpected event {ev}")

    # OSK and Screenshot emit InputPlumber D-Bus events
    assert input_profiles.resolve_action_events("osk") == [{"dbus": "a8_osk"}]
    assert input_profiles.resolve_action_events("screenshot") == [{"dbus": "a8_screenshot"}]
    mouse_yaml = input_profiles.render_profile_yaml(input_profiles.builtin_mouse())
    assert 'dbus: "a8_osk"' in mouse_yaml
    assert 'dbus: "a8_screenshot"' in mouse_yaml
    assert "speed_pps: 1400" in mouse_yaml

    # Every catalog action renders non-empty YAML without error (except default passthrough)
    for action_id, _label, _cat, events in input_profiles.BUTTON_ACTIONS:
        prof = input_profiles.builtin_default()
        prof["buttons"]["a"] = action_id
        text = input_profiles.render_profile_yaml(prof)
        assert "version: 1" in text
        if events is not None:
            assert f"A ({action_id})" in text


def test_combo_actions_validation_and_yaml(dev, monkeypatch, tmp_path):
    # Valid combos
    assert input_profiles.is_valid_action("combo:KeyLeftCtrl+KeyLeftShift+Key1") is True
    assert input_profiles.is_valid_action("combo:KeyLeftShift+MouseLeft") is True
    assert input_profiles.resolve_action_events("combo:KeyLeftCtrl+KeyLeftShift+Key1") == [
        {"keyboard": "KeyLeftCtrl"},
        {"keyboard": "KeyLeftShift"},
        {"keyboard": "Key1"},
    ]
    assert input_profiles.resolve_action_events("combo:KeyLeftShift+MouseLeft") == [
        {"keyboard": "KeyLeftShift"},
        {"mouse": {"button": "Left"}},
    ]

    # Invalid combos rejected
    for bad in (
        "combo:",
        "combo:KeyA",
        "combo:BogusKey+KeyA",
        "combo:KeyA+KeyA",
        "combo:KeyLeftCtrl+KeyLeftShift+KeyLeftAlt+KeyLeftMeta+KeyA",
        "combo:KeyA+",
    ):
        assert input_profiles.is_valid_action(bad) is False, f"expected invalid: {bad}"
        assert input_profiles.resolve_action_events(bad) is None

    # YAML rendering and manager API round-trip
    ctrl, fake, _proc = _make_ctrl(dev, monkeypatch, tmp_path)
    assert ctrl.select_controller_profile("mouse")["ok"] is True
    res = ctrl.set_controller_mapping("mouse", "m1", "combo:KeyLeftCtrl+KeyLeftShift+Key1")
    assert res["ok"] is True
    yaml_text = fake.loaded_contents[-1]
    assert 'M1 (Right Back) (combo:KeyLeftCtrl+KeyLeftShift+Key1)' in yaml_text
    assert 'keyboard: "KeyLeftCtrl"' in yaml_text
    assert 'keyboard: "KeyLeftShift"' in yaml_text
    assert 'keyboard: "Key1"' in yaml_text

    res_mouse = ctrl.set_controller_mapping("mouse", "m2", "combo:KeyLeftShift+MouseLeft")
    assert res_mouse["ok"] is True
    yaml_text2 = fake.loaded_contents[-1]
    assert 'M2 (Left Back) (combo:KeyLeftShift+MouseLeft)' in yaml_text2
    assert 'button: "Left"' in yaml_text2

    assert ctrl.set_controller_mapping("mouse", "m1", "combo:BogusKey+KeyA")["ok"] is False

    # Normalization preserves valid combos and resets invalid ones
    norm = input_profiles._normalize_profile(
        "c", {"buttons": {"a": "combo:KeyLeftAlt+KeyF4", "b": "combo:Bogus+KeyA"}}
    )
    assert norm["buttons"]["a"] == "combo:KeyLeftAlt+KeyF4"
    assert norm["buttons"]["b"] == "default"


def _write_cgroup(proc_root: Path, pid: int, cgroup: str) -> None:
    (proc_root / str(pid) / "cgroup").write_text(cgroup + "\n", encoding="utf-8")


def test_running_desktop_apps_filters_and_matches_preset(dev, monkeypatch, tmp_path):
    ctrl, _fake, proc = _make_ctrl(dev, monkeypatch, tmp_path)
    base = "0::/user.slice/user-1000.slice/user@1000.service"

    # Included GUI apps
    _proc_entry(proc, 1001, "chromium", ["/usr/lib/chromium/chromium", "--enable-gpu"])
    _write_cgroup(proc, 1001, f"{base}/app.slice/app-org.chromium.Chromium-284017.scope")
    _proc_entry(proc, 1002, "chromium", ["/usr/lib/chromium/chromium", "--type=renderer"])
    _write_cgroup(proc, 1002, f"{base}/app.slice/app-org.chromium.Chromium-284017.scope")
    _proc_entry(proc, 1003, "Discord", ["/opt/discord/Discord"])
    _write_cgroup(proc, 1003, f"{base}/app.slice/app-discord.sh@autostart.service")
    _proc_entry(proc, 1004, "firefox", [])
    _write_cgroup(proc, 1004, f"{base}/app.slice/app-firefox-99.scope")
    _proc_entry(proc, 1005, "opera", ["/usr/lib/opera-stable/opera --type=renderer --render-node-override=/dev/dri/renderD128"])
    _write_cgroup(proc, 1005, f"{base}/app.slice/app-opera-55.scope")

    # Excluded non-app / background / self cgroups
    excluded_units = [
        (2001, "kwalletd6", f"{base}/app.slice/app-dbus\\x2d:1.2\\x2dorg.kde.kwalletd6.slice/dbus-:1.2-org.kde.kwalletd6@0.service"),
        (2002, "a8power-desktop", f"{base}/app.slice/app-a8power-123.scope"),
        (2003, "arch-update", f"{base}/app.slice/app-arch\\x2dupdate-456.scope"),
        (2004, "kdeconnectd", f"{base}/app.slice/app-org.kde.kdeconnect-1.scope"),
        (2005, "xembedsniproxy", f"{base}/app.slice/app-xembedsniproxy@autostart.service"),
        (2006, "gmenudbusmenupr", f"{base}/app.slice/app-gmenudbusmenuproxy@autostart.service"),
        (2007, "kaccess", f"{base}/app.slice/app-kaccess@autostart.service"),
        (2008, "polkit-kde-auth", f"{base}/app.slice/app-polkit-kde-authentication-agent-1@autostart.service"),
        (2009, "org_kde_powerde", f"{base}/app.slice/app-org_kde_powerdevil@autostart.service"),
        (2010, "plasmashell", f"{base}/app.slice/app-plasma-kded6.service"),
        (2011, "at-spi-bus", f"{base}/app.slice/app-at-spi-dbus-bus.service"),
        (2012, "kwin_wayland", f"{base}/session.slice/plasma-kwin_wayland.service"),
    ]
    for pid, comm, cg in excluded_units:
        _proc_entry(proc, pid, comm, [f"/usr/bin/{comm}"])
        _write_cgroup(proc, pid, cg)

    # Excluded shell / helper subprocesses inside a valid app scope
    for idx, helper in enumerate(
        ("sh", "bash", "zsh", "env", "cat", "sleep", "chrome_crashpad", "chrome_crashpad_handler",
         "nacl_helper", "zygote", "xdg-dbus-proxy", "bwrap", "python3", "python"),
        start=3001,
    ):
        _proc_entry(proc, idx, helper, [f"/usr/bin/{helper}"])
        _write_cgroup(proc, idx, f"{base}/app.slice/app-org.chromium.Chromium-284017.scope")

    apps = session.running_desktop_apps(proc)
    assert apps == ["chromium", "discord", "firefox", "opera"]

    # Every returned name matches match_preset() against running_process_names()
    running = session.running_process_names(proc)
    for app in apps:
        key, matched = session.match_preset({"target": {"process_names": [app]}}, running)
        assert key == "target"
        assert matched == app

    # Manager state exposes running_apps at top level
    assert ctrl.get_state()["running_apps"] == ["chromium", "discord", "firefox", "opera"]
