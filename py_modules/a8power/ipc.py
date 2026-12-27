"""UNIX-socket RPC host, lockfile ownership, and failover proxy for shared daemon access."""

from __future__ import annotations

import fcntl
import json
import logging
import os
import select
import socket
import struct
import threading
import time
from pathlib import Path
from typing import IO, Any, Callable

from . import bootvrr

SOCK_ENV = "A8POWER_SOCK"
LOCK_ENV = "A8POWER_LOCK"
DEFAULT_SOCK = "/run/a8power/a8powerd.sock"
DEFAULT_LOCK = "/run/a8power/a8powerd.lock"
MAX_LINE_BYTES = 65536

EV_KEY = 0x01
EV_ABS = 0x03
BTN_EAST = 305
ABS_X = 0
ABS_Y = 1
ABS_RY = 4
INPUT_EVENT_STRUCT = struct.Struct("llHHi")
INPUT_ABSINFO_STRUCT = struct.Struct("iiiiii")
_EVIOCGABS_BASE = 0x80184540
EVIOCGABS_RY = _EVIOCGABS_BASE + ABS_RY
GAMEPAD_DEADZONE = 0.22
GAMEPAD_RY_INTERVAL = 0.025

ALLOWED_METHODS = frozenset(
    {
        "get_state",
        "get_info",
        "get_version",
        "set_mode",
        "set_epp",
        "set_custom",
        "set_setting",
        "set_cpu_gpu",
        "set_rumble",
        "set_button",
        "set_controller_target",
        "set_controller_profile",
        "set_rgb",
        "set_rgb_mode",
        "set_rgb_points",
        "set_rgb_blend",
        "set_fan_profile",
        "set_vrr_boot",
        "set_abm",
        "set_active_game",
        "delete_game_profile",
        "reset_ac_profile",
        "install_ryzenadj",
        "remove_ryzenadj",
        "set_charge_limit",
        "charge_full_once",
        "cancel_full_once",
        "set_scx",
        "check_update",
        "apply_update",
        "restart_decky",
        "select_desktop_preset",
        "save_desktop_preset",
        "delete_desktop_preset",
        "set_desktop_overlay",
        "select_controller_profile",
        "save_controller_profile",
        "delete_controller_profile",
        "reset_controller_profile",
        "set_controller_mapping",
        "set_overlay_open",
    }
)


class IpcError(OSError):
    pass


def default_sock_path() -> Path:
    return Path(os.environ.get(SOCK_ENV) or DEFAULT_SOCK)


def default_lock_path() -> Path:
    return Path(os.environ.get(LOCK_ENV) or DEFAULT_LOCK)


