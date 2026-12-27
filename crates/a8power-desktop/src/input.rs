//! InputPlumber D-Bus `QuickAccess` (QAM) listener and gamepad interception.

use std::collections::HashMap;
use std::fs::{self, File, OpenOptions};
use std::io::{BufRead, BufReader, ErrorKind, Read, Write};
use std::os::unix::fs::OpenOptionsExt;
use std::os::unix::net::UnixStream;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::Sender;
use std::sync::{Arc, Mutex, OnceLock};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

use rustix::fs::OFlags;
use zbus::blocking::{Connection, MessageIterator, Proxy};
use zbus::MatchRule;

const INPUT_PLUMBER_BUS: &str = "org.shadowblip.InputPlumber";
const COMPOSITE_DEVICE_PATH: &str = "/org/shadowblip/InputPlumber/CompositeDevice0";
const COMPOSITE_DEVICE_IFACE: &str = "org.shadowblip.Input.CompositeDevice";
const DBUS_DEVICE_IFACE: &str = "org.shadowblip.Input.DBusDevice";

const INTERCEPT_NONE: u32 = 0;
const INTERCEPT_PASS: u32 = 1;
const INTERCEPT_ALL: u32 = 2;

const GAMEMODE_CACHE_TTL: Duration = Duration::from_secs(2);
const QAM_DEBOUNCE: Duration = Duration::from_millis(180);
const CANCEL_DEBOUNCE: Duration = Duration::from_millis(180);
const OSK_DEBOUNCE: Duration = Duration::from_millis(350);
const SCREENSHOT_DEBOUNCE: Duration = Duration::from_millis(500);

const KWIN_BUS: &str = "org.kde.KWin";
const KWIN_VK_PATH: &str = "/VirtualKeyboard";
const KWIN_VK_IFACE: &str = "org.kde.kwin.VirtualKeyboard";

const SCREENSAVER_BUS: &str = "org.freedesktop.ScreenSaver";
const SCREENSAVER_PATH: &str = "/org/freedesktop/ScreenSaver";
const SCREENSAVER_IFACE: &str = "org.freedesktop.ScreenSaver";
const IDLE_POKE_INTERVAL: Duration = Duration::from_secs(15);

const STICK_DEADZONE: f32 = 0.22;
const STICK_SCROLL_PX: f32 = 18.0;
const STICK_TICK_ACTIVE: Duration = Duration::from_millis(22);
const STICK_TICK_IDLE: Duration = Duration::from_millis(100);
const STICK_RETRY_INTERVAL: Duration = Duration::from_millis(500);
const REPEAT_INITIAL_DELAY: Duration = Duration::from_millis(380);
const REPEAT_INTERVAL: Duration = Duration::from_millis(85);
const LEFT_STICK_NAV_DEADZONE: f32 = 0.55;
const DAEMON_RECONNECT_INTERVAL: Duration = Duration::from_secs(1);
const JS_EVENT_AXIS: u8 = 0x02;
const JS_EVENT_INIT: u8 = 0x80;
const JS_AXIS_LEFT_X: u8 = 0;
const JS_AXIS_LEFT_Y: u8 = 1;
const JS_AXIS_RIGHT_Y: u8 = 4;

/// Tracks a held directional input and emits initial and auto-repeat events.
#[derive(Debug, Default)]
pub struct RepeatTracker {
    held: Option<GamepadEvent>,
    next_fire: Option<Instant>,
}

impl RepeatTracker {
    #[must_use]
    pub fn new() -> Self {
        Self::default()
    }

    /// Updates the currently held direction.
    ///
    /// Returns `Some(dir)` immediately when transitioning to a new direction.
    pub fn set_held(&mut self, dir: Option<GamepadEvent>, now: Instant) -> Option<GamepadEvent> {
        match dir {
            Some(d) => {
                if self.held == Some(d) {
                    None
                } else {
                    self.held = Some(d);
                    self.next_fire = Some(now + REPEAT_INITIAL_DELAY);
                    Some(d)
                }
            }
            None => {
                self.clear();
                None
            }
        }
    }

    /// Emits a repeat event if the held direction's next deadline has elapsed.
    pub fn poll(&mut self, now: Instant) -> Option<GamepadEvent> {
        let (Some(d), Some(next)) = (self.held, self.next_fire) else {
            return None;
        };
        if now >= next {
            self.next_fire = Some(now + REPEAT_INTERVAL);
            Some(d)
        } else {
            None
        }
    }

    /// Clears the held direction only if it matches `dir`.
    pub fn release(&mut self, dir: GamepadEvent) {
        if self.held == Some(dir) {
            self.clear();
        }
    }

    /// Clears any held direction and pending repeat timer.
    pub fn clear(&mut self) {
        self.held = None;
        self.next_fire = None;
    }
}

fn is_dir_event(ev: GamepadEvent) -> bool {
    matches!(
        ev,
        GamepadEvent::Up | GamepadEvent::Down | GamepadEvent::Left | GamepadEvent::Right
    )
}

