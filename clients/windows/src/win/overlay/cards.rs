//! Echo: text cards on the screen. A dot writes the text and the card grows
//! round it; it sits in the calmest free spot of the screen (never at the
//! cursor), can be dragged, restyled and moved by asking, and closes with the
//! X that shows by its top right corner on hover, or by itself after a while.
//!
//! Each card is its own layered window, never activated and left out of
//! screen capture, by Windows or else by Echo itself (unhidden.rs). Echo's own
//! clicks go through it: it only takes the mouse while the user's pointer is
//! on it and Echo is not acting.
use std::cell::RefCell;

use serde_json::Value;
use windows::Win32::Graphics::Gdi::{
    BI_RGB, BITMAPINFO, BITMAPINFOHEADER, CreateCompatibleBitmap, CreateCompatibleDC, DIB_RGB_COLORS, DeleteDC,
    DeleteObject, GetDC, GetDIBits, HALFTONE, ReleaseDC, SRCCOPY, SelectObject, SetStretchBltMode, StretchBlt,
};
use windows::Win32::UI::Input::KeyboardAndMouse::{GetAsyncKeyState, ReleaseCapture, SetCapture, VK_LBUTTON};
use windows::Win32::UI::WindowsAndMessaging::{
    EnumWindows, GWL_EXSTYLE, GetClassNameW, GetWindowLongPtrW, GetWindowRect, GetWindowTextW, IDC_ARROW, IDC_HAND,
    IsWindowVisible, LoadCursorW, MA_NOACTIVATE, SetCursor, SetWindowLongPtrW, WM_LBUTTONDOWN, WM_LBUTTONUP,
    WM_MOUSEACTIVATE, WM_SETCURSOR,
};

use super::*;
use crate::unhidden;

const CARD_CLASS: PCWSTR = w!("EchoCard");
/// The card of Echo's own last answer: "make it bigger" can mean this one too.
pub(super) const ANSWER: &str = "answer";
/// The dot stays this long behind the last letter, then shrinks away.
const DOT_STAYS_S: f64 = 1.5;
/// Selected (frame and handles), then moving or growing, then let go.
const CHANGE: (f64, f64, f64) = (0.26, 0.36, 0.24);
const CLOSE_S: f64 = 0.16;

thread_local! {
    /// Cards pressed since the last frame (this thread owns windows and loop).
    static PRESSED: RefCell<Vec<isize>> = const { RefCell::new(Vec::new()) };
    static OVER_X: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
    /// The window of a drawing's X, 0 for none.
    static CROSS: std::cell::Cell<isize> = const { std::cell::Cell::new(0) };
}

#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub(super) struct Rect {
    pub x: f32,
    pub y: f32,
    pub w: f32,
    pub h: f32,
}

impl Rect {
    fn grow(self, d: f32) -> Rect {
        Rect { x: self.x - d, y: self.y - d, w: self.w + 2. * d, h: self.h + 2. * d }
    }
    fn has(self, p: (f64, f64)) -> bool {
        let (x, y) = (p.0 as f32, p.1 as f32);
        x >= self.x && y >= self.y && x < self.x + self.w && y < self.y + self.h
    }
    fn shared(self, o: Rect) -> f32 {
        let w = (self.x + self.w).min(o.x + o.w) - self.x.max(o.x);
        let h = (self.y + self.h).min(o.y + o.h) - self.y.max(o.y);
        w.max(0.) * h.max(0.)
    }
    fn mix(self, o: Rect, q: f32) -> Rect {
        let m = |a: f32, b: f32| a + (b - a) * q;
        Rect { x: m(self.x, o.x), y: m(self.y, o.y), w: m(self.w, o.w), h: m(self.h, o.h) }
    }
}

/// A colour by name or #RRGGBB.
fn color(name: &str) -> Option<u32> {
    let n = name.trim().to_ascii_lowercase();
    let n = n.strip_prefix("dark ").map(|r| format!("dark{r}")).or(n.strip_prefix("light ").map(|r| format!("light{r}"))).unwrap_or(n);
    Some(match n.as_str() {
        "red" => 0xff3b30,
        "darkred" | "maroon" => 0x9b1c1c,
        "green" => 0x1fa855,
        "lightgreen" | "lime" => 0x7ee787,
        "darkgreen" => 0x14532d,
        "orange" => 0xff8a1f,
        "peach" => 0xff9b71,
        "yellow" => 0xffd60a,
        "amber" | "gold" => 0xffb800,
        "cyan" | "teal" | "turquoise" => 0x12b5cb,
        "blue" => 0x0a6cff,
        "lightblue" | "sky" => 0x7cc4ff,
        "darkblue" | "navy" => 0x10224f,
        "purple" | "violet" => 0x8b4fe0,
        "pink" => 0xf0569b,
        "lightpink" => 0xffc2dc,
        "brown" => 0x7a4a24,
        "gray" | "grey" => 0x7c7f87,
        "lightgray" | "lightgrey" => 0xd9dbe0,
        "darkgray" | "darkgrey" => 0x2b2d33,
        "white" => 0xffffff,
        "black" => 0x000000,
        "cream" | "beige" => 0xfdf3dc,
        hex => {
            let s = hex.trim_start_matches('#');
            match (s.len(), u32::from_str_radix(s, 16)) {
                (6, Ok(v)) => v,
                (3, Ok(v)) => {
                    let (r, g, b) = (v >> 8 & 15, v >> 4 & 15, v & 15);
                    (r * 17) << 16 | (g * 17) << 8 | (b * 17)
                }
                _ => return None,
            }
        }
    })
}

fn contrast(a: u32, b: u32) -> f32 {
    let lum = |c: u32| {
        let f = |v: u32| {
            let v = (v & 255) as f32 / 255.;
            if v <= 0.03928 { v / 12.92 } else { ((v + 0.055) / 1.055).powf(2.4) }
        };
        0.2126 * f(c >> 16) + 0.7152 * f(c >> 8) + 0.0722 * f(c)
    };
    let (x, y) = (lum(a), lum(b));
    (x.max(y) + 0.05) / (x.min(y) + 0.05)
}

/// A font family from what a person would call it.
fn family(name: &str) -> String {
    let n = name.trim().to_ascii_lowercase();
    if n.contains("hand") || n.contains("script") && !n.contains(' ') || n.contains("cursive") {
        "Segoe Print".into()
    } else if n == "serif" || n.contains("classic") || n.contains("book") {
        "Georgia".into()
    } else if n.contains("mono") || n.contains("code") || n.contains("typewriter") {
        "Consolas".into()
    } else if n.contains("comic") {
        "Comic Sans MS".into()
    } else if n.is_empty() || n == "default" || n == "normal" || n == "sans" || n == "sans-serif" {
        "Segoe UI".into()
    } else {
        name.trim().into()
    }
}

#[derive(Debug, Clone, PartialEq)]
struct Style {
    size: f32,
    weight: i32,
    italic: bool,
    family: String,
    /// 0 left, 1 centre, 2 right.
    align: u8,
    ink: u32,
    bg: u32,
    opacity: f32,
    /// Share of the screen's width the text may take; 0 = by itself.
    width: f32,
}

impl Style {
    fn of(a: &Value, remark: bool, k: f32) -> Style {
        let (size, ink, bg, weight) = if remark { (20., 0xffffff, 0x000000, 700) } else { (32., 0x000000, 0xffffff, 600) };
        let text = |key: &str| a[key].as_str().unwrap_or("");
        let named = color(text("color"));
        let back = color(text("bg"));
        let (mut ink, mut bg) = (named.unwrap_or(ink), back.unwrap_or(bg));
        if contrast(ink, bg) < 2. {
            // Yellow on white: the one the user did not name gives way.
            let best = |c: u32| if contrast(c, 0x000000) > contrast(c, 0xffffff) { 0x000000 } else { 0xffffff };
            if back.is_some() { ink = best(bg) } else { bg = best(ink) }
        }
        Style {
            size: a["font_size"].as_f64().map_or(size, |s| s.clamp(10., 160.) as f32) * k,
            weight: match a["bold"].as_bool() {
                Some(true) => 800,
                Some(false) => 400,
                None => weight,
            },
            italic: a["italic"] == true,
            family: family(text("font")),
            align: match text("align") {
                "center" | "centre" | "middle" => 1,
                "right" => 2,
                _ => 0,
            },
            ink,
            bg,
            opacity: a["opacity"].as_f64().map_or(1., |o| (if o > 1. { o / 100. } else { o }).clamp(0., 1.)) as f32,
            width: a["width"].as_f64().map_or(0., |w| (w / 100.).clamp(0.06, 0.95)) as f32,
        }
    }
    fn pad(&self) -> (f32, f32) {
        (self.size * 0.77, self.size * 0.48)
    }
    fn dot(&self) -> f32 {
        self.size * 0.46
    }
}

