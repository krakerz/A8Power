# Changelog

## [Unreleased]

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