def acquire_lock(lock_path: Path) -> IO[str] | None:
    """Acquire an exclusive non-blocking lock; returns open handle or None if held elsewhere."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(lock_path, "a+", encoding="utf-8")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.close()
        return None
    except OSError:
        fh.close()
        raise
    return fh


def release_lock(fh: IO[str] | None) -> None:
    if fh is None:
        return
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    try:
        fh.close()
    except OSError:
        pass


def _peer_allowed(conn: socket.socket) -> bool:
    try:
        raw = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        _pid, uid, _gid = struct.unpack("3i", raw)
    except OSError:
        return False
    return uid == 0 or uid >= 1000 or uid == os.geteuid()


def _recv_line(conn: socket.socket) -> bytes | None:
    buf = bytearray()
    while len(buf) <= MAX_LINE_BYTES:
        chunk = conn.recv(min(4096, MAX_LINE_BYTES + 1 - len(buf)))
        if not chunk:
            break
        nl = chunk.find(b"\n")
        if nl != -1:
            buf.extend(chunk[:nl])
            return bytes(buf)
        buf.extend(chunk)
    if len(buf) > MAX_LINE_BYTES:
        raise ValueError("Request too large")
    return bytes(buf) if buf else None


def _parse_cap_mask(text: str) -> int:
    """Parse a Linux sysfs space-separated hex capability bitmask."""
    word_bits = struct.calcsize("L") * 8
    mask = 0
    for word in text.strip().split():
        mask = (mask << word_bits) | int(word, 16)
    return mask


def find_gamepad_evdev(
    sys_class_input: Path = Path("/sys/class/input"),
    dev_input: Path = Path("/dev/input"),
) -> Path | None:
    """Locate the physical gamepad evdev node supporting ABS_RY and BTN_EAST."""
    try:
        entries = sorted(
            (e for e in sys_class_input.iterdir() if e.name.startswith("event") and e.name[5:].isdigit()),
            key=lambda e: int(e.name[5:]),
        )
    except OSError:
        return None

    preferred: Path | None = None
    non_virtual: Path | None = None
    virtual: Path | None = None

    for entry in entries:
        dev_node = dev_input / entry.name
        if not dev_node.exists():
            continue
        dev_dir = entry / "device"
        try:
            abs_mask = _parse_cap_mask((dev_dir / "capabilities" / "abs").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (abs_mask & (1 << ABS_RY)) == 0:
            continue

        try:
            vendor = (dev_dir / "id" / "vendor").read_text(encoding="utf-8").strip().lower()
            product = (dev_dir / "id" / "product").read_text(encoding="utf-8").strip().lower()
        except OSError:
            vendor, product = "", ""

        if vendor == "0db0" and product == "1901":
            preferred = dev_node
            break

        try:
            key_mask = _parse_cap_mask((dev_dir / "capabilities" / "key").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (key_mask & (1 << BTN_EAST)) == 0:
            continue

        try:
            name = (dev_dir / "name").read_text(encoding="utf-8").strip().lower()
        except OSError:
            name = ""

        if "inputplumber" in name or "xbox elite" in name:
            if virtual is None:
                virtual = dev_node
        elif non_virtual is None:
            non_virtual = dev_node

    return preferred or non_virtual or virtual


def _get_abs_range(fd: int, code: int) -> tuple[int, int]:
    try:
        raw = bytearray(INPUT_ABSINFO_STRUCT.size)
        fcntl.ioctl(fd, _EVIOCGABS_BASE + code, raw, True)
        _val, min_v, max_v, _fuzz, _flat, _res = INPUT_ABSINFO_STRUCT.unpack(raw)
        if max_v > min_v:
            return min_v, max_v
    except OSError:
        pass
    return -32768, 32767


def _get_abs_ry_range(fd: int) -> tuple[int, int]:
    return _get_abs_range(fd, ABS_RY)


def _normalize_axis(value: int, min_v: int, max_v: int) -> float:
    if max_v <= min_v:
        return 0.0
    norm = ((value - min_v) / (max_v - min_v)) * 2.0 - 1.0
    return max(-1.0, min(1.0, norm))


def _stream_gamepad_fd(
    fd: int,
    send_event: Callable[[dict], None],
    stop_event: threading.Event,
    *,
    is_closed: Callable[[], bool] | None = None,
    abs_range: tuple[int, int] | None = None,
    deadzone: float = GAMEPAD_DEADZONE,
    ry_interval: float = GAMEPAD_RY_INTERVAL,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Read raw Linux input_event records from `fd` and emit normalized gamepad JSON events."""
    axis_specs = (
        (ABS_X, "lx", 3),
        (ABS_Y, "ly", 3),
        (ABS_RY, "ry", 4),
    )
    axis_map = {code: (name, digits) for code, name, digits in axis_specs}
    axis_ranges = {
        code: (abs_range if abs_range is not None else _get_abs_range(fd, code))
        for code, _, _ in axis_specs
    }
    axis_deflected = {code: False for code, _, _ in axis_specs}
    axis_last_send = {code: 0.0 for code, _, _ in axis_specs}
    ev_size = INPUT_EVENT_STRUCT.size
    buf = bytearray()

    while not stop_event.is_set():
        if is_closed is not None and is_closed():
            return
        try:
            ready, _, _ = select.select([fd], [], [], 0.025)
        except (OSError, ValueError):
            return
        if not ready:
            continue
        try:
            chunk = os.read(fd, ev_size * 16)
        except BlockingIOError:
            continue
        except OSError:
            return
        if not chunk:
            return
        buf.extend(chunk)
        while len(buf) >= ev_size:
            raw = bytes(buf[:ev_size])
            del buf[:ev_size]
            _sec, _usec, ev_type, code, value = INPUT_EVENT_STRUCT.unpack(raw)
            if ev_type == EV_KEY and code == BTN_EAST and value == 1:
                send_event({"event": "east", "value": 1})
            elif ev_type == EV_ABS and code in axis_map:
                event_name, digits = axis_map[code]
                min_v, max_v = axis_ranges[code]
                norm = _normalize_axis(value, min_v, max_v)
                if abs(norm) <= deadzone:
                    if axis_deflected[code]:
                        axis_deflected[code] = False
                        send_event({"event": event_name, "value": 0.0})
                else:
                    now = clock()
                    if not axis_deflected[code] or (now - axis_last_send[code]) >= ry_interval:
                        axis_deflected[code] = True
                        axis_last_send[code] = now
                        send_event({"event": event_name, "value": round(norm, digits)})


