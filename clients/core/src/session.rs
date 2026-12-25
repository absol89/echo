//! One client session with the brain: send frames and element tables, run the
//! brain's commands through the mode gate, answer confirmations and queries.
//!
//! Defaults are the safe ones: dry-run mode (plan, post nothing), full-screen
//! capture unless the user picks Private mode, confirmations denied by a
//! client without UI, Esc twice stops everything.

use std::collections::VecDeque;
use std::sync::mpsc::{Receiver, TryRecvError};
use std::time::{Duration, Instant};

use serde::Serialize;
use serde_json::{Value, json};

use crate::front::same_window;
use crate::backend::{AxAction, Backends, ReadLines, TypingPlace};
use crate::lines::{self, Line};
use crate::media::{self, MediaKind};
use crate::owner;
use crate::plan::{self, Mapping};
use crate::privacy::{self, CaptureScope, FrameGuard, TargetBinding, WindowInfo};
use crate::protocol::*;
use crate::safety::{self, ConfirmAnswer, ConfirmPolicy, Confirmer, Decision, InputArbiter, PendingConfirm, UserEvent};
use crate::transport::{Incoming, Transport};
use crate::typed::without_typed_text;

#[derive(Debug, Clone)]
pub struct ClientConfig {
    /// `client` in session.create, e.g. "freefall-windows/0.2".
    pub client_name: String,
    pub mode: Mode,
    pub scope: CaptureScope,
    pub drive_consent: bool,
    pub confirm: ConfirmPolicy,
    /// `platform` in session.create (macos, windows, linux): the brain plans
    /// ctrl shortcuts on Windows and Linux. From the client name by default.
    pub platform: Option<String>,
    /// The token the launcher started the brain with. Set: `start` sends
    /// the owner proof and fails unless the brain proves the same token, so
    /// nothing is captured for a program that only holds the port.
    pub owner_token: Option<String>,
    /// Echo: Drive shares the PC with the user. Their mouse and keyboard
    /// never pause a task: Echo waits for a short gap, clicks, and puts the
    /// pointer back where the user had it. Only Esc twice stops.
    pub own_cursor: bool,
    /// Black out password manager windows in every frame (on by default;
    /// `--show-password-managers` turns it off).
    pub hide_password_managers: bool,
}

impl ClientConfig {
    pub fn new(client_name: &str) -> Self {
        ClientConfig {
            client_name: client_name.to_string(),
            mode: Mode::DryRun,
            scope: CaptureScope::FullScreen { display: 1 },
            drive_consent: false,
            confirm: ConfirmPolicy::Deny,
            platform: platform_of(client_name).map(str::to_string),
            owner_token: None,
            own_cursor: false,
            hide_password_managers: true,
        }
    }
}

/// Echo: a note from the brain to the Echo app ("[[not a request]]" for overheard talk), never words for the user.
pub fn is_mark(text: &str) -> bool {
    let t = text.trim();
    t.starts_with("[[") && t.ends_with("]]")
}

#[cfg(test)]
mod mark_tests {
    #[test]
    fn marks_for_the_echo_app_are_not_words_for_the_user() {
        for m in ["[[not a request]]", " [[needs key]]\n", "[[echo.update]]"] {
            assert!(super::is_mark(m), "{m}");
        }
        for t in ["Done.", "Use [[name]] in the note", "[1, 2]", ""] {
            assert!(!super::is_mark(t), "{t}");
        }
    }
}

/// `start` with an owner token, when the brain did not prove it holds it.
pub const NOT_OURS: &str = "brain not verified: the program at the brain's address did not prove it is the brain \
     this launch started, so nothing was sent. Another program may hold the port; close Freefall and start it again";

/// The brain's close reason when it serves only the app that started it
/// (in the brain's server/__init__.py).
const OWNER_ONLY_REASON: &str = "serves only the app that started it";

/// Said instead of a bare close when another Freefall's brain holds the port.
pub const ANOTHER_FREEFALL: &str = "another Freefall is running, and its brain serves only the Freefall that started it, \
     so this run sent nothing. Close that Freefall first (on Windows, the \"Freefall brain\" window on the taskbar), \
     then start Freefall again";

fn closed(reason: Option<String>) -> String {
    match reason {
        Some(r) => format!("brain closed the session: {r}"),
        None => "brain closed the session".into(),
    }
}

/// A session refused because another Freefall started the brain gets the
/// plain words; any other error stays as it is.
fn another_freefall(error: String) -> String {
    if error.contains(OWNER_ONLY_REASON) {
        ANOTHER_FREEFALL.into()
    } else {
        error
    }
}

/// Drains the user's input since the last call (the OS monitor).
pub type UserMonitor = Box<dyn FnMut() -> Vec<UserEvent>>;

/// A key name as the planner reads it: Return or Space, under any alias.
fn submit_key(key: &str) -> Option<&'static str> {
    match key {
        "return" | "enter" | "ret" | "↩" => Some("return"),
        "space" | "spacebar" => Some("space"),
        _ => None,
    }
}

/// Lines whose keys go into the focused field: typing, Return with any
/// modifiers (Ctrl+Return can submit a form), Space with Shift at most
/// (Ctrl+Space and Win+Space are shortcuts), pressed or held.
fn into_focused_field(line: &Line) -> bool {
    match line {
        Line::Type { .. } => true,
        Line::Press { keys } => {
            keys.iter().any(|k| submit_key(k) == Some("return"))
                || (keys.iter().any(|k| submit_key(k) == Some("space"))
                    && keys.iter().all(|k| submit_key(k) == Some("space") || k == "shift"))
        }
        Line::Hold { key } => submit_key(key).is_some(),
        _ => false,
    }
}

/// Typed text that leaves the field (Tab, backtab, Escape or another control
/// character but a line break) and then types or presses more.
fn leaves_field_then_types(line: &Line) -> bool {
    let Line::Type { text } = line else {
        return false;
    };
    let breaks = ['\n', '\r'];
    match text
        .char_indices()
        .find(|(_, ch)| ch.is_control() && !breaks.contains(ch))
    {
        Some((i, ch)) => text[i + ch.len_utf8()..]
            .chars()
            .any(|c| breaks.contains(&c) || !c.is_control()),
        None => false,
    }
}

// Echo: settled frames arrive every 30 ms, so 16 lasted under a second while a
// line waited for focus (2 s): its frame was gone ("no_frame_mapping").
const KEEP_FRAMES: usize = 128;
/// Echo: agent voice chunks kept for the player (oldest dropped past this).
const VOICE_OUT_MAX: usize = 400;
/// Echo: after a batch's input, the screen counts as settled once it held
/// still this long after changing...
const SETTLE_QUIET_S: f64 = 0.06;
/// ...or once it did not change at all for this long...
const SETTLE_FIRST_S: f64 = 0.18;
/// ...and at the latest this long after the batch (a video keeps changing).
const SETTLE_MAX_S: f64 = 0.85;
/// Changes smaller than this share of the frame (a blinking caret) are
/// not the screen moving; small UI updates (Explorer rename box, menus) count.
const SETTLE_SMALL_SHARE: f64 = 0.001;
/// Exact changed-pixel threshold (0.05% = ~460 px at 1280x720) when the capture
/// backend reports `changed_pixels`. Filters sparse 2-100 px desktop noise
/// whose bounding box can span 20-35% of the screen, while still treating real
/// UI updates (selections, rename boxes, menus, dialogs) as real movement.
const SETTLE_SMALL_PIXEL_SHARE: f64 = 0.0005;

/// Echo: watching the screen settle after a batch's input.
#[derive(Debug, Clone, Copy)]
struct Settle {
    start: f64,
    last_change: f64,
    changed: bool,
}
const KEEP_TABLES: usize = 8;

/// Echo, own cursor: input goes out once the user has finished typing for this
/// long: Echo's click may bring another window forward, where their next words
/// would land.
const TYPING_GAP_S: f64 = 2.0;
/// The same for mouse buttons and scrolling, so it never lands in a double click.
const MOUSE_GAP_S: f64 = 0.35;
/// How often that gap is looked for, and how long a line waits for one. Then
/// it is refused as `stale_target`: nothing ran, the brain looks again and
/// goes on. The brain gives up on a line after 30 s.
const USER_GAP_POLL: Duration = Duration::from_millis(40);
const USER_GAP_MAX: Duration = Duration::from_secs(25);
/// Typing one character takes about this long, and the brain waits 30 s for a
/// line: a long text waits less for a gap.
const TYPE_CHAR: Duration = Duration::from_millis(17);

/// A failed `post` that only says the user was busy: not a failure, the line
/// goes on or is planned again.
fn by_the_user(error: &str) -> bool {
    ["interrupted: user input", "off_target_window: another window", "bad_command: release Shift"]
        .iter()
        .any(|e| error.starts_with(e))
}

/// The user's hand is off the mouse once it has not moved for this long.
const HAND_RESTS_S: f64 = 0.5;

/// Echo, own cursor: the user's hand may move the pointer during the pauses of
/// a click or a drag, so every press and release goes out together with a move
/// to its place. While the hand moves, a click has no pause between down and
/// up: the hand's own moves in there would make it a drag.
fn with_the_users_hand(events: Vec<plan::PlannedEvent>, moving: bool) -> Vec<plan::PlannedEvent> {
    use plan::PlannedEvent::*;
    let mut out: Vec<plan::PlannedEvent> = Vec::with_capacity(events.len() + 2);
    let mut at = None;
    for (i, e) in events.iter().enumerate() {
        match e {
            MouseMove { x, y } => at = Some((*x, *y)),
            Sleep { .. }
                if moving
                    && matches!(out.last(), Some(MouseDown { .. }))
                    && matches!(events.get(i + 1), Some(MouseUp { .. })) =>
            {
                continue;
            }
            MouseDown { .. } | MouseUp { .. } if matches!(out.last(), Some(Sleep { .. })) => {
                out.extend(at.map(|(x, y)| MouseMove { x, y }));
            }
            _ => {}
        }
        out.push(e.clone());
    }
    out
}

/// The error for a line typed only in part. The brain reads the numbers
/// (`typed_part` in live/agent.py).
fn typed_part(typed: usize, total: usize, why: &str) -> String {
    format!("stale_target: typed {typed} of {total} characters, then {why}")
}

/// Echo, own cursor: a `type` line the user's input cut short. The rest is
/// typed in the next gap, if the same field still has the keyboard and the
/// user changed nothing there.
#[derive(Clone)]
struct HalfTyped {
    cmd_id: String,
    /// Characters out so far, of all.
    typed: usize,
    total: usize,
    /// None: it is not sure in which field it stopped.
    place: Option<TypingPlace>,
    /// When the line's first character went out (`safety::clock`).
    since: f64,
}
/// Echo, own cursor: the pointer stays this long after a click. Some apps ask
/// where it is when they handle the click, not where the click was.
const CLICK_REST: Duration = Duration::from_millis(60);

/// Echo: how long after a command every frame carries the focus report.
const REPORT_AFTER_CMD_S: f64 = 3.0;
const POINTER_REFUSAL_HINT: &str =
    "Background pointer input refused. Check that the requested point is inside the target window and unobstructed.";
const KEYBOARD_REFUSAL_HINT: &str = "Background keyboard/text input refused. Check that the target window is still open and the intended field is selected.";

struct InputRefusal {
    cmd_id: String,
    hint: &'static str,
}

/// Only attribute refusals when the plan identifies exactly one input family.
fn refusal_hint(events: &[plan::PlannedEvent]) -> Option<&'static str> {
    let (mut pointer, mut keys) = (false, false);
    for e in events {
        match e {
            plan::PlannedEvent::MouseMove { .. }
            | plan::PlannedEvent::MouseDown { .. }
            | plan::PlannedEvent::MouseUp { .. }
            | plan::PlannedEvent::Scroll { .. } => pointer = true,
            plan::PlannedEvent::KeyDown { .. }
            | plan::PlannedEvent::KeyUp { .. }
            | plan::PlannedEvent::Unicode { .. } => keys = true,
            plan::PlannedEvent::Sleep { .. } => {}
        }
    }
    match (pointer, keys) {
        (true, false) => Some(POINTER_REFUSAL_HINT),
        (false, true) => Some(KEYBOARD_REFUSAL_HINT),
        _ => None,
    }
}

/// Echo: words that are being read (`Client::start_reading`), and what decides which of them are told.
struct Reading {
    query_id: String,
    seq: u32,
    target: TargetBinding,
    mapping: Mapping,
    windows: Vec<WindowInfo>,
    secure: Vec<[i64; 4]>,
    lines: Receiver<ReadLines>,
    until: Instant,
}
const READ_LIMIT: Duration = Duration::from_millis(1500);

