import { callable } from "@decky/api";

export type Mode = "eco" | "balanced" | "performance" | "custom";

export interface PptRange {
  current: number | null;
  min: number;
  max: number;
}

export interface RyzenadjInfo {
  installed: boolean;
  version: string | null;
  source: "system" | "download" | null;
  use_system: boolean;
  system_available: boolean;
  source_url: string;
  download_url: string;
  download_version: string;
  license: string;
  license_url: string;
}

export interface BatteryState {
  limit: number | null;
  saved_limit: number | null;
  full_once_pending: boolean;
  health_pct: number | null;
  charge_now_mah: number | null;
  charge_full_mah: number | null;
  charge_design_mah: number | null;
  capacity: number | null;
  status: string | null;
  watts: number | null;
  voltage: number | null;
  seconds_remaining: number | null;
  cycles: number | null;
  temp_c: number | null;
}

export interface GpuSetting {
  mode: "auto" | "range";
  min: number | null;
  max: number | null;
}

export interface CpuGpuState {
  boost_available: boolean;
  boost: boolean | null;
  smt_available: boolean;
  smt: boolean | null;
  cores_available: boolean;
  cores_online: number | null;
  cores_total: number | null;
  freq_available: boolean;
  cpu_max_mhz: number | null;
  cpu_freq_range: [number, number] | null;
  gpu_available: boolean;
  gpu_level: string | null;
  gpu_sclk: [number, number] | null;
  gpu_range: [number, number] | null;
  profile: {
    cpu_boost: boolean | null;
    smt: boolean | null;
    cpu_cores: number | null;
    cpu_max_mhz: number | null;
    gpu: GpuSetting;
  };
}

export type ButtonName = "m1" | "m2";

export interface RumbleValue {
  left: number;
  right: number;
}

export interface ControllerEmulationState {
  available: boolean;
  current: string | null;
  saved: string | null;
  targets: string[];
}

export interface ControllerState {
  available: boolean;
  rumble: RumbleValue | null; // current hardware values
  rumble_profile: RumbleValue | null; // the active profile's value; null = untouched
  rumble_range: [number, number] | null;
  rumble_default: number;
  buttons: Record<ButtonName, string | null>; // current hardware mapping
  buttons_saved: Record<ButtonName, string | null>; // remap A8Power keeps applying; null = untouched
  buttons_original: Record<ButtonName, string | null>; // mapping before the first remap; null = none recorded
  options: string[];
  emulation: ControllerEmulationState;
}

export interface RgbValues {
  enabled: boolean | null;
  effect: string | null;
  brightness: number | null;
  color: [number, number, number] | null;
  speed: number | null;
}

export type RgbMode = "static" | "battery" | "power";

export interface RgbPoint {
  at: number; // battery %, or watts: the colour applies from this value up
  color: [number, number, number];
}

export interface RgbState {
  available: boolean;
  control: boolean;
  locked_by: string | null;
  current: RgbValues | null;
  saved: RgbValues | null;
  effects: string[];
  max_brightness: number | null;
  max_color: number | null;
  speed_range: [number, number] | null;
  mode: RgbMode;
  points: { battery: RgbPoint[]; power: RgbPoint[] }; // sorted by `at`, 1 to 8 each
  blend: boolean; // interpolate between points instead of stepping
  power_max: number; // highest `at` allowed in power mode (W); battery goes to 100
  live: { battery: number | null; power: number | null }; // the values being tracked
  computed: [number, number, number] | null; // colour for `live` in the current mode; null in static mode
}

export type FanProfile = "default" | "quiet" | "cool";

export interface FanCurve {
  temps: number[]; // 6 thresholds in °C, strictly ascending, 30 to 95
  duty: number[]; // 7 fan speeds in %, non-decreasing: duty[0] below temps[0], duty[i] from temps[i - 1] up
}

export interface FanState {
  available: boolean;
  reason: string | null; // why it is unavailable
  profile: FanProfile;
  active_curve: FanCurve; // the curve of the selected profile
  factory: FanCurve; // the firmware curve
  presets: Record<"default" | "quiet" | "cool", FanCurve>;
  live: { cpu_temp: number | null; duty_pct: number | null; rpm: [number | null, number | null] };
}