/// The laid-out words, and where each letter ends: (x, line top, line height).
struct Words {
    text: paint::Text,
    ends: Vec<(f32, f32, f32)>,
}

fn lay_out(text: &str, st: &mut Style, area: WorkArea, k: f32, narrow: f32) -> Result<Words, String> {
    let (aw, ah) = (area.right - area.left, area.bottom - area.top);
    let mut most = if st.width > 0. { st.width * aw } else { (st.size * 17. * narrow).clamp(220. * k, (0.42 * aw).max(220. * k)) };
    loop {
        let t = paint::styled(text, st.size, st.weight, most, &st.family, st.italic, st.align)?;
        if t.height <= ah * 0.78 || st.size <= 12. * k {
            let ends = t.ends(text.encode_utf16().count() as u32);
            return Ok(Words { text: t, ends });
        }
        // Too tall for the screen: wider first, then smaller letters.
        if st.width == 0. && most < aw * 0.7 {
            most = (most * 1.25).min(aw * 0.7);
        } else {
            st.size = (st.size * 0.92).max(12. * k);
        }
    }
}

/// The frame and handles round a card that is being moved or resized.
#[derive(Clone, Copy)]
struct Change {
    from: Rect,
    scale: f32,
    at: f64,
}

struct Card {
    id: String,
    text: String,
    args: Value,
    style: Style,
    words: Words,
    k: f32,
    /// Where it stands once nothing moves (screen pixels).
    rect: Rect,
    /// Size of the body now: it grows with the writing.
    body: (f32, f32),
    born: f64,
    change: Option<Change>,
    end: f64,
    closing: Option<f64>,
    question: bool,
    /// Echo's own short answer, not a text the user asked for.
    remark: bool,
    hovering: bool,
    over_x: bool,
    drag: Option<(f32, f32)>,
    press_x: bool,
    /// The point its arrow goes to, and whether the arrow has to be redrawn.
    arrow: Option<(f32, f32)>,
    mapping: Option<freefall_client_core::plan::Mapping>,
    arrow_dirty: bool,
    dirty: bool,
    window: Option<(HWND, Surface)>,
    /// Times in a row that Windows could not draw it, and when to try again.
    failed: u32,
    again: f64,
}

fn ease(u: f32) -> f32 {
    let u = u.clamp(0., 1.);
    u * u * (3. - 2. * u)
}

impl Card {
    fn per(&self) -> f64 {
        (1.3 / self.words.ends.len().max(1) as f64).min(0.018)
    }
    fn written_at(&self) -> f64 {
        self.born + 0.14 + self.per() * self.words.ends.len() as f64
    }
    fn typed(&self, t: f64) -> usize {
        (((t - self.born - 0.14) / self.per()).max(0.) as usize).min(self.words.ends.len())
    }
    /// The dot's size now, 0..1.
    fn dot_shows(&self, t: f64) -> f32 {
        let left = self.written_at() + DOT_STAYS_S - t;
        if self.born == f64::NEG_INFINITY { 0. } else { ((left / 0.2) as f32).clamp(0., 1.) }
    }
    /// Room round the card inside its window: the frame, the X, the dot.
    fn out(&self) -> f32 {
        (40. * self.k).max(self.style.dot() * 2. + 14. * self.k)
    }
    /// The body's size for `n` letters written.
    fn size_at(&self, n: usize) -> (f32, f32) {
        let (px, py) = self.style.pad();
        let r = self.style.dot();
        if n >= self.words.ends.len() {
            return (self.words.text.width + 2. * px, self.words.text.height + 2. * py);
        }
        if n == 0 {
            let d = 2. * r + 2. * py;
            return (d, d);
        }
        let far = self.words.ends[..n].iter().fold(0f32, |m, e| m.max(e.0));
        let (x, top, h) = self.words.ends[n - 1];
        ((far.max(x + 2.2 * r) + 2. * px).min(self.words.text.width + 2. * px + 2.2 * r), top + h + 2. * py)
    }
    fn animating(&self, t: f64) -> bool {
        self.closing.is_some()
            || self.change.is_some()
            || (self.born.is_finite() && t < self.written_at() + DOT_STAYS_S + 0.1)
            || self.drag.is_some()
    }
    fn step(&mut self, t: f64, dt: f64) {
        let want = self.size_at(self.typed(t));
        let q = if self.born.is_finite() { 1. - (-dt / 0.022).exp() as f32 } else { 1. };
        self.body.0 += (want.0 - self.body.0) * q;
        self.body.1 += (want.1 - self.body.1) * q;
        if self.change.is_some_and(|c| t > c.at + CHANGE.0 + CHANGE.1 + CHANGE.2) {
            self.change = None;
            self.dirty = true;
        }
    }
    /// Where the card is drawn now, and its text's scale.
    fn pose(&self, t: f64) -> (Rect, f32) {
        let now = Rect { w: self.body.0, h: self.body.1, ..self.rect };
        match self.change {
            Some(c) => {
                let q = ease(((t - c.at - CHANGE.0) / CHANGE.1) as f32);
                (c.from.mix(now, q), c.scale + (1. - c.scale) * q)
            }
            None => (now, 1.),
        }
    }
    fn x_spot(&self) -> (f32, f32, f32) {
        (self.rect.x + self.rect.w + 4. * self.k, self.rect.y - 15. * self.k, 9.5 * self.k)
    }
    fn on_x(&self, p: (f64, f64)) -> bool {
        let (x, y, r) = self.x_spot();
        (p.0 as f32 - x).hypot(p.1 as f32 - y) <= r + 9. * self.k
    }
    fn near(&self, p: (f64, f64)) -> bool {
        let (x, y, r) = self.x_spot();
        let way = Rect { x: x - 34. * self.k, y: y - r, w: 34. * self.k + r, h: 26. * self.k + r };
        self.rect.has(p) || self.on_x(p) || (self.hovering && way.has(p))
    }