pub struct Client<T: Transport> {
    pub cfg: ClientConfig,
    t: T,
    b: Backends,
    started: Instant,
    ids: u64,
    pub session: Option<String>,
    seq: u32,
    frames: VecDeque<(u32, Mapping, Vec<WindowInfo>)>,
    /// Echo: when each kept frame was captured (`safety::clock`), same order.
    frame_times: VecDeque<(u32, f64)>,
    /// Echo: the picture that is being read for its words (capture.text).
    reading: Option<Reading>,
    /// Echo: where the last tree read had password fields. None: not known.
    secure: Option<Vec<[i64; 4]>>,
    guard: FrameGuard,
    /// Element tables sent, with the app each one was read from (Echo: in
    /// full screen that is the app in front when it was read).
    tables: VecDeque<(String, TargetBinding, Vec<AxElement>)>,
    last_table: Option<(TargetBinding, Vec<AxElement>, [u32; 2])>,
    table_serial: u32,
    arbiter: InputArbiter,
    thinking: bool,
    live_work: bool,
    /// The mouse movement that was under way when the task began (`safety::Hand`).
    hand: Option<safety::Hand>,
    /// Echo: how long the user's mouse has been moving (`safety::Going`).
    going: safety::Going,
    /// Echo: mouse or keyboard input was sent for this request. Before that there is nothing to
    /// take over, so the user's mouse moves do not pause it.
    acted: bool,
    /// Echo: whether what the user is saying started a request (`Speech`).
    speech: Speech,
    /// Suppress Live commands already in transit until the brain acknowledges stop.
    awaiting_pause: bool,
    /// Echo, own cursor (times are `safety::clock`): the user's last key
    /// down or up, their last mouse button or scroll, and their last press of
    /// either kind.
    last_key: f64,
    last_mouse: f64,
    /// Echo, own cursor: when the user last moved the mouse.
    last_move: f64,
    last_press: f64,
    /// Presses up to here do not make a typed line stale: Echo has clicked
    /// since, or they answered a confirmation.
    press_floor: f64,
    /// Eve's branch: the window Echo works in, and the question about it that
    /// waits for a pause in the user's input.
    work: crate::front::Work,
    fronting: Option<(FrontQuery, Instant)>,
    /// When the last request began (`safety::clock`).
    began: f64,
    /// The window in front that the brain last heard of.
    told_front: String,
    /// The field where the last `type` line began is remembered (`Accessibility::typing_begins`).
    field_known: bool,
    /// A `type` line that waited too long for its rest, should the brain send it again.
    unfinished: Option<(String, HalfTyped)>,
    /// What this request opened by name, and its window then.
    opened: Vec<(String, String)>,
    /// Since when the front command waits for a gap in the user's input.
    gap_since: Option<Instant>,
    /// Echo, own cursor: the front line in the queue is half typed.
    half: Option<HalfTyped>,
    /// Where the user had the pointer, while a `move` or a held button keeps
    /// it elsewhere. Their next real move makes it theirs again.
    home: Option<(f64, f64)>,
    /// Commands not finished yet, the running one first.
    queue: VecDeque<WireCommand>,
    /// When the `wait` at the front of the queue is over.
    wake: Option<Instant>,
    /// The command the on-screen companion has already flown to.
    flown: Option<String>,
    /// Results not sent yet.
    finished: Vec<CommandResult>,
    stopped: bool,
    /// The OS user-input monitor (low-level hooks on Windows), polled between
    /// brain messages and before every command, so takeover and Esc twice
    /// fire while a batch runs.
    monitor: Option<UserMonitor>,
    /// Echo: shows confirmations to the user (None: `cfg.confirm` answers).
    confirmer: Option<Box<dyn Confirmer>>,
    /// Echo: the on-screen companion (None: nothing drawn).
    overlay: Option<Box<dyn crate::overlay::Overlay>>,
    /// Echo: questions on screen, by confirm_id, until answered.
    pending: Vec<(String, Box<dyn PendingConfirm>)>,
    /// Successful pointer posts for --serve, drained after each pump.
    pub action_points: Option<Vec<Value>>,
    /// Echo: confirmations settled so far: (confirm_id, approved, by), by is
    /// "pc", "timeout", "phone" or "stop" (for the Echo bridge's confirm.resolved).
    pub confirms: Vec<(String, bool, String)>,
    /// The last pixel click this client posted, with the frame it was in:
    /// a password field under it has focus for the `type` after it.
    clicked: Option<((i64, i64), Mapping)>,
    /// The last element line acted on a password field (`focus #N`,
    /// `press #N`, a confirmed `type #N`).
    secure_focus: bool,
    /// Echo: the last line typed into a password field with the user's yes.
    secure_typed: bool,
    /// Local-only notes (never sent to the brain or a model).
    pub log: Vec<String>,
    pub said: Vec<String>,
    pub labels: Vec<String>,
    pub results: Vec<CommandResult>,
    /// Echo: the focus (role, title) last sent in client.state; None until
    /// the first report. A frame whose focus differs sends a new report.
    last_focus: Option<(TargetBinding, Option<(String, String)>)>,
    /// Echo: the last command after which the app was seen to have handled
    /// the input (settle_input). Focus read later, with no newer command
    /// run, is at least as fresh, so it is reported settled too.
    settled_after: Option<String>,
    /// Last monotonic timestamp of a focus report poll (throttles empty-frame UIA RPCs).
    last_focus_poll_at: f64,
    settle: Option<Settle>,
    audio_seq: u32,
    /// Echo: the last live.state from the brain.
    pub live: Option<brain::LiveState>,
    /// Echo: agent voice (PCM16 24 kHz mono) not yet taken by a player.
    pub voice_out: std::collections::VecDeque<Vec<u8>>,
    /// Local Windows diagnostics, kept separate from the session log and wire results.
    refusals: Vec<InputRefusal>,
}

/// Echo: a spoken request, from the user's first word to the last.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Speech {
    None,
    /// The user talks; no work came of it yet.
    Heard,
    /// The work began, maybe before the user finished (early start).
    Began,
}

fn window_at(windows: &[WindowInfo], x: f64, y: f64) -> Option<&WindowInfo> {
    windows.iter().find(|w| {
        let [left, top, width, height] = w.rect;
        w.on_screen && x >= left && x < left + width && y >= top && y < top + height
    })
}

impl<T: Transport> Client<T> {
    pub fn new(cfg: ClientConfig, t: T, b: Backends) -> Self {
        let guard = FrameGuard::new(&cfg.scope);
        Client {
            cfg,
            t,
            b,
            started: Instant::now(),
            ids: 0,
            session: None,
            seq: 0,
            frames: VecDeque::new(),
            frame_times: VecDeque::new(),
            reading: None,
            secure: None,
            guard,
            tables: VecDeque::new(),
            last_table: None,
            table_serial: 0,
            arbiter: InputArbiter::new(),
            thinking: false,
            live_work: false,
            hand: None,
            going: safety::Going::default(),
            acted: false,
            speech: Speech::None,
            awaiting_pause: false,
            last_key: f64::NEG_INFINITY,
            last_mouse: f64::NEG_INFINITY,
            last_move: f64::NEG_INFINITY,
            last_press: f64::NEG_INFINITY,
            press_floor: f64::NEG_INFINITY,
            work: Default::default(),
            fronting: None,
            began: f64::NEG_INFINITY,
            told_front: String::new(),
            field_known: false,
            unfinished: None,
            opened: Vec::new(),
            gap_since: None,
            half: None,
            home: None,
            queue: VecDeque::new(),
            wake: None,
            flown: None,
            finished: Vec::new(),
            stopped: false,
            monitor: None,
            confirmer: None,
            overlay: None,
            pending: Vec::new(),
            action_points: None,
            confirms: Vec::new(),
            clicked: None,
            secure_focus: false,
            secure_typed: false,
            log: Vec::new(),
            said: Vec::new(),
            labels: Vec::new(),
            results: Vec::new(),
            last_focus: None,
            settled_after: None,
            last_focus_poll_at: -1.0,
            settle: None,
            audio_seq: 0,
            live: None,
            voice_out: std::collections::VecDeque::new(),
            refusals: Vec::new(),
        }
    }

    pub fn now(&self) -> f64 {
        self.started.elapsed().as_secs_f64()
    }

    pub fn stopped(&self) -> bool {
        self.stopped
    }

    fn send(&mut self, kind: &str, data: &impl Serialize) -> Result<(), String> {
        self.ids += 1;
        let text = encode(kind, self.session.as_deref(), self.now(), self.ids, data);
        self.t.send_text(text)
    }

    fn binding(&self) -> Option<TargetBinding> {
        self.cfg.scope.binding()
    }

    /// The app whose elements go to the brain: the bound target, or (Echo)
    /// in a full-screen session that acts, the app in front. The whole
    /// screen is shared there already, and secure fields stay out of every
    /// table. A full-screen dry run reads no app, as upstream.
    fn table_target(&self) -> Option<TargetBinding> {
        match &self.cfg.scope {
            CaptureScope::Private { binding, .. } => Some(*binding),
            CaptureScope::FullScreen { .. } if self.cfg.mode == Mode::DryRun => None,
            CaptureScope::FullScreen { .. } => self.b.probe.frontmost(),
        }
    }

    /// Send `session.create` and wait for `session.created`.
    pub fn start(&mut self, timeout: Duration) -> Result<SessionCreated, String> {
        let mut modes = vec![Mode::DryRun];
        if self.cfg.mode != Mode::DryRun {
            modes.push(self.cfg.mode);
        }
        let target_app = match &self.cfg.scope {
            CaptureScope::Private { name, .. } => Some(name.clone()),
            CaptureScope::FullScreen { .. } => None,
        };
        let mut capabilities = vec![CAPABILITIES[0].to_string()];
        if target_app.is_some() {
            capabilities.push(CAPABILITIES[1].to_string()); // element tables need a bound target
        }
        if self.overlay.as_ref().is_some_and(|o| o.supports_draw())
            && matches!(self.cfg.mode, Mode::Drive | Mode::Guide)
        {
            capabilities.push("draw".into());
        }
        if self.b.input.can_open() {
            capabilities.push("open".to_string()); // Echo: the brain offers `open "Name"`
        }
        if self.b.ax.can_fill() {
            capabilities.push("ax.fill".into()); // Echo: form fields by name, in one go
        }
        // Echo: frames after a batch are marked settled when the screen rests.
        if self.b.capture.supports_crop() {
            capabilities.push(ev::CROP_QUERY.into());
        }
        if self.b.capture.supports_text() {
            capabilities.push(ev::CROP_TEXT.into()); // Echo: the words in the picture
        }
        capabilities.push("settled".to_string());
        if self.own_cursor() && self.b.capture.supports_front() {
            capabilities.push(ev::FRONT_QUERY.into());
        }
        // The brain uses the first display until the frame metadata arrives.
        let mut displays = self.b.capture.displays();
        if self.cfg.platform.as_deref() == Some("windows")
            && let CaptureScope::Private { display, .. } = self.cfg.scope
            && let Some(index) = displays.iter().position(|d| d.id == display)
        {
            displays[..=index].rotate_right(1);
        }
        let mut create = SessionCreate {
            client: self.cfg.client_name.clone(),
            displays,
            modes,
            mode: self.cfg.mode,
            input_backend: if self.cfg.mode.posts_nothing() {
                "dry-run".into()
            } else {
                self.b.input.name().into()
            },
            target_app,
            capabilities,
            drive_consent: (self.cfg.mode == Mode::Drive).then_some(self.cfg.drive_consent),
            platform: self.cfg.platform.clone(),
            owner_nonce: None,
            owner_proof: None,
        };
        let mut expected = None;
        if let Some(token) = &self.cfg.owner_token {
            let nonce = owner::random_hex()?;
            create.owner_proof = Some(owner::proof(token, owner::Role::App, &nonce));
            expected = Some(owner::proof(token, owner::Role::Brain, &nonce));
            create.owner_nonce = Some(nonce);
        }
        self.send(ev::SESSION_CREATE, &create)?;
        let deadline = Instant::now() + timeout;
        let Some(expected) = expected else {
            while Instant::now() < deadline {
                let event = self.pump(deadline - Instant::now()).map_err(another_freefall)?;
                if let Some(BrainEvent::SessionCreated(c)) = event {
                    return Ok(c);
                }
            }
            return Err("no session.created from the brain".into());
        };
        // Until the brain proves the token, nothing it sends is acted on:
        // only session.created is read and every other event is dropped (no
        // command runs, no element table or confirmation reply goes out), as
        // in the Mac app. A brain started with a token closes a session that
        // does not prove it; one that does not answer is no more ours.
        while Instant::now() < deadline {
            let text = match self.t.recv(deadline - Instant::now()) {
                Ok(None) | Ok(Some(Incoming::Binary(_))) => continue,
                Ok(Some(Incoming::Text(t))) => t,
                Ok(Some(Incoming::Closed)) => {
                    let why = closed(self.t.close_reason());
                    self.stopped = true;
                    return Err(another_freefall(format!("{NOT_OURS} ({why})")));
                }
                Err(e) => {
                    self.stopped = true;
                    return Err(format!("{NOT_OURS} ({e})"));
                }
            };
            let Ok(BrainEvent::SessionCreated(c)) = BrainEvent::parse(&text) else {
                continue;
            };
            if !c.owner_proof.as_deref().is_some_and(|p| owner::matches(p, &expected)) {
                // Echo: anything else listening on the brain's port gets no
                // frame, no state and no input.
                self.stopped = true;
                return Err(NOT_OURS.into());
            }
            self.handle(&BrainEvent::SessionCreated(c.clone()))?;
            return Ok(c);
        }
        self.stopped = true;
        Err(format!("{NOT_OURS} (no session.created from the brain)"))
    }

    /// Echo: the user asked for something, typed or spoken. The hand that did it may still move, and
    /// nothing was done for it yet. A request on top of work that goes on changes only the first.
    fn request_began(&mut self) {
        self.began = safety::clock();
        self.hand = Some(safety::Hand::started(self.began));
        if !self.live_work {
            self.acted = false;
        }
    }

    pub fn send_text(&mut self, text: &str) -> Result<(), String> {
        self.request_began();
        self.send(ev::INPUT_TEXT_APPEND, &json!({ "text": text }))
    }

    /// Echo: start Live mode: the brain streams the microphone and the
    /// screen to its realtime model. `provider` None: the brain's choice.
    /// Spoken replies only when `speak` (silent otherwise; text still shows).
    pub fn start_live(&mut self, provider: Option<&str>, speak: bool) -> Result<(), String> {
        self.send(ev::LIVE_START, &json!({ "provider": provider, "speak": speak }))
    }

    /// Echo: stop a task and keep the session (the bar's or tray's Stop).
    pub fn dismiss_task(&mut self, task_id: &Value) -> Result<(), String> {
        self.send(ev::TASK_DISMISS, &json!({ "task_id": task_id }))
    }

    /// Echo: stop capturing while the service is idle.
    pub fn pause_capture(&mut self) {
        self.b.capture.pause();
    }

    /// Echo: the end of a spoken request (push to talk); the brain
    /// transcribes the audio sent since the last end and runs it as a task.
    pub fn end_audio(&mut self) -> Result<(), String> {
        self.request_began();
        self.send(ev::INPUT_AUDIO_END, &json!({}))
    }

    /// Echo: show a state word on the companion (Listening while recording).
    pub fn overlay_label(&mut self, label: &str) {
        if let Some(o) = self.overlay.as_mut() {
            o.label(label, None);
        }
    }

    /// Echo: a typed request for the live model (one brain for typing and speech).
    pub fn live_text(&mut self, text: &str) -> Result<(), String> {
        self.request_began();
        self.send(ev::LIVE_TEXT, &json!({ "text": text }))
    }

    /// Eve's branch: the audio that follows is said while holding the talk key
    /// (`on`), or that was all of it. `drop`: it was no request after all.
    pub fn live_held(&mut self, on: bool, drop: bool) -> Result<(), String> {
        if on {
            self.request_began();
        }
        self.send(ev::LIVE_HELD, &json!({ "on": on, "drop": drop }))
    }

    /// Eve's branch: "Speak answers" in the menu, also while Live runs.
    pub fn live_speak(&mut self, on: bool) -> Result<(), String> {
        self.send(ev::LIVE_SPEAK, &json!({ "on": on }))
    }

    /// Echo: forget the user's earlier requests (an empty memory).
    pub fn forget_requests(&mut self) -> Result<(), String> {
        self.send(ev::MEMORY_SET, &json!({ "text": "" }))
    }

    pub fn cancel_live_turn(&mut self) -> Result<(), String> {
        self.awaiting_pause = true;
        self.queue.clear();
        self.wake = None;
        self.gap_since = None;
        self.half = None;
        self.release_input();
        self.send(ev::LIVE_CANCEL_TURN, &json!({}))
    }

    pub fn undo_live(&mut self, steps: u64) -> Result<(), String> {
        if !(1..=5).contains(&steps) {
            return Err("invalid undo steps".into());
        }
        self.send(ev::LIVE_UNDO, &json!({"steps":steps}))
    }

    pub fn stop_live(&mut self) -> Result<(), String> {
        self.send(ev::LIVE_STOP, &json!({}))
    }

