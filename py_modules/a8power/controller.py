"""Gamepad rumble strength and M1/M2 back-button remaps (hid-msi sysfs, see NOTES).

gamepad_mode, mkeys_function and reset are never written: InputPlumber owns the controller.
"""

from . import sysio

HID = "/sys/bus/hid/devices"
DRIVER = "hid-msi"
BUTTONS = ("m1", "m2")
DEFAULT_RUMBLE = 100  # the driver's stock value for both motors


def device() -> str | None:
    for name in sysio.listdir(HID):
        path = f"{HID}/{name}"
        if (sysio.link_name(f"{path}/driver") or "").replace("_", "-") == DRIVER and sysio.exists(f"{path}/gamepad_mode"):
            return path
    return None


def rumble_range(path: str) -> tuple[int, int]:
    lo, _, hi = (sysio.read(f"{path}/rumble_intensity_range") or "").partition("-")
    try:
        return int(lo), int(hi)
    except ValueError:
        return 0, DEFAULT_RUMBLE


def rumble(path: str) -> tuple[int, int] | None:
    left = sysio.read_int(f"{path}/rumble_intensity_left")
    right = sysio.read_int(f"{path}/rumble_intensity_right")
    return None if left is None or right is None else (left, right)


def set_rumble(path: str, left: int, right: int) -> None:
    sysio.write(f"{path}/rumble_intensity_left", left)
    sysio.write(f"{path}/rumble_intensity_right", right)


def options(path: str) -> list[str]:
    return (sysio.read(f"{path}/button_mapping_options") or "").split()


def button(path: str, name: str) -> str | None:
    val = sysio.read(f"{path}/button_{name}")
    return "DISABLED" if val == "(not set)" else val


def set_button(path: str, name: str, value: str) -> None:
    sysio.write(f"{path}/button_{name}", value)