    /// Everything of the card, with `origin` (screen pixels) at the top left.
    fn draw(&self, pen: &Pen, origin: (f32, f32), t: f64) {
        let k = self.k;
        let (at, scale) = self.pose(t);
        let gone = self.closing.map_or(0., |c| ((t - c) / CLOSE_S).clamp(0., 1.) as f32);
        let fade = 1. - gone;
        let grow = if self.born.is_finite() { ease(((t - self.born) / 0.14) as f32) } else { 1. } * (1. - 0.05 * gone);
        let (x, y) = (at.x - origin.0, at.y - origin.1);
        let st = &self.style;
        let (px, py) = st.pad();
        let r = st.dot();
        let (ink, bg) = (Rgba::hex(st.ink, fade), Rgba::hex(st.bg, fade * st.opacity));
        let n = self.typed(t);
        let writing = n < self.words.ends.len();
        let pivot = v(x + at.w / 2., y + at.h / 2.);
        let zoom = Matrix3x2::scale_around(grow, grow, pivot);
        pen.transform(zoom);
        let radius = (st.size * 1.05 * scale).max(if self.words.ends.last().is_none_or(|e| e.1 < 1.) { at.h / 2. } else { 0. }).min(at.h / 2.).min(at.w / 2.);
        pen.round_rect(x, y, at.w, at.h, radius, pen.solid(bg));

        // The words written so far: whole lines, then the line the dot is on.
        let (tx, ty) = (x + px * scale, y + py * scale);
        pen.transform(Matrix3x2::scale(scale, scale) * Matrix3x2::translation(tx, ty) * zoom);
        let brush = pen.solid(ink);
        let slack = st.size * 0.3; // letters lean out of their box
        if writing {
            if n > 0 {
                let (ex, top, h) = self.words.ends[n - 1];
                for (w, y0, y1) in [(self.words.text.width + slack, -slack, top), (ex + slack, top, top + h)] {
                    if y1 > y0 && w > 0. {
                        pen.clip(-slack, y0, w, y1 - y0);
                        pen.text(&self.words.text, 0., 0., brush.clone());
                        pen.unclip();
                    }
                }
            }
        } else {
            pen.text(&self.words.text, 0., 0., brush);
        }
        pen.transform(zoom);

        let dot = self.dot_shows(t);
        if dot > 0. && self.change.is_none() {
            let (ex, top, h) = if n == 0 { (-0.2 * r, 0., 0.) } else { self.words.ends[n - 1] };
            let inside = x + px + ex + 1.2 * r;
            let edge = x + at.w;
            if n == 0 {
                pen.circle(x + at.w / 2., y + at.h / 2., r * grow, pen.solid(ink));
            } else if writing || inside + r <= edge - px * 0.25 {
                pen.circle(inside, y + py + top + h / 2., r * dot, pen.solid(ink));
            } else {
                // No room left behind the last word: it waits beside the card.
                pen.circle(edge + r + 7. * k, y + py + top + h / 2., r * dot, pen.solid(Rgba::hex(st.bg, fade)));
            }
        }
        pen.transform(Matrix3x2::identity());

        if let Some(c) = self.change {
            let over = c.at + CHANGE.0 + CHANGE.1;
            let a = fade * (((t - c.at) / 0.08).min(1.) * (1. - ((t - over) / CHANGE.2).clamp(0., 1.))) as f32;
            let g = 26. * k;
            let f = Rect { x, y, w: at.w, h: at.h }.grow(g);
            let (dark, light) = (Rgba::hex(0x1a1a1a, 0.55 * a), Rgba::hex(0xd4d4d4, a));
            let (on, off) = (5. * k, 4. * k);
            for (x0, y0, dx, dy, len) in [
                (f.x, f.y, 1., 0., f.w),
                (f.x, f.y + f.h, 1., 0., f.w),
                (f.x, f.y, 0., 1., f.h),
                (f.x + f.w, f.y, 0., 1., f.h),
            ] {
                pen.line(v(x0, y0), v(x0 + dx * len, y0 + dy * len), dark, 1.4 * k);
                let mut s = 0.;
                while s < len {
                    let e = (s + on).min(len);
                    pen.line(v(x0 + dx * s, y0 + dy * s), v(x0 + dx * e, y0 + dy * e), light, 1.2 * k);
                    s = e + off;
                }
            }
            let s = 8. * k;
            for (i, j) in [(0., 0.), (0.5, 0.), (1., 0.), (0., 0.5), (1., 0.5), (0., 1.), (0.5, 1.), (1., 1.)] {
                let (hx, hy) = (f.x + f.w * i - s / 2., f.y + f.h * j - s / 2.);
                pen.round_rect(hx, hy, s, s, 0.5, pen.solid(Rgba::hex(0xffffff, a)));
                pen.round_rect_line(hx, hy, s, s, 0.5, Rgba::hex(0x3c3c3c, a), 1.);
            }
        }

        // The X: there at once, no animation (the user, 2026-12-23).
        if self.hovering && self.closing.is_none() {
            let (cx, cy, r) = self.x_spot();
            draw_x(pen, cx - origin.0, cy - origin.1, r, k, self.over_x);
        }
    }

    fn show(&mut self, t: f64) -> Result<(), String> {
        let out = self.out();
        let (at, _) = self.pose(t);
        // Big enough for now and for what it grows to.
        let far = self.change.map_or(self.rect, |c| Rect { w: c.from.w.max(self.rect.w), h: c.from.h.max(self.rect.h), ..self.rect });
        let room = self.style.dot() * 2.2;
        let (w, h) = ((far.w + 2. * out + room).ceil() as i32, (far.h + 2. * out).ceil() as i32);
        if self.window.as_ref().is_some_and(|(_, s)| s.w != w || s.h != h) {
            let (hwnd, _) = self.window.take().unwrap();
            match Surface::new(w, h) {
                Ok(s) => self.window = Some((hwnd, s)),
                Err(e) => {
                    destroy(hwnd);
                    return Err(e);
                }
            }
        }
        let fresh = self.window.is_none();
        if fresh {
            let surface = Surface::new(w, h)?; // first: a window without one would stay
            self.window = Some((window(w, h)?, surface));
        }
        let (left, top) = ((at.x - out).round(), (at.y - out).round());
        let Some((hwnd, mut surface)) = self.window.take() else { return Ok(()) };
        unhidden::moved(hwnd.0 as isize, [left as f64, top as f64, w as f64, h as f64]);
        let drawn = surface
            .draw(|pen| {
                self.draw(pen, (left, top), t);
                Ok(())
            })
            .and_then(|_| surface.present(hwnd, left as i32, top as i32, 1.));
        self.window = Some((hwnd, surface));
        drawn?;
        if fresh {
            // SAFETY: this thread's own window.
            unsafe {
                let _ = ShowWindow(hwnd, SW_SHOWNOACTIVATE);
            }
            on_top(hwnd);
        }
        self.dirty = false;
        Ok(())
    }

    /// Take the mouse, or let it through to whatever is under the card.
    fn take_mouse(&self, take: bool) {
        let Some((hwnd, _)) = &self.window else { return };
        // SAFETY: this thread's own window.
        unsafe {
            let old = GetWindowLongPtrW(*hwnd, GWL_EXSTYLE);
            let bit = WS_EX_TRANSPARENT.0 as isize;
            let new = if take { old & !bit } else { old | bit };
            if new != old {
                SetWindowLongPtrW(*hwnd, GWL_EXSTYLE, new);
            }
        }
    }
}

impl Drop for Card {
    fn drop(&mut self) {
        if let Some((hwnd, _)) = self.window.take() {
            destroy(hwnd);
        }
    }
}

fn on_top(hwnd: HWND) {
    // SAFETY: this thread's own window.
    unsafe {
        let _ = SetWindowPos(
            hwnd,
            Some(HWND_TOPMOST),
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOSENDCHANGING,
        );
    }
}

unsafe extern "system" fn card_proc(hwnd: HWND, msg: u32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    // SAFETY: plain window calls for this thread's own card.
    unsafe {
        match msg {
            WM_MOUSEACTIVATE => return LRESULT(MA_NOACTIVATE as isize),
            WM_LBUTTONDOWN => {
                SetCapture(hwnd);
                PRESSED.with_borrow_mut(|p| p.push(hwnd.0 as isize));
                return LRESULT(0);
            }
            WM_LBUTTONUP => {
                let _ = ReleaseCapture();
                return LRESULT(0);
            }
            WM_SETCURSOR => {
                let shape = if OVER_X.get() || CROSS.get() == hwnd.0 as isize { IDC_HAND } else { IDC_ARROW };
                if let Ok(c) = LoadCursorW(None, shape) {
                    SetCursor(Some(c));
                    return LRESULT(1);
                }
            }
            _ => {}
        }
        DefWindowProcW(hwnd, msg, wparam, lparam)
    }
}

/// How often a card is tried, over 3 seconds in all.
const TRIES: u32 = 5;

