//! Borderless `420 x H` overlay renderer returning hit regions for pointer/gamepad input.

use tiny_skia::{Color, Pixmap};

use crate::state::{
    effective_action_categories, format_controller_action_label, AppViewModel, ButtonRemapEditor,
    CatalogOption, ControllerProfileEditor, OskKey, OskState, OskTarget, PickerKind, PresetEditor,
    RemapModifier, Tab, UiAction,
};
use crate::theme::{
    draw_checkmark, draw_chevron_down, fill_rect, fill_rounded_rect, fill_rounded_rect_corners,
    preset_hue, stroke_rounded_rect, tab_hue, FontFace, Fonts, ACCENT_INK, ALERT, BURST,
    DESTRUCTIVE, DISABLED_BG, DISABLED_TEXT, FONT_LG, FONT_MD, FONT_SM, FONT_XL, GROUND, LIFT,
    LOCKED_FILL, LOCKED_TEXT, OK, PAD_X, PRESET_CARD_HEIGHT, PRESET_HUES, QUIET, RADIUS, RAIL,
    RAIL_BAND_HEIGHT, RAIL_HEIGHT, RAISED, ROW_GAP, ROW_HEIGHT, SECTION_GAP, STAGE_HEIGHT, SURFACE,
    TAB_BAR_HEIGHT, TEXT,
};

const MODE_SEGMENT_HEIGHT: f32 = ROW_HEIGHT;
const FOOTER_HEIGHT: f32 = 28.0;
const BODY_BOTTOM_MARGIN: f32 = 8.0;
const SECTION_HEADER_HEIGHT: f32 = 24.0; // 16px title + 8px gap below
const SECTION_BREAK_GAP: f32 = SECTION_GAP - ROW_GAP; // 4px row gap + 16px = 20px above next title

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum RowState {
    Enabled,
    Locked,
    Destructive,
}

impl RowState {
    fn from_locked(locked: bool) -> Self {
        if locked {
            Self::Locked
        } else {
            Self::Enabled
        }
    }

    fn is_locked(self) -> bool {
        self == Self::Locked
    }

    fn is_destructive(self) -> bool {
        self == Self::Destructive
    }
}

/// Captured data for an open Still Overlay Picker Sheet.
struct ActivePicker {
    kind: PickerKind,
    title: String,
    options: Vec<(String, bool, UiAction)>,
}

/// Clickable rectangle mapped back to a `UiAction`.
#[derive(Clone, Debug)]
pub struct HitRegion {
    pub x: f32,
    pub y: f32,
    pub w: f32,
    pub h: f32,
    pub action: UiAction,
    pub focus_idx: Option<usize>,
}

impl HitRegion {
    #[must_use]
    pub fn contains(&self, px: f32, py: f32) -> bool {
        px >= self.x && px <= self.x + self.w && py >= self.y && py <= self.y + self.h
    }
}

/// Focusable control descriptor used for D-Pad navigation and `South`/`Enter` activation.
#[derive(Clone, Debug)]
pub struct FocusTarget {
    pub primary: UiAction,
    pub left: Option<UiAction>,
    pub right: Option<UiAction>,
    pub content_y: f32,
    pub h: f32,
}

/// Layout output of a single rendered frame.
#[derive(Clone, Debug, Default)]
pub struct FrameLayout {
    pub hits: Vec<HitRegion>,
    pub focus_targets: Vec<FocusTarget>,
    pub max_scroll: f32,
    pub viewport_h: f32,
    pub picker_max_scroll: f32,
    pub picker_viewport_h: f32,
    pub suppress_focus: bool,
}

/// Computes the scroll offset that keeps `target` inside `viewport_h` with 12px padding.
#[must_use]
pub fn scroll_for_focus(
    current_scroll: f32,
    target: &FocusTarget,
    viewport_h: f32,
    max_scroll: f32,
) -> f32 {
    const SCROLL_PAD: f32 = 12.0;
    let top = target.content_y;
    let bottom = target.content_y + target.h;
    let mut scroll = current_scroll;
    if top < scroll + SCROLL_PAD {
        scroll = top - SCROLL_PAD;
    } else if bottom > scroll + viewport_h - SCROLL_PAD {
        scroll = bottom - viewport_h + SCROLL_PAD;
    }
    scroll.clamp(0.0, max_scroll.max(0.0))
}

/// Renders the entire `420 x H` side overlay drawer into `pixmap`.
pub fn render(pixmap: &mut Pixmap, fonts: &Fonts, vm: &AppViewModel) -> FrameLayout {
    let width = pixmap.width() as f32;
    let height = pixmap.height() as f32;
    let mut layout = FrameLayout::default();

    // Base ground fill (no 1px borders or drop shadows).
    fill_rect(pixmap, 0.0, 0.0, width, height, GROUND);

    let rail_y = STAGE_HEIGHT;
    let tab_y = rail_y + RAIL_BAND_HEIGHT;
    let body_top = tab_y + TAB_BAR_HEIGHT;
    let footer_y = (height - FOOTER_HEIGHT).max(body_top);
    let clip_bottom = (footer_y - BODY_BOTTOM_MARGIN).max(body_top);

    let mut active_picker: Option<ActivePicker> = None;
    layout.suppress_focus = vm.has_modal();

    // 1. Scrollable content body (rendered first so header & footer masks clip cleanly).
    let mut y = body_top + 12.0 - vm.scroll_y;
    match vm.tab {
        Tab::Power => render_power_tab(
            pixmap,
            fonts,
            vm,
            &mut y,
            body_top,
            clip_bottom,
            width,
            &mut layout,
            &mut active_picker,
        ),
        Tab::Presets => render_presets_tab(
            pixmap,
            fonts,
            vm,
            &mut y,
            body_top,
            clip_bottom,
            width,
            &mut layout,
        ),
        Tab::Battery => render_battery_tab(
            pixmap,
            fonts,
            vm,
            &mut y,
            body_top,
            clip_bottom,
            width,
            &mut layout,
        ),
        Tab::Controller => render_controller_tab(
            pixmap,
            fonts,
            vm,
            &mut y,
            body_top,
            clip_bottom,
            width,
            &mut layout,
            &mut active_picker,
        ),
        Tab::System => render_system_tab(
            pixmap,
            fonts,
            vm,
            &mut y,
            body_top,
            clip_bottom,
            width,
            &mut layout,
            &mut active_picker,
        ),
    }

    let content_end = y + vm.scroll_y;
    let visible_h = (clip_bottom - body_top).max(1.0);
    layout.viewport_h = visible_h;
    layout.max_scroll = (content_end - body_top + 8.0 - visible_h).max(0.0);

    // 2. Clean 8px breathing margin mask above the footer so text never collides with it.
    fill_rect(
        pixmap,
        0.0,
        clip_bottom,
        width,
        footer_y - clip_bottom,
        GROUND,
    );

    // 3. Sticky header: constant 108px stage + 24px Live Power Budget Rail + 44px tab bar.
    let sheet_open = vm.has_modal();
    render_stage(pixmap, fonts, vm, width, &mut layout);
    render_budget_rail(pixmap, fonts, vm, rail_y, width);
    render_tab_bar(pixmap, fonts, vm, tab_y, width, &mut layout);

    // 4. Subtle 2px vertical scroll thumb when body overflows (hidden while any modal is open).
    if !sheet_open && layout.max_scroll > 0.5 {
        let track_top = body_top + 4.0;
        let track_h = (clip_bottom - body_top - 8.0).max(0.0);
        let total_h = visible_h + layout.max_scroll;
        let thumb_h = ((visible_h / total_h) * track_h).clamp(28.0, track_h);
        let frac = (vm.scroll_y / layout.max_scroll).clamp(0.0, 1.0);
        let thumb_y = track_top + frac * (track_h - thumb_h);
        fill_rounded_rect(pixmap, width - 4.0, thumb_y, 2.0, thumb_h, 1.0, LIFT);
    }

    // 5. Focus-trapped modal stack (z-order: active_picker > osk > remap_editor > controller_editor > editor).
    if let Some(editor) = &vm.editor {
        layout.hits.clear();
        layout.focus_targets.clear();
        layout.suppress_focus = vm.osk.is_some() || vm.expanded_picker.is_some();
        render_preset_editor_sheet(
            pixmap,
            fonts,
            vm,
            editor,
            body_top,
            clip_bottom,
            footer_y,
            width,
            &mut layout,
            &mut active_picker,
        );
    } else if let Some(editor) = &vm.controller_editor {
        layout.hits.clear();
        layout.focus_targets.clear();
        layout.suppress_focus = vm.osk.is_some() || vm.expanded_picker.is_some();
        render_controller_editor_sheet(
            pixmap,
            fonts,
            vm,
            editor,
            body_top,
            clip_bottom,
            footer_y,
            width,
            &mut layout,
            &mut active_picker,
        );
    } else if let Some(ed) = &vm.remap_editor {
        layout.hits.clear();
        layout.focus_targets.clear();
        layout.suppress_focus = vm.osk.is_some() || vm.expanded_picker.is_some();
        render_remap_editor_sheet(
            pixmap,
            fonts,
            vm,
            ed,
            body_top,
            clip_bottom,
            footer_y,
            width,
            &mut layout,
            &mut active_picker,
        );
    }

    if let Some(osk) = &vm.osk {
        layout.hits.clear();
        layout.focus_targets.clear();
        layout.suppress_focus = active_picker.is_some();
        render_osk_sheet(
            pixmap,
            fonts,
            vm,
            osk,
            body_top,
            clip_bottom,
            footer_y,
            width,
            &mut layout,
        );
    }

    if let Some(picker) = active_picker {
        layout.hits.clear();
        layout.focus_targets.clear();
        layout.suppress_focus = false;
        render_picker_sheet(
            pixmap,
            fonts,
            vm,
            &picker,
            body_top,
            clip_bottom,
            footer_y,
            width,
            &mut layout,
        );
    }

    // 6. Compact bottom status/hint strip.
    render_footer(pixmap, fonts, vm, footer_y, width, FOOTER_HEIGHT);

    layout
}

fn render_stage(
    pixmap: &mut Pixmap,
    fonts: &Fonts,
    vm: &AppViewModel,
    width: f32,
    layout: &mut FrameLayout,
) {
    let locked = vm.state.locked_by.is_some();
    let bg = if locked { LOCKED_FILL } else { SURFACE };
    fill_rect(pixmap, 0.0, 0.0, width, STAGE_HEIGHT, bg);

    // Active preset left edge bar (4px) or locked destructive bar.
    let edge_color = if locked {
        DESTRUCTIVE.color()
    } else if let Some(preset) = vm.active_preset() {
        preset_hue(preset.hue).1
    } else {
        tab_hue(Tab::Power)
    };
    fill_rect(pixmap, 0.0, 0.0, 4.0, STAGE_HEIGHT, edge_color);

    // Left column: preset/mode or lock label, 44px tabular package watts, quiet status line.
    let preset_name = vm.active_preset().map_or("Desktop", |p| p.name.as_str());
    let mode_label = vm.state.mode.as_deref().unwrap_or("balanced");
    let top_left = if locked {
        format!(
            "LOCKED BY {}",
            vm.state
                .locked_by
                .as_deref()
                .unwrap_or("tool")
                .to_ascii_uppercase()
        )
    } else {
        format!("{preset_name} · {}", title_case(mode_label))
    };
    fonts.draw_text(
        pixmap,
        &fonts.truncate(&top_left, FontFace::UiSemiBold, FONT_SM, 224.0),
        FontFace::UiSemiBold,
        FONT_SM,
        PAD_X,
        26.0,
        if locked { ALERT } else { QUIET },
    );

    let watts = vm.live_watts();
    let w_text = format!("{watts:.1}");
    let w_color = if locked {
        LOCKED_TEXT
    } else if vm.is_burst() {
        BURST
    } else {
        TEXT
    };
    let w_num_w = fonts.draw_tabular_decimal(
        pixmap,
        &w_text,
        FontFace::MonoSemiBold,
        FONT_XL,
        PAD_X,
        72.0,
        w_color,
    );
    fonts.draw_text(
        pixmap,
        "W",
        FontFace::UiSemiBold,
        FONT_LG,
        PAD_X + w_num_w + 6.0,
        70.0,
        if locked { LOCKED_TEXT } else { QUIET },
    );

    let bottom_left = if locked {
        let locker = vm.state.locked_by.as_deref().unwrap_or("tool");
        format!("Stop {locker} to unlock modes & TDP")
    } else if let Some(proc_name) = &vm.state.desktop_profiles.matched_process {
        format!("Rule: {proc_name}")
    } else {
        let pct = vm
            .state
            .battery
            .capacity
            .map_or_else(|| "--%".to_owned(), |c| format!("{c}%"));
        let src = if vm.state.ac_online { "AC" } else { "Battery" };
        let status = vm.state.battery.status.as_deref().unwrap_or("");
        if status.is_empty() {
            format!("{src} · {pct}")
        } else {
            format!("{src} · {pct} · {status}")
        }
    };
    fonts.draw_text(
        pixmap,
        &fonts.truncate(&bottom_left, FontFace::UiRegular, FONT_SM, 232.0),
        FontFace::UiRegular,
        FONT_SM,
        PAD_X,
        96.0,
        if locked { LOCKED_TEXT } else { QUIET },
    );

    // Right side: flat 3-row tabular readout (no box-in-box!) left of the 32x32 close button.
    let close_sz = 32.0;
    let close_x = width - PAD_X - close_sz;
    let close_y = 12.0;
    let stat_right = close_x - 16.0;
    let stat_left = stat_right - 100.0;

    let power_row = if vm.state.ac_online {
        ("AC", "Plugged".to_owned())
    } else {
        (
            "BAT",
            vm.state
                .battery
                .capacity
                .map_or_else(|| "--%".to_owned(), |c| format!("{c}%")),
        )
    };
    let rows = [
        (
            "CPU",
            vm.state
                .fan
                .live
                .cpu_temp
                .map_or_else(|| "--°C".to_owned(), |t| format!("{t:.0}°C")),
        ),
        (
            "FAN",
            vm.primary_rpm()
                .map_or_else(|| "--".to_owned(), |r| r.to_string()),
        ),
        power_row,
    ];
    for (i, (label, val)) in rows.iter().enumerate() {
        let by = 32.0 + i as f32 * 28.0;
        fonts.draw_text(
            pixmap,
            label,
            FontFace::UiRegular,
            FONT_SM,
            stat_left,
            by,
            if locked { LOCKED_TEXT } else { QUIET },
        );
        fonts.draw_text_right(
            pixmap,
            val,
            FontFace::MonoSemiBold,
            FONT_SM,
            stat_right,
            by,
            if locked { LOCKED_TEXT } else { TEXT },
        );
    }

    // Top-right flat 32x32 clickable close button (no 1px border).
    let close_bg = if locked {
        rgb_mix(LOCKED_FILL.color(), RAIL.color(), 0.30)
    } else {
        RAISED.color()
    };
    fill_rounded_rect(
        pixmap, close_x, close_y, close_sz, close_sz, RADIUS, close_bg,
    );
    draw_close_cross(
        pixmap,
        close_x + 11.0,
        close_y + 11.0,
        close_x + close_sz - 11.0,
        close_y + close_sz - 11.0,
        1.6,
        if locked { LOCKED_TEXT } else { QUIET },
    );
    layout.hits.push(HitRegion {
        x: close_x,
        y: close_y,
        w: close_sz,
        h: close_sz,
        action: UiAction::CloseDrawer,
        focus_idx: None,
    });
}