fn stick_dir(lx: f32, ly: f32) -> Option<GamepadEvent> {
    let ax = lx.abs();
    let ay = ly.abs();
    if ax < LEFT_STICK_NAV_DEADZONE && ay < LEFT_STICK_NAV_DEADZONE {
        return None;
    }
    if ax >= ay {
        if lx < 0.0 {
            Some(GamepadEvent::Left)
        } else {
            Some(GamepadEvent::Right)
        }
    } else if ly < 0.0 {
        Some(GamepadEvent::Up)
    } else {
        Some(GamepadEvent::Down)
    }
}

fn debug_input_enabled() -> bool {
    static ENABLED: OnceLock<bool> = OnceLock::new();
    *ENABLED.get_or_init(|| {
        std::env::var("A8POWER_DEBUG_INPUT")
            .map(|v| v == "1" || v.eq_ignore_ascii_case("true"))
            .unwrap_or(false)
    })
}

/// Gamepad events forwarded from InputPlumber into the overlay event loop.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum GamepadEvent {
    ToggleOverlay,
    Up,
    Down,
    Left,
    Right,
    PrevTab,
    NextTab,
    Confirm,
    Cancel,
    Scroll(f32),
}

/// Returns `true` when Steam Game Mode (`gamescope` with `-e`/`--steam` or `gamescope-session`)
/// is running, so Steam keeps owning the physical QuickAccess button.
#[must_use]
pub fn is_gamescope_active(proc_root: &Path) -> bool {
    let Ok(entries) = fs::read_dir(proc_root) else {
        return false;
    };
    for entry in entries.flatten() {
        let name = entry.file_name();
        let Some(name_str) = name.to_str() else {
            continue;
        };
        if !name_str.bytes().all(|b| b.is_ascii_digit()) {
            continue;
        }
        let dir = entry.path();
        if let Ok(comm) = fs::read_to_string(dir.join("comm")) {
            let comm = comm.trim();
            if comm == "gamescope-session" {
                return true;
            }
            if comm == "gamescope" || comm == "gamescope-wl" {
                if let Ok(cmdline) = fs::read(dir.join("cmdline")) {
                    let args: Vec<&str> = cmdline
                        .split(|b| *b == 0)
                        .filter_map(|s| std::str::from_utf8(s).ok())
                        .collect();
                    if args.iter().any(|a| *a == "-e" || *a == "--steam") {
                        return true;
                    }
                }
            }
        }
    }
    false
}

/// RAII guard that manages InputPlumber `InterceptMode` and always restores `0` on drop.
#[derive(Debug)]
pub struct InterceptGuard {
    conn: Option<Connection>,
    applied_mode: Option<u32>,
    activation_configured: bool,
    last_gamemode_check: Option<(Instant, bool)>,
}

impl Default for InterceptGuard {
    fn default() -> Self {
        Self::new()
    }
}

impl InterceptGuard {
    #[must_use]
    pub fn new() -> Self {
        let conn = Connection::system().ok();
        Self {
            conn,
            applied_mode: None,
            activation_configured: false,
            last_gamemode_check: None,
        }
    }

    fn gamemode_active(&mut self) -> bool {
        let now = Instant::now();
        if let Some((checked_at, active)) = self.last_gamemode_check {
            if now.duration_since(checked_at) < GAMEMODE_CACHE_TTL {
                return active;
            }
        }
        let active = is_gamescope_active(Path::new("/proc"));
        self.last_gamemode_check = Some((now, active));
        active
    }

    /// Reconciles `InterceptMode` (`0` in Game Mode, `1` closed in Desktop, `2` open).
    pub fn sync(&mut self, overlay_open: bool) {
        let desired = if self.gamemode_active() {
            INTERCEPT_NONE
        } else if overlay_open {
            INTERCEPT_ALL
        } else {
            INTERCEPT_PASS
        };

        if self.applied_mode == Some(desired) {
            return;
        }
        if self.conn.is_none() {
            self.conn = Connection::system().ok();
        }
        let Some(conn) = &self.conn else {
            return;
        };

        if desired == INTERCEPT_PASS
            && (!self.activation_configured || self.applied_mode == Some(INTERCEPT_NONE))
            && configure_intercept_activation(conn).is_ok()
        {
            self.activation_configured = true;
        }

        if write_intercept_mode(conn, desired).is_ok() {
            self.applied_mode = Some(desired);
        } else {
            self.applied_mode = None;
            self.activation_configured = false;
            self.conn = None;
        }
    }
}

impl Drop for InterceptGuard {
    fn drop(&mut self) {
        if self.applied_mode != Some(INTERCEPT_NONE) {
            if let Some(conn) = &self.conn {
                let _ = write_intercept_mode(conn, INTERCEPT_NONE);
            }
            self.applied_mode = Some(INTERCEPT_NONE);
        }
    }
}

/// Best-effort restore of `InterceptMode = 0` for signal-driven shutdown paths.
pub fn restore_intercept_mode() {
    if let Ok(conn) = Connection::system() {
        let _ = write_intercept_mode(&conn, INTERCEPT_NONE);
    }
}

/// RAII guard that inhibits the session ScreenSaver while the overlay is open.
#[derive(Debug)]
pub struct IdleInhibitGuard {
    conn: Option<Connection>,
    cookie: Option<u32>,
    last_poke: Option<Instant>,
}

impl Default for IdleInhibitGuard {
    fn default() -> Self {
        Self::new()
    }
}

