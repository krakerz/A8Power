import copy
import functools
import hashlib
import json
import logging
import re
import threading
from pathlib import Path

from . import abm, battery, bootvrr, controller, cpugpu, epp, fan, info, input_profiles, inputplumber, interlock, ppd, ppt, rgb, ryzenadj, scx, session, sysio, updater, vrr
from .settings import DEFAULTS, Settings, new_desktop_preset, new_profile

MODES = ("eco", "balanced", "performance", "custom")
LOCKABLE = ("performance", "custom")
PPD_FOR_MODE = {"eco": "power-saver", "balanced": "balanced", "performance": "performance", "custom": "performance"}
MODE_FOR_PPD = {"power-saver": "eco", "balanced": "balanced", "performance": "performance"}
PERFORMANCE = {"pl1": 28, "pl2": 40, "pl3": 48}  # MSI stock; writing is needed as 0 can't be restored
# Fallback limits when the firmware attributes aren't readable (ryzenadj backend).
FALLBACK = {"pl1": (7, 35), "pl2": (7, 40), "pl3": (7, 48)}
# Auto pl2/pl3 follow MSI stock ratios (28/40/48), capped at stock: no jump between steps.
PL2_RATIO = 1.4
PL3_RATIO = 1.7
RESUME_JUMP_S = 10
FAN_PROFILES = ("default", "quiet", "cool")


_QUIET_RPCS = frozenset({"get_state", "get_info", "set_active_game"})


def _fmt_call(name: str, args: tuple, kwargs: dict) -> str:
    parts = [repr(a) for a in args] + [f"{k}={v!r}" for k, v in kwargs.items()]
    return f"{name}({', '.join(parts)})"


def _guard(fn):
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        call = _fmt_call(fn.__name__, args, kwargs)
        with self.lock:
            try:
                err = fn(self, *args, **kwargs)
            except Exception as exc:  # never raise into the frontend
                self.log.exception("%s raised", call)
                return {"ok": False, "error": f"Unexpected error: {exc}"}
            if isinstance(err, str):
                self.log.warning("%s failed: %s", call, err)
                return {"ok": False, "error": err}
            if fn.__name__ not in _QUIET_RPCS:
                self.log.info("%s ok", call)
            result = {"ok": True, **(err or {})}
            result["state"] = self._state()
            return result

    return wrapper


