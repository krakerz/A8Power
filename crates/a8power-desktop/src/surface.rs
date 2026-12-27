//! Wayland `zwlr_layer_shell_v1` surface, pure-Rust X11 fallback, and `--screenshot` exporter.

use std::fs::File;
use std::io::BufWriter;
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{Receiver, Sender};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use memmap2::MmapMut;
use rustix::fs::{ftruncate, memfd_create, MemfdFlags};
use tiny_skia::Pixmap;
use wayland_client::protocol::{
    wl_buffer, wl_compositor, wl_keyboard, wl_pointer, wl_registry, wl_seat, wl_shm, wl_shm_pool,
    wl_surface, wl_touch,
};
use wayland_client::{Connection, Dispatch, QueueHandle, WEnum};
use wayland_protocols_wlr::layer_shell::v1::client::{zwlr_layer_shell_v1, zwlr_layer_surface_v1};

use crate::input::{GamepadEvent, IdleInhibitGuard, InterceptGuard, RepeatTracker};
use crate::state::{
    fixtures, AppViewModel, ButtonRemapEditor, ClawState, ControllerEditorField,
    ControllerProfileEditor, EditorField, OskKey, OskState, OskTarget, PresetEditor, RemapModifier,
    Tab, UiAction,
};
use crate::theme::{Fonts, DRAWER_WIDTH};
use crate::tray::ControlCommand;
use crate::ui::{self, FrameLayout};

const DEFAULT_HEIGHT: u32 = 800;
const SLIDE_DURATION: Duration = Duration::from_millis(200);
const MOUSE_SENS_DEBOUNCE: Duration = Duration::from_millis(1500);
const TOP_MARGIN: i32 = 0;
const RIGHT_OPEN_MARGIN: i32 = 0;
const BOTTOM_PANEL_MARGIN: i32 = 0;

/// Shared channels and state passed into the Wayland or X11 event loop.
pub struct SurfaceRuntime {
    pub vm: AppViewModel,
    pub state_rx: Receiver<(ClawState, bool)>,
    pub error_rx: Receiver<String>,
    pub shared_state: Arc<Mutex<ClawState>>,
    pub action_tx: Sender<UiAction>,
    pub control_rx: Receiver<ControlCommand>,
    pub gamepad_rx: Receiver<GamepadEvent>,
    pub overlay_open: Arc<AtomicBool>,
    pub dpad_repeat: Arc<Mutex<RepeatTracker>>,
    pub stop: Arc<AtomicBool>,
}

/// Renders all seven deterministic QA fixtures as `420x800` PNGs into `dir`.
pub fn write_screenshots(dir: &Path) -> Result<Vec<String>, String> {
    std::fs::create_dir_all(dir).map_err(|e| format!("create screenshot dir: {e}"))?;
    let fonts = Fonts::new();
    let mut written = Vec::new();
    for (name, vm) in fixtures() {
        let mut pixmap = Pixmap::new(DRAWER_WIDTH, DEFAULT_HEIGHT)
            .ok_or_else(|| "allocate screenshot pixmap".to_owned())?;
        let _layout = ui::render(&mut pixmap, &fonts, &vm);
        let path = dir.join(format!("{name}.png"));
        save_pixmap_png(&pixmap, &path)?;
        written.push(path.display().to_string());
    }
    Ok(written)
}

fn save_pixmap_png(pixmap: &Pixmap, path: &Path) -> Result<(), String> {
    let file = File::create(path).map_err(|e| format!("create {}: {e}", path.display()))?;
    let w = BufWriter::new(file);
    let mut encoder = png::Encoder::new(w, pixmap.width(), pixmap.height());
    encoder.set_color(png::ColorType::Rgba);
    encoder.set_depth(png::BitDepth::Eight);
    let mut writer = encoder
        .write_header()
        .map_err(|e| format!("write PNG header {}: {e}", path.display()))?;
    writer
        .write_image_data(pixmap.data())
        .map_err(|e| format!("write PNG data {}: {e}", path.display()))
}

/// Runs the Wayland layer-shell loop, falling back to X11 if Wayland is unavailable.
pub fn run_surface(rt: SurfaceRuntime) -> Result<(), String> {
    if std::env::var_os("WAYLAND_DISPLAY").is_some() {
        match run_wayland(rt) {
            Ok(()) => return Ok(()),
            Err(boxed) => {
                let (err, fallback_rt) = *boxed;
                eprintln!("a8power-desktop: Wayland unavailable ({err}); trying X11 fallback");
                return run_x11(fallback_rt);
            }
        }
    }
    run_x11(rt)
}

fn rgba_to_bgra(src: &[u8], dst: &mut [u8]) {
    for (s, d) in src
        .as_chunks::<4>()
        .0
        .iter()
        .zip(dst.as_chunks_mut::<4>().0.iter_mut())
    {
        d[0] = s[2];
        d[1] = s[1];
        d[2] = s[0];
        d[3] = s[3];
    }
}

/// Copies an RGBA pixmap into a premultiplied BGRA SHM buffer shifted right by `offset_x` pixels,
/// filling the exposed leading edge with transparent pixels for smooth Wayland slide-in/out.
fn rgba_to_bgra_shifted(src: &[u8], dst: &mut [u8], width: u32, height: u32, offset_x: u32) {
    if offset_x == 0 {
        rgba_to_bgra(src, dst);
        return;
    }
    if offset_x >= width {
        dst.fill(0);
        return;
    }
    let stride = (width as usize) * 4;
    let shift_bytes = (offset_x as usize) * 4;
    let visible_bytes = stride - shift_bytes;
    for row in 0..(height as usize) {
        let src_row = &src[row * stride..row * stride + visible_bytes];
        let dst_row = &mut dst[row * stride..(row + 1) * stride];
        dst_row[..shift_bytes].fill(0);
        rgba_to_bgra(src_row, &mut dst_row[shift_bytes..]);
    }
}

fn close_picker(vm: &mut AppViewModel, layout: Option<&FrameLayout>) {
    if let Some(kind) = vm.expanded_picker.take() {
        vm.picker_scroll_y = 0.0;
        if let Some(prev) = vm.picker_return_focus.take() {
            vm.focused = prev;
        } else if let Some(layout) = layout {
            if let Some(parent_idx) = layout
                .focus_targets
                .iter()
                .position(|t| t.primary == UiAction::TogglePicker(kind.clone()))
            {
                vm.focused = parent_idx;
            }
        }
    }
}

fn toggle_csv_token(rule: &str, app: &str) -> String {
    let target = app.trim();
    if target.is_empty() {
        return rule.to_owned();
    }
    let mut tokens: Vec<&str> = rule
        .split(',')
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .collect();
    if let Some(pos) = tokens.iter().position(|t| t.eq_ignore_ascii_case(target)) {
        tokens.remove(pos);
    } else {
        tokens.push(target);
    }
    tokens.join(", ")
}

fn close_editor(vm: &mut AppViewModel) {
    vm.editor = None;
    if let Some(prev) = vm.editor_return_focus.take() {
        vm.focused = prev;
    }
}

fn close_controller_editor(vm: &mut AppViewModel) {
    vm.controller_editor = None;
    if let Some(prev) = vm.editor_return_focus.take() {
        vm.focused = prev;
    }
}

fn close_remap_editor(vm: &mut AppViewModel) {
    vm.remap_editor = None;
    if let Some(prev) = vm.remap_return_focus.take() {
        vm.focused = prev;
    }
}

fn close_osk(vm: &mut AppViewModel) {
    vm.osk = None;
    if let Some(prev) = vm.osk_return_focus.take() {
        vm.focused = prev;
    }
}

fn flush_pending_mouse_sens(rt: &mut SurfaceRuntime) {
    if let Some((profile_key, sens, _)) = rt.vm.pending_mouse_sens.take() {
        let _ = rt.action_tx.send(UiAction::SetControllerMapping {
            profile_key,
            slot: "mouse_sensitivity".to_owned(),
            value: sens.to_string(),
        });
    }
}

fn reset_overlay_closed(rt: &mut SurfaceRuntime) {
    flush_pending_mouse_sens(rt);
    rt.vm.open = false;
    rt.vm.editor = None;
    rt.vm.controller_editor = None;
    rt.vm.remap_editor = None;
    rt.vm.osk = None;
    rt.vm.expanded_picker = None;
    rt.vm.picker_return_focus = None;
    rt.vm.editor_return_focus = None;
    rt.vm.remap_return_focus = None;
    rt.vm.osk_return_focus = None;
    rt.vm.picker_scroll_y = 0.0;
    rt.overlay_open.store(false, Ordering::Relaxed);
    if let Ok(mut rep) = rt.dpad_repeat.lock() {
        rep.clear();
    }
}

fn apply_scroll_delta(vm: &mut AppViewModel, layout: &FrameLayout, delta: f32) {
    if vm.expanded_picker.is_some() {
        if layout.picker_max_scroll > 0.0 {
            vm.picker_scroll_y = (vm.picker_scroll_y + delta).clamp(0.0, layout.picker_max_scroll);
        }
    } else if !vm.has_modal() {
        vm.scroll_y = (vm.scroll_y + delta).clamp(0.0, layout.max_scroll);
    }
}

fn scroll_focus_into_view(vm: &mut AppViewModel, layout: &FrameLayout) {
    let Some(target) = layout.focus_targets.get(vm.focused) else {
        return;
    };
    if vm.expanded_picker.is_some() {
        vm.picker_scroll_y = ui::scroll_for_focus(
            vm.picker_scroll_y,
            target,
            layout.picker_viewport_h,
            layout.picker_max_scroll,
        );
    } else if !vm.has_modal() {
        vm.scroll_y =
            ui::scroll_for_focus(vm.scroll_y, target, layout.viewport_h, layout.max_scroll);
    }
}

fn dispatch_hit_at(rt: &mut SurfaceRuntime, layout: &FrameLayout, px: f32, py: f32) -> bool {
    if let Some(hit) = layout.hits.iter().find(|h| h.contains(px, py)) {
        if let Some(idx) = hit.focus_idx {
            rt.vm.focused = idx;
        }
        let action = hit.action.clone();
        dispatch_action(rt, action);
        return true;
    }
    false
}