impl IdleInhibitGuard {
    #[must_use]
    pub fn new() -> Self {
        let conn = Connection::session().ok();
        Self {
            conn,
            cookie: None,
            last_poke: None,
        }
    }

    /// Acquires or releases the ScreenSaver inhibit cookie to match `overlay_open`.
    pub fn sync(&mut self, overlay_open: bool) {
        if overlay_open {
            if self.cookie.is_some() {
                return;
            }
            if self.conn.is_none() {
                self.conn = Connection::session().ok();
            }
            let Some(conn) = &self.conn else {
                return;
            };
            if let Ok(cookie) = inhibit_screensaver(conn) {
                self.cookie = Some(cookie);
                self.last_poke = Some(Instant::now());
                let _ = simulate_user_activity(conn);
            }
        } else if let Some(cookie) = self.cookie.take() {
            if let Some(conn) = &self.conn {
                let _ = uninhibit_screensaver(conn, cookie);
            }
            self.last_poke = None;
        }
    }

    /// Sends a rate-limited `SimulateUserActivity` call on user input while open.
    pub fn poke(&mut self) {
        if self.cookie.is_none() {
            return;
        }
        let now = Instant::now();
        if self
            .last_poke
            .is_some_and(|t| now.duration_since(t) < IDLE_POKE_INTERVAL)
        {
            return;
        }
        let Some(conn) = &self.conn else {
            return;
        };
        if simulate_user_activity(conn).is_ok() {
            self.last_poke = Some(now);
        }
    }
}

impl Drop for IdleInhibitGuard {
    fn drop(&mut self) {
        if let Some(cookie) = self.cookie.take() {
            if let Some(conn) = &self.conn {
                let _ = uninhibit_screensaver(conn, cookie);
            }
        }
    }
}

fn inhibit_screensaver(conn: &Connection) -> zbus::Result<u32> {
    let proxy = Proxy::new(conn, SCREENSAVER_BUS, SCREENSAVER_PATH, SCREENSAVER_IFACE)?;
    let reply = proxy.call_method("Inhibit", &("A8Power", "A8Power overlay open"))?;
    reply.body().deserialize::<u32>()
}

fn uninhibit_screensaver(conn: &Connection, cookie: u32) -> zbus::Result<()> {
    let proxy = Proxy::new(conn, SCREENSAVER_BUS, SCREENSAVER_PATH, SCREENSAVER_IFACE)?;
    let _ = proxy.call_method("UnInhibit", &(cookie,))?;
    Ok(())
}

fn simulate_user_activity(conn: &Connection) -> zbus::Result<()> {
    let proxy = Proxy::new(conn, SCREENSAVER_BUS, SCREENSAVER_PATH, SCREENSAVER_IFACE)?;
    let _ = proxy.call_method("SimulateUserActivity", &())?;
    Ok(())
}

fn configure_intercept_activation(conn: &Connection) -> zbus::Result<()> {
    let proxy = Proxy::new(
        conn,
        INPUT_PLUMBER_BUS,
        COMPOSITE_DEVICE_PATH,
        COMPOSITE_DEVICE_IFACE,
    )?;
    let _ = proxy.call_method(
        "SetInterceptActivation",
        &(
            vec!["Gamepad:Button:QuickAccess"],
            "Gamepad:Button:QuickAccess",
        ),
    )?;
    Ok(())
}

fn write_intercept_mode(conn: &Connection, mode: u32) -> zbus::Result<()> {
    let proxy = Proxy::new(
        conn,
        INPUT_PLUMBER_BUS,
        COMPOSITE_DEVICE_PATH,
        COMPOSITE_DEVICE_IFACE,
    )?;
    Ok(proxy.set_property("InterceptMode", mode)?)
}

fn is_qam_event(event: &str) -> bool {
    matches!(
        event,
        "ui_quick" | "QuickAccess" | "DBus:ui_quick" | "Gamepad:Button:QuickAccess"
    )
}

fn is_right_stick_y_event(event: &str) -> bool {
    matches!(event, "RightStickY" | "Gamepad:Axis:RightStick")
}

fn is_left_stick_x_event(event: &str) -> bool {
    matches!(event, "LeftStickX" | "Gamepad:Axis:LeftStickX")
}

fn is_left_stick_y_event(event: &str) -> bool {
    matches!(event, "LeftStickY" | "Gamepad:Axis:LeftStickY")
}

fn try_take_cancel_slot(last_cancel: &Mutex<Option<Instant>>, now: Instant) -> bool {
    let Ok(mut guard) = last_cancel.lock() else {
        return true;
    };
    if guard.is_some_and(|t| now.duration_since(t) < CANCEL_DEBOUNCE) {
        return false;
    }
    *guard = Some(now);
    true
}

#[derive(Clone, Copy, Debug, PartialEq)]
enum DaemonGamepadEvent {
    Ry(f32),
    Lx(f32),
    Ly(f32),
    East,
}

