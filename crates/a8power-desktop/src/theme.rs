//! Design tokens, embedded fonts, and `tiny-skia` drawing helpers matching `design.md`.

use ab_glyph::{Font, FontRef, PxScale, ScaleFont};
use tiny_skia::{Color, Paint, PathBuilder, Pixmap, Rect, Transform};

use crate::state::Tab;

pub const DRAWER_WIDTH: u32 = 420;
pub const STAGE_HEIGHT: f32 = 108.0;
pub const RAIL_HEIGHT: f32 = 6.0;
pub const RAIL_BAND_HEIGHT: f32 = 24.0;
pub const TAB_BAR_HEIGHT: f32 = 44.0;
pub const ROW_HEIGHT: f32 = 44.0;
pub const ROW_GAP: f32 = 4.0;
pub const PRESET_CARD_HEIGHT: f32 = 76.0;
pub const SECTION_GAP: f32 = 20.0;
pub const PAD_X: f32 = 16.0;
pub const RADIUS: f32 = 4.0;

// Type scale (design.md): 13, 15, 20, 44 px on a 4px grid.
pub const FONT_SM: f32 = 13.0;
pub const FONT_MD: f32 = 15.0;
pub const FONT_LG: f32 = 20.0;
pub const FONT_XL: f32 = 44.0;

/// RGB triple usable in `const` palette definitions.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Rgb(pub u8, pub u8, pub u8);

impl Rgb {
    #[must_use]
    pub fn color(self) -> Color {
        Color::from_rgba8(self.0, self.1, self.2, 255)
    }
}

impl From<Rgb> for Color {
    fn from(v: Rgb) -> Self {
        v.color()
    }
}

// Calm neutral dark grey tonal ramp (Direction 1A Dark, design.md).
pub const RAIL: Rgb = Rgb(0x0a, 0x0b, 0x0d);
pub const GROUND: Rgb = Rgb(0x11, 0x12, 0x15);
pub const SURFACE: Rgb = Rgb(0x18, 0x1a, 0x1e);
pub const RAISED: Rgb = Rgb(0x21, 0x24, 0x2a);
pub const LIFT: Rgb = Rgb(0x2b, 0x2f, 0x37);

// Ink & default accent.
pub const TEXT: Rgb = Rgb(0xe2, 0xe4, 0xe8);
pub const QUIET: Rgb = Rgb(0x8c, 0x92, 0x9e);
pub const ACCENT_INK: Rgb = Rgb(0x0a, 0x0b, 0x0d);

// Semantic state colours only (reserved across all tabs).
pub const LOCKED_FILL: Rgb = Rgb(0x4a, 0x22, 0x1f);
pub const LOCKED_TEXT: Rgb = Rgb(0xe6, 0xcf, 0xc9);
pub const ALERT: Rgb = Rgb(0xde, 0x8b, 0x7c);
pub const DESTRUCTIVE: Rgb = Rgb(0xb9, 0x58, 0x4a);
pub const DISABLED_BG: Rgb = Rgb(0x15, 0x17, 0x1a);
pub const DISABLED_TEXT: Rgb = Rgb(0x55, 0x5a, 0x64);
pub const OK: Rgb = Rgb(0x5f, 0xb3, 0x9b);
pub const BURST: Rgb = Rgb(0xcf, 0xa0, 0x52);

/// Five equal-lightness muted `oklch` tab identity colours (design.md).
#[must_use]
pub fn tab_hue(tab: Tab) -> Color {
    match tab {
        Tab::Power => Rgb(0x5a, 0xa8, 0xad).color(), // Muted Teal
        Tab::Presets => Rgb(0x8c, 0x7c, 0xc2).color(), // Muted Violet
        Tab::Battery => Rgb(0x68, 0xab, 0x88).color(), // Muted Sage
        Tab::Controller => Rgb(0x66, 0x91, 0xc4).color(), // Muted Steel-Blue
        Tab::System => Rgb(0xb5, 0x83, 0x6d).color(), // Muted Copper-Rose
    }
}