fn window(w: i32, h: i32) -> Result<HWND, String> {
    static ONCE: Once = Once::new();
    ONCE.call_once(|| {
        // SAFETY: registers a class with a static name and our procedure.
        unsafe {
            let Ok(instance) = GetModuleHandleW(None) else { return };
            RegisterClassW(&WNDCLASSW {
                lpfnWndProc: Some(card_proc),
                hInstance: instance.into(),
                lpszClassName: CARD_CLASS,
                ..Default::default()
            });
        }
    });
    // SAFETY: same styles and thread as the companion.
    unsafe {
        let hwnd = CreateWindowExW(
            WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
            CARD_CLASS,
            w!("Echo text"),
            WS_POPUP,
            0,
            0,
            w,
            h,
            None,
            None,
            Some(GetModuleHandleW(None).map_err(|e| e.to_string())?.into()),
            None,
        )
        .map_err(|e| format!("no window ({e})"))?;
        if !show_overlay_in_capture()
            && let Err(e) = SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
        {
            // Windows 10 refuses this for some layered windows. The user sees the
            // words all the same, and Echo's pictures are black there (2026-12-24:
            // the answer was never shown, and it looked as if nothing had happened).
            unhidden::add(hwnd.0 as isize);
            static TOLD: Once = Once::new();
            TOLD.call_once(|| eprintln!("card: Windows does not keep it out of pictures ({e}): shown, and covered there"));
        }
        Ok(hwnd)
    }
}

fn destroy(hwnd: HWND) {
    unhidden::gone(hwnd.0 as isize);
    // SAFETY: created by this thread, removed exactly once.
    unsafe {
        let _ = DestroyWindow(hwnd);
    }
}

pub(super) fn draw_x(pen: &Pen, cx: f32, cy: f32, r: f32, k: f32, over: bool) {
    pen.circle(cx, cy, r + 1., pen.solid(Rgba::hex(0xffffff, 0.22)));
    pen.circle(cx, cy, r, pen.solid(Rgba::hex(if over { 0x2f2f2f } else { 0x5a5a5a }, 1.)));
    let d = r * 0.36;
    for m in [-1., 1.] {
        pen.line(v(cx - d, cy - m * d), v(cx + d, cy + m * d), Rgba::hex(0xf2f2f2, 1.), 1.5 * k);
    }
}

/// The X of a drawing, in a small window of its own: the drawing itself lets every click through.
#[derive(Default)]
pub(super) struct Cross {
    window: Option<(HWND, Surface)>,
    at: (f32, f32),
    over: bool,
    pressed: bool,
}

impl Cross {
    pub const R: f32 = 10.5;

    #[cfg(test)]
    pub fn hwnd(&self) -> Option<HWND> {
        self.window.as_ref().map(|w| w.0)
    }

    pub fn on(at: (f32, f32), k: f32, p: (f64, f64)) -> bool {
        (p.0 as f32 - at.0).hypot(p.1 as f32 - at.1) <= Self::R * k + 6. * k
    }

    /// Shown with its middle at `spot`, or away with None. True once it was clicked: the button went down and up on it.
    pub fn tick(&mut self, spot: Option<(f32, f32)>, k: f32, pointer: (f64, f64)) -> bool {
        let Some(spot) = spot else {
            self.close();
            return false;
        };
        // SAFETY: reads the state of the left button.
        let held = unsafe { GetAsyncKeyState(VK_LBUTTON.0 as i32) } < 0;
        let over = Self::on(spot, k, pointer);
        if self.window.is_none() || self.at != spot || self.over != over {
            (self.at, self.over) = (spot, over);
            if let Err(e) = self.show(k) {
                eprintln!("drawing's X: {e}");
                self.close();
                return false;
            }
        }
        let mine = CROSS.get();
        if PRESSED.with_borrow_mut(|p| p.extract_if(.., |h| *h == mine).count()) > 0 {
            self.pressed = true;
        }
        if self.pressed && !held {
            self.pressed = false;
            return over;
        }
        false
    }

    fn show(&mut self, k: f32) -> Result<(), String> {
        let side = (2. * (Self::R + 7.) * k).ceil() as i32;
        let fresh = self.window.is_none();
        if fresh {
            self.window = Some((window(side, side)?, Surface::new(side, side)?));
        }
        let Some((hwnd, surface)) = &mut self.window else { return Ok(()) };
        let c = side as f32 / 2.;
        surface.draw(|pen| {
            draw_x(pen, c, c, Self::R * k, k, self.over);
            Ok(())
        })?;
        let (x, y) = ((self.at.0 - c).round() as i32, (self.at.1 - c).round() as i32);
        unhidden::moved(hwnd.0 as isize, [x, y, side, side].map(f64::from));
        surface.present(*hwnd, x, y, 1.)?;
        if fresh {
            // SAFETY: this thread's own window: it takes the mouse, unlike the drawing.
            unsafe {
                let old = GetWindowLongPtrW(*hwnd, GWL_EXSTYLE);
                SetWindowLongPtrW(*hwnd, GWL_EXSTYLE, old & !(WS_EX_TRANSPARENT.0 as isize));
                let _ = ShowWindow(*hwnd, SW_SHOWNOACTIVATE);
            }
            on_top(*hwnd);
            CROSS.set(hwnd.0 as isize);
        }
        Ok(())
    }

    fn close(&mut self) {
        self.pressed = false;
        if let Some((hwnd, _)) = self.window.take() {
            CROSS.set(0);
            PRESSED.with_borrow_mut(|p| p.retain(|h| *h != hwnd.0 as isize));
            destroy(hwnd);
        }
    }
}

impl Drop for Cross {
    fn drop(&mut self) {
        self.close();
    }
}

/// How busy the screen is, in small cells: sums over any rectangle at once.
pub(super) struct Grid {
    cols: usize,
    rows: usize,
    cell: f32,
    sum: Vec<u32>,
}

impl Grid {
    /// `luma`: one grey value a cell. A cell is busy where it differs from its neighbour.
    pub fn new(luma: &[u8], cols: usize, rows: usize, cell: f32) -> Grid {
        let mut sum = vec![0u32; (cols + 1) * (rows + 1)];
        for r in 0..rows {
            let mut line = 0;
            for c in 0..cols {
                let p = luma[r * cols + c];
                let right = luma[r * cols + (c + 1).min(cols - 1)];
                let below = luma[(r + 1).min(rows - 1) * cols + c];
                line += (p.abs_diff(right).max(p.abs_diff(below)) > 7) as u32;
                sum[(r + 1) * (cols + 1) + c + 1] = sum[r * (cols + 1) + c + 1] + line;
            }
        }
        Grid { cols, rows, cell, sum }
    }
    /// The screen now, shrunk: only used here, never kept or sent.
    fn grab(area: WorkArea) -> Option<Grid> {
        const CELL: i32 = 8;
        let (w, h) = ((area.right - area.left) as i32, (area.bottom - area.top) as i32);
        let (cols, rows) = (w / CELL, h / CELL);
        if cols < 4 || rows < 4 {
            return None;
        }
        // SAFETY: GDI objects made, used and freed here.
        unsafe {
            let screen = GetDC(None);
            let dc = CreateCompatibleDC(Some(screen));
            let bmp = CreateCompatibleBitmap(screen, cols, rows);
            let old = SelectObject(dc, bmp.into());
            SetStretchBltMode(dc, HALFTONE);
            let ok = StretchBlt(dc, 0, 0, cols, rows, Some(screen), area.left as i32, area.top as i32, w, h, SRCCOPY).as_bool();
            SelectObject(dc, old);
            let mut px = vec![0u8; (cols * rows * 4) as usize];
            let mut info = BITMAPINFO {
                bmiHeader: BITMAPINFOHEADER {
                    biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                    biWidth: cols,
                    biHeight: -rows,
                    biPlanes: 1,
                    biBitCount: 32,
                    biCompression: BI_RGB.0,
                    ..Default::default()
                },
                ..Default::default()
            };
            let got = ok && GetDIBits(dc, bmp, 0, rows as u32, Some(px.as_mut_ptr().cast()), &mut info, DIB_RGB_COLORS) == rows;
            let _ = DeleteObject(bmp.into());
            let _ = DeleteDC(dc);
            ReleaseDC(None, screen);
            let luma: Vec<u8> = px
                .chunks_exact(4)
                .map(|p| ((p[2] as u32 * 77 + p[1] as u32 * 150 + p[0] as u32 * 29) >> 8) as u8)
                .collect();
            got.then(|| Grid::new(&luma, cols as usize, rows as usize, CELL as f32))
        }
    }
    /// Share of busy cells in a rectangle given from the grid's own corner.
    fn busy(&self, x: f32, y: f32, w: f32, h: f32) -> f32 {
        let at = |v: f32, most: usize| ((v / self.cell).max(0.) as usize).min(most);
        let (c0, r0) = (at(x, self.cols), at(y, self.rows));
        let (c1, r1) = (at(x + w + self.cell - 1., self.cols), at(y + h + self.cell - 1., self.rows));
        let n = (c1 - c0) * (r1 - r0);
        if n == 0 {
            return 1.;
        }
        let s = |r: usize, c: usize| self.sum[r * (self.cols + 1) + c] as i64;
        (s(r1, c1) - s(r0, c1) - s(r1, c0) + s(r0, c0)) as f32 / n as f32
    }
}