    /// Eve's branch: end Live unless a request is still running, which the brain knows.
    pub fn stop_idle_live(&mut self) -> Result<(), String> {
        self.send(ev::LIVE_STOP, &json!({ "idle": true }))
    }

    /// Echo: resume a task paused by user takeover (re-looks at current screen)
    /// using the standard `live.text` wire event so PROTOCOL.md stays unchanged.
    pub fn resume_task(&mut self) -> Result<(), String> {
        self.awaiting_pause = false;
        self.request_began();
        self.send(ev::LIVE_TEXT, &json!({ "text": "continue" }))
    }

    /// Echo: microphone audio, PCM16 mono 24 kHz, for Live mode.
    pub fn send_audio(&mut self, pcm: &[u8]) -> Result<(), String> {
        if pcm.is_empty() || self.stopped {
            return Ok(());
        }
        self.audio_seq = self.audio_seq.wrapping_add(1);
        let (ts, seq) = (self.now(), self.audio_seq);
        self.t.send_binary(media::encode(MediaKind::AudioIn, ts, seq, pcm))
    }

    /// Capture and send one frame if the scope allows it, then the target's
    /// element table (Private mode). Returns whether a frame was sent.
    /// Echo: true while the screen is being watched for the end of a
    /// batch's effect (the runner grabs faster meanwhile).
    pub fn settling(&self) -> bool {
        self.settle.is_some()
    }

    /// Echo: with the whole screen shared, the frames show the display the window in front is on. An app that opened
    /// on a second monitor was never seen, and was opened again and again (issue #4: 34 windows).
    fn follow_front(&mut self) {
        let CaptureScope::FullScreen { display } = self.cfg.scope else { return };
        let displays = self.b.capture.displays();
        if displays.len() < 2 && displays.iter().any(|d| d.id == display) {
            return;
        }
        let shown = self.b.capture.front_rect().and_then(|r| privacy::display_showing(r, &displays));
        // A monitor that was unplugged: back to the first.
        let still = displays.iter().find(|d| d.id == display).or(displays.first()).map(|d| d.id);
        if let Some(display) = shown.or(still) {
            self.cfg.scope = CaptureScope::FullScreen { display };
        }
    }

    pub fn capture_once(&mut self) -> Result<bool, String> {
        if self.stopped || self.guard.tripped().is_some() {
            return Ok(false);
        }
        // Live layout first (#748): bounds, windows and input must agree
        // with the OS right now, not with startup coordinates.
        self.b.capture.refresh();
        self.follow_front();
        let display = self.cfg.scope.display();
        let bounds = self.b.capture.display_bounds(display).ok_or("unknown display")?;
        let windows = self.b.capture.windows();
        let mut plan = match privacy::plan_capture(&self.cfg.scope, bounds, &windows) {
            Ok(p) => p,
            Err(why) => {
                self.log.push(format!("no frame: {why:?}"));
                return Ok(false);
            }
        };
        if self.cfg.hide_password_managers {
            // Read before the grab; the backend reads again after it (CapturePlan::hidden_after_grab).
            plan.hide = privacy::hidden_rects(&self.b.capture.password_manager_windows(), plan.region);
            plan.hide_password_managers = true;
        }
        // Commands run in this same loop, so every input acknowledged so far
        // was posted before this instant and none during the grab.
        let window = self.b.capture.window_stamp();
        let captured = self.now();
        let captured_clock = safety::clock();
        let finishing = self.settle.is_some_and(|s| {
            captured - s.start >= SETTLE_MAX_S
                || captured - s.last_change >= if s.changed { SETTLE_QUIET_S } else { SETTLE_FIRST_S }
        });
        if finishing {
            self.b.capture.force_next();
        }
        let frame = self.b.capture.grab(display, &plan)?;
        let total_px = (frame.width as f64 * frame.height as f64).max(1.0);
        let big_change = match (frame.changed_pixels, &frame.changed_rect) {
            (Some(px), _) => (px as f64) > SETTLE_SMALL_PIXEL_SHARE * total_px,
            (None, Some(r)) if r.len() == 4 => (r[2] * r[3]) as f64 > SETTLE_SMALL_SHARE * total_px,
            (None, Some(_)) => false,
            (None, None) => !frame.jpeg.is_empty(),
        };
        let mut settled = None;
        if let Some(s) = self.settle.as_mut() {
            if big_change {
                s.last_change = captured;
                s.changed = true;
            }
            if finishing && (!big_change || captured - s.start >= SETTLE_MAX_S) {
                settled = Some(true);
                self.settle = None;
            }
        }
        if frame.jpeg.is_empty() {
            // Echo: the backend saw no change since its last frame and the
            // heartbeat is not due. Skip redundant 33 Hz UIA GetFocusedElement()
            // polling once post-command settled focus was already reported (or
            // throttle to 5 Hz while still waiting for an app to settle), so
            // slow COM dialogs never starve the client loop.
            let after = self.results.last().map(|r| r.cmd_id.clone());
            let recent = self
                .results
                .last()
                .is_some_and(|r| self.now() - r.at < REPORT_AFTER_CMD_S);
            let already_settled = after.is_some() && after == self.settled_after;
            if recent && !already_settled && self.now() - self.last_focus_poll_at >= 0.20 {
                self.report_state(after, true)?;
            }
            return Ok(false);
        }
        if !self.guard.allow(frame.owner, self.b.probe.as_ref()) {
            self.log
                .push(format!("capture stopped: {}", self.guard.tripped().unwrap_or("guard")));
            return Ok(false);
        }
        self.seq += 1;
        let seq = self.seq;
        let size = [frame.width, frame.height];
        self.t
            .send_binary(media::encode(MediaKind::ScreenFrame, self.now(), seq, &frame.jpeg))?;
        self.b.capture.sent(display, seq, &windows);
        let private = plan.keep.is_some();
        let meta = FrameMeta {
            seq,
            width: frame.width,
            height: frame.height,
            display,
            scale: frame.width as f64 / plan.region[2],
            changed_rect: frame.changed_rect.clone(),
            region: private.then_some(plan.region),
            windows: plan.windows,
            window,
            captured: Some(captured),
            settled,
        };
        self.send(ev::FRAME_META, &meta)?;
        // Echo: the target's focus with each frame when it changed (the
        // first frame always reports), so the first turn knows it too; and
        // with every frame for a few seconds after a command ran, since the
        // brain trusts a focus report only once it came FOCUS_REPORT_LAG_S
        // (1.2 s) after the line that moved focus (an app moves focus a moment
        // after the click), and a report sent sooner is never repeated
        // otherwise.
        let after = self.results.last().map(|r| r.cmd_id.clone());
        let recent = self
            .results
            .last()
            .is_some_and(|r| self.now() - r.at < REPORT_AFTER_CMD_S);
        let already_settled = after.is_some() && after == self.settled_after;
        // Once send_results() already delivered a settled post-command focus
        // report, cap changed-frame focus polling to 4 Hz so bursty 33 Hz
        // repaints (e.g. Explorer Desktop refresh after Ctrl+Shift+N) never
        // stall the single-threaded client loop in UIA GetFocusedElement().
        if !already_settled || self.last_focus.is_none() || self.now() - self.last_focus_poll_at >= 0.25 {
            self.report_state(after, recent && !already_settled)?;
        }
        self.frames.push_back((
            seq,
            Mapping {
                region: plan.region,
                frame: size,
            },
            windows,
        ));
        self.frame_times.push_back((seq, captured_clock));
        while self.frames.len() > KEEP_FRAMES {
            self.frames.pop_front();
            self.frame_times.pop_front();
        }
        if let Some(target) = self.table_target() {
            self.send_table(target, seq, plan.region, size)?;
        }
        Ok(true)
    }

    /// Echo: the target's tree without anything inside a password manager
    /// window. The picture shows those black, so their names stay here too.
    fn read_tree(&mut self, target: TargetBinding, region: [f64; 4], frame: [u32; 2]) -> Result<Vec<privacy::AxNode>, String> {
        let tree = self.b.ax.tree(target, region, frame)?;
        if !self.cfg.hide_password_managers {
            return Ok(tree);
        }
        let hide = privacy::hidden_rects(&self.b.capture.password_manager_windows(), region);
        Ok(privacy::without_hidden(tree, &hide, region, frame))
    }

    fn send_table(&mut self, target: TargetBinding, seq: u32, region: [f64; 4], size: [u32; 2]) -> Result<(), String> {
        let tree = self.read_tree(target, region, size)?;
        self.secure = privacy::secure_rects(&tree);
        let (elements, truncated) = privacy::element_table(&tree, target, size);
        if self.last_table.as_ref() == Some(&(target, elements.clone(), size))
            && let Some((table, _, _)) = self.tables.back()
        {
            let table = table.clone();
            return self.send(
                ev::AX_ELEMENTS,
                &AxElements {
                    table,
                    frame_seq: seq,
                    frame: size,
                    elements: None,
                    truncated: None,
                    unchanged: Some(true),
                },
            );
        }
        self.table_serial += 1;
        let table = format!("t{}", self.table_serial);
        self.tables.push_back((table.clone(), target, elements.clone()));
        while self.tables.len() > KEEP_TABLES {
            self.tables.pop_front();
        }
        self.last_table = Some((target, elements.clone(), size));
        self.send(
            ev::AX_ELEMENTS,
            &AxElements {
                table,
                frame_seq: seq,
                frame: size,
                elements: Some(elements),
                truncated: truncated.then_some(true),
                unchanged: None,
            },
        )
    }

    /// Receive and handle at most one message, and carry on after a `wait`
    /// that is over. Returns early when a `wait` ends before `timeout`.
    pub fn pump(&mut self, timeout: Duration) -> Result<Option<BrainEvent>, String> {
        let left = |t: Instant| t.saturating_duration_since(Instant::now());
        let timeout = self.wake.map_or(timeout, |t| timeout.min(left(t)));
        // Echo: answers given on screen go out before anything else waits.
        self.poll_confirms()?;
        self.poll_reading()?;
        self.poll_front()?;
        let timeout = if self.fronting.is_none() && self.work.window.is_none() {
            timeout
        } else {
            timeout.min(USER_GAP_POLL)
        };
        let timeout = if self.pending.is_empty() {
            timeout
        } else {
            timeout.min(Duration::from_millis(50))
        };
        let timeout = if self.reading.is_none() {
            timeout
        } else {
            timeout.min(Duration::from_millis(10))
        };
        let text = match self.t.recv(timeout)? {
            // Only when nothing has arrived: a stop already sent comes first.
            None => return self.run_queue().map(|_| None),
            Some(Incoming::Binary(b)) => {
                // Echo: the agent's voice (Live with speak on) waits here for
                // whoever plays it (the Echo service passes it on).
                if let Ok((MediaKind::VoiceOut, _, _, pcm)) = media::decode(&b) {
                    if self.voice_out.len() >= VOICE_OUT_MAX {
                        self.voice_out.pop_front();
                    }
                    self.voice_out.push_back(pcm.to_vec());
                }
                return Ok(None);
            }
            Some(Incoming::Closed) => return Err(closed(self.t.close_reason())),
            Some(Incoming::Text(t)) => t,
        };
        let event = BrainEvent::parse(&text)?;
        self.handle(&event)?;
        Ok(Some(event))
    }