fn parse_daemon_gamepad_event(line: &str) -> Option<DaemonGamepadEvent> {
    let val: serde_json::Value = serde_json::from_str(line).ok()?;
    let ev = val.get("event")?.as_str()?;
    match ev {
        "ry" => {
            let v = val.get("value")?.as_f64()? as f32;
            Some(DaemonGamepadEvent::Ry(v.clamp(-1.0, 1.0)))
        }
        "lx" => {
            let v = val.get("value")?.as_f64()? as f32;
            Some(DaemonGamepadEvent::Lx(v.clamp(-1.0, 1.0)))
        }
        "ly" => {
            let v = val.get("value")?.as_f64()? as f32;
            Some(DaemonGamepadEvent::Ly(v.clamp(-1.0, 1.0)))
        }
        "east" if val.get("value").and_then(serde_json::Value::as_i64) == Some(1) => {
            Some(DaemonGamepadEvent::East)
        }
        _ => None,
    }
}

fn map_button_event(event: &str, intercepting: bool) -> Option<GamepadEvent> {
    match event {
        "ui_quick" | "QuickAccess" | "Gamepad:Button:QuickAccess" => {
            Some(GamepadEvent::ToggleOverlay)
        }
        "ui_up" | "DPadUp" | "Gamepad:Button:DPadUp" if intercepting => Some(GamepadEvent::Up),
        "ui_down" | "DPadDown" | "Gamepad:Button:DPadDown" if intercepting => {
            Some(GamepadEvent::Down)
        }
        "ui_left" | "DPadLeft" | "Gamepad:Button:DPadLeft" if intercepting => {
            Some(GamepadEvent::Left)
        }
        "ui_right" | "DPadRight" | "Gamepad:Button:DPadRight" if intercepting => {
            Some(GamepadEvent::Right)
        }
        "ui_l1" | "LeftBumper" | "Gamepad:Button:LeftBumper" if intercepting => {
            Some(GamepadEvent::PrevTab)
        }
        "ui_r1" | "RightBumper" | "Gamepad:Button:RightBumper" if intercepting => {
            Some(GamepadEvent::NextTab)
        }
        "ui_accept" | "South" | "Gamepad:Button:South" | "A" if intercepting => {
            Some(GamepadEvent::Confirm)
        }
        "ui_action" | "ui_back" | "ui_cancel" | "East" | "Gamepad:Button:East" | "B"
            if intercepting =>
        {
            Some(GamepadEvent::Cancel)
        }
        "ui_scroll_up" if intercepting => Some(GamepadEvent::Scroll(-36.0)),
        "ui_scroll_down" if intercepting => Some(GamepadEvent::Scroll(36.0)),
        _ => None,
    }
}