#[derive(Clone, Copy, Debug)]
struct ActiveTouch {
    id: i32,
    start_x: f32,
    start_y: f32,
    last_y: f32,
    dragging: bool,
}

const TOUCH_DRAG_THRESHOLD: f32 = 13.0;

fn drain_events(
    rt: &mut SurfaceRuntime,
    layout: &FrameLayout,
    idle_inhibit: &mut IdleInhibitGuard,
) -> bool {
    let mut dirty = false;

    while let Ok((new_state, connected)) = rt.state_rx.try_recv() {
        rt.vm.state = new_state;
        rt.vm.connected = connected;
        if let Some((ref key, sens, _)) = rt.vm.pending_mouse_sens {
            if let Some(prof) = rt
                .vm
                .state
                .desktop_controller_profiles
                .profiles
                .iter_mut()
                .find(|p| p.key == *key)
            {
                prof.mouse_sensitivity = sens;
            }
        }
        dirty = true;
    }

    while let Ok(err) = rt.error_rx.try_recv() {
        let short = if err.chars().count() > 72 {
            let truncated: String = err.chars().take(69).collect();
            format!("{truncated}...")
        } else {
            err
        };
        rt.vm.toast_error = Some((short, Instant::now() + Duration::from_secs(4)));
        dirty = true;
    }

    if let Some((_, expires_at)) = &rt.vm.toast_error {
        if Instant::now() >= *expires_at {
            rt.vm.toast_error = None;
            dirty = true;
        }
    }

    while let Ok(cmd) = rt.control_rx.try_recv() {
        match cmd {
            ControlCommand::Toggle => {
                if rt.vm.open {
                    reset_overlay_closed(rt);
                } else {
                    rt.vm.open = true;
                    rt.overlay_open.store(true, Ordering::Relaxed);
                }
                dirty = true;
            }
            ControlCommand::Show => {
                rt.vm.open = true;
                rt.overlay_open.store(true, Ordering::Relaxed);
                dirty = true;
            }
            ControlCommand::Hide => {
                reset_overlay_closed(rt);
                dirty = true;
            }
            ControlCommand::Quit => {
                reset_overlay_closed(rt);
                rt.stop.store(true, Ordering::Relaxed);
            }
        }
    }

    while let Ok(ev) = rt.gamepad_rx.try_recv() {
        match ev {
            GamepadEvent::ToggleOverlay => {
                if rt.vm.open {
                    reset_overlay_closed(rt);
                } else {
                    rt.vm.open = true;
                    rt.overlay_open.store(true, Ordering::Relaxed);
                }
                dirty = true;
            }
            GamepadEvent::Up if rt.vm.open => {
                if rt.vm.expanded_picker.is_none() {
                    if let Some(osk) = rt.vm.osk.as_mut() {
                        osk.move_up();
                        idle_inhibit.poke();
                        dirty = true;
                        continue;
                    }
                }
                if rt.vm.focused > 0 {
                    rt.vm.focused -= 1;
                    scroll_focus_into_view(&mut rt.vm, layout);
                }
                idle_inhibit.poke();
                dirty = true;
            }
            GamepadEvent::Down if rt.vm.open => {
                if rt.vm.expanded_picker.is_none() {
                    if let Some(osk) = rt.vm.osk.as_mut() {
                        osk.move_down();
                        idle_inhibit.poke();
                        dirty = true;
                        continue;
                    }
                }
                let max_idx = layout.focus_targets.len().saturating_sub(1);
                if rt.vm.focused < max_idx {
                    rt.vm.focused += 1;
                    scroll_focus_into_view(&mut rt.vm, layout);
                }
                idle_inhibit.poke();
                dirty = true;
            }
            GamepadEvent::Left if rt.vm.open => {
                idle_inhibit.poke();
                if rt.vm.expanded_picker.is_none() {
                    if let Some(osk) = rt.vm.osk.as_mut() {
                        osk.move_left();
                        dirty = true;
                        continue;
                    }
                }
                if let Some(target) = layout.focus_targets.get(rt.vm.focused) {
                    if let Some(act) = target.left.clone() {
                        dispatch_action(rt, act);
                        dirty = true;
                    }
                }
            }
            GamepadEvent::Right if rt.vm.open => {
                idle_inhibit.poke();
                if rt.vm.expanded_picker.is_none() {
                    if let Some(osk) = rt.vm.osk.as_mut() {
                        osk.move_right();
                        dirty = true;
                        continue;
                    }
                }
                if let Some(target) = layout.focus_targets.get(rt.vm.focused) {
                    if let Some(act) = target.right.clone() {
                        dispatch_action(rt, act);
                        dirty = true;
                    }
                }
            }
            GamepadEvent::PrevTab if rt.vm.open && !rt.vm.has_modal() => {
                idle_inhibit.poke();
                dispatch_action(rt, UiAction::PrevTab);
                dirty = true;
            }
            GamepadEvent::NextTab if rt.vm.open && !rt.vm.has_modal() => {
                idle_inhibit.poke();
                dispatch_action(rt, UiAction::NextTab);
                dirty = true;
            }
            GamepadEvent::Confirm if rt.vm.open => {
                idle_inhibit.poke();
                if rt.vm.expanded_picker.is_none() {
                    if let Some(key) = rt.vm.osk.as_ref().map(OskState::current_key) {
                        dispatch_action(rt, UiAction::OskPressKey(key));
                        dirty = true;
                        continue;
                    }
                }
                if let Some(target) = layout.focus_targets.get(rt.vm.focused) {
                    dispatch_action(rt, target.primary.clone());
                    dirty = true;
                }
            }
            GamepadEvent::Scroll(delta) if rt.vm.open => {
                apply_scroll_delta(&mut rt.vm, layout, delta);
                idle_inhibit.poke();
                dirty = true;
            }
            GamepadEvent::Cancel if rt.vm.open => {
                // On MSI Claw A8, QAM is a Guide+B chord that can emit a trailing B;
                // only let B dismiss the topmost open modal, never close the drawer.
                if rt.vm.expanded_picker.is_some() {
                    close_picker(&mut rt.vm, Some(layout));
                    idle_inhibit.poke();
                    dirty = true;
                } else if rt.vm.osk.is_some() {
                    close_osk(&mut rt.vm);
                    idle_inhibit.poke();
                    dirty = true;
                } else if rt.vm.remap_editor.is_some() {
                    close_remap_editor(&mut rt.vm);
                    idle_inhibit.poke();
                    dirty = true;
                } else if rt.vm.controller_editor.is_some() {
                    close_controller_editor(&mut rt.vm);
                    idle_inhibit.poke();
                    dirty = true;
                } else if rt.vm.editor.is_some() {
                    close_editor(&mut rt.vm);
                    idle_inhibit.poke();
                    dirty = true;
                }
            }
            _ => {}
        }
    }

    if rt
        .vm
        .pending_mouse_sens
        .as_ref()
        .is_some_and(|(_, _, deadline)| Instant::now() >= *deadline)
    {
        flush_pending_mouse_sens(rt);
        dirty = true;
    }

    dirty
}

