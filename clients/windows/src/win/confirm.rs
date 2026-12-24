//! Echo: the confirmation pill on Windows: a capsule with a countdown ring,
//! what Echo wants to do, how long until it answers no by itself, then Deny
//! and Allow. It sits where the companion's label pill is (else at the bottom
//! of the screen); hovering pauses the countdown, and running out answers no.
//!
//! Safety: the window never takes keyboard focus (WS_EX_NOACTIVATE), so a
//! key press cannot answer it; a click that Freefall itself injected (its
//! SendInput tag) is ignored, so the agent can never approve its own line;
//! and the window is excluded from screen capture, so the model never sees
//! it. Each pill runs its own thread and message loop; the session polls
//! the answer and can close it (answered elsewhere, or Esc twice).

use std::cell::RefCell;
use std::sync::atomic::Ordering;
use std::sync::{Arc, Mutex, Once};
use std::time::Instant;

use freefall_client_core::safety::{ConfirmAnswer, Confirmer, EVENT_TAG, PendingConfirm};
use windows::Win32::Foundation::{HWND, LPARAM, LRESULT, POINT, RECT, WPARAM};
use windows::Win32::System::Diagnostics::Debug::MessageBeep;
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::UI::WindowsAndMessaging::{
    CreateWindowExW, DefWindowProcW, DestroyWindow, DispatchMessageW, GetCursorPos, GetMessageExtraInfo, GetMessageW,
    IDC_ARROW, IDC_HAND, KillTimer, LoadCursorW, MB_ICONQUESTION, MSG, PostMessageW, PostQuitMessage, RegisterClassW,
    SPI_GETWORKAREA, SW_SHOWNOACTIVATE, SYSTEM_PARAMETERS_INFO_UPDATE_FLAGS, SetCursor, SetTimer,
    SetWindowDisplayAffinity, ShowWindow, SystemParametersInfoW, TranslateMessage, WDA_EXCLUDEFROMCAPTURE, WM_CLOSE,
    WM_DESTROY, WM_LBUTTONDOWN, WM_LBUTTONUP, WM_SETCURSOR, WM_TIMER, WNDCLASSW, WS_EX_LAYERED, WS_EX_NOACTIVATE,
    WS_EX_TOOLWINDOW, WS_EX_TOPMOST, WS_POPUP,
};
use windows::core::{HSTRING, PCWSTR, w};

use super::overlay::{CONFIRMS_OPEN, PILL_SPOT};
use super::paint::{self, Palette, Pen, Rgba, Surface, Text};

const CLASS: PCWSTR = w!("EchoConfirm");
const TIMER: usize = 7;
const TICK_MS: u32 = 16;
/// Room around the capsule for its shadow, in points.
const MARGIN: f32 = 18.0;
const HEIGHT: f32 = 44.0;
const APPEAR_S: f64 = 0.2;

