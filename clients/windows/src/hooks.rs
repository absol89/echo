//! Low-level keyboard and mouse hook data to the core's user events, pure.
//! The real monitor (`win::monitor`) installs WH_KEYBOARD_LL and WH_MOUSE_LL
//! on a thread of its own, never swallows an event (always CallNextHookEx;
//! only the bar's own hook keeps the Space of its shortcut, [`Chord`]),
//! and feeds these to the session: Esc twice stops everything, other user
//! input while the agent works takes over.
//!
//! The agent's own SendInput records carry `EVENT_TAG` in dwExtraInfo, so the
//! arbiter ignores them. Input injected by any other program has another tag
//! and counts as the user's, which is the safe side. Background mode posts
//! window messages that never pass through these hooks.

use freefall_client_core::safety::{UserEvent, UserEventKind};

pub const WM_KEYDOWN: u32 = 0x0100;
pub const WM_KEYUP: u32 = 0x0101;
pub const WM_SYSKEYDOWN: u32 = 0x0104;
pub const WM_SYSKEYUP: u32 = 0x0105;
pub const WM_MOUSEMOVE: u32 = 0x0200;
pub const WM_LBUTTONDOWN: u32 = 0x0201;
pub const WM_LBUTTONUP: u32 = 0x0202;
pub const WM_RBUTTONDOWN: u32 = 0x0204;
pub const WM_RBUTTONUP: u32 = 0x0205;
pub const WM_MBUTTONDOWN: u32 = 0x0207;
pub const WM_MBUTTONUP: u32 = 0x0208;
pub const WM_MOUSEWHEEL: u32 = 0x020A;
pub const WM_XBUTTONDOWN: u32 = 0x020B;
pub const WM_XBUTTONUP: u32 = 0x020C;
pub const WM_MOUSEHWHEEL: u32 = 0x020E;
pub const VK_ESCAPE: u32 = 0x1B;

/// What a GetMessageW return value means for a message loop: a message to
/// dispatch (non-zero), WM_QUIT (0), or an error (-1). Treating -1 as a
/// message, as `BOOL::as_bool` does, spins the loop forever.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Pumped {
    Message,
    Quit,
    Failed,
}

pub fn pumped(get_message: i32) -> Pumped {
    match get_message {
        0 => Pumped::Quit,
        -1 => Pumped::Failed,
        _ => Pumped::Message,
    }
}

/// When the hook thread dies, Esc twice can no longer be seen: the session
/// stops as if the user pressed it (fail-safe), and the run ends.
pub fn hooks_lost(t: f64) -> [UserEvent; 2] {
    let esc = |t| UserEvent {
        kind: UserEventKind::KeyDown { escape: true },
        tag: 0,
        t,
    };
    [esc(t), esc(t + 0.01)]
}

pub const VK_SPACE: u32 = 0x20;

/// Echo's shortcut, right Alt + Space (AltGr + Space). Windows reports AltGr as
/// Ctrl + Alt, so RegisterHotKey cannot tell it from Ctrl + Alt + Space, which
/// other programs use; only a hook sees which Alt key is down.
#[derive(Debug, Default)]
pub struct Chord {
    /// When the shortcut's Space last went down, while it is held.
    held: Option<f64>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ChordKey {
    /// Not the shortcut: goes on to the app.
    Pass,
    /// The shortcut, once per press.
    Press,
    /// The rest of that press: Space repeating, and going up.
    Rest,
}

/// Longer than Windows' longest pause between repeats of a held key.
const REPEAT_S: f64 = 1.2;

impl Chord {
    pub const fn new() -> Self {
        Chord { held: None }
    }

