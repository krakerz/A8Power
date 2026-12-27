# Changelog

## [Unreleased]

## [1.1.1] — 2026-12-27

### Fixed
- Restored execute permissions on `bin/` helpers (`a8power-desktop`, `a8powerd`, installer scripts) automatically on plugin startup and when enabling the Desktop Mode overlay, fixing `Permission denied` errors after updating from `1.0.1`.
- Detected non-`wayland-0` sockets (such as `wayland-1` on KDE Plasma 6) when launching the Desktop Mode overlay from the plugin.

## [1.1.0] — 2026-12-27

### Added
- Native Desktop Mode right-edge overlay drawer and system tray for CachyOS, Bazzite, and SteamOS, toggled with the Quick Settings button and navigated by controller, touchscreen, keyboard, or mouse.
- Independent Desktop Mode power presets with optional process rules that switch presets automatically when matching apps or games run and restore your active preset on exit.
- Independent Desktop Mode controller profiles with full MSI Claw A8 stick, D-Pad, trigger, face, and M1/M2 back-button remapping plus per-app auto-switching whenever Steam is closed.
- Standalone Desktop Mode installer and uninstaller scripts alongside a toggle in the Advanced tab to enable or disable the Desktop Mode overlay from Game Mode.

### Changed
- In-app updates now detect whether Desktop Mode, Decky Loader, or both are installed and update all active targets together without creating unused folders.

### Fixed
- Toggling the VRR range fix off and back on during the same boot session now succeeds instead of failing to locate the active boot entry.

## [1.0.1] — 2026-12-14

### Fixed
- The in-plugin changelog popup now formats Markdown headings, lists, bold text, and inline code instead of showing raw symbols.

## [1.0.0] — 2026-12-14

### Added
- In-plugin changelog viewer button in Updates showing release notes or the bundled changelog.

### Changed
- Graduated A8Power to 1.0.0 for stable daily use on the AMD MSI Claw A8.

## [0.7.0] — 2026-12-11

### Added
- Experimental / risky controls toggle in Advanced (off by default) gating 40 W TDP, 30–120 Hz VRR, and CPU core parking.
- Display panel power savings (AMD ABM levels 0–4 or Auto) in Advanced → Display, re-applied after power profile changes so Eco mode does not override it.
- Per-profile CPU core parking in the Power tab (keep 2 to all physical cores online, respecting SMT and keeping Zen 5 cores first).
- Per-profile CPU max frequency cap in the Power tab.

### Fixed
- Switching power profiles while CPU boost is off or cores are parked now temporarily restores them during the switch instead of failing with an error from the power-profiles daemon.
- Backend errors and actions are now logged to the plugin log file for easier troubleshooting.

## [0.6.0] — 2026-12-11

### Added
- Controller emulation picker in the Controller tab when InputPlumber is available, switching between Xbox Elite, DualSense Edge, and Steam Deck to enable the built-in gyro in Steam Input.

## [0.5.1] — 2026-12-11

### Fixed
- Update checks and downloads now fall back to the system CA certificate bundle when Decky's bundled Python has no certificates loaded.
- Update buttons disable while a check or install is in progress, and duplicate notifications are suppressed for a short cooldown.

## [0.5.0] — 2026-12-11

### Added
- CPU scheduler and mode picker in the Advanced tab when sched_ext is available, saved to the system configuration so it persists across reboots.
- In-plugin update checker and one-click updater from published GitHub releases, with startup checks and a Decky restart button.

## [0.4.0] — 2026-12-10

### Added
- Experimental VRR from 30 Hz on GRUB, Limine, rEFInd and Fedora Atomic (Bazzite), and the VRR undo script covers them too.

### Changed
- Information tab lists the CPU and GPU clocks first, then CPU power above package power.
- Back buttons show which key is the factory one, with a hint that changing it can break back buttons in Steam Input.

### Fixed
- CPU energy preference shows its full value and description instead of cutting them off.
- Light mode names and Information tab values no longer get cut off or split across lines.

## [0.3.0] — 2026-12-10

### Added
- Fan profiles (Default, Quiet, Cool).
- CPU energy preference per power mode (Performance to Power saving), or Auto.
- Battery charge in mAh (now, full and design).
- VRR from 30 Hz instead of 48 Hz on the A8's screen, applied from the next restart.
- CPU power and CPU clock in the Information tab.

### Changed
- Charge limit choices now range from 80 % to 100 %.
- The Information tab's GPU power row is now labelled Package power.

## [0.2.0] — 2026-12-09

### Added
- CPU boost toggle, saved per game.
- SMT toggle, saved per game.
- GPU clock range (min and max) with an Auto option, saved per game.
- Separate profiles for battery and plugged in, also per game.
- CPU boost, SMT and GPU clock settings are re-applied automatically if something else resets them.
- Controller rumble strength, saved per game.
- Remapping of the M1 and M2 back buttons, with a restore option.
- Joystick RGB lights (colour, effect, brightness, speed), optional and off by default, locked while HueSync is active.
- Information tab with temperatures, fan speeds and power.
- Light modes that colour the joystick rings by battery level or power draw, with adjustable colour points.

### Changed
- Custom mode scales the boost limits smoothly with the TDP when advanced limits are off.
- Tabbed panel with dropdowns.
- Renamed to A8Power.

## [0.1.0] — 2026-12-09

### Added
- Power modes Eco, Balanced, Performance and Custom with adjustable TDP (7–35 W) and optional separate slow and fast limits.
- Per-game power profiles with a default profile, switched automatically when a game starts or exits.
- Lock for TDP controls while SimpleDeckyTDP, PowerTools, ClawDeck, hhd or PowerStation is managing power.
- Optional ryzenadj TDP backend, downloaded on request from upstream with a checksum check and off by default.
- Battery charge limit presets (Off, 80 %, 90 %, custom) and a one-time charge to 100 %.
- Battery health card: health, power draw, voltage, status, time remaining, cycles and temperature when available.
- Quick Access Menu panel with toasts for applied changes.