fn dispatch_action(rt: &mut SurfaceRuntime, action: UiAction) {
    match action {
        UiAction::SwitchTab(tab) => rt.vm.switch_tab(tab),
        UiAction::PrevTab => rt.vm.switch_tab(rt.vm.tab.prev()),
        UiAction::NextTab => rt.vm.switch_tab(rt.vm.tab.next()),
        UiAction::CloseDrawer => {
            reset_overlay_closed(rt);
        }
        UiAction::TogglePicker(kind) => {
            if rt.vm.expanded_picker.as_ref() == Some(&kind) {
                close_picker(&mut rt.vm, None);
            } else {
                rt.vm.picker_return_focus = Some(rt.vm.focused);
                rt.vm.expanded_picker = Some(kind);
                rt.vm.picker_scroll_y = 0.0;
                rt.vm.focused = 0;
            }
        }
        UiAction::OpenNewPreset => {
            let next_hue = (rt.vm.state.desktop_profiles.presets.len() as u8) % 8;
            rt.vm.editor_return_focus = Some(rt.vm.focused);
            rt.vm.focused = 0;
            rt.vm.picker_scroll_y = 0.0;
            rt.vm.editor = Some(PresetEditor {
                key: None,
                name: String::new(),
                process_rule: String::new(),
                hue: next_hue,
                field: EditorField::Name,
            });
        }
        UiAction::OpenEditPreset(key) => {
            if let Some(p) = rt
                .vm
                .state
                .desktop_profiles
                .presets
                .iter()
                .find(|p| p.key == key)
            {
                rt.vm.editor_return_focus = Some(rt.vm.focused);
                rt.vm.focused = 0;
                rt.vm.picker_scroll_y = 0.0;
                rt.vm.editor = Some(PresetEditor {
                    key: Some(p.key.clone()),
                    name: p.name.clone(),
                    process_rule: p.process_names.join(", "),
                    hue: p.hue,
                    field: EditorField::Name,
                });
            }
        }
        UiAction::CancelEditor => {
            close_editor(&mut rt.vm);
        }
        UiAction::OpenNewControllerProfile => {
            let dcp = &rt.vm.state.desktop_controller_profiles;
            let base = if !dcp.effective.is_empty() {
                Some(dcp.effective.clone())
            } else if !dcp.active.is_empty() {
                Some(dcp.active.clone())
            } else {
                dcp.profiles.first().map(|p| p.key.clone())
            };
            rt.vm.editor_return_focus = Some(rt.vm.focused);
            rt.vm.focused = 0;
            rt.vm.picker_scroll_y = 0.0;
            rt.vm.controller_editor = Some(ControllerProfileEditor {
                key: None,
                base_key: base,
                name: String::new(),
                process_rule: String::new(),
                field: ControllerEditorField::Name,
            });
        }
        UiAction::OpenEditControllerProfile(key) => {
            if let Some(p) = rt
                .vm
                .state
                .desktop_controller_profiles
                .profiles
                .iter()
                .find(|p| p.key == key)
            {
                rt.vm.editor_return_focus = Some(rt.vm.focused);
                rt.vm.focused = 0;
                rt.vm.picker_scroll_y = 0.0;
                rt.vm.controller_editor = Some(ControllerProfileEditor {
                    key: Some(p.key.clone()),
                    base_key: None,
                    name: p.name.clone(),
                    process_rule: p.process_names.join(", "),
                    field: ControllerEditorField::Name,
                });
            }
        }
        UiAction::CancelControllerEditor => {
            close_controller_editor(&mut rt.vm);
        }
        UiAction::OpenButtonRemap {
            profile_key,
            slot_id,
            slot_label,
        } => {
            close_picker(&mut rt.vm, None);
            let same_open = rt
                .vm
                .remap_editor
                .as_ref()
                .is_some_and(|ed| ed.profile_key == profile_key && ed.slot_id == slot_id);
            if same_open {
                close_remap_editor(&mut rt.vm);
            } else {
                rt.vm.remap_return_focus = Some(rt.vm.focused);
                rt.vm.focused = 0;
                rt.vm.picker_scroll_y = 0.0;
                let dcp = &rt.vm.state.desktop_controller_profiles;
                let current_val = dcp
                    .profiles
                    .iter()
                    .find(|p| p.key == profile_key)
                    .and_then(|p| p.buttons.get(&slot_id))
                    .map_or("default", String::as_str);
                rt.vm.remap_editor = Some(ButtonRemapEditor::from_binding(
                    dcp,
                    profile_key,
                    slot_id,
                    slot_label,
                    current_val,
                ));
            }
        }
        UiAction::CancelButtonRemap => {
            close_picker(&mut rt.vm, None);
            close_remap_editor(&mut rt.vm);
        }
        UiAction::OpenOsk(target) => {
            match target {
                OskTarget::PresetName => {
                    if let Some(ed) = rt.vm.editor.as_mut() {
                        ed.field = EditorField::Name;
                    }
                }
                OskTarget::PresetProcessRule => {
                    if let Some(ed) = rt.vm.editor.as_mut() {
                        ed.field = EditorField::ProcessRule;
                    }
                }
                OskTarget::ControllerName => {
                    if let Some(ed) = rt.vm.controller_editor.as_mut() {
                        ed.field = ControllerEditorField::Name;
                    }
                }
                OskTarget::ControllerProcessRule => {
                    if let Some(ed) = rt.vm.controller_editor.as_mut() {
                        ed.field = ControllerEditorField::ProcessRule;
                    }
                }
            }
            rt.vm.osk_return_focus = Some(rt.vm.focused);
            rt.vm.osk = Some(OskState::new(target));
        }
        UiAction::OskPressKey(key) => {
            if rt.vm.apply_osk_key(key) {
                close_osk(&mut rt.vm);
            }
        }
        UiAction::CloseOsk => {
            close_osk(&mut rt.vm);
        }
        UiAction::SetEditorHue(hue) => {
            if let Some(ed) = rt.vm.editor.as_mut() {
                ed.hue = hue % 8;
            }
        }
        UiAction::ToggleEditorProcessApp(app) => {
            if let Some(ed) = rt.vm.editor.as_mut() {
                ed.process_rule = toggle_csv_token(&ed.process_rule, &app);
            } else if let Some(ed) = rt.vm.controller_editor.as_mut() {
                ed.process_rule = toggle_csv_token(&ed.process_rule, &app);
            }
            close_picker(&mut rt.vm, None);
        }
        UiAction::SetRemapCategory(category) => {
            if let Some(ed) = rt.vm.remap_editor.as_mut() {
                ed.category = category.clone();
                let options = &rt.vm.state.desktop_controller_profiles.action_options;
                let in_cat = options
                    .iter()
                    .any(|o| o.id == ed.action_id && o.category == category);
                if !in_cat {
                    if let Some(first) = options.iter().find(|o| o.category == category) {
                        ed.action_id = first.id.clone();
                    }
                }
            }
            close_picker(&mut rt.vm, None);
        }
        UiAction::SetRemapAction(action_id) => {
            if let Some(ed) = rt.vm.remap_editor.as_mut() {
                ed.action_id = action_id;
            }
            close_picker(&mut rt.vm, None);
        }
        UiAction::ToggleRemapModifier(modifier) => {
            if let Some(ed) = rt.vm.remap_editor.as_mut() {
                match modifier {
                    RemapModifier::Ctrl => ed.ctrl = !ed.ctrl,
                    RemapModifier::Shift => ed.shift = !ed.shift,
                    RemapModifier::Alt => ed.alt = !ed.alt,
                    RemapModifier::Meta => ed.meta = !ed.meta,
                }
            }
        }
        other => {
            if let UiAction::SavePreset { ref name, .. }
            | UiAction::SaveControllerProfile { ref name, .. } = other
            {
                let trimmed = name.trim();
                if trimmed.is_empty() {
                    rt.vm.toast_error = Some((
                        "Name cannot be empty".into(),
                        Instant::now() + Duration::from_secs(4),
                    ));
                    return;
                }
                if trimmed.chars().count() > 40 {
                    rt.vm.toast_error = Some((
                        "Name must be 40 characters or fewer".into(),
                        Instant::now() + Duration::from_secs(4),
                    ));
                    return;
                }
            }
            if matches!(other, UiAction::SavePreset { .. }) {
                close_editor(&mut rt.vm);
            }
            if matches!(
                other,
                UiAction::SelectControllerProfile(_)
                    | UiAction::ResetControllerProfile(_)
                    | UiAction::DeleteControllerProfile(_)
            ) {
                flush_pending_mouse_sens(rt);
            }
            if matches!(
                other,
                UiAction::SaveControllerProfile { .. } | UiAction::SelectControllerProfile(_)
            ) {
                close_controller_editor(&mut rt.vm);
                close_remap_editor(&mut rt.vm);
            }
            if let UiAction::SetControllerMapping {
                ref profile_key,
                ref slot,
                ref value,
            } = other
            {
                if slot == "mouse_sensitivity" {
                    if let Ok(raw_sens) = value.parse::<i32>() {
                        let sens = raw_sens.clamp(200, 2400);
                        if let Some(prof) = rt
                            .vm
                            .state
                            .desktop_controller_profiles
                            .profiles
                            .iter_mut()
                            .find(|p| p.key == *profile_key)
                        {
                            prof.mouse_sensitivity = sens;
                        }
                        rt.vm.pending_mouse_sens = Some((
                            profile_key.clone(),
                            sens,
                            Instant::now() + MOUSE_SENS_DEBOUNCE,
                        ));
                    }
                    if let Ok(mut shared) = rt.shared_state.lock() {
                        *shared = rt.vm.state.clone();
                    }
                    return;
                }
                if rt
                    .vm
                    .remap_editor
                    .as_ref()
                    .is_some_and(|ed| ed.slot_id == *slot)
                {
                    close_remap_editor(&mut rt.vm);
                }
            }
            if matches!(
                other,
                UiAction::SetEpp(_, _)
                    | UiAction::SetFanProfile(_)
                    | UiAction::SelectGpuMode(_)
                    | UiAction::SelectButton(_, _)
                    | UiAction::SelectEmulation(_)
                    | UiAction::SelectInputProfile(_)
                    | UiAction::SelectControllerProfile(_)
                    | UiAction::SetControllerMapping { .. }
                    | UiAction::SelectRgbMode(_)
                    | UiAction::SelectRgbEffect(_)
                    | UiAction::SelectAbm(_)
                    | UiAction::SelectScxScheduler(_)
                    | UiAction::SelectScxMode(_)
            ) {
                close_picker(&mut rt.vm, None);
            }
            let _ = rt.action_tx.send(other);
        }
    }
    if let Ok(mut shared) = rt.shared_state.lock() {
        *shared = rt.vm.state.clone();
    }
}