/// Eight muted preset card hue pairs `(fill, edge)` approximating
/// `oklch(.27 .035 H)` / `oklch(.42 .075 H)`, skipping red/amber/teal.
pub const PRESET_HUES: [(Rgb, Rgb); 8] = [
    (Rgb(0x21, 0x28, 0x36), Rgb(0x44, 0x5c, 0x82)), // steel slate blue (H=255)
    (Rgb(0x25, 0x26, 0x36), Rgb(0x56, 0x56, 0x87)), // muted indigo-slate (H=275)
    (Rgb(0x2a, 0x25, 0x35), Rgb(0x6b, 0x53, 0x84)), // dusty plum (H=295)
    (Rgb(0x23, 0x2b, 0x28), Rgb(0x4b, 0x6f, 0x5e)), // sage pine (H=155)
    (Rgb(0x26, 0x2b, 0x23), Rgb(0x5a, 0x70, 0x48)), // lichen olive (H=130)
    (Rgb(0x2d, 0x24, 0x2f), Rgb(0x76, 0x4f, 0x78)), // heather violet (H=315)
    (Rgb(0x20, 0x2a, 0x33), Rgb(0x3f, 0x64, 0x7d)), // fjord blue (H=235)
    (Rgb(0x2d, 0x26, 0x2c), Rgb(0x79, 0x55, 0x68)), // mauve clay (H=335)
];

const FIRA_REGULAR: &[u8] = include_bytes!("../assets/fonts/FiraSans-Regular.ttf");
const FIRA_SEMIBOLD: &[u8] = include_bytes!("../assets/fonts/FiraSans-SemiBold.ttf");
const FIRA_BOLD: &[u8] = include_bytes!("../assets/fonts/FiraSans-Bold.ttf");
const MONO_REGULAR: &[u8] = include_bytes!("../assets/fonts/JetBrainsMonoNL-Regular.ttf");
const MONO_SEMIBOLD: &[u8] = include_bytes!("../assets/fonts/JetBrainsMonoNL-SemiBold.ttf");

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum FontFace {
    UiRegular,
    UiSemiBold,
    UiBold,
    MonoRegular,
    MonoSemiBold,
}

/// Embedded font collection loaded once at startup.
pub struct Fonts {
    ui_regular: FontRef<'static>,
    ui_semibold: FontRef<'static>,
    ui_bold: FontRef<'static>,
    mono_regular: FontRef<'static>,
    mono_semibold: FontRef<'static>,
}

impl Default for Fonts {
    fn default() -> Self {
        Self::new()
    }
}

impl Fonts {
    #[must_use]
    pub fn new() -> Self {
        Self {
            ui_regular: FontRef::try_from_slice(FIRA_REGULAR).expect("embedded FiraSans-Regular"),
            ui_semibold: FontRef::try_from_slice(FIRA_SEMIBOLD)
                .expect("embedded FiraSans-SemiBold"),
            ui_bold: FontRef::try_from_slice(FIRA_BOLD).expect("embedded FiraSans-Bold"),
            mono_regular: FontRef::try_from_slice(MONO_REGULAR)
                .expect("embedded JetBrainsMonoNL-Regular"),
            mono_semibold: FontRef::try_from_slice(MONO_SEMIBOLD)
                .expect("embedded JetBrainsMonoNL-SemiBold"),
        }
    }

