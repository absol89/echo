//! Fake OS backends: a fixture frame, a scripted accessibility tree, an input
//! recorder. They run on any OS and never touch the real screen, pointer or
//! keyboard, so the whole client is testable on a Mac.

use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::Rc;

use crate::backend::{Accessibility, AxAction, Backends, Capture, FocusInfo, Frame, Input};
use crate::plan::{Held, PlannedEvent};
use crate::privacy::{AxNode, CapturePlan, ProcessProbe, TargetBinding, WindowInfo};
use crate::protocol::{AxElement, DisplayInfo, Mode};

/// 1280x800 JPEG: white, a blue button-sized block in the middle.
pub const FIXTURE_JPEG: &[u8] = include_bytes!("../fixtures/frame.jpg");
pub const FIXTURE_SIZE: [u32; 2] = [1280, 800];

pub struct FakeCapture {
    pub display: DisplayInfo,
    pub windows: Vec<WindowInfo>,
    /// The owner the next frames report (Private mode). None = full screen.
    pub owner: Option<TargetBinding>,
    pub grabs: Rc<RefCell<u32>>,
    /// Echo: the changed_rect each next grab reports (then None).
    pub changes: Rc<RefCell<std::collections::VecDeque<Vec<i64>>>>,
    /// Echo: `window_stamp`, the window in front.
    pub stamp: Rc<RefCell<Option<String>>>,
    /// Every window `bring_front` was asked for, and whether windows come.
    pub brought: Rc<RefCell<Vec<String>>>,
    pub windows_stay: Rc<RefCell<bool>>,
    pub open: Rc<RefCell<Vec<crate::backend::OpenWindow>>>,
    /// Echo: what `read_text` finds in every picture. None: not supported.
    pub words: Rc<RefCell<Option<crate::backend::ReadLines>>>,
    /// Windows the fake reports as password managers (global points).
    pub password_managers: Rc<RefCell<Vec<[f64; 4]>>>,
    /// Every plan `grab` was given, in order.
    pub plans: Rc<RefCell<Vec<CapturePlan>>>,
    /// Password manager windows that open while the next grab runs.
    pub opens_during_grab: Rc<RefCell<Vec<[f64; 4]>>>,
    /// What each grab blacked out (`CapturePlan::hidden_after_grab`).
    pub hidden: Rc<RefCell<Vec<Vec<[f64; 4]>>>>,
}

impl FakeCapture {
    pub fn new() -> Self {
        FakeCapture {
            display: DisplayInfo {
                id: 1,
                width_pt: 1280.0,
                height_pt: 800.0,
                scale: 1.0,
                origin: [0.0, 0.0],
            },
            windows: Vec::new(),
            owner: None,
            grabs: Rc::new(RefCell::new(0)),
            changes: Rc::default(),
            stamp: Rc::default(),
            brought: Rc::default(),
            windows_stay: Rc::default(),
            open: Rc::default(),
            words: Rc::default(),
            password_managers: Rc::default(),
            plans: Rc::default(),
            opens_during_grab: Rc::default(),
            hidden: Rc::default(),
        }
    }
}

impl Default for FakeCapture {
    fn default() -> Self {
        Self::new()
    }
}