/// Spawns the InputPlumber D-Bus listener thread.
///
/// Logs once and exits cleanly if InputPlumber is unavailable on the system bus.
pub fn spawn_input_listener(
    tx: Sender<GamepadEvent>,
    overlay_open: Arc<AtomicBool>,
    last_cancel: Arc<Mutex<Option<Instant>>>,
    dpad_repeat: Arc<Mutex<RepeatTracker>>,
    stop: Arc<AtomicBool>,
    on_wake: impl Fn() + Send + 'static,
) -> JoinHandle<()> {
    thread::spawn(move || {
        let Ok(conn) = Connection::system() else {
            eprintln!("a8power-desktop: system D-Bus unavailable; InputPlumber QAM disabled");
            return;
        };

        if !is_gamescope_active(Path::new("/proc")) {
            let _ = configure_intercept_activation(&conn);
            let initial_mode = if overlay_open.load(Ordering::Relaxed) {
                INTERCEPT_ALL
            } else {
                INTERCEPT_PASS
            };
            let _ = write_intercept_mode(&conn, initial_mode);
        }

        let rule = match MatchRule::builder()
            .msg_type(zbus::message::Type::Signal)
            .sender(INPUT_PLUMBER_BUS)
            .map(|b| b.build())
        {
            Ok(rule) => rule,
            Err(err) => {
                eprintln!("a8power-desktop: invalid InputPlumber match rule: {err}");
                return;
            }
        };

        let Ok(iter) = MessageIterator::for_match_rule(rule, &conn, None) else {
            eprintln!(
                "a8power-desktop: InputPlumber listener unavailable; tray/--toggle still active"
            );
            return;
        };

        let mut qam_down = false;
        let mut last_qam_trigger: Option<Instant> = None;
        let mut last_osk_trigger: Option<Instant> = None;
        let mut last_screenshot_trigger: Option<Instant> = None;
        let mut last_down: HashMap<String, bool> = HashMap::new();
        let mut stick_lx: f32 = 0.0;
        let mut stick_ly: f32 = 0.0;
        let mut stick_repeat = RepeatTracker::new();
        let mut prev_intercepting = overlay_open.load(Ordering::Relaxed);

        for item in iter {
            if stop.load(Ordering::Relaxed) {
                break;
            }
            let Ok(msg) = item else {
                continue;
            };
            let header = msg.header();
            let iface = header.interface().map(|i| i.as_str());
            let member = header.member().map(|m| m.as_str());

            if (iface, member) == (Some(DBUS_DEVICE_IFACE), Some("InputEvent")) {
                let Ok((event, value)) = msg.body().deserialize::<(String, f64)>() else {
                    continue;
                };
                let intercepting = overlay_open.load(Ordering::Relaxed);
                if intercepting != prev_intercepting {
                    last_down.clear();
                    qam_down = false;
                    stick_lx = 0.0;
                    stick_ly = 0.0;
                    stick_repeat.clear();
                    if !intercepting {
                        dpad_repeat
                            .lock()
                            .expect("dpad_repeat lock poisoned")
                            .clear();
                    }
                    prev_intercepting = intercepting;
                }
                if debug_input_enabled() {
                    eprintln!(
                        "a8power-desktop[input]: event={event:?} value={value:.3} intercepting={intercepting}"
                    );
                }

                if is_right_stick_y_event(&event) {
                    let norm = (value as f32).clamp(-1.0, 1.0);
                    if intercepting && norm.abs() > STICK_DEADZONE {
                        let _ = tx.send(GamepadEvent::Scroll(norm * STICK_SCROLL_PX));
                        on_wake();
                    }
                    continue;
                }

                if is_left_stick_x_event(&event) || is_left_stick_y_event(&event) {
                    let norm = (value as f32).clamp(-1.0, 1.0);
                    if intercepting {
                        if is_left_stick_x_event(&event) {
                            stick_lx = norm;
                        } else {
                            stick_ly = norm;
                        }
                        if let Some(fire) =
                            stick_repeat.set_held(stick_dir(stick_lx, stick_ly), Instant::now())
                        {
                            let _ = tx.send(fire);
                            on_wake();
                        }
                    } else {
                        stick_lx = 0.0;
                        stick_ly = 0.0;
                        stick_repeat.clear();
                    }
                    continue;
                }

                let pressed = value > 0.5;
                if is_qam_event(&event) {
                    let rising = pressed && !qam_down;
                    qam_down = pressed;
                    if !rising {
                        continue;
                    }
                    let now = Instant::now();
                    if last_qam_trigger.is_some_and(|t| now.duration_since(t) < QAM_DEBOUNCE) {
                        continue;
                    }
                    if !is_gamescope_active(Path::new("/proc")) {
                        last_qam_trigger = Some(now);
                        let _ = tx.send(GamepadEvent::ToggleOverlay);
                        on_wake();
                    }
                    continue;
                }

                let was_down = last_down.insert(event.clone(), pressed).unwrap_or(false);
                if event == "a8_osk" {
                    if pressed && !was_down {
                        let now = Instant::now();
                        let debounced =
                            last_osk_trigger.is_some_and(|t| now.duration_since(t) < OSK_DEBOUNCE);
                        if !debounced && !is_gamescope_active(Path::new("/proc")) {
                            last_osk_trigger = Some(now);
                            thread::spawn(toggle_kwin_virtual_keyboard);
                        }
                    }
                    continue;
                }
                if event == "a8_screenshot" {
                    if pressed && !was_down {
                        let now = Instant::now();
                        let debounced = last_screenshot_trigger
                            .is_some_and(|t| now.duration_since(t) < SCREENSHOT_DEBOUNCE);
                        if !debounced && !is_gamescope_active(Path::new("/proc")) {
                            last_screenshot_trigger = Some(now);
                            let _ = std::process::Command::new("spectacle")
                                .args(["-f", "-b", "-n"])
                                .spawn();
                        }
                    }
                    continue;
                }
                if let Some(ev) = map_button_event(&event, intercepting) {
                    if is_dir_event(ev) {
                        let now = Instant::now();
                        if pressed && !was_down {
                            if let Some(fire) = dpad_repeat
                                .lock()
                                .expect("dpad_repeat lock poisoned")
                                .set_held(Some(ev), now)
                            {
                                let _ = tx.send(fire);
                                on_wake();
                            }
                        } else if !pressed && was_down {
                            dpad_repeat
                                .lock()
                                .expect("dpad_repeat lock poisoned")
                                .release(ev);
                        }
                        continue;
                    }
                    if !pressed || was_down {
                        continue;
                    }
                    if ev == GamepadEvent::Cancel
                        && !try_take_cancel_slot(&last_cancel, Instant::now())
                    {
                        continue;
                    }
                    let _ = tx.send(ev);
                    on_wake();
                }
            }
        }
    })
}

/// Toggles KDE Plasma's KWin virtual keyboard over the session D-Bus.
fn toggle_kwin_virtual_keyboard() {
    let Ok(conn) = Connection::session() else {
        return;
    };
    let Ok(proxy) = Proxy::new(&conn, KWIN_BUS, KWIN_VK_PATH, KWIN_VK_IFACE) else {
        return;
    };
    let visible = proxy.get_property::<bool>("visible").unwrap_or(false);
    if visible {
        let _ = proxy.set_property("active", false);
    } else {
        let _ = proxy.call_noreply("forceActivate", &());
    }
}

/// Opens all readable `/dev/input/js*` joystick devices in non-blocking mode.
fn open_joystick_devices() -> Vec<File> {
    let Ok(entries) = fs::read_dir("/dev/input") else {
        return Vec::new();
    };
    let mut devs = Vec::new();
    for entry in entries.flatten() {
        let name = entry.file_name();
        let Some(name_str) = name.to_str() else {
            continue;
        };
        if !name_str.starts_with("js")
            || !name_str[2..].bytes().all(|b| b.is_ascii_digit())
            || name_str.len() == 2
        {
            continue;
        }
        if let Ok(file) = OpenOptions::new()
            .read(true)
            .custom_flags(OFlags::NONBLOCK.bits() as i32)
            .open(entry.path())
        {
            devs.push(file);
        }
    }
    devs
}