    #[must_use]
    pub fn get(&self, face: FontFace) -> &FontRef<'static> {
        match face {
            FontFace::UiRegular => &self.ui_regular,
            FontFace::UiSemiBold => &self.ui_semibold,
            FontFace::UiBold => &self.ui_bold,
            FontFace::MonoRegular => &self.mono_regular,
            FontFace::MonoSemiBold => &self.mono_semibold,
        }
    }

    #[must_use]
    pub fn measure_width(&self, text: &str, face: FontFace, size: f32) -> f32 {
        let font = self.get(face).as_scaled(PxScale::from(size));
        let mut width = 0.0f32;
        let mut prev = None;
        for ch in text.chars() {
            let gid = font.glyph_id(ch);
            if let Some(p) = prev {
                width += font.kern(p, gid);
            }
            width += font.h_advance(gid);
            prev = Some(gid);
        }
        width
    }

    #[must_use]
    pub fn truncate(&self, text: &str, face: FontFace, size: f32, max_width: f32) -> String {
        if self.measure_width(text, face, size) <= max_width {
            return text.to_owned();
        }
        let ell = "…";
        let ell_w = self.measure_width(ell, face, size);
        let mut out = String::new();
        for ch in text.chars() {
            let mut next = out.clone();
            next.push(ch);
            if self.measure_width(&next, face, size) + ell_w > max_width {
                break;
            }
            out = next;
        }
        out.push_str(ell);
        out
    }

    /// Draws single-line text with `baseline_y` as the typographic baseline.
    #[allow(clippy::too_many_arguments)]
    pub fn draw_text(
        &self,
        pixmap: &mut Pixmap,
        text: &str,
        face: FontFace,
        size: f32,
        x: f32,
        baseline_y: f32,
        color: impl Into<Color>,
    ) {
        let color = color.into();
        let font = self.get(face).as_scaled(PxScale::from(size));
        let w = pixmap.width() as i32;
        let h = pixmap.height() as i32;
        let data = pixmap.data_mut();

        let cr = color.red();
        let cg = color.green();
        let cb = color.blue();
        let ca = color.alpha();

        let mut caret_x = x;
        let mut prev = None;
        for ch in text.chars() {
            let gid = font.glyph_id(ch);
            if let Some(p) = prev {
                caret_x += font.kern(p, gid);
            }
            let glyph = gid
                .with_scale_and_position(PxScale::from(size), ab_glyph::point(caret_x, baseline_y));
            caret_x += font.h_advance(gid);
            prev = Some(gid);

            let Some(outlined) = self.get(face).outline_glyph(glyph) else {
                continue;
            };
            let bounds = outlined.px_bounds();
            outlined.draw(|gx, gy, cov| {
                let px = bounds.min.x as i32 + gx as i32;
                let py = bounds.min.y as i32 + gy as i32;
                if px < 0 || py < 0 || px >= w || py >= h {
                    return;
                }
                let src_a = (cov * ca).clamp(0.0, 1.0);
                if src_a <= 0.001 {
                    return;
                }
                let idx = ((py * w + px) * 4) as usize;
                let inv = 1.0 - src_a;
                let dst_r = data[idx] as f32 / 255.0;
                let dst_g = data[idx + 1] as f32 / 255.0;
                let dst_b = data[idx + 2] as f32 / 255.0;
                let dst_a = data[idx + 3] as f32 / 255.0;

                // tiny-skia Pixmap stores premultiplied RGBA8.
                let out_r = cr * src_a + dst_r * inv;
                let out_g = cg * src_a + dst_g * inv;
                let out_b = cb * src_a + dst_b * inv;
                let out_a = src_a + dst_a * inv;

                data[idx] = (out_r.clamp(0.0, 1.0) * 255.0 + 0.5) as u8;
                data[idx + 1] = (out_g.clamp(0.0, 1.0) * 255.0 + 0.5) as u8;
                data[idx + 2] = (out_b.clamp(0.0, 1.0) * 255.0 + 0.5) as u8;
                data[idx + 3] = (out_a.clamp(0.0, 1.0) * 255.0 + 0.5) as u8;
            });
        }
    }

    #[allow(clippy::too_many_arguments)]
    pub fn draw_text_right(
        &self,
        pixmap: &mut Pixmap,
        text: &str,
        face: FontFace,
        size: f32,
        right_x: f32,
        baseline_y: f32,
        color: impl Into<Color>,
    ) {
        let w = self.measure_width(text, face, size);
        self.draw_text(pixmap, text, face, size, right_x - w, baseline_y, color);
    }

    #[allow(clippy::too_many_arguments)]
    pub fn draw_text_centered(
        &self,
        pixmap: &mut Pixmap,
        text: &str,
        face: FontFace,
        size: f32,
        center_x: f32,
        baseline_y: f32,
        color: impl Into<Color>,
    ) {
        let w = self.measure_width(text, face, size);
        self.draw_text(
            pixmap,
            text,
            face,
            size,
            center_x - w * 0.5,
            baseline_y,
            color,
        );
    }

    /// Draws a monospace decimal number with tightened `.` advance so digits stay
    /// tabular across `0-9` without a wide monospace gap around the decimal point.
    /// Returns the total rendered width.
    #[allow(clippy::too_many_arguments)]
    pub fn draw_tabular_decimal(
        &self,
        pixmap: &mut Pixmap,
        text: &str,
        face: FontFace,
        size: f32,
        x: f32,
        baseline_y: f32,
        color: impl Into<Color>,
    ) -> f32 {
        let color = color.into();
        let Some((int_part, frac_part)) = text.split_once('.') else {
            self.draw_text(pixmap, text, face, size, x, baseline_y, color);
            return self.measure_width(text, face, size);
        };
        let mut cx = x;
        self.draw_text(pixmap, int_part, face, size, cx, baseline_y, color);
        cx += self.measure_width(int_part, face, size);

        let dot_cell = self.measure_width(".", face, size);
        let tight_dot = (dot_cell * 0.52).round();
        let dot_offset = (dot_cell - tight_dot) * 0.5;
        self.draw_text(pixmap, ".", face, size, cx - dot_offset, baseline_y, color);
        cx += tight_dot;

        self.draw_text(pixmap, frac_part, face, size, cx, baseline_y, color);
        cx += self.measure_width(frac_part, face, size);
        cx - x
    }
}