    /// One key event. `right_alt`: that key is down now; `ours`: Echo sent it.
    pub fn key(&mut self, vk: u32, down: bool, right_alt: bool, ours: bool, t: f64) -> ChordKey {
        if vk != VK_SPACE || ours {
            return ChordKey::Pass;
        }
        // A Space whose release was never seen (an administrator window took
        // the keyboard) must not hold back a later one.
        let held = self.held.is_some_and(|last| t - last <= REPEAT_S);
        match (down, held) {
            (true, true) => {
                self.held = Some(t);
                ChordKey::Rest
            }
            (true, false) => {
                self.held = right_alt.then_some(t);
                if right_alt { ChordKey::Press } else { ChordKey::Pass }
            }
            (false, held) => {
                self.held = None;
                if held { ChordKey::Rest } else { ChordKey::Pass }
            }
        }
    }
}

/// Input that cuts a typed line short in drive mode: a key or button press by
/// the user, not the agent's own tagged input: it can change the text or where
/// it goes. Releases, pointer moves and (Echo) scrolls change neither.
pub fn counts_as_user_input(e: &UserEvent) -> bool {
    e.tag != freefall_client_core::safety::EVENT_TAG
        && matches!(
            e.kind,
            UserEventKind::KeyDown { .. } | UserEventKind::MouseDown
        )
}

/// Whether a user's key can change the text in front or where the next one
/// goes: every key but Shift and Ctrl on their own (Alt opens a menu bar).
pub fn key_touches_text(vk: u32) -> bool {
    !matches!(vk, 0x10 | 0x11 | 0xA0..=0xA3)
}

/// Whether a mouse press can: one inside the window in front moves the caret
/// or the focus. One on that window's frame (moving, resizing it) or in
/// another program's window does not, though that may bring the other window
/// forward. Another window of the same program counts: a menu or a list of
/// suggestions is one.
pub fn press_touches_text(front: bool, in_client: bool, same_program: bool) -> bool {
    if front { in_client } else { same_program }
}

/// KBDLLHOOKSTRUCT fields to an event. `extra` is dwExtraInfo.
pub fn keyboard(wparam: u32, vk: u32, extra: usize, t: f64) -> Option<UserEvent> {
    let kind = match wparam {
        WM_KEYDOWN | WM_SYSKEYDOWN => UserEventKind::KeyDown {
            escape: vk == VK_ESCAPE,
        },
        WM_KEYUP | WM_SYSKEYUP => UserEventKind::KeyUp,
        _ => return None,
    };
    Some(UserEvent {
        kind,
        tag: extra as i64,
        t,
    })
}

/// MSLLHOOKSTRUCT fields to an event. `extra` is dwExtraInfo.
pub fn mouse(wparam: u32, extra: usize, t: f64) -> Option<UserEvent> {
    let kind = match wparam {
        WM_MOUSEMOVE => UserEventKind::MouseMove,
        WM_LBUTTONDOWN | WM_RBUTTONDOWN | WM_MBUTTONDOWN | WM_XBUTTONDOWN => UserEventKind::MouseDown,
        WM_LBUTTONUP | WM_RBUTTONUP | WM_MBUTTONUP | WM_XBUTTONUP => UserEventKind::MouseUp,
        WM_MOUSEWHEEL | WM_MOUSEHWHEEL => UserEventKind::Scroll,
        _ => return None,
    };
    Some(UserEvent {
        kind,
        tag: extra as i64,
        t,
    })
}

/// Echo: how far the user really moved the mouse. A hand resting on it or a bumped desk
/// moves the pointer a few pixels, and that paused Echo in 14 of 28 pauses (2026-12-21).
/// Only a move this long from where the pointer rested is the user taking over.
pub const TAKEOVER_PX: i32 = 15;
const REST_S: f64 = 0.4;

#[derive(Debug)]
pub struct Travel {
    from: Option<(i32, i32)>,
    last: f64,
}

impl Travel {
    pub const fn new() -> Self {
        Travel { from: None, last: 0.0 }
    }