fn draw_close_cross(
    pixmap: &mut Pixmap,
    x0: f32,
    y0: f32,
    x1: f32,
    y1: f32,
    stroke_width: f32,
    color: impl Into<Color>,
) {
    let mut pb = tiny_skia::PathBuilder::new();
    pb.move_to(x0, y0);
    pb.line_to(x1, y1);
    pb.move_to(x1, y0);
    pb.line_to(x0, y1);
    if let Some(path) = pb.finish() {
        let mut paint = tiny_skia::Paint::default();
        paint.set_color(color.into());
        paint.anti_alias = true;
        let stroke = tiny_skia::Stroke {
            width: stroke_width,
            line_cap: tiny_skia::LineCap::Round,
            ..tiny_skia::Stroke::default()
        };
        pixmap.stroke_path(
            &path,
            &paint,
            &stroke,
            tiny_skia::Transform::identity(),
            None,
        );
    }
}

fn render_budget_rail(pixmap: &mut Pixmap, fonts: &Fonts, vm: &AppViewModel, y: f32, width: f32) {
    fill_rect(pixmap, 0.0, y, width, RAIL_BAND_HEIGHT, RAIL);

    let bar_x = PAD_X;
    let bar_w = width - PAD_X * 2.0;
    let bar_y = y + 2.0;

    // Rail track.
    fill_rounded_rect(pixmap, bar_x, bar_y, bar_w, RAIL_HEIGHT, 2.0, SURFACE);

    let pl1 = vm.state.targets.pl1;
    let pl2 = vm.state.targets.pl2;
    let pl3 = vm.state.targets.pl3;
    let max_scale = pl3.max(pl2).max(pl1).max(35.0) * 1.15;
    let watts = vm.live_watts().clamp(0.0, max_scale);
    let fill_w = ((watts / max_scale) as f32 * bar_w).clamp(0.0, bar_w);

    let bar_color = if vm.state.locked_by.is_some() || (pl2 > 0.0 && watts > pl2 + 0.3) {
        DESTRUCTIVE.color()
    } else if vm.is_burst() {
        BURST.color()
    } else {
        tab_hue(Tab::Power)
    };
    if fill_w > 0.5 {
        fill_rounded_rect(pixmap, bar_x, bar_y, fill_w, RAIL_HEIGHT, 2.0, bar_color);
    }

    // Crisp 2x8px notch ticks crossing the 6px bar at PL1 and PL2.
    let tick_y = bar_y - 1.0;
    let tick_h = RAIL_HEIGHT + 2.0;
    let pl1_x = bar_x + ((pl1 / max_scale) as f32 * bar_w).clamp(2.0, bar_w - 2.0);
    let pl2_x = bar_x + ((pl2 / max_scale) as f32 * bar_w).clamp(2.0, bar_w - 2.0);
    fill_rect(pixmap, pl1_x - 1.0, tick_y, 2.0, tick_h, TEXT);
    fill_rect(pixmap, pl2_x - 1.0, tick_y, 2.0, tick_h, BURST);

    // Fixed-width tabular captions on the 4-size scale (FONT_SM = 13px).
    let cap_y = y + 21.0;
    fonts.draw_text(
        pixmap,
        "PL1",
        FontFace::MonoRegular,
        FONT_SM,
        bar_x,
        cap_y,
        QUIET,
    );
    fonts.draw_text(
        pixmap,
        &format!("{pl1:>2.0}W"),
        FontFace::MonoSemiBold,
        FONT_SM,
        bar_x + 28.0,
        cap_y,
        TEXT,
    );

    let pl2_lbl_x = (width - 56.0) * 0.5;
    fonts.draw_text(
        pixmap,
        "PL2",
        FontFace::MonoRegular,
        FONT_SM,
        pl2_lbl_x,
        cap_y,
        QUIET,
    );
    fonts.draw_text(
        pixmap,
        &format!("{pl2:>2.0}W"),
        FontFace::MonoSemiBold,
        FONT_SM,
        pl2_lbl_x + 28.0,
        cap_y,
        BURST,
    );

    fonts.draw_text_right(
        pixmap,
        &format!("PL3 {pl3:>2.0}W"),
        FontFace::MonoRegular,
        FONT_SM,
        bar_x + bar_w,
        cap_y,
        QUIET,
    );
}

fn render_tab_bar(
    pixmap: &mut Pixmap,
    fonts: &Fonts,
    vm: &AppViewModel,
    y: f32,
    width: f32,
    layout: &mut FrameLayout,
) {
    fill_rect(pixmap, 0.0, y, width, TAB_BAR_HEIGHT, RAIL);

    // Compact LB/RB caps.
    let cap_w = 26.0;
    let cap_h = 22.0;
    let cap_y = y + (TAB_BAR_HEIGHT - cap_h) * 0.5;
    fill_rounded_rect(pixmap, 8.0, cap_y, cap_w, cap_h, RADIUS, RAISED);
    fonts.draw_text_centered(
        pixmap,
        "LB",
        FontFace::MonoSemiBold,
        FONT_SM,
        8.0 + cap_w * 0.5,
        cap_y + 16.0,
        QUIET,
    );
    layout.hits.push(HitRegion {
        x: 8.0,
        y,
        w: cap_w,
        h: TAB_BAR_HEIGHT,
        action: UiAction::PrevTab,
        focus_idx: None,
    });

    let rb_x = width - 8.0 - cap_w;
    fill_rounded_rect(pixmap, rb_x, cap_y, cap_w, cap_h, RADIUS, RAISED);
    fonts.draw_text_centered(
        pixmap,
        "RB",
        FontFace::MonoSemiBold,
        FONT_SM,
        rb_x + cap_w * 0.5,
        cap_y + 16.0,
        QUIET,
    );
    layout.hits.push(HitRegion {
        x: rb_x,
        y,
        w: cap_w,
        h: TAB_BAR_HEIGHT,
        action: UiAction::NextTab,
        focus_idx: None,
    });

    // Five equal word tabs between LB and RB, each with its own oklch hue when active.
    let inner_x = 38.0;
    let inner_w = width - 76.0;
    let tab_w = inner_w / Tab::ALL.len() as f32;

    for (i, tab) in Tab::ALL.iter().enumerate() {
        let tx = inner_x + i as f32 * tab_w;
        let active = *tab == vm.tab;
        let hue = tab_hue(*tab);
        fonts.draw_text_centered(
            pixmap,
            tab.label(),
            if active {
                FontFace::UiSemiBold
            } else {
                FontFace::UiRegular
            },
            FONT_SM,
            tx + tab_w * 0.5,
            y + 26.0,
            if active { hue } else { QUIET.color() },
        );
        if active {
            fill_rect(
                pixmap,
                tx + 6.0,
                y + TAB_BAR_HEIGHT - 4.0,
                tab_w - 12.0,
                4.0,
                hue,
            );
        }
        layout.hits.push(HitRegion {
            x: tx,
            y,
            w: tab_w,
            h: TAB_BAR_HEIGHT,
            action: UiAction::SwitchTab(*tab),
            focus_idx: None,
        });
    }
}

fn render_footer(
    pixmap: &mut Pixmap,
    fonts: &Fonts,
    vm: &AppViewModel,
    y: f32,
    width: f32,
    h: f32,
) {
    fill_rect(pixmap, 0.0, y, width, h, RAIL);
    let (text, color) = if let Some((ref err, _)) = vm.toast_error {
        (err.as_str(), DESTRUCTIVE)
    } else if vm.osk.is_some() {
        ("D-Pad move · A type · B close keyboard", QUIET)
    } else if vm.expanded_picker.is_some() {
        ("D-Pad select · A choose · B cancel", QUIET)
    } else if vm.has_modal() {
        ("D-Pad move · A edit/apply · B close", QUIET)
    } else if let Some(line) = vm.status_line.as_deref() {
        (line, if vm.connected { QUIET } else { BURST })
    } else if vm.connected {
        ("D-Pad move · A apply · QAM close · LB/RB tab", QUIET)
    } else {
        ("Offline preview · waiting for a8powerd", BURST)
    };
    fonts.draw_text(
        pixmap,
        &fonts.truncate(text, FontFace::UiRegular, FONT_SM, width - PAD_X * 2.0),
        FontFace::UiRegular,
        FONT_SM,
        PAD_X,
        y + 19.0,
        color,
    );
}

#[allow(clippy::too_many_arguments)]
fn render_picker_sheet(
    pixmap: &mut Pixmap,
    fonts: &Fonts,
    vm: &AppViewModel,
    picker: &ActivePicker,
    body_top: f32,
    clip_bottom: f32,
    footer_y: f32,
    width: f32,
    layout: &mut FrameLayout,
) {
    let accent = tab_hue(vm.tab);

    // 76% alpha #0a0b0d scrim over the body area.
    let scrim = Color::from_rgba8(RAIL.0, RAIL.1, RAIL.2, 194);
    fill_rect(pixmap, 0.0, body_top, width, footer_y - body_top, scrim);

    let sheet_x = PAD_X;
    let sheet_w = width - PAD_X * 2.0;
    let sheet_y = body_top + 12.0;
    let max_sheet_h = (clip_bottom - 8.0 - sheet_y).max(108.0);

    let accent_h = 4.0;
    let header_h = 40.0;
    let list_pad_top = 4.0;
    let list_pad_bottom = 12.0;
    let chrome_h = accent_h + header_h + list_pad_top + list_pad_bottom;

    let opt_count = picker.options.len();
    let content_h = if opt_count == 0 {
        0.0
    } else {
        opt_count as f32 * (ROW_HEIGHT + ROW_GAP) - ROW_GAP
    };
    let max_list_h = (max_sheet_h - chrome_h).max(ROW_HEIGHT);

    // Snap overflowing list height to whole rows so the bottom option is never clipped mid-row.
    let list_h = if content_h > max_list_h {
        let visible_rows = ((max_list_h + ROW_GAP) / (ROW_HEIGHT + ROW_GAP))
            .floor()
            .max(1.0);
        visible_rows * (ROW_HEIGHT + ROW_GAP) - ROW_GAP
    } else {
        content_h
    };
    let sheet_h = (chrome_h + list_h).min(max_sheet_h);

    // Sheet container + top 4px tab-hue bar.
    fill_rounded_rect(pixmap, sheet_x, sheet_y, sheet_w, sheet_h, RADIUS, SURFACE);
    fill_rounded_rect_corners(
        pixmap, sheet_x, sheet_y, sheet_w, accent_h, RADIUS, RADIUS, 0.0, 0.0, accent,
    );

    // Sheet header (40px): title on left, flat 28x28 [x] close button on right.
    let header_y = sheet_y + accent_h;
    let close_sz = 28.0;
    let close_x = sheet_x + sheet_w - 12.0 - close_sz;
    let close_y = header_y + (header_h - close_sz) * 0.5;
    fonts.draw_text(
        pixmap,
        &fonts.truncate(
            &picker.title,
            FontFace::UiSemiBold,
            FONT_MD,
            close_x - (sheet_x + 12.0) - 8.0,
        ),
        FontFace::UiSemiBold,
        FONT_MD,
        sheet_x + 12.0,
        header_y + 25.0,
        TEXT,
    );
    fill_rounded_rect(pixmap, close_x, close_y, close_sz, close_sz, RADIUS, RAISED);
    draw_close_cross(
        pixmap,
        close_x + 9.5,
        close_y + 9.5,
        close_x + close_sz - 9.5,
        close_y + close_sz - 9.5,
        1.6,
        QUIET,
    );
    layout.hits.push(HitRegion {
        x: close_x,
        y: close_y,
        w: close_sz,
        h: close_sz,
        action: UiAction::TogglePicker(picker.kind.clone()),
        focus_idx: None,
    });

    // Options viewport inside the sheet.
    let list_top = header_y + header_h + list_pad_top;
    let list_bottom = list_top + list_h;
    layout.picker_viewport_h = list_h.max(1.0);
    layout.picker_max_scroll = (content_h - list_h).max(0.0);

    let scroll = vm.picker_scroll_y.clamp(0.0, layout.picker_max_scroll);
    let has_scroll = layout.picker_max_scroll > 0.5;
    let opt_x = sheet_x + 12.0;
    let opt_w = sheet_w - 24.0 - if has_scroll { 6.0 } else { 0.0 };

    for (i, (opt_label, is_active, opt_action)) in picker.options.iter().enumerate() {
        let content_y = i as f32 * (ROW_HEIGHT + ROW_GAP);
        let ry = list_top + content_y - scroll;
        let focused = vm.focused == i;

        if ry >= list_top - 0.5 && ry + ROW_HEIGHT <= list_bottom + 0.5 {
            let bg = if focused {
                LIFT.color()
            } else {
                RAISED.color()
            };
            fill_rounded_rect(pixmap, opt_x, ry, opt_w, ROW_HEIGHT, RADIUS, bg);
            if focused {
                fill_rounded_rect_corners(
                    pixmap, opt_x, ry, 4.0, ROW_HEIGHT, RADIUS, 0.0, 0.0, RADIUS, accent,
                );
            }
            fonts.draw_text(
                pixmap,
                &fonts.truncate(opt_label, FontFace::MonoSemiBold, FONT_SM, opt_w - 48.0),
                FontFace::MonoSemiBold,
                FONT_SM,
                opt_x + 14.0,
                ry + 27.0,
                if *is_active { accent } else { TEXT.color() },
            );
            if *is_active {
                draw_checkmark(pixmap, opt_x + opt_w - 18.0, ry + ROW_HEIGHT * 0.5, accent);
            }
            layout.hits.push(HitRegion {
                x: opt_x,
                y: ry,
                w: opt_w,
                h: ROW_HEIGHT,
                action: opt_action.clone(),
                focus_idx: Some(i),
            });
        }
        layout.focus_targets.push(FocusTarget {
            primary: opt_action.clone(),
            left: None,
            right: None,
            content_y,
            h: ROW_HEIGHT,
        });
    }

    // Internal 2px scroll thumb inside the sheet when options overflow.
    if has_scroll {
        let track_x = sheet_x + sheet_w - 8.0;
        let thumb_h = ((list_h / content_h) * list_h).clamp(28.0, list_h);
        let frac = (scroll / layout.picker_max_scroll).clamp(0.0, 1.0);
        let thumb_y = list_top + frac * (list_h - thumb_h);
        fill_rounded_rect(pixmap, track_x, thumb_y, 2.0, thumb_h, 1.0, LIFT);
    }

    // Scrim dismiss hit regions strictly outside the sheet rectangle.
    push_scrim_dismiss_hits(
        layout,
        body_top,
        footer_y,
        width,
        sheet_x,
        sheet_y,
        sheet_w,
        sheet_h,
        UiAction::TogglePicker(picker.kind.clone()),
    );
}

#[allow(clippy::too_many_arguments)]
fn push_scrim_dismiss_hits(
    layout: &mut FrameLayout,
    body_top: f32,
    footer_y: f32,
    width: f32,
    sheet_x: f32,
    sheet_y: f32,
    sheet_w: f32,
    sheet_h: f32,
    dismiss: UiAction,
) {
    let sheet_bottom = sheet_y + sheet_h;
    if sheet_y > body_top {
        layout.hits.push(HitRegion {
            x: 0.0,
            y: body_top,
            w: width,
            h: sheet_y - body_top,
            action: dismiss.clone(),
            focus_idx: None,
        });
    }
    if footer_y > sheet_bottom {
        layout.hits.push(HitRegion {
            x: 0.0,
            y: sheet_bottom,
            w: width,
            h: footer_y - sheet_bottom,
            action: dismiss.clone(),
            focus_idx: None,
        });
    }
    if sheet_x > 0.0 {
        layout.hits.push(HitRegion {
            x: 0.0,
            y: sheet_y,
            w: sheet_x,
            h: sheet_h,
            action: dismiss.clone(),
            focus_idx: None,
        });
    }
    if width > sheet_x + sheet_w {
        layout.hits.push(HitRegion {
            x: sheet_x + sheet_w,
            y: sheet_y,
            w: width - (sheet_x + sheet_w),
            h: sheet_h,
            action: dismiss,
            focus_idx: None,
        });
    }
}

