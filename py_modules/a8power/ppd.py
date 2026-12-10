"""power-profiles-daemon over the system bus via busctl (no Python D-Bus dependency)."""

from . import sysio

PROFILES = ("power-saver", "balanced", "performance")
# (destination, object path, interface); the daemon exposes either name.
_TARGETS = (
    ("net.hadess.PowerProfiles", "/net/hadess/PowerProfiles", "net.hadess.PowerProfiles"),
    (
        "org.freedesktop.UPower.PowerProfiles",
        "/org/freedesktop/UPower/PowerProfiles",
        "org.freedesktop.UPower.PowerProfiles",
    ),
)
_working: tuple[str, str, str] | None = None


def get_profile() -> str | None:
    global _working
    for target in ([_working] if _working else list(_TARGETS)):
        rc, out, _ = sysio.run(["busctl", "--system", "get-property", *target, "ActiveProfile"])
        if rc == 0 and '"' in out:
            _working = target
            return out.split('"')[1]
    _working = None
    return None


def set_profile(profile: str) -> str | None:
    """None on success, otherwise an error message."""
    if profile not in PROFILES:
        return f"Unknown power profile {profile}"
    if _working is None:
        get_profile()
    if _working is None:
        return "power-profiles-daemon is not reachable"
    rc, _, err = sysio.run(
        ["busctl", "--system", "set-property", *_working, "ActiveProfile", "s", profile]
    )
    return None if rc == 0 else f"Could not set power profile: {err.strip() or rc}"