fn handle_evdev_key(rt: &mut SurfaceRuntime, layout: &FrameLayout, key: u32, shift: bool) -> bool {
    if rt.vm.osk.is_some() {
        match key {
            1 => {
                close_osk(&mut rt.vm);
                return true;
            }
            28 => {
                if let Some(osk_key) = rt.vm.osk.as_ref().map(OskState::current_key) {
                    dispatch_action(rt, UiAction::OskPressKey(osk_key));
                }
                return true;
            }
            14 => {
                rt.vm.apply_osk_key(OskKey::Backspace);
                return true;
            }
            103 => {
                if let Some(osk) = rt.vm.osk.as_mut() {
                    osk.move_up();
                }
                return true;
            }
            108 => {
                if let Some(osk) = rt.vm.osk.as_mut() {
                    osk.move_down();
                }
                return true;
            }
            105 => {
                if let Some(osk) = rt.vm.osk.as_mut() {
                    osk.move_left();
                }
                return true;
            }
            106 => {
                if let Some(osk) = rt.vm.osk.as_mut() {
                    osk.move_right();
                }
                return true;
            }
            _ => {
                if let Some(ch) = evdev_to_ascii(key, shift) {
                    rt.vm.apply_osk_key(OskKey::Char(ch));
                    return true;
                }
            }
        }
        return false;
    }

    if rt.vm.editor.is_some() {
        match key {
            1 => {
                // KEY_ESC
                close_editor(&mut rt.vm);
                return true;
            }
            15 => {
                // KEY_TAB
                if let Some(editor) = rt.vm.editor.as_mut() {
                    let (field, idx) = match editor.field {
                        EditorField::Name => (EditorField::ProcessRule, 1),
                        EditorField::ProcessRule => (EditorField::Hue, 2),
                        EditorField::Hue => (EditorField::Name, 0),
                    };
                    editor.field = field;
                    rt.vm.focused = idx;
                }
                return true;
            }
            103 => {
                // KEY_UP
                if rt.vm.focused > 0 {
                    rt.vm.focused -= 1;
                    if let Some(editor) = rt.vm.editor.as_mut() {
                        match rt.vm.focused {
                            0 => editor.field = EditorField::Name,
                            1 => editor.field = EditorField::ProcessRule,
                            2 => editor.field = EditorField::Hue,
                            _ => {}
                        }
                    }
                }
                return true;
            }
            108 => {
                // KEY_DOWN
                let max_idx = layout.focus_targets.len().saturating_sub(1);
                if rt.vm.focused < max_idx {
                    rt.vm.focused += 1;
                    if let Some(editor) = rt.vm.editor.as_mut() {
                        match rt.vm.focused {
                            0 => editor.field = EditorField::Name,
                            1 => editor.field = EditorField::ProcessRule,
                            2 => editor.field = EditorField::Hue,
                            _ => {}
                        }
                    }
                }
                return true;
            }
            105 => {
                // KEY_LEFT
                if let Some(act) = layout
                    .focus_targets
                    .get(rt.vm.focused)
                    .and_then(|t| t.left.clone())
                {
                    dispatch_action(rt, act);
                    return true;
                }
            }
            106 => {
                // KEY_RIGHT
                if let Some(act) = layout
                    .focus_targets
                    .get(rt.vm.focused)
                    .and_then(|t| t.right.clone())
                {
                    dispatch_action(rt, act);
                    return true;
                }
            }
            14 => {
                // KEY_BACKSPACE
                if let Some(editor) = rt.vm.editor.as_mut() {
                    match editor.field {
                        EditorField::Name => {
                            editor.name.pop();
                        }
                        EditorField::ProcessRule => {
                            editor.process_rule.pop();
                        }
                        EditorField::Hue => {}
                    }
                }
                return true;
            }
            28 => {
                // KEY_ENTER
                if let Some(t) = layout.focus_targets.get(rt.vm.focused) {
                    dispatch_action(rt, t.primary.clone());
                    return true;
                }
                return false;
            }
            _ => {
                if let Some(ch) = evdev_to_ascii(key, shift) {
                    if let Some(editor) = rt.vm.editor.as_mut() {
                        match editor.field {
                            EditorField::Name => editor.name.push(ch),
                            EditorField::ProcessRule => editor.process_rule.push(ch),
                            EditorField::Hue => {}
                        }
                    }
                    return true;
                }
            }
        }
        return false;
    }

    if rt.vm.controller_editor.is_some() {
        match key {
            1 => {
                // KEY_ESC
                close_controller_editor(&mut rt.vm);
                return true;
            }
            15 => {
                // KEY_TAB
                if let Some(editor) = rt.vm.controller_editor.as_mut() {
                    let (field, idx) = match editor.field {
                        ControllerEditorField::Name => (ControllerEditorField::ProcessRule, 1),
                        ControllerEditorField::ProcessRule => (ControllerEditorField::Name, 0),
                    };
                    editor.field = field;
                    rt.vm.focused = idx;
                }
                return true;
            }
            103 => {
                // KEY_UP
                if rt.vm.focused > 0 {
                    rt.vm.focused -= 1;
                    if let Some(editor) = rt.vm.controller_editor.as_mut() {
                        match rt.vm.focused {
                            0 => editor.field = ControllerEditorField::Name,
                            1 => editor.field = ControllerEditorField::ProcessRule,
                            _ => {}
                        }
                    }
                }
                return true;
            }
            108 => {
                // KEY_DOWN
                let max_idx = layout.focus_targets.len().saturating_sub(1);
                if rt.vm.focused < max_idx {
                    rt.vm.focused += 1;
                    if let Some(editor) = rt.vm.controller_editor.as_mut() {
                        match rt.vm.focused {
                            0 => editor.field = ControllerEditorField::Name,
                            1 => editor.field = ControllerEditorField::ProcessRule,
                            _ => {}
                        }
                    }
                }
                return true;
            }
            105 => {
                // KEY_LEFT
                if let Some(act) = layout
                    .focus_targets
                    .get(rt.vm.focused)
                    .and_then(|t| t.left.clone())
                {
                    dispatch_action(rt, act);
                    return true;
                }
            }
            106 => {
                // KEY_RIGHT
                if let Some(act) = layout
                    .focus_targets
                    .get(rt.vm.focused)
                    .and_then(|t| t.right.clone())
                {
                    dispatch_action(rt, act);
                    return true;
                }
            }
            14 => {
                // KEY_BACKSPACE
                if let Some(editor) = rt.vm.controller_editor.as_mut() {
                    match editor.field {
                        ControllerEditorField::Name => {
                            editor.name.pop();
                        }
                        ControllerEditorField::ProcessRule => {
                            editor.process_rule.pop();
                        }
                    }
                }
                return true;
            }
            28 => {
                // KEY_ENTER
                if let Some(t) = layout.focus_targets.get(rt.vm.focused) {
                    dispatch_action(rt, t.primary.clone());
                    return true;
                }
                return false;
            }
            _ => {
                if let Some(ch) = evdev_to_ascii(key, shift) {
                    if let Some(editor) = rt.vm.controller_editor.as_mut() {
                        match editor.field {
                            ControllerEditorField::Name => editor.name.push(ch),
                            ControllerEditorField::ProcessRule => editor.process_rule.push(ch),
                        }
                    }
                    return true;
                }
            }
        }
        return false;
    }

    match key {
        1 => {
            if rt.vm.expanded_picker.is_some() {
                close_picker(&mut rt.vm, Some(layout));
            } else if rt.vm.osk.is_some() {
                close_osk(&mut rt.vm);
            } else if rt.vm.remap_editor.is_some() {
                close_remap_editor(&mut rt.vm);
            } else {
                dispatch_action(rt, UiAction::CloseDrawer);
            }
            true
        }
        2 if !rt.vm.has_modal() => {
            dispatch_action(rt, UiAction::SwitchTab(Tab::Power));
            true
        }
        3 if !rt.vm.has_modal() => {
            dispatch_action(rt, UiAction::SwitchTab(Tab::Presets));
            true
        }
        4 if !rt.vm.has_modal() => {
            dispatch_action(rt, UiAction::SwitchTab(Tab::Battery));
            true
        }
        5 if !rt.vm.has_modal() => {
            dispatch_action(rt, UiAction::SwitchTab(Tab::Controller));
            true
        }
        6 if !rt.vm.has_modal() => {
            dispatch_action(rt, UiAction::SwitchTab(Tab::System));
            true
        }
        15 if !rt.vm.has_modal() => {
            if shift {
                dispatch_action(rt, UiAction::PrevTab);
            } else {
                dispatch_action(rt, UiAction::NextTab);
            }
            true
        }
        103 => {
            if rt.vm.focused > 0 {
                rt.vm.focused -= 1;
                scroll_focus_into_view(&mut rt.vm, layout);
            }
            true
        }
        108 => {
            let max_idx = layout.focus_targets.len().saturating_sub(1);
            if rt.vm.focused < max_idx {
                rt.vm.focused += 1;
                scroll_focus_into_view(&mut rt.vm, layout);
            }
            true
        }
        105 => {
            if let Some(t) = layout.focus_targets.get(rt.vm.focused) {
                if let Some(a) = t.left.clone() {
                    dispatch_action(rt, a);
                    return true;
                }
            }
            false
        }
        106 => {
            if let Some(t) = layout.focus_targets.get(rt.vm.focused) {
                if let Some(a) = t.right.clone() {
                    dispatch_action(rt, a);
                    return true;
                }
            }
            false
        }
        28 => {
            if let Some(t) = layout.focus_targets.get(rt.vm.focused) {
                dispatch_action(rt, t.primary.clone());
                return true;
            }
            false
        }
        _ => false,
    }
}

fn evdev_to_ascii(code: u32, shift: bool) -> Option<char> {
    let ch = match code {
        2..=10 => {
            let digits = ['1', '2', '3', '4', '5', '6', '7', '8', '9'];
            let shifted = ['!', '@', '#', '$', '%', '^', '&', '*', '('];
            let i = (code - 2) as usize;
            if shift {
                shifted[i]
            } else {
                digits[i]
            }
        }
        11 => {
            if shift {
                ')'
            } else {
                '0'
            }
        }
        12 => {
            if shift {
                '_'
            } else {
                '-'
            }
        }
        16..=25 => {
            let row = ['q', 'w', 'e', 'r', 't', 'y', 'u', 'i', 'o', 'p'];
            let c = row[(code - 16) as usize];
            if shift {
                c.to_ascii_uppercase()
            } else {
                c
            }
        }
        30..=38 => {
            let row = ['a', 's', 'd', 'f', 'g', 'h', 'j', 'k', 'l'];
            let c = row[(code - 30) as usize];
            if shift {
                c.to_ascii_uppercase()
            } else {
                c
            }
        }
        44..=50 => {
            let row = ['z', 'x', 'c', 'v', 'b', 'n', 'm'];
            let c = row[(code - 44) as usize];
            if shift {
                c.to_ascii_uppercase()
            } else {
                c
            }
        }
        51 => ',',
        52 => '.',
        57 => ' ',
        _ => return None,
    };
    Some(ch)
}

// ---------------------------------------------------------------------------
// Wayland zwlr_layer_shell_v1 backend (pure-Rust wire protocol, zero C libs)
// ---------------------------------------------------------------------------

struct ShmSlot {
    _file: File,
    mmap: MmapMut,
    pool: wl_shm_pool::WlShmPool,
    buffer: wl_buffer::WlBuffer,
    width: u32,
    height: u32,
}

