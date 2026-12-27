//! UNIX socket RPC client for `/run/a8power/a8powerd.sock`.

use std::io::{BufRead, BufReader, Write};
use std::os::unix::net::UnixStream;
use std::path::PathBuf;
use std::time::Duration;

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

use crate::state::{ClawState, UiAction};

const DEFAULT_SOCK_PATH: &str = "/run/a8power/a8powerd.sock";
const POLL_TIMEOUT: Duration = Duration::from_secs(3);
const SLOW_TIMEOUT: Duration = Duration::from_secs(30);

/// Reply returned by `a8powerd` for any RPC call.
#[derive(Clone, Debug, Deserialize)]
pub struct IpcReply {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub error: Option<String>,
    #[serde(default)]
    pub state: Option<ClawState>,
}

/// Raw JSON-line request sent to `a8powerd`.
#[derive(Clone, Debug, Serialize)]
struct IpcRequest<'a> {
    method: &'a str,
    args: Vec<Value>,
    kwargs: Value,
}

/// Client for the shared `a8powerd` root RPC socket.
#[derive(Clone, Debug)]
pub struct IpcClient {
    sock_path: PathBuf,
}

impl Default for IpcClient {
    fn default() -> Self {
        Self::new()
    }
}

impl IpcClient {
    #[must_use]
    pub fn new() -> Self {
        let path = std::env::var("A8POWER_SOCK").unwrap_or_else(|_| DEFAULT_SOCK_PATH.to_owned());
        Self {
            sock_path: PathBuf::from(path),
        }
    }

    #[must_use]
    pub fn sock_path(&self) -> &std::path::Path {
        &self.sock_path
    }

    #[cfg(test)]
    #[must_use]
    pub fn with_path(path: impl Into<PathBuf>) -> Self {
        Self {
            sock_path: path.into(),
        }
    }

    /// Calls `get_state` and returns the full daemon state.
    pub fn get_state(&self) -> Result<ClawState, String> {
        let raw = self.call_raw("get_state", Vec::new(), json!({}), POLL_TIMEOUT)?;
        let ok = raw.get("ok").and_then(Value::as_bool).unwrap_or(false);
        if !ok {
            let err = raw
                .get("error")
                .and_then(Value::as_str)
                .unwrap_or("daemon rejected get_state");
            return Err(err.to_owned());
        }
        serde_json::from_value::<ClawState>(raw).map_err(|e| format!("invalid state JSON: {e}"))
    }

    /// Sends one RPC request and parses its `ok` / `error` / `state` envelope.
    pub fn call(
        &self,
        method: &str,
        args: Vec<Value>,
        kwargs: Value,
        timeout: Duration,
    ) -> Result<IpcReply, String> {
        let raw = self.call_raw(method, args, kwargs, timeout)?;
        serde_json::from_value::<IpcReply>(raw).map_err(|e| format!("invalid reply JSON: {e}"))
    }

    /// Executes a `UiAction` that mutates daemon state.
    pub fn execute_action(
        &self,
        action: &UiAction,
        current: &ClawState,
    ) -> Result<IpcReply, String> {
        let (method, args, kwargs, timeout) =
            action_to_rpc(action, current).ok_or_else(|| "action is local-only".to_owned())?;
        self.call(method, args, kwargs, timeout)
    }

    fn call_raw(
        &self,
        method: &str,
        args: Vec<Value>,
        kwargs: Value,
        timeout: Duration,
    ) -> Result<Value, String> {
        let mut stream = UnixStream::connect(&self.sock_path)
            .map_err(|e| format!("connect {}: {e}", self.sock_path.display()))?;
        stream
            .set_read_timeout(Some(timeout))
            .map_err(|e| format!("set read timeout: {e}"))?;
        stream
            .set_write_timeout(Some(timeout))
            .map_err(|e| format!("set write timeout: {e}"))?;

        let req = IpcRequest {
            method,
            args,
            kwargs,
        };
        let mut line =
            serde_json::to_string(&req).map_err(|e| format!("encode request JSON: {e}"))?;
        line.push('\n');
        stream
            .write_all(line.as_bytes())
            .map_err(|e| format!("write request: {e}"))?;
        stream.flush().map_err(|e| format!("flush request: {e}"))?;

        let mut reader = BufReader::new(stream);
        let mut resp = String::new();
        let n = reader
            .read_line(&mut resp)
            .map_err(|e| format!("read reply: {e}"))?;
        if n == 0 {
            return Err("daemon closed socket without replying".to_owned());
        }
        serde_json::from_str::<Value>(&resp).map_err(|e| format!("parse reply JSON: {e}"))
    }
}

