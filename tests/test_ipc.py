import threading

from a8power import ipc
from a8power.manager import Controller


def test_ipc_server_and_proxy_round_trip(dev, tmp_path):
    sock_path = tmp_path / "run" / "a8powerd.sock"
    lock_path = tmp_path / "run" / "a8powerd.lock"
    ctrl = Controller(
        str(tmp_path / "s"),
        str(tmp_path / "r"),
        str(tmp_path / "h"),
        plugin_dir=tmp_path / "plugin",
        version="1.1.0",
    )
    ctrl.startup()

    lock_fh = ipc.acquire_lock(lock_path)
    assert lock_fh is not None
    assert ipc.acquire_lock(lock_path) is None

    server = ipc.IpcServer(ctrl, sock_path)
    server.start()
    try:
        proxy = ipc.IpcControllerProxy(sock_path, lock_path=lock_path)
        assert proxy.version == "1.1.0"
        st = proxy.get_state()
        assert st["ok"] is True
        assert st["update"]["current"] == "1.1.0"

        res = proxy.set_mode("eco")
        assert res["ok"] is True
        assert res["state"]["mode"] == "eco"

        unknown = ipc.ipc_call(sock_path, "does_not_exist")
        assert unknown["ok"] is False
        assert "Unknown method" in unknown["error"]

        # Proxy settings check reads check_updates from daemon state
        assert proxy.s.get("check_updates") is True
    finally:
        server.stop()
        ipc.release_lock(lock_fh)


def test_ipc_proxy_failover_promotes_when_lock_freed(dev, tmp_path):
    sock_path = tmp_path / "run" / "a8powerd.sock"
    lock_path = tmp_path / "run" / "a8powerd.lock"

    def make_ctrl():
        return Controller(
            str(tmp_path / "s"),
            str(tmp_path / "r"),
            str(tmp_path / "h"),
            plugin_dir=tmp_path / "plugin",
            version="1.1.0",
        )

    proxy = ipc.IpcControllerProxy(sock_path, fallback_factory=make_ctrl, lock_path=lock_path)
    assert proxy.is_local is False
    # Socket doesn't exist, lock is free -> proxy promotes seamlessly to local owner
    st = proxy.get_state()
    assert st["ok"] is True
    assert proxy.is_local is True
    assert ipc.acquire_lock(lock_path) is None
    proxy.shutdown()
    # Lock released on shutdown
    fh = ipc.acquire_lock(lock_path)
    assert fh is not None
    ipc.release_lock(fh)


def test_ipc_server_concurrent_requests(dev, tmp_path):
    sock_path = tmp_path / "run" / "a8powerd.sock"
    ctrl = Controller(
        str(tmp_path / "s"),
        str(tmp_path / "r"),
        str(tmp_path / "h"),
        plugin_dir=tmp_path / "plugin",
        version="1.1.0",
    )
    server = ipc.IpcServer(ctrl, sock_path)
    server.start()
    results = []
    errors = []

    def worker():
        try:
            results.append(ipc.ipc_call(sock_path, "get_version"))
        except Exception as exc:
            errors.append(exc)

    try:
        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5)
        assert not errors
        assert len(results) == 8
        assert all(r == {"ok": True, "version": "1.1.0"} for r in results)
    finally:
        server.stop()


def test_find_gamepad_evdev_prefers_claw_and_skips_virtual(tmp_path):
    sys_in = tmp_path / "sys_input"
    dev_in = tmp_path / "dev_input"
    dev_in.mkdir()

    def make_ev(name: str, vendor: str, product: str, dev_name: str, abs_hex: str, key_hex: str):
        d = sys_in / name / "device"
        (d / "id").mkdir(parents=True)
        (d / "capabilities").mkdir(parents=True)
        (d / "id" / "vendor").write_text(vendor, encoding="utf-8")
        (d / "id" / "product").write_text(product, encoding="utf-8")
        (d / "name").write_text(dev_name, encoding="utf-8")
        (d / "capabilities" / "abs").write_text(abs_hex, encoding="utf-8")
        (d / "capabilities" / "key").write_text(key_hex, encoding="utf-8")
        (dev_in / name).write_bytes(b"")

    # BTN_EAST = 305 -> bit 305; ABS_RY = 4 -> bit 4 (0x10)
    key_east = f"{1 << 305:x}"
    make_ev("event0", "0000", "0001", "InputPlumber Virtual", "10", key_east)
    assert ipc.find_gamepad_evdev(sys_in, dev_in) == dev_in / "event0"

    make_ev("event1", "045e", "028e", "Generic USB Gamepad", "10", key_east)
    assert ipc.find_gamepad_evdev(sys_in, dev_in) == dev_in / "event1"

    make_ev("event2", "0db0", "1901", "MSI Claw Gamepad", "10", "0")
    assert ipc.find_gamepad_evdev(sys_in, dev_in) == dev_in / "event2"