    fn handle(&mut self, event: &BrainEvent) -> Result<(), String> {
        let over = match event {
            BrainEvent::TaskUpdated(t) => matches!(t.state.as_str(), "done" | "stopped" | "failed"),
            BrainEvent::LiveActivity(a) => a.who == brain::Speaker::Agent && !a.active,
            _ => false,
        };
        if over {
            self.go_home();
        }
        match event {
            BrainEvent::SessionCreated(c) => self.session = Some(c.session.clone()),
            BrainEvent::Say(s) if self.overlay.is_some() => {
                if let Some(o) = self.overlay.as_mut() {
                    o.say(&s.text);
                }
                self.said.push(s.text.clone());
            }
            BrainEvent::TaskUpdated(t)
                if self.overlay.is_some() && matches!(t.state.as_str(), "done" | "stopped" | "failed") =>
            {
                if let Some(o) = self.overlay.as_mut() {
                    o.finish(t.state == "done");
                }
            }
            BrainEvent::Label(l) => {
                match l.label.as_str() {
                    "Thinking" | "Working" => self.thinking = true,
                    "Listening" => self.thinking = false,
                    "Paused" => {
                        self.awaiting_pause = false;
                        self.thinking = false;
                        self.live_work = false;
                    }
                    _ => {}
                }
                if let Some(o) = self.overlay.as_mut() {
                    o.label(&l.label, l.detail.as_deref());
                }
                if matches!(l.label.as_str(), "Paused" | "Listening") {
                    // The task ended. As on macOS, what is left never runs and
                    // nothing stays held; the brain forgets its holds here too.
                    // A cancelled tool may have been awaiting a confirmation.
                    // Retire that dialog before a replacement request can run.
                    let (at_start, over): (Vec<_>, Vec<_>) =
                        self.pending.drain(..).partition(|(id, _)| safety::is_session_ok(id));
                    self.pending = at_start;
                    for (id, mut dialog) in over.into_iter().rev() {
                        dialog.close();
                        self.settle_confirm(&id, false, "stop")?;
                    }
                    self.queue.clear();
                    self.wake = None;
                    self.gap_since = None;
                    self.half = None;
                    self.release_input();
                }
                self.labels.push(l.label.clone());
            }
            BrainEvent::Say(s) => self.said.push(s.text.clone()),
            BrainEvent::Error(e) => self
                .log
                .push(without_typed_text(&format!("brain error {}: {}", e.code, e.message))),
            BrainEvent::Commands(c) => {
                self.queue.extend(c.cmds.iter().cloned());
                self.run_queue()?;
            }
            BrainEvent::ConfirmRequest(r) if self.awaiting_pause && !safety::is_session_ok(&r.confirm_id) => {
                self.settle_confirm(&r.confirm_id, false, "stop")?;
            }
            BrainEvent::ConfirmRequest(r) if self.confirmer.is_some() && !self.stopped => {
                // Echo: ask the user on screen; the reply goes out from
                // poll_confirms once they answer (or the countdown ends).
                let asked = if safety::is_session_ok(&r.confirm_id) {
                    let wait = safety::confirm_wait(r.countdown_s, safety::SESSION_OK_LIMIT_S);
                    self.confirmer.as_mut().map(|c| c.ask_session(&r.summary, wait))
                } else {
                    let wait = safety::confirm_wait(r.countdown_s, safety::CONFIRM_LIMIT_S);
                    self.confirmer.as_mut().map(|c| c.ask(&r.summary, wait))
                };
                match asked {
                    Some(Ok(p)) => {
                        self.log.push(format!("confirm asked: {}", r.summary));
                        self.pending.push((r.confirm_id.clone(), p));
                    }
                    _ => {
                        // No dialog could be shown: no, as without a screen.
                        self.log.push(format!("confirm dialog failed; denied: {}", r.summary));
                        self.settle_confirm(&r.confirm_id, false, "pc")?;
                    }
                }
            }
            BrainEvent::ConfirmVoice(v) => {
                // Echo: a spoken yes/no closes the open dialog like its buttons.
                if self.answer_confirm(&v.confirm_id, v.approved, "voice")? {
                    self.log.push(format!("confirm answered by voice: {}", v.approved));
                }
            }
            BrainEvent::ConfirmRequest(r) => {
                let approved = self.cfg.confirm == ConfirmPolicy::Approve
                    && !self.stopped
                    && !safety::is_session_ok(&r.confirm_id);
                // The summary is the line asked about: a typed value prints as its length.
                self.log
                    .push(without_typed_text(&format!("confirm {:?}: {}", approved, r.summary)));
                self.send(
                    ev::CONFIRM_REPLY,
                    &ConfirmReply {
                        confirm_id: r.confirm_id.clone(),
                        approved,
                    },
                )?;
            }
            BrainEvent::FrontQuery(q) => {
                self.fronting = Some((q.clone(), Instant::now()));
                self.poll_front()?;
            }
            BrainEvent::CropQuery(q) if q.text => self.start_reading(q)?,
            BrainEvent::CropQuery(q) => {
                let mut answer = brain::CropResult {
                    query_id: q.query_id.clone(),
                    seq: q.seq,
                    jpeg: None,
                    size: None,
                    rect: None,
                    lines: None,
                };
                if !self.stopped
                    && self.seq == q.seq
                    && self.guard.tripped().is_none()
                    && let Some(part) = self.b.capture.crop(self.cfg.scope.display(), q.seq, q.rect)
                    && part.jpeg.len() <= 5 << 20
                    && self.guard.allow(self.cfg.scope.binding(), self.b.probe.as_ref())
                {
                    answer.jpeg = Some(data_encoding::BASE64.encode(&part.jpeg));
                    answer.rect = Some(part.rect);
                    answer.size = Some(part.size);
                }
                self.send(ev::CROP_RESULT, &answer)?;
            }
            BrainEvent::AxQuery(q) => {
                let filled = (!q.fill.is_empty()).then(|| self.fill_fields(&q.fill));
                // Only the bound target's elements; without one, nothing (no other app is read).
                let (elements, frame) = match (self.table_target(), self.frames.back().map(|(_, m, _)| *m)) {
                    (Some(target), Some(m)) => {
                        let tree = self.read_tree(target, m.region, m.frame)?;
                        self.secure = privacy::secure_rects(&tree);
                        (privacy::element_table(&tree, target, m.frame).0, Some(m.frame))
                    }
                    _ => (Vec::new(), None),
                };
                let app = match &self.cfg.scope {
                    CaptureScope::Private { name, .. } => Some(name.clone()),
                    CaptureScope::FullScreen { .. } => None,
                };
                self.send(
                    ev::AX_RESULT,
                    &AxResult {
                        query_id: q.query_id.clone(),
                        app,
                        elements,
                        frame,
                        filled,
                    },
                )?;
            }
            BrainEvent::InkDraw(data) => {
                if let Err(e) = self.legacy_ink(data) {
                    self.log.push(format!("ink: {e}"));
                }
            }
            BrainEvent::LiveState(s) => {
                if let Some(o) = self.overlay.as_mut() {
                    if s.on {
                        o.label("Listening", None);
                    } else if let Some(e) = &s.error {
                        o.say(e);
                    }
                }
                if let Some(e) = &s.error {
                    self.log.push(format!("live: {e}"));
                }
                self.live_work = false;
                self.awaiting_pause = false;
                self.live = Some(s.clone());
            }
            BrainEvent::LiveTranscript(t) if t.role == brain::Speaker::Agent && t.is_final == Some(true) => {
                if let Some(o) = self.overlay.as_mut().filter(|_| !is_mark(&t.text)) {
                    o.say(&t.text);
                }
                self.said.push(t.text.clone());
            }
            // Listening releases holds after each line. Live activity spans
            // the entire request, including the gaps between Holo decisions.
            BrainEvent::LiveActivity(a) if a.who == brain::Speaker::Agent => {
                // Echo: a request the user spoke, as `live_text` for a typed one. Work that starts
                // without the user's words (a stray tool call) changes nothing.
                if a.active && self.speech == Speech::Heard {
                    self.request_began();
                    self.speech = Speech::Began;
                }
                self.live_work = a.active;
            }
            BrainEvent::LiveActivity(a) => {
                if a.active {
                    self.speech = Speech::Heard;
                } else if self.speech == Speech::Began {
                    // The work began during the sentence: the hand gets its moment from the end of it.
                    self.hand = Some(safety::Hand::started(safety::clock()));
                    self.speech = Speech::None;
                }
            }
            BrainEvent::LiveTranscript(_) => {}
            BrainEvent::TaskUpdated(_) | BrainEvent::Other(_) => {}
        }
        Ok(())
    }

    /// Run queued commands up to a `wait` that is not over, and send their
    /// results. It never sleeps: frames, queries and stop go on meanwhile.
    fn run_queue(&mut self) -> Result<(), String> {
        while let Some(c) = self.queue.front().cloned() {
            // The user moves first: a takeover or Esc twice since the last
            // command NACKs the rest, which then never run.
            if self.poll_user()? != Decision::Ignore {
                break;
            }
            if let Ok(Line::Wait { ms }) = lines::parse(&c.line)
                && !self.stopped
                && !self.awaiting_pause
            {
                let now = Instant::now();
                if now < *self.wake.get_or_insert(now + Duration::from_millis(ms)) {
                    break;
                }
                self.wake = None;
            }
            // Echo: the companion lands before the real pointer moves. The wait
            // is a `wake`, so a takeover meanwhile still stops the line, and the
            // line's own checks run after it.
            if self.flown.as_ref() != Some(&c.cmd_id) {
                self.flown = Some(c.cmd_id.clone());
                let flight = self.fly_ahead(&c);
                if !flight.is_zero() {
                    self.wake = Some(Instant::now() + flight);
                    break;
                }
            } else if self.wake.is_some_and(|t| Instant::now() < t) {
                break;
            }
            self.wake = None;
            let result = if self.waits_for_gap(&c) {
                let now = Instant::now();
                if now - *self.gap_since.get_or_insert(now) < self.gap_max(&c) {
                    self.wake = Some(now + USER_GAP_POLL);
                    break;
                }
                self.log.push(format!("step {} dropped after {} s: the user went on using the mouse or keyboard",
                    verb_of(&c.line), self.gap_max(&c).as_secs()));
                let half = self.half.take().filter(|h| h.cmd_id == c.cmd_id);
                self.unfinished = half.clone().map(|h| (c.line.clone(), h));
                CommandResult {
                    cmd_id: c.cmd_id.clone(),
                    ok: false,
                    at: self.now(),
                    error: Some(half.map_or("stale_target".into(), |h| {
                        typed_part(h.typed, h.total, "the user went on using the mouse or keyboard")
                    })),
                    observed: None,
                }
            } else {
                let began = *self.gap_since.get_or_insert_with(Instant::now);
                let started = Instant::now();
                let result = self.execute(&c);
                if self.half.is_some() && !result.ok && result.error.as_deref() == Some("stale_target") {
                    // The user's input cut the typing short: the rest waits
                    // its turn like any line, still within this line's time.
                    self.gap_since = Some(began);
                    self.wake = Some(Instant::now() + USER_GAP_POLL);
                    break;
                }
                self.half = None;
                // Eve's branch: what ran and why not, by its kind only.
                let waited = began.elapsed().as_secs_f64() - started.elapsed().as_secs_f64();
                let verb = verb_of(&c.line);
                if waited > 0.1 {
                    self.log.push(format!("step {verb} waited {waited:.1} s for the user's mouse or keyboard to rest"));
                }
                self.log.push(match &result.error {
                    None => format!("step {verb} done in {} ms", started.elapsed().as_millis()),
                    Some(e) => format!("step {verb} not done: {}", without_typed_text(e.split([':', '(']).next().unwrap_or(""))),
                });
                result
            };
            self.gap_since = None;
            self.finished.push(result);
            self.queue.pop_front();
        }
        self.send_results()
    }

    /// Echo: Drive, with the PC shared with the user (`ClientConfig::own_cursor`).
    fn own_cursor(&self) -> bool {
        self.cfg.own_cursor && self.cfg.mode == Mode::Drive
    }

    /// Echo, own cursor: the user is dragging, typing or holding a modifier
    /// right now, so this line waits. Letting go never waits, and neither
    /// does a line that goes on with what Echo itself holds.
    fn waits_for_gap(&self, c: &WireCommand) -> bool {
        if !self.own_cursor() || self.stopped || self.awaiting_pause {
            return false;
        }
        let acts = lines::parse(&c.line).is_ok_and(|l| l.posts_input() && !matches!(l, Line::Release { .. }));
        acts && self.b.input.held().is_empty() && self.user_is_at_it()
    }

    fn user_is_at_it(&self) -> bool {
        let now = safety::clock();
        self.b.input.user_busy() || now - self.last_key < TYPING_GAP_S || now - self.last_mouse < MOUSE_GAP_S
    }

    /// Eve's branch: keeps up with the window in front (`front::Work`). Only
    /// where Echo can bring its own window back.
    fn track_front(&mut self) -> Option<String> {
        if !self.own_cursor() || !self.b.capture.supports_front() {
            return None;
        }
        let front = self.b.capture.window_stamp()?;
        let pressed = self.last_press;
        let touch = self.b.input.last_touch().unwrap_or(pressed);
        self.work.follow(&front, pressed, touch);
        Some(front)
    }

    /// The user's window comes back, unless they went elsewhere themselves.
    fn give_front_back(&mut self) {
        let Some(theirs) = self.work.theirs.take() else {
            return;
        };
        // A click while Echo's window was in front chose what is in front now.
        if self.track_front().is_none() || !self.work.there || self.last_mouse > self.work.acted.max(self.work.looked) {
            return;
        }
        match self.b.capture.bring_front(&theirs) {
            Ok(()) => self.work.there = false,
            Err(e) => self.log.push(format!("the user's window did not come back: {e}")),
        }
    }

    fn listed_windows(&self, front: &str) -> Vec<brain::ListedWindow> {
        let displays = self.b.capture.displays();
        let mut above: Vec<[f64; 4]> = Vec::new();
        let mut listed = |w: crate::backend::OpenWindow| brain::ListedWindow {
            covered: !w.minimized && {
                let seen: f64 = privacy::visible_parts(w.rect, &above).iter().map(|r| r[2] * r[3]).sum();
                above.push(w.rect);
                seen < 0.4 * w.rect[2] * w.rect[3]
            },
            screen: if w.minimized { String::new() } else { crate::front::screen_name(w.rect, &displays) },
            front: same_window(&w.stamp, front),
            window: w.stamp,
            app: w.app,
            title: w.title.chars().take(200).collect(),
            minimized: w.minimized,
        };
        self.b.capture.open_windows().into_iter().filter(|w| !w.ours).take(24).map(&mut listed).collect()
    }

    /// Answers `window.front`, once the user pauses if their window is in front.
    fn poll_front(&mut self) -> Result<(), String> {
        let front = self.track_front();
        // The user typed while Echo's window was in front: theirs comes back at
        // once, and Echo looks again before it does anything.
        if self.work.theirs.is_some() && self.work.there && self.last_key > self.work.acted && self.queue.is_empty() {
            self.give_front_back();
        }
        let Some((q, since)) = self.fronting.clone() else {
            return Ok(());
        };
        let waited = since.elapsed();
        let mut answer = brain::FrontResult {
            query_id: q.query_id.clone(),
            ok: true,
            moved: false,
            touched: false,
            why: None,
            window: None,
            waited_ms: waited.as_millis() as u64,
            open: Vec::new(),
        };
        let no = |answer: &mut brain::FrontResult, why: &str| {
            answer.ok = false;
            answer.why = Some(why.to_string());
        };
        match front {
            _ if self.stopped => no(&mut answer, "stopped"),
            None => {} // nothing to keep apart here
            Some(_) if q.op == FrontOp::Give => {
                self.give_front_back();
                if q.fresh {
                    self.work = Default::default();
                }
            }
            Some(front) => {
                if q.fresh {
                    self.work = Default::default();
                    self.opened.clear();
                    self.unfinished = None;
                }
                let open = if matches!(q.op, FrontOp::Look | FrontOp::Show) { self.b.capture.open_windows() } else { Vec::new() };
                let ours = open.iter().any(|w| w.ours && same_window(&w.stamp, &front));
                // The key or click that sent the request is no work in another window.
                let sent = ours && self.last_press <= self.began && self.last_mouse <= self.began;
                if self.work.window.is_none() && ours {
                    // The request was typed in Echo's own box and that is still in front: the work is in the window below.
                    if let Some(below) = open.iter().find(|w| !w.ours && !w.minimized) {
                        self.work.begin(&below.stamp, safety::clock());
                        self.work.there = false;
                    }
                } else if self.work.window.is_none() && !front.is_empty() {
                    self.work.begin(&front, safety::clock());
                }
                let mut wanted = self.work.window.clone().filter(|_| !self.work.there);
                if q.op == FrontOp::Show {
                    wanted = q.window.clone().filter(|w| open.iter().any(|o| !o.ours && same_window(&o.stamp, w)));
                    if wanted.is_none() {
                        no(&mut answer, "gone");
                    }
                }
                if let Some(mine) = wanted {
                    let was_there = self.work.there;
                    if !sent && self.user_is_at_it() {
                        if waited.as_secs_f64() < q.wait_s {
                            return Ok(());
                        }
                        no(&mut answer, "busy");
                    } else if let Err(e) = self.b.capture.bring_front(&mine) {
                        self.log.push(format!("Echo's window did not come forward: {e}"));
                        no(&mut answer, "gone");
                    } else {
                        if !front.is_empty() && !was_there && !(ours && q.fresh) {
                            self.work.theirs = Some(front);
                        }
                        self.work.window = Some(mine);
                        self.work.there = true;
                        self.work.acted = safety::clock();
                        answer.moved = true;
                    }
                }
                answer.touched = self.work.changed_by_user();
                if q.op == FrontOp::Look && answer.ok {
                    self.work.looked = safety::clock();
                }
            }
        }
        self.fronting = None;
        answer.window = self.b.capture.window_stamp().filter(|w| !w.is_empty());
        if q.op == FrontOp::Look {
            answer.open = self.listed_windows(answer.window.as_deref().unwrap_or_default());
        }
        // The brain checks the program in front before it types: it may only know of the box the request was typed in.
        let news = answer.window.as_ref().is_some_and(|w| !same_window(w, &self.told_front));
        if answer.moved || news && q.op != FrontOp::Give {
            self.last_focus = None;
            self.report_focus(None, true, false)?;
        }
        self.send(ev::FRONT_RESULT, &answer)
    }