#[allow(clippy::too_many_arguments)]
fn draw_modal_shell(
    pixmap: &mut Pixmap,
    fonts: &Fonts,
    title: &str,
    accent: Color,
    body_top: f32,
    footer_y: f32,
    width: f32,
    sheet_h: f32,
    dismiss: UiAction,
    layout: &mut FrameLayout,
) -> (f32, f32, f32) {
    let scrim = Color::from_rgba8(RAIL.0, RAIL.1, RAIL.2, 194);
    fill_rect(pixmap, 0.0, body_top, width, footer_y - body_top, scrim);

    let sheet_x = PAD_X;
    let sheet_w = width - PAD_X * 2.0;
    let sheet_y = body_top + 12.0;
    let accent_h = 4.0;
    let header_h = 40.0;

    fill_rounded_rect(pixmap, sheet_x, sheet_y, sheet_w, sheet_h, RADIUS, SURFACE);
    fill_rounded_rect_corners(
        pixmap, sheet_x, sheet_y, sheet_w, accent_h, RADIUS, RADIUS, 0.0, 0.0, accent,
    );

    let header_y = sheet_y + accent_h;
    let close_sz = 28.0;
    let close_x = sheet_x + sheet_w - 12.0 - close_sz;
    let close_y = header_y + (header_h - close_sz) * 0.5;
    fonts.draw_text(
        pixmap,
        &fonts.truncate(
            title,
            FontFace::UiSemiBold,
            FONT_MD,
            close_x - (sheet_x + 12.0) - 8.0,
        ),
        FontFace::UiSemiBold,
        FONT_MD,
        sheet_x + 12.0,
        header_y + 25.0,
        TEXT,
    );
    fill_rounded_rect(pixmap, close_x, close_y, close_sz, close_sz, RADIUS, RAISED);
    draw_close_cross(
        pixmap,
        close_x + 9.5,
        close_y + 9.5,
        close_x + close_sz - 9.5,
        close_y + close_sz - 9.5,
        1.6,
        TEXT,
    );
    layout.hits.push(HitRegion {
        x: close_x,
        y: close_y,
        w: close_sz,
        h: close_sz,
        action: dismiss.clone(),
        focus_idx: None,
    });
    push_scrim_dismiss_hits(
        layout, body_top, footer_y, width, sheet_x, sheet_y, sheet_w, sheet_h, dismiss,
    );

    (sheet_x, sheet_w, header_y + header_h + 4.0)
}

#[allow(clippy::too_many_arguments)]
fn render_preset_editor_sheet(
    pixmap: &mut Pixmap,
    fonts: &Fonts,
    vm: &AppViewModel,
    editor: &PresetEditor,
    body_top: f32,
    clip_bottom: f32,
    footer_y: f32,
    width: f32,
    layout: &mut FrameLayout,
    active_picker: &mut Option<ActivePicker>,
) {
    let accent = tab_hue(vm.tab);
    let title = if editor.key.is_some() {
        "Edit Preset"
    } else {
        "New Preset"
    };
    let rows_h = 6.0 * (ROW_HEIGHT + ROW_GAP) + 8.0;
    let sheet_h = (48.0 + rows_h + 12.0).min((clip_bottom - body_top - 16.0).max(160.0));
    let (_sx, _sw, mut y) = draw_modal_shell(
        pixmap,
        fonts,
        title,
        accent,
        body_top,
        footer_y,
        width,
        sheet_h,
        UiAction::CancelEditor,
        layout,
    );

    let name_val = if editor.name.is_empty() {
        "Tap / A to type"
    } else {
        editor.name.as_str()
    };
    draw_value_row(
        pixmap,
        fonts,
        vm,
        &mut y,
        body_top,
        clip_bottom,
        width,
        layout,
        RowState::Enabled,
        "Name",
        name_val,
        UiAction::OpenOsk(OskTarget::PresetName),
    );

    let rule_val = if editor.process_rule.is_empty() {
        "Optional (e.g. opera)"
    } else {
        editor.process_rule.as_str()
    };
    draw_value_row(
        pixmap,
        fonts,
        vm,
        &mut y,
        body_top,
        clip_bottom,
        width,
        layout,
        RowState::Enabled,
        "Process Rule",
        rule_val,
        UiAction::OpenOsk(OskTarget::PresetProcessRule),
    );
    draw_running_app_picker_row(
        pixmap,
        fonts,
        vm,
        &mut y,
        body_top,
        clip_bottom,
        width,
        layout,
        &editor.process_rule,
        active_picker,
    );

    // Row 3: Focusable Accent Hue row with clickable swatches + Left/Right/A cycling.
    let hue_idx = layout.focus_targets.len();
    let hue_focused = !layout.suppress_focus && vm.focused == hue_idx;
    let ry = y;
    let (rx, rw) = row_x_and_w(vm, width);
    let prev_hue = (editor.hue + 7) % 8;
    let next_hue = (editor.hue + 1) % 8;
    if ry + ROW_HEIGHT >= body_top && ry <= clip_bottom {
        let bg = if hue_focused {
            LIFT.color()
        } else {
            RAISED.color()
        };
        draw_row_shell_at(pixmap, rx, ry, rw, ROW_HEIGHT, bg, hue_focused, accent);
        fonts.draw_text(
            pixmap,
            "Accent Hue",
            FontFace::UiRegular,
            FONT_MD,
            rx + 14.0,
            ry + 28.0,
            TEXT,
        );
        let cell_sz = 20.0;
        let gap = 6.0;
        let total_w = PRESET_HUES.len() as f32 * cell_sz + (PRESET_HUES.len() - 1) as f32 * gap;
        let start_x = rx + rw - 14.0 - total_w;
        let sy = ry + (ROW_HEIGHT - cell_sz) * 0.5;
        let sel = (editor.hue as usize) % PRESET_HUES.len();

        for (i, &(_fill, edge)) in PRESET_HUES.iter().enumerate() {
            let sx = start_x + i as f32 * (cell_sz + gap);
            if i == sel {
                fill_rounded_rect(pixmap, sx, sy, cell_sz, cell_sz, 3.0, TEXT);
                fill_rounded_rect(
                    pixmap,
                    sx + 2.0,
                    sy + 2.0,
                    cell_sz - 4.0,
                    cell_sz - 4.0,
                    1.5,
                    edge,
                );
            } else {
                fill_rounded_rect(pixmap, sx, sy, cell_sz, cell_sz, 3.0, edge);
            }
            layout.hits.push(HitRegion {
                x: sx - 2.0,
                y: ry,
                w: cell_sz + 4.0,
                h: ROW_HEIGHT,
                action: UiAction::SetEditorHue(i as u8),
                focus_idx: Some(hue_idx),
            });
        }
    }
    layout.focus_targets.push(FocusTarget {
        primary: UiAction::SetEditorHue(next_hue),
        left: Some(UiAction::SetEditorHue(prev_hue)),
        right: Some(UiAction::SetEditorHue(next_hue)),
        content_y: row_content_y(vm, ry, body_top),
        h: ROW_HEIGHT,
    });
    y += ROW_HEIGHT + ROW_GAP;

    y += 4.0;
    draw_action_row(
        pixmap,
        fonts,
        vm,
        &mut y,
        body_top,
        clip_bottom,
        width,
        layout,
        "Save Preset",
        accent,
        ACCENT_INK,
        UiAction::SavePreset {
            key: editor.key.clone(),
            name: editor.name.clone(),
            hue: editor.hue,
            process_names: editor
                .process_rule
                .split(',')
                .map(|s| s.trim().to_owned())
                .filter(|s| !s.is_empty())
                .collect(),
        },
    );
    draw_value_row(
        pixmap,
        fonts,
        vm,
        &mut y,
        body_top,
        clip_bottom,
        width,
        layout,
        RowState::Enabled,
        "Cancel",
        "B / Esc",
        UiAction::CancelEditor,
    );
}

#[allow(clippy::too_many_arguments)]
fn render_controller_editor_sheet(
    pixmap: &mut Pixmap,
    fonts: &Fonts,
    vm: &AppViewModel,
    editor: &ControllerProfileEditor,
    body_top: f32,
    clip_bottom: f32,
    footer_y: f32,
    width: f32,
    layout: &mut FrameLayout,
    active_picker: &mut Option<ActivePicker>,
) {
    let accent = tab_hue(vm.tab);
    let title = if editor.key.is_some() {
        "Edit Profile"
    } else {
        "New Profile"
    };
    let rows_h = 5.0 * (ROW_HEIGHT + ROW_GAP) + 8.0;
    let sheet_h = (48.0 + rows_h + 12.0).min((clip_bottom - body_top - 16.0).max(160.0));
    let (_sx, _sw, mut y) = draw_modal_shell(
        pixmap,
        fonts,
        title,
        accent,
        body_top,
        footer_y,
        width,
        sheet_h,
        UiAction::CancelControllerEditor,
        layout,
    );

    let name_val = if editor.name.is_empty() {
        "Tap / A to type"
    } else {
        editor.name.as_str()
    };
    draw_value_row(
        pixmap,
        fonts,
        vm,
        &mut y,
        body_top,
        clip_bottom,
        width,
        layout,
        RowState::Enabled,
        "Name",
        name_val,
        UiAction::OpenOsk(OskTarget::ControllerName),
    );

    let rule_val = if editor.process_rule.is_empty() {
        "Optional (e.g. opera)"
    } else {
        editor.process_rule.as_str()
    };
    draw_value_row(
        pixmap,
        fonts,
        vm,
        &mut y,
        body_top,
        clip_bottom,
        width,
        layout,
        RowState::Enabled,
        "Auto-Switch Apps",
        rule_val,
        UiAction::OpenOsk(OskTarget::ControllerProcessRule),
    );
    draw_running_app_picker_row(
        pixmap,
        fonts,
        vm,
        &mut y,
        body_top,
        clip_bottom,
        width,
        layout,
        &editor.process_rule,
        active_picker,
    );

    y += 4.0;
    draw_action_row(
        pixmap,
        fonts,
        vm,
        &mut y,
        body_top,
        clip_bottom,
        width,
        layout,
        "Save Profile",
        accent,
        ACCENT_INK,
        UiAction::SaveControllerProfile {
            key: editor.key.clone(),
            name: editor.name.clone(),
            process_names: editor
                .process_rule
                .split(',')
                .map(|s| s.trim().to_owned())
                .filter(|s| !s.is_empty())
                .collect(),
            base_key: editor.base_key.clone(),
        },
    );
    draw_value_row(
        pixmap,
        fonts,
        vm,
        &mut y,
        body_top,
        clip_bottom,
        width,
        layout,
        RowState::Enabled,
        "Cancel",
        "B / Esc",
        UiAction::CancelControllerEditor,
    );
}

#[allow(clippy::too_many_arguments)]
fn draw_running_app_picker_row(
    pixmap: &mut Pixmap,
    fonts: &Fonts,
    vm: &AppViewModel,
    y: &mut f32,
    body_top: f32,
    clip_bottom: f32,
    width: f32,
    layout: &mut FrameLayout,
    process_rule: &str,
    active_picker: &mut Option<ActivePicker>,
) {
    let current_rules: Vec<&str> = process_rule
        .split(',')
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .collect();
    let pick_summary = if vm.state.running_apps.is_empty() {
        "None running".to_owned()
    } else {
        format!("{} open", vm.state.running_apps.len())
    };
    let pick_opts: Vec<(String, bool, UiAction)> = vm
        .state
        .running_apps
        .iter()
        .map(|app| {
            let selected = current_rules.iter().any(|r| r.eq_ignore_ascii_case(app));
            (
                app.clone(),
                selected,
                UiAction::ToggleEditorProcessApp(app.clone()),
            )
        })
        .collect();
    draw_picker_row(
        pixmap,
        fonts,
        vm,
        y,
        body_top,
        clip_bottom,
        width,
        layout,
        RowState::Enabled,
        "Pick Running App",
        &pick_summary,
        PickerKind::PickRunningApp,
        pick_opts,
        active_picker,
    );
}

#[allow(clippy::too_many_arguments)]
fn render_remap_editor_sheet(
    pixmap: &mut Pixmap,
    fonts: &Fonts,
    vm: &AppViewModel,
    ed: &ButtonRemapEditor,
    body_top: f32,
    clip_bottom: f32,
    footer_y: f32,
    width: f32,
    layout: &mut FrameLayout,
    active_picker: &mut Option<ActivePicker>,
) {
    let accent = tab_hue(vm.tab);
    let dcp = &vm.state.desktop_controller_profiles;
    let categories = effective_action_categories(dcp);
    const MOD_CELL_H: f32 = 36.0;
    const MOD_GAP: f32 = 6.0;
    let mod_h = if ed.supports_combo() {
        2.0 * MOD_CELL_H + MOD_GAP + 4.0
    } else {
        0.0
    };
    let rows_h = 2.0 * (ROW_HEIGHT + ROW_GAP) + mod_h + 4.0 + (ROW_HEIGHT + ROW_GAP) + ROW_HEIGHT;
    let sheet_h = (48.0 + rows_h + 12.0).min((clip_bottom - body_top - 16.0).max(160.0));
    let (sx, sw, mut y) = draw_modal_shell(
        pixmap,
        fonts,
        &format!("Remap {}", ed.slot_label),
        accent,
        body_top,
        footer_y,
        width,
        sheet_h,
        UiAction::CancelButtonRemap,
        layout,
    );

    let cat_label = catalog_label(&categories, &ed.category, &ed.category);
    let cat_opts: Vec<(String, bool, UiAction)> = categories
        .iter()
        .map(|c| {
            (
                c.label.clone(),
                c.id == ed.category,
                UiAction::SetRemapCategory(c.id.clone()),
            )
        })
        .collect();
    draw_picker_row(
        pixmap,
        fonts,
        vm,
        &mut y,
        body_top,
        clip_bottom,
        width,
        layout,
        RowState::Enabled,
        "Category",
        cat_label,
        PickerKind::RemapCategory,
        cat_opts,
        active_picker,
    );

    let action_label = format_controller_action_label(&dcp.action_options, &ed.action_id);
    let action_opts: Vec<(String, bool, UiAction)> = dcp
        .action_options
        .iter()
        .filter(|o| o.category == ed.category)
        .map(|o| {
            (
                o.label.clone(),
                o.id == ed.action_id,
                UiAction::SetRemapAction(o.id.clone()),
            )
        })
        .collect();
    draw_picker_row(
        pixmap,
        fonts,
        vm,
        &mut y,
        body_top,
        clip_bottom,
        width,
        layout,
        RowState::Enabled,
        "Key / Action",
        &action_label,
        PickerKind::RemapAction,
        action_opts,
        active_picker,
    );

    if ed.supports_combo() {
        let grid_x = sx + 12.0;
        let grid_w = sw - 24.0;
        let cell_w = (grid_w - MOD_GAP) * 0.5;
        let mods = [
            ("+ Ctrl", ed.ctrl, RemapModifier::Ctrl),
            ("+ Shift", ed.shift, RemapModifier::Shift),
            ("+ Alt", ed.alt, RemapModifier::Alt),
            ("+ Super", ed.meta, RemapModifier::Meta),
        ];
        for (i, (label, on, modifier)) in mods.into_iter().enumerate() {
            let col = (i % 2) as f32;
            let row = (i / 2) as f32;
            let cx = grid_x + col * (cell_w + MOD_GAP);
            let cy = y + row * (MOD_CELL_H + MOD_GAP);
            let idx = layout.focus_targets.len();
            let focused = !layout.suppress_focus && vm.focused == idx;
            let action = UiAction::ToggleRemapModifier(modifier);
            if cy + MOD_CELL_H >= body_top && cy <= clip_bottom {
                let bg = if focused {
                    LIFT.color()
                } else if on {
                    rgb_mix(RAISED.color(), accent, 0.18)
                } else {
                    RAISED.color()
                };
                draw_row_shell_at(pixmap, cx, cy, cell_w, MOD_CELL_H, bg, focused, accent);
                if on && !focused {
                    stroke_rounded_rect(pixmap, cx, cy, cell_w, MOD_CELL_H, RADIUS, 1.0, accent);
                }
                fonts.draw_text(
                    pixmap,
                    label,
                    FontFace::UiRegular,
                    FONT_SM,
                    cx + 12.0,
                    cy + 23.0,
                    TEXT,
                );
                let pill_w = 30.0;
                let pill_h = 16.0;
                let px = cx + cell_w - 10.0 - pill_w;
                let py = cy + (MOD_CELL_H - pill_h) * 0.5;
                let pill_bg = if on {
                    accent
                } else if focused {
                    SURFACE.color()
                } else {
                    LIFT.color()
                };
                let knob_fg = if on { ACCENT_INK } else { QUIET };
                fill_rounded_rect(pixmap, px, py, pill_w, pill_h, RADIUS, pill_bg);
                let knob_x = if on { px + pill_w - 13.0 } else { px + 3.0 };
                fill_rounded_rect(pixmap, knob_x, py + 3.0, 10.0, 10.0, 2.0, knob_fg);
                layout.hits.push(HitRegion {
                    x: cx,
                    y: cy,
                    w: cell_w,
                    h: MOD_CELL_H,
                    action: action.clone(),
                    focus_idx: Some(idx),
                });
            }
            layout.focus_targets.push(FocusTarget {
                primary: action.clone(),
                left: Some(action.clone()),
                right: Some(action),
                content_y: row_content_y(vm, cy, body_top),
                h: MOD_CELL_H,
            });
        }
        y += 2.0 * MOD_CELL_H + MOD_GAP + 4.0;
    }

    y += 4.0;
    let preview = ed.preview_label(&dcp.action_options);
    draw_action_row(
        pixmap,
        fonts,
        vm,
        &mut y,
        body_top,
        clip_bottom,
        width,
        layout,
        &format!("Apply: {preview}"),
        accent,
        ACCENT_INK,
        UiAction::SetControllerMapping {
            profile_key: ed.profile_key.clone(),
            slot: ed.slot_id.clone(),
            value: ed.build_action_id(),
        },
    );
    draw_value_row(
        pixmap,
        fonts,
        vm,
        &mut y,
        body_top,
        clip_bottom,
        width,
        layout,
        RowState::Enabled,
        "Cancel",
        "B / Esc",
        UiAction::CancelButtonRemap,
    );
}