/// Maps a mutating `UiAction` to `(method, args, kwargs, timeout)`.
#[must_use]
pub fn action_to_rpc(
    action: &UiAction,
    state: &ClawState,
) -> Option<(&'static str, Vec<Value>, Value, Duration)> {
    match action {
        UiAction::SetMode(mode) => Some(("set_mode", vec![json!(mode)], json!({}), POLL_TIMEOUT)),
        UiAction::AdjustPl1(delta) => {
            let max_pl1 = if state.allow_40w {
                state.bounds.pl1[1].max(40.0)
            } else {
                state.bounds.pl1[1]
            };
            let next = (state.targets.pl1 + delta)
                .clamp(state.bounds.pl1[0], max_pl1)
                .round();
            let pl2 = state.custom.pl2.unwrap_or(state.targets.pl2);
            let pl3 = state.custom.pl3.unwrap_or(state.targets.pl3);
            Some((
                "set_custom",
                vec![json!(next), json!(pl2), json!(pl3)],
                json!({}),
                POLL_TIMEOUT,
            ))
        }
        UiAction::AdjustPl2(delta) => {
            let next = (state.targets.pl2 + delta)
                .clamp(state.bounds.pl2[0], state.bounds.pl2[1])
                .round();
            let pl3 = state.custom.pl3.unwrap_or(state.targets.pl3);
            Some((
                "set_custom",
                vec![json!(state.targets.pl1), json!(next), json!(pl3)],
                json!({}),
                POLL_TIMEOUT,
            ))
        }
        UiAction::AdjustPl3(delta) => {
            let next = (state.targets.pl3 + delta)
                .clamp(state.bounds.pl3[0], state.bounds.pl3[1])
                .round();
            let pl2 = state.custom.pl2.unwrap_or(state.targets.pl2);
            Some((
                "set_custom",
                vec![json!(state.targets.pl1), json!(pl2), json!(next)],
                json!({}),
                POLL_TIMEOUT,
            ))
        }
        UiAction::SetEpp(mode, value) => Some((
            "set_epp",
            vec![json!(mode), json!(value)],
            json!({}),
            POLL_TIMEOUT,
        )),
        UiAction::SetFanProfile(name) => Some((
            "set_fan_profile",
            vec![json!(name)],
            json!({}),
            POLL_TIMEOUT,
        )),
        UiAction::ToggleCpuBoost => {
            let next = !state
                .cpu_gpu
                .profile
                .cpu_boost
                .unwrap_or(state.cpu_gpu.boost.unwrap_or(true));
            Some((
                "set_cpu_gpu",
                vec![json!("cpu_boost"), json!(next)],
                json!({}),
                POLL_TIMEOUT,
            ))
        }
        UiAction::ToggleSmt => {
            let next = !state
                .cpu_gpu
                .profile
                .smt
                .unwrap_or(state.cpu_gpu.smt.unwrap_or(true));
            Some((
                "set_cpu_gpu",
                vec![json!("smt"), json!(next)],
                json!({}),
                POLL_TIMEOUT,
            ))
        }
        UiAction::AdjustCores(delta) => {
            let total = state.cpu_gpu.cores_total.unwrap_or(8) as i32;
            let cur = state
                .cpu_gpu
                .profile
                .cpu_cores
                .or(state.cpu_gpu.cores_online)
                .unwrap_or(total as u32) as i32;
            let next = (cur + delta).clamp(1, total);
            Some((
                "set_cpu_gpu",
                vec![json!("cpu_cores"), json!(next)],
                json!({}),
                POLL_TIMEOUT,
            ))
        }
        UiAction::AdjustCpuMaxMhz(delta) => {
            let [lo, hi] = state.cpu_gpu.cpu_freq_range.unwrap_or([1400, 5100]);
            let cur = state
                .cpu_gpu
                .profile
                .cpu_max_mhz
                .or(state.cpu_gpu.cpu_max_mhz)
                .unwrap_or(hi) as i32;
            let next = (cur + delta).clamp(lo as i32, hi as i32);
            Some((
                "set_cpu_gpu",
                vec![json!("cpu_max_mhz"), json!(next)],
                json!({}),
                POLL_TIMEOUT,
            ))
        }
        UiAction::SelectGpuMode(mode) => {
            let [lo, hi] = state.cpu_gpu.gpu_range.unwrap_or([600, 2900]);
            let next = if mode == "range" {
                json!({"mode": "range", "min": lo, "max": hi.min(1800)})
            } else {
                json!({"mode": "auto", "min": null, "max": null})
            };
            Some((
                "set_cpu_gpu",
                vec![json!("gpu"), next],
                json!({}),
                POLL_TIMEOUT,
            ))
        }
        UiAction::SelectPreset(key) => Some((
            "select_desktop_preset",
            vec![json!(key)],
            json!({}),
            POLL_TIMEOUT,
        )),
        UiAction::SavePreset {
            key,
            name,
            hue,
            process_names,
        } => Some((
            "save_desktop_preset",
            vec![json!(key), json!(name), json!(hue), json!(process_names)],
            json!({}),
            POLL_TIMEOUT,
        )),
        UiAction::DeletePreset(key) => Some((
            "delete_desktop_preset",
            vec![json!(key)],
            json!({}),
            POLL_TIMEOUT,
        )),
        UiAction::AdjustChargeLimit(delta) => {
            let cur = state
                .battery
                .saved_limit
                .or(state.battery.limit)
                .unwrap_or(80) as i32;
            let next = (cur + delta).clamp(50, 100);
            Some((
                "set_charge_limit",
                vec![json!(next)],
                json!({}),
                POLL_TIMEOUT,
            ))
        }
        UiAction::ChargeFullOnce => Some(("charge_full_once", vec![], json!({}), POLL_TIMEOUT)),
        UiAction::CancelFullOnce => Some(("cancel_full_once", vec![], json!({}), POLL_TIMEOUT)),
        UiAction::ToggleAcProfiles => Some((
            "set_setting",
            vec![json!("ac_profiles"), json!(!state.ac_profiles)],
            json!({}),
            POLL_TIMEOUT,
        )),
        UiAction::ToggleAllow40w => Some((
            "set_setting",
            vec![json!("allow_40w"), json!(!state.allow_40w)],
            json!({}),
            POLL_TIMEOUT,
        )),
        UiAction::AdjustRumble(delta) => {
            let [lo, hi] = state.controller.rumble_range.unwrap_or([0, 100]);
            let cur = state
                .controller
                .rumble_profile
                .as_ref()
                .or(state.controller.rumble.as_ref())
                .map_or(state.controller.rumble_default, |r| r.left) as i32;
            let next = (cur + delta).clamp(lo as i32, hi as i32);
            Some((
                "set_rumble",
                vec![json!(next), json!(next)],
                json!({}),
                POLL_TIMEOUT,
            ))
        }
        UiAction::SelectButton(button, action) => Some((
            "set_button",
            vec![json!(button), json!(action)],
            json!({}),
            POLL_TIMEOUT,
        )),
        UiAction::SelectEmulation(target) => Some((
            "set_controller_target",
            vec![json!(target)],
            json!({}),
            POLL_TIMEOUT,
        )),
        UiAction::SelectInputProfile(profile) => Some((
            "set_controller_profile",
            vec![json!(profile)],
            json!({}),
            POLL_TIMEOUT,
        )),
        UiAction::ToggleRgb => {
            let cur = state
                .rgb
                .saved
                .as_ref()
                .or(state.rgb.current.as_ref())
                .and_then(|r| r.enabled)
                .unwrap_or(false);
            Some((
                "set_rgb",
                vec![json!({"enabled": !cur})],
                json!({}),
                POLL_TIMEOUT,
            ))
        }
        UiAction::ToggleRgbControl => Some((
            "set_setting",
            vec![json!("rgb_control"), json!(!state.rgb.control)],
            json!({}),
            POLL_TIMEOUT,
        )),
        UiAction::SelectRgbMode(mode) => {
            Some(("set_rgb_mode", vec![json!(mode)], json!({}), POLL_TIMEOUT))
        }
        UiAction::SelectRgbEffect(effect) => Some((
            "set_rgb",
            vec![json!({"effect": effect})],
            json!({}),
            POLL_TIMEOUT,
        )),
        UiAction::AdjustRgbBrightness(delta) => {
            let max_b = state.rgb.max_brightness.unwrap_or(100) as i32;
            let cur = state
                .rgb
                .saved
                .as_ref()
                .or(state.rgb.current.as_ref())
                .and_then(|r| r.brightness)
                .unwrap_or(50) as i32;
            let next = (cur + delta).clamp(0, max_b);
            Some((
                "set_rgb",
                vec![json!({"brightness": next})],
                json!({}),
                POLL_TIMEOUT,
            ))
        }
        UiAction::ToggleRgbBlend => Some((
            "set_rgb_blend",
            vec![json!(!state.rgb.blend)],
            json!({}),
            POLL_TIMEOUT,
        )),
        UiAction::SelectAbm(level) => {
            Some(("set_abm", vec![json!(level)], json!({}), POLL_TIMEOUT))
        }
        UiAction::ToggleVrrBoot => Some((
            "set_vrr_boot",
            vec![json!(!(state.vrr.boot_enabled || state.vrr.installed))],
            json!({}),
            SLOW_TIMEOUT,
        )),
        UiAction::SelectScxScheduler(scheduler) => Some((
            "set_scx",
            vec![json!(scheduler), json!(state.scx.mode)],
            json!({}),
            POLL_TIMEOUT,
        )),
        UiAction::SelectScxMode(mode) => Some((
            "set_scx",
            vec![json!(state.scx.current), json!(mode)],
            json!({}),
            POLL_TIMEOUT,
        )),
        UiAction::ToggleCheckUpdates => Some((
            "set_setting",
            vec![json!("check_updates"), json!(!state.update.check_updates)],
            json!({}),
            POLL_TIMEOUT,
        )),
        UiAction::CheckUpdate => Some(("check_update", vec![], json!({}), SLOW_TIMEOUT)),
        UiAction::ApplyUpdate => Some(("apply_update", vec![], json!({}), SLOW_TIMEOUT)),
        UiAction::InstallRyzenadj => Some(("install_ryzenadj", vec![], json!({}), SLOW_TIMEOUT)),
        UiAction::RemoveRyzenadj => Some(("remove_ryzenadj", vec![], json!({}), SLOW_TIMEOUT)),
        UiAction::SelectControllerProfile(key) => Some((
            "select_controller_profile",
            vec![json!(key)],
            json!({}),
            POLL_TIMEOUT,
        )),
        UiAction::SaveControllerProfile {
            key,
            name,
            process_names,
            base_key,
        } => Some((
            "save_controller_profile",
            vec![
                json!(key),
                json!(name),
                json!(process_names),
                json!(base_key),
            ],
            json!({}),
            POLL_TIMEOUT,
        )),
        UiAction::DeleteControllerProfile(key) => Some((
            "delete_controller_profile",
            vec![json!(key)],
            json!({}),
            POLL_TIMEOUT,
        )),
        UiAction::ResetControllerProfile(key) => Some((
            "reset_controller_profile",
            vec![json!(key)],
            json!({}),
            POLL_TIMEOUT,
        )),
        UiAction::SetControllerMapping {
            profile_key,
            slot,
            value,
        } => Some((
            "set_controller_mapping",
            vec![json!(profile_key), json!(slot), json!(value)],
            json!({}),
            POLL_TIMEOUT,
        )),
        UiAction::NotifyOverlayOpen(open) => Some((
            "set_overlay_open",
            vec![json!(open)],
            json!({}),
            POLL_TIMEOUT,
        )),
        UiAction::SwitchTab(_)
        | UiAction::PrevTab
        | UiAction::NextTab
        | UiAction::CloseDrawer
        | UiAction::TogglePicker(_)
        | UiAction::OpenNewPreset
        | UiAction::OpenEditPreset(_)
        | UiAction::CancelEditor
        | UiAction::OpenNewControllerProfile
        | UiAction::OpenEditControllerProfile(_)
        | UiAction::CancelControllerEditor
        | UiAction::OpenButtonRemap { .. }
        | UiAction::CancelButtonRemap
        | UiAction::SetRemapCategory(_)
        | UiAction::SetRemapAction(_)
        | UiAction::ToggleRemapModifier(_)
        | UiAction::OpenOsk(_)
        | UiAction::OskPressKey(_)
        | UiAction::CloseOsk
        | UiAction::SetEditorHue(_)
        | UiAction::ToggleEditorProcessApp(_) => None,
    }
}