impl ShmSlot {
    fn new(
        shm: &wl_shm::WlShm,
        qh: &QueueHandle<WaylandApp>,
        width: u32,
        height: u32,
    ) -> Result<Self, String> {
        let len = (width * height * 4) as usize;
        let fd = memfd_create(c"a8power-desktop", MemfdFlags::CLOEXEC)
            .map_err(|e| format!("memfd_create: {e}"))?;
        ftruncate(&fd, len as u64).map_err(|e| format!("ftruncate: {e}"))?;
        let file = File::from(fd);

        #[expect(
            unsafe_code,
            reason = "wl_shm double buffer requires mapping our private memfd"
        )]
        // SAFETY: `file` is a newly created private memfd owned exclusively by this process
        // and truncated to `len` bytes before mapping.
        let mmap = unsafe { MmapMut::map_mut(&file) }.map_err(|e| format!("mmap: {e}"))?;

        let pool = shm.create_pool(std::os::fd::AsFd::as_fd(&file), len as i32, qh, ());
        let buffer = pool.create_buffer(
            0,
            width as i32,
            height as i32,
            (width * 4) as i32,
            wl_shm::Format::Argb8888,
            qh,
            (),
        );
        Ok(Self {
            _file: file,
            mmap,
            pool,
            buffer,
            width,
            height,
        })
    }

    fn destroy(self) {
        self.buffer.destroy();
        self.pool.destroy();
    }
}

struct WaylandApp {
    rt: SurfaceRuntime,
    fonts: Fonts,
    compositor: Option<wl_compositor::WlCompositor>,
    shm: Option<wl_shm::WlShm>,
    layer_shell: Option<zwlr_layer_shell_v1::ZwlrLayerShellV1>,
    seat: Option<wl_seat::WlSeat>,
    surface: Option<wl_surface::WlSurface>,
    layer_surface: Option<zwlr_layer_surface_v1::ZwlrLayerSurfaceV1>,
    pointer: Option<wl_pointer::WlPointer>,
    keyboard: Option<wl_keyboard::WlKeyboard>,
    touch: Option<wl_touch::WlTouch>,
    slots: [Option<ShmSlot>; 2],
    next_slot: usize,
    width: u32,
    height: u32,
    configured: bool,
    layout: FrameLayout,
    pointer_pos: (f32, f32),
    active_touch: Option<ActiveTouch>,
    shift_down: bool,
    dirty: bool,
    last_open: bool,
    slide_progress: f32,
    anim_from: f32,
    anim_start: Option<Instant>,
    intercept: InterceptGuard,
    idle_inhibit: IdleInhibitGuard,
}

impl WaylandApp {
    fn ensure_surface(&mut self, qh: &QueueHandle<Self>) -> Result<(), String> {
        if self.surface.is_some() {
            return Ok(());
        }
        let compositor = self
            .compositor
            .as_ref()
            .ok_or_else(|| "missing wl_compositor".to_owned())?;
        let layer_shell = self
            .layer_shell
            .as_ref()
            .ok_or_else(|| "missing zwlr_layer_shell_v1".to_owned())?;

        let surface = compositor.create_surface(qh, ());
        let layer_surface = layer_shell.get_layer_surface(
            &surface,
            None,
            zwlr_layer_shell_v1::Layer::Overlay,
            "a8power-desktop".to_owned(),
            qh,
            (),
        );
        layer_surface.set_anchor(
            zwlr_layer_surface_v1::Anchor::Top
                | zwlr_layer_surface_v1::Anchor::Bottom
                | zwlr_layer_surface_v1::Anchor::Right,
        );
        layer_surface.set_size(DRAWER_WIDTH, 0);
        layer_surface.set_margin(TOP_MARGIN, RIGHT_OPEN_MARGIN, BOTTOM_PANEL_MARGIN, 0);
        layer_surface.set_exclusive_zone(0);
        layer_surface
            .set_keyboard_interactivity(zwlr_layer_surface_v1::KeyboardInteractivity::OnDemand);
        surface.commit();

        self.surface = Some(surface);
        self.layer_surface = Some(layer_surface);
        self.last_open = self.rt.vm.open;
        if self.rt.vm.reduced_motion {
            self.slide_progress = if self.rt.vm.open { 1.0 } else { 0.0 };
            self.anim_from = self.slide_progress;
            self.anim_start = None;
        } else {
            self.slide_progress = 0.0;
            self.anim_from = 0.0;
            self.anim_start = Some(Instant::now());
        }
        Ok(())
    }

    fn destroy_surface(&mut self) {
        for slot in &mut self.slots {
            if let Some(s) = slot.take() {
                s.destroy();
            }
        }
        if let Some(ls) = self.layer_surface.take() {
            ls.destroy();
        }
        if let Some(s) = self.surface.take() {
            s.destroy();
        }
        self.configured = false;
        self.slide_progress = 0.0;
        self.anim_from = 0.0;
        self.anim_start = None;
    }

    fn draw_frame(&mut self, qh: &QueueHandle<Self>) {
        if !self.configured {
            return;
        }
        let (Some(surface), Some(_layer_surface), Some(shm)) = (
            self.surface.as_ref(),
            self.layer_surface.as_ref(),
            self.shm.as_ref(),
        ) else {
            return;
        };

        if self.rt.vm.open != self.last_open {
            self.last_open = self.rt.vm.open;
            self.anim_from = self.slide_progress;
            self.anim_start = if self.rt.vm.reduced_motion {
                None
            } else {
                Some(Instant::now())
            };
        }

        // Pixel-shifted slide-in/out from the right screen edge (200ms ease-out cubic).
        let target = if self.rt.vm.open { 1.0_f32 } else { 0.0_f32 };
        if self.rt.vm.reduced_motion {
            self.slide_progress = target;
            self.anim_start = None;
        } else if let Some(start) = self.anim_start {
            let t = (start.elapsed().as_secs_f32() / SLIDE_DURATION.as_secs_f32()).clamp(0.0, 1.0);
            let eased = 1.0 - (1.0 - t).powi(3);
            self.slide_progress = self.anim_from + (target - self.anim_from) * eased;
            if t >= 1.0 {
                self.slide_progress = target;
                self.anim_start = None;
            }
        } else {
            self.slide_progress = target;
        }
        let offset_x = ((1.0 - self.slide_progress) * self.width as f32)
            .round()
            .clamp(0.0, self.width as f32) as u32;

        let Some(mut pixmap) = Pixmap::new(self.width, self.height) else {
            return;
        };
        self.layout = ui::render(&mut pixmap, &self.fonts, &self.rt.vm);
        self.rt.vm.scroll_y = self.rt.vm.scroll_y.clamp(0.0, self.layout.max_scroll);
        self.rt.vm.picker_scroll_y = self
            .rt
            .vm
            .picker_scroll_y
            .clamp(0.0, self.layout.picker_max_scroll);
        if !self.layout.focus_targets.is_empty() {
            self.rt.vm.focused = self
                .rt
                .vm
                .focused
                .min(self.layout.focus_targets.len().saturating_sub(1));
        }

        let slot_idx = self.next_slot % 2;
        self.next_slot = (self.next_slot + 1) % 2;
        let recreate = self.slots[slot_idx]
            .as_ref()
            .is_none_or(|s| s.width != self.width || s.height != self.height);
        if recreate {
            if let Some(old) = self.slots[slot_idx].take() {
                old.destroy();
            }
            match ShmSlot::new(shm, qh, self.width, self.height) {
                Ok(s) => self.slots[slot_idx] = Some(s),
                Err(e) => {
                    eprintln!("a8power-desktop: shm buffer error: {e}");
                    return;
                }
            }
        }
        if let Some(slot) = self.slots[slot_idx].as_mut() {
            rgba_to_bgra_shifted(
                pixmap.data(),
                &mut slot.mmap,
                self.width,
                self.height,
                offset_x,
            );
            surface.attach(Some(&slot.buffer), 0, 0);
            surface.damage_buffer(0, 0, self.width as i32, self.height as i32);
            surface.commit();
        }
    }
}

fn run_wayland(rt: SurfaceRuntime) -> Result<(), Box<(String, SurfaceRuntime)>> {
    let conn = match Connection::connect_to_env() {
        Ok(c) => c,
        Err(e) => return Err(Box::new((format!("connect Wayland: {e}"), rt))),
    };
    let display = conn.display();
    let mut event_queue = conn.new_event_queue();
    let qh = event_queue.handle();
    let _registry = display.get_registry(&qh, ());

    let mut app = WaylandApp {
        rt,
        fonts: Fonts::new(),
        compositor: None,
        shm: None,
        layer_shell: None,
        seat: None,
        surface: None,
        layer_surface: None,
        pointer: None,
        keyboard: None,
        touch: None,
        slots: [None, None],
        next_slot: 0,
        width: DRAWER_WIDTH,
        height: DEFAULT_HEIGHT,
        configured: false,
        layout: FrameLayout::default(),
        pointer_pos: (0.0, 0.0),
        active_touch: None,
        shift_down: false,
        dirty: true,
        last_open: false,
        slide_progress: 0.0,
        anim_from: 0.0,
        anim_start: None,
        intercept: InterceptGuard::new(),
        idle_inhibit: IdleInhibitGuard::new(),
    };

    if let Err(e) = event_queue.roundtrip(&mut app) {
        return Err(Box::new((format!("Wayland roundtrip: {e}"), app.rt)));
    }
    if app.rt.vm.open {
        if let Err(e) = app.ensure_surface(&qh) {
            return Err(Box::new((e, app.rt)));
        }
        if let Err(e) = event_queue.roundtrip(&mut app) {
            return Err(Box::new((
                format!("Wayland configure roundtrip: {e}"),
                app.rt,
            )));
        }
    }
    app.intercept.sync(app.rt.vm.open);
    app.idle_inhibit.sync(app.rt.vm.open);
    let mut last_notified_open = false;
    if app.rt.vm.open != last_notified_open {
        last_notified_open = app.rt.vm.open;
        let _ = app
            .rt
            .action_tx
            .send(UiAction::NotifyOverlayOpen(app.rt.vm.open));
    }

    while !app.rt.stop.load(Ordering::Relaxed) {
        if drain_events(&mut app.rt, &app.layout, &mut app.idle_inhibit) {
            app.dirty = true;
        }
        app.intercept.sync(app.rt.vm.open);
        if app.rt.vm.open != last_notified_open {
            last_notified_open = app.rt.vm.open;
            let _ = app
                .rt
                .action_tx
                .send(UiAction::NotifyOverlayOpen(app.rt.vm.open));
        }
        if app.rt.vm.open && app.surface.is_none() {
            if let Err(e) = app.ensure_surface(&qh) {
                eprintln!("a8power-desktop: create Wayland surface failed: {e}");
                break;
            }
            let _ = event_queue.roundtrip(&mut app);
            app.dirty = true;
        }
        if app.dirty || app.anim_start.is_some() {
            app.draw_frame(&qh);
            app.dirty = false;
        }
        if !app.rt.vm.open
            && app.surface.is_some()
            && (app.rt.vm.reduced_motion || !app.configured || app.anim_start.is_none())
        {
            app.destroy_surface();
            let _ = conn.flush();
        }
        let _ = event_queue.dispatch_pending(&mut app);
        let _ = conn.flush();
        if let Some(guard) = event_queue.prepare_read() {
            let fd = guard.connection_fd();
            let mut fds = [rustix::event::PollFd::new(
                &fd,
                rustix::event::PollFlags::IN,
            )];
            let wait_ms = if app.anim_start.is_some() {
                8
            } else if app.rt.vm.open {
                16
            } else {
                40
            };
            if let Ok(n) = rustix::event::poll(&mut fds, wait_ms) {
                if n > 0 {
                    let _ = guard.read();
                }
            }
        }
        let _ = event_queue.dispatch_pending(&mut app);
        app.intercept.sync(app.rt.vm.open);
        app.idle_inhibit.sync(app.rt.vm.open);
    }

    if last_notified_open {
        let _ = app.rt.action_tx.send(UiAction::NotifyOverlayOpen(false));
    }
    app.destroy_surface();
    Ok(())
}

