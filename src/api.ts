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
  gpu_available: boolean;
  gpu_level: string | null;
  gpu_sclk: [number, number] | null;
  gpu_range: [number, number] | null;
  profile: { cpu_boost: boolean | null; smt: boolean | null; gpu: GpuSetting };
}

export type ButtonName = "m1" | "m2";

export interface RumbleValue {
  left: number;
  right: number;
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

export interface Info {
  cpu_temp: number | null;
  gpu_temp: number | null;
  gpu_power: number | null;
  gpu_clock_mhz: number | null;
  fans: number[];
  nvme_temp: number | null;
  wifi_temp: number | null;
  acpi_temps: number[];
  platform_profile: string | null;
  epp: string | null;
}

export interface ClawState {
  mode: Mode | null;
  mode_saved: boolean;
  ppd: string | null;
  platform_profile: string | null;
  epp: string | null;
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
  allow_40w: boolean;
  locked_by: string | null;
  notice: string | null;
  per_game_profiles: boolean;
  active_game: { appid: string; name: string | null } | null;
  active_profile_key: string;
  game_profiles: { appid: string; name: string | null }[];
  backend: { name: "firmware" | "ryzenadj"; ryzenadj: RyzenadjInfo };
  ac: boolean | null;
  battery: BatteryState;
}

export type Reply<T = object> = ({ ok: true; state: ClawState } & T) | { ok: false; error: string };
export type StateReply = ({ ok: true } & ClawState) | { ok: false; error: string };

export const getState = callable<[], StateReply>("get_state");
export const setMode = callable<[mode: Mode], Reply>("set_mode");
export const setCustom = callable<[pl1: number, pl2?: number | null, pl3?: number | null], Reply>("set_custom");
export const setSetting = callable<[key: string, value: unknown], Reply>("set_setting");
export const setCpuGpu = callable<[key: "cpu_boost" | "smt" | "gpu", value: boolean | null | GpuSetting], Reply>(
  "set_cpu_gpu",
);
export const setRumble = callable<[left: number | null, right: number | null], Reply>("set_rumble");
export const setButton = callable<[button: ButtonName, value: string | null], Reply>("set_button");
export const setRgb = callable<[values: Partial<RgbValues>], Reply>("set_rgb");
export const setRgbMode = callable<[mode: RgbMode], Reply>("set_rgb_mode");
export const setRgbPoints = callable<[mode: "battery" | "power", points: RgbPoint[]], Reply>("set_rgb_points");
export const setRgbBlend = callable<[on: boolean], Reply>("set_rgb_blend");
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

export const getVersion = callable<[], string>("get_version");