#[must_use]
pub fn preset_hue(hue: u8) -> (Color, Color) {
    let (fill, edge) = PRESET_HUES[(hue as usize) % PRESET_HUES.len()];
    (fill.color(), edge.color())
}

pub fn fill_rect(pixmap: &mut Pixmap, x: f32, y: f32, w: f32, h: f32, color: impl Into<Color>) {
    if w <= 0.0 || h <= 0.0 {
        return;
    }
    let Some(rect) = Rect::from_xywh(x, y, w, h) else {
        return;
    };
    let mut paint = Paint::default();
    paint.set_color(color.into());
    paint.anti_alias = false;
    pixmap.fill_rect(rect, &paint, Transform::identity(), None);
}

pub fn fill_rounded_rect(
    pixmap: &mut Pixmap,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    radius: f32,
    color: impl Into<Color>,
) {
    fill_rounded_rect_corners(pixmap, x, y, w, h, radius, radius, radius, radius, color);
}

#[allow(clippy::too_many_arguments)]
pub fn fill_rounded_rect_corners(
    pixmap: &mut Pixmap,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    tl: f32,
    tr: f32,
    br: f32,
    bl: f32,
    color: impl Into<Color>,
) {
    if w <= 0.0 || h <= 0.0 {
        return;
    }
    if tl <= 0.0 && tr <= 0.0 && br <= 0.0 && bl <= 0.0 {
        fill_rect(pixmap, x, y, w, h, color);
        return;
    }
    let max_r = (w * 0.5).min(h * 0.5);
    let tl = tl.clamp(0.0, max_r);
    let tr = tr.clamp(0.0, max_r);
    let br = br.clamp(0.0, max_r);
    let bl = bl.clamp(0.0, max_r);
    let k = 0.552_284_8;

    let mut pb = PathBuilder::new();
    pb.move_to(x + tl, y);
    pb.line_to(x + w - tr, y);
    if tr > 0.0 {
        let kt = k * tr;
        pb.cubic_to(x + w - tr + kt, y, x + w, y + tr - kt, x + w, y + tr);
    }
    pb.line_to(x + w, y + h - br);
    if br > 0.0 {
        let kb = k * br;
        pb.cubic_to(
            x + w,
            y + h - br + kb,
            x + w - br + kb,
            y + h,
            x + w - br,
            y + h,
        );
    }
    pb.line_to(x + bl, y + h);
    if bl > 0.0 {
        let kl = k * bl;
        pb.cubic_to(x + bl - kl, y + h, x, y + h - bl + kl, x, y + h - bl);
    }
    pb.line_to(x, y + tl);
    if tl > 0.0 {
        let kt = k * tl;
        pb.cubic_to(x, y + tl - kt, x + tl - kt, y, x + tl, y);
    }
    pb.close();

    if let Some(path) = pb.finish() {
        let mut paint = Paint::default();
        paint.set_color(color.into());
        paint.anti_alias = true;
        pixmap.fill_path(
            &path,
            &paint,
            tiny_skia::FillRule::Winding,
            Transform::identity(),
            None,
        );
    }
}

