//! Single-instance control socket and pure-Rust `zbus` system tray (SNI + dbusmenu).

use std::collections::HashMap;
use std::io::{BufRead, BufReader, Write};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::Sender;
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::Duration;

use tiny_skia::{Color, FillRule, Paint, PathBuilder, Pixmap, Transform};
use zbus::blocking::connection;
use zbus::interface;
use zbus::zvariant::{OwnedValue, Value};

use crate::state::{ClawState, UiAction};
use crate::theme;

/// Control commands accepted over `$XDG_RUNTIME_DIR/a8power-desktop.ctl.sock`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum ControlCommand {
    Toggle,
    Show,
    Hide,
    Quit,
}

/// Returns the per-user control socket path for single-instance CLI commands.
#[must_use]
pub fn control_socket_path() -> PathBuf {
    if let Ok(dir) = std::env::var("XDG_RUNTIME_DIR") {
        if !dir.is_empty() {
            return PathBuf::from(dir).join("a8power-desktop.ctl.sock");
        }
    }
    let uid = rustix::process::getuid().as_raw();
    PathBuf::from(format!("/tmp/a8power-desktop-{uid}.ctl.sock"))
}

/// Sends a single command (`toggle`, `show`, `hide`, `quit`) to a running instance.
/// Returns `true` if a running instance accepted the command.
#[must_use]
pub fn send_control_command(cmd: &str) -> bool {
    let path = control_socket_path();
    let Ok(mut stream) = UnixStream::connect(&path) else {
        return false;
    };
    let _ = stream.set_write_timeout(Some(Duration::from_secs(1)));
    let _ = stream.set_read_timeout(Some(Duration::from_secs(1)));
    if writeln!(stream, "{cmd}").is_err() {
        return false;
    }
    let _ = stream.flush();
    let mut ack = String::new();
    let _ = BufReader::new(stream).read_line(&mut ack);
    true
}

/// Spawns the UNIX control socket listener for `--toggle` / `--show` / `--hide` / `--quit`.
pub fn spawn_control_listener(
    tx: Sender<ControlCommand>,
    stop: Arc<AtomicBool>,
    on_wake: impl Fn() + Send + 'static,
) -> Option<JoinHandle<()>> {
    let path = control_socket_path();
    let _ = std::fs::remove_file(&path);
    let listener = UnixListener::bind(&path).ok()?;
    let _ = listener.set_nonblocking(true);

    Some(thread::spawn(move || {
        while !stop.load(Ordering::Relaxed) {
            match listener.accept() {
                Ok((mut stream, _)) => {
                    let _ = stream.set_read_timeout(Some(Duration::from_secs(1)));
                    let mut line = String::new();
                    if BufReader::new(&stream).read_line(&mut line).is_ok() {
                        let cmd = match line.trim() {
                            "toggle" => Some(ControlCommand::Toggle),
                            "show" => Some(ControlCommand::Show),
                            "hide" => Some(ControlCommand::Hide),
                            "quit" => Some(ControlCommand::Quit),
                            _ => None,
                        };
                        if let Some(cmd) = cmd {
                            let _ = tx.send(cmd);
                            on_wake();
                            let _ = writeln!(stream, "ok");
                        }
                    }
                }
                Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                    thread::sleep(Duration::from_millis(80));
                }
                Err(_) => break,
            }
        }
        let _ = std::fs::remove_file(&path);
    }))
}

/// Renders a crisp 32x32 ARGB32 (big-endian network byte order) tray badge icon.
#[must_use]
pub fn render_tray_icon_argb() -> (i32, i32, Vec<u8>) {
    let size = 32u32;
    let mut pm = Pixmap::new(size, size).expect("32x32 pixmap");
    theme::fill_rounded_rect(
        &mut pm,
        2.0,
        2.0,
        28.0,
        28.0,
        5.0,
        Color::from_rgba8(217, 38, 38, 255),
    );

    // White 3-slash MSI Claw mark matching src/components/ClawIcon.tsx (viewBox="0 0 24 24").
    let mut paint = Paint::default();
    paint.set_color(Color::from_rgba8(255, 255, 255, 255));
    paint.anti_alias = true;
    let transform = Transform::from_scale(22.0 / 24.0, 22.0 / 24.0).post_translate(5.0, 5.0);

    let slashes = [
        ((14.5, 2.5), (7.5, 5.2), (2.5, 14.5), (10.8, 8.8)),
        ((21.0, 2.0), (10.0, 7.5), (2.5, 20.5), (14.2, 11.7)),
        ((21.5, 9.0), (13.8, 12.5), (8.5, 21.5), (17.2, 15.8)),
    ];
    for (p0, c1, p1, c2) in slashes {
        let mut pb = PathBuilder::new();
        pb.move_to(p0.0, p0.1);
        pb.quad_to(c1.0, c1.1, p1.0, p1.1);
        pb.quad_to(c2.0, c2.1, p0.0, p0.1);
        pb.close();
        if let Some(path) = pb.finish() {
            pm.fill_path(&path, &paint, FillRule::Winding, transform, None);
        }
    }

    // Convert tiny-skia premultiplied RGBA -> SNI network-byte-order ARGB.
    let mut out = Vec::with_capacity((size * size * 4) as usize);
    for px in pm.data().as_chunks::<4>().0 {
        out.push(px[3]);
        out.push(px[0]);
        out.push(px[1]);
        out.push(px[2]);
    }
    (size as i32, size as i32, out)
}

