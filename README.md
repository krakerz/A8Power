# A8Power

A Decky Loader plugin for power and battery on the AMD MSI Claw A8: TDP, power profile, battery charge limit and battery health, from Steam's Quick Access Menu.

<table>
  <tr>
    <th width="20%">Power</th>
    <th width="20%">Battery</th>
    <th width="20%">Controller</th>
    <th width="20%">Information</th>
    <th width="20%">Advanced</th>
  </tr>
  <tr>
    <td valign="top"><img src="docs/tab-power.png" alt="Power tab" width="170"></td>
    <td valign="top"><img src="docs/tab-battery.png" alt="Battery tab" width="170"></td>
    <td valign="top"><img src="docs/tab-controller.png" alt="Controller tab" width="170"></td>
    <td valign="top"><img src="docs/tab-info.png" alt="Information tab" width="170"></td>
    <td valign="top"><img src="docs/tab-advanced.png" alt="Advanced tab" width="170"></td>
  </tr>
</table>

## Description

On the AMD Claw A8, A8Power sets TDP through the MSI firmware power limits (they apply while the `performance` power profile is active), switches the power-profiles-daemon profile and manages the battery charge limit, all from one panel. An upstream `ryzenadj` can optionally be downloaded as an alternative TDP backend.

TDP, CPU and GPU control stay locked while another TDP tool (SimpleDeckyTDP, PowerTools, ClawDeck, hhd, PowerStation) is active, so two tools never fight over the same limits.

**Status:** early release (0.7.0), written for the MSI Claw A8 and not yet tested on other devices.

## Features

- Four power modes: Eco and Balanced use the power profile only, Performance writes the MSI stock limits (28/40/48 W), Custom sets TDP from 7 to 35 W with optional separate slow and fast limits
- CPU boost, SMT, active CPU core count (core parking, keeping Zen 5 cores online first; gated under Experimental controls), CPU max frequency cap, and a GPU clock range (min and max, or Auto); they are part of the profile and locked like TDP while another tool is active
- CPU energy preference override per power mode (needs the amd-pstate driver in active mode); the daemon's value is handed back on Auto or when the plugin stops
- Controller rumble strength per profile, and single-key remapping of the M1 and M2 back buttons (with a restore option; keep the factory keys if you map the back buttons or key combos in Steam Input, since InputPlumber relies on them)
- Optional controller emulation picker when InputPlumber is running (Xbox Elite, DualSense Edge, Steam Deck), allowing the built-in gyro to work in Steam Input while keeping back paddles
- Joystick RGB lights (colour, effect, brightness, speed), off by default and never touched unless you turn it on; left alone while HueSync is active
- Light modes that colour the rings by battery level or power draw, with editable colour points
- Fan profiles (Default, Quiet, Cool); the factory curve is restored when you pick Default or the plugin stops
- Optional VRR from 30 Hz instead of 48 Hz for the A8's own screen (gated under Experimental controls; systemd-boot; GRUB, Fedora Atomic/Bazzite, Limine and rEFInd are experimental and untested; not SteamOS): takes effect after a restart; on systemd-boot the next boot is a one-time test that falls back to the normal entry if it fails; `bin/vrr-undo.sh` removes it by hand
- Display panel power savings (AMD ABM levels 0–4 or Auto) in Advanced → Display, re-applied after power profile changes so you can save battery or force it off in Eco mode
- Optional `sched_ext` CPU scheduler and mode picker (when `scx_loader` is available), switched live and saved to `/etc/scx_loader.toml` so it persists across reboots; hidden when unsupported
- In-plugin update checker and one-click updater from published GitHub releases (SHA-256 verified, atomic replace with rollback, and a Restart Decky button)
- Information tab: CPU, GPU, SSD and Wi-Fi temperatures, CPU and GPU clocks, CPU and package power, fan speeds
- Optional separate profile for when the charger is plugged in, switched automatically on plug and unplug (also per game)
- Per-game profiles with a default profile, applied when a game starts and restored when it exits
- Re-applies your settings after boot, resume and AC plug changes; follows power profile changes made elsewhere
- Optional `ryzenadj` backend, downloaded from its upstream release only when you confirm (not bundled, off by default)
- Experimental / risky controls toggle in Advanced (off by default) that gates 40 W TDP, 30–120 Hz VRR, and CPU core parking behind a confirmation warning
- Battery charge limit (80–100 %) and a one-time full charge (enforced while awake or in sleep; the EC may charge to 100 % while powered off or hibernated)
- Battery health summary: charge in mAh, capacity vs. design, power draw, voltage, status, time remaining, cycles and temperature when the battery reports them

## Dependencies

### Runtime