impl Capture for FakeCapture {
    fn window_stamp(&self) -> Option<String> {
        self.stamp.borrow().clone()
    }
    fn supports_front(&self) -> bool {
        self.stamp.borrow().is_some()
    }
    fn bring_front(&mut self, stamp: &str) -> Result<(), String> {
        self.brought.borrow_mut().push(stamp.to_string());
        if *self.windows_stay.borrow() {
            return Err("gone".into());
        }
        *self.stamp.borrow_mut() = Some(stamp.to_string());
        Ok(())
    }
    fn open_windows(&self) -> Vec<crate::backend::OpenWindow> {
        self.open.borrow().clone()
    }
    fn displays(&self) -> Vec<DisplayInfo> {
        vec![self.display.clone()]
    }
    fn display_bounds(&self, display: u32) -> Option<[f64; 4]> {
        (display == self.display.id).then_some([
            self.display.origin[0],
            self.display.origin[1],
            self.display.width_pt,
            self.display.height_pt,
        ])
    }
    fn windows(&self) -> Vec<WindowInfo> {
        self.windows.clone()
    }
    fn password_manager_windows(&self) -> Vec<[f64; 4]> {
        self.password_managers.borrow().clone()
    }
    fn grab(&mut self, _display: u32, plan: &CapturePlan) -> Result<Frame, String> {
        *self.grabs.borrow_mut() += 1;
        self.plans.borrow_mut().push(plan.clone());
        let opened: Vec<[f64; 4]> = self.opens_during_grab.borrow_mut().drain(..).collect();
        self.password_managers.borrow_mut().extend(opened);
        let hidden = plan.hidden_after_grab(|| self.password_manager_windows());
        self.hidden.borrow_mut().push(hidden);
        // The fixture stands in for whatever the plan allows; Private-mode
        // frames report the owner the test set.
        let owner = if plan.keep.is_some() { self.owner } else { None };
        Ok(Frame {
            jpeg: FIXTURE_JPEG.to_vec(),
            width: FIXTURE_SIZE[0],
            height: FIXTURE_SIZE[1],
            owner,
            changed_rect: self.changes.borrow_mut().pop_front(),
            changed_pixels: None,
        })
    }
    fn supports_text(&self) -> bool {
        self.words.borrow().is_some()
    }
    fn read_text(&mut self, _: u32, _: u32, _: [u32; 4]) -> Option<std::sync::mpsc::Receiver<crate::backend::ReadLines>> {
        let (tx, rx) = std::sync::mpsc::channel();
        tx.send(self.words.borrow().clone()?).ok()?;
        Some(rx)
    }
}

#[derive(Default)]
pub struct FakeAccessibility {
    pub tree: Rc<RefCell<Vec<AxNode>>>,
    pub acted: Rc<RefCell<Vec<(String, AxAction)>>>,
    pub reads: Rc<RefCell<Vec<TargetBinding>>>,
    /// What `focus` reports (Echo): None by default, as before.
    pub focus: Rc<RefCell<Option<FocusInfo>>>,
    /// Every tree read fails with this error while it is set (a timeout, a
    /// dead AT-SPI bus).
    pub fail: Rc<RefCell<Option<String>>>,
    /// Eve's branch: the text in the field that has the keyboard, and what it
    /// was when typing began.
    pub field: Rc<RefCell<Option<String>>>,
    before: Option<String>,
}

impl Accessibility for FakeAccessibility {
    fn typing_begins(&mut self, _target: TargetBinding) -> bool {
        self.before = self.field.borrow().clone();
        self.before.is_some()
    }
    fn go_on_after(&mut self, typed: &str) -> Result<(), String> {
        let now = self.field.borrow().clone();
        match (&self.before, now) {
            (Some(b), Some(now)) if crate::backend::left_as_typed(b, typed, &now).is_some() => Ok(()),
            _ => Err("the text there changed".into()),
        }
    }
    fn focus(&mut self, _target: TargetBinding) -> Option<FocusInfo> {
        self.focus.borrow().clone()
    }
    fn tree(&mut self, target: TargetBinding, _region: [f64; 4], _frame: [u32; 2]) -> Result<Vec<AxNode>, String> {
        self.reads.borrow_mut().push(target);
        if let Some(e) = self.fail.borrow().clone() {
            return Err(e);
        }
        Ok(self.tree.borrow().clone())
    }
    fn act(&mut self, _target: TargetBinding, element: &AxElement, action: &AxAction) -> Result<&'static str, String> {
        let name = element.title.clone().or(element.label.clone()).unwrap_or_default();
        self.acted.borrow_mut().push((name, action.clone()));
        Ok(match action {
            AxAction::Press => "ax-press",
            AxAction::Focus => "ax-focus",
            AxAction::Insert(_) => "ax-insert",
        })
    }
}