#[cfg(test)]
mod tests {
    use std::os::unix::net::UnixListener;
    use std::thread;

    use super::*;
    use crate::state::sample_state;

    #[test]
    fn action_to_rpc_maps_core_actions() {
        let s = sample_state();
        let (m, args, _, _) = action_to_rpc(&UiAction::SetMode("eco".into()), &s).expect("rpc");
        assert_eq!(m, "set_mode");
        assert_eq!(args, vec![json!("eco")]);

        let (m, args, _, _) = action_to_rpc(&UiAction::AdjustPl1(1.0), &s).expect("rpc");
        assert_eq!(m, "set_custom");
        assert_eq!(args[0], json!(18.0));

        assert!(action_to_rpc(&UiAction::NextTab, &s).is_none());
        assert!(action_to_rpc(
            &UiAction::TogglePicker(crate::state::PickerKind::ScxScheduler),
            &s
        )
        .is_none());

        let (m, args, _, _) = action_to_rpc(&UiAction::SelectScxScheduler(None), &s).expect("rpc");
        assert_eq!(m, "set_scx");
        assert_eq!(args[0], Value::Null);

        let (m, args, _, _) =
            action_to_rpc(&UiAction::SelectInputProfile("mouse".into()), &s).expect("rpc");
        assert_eq!(m, "set_controller_profile");
        assert_eq!(args, vec![json!("mouse")]);

        let (m, args, _, _) =
            action_to_rpc(&UiAction::SelectControllerProfile("mouse".into()), &s).expect("rpc");
        assert_eq!(m, "select_controller_profile");
        assert_eq!(args, vec![json!("mouse")]);

        let (m, args, _, _) = action_to_rpc(
            &UiAction::SaveControllerProfile {
                key: None,
                name: "Browser".into(),
                process_names: vec!["opera".into()],
                base_key: Some("mouse".into()),
            },
            &s,
        )
        .expect("rpc");
        assert_eq!(m, "save_controller_profile");
        assert_eq!(
            args,
            vec![
                Value::Null,
                json!("Browser"),
                json!(["opera"]),
                json!("mouse")
            ]
        );

        let (m, args, _, _) = action_to_rpc(
            &UiAction::SetControllerMapping {
                profile_key: "mouse".into(),
                slot: "rt".into(),
                value: "mouse_left".into(),
            },
            &s,
        )
        .expect("rpc");
        assert_eq!(m, "set_controller_mapping");
        assert_eq!(args, vec![json!("mouse"), json!("rt"), json!("mouse_left")]);

        let (m, args, _, _) = action_to_rpc(&UiAction::NotifyOverlayOpen(true), &s).expect("rpc");
        assert_eq!(m, "set_overlay_open");
        assert_eq!(args, vec![json!(true)]);

        assert!(action_to_rpc(&UiAction::OpenNewControllerProfile, &s).is_none());
        assert!(action_to_rpc(&UiAction::OpenEditControllerProfile("mouse".into()), &s).is_none());
        assert!(action_to_rpc(&UiAction::CancelControllerEditor, &s).is_none());
    }

