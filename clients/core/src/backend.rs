//! The OS seams. Each client implements these for its platform; `fakes`
//! implements them for tests on any OS.

use crate::plan::PlannedEvent;
use crate::privacy::{AxNode, CapturePlan, ProcessProbe, TargetBinding, WindowInfo};
use crate::protocol::{AxElement, DisplayInfo, Mode, SeenWord};

/// One encoded frame.
#[derive(Debug, Clone)]
pub struct Frame {
    pub jpeg: Vec<u8>,
    pub width: u32,
    pub height: u32,
    /// The process the pixels came from: Some(binding) for a Private-mode
    /// frame built only from that process's windows, None for full screen.
    pub owner: Option<TargetBinding>,
    /// Echo: where this frame differs from the previous one of the same
    /// area, in frame pixels [x, y, w, h]; [] = nothing changed; None =
    /// unknown (first frame, another area, or a backend that does not say).
    /// The brain's small-change rule reads it (frame.meta changed_rect).
    pub changed_rect: Option<Vec<i64>>,
    /// Echo: exact count of pixels whose color changed beyond tolerance.
    /// Used for settle detection so sparse noise (e.g. two tiny indicators on
    /// opposite sides of the desktop whose bounding box spans 35% of the
    /// frame) never forces every action to hit SETTLE_MAX_S.
    pub changed_pixels: Option<u64>,
}

/// Echo: the microphone, as PCM16 mono at 24 kHz (protocol media kind 2).
/// Opened only while Live mode is on; closed when it ends.
pub trait Microphone {
    fn start(&mut self) -> Result<(), String>;
    /// Everything captured since the last read (empty: nothing yet).
    fn read(&mut self) -> Vec<u8>;
    fn stop(&mut self);
    /// Optional local duplex output, PCM16 mono 24 kHz. Never called for phone audio.
    fn play_voice(&mut self, _pcm: &[u8]) {}
    fn flush_voice(&mut self) {}
}

pub struct NativeCrop {
    pub jpeg: Vec<u8>,
    pub rect: [u32; 4],
    pub size: [u32; 2],
}

/// Echo: the lines of words read in a part of the picture, in frame pixels.
pub type ReadLines = Vec<Vec<SeenWord>>;

/// Eve's branch: a window the user has open.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct OpenWindow {
    /// As `Capture::window_stamp` names it.
    pub stamp: String,
    /// The program's file name, without its ending.
    pub app: String,
    /// Empty for a private browser window, or one that keeps out of pictures.
    pub title: String,
    pub rect: [f64; 4],
    pub minimized: bool,
    /// Echo's own bar, menu or tour: never a window to work in.
    pub ours: bool,
}

pub trait Capture {
    /// Optional Live foreground identity, including owner instance and geometry.
    fn window_stamp(&self) -> Option<String> {
        None
    }
    /// Eve's branch: can `bring_front` be used on this system?
    fn supports_front(&self) -> bool {
        false
    }
    /// Eve's branch: bring the window with this stamp to the front again. Err
    /// when it is gone or another program has its handle now, or when it did
    /// not come.
    fn bring_front(&mut self, _stamp: &str) -> Result<(), String> {
        Err("not on this system".into())
    }
    /// Eve's branch: the windows that are open, topmost first, without those
    /// of password managers. Empty where `bring_front` cannot be used.
    fn open_windows(&self) -> Vec<OpenWindow> {
        Vec::new()
    }
    /// Echo: where the window in front is, in global points. None: not known, or it says nothing about where the
    /// work is (the desktop, the taskbar): the display shown stays.
    fn front_rect(&self) -> Option<[f64; 4]> {
        None
    }
    fn supports_crop(&self) -> bool {
        false
    }
    /// Bind only a sent image to a sequence, never a skipped grab.
    fn sent(&mut self, _display: u32, _seq: u32, _windows: &[WindowInfo]) {}
    fn crop(&self, _display: u32, _seq: u32, _rect: [u32; 4]) -> Option<NativeCrop> {
        None
    }
    /// Echo: can `read_text` be used on this system?
    fn supports_text(&self) -> bool {
        false
    }
    /// Echo: read the words in a part of the sent image, on another thread (a
    /// tenth of a second or two): the answer comes through the channel. None
    /// when that image is gone, as for `crop`.
    fn read_text(&mut self, _display: u32, _seq: u32, _rect: [u32; 4]) -> Option<std::sync::mpsc::Receiver<ReadLines>> {
        None
    }