/// The calmest place for a `w` x `h` card: not over what the screen shows, not
/// over other cards, not under the pointer; between equal places, near `ideal`.
/// Gives (how bad it is, x, y).
pub(super) fn free_spot(
    (w, h): (f32, f32),
    area: WorkArea,
    grid: Option<&Grid>,
    taken: &[Rect],
    pointer: (f64, f64),
    ideal: (f32, f32),
    pull: f32,
    k: f32,
) -> (f32, f32, f32) {
    let m = 34. * k;
    let (x0, y0) = (area.left + m, area.top + m);
    let (x1, y1) = ((area.right - m - w).max(x0), (area.bottom - m - h).max(y0));
    let far = (area.right - area.left).hypot(area.bottom - area.top);
    let step = 20. * k;
    let hand = Rect { x: pointer.0 as f32 - 60. * k, y: pointer.1 as f32 - 60. * k, w: 120. * k, h: 120. * k };
    let mut best = (f32::INFINITY, x0, y0);
    let (nx, ny) = (((x1 - x0) / step).ceil() as i32, ((y1 - y0) / step).ceil() as i32);
    for j in 0..=ny {
        for i in 0..=nx {
            let (x, y) = ((x0 + i as f32 * step).min(x1), (y0 + j as f32 * step).min(y1));
            let r = Rect { x, y, w, h };
            let room = r.grow(10. * k);
            let busy = grid.map_or(0., |g| g.busy(room.x - area.left, room.y - area.top, room.w, room.h));
            let over: f32 = taken.iter().map(|t| room.shared(*t) / (w * h)).sum();
            let near = (x + w / 2. - ideal.0).hypot(y + h / 2. - ideal.1) / far;
            let cost = busy + 6. * over + pull * near + if r.shared(hand) > 0. { 0.6 } else { 0. };
            if cost < best.0 {
                best = (cost, x, y);
            }
        }
    }
    best
}

/// Echo's other windows (its bar, menu, Allow / Deny): left out of the grab,
/// so the search cannot see them.
fn echo_windows() -> Vec<Rect> {
    unsafe extern "system" fn each(hwnd: HWND, out: LPARAM) -> windows::core::BOOL {
        // SAFETY: `out` is the Vec below, alive for the whole call.
        unsafe {
            let mut title = [0u16; 32];
            let n = GetWindowTextW(hwnd, &mut title) as usize;
            if IsWindowVisible(hwnd).as_bool() && String::from_utf16_lossy(&title[..n]).starts_with("Echo") {
                let mut class = [0u16; 32];
                let n = GetClassNameW(hwnd, &mut class) as usize;
                let class = String::from_utf16_lossy(&class[..n]);
                let mut r = windows::Win32::Foundation::RECT::default();
                if class != "EchoCard" && class != "EchoCompanion" && GetWindowRect(hwnd, &mut r).is_ok() {
                    let (w, h) = ((r.right - r.left) as f32, (r.bottom - r.top) as f32);
                    if w > 1. && h > 1. && w < 1200. {
                        (*(out.0 as *mut Vec<Rect>)).push(Rect { x: r.left as f32, y: r.top as f32, w, h });
                    }
                }
            }
        }
        true.into()
    }
    let mut out: Vec<Rect> = Vec::new();
    // SAFETY: the callback only runs inside this call.
    unsafe {
        let _ = EnumWindows(Some(each), LPARAM(&mut out as *mut _ as isize));
    }
    out
}

/// Keep a card inside the screen, with room for its X.
fn inside(r: Rect, area: WorkArea, k: f32) -> Rect {
    let m = 26. * k;
    Rect {
        x: r.x.clamp(area.left + m, (area.right - m - r.w).max(area.left + m)),
        y: r.y.clamp(area.top + m, (area.bottom - m - r.h).max(area.top + m)),
        ..r
    }
}

/// "top-right" and the like: the card's place against that edge.
fn named_spot(pos: &str, w: f32, h: f32, area: WorkArea, k: f32) -> Option<(f32, f32)> {
    let m = 48. * k;
    let p = pos.to_ascii_lowercase();
    let mid = p.contains("center") || p.contains("centre") || p.contains("middle");
    let (l, r) = (p.contains("left"), p.contains("right"));
    let (t, b) = (p.contains("top"), p.contains("bottom"));
    if !(mid || l || r || t || b) {
        return None;
    }
    let x = if l { area.left + m } else if r { area.right - m - w } else { (area.left + area.right - w) / 2. };
    let y = if t { area.top + m } else if b { area.bottom - m - h } else { (area.top + area.bottom - h) / 2. };
    Some((x, y))
}

#[derive(Default)]
pub(super) struct Cards {
    list: Vec<Card>,
    /// How the user wants Echo's answers to look, and where they put them.
    answers: Option<Value>,
    answers_at: Option<(f32, f32)>,
    topped: f64,
    /// Arrows to put on the drawing layer: (card, from, to), or gone.
    arrows: Vec<(String, Option<Ink>)>,
}

impl Cards {
    pub fn active(&self) -> bool {
        !self.list.is_empty()
    }
    pub fn animating(&self, t: f64) -> bool {
        self.list.iter().any(|c| c.animating(t))
    }
    pub fn take_arrows(&mut self) -> Vec<(String, Option<Ink>)> {
        std::mem::take(&mut self.arrows)
    }

    /// Show a card, or change the one with this id: only what is named changes.
    pub fn add(&mut self, ink: &Ink, now: f64) {
        let [rx, ry, rw, rh] = ink.mapping.region;
        let area = WorkArea::for_point((rx + rw / 2., ry + rh / 2.));
        let frame = ink.mapping.frame;
        let end = now + ink.ttl_ms as f64 / 1000.;
        let at = |p: &str, q: &str| {
            let (a, b) = (ink.args[p].as_f64()?, ink.args[q].as_f64()?);
            Some(((rx + (a + 0.5) * rw / frame[0] as f64) as f32, (ry + (b + 0.5) * rh / frame[1] as f64) as f32))
        };
        self.put(&ink.args, area, at("x", "y"), at("arrow_x", "arrow_y"), end, false, now);
        if let Some(c) = self.list.last_mut() {
            c.mapping = Some(ink.mapping);
        }
    }