/// Records what would be posted and what the agent would hold. `fail_after`
/// makes the next post stop after that many events, like a SendInput call
/// that Windows cuts short; the fake then releases, as a real backend must.
#[derive(Default)]
pub struct FakeInput {
    pub posted: Rc<RefCell<Vec<(Mode, PlannedEvent)>>>,
    pub held: Rc<RefCell<Held>>,
    /// Every release, with what it let go of.
    pub released: Rc<RefCell<Vec<Vec<String>>>>,
    pub fail_after: Rc<RefCell<Option<usize>>>,
    /// Echo: every `open` request the session passed on.
    pub opened: Rc<RefCell<Vec<crate::open::OpenRequest>>>,
    /// Echo: whether this fake opens (false: like a client without a launcher).
    pub open_works: Rc<RefCell<bool>>,
    /// Echo: the system pointer (None: the backend cannot tell). Posted
    /// moves and `move_pointer` move it.
    pub pointer: Rc<RefCell<Option<(f64, f64)>>>,
    /// Echo: how far the user's hand moves the pointer during the next post.
    pub nudge: Rc<RefCell<(f64, f64)>>,
    /// Echo: the user holds a mouse button or a modifier.
    pub user_busy: Rc<RefCell<bool>>,
    /// Echo: `last_touch`, `typing_place`, and after how many characters (and
    /// why) the next typed text is cut short.
    pub touch: Rc<RefCell<Option<f64>>>,
    pub place: Rc<RefCell<crate::backend::TypingPlace>>,
    pub cut_after: Rc<RefCell<Option<(usize, &'static str)>>>,
    pub was_cut: Option<crate::backend::TypingCut>,
    /// Echo: the note its `open` comes back with.
    pub open_note: Rc<RefCell<Option<&'static str>>>,
    /// Eve's branch: the windows that `open` starts, one each time, and the
    /// window in front, which they become.
    pub new_windows: Rc<RefCell<std::collections::VecDeque<String>>>,
    pub stamp: Rc<RefCell<Option<String>>>,
}

impl Input for FakeInput {
    fn last_touch(&self) -> Option<f64> {
        *self.touch.borrow()
    }
    fn typing_place(&self) -> Option<crate::backend::TypingPlace> {
        Some(*self.place.borrow())
    }
    fn typing_cut(&mut self) -> Option<crate::backend::TypingCut> {
        self.was_cut.take()
    }
    fn pointer(&self) -> Option<(f64, f64)> {
        *self.pointer.borrow()
    }
    fn user_busy(&self) -> bool {
        *self.user_busy.borrow()
    }
    fn move_pointer(&mut self, x: f64, y: f64) -> Result<(), String> {
        *self.pointer.borrow_mut() = Some((x, y));
        Ok(())
    }
    fn name(&self) -> &'static str {
        "fake"
    }
    fn post(
        &mut self,
        events: &[PlannedEvent],
        mode: Mode,
        target: Option<TargetBinding>,
    ) -> Result<&'static str, String> {
        assert!(
            !mode.posts_nothing(),
            "dry-run and guide must never reach an input backend"
        );
        if let [PlannedEvent::Unicode { text }] = events
            && let Some((typed, why)) = self.cut_after.take()
        {
            let text = text.chars().take(typed).collect();
            self.posted.borrow_mut().push((mode, PlannedEvent::Unicode { text }));
            self.was_cut = Some(crate::backend::TypingCut {
                typed,
                place: self.typing_place(),
            });
            return Err(why.into());
        }
        let cut = self.fail_after.borrow_mut().take();
        for e in events.iter().take(cut.unwrap_or(usize::MAX)) {
            self.posted.borrow_mut().push((mode, e.clone()));
            self.held.borrow_mut().apply(e);
            if let (PlannedEvent::MouseMove { x, y }, Some(p)) = (e, self.pointer.borrow_mut().as_mut()) {
                *p = (*x, *y);
            }
        }
        let (dx, dy) = self.nudge.take();
        if let Some(p) = self.pointer.borrow_mut().as_mut() {
            *p = (p.0 + dx, p.1 + dy);
        }
        if cut.is_some_and(|n| n < events.len()) {
            self.release_all()?;
            return Err("input: blocked part way (fake)".into());
        }
        Ok(if mode == Mode::Background && target.is_some() {
            "pid-events"
        } else {
            "hid-events"
        })
    }
    fn open(&mut self, req: &crate::open::OpenRequest) -> Result<crate::open::OpenResult, String> {
        if !*self.open_works.borrow() {
            return Err("bad_command: this client cannot open apps or folders yet".into());
        }
        self.opened.borrow_mut().push(req.clone());
        if let Some(w) = self.new_windows.borrow_mut().pop_front() {
            *self.stamp.borrow_mut() = Some(w);
        }
        let link = crate::open::link_url(&req.name).ok().flatten();
        Ok(crate::open::OpenResult {
            kind: match &link {
                Some(l) if l.starts_with("mailto:") => "draft",
                Some(_) => "url",
                None => "app",
            },
            opened_app: (req.activate && link.is_none()).then(|| req.name.clone()),
            note: *self.open_note.borrow(),
        })
    }
    fn can_open(&self) -> bool {
        *self.open_works.borrow()
    }
    fn held(&self) -> Vec<String> {
        self.held.borrow().names()
    }
    fn release_all(&mut self) -> Result<Vec<String>, String> {
        let ups = self.held.borrow().release_events();
        self.release_with(ups)
    }
    fn let_go(&mut self) -> Result<Vec<String>, String> {
        let ups = self.held.borrow().let_go_events();
        self.release_with(ups)
    }
}

