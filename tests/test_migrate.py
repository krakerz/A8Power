import logging
import os
import stat

from a8power.migrate import migrate_from_clawpower

LOG = logging.getLogger("test")


def _dirs(tmp_path):
    return tmp_path / "settings" / "A8Power", tmp_path / "data" / "A8Power"


def _old(tmp_path, settings="old", binary=b"old-bin"):
    s = tmp_path / "settings" / "ClawPower"
    b = tmp_path / "data" / "ClawPower" / "bin"
    s.mkdir(parents=True)
    b.mkdir(parents=True)
    if settings is not None:
        (s / "clawpower.json").write_text(settings)
    if binary is not None:
        (b / "ryzenadj").write_bytes(binary)
        os.chmod(b / "ryzenadj", 0o755)


def test_old_present_new_empty_is_copied(tmp_path):
    _old(tmp_path)
    sd, rd = _dirs(tmp_path)
    migrate_from_clawpower(str(sd), str(rd), LOG)
    assert (sd / "a8power.json").read_text() == "old"
    new_bin = rd / "bin" / "ryzenadj"
    assert new_bin.read_bytes() == b"old-bin"
    assert new_bin.stat().st_mode & stat.S_IXUSR
    assert (tmp_path / "settings" / "ClawPower" / "clawpower.json").exists()


def test_existing_new_files_are_untouched(tmp_path):
    _old(tmp_path)
    sd, rd = _dirs(tmp_path)
    (sd).mkdir(parents=True)
    (rd / "bin").mkdir(parents=True)
    (sd / "a8power.json").write_text("new")
    (rd / "bin" / "ryzenadj").write_bytes(b"new-bin")
    migrate_from_clawpower(str(sd), str(rd), LOG)
    assert (sd / "a8power.json").read_text() == "new"
    assert (rd / "bin" / "ryzenadj").read_bytes() == b"new-bin"


def test_nothing_to_migrate_is_a_noop(tmp_path):
    sd, rd = _dirs(tmp_path)
    migrate_from_clawpower(str(sd), str(rd), LOG)
    assert not sd.exists() and not rd.exists()


def test_settings_only(tmp_path):
    _old(tmp_path, binary=None)
    sd, rd = _dirs(tmp_path)
    migrate_from_clawpower(str(sd), str(rd), LOG)
    assert (sd / "a8power.json").exists() and not (rd / "bin" / "ryzenadj").exists()