/// What the session and the pill's thread share.
#[derive(Default)]
struct Shared {
    answer: Option<ConfirmAnswer>,
    hwnd: isize,
    /// Taken off the screen by the session: no answer of its own.
    closed: bool,
    /// Where the Allow and Deny buttons' centres are on screen (for tests).
    buttons: [(i32, i32); 2],
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Button {
    Deny,
    Allow,
}

type Rect = (f32, f32, f32, f32);

/// The pill's layout in window pixels.
struct Layout {
    k: f32,
    pill: Rect,
    ring: (f32, f32),
    summary: (f32, f32),
    meta_x: f32,
    divider_x: f32,
    deny: Rect,
    allow: Rect,
    w: i32,
    h: i32,
}

struct Texts {
    /// The question at start (Eve's branch): no means "asks each time".
    at_start: bool,
    widest_meta: &'static str,
    summary: Text,
    deny: Text,
    allow: Text,
}

/// The pill's own state, on its thread.
struct Dialog {
    shared: Arc<Mutex<Shared>>,
    texts: Texts,
    layout: Layout,
    palette: Palette,
    total: f64,
    remaining: f64,
    last: Instant,
    opened: Instant,
    /// Window top-left when fully shown.
    at: (i32, i32),
    hover: Option<Button>,
    paused: bool,
    pressed: Option<Button>,
}

thread_local! {
    static DIALOG: RefCell<Option<Dialog>> = const { RefCell::new(None) };
    static SURFACE: RefCell<Option<Surface>> = const { RefCell::new(None) };
}

/// The words after the summary: when it answers no by itself.
fn countdown_text(remaining: f64, paused: bool, at_start: bool) -> String {
    if paused {
        "paused".into()
    } else if at_start {
        format!("closes in {} s", remaining.max(0.0).ceil() as u64)
    } else {
        format!("denies in {} s", remaining.max(0.0).ceil() as u64)
    }
}

fn inside(r: Rect, x: f32, y: f32) -> bool {
    x >= r.0 && x < r.0 + r.2 && y >= r.1 && y < r.1 + r.3
}

fn layout(texts: &Texts, k: f32) -> Result<Layout, String> {
    let meta_w = paint::text(texts.widest_meta, 12.0 * k, 400, 200.0 * k, false)?.width;
    let m = MARGIN * k;
    let h = (HEIGHT * k).max(texts.summary.height + 20.0 * k);
    let ring = (m + 8.0 * k + 13.0 * k, m + h / 2.0);
    let summary_x = ring.0 + 13.0 * k + 10.0 * k;
    let meta_x = summary_x + texts.summary.width + 8.0 * k;
    let divider_x = meta_x + meta_w + 10.0 * k;
    let bh = 30.0 * k;
    let by = m + (h - bh) / 2.0;
    let deny_w = texts.deny.width + 28.0 * k;
    let deny = (divider_x + 10.0 * k, by, deny_w, bh);
    let allow_w = texts.allow.width + 28.0 * k;
    let allow = (deny.0 + deny_w + 6.0 * k, by, allow_w, bh);
    let pill_w = allow.0 + allow_w + 7.0 * k - m;
    Ok(Layout {
        k,
        pill: (m, m, pill_w, h),
        ring,
        summary: (summary_x, m + (h - texts.summary.height) / 2.0),
        meta_x,
        divider_x,
        deny,
        allow,
        w: (pill_w + 2.0 * m).ceil() as i32,
        h: (h + 2.0 * m + 6.0 * k).ceil() as i32,
    })
}

fn draw(pen: &Pen, d: &Dialog) -> Result<(), String> {
    let (l, p, k) = (&d.layout, &d.palette, d.layout.k);
    let (x, y, w, h) = l.pill;
    let r = (h / 2.0).min(HEIGHT * k / 2.0);
    pen.shadow(x, y, w, h, r, k);
    pen.round_rect(x, y, w, h, r, pen.solid(p.surface));
    pen.round_rect_line(x, y, w, h, r, p.hairline, 1.0);
    // The countdown ring with the seconds left in it.
    let frac = if d.total > 0.0 {
        (d.remaining / d.total) as f32
    } else {
        0.0
    };
    let track = if d.paused {
        p.hold.alpha(0.25)
    } else {
        p.ink.alpha(0.12)
    };
    pen.ring(l.ring.0, l.ring.1, 11.0 * k, track, 2.4 * k);
    pen.arc(l.ring.0, l.ring.1, 11.0 * k, frac, p.hold, 2.4 * k);
    let secs = paint::text(
        &format!("{}", d.remaining.max(0.0).ceil() as u64),
        11.0 * k,
        700,
        40.0 * k,
        false,
    )?;
    pen.text(
        &secs,
        l.ring.0 - secs.width / 2.0,
        l.ring.1 - secs.height / 2.0,
        pen.solid(p.ink),
    );
    pen.text(&d.texts.summary, l.summary.0, l.summary.1, pen.solid(p.ink));
    let meta = paint::text(&countdown_text(d.remaining, d.paused, d.texts.at_start), 12.0 * k, 400, 200.0 * k, false)?;
    let meta_color = if d.paused { p.hold_deep } else { p.ink2 };
    pen.text(&meta, l.meta_x, y + (h - meta.height) / 2.0, pen.solid(meta_color));
    pen.line(
        paint::v(l.divider_x, y + h / 2.0 - 10.0 * k),
        paint::v(l.divider_x, y + h / 2.0 + 10.0 * k),
        p.hairline_strong,
        1.0,
    );
    // Deny: a quiet capsule; Allow: Echo's pink-to-purple gradient capsule.
    let state = |b: Button| (d.hover == Some(b), d.pressed == Some(b));
    let (hov, prs) = state(Button::Deny);
    let (bx, by, bw, bh) = l.deny;
    let fill = p.ink.alpha(if prs {
        0.16
    } else if hov {
        0.11
    } else {
        0.07
    });
    pen.round_rect(bx, by, bw, bh, bh / 2.0, pen.solid(fill));
    let t = &d.texts.deny;
    pen.text(
        t,
        bx + (bw - t.width) / 2.0,
        by + (bh - t.height) / 2.0,
        pen.solid(p.ink),
    );
    let (hov, prs) = state(Button::Allow);
    let (ax, ay, aw, ah) = l.allow;
    let stops = p.primary_button_stops(hov, prs);
    let allow_brush = pen.linear(paint::v(ax, ay), paint::v(ax + aw, ay + ah), &stops);
    pen.round_rect(ax, ay, aw, ah, ah / 2.0, allow_brush);
    let t = &d.texts.allow;
    let white = Rgba(1.0, 1.0, 1.0, 1.0);
    pen.text(
        t,
        ax + (aw - t.width) / 2.0,
        ay + (ah - t.height) / 2.0,
        pen.solid(white),
    );
    Ok(())
}

/// Settle once (the first answer wins) and close the window.
fn finish(hwnd: HWND, answer: ConfirmAnswer) {
    let shared = DIALOG.with(|d| d.try_borrow().ok().and_then(|d| d.as_ref().map(|d| d.shared.clone())));
    if let Some(shared) = shared
        && let Ok(mut s) = shared.lock()
        && s.answer.is_none()
        && !s.closed
    {
        s.answer = Some(answer);
    }
    // SAFETY: our own window, on its own thread.
    let _ = unsafe { DestroyWindow(hwnd) };
}

unsafe extern "system" fn wndproc(hwnd: HWND, msg: u32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    // A panic must not cross into Windows: that aborts the whole client,
    // possibly with keys still held. A fault here closes the pill as no.
    std::panic::catch_unwind(|| handle(hwnd, msg, wparam, lparam)).unwrap_or_else(|_| {
        if let Some(shared) = DIALOG.with(|d| d.try_borrow().ok().and_then(|d| d.as_ref().map(|d| d.shared.clone())))
            && let Ok(mut s) = shared.lock()
        {
            s.answer.get_or_insert(ConfirmAnswer::Denied);
        }
        // SAFETY: our own window, on its own thread.
        unsafe {
            let _ = DestroyWindow(hwnd);
        }
        LRESULT(0)
    })
}

/// The cursor in window pixels (shown position).
fn cursor_in(d: &Dialog) -> Option<(f32, f32)> {
    let mut c = POINT::default();
    // SAFETY: reads into a local.
    unsafe { GetCursorPos(&mut c) }.ok()?;
    Some(((c.x - d.at.0) as f32, (c.y - d.at.1) as f32))
}

fn button_at(d: &Dialog, x: f32, y: f32) -> Option<Button> {
    if inside(d.layout.allow, x, y) {
        Some(Button::Allow)
    } else if inside(d.layout.deny, x, y) {
        Some(Button::Deny)
    } else {
        None
    }
}

fn injected() -> bool {
    // A click Freefall injected carries its tag: never an answer.
    // SAFETY: reads the extra info of this thread's last input message.
    unsafe { GetMessageExtraInfo() }.0 as i64 == EVENT_TAG
}

/// One frame: count down (unless the pointer is on the pill), redraw, and
/// say whether time ran out.
fn tick(hwnd: HWND) -> bool {
    let step = DIALOG.with(|d| {
        let mut d = d.try_borrow_mut().ok()?;
        let d = d.as_mut()?;
        let now = Instant::now();
        let cursor = cursor_in(d);
        d.paused = cursor.is_some_and(|(x, y)| inside(d.layout.pill, x, y));
        d.hover = cursor.and_then(|(x, y)| button_at(d, x, y));
        if !d.paused {
            d.remaining -= now.duration_since(d.last).as_secs_f64();
        }
        d.last = now;
        // Appear: fade in and rise 8 points.
        let u = (now.duration_since(d.opened).as_secs_f64() / APPEAR_S).min(1.0);
        let ease = 1.0 - (1.0 - u).powi(3);
        let rise = ((1.0 - ease) * 8.0 * d.layout.k as f64).round() as i32;
        Some((d.remaining <= 0.0 && d.total > 0.0, d.at, rise, ease as f32))
    });
    let Some((expired, at, rise, opacity)) = step else {
        return false;
    };
    DIALOG.with(|d| {
        SURFACE.with(|s| {
            let d = d.try_borrow().ok()?;
            let d = d.as_ref()?;
            let mut s = s.try_borrow_mut().ok()?;
            let s = s.as_mut()?;
            s.draw(|pen| draw(pen, d)).ok()?;
            s.present(hwnd, at.0, at.1 + rise, opacity).ok()
        })
    });
    expired
}

fn handle(hwnd: HWND, msg: u32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    match msg {
        WM_LBUTTONDOWN => {
            if !injected() {
                DIALOG.with(|d| {
                    if let Ok(mut d) = d.try_borrow_mut()
                        && let Some(d) = d.as_mut()
                    {
                        d.pressed = cursor_in(d).and_then(|(x, y)| button_at(d, x, y));
                    }
                });
            }
            LRESULT(0)
        }
        WM_LBUTTONUP => {
            if injected() {
                return LRESULT(0);
            }
            let clicked = DIALOG.with(|d| {
                let mut d = d.try_borrow_mut().ok()?;
                let d = d.as_mut()?;
                let down = d.pressed.take()?;
                let (x, y) = cursor_in(d)?;
                (button_at(d, x, y) == Some(down)).then_some(down)
            });
            match clicked {
                Some(Button::Allow) => finish(hwnd, ConfirmAnswer::Approved),
                Some(Button::Deny) => finish(hwnd, ConfirmAnswer::Denied),
                None => {}
            }
            LRESULT(0)
        }
        WM_SETCURSOR => {
            let on_button = DIALOG.with(|d| {
                d.try_borrow()
                    .ok()
                    .and_then(|d| {
                        d.as_ref()
                            .and_then(|d| cursor_in(d).and_then(|(x, y)| button_at(d, x, y)))
                    })
                    .is_some()
            });
            // SAFETY: system cursors.
            unsafe {
                let _ = SetCursor(LoadCursorW(None, if on_button { IDC_HAND } else { IDC_ARROW }).ok());
            }
            LRESULT(1)
        }
        WM_TIMER => {
            if tick(hwnd) {
                finish(hwnd, ConfirmAnswer::TimedOut);
            }
            LRESULT(0)
        }
        WM_CLOSE => {
            // Closed by the session (or Alt+F4 on it): no, unless already answered.
            finish(hwnd, ConfirmAnswer::Denied);
            LRESULT(0)
        }
        WM_DESTROY => {
            // SAFETY: our timer, our thread.
            unsafe {
                let _ = KillTimer(Some(hwnd), TIMER);
                PostQuitMessage(0);
            }
            LRESULT(0)
        }
        // SAFETY: default handling for everything else.
        _ => unsafe { DefWindowProcW(hwnd, msg, wparam, lparam) },
    }
}

fn register() -> Result<(), String> {
    static ONCE: Once = Once::new();
    static mut OK: bool = false;
    ONCE.call_once(|| {
        // SAFETY: registering a window class with a static name and our wndproc.
        unsafe {
            let Ok(instance) = GetModuleHandleW(None) else { return };
            let class = WNDCLASSW {
                lpfnWndProc: Some(wndproc),
                hInstance: instance.into(),
                hCursor: LoadCursorW(None, IDC_ARROW).unwrap_or_default(),
                lpszClassName: CLASS,
                ..Default::default()
            };
            if RegisterClassW(&class) != 0 {
                OK = true;
            }
        }
    });
    // SAFETY: written once inside call_once, read after it.
    if unsafe { OK } {
        Ok(())
    } else {
        Err("confirm: could not register the pill class".into())
    }
}

fn texts(summary: &str, k: f32, at_start: bool) -> Result<Texts, String> {
    let shown: String = summary.chars().take(240).collect();
    Ok(Texts {
        at_start,
        widest_meta: if at_start { "closes in 100 s" } else { "denies in 10 s" },
        summary: paint::text(&shown, 13.5 * k, 600, 420.0 * k, at_start)?,
        deny: paint::text(if at_start { "Ask each time" } else { "Deny" }, 13.0 * k, 600, 120.0 * k, false)?,
        allow: paint::text("Allow", 13.0 * k, 600, 120.0 * k, false)?,
    })
}

/// Where the window goes: centred on the companion's label pill if it
/// shows, else at the bottom centre of the work area; always on screen.
/// The question at start goes to the top of the screen: another question or
/// the companion's label may come at the bottom while it is still there.
fn place(w: i32, h: i32, k: f32, at_start: bool) -> (i32, i32) {
    let mut work = RECT::default();
    // SAFETY: reads the work area into a local.
    unsafe {
        let _ = SystemParametersInfoW(
            SPI_GETWORKAREA,
            0,
            Some(&mut work as *mut RECT as *mut _),
            SYSTEM_PARAMETERS_INFO_UPDATE_FLAGS(0),
        );
    }
    let spot = PILL_SPOT.lock().ok().and_then(|s| *s);
    let (x, y) = match spot {
        _ if at_start => (work.left + (work.right - work.left - w) / 2, work.top + (8.0 * k) as i32),
        Some((cx, cy)) => (cx - w / 2, cy - h / 2),
        None => (
            work.left + (work.right - work.left - w) / 2,
            work.bottom - h - (24.0 * k) as i32,
        ),
    };
    (
        x.clamp(work.left, (work.right - w).max(work.left)),
        y.clamp(work.top, (work.bottom - h).max(work.top)),
    )
}

/// Build the window and run its message loop until it is answered or closed.
fn run(summary: String, seconds: f64, at_start: bool, shared: Arc<Mutex<Shared>>) -> Result<(), String> {
    register()?;
    let k = paint::scale();
    let texts = texts(&summary, k, at_start)?;
    let layout = layout(&texts, k)?;
    let (w, h) = (layout.w, layout.h);
    let surface = Surface::new(w, h)?;
    let at = place(w, h, k, at_start);
    // SAFETY: Win32 window creation and a message loop on this thread; every
    // handle created here is destroyed before the thread ends.
    unsafe {
        let instance = GetModuleHandleW(None).map_err(|e| format!("confirm: {e}"))?;
        let title = HSTRING::from(if at_start {
            summary.clone()
        } else {
            format!("Echo wants to: {summary}")
        });
        let hwnd = CreateWindowExW(
            WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
            CLASS,
            &title,
            WS_POPUP,
            at.0,
            at.1,
            w,
            h,
            None,
            None,
            Some(instance.into()),
            None,
        )
        .map_err(|e| format!("confirm: could not create the pill ({e})"))?;
        // Never in the frames the model sees (Windows 10 2004 and later).
        let _ = SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE);
        // The question at start leaves the companion's label and the cards as they are.
        CONFIRMS_OPEN.fetch_add(usize::from(!at_start), Ordering::Relaxed);
        SURFACE.with(|s| *s.borrow_mut() = Some(surface));
        DIALOG.with(|d| {
            *d.borrow_mut() = Some(Dialog {
                shared: shared.clone(),
                texts,
                layout,
                palette: Palette::current(),
                total: seconds,
                remaining: seconds,
                last: Instant::now(),
                opened: Instant::now(),
                at,
                hover: None,
                paused: false,
                pressed: None,
            })
        });
        if let Ok(mut sh) = shared.lock() {
            sh.hwnd = hwnd.0 as isize;
            let centre = |r: Rect| (at.0 + (r.0 + r.2 / 2.0) as i32, at.1 + (r.1 + r.3 / 2.0) as i32);
            DIALOG.with(|d| {
                if let Some(d) = d.borrow().as_ref() {
                    sh.buttons = [centre(d.layout.allow), centre(d.layout.deny)];
                }
            });
            // Closed before the window existed: go away at once.
            if sh.closed {
                let _ = PostMessageW(Some(hwnd), WM_CLOSE, WPARAM(0), LPARAM(0));
            }
        }
        // The first frame, then show it (a layered window shows what was presented).
        let _ = tick(hwnd);
        let _ = ShowWindow(hwnd, SW_SHOWNOACTIVATE);
        let _ = SetTimer(Some(hwnd), TIMER, TICK_MS, None);
        let _ = MessageBeep(MB_ICONQUESTION);
        let mut msg = MSG::default();
        while GetMessageW(&mut msg, None, 0, 0).0 > 0 {
            let _ = TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
        CONFIRMS_OPEN.fetch_sub(usize::from(!at_start), Ordering::Relaxed);
        DIALOG.with(|d| d.borrow_mut().take());
        SURFACE.with(|s| s.borrow_mut().take());
    }
    // The loop ended without an answer (it cannot normally): no.
    if let Ok(mut s) = shared.lock()
        && s.answer.is_none()
        && !s.closed
    {
        s.answer = Some(ConfirmAnswer::Denied);
    }
    Ok(())
}

/// The Windows confirmer: one pill thread per question.
#[derive(Default)]
pub struct WinConfirmer;

struct WinPending {
    shared: Arc<Mutex<Shared>>,
}

impl PendingConfirm for WinPending {
    fn answer(&mut self) -> Option<ConfirmAnswer> {
        self.shared
            .lock()
            .ok()
            .and_then(|s| if s.closed { None } else { s.answer })
    }
    fn close(&mut self) {
        let hwnd = match self.shared.lock() {
            Ok(mut s) => {
                s.closed = true;
                s.hwnd
            }
            Err(_) => 0,
        };
        if hwnd != 0 {
            // SAFETY: posting to the pill's window; a destroyed one fails harmlessly.
            let _ = unsafe { PostMessageW(Some(HWND(hwnd as *mut _)), WM_CLOSE, WPARAM(0), LPARAM(0)) };
        }
    }
}

impl Drop for WinPending {
    fn drop(&mut self) {
        // A question the session dropped never stays on screen.
        self.close();
    }
}

impl Confirmer for WinConfirmer {
    fn ask(&mut self, summary: &str, seconds: f64) -> Result<Box<dyn PendingConfirm>, String> {
        open(summary, seconds, false)
    }
    fn ask_session(&mut self, summary: &str, seconds: f64) -> Result<Box<dyn PendingConfirm>, String> {
        open(summary, seconds, true)
    }
}

fn open(summary: &str, seconds: f64, at_start: bool) -> Result<Box<dyn PendingConfirm>, String> {
        let shared = Arc::new(Mutex::new(Shared::default()));
        let (summary, s2) = (summary.to_string(), shared.clone());
        std::thread::Builder::new()
            .name("echo-confirm".into())
            .spawn(move || {
                let _ = super::init();
                if let Err(e) = run(summary, seconds, at_start, s2.clone()) {
                    eprintln!("{e}");
                    if let Ok(mut s) = s2.lock() {
                        s.answer.get_or_insert(ConfirmAnswer::Denied);
                    }
                }
            })
            .map_err(|e| format!("confirm: no pill thread ({e})"))?;
        Ok(Box::new(WinPending { shared }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_countdown_says_when_it_denies_and_when_it_is_paused() {
        assert_eq!(countdown_text(9.2, false, false), "denies in 10 s");
        assert_eq!(countdown_text(-1.0, false, false), "denies in 0 s");
        assert_eq!(countdown_text(4.0, true, false), "paused");
        assert_eq!(countdown_text(99.5, false, true), "closes in 100 s");
    }

    /// Eve's branch: the question at start is long: all of it is there to
    /// read, inside the pill, and its "no" says what it means.
    #[test]
    fn the_question_at_start_shows_all_its_words() {
        let _ = super::super::init();
        let q = "For this session, may Echo read files in your folders and close programs without asking each time? \
                 What it reads goes to your chosen AI provider.";
        let one = texts("Press return in Notepad", 1.0, false).unwrap();
        let t = texts(q, 1.0, true).unwrap();
        assert!(t.summary.height > 1.5 * one.summary.height);
        let l = layout(&t, 1.0).unwrap();
        let (px, py, pw, ph) = l.pill;
        assert!(t.summary.height < ph);
        assert!(l.summary.1 >= py && l.summary.1 + t.summary.height <= py + ph);
        assert!(l.deny.0 + l.deny.2 <= l.allow.0 && l.allow.0 + l.allow.2 <= px + pw);
        assert!(t.deny.width < l.deny.2);
    }

    #[test]
    fn the_buttons_sit_inside_the_pill_and_apart() {
        let _ = super::super::init();
        let t = texts("Press return in Notepad", 1.0, false).unwrap();
        let l = layout(&t, 1.0).unwrap();
        let (px, _, pw, _) = l.pill;
        assert!(l.deny.0 + l.deny.2 <= l.allow.0);
        assert!(l.allow.0 + l.allow.2 <= px + pw);
        assert!(l.summary.0 > l.ring.0);
        assert!(l.w as f32 >= pw + 2.0 * MARGIN);
    }

    #[test]
    fn offscreen_confirm_pill_renders_to_png() {
        let _ = super::super::init();
        let k = 2.0;
        for (dark, hover) in [(false, None), (false, Some(Button::Allow)), (true, None)] {
            let t = texts("Press return to send the message", k, false).unwrap();
            let l = layout(&t, k).unwrap();
            let (w, h) = (l.w, l.h);
            let d = Dialog {
                shared: Arc::new(Mutex::new(Shared::default())),
                texts: t,
                layout: l,
                palette: Palette::new(dark),
                total: 10.0,
                remaining: 6.4,
                last: Instant::now(),
                opened: Instant::now(),
                at: (0, 0),
                hover,
                paused: hover.is_some(),
                pressed: None,
            };
            let mut s = Surface::new_software(w, h).unwrap();
            let bg = if dark {
                Rgba::hex(0x202124, 1.0)
            } else {
                Rgba::hex(0xE8EAED, 1.0)
            };
            s.draw(|pen| {
                pen.round_rect(0.0, 0.0, w as f32, h as f32, 0.0, pen.solid(bg));
                draw(pen, &d)
            })
            .unwrap();
            let png = s.encode_png().unwrap();
            assert_eq!(&png[..8], b"\x89PNG\r\n\x1a\n");
            if let Ok(dir) = std::env::var("ECHO_CONFIRM_PREVIEWS") {
                let name = format!(
                    "confirm-{}{}.png",
                    if dark { "dark" } else { "light" },
                    if hover.is_some() { "-hover" } else { "" }
                );
                paint::save_png(&s, &std::path::PathBuf::from(dir).join(name)).unwrap();
            }
        }
    }

    /// Pictures of the pill, for a person to look at:
    /// `ECHO_SNAPSHOTS=<folder> cargo test -- --ignored snapshots`.
    #[test]
    #[ignore]
    fn snapshots() {
        let _ = super::super::init();
        let dir = std::path::PathBuf::from(std::env::var("ECHO_SNAPSHOTS").unwrap());
        let k = paint::scale();
        for (dark, hover) in [(false, None), (false, Some(Button::Allow)), (true, None)] {
            let t = texts("Press return to send the message in WhatsApp", k, false).unwrap();
            let l = layout(&t, k).unwrap();
            let (w, h) = (l.w, l.h);
            let d = Dialog {
                shared: Arc::new(Mutex::new(Shared::default())),
                texts: t,
                layout: l,
                palette: Palette::new(dark),
                total: 10.0,
                remaining: 6.4,
                last: Instant::now(),
                opened: Instant::now(),
                at: (0, 0),
                hover,
                paused: hover.is_some(),
                pressed: None,
            };
            let mut s = Surface::new(w, h).unwrap();
            let bg = if dark {
                Rgba::hex(0x202124, 1.0)
            } else {
                Rgba::hex(0xE8EAED, 1.0)
            };
            s.draw(|pen| {
                pen.round_rect(0.0, 0.0, w as f32, h as f32, 0.0, pen.solid(bg));
                draw(pen, &d)
            })
            .unwrap();
            let name = format!(
                "confirm-{}{}.bmp",
                if dark { "dark" } else { "light" },
                if hover.is_some() { "-hover" } else { "" }
            );
            paint::save_bmp(&s, &dir.join(name));
        }
    }

    fn wait_answer(p: &mut Box<dyn PendingConfirm>, secs: f64) -> Option<ConfirmAnswer> {
        let end = Instant::now() + std::time::Duration::from_secs_f64(secs);
        while Instant::now() < end {
            if let Some(a) = p.answer() {
                return Some(a);
            }
            std::thread::sleep(std::time::Duration::from_millis(20));
        }
        None
    }

    /// A real pill (it shows for a moment at the bottom of the screen):
    /// the countdown repaints every tick and running out answers no.
    #[test]
    fn a_real_dialog_times_out_to_no() {
        // The pointer on the pill pauses the countdown: keep it away.
        // SAFETY: moves the pointer to the screen's corner.
        unsafe {
            let _ = windows::Win32::UI::WindowsAndMessaging::SetCursorPos(5, 5);
        }
        let mut p = WinConfirmer.ask("press return (test only)", 0.6).unwrap();
        assert_eq!(wait_answer(&mut p, 5.0), Some(ConfirmAnswer::TimedOut));
    }

    fn click(x: i32, y: i32, tag: usize) {
        use windows::Win32::UI::Input::KeyboardAndMouse::{
            INPUT, INPUT_0, INPUT_MOUSE, MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, MOUSEINPUT, SendInput,
        };
        use windows::Win32::UI::WindowsAndMessaging::SetCursorPos;
        let ev = |flags| INPUT {
            r#type: INPUT_MOUSE,
            Anonymous: INPUT_0 {
                mi: MOUSEINPUT {
                    dwFlags: flags,
                    dwExtraInfo: tag,
                    ..Default::default()
                },
            },
        };
        // SAFETY: moves the pointer and clicks (a test the person runs).
        unsafe {
            let _ = SetCursorPos(x, y);
            std::thread::sleep(std::time::Duration::from_millis(120));
            SendInput(
                &[ev(MOUSEEVENTF_LEFTDOWN), ev(MOUSEEVENTF_LEFTUP)],
                std::mem::size_of::<INPUT>() as i32,
            );
        }
    }

    fn buttons(shared: &Arc<Mutex<Shared>>) -> [(i32, i32); 2] {
        for _ in 0..50 {
            let b = shared.lock().unwrap().buttons;
            if b[0] != (0, 0) {
                return b;
            }
            std::thread::sleep(std::time::Duration::from_millis(20));
        }
        panic!("the pill never showed");
    }

    /// Live (moves the mouse): Freefall's own tagged click on Allow is not an
    /// answer; a person's click on Allow is, and on Deny answers no.
    /// `cargo test -- --ignored live_clicks`
    #[test]
    #[ignore]
    fn live_clicks() {
        let ask = |summary: &str| {
            let shared = Arc::new(Mutex::new(Shared::default()));
            let s2 = shared.clone();
            let summary = summary.to_string();
            std::thread::spawn(move || {
                let _ = super::super::init();
                run(summary, 20.0, false, s2)
            });
            let at = buttons(&shared);
            std::thread::sleep(std::time::Duration::from_millis(300));
            (Box::new(WinPending { shared }) as Box<dyn PendingConfirm>, at)
        };
        let (mut p, [allow, _]) = ask("press return (test only)");
        click(allow.0, allow.1, EVENT_TAG as usize);
        assert_eq!(wait_answer(&mut p, 0.8), None, "the agent's own click never answers");
        click(allow.0, allow.1, 0);
        assert_eq!(wait_answer(&mut p, 2.0), Some(ConfirmAnswer::Approved));
        let (mut q, [_, deny]) = ask("press return again (test only)");
        click(deny.0, deny.1, 0);
        assert_eq!(wait_answer(&mut q, 2.0), Some(ConfirmAnswer::Denied));
    }

    /// Closed from elsewhere: no answer of its own,
    /// and the window goes away.
    #[test]
    fn a_real_dialog_closes_when_answered_elsewhere() {
        let mut p = WinConfirmer.ask("press return (test only)", 30.0).unwrap();
        std::thread::sleep(std::time::Duration::from_millis(400));
        p.close();
        assert_eq!(wait_answer(&mut p, 1.0), None);
    }
}