    /// A pointer move to `at`: does it count? `ours` is Echo's own move, which only sets
    /// where the user's next one starts.
    pub fn counts(&mut self, at: (i32, i32), ours: bool, t: f64) -> bool {
        if ours || t - self.last > REST_S {
            self.from = Some(at);
        }
        self.last = t;
        let (x, y) = *self.from.get_or_insert(at);
        let (dx, dy) = (i64::from(at.0 - x), i64::from(at.1 - y));
        dx * dx + dy * dy >= i64::from(TAKEOVER_PX).pow(2)
    }
}

impl Default for Travel {
    fn default() -> Self {
        Self::new()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::keys::EXTRA_INFO;

    #[test]
    fn only_a_real_mouse_move_takes_over() {
        let mut m = Travel::new();
        // A resting hand: a few pixels back and forth, for a long time.
        for i in 0..200 {
            assert!(!m.counts((500 + i % 4, 300 - i % 3), false, f64::from(i) * 0.01));
        }
        // A real move.
        assert!(!m.counts((506, 300), false, 2.01));
        assert!(m.counts((520, 306), false, 2.02));
        // Echo flies the pointer far away: the next bump there is still a bump.
        assert!(!m.counts((1900, 900), true, 2.03));
        assert!(!m.counts((1902, 901), false, 2.04));
        assert!(m.counts((1880, 890), false, 2.05));
        // After a rest, counting starts again from there.
        assert!(!m.counts((1870, 890), false, 3.0));
    }
    use freefall_client_core::safety::{Decision, InputArbiter};

    #[test]
    fn user_escape_twice_kills_and_agent_input_is_ignored() {
        let mut a = InputArbiter::new();
        let esc = |t| keyboard(WM_KEYDOWN, VK_ESCAPE, 0, t).unwrap();
        assert_eq!(a.observe(esc(0.0), true), Decision::Interrupt);
        assert_eq!(a.observe(esc(0.4), true), Decision::KillAll);
        // The agent's own Esc (tagged) never counts toward Esc twice.
        let mut a = InputArbiter::new();
        let ours = |t| keyboard(WM_KEYDOWN, VK_ESCAPE, EXTRA_INFO, t).unwrap();
        assert_eq!(a.observe(ours(0.0), true), Decision::Ignore);
        assert_eq!(a.observe(ours(0.1), true), Decision::Ignore);
        assert!(!a.kill.stopped());
    }

    #[test]
    fn right_alt_and_space_is_one_press_and_other_keys_pass() {
        use ChordKey::*;
        let mut c = Chord::new();
        assert_eq!(c.key(VK_SPACE, true, true, false, 1.0), Press);
        assert_eq!(c.key(VK_SPACE, true, true, false, 1.5), Rest, "held down");
        assert_eq!(c.key(VK_SPACE, true, false, false, 1.6), Rest, "Alt let go first");
        assert_eq!(c.key(VK_SPACE, false, false, false, 1.7), Rest);
        // A plain Space, the left Ctrl + Alt + Space, AltGr with another key.
        assert_eq!(c.key(VK_SPACE, true, false, false, 2.0), Pass);
        assert_eq!(c.key(VK_SPACE, false, false, false, 2.1), Pass);
        assert_eq!(c.key(0x32, true, true, false, 2.2), Pass);
        // Echo's own typing.
        assert_eq!(c.key(VK_SPACE, true, true, true, 2.3), Pass);
        // The release got lost: the next Space is an ordinary one.
        assert_eq!(c.key(VK_SPACE, true, true, false, 3.0), Press);
        assert_eq!(c.key(VK_SPACE, true, false, false, 6.0), Pass);
        assert_eq!(c.key(VK_SPACE, false, false, false, 6.1), Pass);
    }

    #[test]
    fn only_input_in_the_window_in_front_touches_its_text() {
        assert!(key_touches_text(0x41) && key_touches_text(0x1B) && key_touches_text(0xA4) && key_touches_text(0x5B));
        assert!(!key_touches_text(0xA0) && !key_touches_text(0xA2));
        assert!(press_touches_text(true, true, true), "in the text");
        assert!(!press_touches_text(true, false, true), "the title bar: moving the window");
        assert!(press_touches_text(false, true, true), "a menu of the same program");
        assert!(!press_touches_text(false, true, false), "another program");
    }

    #[test]
    fn a_failed_message_loop_stops_instead_of_spinning() {
        assert_eq!(pumped(1), Pumped::Message);
        assert_eq!(pumped(0), Pumped::Quit);
        assert_eq!(pumped(-1), Pumped::Failed, "-1 is an error, not a message");
        let mut a = InputArbiter::new();
        let d: Vec<Decision> = hooks_lost(5.0).into_iter().map(|e| a.observe(e, false)).collect();
        assert_eq!(d.last(), Some(&Decision::KillAll), "losing the hooks stops the session");
    }

    #[test]
    fn user_clicks_take_over_and_unknown_messages_are_skipped() {
        let mut a = InputArbiter::new();
        assert_eq!(
            a.observe(mouse(WM_LBUTTONDOWN, 0, 1.0).unwrap(), true),
            Decision::Interrupt
        );
        assert_eq!(
            a.observe(mouse(WM_LBUTTONDOWN, EXTRA_INFO, 1.1).unwrap(), true),
            Decision::Ignore
        );
        assert_eq!(
            keyboard(WM_SYSKEYDOWN, 0x12, 0, 0.0).unwrap().kind,
            UserEventKind::KeyDown { escape: false }
        );
        assert_eq!(mouse(WM_MOUSEHWHEEL, 0, 0.0).unwrap().kind, UserEventKind::Scroll);
        assert!(mouse(0x0999, 0, 0.0).is_none());
        assert!(keyboard(0x0999, VK_ESCAPE, 0, 0.0).is_none());
    }

    #[test]
    fn only_the_users_presses_stop_a_typed_line() {
        let user = |e: Option<UserEvent>| counts_as_user_input(&e.unwrap());
        assert!(user(keyboard(WM_KEYDOWN, VK_ESCAPE, 0, 0.0)));
        assert!(user(keyboard(WM_SYSKEYDOWN, 0x12, 0, 0.0)));
        assert!(user(mouse(WM_RBUTTONDOWN, 0, 0.0)));
        // The agent's own typing is tagged and never stops itself.
        assert!(!user(keyboard(WM_KEYDOWN, 0x41, EXTRA_INFO, 0.0)));
        assert!(!user(mouse(WM_LBUTTONDOWN, EXTRA_INFO, 0.0)));
        // Releases, scrolls and a bumped mouse do not count.
        assert!(!user(mouse(WM_MOUSEWHEEL, 0, 0.0)));
        assert!(!user(keyboard(WM_KEYUP, 0x10, 0, 0.0)));
        assert!(!user(mouse(WM_LBUTTONUP, 0, 0.0)));
        assert!(!user(mouse(WM_MOUSEMOVE, 0, 0.0)));
    }
}