    #[test]
    fn ipc_client_round_trips_over_unix_socket() {
        let dir = std::env::temp_dir().join(format!("a8power-ipc-test-{}", std::process::id()));
        let _ = std::fs::create_dir_all(&dir);
        let sock = dir.join("test.sock");
        let _ = std::fs::remove_file(&sock);

        let listener = UnixListener::bind(&sock).expect("bind test sock");
        let server = thread::spawn(move || {
            let (mut conn, _) = listener.accept().expect("accept");
            let mut line = String::new();
            BufReader::new(&conn).read_line(&mut line).expect("read");
            let req: Value = serde_json::from_str(&line).expect("json");
            assert_eq!(req["method"], "set_mode");
            assert_eq!(req["args"][0], "eco");
            let reply = r#"{"ok":true,"state":{"mode":"eco","live_power_w":9.2}}"#;
            conn.write_all(reply.as_bytes()).expect("write");
            conn.write_all(b"\n").expect("newline");
        });

        let client = IpcClient::with_path(&sock);
        let reply = client
            .execute_action(&UiAction::SetMode("eco".into()), &sample_state())
            .expect("call ok");
        assert!(reply.ok);
        assert_eq!(reply.state.and_then(|s| s.mode).as_deref(), Some("eco"));
        server.join().expect("server thread");
        let _ = std::fs::remove_dir_all(&dir);
    }
}