def test_stream_gamepad_fd_parses_ry_deadzone_throttle_and_east():
    import os

    r_fd, w_fd = os.pipe()
    events = []
    stop = threading.Event()
    t = [0.0]

    def clock():
        return t[0]

    def pack(ev_type: int, code: int, value: int) -> bytes:
        return ipc.INPUT_EVENT_STRUCT.pack(0, 0, ev_type, code, value)

    payload = (
        pack(ipc.EV_ABS, ipc.ABS_RY, 5000)      # ~0.15 -> inside 0.22 deadzone, ignored
        + pack(ipc.EV_ABS, ipc.ABS_RY, 16384)   # ~0.50 -> emitted
        + pack(ipc.EV_ABS, ipc.ABS_RY, 20000)   # throttled at same t=0.0
        + pack(ipc.EV_KEY, ipc.BTN_EAST, 0)     # release ignored
        + pack(ipc.EV_KEY, ipc.BTN_EAST, 1)     # press emitted
        + pack(ipc.EV_ABS, ipc.ABS_RY, 0)       # return to center -> 0.0 emitted
    )
    os.write(w_fd, payload)
    os.close(w_fd)
    try:
        ipc._stream_gamepad_fd(
            r_fd,
            events.append,
            stop,
            abs_range=(-32768, 32767),
            clock=clock,
        )
    finally:
        os.close(r_fd)

    assert len(events) == 3
    assert events[0]["event"] == "ry" and abs(events[0]["value"] - 0.5) < 0.01
    assert events[1] == {"event": "east", "value": 1}
    assert events[2] == {"event": "ry", "value": 0.0}


def test_stream_gamepad_fd_emits_lx_ly_and_zero_on_release():
    import os

    r_fd, w_fd = os.pipe()
    events = []
    stop = threading.Event()
    t = [0.0]

    def clock():
        return t[0]

    def pack(ev_type: int, code: int, value: int) -> bytes:
        return ipc.INPUT_EVENT_STRUCT.pack(0, 0, ev_type, code, value)

    payload = (
        pack(ipc.EV_ABS, ipc.ABS_X, 4000)       # inside deadzone, ignored
        + pack(ipc.EV_ABS, ipc.ABS_Y, -4000)    # inside deadzone, ignored
        + pack(ipc.EV_ABS, ipc.ABS_X, -20000)   # deflected left -> emitted
        + pack(ipc.EV_ABS, ipc.ABS_Y, 16384)    # deflected down -> emitted
        + pack(ipc.EV_ABS, ipc.ABS_X, 0)        # return to center -> 0.0 once
        + pack(ipc.EV_ABS, ipc.ABS_X, 1000)     # still inside deadzone -> quiet
        + pack(ipc.EV_ABS, ipc.ABS_Y, 0)        # return to center -> 0.0 once
        + pack(ipc.EV_ABS, ipc.ABS_Y, -1000)    # still inside deadzone -> quiet
    )
    os.write(w_fd, payload)
    os.close(w_fd)
    try:
        ipc._stream_gamepad_fd(
            r_fd,
            events.append,
            stop,
            abs_range=(-32768, 32767),
            clock=clock,
        )
    finally:
        os.close(r_fd)

    assert len(events) == 4
    assert events[0] == {"event": "lx", "value": round(((-20000 + 32768) / 65535) * 2.0 - 1.0, 3)}
    assert events[1] == {"event": "ly", "value": round(((16384 + 32768) / 65535) * 2.0 - 1.0, 3)}
    assert events[2] == {"event": "lx", "value": 0.0}
    assert events[3] == {"event": "ly", "value": 0.0}


def test_subscribe_gamepad_streams_events_over_unix_socket(dev, tmp_path, monkeypatch):
    import json
    import socket

    sock_path = tmp_path / "run" / "a8powerd.sock"
    ctrl = Controller(
        str(tmp_path / "s"),
        str(tmp_path / "r"),
        str(tmp_path / "h"),
        plugin_dir=tmp_path / "plugin",
        version="1.1.0",
    )
    fake_ev = tmp_path / "event99"
    fake_ev.write_bytes(b"")

    def fake_stream(fd, send_event, stop_event, is_closed=None):
        send_event({"event": "ry", "value": 0.75})
        send_event({"event": "east", "value": 1})
        stop_event.wait(0.2)

    monkeypatch.setattr(ipc, "find_gamepad_evdev", lambda: fake_ev)
    monkeypatch.setattr(ipc, "_stream_gamepad_fd", fake_stream)

    server = ipc.IpcServer(ctrl, sock_path)
    server.start()
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as cli:
            cli.settimeout(3.0)
            cli.connect(str(sock_path))
            cli.sendall(json.dumps({"id": 7, "method": "subscribe_gamepad", "params": []}).encode() + b"\n")
            fh = cli.makefile("r", encoding="utf-8")
            ack = json.loads(fh.readline())
            ev1 = json.loads(fh.readline())
            ev2 = json.loads(fh.readline())
            assert ack == {"id": 7, "ok": True, "result": True}
            assert ev1 == {"event": "ry", "value": 0.75}
            assert ev2 == {"event": "east", "value": 1}
    finally:
        server.stop()