impl Dispatch<wl_registry::WlRegistry, ()> for WaylandApp {
    fn event(
        state: &mut Self,
        registry: &wl_registry::WlRegistry,
        event: wl_registry::Event,
        _: &(),
        _: &Connection,
        qh: &QueueHandle<Self>,
    ) {
        if let wl_registry::Event::Global {
            name,
            interface,
            version,
        } = event
        {
            match interface.as_str() {
                "wl_compositor" => {
                    state.compositor = Some(registry.bind(name, version.min(4), qh, ()));
                }
                "wl_shm" => {
                    state.shm = Some(registry.bind(name, version.min(1), qh, ()));
                }
                "zwlr_layer_shell_v1" => {
                    state.layer_shell = Some(registry.bind(name, version.min(4), qh, ()));
                }
                "wl_seat" => {
                    state.seat = Some(registry.bind(name, version.min(5), qh, ()));
                }
                _ => {}
            }
        }
    }
}

impl Dispatch<zwlr_layer_surface_v1::ZwlrLayerSurfaceV1, ()> for WaylandApp {
    fn event(
        state: &mut Self,
        layer_surface: &zwlr_layer_surface_v1::ZwlrLayerSurfaceV1,
        event: zwlr_layer_surface_v1::Event,
        _: &(),
        _: &Connection,
        _: &QueueHandle<Self>,
    ) {
        match event {
            zwlr_layer_surface_v1::Event::Configure {
                serial,
                width,
                height,
            } => {
                layer_surface.ack_configure(serial);
                state.width = if width > 0 { width } else { DRAWER_WIDTH };
                state.height = if height > 0 { height } else { DEFAULT_HEIGHT };
                state.configured = true;
                state.dirty = true;
            }
            zwlr_layer_surface_v1::Event::Closed => {
                state.rt.stop.store(true, Ordering::Relaxed);
            }
            _ => {}
        }
    }
}

impl Dispatch<wl_seat::WlSeat, ()> for WaylandApp {
    fn event(
        state: &mut Self,
        seat: &wl_seat::WlSeat,
        event: wl_seat::Event,
        _: &(),
        _: &Connection,
        qh: &QueueHandle<Self>,
    ) {
        if let wl_seat::Event::Capabilities {
            capabilities: WEnum::Value(caps),
        } = event
        {
            if caps.contains(wl_seat::Capability::Pointer) && state.pointer.is_none() {
                state.pointer = Some(seat.get_pointer(qh, ()));
            }
            if caps.contains(wl_seat::Capability::Keyboard) && state.keyboard.is_none() {
                state.keyboard = Some(seat.get_keyboard(qh, ()));
            }
            if caps.contains(wl_seat::Capability::Touch) && state.touch.is_none() {
                state.touch = Some(seat.get_touch(qh, ()));
            }
        }
    }
}

impl Dispatch<wl_pointer::WlPointer, ()> for WaylandApp {
    fn event(
        state: &mut Self,
        _: &wl_pointer::WlPointer,
        event: wl_pointer::Event,
        _: &(),
        _: &Connection,
        _: &QueueHandle<Self>,
    ) {
        match event {
            wl_pointer::Event::Enter {
                surface_x,
                surface_y,
                ..
            }
            | wl_pointer::Event::Motion {
                surface_x,
                surface_y,
                ..
            } => {
                state.pointer_pos = (surface_x as f32, surface_y as f32);
                if state.rt.vm.open {
                    state.idle_inhibit.poke();
                }
            }
            wl_pointer::Event::Button {
                button,
                state: btn_state,
                ..
            } => {
                if state.rt.vm.open {
                    state.idle_inhibit.poke();
                }
                if state.rt.vm.open
                    && button == 0x110
                    && matches!(btn_state, WEnum::Value(wl_pointer::ButtonState::Pressed))
                {
                    let (px, py) = state.pointer_pos;
                    if let Some(hit) = state.layout.hits.iter().find(|h| h.contains(px, py)) {
                        if let Some(idx) = hit.focus_idx {
                            state.rt.vm.focused = idx;
                        }
                        let action = hit.action.clone();
                        dispatch_action(&mut state.rt, action);
                        state.dirty = true;
                    }
                }
            }
            wl_pointer::Event::Axis { axis, value, .. } => {
                if state.rt.vm.open {
                    state.idle_inhibit.poke();
                }
                if matches!(axis, WEnum::Value(wl_pointer::Axis::VerticalScroll)) {
                    apply_scroll_delta(&mut state.rt.vm, &state.layout, value as f32 * 2.5);
                    state.dirty = true;
                }
            }
            _ => {}
        }
    }
}

impl Dispatch<wl_keyboard::WlKeyboard, ()> for WaylandApp {
    fn event(
        state: &mut Self,
        _: &wl_keyboard::WlKeyboard,
        event: wl_keyboard::Event,
        _: &(),
        _: &Connection,
        _: &QueueHandle<Self>,
    ) {
        if let wl_keyboard::Event::Key {
            key,
            state: key_state,
            ..
        } = event
        {
            let pressed = matches!(key_state, WEnum::Value(wl_keyboard::KeyState::Pressed));
            if key == 42 || key == 54 {
                state.shift_down = pressed;
                return;
            }
            if pressed && state.rt.vm.open {
                state.idle_inhibit.poke();
            }
            if pressed && handle_evdev_key(&mut state.rt, &state.layout, key, state.shift_down) {
                state.dirty = true;
            }
        }
    }
}

impl Dispatch<wl_touch::WlTouch, ()> for WaylandApp {
    fn event(
        state: &mut Self,
        _: &wl_touch::WlTouch,
        event: wl_touch::Event,
        _: &(),
        _: &Connection,
        _: &QueueHandle<Self>,
    ) {
        match event {
            wl_touch::Event::Down { id, x, y, .. } => {
                if !state.rt.vm.open {
                    return;
                }
                state.idle_inhibit.poke();
                state.active_touch = Some(ActiveTouch {
                    id,
                    start_x: x as f32,
                    start_y: y as f32,
                    last_y: y as f32,
                    dragging: false,
                });
            }
            wl_touch::Event::Motion { id, x, y, .. } => {
                if !state.rt.vm.open {
                    state.active_touch = None;
                    return;
                }
                let Some(touch) = state.active_touch.as_mut().filter(|t| t.id == id) else {
                    return;
                };
                let (_mx, my) = (x as f32, y as f32);
                let scrollable = (state.rt.vm.expanded_picker.is_some()
                    && state.layout.picker_max_scroll > 0.0)
                    || (!state.rt.vm.has_modal() && state.layout.max_scroll > 0.0);
                if !touch.dragging
                    && scrollable
                    && (my - touch.start_y).abs() > TOUCH_DRAG_THRESHOLD
                {
                    touch.dragging = true;
                }
                if touch.dragging {
                    let dy = touch.last_y - my;
                    touch.last_y = my;
                    apply_scroll_delta(&mut state.rt.vm, &state.layout, dy);
                    state.dirty = true;
                    state.idle_inhibit.poke();
                }
            }
            wl_touch::Event::Up { id, .. } => {
                let matches = state.active_touch.is_some_and(|t| t.id == id);
                if !matches {
                    return;
                }
                let Some(touch) = state.active_touch.take() else {
                    return;
                };
                if !touch.dragging && state.rt.vm.open {
                    state.idle_inhibit.poke();
                    if dispatch_hit_at(&mut state.rt, &state.layout, touch.start_x, touch.start_y) {
                        state.dirty = true;
                    }
                }
            }
            wl_touch::Event::Cancel => {
                state.active_touch = None;
            }
            _ => {}
        }
    }
}

wayland_client::delegate_noop!(WaylandApp: ignore wl_compositor::WlCompositor);
wayland_client::delegate_noop!(WaylandApp: ignore wl_shm::WlShm);
wayland_client::delegate_noop!(WaylandApp: ignore wl_shm_pool::WlShmPool);
wayland_client::delegate_noop!(WaylandApp: ignore wl_buffer::WlBuffer);
wayland_client::delegate_noop!(WaylandApp: ignore wl_surface::WlSurface);
wayland_client::delegate_noop!(WaylandApp: ignore zwlr_layer_shell_v1::ZwlrLayerShellV1);

// ---------------------------------------------------------------------------
// X11 right-docked fallback (pure-Rust `x11rb::rust_connection`)
// ---------------------------------------------------------------------------