class IpcServer:
    """Newline-delimited JSON RPC server over a UNIX stream socket."""

    def __init__(self, controller: Any, sock_path: Path | None = None, log=None):
        self.controller = controller
        self.sock_path = Path(sock_path) if sock_path else default_sock_path()
        self.log = log or logging.getLogger("a8power.ipc")
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def start(self) -> None:
        self.sock_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.sock_path.parent.chmod(0o755)
        except OSError:
            pass
        self.sock_path.unlink(missing_ok=True)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(self.sock_path))
        os.chmod(self.sock_path, 0o666)
        srv.listen(16)
        srv.settimeout(0.5)
        self._sock = srv
        self._stop.clear()
        self._thread = threading.Thread(target=self._accept_loop, name="a8power-ipc", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        self.sock_path.unlink(missing_ok=True)

    def _accept_loop(self) -> None:
        assert self._sock is not None
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                if self._stop.is_set():
                    break
                continue
            threading.Thread(target=self._handle_conn, args=(conn,), daemon=True).start()

    def _send(self, conn: socket.socket, payload: dict) -> None:
        data = (json.dumps(payload) + "\n").encode("utf-8")
        conn.sendall(data)

    def _dispatch(self, method: str, args: list, kwargs: dict) -> dict:
        if method not in ALLOWED_METHODS:
            return {"ok": False, "error": f"Unknown method {method}"}
        if method == "get_version":
            return {"ok": True, "version": self.controller.version}
        fn = getattr(self.controller, method, None)
        if fn is None:
            return {"ok": False, "error": f"Unknown method {method}"}
        res = fn(*args, **kwargs)
        if isinstance(res, dict):
            return res
        return {"ok": True, "result": res}

    def _peer_closed(self, conn: socket.socket) -> bool:
        try:
            ready, _, _ = select.select([conn], [], [], 0)
            if not ready:
                return False
            data = conn.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT)
            return data == b""
        except BlockingIOError:
            return False
        except OSError:
            return True

    def _stream_gamepad(self, conn: socket.socket) -> None:
        def send_event(payload: dict) -> None:
            self._send(conn, payload)

        while not self._stop.is_set():
            if self._peer_closed(conn):
                return
            dev_path = find_gamepad_evdev()
            if dev_path is None:
                self._stop.wait(0.5)
                continue
            try:
                fd = os.open(str(dev_path), os.O_RDONLY | os.O_NONBLOCK)
            except OSError:
                self._stop.wait(0.5)
                continue
            try:
                _stream_gamepad_fd(
                    fd,
                    send_event,
                    self._stop,
                    is_closed=lambda: self._peer_closed(conn),
                )
            except OSError:
                return
            finally:
                try:
                    os.close(fd)
                except OSError:
                    pass
            if not self._stop.is_set():
                self._stop.wait(0.25)

    def _handle_conn(self, conn: socket.socket) -> None:
        with conn:
            conn.settimeout(10.0)
            if not _peer_allowed(conn):
                try:
                    self._send(conn, {"ok": False, "error": "Permission denied"})
                except OSError:
                    pass
                return
            try:
                line = _recv_line(conn)
                if not line:
                    return
                req = json.loads(line.decode("utf-8"))
                if not isinstance(req, dict):
                    self._send(conn, {"ok": False, "error": "Invalid request"})
                    return
                method = req.get("method")
                if method == "subscribe_gamepad":
                    ack: dict[str, Any] = {"ok": True, "result": True}
                    if "id" in req:
                        ack["id"] = req["id"]
                    self._send(conn, ack)
                    self._stream_gamepad(conn)
                    return
                args = req.get("args") or []
                kwargs = req.get("kwargs") or {}
                if not isinstance(method, str) or not isinstance(args, list) or not isinstance(kwargs, dict):
                    self._send(conn, {"ok": False, "error": "Invalid request"})
                    return
                reply = self._dispatch(method, args, kwargs)
            except Exception as exc:
                self.log.exception("IPC request failed")
                reply = {"ok": False, "error": str(exc)}
            try:
                self._send(conn, reply)
            except OSError:
                pass