class Controller:
    def __init__(
        self,
        settings_dir: str,
        runtime_dir: str,
        decky_home: str,
        log=None,
        plugin_dir: str | Path | None = None,
        version: str | None = None,
    ):
        self.log = log or logging.getLogger("a8power")
        self.lock = threading.RLock()
        self.s = Settings(settings_dir)
        self.runtime_dir = runtime_dir
        self.decky_home = decky_home
        self.plugin_dir = Path(plugin_dir) if plugin_dir else Path(__file__).resolve().parents[2]
        self.version = version or self._read_version()
        self.active_game: dict | None = None
        self.notice: str | None = None
        self._proc_root = Path("/proc")
        self._last_session_mode: str | None = None
        self._matched_preset_key: str | None = None
        self._matched_process: str | None = None
        self._expected_ppd: str | None = None
        self._last_ac = battery.ac_online()
        self._last_clocks = sysio.clocks()
        self._fan_err: str | None = None
        self._epp_written = False  # an override of ours is in the CPUs, so Auto has to hand the daemon's value back
        self._epp_logged: str | None = None
        self._cores_written = False
        self._freq_written = False
        self._custom_input_profile_active = False
        self._overlay_open: bool = False
        self._auto_controller_profile: str | None = None
        self._auto_controller_process: str | None = None
        self._applied_controller_sig: str | None = None
        self._local_notes_ver, self._local_notes = updater.local_changelog(self.plugin_dir)
        self._update: dict = {
            "latest": None,
            "available": False,
            "download_url": None,
            "digest": None,
            "release_url": None,
            "release_notes": None,
            "installed_version": None,
            "error": None,
        }

    def _read_version(self) -> str:
        try:
            data = json.loads((self.plugin_dir / "package.json").read_text())
            return str(data.get("version") or "0.0.0")
        except (OSError, ValueError):
            return "0.0.0"

    # ---- profiles -------------------------------------------------------
    def _in_gamescope(self) -> bool:
        return session.is_steam_gamemode(self._proc_root)

    def _steam_active(self) -> bool:
        return self._in_gamescope() or session.is_steam_running(self._proc_root)

    def _profiles(self) -> dict:
        return self.s.get("profiles")

    def _desktop_state_raw(self) -> dict:
        dp = self.s.get("desktop_profiles")
        if not isinstance(dp, dict):
            dp = {"active": "default", "presets": {"default": new_desktop_preset("Desktop", hue=0)}}
            self.s.data["desktop_profiles"] = dp
        presets = dp.get("presets")
        if not isinstance(presets, dict):
            presets = {"default": new_desktop_preset("Desktop", hue=0)}
            dp["presets"] = presets
        if "default" not in presets or not isinstance(presets["default"], dict):
            presets["default"] = new_desktop_preset("Desktop", hue=0)
        if not isinstance(dp.get("active"), str) or dp["active"] not in presets:
            dp["active"] = "default"
        return dp

    def _desktop_presets(self) -> dict:
        return self._desktop_state_raw()["presets"]

    def _controller_profiles_raw(self) -> dict:
        store = input_profiles.normalize_store(self.s.get("desktop_controller_profiles"))
        self.s.data["desktop_controller_profiles"] = store
        return store

    def _effective_controller_profile_key(self, store: dict | None = None) -> str:
        st = store if store is not None else self._controller_profiles_raw()
        if not self._steam_active() and self._auto_controller_profile in st["profiles"]:
            return self._auto_controller_profile
        return st["active"]

    def _desktop_controller_owns_paddles(self) -> bool:
        if self._steam_active() or not inputplumber.read_state()["available"]:
            return False
        store = self._controller_profiles_raw()
        eff = self._effective_controller_profile_key(store)
        buttons = (store["profiles"].get(eff) or {}).get("buttons") or {}
        return buttons.get("m1", "default") != "default" or buttons.get("m2", "default") != "default"

    def _ensure_paddle_keys(self) -> None:
        dev_path = controller.device()
        if dev_path is None:
            return
        for btn, desired in (("m1", "KEY_RIGHTBRACE"), ("m2", "KEY_LEFTBRACE")):
            try:
                if controller.button(dev_path, btn) != desired:
                    controller.set_button(dev_path, btn, desired)
            except OSError as exc:
                self.log.warning("failed to set %s to %s: %s", btn, desired, exc)

    def _sync_controller_profile(self, force: bool = False) -> str | None:
        if not inputplumber.read_state()["available"]:
            return None
        if self._steam_active() or self._overlay_open:
            if self._applied_controller_sig != "default":
                err = inputplumber.load_default_profile()
                if not err:
                    if self._steam_active() and self._applied_controller_sig not in (None, "default"):
                        self.log.info("Steam active; restored default InputPlumber profile")
                    self._applied_controller_sig = "default"
                return err
            return None
        store = self._controller_profiles_raw()
        eff = self._effective_controller_profile_key(store)
        profile = store["profiles"][eff]
        if eff == "default" and input_profiles.is_passthrough(profile):
            if force or self._applied_controller_sig != "default":
                err = inputplumber.load_default_profile()
                if not err:
                    self._applied_controller_sig = "default"
                return err
            return None
        yaml_text = input_profiles.render_profile_yaml(profile)
        sig = hashlib.sha256(yaml_text.encode("utf-8")).hexdigest()
        if not force and self._applied_controller_sig == sig:
            return None
        buttons = profile.get("buttons") or {}
        if buttons.get("m1", "default") != "default" or buttons.get("m2", "default") != "default":
            self._ensure_paddle_keys()
        path = input_profiles.write_profile_yaml(eff, profile)
        err = inputplumber.load_profile_path(str(path))
        if not err:
            self._applied_controller_sig = sig
        return err

    def _refresh_desktop_match(self, running: set[str] | None = None) -> set[str] | None:
        if self._in_gamescope():
            self._matched_preset_key = None
            self._matched_process = None
            return None
        procs = running if running is not None else session.running_process_names(self._proc_root)
        self._matched_preset_key, self._matched_process = session.match_preset(self._desktop_presets(), procs)
        return procs

    def _resolved_key(self) -> str:
        if not self._in_gamescope():
            dp = self._desktop_state_raw()
            presets = dp["presets"]
            if self._matched_preset_key and self._matched_preset_key in presets:
                return self._matched_preset_key
            active = dp.get("active")
            if active in presets:
                return active
            return "default"
        game = self.active_game
        if self.s.get("per_game_profiles") and game and game["appid"] in self._profiles():
            return game["appid"]
        return "default"

    def _base(self) -> dict:
        if not self._in_gamescope():
            return self._desktop_presets()[self._resolved_key()]
        return self._profiles()[self._resolved_key()]

    def _resolve(self, ac: bool | None) -> dict:
        """The base profile, or its plugged-in part when AC profiles are on and one exists."""
        base = self._base()
        if self.s.get("ac_profiles") and ac and base.get("ac"):
            return base["ac"]
        return base

    def _profile(self) -> dict:
        return self._resolve(battery.ac_online())

    def _edit_profile(self) -> dict:
        """Profile that Power edits go into; creates the game / plugged-in profile on first change."""
        if not self._in_gamescope():
            base = self._desktop_presets()[self._resolved_key()]
        else:
            game = self.active_game
            profiles = self._profiles()
            if self.s.get("per_game_profiles") and game:
                if game["appid"] not in profiles:
                    base = {**copy.deepcopy(profiles["default"]), "name": game.get("name")}
                    base.pop("ac", None)
                    profiles[game["appid"]] = base
                base = profiles[game["appid"]]
            else:
                base = profiles["default"]
        if self.s.get("ac_profiles") and battery.ac_online():
            if not base.get("ac"):
                base["ac"] = {k: copy.deepcopy(base[k]) if k in base else v for k, v in new_profile().items()}
            return base["ac"]
        return base

    # ---- limits ---------------------------------------------------------
    def _backend(self) -> str:
        return self.s.get("tdp_backend")

    def _bounds(self) -> dict[str, tuple[int, int]]:
        bounds = dict(FALLBACK)
        cap = 40 if self.s.get("allow_40w") else 35
        if self._backend() == "firmware":
            fw = ppt.read()
            if fw:
                bounds = {a: (fw[a]["min"], fw[a]["max"]) for a in ppt.ATTRS}
        lo, hi = bounds["pl1"]
        bounds["pl1"] = (lo, min(hi, cap))
        return bounds

    def _targets(self, mode: str, custom: dict) -> dict[str, int]:
        if mode == "performance":
            return dict(PERFORMANCE)
        b = self._bounds()
        pl1 = max(b["pl1"][0], min(b["pl1"][1], int(custom.get("pl1") or 15)))
        pl2 = custom.get("pl2") or min(PERFORMANCE["pl2"], round(pl1 * PL2_RATIO))
        pl3 = custom.get("pl3") or min(PERFORMANCE["pl3"], round(pl1 * PL3_RATIO))
        pl2 = max(pl1, max(b["pl2"][0], min(b["pl2"][1], pl2)))
        pl3 = max(pl2, max(b["pl3"][0], min(b["pl3"][1], pl3)))
        return {"pl1": pl1, "pl2": pl2, "pl3": pl3}

    # ---- applying -------------------------------------------------------
    def _locked_by(self) -> str | None:
        return interlock.active_owner(self.decky_home)

    def _binary(self) -> str | None:
        return ryzenadj.binary(self.runtime_dir, self.s.get("use_system_ryzenadj"))

    def _set_ppd(self, profile: str) -> str | None:
        err = ppd.set_profile(profile)
        if err is not None:
            boost_off = cpugpu.boost() is False
            counts = cpugpu.core_counts()
            parked = counts is not None and counts[0] < counts[1]
            if boost_off or parked:
                # amd-pstate rejects per-policy writes with EINVAL when global boost=0
                # and EBUSY on offline parked cores' cpufreq policies.
                self.log.info(
                    "ppd.set_profile(%s) failed (boost_off=%s, parked=%s): %s; retrying with boost/cores temporarily restored",
                    profile,
                    boost_off,
                    parked,
                    err,
                )
                try:
                    if parked:
                        cpugpu.set_cores(None)
                    if boost_off:
                        cpugpu.set_boost(True)
                    err = ppd.set_profile(profile)
                except OSError as exc:
                    self.log.warning("could not temporarily restore boost/cores for ppd: %s", exc)
                finally:
                    if boost_off:
                        try:
                            cpugpu.set_boost(False)
                        except OSError:
                            pass
                    if parked and counts is not None:
                        try:
                            cpugpu.set_cores(counts[0])
                        except OSError:
                            pass
        if err is None:
            self._expected_ppd = profile
        else:
            self.log.warning("ppd.set_profile(%s) failed: %s", profile, err)
        return err

    def _apply(self) -> str | None:
        """Power mode, then CPU/GPU, controller and lights; the first error is reported."""
        errors = [self._apply_power()]
        if errors[0] is None:
            errors.append(self._apply_epp())
            errors.append(self._apply_abm())
        prof = self._profile()
        errors += [self._apply_cpugpu(prof), self._apply_controller(prof), self._apply_rgb()]
        failed = [e for e in errors if e]
        for e in failed[1:]:
            self.log.warning("additional apply error: %s", e)
        return failed[0] if failed else None

    def _apply_power(self) -> str | None:
        prof = self._profile()
        mode = prof["mode"]
        if mode is None:
            return None
        if mode not in LOCKABLE:
            return self._set_ppd(PPD_FOR_MODE[mode])
        owner = self._locked_by()
        if owner:
            self.log.info("TDP locked: %s is managing it", owner)
            return None
        targets = self._targets(mode, prof["custom"])
        if self._backend() == "ryzenadj":
            return self._apply_ryzenadj(targets["pl1"])
        if ppt.read() is None:
            return "MSI firmware power limits are not available on this device"
        err = self._set_ppd("performance")
        if err:
            return err
        try:
            ppt.write(targets)
        except OSError as exc:
            return f"Firmware rejected the power limits: {exc}"
        return None

    def _epp_mode(self) -> str | None:
        """The mode in effect, also when it follows an outside power profile."""
        return self._profile()["mode"] or MODE_FOR_PPD.get(ppd.get_profile() or "")

    def _epp_overrides(self) -> dict:
        saved = self.s.get("epp_by_mode")
        return saved if isinstance(saved, dict) else {}

    def _epp_override(self) -> str | None:
        value = self._epp_overrides().get(self._epp_mode())
        return value if value in epp.CHOICES else None

    def _apply_epp(self) -> str | None:
        """Write the mode's EPP override; Auto after an override hands the daemon's value back once."""
        if not epp.support()[0]:
            return None
        value = self._epp_override()
        if value is None:
            if not self._epp_written:
                return None
            value = epp.PPD_EPP.get(ppd.get_profile() or "")
            if value is None:
                return None
        try:
            epp.write(value)
        except OSError as exc:
            return str(exc)
        self._epp_written = self._epp_override() is not None
        self._epp_logged = None
        return None

    def _sync_epp(self) -> None:
        """The daemon rewrites EPP on profile switches, resume and AC changes: put the override back."""
        value = self._epp_override()
        if value is None or not epp.support()[0] or epp.current() == value:
            return
        err = self._apply_epp()
        if err and err != self._epp_logged:
            self.log.warning("EPP re-apply: %s", err)
            self._epp_logged = err
        elif not err:
            self.log.info("EPP override %s re-applied", value)

    def _apply_abm(self) -> str | None:
        level = self.s.get("abm")
        if level is None or abm.path() is None:
            return None
        try:
            abm.write(level)
        except OSError as exc:
            return f"Could not set panel power savings: {exc}"
        return None

    def _sync_abm(self) -> None:
        level = self.s.get("abm")
        if level is None or abm.path() is None or abm.read() == level:
            return
        err = self._apply_abm()
        if err:
            self.log.warning("ABM re-apply: %s", err)

    @staticmethod
    def _cg(prof: dict) -> dict:
        """CPU/GPU fields of a profile; profiles saved before 0.2.0 lack them."""
        gpu = prof.get("gpu") or {}
        return {
            "cpu_boost": prof.get("cpu_boost"),
            "smt": prof.get("smt"),
            "cpu_cores": prof.get("cpu_cores"),
            "cpu_max_mhz": prof.get("cpu_max_mhz"),
            "gpu": {"mode": gpu.get("mode", "auto"), "min": gpu.get("min"), "max": gpu.get("max")},
        }

    def _apply_cpugpu(self, prof: dict) -> str | None:
        owner = self._locked_by()
        if owner:
            self.log.info("CPU/GPU locked: %s is managing power", owner)
            return None
        want = self._cg(prof)
        changed = dict(self.s.get("cpugpu_changed"))
        errors: list[str] = []
        for key, getter, setter, label in (
            ("boost", cpugpu.boost, cpugpu.set_boost, "CPU boost"),
            ("smt", cpugpu.smt, cpugpu.set_smt, "SMT"),
        ):
            value = want["cpu_boost" if key == "boost" else key]
            if value is None and not changed[key]:
                continue
            target = True if value is None else value  # None restores stock: boost on, SMT on
            current = getter()
            if current is None or current == target:
                changed[key] = False if value is None else changed[key]
                continue
            try:
                setter(target)
                changed[key] = value is not None
            except OSError as exc:
                errors.append(f"Could not set {label}: {exc}")
        cores = want["cpu_cores"]
        if cores is not None:
            try:
                cpugpu.set_cores(cores, smt_on=want["smt"])
                self._cores_written = True
            except OSError as exc:
                errors.append(f"Could not set CPU cores: {exc}")
        elif self._cores_written:
            try:
                cpugpu.set_cores(None, smt_on=want["smt"])
                self._cores_written = False
            except OSError as exc:
                errors.append(f"Could not restore CPU cores: {exc}")
        freq = want["cpu_max_mhz"]
        if freq is not None:
            try:
                cpugpu.set_max_freq(freq)
                self._freq_written = True
            except OSError as exc:
                errors.append(f"Could not set CPU max frequency: {exc}")
        elif self._freq_written:
            try:
                cpugpu.set_max_freq(None)
                self._freq_written = False
            except OSError as exc:
                errors.append(f"Could not restore CPU max frequency: {exc}")
        errors += self._apply_gpu(want["gpu"], changed)
        self.s.set(cpugpu_changed=changed)
        return errors[0] if errors else None

    def _apply_gpu(self, want: dict, changed: dict) -> list[str]:
        auto = want["mode"] != "range" or want["min"] is None or want["max"] is None
        if auto and not changed["gpu"]:
            return []
        path = cpugpu.gpu_dir()
        info = cpugpu.gpu()
        if path is None or info is None:
            return []
        try:
            if auto:
                cpugpu.set_gpu_auto(path)
                changed["gpu"] = False
                self.log.info("GPU clock back to auto")
            elif not (info["level"] == "manual" and info["sclk"] == (want["min"], want["max"])):
                self.log.info(
                    "GPU clock %s-%s MHz (was level %s, sclk %s)",
                    want["min"], want["max"], info["level"], info["sclk"],
                )
                cpugpu.set_gpu_range(path, want["min"], want["max"])
                changed["gpu"] = True
                after = cpugpu.gpu()
                if not after or after["sclk"] != (want["min"], want["max"]):
                    self.log.warning("GPU clock not applied, driver reports %s", after)
        except OSError as exc:
            return [f"Could not set the GPU clock: {exc}"]
        return []

    def _apply_controller(self, prof: dict) -> str | None:
        """Rumble from the profile and the global M1/M2 remaps; writes only on mismatch (the driver may reset)."""
        path = controller.device()
        if path is None:
            return None
        errors: list[str] = []
        want = prof.get("rumble")
        if want or self.s.get("rumble_changed"):
            target = (want["left"], want["right"]) if want else (controller.DEFAULT_RUMBLE,) * 2
            current = controller.rumble(path)
            if current is not None:
                try:
                    if current != target:
                        controller.set_rumble(path, *target)
                        self.log.info("rumble %s (was %s)", target, current)
                    if self.s.get("rumble_changed") != bool(want):
                        self.s.set(rumble_changed=bool(want))
                except OSError as exc:
                    errors.append(f"Could not set the rumble strength: {exc}")
        if not self._desktop_controller_owns_paddles():
            for name, value in self.s.get("buttons").items():
                current = controller.button(path, name) if value else None
                if current is None or current == value:
                    continue
                try:
                    controller.set_button(path, name, value)
                    self.log.info("button %s -> %s (was %s)", name, value, current)
                except OSError as exc:
                    errors.append(f"Could not remap {name.upper()}: {exc}")
        return errors[0] if errors else None

    def _rgb_locked_by(self) -> str | None:
        return interlock.rgb_owner(self.decky_home)

    def _rgb_mode(self) -> str:
        mode = self.s.get("rgb_mode")
        return mode if mode in rgb.MODES else "static"

    def _rgb_points(self, mode: str) -> list:
        return (self.s.get("rgb_points") or {}).get(mode) or rgb.DEFAULT_POINTS[mode]

    @staticmethod
    def _rgb_live() -> dict:
        return {"battery": battery.capacity(), "power": info.power()}

    def _rgb_auto_color(self, mode: str, live: dict | None = None) -> list[int] | None:
        """Colour for the tracked value of a battery/power mode; None while the value can't be read."""
        value = (live or self._rgb_live())[mode]
        if value is None:
            return None
        return rgb.color_for(self._rgb_points(mode), value, bool(self.s.get("rgb_blend")))

    def _apply_rgb(self) -> str | None:
        if not self.s.get("rgb_control"):
            return None
        path, want = rgb.device(), self.s.get("rgb")
        if path is None or not want:
            return None
        owner = self._rgb_locked_by()
        if owner:
            self.log.info("RGB locked: %s is managing the lights", owner)
            return None
        current = rgb.read(path)
        mode = self._rgb_mode()
        if mode != "static":
            want = dict(want)
            color = self._rgb_auto_color(mode)
            if color is None:
                want.pop("color", None)
            else:
                old = current.get("color")
                if self.s.get("rgb_blend") and old and max(abs(a - b) for a, b in zip(color, old)) < rgb.BLEND_STEP:
                    color = old  # too small a step to be worth a write
                want["color"] = color
            if want.get("effect") not in rgb.COLOR_EFFECTS:
                want["effect"] = "monocolor"  # the saved effect comes back in static mode
        try:
            done = rgb.write(path, want, current)
        except OSError as exc:
            return f"Could not set the lights: {exc}"
        if done and mode == "static":  # auto modes change colour every few seconds
            self.log.info("lights updated: %s", ", ".join(done))
        return None

    def tick_lights(self) -> None:
        """Called every ~2 s: keeps a battery/power light mode current (does nothing in static mode)."""
        if self._rgb_mode() == "static":
            return
        with self.lock:
            try:
                err = self._apply_rgb()
                if err:
                    self.log.warning("lights update: %s", err)
            except Exception:
                self.log.exception("light tick failed")

    def _apply_ryzenadj(self, watts: int) -> str | None:
        path = self._binary()
        if path is None:
            return "ryzenadj is not installed"
        if self.s.get("ryzenadj_original") is None:
            snap = ryzenadj.snapshot(path)
            if snap:
                self.s.set(ryzenadj_original={"values": snap, "ppd": ppd.get_profile()})
        err = self._set_ppd("performance")
        return err or ryzenadj.apply_tdp(path, watts)

    def _leave_ryzenadj(self) -> None:
        """Back to firmware limits: saved values when still valid, else a profile switch."""
        orig = self.s.get("ryzenadj_original")
        path = self._binary()
        if orig and path and orig.get("ppd") == ppd.get_profile():
            ryzenadj.restore(path, orig["values"])
        else:
            self._set_ppd("balanced")  # the next apply switches back and re-applies firmware limits
        self.s.set(ryzenadj_original=None)

    def _apply_battery(self) -> str | None:
        end = 100 if self.s.get("full_once_pending") else self.s.get("charge_end")
        if end is None:
            return None
        try:
            battery.set_limit(end)
        except OSError as exc:
            return f"Could not set the charge limit: {exc}"
        return None

    def _finish_full_once(self) -> None:
        if self.s.get("full_once_pending"):
            cap, ac = battery.capacity(), battery.ac_online()
            if (cap is not None and cap >= 100) or ac is False:
                self.s.set(full_once_pending=False)
                self._apply_battery()

    def startup(self) -> None:
        with self.lock:
            try:
                updater.clean_up_previous(self.plugin_dir)
            except Exception:
                self.log.exception("startup update cleanup failed")
            cur_mode = "game" if self._in_gamescope() else "desktop"
            self._refresh_desktop_match()
            self._last_session_mode = cur_mode
            self._finish_full_once()
            for name, step in (
                ("power", self._apply),
                ("battery", self._apply_battery),
                ("fan", self._apply_fan),
                ("vrr", self._sync_vrr),
                ("controller_target", self._apply_controller_target),
            ):
                try:
                    err = step()
                except Exception:
                    self.log.exception("startup %s apply failed", name)
                    continue
                if err:
                    self.log.warning("startup %s apply: %s", name, err)

    def tick(self) -> None:
        """Called every few seconds: AC change, resume, external PPD change, full-charge end."""
        with self.lock:
            try:
                self._tick()
            except Exception:
                self.log.exception("tick failed")

    def _tick(self) -> None:
        ac = battery.ac_online()
        mono, boot = sysio.clocks()
        resumed = (boot - self._last_clocks[1]) - (mono - self._last_clocks[0]) > RESUME_JUMP_S
        self._last_clocks = (mono, boot)
        self._finish_full_once()
        prev_mode = self._last_session_mode
        prev_key = None if prev_mode is None else self._resolved_key()
        cur_mode = "game" if self._in_gamescope() else "desktop"
        if self._steam_active() and self._custom_input_profile_active:
            st = inputplumber.read_profile_state(steam_running=True)
            if st["available"] and st["current"] == "mouse":
                err = inputplumber.set_profile("gamepad")
                if err:
                    self.log.warning("failed to restore InputPlumber gamepad profile: %s", err)
                else:
                    self.log.info("Steam started; restored InputPlumber gamepad profile")
            self._custom_input_profile_active = False
        running = self._refresh_desktop_match()
        if self._steam_active():
            self._auto_controller_profile = None
            self._auto_controller_process = None
        else:
            procs = running if running is not None else session.running_process_names(self._proc_root)
            cstore = self._controller_profiles_raw()
            self._auto_controller_profile, self._auto_controller_process = session.match_preset(cstore["profiles"], procs)
        err = self._sync_controller_profile()
        if err:
            self.log.warning("controller profile sync: %s", err)
        self._last_session_mode = cur_mode
        cur_key = self._resolved_key()
        if (prev_mode is not None and cur_mode != prev_mode) or (cur_mode == "desktop" and prev_key != cur_key):
            self.log.info("re-applying after session/preset change (%s:%s -> %s:%s)", prev_mode, prev_key, cur_mode, cur_key)
            err = self._apply()
            if err:
                self.log.warning("re-apply after session/preset change: %s", err)
        current = ppd.get_profile()
        if current and self._expected_ppd and current != self._expected_ppd:
            self._expected_ppd = current
            # While another TDP owner is active its profile switches are not ours to record.
            if self._profile()["mode"] in LOCKABLE and not self._locked_by():
                if current in ("power-saver", "balanced"):
                    prof = self._edit_profile()
                    prof["mode"] = MODE_FOR_PPD[current]
                    self.s.save()
                    self.notice = f"Power profile changed outside A8Power, mode is now {prof['mode']}"
                elif self._backend() == "ryzenadj":
                    # A profile switch re-applies firmware limits and wipes ryzenadj's.
                    err = self._apply_power()
                    if err:
                        self.log.warning("re-apply after profile change: %s", err)
        elif current and not self._expected_ppd:
            self._expected_ppd = current
        if resumed or ac != self._last_ac:
            before = self._resolve(self._last_ac)["mode"]
            self._last_ac = ac
            self.log.info("re-applying after %s", "resume" if resumed else "AC change")
            for step in (self._apply, self._apply_battery, self._apply_fan):
                err = step()
                if err:
                    self.log.warning("re-apply: %s", err)
            after = self._resolve(ac)["mode"]
            if after and after != before and self.s.get("ac_profiles"):
                self.notice = f"Switched to {after} mode ({'plugged in' if ac else 'on battery'})"
        else:
            # Something else (driver reset, another tool) may undo CPU/GPU settings; writes only on mismatch.
            err = self._apply_cpugpu(self._profile())
            if err:
                self.log.warning("CPU/GPU re-apply: %s", err)
            for name, step in (("controller", lambda: self._apply_controller(self._profile())), ("lights", self._apply_rgb)):
                err = step()
                if err:
                    self.log.warning("%s re-apply: %s", name, err)
            err = self._apply_fan()
            if err and err != self._fan_err:
                self.log.warning("fan re-apply: %s", err)
            self._fan_err = err
        self._sync_epp()
        self._sync_abm()

    # ---- VRR range ------------------------------------------------------
    def _sync_vrr(self) -> None:
        bootvrr.sync(self.log)

    # ---- fan ------------------------------------------------------------
    def _fan_factory(self) -> dict:
        """Raw factory tables: the snapshot when one was taken, else the known A8 values."""
        snap = self.s.get("fan_factory")
        return snap if fan.sane(snap) else fan.FACTORY_RAW

    def _fan_dir(self) -> str | None:
        return fan.find()

    def _apply_fan(self) -> str | None:
        """Quiet/cool: keep the curve in the EC (rewritten only on mismatch). Default: restore factory once, then hands off."""
        directory = self._fan_dir()
        if directory is None:
            return None
        custom = self._fan_profile() != "default"
        if not custom and self.s.get("fan_factory") is not None and not self.s.get("fan_applied"):
            return None
        try:
            current = fan.read_tables(directory)
            if self.s.get("fan_factory") is None and not self.s.get("fan_applied") and fan.sane(current):
                self.s.set(fan_factory=current)  # nothing of ours is in the EC yet: these are the factory tables
                self.log.info("fan factory tables saved")
            if custom:
                curve = fan.validate(self._fan_active_curve())
                if isinstance(curve, str):
                    return f"Saved fan curve is invalid: {curve}"
                wanted, verb = fan.tables_for(current, curve), "applied"
            else:
                if not self.s.get("fan_applied"):
                    return None
                wanted, verb = fan.factory_tables(current, self._fan_factory()), "restored"
            names = fan.differing(current, wanted)
            if custom and not self.s.get("fan_applied"):
                self.s.set(fan_applied=True)  # before the write: a failure half-way must still be undone
            if names:
                fan.write_tables(directory, wanted, names)
                self.log.info("fan curve %s (%s)", verb, ", ".join(names))
            if not custom:
                self.s.set(fan_applied=False)
        except OSError as exc:
            return f"Could not set the fan curve: {exc}"
        return None

    def shutdown(self) -> None:
        """Plugin unload: never leave parked cores, an EPP override or a preset curve behind."""
        with self.lock:
            try:
                if self._cores_written:
                    cpugpu.set_cores(None)
                    self._cores_written = False
            except Exception:
                self.log.exception("CPU cores restore on unload failed")
            try:
                if self._freq_written:
                    cpugpu.set_max_freq(None)
                    self._freq_written = False
            except Exception:
                self.log.exception("CPU max freq restore on unload failed")
            try:
                if self._epp_written and (value := epp.PPD_EPP.get(ppd.get_profile() or "")):
                    epp.write(value)
                    self._epp_written = False
            except Exception:
                self.log.exception("EPP restore on unload failed")
            try:
                if self.s.get("fan_applied") and (directory := self._fan_dir()):
                    current = fan.read_tables(directory)
                    wanted = fan.factory_tables(current, self._fan_factory())
                    names = fan.differing(current, wanted)
                    fan.write_tables(directory, wanted, names)
                    if names:
                        self.log.info("fan curve restored (%s)", ", ".join(names))
            except Exception:
                self.log.exception("fan restore on unload failed")

    def _fan_profile(self) -> str:
        profile = self.s.get("fan_profile")
        return profile if profile in FAN_PROFILES else "default"

    def _fan_active_curve(self) -> dict:
        return fan.presets(fan.curve_of(self._fan_factory()))[self._fan_profile()]

    def _fan_state(self) -> dict:
        factory = fan.curve_of(self._fan_factory())
        out = {
            "available": False,
            "reason": None,
            "profile": self._fan_profile(),
            "active_curve": self._fan_active_curve(),
            "factory": factory,
            "presets": fan.presets(factory),
            "live": {"cpu_temp": None, "duty_pct": None, "rpm": [None, None]},
        }
        directory = self._fan_dir()
        if directory is None:
            out["reason"] = "Fan control is not available on this device"
            return out
        try:
            out["live"] = fan.live(directory)
            out["available"] = True
        except OSError as exc:
            out["reason"] = f"Could not read the fan: {exc}"
        return out

    def _fan_unavailable(self) -> str | None:
        return self._fan_state()["reason"]

    # ---- state ----------------------------------------------------------
    def _ryzenadj_info(self) -> dict:
        system = self.s.get("use_system_ryzenadj")
        path = self._binary()
        local = ryzenadj.local_path(self.runtime_dir)
        return {
            "installed": path is not None,
            "version": None if path is None else (ryzenadj.VERSION if path == local else "system"),
            "source": "system" if path and path != local else ("download" if path else None),
            "use_system": system,
            "system_available": ryzenadj.binary("", True) is not None,
            "source_url": ryzenadj.SOURCE_URL,
            "download_url": ryzenadj.URL,
            "download_version": ryzenadj.VERSION,
            "license": "LGPL-3.0",
            "license_url": ryzenadj.LICENSE_URL,
        }

    def _cpu_gpu_state(self, prof: dict) -> dict:
        gpu = cpugpu.gpu()
        smt = cpugpu.smt()
        boost = cpugpu.boost()
        counts = cpugpu.core_counts()
        freq_rng = cpugpu.freq_range()
        freq_cur = cpugpu.max_freq_mhz()
        return {
            "boost_available": boost is not None,
            "boost": boost,
            "smt_available": smt is not None,
            "smt": smt,
            "cores_available": counts is not None,
            "cores_online": counts[0] if counts else None,
            "cores_total": counts[1] if counts else None,
            "freq_available": freq_rng is not None,
            "cpu_max_mhz": freq_cur,
            "cpu_freq_range": list(freq_rng) if freq_rng else None,
            "gpu_available": gpu is not None,
            "gpu_level": gpu and gpu["level"],
            "gpu_sclk": gpu and gpu["sclk"] and list(gpu["sclk"]),
            "gpu_range": gpu and list(gpu["range"]),
            "profile": self._cg(prof),
        }

    def _controller_state(self, prof: dict) -> dict:
        path = controller.device()
        saved = self.s.get("buttons")
        original = self.s.get("buttons_original")
        want = prof.get("rumble")
        rng = controller.rumble_range(path) if path else None
        cur = controller.rumble(path) if path else None
        return {
            "available": path is not None,
            "rumble": cur and {"left": cur[0], "right": cur[1]},
            "rumble_profile": want and {"left": want["left"], "right": want["right"]},
            "rumble_range": rng and list(rng),
            "rumble_default": controller.DEFAULT_RUMBLE,
            "buttons": {n: controller.button(path, n) if path else None for n in controller.BUTTONS},
            "buttons_saved": {n: saved.get(n) for n in controller.BUTTONS},
            "buttons_original": {n: original.get(n) for n in controller.BUTTONS},
            "options": controller.options(path) if path else [],
            "emulation": {**inputplumber.read_state(), "saved": self.s.get("controller_target")},
            "input_profile": inputplumber.read_profile_state(steam_running=self._steam_active()),
        }

    def _rgb_state(self) -> dict:
        path = rgb.device()
        lim = rgb.limits(path) if path else None
        mode = self._rgb_mode()
        live = self._rgb_live()
        return {
            "available": path is not None,
            "control": self.s.get("rgb_control"),
            "locked_by": self._rgb_locked_by(),
            "current": rgb.read(path) if path else None,
            "saved": self.s.get("rgb"),
            "effects": lim["effects"] if lim else [],
            "max_brightness": lim["max_brightness"] if lim else None,
            "max_color": lim["max_color"] if lim else None,
            "speed_range": lim["speed_range"] if lim else None,
            "mode": mode,
            "points": {m: self._rgb_points(m) for m in rgb.POINT_MAX},
            "blend": bool(self.s.get("rgb_blend")),
            "power_max": rgb.POINT_MAX["power"],
            "live": live,
            "computed": self._rgb_auto_color(mode, live) if mode != "static" else None,
        }

    def _epp_state(self, mode: str | None) -> dict:
        supported, reason = epp.support()
        overrides = self._epp_overrides()
        return {
            "supported": supported,
            "reason": reason,
            "current": epp.current() if supported else None,
            "overrides": {m: overrides.get(m) for m in MODES},
            "choices": list(epp.CHOICES),
            "auto_value": epp.PPD_EPP.get(PPD_FOR_MODE.get(mode or "", "")),
        }

    def _desktop_profiles_state(self) -> dict:
        dp = self._desktop_state_raw()
        presets = dp["presets"]
        in_game = self._in_gamescope()
        ordered = ["default"] + sorted(k for k in presets if k != "default")
        return {
            "active": dp["active"],
            "effective": self._matched_preset_key if (not in_game and self._matched_preset_key in presets) else dp["active"],
            "matched_process": self._matched_process if not in_game else None,
            "presets": [
                {
                    "key": k,
                    "name": presets[k].get("name") or k,
                    "hue": int(presets[k].get("hue") or 0) % 8,
                    "mode": presets[k].get("mode"),
                    "pl1": int((presets[k].get("custom") or {}).get("pl1") or 15),
                    "pl2": (presets[k].get("custom") or {}).get("pl2"),
                    "pl3": (presets[k].get("custom") or {}).get("pl3"),
                    "process_names": list(presets[k].get("process_names") or []),
                    "has_ac": bool(presets[k].get("ac")),
                }
                for k in ordered
            ],
        }

    def _desktop_controller_profiles_state(self) -> dict:
        store = self._controller_profiles_raw()
        profiles = store["profiles"]
        eff = self._effective_controller_profile_key(store)
        steam_running = self._steam_active()
        ordered = ["default", "mouse"] + sorted(k for k in profiles if k not in ("default", "mouse"))
        ip_state = inputplumber.read_state()
        return {
            "available": bool(ip_state["available"]),
            "steam_running": steam_running,
            "overlay_open": self._overlay_open,
            "active": store["active"],
            "effective": eff,
            "auto_matched": None if steam_running else self._auto_controller_profile,
            "auto_process": None if steam_running else self._auto_controller_process,
            "profiles": [{"key": k, **copy.deepcopy(profiles[k])} for k in ordered if k in profiles],
            "left_stick_options": [{"id": i, "label": l} for i, l in input_profiles.LEFT_STICK_MODES],
            "right_stick_options": [{"id": i, "label": l} for i, l in input_profiles.RIGHT_STICK_MODES],
            "dpad_options": [{"id": i, "label": l} for i, l in input_profiles.DPAD_MODES],
            "button_slots": [{"id": i, "label": l} for i, l, _ in input_profiles.BUTTON_SLOTS],
            "action_options": [{"id": i, "label": l, "category": c} for i, l, c, _ in input_profiles.BUTTON_ACTIONS],
            "action_categories": [{"id": i, "label": l} for i, l in input_profiles.ACTION_CATEGORIES],
        }

    def _state(self) -> dict:
        prof = self._profile()
        profiles = self._profiles()
        ac = battery.ac_online()
        current_ppd = ppd.get_profile()
        mode = prof["mode"] or MODE_FOR_PPD.get(current_ppd or "")
        bounds = self._bounds()
        game_profiles = [
            {"appid": k, "name": v.get("name")} for k, v in profiles.items() if k != "default"
        ]
        end = battery.read_limit()
        return {
            "session_mode": "game" if self._in_gamescope() else "desktop",
            "live_power_w": info.power(),
            "desktop_profiles": self._desktop_profiles_state(),
            "desktop_controller_profiles": self._desktop_controller_profiles_state(),
            "desktop_overlay": session.overlay_status(self.plugin_dir, self.decky_home, self._proc_root),
            "running_apps": session.running_desktop_apps(self._proc_root),
            "mode": mode,
            "mode_saved": prof["mode"] is not None,
            "ppd": current_ppd,
            "platform_profile": sysio.read(info.PLATFORM_PROFILE),
            "epp": self._epp_state(mode),
            "ppt": ppt.read(),
            "custom": prof["custom"],
            "targets": self._targets("custom", prof["custom"]),
            "bounds": {k: list(v) for k, v in bounds.items()},
            "advanced": prof["advanced"],
            "ac_profiles": self.s.get("ac_profiles"),
            "ac_online": bool(ac),
            "active_power_source": "ac" if ac else "battery",
            "has_ac_profile": bool(self._base().get("ac")),
            "cpu_gpu": self._cpu_gpu_state(prof),
            "controller": self._controller_state(prof),
            "rgb": self._rgb_state(),
            "fan": self._fan_state(),
            "vrr": vrr.state(*bootvrr.support(), bootvrr.status()),
            "abm": {"supported": abm.path() is not None, "current": abm.read(), "saved": self.s.get("abm")},
            "scx": scx.read_state(),
            "update": self._update_state(),
            "experimental_controls": bool(self.s.get("experimental_controls")),
            "allow_40w": self.s.get("allow_40w"),
            "locked_by": self._locked_by(),
            "notice": self.notice,
            "per_game_profiles": self.s.get("per_game_profiles"),
            "active_game": self.active_game,
            "active_profile_key": self._resolved_key(),
            "game_profiles": game_profiles,
            "backend": {"name": self._backend(), "ryzenadj": self._ryzenadj_info()},
            "ac": battery.ac_online(),
            "battery": {
                "limit": end,
                "saved_limit": self.s.get("charge_end"),
                "full_once_pending": self.s.get("full_once_pending"),
                **battery.health(),
            },
        }

    @staticmethod
    def get_info() -> dict:
        try:
            return {"ok": True, **info.get_info()}
        except Exception as exc:
            return {"ok": False, "error": f"Unexpected error: {exc}"}

    def get_state(self) -> dict:
        with self.lock:
            try:
                return {"ok": True, **self._state()}
            except Exception as exc:
                self.log.exception("get_state failed")
                return {"ok": False, "error": f"Unexpected error: {exc}"}

    # ---- power controls -------------------------------------------------
    @_guard
    def set_mode(self, mode: str):
        if mode not in MODES:
            return f"Unknown mode {mode}"
        owner = self._locked_by()
        if mode in LOCKABLE and owner:
            return f"Locked: {owner} is managing TDP"
        self._edit_profile()["mode"] = mode
        self.s.save()
        self.notice = None
        return self._apply()

    @_guard
    def set_epp(self, mode: str, value: str | None):
        """CPU energy preference override for one mode; None = Auto (follows the mode)."""
        if mode not in MODES:
            return f"Unknown mode {mode}"
        if value is not None and value not in epp.CHOICES:
            return f"Unknown energy preference {value}"
        supported, reason = epp.support()
        if not supported:
            return reason
        self.s.set(epp_by_mode={**self._epp_overrides(), mode: value})
        return self._apply_epp() if mode == self._epp_mode() else None

    @_guard
    def set_custom(self, pl1: int, pl2: int | None = None, pl3: int | None = None):
        try:
            pl1 = int(pl1)
            pl2 = None if pl2 is None else int(pl2)
            pl3 = None if pl3 is None else int(pl3)
        except (TypeError, ValueError):
            return "Power limits must be whole numbers"
        bounds = self._bounds()
        pl1 = max(bounds["pl1"][0], min(bounds["pl1"][1], pl1))
        for name, val in (("pl2", pl2), ("pl3", pl3)):
            if val is not None and not bounds[name][0] <= val <= bounds[name][1]:
                return f"{name} must be between {bounds[name][0]} and {bounds[name][1]} W"
        if pl2 is not None and pl2 < pl1:
            return "pl2 must not be lower than pl1"
        if pl3 is not None and pl3 < (pl2 if pl2 is not None else pl1):
            return "pl3 must not be lower than pl2"
        prof = self._edit_profile()
        prof["custom"] = {"pl1": pl1, "pl2": pl2, "pl3": pl3}
        self.s.save()
        return self._apply() if prof["mode"] == "custom" else None

    @_guard
    def set_setting(self, key: str, value):
        if key == "advanced":
            self._edit_profile()["advanced"] = bool(value)
            self.s.save()
        elif key == "allow_40w":
            self.s.set(allow_40w=bool(value))
            return self._apply()
        elif key == "ac_profiles":
            self.s.set(ac_profiles=bool(value))
            self.notice = None
            return self._apply()
        elif key == "per_game_profiles":
            self.s.set(per_game_profiles=bool(value))
            return self._apply()
        elif key == "use_system_ryzenadj":
            self.s.set(use_system_ryzenadj=bool(value))
        elif key == "tdp_backend":
            return self._set_backend(value)
        elif key == "rgb_control":
            return self._set_rgb_control(bool(value))
        elif key == "check_updates":
            self.s.set(check_updates=bool(value))
        elif key == "experimental_controls":
            self.s.set(experimental_controls=bool(value))
        else:
            return f"Unknown setting {key}"

    def _set_rgb_control(self, on: bool) -> str | None:
        if not on:
            self.s.set(rgb_control=False)
            return None
        owner = self._rgb_locked_by()
        if owner:
            return f"Locked: {owner} is managing the lights"
        path = rgb.device()
        if path is None:
            return "RGB lights are not available on this device"
        if not self.s.get("rgb"):
            now = rgb.read(path)
            if any(v is None for k, v in now.items() if k != "speed"):
                return "Could not read the current light settings"
            self.s.set(rgb=now)
        self.s.set(rgb_control=True)
        return self._apply_rgb()

    @_guard
    def set_rgb(self, values: dict):
        """Partial {enabled, effect, brightness, color: [r, g, b], speed}; needs rgb_control on."""
        if not self.s.get("rgb_control"):
            return "Turn on light control first"
        owner = self._rgb_locked_by()
        if owner:
            return f"Locked: {owner} is managing the lights"
        path = rgb.device()
        if path is None:
            return "RGB lights are not available on this device"
        clean = rgb.validate(values, rgb.limits(path))
        if isinstance(clean, str):
            return clean
        self.s.set(rgb={**(self.s.get("rgb") or {}), **clean})
        return self._apply_rgb()

    @_guard
    def set_rgb_mode(self, mode: str):
        """static | battery | power; battery and power colour the lights from rgb_points."""
        if mode not in rgb.MODES:
            return f"Unknown light mode {mode}"
        self.s.set(rgb_mode=mode)
        return self._apply_rgb()

    @_guard
    def set_rgb_points(self, mode: str, points: list):
        """Replaces the colour points [{at, color: [r, g, b]}] of the battery or power mode."""
        path = rgb.device()
        max_color = rgb.limits(path)["max_color"] if path else 100
        clean = rgb.validate_points(mode, points, max_color)
        if isinstance(clean, str):
            return clean
        self.s.set(rgb_points={**{m: self._rgb_points(m) for m in rgb.POINT_MAX}, mode: clean})
        return self._apply_rgb()

    @_guard
    def set_rgb_blend(self, on: bool):
        if not isinstance(on, bool):
            return "Blend must be true or false"
        self.s.set(rgb_blend=on)
        return self._apply_rgb()

    @_guard
    def set_vrr_boot(self, on: bool):
        """Boot-time 30-120 Hz VRR range: on writes the boot entry (used from the next boot), off removes it."""
        if not isinstance(on, bool):
            return "VRR must be true or false"
        err = bootvrr.install() if on else bootvrr.remove()
        if err:
            self.log.warning("VRR boot %s failed: %s", "install" if on else "remove", err)
            return err
        self.log.info("VRR boot entry %s", "installed, active from the next restart" if on else "removed")
        return None

    @_guard
    def set_abm(self, level: int | None):
        """Display panel_power_savings (0..4), or None for Auto (leave to system)."""
        if level is not None and (isinstance(level, bool) or not isinstance(level, int) or level not in abm.ABM_LEVELS):
            return "ABM level must be between 0 and 4"
        if level is not None:
            if abm.path() is None:
                return "Panel power savings is not available on this device"
            try:
                abm.write(level)
            except OSError as exc:
                return f"Could not set panel power savings: {exc}"
        self.s.set(abm=level)
        if level is None:
            cur_ppd = ppd.get_profile()
            if cur_ppd:
                ppd.set_profile(cur_ppd)
        return None

    def uninstall(self) -> None:
        """Plugin removal: take the boot entry out again."""
        err = bootvrr.remove()
        if err:
            self.log.warning("VRR boot entry not removed: %s", err)

    # ---- fan setters ----------------------------------------------------
    def _set_fan(self, profile: str) -> str | None:
        reason = self._fan_unavailable()
        if reason:
            return reason
        self.s.set(fan_profile=profile)
        return self._apply_fan()

    @_guard
    def set_fan_profile(self, name: str):
        """default (firmware curve) | quiet | cool (preset curves)."""
        if name not in FAN_PROFILES:
            return f"Unknown fan profile {name}"
        return self._set_fan(name)

    @_guard
    def set_rumble(self, left: int | None, right: int | None):
        """Rumble strength of the active profile; (None, None) goes back to the default."""
        path = controller.device()
        if path is None:
            return "Controller settings are not available on this device"
        value = None
        if not (left is None and right is None):
            lo, hi = controller.rumble_range(path)
            value = {}
            for name, raw in (("left", left), ("right", right)):
                if isinstance(raw, float) and raw.is_integer():
                    raw = int(raw)
                if isinstance(raw, bool) or not isinstance(raw, int):
                    return "Rumble strength must be a whole number"
                if not lo <= raw <= hi:
                    return f"Rumble strength must be between {lo} and {hi}"
                value[name] = raw
        self._edit_profile()["rumble"] = value
        self.s.save()
        return self._apply_controller(self._profile())

    @_guard
    def set_button(self, button: str, value: str | None):
        """Remap M1 or M2 to one of the driver's options; None restores the original mapping."""
        path = controller.device()
        if path is None:
            return "Controller settings are not available on this device"
        if button not in controller.BUTTONS:
            return f"Unknown button {button}"
        wanted = dict(self.s.get("buttons"))
        original = dict(self.s.get("buttons_original"))
        if value is None:
            orig = original.get(button)
            try:
                if orig is not None and controller.button(path, button) != orig:
                    controller.set_button(path, button, orig)
            except OSError as exc:
                return f"Could not restore {button.upper()}: {exc}"
            wanted[button] = original[button] = None
            self.s.set(buttons=wanted, buttons_original=original)
            return None
        if value not in controller.options(path):
            return f"{value} is not a mapping this controller supports"
        if original.get(button) is None:
            original[button] = controller.button(path, button)
        wanted[button] = value
        self.s.set(buttons=wanted, buttons_original=original)
        return self._apply_controller(self._profile())

    def _apply_controller_target(self) -> str | None:
        saved = self.s.get("controller_target")
        if not saved:
            return None
        st = inputplumber.read_state()
        if st["available"] and st["current"] != saved:
            return inputplumber.set_target(saved)
        return None

    @_guard
    def set_controller_target(self, target: str):
        if target not in inputplumber.TARGETS:
            return f"Unknown controller target {target}"
        err = inputplumber.set_target(target)
        if err:
            return err
        self.s.set(controller_target=target)
        return None

    @_guard
    def set_controller_profile(self, profile: str):
        if self._steam_active():
            return "Steam is running; Steam Input manages the controller"
        err = inputplumber.set_profile(profile)
        if err:
            return err
        self._custom_input_profile_active = profile == "mouse"
        return None

    @_guard
    def set_cpu_gpu(self, key: str, value):
        """key: cpu_boost (bool|None), smt (bool|None) or gpu ({mode, min, max})."""
        owner = self._locked_by()
        if owner:
            return f"Locked: {owner} is managing power"
        if key in ("cpu_boost", "smt"):
            if value is not None:
                value = bool(value)
            avail = cpugpu.boost() if key == "cpu_boost" else cpugpu.smt()
            if value is not None and avail is None:
                return "CPU boost is not available" if key == "cpu_boost" else "SMT is not available"
        elif key == "cpu_cores":
            if value is not None:
                counts = cpugpu.core_counts()
                if counts is None:
                    return "CPU core parking is not available"
                total = counts[1]
                if isinstance(value, bool) or not isinstance(value, int) or not 2 <= value <= total:
                    return f"Active CPU cores must be between 2 and {total}"
        elif key == "cpu_max_mhz":
            if value is not None:
                rng = cpugpu.freq_range()
                if rng is None:
                    return "CPU frequency limit is not available"
                lo, hi = rng
                if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
                    return f"CPU max frequency must be between {lo} and {hi} MHz"
        elif key == "gpu":
            value = self._valid_gpu(value)
            if isinstance(value, str):
                return value
        else:
            return f"Unknown CPU/GPU setting {key}"
        self._edit_profile()[key] = value
        self.s.save()
        return self._apply_cpugpu(self._profile())

    @staticmethod
    def _valid_gpu(value) -> dict | str:
        auto = {"mode": "auto", "min": None, "max": None}
        mode = value.get("mode") if isinstance(value, dict) else None
        if mode == "auto":
            return auto
        if mode != "range":
            return "GPU clock mode must be auto or range"
        info = cpugpu.gpu()
        if info is None:
            return "GPU clock control is not available on this device"
        try:
            lo, hi = round(float(value["min"])), round(float(value["max"]))
        except (KeyError, TypeError, ValueError):
            return "GPU clocks must be whole MHz values"
        bounds = info["range"]
        for name, val in (("min", lo), ("max", hi)):
            if not bounds[0] <= val <= bounds[1]:
                return f"GPU {name} clock must be between {bounds[0]} and {bounds[1]} MHz"
        if lo > hi:
            return "GPU min clock must not be higher than the max"
        return {"mode": "range", "min": lo, "max": hi}

    def _set_backend(self, value) -> str | None:
        if value not in ("firmware", "ryzenadj"):
            return f"Unknown backend {value}"
        if value == self._backend():
            return None
        if value == "ryzenadj":
            if self._binary() is None:
                return "Install ryzenadj first"
            owner = self._locked_by()
            if owner:
                return f"Locked: {owner} is managing TDP"
            self.s.set(tdp_backend=value)
        else:
            self._leave_ryzenadj()
            self.s.set(tdp_backend=value)
        return self._apply()

    @_guard
    def set_active_game(self, appid: str | None, name: str | None = None):
        before = self._resolved_key()
        mode_before = self._profile()["mode"]
        self.active_game = {"appid": str(appid), "name": name} if appid else None
        if self.active_game and str(appid) in self._profiles():
            self._profiles()[str(appid)]["name"] = name or self._profiles()[str(appid)].get("name")
            self.s.save()
        self.notice = None
        err = self._apply() if self.s.get("per_game_profiles") else None
        if err:
            return err
        after = self._resolved_key()
        mode = self._profile()["mode"]
        return {
            "profile_changed": before != after,
            "profile_key": after,
            "mode_changed": mode != mode_before,
            "mode": mode,
        }

    @_guard
    def delete_game_profile(self, appid: str):
        appid = str(appid)
        if appid == "default" or appid not in self._profiles():
            return "No such game profile"
        del self._profiles()[appid]
        self.s.save()
        return self._apply() if self.s.get("per_game_profiles") else None

    @_guard
    def reset_ac_profile(self):
        base = self._base()
        if not base.get("ac"):
            return "No plugged-in profile to reset"
        del base["ac"]
        self.s.save()
        return self._apply()

    # ---- ryzenadj -------------------------------------------------------
    @_guard
    def install_ryzenadj(self):
        try:
            ryzenadj.install(self.runtime_dir)
        except ryzenadj.RyzenadjError as exc:
            return str(exc)
        self.s.set(ryzenadj_version=ryzenadj.VERSION)

    @_guard
    def remove_ryzenadj(self):
        if self._backend() == "ryzenadj":
            self._leave_ryzenadj()
            self.s.set(tdp_backend="firmware")
        ryzenadj.remove(self.runtime_dir)
        self.s.set(ryzenadj_version=None)
        return self._apply()

    # ---- battery --------------------------------------------------------
    @_guard
    def set_charge_limit(self, end: int):
        try:
            end = int(end)
        except (TypeError, ValueError):
            return "The charge limit must be a whole number"
        if not battery.MIN_END <= end <= 100:
            return f"The charge limit must be between {battery.MIN_END} and 100"
        self.s.set(charge_end=end, full_once_pending=False)
        return self._apply_battery()

    @_guard
    def charge_full_once(self):
        if self.s.get("charge_end") is None:
            self.s.set(charge_end=battery.read_limit() or 100)
        self.s.set(full_once_pending=True)
        return self._apply_battery()

    @_guard
    def cancel_full_once(self):
        self.s.set(full_once_pending=False)
        return self._apply_battery()

    # ---- sched_ext ------------------------------------------------------
    @_guard
    def set_scx(self, scheduler: str | None, mode: str | None = None):
        return scx.apply(scheduler, mode)

    # ---- desktop presets & overlay --------------------------------------
    @_guard
    def select_desktop_preset(self, key: str):
        dp = self._desktop_state_raw()
        if key not in dp["presets"]:
            return "No such desktop preset"
        dp["active"] = key
        self.s.save()
        self._refresh_desktop_match()
        return self._apply() if not self._in_gamescope() else None

    @_guard
    def save_desktop_preset(
        self,
        key: str | None,
        name: str,
        hue: int = 0,
        process_names: list[str] | None = None,
    ):
        clean_name = str(name or "").strip()
        if not clean_name:
            return "Preset name cannot be empty"
        if len(clean_name) > 40:
            return "Preset name must be 40 characters or fewer"
        rules = session.clean_process_names(process_names)
        dp = self._desktop_state_raw()
        presets = dp["presets"]
        hue_idx = int(hue or 0) % 8

        if not key:
            slug = re.sub(r"[^a-z0-9]+", "-", clean_name.lower()).strip("-") or "preset"
            candidate = slug
            suffix = 2
            while candidate in presets:
                candidate = f"{slug}-{suffix}"
                suffix += 1
            cloned = copy.deepcopy(self._base())
            cloned.pop("ac", None)
            cloned["name"] = clean_name
            cloned["hue"] = hue_idx
            cloned["process_names"] = rules
            presets[candidate] = cloned
            dp["active"] = candidate
            key = candidate
        else:
            if key not in presets:
                return "No such desktop preset"
            presets[key]["name"] = clean_name
            presets[key]["hue"] = hue_idx
            presets[key]["process_names"] = rules

        self.s.save()
        self._refresh_desktop_match()
        if not self._in_gamescope():
            err = self._apply()
            if err:
                return err
        return {"preset_key": key}

    @_guard
    def delete_desktop_preset(self, key: str):
        if key == "default":
            return "Cannot delete the default preset"
        dp = self._desktop_state_raw()
        presets = dp["presets"]
        if key not in presets:
            return "No such desktop preset"
        del presets[key]
        if dp["active"] == key:
            dp["active"] = "default"
        self.s.save()
        self._refresh_desktop_match()
        return self._apply() if not self._in_gamescope() else None

    @_guard
    def set_desktop_overlay(self, enabled: bool):
        if not isinstance(enabled, bool):
            return "Enabled must be a boolean"
        return session.set_overlay_enabled(enabled, self.plugin_dir, self.decky_home, self._proc_root)

    # ---- desktop controller profiles -----------------------------------
    @_guard
    def set_overlay_open(self, open_flag: bool):
        self._overlay_open = bool(open_flag)
        return self._sync_controller_profile()

    @_guard
    def select_controller_profile(self, key: str):
        if self._steam_active():
            return "Steam is running; Steam Input manages the controller"
        store = self._controller_profiles_raw()
        if key not in store["profiles"]:
            return "No such controller profile"
        store["active"] = key
        self._auto_controller_profile = None
        self._auto_controller_process = None
        self.s.save()
        return self._sync_controller_profile(force=True)

    @_guard
    def save_controller_profile(
        self,
        key: str | None,
        name: str,
        process_names: list[str] | None = None,
        base_key: str | None = None,
    ):
        clean_name = str(name or "").strip()
        if not clean_name:
            return "Profile name cannot be empty"
        if len(clean_name) > 40:
            return "Profile name must be 40 characters or fewer"
        rules = session.clean_process_names(process_names)
        store = self._controller_profiles_raw()
        profiles = store["profiles"]

        if not key:
            slug = re.sub(r"[^a-z0-9]+", "-", clean_name.lower()).strip("-") or "profile"
            candidate = slug
            suffix = 2
            while candidate in profiles:
                candidate = f"{slug}-{suffix}"
                suffix += 1
            if base_key and base_key in profiles:
                cloned = copy.deepcopy(profiles[base_key])
            else:
                cloned = input_profiles.builtin_default()
            cloned["name"] = clean_name
            cloned["builtin"] = False
            cloned["process_names"] = rules
            profiles[candidate] = cloned
            store["active"] = candidate
            key = candidate
        else:
            if key not in profiles:
                return "No such controller profile"
            profiles[key]["name"] = clean_name
            profiles[key]["process_names"] = rules

        self.s.save()
        if not self._steam_active():
            self._auto_controller_profile, self._auto_controller_process = session.match_preset(
                profiles, session.running_process_names(self._proc_root)
            )
        err = self._sync_controller_profile()
        if err:
            return err
        return {"profile_key": key}

    @_guard
    def delete_controller_profile(self, key: str):
        store = self._controller_profiles_raw()
        profiles = store["profiles"]
        if key not in profiles:
            return "No such controller profile"
        if profiles[key].get("builtin"):
            return "Built-in profiles cannot be deleted"
        del profiles[key]
        if store["active"] == key:
            store["active"] = "default"
        if self._auto_controller_profile == key:
            self._auto_controller_profile = None
            self._auto_controller_process = None
        self.s.save()
        return self._sync_controller_profile()

    @_guard
    def reset_controller_profile(self, key: str):
        store = self._controller_profiles_raw()
        profiles = store["profiles"]
        if key not in profiles:
            return "No such controller profile"
        if key == "default":
            profiles[key] = input_profiles.builtin_default()
        elif key == "mouse":
            profiles[key] = input_profiles.builtin_mouse()
        else:
            fresh = input_profiles.builtin_default()
            fresh["name"] = profiles[key]["name"]
            fresh["builtin"] = False
            fresh["process_names"] = list(profiles[key].get("process_names") or [])
            profiles[key] = fresh
        self.s.save()
        return self._sync_controller_profile(force=True)

    @_guard
    def set_controller_mapping(self, key: str, slot: str, value: str):
        store = self._controller_profiles_raw()
        profiles = store["profiles"]
        if key not in profiles:
            return "No such controller profile"
        prof = profiles[key]
        if slot == "left_stick":
            if value not in input_profiles.LEFT_STICK_IDS:
                return f"Unknown left stick mode {value}"
            prof["left_stick"] = value
        elif slot == "right_stick":
            if value not in input_profiles.RIGHT_STICK_IDS:
                return f"Unknown right stick mode {value}"
            prof["right_stick"] = value
        elif slot == "dpad":
            if value not in input_profiles.DPAD_IDS:
                return f"Unknown D-pad mode {value}"
            prof["dpad"] = value
        elif slot == "mouse_sensitivity":
            if isinstance(value, bool):
                return f"Invalid mouse sensitivity {value}"
            try:
                sens = int(value)
            except (TypeError, ValueError):
                return f"Invalid mouse sensitivity {value}"
            prof["mouse_sensitivity"] = input_profiles.clamp_mouse_sensitivity(sens)
        else:
            if slot not in input_profiles.BUTTON_SLOT_IDS:
                return f"Unknown controller slot {slot}"
            if not input_profiles.is_valid_action(value):
                return f"Unknown button action {value}"
            prof["buttons"][slot] = value
        self.s.save()
        return self._sync_controller_profile()

    # ---- self-updater ---------------------------------------------------
    def _update_state(self) -> dict:
        notes = self._update.get("release_notes")
        targets = updater.discover_targets(self.plugin_dir, self.decky_home, self.version)
        _min_ver, drift = updater.effective_version_info(targets, self.version)
        return {
            "current": self.version,
            "latest": self._update["latest"],
            "available": self._update["available"],
            "installed_version": self._update["installed_version"],
            "error": self._update["error"],
            "check_updates": self.s.get("check_updates"),
            "release_url": self._update["release_url"],
            "release_notes": notes or self._local_notes,
            "release_notes_version": (self._update.get("latest") if notes else self._local_notes_ver) or self.version,
            "targets": [t["kind"] for t in targets],
            "version_drift": drift,
        }

    @_guard
    def check_update(self, silent: bool = False):
        targets = updater.discover_targets(self.plugin_dir, self.decky_home, self.version)
        min_ver, drift = updater.effective_version_info(targets, self.version)
        try:
            res = updater.check(min_ver, version_drift=drift)
        except Exception as exc:
            if not silent:
                self._update["error"] = str(exc)
                return str(exc)
            self.log.debug("Silent update check failed: %s", exc)
            return None
        self._update.update(res)
        self._update["error"] = None
        return None

    @_guard
    def apply_update(self):
        targets = updater.discover_targets(self.plugin_dir, self.decky_home, self.version)
        min_ver, drift = updater.effective_version_info(targets, self.version)
        if not self._update.get("download_url"):
            try:
                res = updater.check(min_ver, version_drift=drift)
            except Exception as exc:
                self._update["error"] = str(exc)
                return str(exc)
            self._update.update(res)
        dl_url = self._update.get("download_url")
        if not dl_url:
            return "No update available"
        try:
            updater.install(
                dl_url,
                self.plugin_dir,
                self._update.get("digest"),
                targets=[t["path"] for t in targets],
            )
            updater.notify_updated_services(targets, self.decky_home)
        except Exception as exc:
            self._update["error"] = str(exc)
            return str(exc)
        self._update["installed_version"] = self._update["latest"]
        self._update["available"] = False
        self._update["error"] = None
        return None

    @_guard
    def restart_decky(self):
        updater.restart_decky()