fn run_x11(mut rt: SurfaceRuntime) -> Result<(), String> {
    use x11rb::connection::Connection as _;
    use x11rb::protocol::xproto::{
        AtomEnum, ChangeWindowAttributesAux, ConnectionExt as _, CreateGCAux, CreateWindowAux,
        EventMask, ImageFormat, PropMode, WindowClass,
    };
    use x11rb::protocol::Event;
    use x11rb::rust_connection::RustConnection;
    use x11rb::wrapper::ConnectionExt as _;

    let (conn, screen_num) =
        RustConnection::connect(None).map_err(|e| format!("X11 connect failed: {e}"))?;
    let screen = &conn.setup().roots[screen_num];
    let win_w = DRAWER_WIDTH as u16;
    let win_h = screen.height_in_pixels.max(520);
    let win_x = screen.width_in_pixels.saturating_sub(win_w) as i16;

    let win = conn
        .generate_id()
        .map_err(|e| format!("X11 generate_id win: {e}"))?;
    let gc = conn
        .generate_id()
        .map_err(|e| format!("X11 generate_id gc: {e}"))?;

    let aux = CreateWindowAux::new().event_mask(
        EventMask::EXPOSURE
            | EventMask::BUTTON_PRESS
            | EventMask::KEY_PRESS
            | EventMask::STRUCTURE_NOTIFY,
    );
    conn.create_window(
        x11rb::COPY_DEPTH_FROM_PARENT,
        win,
        screen.root,
        win_x,
        0,
        win_w,
        win_h,
        0,
        WindowClass::INPUT_OUTPUT,
        0,
        &aux,
    )
    .map_err(|e| format!("X11 create_window: {e}"))?;
    conn.create_gc(gc, win, &CreateGCAux::new())
        .map_err(|e| format!("X11 create_gc: {e}"))?;

    // Set dock + always-on-top + borderless Motif hints.
    if let Ok(wm_type) = intern(&conn, b"_NET_WM_WINDOW_TYPE") {
        if let Ok(dock) = intern(&conn, b"_NET_WM_WINDOW_TYPE_DOCK") {
            let _ =
                conn.change_property32(PropMode::REPLACE, win, wm_type, AtomEnum::ATOM, &[dock]);
        }
    }
    if let Ok(wm_state) = intern(&conn, b"_NET_WM_STATE") {
        if let Ok(above) = intern(&conn, b"_NET_WM_STATE_ABOVE") {
            let _ =
                conn.change_property32(PropMode::REPLACE, win, wm_state, AtomEnum::ATOM, &[above]);
        }
    }
    if let Ok(motif) = intern(&conn, b"_MOTIF_WM_HINTS") {
        let hints: [u32; 5] = [2, 0, 0, 0, 0];
        let _ = conn.change_property32(PropMode::REPLACE, win, motif, motif, &hints);
    }
    let _ =
        conn.change_window_attributes(win, &ChangeWindowAttributesAux::new().override_redirect(0));
    if rt.vm.open {
        let _ = conn.map_window(win);
    }
    let _ = conn.flush();

    let fonts = Fonts::new();
    let mut layout = FrameLayout::default();
    let mut intercept = InterceptGuard::new();
    let mut idle_inhibit = IdleInhibitGuard::new();
    let mut last_open = rt.vm.open;
    let mut last_notified_open = false;
    let mut dirty = true;
    let mut bgra = vec![0u8; (DRAWER_WIDTH * win_h as u32 * 4) as usize];
    intercept.sync(rt.vm.open);
    idle_inhibit.sync(rt.vm.open);
    if rt.vm.open != last_notified_open {
        last_notified_open = rt.vm.open;
        let _ = rt.action_tx.send(UiAction::NotifyOverlayOpen(rt.vm.open));
    }

    while !rt.stop.load(Ordering::Relaxed) {
        if drain_events(&mut rt, &layout, &mut idle_inhibit) {
            dirty = true;
        }
        intercept.sync(rt.vm.open);
        if rt.vm.open != last_notified_open {
            last_notified_open = rt.vm.open;
            let _ = rt.action_tx.send(UiAction::NotifyOverlayOpen(rt.vm.open));
        }
        if rt.vm.open != last_open {
            last_open = rt.vm.open;
            if rt.vm.open {
                let _ = conn.map_window(win);
            } else {
                let _ = conn.unmap_window(win);
            }
            let _ = conn.flush();
            dirty = true;
        }
        while let Ok(Some(ev)) = conn.poll_for_event() {
            match ev {
                Event::Expose(_) => dirty = true,
                Event::ButtonPress(b) => {
                    if rt.vm.open {
                        idle_inhibit.poke();
                    }
                    if b.detail == 1 {
                        let (px, py) = (b.event_x as f32, b.event_y as f32);
                        if let Some(hit) = layout.hits.iter().find(|h| h.contains(px, py)) {
                            if let Some(idx) = hit.focus_idx {
                                rt.vm.focused = idx;
                            }
                            let action = hit.action.clone();
                            dispatch_action(&mut rt, action);
                            dirty = true;
                        }
                    } else if b.detail == 4 {
                        apply_scroll_delta(&mut rt.vm, &layout, -36.0);
                        dirty = true;
                    } else if b.detail == 5 {
                        apply_scroll_delta(&mut rt.vm, &layout, 36.0);
                        dirty = true;
                    }
                }
                Event::KeyPress(k) => {
                    if rt.vm.open {
                        idle_inhibit.poke();
                    }
                    // X11 keycodes are evdev + 8.
                    let evdev = u32::from(k.detail).saturating_sub(8);
                    let shift = u16::from(k.state) & 0x01 != 0;
                    if handle_evdev_key(&mut rt, &layout, evdev, shift) {
                        dirty = true;
                    }
                }
                _ => {}
            }
        }
        if dirty && rt.vm.open {
            if let Some(mut pixmap) = Pixmap::new(DRAWER_WIDTH, win_h as u32) {
                layout = ui::render(&mut pixmap, &fonts, &rt.vm);
                rt.vm.scroll_y = rt.vm.scroll_y.clamp(0.0, layout.max_scroll);
                rt.vm.picker_scroll_y = rt.vm.picker_scroll_y.clamp(0.0, layout.picker_max_scroll);
                if !layout.focus_targets.is_empty() {
                    rt.vm.focused = rt
                        .vm
                        .focused
                        .min(layout.focus_targets.len().saturating_sub(1));
                }
                rgba_to_bgra(pixmap.data(), &mut bgra);
                let _ = conn.put_image(
                    ImageFormat::Z_PIXMAP,
                    win,
                    gc,
                    win_w,
                    win_h,
                    0,
                    0,
                    0,
                    screen.root_depth,
                    &bgra,
                );
                let _ = conn.flush();
            }
            dirty = false;
        }
        intercept.sync(rt.vm.open);
        idle_inhibit.sync(rt.vm.open);
        std::thread::sleep(Duration::from_millis(20));
    }

    if last_notified_open {
        let _ = rt.action_tx.send(UiAction::NotifyOverlayOpen(false));
    }
    Ok(())
}