    /// Re-read the display layout before bounds are used for a frame
    /// (#748). Default: no-op for backends that already read live
    /// coordinates (X11) or cannot change (portal snapshots). The session
    /// calls this at the top of every capture cycle.
    fn refresh(&mut self) {}
    fn displays(&self) -> Vec<DisplayInfo>;
    /// `[x, y, w, h]` of a display in global points.
    fn display_bounds(&self, display: u32) -> Option<[f64; 4]>;
    /// Top-level windows with their owning process (for Private mode).
    fn windows(&self) -> Vec<WindowInfo>;
    /// On-screen windows of password managers (`privacy::is_password_manager`),
    /// `[x, y, w, h]` in global points: `grab` blacks them out when the plan
    /// lists them. Default: none, for a backend that cannot list windows
    /// (the Wayland portal hands over finished frames).
    fn password_manager_windows(&self) -> Vec<[f64; 4]> {
        Vec::new()
    }
    /// Capture what `plan` allows: its region, masked to `plan.keep` when set,
    /// with `plan.hide` blacked out (`privacy::black_out`) before encoding.
    /// Windows: Windows.Graphics.Capture (per window in Private mode).
    /// Linux: X11 per-window capture, or the ScreenCast portal on Wayland.
    fn grab(&mut self, display: u32, plan: &CapturePlan) -> Result<Frame, String>;
    /// Echo: encode the next grab even when nothing changed (a backend that
    /// skips unchanged pictures), for the settled frame.
    fn force_next(&mut self) {}
    /// Echo: stop capturing until the next grab (an idle service: no
    /// capture, so no border around the screen).
    fn pause(&mut self) {}
}

#[derive(Debug, Clone, PartialEq)]
pub enum AxAction {
    Press,
    Focus,
    Insert(String),
}

pub trait Accessibility {
    /// The bound target's accessibility tree, rects in pixels of the frame
    /// that shows `region` at `frame` size. Reads only that process.
    /// Windows: UI Automation. Linux: AT-SPI.
    fn tree(&mut self, target: TargetBinding, region: [f64; 4], frame: [u32; 2]) -> Result<Vec<AxNode>, String>;
    /// Act on an element without the pointer (invoke, focus, set value).
    /// Returns the `observed.via` value: ax-press, ax-focus, ax-insert, ax-value.
    fn act(&mut self, target: TargetBinding, element: &AxElement, action: &AxAction) -> Result<&'static str, String>;
    /// Echo: can `fill` be used on this system?
    fn can_fill(&self) -> bool {
        false
    }
    /// Echo: make a form field of the last tree hold exactly `text`, without
    /// the pointer or keys (no suggestion list opens over the next field).
    /// Returns value, same or focus (see `AxFilled`). Never a password field.
    fn fill(&mut self, _target: TargetBinding, _element: &AxElement, _text: &str) -> Result<&'static str, String> {
        Err("unsupported".into())
    }
    /// Echo: `fill` for a date or time that is only there as its number boxes ("Hours Time", "Minutes
    /// Time"). None when those boxes are no date or time.
    fn fill_parts(&mut self, _target: TargetBinding, _boxes: &[&AxElement], _text: &str) -> Option<Result<&'static str, String>> {
        None
    }
    /// Echo: the bound target's focused element (what Space or Return would
    /// press), for client.state `ax_focus`. Role and name only, never a
    /// value; a password field reports its role and no name. None when the
    /// backend cannot tell (the default): the brain then asks before a Space
    /// or Return, as before.
    fn focus(&mut self, _target: TargetBinding) -> Option<FocusInfo> {
        None
    }

    /// Eve's branch: remember the field that has the keyboard and the text in
    /// it, before a line is typed there. False: not known (or a password).
    fn typing_begins(&mut self, _target: TargetBinding) -> bool {
        false
    }
    /// Eve's branch: the insertion point goes right behind `typed` in that
    /// field, if its text is what it was with `typed` put in, and nothing else.
    fn go_on_after(&mut self, _typed: &str) -> Result<(), String> {
        Err("not on this system".into())
    }

    /// Echo: wait (bounded) until the app in front has processed every
    /// input posted so far. True when it answered; false when unsupported,
    /// hung, or nothing is in front.
    fn settle_input(&mut self) -> bool {
        false
    }
}

/// Eve's branch: where `typed` ends in `now` (in bytes), when `now` is `before`
/// with `typed` put in once and nothing else changed.
pub fn left_as_typed(before: &str, typed: &str, now: &str) -> Option<usize> {
    if typed.is_empty() || now.len() != before.len() + typed.len() {
        return None;
    }
    // The last such place: the same text can fit in more than one, and it is
    // the same text then.
    let common = before.bytes().zip(now.bytes()).take_while(|(a, b)| a == b).count();
    (0..=common).rev().find_map(|at| {
        let end = at + typed.len();
        (now.is_char_boundary(at) && now.is_char_boundary(end) && &now[at..end] == typed && before.is_char_boundary(at)
            && now[end..] == before[at..])
            .then_some(end)
    })
}