#[allow(clippy::too_many_arguments)]
fn render_osk_sheet(
    pixmap: &mut Pixmap,
    fonts: &Fonts,
    vm: &AppViewModel,
    osk: &OskState,
    body_top: f32,
    clip_bottom: f32,
    footer_y: f32,
    width: f32,
    layout: &mut FrameLayout,
) {
    let accent = tab_hue(vm.tab);
    let scrim = Color::from_rgba8(RAIL.0, RAIL.1, RAIL.2, 210);
    fill_rect(pixmap, 0.0, body_top, width, footer_y - body_top, scrim);

    let key_h = 36.0;
    let key_gap = 4.0;
    let pad = 10.0;
    let preview_h = 38.0;
    let grid_h = OskState::ROW_COUNT as f32 * key_h + (OskState::ROW_COUNT - 1) as f32 * key_gap;
    let sheet_w = 380.0_f32.min(width - PAD_X * 2.0);
    let sheet_x = (width - sheet_w) * 0.5;
    let sheet_h = (48.0 + preview_h + 10.0 + grid_h + pad).min(clip_bottom - body_top - 12.0);
    let sheet_y = (body_top + 24.0).min((clip_bottom - sheet_h - 8.0).max(body_top + 8.0));

    fill_rounded_rect(pixmap, sheet_x, sheet_y, sheet_w, sheet_h, RADIUS, SURFACE);
    stroke_rounded_rect(
        pixmap, sheet_x, sheet_y, sheet_w, sheet_h, RADIUS, 1.0, LIFT,
    );
    fill_rounded_rect_corners(
        pixmap, sheet_x, sheet_y, sheet_w, 4.0, RADIUS, RADIUS, 0.0, 0.0, accent,
    );

    // Header
    let header_y = sheet_y + 4.0;
    let close_sz = 28.0;
    let close_x = sheet_x + sheet_w - 10.0 - close_sz;
    let close_y = header_y + (40.0 - close_sz) * 0.5;
    fonts.draw_text(
        pixmap,
        &fonts.truncate(
            &osk.title,
            FontFace::UiSemiBold,
            FONT_MD,
            close_x - (sheet_x + 12.0) - 8.0,
        ),
        FontFace::UiSemiBold,
        FONT_MD,
        sheet_x + 12.0,
        header_y + 25.0,
        TEXT,
    );
    fill_rounded_rect(pixmap, close_x, close_y, close_sz, close_sz, RADIUS, RAISED);
    draw_close_cross(
        pixmap,
        close_x + 9.5,
        close_y + 9.5,
        close_x + close_sz - 9.5,
        close_y + close_sz - 9.5,
        1.6,
        TEXT,
    );
    layout.hits.push(HitRegion {
        x: close_x,
        y: close_y,
        w: close_sz,
        h: close_sz,
        action: UiAction::CloseOsk,
        focus_idx: None,
    });
    push_scrim_dismiss_hits(
        layout,
        body_top,
        footer_y,
        width,
        sheet_x,
        sheet_y,
        sheet_w,
        sheet_h,
        UiAction::CloseOsk,
    );

    // Text preview box
    let inner_x = sheet_x + pad;
    let inner_w = sheet_w - pad * 2.0;
    let preview_y = header_y + 40.0 + 4.0;
    fill_rounded_rect(
        pixmap, inner_x, preview_y, inner_w, preview_h, RADIUS, RAISED,
    );
    stroke_rounded_rect(
        pixmap, inner_x, preview_y, inner_w, preview_h, RADIUS, 1.0, accent,
    );
    let preview_text = format!("{}_", vm.osk_target_text(osk.target));
    fonts.draw_text(
        pixmap,
        &fonts.truncate(
            &preview_text,
            FontFace::MonoSemiBold,
            FONT_MD,
            inner_w - 20.0,
        ),
        FontFace::MonoSemiBold,
        FONT_MD,
        inner_x + 10.0,
        preview_y + 24.0,
        TEXT,
    );

    // 5-row keyboard grid
    let mut row_y = preview_y + preview_h + 10.0;
    for r in 0..OskState::ROW_COUNT {
        let keys = OskState::row_keys(r, osk.shift);
        let n = keys.len();
        let key_w = (inner_w - key_gap * (n as f32 - 1.0)) / n as f32;
        for (c, (label, key)) in keys.into_iter().enumerate() {
            let kx = inner_x + c as f32 * (key_w + key_gap);
            let is_focused = !layout.suppress_focus && r == osk.row && c == osk.col;
            let shift_active = key == OskKey::Shift && osk.shift;
            let (bg, fg) = if is_focused {
                (accent, ACCENT_INK.color())
            } else if shift_active {
                (LIFT.color(), accent)
            } else {
                (RAISED.color(), TEXT.color())
            };
            fill_rounded_rect(pixmap, kx, row_y, key_w, key_h, 4.0, bg);
            if shift_active && !is_focused {
                stroke_rounded_rect(pixmap, kx, row_y, key_w, key_h, 4.0, 1.0, accent);
            }
            let text_w = fonts.measure_width(&label, FontFace::UiSemiBold, FONT_SM);
            let tx = kx + ((key_w - text_w) * 0.5).max(2.0);
            fonts.draw_text(
                pixmap,
                &label,
                FontFace::UiSemiBold,
                FONT_SM,
                tx,
                row_y + 23.0,
                fg,
            );
            layout.hits.push(HitRegion {
                x: kx,
                y: row_y,
                w: key_w,
                h: key_h,
                action: UiAction::OskPressKey(key),
                focus_idx: None,
            });
        }
        row_y += key_h + key_gap;
    }
}

#[allow(clippy::too_many_arguments)]
fn render_power_tab(
    pixmap: &mut Pixmap,
    fonts: &Fonts,
    vm: &AppViewModel,
    y: &mut f32,
    body_top: f32,
    body_bottom: f32,
    width: f32,
    layout: &mut FrameLayout,
    active_picker: &mut Option<ActivePicker>,
) {
    let locked = vm.state.locked_by.is_some();
    let lock_state = RowState::from_locked(locked);
    let accent = tab_hue(vm.tab);

    section_header(pixmap, fonts, "Power Mode", y, body_top, body_bottom);

    // Four equal 94px segments with three 4px gaps (94*4 + 4*3 = 388px across x=16..404).
    let segments: [(&str, &str, bool); 4] = [
        ("eco", "Eco", false),
        ("balanced", "Balanced", false),
        ("performance", "Performance", locked),
        ("custom", "Custom", locked),
    ];
    let cur_mode = vm.state.mode.as_deref().unwrap_or("balanced");
    let btn_w = 94.0;
    let gap = ROW_GAP;
    let seg_h = MODE_SEGMENT_HEIGHT;
    let row_y = *y;
    let mut bx = PAD_X;
    for (mode, lbl, seg_locked) in segments {
        let active = cur_mode == mode;
        let idx = layout.focus_targets.len();
        let focused = vm.focused == idx;
        if row_y + seg_h >= body_top && row_y <= body_bottom {
            let bg = if seg_locked {
                if active {
                    rgb_mix(DISABLED_BG.color(), accent, 0.16)
                } else if focused {
                    RAISED.color()
                } else {
                    DISABLED_BG.color()
                }
            } else if active {
                if focused {
                    rgb_mix(accent, TEXT.color(), 0.12)
                } else {
                    accent
                }
            } else if focused {
                LIFT.color()
            } else {
                SURFACE.color()
            };
            fill_rounded_rect(pixmap, bx, row_y, btn_w, seg_h, RADIUS, bg);
            if focused {
                if active && !seg_locked {
                    draw_filled_button_focus(pixmap, bx, row_y, btn_w, seg_h);
                } else {
                    fill_rounded_rect_corners(
                        pixmap,
                        bx,
                        row_y,
                        4.0,
                        seg_h,
                        RADIUS,
                        0.0,
                        0.0,
                        RADIUS,
                        if seg_locked {
                            DISABLED_TEXT.color()
                        } else {
                            accent
                        },
                    );
                }
            }
            let fg = if seg_locked {
                if active {
                    QUIET
                } else {
                    DISABLED_TEXT
                }
            } else if active {
                ACCENT_INK
            } else {
                TEXT
            };
            fonts.draw_text_centered(
                pixmap,
                lbl,
                if active || focused {
                    FontFace::UiSemiBold
                } else {
                    FontFace::UiRegular
                },
                FONT_SM,
                bx + btn_w * 0.5,
                row_y + 27.0,
                fg,
            );
            layout.hits.push(HitRegion {
                x: bx,
                y: row_y,
                w: btn_w,
                h: seg_h,
                action: UiAction::SetMode(mode.to_owned()),
                focus_idx: Some(idx),
            });
        }
        layout.focus_targets.push(FocusTarget {
            primary: UiAction::SetMode(mode.to_owned()),
            left: None,
            right: None,
            content_y: row_y + vm.scroll_y - body_top,
            h: seg_h,
        });
        bx += btn_w + gap;
    }
    *y += seg_h + SECTION_GAP;

    section_header(pixmap, fonts, "Power Limits", y, body_top, body_bottom);
    draw_step_row(
        pixmap,
        fonts,
        vm,
        y,
        body_top,
        body_bottom,
        width,
        layout,
        lock_state,
        "PL1 Sustained",
        &format!("{:.0} W", vm.state.targets.pl1),
        UiAction::AdjustPl1(-1.0),
        UiAction::AdjustPl1(1.0),
    );
    draw_step_row(
        pixmap,
        fonts,
        vm,
        y,
        body_top,
        body_bottom,
        width,
        layout,
        lock_state,
        "PL2 Short Boost",
        &format!("{:.0} W", vm.state.targets.pl2),
        UiAction::AdjustPl2(-1.0),
        UiAction::AdjustPl2(1.0),
    );
    draw_step_row(
        pixmap,
        fonts,
        vm,
        y,
        body_top,
        body_bottom,
        width,
        layout,
        lock_state,
        "PL3 Peak Spike",
        &format!("{:.0} W", vm.state.targets.pl3),
        UiAction::AdjustPl3(-1.0),
        UiAction::AdjustPl3(1.0),
    );
    draw_toggle_row(
        pixmap,
        fonts,
        vm,
        y,
        body_top,
        body_bottom,
        width,
        layout,
        lock_state,
        "Allow 40 W (AC only)",
        vm.state.allow_40w,
        UiAction::ToggleAllow40w,
    );
    *y += SECTION_BREAK_GAP;

    section_header(pixmap, fonts, "EPP & Cooling", y, body_top, body_bottom);
    let epp_cur = vm
        .state
        .epp
        .overrides
        .get(cur_mode)
        .and_then(|v| v.as_deref())
        .unwrap_or("auto");
    let mut epp_options = Vec::with_capacity(vm.state.epp.choices.len() + 1);
    epp_options.push((
        "Auto".to_owned(),
        epp_cur == "auto",
        UiAction::SetEpp(cur_mode.to_owned(), None),
    ));
    for choice in &vm.state.epp.choices {
        epp_options.push((
            short_epp(choice),
            epp_cur == choice.as_str(),
            UiAction::SetEpp(cur_mode.to_owned(), Some(choice.clone())),
        ));
    }
    draw_picker_row(
        pixmap,
        fonts,
        vm,
        y,
        body_top,
        body_bottom,
        width,
        layout,
        RowState::Enabled,
        "CPU EPP Preference",
        &short_epp(epp_cur),
        PickerKind::Epp,
        epp_options,
        active_picker,
    );
    let fan_cur = vm.state.fan.profile.as_deref().unwrap_or("default");
    let fan_options: Vec<(String, bool, UiAction)> = ["default", "quiet", "cool"]
        .into_iter()
        .map(|name| {
            (
                title_case(name),
                fan_cur == name,
                UiAction::SetFanProfile(name.to_owned()),
            )
        })
        .collect();
    draw_picker_row(
        pixmap,
        fonts,
        vm,
        y,
        body_top,
        body_bottom,
        width,
        layout,
        RowState::Enabled,
        "Fan Profile",
        &title_case(fan_cur),
        PickerKind::FanProfile,
        fan_options,
        active_picker,
    );
    *y += SECTION_BREAK_GAP;

    section_header(pixmap, fonts, "CPU & GPU", y, body_top, body_bottom);
    draw_toggle_row(
        pixmap,
        fonts,
        vm,
        y,
        body_top,
        body_bottom,
        width,
        layout,
        lock_state,
        "CPU Boost",
        vm.state
            .cpu_gpu
            .profile
            .cpu_boost
            .unwrap_or(vm.state.cpu_gpu.boost.unwrap_or(true)),
        UiAction::ToggleCpuBoost,
    );
    draw_toggle_row(
        pixmap,
        fonts,
        vm,
        y,
        body_top,
        body_bottom,
        width,
        layout,
        lock_state,
        "SMT (Hyper-Threading)",
        vm.state
            .cpu_gpu
            .profile
            .smt
            .unwrap_or(vm.state.cpu_gpu.smt.unwrap_or(true)),
        UiAction::ToggleSmt,
    );
    let cores = vm
        .state
        .cpu_gpu
        .profile
        .cpu_cores
        .or(vm.state.cpu_gpu.cores_online)
        .unwrap_or(8);
    draw_step_row(
        pixmap,
        fonts,
        vm,
        y,
        body_top,
        body_bottom,
        width,
        layout,
        lock_state,
        "Online CPU Cores",
        &format!("{cores} / {}", vm.state.cpu_gpu.cores_total.unwrap_or(8)),
        UiAction::AdjustCores(-1),
        UiAction::AdjustCores(1),
    );
    let freq = vm
        .state
        .cpu_gpu
        .profile
        .cpu_max_mhz
        .or(vm.state.cpu_gpu.cpu_max_mhz)
        .unwrap_or(4600);
    draw_step_row(
        pixmap,
        fonts,
        vm,
        y,
        body_top,
        body_bottom,
        width,
        layout,
        lock_state,
        "CPU Max Clock",
        &format!("{freq} MHz"),
        UiAction::AdjustCpuMaxMhz(-200),
        UiAction::AdjustCpuMaxMhz(200),
    );
    let gpu_cur = vm.state.cpu_gpu.profile.gpu.mode.as_str();
    let gpu_options = vec![
        (
            "Auto".to_owned(),
            gpu_cur != "range",
            UiAction::SelectGpuMode("auto".to_owned()),
        ),
        (
            "Range".to_owned(),
            gpu_cur == "range",
            UiAction::SelectGpuMode("range".to_owned()),
        ),
    ];
    draw_picker_row(
        pixmap,
        fonts,
        vm,
        y,
        body_top,
        body_bottom,
        width,
        layout,
        lock_state,
        "GPU Clock Mode",
        &title_case(gpu_cur),
        PickerKind::GpuMode,
        gpu_options,
        active_picker,
    );
}