    /// How long this line may wait for a gap.
    fn gap_max(&self, c: &WireCommand) -> Duration {
        let chars = match lines::parse(&c.line) {
            Ok(Line::Type { text }) => text.chars().count(),
            _ => 0,
        };
        let done = self.half.as_ref().map_or(0, |h| h.typed);
        USER_GAP_MAX.saturating_sub(TYPE_CHAR * chars.saturating_sub(done) as u32)
    }

    /// Echo, own cursor: types `text` where the keyboard is, from where the
    /// line was cut short if it was. `Err` with `self.half` set: cut short
    /// again, and the rest may go out in the next gap.
    fn type_text(&mut self, c: &WireCommand, text: &str, target: Option<TargetBinding>) -> Result<Value, String> {
        let text = text.replace("\r\n", "\n");
        let total = text.chars().count();
        let mut half = self.half.take().filter(|h| h.cmd_id == c.cmd_id);
        if half.is_none() {
            self.field_known = self.own_cursor() && self.table_target().is_some_and(|t| self.b.ax.typing_begins(t));
        }
        if let Some(h) = &mut half {
            self.back_to_the_typing();
            let mut why = if self.b.input.last_touch().is_none_or(|t| t >= h.since) {
                Some("the user clicked or typed in that window")
            } else if h.place.is_none() || self.b.input.typing_place() != h.place {
                Some("another window or field got the keyboard")
            } else {
                None
            };
            // Eve's branch: a click there is no reason to stop when the text is
            // as Echo left it: the insertion point goes back behind it.
            if why.is_some() && self.field_known {
                let typed: String = text.chars().take(h.typed).collect();
                match self.b.ax.go_on_after(&typed) {
                    Ok(()) => {
                        why = None;
                        h.since = safety::clock();
                        self.log.push("typing goes on where it stopped: the text there is as Echo left it".into());
                    }
                    Err(e) => self.log.push(format!("typing cannot go on by itself: {e}")),
                }
            }
            if let Some(why) = why {
                self.log.push(format!("typing not finished: {} of {total} characters: {why}", h.typed));
                return Err(typed_part(h.typed, total, why));
            }
        }
        let from = half.as_ref().map_or(0, |h| h.typed);
        let since = half.map_or_else(safety::clock, |h| h.since);
        let rest = text.chars().skip(from).collect();
        let error = match self
            .b
            .input
            .post(&[plan::PlannedEvent::Unicode { text: rest }], self.cfg.mode, target)
        {
            Ok(via) => {
                if from > 0 {
                    self.log.push(format!("typing finished: the last {} of {total} characters", total - from));
                }
                return Ok(json!({ "via": via }));
            }
            Err(e) => e,
        };
        self.release_input();
        let cut = self.b.input.typing_cut();
        let typed = from + cut.as_ref().map_or(0, |cut| cut.typed);
        self.log.push(format!("typing cut short after {typed} of {total} characters: {error}"));
        if !by_the_user(&error) {
            return Err(error);
        }
        if typed == 0 {
            return Err(format!("stale_target: {error}"));
        }
        let place = cut.and_then(|cut| cut.place);
        if place.is_none() && !self.field_known {
            return Err(typed_part(typed, total, "the user clicked or typed"));
        }
        self.half = Some(HalfTyped { cmd_id: c.cmd_id.clone(), typed, total, place, since });
        Err("stale_target".into()) // not sent: `run_queue` keeps the line
    }

    /// Eve's branch: the window with the half typed line comes back in front.
    fn back_to_the_typing(&mut self) {
        let Some(front) = self.track_front() else { return };
        let Some(mine) = self.work.window.clone().filter(|_| !self.work.there) else { return };
        match self.b.capture.bring_front(&mine) {
            Ok(()) => {
                if !front.is_empty() {
                    self.work.theirs = Some(front);
                }
                self.work.there = true;
                self.work.acted = safety::clock();
            }
            Err(e) => self.log.push(format!("the window with the half typed text did not come back: {e}")),
        }
    }

    /// Echo, own cursor: after the picture this typed line was planned on, the
    /// user did something in the window it goes to, so the keys could land
    /// elsewhere. Without word from the backend, any key or button counts. (A
    /// window that came to the front since is `WireCommand::window`'s to find.)
    fn typing_is_stale(&self, line: &Line, seq: u32, window_checked: bool) -> bool {
        let press = match self.b.input.last_touch() {
            Some(t) if window_checked => t,
            _ => self.last_press,
        };
        let seen = self.frame_times.iter().find(|(s, _)| *s == seq).map_or(f64::INFINITY, |(_, t)| *t);
        self.own_cursor()
            && matches!(line, Line::Type { .. } | Line::Press { .. } | Line::Hold { .. })
            && self.b.input.held().is_empty()
            && press > seen.max(self.press_floor)
    }

    /// Echo, own cursor: after a posted line, the pointer goes back to where
    /// the user had it, moved on by what their hand did meanwhile. `at` is
    /// where the line left it.
    fn give_pointer_back(&mut self, home: Option<(f64, f64)>, at: Option<(f64, f64)>) {
        std::thread::sleep(CLICK_REST);
        let (Some(home), Some(at), Some(now)) = (home, at, self.b.input.pointer()) else {
            return;
        };
        // Whole pixels against a pixel's middle: a small difference is no move.
        let by = |now: f64, at: f64| if (now - at).abs() < 2.0 { 0.0 } else { now - at };
        let to = (home.0 + by(now.0, at.0), home.1 + by(now.1, at.1));
        if let Err(e) = self.b.input.move_pointer(to.0, to.1) {
            self.log.push(format!("pointer not given back: {e}"));
        }
    }

    /// Echo, own cursor: nothing more to do at the spot a `move` left the
    /// pointer on, so the user gets it back.
    fn go_home(&mut self) {
        if self.b.input.held().is_empty()
            && let Some((x, y)) = self.home.take()
        {
            let _ = self.b.input.move_pointer(x, y);
        }
    }

    /// Echo: send the companion to a pointer line's target. Zero when the line
    /// has none or cannot run; `run` then says why.
    fn fly_ahead(&mut self, c: &WireCommand) -> Duration {
        if self.cfg.mode != Mode::Drive || self.stopped || self.awaiting_pause {
            return Duration::ZERO;
        }
        let Ok(line) = lines::parse(&c.line) else {
            return Duration::ZERO;
        };
        if line.point().is_none()
            || safety::check_mode(self.cfg.mode, c.mode, self.cfg.drive_consent, self.binding().is_some()).is_err()
        {
            return Duration::ZERO;
        }
        let Some((_, mapping, _)) = c
            .frame_seq
            .or(c.seq)
            .and_then(|seq| self.frames.iter().find(|(s, ..)| *s == seq))
        else {
            return Duration::ZERO;
        };
        let to = plan::plan(&line, mapping).ok().and_then(|events| {
            events.iter().find_map(|e| match e {
                plan::PlannedEvent::MouseMove { x, y } => Some((*x, *y)),
                _ => None,
            })
        });
        match (to, self.overlay.as_mut()) {
            (Some((x, y)), Some(o)) => o.fly_to(x, y),
            _ => Duration::ZERO,
        }
    }

    fn send_results(&mut self) -> Result<(), String> {
        if self.finished.is_empty() {
            return Ok(());
        }
        let results = std::mem::take(&mut self.finished);
        let last = results.last().map(|r| r.cmd_id.clone());
        if self.cfg.mode != Mode::DryRun && results.iter().any(|r| r.ok) {
            // Echo: watch the screen until the batch's effect is drawn.
            let now = self.now();
            self.settle = Some(Settle {
                start: now,
                last_change: now,
                changed: false,
            });
        }
        self.results.extend(results.iter().cloned());
        self.send(ev::COMMAND_RESULTS, &CommandResults { results })?;
        if let Some(last) = last {
            // Echo: read focus once the app has handled the batch's input, and
            // say so, so the brain need not wait a fixed lag for it.
            let settled = self.cfg.mode != Mode::DryRun && self.b.ax.settle_input();
            self.settled_after = settled.then(|| last.clone());
            self.report_focus(Some(last), true, settled)?;
        }
        Ok(())
    }

    /// Echo: `client.state` after a batch ran, with the target's focused
    /// element (`ax_focus`, read after `after_cmd`), as the macOS app reports
    /// it, so the brain's safety gate can tell a text field from a button
    /// before the next Space or Return. Private mode outside dry-run only:
    /// that is where a target is bound and input was posted to it.
    ///
    /// `always`: after a batch a report is always sent; on a frame (`false`)
    /// only when the focus differs from the last one sent, as the macOS app
    /// reports on change. `after_cmd`: the last command run before the read.
    fn report_state(&mut self, after_cmd: Option<String>, always: bool) -> Result<(), String> {
        let settled = after_cmd.is_some() && after_cmd == self.settled_after;
        self.report_focus(after_cmd, always, settled)
    }

    fn report_focus(&mut self, after_cmd: Option<String>, always: bool, settled: bool) -> Result<(), String> {
        if self.cfg.mode == Mode::DryRun {
            return Ok(());
        }
        // Private: the bound app. Full screen (the whole screen is shared):
        // the app in front, as the macOS app reports the frontmost app's
        // focus; nothing is reported while the front app is unknown.
        let binding = match self.cfg.scope {
            CaptureScope::Private { binding, .. } => binding,
            CaptureScope::FullScreen { .. } => match self.b.probe.frontmost() {
                Some(b) => b,
                None => return Ok(()),
            },
        };
        self.last_focus_poll_at = self.now();
        let focus = self.b.ax.focus(binding);
        let key = (binding, focus.as_ref().map(|f| (f.role.clone(), f.title.clone())));
        if !always && self.last_focus.as_ref() == Some(&key) {
            return Ok(());
        }
        self.last_focus = Some(key);
        self.told_front = self.b.capture.window_stamp().unwrap_or_default();
        let ax_focus = focus.map(|f| brain::AxFocus {
            role: f.role,
            title: f.title,
            context: f.context,
            page: f.page.then_some(true),
            after_cmd: after_cmd.clone(),
            settled: settled.then_some(true),
        });
        let (x, y) = self.b.input.pointer().unwrap_or((0.0, 0.0));
        let state = ClientState {
            held: self.b.input.held(),
            frontmost_app: privacy::frontmost_for_wire(self.b.probe.frontmost(), &self.cfg.scope),
            pointer: Point { x, y },
            drive_consent: (self.cfg.mode == Mode::Drive).then_some(self.cfg.drive_consent),
            front_program: self.front_program(),
            front_title: self.front_title(),
            ax_focus,
        };
        self.send(ev::CLIENT_STATE, &state)
    }

    fn execute(&mut self, c: &WireCommand) -> CommandResult {
        let before = self.track_front().filter(|_| self.work.window.is_some() && !self.work.there);
        let outcome = self.run(c);
        if outcome.is_ok() && lines::parse(&c.line).is_ok_and(|l| l.posts_input()) {
            self.work.acted = safety::clock();
            if matches!(lines::parse(&c.line), Ok(Line::Open { .. }))
                && let Some(front) = self.track_front().filter(|f| !f.is_empty())
            {
                // What was opened is Echo's window now. The user was in another one: they get it back.
                let now = self.work.acted;
                self.work.begin(&front, now);
                if let Ok(v) = &outcome
                    && v["open"] == "app"
                    && let Ok(Line::Open { target }) = lines::parse(&c.line)
                {
                    let name = target.trim().to_lowercase().trim_end_matches(".exe").to_string();
                    self.opened.retain(|(n, _)| *n != name);
                    self.opened.push((name, front.clone()));
                }
                if before.is_some() {
                    self.work.theirs = before;
                }
            }
        }
        let at = self.now();
        match outcome {
            Ok(observed) => CommandResult {
                cmd_id: c.cmd_id.clone(),
                ok: true,
                at,
                error: None,
                observed: Some(observed),
            },
            Err(error) => CommandResult {
                cmd_id: c.cmd_id.clone(),
                ok: false,
                at,
                error: Some(error),
                observed: None,
            },
        }
    }

    fn legacy_ink(&mut self, data: &Value) -> Result<(), String> {
        let p = &data["params"];
        if let Some(shape @ ("note" | "note_hide" | "sketch")) = data["shape"].as_str() {
            if self.stopped || !matches!(self.cfg.mode, Mode::Drive | Mode::Guide) {
                return Err("drawing disabled".into());
            }
            let mapping = self.frames.back().ok_or("no_frame_mapping")?.1;
            if shape == "note_hide" {
                let id = p["id"].as_str().unwrap_or("all");
                if let Some(o) = self.overlay.as_mut() {
                    // Text cards and drawings: `clear` alone would leave the cards.
                    let id = if id.is_empty() { "all" } else { id };
                    let _ = o.draw(crate::overlay::Ink {
                        shape: "erase".into(),
                        args: serde_json::json!({ "id": id }),
                        mapping,
                        ttl_ms: 100,
                    });
                }
                return Ok(());
            }
            let text = p["text"].as_str().map(str::trim).unwrap_or("");
            if shape == "sketch" {
                // Echo: a drawing (`screen.draw`): outlines and words in units of its own, no text to check here.
                if !p["shapes"].as_array().is_some_and(|s| (1..=200).contains(&s.len())) {
                    return Err("invalid drawing".into());
                }
            } else if text.is_empty() || text.chars().count() > 2000 {
                return Err("invalid note text".into());
            }
            if let Some(target) = self.table_target() {
                fn protected(nodes: &[privacy::AxNode]) -> bool {
                    nodes.iter().any(|n| n.secure || protected(&n.children))
                }
                if protected(&self.read_tree(target, mapping.region, mapping.frame)?) {
                    return Err("protected_field".into());
                }
            }
            let mut args = p.clone();
            if let Some(obj) = args.as_object_mut().filter(|_| shape == "note") {
                obj.entry("keep").or_insert(serde_json::json!(true));
            }
            let ttl_ms = data["ttl_ms"].as_u64().unwrap_or(600_000).clamp(500, 3_600_000);
            if let Some(o) = self.overlay.as_mut() {
                let _ = o.draw(crate::overlay::Ink {
                    shape: shape.into(),
                    args,
                    mapping,
                    ttl_ms,
                });
            }
            return Ok(());
        }
        let num = |key: &str| p[key].as_i64().filter(|v| v.abs_diff(0) <= 100000).ok_or("invalid ink");
        let line = match data["shape"].as_str() {
            Some("clear") => "clear".into(),
            Some("circle") => {
                let r = num("w")? / 2;
                format!("circle {} {} {r}", num("x")? + r, num("y")? + num("h")? / 2)
            }
            Some("rect") => format!("box {} {} {} {}", num("x")?, num("y")?, num("w")?, num("h")?),
            Some(shape @ ("line" | "arrow")) => {
                format!("{shape} {} {} {} {}", num("x1")?, num("y1")?, num("x2")?, num("y2")?)
            }
            Some("text") => format!("text {} {} {}", num("x")?, num("y")?, p["text"]),
            _ => return Err("unknown shape".into()),
        };
        let mapping = self.frames.back().ok_or("no_frame_mapping")?.1;
        self.draw_line(
            &line,
            mapping,
            data["ttl_ms"].as_u64().unwrap_or(4000).clamp(100, 30000),
        )?;
        Ok(())
    }