/// The focused element as a backend reads it (see `Accessibility::focus`).
#[derive(Debug, Clone, PartialEq, Default)]
pub struct FocusInfo {
    /// The brain's role names: field, document, button, …
    pub role: String,
    /// Its name, else its nearest named ancestor's; empty when none.
    pub title: String,
    /// The title of the dialog around it, if it is in one.
    pub context: Option<String>,
    /// Echo: a page to write on (text of many lines), known by its kind and not by its name.
    pub page: bool,
}

/// Echo: typed text that went out only in part (`Input::typing_cut`).
#[derive(Debug, Clone, PartialEq)]
pub struct TypingCut {
    /// How many characters went out (CR LF is one).
    pub typed: usize,
    /// Where they went (`Input::typing_place`); None when that is not sure.
    pub place: Option<TypingPlace>,
}

/// Echo: the window in front and its control that has the keyboard.
pub type TypingPlace = (isize, isize);

pub trait Input {
    /// `input_backend` in session.create.
    fn name(&self) -> &'static str;
    /// Post events. Background mode delivers to `target` only (no pointer
    /// takeover); drive mode posts system input. Returns `observed.via`.
    fn post(
        &mut self,
        events: &[PlannedEvent],
        mode: Mode,
        target: Option<TargetBinding>,
    ) -> Result<&'static str, String>;
    /// Keys and buttons the agent holds down now (`plan::Held::names`). A
    /// backend that posts system input tracks them, leaves them out of its
    /// "user holds a modifier" check, and lets go of them in `release_all`.
    fn held(&self) -> Vec<String> {
        Vec::new()
    }
    /// Let go of everything the agent holds; returns what was released. The
    /// session calls it on Esc twice, user takeover, a failed post, `release
    /// all` and exit. A backend whose post fails part way through also
    /// releases before returning the error.
    fn release_all(&mut self) -> Result<Vec<String>, String> {
        Ok(Vec::new())
    }
    /// Let go as a stop does (Esc twice, takeover, a failed post, exit): a
    /// held mouse button first goes back to where it went down
    /// (`Held::let_go_events`), so the control it was dragged onto does not
    /// fire. Backends that hold a button override it.
    fn let_go(&mut self) -> Result<Vec<String>, String> {
        self.release_all()
    }
    /// Echo: where the system pointer is now, for client.state. None when
    /// the backend cannot tell (the default).
    fn pointer(&self) -> Option<(f64, f64)> {
        None
    }
    /// Echo: whether the user is in the middle of something a posted event
    /// would break: a mouse button down (a drag) or a modifier key held.
    /// Keys and buttons the agent holds do not count.
    fn user_busy(&self) -> bool {
        false
    }
    /// Echo: when the user last did something that can change where typed text
    /// goes in the window in front: a key, or a mouse press inside that window
    /// (on `safety::clock`). A press in another window is none: it only brings
    /// that window forward. None when the backend cannot tell.
    fn last_touch(&self) -> Option<f64> {
        None
    }
    /// Echo: where a typed character would go now.
    fn typing_place(&self) -> Option<TypingPlace> {
        None
    }
    /// Echo: how much of a lone `Unicode` event the last failed `post` typed,
    /// once. None when the backend cannot tell.
    fn typing_cut(&mut self) -> Option<TypingCut> {
        None
    }
    /// Echo: put the system pointer at a global point, as the agent's own
    /// (tagged) move, to give it back to the user after a click.
    fn move_pointer(&mut self, _x: f64, _y: f64) -> Result<(), String> {
        Err("this client cannot move the pointer back".into())
    }
    /// Echo: `open "Name"` (crate::open): an app, a folder or a link, with
    /// no input events. The session has already refused what Private mode
    /// and dry-run do not allow. Backends without a launcher keep the default.
    fn open(&mut self, _req: &crate::open::OpenRequest) -> Result<crate::open::OpenResult, String> {
        Err("bad_command: this client cannot open apps or folders yet".into())
    }
    /// Echo: whether [`Input::open`] works here (capability `open`).
    fn can_open(&self) -> bool {
        false
    }
}

/// Every OS seam a client needs, boxed so the session is OS-neutral.
pub struct Backends {
    pub capture: Box<dyn Capture>,
    pub ax: Box<dyn Accessibility>,
    pub input: Box<dyn Input>,
    pub probe: Box<dyn ProcessProbe>,
}