def ipc_call(
    sock_path: Path,
    method: str,
    *args,
    timeout: float = 10.0,
    **kwargs,
) -> dict:
    payload = json.dumps({"method": method, "args": list(args), "kwargs": kwargs}) + "\n"
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as cli:
            cli.settimeout(timeout)
            cli.connect(str(sock_path))
            cli.sendall(payload.encode("utf-8"))
            line = _recv_line(cli)
    except (OSError, ValueError) as exc:
        raise IpcError(f"IPC call {method} failed: {exc}") from exc
    if not line:
        raise IpcError(f"IPC call {method} received empty response")
    try:
        resp = json.loads(line.decode("utf-8"))
    except ValueError as exc:
        raise IpcError(f"IPC call {method} received invalid JSON: {exc}") from exc
    if not isinstance(resp, dict):
        raise IpcError(f"IPC call {method} received non-object response")
    return resp


class _ProxySettings:
    def __init__(self, proxy: "IpcControllerProxy"):
        self._proxy = proxy

    def get(self, key: str, default=None):
        if key == "check_updates":
            st = self._proxy.get_state()
            if st.get("ok"):
                return bool((st.get("update") or {}).get("check_updates", True))
        return default


class IpcControllerProxy:
    """Drop-in Controller proxy forwarding RPCs to the lock-holding daemon, with failover."""

    def __init__(
        self,
        sock_path: Path | None = None,
        fallback_factory: Callable[[], Any] | None = None,
        lock_path: Path | None = None,
        log=None,
    ):
        self.sock_path = Path(sock_path) if sock_path else default_sock_path()
        self.lock_path = Path(lock_path) if lock_path else default_lock_path()
        self._fallback_factory = fallback_factory
        self.log = log or logging.getLogger("a8power.ipc")
        self._local: Any = None
        self._server: IpcServer | None = None
        self._lock_fh: IO[str] | None = None
        self._promo_lock = threading.Lock()
        self.s = _ProxySettings(self)

    @property
    def is_local(self) -> bool:
        return self._local is not None

    @property
    def version(self) -> str:
        if self._local is not None:
            return self._local.version
        try:
            res = self._call("get_version")
            return str(res.get("version") or "0.0.0")
        except IpcError:
            return "0.0.0"

    def _try_promote(self) -> bool:
        if self._fallback_factory is None:
            return False
        with self._promo_lock:
            if self._local is not None:
                return True
            fh = acquire_lock(self.lock_path)
            if fh is None:
                return False
            try:
                ctrl = self._fallback_factory()
                ctrl.startup()
                srv = IpcServer(ctrl, self.sock_path, self.log)
                srv.start()
            except Exception:
                release_lock(fh)
                raise
            self._lock_fh = fh
            self._local = ctrl
            self._server = srv
            self.s = ctrl.s
            self.log.info("Promoted IPC proxy to local hardware owner")
            return True

    def _call(self, method: str, *args, **kwargs) -> dict:
        if self._local is not None:
            if method == "get_version":
                return {"ok": True, "version": self._local.version}
            return getattr(self._local, method)(*args, **kwargs)
        try:
            return ipc_call(self.sock_path, method, *args, **kwargs)
        except IpcError as exc:
            if self._try_promote():
                if method == "get_version":
                    return {"ok": True, "version": self._local.version}
                return getattr(self._local, method)(*args, **kwargs)
            return {"ok": False, "error": str(exc)}

    def __getattr__(self, name: str):
        if name in ALLOWED_METHODS:
            return lambda *args, **kwargs: self._call(name, *args, **kwargs)
        raise AttributeError(name)

    def startup(self) -> None:
        return None

    def tick(self) -> None:
        if self._local is not None:
            self._local.tick()

    def tick_lights(self) -> None:
        if self._local is not None:
            self._local.tick_lights()

    def shutdown(self) -> None:
        if self._server is not None:
            self._server.stop()
            self._server = None
        if self._local is not None:
            self._local.shutdown()
            self._local = None
        release_lock(self._lock_fh)
        self._lock_fh = None

    def uninstall(self) -> None:
        if self._local is not None:
            self._local.uninstall()
        else:
            bootvrr.remove()
