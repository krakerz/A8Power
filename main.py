import asyncio
import os
import sys
from pathlib import Path

import decky

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "py_modules"))

from a8power import ipc, session  # noqa: E402
from a8power.manager import Controller  # noqa: E402
from a8power.migrate import migrate_from_clawpower  # noqa: E402
from a8power.settings import resolve_shared_settings_dir  # noqa: E402

POLL_SECONDS = 5
LIGHT_SECONDS = 2  # battery/power light modes need a faster refresh than the main tick


class Plugin:
    controller: Controller | ipc.IpcControllerProxy
    _task: asyncio.Task | None = None
    _ipc_server: ipc.IpcServer | None = None
    _lock_fh = None

    def _make_controller(self) -> Controller:
        settings_dir = resolve_shared_settings_dir(decky.DECKY_PLUGIN_SETTINGS_DIR)
        return Controller(
            settings_dir,
            decky.DECKY_PLUGIN_RUNTIME_DIR,
            decky.DECKY_HOME,
            decky.logger,
            plugin_dir=os.path.dirname(os.path.abspath(__file__)),
            version=decky.DECKY_PLUGIN_VERSION,
        )

    async def _main(self):
        session.ensure_bin_executable(Path(os.path.dirname(os.path.abspath(__file__))))
        migrate_from_clawpower(decky.DECKY_PLUGIN_SETTINGS_DIR, decky.DECKY_PLUGIN_RUNTIME_DIR, decky.logger)
        sock_path = ipc.default_sock_path()
        lock_path = ipc.default_lock_path()
        self._lock_fh = ipc.acquire_lock(lock_path)
        if self._lock_fh is not None:
            self.controller = self._make_controller()
            await asyncio.to_thread(self.controller.startup)
            self._ipc_server = ipc.IpcServer(self.controller, sock_path, decky.logger)
            self._ipc_server.start()
        else:
            self.controller = ipc.IpcControllerProxy(
                sock_path,
                fallback_factory=self._make_controller,
                lock_path=lock_path,
                log=decky.logger,
            )
            decky.logger.info("Connected to existing A8Power daemon at %s", sock_path)
        self._task = asyncio.create_task(self._poll())
        if self.controller.s.get("check_updates"):
            asyncio.create_task(asyncio.to_thread(self.controller.check_update, True))
        decky.logger.info("A8Power loaded")

    async def _poll(self):
        elapsed = 0
        while True:
            await asyncio.sleep(LIGHT_SECONDS)
            elapsed += LIGHT_SECONDS
            if elapsed >= POLL_SECONDS:
                elapsed = 0
                await asyncio.to_thread(self.controller.tick)
            else:
                await asyncio.to_thread(self.controller.tick_lights)

    async def _unload(self):
        if self._task:
            self._task.cancel()
        if self._ipc_server is not None:
            self._ipc_server.stop()
            self._ipc_server = None
        if hasattr(self, "controller"):
            await asyncio.to_thread(self.controller.shutdown)
        ipc.release_lock(self._lock_fh)
        self._lock_fh = None
        decky.logger.info("A8Power unloaded")

    async def _uninstall(self):
        # Decky calls this on plugin removal (not on _unload); the controller may not exist if _main failed.
        if hasattr(self, "controller"):
            await asyncio.to_thread(self.controller.uninstall)
        else:
            from a8power import bootvrr

            await asyncio.to_thread(bootvrr.remove)

    async def get_version(self):
        return decky.DECKY_PLUGIN_VERSION

    async def get_state(self):
        return await asyncio.to_thread(self.controller.get_state)

    async def set_mode(self, mode: str):
        return await asyncio.to_thread(self.controller.set_mode, mode)

    async def set_epp(self, mode: str, value: str | None):
        return await asyncio.to_thread(self.controller.set_epp, mode, value)

    async def set_custom(self, pl1: int, pl2: int | None = None, pl3: int | None = None):
        return await asyncio.to_thread(self.controller.set_custom, pl1, pl2, pl3)

    async def set_setting(self, key: str, value):
        return await asyncio.to_thread(self.controller.set_setting, key, value)

    async def set_cpu_gpu(self, key: str, value=None):
        return await asyncio.to_thread(self.controller.set_cpu_gpu, key, value)

    async def set_rumble(self, left: int | None = None, right: int | None = None):
        return await asyncio.to_thread(self.controller.set_rumble, left, right)

    async def set_button(self, button: str, value: str | None = None):
        return await asyncio.to_thread(self.controller.set_button, button, value)

    async def set_controller_target(self, target: str):
        return await asyncio.to_thread(self.controller.set_controller_target, target)

    async def set_rgb(self, values: dict):
        return await asyncio.to_thread(self.controller.set_rgb, values)

    async def set_rgb_mode(self, mode: str):
        return await asyncio.to_thread(self.controller.set_rgb_mode, mode)

    async def set_rgb_points(self, mode: str, points: list):
        return await asyncio.to_thread(self.controller.set_rgb_points, mode, points)

    async def set_rgb_blend(self, on: bool):
        return await asyncio.to_thread(self.controller.set_rgb_blend, on)

    async def set_fan_profile(self, name: str):
        return await asyncio.to_thread(self.controller.set_fan_profile, name)

    async def set_vrr_boot(self, on: bool):
        return await asyncio.to_thread(self.controller.set_vrr_boot, on)

    async def set_abm(self, level: int | None = None):
        return await asyncio.to_thread(self.controller.set_abm, level)

    async def get_info(self):
        return await asyncio.to_thread(self.controller.get_info)

    async def set_active_game(self, appid: str | None, name: str | None = None):
        return await asyncio.to_thread(self.controller.set_active_game, appid, name)

    async def delete_game_profile(self, appid: str):
        return await asyncio.to_thread(self.controller.delete_game_profile, appid)

    async def reset_ac_profile(self):
        return await asyncio.to_thread(self.controller.reset_ac_profile)

    async def install_ryzenadj(self):
        return await asyncio.to_thread(self.controller.install_ryzenadj)

    async def remove_ryzenadj(self):
        return await asyncio.to_thread(self.controller.remove_ryzenadj)

    async def set_charge_limit(self, end: int):
        return await asyncio.to_thread(self.controller.set_charge_limit, end)

    async def charge_full_once(self):
        return await asyncio.to_thread(self.controller.charge_full_once)

    async def cancel_full_once(self):
        return await asyncio.to_thread(self.controller.cancel_full_once)

    async def set_scx(self, scheduler: str | None, mode: str | None = None):
        return await asyncio.to_thread(self.controller.set_scx, scheduler, mode)

    async def check_update(self):
        return await asyncio.to_thread(self.controller.check_update)

    async def apply_update(self):
        return await asyncio.to_thread(self.controller.apply_update)

    async def restart_decky(self):
        return await asyncio.to_thread(self.controller.restart_decky)

    async def select_desktop_preset(self, key: str):
        return await asyncio.to_thread(self.controller.select_desktop_preset, key)

    async def save_desktop_preset(
        self,
        key: str | None,
        name: str,
        hue: int = 0,
        process_names: list[str] | None = None,
    ):
        return await asyncio.to_thread(self.controller.save_desktop_preset, key, name, hue, process_names)

    async def delete_desktop_preset(self, key: str):
        return await asyncio.to_thread(self.controller.delete_desktop_preset, key)

    async def set_desktop_overlay(self, enabled: bool):
        return await asyncio.to_thread(self.controller.set_desktop_overlay, enabled)