- Decky Loader
- power-profiles-daemon (for the power profile; `busctl` from systemd talks to it)
- Python 3 (stdlib only, as shipped with Decky)
- Optional: `scx_loader` (`org.scx.Loader` on the system bus) for the `sched_ext` CPU scheduler picker
- Optional: InputPlumber (`org.shadowblip.InputPlumber` on the system bus) for controller emulation / gyro switching
- Optional: network access for checking/installing A8Power updates from GitHub releases and downloading `ryzenadj` ([FlyGoat/RyzenAdj](https://github.com/FlyGoat/RyzenAdj), LGPL-3.0)

### Build

- Node.js and pnpm
- Python 3 and pytest, for the backend tests

## Installation

Download `A8Power-<version>.zip` from the latest GitHub release, extract the `A8Power` folder into the Decky plugins directory (`~/homebrew/plugins/`), then restart Decky. Once installed (0.5.0+), you can update directly from **Advanced → Updates**.

## Building from source

```
pnpm install && pnpm build
```

`scripts/package.sh` builds and writes `out/A8Power-<version>.zip` with this layout:

```
A8Power/
  bin/vrr-undo.sh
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

Open the Quick Access Menu and pick A8Power. Choose a power mode; with Custom, set the TDP slider and use Advanced for the slow and fast limits. Turn on "Per-game profile" to keep separate settings per game; "Reset to default" removes a game's profile. "Separate AC profile" keeps a second set of settings for when the charger is plugged in; "Reset plugged-in profile" drops it. In Battery, pick a charge limit or charge to 100 % once. The Advanced section holds the Experimental / risky controls toggle (gating 40 W TDP, 30–120 Hz VRR, and CPU core parking), the TDP backend (`ryzenadj`), RGB control, ABM panel power savings, the `sched_ext` CPU scheduler (when available), and plugin updates.

## FAQ

**Why does it run as root?** The power limits, the GPU clock range, CPU boost and SMT, the battery charge limit and the controller settings are all kernel sysfs files that only root may write. It doesn't read Steam login data or other private files, and it only writes outside sysfs when you turn on VRR from 30 Hz (see below), change the CPU scheduler (`/etc/scx_loader.toml`), or install a plugin update (replaces its own folder and restarts Decky).

**Does it download anything?** Two things, both verified against SHA-256:
- **Plugin updates:** checks published GitHub releases for `krakerz/A8Power` on startup (can be turned off in **Advanced → Updates**) and downloads `A8Power-<version>.zip` only when you click Update.
- **`ryzenadj`:** only when you confirm in Advanced — one pinned upstream release, checked against a fixed SHA-256 before use.

**How does "VRR from 30 Hz" work?** The A8's screen can refresh down to 30 Hz, but its EDID (the description the screen hands the GPU driver) says 48 Hz, so below 48 fps the driver doubles frames instead of matching them. The driver only reads that range at boot, so A8Power fixes it at boot: it writes a corrected copy of the EDID (only the four range bytes and their checksums change, and only for the validated panel) into a small extra initrd, `/boot/a8power-edid.img`, and adds its own boot entry, a copy of the one you booted with plus that initrd and `drm.edid_firmware=eDP-1:edid/a8power-30-120.bin`. Your existing entries are never edited and stay in the boot menu as a fallback. The first restart uses the new entry once; only when that boot really shows the 30–120 Hz range does it become the default. After a kernel update the entry is refreshed from the original. Turning the option off (or uninstalling the plugin) restores the previous default and deletes both files; `bin/vrr-undo.sh` does the same by hand.

**Which boot loaders work?** Only systemd-boot was tested on a real A8; the others are marked "experimental" in the plugin.
- systemd-boot: the extra entry is tried once on the first restart, then becomes the default after a working boot.
- GRUB: an extra menu entry in `custom.cfg`. It is tried once when GRUB can store that choice, otherwise pick it in the boot menu; it becomes the default only when GRUB is set to `GRUB_DEFAULT=saved`. Fedora-style GRUB gets its own entry file instead.
- Fedora Atomic / Bazzite: the screen description and kernel arguments go into a new rpm-ostree deployment. The previous deployment stays in the boot menu (or run `rpm-ostree rollback`).
- Limine: an extra entry at the end of `limine.conf`, picked in the boot menu. It only becomes the default if Limine remembers the last entry.
- rEFInd: an extra line in `refind_linux.conf`, picked from the kernel's sub-menu; it moves to the top once a boot with it works.
- SteamOS is not supported (read-only, A/B updated).

Where you pick the entry yourself (GRUB without a stored choice, Limine, rEFInd) you need the boot menu. Controller navigation in those menus is unconfirmed, so a USB keyboard may be needed. If the screen misbehaves, pick the normal entry there, or run `bin/vrr-undo.sh` from ssh or a TTY.

**Why is there no custom fan curve?** The fan controller caps the fan speed by CPU temperature: about 5,200 rpm below ~63 °C, about 7,200 rpm up to ~80 °C and about 8,000 rpm above. A curve can only choose a speed below that cap, so "100 % at 40 °C" still runs at ~5,200 rpm on a cool device. The presets (Quiet, Cool) work within the cap; a custom curve may come back if a firmware update lifts it.

**Can M1 and M2 be mapped to key combos (like `Ctrl+Shift+1`)?** Not through A8Power's back-button remap — the `hid-msi` driver only accepts a single key or gamepad button per paddle. Keep M1 and M2 on their factory keys (`KEY_RIGHTBRACE` / `KEY_LEFTBRACE`) so InputPlumber exposes them as L4 and R4, then bind the combo in Steam Input (**Controller Settings → Edit Layout → Buttons → L4/R4**, using **Add sub command** for the extra keys).

**Why does the Claw vibrate on Steam / QAM presses in Steam Deck emulation mode?** Steam sends a hardcoded Steam Deck button-click haptic pulse even when **Steam Haptics** is turned off, and InputPlumber forwards that pulse to the Claw's rumble motors. Use **DualSense Edge (gyro)** instead if you want gyro without the Steam/QAM vibration.

---

### Notes

Built and maintained with the help of AI.