#[derive(Clone)]
struct TrayEventSink {
    actions: Sender<UiAction>,
    control: Sender<ControlCommand>,
    state: Arc<Mutex<ClawState>>,
    wake: Arc<dyn Fn() + Send + Sync>,
}

type IconPixmap = (i32, i32, Vec<u8>);
type ToolTip = (String, Vec<IconPixmap>, String, String);

struct StatusNotifier {
    sink: TrayEventSink,
    icon: IconPixmap,
}

#[interface(name = "org.kde.StatusNotifierItem")]
impl StatusNotifier {
    #[zbus(property)]
    fn category(&self) -> &str {
        "Hardware"
    }

    #[zbus(property)]
    fn id(&self) -> &str {
        "a8power-desktop"
    }

    #[zbus(property)]
    fn title(&self) -> &str {
        "A8Power"
    }

    #[zbus(property)]
    fn status(&self) -> &str {
        "Active"
    }

    #[zbus(property)]
    fn menu(&self) -> zbus::zvariant::OwnedObjectPath {
        zbus::zvariant::OwnedObjectPath::try_from("/MenuBar").expect("valid object path")
    }

    #[zbus(property)]
    fn icon_pixmap(&self) -> Vec<IconPixmap> {
        vec![self.icon.clone()]
    }

    #[zbus(property)]
    fn item_is_menu(&self) -> bool {
        false
    }

    #[zbus(property)]
    fn tool_tip(&self) -> ToolTip {
        let state = self.sink.state.lock().expect("tray state lock poisoned");
        let mode = state.mode.as_deref().unwrap_or("balanced");
        let watts = state
            .live_power_w
            .map_or_else(|| "--".to_owned(), |w| format!("{w:.1} W"));
        (
            String::new(),
            Vec::new(),
            "A8Power".to_owned(),
            format!("{mode} · {watts}"),
        )
    }

    fn activate(&self, _x: i32, _y: i32) {
        let _ = self.sink.control.send(ControlCommand::Toggle);
        (self.sink.wake)();
    }

    fn secondary_activate(&self, _x: i32, _y: i32) {
        let _ = self.sink.control.send(ControlCommand::Toggle);
        (self.sink.wake)();
    }
}

struct DbusMenu {
    sink: TrayEventSink,
}

type MenuItemTuple = (i32, HashMap<String, OwnedValue>, Vec<OwnedValue>);

fn menu_label(id: i32, label: &str, enabled: bool) -> OwnedValue {
    let mut props: HashMap<String, OwnedValue> = HashMap::new();
    props.insert(
        "label".to_owned(),
        OwnedValue::try_from(Value::from(label)).expect("string value"),
    );
    props.insert(
        "enabled".to_owned(),
        OwnedValue::try_from(Value::from(enabled)).expect("bool value"),
    );
    let tuple: MenuItemTuple = (id, props, Vec::new());
    OwnedValue::try_from(Value::from(tuple)).expect("menu item value")
}

fn menu_separator(id: i32) -> OwnedValue {
    let mut props: HashMap<String, OwnedValue> = HashMap::new();
    props.insert(
        "type".to_owned(),
        OwnedValue::try_from(Value::from("separator")).expect("string value"),
    );
    let tuple: MenuItemTuple = (id, props, Vec::new());
    OwnedValue::try_from(Value::from(tuple)).expect("menu separator value")
}

#[interface(name = "com.canonical.dbusmenu")]
impl DbusMenu {
    #[zbus(property)]
    fn version(&self) -> u32 {
        3
    }

    #[zbus(property)]
    fn status(&self) -> &str {
        "normal"
    }

    fn get_layout(
        &self,
        _parent_id: i32,
        _recursion_depth: i32,
        _property_names: Vec<String>,
    ) -> (u32, MenuItemTuple) {
        let state = self.sink.state.lock().expect("tray state lock poisoned");
        let mut children = Vec::new();
        children.push(menu_label(1, "Toggle Overlay (QAM)", true));
        children.push(menu_separator(2));
        for (idx, preset) in state.desktop_profiles.presets.iter().take(6).enumerate() {
            let active = state.desktop_profiles.effective.as_deref() == Some(preset.key.as_str());
            let label = if active {
                format!("● {}", preset.name)
            } else {
                preset.name.clone()
            };
            children.push(menu_label(100 + idx as i32, &label, true));
        }
        children.push(menu_separator(19));
        children.push(menu_label(20, "Mode: Eco", true));
        children.push(menu_label(21, "Mode: Balanced", true));
        children.push(menu_label(22, "Mode: Performance", true));
        children.push(menu_label(23, "Mode: Custom", true));
        children.push(menu_separator(29));
        children.push(menu_label(30, "Fan: Default", true));
        children.push(menu_label(31, "Fan: Quiet", true));
        children.push(menu_label(32, "Fan: Cool", true));
        children.push(menu_separator(39));
        children.push(menu_label(40, "Charge to 100% Once", true));
        children.push(menu_separator(49));
        children.push(menu_label(50, "Quit", true));

        let mut root_props: HashMap<String, OwnedValue> = HashMap::new();
        root_props.insert(
            "children-display".to_owned(),
            OwnedValue::try_from(Value::from("submenu")).expect("string value"),
        );
        (1, (0, root_props, children))
    }