#[allow(clippy::too_many_arguments)]
fn render_presets_tab(
    pixmap: &mut Pixmap,
    fonts: &Fonts,
    vm: &AppViewModel,
    y: &mut f32,
    body_top: f32,
    body_bottom: f32,
    width: f32,
    layout: &mut FrameLayout,
) {
    let accent = tab_hue(vm.tab);
    section_header(
        pixmap,
        fonts,
        "Desktop Power Presets",
        y,
        body_top,
        body_bottom,
    );

    let effective = vm
        .state
        .desktop_profiles
        .effective
        .as_deref()
        .unwrap_or("default");
    let matched_proc = vm.state.desktop_profiles.matched_process.as_deref();

    let card_w = width - PAD_X * 2.0;
    for preset in &vm.state.desktop_profiles.presets {
        let active = preset.key == effective;
        let idx = layout.focus_targets.len();
        let focused = !layout.suppress_focus && vm.focused == idx;
        let cy = *y;
        let (_hue_fill, hue_edge) = preset_hue(preset.hue);

        if cy + PRESET_CARD_HEIGHT >= body_top && cy <= body_bottom {
            let bg = if focused {
                LIFT.color()
            } else if active {
                RAISED.color()
            } else {
                SURFACE.color()
            };
            fill_rounded_rect(pixmap, PAD_X, cy, card_w, PRESET_CARD_HEIGHT, RADIUS, bg);

            // Full-height 4px left edge bar when focused (tab hue) or active (preset hue).
            if focused {
                fill_rounded_rect_corners(
                    pixmap,
                    PAD_X,
                    cy,
                    4.0,
                    PRESET_CARD_HEIGHT,
                    RADIUS,
                    0.0,
                    0.0,
                    RADIUS,
                    accent,
                );
            } else if active {
                fill_rounded_rect_corners(
                    pixmap,
                    PAD_X,
                    cy,
                    4.0,
                    PRESET_CARD_HEIGHT,
                    RADIUS,
                    0.0,
                    0.0,
                    RADIUS,
                    hue_edge,
                );
            }

            // Right: big tabular wattage/mode figure.
            let fig = preset
                .pl1
                .map_or_else(|| "AUTO".to_owned(), |w| format!("{w:.0} W"));
            let fig_w = fonts.measure_width(&fig, FontFace::MonoSemiBold, FONT_LG);
            let fig_right_x = PAD_X + card_w - 16.0;
            let fig_left_x = fig_right_x - fig_w;
            fonts.draw_text_right(
                pixmap,
                &fig,
                FontFace::MonoSemiBold,
                FONT_LG,
                fig_right_x,
                cy + 34.0,
                if active { accent } else { TEXT.color() },
            );
            let mode_s = title_case(preset.mode.as_deref().unwrap_or("balanced"));
            fonts.draw_text_right(
                pixmap,
                &mode_s,
                FontFace::UiRegular,
                FONT_SM,
                fig_right_x,
                cy + 58.0,
                if active { OK } else { QUIET },
            );

            // Left: crisp 8x8 hue mark + preset name at identical x across all cards.
            fill_rounded_rect(pixmap, PAD_X + 16.0, cy + 23.0, 8.0, 8.0, 2.0, hue_edge);
            let name_x = PAD_X + 32.0;
            let max_name_w = (fig_left_x - name_x - 12.0).max(80.0);
            let name_draw = fonts.truncate(&preset.name, FontFace::UiBold, FONT_LG, max_name_w);
            fonts.draw_text(
                pixmap,
                &name_draw,
                FontFace::UiBold,
                FONT_LG,
                name_x,
                cy + 34.0,
                TEXT,
            );

            // Compact tabular status pill on active preset card (FONT_SM = 13px).
            if active {
                let name_w = fonts.measure_width(&name_draw, FontFace::UiBold, FONT_LG);
                let pill_x = name_x + name_w + 10.0;
                let avail_pill_w = fig_left_x - 10.0 - pill_x;
                if avail_pill_w >= 44.0 {
                    let (pill_text, pill_fg) = if matched_proc.is_some() {
                        ("AUTO", OK.color())
                    } else {
                        ("ACTIVE", accent)
                    };
                    let pill_lbl = fonts.truncate(
                        pill_text,
                        FontFace::MonoSemiBold,
                        FONT_SM,
                        avail_pill_w - 12.0,
                    );
                    let pill_w =
                        fonts.measure_width(&pill_lbl, FontFace::MonoSemiBold, FONT_SM) + 12.0;
                    let pill_y = cy + 16.0;
                    fill_rounded_rect(pixmap, pill_x, pill_y, pill_w, 22.0, RADIUS, GROUND);
                    fonts.draw_text(
                        pixmap,
                        &pill_lbl,
                        FontFace::MonoSemiBold,
                        FONT_SM,
                        pill_x + 6.0,
                        pill_y + 16.0,
                        pill_fg,
                    );
                }
            }

            let rule = if preset.process_names.is_empty() {
                if preset.has_ac {
                    "Manual · AC + Battery".to_owned()
                } else {
                    "Manual · Battery".to_owned()
                }
            } else {
                preset.process_names.join(", ")
            };
            fonts.draw_text(
                pixmap,
                &fonts.truncate(&rule, FontFace::MonoRegular, FONT_SM, 224.0),
                FontFace::MonoRegular,
                FONT_SM,
                PAD_X + 16.0,
                cy + 58.0,
                QUIET,
            );

            layout.hits.push(HitRegion {
                x: PAD_X,
                y: cy,
                w: card_w,
                h: PRESET_CARD_HEIGHT,
                action: UiAction::SelectPreset(preset.key.clone()),
                focus_idx: Some(idx),
            });
        }
        layout.focus_targets.push(FocusTarget {
            primary: UiAction::SelectPreset(preset.key.clone()),
            left: None,
            right: Some(UiAction::OpenEditPreset(preset.key.clone())),
            content_y: cy + vm.scroll_y - body_top,
            h: PRESET_CARD_HEIGHT,
        });
        *y += PRESET_CARD_HEIGHT + 8.0;
    }

    *y += 12.0;
    draw_action_row(
        pixmap,
        fonts,
        vm,
        y,
        body_top,
        body_bottom,
        width,
        layout,
        "+ New Desktop Preset",
        accent,
        ACCENT_INK,
        UiAction::OpenNewPreset,
    );
    if effective != "default" {
        draw_value_row(
            pixmap,
            fonts,
            vm,
            y,
            body_top,
            body_bottom,
            width,
            layout,
            RowState::Enabled,
            "Edit Active Preset",
            "Rules / Name",
            UiAction::OpenEditPreset(effective.to_owned()),
        );
        draw_value_row(
            pixmap,
            fonts,
            vm,
            y,
            body_top,
            body_bottom,
            width,
            layout,
            RowState::Destructive,
            "Delete Active Preset",
            "Remove",
            UiAction::DeletePreset(effective.to_owned()),
        );
    }
}

#[allow(clippy::too_many_arguments)]
fn render_battery_tab(
    pixmap: &mut Pixmap,
    fonts: &Fonts,
    vm: &AppViewModel,
    y: &mut f32,
    body_top: f32,
    body_bottom: f32,
    width: f32,
    layout: &mut FrameLayout,
) {
    let b = &vm.state.battery;
    section_header(pixmap, fonts, "Charge Limit", y, body_top, body_bottom);
    let limit = b.saved_limit.or(b.limit).unwrap_or(80);
    if b.full_once_pending {
        draw_step_row(
            pixmap,
            fonts,
            vm,
            y,
            body_top,
            body_bottom,
            width,
            layout,
            RowState::Enabled,
            "Charge Limit",
            &format!("{limit}%"),
            UiAction::AdjustChargeLimit(-5),
            UiAction::AdjustChargeLimit(5),
        );
        draw_toggle_row(
            pixmap,
            fonts,
            vm,
            y,
            body_top,
            body_bottom,
            width,
            layout,
            RowState::Enabled,
            "Separate AC Profiles",
            vm.state.ac_profiles,
            UiAction::ToggleAcProfiles,
        );
        draw_action_row(
            pixmap,
            fonts,
            vm,
            y,
            body_top,
            body_bottom,
            width,
            layout,
            "Cancel Charge to 100% Once",
            BURST,
            ACCENT_INK,
            UiAction::CancelFullOnce,
        );
    } else {
        draw_step_row(
            pixmap,
            fonts,
            vm,
            y,
            body_top,
            body_bottom,
            width,
            layout,
            RowState::Enabled,
            "Charge Limit",
            &format!("{limit}%"),
            UiAction::AdjustChargeLimit(-5),
            UiAction::AdjustChargeLimit(5),
        );
        draw_value_row(
            pixmap,
            fonts,
            vm,
            y,
            body_top,
            body_bottom,
            width,
            layout,
            RowState::Enabled,
            "Charge to 100% Once",
            "Arm",
            UiAction::ChargeFullOnce,
        );
        draw_toggle_row(
            pixmap,
            fonts,
            vm,
            y,
            body_top,
            body_bottom,
            width,
            layout,
            RowState::Enabled,
            "Separate AC Profiles",
            vm.state.ac_profiles,
            UiAction::ToggleAcProfiles,
        );
    }
    *y += SECTION_BREAK_GAP;

    section_header(pixmap, fonts, "Live Telemetry", y, body_top, body_bottom);
    let rem = b.seconds_remaining.map_or_else(
        || "--".to_owned(),
        |s| format!("{}h {:02}m", s / 3600, (s % 3600) / 60),
    );
    let cells = [
        (
            "Level",
            b.capacity
                .map_or_else(|| "--".to_owned(), |c| format!("{c}%")),
        ),
        (
            "Status",
            b.status.clone().unwrap_or_else(|| "--".to_owned()),
        ),
        ("Remaining", rem),
        (
            "Power",
            b.watts
                .map_or_else(|| "--".to_owned(), |w| format!("{w:.1} W")),
        ),
        (
            "Voltage",
            b.voltage
                .map_or_else(|| "--".to_owned(), |v| format!("{v:.2} V")),
        ),
        (
            "Health",
            b.health_pct
                .map_or_else(|| "--".to_owned(), |h| format!("{h:.1}%")),
        ),
    ];
    draw_telemetry_grid(pixmap, fonts, y, body_top, body_bottom, width, &cells);
}

fn input_profile_label(key: &str) -> &'static str {
    match key {
        "mouse" => "Mouse & Keyboard",
        _ => "Gamepad",
    }
}

fn catalog_label<'a>(options: &'a [CatalogOption], id: &str, fallback: &'a str) -> &'a str {
    options
        .iter()
        .find(|o| o.id == id)
        .map_or(fallback, |o| o.label.as_str())
}

