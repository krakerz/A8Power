//! Daemon state schema, view model, UI actions, and deterministic QA fixtures.

use std::collections::{BTreeMap, HashMap};
use std::time::Instant;

use serde::{Deserialize, Serialize};

/// Top-level state payload returned by `a8powerd` (`Controller._state()`).
#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct ClawState {
    pub mode: Option<String>,
    pub mode_saved: bool,
    pub ppd: Option<String>,
    pub platform_profile: Option<String>,
    pub live_power_w: Option<f64>,
    pub epp: EppState,
    pub ppt: Option<PptSet>,
    pub custom: CustomPpt,
    pub targets: PptTargets,
    pub bounds: PptBounds,
    pub advanced: bool,
    pub ac_profiles: bool,
    pub ac_online: bool,
    pub active_power_source: Option<String>,
    pub has_ac_profile: bool,
    pub cpu_gpu: CpuGpuState,
    pub controller: ControllerState,
    pub rgb: RgbState,
    pub fan: FanState,
    pub vrr: VrrState,
    pub abm: AbmState,
    pub scx: ScxState,
    pub update: UpdateState,
    pub experimental_controls: bool,
    pub allow_40w: bool,
    pub locked_by: Option<String>,
    pub notice: Option<String>,
    pub session_mode: Option<String>,
    pub per_game_profiles: bool,
    pub active_game: Option<ActiveGame>,
    pub active_profile_key: Option<String>,
    pub desktop_profiles: DesktopProfilesState,
    pub desktop_controller_profiles: DesktopControllerProfilesState,
    pub desktop_overlay: DesktopOverlayState,
    pub running_apps: Vec<String>,
    pub backend: BackendState,
    pub ac: Option<bool>,
    pub battery: BatteryState,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct ActiveGame {
    pub appid: String,
    pub name: Option<String>,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct PptRange {
    pub current: Option<f64>,
    pub min: f64,
    pub max: f64,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct PptSet {
    pub pl1: PptRange,
    pub pl2: PptRange,
    pub pl3: PptRange,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct CustomPpt {
    pub pl1: f64,
    pub pl2: Option<f64>,
    pub pl3: Option<f64>,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct PptTargets {
    pub pl1: f64,
    pub pl2: f64,
    pub pl3: f64,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(default)]
pub struct PptBounds {
    pub pl1: [f64; 2],
    pub pl2: [f64; 2],
    pub pl3: [f64; 2],
}

impl Default for PptBounds {
    fn default() -> Self {
        Self {
            pl1: [5.0, 35.0],
            pl2: [5.0, 45.0],
            pl3: [5.0, 53.0],
        }
    }
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct EppState {
    pub supported: bool,
    pub reason: Option<String>,
    pub current: Option<String>,
    pub overrides: BTreeMap<String, Option<String>>,
    pub choices: Vec<String>,
    pub auto_value: Option<String>,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct FanLive {
    pub cpu_temp: Option<f64>,
    pub duty_pct: Option<f64>,
    pub rpm: [Option<u32>; 2],
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct FanState {
    pub available: bool,
    pub reason: Option<String>,
    pub profile: Option<String>,
    pub live: FanLive,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct GpuSetting {
    pub mode: String,
    pub min: Option<u32>,
    pub max: Option<u32>,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct CpuGpuProfile {
    pub cpu_boost: Option<bool>,
    pub smt: Option<bool>,
    pub cpu_cores: Option<u32>,
    pub cpu_max_mhz: Option<u32>,
    pub gpu: GpuSetting,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct CpuGpuState {
    pub boost_available: bool,
    pub boost: Option<bool>,
    pub smt_available: bool,
    pub smt: Option<bool>,
    pub cores_available: bool,
    pub cores_online: Option<u32>,
    pub cores_total: Option<u32>,
    pub freq_available: bool,
    pub cpu_max_mhz: Option<u32>,
    pub cpu_freq_range: Option<[u32; 2]>,
    pub gpu_available: bool,
    pub gpu_level: Option<String>,
    pub gpu_sclk: Option<[u32; 2]>,
    pub gpu_range: Option<[u32; 2]>,
    pub profile: CpuGpuProfile,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct DesktopPreset {
    pub key: String,
    pub name: String,
    pub hue: u8,
    pub mode: Option<String>,
    pub pl1: Option<f64>,
    pub process_names: Vec<String>,
    pub has_ac: bool,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct DesktopProfilesState {
    pub active: Option<String>,
    pub effective: Option<String>,
    pub matched_process: Option<String>,
    pub presets: Vec<DesktopPreset>,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct CatalogOption {
    pub id: String,
    pub label: String,
    #[serde(default)]
    pub category: String,
}

fn default_mouse_sensitivity() -> i32 {
    800
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct DesktopControllerProfile {
    pub key: String,
    pub name: String,
    pub builtin: bool,
    pub process_names: Vec<String>,
    pub left_stick: String,
    pub right_stick: String,
    pub dpad: String,
    #[serde(default = "default_mouse_sensitivity")]
    pub mouse_sensitivity: i32,
    pub buttons: HashMap<String, String>,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct DesktopControllerProfilesState {
    pub available: bool,
    pub steam_running: bool,
    pub overlay_open: bool,
    pub active: String,
    pub effective: String,
    pub auto_matched: Option<String>,
    pub auto_process: Option<String>,
    pub profiles: Vec<DesktopControllerProfile>,
    pub left_stick_options: Vec<CatalogOption>,
    pub right_stick_options: Vec<CatalogOption>,
    pub dpad_options: Vec<CatalogOption>,
    pub button_slots: Vec<CatalogOption>,
    pub action_options: Vec<CatalogOption>,
    #[serde(default)]
    pub action_categories: Vec<CatalogOption>,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct DesktopOverlayState {
    pub supported: bool,
    pub binary_present: bool,
    pub autostart: bool,
    pub running: bool,
    pub targets: Vec<String>,
    pub qam_shortcut: Option<String>,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct BatteryState {
    pub limit: Option<u32>,
    pub saved_limit: Option<u32>,
    pub full_once_pending: bool,
    pub health_pct: Option<f64>,
    pub charge_now_mah: Option<u32>,
    pub charge_full_mah: Option<u32>,
    pub charge_design_mah: Option<u32>,
    pub capacity: Option<u32>,
    pub status: Option<String>,
    pub watts: Option<f64>,
    pub voltage: Option<f64>,
    pub seconds_remaining: Option<u64>,
    pub cycles: Option<u32>,
    pub temp_c: Option<f64>,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct RumbleValue {
    pub left: u32,
    pub right: u32,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct ControllerEmulationState {
    pub available: bool,
    pub current: Option<String>,
    pub saved: Option<String>,
    pub targets: Vec<String>,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct InputProfileState {
    pub available: bool,
    pub current: Option<String>,
    pub profiles: Vec<String>,
    pub steam_running: bool,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct ControllerState {
    pub available: bool,
    pub rumble: Option<RumbleValue>,
    pub rumble_profile: Option<RumbleValue>,
    pub rumble_range: Option<[u32; 2]>,
    pub rumble_default: u32,
    pub buttons: BTreeMap<String, Option<String>>,
    pub buttons_saved: BTreeMap<String, Option<String>>,
    pub options: Vec<String>,
    pub emulation: ControllerEmulationState,
    pub input_profile: InputProfileState,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct RgbValues {
    pub enabled: Option<bool>,
    pub effect: Option<String>,
    pub brightness: Option<u32>,
    pub color: Option<[u8; 3]>,
    pub speed: Option<u32>,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct RgbState {
    pub available: bool,
    pub control: bool,
    pub locked_by: Option<String>,
    pub current: Option<RgbValues>,
    pub saved: Option<RgbValues>,
    pub effects: Vec<String>,
    pub max_brightness: Option<u32>,
    pub mode: Option<String>,
    pub blend: bool,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct VrrState {
    pub supported: bool,
    pub enabled: bool,
    pub installed: bool,
    pub boot_enabled: bool,
    pub active: bool,
    pub min_hz: Option<u32>,
    pub max_hz: Option<u32>,
    pub range: Option<[u32; 2]>,
    pub loader: Option<String>,
    pub reason: Option<String>,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct AbmState {
    pub supported: bool,
    pub current: Option<u32>,
    pub saved: Option<u32>,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct ScxState {
    pub available: bool,
    pub supported: bool,
    pub schedulers: Vec<String>,
    pub current: Option<String>,
    pub modes: Vec<String>,
    pub mode: Option<String>,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct RyzenadjInfo {
    pub installed: bool,
    pub version: Option<String>,
    pub source: Option<String>,
    pub use_system: bool,
    pub system_available: bool,
    pub download_version: Option<String>,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct BackendState {
    pub name: Option<String>,
    pub ryzenadj: RyzenadjInfo,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct UpdateState {
    pub current: String,
    pub latest: Option<String>,
    pub available: bool,
    pub installed_version: Option<String>,
    pub error: Option<String>,
    pub check_updates: bool,
    pub targets: Vec<String>,
    pub version_drift: bool,
}

/// Primary navigation tabs inside the side overlay drawer.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Hash)]
pub enum Tab {
    #[default]
    Power,
    Presets,
    Battery,
    Controller,
    System,
}

impl Tab {
    pub const ALL: [Tab; 5] = [
        Tab::Power,
        Tab::Presets,
        Tab::Battery,
        Tab::Controller,
        Tab::System,
    ];

    #[must_use]
    pub fn label(self) -> &'static str {
        match self {
            Tab::Power => "Power",
            Tab::Presets => "Presets",
            Tab::Battery => "Battery",
            Tab::Controller => "Controller",
            Tab::System => "System",
        }
    }

    #[must_use]
    pub fn index(self) -> usize {
        match self {
            Tab::Power => 0,
            Tab::Presets => 1,
            Tab::Battery => 2,
            Tab::Controller => 3,
            Tab::System => 4,
        }
    }

    #[must_use]
    pub fn next(self) -> Tab {
        Self::ALL[(self.index() + 1) % Self::ALL.len()]
    }

    #[must_use]
    pub fn prev(self) -> Tab {
        Self::ALL[(self.index() + Self::ALL.len() - 1) % Self::ALL.len()]
    }
}

/// Active text field inside the inline preset editor.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum EditorField {
    #[default]
    Name,
    ProcessRule,
    Hue,
}

/// Inline editor state for creating or updating a desktop preset.
#[derive(Clone, Debug, Default)]
pub struct PresetEditor {
    pub key: Option<String>,
    pub name: String,
    pub process_rule: String,
    pub hue: u8,
    pub field: EditorField,
}

/// Active text field inside the inline controller profile editor.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum ControllerEditorField {
    #[default]
    Name,
    ProcessRule,
}

/// Text field edited by the built-in on-screen keyboard modal.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum OskTarget {
    PresetName,
    PresetProcessRule,
    ControllerName,
    ControllerProcessRule,
}

/// Key action emitted by the built-in on-screen keyboard modal.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum OskKey {
    Char(char),
    Shift,
    Backspace,
    Space,
    Clear,
    Done,
}

/// State for the built-in touch and D-pad on-screen keyboard modal.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct OskState {
    pub target: OskTarget,
    pub title: String,
    pub shift: bool,
    pub row: usize,
    pub col: usize,
}

impl OskState {
    pub const ROW_COUNT: usize = 5;

    #[must_use]
    pub fn new(target: OskTarget) -> Self {
        let title = match target {
            OskTarget::PresetName => "Preset Name",
            OskTarget::PresetProcessRule => "Process Rule",
            OskTarget::ControllerName => "Profile Name",
            OskTarget::ControllerProcessRule => "Auto-Switch Apps",
        };
        Self {
            target,
            title: title.to_owned(),
            shift: false,
            row: 1,
            col: 0,
        }
    }

    #[must_use]
    pub fn row_len(row: usize) -> usize {
        if row == 4 {
            3
        } else {
            10
        }
    }

    #[must_use]
    pub fn row_keys(row: usize, shift: bool) -> Vec<(String, OskKey)> {
        let ch_key = |c: char| (c.to_string(), OskKey::Char(c));
        let letter = |c: char| {
            let out = if shift { c.to_ascii_uppercase() } else { c };
            (out.to_string(), OskKey::Char(out))
        };
        match row {
            0 => ['1', '2', '3', '4', '5', '6', '7', '8', '9', '0']
                .into_iter()
                .map(ch_key)
                .collect(),
            1 => ['q', 'w', 'e', 'r', 't', 'y', 'u', 'i', 'o', 'p']
                .into_iter()
                .map(letter)
                .collect(),
            2 => {
                let mut v: Vec<(String, OskKey)> = ['a', 's', 'd', 'f', 'g', 'h', 'j', 'k', 'l']
                    .into_iter()
                    .map(letter)
                    .collect();
                v.push(ch_key(if shift { '_' } else { '-' }));
                v
            }
            3 => {
                let mut v = Vec::with_capacity(10);
                v.push(("SHF".to_owned(), OskKey::Shift));
                for c in ['z', 'x', 'c', 'v', 'b', 'n', 'm'] {
                    v.push(letter(c));
                }
                v.push(ch_key(if shift { '.' } else { ',' }));
                v.push(("DEL".to_owned(), OskKey::Backspace));
                v
            }
            _ => vec![
                ("Space".to_owned(), OskKey::Space),
                ("Clear".to_owned(), OskKey::Clear),
                ("Done".to_owned(), OskKey::Done),
            ],
        }
    }

    pub fn move_up(&mut self) {
        self.row = if self.row == 0 {
            Self::ROW_COUNT - 1
        } else {
            self.row - 1
        };
        let max_col = Self::row_len(self.row) - 1;
        if self.col > max_col {
            self.col = max_col;
        }
    }

    pub fn move_down(&mut self) {
        self.row = (self.row + 1) % Self::ROW_COUNT;
        let max_col = Self::row_len(self.row) - 1;
        if self.col > max_col {
            self.col = max_col;
        }
    }

    pub fn move_left(&mut self) {
        let len = Self::row_len(self.row);
        self.col = if self.col == 0 { len - 1 } else { self.col - 1 };
    }

    pub fn move_right(&mut self) {
        let len = Self::row_len(self.row);
        self.col = (self.col + 1) % len;
    }

    #[must_use]
    pub fn current_key(&self) -> OskKey {
        let keys = Self::row_keys(self.row, self.shift);
        let idx = self.col.min(keys.len().saturating_sub(1));
        keys.get(idx).map_or(OskKey::Done, |(_, k)| *k)
    }
}

/// Inline editor state for creating or updating a desktop controller profile.
#[derive(Clone, Debug, Default)]
pub struct ControllerProfileEditor {
    pub key: Option<String>,
    pub base_key: Option<String>,
    pub name: String,
    pub process_rule: String,
    pub field: ControllerEditorField,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum RemapModifier {
    Ctrl,
    Shift,
    Alt,
    Meta,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ButtonRemapEditor {
    pub profile_key: String,
    pub slot_id: String,
    pub slot_label: String,
    pub category: String,
    pub action_id: String,
    pub ctrl: bool,
    pub shift: bool,
    pub alt: bool,
    pub meta: bool,
}

impl ButtonRemapEditor {
    #[must_use]
    pub fn from_binding(
        dcp: &DesktopControllerProfilesState,
        profile_key: String,
        slot_id: String,
        slot_label: String,
        current_value: &str,
    ) -> Self {
        let mut ctrl = false;
        let mut shift = false;
        let mut alt = false;
        let mut meta = false;
        let mut action_id = current_value.to_owned();

        if let Some(rest) = current_value.strip_prefix("combo:") {
            let mut base_tok: Option<&str> = None;
            let mut last_tok: Option<&str> = None;
            for raw in rest.split('+') {
                let tok = raw.trim();
                if tok.is_empty() {
                    continue;
                }
                last_tok = Some(tok);
                match tok {
                    "KeyLeftCtrl" | "KeyRightCtrl" => ctrl = true,
                    "KeyLeftShift" | "KeyRightShift" => shift = true,
                    "KeyLeftAlt" | "KeyRightAlt" => alt = true,
                    "KeyLeftMeta" | "KeyRightMeta" => meta = true,
                    _ => base_tok = Some(tok),
                }
            }
            if let Some(tok) = base_tok.or(last_tok) {
                if let Some(mapped) = combo_token_to_action_id(tok, &dcp.action_options) {
                    action_id = mapped;
                }
            }
        }

        let category = dcp
            .action_options
            .iter()
            .find(|o| o.id == action_id && !o.category.is_empty())
            .map(|o| o.category.clone())
            .or_else(|| {
                effective_action_categories(dcp)
                    .into_iter()
                    .next()
                    .map(|c| c.id)
            })
            .unwrap_or_else(|| "presets".to_owned());

        Self {
            profile_key,
            slot_id,
            slot_label,
            category,
            action_id,
            ctrl,
            shift,
            alt,
            meta,
        }
    }

    #[must_use]
    pub fn supports_combo(&self) -> bool {
        action_combo_token(&self.action_id).is_some()
    }

    #[must_use]
    pub fn build_action_id(&self) -> String {
        if !(self.ctrl || self.shift || self.alt || self.meta) {
            return self.action_id.clone();
        }
        let Some(base) = action_combo_token(&self.action_id) else {
            return self.action_id.clone();
        };
        let mut tokens: Vec<&str> = Vec::with_capacity(5);
        for (enabled, tok) in [
            (self.ctrl, "KeyLeftCtrl"),
            (self.shift, "KeyLeftShift"),
            (self.alt, "KeyLeftAlt"),
            (self.meta, "KeyLeftMeta"),
        ] {
            if enabled && !tokens.contains(&tok) {
                tokens.push(tok);
            }
        }
        if !tokens.contains(&base) {
            tokens.push(base);
        }
        if tokens.len() == 1 {
            return self.action_id.clone();
        }
        format!("combo:{}", tokens.join("+"))
    }

    #[must_use]
    pub fn preview_label(&self, action_options: &[CatalogOption]) -> String {
        format_controller_action_label(action_options, &self.build_action_id())
    }
}

#[must_use]
pub fn action_combo_token(action_id: &str) -> Option<&str> {
    if let Some(key) = action_id.strip_prefix("key:") {
        return (!key.is_empty()).then_some(key);
    }
    match action_id {
        "enter" => Some("KeyEnter"),
        "esc" => Some("KeyEsc"),
        "space" => Some("KeySpace"),
        "tab" => Some("KeyTab"),
        "backspace" => Some("KeyBackspace"),
        "refresh" => Some("KeyF5"),
        "meta" => Some("KeyLeftMeta"),
        "vol_up" => Some("KeyVolumeUp"),
        "vol_down" => Some("KeyVolumeDown"),
        "mute" => Some("KeyMute"),
        "mouse_left" => Some("MouseLeft"),
        "mouse_right" => Some("MouseRight"),
        "mouse_middle" => Some("MouseMiddle"),
        "mouse_side" => Some("MouseExtra1"),
        "mouse_extra" => Some("MouseExtra2"),
        "wheel_up" => Some("MouseWheelUp"),
        "wheel_down" => Some("MouseWheelDown"),
        "wheel_left" => Some("MouseWheelLeft"),
        "wheel_right" => Some("MouseWheelRight"),
        _ => None,
    }
}

#[must_use]
pub fn combo_token_to_action_id(token: &str, action_options: &[CatalogOption]) -> Option<String> {
    let key_id = format!("key:{token}");
    if action_options.iter().any(|o| o.id == key_id) {
        return Some(key_id);
    }
    let mapped = match token {
        "KeyEnter" => Some("enter"),
        "KeyEsc" => Some("esc"),
        "KeySpace" => Some("space"),
        "KeyTab" => Some("tab"),
        "KeyBackspace" => Some("backspace"),
        "KeyF5" => Some("refresh"),
        "KeyLeftMeta" => Some("meta"),
        "KeyVolumeUp" => Some("vol_up"),
        "KeyVolumeDown" => Some("vol_down"),
        "KeyMute" => Some("mute"),
        "MouseLeft" => Some("mouse_left"),
        "MouseRight" => Some("mouse_right"),
        "MouseMiddle" => Some("mouse_middle"),
        "MouseExtra1" => Some("mouse_side"),
        "MouseExtra2" => Some("mouse_extra"),
        "MouseWheelUp" => Some("wheel_up"),
        "MouseWheelDown" => Some("wheel_down"),
        "MouseWheelLeft" => Some("wheel_left"),
        "MouseWheelRight" => Some("wheel_right"),
        _ => None,
    };
    if let Some(id) = mapped {
        return Some(id.to_owned());
    }
    token.starts_with("Key").then_some(key_id)
}

fn combo_token_short_label(token: &str) -> String {
    match token {
        "KeyLeftCtrl" | "KeyRightCtrl" => "Ctrl".to_owned(),
        "KeyLeftShift" | "KeyRightShift" => "Shift".to_owned(),
        "KeyLeftAlt" | "KeyRightAlt" => "Alt".to_owned(),
        "KeyLeftMeta" | "KeyRightMeta" => "Super".to_owned(),
        "MouseLeft" => "LMB".to_owned(),
        "MouseRight" => "RMB".to_owned(),
        "MouseMiddle" => "MMB".to_owned(),
        "MouseExtra1" => "Mouse4".to_owned(),
        "MouseExtra2" => "Mouse5".to_owned(),
        "MouseWheelUp" => "WheelUp".to_owned(),
        "MouseWheelDown" => "WheelDown".to_owned(),
        "MouseWheelLeft" => "WheelLeft".to_owned(),
        "MouseWheelRight" => "WheelRight".to_owned(),
        other => other
            .strip_prefix("Key")
            .filter(|s| !s.is_empty())
            .unwrap_or(other)
            .to_owned(),
    }
}

#[must_use]
pub fn format_controller_action_label(action_options: &[CatalogOption], action_id: &str) -> String {
    if let Some(opt) = action_options.iter().find(|o| o.id == action_id) {
        return opt.label.clone();
    }
    if let Some(rest) = action_id.strip_prefix("combo:") {
        let parts: Vec<String> = rest
            .split('+')
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .map(combo_token_short_label)
            .collect();
        if !parts.is_empty() {
            return parts.join("+");
        }
    }
    if action_id == "default" {
        return "Default (Gamepad)".to_owned();
    }
    action_id.to_owned()
}

#[must_use]
pub fn effective_action_categories(dcp: &DesktopControllerProfilesState) -> Vec<CatalogOption> {
    if !dcp.action_categories.is_empty() {
        return dcp.action_categories.clone();
    }
    let mut cats: Vec<CatalogOption> = Vec::new();
    for opt in &dcp.action_options {
        if opt.category.is_empty() || cats.iter().any(|c| c.id == opt.category) {
            continue;
        }
        let mut chars = opt.category.chars();
        let label = match chars.next() {
            Some(first) => format!("{}{}", first.to_ascii_uppercase(), chars.as_str()),
            None => continue,
        };
        cats.push(CatalogOption {
            id: opt.category.clone(),
            label,
            category: String::new(),
        });
    }
    cats
}

/// Multi-option selector rows rendered as Still Overlay Picker Sheets.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub enum PickerKind {
    Epp,
    FanProfile,
    GpuMode,
    ButtonM1,
    ButtonM2,
    Emulation,
    InputProfile,
    ControllerProfile,
    LeftStickMode,
    RightStickMode,
    DpadMode,
    RemapCategory,
    RemapAction,
    RgbMode,
    RgbEffect,
    Abm,
    ScxScheduler,
    ScxMode,
    PickRunningApp,
}

/// Every user- or gamepad-triggered action handled by the overlay.
#[derive(Clone, Debug, PartialEq)]
pub enum UiAction {
    SwitchTab(Tab),
    PrevTab,
    NextTab,
    CloseDrawer,
    TogglePicker(PickerKind),
    SetMode(String),
    AdjustPl1(f64),
    AdjustPl2(f64),
    AdjustPl3(f64),
    SetEpp(String, Option<String>),
    SetFanProfile(String),
    ToggleCpuBoost,
    ToggleSmt,
    AdjustCores(i32),
    AdjustCpuMaxMhz(i32),
    SelectGpuMode(String),
    SelectPreset(String),
    OpenNewPreset,
    OpenEditPreset(String),
    SavePreset {
        key: Option<String>,
        name: String,
        hue: u8,
        process_names: Vec<String>,
    },
    DeletePreset(String),
    CancelEditor,
    AdjustChargeLimit(i32),
    ChargeFullOnce,
    CancelFullOnce,
    ToggleAcProfiles,
    ToggleAllow40w,
    AdjustRumble(i32),
    SelectButton(String, Option<String>),
    SelectEmulation(String),
    SelectInputProfile(String),
    SelectControllerProfile(String),
    OpenNewControllerProfile,
    OpenEditControllerProfile(String),
    CancelControllerEditor,
    SaveControllerProfile {
        key: Option<String>,
        name: String,
        process_names: Vec<String>,
        base_key: Option<String>,
    },
    DeleteControllerProfile(String),
    ResetControllerProfile(String),
    SetControllerMapping {
        profile_key: String,
        slot: String,
        value: String,
    },
    OpenButtonRemap {
        profile_key: String,
        slot_id: String,
        slot_label: String,
    },
    CancelButtonRemap,
    SetRemapCategory(String),
    SetRemapAction(String),
    ToggleRemapModifier(RemapModifier),
    OpenOsk(OskTarget),
    OskPressKey(OskKey),
    CloseOsk,
    SetEditorHue(u8),
    ToggleEditorProcessApp(String),
    NotifyOverlayOpen(bool),
    ToggleRgb,
    ToggleRgbControl,
    SelectRgbMode(String),
    SelectRgbEffect(String),
    AdjustRgbBrightness(i32),
    ToggleRgbBlend,
    SelectAbm(Option<u32>),
    ToggleVrrBoot,
    SelectScxScheduler(Option<String>),
    SelectScxMode(String),
    ToggleCheckUpdates,
    CheckUpdate,
    ApplyUpdate,
    InstallRyzenadj,
    RemoveRyzenadj,
}

/// Full client-side model rendered on each frame.
#[derive(Clone, Debug)]
pub struct AppViewModel {
    pub state: ClawState,
    pub tab: Tab,
    pub focused: usize,
    pub scroll_y: f32,
    pub open: bool,
    pub connected: bool,
    pub status_line: Option<String>,
    pub toast_error: Option<(String, Instant)>,
    pub expanded_picker: Option<PickerKind>,
    pub picker_return_focus: Option<usize>,
    pub picker_scroll_y: f32,
    pub editor: Option<PresetEditor>,
    pub controller_editor: Option<ControllerProfileEditor>,
    pub remap_editor: Option<ButtonRemapEditor>,
    pub osk: Option<OskState>,
    pub editor_return_focus: Option<usize>,
    pub remap_return_focus: Option<usize>,
    pub osk_return_focus: Option<usize>,
    pub pending_mouse_sens: Option<(String, i32, Instant)>,
    pub reduced_motion: bool,
}

impl Default for AppViewModel {
    fn default() -> Self {
        Self {
            state: ClawState::default(),
            tab: Tab::Power,
            focused: 0,
            scroll_y: 0.0,
            open: true,
            connected: false,
            status_line: None,
            toast_error: None,
            expanded_picker: None,
            picker_return_focus: None,
            picker_scroll_y: 0.0,
            editor: None,
            controller_editor: None,
            remap_editor: None,
            osk: None,
            editor_return_focus: None,
            remap_return_focus: None,
            osk_return_focus: None,
            pending_mouse_sens: None,
            reduced_motion: false,
        }
    }
}

impl AppViewModel {
    #[must_use]
    pub fn has_modal(&self) -> bool {
        self.expanded_picker.is_some()
            || self.osk.is_some()
            || self.remap_editor.is_some()
            || self.controller_editor.is_some()
            || self.editor.is_some()
    }

    #[must_use]
    pub fn osk_target_text(&self, target: OskTarget) -> &str {
        match target {
            OskTarget::PresetName => self.editor.as_ref().map_or("", |e| e.name.as_str()),
            OskTarget::PresetProcessRule => {
                self.editor.as_ref().map_or("", |e| e.process_rule.as_str())
            }
            OskTarget::ControllerName => self
                .controller_editor
                .as_ref()
                .map_or("", |e| e.name.as_str()),
            OskTarget::ControllerProcessRule => self
                .controller_editor
                .as_ref()
                .map_or("", |e| e.process_rule.as_str()),
        }
    }

    fn osk_target_text_mut(&mut self, target: OskTarget) -> Option<&mut String> {
        match target {
            OskTarget::PresetName => self.editor.as_mut().map(|e| &mut e.name),
            OskTarget::PresetProcessRule => self.editor.as_mut().map(|e| &mut e.process_rule),
            OskTarget::ControllerName => self.controller_editor.as_mut().map(|e| &mut e.name),
            OskTarget::ControllerProcessRule => {
                self.controller_editor.as_mut().map(|e| &mut e.process_rule)
            }
        }
    }

    /// Applies an on-screen keyboard key press to the active target field.
    ///
    /// Returns `true` when the OSK should close (`OskKey::Done`).
    pub fn apply_osk_key(&mut self, key: OskKey) -> bool {
        let Some(target) = self.osk.as_ref().map(|o| o.target) else {
            return false;
        };
        match key {
            OskKey::Char(ch) => {
                if let Some(buf) = self.osk_target_text_mut(target) {
                    buf.push(ch);
                }
                false
            }
            OskKey::Shift => {
                if let Some(osk) = self.osk.as_mut() {
                    osk.shift = !osk.shift;
                }
                false
            }
            OskKey::Backspace => {
                if let Some(buf) = self.osk_target_text_mut(target) {
                    buf.pop();
                }
                false
            }
            OskKey::Space => {
                if let Some(buf) = self.osk_target_text_mut(target) {
                    buf.push(' ');
                }
                false
            }
            OskKey::Clear => {
                if let Some(buf) = self.osk_target_text_mut(target) {
                    buf.clear();
                }
                false
            }
            OskKey::Done => true,
        }
    }

    #[must_use]
    pub fn active_preset(&self) -> Option<&DesktopPreset> {
        let key = self
            .state
            .desktop_profiles
            .effective
            .as_deref()
            .or(self.state.desktop_profiles.active.as_deref())
            .unwrap_or("default");
        self.state
            .desktop_profiles
            .presets
            .iter()
            .find(|p| p.key == key)
            .or_else(|| self.state.desktop_profiles.presets.first())
    }

    #[must_use]
    pub fn primary_rpm(&self) -> Option<u32> {
        self.state.fan.live.rpm[0].or(self.state.fan.live.rpm[1])
    }

    #[must_use]
    pub fn live_watts(&self) -> f64 {
        self.state
            .live_power_w
            .or(self.state.battery.watts.map(f64::abs))
            .unwrap_or(self.state.targets.pl1)
    }

    #[must_use]
    pub fn is_burst(&self) -> bool {
        let w = self.live_watts();
        self.state.targets.pl1 > 0.0 && w > self.state.targets.pl1 + 0.3
    }

    pub fn switch_tab(&mut self, tab: Tab) {
        if self.tab != tab {
            self.tab = tab;
            self.focused = 0;
            self.scroll_y = 0.0;
            self.editor = None;
            self.controller_editor = None;
            self.remap_editor = None;
            self.osk = None;
            self.expanded_picker = None;
            self.picker_return_focus = None;
            self.editor_return_focus = None;
            self.remap_return_focus = None;
            self.osk_return_focus = None;
            self.picker_scroll_y = 0.0;
        }
    }
}

fn opt(id: &str, label: &str) -> CatalogOption {
    CatalogOption {
        id: id.into(),
        label: label.into(),
        category: String::new(),
    }
}

fn opt_cat(id: &str, label: &str, category: &str) -> CatalogOption {
    CatalogOption {
        id: id.into(),
        label: label.into(),
        category: category.into(),
    }
}

fn sample_desktop_controller_profiles() -> DesktopControllerProfilesState {
    let default_buttons = |overrides: &[(&str, &str)]| -> HashMap<String, String> {
        let slots = [
            "a", "b", "x", "y", "lb", "rb", "lt", "rt", "l3", "r3", "m1", "m2", "start", "select",
        ];
        let mut map: HashMap<String, String> = slots
            .into_iter()
            .map(|s| (s.to_owned(), "default".to_owned()))
            .collect();
        for (k, v) in overrides {
            map.insert((*k).to_owned(), (*v).to_owned());
        }
        map
    };

    DesktopControllerProfilesState {
        available: true,
        steam_running: false,
        overlay_open: true,
        active: "default".into(),
        effective: "default".into(),
        auto_matched: None,
        auto_process: None,
        profiles: vec![
            DesktopControllerProfile {
                key: "default".into(),
                name: "Gamepad".into(),
                builtin: true,
                process_names: vec![],
                left_stick: "default".into(),
                right_stick: "default".into(),
                dpad: "default".into(),
                mouse_sensitivity: 800,
                buttons: default_buttons(&[]),
            },
            DesktopControllerProfile {
                key: "mouse".into(),
                name: "Desktop Mouse".into(),
                builtin: true,
                process_names: vec![],
                left_stick: "default".into(),
                right_stick: "mouse".into(),
                dpad: "arrows".into(),
                mouse_sensitivity: 800,
                buttons: default_buttons(&[
                    ("rt", "mouse_left"),
                    ("lt", "mouse_right"),
                    ("rb", "wheel_up"),
                    ("lb", "wheel_down"),
                    ("a", "enter"),
                    ("b", "esc"),
                    ("m1", "browser_forward"),
                    ("m2", "browser_back"),
                ]),
            },
        ],
        left_stick_options: vec![
            opt("default", "Gamepad"),
            opt("wasd", "WASD"),
            opt("arrows", "Arrow Keys"),
            opt("mouse", "Mouse Cursor"),
        ],
        right_stick_options: vec![
            opt("default", "Gamepad"),
            opt("mouse", "Mouse Cursor"),
            opt("scroll", "Scroll Wheel"),
            opt("arrows", "Arrow Keys"),
        ],
        dpad_options: vec![
            opt("default", "Gamepad"),
            opt("arrows", "Arrow Keys"),
            opt("wasd", "WASD"),
        ],
        button_slots: vec![
            opt("a", "A"),
            opt("b", "B"),
            opt("x", "X"),
            opt("y", "Y"),
            opt("lb", "LB"),
            opt("rb", "RB"),
            opt("lt", "LT"),
            opt("rt", "RT"),
            opt("l3", "L3"),
            opt("r3", "R3"),
            opt("m1", "M1 (Right Back)"),
            opt("m2", "M2 (Left Back)"),
            opt("start", "Start"),
            opt("select", "Select"),
        ],
        action_categories: vec![
            opt("presets", "Presets"),
            opt("mouse", "Mouse"),
            opt("letters", "Letters"),
            opt("numbers", "Numbers"),
            opt("function", "Function"),
            opt("navigation", "Navigation"),
            opt("symbols", "Symbols"),
            opt("numpad", "Numpad"),
            opt("media", "Media"),
            opt("modifiers", "Modifiers"),
            opt("gamepad", "Gamepad"),
        ],
        action_options: vec![
            opt_cat("default", "Default (Gamepad)", "presets"),
            opt_cat("disabled", "Disabled", "presets"),
            opt_cat("browser_back", "Back (Alt+Left)", "presets"),
            opt_cat("browser_forward", "Forward (Alt+Right)", "presets"),
            opt_cat("next_tab", "Next Tab (Ctrl+Tab)", "presets"),
            opt_cat("prev_tab", "Prev Tab (Ctrl+Shift+Tab)", "presets"),
            opt_cat("close_tab", "Close Tab (Ctrl+W)", "presets"),
            opt_cat("refresh", "Refresh (F5)", "presets"),
            opt_cat("copy", "Copy (Ctrl+C)", "presets"),
            opt_cat("paste", "Paste (Ctrl+V)", "presets"),
            opt_cat("screenshot", "Screenshot", "presets"),
            opt_cat("mouse_left", "Left Click", "mouse"),
            opt_cat("mouse_right", "Right Click", "mouse"),
            opt_cat("mouse_middle", "Middle Click", "mouse"),
            opt_cat("mouse_side", "Mouse Side 1", "mouse"),
            opt_cat("mouse_extra", "Mouse Side 2", "mouse"),
            opt_cat("wheel_up", "Scroll Up", "mouse"),
            opt_cat("wheel_down", "Scroll Down", "mouse"),
            opt_cat("key:KeyA", "A", "letters"),
            opt_cat("key:KeyB", "B", "letters"),
            opt_cat("key:KeyC", "C", "letters"),
            opt_cat("key:KeyW", "W", "letters"),
            opt_cat("key:Key1", "1", "numbers"),
            opt_cat("key:Key2", "2", "numbers"),
            opt_cat("key:Key3", "3", "numbers"),
            opt_cat("key:KeyF4", "F4", "function"),
            opt_cat("key:KeyF5", "F5", "function"),
            opt_cat("key:KeyF11", "F11", "function"),
            opt_cat("enter", "Enter", "navigation"),
            opt_cat("esc", "Escape", "navigation"),
            opt_cat("space", "Space", "navigation"),
            opt_cat("tab", "Tab", "navigation"),
            opt_cat("backspace", "Backspace", "navigation"),
            opt_cat("key:KeyMinus", "-", "symbols"),
            opt_cat("key:KeyEqual", "=", "symbols"),
            opt_cat("key:KeyKp0", "Numpad 0", "numpad"),
            opt_cat("key:KeyKpEnter", "Numpad Enter", "numpad"),
            opt_cat("vol_up", "Volume Up", "media"),
            opt_cat("vol_down", "Volume Down", "media"),
            opt_cat("mute", "Mute", "media"),
            opt_cat("key:KeyLeftCtrl", "Left Ctrl", "modifiers"),
            opt_cat("key:KeyLeftShift", "Left Shift", "modifiers"),
            opt_cat("key:KeyLeftAlt", "Left Alt", "modifiers"),
            opt_cat("meta", "Super / Meta", "modifiers"),
            opt_cat("gamepad:South", "Gamepad A (South)", "gamepad"),
            opt_cat("gamepad:East", "Gamepad B (East)", "gamepad"),
        ],
    }
}

/// Base realistic Claw A8 state used by QA fixtures and offline preview.
#[must_use]
pub fn sample_state() -> ClawState {
    let mut epp_overrides = BTreeMap::new();
    epp_overrides.insert("eco".into(), Some("power".into()));
    epp_overrides.insert("balanced".into(), None);
    epp_overrides.insert("performance".into(), Some("performance".into()));
    epp_overrides.insert("custom".into(), None);

    let mut buttons = BTreeMap::new();
    buttons.insert("m1".into(), Some("none".into()));
    buttons.insert("m2".into(), Some("capture".into()));

    let mut buttons_saved = BTreeMap::new();
    buttons_saved.insert("m1".into(), None);
    buttons_saved.insert("m2".into(), Some("capture".into()));

    ClawState {
        mode: Some("balanced".into()),
        mode_saved: true,
        ppd: Some("balanced".into()),
        platform_profile: Some("balanced".into()),
        live_power_w: Some(14.8),
        epp: EppState {
            supported: true,
            reason: None,
            current: Some("balance_performance".into()),
            overrides: epp_overrides,
            choices: vec![
                "performance".into(),
                "balance_performance".into(),
                "balance_power".into(),
                "power".into(),
            ],
            auto_value: Some("balance_performance".into()),
        },
        ppt: Some(PptSet {
            pl1: PptRange {
                current: Some(17.0),
                min: 5.0,
                max: 35.0,
            },
            pl2: PptRange {
                current: Some(25.0),
                min: 5.0,
                max: 45.0,
            },
            pl3: PptRange {
                current: Some(35.0),
                min: 5.0,
                max: 53.0,
            },
        }),
        custom: CustomPpt {
            pl1: 18.0,
            pl2: Some(26.0),
            pl3: Some(35.0),
        },
        targets: PptTargets {
            pl1: 17.0,
            pl2: 25.0,
            pl3: 35.0,
        },
        bounds: PptBounds::default(),
        advanced: false,
        ac_profiles: true,
        ac_online: false,
        active_power_source: Some("battery".into()),
        has_ac_profile: true,
        cpu_gpu: CpuGpuState {
            boost_available: true,
            boost: Some(true),
            smt_available: true,
            smt: Some(true),
            cores_available: true,
            cores_online: Some(8),
            cores_total: Some(8),
            freq_available: true,
            cpu_max_mhz: Some(4600),
            cpu_freq_range: Some([1400, 5100]),
            gpu_available: true,
            gpu_level: Some("auto".into()),
            gpu_sclk: Some([800, 2700]),
            gpu_range: Some([600, 2900]),
            profile: CpuGpuProfile {
                cpu_boost: Some(true),
                smt: Some(true),
                cpu_cores: Some(8),
                cpu_max_mhz: Some(4600),
                gpu: GpuSetting {
                    mode: "auto".into(),
                    min: None,
                    max: None,
                },
            },
        },
        controller: ControllerState {
            available: true,
            rumble: Some(RumbleValue {
                left: 65,
                right: 65,
            }),
            rumble_profile: Some(RumbleValue {
                left: 65,
                right: 65,
            }),
            rumble_range: Some([0, 100]),
            rumble_default: 65,
            buttons,
            buttons_saved,
            options: vec![
                "none".into(),
                "capture".into(),
                "keyboard_esc".into(),
                "mouse_right".into(),
            ],
            emulation: ControllerEmulationState {
                available: true,
                current: Some("xbox-series".into()),
                saved: Some("xbox-series".into()),
                targets: vec!["xbox-series".into(), "deck".into(), "ds5-edge".into()],
            },
            input_profile: InputProfileState {
                available: true,
                current: Some("gamepad".to_owned()),
                profiles: vec!["gamepad".to_owned(), "mouse".to_owned()],
                steam_running: false,
            },
        },
        rgb: RgbState {
            available: true,
            control: true,
            locked_by: None,
            current: Some(RgbValues {
                enabled: Some(true),
                effect: Some("solid".into()),
                brightness: Some(60),
                color: Some([94, 179, 184]),
                speed: Some(3),
            }),
            saved: Some(RgbValues {
                enabled: Some(true),
                effect: Some("solid".into()),
                brightness: Some(60),
                color: Some([94, 179, 184]),
                speed: Some(3),
            }),
            effects: vec!["solid".into(), "breathe".into(), "wave".into()],
            max_brightness: Some(100),
            mode: Some("power".into()),
            blend: true,
        },
        fan: FanState {
            available: true,
            reason: None,
            profile: Some("default".into()),
            live: FanLive {
                cpu_temp: Some(61.0),
                duty_pct: Some(42.0),
                rpm: [Some(2840), Some(2790)],
            },
        },
        vrr: VrrState {
            supported: true,
            enabled: true,
            installed: true,
            boot_enabled: true,
            active: true,
            min_hz: Some(30),
            max_hz: Some(120),
            range: Some([30, 120]),
            loader: Some("systemd-boot".into()),
            reason: None,
        },
        abm: AbmState {
            supported: true,
            current: Some(1),
            saved: Some(1),
        },
        scx: ScxState {
            available: true,
            supported: true,
            schedulers: vec!["scx_lavd".into(), "scx_bpfland".into(), "scx_rusty".into()],
            current: Some("scx_lavd".into()),
            modes: vec!["auto".into(), "gaming".into(), "powersave".into()],
            mode: Some("gaming".into()),
        },
        update: UpdateState {
            current: "1.0.1".into(),
            latest: Some("1.1.0".into()),
            available: true,
            installed_version: Some("1.0.1".into()),
            error: None,
            check_updates: true,
            targets: vec!["desktop".into(), "decky".into()],
            version_drift: false,
        },
        experimental_controls: false,
        allow_40w: false,
        locked_by: None,
        notice: None,
        session_mode: Some("desktop".into()),
        per_game_profiles: false,
        active_game: None,
        active_profile_key: Some("default".into()),
        desktop_profiles: DesktopProfilesState {
            active: Some("default".into()),
            effective: Some("default".into()),
            matched_process: None,
            presets: vec![
                DesktopPreset {
                    key: "default".into(),
                    name: "Desktop".into(),
                    hue: 0,
                    mode: Some("balanced".into()),
                    pl1: Some(17.0),
                    process_names: vec![],
                    has_ac: true,
                },
                DesktopPreset {
                    key: "quiet".into(),
                    name: "Quiet".into(),
                    hue: 3,
                    mode: Some("eco".into()),
                    pl1: Some(10.0),
                    process_names: vec!["mpv".into()],
                    has_ac: false,
                },
                DesktopPreset {
                    key: "gaming".into(),
                    name: "Gaming".into(),
                    hue: 5,
                    mode: Some("performance".into()),
                    pl1: Some(25.0),
                    process_names: vec!["eldenring.exe".into(), "cyberpunk2077.exe".into()],
                    has_ac: true,
                },
                DesktopPreset {
                    key: "compile".into(),
                    name: "Compile".into(),
                    hue: 6,
                    mode: Some("custom".into()),
                    pl1: Some(28.0),
                    process_names: vec!["cargo".into(), "rustc".into()],
                    has_ac: true,
                },
            ],
        },
        desktop_controller_profiles: sample_desktop_controller_profiles(),
        desktop_overlay: DesktopOverlayState {
            supported: true,
            binary_present: true,
            autostart: true,
            running: true,
            targets: vec!["desktop".into(), "decky".into()],
            qam_shortcut: Some("Quick Settings (QAM)".into()),
        },
        running_apps: vec!["chromium".into(), "discord".into(), "opera".into()],
        backend: BackendState {
            name: Some("ryzenadj".into()),
            ryzenadj: RyzenadjInfo {
                installed: true,
                version: Some("0.16.0".into()),
                source: Some("download".into()),
                use_system: false,
                system_available: false,
                download_version: Some("0.16.0".into()),
            },
        },
        ac: Some(false),
        battery: BatteryState {
            limit: Some(80),
            saved_limit: Some(80),
            full_once_pending: false,
            health_pct: Some(96.4),
            charge_now_mah: Some(3650),
            charge_full_mah: Some(5020),
            charge_design_mah: Some(5200),
            capacity: Some(73),
            status: Some("Discharging".into()),
            watts: Some(18.6),
            voltage: Some(15.4),
            seconds_remaining: Some(9240),
            cycles: Some(42),
            temp_c: Some(33.5),
        },
    }
}

/// Nine deterministic QA fixtures rendered by `--screenshot <dir>` and tests.
#[must_use]
pub fn fixtures() -> Vec<(&'static str, AppViewModel)> {
    let base = sample_state();

    let power = AppViewModel {
        state: base.clone(),
        tab: Tab::Power,
        focused: 1,
        connected: true,
        ..AppViewModel::default()
    };

    let mut presets_state = base.clone();
    presets_state.desktop_profiles.effective = Some("gaming".into());
    presets_state.desktop_profiles.matched_process = Some("eldenring.exe".into());
    presets_state.mode = Some("performance".into());
    presets_state.targets = PptTargets {
        pl1: 25.0,
        pl2: 33.0,
        pl3: 42.0,
    };
    presets_state.live_power_w = Some(23.4);
    let presets = AppViewModel {
        state: presets_state.clone(),
        tab: Tab::Presets,
        focused: 1,
        connected: true,
        ..AppViewModel::default()
    };

    let preset_editor = AppViewModel {
        state: presets_state,
        tab: Tab::Presets,
        focused: 4,
        scroll_y: 108.0,
        connected: true,
        editor: Some(PresetEditor {
            key: Some("gaming".into()),
            name: "Gaming".into(),
            process_rule: "eldenring.exe, cyberpunk2077.exe".into(),
            hue: 5,
            field: EditorField::Name,
        }),
        ..AppViewModel::default()
    };

    let mut battery_state = base.clone();
    battery_state.battery.full_once_pending = true;
    battery_state.battery.status = Some("Charging".into());
    battery_state.ac_online = true;
    battery_state.active_power_source = Some("ac".into());
    let battery = AppViewModel {
        state: battery_state,
        tab: Tab::Battery,
        focused: 2,
        connected: true,
        ..AppViewModel::default()
    };

    let controller = AppViewModel {
        state: base.clone(),
        tab: Tab::Controller,
        focused: 0,
        connected: true,
        ..AppViewModel::default()
    };

    let mut system_state = base.clone();
    system_state.update.version_drift = true;
    let system = AppViewModel {
        state: system_state.clone(),
        tab: Tab::System,
        focused: 4,
        connected: true,
        ..AppViewModel::default()
    };

    let system_picker = AppViewModel {
        state: system_state,
        tab: Tab::System,
        focused: 1,
        expanded_picker: Some(PickerKind::ScxScheduler),
        connected: true,
        ..AppViewModel::default()
    };

    let mut locked_state = base.clone();
    locked_state.locked_by = Some("hhd".into());
    locked_state.notice = Some("TDP is locked by hhd. Stop hhd to apply changes.".into());
    let power_locked = AppViewModel {
        state: locked_state,
        tab: Tab::Power,
        focused: 0,
        connected: true,
        ..AppViewModel::default()
    };

    let mut burst_state = base;
    burst_state.mode = Some("performance".into());
    burst_state.live_power_w = Some(26.8);
    burst_state.targets = PptTargets {
        pl1: 20.0,
        pl2: 30.0,
        pl3: 40.0,
    };
    burst_state.fan.live = FanLive {
        cpu_temp: Some(81.0),
        duty_pct: Some(74.0),
        rpm: [Some(4420), Some(4380)],
    };
    let power_burst = AppViewModel {
        state: burst_state,
        tab: Tab::Power,
        focused: 0,
        connected: true,
        ..AppViewModel::default()
    };

    vec![
        ("power", power),
        ("presets", presets),
        ("preset-editor", preset_editor),
        ("battery", battery),
        ("controller", controller),
        ("system", system),
        ("system-picker", system_picker),
        ("power-locked", power_locked),
        ("power-burst", power_burst),
    ]
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn deserialize_minimal_state_uses_defaults() {
        let state: ClawState = serde_json::from_str(r#"{"mode":"eco","live_power_w":9.5}"#)
            .expect("minimal state JSON parses");
        assert_eq!(state.mode.as_deref(), Some("eco"));
        assert_eq!(state.live_power_w, Some(9.5));
        assert_eq!(state.bounds.pl1, [5.0, 35.0]);
    }

    #[test]
    fn fixtures_cover_all_nine_scenarios() {
        let all = fixtures();
        let names: Vec<&str> = all.iter().map(|(n, _)| *n).collect();
        assert_eq!(
            names,
            vec![
                "power",
                "presets",
                "preset-editor",
                "battery",
                "controller",
                "system",
                "system-picker",
                "power-locked",
                "power-burst",
            ]
        );
        assert!(all[2].1.editor.is_some());
        assert_eq!(all[6].1.expanded_picker, Some(PickerKind::ScxScheduler));
        assert!(all[7].1.state.locked_by.is_some());
        assert!(all[8].1.is_burst());
    }

    #[test]
    fn tab_cycles_forward_and_back() {
        assert_eq!(Tab::Power.prev(), Tab::System);
        assert_eq!(Tab::System.next(), Tab::Power);
        assert_eq!(Tab::Presets.next(), Tab::Battery);
    }

    #[test]
    fn format_controller_action_label_formats_catalog_and_combos() {
        let dcp = sample_desktop_controller_profiles();
        assert_eq!(
            format_controller_action_label(&dcp.action_options, "mouse_left"),
            "Left Click"
        );
        assert_eq!(
            format_controller_action_label(&dcp.action_options, "key:KeyF5"),
            "F5"
        );
        assert_eq!(
            format_controller_action_label(
                &dcp.action_options,
                "combo:KeyLeftCtrl+KeyLeftShift+Key1"
            ),
            "Ctrl+Shift+1"
        );
        assert_eq!(
            format_controller_action_label(&dcp.action_options, "combo:KeyLeftShift+MouseLeft"),
            "Shift+LMB"
        );
        assert_eq!(
            format_controller_action_label(&dcp.action_options, "combo:KeyLeftAlt+MouseWheelUp"),
            "Alt+WheelUp"
        );
    }

    #[test]
    fn button_remap_editor_builds_and_deduplicates_combos() {
        let dcp = sample_desktop_controller_profiles();
        let mut ed = ButtonRemapEditor::from_binding(
            &dcp,
            "mouse".into(),
            "x".into(),
            "X".into(),
            "key:Key1",
        );
        assert_eq!(ed.category, "numbers");
        assert_eq!(ed.build_action_id(), "key:Key1");

        ed.ctrl = true;
        ed.shift = true;
        assert_eq!(ed.build_action_id(), "combo:KeyLeftCtrl+KeyLeftShift+Key1");
        assert_eq!(ed.preview_label(&dcp.action_options), "Ctrl+Shift+1");

        // Deduplicates when base key is one of the toggled modifiers.
        ed.action_id = "key:KeyLeftCtrl".into();
        ed.shift = false;
        assert_eq!(ed.build_action_id(), "key:KeyLeftCtrl");

        // Non-combinable preset ignores modifiers.
        ed.action_id = "default".into();
        ed.ctrl = true;
        ed.alt = true;
        assert!(!ed.supports_combo());
        assert_eq!(ed.build_action_id(), "default");

        ed.action_id = "disabled".into();
        assert!(!ed.supports_combo());
        assert_eq!(ed.build_action_id(), "disabled");
    }

    #[test]
    fn button_remap_editor_parses_existing_combo() {
        let dcp = sample_desktop_controller_profiles();
        let ed = ButtonRemapEditor::from_binding(
            &dcp,
            "mouse".into(),
            "m1".into(),
            "M1".into(),
            "combo:KeyLeftCtrl+KeyLeftShift+Key1",
        );
        assert!(ed.ctrl);
        assert!(ed.shift);
        assert!(!ed.alt);
        assert!(!ed.meta);
        assert_eq!(ed.action_id, "key:Key1");
        assert_eq!(ed.category, "numbers");
    }

    #[test]
    fn controller_profile_defaults_mouse_sensitivity() {
        let prof: DesktopControllerProfile =
            serde_json::from_str(r#"{"key":"p","name":"P"}"#).expect("profile JSON parses");
        assert_eq!(prof.mouse_sensitivity, 800);
    }

    #[test]
    fn has_modal_returns_true_for_every_modal() {
        let mut vm = AppViewModel::default();
        assert!(!vm.has_modal());

        vm.expanded_picker = Some(PickerKind::ScxScheduler);
        assert!(vm.has_modal());
        vm.expanded_picker = None;

        vm.osk = Some(OskState::new(OskTarget::PresetName));
        assert!(vm.has_modal());
        vm.osk = None;

        vm.remap_editor = Some(ButtonRemapEditor::from_binding(
            &sample_desktop_controller_profiles(),
            "mouse".into(),
            "x".into(),
            "X".into(),
            "default",
        ));
        assert!(vm.has_modal());
        vm.remap_editor = None;

        vm.controller_editor = Some(ControllerProfileEditor::default());
        assert!(vm.has_modal());
        vm.controller_editor = None;

        vm.editor = Some(PresetEditor::default());
        assert!(vm.has_modal());
        vm.editor = None;

        assert!(!vm.has_modal());
    }

    #[test]
    fn osk_grid_navigation_wraps_and_clamps() {
        let mut osk = OskState::new(OskTarget::PresetName);
        osk.row = 3;
        osk.col = 9; // DEL
        osk.move_right();
        assert_eq!((osk.row, osk.col), (3, 0)); // wraps to SHF
        osk.move_left();
        assert_eq!((osk.row, osk.col), (3, 9)); // wraps back to DEL

        // Moving down to 3-key action row clamps col to 2 (Done).
        osk.move_down();
        assert_eq!((osk.row, osk.col), (4, 2));
        assert_eq!(osk.current_key(), OskKey::Done);

        // Wrapping down from row 4 goes to row 0.
        osk.move_down();
        assert_eq!((osk.row, osk.col), (0, 2));
        // Wrapping up from row 0 goes to row 4.
        osk.move_up();
        assert_eq!((osk.row, osk.col), (4, 2));
    }

    #[test]
    fn osk_press_key_edits_preset_and_controller_editors() {
        let mut vm = AppViewModel {
            editor: Some(PresetEditor::default()),
            osk: Some(OskState::new(OskTarget::PresetName)),
            ..AppViewModel::default()
        };

        assert!(!vm.apply_osk_key(OskKey::Shift));
        assert!(vm.osk.as_ref().expect("osk").shift);
        assert_eq!(OskState::row_keys(1, true)[0].0, "Q");
        assert_eq!(OskState::row_keys(2, true)[9].0, "_");
        assert_eq!(OskState::row_keys(3, true)[8].0, ".");

        assert!(!vm.apply_osk_key(OskKey::Char('G')));
        assert!(!vm.apply_osk_key(OskKey::Shift));
        assert!(!vm.apply_osk_key(OskKey::Char('a')));
        assert!(!vm.apply_osk_key(OskKey::Char('m')));
        assert!(!vm.apply_osk_key(OskKey::Space));
        assert!(!vm.apply_osk_key(OskKey::Char('e')));
        assert!(!vm.apply_osk_key(OskKey::Backspace));
        assert_eq!(vm.osk_target_text(OskTarget::PresetName), "Gam ");
        assert!(!vm.apply_osk_key(OskKey::Clear));
        assert_eq!(vm.osk_target_text(OskTarget::PresetName), "");
        assert!(!vm.apply_osk_key(OskKey::Char('O')));
        assert!(vm.apply_osk_key(OskKey::Done));
        assert_eq!(vm.editor.as_ref().expect("editor").name, "O");

        // ControllerProfileEditor target.
        vm.controller_editor = Some(ControllerProfileEditor::default());
        vm.osk = Some(OskState::new(OskTarget::ControllerProcessRule));
        assert!(!vm.apply_osk_key(OskKey::Char('o')));
        assert!(!vm.apply_osk_key(OskKey::Char('p')));
        assert!(!vm.apply_osk_key(OskKey::Char('e')));
        assert!(!vm.apply_osk_key(OskKey::Char('r')));
        assert!(!vm.apply_osk_key(OskKey::Char('a')));
        assert_eq!(
            vm.controller_editor
                .as_ref()
                .expect("controller_editor")
                .process_rule,
            "opera"
        );
        assert!(vm.apply_osk_key(OskKey::Done));
    }
}
