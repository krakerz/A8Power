# A8Power

A Decky Loader plugin for power and battery on the AMD MSI Claw A8: TDP, power profile, battery charge limit and battery health, from Steam's Quick Access Menu.

## Description

On the AMD Claw A8, A8Power sets TDP through the MSI firmware power limits (they apply while the `performance` power profile is active), switches the power-profiles-daemon profile and manages the battery charge limit, all from one panel. An upstream `ryzenadj` can optionally be downloaded as an alternative TDP backend.

TDP, CPU and GPU control stay locked while another TDP tool (SimpleDeckyTDP, PowerTools, ClawDeck, hhd, PowerStation) is active, so two tools never fight over the same limits.

**Status:** early release (0.2.0), written for the MSI Claw A8 and not yet tested on other devices.

## Features

- Four power modes: Eco and Balanced use the power profile only, Performance writes the MSI stock limits (28/40/48 W), Custom sets TDP from 7 to 35 W with optional separate slow and fast limits
- CPU boost and SMT toggles, and a GPU clock range (min and max, or Auto); they are part of the profile and locked like TDP while another tool is active
- CPU energy preference override per power mode (needs the amd-pstate driver in active mode); the daemon's value is handed back on Auto or when the plugin stops
- Controller rumble strength per profile, and remapping of the M1 and M2 back buttons (with a restore option)
- Joystick RGB lights (colour, effect, brightness, speed), off by default and never touched unless you turn it on; left alone while HueSync is active
- Light modes that colour the rings by battery level or power draw, with editable colour points
- Fan profiles (Default, Quiet, Cool); the factory curve is restored when you pick Default or the plugin stops
- Optional VRR from 30 Hz instead of 48 Hz for the A8's own screen (systemd-boot only): takes effect after a restart, and the next boot is a one-time test that falls back to the normal entry if it fails; `bin/vrr-undo.sh` removes it by hand
- Information tab: CPU, GPU, SSD and Wi-Fi temperatures, fan speeds, GPU power and clock
- Optional separate profile for when the charger is plugged in, switched automatically on plug and unplug (also per game)
- Per-game profiles with a default profile, applied when a game starts and restored when it exits
- Re-applies your settings after boot, resume and AC plug changes; follows power profile changes made elsewhere
- Optional `ryzenadj` backend, downloaded from its upstream release only when you confirm (not bundled, off by default)
- Battery charge limit (80–100 %) and a one-time full charge
- Battery health summary: charge in mAh, capacity vs. design, power draw, voltage, status, time remaining, cycles and temperature when the battery reports them

## Dependencies

### Runtime

- Decky Loader
- power-profiles-daemon (for the power profile; `busctl` from systemd talks to it)
- Python 3 (stdlib only, as shipped with Decky)
- Optional: network access to download `ryzenadj` ([FlyGoat/RyzenAdj](https://github.com/FlyGoat/RyzenAdj), LGPL-3.0)

### Build

- Node.js and pnpm
- Python 3 and pytest, for the backend tests

## Installation

Not released yet. Once released: download `A8Power-<version>.zip` and extract the `A8Power` folder into the Decky plugins directory (`~/homebrew/plugins/`), then restart Decky.

## Building from source

```
pnpm install && pnpm build
```

`scripts/package.sh` builds and writes `out/A8Power-<version>.zip` with this layout:

```
A8Power/
  dist/index.js
  main.py
  py_modules/
  plugin.json
  package.json
  LICENSE
  LICENSES/
  README.md
```

Checks: `pnpm exec tsc --noEmit` and `pytest`.

## Usage

Open the Quick Access Menu and pick A8Power. Choose a power mode; with Custom, set the TDP slider and use Advanced for the slow and fast limits. Turn on "Per-game profile" to keep separate settings per game; "Reset to default" removes a game's profile. "Separate AC profile" keeps a second set of settings for when the charger is plugged in; "Reset plugged-in profile" drops it. In Battery, pick a charge limit or charge to 100 % once. The Advanced section holds the `ryzenadj` backend, the 40 W opt-in and the system `ryzenadj` option.

## FAQ

**Why does it run as root?** The power limits, the GPU clock range, CPU boost and SMT, the battery charge limit and the controller settings are all kernel sysfs files that only root may write. It doesn't read Steam login data or other private files, and it doesn't change system startup.

**Does it download anything?** Only `ryzenadj`, and only after you turn that backend on in Advanced: one pinned upstream release, checked against a fixed SHA-256 before use. Nothing else is fetched.

---

### Notes

Built and maintained with the help of AI.