    /// Echo's own words: a small dark card that leaves by itself.
    pub fn say(&mut self, text: &str, now: f64, pointer: (f64, f64)) {
        let text = text.trim();
        if text.is_empty() {
            return;
        }
        // The same words often come twice (the spoken line, then its transcript).
        if let Some(c) = self.list.iter().find(|c| c.id == ANSWER && c.closing.is_none())
            && same_words(&c.text, text)
            && c.text.chars().count() >= text.chars().count()
        {
            return;
        }
        let mut args = self.answers.clone().unwrap_or_else(|| serde_json::json!({}));
        args["id"] = ANSWER.into();
        args["text"] = text.chars().take(2000).collect::<String>().into();
        let question = text.ends_with(['?', '？']);
        // Time to read it, more to answer it; nobody should have to close it (user, 2026-12-23).
        let end = now + if question { 120. } else { (14. + 0.1 * text.chars().count() as f64).min(90.) };
        self.list.retain(|c| c.id != ANSWER);
        self.put(&args, WorkArea::for_point(pointer), None, None, end, true, now);
        if let Some(c) = self.list.iter_mut().find(|c| c.id == ANSWER) {
            c.question = question;
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn put(
        &mut self,
        new: &Value,
        area: WorkArea,
        at: Option<(f32, f32)>,
        arrow: Option<(f32, f32)>,
        end: f64,
        remark: bool,
        now: f64,
    ) {
        let k = paint::scale();
        let id = new["id"].as_str().unwrap_or("n1").to_string();
        let old = self.list.iter().position(|c| c.id == id && c.closing.is_none()).map(|i| self.list.remove(i));
        self.list.retain(|c| c.id != id);
        let mut args = old.as_ref().map_or_else(|| serde_json::json!({}), |c| c.args.clone());
        if let (Some(into), Some(from)) = (args.as_object_mut(), new.as_object()) {
            for (key, val) in from.iter().filter(|(_, v)| !v.is_null()) {
                into.insert(key.clone(), val.clone());
            }
            for key in ["x", "y", "pos", "dx", "dy", "near"] {
                into.remove(key);
            }
        }
        let text = args["text"].as_str().unwrap_or("").trim().to_string();
        if text.is_empty() {
            self.list.extend(old);
            return;
        }
        let own = remark || id == ANSWER;
        let mut style = Style::of(&args, own, k);
        let mut words = match lay_out(&text, &mut style, area, k, 1.) {
            Ok(w) => w,
            Err(e) => {
                eprintln!("card: {e}");
                self.list.extend(old);
                return;
            }
        };
        let (px, py) = style.pad();
        let (mut w, mut h) = (words.text.width + 2. * px, words.text.height + 2. * py);
        let elsewhere = new["pos"].as_str().is_some_and(|p| ["free", "auto", "empty", "else"].iter().any(|w| p.contains(w)));
        let named = new["pos"].as_str().and_then(|p| named_spot(p, w, h, area, k));
        let by = |key: &str, span: f32| new[key].as_f64().unwrap_or(0.) as f32 / 100. * span;
        let (dx, dy) = (by("dx", area.right - area.left), by("dy", area.bottom - area.top));
        let mut asked = named.or(at.map(|(x, y)| (x - w / 2., y - h / 2.)));
        if asked.is_none()
            && !elsewhere
            && let Some(o) = &old
        {
            asked = Some((o.rect.x + dx, o.rect.y + dy));
        }
        if own && remark && asked.is_none() {
            asked = self.answers_at;
        }
        let others: Vec<Rect> = self.list.iter().map(|c| c.rect.grow(14. * k)).collect();
        let rect = match asked {
            Some((x, y)) => {
                let mut r = inside(Rect { x, y, w, h }, area, k);
                // Never on top of another card: slide down (or up) past it.
                if old.is_none() {
                    for o in &others {
                        if r.shared(*o) > 0.1 * w * h {
                            let below = o.y + o.h;
                            r.y = if below + h < area.bottom - 26. * k { below } else { o.y - h };
                            r = inside(r, area, k);
                        }
                    }
                }
                r
            }
            None => {
                let mut taken = others;
                taken.extend(echo_windows());
                taken.extend(old.as_ref().map(|o| o.rect.grow(14. * k)));
                let ideal = match arrow {
                    Some((x, y)) => {
                        taken.push(Rect { x, y, w: 0., h: 0. }.grow(90. * k));
                        (x, y)
                    }
                    None => (area.left + (area.right - area.left) * 0.66, area.top + (area.bottom - area.top) * 0.28),
                };
                let grid = Grid::grab(area);
                let pull = if arrow.is_some() { 0.5 } else { 0.14 };
                let place = |w: f32, h: f32| free_spot((w, h), area, grid.as_ref(), &taken, pointer(), ideal, pull, k);
                let (mut cost, mut x, mut y) = place(w, h);
                // A narrower card may fit where this one would cover something.
                for narrow in [0.8, 0.64, 0.5] {
                    if cost < 0.16 || style.width > 0. {
                        break;
                    }
                    let mut st = style.clone();
                    let Ok(t) = lay_out(&text, &mut st, area, k, narrow) else { break };
                    let (w2, h2) = (t.text.width + 2. * px, t.text.height + 2. * py);
                    let (c, x2, y2) = place(w2, h2);
                    if st.size == style.size && w2 < w - 1. && c + 0.04 < cost {
                        (cost, x, y, w, h, words) = (c, x2, y2, w2, h2, t);
                    }
                }
                Rect { x, y, w, h }
            }
        };
        let rewrite = old.as_ref().is_none_or(|o| {
            o.text != text || o.style.ink != style.ink || o.style.bg != style.bg || o.style.family != style.family
        });
        if own && !remark {
            // The user changed Echo's answer: the next answers look like that too.
            let mut keep = args.clone();
            for key in ["text", "id", "arrow_x", "arrow_y", "keep"] {
                keep.as_object_mut().map(|o| o.remove(key));
            }
            self.answers = Some(keep);
            if elsewhere || named.is_some() || at.is_some() || dx != 0. || dy != 0. {
                self.answers_at = Some((rect.x, rect.y));
            }
        }
        let arrow = arrow.or(old.as_ref().and_then(|o| o.arrow));
        let mut card = Card {
            id,
            text,
            args,
            words,
            k,
            rect,
            body: (w, h),
            born: if rewrite { now } else { f64::NEG_INFINITY },
            change: None,
            end,
            closing: None,
            question: false,
            remark,
            hovering: false,
            over_x: false,
            drag: None,
            press_x: false,
            arrow,
            mapping: old.as_ref().and_then(|o| o.mapping),
            arrow_dirty: arrow.is_some(),
            dirty: true,
            window: None,
            failed: 0,
            again: f64::NEG_INFINITY,
            style,
        };
        if rewrite {
            card.body = card.size_at(0);
        }
        if let Some(mut o) = old {
            if !rewrite && (o.rect != rect || o.style.size != card.style.size) {
                card.change = Some(Change { from: if o.change.is_some() { o.pose(now).0 } else { o.rect }, scale: o.style.size / card.style.size, at: now });
            }
            card.window = o.window.take();
            card.hovering = o.hovering;
        }
        if self.list.len() >= 12 {
            let first = self.list.remove(0);
            self.arrows.push((first.id.clone(), None));
        }
        self.list.push(card);
    }

    /// Take one card away, or all of them.
    pub fn hide(&mut self, id: &str, now: f64) {
        for c in &mut self.list {
            if (id.eq_ignore_ascii_case("all") || c.id == id) && c.closing.is_none() {
                c.closing = Some(now);
            }
        }
    }

    /// The user answered, or a new request is being worked on.
    pub fn answered(&mut self, now: f64) {
        for c in self.list.iter_mut().filter(|c| c.question && c.closing.is_none()) {
            c.closing = Some(now);
        }
    }

    /// "Done." right after a task's summary: the check says it, so no card for it.
    pub fn hush(&mut self, now: f64) {
        self.list.retain(|c| !(c.remark && !c.question && now - c.born < 1.));
    }

    /// Echo acts: what it said on the way goes once it could be read.
    pub fn acting(&mut self, now: f64) {
        for c in self.list.iter_mut().filter(|c| c.remark && !c.question) {
            c.end = c.end.min((c.written_at() + 2.5).max(now + 0.2));
        }
    }

    pub fn tick(&mut self, now: f64, dt: f64, pointer: (f64, f64), acting: bool) {
        if self.list.is_empty() {
            return;
        }
        let cross = CROSS.get();
        let pressed: Vec<isize> = PRESSED.with_borrow_mut(|p| p.extract_if(.., |h| *h != cross).collect());
        // SAFETY: reads the state of the left button.
        let held = unsafe { GetAsyncKeyState(VK_LBUTTON.0 as i32) } < 0;
        let raise = now - self.topped > 0.5 && CONFIRMS_OPEN.load(Ordering::Relaxed) == 0;
        if raise {
            self.topped = now;
        }
        let mut over_x = false;
        for c in &mut self.list {
            let mine = c.window.as_ref().map(|(h, _)| h.0 as isize);
            let hit = !acting && c.closing.is_none() && c.change.is_none() && c.near(pointer);
            if hit != c.hovering && c.drag.is_none() {
                c.hovering = hit;
                c.dirty = true;
            }
            c.take_mouse(c.hovering);
            let on = c.hovering && c.drag.is_none() && c.on_x(pointer);
            if on != c.over_x {
                c.over_x = on;
                c.dirty = true;
            }
            over_x |= on;
            if mine.is_some_and(|m| pressed.contains(&m)) && c.hovering {
                if on {
                    c.press_x = true;
                } else {
                    c.drag = Some((pointer.0 as f32 - c.rect.x, pointer.1 as f32 - c.rect.y));
                }
            }
            if let Some((gx, gy)) = c.drag {
                let area = WorkArea::for_point(pointer);
                let to = inside(Rect { x: pointer.0 as f32 - gx, y: pointer.1 as f32 - gy, ..c.rect }, area, c.k);
                if to != c.rect {
                    c.rect = to;
                    c.arrow_dirty = c.arrow.is_some();
                    c.dirty = true;
                    if c.id == ANSWER {
                        self.answers_at = Some((to.x, to.y));
                    }
                }
                if !held {
                    c.drag = None;
                }
            }
            if c.press_x && !held {
                c.press_x = false;
                if on {
                    c.closing = Some(now);
                }
            }
            if c.hovering {
                c.end = c.end.max(now + 2.5); // never while the user reads it
            }
            if now >= c.end && c.closing.is_none() {
                c.closing = Some(now);
            }
            if c.arrow_dirty {
                c.arrow_dirty = false;
                self.arrows.push((c.id.clone(), c.arrow_ink()));
            }
            if c.closing.is_some() && c.arrow.take().is_some() {
                self.arrows.push((c.id.clone(), None));
            }
            let moving = c.animating(now);
            c.step(now, dt);
            if (moving || c.dirty) && now >= c.again {
                match c.show(now) {
                    Ok(()) => c.failed = 0,
                    Err(e) => {
                        c.failed += 1;
                        if c.failed == 1 {
                            eprintln!("card: {e}, at {:.0} x {:.0}", c.rect.w, c.rect.h);
                        }
                        // All of it new the next time: Windows can be short of something for a moment.
                        if let Some((hwnd, _)) = c.window.take() {
                            destroy(hwnd);
                        }
                        c.dirty = true;
                        c.again = now + 0.3 * c.failed as f64;
                        if c.failed >= TRIES {
                            // The bridge shows the words in Echo's bar instead (freefall_service.CARD_LOST).
                            eprintln!("card not shown{}: {e}", if c.remark || c.id == ANSWER { " (answer)" } else { "" });
                            c.closing = Some(f64::NEG_INFINITY);
                        }
                    }
                }
            }
            if raise && let Some((h, _)) = &c.window {
                on_top(*h);
            }
        }
        OVER_X.set(over_x);
        self.list.retain(|c| c.closing.is_none_or(|t| now - t < CLOSE_S));
    }
}

/// Takes a card's arrow off the drawing layer.
pub(super) fn no_arrow(id: &str) -> Ink {
    let mapping = freefall_client_core::plan::Mapping { frame: [1, 1], region: [0., 0., 0., 0.] };
    Ink { shape: "erase".into(), args: serde_json::json!({ "id": format!("{id} arrow") }), mapping, ttl_ms: 100 }
}

impl Card {
    /// The arrow from the card's nearest edge to its point, for the drawing layer.
    fn arrow_ink(&self) -> Option<Ink> {
        let (ax, ay) = self.arrow?;
        let r = self.rect;
        let (x, y) = (ax.clamp(r.x, r.x + r.w), ay.clamp(r.y, r.y + r.h));
        let gap = 10. * self.k;
        let d = (ax - x).hypot(ay - y);
        if d < 3. * gap {
            return None;
        }
        let (ux, uy) = ((ax - x) / d, (ay - y) / d);
        // In the picture's own points, like every other drawing.
        let map = self.mapping?;
        let p = |v: f32, i: usize| ((v as f64 - map.region[i]) * map.frame[i] as f64 / map.region[i + 2]).round();
        Some(Ink {
            shape: "arrow".into(),
            args: serde_json::json!({
                "id": format!("{} arrow", self.id), "keep": true,
                "color": self.args["color"].as_str().filter(|c| color(c).is_some()).map_or("echo".to_string(),
                    |c| format!("#{:06x}", color(c).unwrap_or(0xeb6ea3))),
                "x1": p(x + ux * gap, 0), "y1": p(y + uy * gap, 1),
                "x2": p(ax - ux * gap, 0), "y2": p(ay - uy * gap, 1),
            }),
            mapping: map,
            ttl_ms: 600_000,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const AREA: WorkArea = WorkArea { left: 0., top: 0., right: 1600., bottom: 860. };

    fn put(cards: &mut Cards, args: Value, now: f64) {
        let at = args["x"].as_f64().zip(args["y"].as_f64()).map(|(x, y)| (x as f32, y as f32));
        cards.put(&args, AREA, at, None, now + 600., false, now);
    }

    /// Run by hand on the PC in question: which windows Windows keeps out of pictures.
    /// `cargo test -p freefall-windows --lib what_windows_keeps_out -- --ignored --nocapture`
    #[test]
    #[ignore = "shows what this Windows does, checks nothing"]
    fn what_windows_keeps_out_of_pictures() {
        use windows::Win32::UI::WindowsAndMessaging::GetWindowDisplayAffinity;
        let _ = super::super::super::init();
        let make = |ex| {
            // SAFETY: a small hidden window of this thread, destroyed below.
            unsafe { CreateWindowExW(ex, w!("STATIC"), w!("Echo probe"), WS_POPUP, 0, 0, 40, 40, None, None, None, None) }.unwrap()
        };
        let keep = |h| unsafe { SetWindowDisplayAffinity(h, WDA_EXCLUDEFROMCAPTURE) };
        let now = |h| {
            let mut a = 0u32;
            // SAFETY: valid out pointer.
            unsafe { GetWindowDisplayAffinity(h, &mut a) }.map(|_| a)
        };
        let plain = WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE;
        let s = Surface::new(40, 40).unwrap();
        let h = make(plain | WS_EX_LAYERED);
        println!("layered, before it is drawn: {:?}", keep(h));
        println!("layered, draw: {:?}, then: {:?}, now {:?}", s.present(h, 0, 0, 1.), keep(h), now(h));
        // SAFETY: this thread's own windows.
        unsafe { _ = DestroyWindow(h) };
        let h = make(plain);
        println!("plain: {:?}, now {:?}", keep(h), now(h));
        unsafe { SetWindowLongPtrW(h, GWL_EXSTYLE, (plain | WS_EX_LAYERED).0 as isize) };
        println!("plain made layered: now {:?}, draw: {:?}, now {:?}", now(h), s.present(h, 0, 0, 1.), now(h));
        unsafe { _ = DestroyWindow(h) };
    }

    #[test]
    fn a_card_changes_only_what_is_named_and_stays_where_it_is() {
        let _ = super::super::super::init();
        let mut c = Cards::default();
        put(&mut c, serde_json::json!({"id":"tips","text":"One\nTwo\nThree","x":800,"y":400}), 0.);
        let (r, size) = (c.list[0].rect, c.list[0].style.size);
        put(&mut c, serde_json::json!({"id":"tips","font_size":42}), 5.);
        let big = &c.list[0];
        assert_eq!((big.rect.x, big.rect.y), (r.x, r.y));
        assert!(big.rect.w > r.w && big.style.size > size && big.change.is_some());
        assert!(big.typed(5.) == big.words.ends.len(), "a bigger card is not written again");
        put(&mut c, serde_json::json!({"id":"tips","color":"red"}), 9.);
        let red = &c.list[0];
        assert_eq!((red.style.ink, red.style.bg), (0xff3b30, 0xffffff));
        assert_eq!(red.typed(9.), 0, "new colours are written again");
        assert_eq!(red.style.size, 42. * red.k);
        put(&mut c, serde_json::json!({"id":"tips","pos":"bottom-left"}), 12.);
        let low = &c.list[0];
        assert!(low.rect.x < 100. && low.rect.y + low.rect.h > 780. && low.change.is_some());
        assert_eq!(c.list.len(), 1);
    }

    #[test]
    fn colours_that_cannot_be_read_give_way() {
        let of = |v: Value| {
            let s = Style::of(&v, false, 1.);
            (s.ink, s.bg)
        };
        assert_eq!(of(serde_json::json!({})), (0x000000, 0xffffff));
        assert_eq!(of(serde_json::json!({"color":"yellow"})), (0xffd60a, 0x000000));
        assert_eq!(of(serde_json::json!({"color":"white"})), (0xffffff, 0x000000));
        assert_eq!(of(serde_json::json!({"bg":"black"})), (0xffffff, 0x000000));
        assert_eq!(color("#0f0"), Some(0x00ff00));
        assert_eq!(color("echo"), None);
        assert_eq!(family("a handwritten one"), "Segoe Print");
        assert_eq!(family("Arial"), "Arial");
    }

    #[test]
    fn the_free_spot_is_calm_and_empty() {
        // The left two thirds are full of text; the right third is empty.
        let (cols, rows) = (200usize, 107usize);
        let luma: Vec<u8> = (0..cols * rows).map(|i| if i % cols < 130 && (i / cols + i) % 2 == 0 { 200 } else { 20 }).collect();
        let g = Grid::new(&luma, cols, rows, 8.);
        let ideal = (1056., 240.);
        let (_, x, y) = free_spot((400., 160.), AREA, Some(&g), &[], (0., 0.), ideal, 0.14, 1.);
        assert!(x > 1040. && x + 400. < 1600., "{x},{y}");
        let first = Rect { x, y, w: 400., h: 160. };
        let (_, x2, y2) = free_spot((400., 160.), AREA, Some(&g), &[first.grow(14.)], (0., 0.), ideal, 0.14, 1.);
        assert_eq!(first.shared(Rect { x: x2, y: y2, w: 400., h: 160. }), 0.);
        assert!(x2 > 1040.);
        // Nor under the user's pointer.
        let hand = ((x + 200.) as f64, (y + 80.) as f64);
        let (_, x3, y3) = free_spot((400., 160.), AREA, Some(&g), &[], hand, ideal, 0.14, 1.);
        assert!(!Rect { x: x3, y: y3, w: 400., h: 160. }.has(hand));
    }

    #[test]
    fn what_echo_says_leaves_by_itself_and_a_question_waits() {
        let _ = super::super::super::init();
        let mut c = Cards::default();
        c.say("Paris is the capital of France.", 0., (10., 10.));
        c.say("Paris is the capital of France", 1., (10., 10.));
        assert_eq!((c.list.len(), c.list[0].born), (1, 0.), "the same words are not written twice");
        assert!(c.list[0].end > 12. && c.list[0].end < 30.);
        c.acting(10.);
        assert!(c.list[0].end <= 10.2);
        c.say("Which file do you mean?", 11., (10., 10.));
        assert_eq!(c.list.len(), 1);
        assert_eq!(c.list[0].end, 131.);
        c.acting(12.);
        assert_eq!(c.list[0].closing, None);
        c.answered(13.);
        assert_eq!(c.list[0].closing, Some(13.));
        // A look the user asked for stays for the next answers.
        c.say("It is ten past one.", 20., (10., 10.));
        put(&mut c, serde_json::json!({"id":"answer","color":"yellow","font_size":30,"pos":"top-left"}), 21.);
        assert!(!c.list[0].remark);
        let at = (c.list[0].rect.x, c.list[0].rect.y);
        c.say("And now it is eleven past one.", 40., (10., 10.));
        assert_eq!((c.list[0].style.ink, c.list[0].style.size), (0xffd60a, 30. * c.list[0].k));
        assert_eq!((c.list[0].rect.x, c.list[0].rect.y), at);
        c.hide("all", 50.);
        assert!(c.list.iter().all(|c| c.closing.is_some()));
    }

    #[test]
    fn a_very_long_text_fits_the_screen() {
        let _ = super::super::super::init();
        let mut c = Cards::default();
        put(&mut c, serde_json::json!({"id":"n","text":"many words here ".repeat(125)}), 0.);
        let r = c.list[0].rect;
        assert!(r.x >= 0. && r.y >= 0. && r.x + r.w <= 1600. && r.y + r.h <= 860., "{r:?}");
    }

    /// Pictures of a card's life, for a person to look at:
    /// `ECHO_PREVIEWS=<folder> cargo test --lib card_frames -- --ignored`
    #[test]
    #[ignore]
    fn card_frames() {
        let _ = super::super::super::init();
        let dir = std::path::PathBuf::from(std::env::var("ECHO_PREVIEWS").expect("set ECHO_PREVIEWS=<folder>"));
        let tips = "1. Use fresh, whole beans\n2. Grind just before brewing\n3. Use clean, filtered water";
        type Setup = fn(&mut Cards, &str) -> Vec<f64>;
        let scenes: &[(&str, Setup)] = &[
            ("write", |c, tips| {
                put(c, serde_json::json!({"id":"n","text":tips,"x":330,"y":190}), 0.);
                vec![0.1, 0.3, 0.8, 1.2, 1.6, 4.0]
            }),
            ("bigger", |c, tips| {
                put(c, serde_json::json!({"id":"n","text":tips,"x":290,"y":160}), -9.);
                put(c, serde_json::json!({"id":"n","font_size":42}), 0.);
                vec![0.15, 0.45, 0.7, 2.0]
            }),
            ("red", |c, tips| {
                put(c, serde_json::json!({"id":"n","text":tips,"x":330,"y":190,"color":"red"}), 0.);
                vec![0.6, 4.0]
            }),
            ("hand", |c, tips| {
                put(c, serde_json::json!({"id":"n","text":tips,"x":330,"y":190,"font":"handwritten","bg":"cream","color":"navy"}), 0.);
                vec![4.0]
            }),
            ("remark", |c, _| {
                c.put(&serde_json::json!({"id":"answer","text":"It is ten past one in the morning."}), AREA, Some((300., 190.)), None, 99., true, 0.);
                vec![0.2, 1.6, 4.0]
            }),
            ("long", |c, _| {
                c.put(&serde_json::json!({"id":"answer","text":"A cappuccino is one part espresso, one part steamed milk and one part milk foam. A latte has more milk and only a thin layer of foam, so it tastes milder."}), AREA, Some((330., 190.)), None, 99., true, 0.);
                vec![4.0]
            }),
        ];
        for dark in [true, false] {
            for (name, setup) in scenes {
                let mut c = Cards::default();
                let times = setup(&mut c, tips);
                let mut t = 0.;
                let mut shots = times.into_iter().peekable();
                while let Some(&next) = shots.peek() {
                    t += 1. / 60.;
                    let card = &mut c.list[0];
                    card.hovering = t > 3.;
                    card.step(t, 1. / 60.);
                    if t < next {
                        continue;
                    }
                    shots.next();
                    let mut s = Surface::new_software(720, 380).unwrap();
                    s.draw(|pen| {
                        pen.round_rect(0., 0., 720., 380., 0., pen.solid(Rgba::hex(if dark { 0x181818 } else { 0xeef0f4 }, 1.)));
                        c.list[0].draw(pen, (0., 0.), t);
                        Ok(())
                    })
                    .unwrap();
                    let tone = if dark { "dark" } else { "light" };
                    paint::save_png(&s, &dir.join(format!("card-{name}-{tone}-{:03}.png", (next * 100.) as i32))).unwrap();
                }
            }
        }
    }
}