impl FakeInput {
    fn release_with(&mut self, ups: Vec<PlannedEvent>) -> Result<Vec<String>, String> {
        let names = self.held.borrow().names();
        let mode = self.posted.borrow().last().map(|(m, _)| *m).unwrap_or(Mode::Drive);
        self.posted.borrow_mut().extend(ups.into_iter().map(|e| (mode, e)));
        self.held.borrow_mut().clear();
        self.released.borrow_mut().push(names.clone());
        Ok(names)
    }
}

#[derive(Default, Clone)]
pub struct FakeProbe {
    pub alive: Rc<RefCell<HashMap<u32, u64>>>,
    /// Echo: the app in front (None: unknown, the default).
    pub front: Rc<RefCell<Option<TargetBinding>>>,
}

impl ProcessProbe for FakeProbe {
    fn start_time(&self, pid: u32) -> Option<u64> {
        self.alive.borrow().get(&pid).copied()
    }
    fn frontmost(&self) -> Option<TargetBinding> {
        *self.front.borrow()
    }
}

/// Handles to inspect the fakes after they are boxed into `Backends`.
pub struct FakeHandles {
    pub stamp: Rc<RefCell<Option<String>>>,
    pub brought: Rc<RefCell<Vec<String>>>,
    pub windows_stay: Rc<RefCell<bool>>,
    pub open: Rc<RefCell<Vec<crate::backend::OpenWindow>>>,
    pub grabs: Rc<RefCell<u32>>,
    pub changes: Rc<RefCell<std::collections::VecDeque<Vec<i64>>>>,
    pub tree: Rc<RefCell<Vec<AxNode>>>,
    pub acted: Rc<RefCell<Vec<(String, AxAction)>>>,
    pub ax_reads: Rc<RefCell<Vec<TargetBinding>>>,
    pub ax_fail: Rc<RefCell<Option<String>>>,
    pub posted: Rc<RefCell<Vec<(Mode, PlannedEvent)>>>,
    pub held: Rc<RefCell<Held>>,
    pub released: Rc<RefCell<Vec<Vec<String>>>>,
    pub fail_after: Rc<RefCell<Option<usize>>>,
    pub alive: Rc<RefCell<HashMap<u32, u64>>>,
    /// The fake accessibility's focus report (Echo).
    pub focus: Rc<RefCell<Option<FocusInfo>>>,
    /// Echo: `open` requests, and whether the fake opens at all.
    pub opened: Rc<RefCell<Vec<crate::open::OpenRequest>>>,
    pub open_works: Rc<RefCell<bool>>,
    /// Echo: the fake system pointer, the user's hand and held buttons.
    pub pointer: Rc<RefCell<Option<(f64, f64)>>>,
    pub nudge: Rc<RefCell<(f64, f64)>>,
    pub user_busy: Rc<RefCell<bool>>,
    /// Echo: the fake's `last_touch`, `typing_place` and cut-short typing.
    pub touch: Rc<RefCell<Option<f64>>>,
    pub place: Rc<RefCell<crate::backend::TypingPlace>>,
    pub cut_after: Rc<RefCell<Option<(usize, &'static str)>>>,
    pub open_note: Rc<RefCell<Option<&'static str>>>,
    pub new_windows: Rc<RefCell<std::collections::VecDeque<String>>>,
    pub field: Rc<RefCell<Option<String>>>,
    /// Echo: the fake probe's front app.
    pub front: Rc<RefCell<Option<TargetBinding>>>,
    /// Echo: the words the fake reads in a picture.
    pub words: Rc<RefCell<Option<crate::backend::ReadLines>>>,
    pub password_managers: Rc<RefCell<Vec<[f64; 4]>>>,
    pub plans: Rc<RefCell<Vec<CapturePlan>>>,
    pub opens_during_grab: Rc<RefCell<Vec<[f64; 4]>>>,
    pub hidden: Rc<RefCell<Vec<Vec<[f64; 4]>>>>,
}

/// Fake backends. `target` makes the fake capture report frames from that
/// app instance and lists one window for it; it is also alive in the probe.
pub fn backends(target: Option<TargetBinding>) -> (Backends, FakeHandles) {
    let mut capture = FakeCapture::new();
    let probe = FakeProbe::default();
    if let Some(t) = target {
        capture.owner = Some(t);
        capture.windows.push(WindowInfo {
            owner: t,
            rect: [100.0, 100.0, 800.0, 500.0],
            on_screen: true,
        });
        probe.alive.borrow_mut().insert(t.pid, t.start_time);
    }
    let ax = FakeAccessibility::default();
    let input = FakeInput { stamp: capture.stamp.clone(), ..Default::default() };
    let handles = FakeHandles {
        grabs: capture.grabs.clone(),
        changes: capture.changes.clone(),
        stamp: capture.stamp.clone(),
        open: capture.open.clone(),
        brought: capture.brought.clone(),
        windows_stay: capture.windows_stay.clone(),
        tree: ax.tree.clone(),
        acted: ax.acted.clone(),
        ax_reads: ax.reads.clone(),
        focus: ax.focus.clone(),
        ax_fail: ax.fail.clone(),
        posted: input.posted.clone(),
        held: input.held.clone(),
        released: input.released.clone(),
        fail_after: input.fail_after.clone(),
        alive: probe.alive.clone(),
        opened: input.opened.clone(),
        open_works: input.open_works.clone(),
        pointer: input.pointer.clone(),
        nudge: input.nudge.clone(),
        user_busy: input.user_busy.clone(),
        touch: input.touch.clone(),
        place: input.place.clone(),
        cut_after: input.cut_after.clone(),
        open_note: input.open_note.clone(),
        new_windows: input.new_windows.clone(),
        field: ax.field.clone(),
        front: probe.front.clone(),
        words: capture.words.clone(),
        password_managers: capture.password_managers.clone(),
        plans: capture.plans.clone(),
        opens_during_grab: capture.opens_during_grab.clone(),
        hidden: capture.hidden.clone(),
    };
    (
        Backends {
            capture: Box::new(capture),
            ax: Box::new(ax),
            input: Box::new(input),
            probe: Box::new(probe),
        },
        handles,
    )
}

/// Echo: a confirmation dialog for tests. Each question gets the next
/// scripted answer (None: never answers on its own); `asked` records the
/// summaries and waits, `closed` how many were taken off the screen.
#[derive(Default, Clone)]
pub struct FakeConfirmer {
    pub script: Rc<RefCell<Vec<Option<crate::safety::ConfirmAnswer>>>>,
    pub asked: Rc<RefCell<Vec<(String, f64)>>>,
    pub closed: Rc<RefCell<u32>>,
    /// Which of `asked` came as the question at start.
    pub at_start: Rc<RefCell<Vec<String>>>,
}

struct FakePending {
    answer: Option<crate::safety::ConfirmAnswer>,
    closed: Rc<RefCell<u32>>,
}

impl crate::safety::PendingConfirm for FakePending {
    fn answer(&mut self) -> Option<crate::safety::ConfirmAnswer> {
        self.answer
    }
    fn close(&mut self) {
        *self.closed.borrow_mut() += 1;
    }
}

impl crate::safety::Confirmer for FakeConfirmer {
    fn ask_session(&mut self, summary: &str, seconds: f64) -> Result<Box<dyn crate::safety::PendingConfirm>, String> {
        self.at_start.borrow_mut().push(summary.to_string());
        self.ask(summary, seconds)
    }
    fn ask(&mut self, summary: &str, seconds: f64) -> Result<Box<dyn crate::safety::PendingConfirm>, String> {
        self.asked.borrow_mut().push((summary.to_string(), seconds));
        let mut script = self.script.borrow_mut();
        let answer = if script.is_empty() { None } else { script.remove(0) };
        Ok(Box::new(FakePending {
            answer,
            closed: self.closed.clone(),
        }))
    }
}

/// Echo: an on-screen companion that records what it was asked to show.
#[derive(Default, Clone)]
pub struct FakeOverlay {
    pub shown: Rc<RefCell<Vec<String>>>,
    /// How long each flight takes (zero: nothing waits).
    pub flight: std::time::Duration,
}

impl crate::overlay::Overlay for FakeOverlay {
    fn label(&mut self, label: &str, detail: Option<&str>) {
        self.shown
            .borrow_mut()
            .push(format!("label {label} {}", detail.unwrap_or("-")));
    }
    fn fly_to(&mut self, x: f64, y: f64) -> std::time::Duration {
        self.shown.borrow_mut().push(format!("fly {x:.0} {y:.0}"));
        self.flight
    }
    fn say(&mut self, text: &str) {
        self.shown.borrow_mut().push(format!("say {text}"));
    }
    fn finish(&mut self, ok: bool) {
        self.shown.borrow_mut().push(format!("finish {ok}"));
    }
}

/// Echo: a microphone for tests: hands out `chunks` one per read once
/// started, and records whether it is open.
#[derive(Default)]
pub struct FakeMic {
    pub chunks: Rc<RefCell<std::collections::VecDeque<Vec<u8>>>>,
    pub open: Rc<RefCell<bool>>,
    pub opened: Rc<RefCell<u32>>,
}

impl crate::backend::Microphone for FakeMic {
    fn start(&mut self) -> Result<(), String> {
        *self.open.borrow_mut() = true;
        *self.opened.borrow_mut() += 1;
        Ok(())
    }
    fn read(&mut self) -> Vec<u8> {
        if *self.open.borrow() {
            self.chunks.borrow_mut().pop_front().unwrap_or_default()
        } else {
            Vec::new()
        }
    }
    fn stop(&mut self) {
        *self.open.borrow_mut() = false;
    }
}