export interface VrrState {
  supported: boolean;
  reason: string | null; // why it is not supported
  installed: boolean; // the boot entry is written
  pending: boolean; // written, but this boot did not use it yet (restart needed)
  booted_with: boolean; // this boot came from the VRR boot entry
  is_default: boolean; // the VRR entry is now the default boot entry
  active: boolean; // the driver runs the 30-120 Hz range right now
  range: [number, number] | null; // the driver's active VRR range, when known
  loader: string | null; // detected boot loader
  experimental: boolean; // boot loader path not tested on hardware
  first_boot: "oneshot" | "menu" | "deploy"; // how the first boot with it happens
  can_default: boolean; // it can become (or stays) the default after a working boot
  menu_title: string | null; // the boot menu entry to pick ("menu")
  notice: string | null; // setup caveat to show as is
  base_missing: boolean; // the boot entry it was made from is gone
  panel: string | null;
}

export interface Info {
  cpu_temp: number | null;
  gpu_temp: number | null;
  cpu_power: number | null; // W, CPU cores only (RAPL); null on the first read
  cpu_clock_mhz: [number, number] | null; // [average, highest]
  gpu_power: number | null;
  gpu_clock_mhz: number | null;
  fans: number[];
  nvme_temp: number | null;
  wifi_temp: number | null;
  acpi_temps: number[];
  platform_profile: string | null;
  epp: string | null;
}

export type EppValue = "performance" | "balance_performance" | "balance_power" | "power";

export interface EppState {
  supported: boolean;
  reason: string | null; // why it is unavailable
  current: string | null; // what the CPU has now
  overrides: Record<Mode, EppValue | null>; // per mode, null = Auto
  choices: EppValue[];
  auto_value: EppValue | null; // what the power profile of the selected mode sets
}

export interface AbmState {
  supported: boolean;
  current: number | null;
  saved: number | null;
}

export interface ScxState {
  supported: boolean;
  current: string | null;
  mode: string | null;
  schedulers: string[];
  modes: string[];
  default_sched: string | null;
  default_mode: string | null;
}

export type SessionMode = "game" | "desktop";

export interface DesktopPresetSummary {
  key: string;
  name: string;
  hue: number;
  mode: Mode | null;
  pl1: number;
  pl2: number | null;
  pl3: number | null;
  process_names: string[];
  has_ac: boolean;
}

export interface DesktopProfilesState {
  active: string;
  effective: string;
  matched_process: string | null;
  presets: DesktopPresetSummary[];
}

export interface DesktopOverlayState {
  supported: boolean;
  binary_present: boolean;
  autostart: boolean;
  running: boolean;
  targets: ("decky" | "desktop")[];
  qam_shortcut: string;
}

export interface UpdateState {
  current: string;
  latest: string | null;
  available: boolean;
  installed_version: string | null;
  error: string | null;
  check_updates: boolean;
  release_url: string | null;
  release_notes: string | null;
  release_notes_version: string | null;
  targets?: ("decky" | "desktop")[];
  version_drift?: boolean;
}

export interface ClawState {
  mode: Mode | null;
  mode_saved: boolean;
  ppd: string | null;
  platform_profile: string | null;
  epp: EppState;
  ppt: Record<"pl1" | "pl2" | "pl3", PptRange> | null;
  custom: { pl1: number; pl2: number | null; pl3: number | null };
  targets: { pl1: number; pl2: number; pl3: number };
  bounds: Record<"pl1" | "pl2" | "pl3", [number, number]>;
  advanced: boolean;
  ac_profiles: boolean;
  ac_online: boolean;
  active_power_source: "ac" | "battery";
  has_ac_profile: boolean;
  cpu_gpu: CpuGpuState;
  controller: ControllerState;
  rgb: RgbState;
  fan: FanState;
  vrr: VrrState;
  abm: AbmState;
  scx: ScxState;
  update: UpdateState;
  experimental_controls: boolean;
  allow_40w: boolean;
  locked_by: string | null;
  notice: string | null;
  per_game_profiles: boolean;
  active_game: { appid: string; name: string | null } | null;
  active_profile_key: string;
  game_profiles: { appid: string; name: string | null }[];
  session_mode?: SessionMode;
  live_power_w?: number | null;
  desktop_profiles?: DesktopProfilesState;
  desktop_overlay?: DesktopOverlayState;
  backend: { name: "firmware" | "ryzenadj"; ryzenadj: RyzenadjInfo };
  ac: boolean | null;
  battery: BatteryState;
}