    fn draw_line(&mut self, line: &str, mapping: Mapping, ttl_ms: u64) -> Result<Value, String> {
        if self.stopped || !matches!(self.cfg.mode, Mode::Drive | Mode::Guide) {
            return Err("drawing disabled".into());
        }
        let [w, h] = mapping.frame;
        let Some(freefall_lines::Parsed::Command(cmd)) =
            freefall_lines::parse_line(line, Some(w.into()), Some(h.into()), 0, None, true)
        else {
            return Err("invalid drawing".into());
        };
        if !freefall_lines::draw::is_draw_verb(&cmd.verb) {
            return Err("not a drawing".into());
        }
        if cmd.verb != "clear"
            && cmd.verb != "erase"
            && let Some(target) = self.table_target()
        {
            fn protected(nodes: &[privacy::AxNode]) -> bool {
                nodes.iter().any(|n| n.secure || protected(&n.children))
            }
            if protected(&self.read_tree(target, mapping.region, mapping.frame)?) {
                return Err("drawing hidden near secure fields".into());
            }
        }
        let overlay = self.overlay.as_mut().ok_or("drawing unavailable")?;
        if cmd.verb == "clear" {
            overlay.clear();
        } else {
            overlay.draw(crate::overlay::Ink {
                shape: cmd.verb,
                args: Value::Object(cmd.args),
                mapping,
                ttl_ms,
            })?;
        }
        Ok(json!({"via":"overlay"}))
    }

    fn run(&mut self, c: &WireCommand) -> Result<Value, String> {
        if self.stopped || self.awaiting_pause {
            return Err("bad_command: stopped by the user".into());
        }
        let verb = c.line.split_whitespace().next().unwrap_or("").to_ascii_lowercase();
        if freefall_lines::draw::is_draw_verb(&freefall_lines::draw::alias(&verb)) {
            let seq = c.frame_seq.or(c.seq).ok_or("no_frame_mapping")?;
            let mapping = self
                .frames
                .iter()
                .find(|(s, ..)| *s == seq)
                .ok_or("no_frame_mapping")?
                .1;
            return self.draw_line(&c.line, mapping, 5500);
        }
        let line = lines::parse(&c.line).map_err(|e| format!("bad_command: {e}"))?;
        if !line.posts_input() {
            return Ok(json!({ "via": "noop" }));
        }
        let target = self.binding();
        safety::check_mode(self.cfg.mode, c.mode, self.cfg.drive_consent, target.is_some())?;
        if matches!(line, Line::Type { .. })
            && let Some((text, mut half)) = self.unfinished.take()
            && c.go_on == Some(true)
            && text == c.line
        {
            half.cmd_id = c.cmd_id.clone();
            self.half = Some(half);
        } else if c.go_on == Some(true) && self.half.is_none() {
            return Err("stale_target".into()); // never from the start again
        }
        if let Line::Type { text } = &line
            && self.half.as_ref().is_some_and(|h| h.cmd_id == c.cmd_id)
        {
            return self.type_text(c, text, target);
        }
        if !matches!(line, Line::Release { .. })
            && let Some(expected) = &c.window
            && (expected.is_empty() || self.b.capture.window_stamp().as_ref() != Some(expected))
        {
            return Err("stale_target".into());
        }
        // Eve's branch: never in a window the user switched to.
        let acts = line.posts_input() && !matches!(line, Line::Release { .. } | Line::Open { .. });
        self.track_front();
        if acts && self.own_cursor() && self.work.window.is_some() && !self.work.there && self.b.input.held().is_empty() {
            self.log.push(format!("step {} not run: the user's window is in front", verb_of(&c.line)));
            return Err("stale_target".into());
        }
        if line.is_element() {
            return self.run_element(c, &line);
        }
        if matches!(&line, Line::Release { key } if key == "all") {
            if self.cfg.mode == Mode::DryRun {
                return Ok(json!({ "via": "dry-run", "planned": ["release all"] }));
            }
            // The brain's own `release all` ends a drag where the pointer is.
            let released = self.release(false);
            return Ok(json!({ "via": "hid-events", "released": released }));
        }
        if let Line::Open { target } = &line {
            return self.open(target, c.new_window == Some(true));
        }
        let seq = c.frame_seq.or(c.seq).ok_or("no_frame_mapping")?;
        let (_, mapping, windows) = self.frames.iter().find(|(s, ..)| *s == seq).ok_or("no_frame_mapping")?;
        let mapping = *mapping;
        let mut events = plan::plan(&line, &mapping)?;
        if self.typing_is_stale(&line, seq, c.window.is_some()) {
            return Err("stale_target".into());
        }
        if self.own_cursor() {
            events = with_the_users_hand(events, safety::clock() - self.last_move < HAND_RESTS_S);
        }
        if c.window.is_some() && !matches!(line, Line::Release { .. }) {
            // Foreground can stay put while a different window covers the target.
            // Compare only the endpoint owners and bounds, never unrelated windows.
            let mut moves = events.iter().filter_map(|event| match event {
                plan::PlannedEvent::MouseMove { x, y } => Some((*x, *y)),
                _ => None,
            });
            if let Some(first) = moves.next() {
                let current = self.b.capture.windows();
                for (x, y) in [first, moves.next_back().unwrap_or(first)] {
                    if window_at(windows, x, y) != window_at(&current, x, y) {
                        return Err("stale_target".into());
                    }
                }
            }
        }
        if self.cfg.mode == Mode::DryRun {
            let planned: Vec<String> = events.iter().map(ToString::to_string).collect();
            return Ok(json!({ "via": "dry-run", "planned": planned }));
        }
        // Fail closed: typing into a password field needs the user's yes on
        // this very line, whatever the brain could name. Nothing is typed;
        // the brain asks and sends the line again with `confirmed`.
        // Return submits the field and Space presses what has focus, so they
        // need the yes too. Text that leaves the field with Tab and goes on
        // lands in a field this read never saw: it needs one as well (Echo,
        // Drive: only where the last read had a password field; it types rows
        // of tables that way).
        let tabs_on = leaves_field_then_types(&line)
            && (self.cfg.mode != Mode::Drive || self.secure.as_ref().is_some_and(|s| !s.is_empty()));
        // Echo, Drive: one yes per sign-in. Return as the very next line after
        // a password the user said yes to sends that password, and asks no more.
        let sends_it = std::mem::take(&mut self.secure_typed)
            && matches!(&line, Line::Press { keys } if keys.len() == 1 && submit_key(&keys[0]) == Some("return"));
        if self.cfg.mode == Mode::Drive {
            if !sends_it && (tabs_on || (into_focused_field(&line) && self.types_into_secure())) {
                if c.confirmed != Some(true) {
                    return Err(privacy::SECURE_FIELD.into());
                }
                self.secure_typed = matches!(line, Line::Type { .. });
            }
        } else if c.confirmed != Some(true) && (tabs_on || (into_focused_field(&line) && self.types_into_secure())) {
            return Err(privacy::SECURE_FIELD.into());
        }
        let own = self.own_cursor();
        self.acted = true;
        if own && let Line::Type { text } = &line {
            return self.type_text(c, text, target);
        }
        let end = events.iter().rev().find_map(|e| match e {
            plan::PlannedEvent::MouseMove { x, y } => Some((*x, *y)),
            _ => None,
        });
        let home = (own && end.is_some())
            .then(|| self.home.take().or_else(|| self.b.input.pointer()))
            .flatten();
        let posted = self.b.input.post(&events, self.cfg.mode, target);
        if own && end.is_some() {
            if posted.is_ok() && (matches!(line, Line::Move { .. }) || !self.b.input.held().is_empty()) {
                self.home = home; // a hover or a held button needs the pointer there
            } else {
                self.give_pointer_back(home, end);
            }
            if posted.is_ok() && !matches!(line, Line::Move { .. } | Line::Scroll { .. }) {
                self.press_floor = safety::clock(); // Echo's click set the focus
            }
        } else if own && matches!(line, Line::Release { .. }) && self.home.is_some() {
            std::thread::sleep(CLICK_REST);
            self.go_home();
        }
        match posted {
            Ok(via) => {
                if let Some(points) = &mut self.action_points
                    && let Some(plan::PlannedEvent::MouseMove { x, y }) = events
                        .iter()
                        .rev()
                        .find(|e| matches!(e, plan::PlannedEvent::MouseMove { .. }))
                {
                    // The stream shows the primary display. Use the actual posted
                    // destination (drag endpoint), never a model or JPEG coordinate.
                    let [left, top, w, h] = mapping.region;
                    if left == 0.0 && top == 0.0 && self.cfg.mode == Mode::Drive {
                        points.push(json!({
                            "ev": "action.point", "x": x.floor() as i64, "y": y.floor() as i64,
                            "w": 1, "h": 1, "screen_w": w as u32, "screen_h": h as u32
                        }));
                    }
                }
                if let Line::Click { x, y, .. } | Line::Double { x, y } = line {
                    self.clicked = Some(((x, y), mapping));
                    self.secure_focus = false;
                }
                Ok(json!({ "via": via }))
            }
            Err(e) => {
                // Part of the events may have gone out: let go of anything
                // the agent still holds before reporting the failure.
                let released = self.release_input();
                if !released.is_empty() {
                    self.log.push(format!("released after a failed post: {released:?}"));
                }
                if self.cfg.platform.as_deref() == Some("windows")
                    && self.cfg.mode == Mode::Background
                    && e == "off_target_window"
                    && let Some(hint) = refusal_hint(&events)
                {
                    self.refusals.push(InputRefusal {
                        cmd_id: c.cmd_id.clone(),
                        hint,
                    });
                }
                if own && by_the_user(&e) {
                    // Not a failure: the brain looks at the screen again and goes on.
                    return Err(format!("stale_target: {e}"));
                }
                Err(e)
            }
        }
    }

    /// Whether keys would land in a password field of the bound target: the
    /// last element line focused one, it has keyboard focus, or the last
    /// click landed in one. Reads roles, frames and focus only (no value).
    /// Fails closed: a read that fails (a timeout, a dead bus) or no frame
    /// to read it for counts as a password field. Without a target nothing
    /// is read (no other app's tree): Background needs a target, and this
    /// client refuses Drive, so it counts as one too.
    /// Echo, Drive: the program itself says what has the keyboard, which is
    /// quick and follows a Tab. When it says nothing (a program that draws
    /// its own fields), the name the brain has decides.
    fn types_into_secure(&mut self) -> bool {
        if self.cfg.mode == Mode::Drive {
            return match self.table_target().and_then(|t| self.b.ax.focus(t)) {
                Some(f) => f.role == privacy::SECURE_ROLE,
                None => self.secure_focus,
            };
        }
        if self.secure_focus {
            return true;
        }
        let Some(target) = self.binding() else {
            return true;
        };
        let (clicked, m) = match self.clicked {
            Some((p, m)) => (Some(p), m),
            None => match self.frames.back() {
                Some((_, m, _)) => (None, *m),
                None => return true,
            },
        };
        match self.read_tree(target, m.region, m.frame) {
            Ok(tree) => privacy::types_into_secure(&tree, target, clicked),
            Err(e) => {
                self.log
                    .push(format!("focus read failed, counted as a password field: {e}"));
                true
            }
        }
    }

    /// Let go of every key and button the agent holds (drive mode), as a stop
    /// does: a held mouse button goes back to where it went down first.
    /// Returns the names released; a failure is logged, never fatal.
    pub fn release_input(&mut self) -> Vec<String> {
        self.release(true)
    }

    fn release(&mut self, back: bool) -> Vec<String> {
        if self.cfg.mode.posts_nothing() {
            return Vec::new();
        }
        let res = if back {
            self.b.input.let_go()
        } else {
            self.b.input.release_all()
        };
        match res {
            Ok(names) => names,
            Err(e) => {
                self.log.push(format!("release failed: {e}"));
                Vec::new()
            }
        }
    }

    /// The OS user-input monitor, polled between brain messages and before
    /// every command.
    pub fn set_user_monitor(&mut self, monitor: UserMonitor) {
        self.monitor = Some(monitor);
    }

    /// Echo: show confirmations on screen instead of answering by policy.
    pub fn set_confirmer(&mut self, confirmer: Box<dyn Confirmer>) {
        self.confirmer = Some(confirmer);
    }

    /// Echo: draw the on-screen companion.
    pub fn set_overlay(&mut self, overlay: Box<dyn crate::overlay::Overlay>) {
        self.overlay = Some(overlay);
    }

    /// Echo: the task ended here (time up, Esc twice): the companion says so.
    pub fn finish_overlay(&mut self, ok: bool) {
        if let Some(o) = self.overlay.as_mut() {
            o.finish(ok);
        }
    }

    /// Echo: confirmations still on screen.
    pub fn pending_confirms(&self) -> Vec<String> {
        self.pending.iter().map(|(id, _)| id.clone()).collect()
    }

    /// Echo: answer a confirmation from elsewhere. First answer
    /// wins: one already settled returns false and changes nothing; an open
    /// one is taken off the screen and answered.
    pub fn answer_confirm(&mut self, confirm_id: &str, approved: bool, by: &str) -> Result<bool, String> {
        // Eve's branch: the question at start is answered on its own pill only.
        if safety::is_session_ok(confirm_id) {
            return Ok(false);
        }
        let Some(i) = self.pending.iter().position(|(id, _)| id == confirm_id) else {
            return Ok(false);
        };
        let (id, mut p) = self.pending.remove(i);
        p.close();
        self.settle_confirm(&id, approved && !self.stopped, by)?;
        Ok(true)
    }

    /// Send answers given on screen; after Esc twice every open one is no.
    /// Echo: `capture.crop` with `text`. The words are read on another thread;
    /// `poll_reading` answers. Nothing is read when it is not certain where the
    /// password fields of the app in front are.
    fn start_reading(&mut self, q: &CropQuery) -> Result<(), String> {
        if let Some(old) = self.reading.take() {
            self.send_words(&old.query_id, old.seq, None)?;
        }
        let frame = self.frames.back().filter(|f| f.0 == q.seq).map(|(_, m, w)| (*m, w.clone()));
        let started = match (self.table_target(), frame) {
            (Some(target), Some((mapping, windows)))
                if !self.stopped
                    && self.seq == q.seq
                    && self.guard.tripped().is_none()
                    && self.guard.allow(self.cfg.scope.binding(), self.b.probe.as_ref()) =>
            {
                // The picture may be from just before this look: what was a password field then counts too.
                let before = self.secure.take();
                self.secure = match self.read_tree(target, mapping.region, mapping.frame) {
                    Ok(tree) => privacy::secure_rects(&tree),
                    Err(_) => None,
                };
                self.secure.clone().zip(before).and_then(|(mut secure, before)| {
                    secure.extend(before);
                    let lines = self.b.capture.read_text(self.cfg.scope.display(), q.seq, q.rect)?;
                    Some(Reading {
                        query_id: q.query_id.clone(),
                        seq: q.seq,
                        target,
                        mapping,
                        windows,
                        secure,
                        lines,
                        until: Instant::now() + READ_LIMIT,
                    })
                })
            }
            _ => None,
        };
        if started.is_none() {
            return self.send_words(&q.query_id, q.seq, None);
        }
        self.reading = started;
        Ok(())
    }