/// Strokes a rounded rectangle inset cleanly inside `(x, y, w, h)` for focus rings.
#[allow(clippy::too_many_arguments)]
pub fn stroke_rounded_rect(
    pixmap: &mut Pixmap,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    radius: f32,
    stroke_width: f32,
    color: impl Into<Color>,
) {
    if w <= 0.0 || h <= 0.0 || stroke_width <= 0.0 {
        return;
    }
    let max_r = (w * 0.5).min(h * 0.5);
    let r = radius.clamp(0.0, max_r);
    let k = 0.552_284_8;
    let kr = k * r;

    let mut pb = PathBuilder::new();
    pb.move_to(x + r, y);
    pb.line_to(x + w - r, y);
    if r > 0.0 {
        pb.cubic_to(x + w - r + kr, y, x + w, y + r - kr, x + w, y + r);
    }
    pb.line_to(x + w, y + h - r);
    if r > 0.0 {
        pb.cubic_to(
            x + w,
            y + h - r + kr,
            x + w - r + kr,
            y + h,
            x + w - r,
            y + h,
        );
    }
    pb.line_to(x + r, y + h);
    if r > 0.0 {
        pb.cubic_to(x + r - kr, y + h, x, y + h - r + kr, x, y + h - r);
    }
    pb.line_to(x, y + r);
    if r > 0.0 {
        pb.cubic_to(x, y + r - kr, x + r - kr, y, x + r, y);
    }
    pb.close();

    if let Some(path) = pb.finish() {
        let mut paint = Paint::default();
        paint.set_color(color.into());
        paint.anti_alias = true;
        let stroke = tiny_skia::Stroke {
            width: stroke_width,
            ..tiny_skia::Stroke::default()
        };
        pixmap.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
    }
}

/// Draws a crisp downward vector chevron centered around `(cx, cy)`.
pub fn draw_chevron_down(pixmap: &mut Pixmap, cx: f32, cy: f32, color: impl Into<Color>) {
    let mut pb = PathBuilder::new();
    pb.move_to(cx - 4.0, cy - 2.0);
    pb.line_to(cx, cy + 2.5);
    pb.line_to(cx + 4.0, cy - 2.0);
    if let Some(path) = pb.finish() {
        let mut paint = Paint::default();
        paint.set_color(color.into());
        paint.anti_alias = true;
        let stroke = tiny_skia::Stroke {
            width: 1.75,
            line_cap: tiny_skia::LineCap::Round,
            line_join: tiny_skia::LineJoin::Round,
            ..tiny_skia::Stroke::default()
        };
        pixmap.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
    }
}

/// Draws a crisp vector checkmark centered around `(cx, cy)`.
pub fn draw_checkmark(pixmap: &mut Pixmap, cx: f32, cy: f32, color: impl Into<Color>) {
    let mut pb = PathBuilder::new();
    pb.move_to(cx - 5.0, cy + 0.5);
    pb.line_to(cx - 1.5, cy + 4.0);
    pb.line_to(cx + 5.5, cy - 4.0);
    if let Some(path) = pb.finish() {
        let mut paint = Paint::default();
        paint.set_color(color.into());
        paint.anti_alias = true;
        let stroke = tiny_skia::Stroke {
            width: 2.0,
            line_cap: tiny_skia::LineCap::Round,
            line_join: tiny_skia::LineJoin::Round,
            ..tiny_skia::Stroke::default()
        };
        pixmap.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
    }
}