export type Reply<T = object> = ({ ok: true; state: ClawState } & T) | { ok: false; error: string };
export type StateReply = ({ ok: true } & ClawState) | { ok: false; error: string };

export const getState = callable<[], StateReply>("get_state");
export const setMode = callable<[mode: Mode], Reply>("set_mode");
export const setEpp = callable<[mode: Mode, value: EppValue | null], Reply>("set_epp");
export const setCustom = callable<[pl1: number, pl2?: number | null, pl3?: number | null], Reply>("set_custom");
export const setSetting = callable<[key: string, value: unknown], Reply>("set_setting");
export const setCpuGpu = callable<
  [key: "cpu_boost" | "smt" | "gpu" | "cpu_cores" | "cpu_max_mhz", value: boolean | number | null | GpuSetting],
  Reply
>("set_cpu_gpu");
export const setRumble = callable<[left: number | null, right: number | null], Reply>("set_rumble");
export const setButton = callable<[button: ButtonName, value: string | null], Reply>("set_button");
export const setControllerTarget = callable<[target: string], Reply>("set_controller_target");
export const setRgb = callable<[values: Partial<RgbValues>], Reply>("set_rgb");
export const setRgbMode = callable<[mode: RgbMode], Reply>("set_rgb_mode");
export const setRgbPoints = callable<[mode: "battery" | "power", points: RgbPoint[]], Reply>("set_rgb_points");
export const setRgbBlend = callable<[on: boolean], Reply>("set_rgb_blend");
export const setFanProfile = callable<[name: FanProfile], Reply>("set_fan_profile");
export const setVrrBoot = callable<[on: boolean], Reply>("set_vrr_boot");
export const setAbm = callable<[level: number | null], Reply>("set_abm");
export const getInfo = callable<[], ({ ok: true } & Info) | { ok: false; error: string }>("get_info");
export const setActiveGame = callable<
  [appid: string | null, name?: string | null],
  Reply<{ profile_changed?: boolean; profile_key?: string; mode_changed?: boolean; mode?: string | null }>
>("set_active_game");
export const deleteGameProfile = callable<[appid: string], Reply>("delete_game_profile");
export const resetAcProfile = callable<[], Reply>("reset_ac_profile");
export const installRyzenadj = callable<[], Reply>("install_ryzenadj");
export const removeRyzenadj = callable<[], Reply>("remove_ryzenadj");
export const setChargeLimit = callable<[end: number], Reply>("set_charge_limit");
export const chargeFullOnce = callable<[], Reply>("charge_full_once");
export const cancelFullOnce = callable<[], Reply>("cancel_full_once");
export const setScx = callable<[scheduler: string | null, mode?: string | null], Reply>("set_scx");
export const checkUpdate = callable<[], Reply>("check_update");
export const applyUpdate = callable<[], Reply>("apply_update");
export const restartDecky = callable<[], Reply>("restart_decky");
export const selectDesktopPreset = callable<[key: string], Reply>("select_desktop_preset");
export const saveDesktopPreset = callable<
  [key: string | null, name: string, hue?: number, process_names?: string[]],
  Reply<{ preset_key?: string }>
>("save_desktop_preset");
export const deleteDesktopPreset = callable<[key: string], Reply>("delete_desktop_preset");
export const setDesktopOverlay = callable<[enabled: boolean], Reply>("set_desktop_overlay");

export const getVersion = callable<[], string>("get_version");