    fn poll_reading(&mut self) -> Result<(), String> {
        let Some(r) = self.reading.as_ref() else { return Ok(()) };
        let lines = match r.lines.try_recv() {
            Ok(lines) => Some(lines),
            Err(TryRecvError::Empty) if Instant::now() < r.until => return Ok(()),
            Err(_) => None,
        };
        let Some(mut r) = self.reading.take() else { return Ok(()) };
        // Another app came in front meanwhile, or nobody knows any more where the password fields are: nothing.
        let same = !self.stopped && self.guard.tripped().is_none() && self.table_target() == Some(r.target);
        let lines = lines.filter(|_| same).zip(self.secure.clone()).map(|(lines, now)| {
            r.secure.extend(now);
            privacy::words_told(lines, &r.secure, &r.windows, r.target, r.mapping.region, r.mapping.frame)
        });
        self.send_words(&r.query_id, r.seq, lines)
    }

    fn send_words(&mut self, query_id: &str, seq: u32, lines: Option<ReadLines>) -> Result<(), String> {
        self.send(
            ev::CROP_RESULT,
            &brain::CropResult {
                query_id: query_id.to_string(),
                seq,
                jpeg: None,
                rect: None,
                size: None,
                lines,
            },
        )
    }

    fn poll_confirms(&mut self) -> Result<(), String> {
        let mut i = 0;
        while i < self.pending.len() {
            let answer = if self.stopped {
                self.pending[i].1.close();
                Some((false, "stop"))
            } else {
                self.pending[i].1.answer().map(|a| match a {
                    ConfirmAnswer::Approved => (true, "pc"),
                    ConfirmAnswer::Denied => (false, "pc"),
                    ConfirmAnswer::TimedOut => (false, "timeout"),
                })
            };
            match answer {
                Some((approved, by)) => {
                    let (id, _) = self.pending.remove(i);
                    self.settle_confirm(&id, approved, by)?;
                }
                None => i += 1,
            }
        }
        Ok(())
    }

    fn settle_confirm(&mut self, confirm_id: &str, approved: bool, by: &str) -> Result<(), String> {
        self.log.push(format!(
            "confirm {confirm_id} {} by {by}",
            if approved { "approved" } else { "denied" }
        ));
        self.confirms.push((confirm_id.to_string(), approved, by.to_string()));
        self.press_floor = safety::clock(); // the click or key that answered it
        self.send(
            ev::CONFIRM_REPLY,
            &ConfirmReply {
                confirm_id: confirm_id.to_string(),
                approved,
            },
        )
    }

    /// Feed everything the user did since the last poll to the session.
    /// Returns the strongest decision (KillAll over Interrupt over Ignore).
    pub fn poll_user(&mut self) -> Result<Decision, String> {
        let events = match self.monitor.as_mut() {
            Some(m) => m(),
            None => return Ok(Decision::Ignore),
        };
        let mut strongest = Decision::Ignore;
        for e in events {
            match self.on_user_event(e)? {
                Decision::KillAll => strongest = Decision::KillAll,
                Decision::Interrupt if strongest == Decision::Ignore => strongest = Decision::Interrupt,
                _ => {}
            }
        }
        Ok(strongest)
    }

    /// `open "name"`: no input events. A session with a target app opens only
    /// that app (`Notepad` is `notepad.exe`), or a link in it when it is a
    /// browser (the backend checks that). Dry-run plans it; Guide never
    /// opens anything. Echo: the backend opens it (crate::open), like the
    /// macOS client's Executor.open; Drive brings it forward.
    fn open(&mut self, name: &str, new_window: bool) -> Result<Value, String> {
        let app = |s: &str| s.trim().to_lowercase().trim_end_matches(".exe").to_string();
        let link = crate::open::link_url(name).map_err(str::to_string)?;
        let (target, target_name) = match &self.cfg.scope {
            CaptureScope::Private { binding, name, .. } => (Some(*binding), Some(name.clone())),
            CaptureScope::FullScreen { .. } => (None, None),
        };
        if link.is_none()
            && let Some(t) = &target_name
            && app(name) != app(t)
        {
            return Err("off_target_app".into());
        }
        if self.cfg.mode == Mode::DryRun {
            return Ok(json!({ "via": "dry-run", "planned": ["open"] }));
        }
        if self.cfg.mode == Mode::Guide {
            return Err("bad_command: Guide mode never opens apps".into());
        }
        // Eve's branch: an app such as Notepad starts another window each time.
        // The one this request opened before holds its work.
        if !new_window
            && self.cfg.mode == Mode::Drive
            && let Some((_, window)) = self.opened.iter().rev().find(|(n, _)| *n == app(name)).cloned()
            && self.b.capture.bring_front(&window).is_ok()
        {
            return Ok(json!({ "via": "shell", "open": "app", "opened_app": name, "note": crate::open::SAME_WINDOW }));
        }
        let r = self.b.input.open(&crate::open::OpenRequest {
            new_window,
            name: name.to_string(),
            activate: self.cfg.mode == Mode::Drive,
            target,
            target_name,
        })?;
        let mut v = json!({ "via": "shell", "open": r.kind });
        if let Some(a) = r.opened_app {
            v["opened_app"] = json!(a);
        }
        if let Some(n) = r.note {
            v["note"] = json!(n);
        }
        Ok(v)
    }

    /// Echo: fill form fields of the app in front by their visible names. Every
    /// rule that holds for typing holds here: no guide mode, drive only with consent.
    fn fill_fields(&mut self, fields: &[AxFill]) -> Vec<AxFilled> {
        let all = |how: &str| {
            fields
                .iter()
                .map(|f| AxFilled { name: f.name.clone(), how: how.into(), role: String::new() })
                .collect::<Vec<_>>()
        };
        let target = self.table_target();
        if self.cfg.mode == Mode::DryRun
            || safety::check_mode(self.cfg.mode, None, self.cfg.drive_consent, target.is_some()).is_err()
        {
            return all("refused");
        }
        let (Some(target), Some(m)) = (target, self.frames.back().map(|(_, m, _)| *m)) else {
            return all("missing");
        };
        let Ok(tree) = self.read_tree(target, m.region, m.frame) else {
            return all("missing");
        };
        let (table, _) = privacy::element_table(&tree, target, m.frame);
        self.acted = true;
        fields
            .iter()
            .map(|f| {
                let (how, role) = self.fill_field(target, &table, f);
                AxFilled { name: f.name.clone(), how: how.into(), role }
            })
            .collect()
    }

    /// One field of `fill_fields`: what came of it, and its role (or what the brain needs to go on).
    fn fill_field(&mut self, target: TargetBinding, table: &[AxElement], f: &AxFill) -> (&'static str, String) {
        fn told(done: Result<&'static str, String>, role: &str) -> (&'static str, String) {
            match done {
                Ok(how) => (how, role.to_string()),
                // The entries of the list, for another try.
                Err(why) if why.starts_with("options: ") => ("options", why[9..].to_string()),
                // A date field: each of its number boxes with the keys it wants.
                Err(why) if why.starts_with("parts: ") => ("parts", why[7..].to_string()),
                Err(_) => ("refused", role.to_string()),
            }
        }
        let mut found = f.at.and_then(|at| field_at(table, at));
        if f.at.is_none() {
            // The name as it was said, then without the role a planner put before it ("slider Hours").
            for name in [Some(f.name.clone()), without_role(&f.name)].into_iter().flatten() {
                found = field_exact(table, &name);
                if found.is_none()
                    && let Some(boxes) = parts_named(table, &name)
                    && let Some(done) = self.b.ax.fill_parts(target, &boxes, &f.text)
                {
                    let off = boxes.iter().any(|e| e.enabled == Some(false));
                    return if off { ("refused", boxes[0].role.clone()) } else { told(done, &boxes[0].role) };
                }
                found = found.or_else(|| field_near(table, &name)).or_else(|| choice_named(table, &name, &f.text));
                if found.is_some() {
                    break;
                }
            }
        }
        match found {
            None => ("missing", String::new()),
            Some(e) if e.enabled == Some(false) => ("refused", e.role.clone()),
            // Ticking "I agree to pay" is a decision, like clicking it: the brain sees the whole name first.
            Some(e) if !f.choice && is_choice(e) => {
                ("choice", [&e.title, &e.label].into_iter().flatten().cloned().collect::<Vec<_>>().join(" "))
            }
            Some(e) => told(self.b.ax.fill(target, e, &f.text), &e.role),
        }
    }

    fn run_element(&mut self, c: &WireCommand, line: &Line) -> Result<Value, String> {
        let r = c.element.as_ref().ok_or("bad_command: element line without a table")?;
        // The app the table was read from (full screen: the app then in front).
        let target = match self.binding() {
            Some(b) => b,
            None if self.cfg.mode == Mode::DryRun => return Err("no_target_app".into()),
            None => self
                .tables
                .iter()
                .find(|(t, _, _)| *t == r.table)
                .map(|(_, b, _)| *b)
                .ok_or("stale_target")?,
        };
        let n = match line {
            Line::PressElement { n } | Line::TypeElement { n, .. } | Line::FocusElement { n } => *n,
            _ => unreachable!(),
        };
        if n != r.n {
            return Err("bad_command: element id differs from the table reference".into());
        }
        let (_, _, table) = self
            .tables
            .iter()
            .find(|(t, _, _)| *t == r.table)
            .ok_or("stale_target")?;
        let el = table.iter().find(|e| e.n == Some(n)).cloned().ok_or("stale_target")?;
        // Re-read: the element must still be there with the same role, name and frame.
        let m = self.frames.back().map(|(_, m, _)| *m).ok_or("no_frame_mapping")?;
        let tree = self.read_tree(target, m.region, m.frame)?;
        let (now, _) = privacy::element_table(&tree, target, m.frame);
        let same = |e: &AxElement| {
            e.role == el.role
                && (
                    e.title.as_ref(),
                    e.label.as_ref(),
                    e.placeholder.as_ref(),
                    e.id.as_ref(),
                ) == (
                    el.title.as_ref(),
                    el.label.as_ref(),
                    el.placeholder.as_ref(),
                    el.id.as_ref(),
                )
                && (e.x - el.x).abs() <= 1
                && (e.y - el.y).abs() <= 1
                && (e.w - el.w).abs() <= 1
                && (e.h - el.h).abs() <= 1
        };
        let current = now.into_iter().find(same).ok_or("stale_target")?;
        let action = match line {
            Line::PressElement { .. } => AxAction::Press,
            Line::FocusElement { .. } => AxAction::Focus,
            Line::TypeElement { text, .. } => AxAction::Insert(text.clone()),
            _ => unreachable!(),
        };
        if current.enabled == Some(false) && action != AxAction::Focus {
            return Err("element_disabled".into());
        }
        // Background mode must not steal foreground focus (#747): a Focus
        // action (or Press on a text field, which focuses) is refused
        // recoverably so the planner can use coordinates or ask for Drive.
        // Dry-run above already planned it without posting anything.
        // A password row: every element line on it would focus it (`type #N`
        // focuses it before the keys), so in Background it is refused here,
        // before the `secure_field` check, whether or not the line carries the
        // yes: the user is never asked for a line that cannot run.
        let secure_row = current.role == privacy::SECURE_ROLE;
        if self.cfg.mode == Mode::Background && secure_row {
            return Err(privacy::SECURE_BACKGROUND_FOCUS.into());
        }
        if self.cfg.mode == Mode::Background
            && (matches!(action, AxAction::Focus)
                || (matches!(action, AxAction::Press)
                    && matches!(current.role.as_str(), "field" | "combobox" | "document")))
        {
            return Err(
                "background_focus: focusing would steal the foreground in Background mode; use coordinates or Drive mode"
                    .into(),
            );
        }
        let read_back = json!({ "role": current.role, "title": current.title, "label": current.label });
        if self.cfg.mode == Mode::DryRun {
            let verb = match action {
                AxAction::Press => "press",
                AxAction::Focus => "focus",
                AxAction::Insert(_) => "insert",
            };
            return Ok(json!({ "via": "dry-run", "planned": [format!("ax {verb} #{n}")], "element": read_back }));
        }
        if self.cfg.mode == Mode::Drive
            && let Some(o) = self.overlay.as_mut()
            && let Ok((x, y)) = m.to_global(current.x + current.w / 2, current.y + current.h / 2)
        {
            // The press acts on the element, not on a point: nothing can go
            // stale in this short wait. The next line polls the user.
            std::thread::sleep(o.fly_to(x, y));
        }
        self.acted = true;
        // Focus moves to this element (or stays where it was if acting fails).
        self.clicked = None;
        let secure = current.role == privacy::SECURE_ROLE;
        if secure && let AxAction::Insert(text) = &action {
            // Never typed into without the user's yes on this line. With it:
            // AX focus, then the keys (a password field's value is never read
            // or set through accessibility).
            if c.confirmed != Some(true) {
                return Err(privacy::SECURE_FIELD.into());
            }
            self.b.ax.act(target, &current, &AxAction::Focus)?;
            self.secure_focus = true;
            self.secure_typed = self.cfg.mode == Mode::Drive;
            let events = plan::plan(&Line::Type { text: text.clone() }, &m)?;
            let via = self.b.input.post(&events, self.cfg.mode, Some(target)).inspect_err(|_| {
                let _ = self.b.input.release_all();
            })?;
            return Ok(json!({ "via": via, "element": read_back }));
        }
        let via = self.b.ax.act(target, &current, &action)?;
        self.secure_focus = secure;
        self.secure_typed = false;
        Ok(json!({ "via": via, "element": read_back }))
    }