#[allow(clippy::too_many_arguments)]
fn render_controller_tab(
    pixmap: &mut Pixmap,
    fonts: &Fonts,
    vm: &AppViewModel,
    y: &mut f32,
    body_top: f32,
    body_bottom: f32,
    width: f32,
    layout: &mut FrameLayout,
    active_picker: &mut Option<ActivePicker>,
) {
    let c = &vm.state.controller;
    let dcp = &vm.state.desktop_controller_profiles;

    if dcp.available {
        section_header(
            pixmap,
            fonts,
            "Desktop Input Profile",
            y,
            body_top,
            body_bottom,
        );
        if dcp.steam_running {
            draw_value_row(
                pixmap,
                fonts,
                vm,
                y,
                body_top,
                body_bottom,
                width,
                layout,
                RowState::Locked,
                "Input Profile",
                "Steam Input",
                UiAction::SelectControllerProfile("default".to_owned()),
            );
            *y += SECTION_BREAK_GAP;
        } else {
            let eff_key = if !dcp.effective.is_empty() {
                dcp.effective.as_str()
            } else if !dcp.active.is_empty() {
                dcp.active.as_str()
            } else {
                dcp.profiles.first().map_or("default", |p| p.key.as_str())
            };
            let eff_profile = dcp
                .profiles
                .iter()
                .find(|p| p.key == eff_key)
                .or_else(|| dcp.profiles.first());

            let profile_name = eff_profile.map_or(eff_key, |p| p.name.as_str());
            let profile_display = if dcp.auto_matched.is_some() {
                format!("{profile_name} (auto)")
            } else {
                profile_name.to_owned()
            };
            let profile_options: Vec<(String, bool, UiAction)> = dcp
                .profiles
                .iter()
                .map(|p| {
                    (
                        p.name.clone(),
                        p.key == eff_key,
                        UiAction::SelectControllerProfile(p.key.clone()),
                    )
                })
                .collect();
            draw_picker_row(
                pixmap,
                fonts,
                vm,
                y,
                body_top,
                body_bottom,
                width,
                layout,
                RowState::Enabled,
                "Input Profile",
                &profile_display,
                PickerKind::ControllerProfile,
                profile_options,
                active_picker,
            );

            let apps_label = eff_profile
                .filter(|p| !p.process_names.is_empty())
                .map_or_else(|| "Manual".to_owned(), |p| p.process_names.join(", "));
            draw_value_row(
                pixmap,
                fonts,
                vm,
                y,
                body_top,
                body_bottom,
                width,
                layout,
                RowState::Enabled,
                "Edit Name & Apps",
                &apps_label,
                UiAction::OpenEditControllerProfile(eff_key.to_owned()),
            );
            draw_value_row(
                pixmap,
                fonts,
                vm,
                y,
                body_top,
                body_bottom,
                width,
                layout,
                RowState::Enabled,
                "New Profile",
                "Clone",
                UiAction::OpenNewControllerProfile,
            );
            draw_value_row(
                pixmap,
                fonts,
                vm,
                y,
                body_top,
                body_bottom,
                width,
                layout,
                RowState::Enabled,
                "Reset Mappings",
                "Defaults",
                UiAction::ResetControllerProfile(eff_key.to_owned()),
            );
            if eff_profile.is_some_and(|p| !p.builtin) {
                draw_value_row(
                    pixmap,
                    fonts,
                    vm,
                    y,
                    body_top,
                    body_bottom,
                    width,
                    layout,
                    RowState::Destructive,
                    "Delete Profile",
                    "Remove",
                    UiAction::DeleteControllerProfile(eff_key.to_owned()),
                );
            }
            *y += SECTION_BREAK_GAP;

            if let Some(prof) = eff_profile {
                section_header(pixmap, fonts, "Sticks & D-Pad", y, body_top, body_bottom);
                let ls_opts: Vec<(String, bool, UiAction)> = dcp
                    .left_stick_options
                    .iter()
                    .map(|o| {
                        (
                            o.label.clone(),
                            prof.left_stick == o.id,
                            UiAction::SetControllerMapping {
                                profile_key: prof.key.clone(),
                                slot: "left_stick".to_owned(),
                                value: o.id.clone(),
                            },
                        )
                    })
                    .collect();
                draw_picker_row(
                    pixmap,
                    fonts,
                    vm,
                    y,
                    body_top,
                    body_bottom,
                    width,
                    layout,
                    RowState::Enabled,
                    "Left Stick",
                    catalog_label(&dcp.left_stick_options, &prof.left_stick, "Gamepad"),
                    PickerKind::LeftStickMode,
                    ls_opts,
                    active_picker,
                );
                let rs_opts: Vec<(String, bool, UiAction)> = dcp
                    .right_stick_options
                    .iter()
                    .map(|o| {
                        (
                            o.label.clone(),
                            prof.right_stick == o.id,
                            UiAction::SetControllerMapping {
                                profile_key: prof.key.clone(),
                                slot: "right_stick".to_owned(),
                                value: o.id.clone(),
                            },
                        )
                    })
                    .collect();
                draw_picker_row(
                    pixmap,
                    fonts,
                    vm,
                    y,
                    body_top,
                    body_bottom,
                    width,
                    layout,
                    RowState::Enabled,
                    "Right Stick",
                    catalog_label(&dcp.right_stick_options, &prof.right_stick, "Gamepad"),
                    PickerKind::RightStickMode,
                    rs_opts,
                    active_picker,
                );
                let dpad_opts: Vec<(String, bool, UiAction)> = dcp
                    .dpad_options
                    .iter()
                    .map(|o| {
                        (
                            o.label.clone(),
                            prof.dpad == o.id,
                            UiAction::SetControllerMapping {
                                profile_key: prof.key.clone(),
                                slot: "dpad".to_owned(),
                                value: o.id.clone(),
                            },
                        )
                    })
                    .collect();
                draw_picker_row(
                    pixmap,
                    fonts,
                    vm,
                    y,
                    body_top,
                    body_bottom,
                    width,
                    layout,
                    RowState::Enabled,
                    "D-Pad",
                    catalog_label(&dcp.dpad_options, &prof.dpad, "Gamepad"),
                    PickerKind::DpadMode,
                    dpad_opts,
                    active_picker,
                );
                if prof.left_stick == "mouse" || prof.right_stick == "mouse" {
                    let sens = prof.mouse_sensitivity.clamp(200, 2400);
                    let sens_label = if vm
                        .pending_mouse_sens
                        .as_ref()
                        .is_some_and(|(k, _, _)| k == &prof.key)
                    {
                        format!("{sens} px/s ...")
                    } else {
                        format!("{sens} px/s")
                    };
                    let prof_key = prof.key.clone();
                    draw_slider_row(
                        pixmap,
                        fonts,
                        vm,
                        y,
                        body_top,
                        body_bottom,
                        width,
                        layout,
                        RowState::Enabled,
                        "Mouse Sensitivity",
                        &sens_label,
                        sens,
                        200,
                        2400,
                        50,
                        move |next| UiAction::SetControllerMapping {
                            profile_key: prof_key.clone(),
                            slot: "mouse_sensitivity".to_owned(),
                            value: next.to_string(),
                        },
                    );
                }
                *y += SECTION_BREAK_GAP;

                section_header(pixmap, fonts, "Button Remaps", y, body_top, body_bottom);
                for slot in &dcp.button_slots {
                    let cur_action = prof.buttons.get(&slot.id).map_or("default", String::as_str);
                    let cur_label = format_controller_action_label(&dcp.action_options, cur_action);
                    draw_value_row(
                        pixmap,
                        fonts,
                        vm,
                        y,
                        body_top,
                        body_bottom,
                        width,
                        layout,
                        RowState::Enabled,
                        &slot.label,
                        &cur_label,
                        UiAction::OpenButtonRemap {
                            profile_key: prof.key.clone(),
                            slot_id: slot.id.clone(),
                            slot_label: slot.label.clone(),
                        },
                    );
                }
                *y += SECTION_BREAK_GAP;
            }
        }
    }

    section_header(pixmap, fonts, "Haptics", y, body_top, body_bottom);
    let rumble = c
        .rumble_profile
        .as_ref()
        .or(c.rumble.as_ref())
        .map_or(c.rumble_default, |r| r.left);
    draw_step_row(
        pixmap,
        fonts,
        vm,
        y,
        body_top,
        body_bottom,
        width,
        layout,
        RowState::Enabled,
        "Rumble Strength",
        &format!("{rumble}%"),
        UiAction::AdjustRumble(-5),
        UiAction::AdjustRumble(5),
    );
    *y += SECTION_BREAK_GAP;

    section_header(
        pixmap,
        fonts,
        if dcp.available {
            "Emulation Target"
        } else {
            "Back Buttons & Target"
        },
        y,
        body_top,
        body_bottom,
    );
    if !dcp.available {
        let m1 = c
            .buttons_saved
            .get("m1")
            .and_then(|v| v.as_deref())
            .unwrap_or("none");
        let m2 = c
            .buttons_saved
            .get("m2")
            .and_then(|v| v.as_deref())
            .unwrap_or("none");
        let btn_options_m1: Vec<(String, bool, UiAction)> = c
            .options
            .iter()
            .map(|opt| {
                (
                    title_case(opt),
                    m1 == opt.as_str(),
                    UiAction::SelectButton("m1".into(), Some(opt.clone())),
                )
            })
            .collect();
        let btn_options_m2: Vec<(String, bool, UiAction)> = c
            .options
            .iter()
            .map(|opt| {
                (
                    title_case(opt),
                    m2 == opt.as_str(),
                    UiAction::SelectButton("m2".into(), Some(opt.clone())),
                )
            })
            .collect();
        draw_picker_row(
            pixmap,
            fonts,
            vm,
            y,
            body_top,
            body_bottom,
            width,
            layout,
            RowState::Enabled,
            "Back Button M1",
            &title_case(m1),
            PickerKind::ButtonM1,
            btn_options_m1,
            active_picker,
        );
        draw_picker_row(
            pixmap,
            fonts,
            vm,
            y,
            body_top,
            body_bottom,
            width,
            layout,
            RowState::Enabled,
            "Back Button M2",
            &title_case(m2),
            PickerKind::ButtonM2,
            btn_options_m2,
            active_picker,
        );
        if c.input_profile.available {
            if c.input_profile.steam_running {
                draw_value_row(
                    pixmap,
                    fonts,
                    vm,
                    y,
                    body_top,
                    body_bottom,
                    width,
                    layout,
                    RowState::Locked,
                    "Input Profile",
                    "Steam Input",
                    UiAction::SelectInputProfile("gamepad".to_owned()),
                );
            } else {
                let cur_key = c.input_profile.current.as_deref().unwrap_or("gamepad");
                let cur_label = input_profile_label(cur_key);
                let profile_options: Vec<(String, bool, UiAction)> = c
                    .input_profile
                    .profiles
                    .iter()
                    .map(|p| {
                        (
                            input_profile_label(p).to_owned(),
                            cur_key == p.as_str(),
                            UiAction::SelectInputProfile(p.clone()),
                        )
                    })
                    .collect();
                draw_picker_row(
                    pixmap,
                    fonts,
                    vm,
                    y,
                    body_top,
                    body_bottom,
                    width,
                    layout,
                    RowState::Enabled,
                    "Input Profile",
                    cur_label,
                    PickerKind::InputProfile,
                    profile_options,
                    active_picker,
                );
            }
        }
    }
    let emu = c
        .emulation
        .saved
        .as_deref()
        .or(c.emulation.current.as_deref())
        .unwrap_or("unavailable");
    let emu_options: Vec<(String, bool, UiAction)> = c
        .emulation
        .targets
        .iter()
        .map(|t| {
            (
                t.clone(),
                emu == t.as_str(),
                UiAction::SelectEmulation(t.clone()),
            )
        })
        .collect();
    draw_picker_row(
        pixmap,
        fonts,
        vm,
        y,
        body_top,
        body_bottom,
        width,
        layout,
        RowState::Enabled,
        "Emulation Target",
        emu,
        PickerKind::Emulation,
        emu_options,
        active_picker,
    );
    *y += SECTION_BREAK_GAP;

    section_header(pixmap, fonts, "Stick Lighting", y, body_top, body_bottom);
    let rgb = vm
        .state
        .rgb
        .saved
        .as_ref()
        .or(vm.state.rgb.current.as_ref());
    draw_toggle_row(
        pixmap,
        fonts,
        vm,
        y,
        body_top,
        body_bottom,
        width,
        layout,
        RowState::Enabled,
        "Manage RGB in A8Power",
        vm.state.rgb.control,
        UiAction::ToggleRgbControl,
    );
    draw_toggle_row(
        pixmap,
        fonts,
        vm,
        y,
        body_top,
        body_bottom,
        width,
        layout,
        RowState::Enabled,
        "Ring & Stick LEDs",
        rgb.and_then(|r| r.enabled).unwrap_or(false),
        UiAction::ToggleRgb,
    );
    let rgb_mode = vm.state.rgb.mode.as_deref().unwrap_or("static");
    let rgb_mode_options: Vec<(String, bool, UiAction)> = ["static", "battery", "power"]
        .into_iter()
        .map(|m| {
            (
                title_case(m),
                rgb_mode == m,
                UiAction::SelectRgbMode(m.to_owned()),
            )
        })
        .collect();
    draw_picker_row(
        pixmap,
        fonts,
        vm,
        y,
        body_top,
        body_bottom,
        width,
        layout,
        RowState::Enabled,
        "Color Mode",
        &title_case(rgb_mode),
        PickerKind::RgbMode,
        rgb_mode_options,
        active_picker,
    );
    let rgb_effect = rgb.and_then(|r| r.effect.as_deref()).unwrap_or("solid");
    let rgb_effect_options: Vec<(String, bool, UiAction)> = vm
        .state
        .rgb
        .effects
        .iter()
        .map(|eff| {
            (
                title_case(eff),
                rgb_effect == eff.as_str(),
                UiAction::SelectRgbEffect(eff.clone()),
            )
        })
        .collect();
    draw_picker_row(
        pixmap,
        fonts,
        vm,
        y,
        body_top,
        body_bottom,
        width,
        layout,
        RowState::Enabled,
        "Effect",
        &title_case(rgb_effect),
        PickerKind::RgbEffect,
        rgb_effect_options,
        active_picker,
    );
    draw_step_row(
        pixmap,
        fonts,
        vm,
        y,
        body_top,
        body_bottom,
        width,
        layout,
        RowState::Enabled,
        "Brightness",
        &format!("{}%", rgb.and_then(|r| r.brightness).unwrap_or(0)),
        UiAction::AdjustRgbBrightness(-10),
        UiAction::AdjustRgbBrightness(10),
    );
    draw_toggle_row(
        pixmap,
        fonts,
        vm,
        y,
        body_top,
        body_bottom,
        width,
        layout,
        RowState::Enabled,
        "Smooth Color Blend",
        vm.state.rgb.blend,
        UiAction::ToggleRgbBlend,
    );
}

#[allow(clippy::too_many_arguments)]
fn render_system_tab(
    pixmap: &mut Pixmap,
    fonts: &Fonts,
    vm: &AppViewModel,
    y: &mut f32,
    body_top: f32,
    body_bottom: f32,
    width: f32,
    layout: &mut FrameLayout,
    active_picker: &mut Option<ActivePicker>,
) {
    let accent = tab_hue(vm.tab);
    section_header(
        pixmap,
        fonts,
        "Display & Scheduler",
        y,
        body_top,
        body_bottom,
    );
    let abm_saved = vm.state.abm.saved.or(vm.state.abm.current);
    let abm_label = abm_saved.map_or_else(|| "Auto".to_owned(), |lvl| format!("Level {lvl}"));
    let mut abm_options = Vec::with_capacity(6);
    abm_options.push((
        "Auto".to_owned(),
        abm_saved.is_none(),
        UiAction::SelectAbm(None),
    ));
    for lvl in 0..=4 {
        abm_options.push((
            format!("Level {lvl}"),
            abm_saved == Some(lvl),
            UiAction::SelectAbm(Some(lvl)),
        ));
    }
    draw_picker_row(
        pixmap,
        fonts,
        vm,
        y,
        body_top,
        body_bottom,
        width,
        layout,
        RowState::Enabled,
        "Panel ABM Level",
        &abm_label,
        PickerKind::Abm,
        abm_options,
        active_picker,
    );
    draw_toggle_row(
        pixmap,
        fonts,
        vm,
        y,
        body_top,
        body_bottom,
        width,
        layout,
        RowState::Enabled,
        "VRR Boot Entry (30–120 Hz)",
        vm.state.vrr.boot_enabled || vm.state.vrr.installed,
        UiAction::ToggleVrrBoot,
    );
    let scx_cur = vm.state.scx.current.as_deref();
    let mut scx_options = Vec::with_capacity(vm.state.scx.schedulers.len() + 1);
    scx_options.push((
        "disabled".to_owned(),
        scx_cur.is_none(),
        UiAction::SelectScxScheduler(None),
    ));
    for sched in &vm.state.scx.schedulers {
        scx_options.push((
            sched.clone(),
            scx_cur == Some(sched.as_str()),
            UiAction::SelectScxScheduler(Some(sched.clone())),
        ));
    }
    draw_picker_row(
        pixmap,
        fonts,
        vm,
        y,
        body_top,
        body_bottom,
        width,
        layout,
        RowState::Enabled,
        "sched_ext Scheduler",
        scx_cur.unwrap_or("disabled"),
        PickerKind::ScxScheduler,
        scx_options,
        active_picker,
    );
    let scx_mode = vm.state.scx.mode.as_deref().unwrap_or("auto");
    let scx_mode_options: Vec<(String, bool, UiAction)> = vm
        .state
        .scx
        .modes
        .iter()
        .map(|m| {
            (
                m.clone(),
                scx_mode == m.as_str(),
                UiAction::SelectScxMode(m.clone()),
            )
        })
        .collect();
    draw_picker_row(
        pixmap,
        fonts,
        vm,
        y,
        body_top,
        body_bottom,
        width,
        layout,
        RowState::Enabled,
        "sched_ext Mode",
        scx_mode,
        PickerKind::ScxMode,
        scx_mode_options,
        active_picker,
    );
    *y += SECTION_BREAK_GAP;

    section_header(pixmap, fonts, "TDP Backend", y, body_top, body_bottom);
    let backend = vm.state.backend.name.as_deref().unwrap_or("firmware");
    let ryz = &vm.state.backend.ryzenadj;
    draw_static_kv_row(
        pixmap,
        fonts,
        y,
        body_top,
        body_bottom,
        width,
        "Active Backend",
        &title_case(backend),
        false,
    );
    if ryz.installed {
        draw_value_row(
            pixmap,
            fonts,
            vm,
            y,
            body_top,
            body_bottom,
            width,
            layout,
            RowState::Destructive,
            &format!("ryzenadj {}", ryz.version.as_deref().unwrap_or("installed")),
            "Remove",
            UiAction::RemoveRyzenadj,
        );
    } else {
        draw_value_row(
            pixmap,
            fonts,
            vm,
            y,
            body_top,
            body_bottom,
            width,
            layout,
            RowState::Enabled,
            "ryzenadj",
            "Install",
            UiAction::InstallRyzenadj,
        );
    }
    *y += SECTION_BREAK_GAP;

    section_header(pixmap, fonts, "Updates", y, body_top, body_bottom);
    let targets = if vm.state.update.targets.is_empty() {
        "desktop".to_owned()
    } else {
        vm.state.update.targets.join(" + ")
    };
    let ver_label = if vm.state.update.version_drift {
        format!("{} (drift)", vm.state.update.current)
    } else {
        vm.state.update.current.clone()
    };
    draw_static_kv_row(
        pixmap,
        fonts,
        y,
        body_top,
        body_bottom,
        width,
        "Installed",
        &ver_label,
        vm.state.update.version_drift,
    );
    draw_static_kv_row(
        pixmap,
        fonts,
        y,
        body_top,
        body_bottom,
        width,
        "Targets",
        &targets,
        false,
    );
    draw_toggle_row(
        pixmap,
        fonts,
        vm,
        y,
        body_top,
        body_bottom,
        width,
        layout,
        RowState::Enabled,
        "Auto-Check Updates",
        vm.state.update.check_updates,
        UiAction::ToggleCheckUpdates,
    );
    let check_meta = vm
        .state
        .update
        .latest
        .as_deref()
        .map_or_else(|| "Check Now".to_owned(), |v| format!("Latest {v}"));
    draw_value_row(
        pixmap,
        fonts,
        vm,
        y,
        body_top,
        body_bottom,
        width,
        layout,
        RowState::Enabled,
        "Check for Updates",
        &check_meta,
        UiAction::CheckUpdate,
    );
    if vm.state.update.available || vm.state.update.version_drift {
        draw_action_row(
            pixmap,
            fonts,
            vm,
            y,
            body_top,
            body_bottom,
            width,
            layout,
            &format!(
                "Update All ({})",
                vm.state.update.latest.as_deref().unwrap_or("sync")
            ),
            accent,
            ACCENT_INK,
            UiAction::ApplyUpdate,
        );
    }
}