/// Spawns a non-blocking `/dev/input/js*` reader thread that emits left-stick navigation
/// (with hold-to-repeat), right-stick Y scroll events, and polls `dpad_repeat`.
///
/// Only emits while `overlay_open` is `true` and keeps polling `dpad_repeat` even when no
/// joystick device is readable.
pub fn spawn_stick_scroll_listener(
    tx: Sender<GamepadEvent>,
    overlay_open: Arc<AtomicBool>,
    dpad_repeat: Arc<Mutex<RepeatTracker>>,
    stop: Arc<AtomicBool>,
    on_wake: impl Fn() + Send + 'static,
) -> JoinHandle<()> {
    thread::spawn(move || {
        let mut devs: Vec<File> = Vec::new();
        let mut lx_norm: f32 = 0.0;
        let mut ly_norm: f32 = 0.0;
        let mut ry_norm: f32 = 0.0;
        let mut stick_repeat = RepeatTracker::new();
        let mut last_dev_retry: Option<Instant> = None;
        let mut buf = [0u8; 8];

        while !stop.load(Ordering::Relaxed) {
            if !overlay_open.load(Ordering::Relaxed) {
                lx_norm = 0.0;
                ly_norm = 0.0;
                ry_norm = 0.0;
                stick_repeat.clear();
                dpad_repeat
                    .lock()
                    .expect("dpad_repeat lock poisoned")
                    .clear();
                devs.clear();
                last_dev_retry = None;
                thread::sleep(STICK_TICK_IDLE);
                continue;
            }

            let now = Instant::now();
            if devs.is_empty()
                && last_dev_retry.is_none_or(|t| now.duration_since(t) >= STICK_RETRY_INTERVAL)
            {
                devs = open_joystick_devices();
                last_dev_retry = Some(now);
            }

            let mut idx = 0;
            while idx < devs.len() {
                let mut drop_dev = false;
                loop {
                    match devs[idx].read(&mut buf) {
                        Ok(8) => {
                            let value = i16::from_le_bytes([buf[4], buf[5]]);
                            let ev_type = buf[6];
                            let number = buf[7];
                            if ev_type & JS_EVENT_INIT == 0 && ev_type == JS_EVENT_AXIS {
                                let norm = (f32::from(value) / 32767.0).clamp(-1.0, 1.0);
                                match number {
                                    JS_AXIS_LEFT_X => lx_norm = norm,
                                    JS_AXIS_LEFT_Y => ly_norm = norm,
                                    JS_AXIS_RIGHT_Y => ry_norm = norm,
                                    _ => {}
                                }
                            }
                        }
                        Ok(0) => {
                            drop_dev = true;
                            break;
                        }
                        Ok(_) => continue,
                        Err(err) if err.kind() == std::io::ErrorKind::WouldBlock => break,
                        Err(_) => {
                            drop_dev = true;
                            break;
                        }
                    }
                }
                if drop_dev {
                    devs.swap_remove(idx);
                } else {
                    idx += 1;
                }
            }

            if let Some(ev) = dpad_repeat
                .lock()
                .expect("dpad_repeat lock poisoned")
                .poll(now)
            {
                let _ = tx.send(ev);
                on_wake();
            }

            let dir = stick_dir(lx_norm, ly_norm);
            if let Some(ev) = stick_repeat
                .set_held(dir, now)
                .or_else(|| stick_repeat.poll(now))
            {
                let _ = tx.send(ev);
                on_wake();
            }

            if ry_norm.abs() > STICK_DEADZONE {
                let _ = tx.send(GamepadEvent::Scroll(ry_norm * STICK_SCROLL_PX));
                on_wake();
            }

            thread::sleep(STICK_TICK_ACTIVE);
        }
    })
}