    fn event(&self, id: i32, event_id: &str, _data: OwnedValue, _timestamp: u32) {
        if event_id != "clicked" {
            return;
        }
        match id {
            1 => {
                let _ = self.sink.control.send(ControlCommand::Toggle);
            }
            20 => {
                let _ = self.sink.actions.send(UiAction::SetMode("eco".into()));
            }
            21 => {
                let _ = self.sink.actions.send(UiAction::SetMode("balanced".into()));
            }
            22 => {
                let _ = self
                    .sink
                    .actions
                    .send(UiAction::SetMode("performance".into()));
            }
            23 => {
                let _ = self.sink.actions.send(UiAction::SetMode("custom".into()));
            }
            30 => {
                let _ = self
                    .sink
                    .actions
                    .send(UiAction::SetFanProfile("default".into()));
            }
            31 => {
                let _ = self
                    .sink
                    .actions
                    .send(UiAction::SetFanProfile("quiet".into()));
            }
            32 => {
                let _ = self
                    .sink
                    .actions
                    .send(UiAction::SetFanProfile("cool".into()));
            }
            40 => {
                let _ = self.sink.actions.send(UiAction::ChargeFullOnce);
            }
            50 => {
                let _ = self.sink.control.send(ControlCommand::Quit);
            }
            100..=105 => {
                let idx = (id - 100) as usize;
                let state = self.sink.state.lock().expect("tray state lock poisoned");
                if let Some(preset) = state.desktop_profiles.presets.get(idx) {
                    let _ = self
                        .sink
                        .actions
                        .send(UiAction::SelectPreset(preset.key.clone()));
                }
            }
            _ => {}
        }
        (self.sink.wake)();
    }

    fn about_to_show(&self, _id: i32) -> bool {
        true
    }
}

/// Spawns the `org.kde.StatusNotifierItem` + `com.canonical.dbusmenu` session-bus tray thread.
pub fn spawn_tray(
    actions: Sender<UiAction>,
    control: Sender<ControlCommand>,
    state: Arc<Mutex<ClawState>>,
    stop: Arc<AtomicBool>,
    wake: Arc<dyn Fn() + Send + Sync>,
) -> JoinHandle<()> {
    thread::spawn(move || {
        let sink = TrayEventSink {
            actions,
            control,
            state,
            wake,
        };
        let sni = StatusNotifier {
            sink: sink.clone(),
            icon: render_tray_icon_argb(),
        };
        let menu = DbusMenu { sink };
        let well_known = format!("org.kde.StatusNotifierItem-{}-1", std::process::id());

        let Ok(conn) = connection::Builder::session()
            .and_then(|b| b.name(well_known.as_str()))
            .and_then(|b| b.serve_at("/StatusNotifierItem", sni))
            .and_then(|b| b.serve_at("/MenuBar", menu))
            .and_then(|b| b.build())
        else {
            eprintln!("a8power-desktop: session D-Bus unavailable; system tray disabled");
            return;
        };

        if let Ok(watcher) = zbus::blocking::Proxy::new(
            &conn,
            "org.kde.StatusNotifierWatcher",
            "/StatusNotifierWatcher",
            "org.kde.StatusNotifierWatcher",
        ) {
            let _: zbus::Result<()> =
                watcher.call("RegisterStatusNotifierItem", &(well_known.as_str(),));
        }

        while !stop.load(Ordering::Relaxed) {
            thread::sleep(Duration::from_millis(200));
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn tray_icon_is_32x32_argb() {
        let (w, h, data) = render_tray_icon_argb();
        assert_eq!((w, h), (32, 32));
        assert_eq!(data.len(), 32 * 32 * 4);
        assert!(data.iter().any(|&b| b != 0));
    }

    #[test]
    fn tray_icon_has_red_badge_and_white_claw_pixels() {
        let (w, h, data) = render_tray_icon_argb();
        assert_eq!((w, h), (32, 32));
        let mut has_red = false;
        let mut has_white = false;
        for px in data.as_chunks::<4>().0 {
            let [_a, r, g, b] = *px;
            if r > 180 && g < 80 && b < 80 {
                has_red = true;
            }
            if r > 220 && g > 220 && b > 220 {
                has_white = true;
            }
        }
        assert!(has_red, "expected red badge pixels in tray icon");
        assert!(has_white, "expected white claw pixels in tray icon");
    }
}