fn section_header(
    pixmap: &mut Pixmap,
    fonts: &Fonts,
    title: &str,
    y: &mut f32,
    body_top: f32,
    body_bottom: f32,
) {
    if *y + SECTION_HEADER_HEIGHT >= body_top && *y <= body_bottom {
        fonts.draw_text(
            pixmap,
            title,
            FontFace::UiSemiBold,
            FONT_MD,
            PAD_X,
            *y + 13.0,
            QUIET,
        );
    }
    *y += SECTION_HEADER_HEIGHT;
}

/// Draws an inset focus ring inside a filled accent button without slicing its silhouette.
fn draw_filled_button_focus(pixmap: &mut Pixmap, x: f32, y: f32, w: f32, h: f32) {
    let inset = 2.5;
    stroke_rounded_rect(
        pixmap,
        x + inset,
        y + inset,
        w - inset * 2.0,
        h - inset * 2.0,
        (RADIUS - 1.5).max(1.0),
        1.5,
        ACCENT_INK,
    );
}

fn row_x_and_w(vm: &AppViewModel, width: f32) -> (f32, f32) {
    let inset = if vm.has_modal() { 12.0 } else { 0.0 };
    let rx = PAD_X + inset;
    let rw = width - (PAD_X + inset) * 2.0;
    (rx, rw)
}

fn row_content_y(vm: &AppViewModel, ry: f32, body_top: f32) -> f32 {
    if vm.has_modal() {
        ry - body_top
    } else {
        ry + vm.scroll_y - body_top
    }
}

#[allow(clippy::too_many_arguments)]
fn draw_row_shell_at(
    pixmap: &mut Pixmap,
    rx: f32,
    ry: f32,
    rw: f32,
    rh: f32,
    bg: Color,
    focused: bool,
    bar_color: Color,
) {
    fill_rounded_rect(pixmap, rx, ry, rw, rh, RADIUS, bg);
    if focused {
        fill_rounded_rect_corners(pixmap, rx, ry, 4.0, rh, RADIUS, 0.0, 0.0, RADIUS, bar_color);
    }
}

fn draw_row_shell(
    pixmap: &mut Pixmap,
    ry: f32,
    rw: f32,
    rh: f32,
    bg: Color,
    focused: bool,
    bar_color: Color,
) {
    draw_row_shell_at(pixmap, PAD_X, ry, rw, rh, bg, focused, bar_color);
}

#[allow(clippy::too_many_arguments)]
fn draw_picker_row(
    pixmap: &mut Pixmap,
    fonts: &Fonts,
    vm: &AppViewModel,
    y: &mut f32,
    body_top: f32,
    body_bottom: f32,
    width: f32,
    layout: &mut FrameLayout,
    state: RowState,
    label: &str,
    value: &str,
    kind: PickerKind,
    options: Vec<(String, bool, UiAction)>,
    active_picker: &mut Option<ActivePicker>,
) {
    if vm.expanded_picker.as_ref() == Some(&kind) && !options.is_empty() {
        *active_picker = Some(ActivePicker {
            kind: kind.clone(),
            title: label.to_owned(),
            options,
        });
    }

    let idx = layout.focus_targets.len();
    let focused = !layout.suppress_focus && vm.focused == idx;
    let ry = *y;
    let (rx, rw) = row_x_and_w(vm, width);
    let locked = state.is_locked();
    let accent = tab_hue(vm.tab);

    if ry + ROW_HEIGHT >= body_top && ry <= body_bottom {
        let bg = if focused {
            if locked {
                RAISED.color()
            } else {
                LIFT.color()
            }
        } else if vm.has_modal() {
            RAISED.color()
        } else {
            SURFACE.color()
        };
        draw_row_shell_at(
            pixmap,
            rx,
            ry,
            rw,
            ROW_HEIGHT,
            bg,
            focused,
            if locked { QUIET.color() } else { accent },
        );
        fonts.draw_text(
            pixmap,
            &fonts.truncate(label, FontFace::UiRegular, FONT_MD, 200.0),
            FontFace::UiRegular,
            FONT_MD,
            rx + 14.0,
            ry + 28.0,
            if locked { QUIET } else { TEXT },
        );
        let val_color = if locked {
            QUIET.color()
        } else if focused {
            accent
        } else {
            QUIET.color()
        };
        fonts.draw_text_right(
            pixmap,
            &fonts.truncate(value, FontFace::MonoSemiBold, FONT_SM, 144.0),
            FontFace::MonoSemiBold,
            FONT_SM,
            rx + rw - 28.0,
            ry + 27.0,
            val_color,
        );
        draw_chevron_down(pixmap, rx + rw - 16.0, ry + ROW_HEIGHT * 0.5, val_color);
        layout.hits.push(HitRegion {
            x: rx,
            y: ry,
            w: rw,
            h: ROW_HEIGHT,
            action: UiAction::TogglePicker(kind.clone()),
            focus_idx: Some(idx),
        });
    }
    layout.focus_targets.push(FocusTarget {
        primary: UiAction::TogglePicker(kind),
        left: None,
        right: None,
        content_y: row_content_y(vm, ry, body_top),
        h: ROW_HEIGHT,
    });
    *y += ROW_HEIGHT + ROW_GAP;
}

#[allow(clippy::too_many_arguments)]
fn draw_value_row(
    pixmap: &mut Pixmap,
    fonts: &Fonts,
    vm: &AppViewModel,
    y: &mut f32,
    body_top: f32,
    body_bottom: f32,
    width: f32,
    layout: &mut FrameLayout,
    state: RowState,
    label: &str,
    value: &str,
    action: UiAction,
) {
    let idx = layout.focus_targets.len();
    let focused = !layout.suppress_focus && vm.focused == idx;
    let ry = *y;
    let (rx, rw) = row_x_and_w(vm, width);
    let locked = state.is_locked();
    let destructive = state.is_destructive();
    let accent = tab_hue(vm.tab);

    if ry + ROW_HEIGHT >= body_top && ry <= body_bottom {
        let bg = if focused {
            if locked {
                RAISED.color()
            } else {
                LIFT.color()
            }
        } else if vm.has_modal() {
            RAISED.color()
        } else {
            SURFACE.color()
        };
        draw_row_shell_at(
            pixmap,
            rx,
            ry,
            rw,
            ROW_HEIGHT,
            bg,
            focused,
            if locked {
                QUIET.color()
            } else if destructive {
                DESTRUCTIVE.color()
            } else {
                accent
            },
        );
        fonts.draw_text(
            pixmap,
            &fonts.truncate(label, FontFace::UiRegular, FONT_MD, 212.0),
            FontFace::UiRegular,
            FONT_MD,
            rx + 14.0,
            ry + 28.0,
            if locked { QUIET } else { TEXT },
        );
        fonts.draw_text_right(
            pixmap,
            &fonts.truncate(value, FontFace::MonoSemiBold, FONT_SM, 152.0),
            FontFace::MonoSemiBold,
            FONT_SM,
            rx + rw - 14.0,
            ry + 27.0,
            if locked {
                QUIET.color()
            } else if destructive {
                DESTRUCTIVE.color()
            } else if focused {
                accent
            } else {
                QUIET.color()
            },
        );
        layout.hits.push(HitRegion {
            x: rx,
            y: ry,
            w: rw,
            h: ROW_HEIGHT,
            action: action.clone(),
            focus_idx: Some(idx),
        });
    }
    layout.focus_targets.push(FocusTarget {
        primary: action,
        left: None,
        right: None,
        content_y: row_content_y(vm, ry, body_top),
        h: ROW_HEIGHT,
    });
    *y += ROW_HEIGHT + ROW_GAP;
}

#[allow(clippy::too_many_arguments)]
fn draw_step_row(
    pixmap: &mut Pixmap,
    fonts: &Fonts,
    vm: &AppViewModel,
    y: &mut f32,
    body_top: f32,
    body_bottom: f32,
    width: f32,
    layout: &mut FrameLayout,
    state: RowState,
    label: &str,
    value: &str,
    dec: UiAction,
    inc: UiAction,
) {
    let idx = layout.focus_targets.len();
    let focused = !layout.suppress_focus && vm.focused == idx;
    let ry = *y;
    let rw = width - PAD_X * 2.0;
    let locked = state.is_locked();
    let accent = tab_hue(vm.tab);

    if ry + ROW_HEIGHT >= body_top && ry <= body_bottom {
        let bg = if focused {
            if locked {
                RAISED.color()
            } else {
                LIFT.color()
            }
        } else {
            SURFACE.color()
        };
        draw_row_shell(
            pixmap,
            ry,
            rw,
            ROW_HEIGHT,
            bg,
            focused,
            if locked { QUIET.color() } else { accent },
        );
        fonts.draw_text(
            pixmap,
            &fonts.truncate(label, FontFace::UiRegular, FONT_MD, 180.0),
            FontFace::UiRegular,
            FONT_MD,
            PAD_X + 14.0,
            ry + 28.0,
            if locked { QUIET } else { TEXT },
        );

        let btn_w = 28.0;
        let btn_h = 28.0;
        let btn_y = ry + (ROW_HEIGHT - btn_h) * 0.5;
        let plus_x = PAD_X + rw - 12.0 - btn_w;
        let minus_x = plus_x - 108.0;
        let btn_bg = if locked {
            DISABLED_BG
        } else if focused {
            SURFACE
        } else {
            RAISED
        };
        let btn_fg = if locked { DISABLED_TEXT } else { TEXT };

        fill_rounded_rect(pixmap, minus_x, btn_y, btn_w, btn_h, RADIUS, btn_bg);
        fonts.draw_text_centered(
            pixmap,
            "-",
            FontFace::MonoSemiBold,
            FONT_MD,
            minus_x + btn_w * 0.5,
            btn_y + 19.0,
            btn_fg,
        );
        fonts.draw_text_centered(
            pixmap,
            value,
            FontFace::MonoSemiBold,
            FONT_SM,
            minus_x + btn_w + 40.0,
            ry + 27.0,
            if locked {
                QUIET.color()
            } else if focused {
                accent
            } else {
                TEXT.color()
            },
        );
        fill_rounded_rect(pixmap, plus_x, btn_y, btn_w, btn_h, RADIUS, btn_bg);
        fonts.draw_text_centered(
            pixmap,
            "+",
            FontFace::MonoSemiBold,
            FONT_MD,
            plus_x + btn_w * 0.5,
            btn_y + 19.0,
            btn_fg,
        );

        layout.hits.push(HitRegion {
            x: minus_x,
            y: ry,
            w: btn_w + 8.0,
            h: ROW_HEIGHT,
            action: dec.clone(),
            focus_idx: Some(idx),
        });
        layout.hits.push(HitRegion {
            x: plus_x - 8.0,
            y: ry,
            w: btn_w + 8.0,
            h: ROW_HEIGHT,
            action: inc.clone(),
            focus_idx: Some(idx),
        });
    }
    layout.focus_targets.push(FocusTarget {
        primary: inc.clone(),
        left: Some(dec),
        right: Some(inc),
        content_y: ry + vm.scroll_y - body_top,
        h: ROW_HEIGHT,
    });
    *y += ROW_HEIGHT + ROW_GAP;
}

#[allow(clippy::too_many_arguments)]
fn draw_slider_row<F>(
    pixmap: &mut Pixmap,
    fonts: &Fonts,
    vm: &AppViewModel,
    y: &mut f32,
    body_top: f32,
    body_bottom: f32,
    width: f32,
    layout: &mut FrameLayout,
    state: RowState,
    label: &str,
    value_label: &str,
    value: i32,
    min: i32,
    max: i32,
    step: i32,
    on_change: F,
) where
    F: Fn(i32) -> UiAction,
{
    let idx = layout.focus_targets.len();
    let focused = !layout.suppress_focus && vm.focused == idx;
    let ry = *y;
    let rw = width - PAD_X * 2.0;
    let rh = 56.0;
    let locked = state.is_locked();
    let accent = tab_hue(vm.tab);
    let clamped = value.clamp(min, max);
    let span = (max - min).max(1) as f32;
    let ratio = ((clamped - min) as f32 / span).clamp(0.0, 1.0);
    let dec = on_change((clamped - step).clamp(min, max));
    let inc = on_change((clamped + step).clamp(min, max));

    if ry + rh >= body_top && ry <= body_bottom {
        let bg = if focused {
            if locked {
                RAISED.color()
            } else {
                LIFT.color()
            }
        } else {
            SURFACE.color()
        };
        draw_row_shell(
            pixmap,
            ry,
            rw,
            rh,
            bg,
            focused,
            if locked { QUIET.color() } else { accent },
        );
        fonts.draw_text(
            pixmap,
            &fonts.truncate(label, FontFace::UiRegular, FONT_MD, 190.0),
            FontFace::UiRegular,
            FONT_MD,
            PAD_X + 14.0,
            ry + 22.0,
            if locked { QUIET } else { TEXT },
        );
        fonts.draw_text_right(
            pixmap,
            value_label,
            FontFace::MonoSemiBold,
            FONT_SM,
            PAD_X + rw - 14.0,
            ry + 22.0,
            if locked {
                QUIET.color()
            } else if focused {
                accent
            } else {
                TEXT.color()
            },
        );

        let track_x = PAD_X + 14.0;
        let track_w = rw - 28.0;
        let track_h = 6.0;
        let track_y = ry + 36.0;
        fill_rounded_rect(pixmap, track_x, track_y, track_w, track_h, 3.0, RAISED);

        let fill_w = (track_w * ratio).max(0.0);
        if fill_w > 0.0 {
            fill_rounded_rect(
                pixmap,
                track_x,
                track_y,
                fill_w,
                track_h,
                3.0,
                if locked { QUIET.color() } else { accent },
            );
        }

        let thumb_w = 12.0;
        let thumb_h = 14.0;
        let thumb_x = (track_x + fill_w - thumb_w * 0.5)
            .clamp(track_x, (track_x + track_w - thumb_w).max(track_x));
        let thumb_y = track_y + (track_h - thumb_h) * 0.5;
        fill_rounded_rect(
            pixmap,
            thumb_x,
            thumb_y,
            thumb_w,
            thumb_h,
            3.0,
            if locked {
                DISABLED_TEXT.color()
            } else {
                TEXT.color()
            },
        );

        if !locked {
            let steps = ((max - min) / step).max(1);
            let seg_w = track_w / (steps + 1) as f32;
            for i in 0..=steps {
                let target_val = (min + i * step).clamp(min, max);
                layout.hits.push(HitRegion {
                    x: track_x + i as f32 * seg_w,
                    y: ry + 26.0,
                    w: seg_w,
                    h: rh - 26.0,
                    action: on_change(target_val),
                    focus_idx: Some(idx),
                });
            }
        }
    }
    layout.focus_targets.push(FocusTarget {
        primary: inc.clone(),
        left: Some(dec),
        right: Some(inc),
        content_y: ry + vm.scroll_y - body_top,
        h: rh,
    });
    *y += rh + ROW_GAP;
}