/// Subscribes to the root `a8powerd` evdev stream for `ABS_RY` hold-to-scroll and `BTN_EAST`.
///
/// Reconnects automatically if the daemon restarts or the socket is temporarily absent.
pub fn spawn_daemon_gamepad_listener(
    sock_path: PathBuf,
    tx: Sender<GamepadEvent>,
    overlay_open: Arc<AtomicBool>,
    last_cancel: Arc<Mutex<Option<Instant>>>,
    stop: Arc<AtomicBool>,
    on_wake: impl Fn() + Send + 'static,
) -> JoinHandle<()> {
    thread::spawn(move || {
        while !stop.load(Ordering::Relaxed) {
            let Ok(mut stream) = UnixStream::connect(&sock_path) else {
                thread::sleep(DAEMON_RECONNECT_INTERVAL);
                continue;
            };
            if stream
                .set_read_timeout(Some(Duration::from_secs(2)))
                .is_err()
                || stream
                    .set_write_timeout(Some(Duration::from_secs(2)))
                    .is_err()
                || stream
                    .write_all(br#"{"id":1,"method":"subscribe_gamepad","params":[]}"#)
                    .is_err()
                || stream.write_all(b"\n").is_err()
                || stream.flush().is_err()
            {
                thread::sleep(DAEMON_RECONNECT_INTERVAL);
                continue;
            }

            let mut reader = BufReader::new(stream);
            let mut ack = String::new();
            let ack_ok = reader
                .read_line(&mut ack)
                .ok()
                .filter(|&n| n > 0)
                .and_then(|_| serde_json::from_str::<serde_json::Value>(&ack).ok())
                .and_then(|v| v.get("ok").and_then(serde_json::Value::as_bool))
                .unwrap_or(false);
            if !ack_ok {
                thread::sleep(DAEMON_RECONNECT_INTERVAL);
                continue;
            }
            if reader
                .get_ref()
                .set_read_timeout(Some(STICK_TICK_ACTIVE))
                .is_err()
            {
                thread::sleep(DAEMON_RECONNECT_INTERVAL);
                continue;
            }

            let mut buf = String::new();
            let mut stick_ry: f32 = 0.0;
            let mut stick_lx: f32 = 0.0;
            let mut stick_ly: f32 = 0.0;
            let mut stick_repeat = RepeatTracker::new();
            let mut last_tick = Instant::now();

            while !stop.load(Ordering::Relaxed) {
                match reader.read_line(&mut buf) {
                    Ok(0) => break,
                    Ok(_) if buf.ends_with('\n') => {
                        if let Some(ev) = parse_daemon_gamepad_event(buf.trim_end()) {
                            let open = overlay_open.load(Ordering::Relaxed);
                            match ev {
                                DaemonGamepadEvent::Ry(v) => {
                                    stick_ry = if open { v } else { 0.0 };
                                }
                                DaemonGamepadEvent::Lx(v) => {
                                    stick_lx = if open { v } else { 0.0 };
                                    if open {
                                        if let Some(fire) = stick_repeat
                                            .set_held(stick_dir(stick_lx, stick_ly), Instant::now())
                                        {
                                            let _ = tx.send(fire);
                                            on_wake();
                                        }
                                    }
                                }
                                DaemonGamepadEvent::Ly(v) => {
                                    stick_ly = if open { v } else { 0.0 };
                                    if open {
                                        if let Some(fire) = stick_repeat
                                            .set_held(stick_dir(stick_lx, stick_ly), Instant::now())
                                        {
                                            let _ = tx.send(fire);
                                            on_wake();
                                        }
                                    }
                                }
                                DaemonGamepadEvent::East => {
                                    if open && try_take_cancel_slot(&last_cancel, Instant::now()) {
                                        let _ = tx.send(GamepadEvent::Cancel);
                                        on_wake();
                                    }
                                }
                            }
                        }
                        buf.clear();
                    }
                    Ok(_) => {}
                    Err(err)
                        if matches!(err.kind(), ErrorKind::WouldBlock | ErrorKind::TimedOut) => {}
                    Err(_) => break,
                }

                if !overlay_open.load(Ordering::Relaxed) {
                    stick_ry = 0.0;
                    stick_lx = 0.0;
                    stick_ly = 0.0;
                    stick_repeat.clear();
                } else {
                    if let Some(fire) = stick_repeat.poll(Instant::now()) {
                        let _ = tx.send(fire);
                        on_wake();
                    }
                    if stick_ry.abs() > STICK_DEADZONE && last_tick.elapsed() >= STICK_TICK_ACTIVE {
                        let _ = tx.send(GamepadEvent::Scroll(stick_ry * STICK_SCROLL_PX));
                        last_tick = Instant::now();
                        on_wake();
                    }
                }
            }
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn gamescope_detection_ignores_plain_desktop_and_detects_steam_flag() {
        let dir =
            std::env::temp_dir().join(format!("a8power-gamescope-test-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        let p1 = dir.join("1234");
        fs::create_dir_all(&p1).expect("mkdir");
        fs::write(p1.join("comm"), "kwin_wayland\n").expect("comm");
        assert!(!is_gamescope_active(&dir));

        let p2 = dir.join("5678");
        fs::create_dir_all(&p2).expect("mkdir");
        fs::write(p2.join("comm"), "gamescope\n").expect("comm");
        fs::write(p2.join("cmdline"), b"gamescope\0-W\x001920\0-e\0").expect("cmdline");
        assert!(is_gamescope_active(&dir));

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn map_button_event_gates_navigation_on_intercept() {
        assert_eq!(
            map_button_event("QuickAccess", false),
            Some(GamepadEvent::ToggleOverlay)
        );
        assert_eq!(map_button_event("DPadUp", false), None);
        assert_eq!(map_button_event("DPadUp", true), Some(GamepadEvent::Up));
        assert_eq!(
            map_button_event("LeftBumper", true),
            Some(GamepadEvent::PrevTab)
        );
        assert_eq!(map_button_event("East", true), Some(GamepadEvent::Cancel));
    }

    #[test]
    fn map_button_event_supports_inputplumber_ui_names() {
        assert_eq!(
            map_button_event("ui_quick", false),
            Some(GamepadEvent::ToggleOverlay)
        );
        assert_eq!(
            map_button_event("ui_quick", true),
            Some(GamepadEvent::ToggleOverlay)
        );
        let cases = [
            ("ui_up", GamepadEvent::Up),
            ("ui_down", GamepadEvent::Down),
            ("ui_left", GamepadEvent::Left),
            ("ui_right", GamepadEvent::Right),
            ("ui_l1", GamepadEvent::PrevTab),
            ("ui_r1", GamepadEvent::NextTab),
            ("ui_accept", GamepadEvent::Confirm),
            ("ui_action", GamepadEvent::Cancel),
            ("ui_back", GamepadEvent::Cancel),
            ("ui_cancel", GamepadEvent::Cancel),
            ("Gamepad:Button:East", GamepadEvent::Cancel),
            ("Gamepad:Button:South", GamepadEvent::Confirm),
            ("Gamepad:Button:DPadUp", GamepadEvent::Up),
            ("B", GamepadEvent::Cancel),
            ("ui_scroll_up", GamepadEvent::Scroll(-36.0)),
            ("ui_scroll_down", GamepadEvent::Scroll(36.0)),
        ];
        for (name, expected) in cases {
            assert_eq!(
                map_button_event(name, false),
                None,
                "{name} ignored when not intercepting"
            );
            assert_eq!(
                map_button_event(name, true),
                Some(expected),
                "{name} mapped when intercepting"
            );
        }
    }

    #[test]
    fn cancel_debounce_deduplicates_within_window() {
        let last = Mutex::new(None);
        let t0 = Instant::now();
        assert!(try_take_cancel_slot(&last, t0));
        assert!(!try_take_cancel_slot(&last, t0 + Duration::from_millis(50)));
        assert!(try_take_cancel_slot(&last, t0 + CANCEL_DEBOUNCE));
    }

    #[test]
    fn parse_daemon_gamepad_event_handles_ry_and_east() {
        assert_eq!(
            parse_daemon_gamepad_event(r#"{"event":"ry","value":0.75}"#),
            Some(DaemonGamepadEvent::Ry(0.75))
        );
        assert_eq!(
            parse_daemon_gamepad_event(r#"{"event":"ry","value":2.0}"#),
            Some(DaemonGamepadEvent::Ry(1.0))
        );
        assert_eq!(
            parse_daemon_gamepad_event(r#"{"event":"lx","value":-0.6}"#),
            Some(DaemonGamepadEvent::Lx(-0.6))
        );
        assert_eq!(
            parse_daemon_gamepad_event(r#"{"event":"lx","value":-2.5}"#),
            Some(DaemonGamepadEvent::Lx(-1.0))
        );
        assert_eq!(
            parse_daemon_gamepad_event(r#"{"event":"ly","value":0.8}"#),
            Some(DaemonGamepadEvent::Ly(0.8))
        );
        assert_eq!(
            parse_daemon_gamepad_event(r#"{"event":"ly","value":3.0}"#),
            Some(DaemonGamepadEvent::Ly(1.0))
        );
        assert_eq!(
            parse_daemon_gamepad_event(r#"{"event":"east","value":1}"#),
            Some(DaemonGamepadEvent::East)
        );
        assert_eq!(
            parse_daemon_gamepad_event(r#"{"event":"east","value":0}"#),
            None
        );
        assert_eq!(parse_daemon_gamepad_event("not json"), None);
    }

    #[test]
    fn repeat_tracker_initial_delay_interval_and_release() {
        let mut tracker = RepeatTracker::new();
        let t0 = Instant::now();

        // Initial press fires immediately.
        assert_eq!(
            tracker.set_held(Some(GamepadEvent::Down), t0),
            Some(GamepadEvent::Down)
        );
        // Holding same direction does not re-fire immediately.
        assert_eq!(
            tracker.set_held(Some(GamepadEvent::Down), t0 + Duration::from_millis(50)),
            None
        );
        // Before initial delay (380ms), poll yields nothing.
        assert_eq!(tracker.poll(t0 + Duration::from_millis(379)), None);
        // At initial delay, poll fires first repeat.
        let t1 = t0 + REPEAT_INITIAL_DELAY;
        assert_eq!(tracker.poll(t1), Some(GamepadEvent::Down));
        // Before repeat interval (85ms), poll yields nothing.
        assert_eq!(tracker.poll(t1 + Duration::from_millis(84)), None);
        // At repeat interval, poll fires again.
        let t2 = t1 + REPEAT_INTERVAL;
        assert_eq!(tracker.poll(t2), Some(GamepadEvent::Down));

        // Changing direction fires immediately and resets initial delay.
        assert_eq!(
            tracker.set_held(Some(GamepadEvent::Right), t2 + Duration::from_millis(10)),
            Some(GamepadEvent::Right)
        );
        let t3 = t2 + Duration::from_millis(10);
        // Releasing the old direction does not clear the new one.
        tracker.release(GamepadEvent::Down);
        assert_eq!(
            tracker.poll(t3 + REPEAT_INITIAL_DELAY),
            Some(GamepadEvent::Right)
        );

        // Release clears repeat.
        assert_eq!(tracker.set_held(None, t3 + REPEAT_INITIAL_DELAY), None);
        assert_eq!(tracker.poll(t3 + Duration::from_secs(2)), None);
    }

    #[test]
    fn stick_dir_respects_deadzone_and_dominant_axis() {
        assert_eq!(stick_dir(0.0, 0.0), None);
        assert_eq!(stick_dir(0.54, -0.54), None);
        assert_eq!(stick_dir(-0.8, 0.2), Some(GamepadEvent::Left));
        assert_eq!(stick_dir(0.8, 0.2), Some(GamepadEvent::Right));
        assert_eq!(stick_dir(0.2, -0.8), Some(GamepadEvent::Up));
        assert_eq!(stick_dir(0.2, 0.8), Some(GamepadEvent::Down));
    }
}