    /// Feed one user input event from the OS monitor. Esc twice stops the
    /// session for good; other user input NACKs what is in flight.
    ///
    /// Takeover follows the macOS client: it applies while commands are in
    /// flight, the agent is deciding or holds input, and not in background or
    /// guide mode (the user keeps working elsewhere there). Esc twice applies
    /// in every mode. Both let go of whatever the agent holds.
    pub fn on_user_event(&mut self, e: UserEvent) -> Result<Decision, String> {
        if e.tag != safety::EVENT_TAG
            && matches!(e.kind, safety::UserEventKind::KeyDown { escape: true })
            && let Some(o) = self.overlay.as_mut()
        {
            o.clear();
        }
        let own = self.own_cursor();
        if own && e.tag != safety::EVENT_TAG {
            use safety::UserEventKind::*;
            match e.kind {
                MouseMove => {
                    self.home = None;
                    self.last_move = self.last_move.max(e.t);
                }
                KeyDown { .. } | KeyUp => self.last_key = self.last_key.max(e.t),
                MouseDown | MouseUp | Scroll => self.last_mouse = self.last_mouse.max(e.t),
            }
            if matches!(e.kind, KeyDown { .. } | MouseDown) {
                self.last_press = self.last_press.max(e.t);
            }
        }
        // Sharing the PC, nothing the user does interrupts but Esc twice.
        let interrupts = !own && !matches!(self.cfg.mode, Mode::Background | Mode::Guide);
        let moved = e.tag != safety::EVENT_TAG && e.kind == safety::UserEventKind::MouseMove;
        let goes_on = moved && self.going.goes_on(e.t);
        // Echo: a move alone never pauses a request nothing was done for yet (2026-12-22: "open
        // WhatsApp" was paused and lost while Echo still thought). Clicks, keys and Esc do.
        if moved
            && (self.hand.as_mut().is_some_and(|h| h.still_moving(e.t))
                || !self.acted && self.b.input.held().is_empty())
        {
            return Ok(Decision::Ignore);
        }
        // Let the user reach and answer a confirmation dialog.
        let deciding = (self.thinking || self.live_work) && self.pending.iter().all(|(id, _)| safety::is_session_ok(id));
        let acting = !self.queue.is_empty() || !self.b.input.held().is_empty();
        let busy = interrupts && (deciding || acting);
        let d = self.arbiter.observe(e, busy);
        if moved && !acting && !goes_on && d == Decision::Interrupt {
            return Ok(Decision::Ignore); // Echo: only thinking between two steps
        }
        let scope = match d {
            Decision::Ignore => return Ok(d),
            Decision::Interrupt => {
                if let Some(o) = self.overlay.as_mut() {
                    o.label("Paused", Some("Paused · say continue"));
                }
                NackScope::UserInput
            }
            Decision::KillAll => {
                self.stopped = true;
                if let Some(o) = self.overlay.as_mut() {
                    o.finish(false);
                }
                NackScope::Escape
            }
        };
        self.awaiting_pause |= self.live_work || self.live.as_ref().is_some_and(|s| s.on);
        self.live_work = false;
        self.thinking = false;
        let released = self.release_input();
        self.go_home();
        self.give_front_back();
        self.work = Default::default();
        self.wake = None;
        self.gap_since = None;
        self.half = None;
        let cmd_ids: Vec<String> = self.queue.drain(..).map(|c| c.cmd_id).collect();
        let at = self.now();
        self.finished.extend(cmd_ids.iter().map(|id| CommandResult {
            cmd_id: id.clone(),
            ok: false,
            at,
            error: Some("bad_command: interrupted by the user".into()),
            observed: None,
        }));
        let nack = InputNack {
            scope,
            cmd_ids,
            released,
        };
        self.send(ev::INPUT_NACK, &nack)?;
        self.send_results()?;
        Ok(d)
    }

    /// Echo: the program in front, only while the whole screen is shared.
    fn front_title(&self) -> Option<String> {
        match self.cfg.scope {
            CaptureScope::FullScreen { .. } => self.b.probe.front_title(),
            _ => None,
        }
    }

    fn front_program(&self) -> Option<String> {
        match self.cfg.scope {
            CaptureScope::FullScreen { .. } => self.b.probe.front_program(),
            _ => None,
        }
    }

    /// `client.state` with the pointer and held keys. `frontmost` is the
    /// frontmost app instance; only the target's name is ever sent.
    pub fn send_state(
        &mut self,
        held: Vec<String>,
        pointer: Point,
        frontmost: Option<TargetBinding>,
    ) -> Result<(), String> {
        let state = ClientState {
            held,
            frontmost_app: privacy::frontmost_for_wire(frontmost, &self.cfg.scope),
            pointer,
            drive_consent: (self.cfg.mode == Mode::Drive).then_some(self.cfg.drive_consent),
            front_program: self.front_program(),
            front_title: self.front_title(),
            ax_focus: None,
        };
        self.send(ev::CLIENT_STATE, &state)
    }

    /// The CLI prints these once at exit, after releasing input.
    pub fn refusal_hints(&self) -> impl Iterator<Item = String> + '_ {
        self.refusals.iter().map(|r| format!("{}: {}", r.cmd_id, r.hint))
    }
}

/// Exit, an error or a panic: never leave a key or button down.
impl<T: Transport> Drop for Client<T> {
    fn drop(&mut self) {
        // Echo: no question stays on screen after the session.
        for (_, p) in self.pending.iter_mut() {
            p.close();
        }
        let _ = self.release_input();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_refusal_hint_needs_one_unambiguous_input_family() {
        use crate::lines::parse;
        use crate::plan::plan;
        let m = Mapping {
            region: [0.0, 0.0, 10.0, 10.0],
            frame: [10, 10],
        };
        let planned = |l: &str| plan(&parse(l).unwrap(), &m).unwrap();
        assert_eq!(refusal_hint(&planned("click 1 1")), Some(POINTER_REFUSAL_HINT));
        assert_eq!(refusal_hint(&planned(r#"type "x""#)), Some(KEYBOARD_REFUSAL_HINT));
        assert_eq!(refusal_hint(&planned("press a")), Some(KEYBOARD_REFUSAL_HINT));
        assert_eq!(refusal_hint(&planned("wait 10")), None, "sleeps only");
        assert_eq!(refusal_hint(&[]), None, "nothing to post");
        let mixed = [planned("click 1 1"), planned("press a")].concat();
        assert_eq!(refusal_hint(&mixed), None, "both families: no guess");
    }
}

fn plain_words(s: &str) -> String {
    let s: String = s.to_lowercase().chars().map(|c| if c.is_alphanumeric() { c } else { ' ' }).collect();
    s.split_whitespace().collect::<Vec<_>>().join(" ")
}

/// Echo: a question with radio buttons (`Do you drive?` / `Yes`): the button called `text` that stands
/// closest at or below the question's words, and above the next question of the same kind.
fn choice_named<'a>(table: &'a [AxElement], name: &str, text: &str) -> Option<&'a AxElement> {
    let title = |e: &AxElement| plain_words(e.title.as_deref().or(e.label.as_deref()).unwrap_or(""));
    let (ask, want) = (plain_words(name), plain_words(text));
    if ask.is_empty() || want.is_empty() {
        return None;
    }
    let q = table.iter().find(|e| e.role != "radio" && title(e) == ask)?;
    let dy = |e: &AxElement| e.y + e.h / 2 - q.y;
    let near = |e: &&AxElement| e.role == "radio" && (0..400).contains(&dy(e));
    let hit = table.iter().filter(near).filter(|e| title(e) == want).min_by_key(|e| dy(e))?;
    Some(hit)
}

/// Echo: a tick box, a switch (a button that is on or off) or one of several choices.
fn is_choice(e: &AxElement) -> bool {
    matches!(e.role.as_str(), "checkbox" | "radio" | "switch" | "togglebutton")
        || e.role == "button" && matches!(e.value.as_deref(), Some("on" | "off"))
}

/// Echo: the field whose centre is `at`, for one without a name. A tick box or
/// switch is never set this way: nobody has read what it agrees to.
fn field_at(table: &[AxElement], at: [i64; 2]) -> Option<&AxElement> {
    table.iter().find(|e| {
        matches!(e.role.as_str(), "field" | "combobox" | "spinbutton" | "slider" | "searchfield")
            && (e.x + e.w / 2 - at[0]).abs() <= 2
            && (e.y + e.h / 2 - at[1]).abs() <= 2
    })
}

/// Echo: the elements of a form that can be filled by name.
fn form_fields(table: &[AxElement]) -> impl Iterator<Item = &AxElement> {
    table.iter().filter(|e| {
        matches!(e.role.as_str(), "field" | "combobox" | "checkbox" | "spinbutton" | "slider" | "searchfield")
            // A switch: a button that is on or off.
            || e.role == "button" && matches!(e.value.as_deref(), Some("on" | "off"))
    })
}

fn field_names(e: &AxElement) -> Vec<String> {
    [&e.title, &e.label, &e.placeholder].into_iter().flatten().map(|s| plain_words(s)).filter(|s| !s.is_empty()).collect()
}

/// Echo: the form field with exactly the words of `name`.
fn field_exact<'a>(table: &'a [AxElement], name: &str) -> Option<&'a AxElement> {
    let want = plain_words(name);
    form_fields(table).find(|e| !want.is_empty() && field_names(e).contains(&want))
}

/// Echo: the one field whose name starts with `name` (`Phone` is `Phone *`), or the other way round.
/// None when it is not clear.
fn field_near<'a>(table: &'a [AxElement], name: &str) -> Option<&'a AxElement> {
    let want = plain_words(name);
    if want.is_empty() {
        return None;
    }
    let mut near =
        form_fields(table).filter(|e| field_names(e).iter().any(|n| n.starts_with(&want) || want.starts_with(n.as_str())));
    match (near.next(), near.next()) {
        (Some(e), None) => Some(e),
        _ => None,
    }
}

/// Echo: a browser lists a time field only as its number boxes, "Hours Time", "Minutes Time": the boxes
/// that `name` ("Time") ends the names of. None when they may belong to two fields: "Hours Start time"
/// and "Minutes Start time" end with it too, but share another word, and two fields called "Time"
/// have the same box twice.
fn parts_named<'a>(table: &'a [AxElement], name: &str) -> Option<Vec<&'a AxElement>> {
    let want = format!(" {}", plain_words(name));
    let (mut boxes, mut own) = (Vec::new(), Vec::new());
    for e in table.iter().filter(|e| want.len() > 1 && matches!(e.role.as_str(), "slider" | "spinbutton")) {
        let title = plain_words(e.title.as_deref().or(e.label.as_deref()).unwrap_or(""));
        if let Some(word) = title.strip_suffix(&want).and_then(|s| s.rsplit(' ').next()).filter(|w| !w.is_empty()) {
            if own.contains(&word.to_string()) {
                return None;
            }
            own.push(word.to_string());
            boxes.push(e);
        }
    }
    (2..=8).contains(&boxes.len()).then_some(boxes)
}

/// Echo: `slider Hours` without the role, as the screen list writes it before the name (`slider 'Hours'`).
fn without_role(name: &str) -> Option<String> {
    const ROLES: [&str; 17] = [
        "text field", "text box", "search field", "combo box", "check box", "spin button", "field", "textbox", "searchfield",
        "combobox", "dropdown", "checkbox", "spinbutton", "slider", "switch", "radio", "button",
    ];
    let name = plain_words(name);
    ROLES.iter().find_map(|r| name.strip_prefix(r)?.strip_prefix(' ').map(str::to_string))
}

/// The first word of a line, for the log: `type`, never what is typed.
fn verb_of(line: &str) -> String {
    line.trim_start().chars().take_while(char::is_ascii_alphabetic).take(12).collect()
}

#[cfg(test)]
mod echo_fill_tests {
    use super::*;

    fn field(role: &str, name: &str) -> AxElement {
        serde_json::from_value(json!({"role": role, "title": name, "x": 1, "y": 1, "w": 9, "h": 9})).unwrap()
    }

    fn field_named<'a>(table: &'a [AxElement], name: &str) -> Option<&'a AxElement> {
        field_exact(table, name).or_else(|| field_near(table, name))
    }

    #[test]
    fn a_time_is_found_by_its_number_boxes_and_two_of_them_are_not() {
        let boxes = |of: &str| ["Hours", "Minutes", "AM/PM"].map(|b| field("slider", &format!("{b} {of}")));
        let names = |t: &[AxElement], n: &str| parts_named(t, n).map(|b| b.iter().map(|e| e.title.clone().unwrap()).collect::<Vec<_>>());
        let t = [vec![field("field", "Name")], boxes("Time").to_vec()].concat();
        assert_eq!(names(&t, "time").unwrap(), ["Hours Time", "Minutes Time", "AM/PM Time"]);
        assert!(names(&t, "Name").is_none() && names(&t, "Hours Time").is_none() && names(&t, "").is_none() && names(&t, "ime").is_none());
        let two = [boxes("Start time"), boxes("End time")].concat();
        assert!(names(&two, "Time").is_none(), "which of the two?");
        assert_eq!(names(&two, "End time").unwrap().len(), 3);
        assert!(names(&[boxes("Time"), boxes("Time")].concat(), "Time").is_none());
        assert!(names(&boxes("Start time"), "Time").is_none(), "not its whole name");
        assert!(names(&[field("slider", "Hours Time")], "Time").is_none(), "one box is no time");
    }

    #[test]
    fn a_role_before_the_name_is_taken_off() {
        assert_eq!(without_role("slider Hours").as_deref(), Some("hours"));
        assert_eq!(without_role("Text box 'First name'").as_deref(), Some("first name"));
        assert!(without_role("slider").is_none() && without_role("Fieldwork").is_none() && without_role("Hours").is_none());
    }

    #[test]
    fn a_field_is_found_by_its_words_and_an_unclear_name_finds_none() {
        let t = [field("button", "Phone"), field("field", "Phone *"), field("field", "First name"), field("field", "Street 1"), field("field", "Street 2")];
        assert_eq!(field_named(&t, "phone").unwrap().title.as_deref(), Some("Phone *"));
        assert_eq!(field_named(&t, "First name").unwrap().title.as_deref(), Some("First name"));
        assert!(field_named(&t, "Street").is_none());
        assert!(field_named(&t, "City").is_none());
    }

    #[test]
    fn a_field_without_a_name_is_found_by_its_place_and_a_tick_box_never_is() {
        let at = |role: &str, y: i64| -> AxElement {
            serde_json::from_value(json!({"role": role, "x": 100, "y": y, "w": 40, "h": 20})).unwrap()
        };
        let t = [at("text", 10), at("field", 50), at("checkbox", 90)];
        assert_eq!(field_at(&t, [121, 60]).unwrap().y, 50);
        assert!(field_at(&t, [120, 20]).is_none() && field_at(&t, [120, 100]).is_none() && field_at(&t, [120, 70]).is_none());
    }

    #[test]
    fn a_question_with_radio_buttons_and_a_switch_are_found() {
        let at = |role: &str, name: &str, y: i64, value: Option<&str>| -> AxElement {
            serde_json::from_value(json!({"role": role, "title": name, "value": value, "x": 1, "y": y, "w": 9, "h": 10})).unwrap()
        };
        let t = [
            at("text", "Do you smoke?", 100, None), at("radio", "Yes", 120, None), at("radio", "No", 120, None),
            at("text", "Do you drive?", 200, None), at("radio", "Yes", 220, None), at("radio", "No", 221, None),
            at("button", "Sounds", 300, Some("on")), at("button", "Save", 320, None),
        ];
        assert_eq!(choice_named(&t, "Do you drive?", "yes").unwrap().y, 220);
        assert_eq!(choice_named(&t, "do you smoke", "No").unwrap().y, 120);
        assert!(choice_named(&t, "Do you drive?", "Maybe").is_none());
        assert!(field_named(&t, "Sounds").is_some() && field_named(&t, "Save").is_none());
        assert!(is_choice(&t[1]) && is_choice(&t[6]) && !is_choice(&t[7]) && !is_choice(&t[0]));
    }
}