#[allow(clippy::too_many_arguments)]
fn draw_toggle_row(
    pixmap: &mut Pixmap,
    fonts: &Fonts,
    vm: &AppViewModel,
    y: &mut f32,
    body_top: f32,
    body_bottom: f32,
    width: f32,
    layout: &mut FrameLayout,
    state: RowState,
    label: &str,
    on: bool,
    action: UiAction,
) {
    let idx = layout.focus_targets.len();
    let focused = !layout.suppress_focus && vm.focused == idx;
    let ry = *y;
    let (rx, rw) = row_x_and_w(vm, width);
    let locked = state.is_locked();
    let accent = tab_hue(vm.tab);

    if ry + ROW_HEIGHT >= body_top && ry <= body_bottom {
        let bg = if focused {
            if locked {
                RAISED.color()
            } else {
                LIFT.color()
            }
        } else if vm.has_modal() {
            RAISED.color()
        } else {
            SURFACE.color()
        };
        draw_row_shell_at(
            pixmap,
            rx,
            ry,
            rw,
            ROW_HEIGHT,
            bg,
            focused,
            if locked { QUIET.color() } else { accent },
        );
        fonts.draw_text(
            pixmap,
            &fonts.truncate(label, FontFace::UiRegular, FONT_MD, 276.0),
            FontFace::UiRegular,
            FONT_MD,
            rx + 14.0,
            ry + 28.0,
            if locked { QUIET } else { TEXT },
        );

        let pill_w = 40.0;
        let pill_h = 22.0;
        let px = rx + rw - 14.0 - pill_w;
        let py = ry + (ROW_HEIGHT - pill_h) * 0.5;
        let pill_bg = if locked {
            if on {
                LIFT.color()
            } else {
                DISABLED_BG.color()
            }
        } else if on {
            accent
        } else if focused {
            SURFACE.color()
        } else {
            RAISED.color()
        };
        let knob_fg = if locked {
            DISABLED_TEXT
        } else if on {
            ACCENT_INK
        } else {
            QUIET
        };
        fill_rounded_rect(pixmap, px, py, pill_w, pill_h, RADIUS, pill_bg);
        let knob_x = if on { px + pill_w - 18.0 } else { px + 4.0 };
        fill_rounded_rect(pixmap, knob_x, py + 4.0, 14.0, 14.0, 2.0, knob_fg);

        layout.hits.push(HitRegion {
            x: rx,
            y: ry,
            w: rw,
            h: ROW_HEIGHT,
            action: action.clone(),
            focus_idx: Some(idx),
        });
    }
    layout.focus_targets.push(FocusTarget {
        primary: action.clone(),
        left: Some(action.clone()),
        right: Some(action),
        content_y: row_content_y(vm, ry, body_top),
        h: ROW_HEIGHT,
    });
    *y += ROW_HEIGHT + ROW_GAP;
}

#[allow(clippy::too_many_arguments)]
fn draw_action_row(
    pixmap: &mut Pixmap,
    fonts: &Fonts,
    vm: &AppViewModel,
    y: &mut f32,
    body_top: f32,
    body_bottom: f32,
    width: f32,
    layout: &mut FrameLayout,
    label: &str,
    bg: impl Into<Color>,
    ink: impl Into<Color>,
    action: UiAction,
) {
    let idx = layout.focus_targets.len();
    let focused = !layout.suppress_focus && vm.focused == idx;
    let ry = *y;
    let base_bg = bg.into();
    if ry + ROW_HEIGHT >= body_top && ry <= body_bottom {
        let fill_bg = if focused {
            rgb_mix(base_bg, TEXT.color(), 0.12)
        } else {
            base_bg
        };
        let (rx, rw) = row_x_and_w(vm, width);
        fill_rounded_rect(pixmap, rx, ry, rw, ROW_HEIGHT, RADIUS, fill_bg);
        if focused {
            draw_filled_button_focus(pixmap, rx, ry, rw, ROW_HEIGHT);
        }
        fonts.draw_text_centered(
            pixmap,
            label,
            FontFace::UiSemiBold,
            FONT_MD,
            rx + rw * 0.5,
            ry + 28.0,
            ink,
        );
        layout.hits.push(HitRegion {
            x: rx,
            y: ry,
            w: rw,
            h: ROW_HEIGHT,
            action: action.clone(),
            focus_idx: Some(idx),
        });
    }
    layout.focus_targets.push(FocusTarget {
        primary: action,
        left: None,
        right: None,
        content_y: row_content_y(vm, ry, body_top),
        h: ROW_HEIGHT,
    });
    *y += ROW_HEIGHT + ROW_GAP;
}

#[allow(clippy::too_many_arguments)]
fn draw_static_kv_row(
    pixmap: &mut Pixmap,
    fonts: &Fonts,
    y: &mut f32,
    body_top: f32,
    body_bottom: f32,
    width: f32,
    label: &str,
    value: &str,
    warn: bool,
) {
    let ry = *y;
    let rw = width - PAD_X * 2.0;
    if ry + ROW_HEIGHT >= body_top && ry <= body_bottom {
        let bg = if warn {
            LOCKED_FILL.color()
        } else {
            SURFACE.color()
        };
        draw_row_shell(pixmap, ry, rw, ROW_HEIGHT, bg, false, QUIET.color());
        fonts.draw_text(
            pixmap,
            label,
            FontFace::UiRegular,
            FONT_MD,
            PAD_X + 14.0,
            ry + 28.0,
            if warn { LOCKED_TEXT } else { QUIET },
        );
        fonts.draw_text_right(
            pixmap,
            &fonts.truncate(value, FontFace::MonoRegular, FONT_SM, 210.0),
            FontFace::MonoRegular,
            FONT_SM,
            PAD_X + rw - 14.0,
            ry + 27.0,
            if warn { LOCKED_TEXT } else { TEXT },
        );
    }
    *y += ROW_HEIGHT + ROW_GAP;
}

fn draw_telemetry_grid(
    pixmap: &mut Pixmap,
    fonts: &Fonts,
    y: &mut f32,
    body_top: f32,
    body_bottom: f32,
    width: f32,
    cells: &[(&str, String)],
) {
    let rw = width - PAD_X * 2.0;
    let col_w = ((rw - ROW_GAP) * 0.5).floor();
    let rows = cells.len().div_ceil(2);
    let gy = *y;

    for (i, (label, val)) in cells.iter().enumerate() {
        let row = i / 2;
        let col = i % 2;
        let cx = PAD_X + col as f32 * (col_w + ROW_GAP);
        let cy = gy + row as f32 * (ROW_HEIGHT + ROW_GAP);
        if cy + ROW_HEIGHT >= body_top && cy <= body_bottom {
            fill_rounded_rect(pixmap, cx, cy, col_w, ROW_HEIGHT, RADIUS, SURFACE);
            let baseline = cy + 27.0;
            fonts.draw_text(
                pixmap,
                label,
                FontFace::UiRegular,
                FONT_SM,
                cx + 12.0,
                baseline,
                QUIET,
            );
            fonts.draw_text_right(
                pixmap,
                &fonts.truncate(val, FontFace::MonoSemiBold, FONT_SM, col_w - 86.0),
                FontFace::MonoSemiBold,
                FONT_SM,
                cx + col_w - 12.0,
                baseline,
                TEXT,
            );
        }
    }
    *y += rows as f32 * (ROW_HEIGHT + ROW_GAP);
}

fn short_epp(v: &str) -> String {
    match v {
        "balance_performance" => "Bal. Perf".to_owned(),
        "balance_power" => "Bal. Power".to_owned(),
        other => title_case(other),
    }
}

fn title_case(s: &str) -> String {
    let mut chars = s.chars();
    match chars.next() {
        None => String::new(),
        Some(first) => first.to_uppercase().collect::<String>() + chars.as_str(),
    }
}

fn rgb_mix(a: Color, b: Color, t: f32) -> Color {
    let inv = 1.0 - t;
    Color::from_rgba8(
        ((a.red() * inv + b.red() * t) * 255.0) as u8,
        ((a.green() * inv + b.green() * t) * 255.0) as u8,
        ((a.blue() * inv + b.blue() * t) * 255.0) as u8,
        255,
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::state::fixtures;
    use crate::theme::DRAWER_WIDTH;

    #[test]
    fn renders_all_nine_fixtures_without_panic() {
        let fonts = Fonts::new();
        for (name, vm) in fixtures() {
            let mut pm = Pixmap::new(DRAWER_WIDTH, 800).expect("pixmap");
            let layout = render(&mut pm, &fonts, &vm);
            assert!(!layout.hits.is_empty(), "fixture {name} has hit regions");
        }
    }

    #[test]
    fn drawer_width_matches_design_spec() {
        assert_eq!(crate::theme::DRAWER_WIDTH, 420);
        assert_eq!(STAGE_HEIGHT, 108.0);
        assert_eq!(RAIL_HEIGHT, 6.0);
    }

    #[test]
    fn focus_targets_have_positive_height_across_all_tabs() {
        let fonts = Fonts::new();
        let tabs = [
            Tab::Power,
            Tab::Presets,
            Tab::Battery,
            Tab::Controller,
            Tab::System,
        ];
        for tab in tabs {
            let vm = AppViewModel {
                tab,
                state: crate::state::sample_state(),
                open: true,
                connected: true,
                ..AppViewModel::default()
            };
            let mut pm = Pixmap::new(DRAWER_WIDTH, 800).expect("pixmap");
            let layout = render(&mut pm, &fonts, &vm);
            assert!(
                !layout.focus_targets.is_empty(),
                "tab {tab:?} has focus targets"
            );
            for (i, target) in layout.focus_targets.iter().enumerate() {
                assert!(
                    target.h > 0.0,
                    "tab {tab:?} focus target {i} must have positive height"
                );
            }
        }
    }

    #[test]
    fn scroll_for_focus_reaches_bottom_and_returns_top() {
        let fonts = Fonts::new();
        for tab in [Tab::Power, Tab::System] {
            let mut vm = AppViewModel {
                tab,
                state: crate::state::sample_state(),
                open: true,
                connected: true,
                ..AppViewModel::default()
            };
            let mut pm = Pixmap::new(DRAWER_WIDTH, 560).expect("pixmap");
            let layout = render(&mut pm, &fonts, &vm);
            assert!(
                layout.max_scroll > 0.0,
                "tab {tab:?} overflows viewport at 560px height"
            );
            let last = layout.focus_targets.last().expect("last focus target");
            let scrolled_down =
                scroll_for_focus(vm.scroll_y, last, layout.viewport_h, layout.max_scroll);
            assert!(
                scrolled_down > 0.0,
                "tab {tab:?} scrolls down to reach bottom target"
            );
            assert!(
                last.content_y + last.h <= scrolled_down + layout.viewport_h + 0.5,
                "tab {tab:?} bottom target visible after scrolling down (bottom={}, view_end={})",
                last.content_y + last.h,
                scrolled_down + layout.viewport_h
            );

            vm.scroll_y = scrolled_down;
            let scrolled_layout = render(&mut pm, &fonts, &vm);
            let first = scrolled_layout
                .focus_targets
                .first()
                .expect("first focus target");
            let scrolled_up = scroll_for_focus(
                vm.scroll_y,
                first,
                scrolled_layout.viewport_h,
                scrolled_layout.max_scroll,
            );
            let expected_up = (first.content_y - 12.0).clamp(0.0, scrolled_layout.max_scroll);
            assert!(
                scrolled_up < scrolled_down && (scrolled_up - expected_up).abs() < 0.5,
                "tab {tab:?} scrolls back up for index 0 (got {scrolled_up}, expected {expected_up})"
            );
        }
    }

    #[test]
    fn remap_editor_sheet_fits_within_600px_logical_height() {
        let fonts = Fonts::new();
        let vm = AppViewModel {
            tab: Tab::Controller,
            state: crate::state::sample_state(),
            open: true,
            connected: true,
            remap_editor: Some(ButtonRemapEditor {
                profile_key: "default".into(),
                slot_id: "btn_a".into(),
                slot_label: "A".into(),
                category: "numbers".into(),
                action_id: "key:Key1".into(),
                ctrl: true,
                shift: false,
                alt: false,
                meta: false,
            }),
            ..AppViewModel::default()
        };
        let height = 600u32;
        let mut pm = Pixmap::new(DRAWER_WIDTH, height).expect("pixmap");
        let layout = render(&mut pm, &fonts, &vm);

        let body_top = 176.0; // STAGE_HEIGHT (108) + RAIL_BAND_HEIGHT (24) + TAB_BAR_HEIGHT (44)
        let clip_bottom = height as f32 - 36.0; // FOOTER_HEIGHT (28) + BODY_BOTTOM_MARGIN (8)
        assert_eq!(
            layout.focus_targets.len(),
            8,
            "category, action, 4 modifiers, apply, cancel"
        );
        for (i, t) in layout.focus_targets.iter().enumerate() {
            let row_bottom = body_top + t.content_y + t.h;
            assert!(
                row_bottom <= clip_bottom,
                "remap modal target {i} bottom ({row_bottom}) exceeds clip_bottom ({clip_bottom})"
            );
        }
        // Verify backdrop scrim dismiss hits are present outside the sheet.
        let scrim_dismiss_hits = layout
            .hits
            .iter()
            .filter(|h| h.focus_idx.is_none() && h.action == UiAction::CancelButtonRemap)
            .count();
        assert!(
            scrim_dismiss_hits >= 4,
            "expected close button + outside scrim dismiss hits, got {scrim_dismiss_hits}"
        );
    }

    #[test]
    fn scx_scheduler_picker_opens_still_sheet_and_collapses_cleanly() {
        let fonts = Fonts::new();
        let mut vm = AppViewModel {
            tab: Tab::System,
            state: crate::state::sample_state(),
            open: true,
            connected: true,
            ..AppViewModel::default()
        };
        let mut pm = Pixmap::new(DRAWER_WIDTH, 800).expect("pixmap");
        let collapsed = render(&mut pm, &fonts, &vm);

        vm.expanded_picker = Some(PickerKind::ScxScheduler);
        let expanded = render(&mut pm, &fonts, &vm);
        let expected_opts = vm.state.scx.schedulers.len() + 1; // "disabled" + schedulers
        assert_eq!(
            expanded.focus_targets.len(),
            expected_opts,
            "still picker sheet exposes only its own option focus targets"
        );
        assert!(
            expanded.picker_viewport_h > 0.0,
            "still picker sheet sets positive picker_viewport_h"
        );
        assert!(
            (expanded.max_scroll - collapsed.max_scroll).abs() < 0.01,
            "opening still picker sheet does not shift underlying body max_scroll"
        );
        assert!(expanded
            .focus_targets
            .iter()
            .any(|t| t.primary == UiAction::SelectScxScheduler(None)));
        for sched in &vm.state.scx.schedulers {
            assert!(expanded
                .focus_targets
                .iter()
                .any(|t| t.primary == UiAction::SelectScxScheduler(Some(sched.clone()))));
        }

        // Collapsing restores the exact original focus target list.
        vm.expanded_picker = None;
        let recollapsed = render(&mut pm, &fonts, &vm);
        assert_eq!(
            recollapsed.focus_targets.len(),
            collapsed.focus_targets.len()
        );
    }
}