fn intern(
    conn: &x11rb::rust_connection::RustConnection,
    name: &[u8],
) -> Result<u32, x11rb::errors::ReplyError> {
    use x11rb::protocol::xproto::ConnectionExt as _;
    Ok(conn.intern_atom(false, name)?.reply()?.atom)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mouse_sens_debounce_is_1500ms() {
        assert_eq!(MOUSE_SENS_DEBOUNCE, Duration::from_millis(1500));
    }

    #[test]
    fn rgba_to_bgra_shifted_slides_and_clears_leading_edge() {
        // 3x1 RGBA pixels: [R1,G1,B1,A1], [R2,G2,B2,A2], [R3,G3,B3,A3]
        let src = [10, 20, 30, 255, 40, 50, 60, 255, 70, 80, 90, 255];
        let mut dst = [99_u8; 12];

        rgba_to_bgra_shifted(&src, &mut dst, 3, 1, 1);
        assert_eq!(&dst[0..4], &[0, 0, 0, 0]);
        assert_eq!(&dst[4..8], &[30, 20, 10, 255]);
        assert_eq!(&dst[8..12], &[60, 50, 40, 255]);

        rgba_to_bgra_shifted(&src, &mut dst, 3, 1, 3);
        assert_eq!(dst, [0_u8; 12]);

        rgba_to_bgra_shifted(&src, &mut dst, 3, 1, 0);
        assert_eq!(&dst[0..4], &[30, 20, 10, 255]);
        assert_eq!(&dst[8..12], &[90, 80, 70, 255]);
    }

    #[test]
    fn toggle_editor_process_app_updates_preset_and_controller_editors() {
        let (_state_tx, state_rx) = std::sync::mpsc::channel();
        let (_err_tx, error_rx) = std::sync::mpsc::channel();
        let (action_tx, _action_rx) = std::sync::mpsc::channel();
        let (_ctl_tx, control_rx) = std::sync::mpsc::channel();
        let (_gp_tx, gamepad_rx) = std::sync::mpsc::channel();
        let shared_state = Arc::new(Mutex::new(crate::state::sample_state()));
        let mut rt = SurfaceRuntime {
            vm: AppViewModel {
                state: crate::state::sample_state(),
                open: true,
                expanded_picker: Some(crate::state::PickerKind::PickRunningApp),
                picker_return_focus: Some(2),
                editor: Some(PresetEditor {
                    key: None,
                    name: "Browsing".into(),
                    hue: 1,
                    process_rule: "chromium".into(),
                    field: EditorField::Name,
                }),
                ..AppViewModel::default()
            },
            state_rx,
            error_rx,
            shared_state,
            action_tx,
            control_rx,
            gamepad_rx,
            overlay_open: Arc::new(AtomicBool::new(true)),
            dpad_repeat: Arc::new(Mutex::new(RepeatTracker::new())),
            stop: Arc::new(AtomicBool::new(false)),
        };

        dispatch_action(&mut rt, UiAction::ToggleEditorProcessApp("discord".into()));
        assert_eq!(
            rt.vm.editor.as_ref().map(|e| e.process_rule.as_str()),
            Some("chromium, discord")
        );
        assert_eq!(rt.vm.expanded_picker, None);
        assert_eq!(rt.vm.focused, 2);

        rt.vm.expanded_picker = Some(crate::state::PickerKind::PickRunningApp);
        dispatch_action(&mut rt, UiAction::ToggleEditorProcessApp("Chromium".into()));
        assert_eq!(
            rt.vm.editor.as_ref().map(|e| e.process_rule.as_str()),
            Some("discord")
        );
        assert_eq!(rt.vm.expanded_picker, None);

        rt.vm.editor = None;
        rt.vm.controller_editor = Some(ControllerProfileEditor {
            key: None,
            name: "Chat".into(),
            process_rule: "".into(),
            base_key: Some("default".into()),
            field: ControllerEditorField::Name,
        });
        rt.vm.expanded_picker = Some(crate::state::PickerKind::PickRunningApp);
        rt.vm.picker_return_focus = Some(2);

        dispatch_action(&mut rt, UiAction::ToggleEditorProcessApp("opera".into()));
        assert_eq!(
            rt.vm
                .controller_editor
                .as_ref()
                .map(|e| e.process_rule.as_str()),
            Some("opera")
        );
        assert_eq!(rt.vm.expanded_picker, None);
        assert_eq!(rt.vm.focused, 2);

        rt.vm.expanded_picker = Some(crate::state::PickerKind::PickRunningApp);
        dispatch_action(&mut rt, UiAction::ToggleEditorProcessApp("OPERA".into()));
        assert_eq!(
            rt.vm
                .controller_editor
                .as_ref()
                .map(|e| e.process_rule.as_str()),
            Some("")
        );
        assert_eq!(rt.vm.expanded_picker, None);
    }

    #[test]
    fn evdev_ascii_maps_letters_digits_and_dot() {
        assert_eq!(evdev_to_ascii(18, false), Some('e'));
        assert_eq!(evdev_to_ascii(18, true), Some('E'));
        assert_eq!(evdev_to_ascii(52, false), Some('.'));
        assert_eq!(evdev_to_ascii(11, false), Some('0'));
    }

    #[test]
    fn save_validation_rejects_empty_and_overlong_names_without_closing_editor() {
        let (_state_tx, state_rx) = std::sync::mpsc::channel();
        let (_err_tx, error_rx) = std::sync::mpsc::channel();
        let (action_tx, action_rx) = std::sync::mpsc::channel();
        let (_ctl_tx, control_rx) = std::sync::mpsc::channel();
        let (_gp_tx, gamepad_rx) = std::sync::mpsc::channel();
        let shared_state = Arc::new(Mutex::new(crate::state::sample_state()));
        let mut rt = SurfaceRuntime {
            vm: AppViewModel {
                state: crate::state::sample_state(),
                open: true,
                editor: Some(PresetEditor {
                    key: None,
                    name: "   ".into(),
                    hue: 2,
                    process_rule: "opera".into(),
                    field: EditorField::Name,
                }),
                ..AppViewModel::default()
            },
            state_rx,
            error_rx,
            shared_state,
            action_tx,
            control_rx,
            gamepad_rx,
            overlay_open: Arc::new(AtomicBool::new(true)),
            dpad_repeat: Arc::new(Mutex::new(RepeatTracker::new())),
            stop: Arc::new(AtomicBool::new(false)),
        };

        dispatch_action(
            &mut rt,
            UiAction::SavePreset {
                key: None,
                name: "   ".into(),
                hue: 2,
                process_names: vec!["opera".into()],
            },
        );
        assert!(
            rt.vm.editor.is_some(),
            "empty preset name keeps editor open"
        );
        assert!(
            rt.vm
                .toast_error
                .as_ref()
                .is_some_and(|(m, _)| m.contains("empty")),
            "empty preset name sets toast_error"
        );
        assert!(action_rx.try_recv().is_err(), "no IPC sent for empty name");

        let long_name = "a".repeat(41);
        dispatch_action(
            &mut rt,
            UiAction::SavePreset {
                key: None,
                name: long_name.clone(),
                hue: 2,
                process_names: vec![],
            },
        );
        assert!(
            rt.vm.editor.is_some(),
            "overlong preset name keeps editor open"
        );
        assert!(
            rt.vm
                .toast_error
                .as_ref()
                .is_some_and(|(m, _)| m.contains("40")),
            "overlong preset name sets toast_error"
        );
        assert!(
            action_rx.try_recv().is_err(),
            "no IPC sent for overlong name"
        );

        // Same validation for SaveControllerProfile.
        rt.vm.editor = None;
        rt.vm.controller_editor = Some(ControllerProfileEditor {
            key: None,
            name: "".into(),
            process_rule: "steam".into(),
            base_key: Some("default".into()),
            field: ControllerEditorField::Name,
        });
        dispatch_action(
            &mut rt,
            UiAction::SaveControllerProfile {
                key: None,
                name: "".into(),
                process_names: vec!["steam".into()],
                base_key: Some("default".into()),
            },
        );
        assert!(
            rt.vm.controller_editor.is_some(),
            "empty controller profile name keeps editor open"
        );
        dispatch_action(
            &mut rt,
            UiAction::SaveControllerProfile {
                key: None,
                name: long_name,
                process_names: vec![],
                base_key: Some("default".into()),
            },
        );
        assert!(
            rt.vm.controller_editor.is_some(),
            "overlong controller profile name keeps editor open"
        );
        assert!(
            action_rx.try_recv().is_err(),
            "no IPC sent on invalid names"
        );
    }

    #[test]
    fn mouse_sensitivity_debounces_survives_snapshot_and_flushes() {
        let (state_tx, state_rx) = std::sync::mpsc::channel();
        let (_err_tx, error_rx) = std::sync::mpsc::channel();
        let (action_tx, action_rx) = std::sync::mpsc::channel();
        let (_ctl_tx, control_rx) = std::sync::mpsc::channel();
        let (_gp_tx, gamepad_rx) = std::sync::mpsc::channel();
        let initial = crate::state::sample_state();
        let profile_key = initial.desktop_controller_profiles.profiles[0].key.clone();
        let original_sens = initial.desktop_controller_profiles.profiles[0].mouse_sensitivity;
        let shared_state = Arc::new(Mutex::new(initial.clone()));
        let mut rt = SurfaceRuntime {
            vm: AppViewModel {
                state: initial.clone(),
                open: true,
                ..Default::default()
            },
            state_rx,
            error_rx,
            shared_state,
            action_tx,
            control_rx,
            gamepad_rx,
            overlay_open: Arc::new(AtomicBool::new(true)),
            dpad_repeat: Arc::new(Mutex::new(RepeatTracker::default())),
            stop: Arc::new(AtomicBool::new(false)),
        };

        // Adjust sensitivity -> updates vm.state immediately, queues pending, no immediate IPC.
        dispatch_action(
            &mut rt,
            UiAction::SetControllerMapping {
                profile_key: profile_key.clone(),
                slot: "mouse_sensitivity".to_owned(),
                value: "1650".to_owned(),
            },
        );
        assert_eq!(
            rt.vm.state.desktop_controller_profiles.profiles[0].mouse_sensitivity,
            1650
        );
        assert!(rt.vm.pending_mouse_sens.is_some());
        assert!(
            action_rx.try_recv().is_err(),
            "must not send IPC immediately"
        );

        // Incoming poller snapshot with old value must not overwrite pending slider value.
        let mut stale = initial.clone();
        stale.desktop_controller_profiles.profiles[0].mouse_sensitivity = original_sens;
        state_tx.send((stale, true)).expect("send snapshot");
        let layout = FrameLayout::default();
        let mut idle = IdleInhibitGuard::default();
        assert!(drain_events(&mut rt, &layout, &mut idle));
        assert_eq!(
            rt.vm.state.desktop_controller_profiles.profiles[0].mouse_sensitivity, 1650,
            "pending sensitivity must survive incoming snapshot"
        );
        assert!(action_rx.try_recv().is_err());

        // Expire deadline -> drain_events flushes to action_tx.
        if let Some((_, _, ref mut deadline)) = rt.vm.pending_mouse_sens {
            *deadline = Instant::now() - Duration::from_millis(1);
        }
        assert!(drain_events(&mut rt, &layout, &mut idle));
        assert!(rt.vm.pending_mouse_sens.is_none());
        assert_eq!(
            action_rx.try_recv().expect("flushed action"),
            UiAction::SetControllerMapping {
                profile_key: profile_key.clone(),
                slot: "mouse_sensitivity".to_owned(),
                value: "1650".to_owned(),
            }
        );

        // Closing overlay also flushes pending sensitivity immediately.
        dispatch_action(
            &mut rt,
            UiAction::SetControllerMapping {
                profile_key: profile_key.clone(),
                slot: "mouse_sensitivity".to_owned(),
                value: "3000".to_owned(), // clamped to 2400
            },
        );
        assert_eq!(
            rt.vm.state.desktop_controller_profiles.profiles[0].mouse_sensitivity,
            2400
        );
        reset_overlay_closed(&mut rt);
        assert!(rt.vm.pending_mouse_sens.is_none());
        assert_eq!(
            action_rx.try_recv().expect("flushed on close"),
            UiAction::SetControllerMapping {
                profile_key,
                slot: "mouse_sensitivity".to_owned(),
                value: "2400".to_owned(),
            }
        );
    }

    #[test]
    fn screenshot_exporter_writes_all_fixture_pngs() {
        let dir = std::env::temp_dir().join(format!("a8power-shots-test-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        let paths = write_screenshots(&dir).expect("screenshots");
        assert_eq!(paths.len(), 9);
        for p in paths {
            let meta = std::fs::metadata(&p).expect("png exists");
            assert!(meta.len() > 1000, "png {p} non-empty");
        }
        let _ = std::fs::remove_dir_all(&dir);
    }
}
