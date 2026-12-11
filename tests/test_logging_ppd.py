import logging

from a8power import cpugpu, ppd
from a8power.manager import Controller


def test_guard_logs_returned_error_and_success(dev, tmp_path, caplog):
    log = logging.getLogger("a8power.test_guard")
    ctl = Controller(str(tmp_path / "s"), str(tmp_path / "r"), str(tmp_path / "h"), log=log)

    with caplog.at_level(logging.INFO, logger=log.name):
        bad = ctl.set_mode("bogus")
        good = ctl.set_mode("balanced")

    assert bad["ok"] is False
    assert good["ok"] is True
    assert any(r.levelno == logging.WARNING and "set_mode('bogus') failed:" in r.message for r in caplog.records)
    assert any(r.levelno == logging.INFO and "set_mode('balanced') ok" in r.message for r in caplog.records)


def test_set_ppd_retries_when_global_boost_is_off(dev, tmp_path, monkeypatch, caplog):
    log = logging.getLogger("a8power.test_ppd_boost")
    dev.put("sys/devices/system/cpu/cpufreq/boost", "0")
    attempts: list[tuple[str, bool | None]] = []

    def fake_set_profile(profile: str) -> str | None:
        boost_now = cpugpu.boost()
        attempts.append((profile, boost_now))
        if boost_now is False:
            return "Could not set power profile: Invalid argument"
        return None

    monkeypatch.setattr(ppd, "set_profile", fake_set_profile)
    ctl = Controller(str(tmp_path / "s"), str(tmp_path / "r"), str(tmp_path / "h"), log=log)

    with caplog.at_level(logging.INFO, logger=log.name):
        res = ctl.set_mode("balanced")

    assert res["ok"] is True
    assert attempts == [("balanced", False), ("balanced", True)]
    assert cpugpu.boost() is False  # restored after retry
    assert any("retrying with boost/cores temporarily restored" in r.message for r in caplog.records)


def test_set_ppd_retries_when_cores_are_parked(dev, tmp_path, monkeypatch):
    for i in range(4):
        if i > 0:
            dev.put(f"sys/devices/system/cpu/cpu{i}/online", "1")
        dev.put(f"sys/devices/system/cpu/cpu{i}/topology/thread_siblings_list", str(i))
    cpugpu.set_cores(2)
    assert cpugpu.core_counts() == (2, 4)

    attempts: list[tuple[str, tuple[int, int] | None]] = []

    def fake_set_profile(profile: str) -> str | None:
        cnt = cpugpu.core_counts()
        attempts.append((profile, cnt))
        if cnt is not None and cnt[0] < cnt[1]:
            return "Could not set power profile: Device or resource busy"
        return None

    monkeypatch.setattr(ppd, "set_profile", fake_set_profile)
    ctl = Controller(str(tmp_path / "s"), str(tmp_path / "r"), str(tmp_path / "h"))
    res = ctl.set_mode("balanced")

    assert res["ok"] is True
    assert attempts == [("balanced", (2, 4)), ("balanced", (4, 4))]
    assert cpugpu.core_counts() == (2, 4)  # re-parked after retry
