//! Eve's branch: the PC is shared, so Echo keeps track of the window it works
//! in. While it looks and acts, that window is in front; while it only thinks,
//! the user gets theirs back. A window the user switched to never becomes
//! Echo's, and nothing is typed or clicked in it.
//!
//! Told apart by the user's own input: a window that comes to the front after
//! they pressed something is theirs. One that comes without it, a dialog or
//! the window of a program that is slow to start, belongs to Echo's work.

use crate::protocol::DisplayInfo;

/// What `Capture::window_stamp` says: window, process and place.
pub fn same_window(a: &str, b: &str) -> bool {
    let id = |s: &str| s.split(':').next().unwrap_or("").to_string();
    !id(a).is_empty() && id(a) == id(b)
}

#[derive(Debug, Clone)]
pub struct Work {
    /// Echo's window, as last seen in front. None: no work yet.
    pub window: Option<String>,
    /// It is in front, so what is done now lands in it.
    pub there: bool,
    /// The user's window, in front until Echo needed its own.
    pub theirs: Option<String>,
    /// Times are `safety::clock`. Echo's last line or change of windows.
    pub acted: f64,
    /// When the user last pressed something in Echo's window.
    pub touched: f64,
    /// When the brain last looked.
    pub looked: f64,
    seen: f64,
}

impl Default for Work {
    fn default() -> Self {
        let never = f64::NEG_INFINITY;
        Work { window: None, there: false, theirs: None, acted: never, touched: never, looked: never, seen: never }
    }
}

impl Work {
    /// Work starts in, or goes on in, the window in front.
    pub fn begin(&mut self, front: &str, now: f64) {
        self.window = Some(front.to_string());
        self.there = true;
        self.acted = now;
    }

    /// The window in front is `front`; the user last pressed a key or button
    /// at `pressed`, and last did something that can change a text at `touch`.
    pub fn follow(&mut self, front: &str, pressed: f64, touch: f64) {
        if touch > self.seen {
            self.seen = touch;
            if self.there && touch > self.acted {
                self.touched = touch;
            }
        }
        let Some(window) = &self.window else { return };
        if same_window(window, front) {
            self.window = Some(front.to_string()); // moved, or a Store app took over from its frame
            self.there = true;
        } else if self.there {
            self.there = false;
            if pressed <= self.acted && !front.is_empty() {
                self.begin(front, self.acted);
            }
        }
    }

    /// Something was pressed in Echo's window since the brain looked.
    pub fn changed_by_user(&self) -> bool {
        self.touched > self.looked
    }
}

/// Which screen a window is on, in the user's words. Empty with one screen.
pub fn screen_name(rect: [f64; 4], displays: &[DisplayInfo]) -> String {
    let Some(at) = crate::privacy::display_showing(rect, displays).filter(|_| displays.len() > 1) else {
        return String::new();
    };
    let middle = |d: &DisplayInfo| (d.origin[0] + d.width_pt / 2.0, d.origin[1] + d.height_pt / 2.0);
    if let [a, b] = displays {
        let ((ax, ay), (bx, by)) = (middle(a), middle(b));
        let first = (at == a.id) == if (ax - bx).abs() >= (ay - by).abs() { ax < bx } else { ay < by };
        return match ((ax - bx).abs() >= (ay - by).abs(), first) {
            (true, true) => "left screen",
            (true, false) => "right screen",
            (false, true) => "upper screen",
            (false, false) => "lower screen",
        }
        .into();
    }
    let mut order: Vec<_> = displays.iter().collect();
    order.sort_by(|a, b| middle(a).0.total_cmp(&middle(b).0));
    let n = order.iter().position(|d| d.id == at).unwrap_or(0) + 1;
    format!("screen {n} of {} from the left", order.len())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_screen_is_called_what_the_user_calls_it() {
        let d = |id, x, y| DisplayInfo { id, width_pt: 1920.0, height_pt: 1080.0, scale: 1.0, origin: [x, y] };
        let at = |x: f64, y: f64| [x + 100.0, y + 100.0, 500.0, 500.0];
        assert_eq!(screen_name(at(0.0, 0.0), &[d(1, 0.0, 0.0)]), "");
        let side = [d(1, 0.0, 0.0), d(2, -1920.0, 200.0)];
        assert_eq!(screen_name(at(-1920.0, 200.0), &side), "left screen");
        assert_eq!(screen_name(at(0.0, 0.0), &side), "right screen");
        let over = [d(1, 0.0, 0.0), d(2, 200.0, -1080.0)];
        assert_eq!(screen_name(at(0.0, 0.0), &over), "lower screen");
        assert_eq!(screen_name(at(200.0, -1080.0), &over), "upper screen");
        let three = [d(1, 0.0, 0.0), d(2, 1920.0, 0.0), d(3, -1920.0, 0.0)];
        assert_eq!(screen_name(at(0.0, 0.0), &three), "screen 2 of 3 from the left");
        assert_eq!(screen_name([9000.0, 9000.0, 5.0, 5.0], &three), "");
    }

    #[test]
    fn a_window_the_user_brought_forward_is_not_echos() {
        let mut w = Work::default();
        w.begin("1:10:5:[0, 0, 9, 9]", 10.0);
        w.follow("1:10:5:[1, 1, 9, 9]", 0.0, 0.0); // moved
        assert!(w.there && w.window.as_deref() == Some("1:10:5:[1, 1, 9, 9]"));
        w.follow("2:10:5:[0, 0, 9, 9]", 0.0, 0.0); // its dialog
        assert!(w.there && same_window(w.window.as_deref().unwrap(), "2:"));
        w.follow("3:77:5:[0, 0, 9, 9]", 12.0, 0.0); // the user pressed something first
        assert!(!w.there && same_window(w.window.as_deref().unwrap(), "2:"));
        w.follow("4:77:5:[0, 0, 9, 9]", 12.0, 13.0); // and what they do there is no change in Echo's
        assert!(!w.there && !w.changed_by_user());
        w.follow("2:10:5:[0, 0, 9, 9]", 14.0, 14.0);
        assert!(w.there);
        w.follow("2:10:5:[0, 0, 9, 9]", 15.0, 15.0);
        assert!(w.changed_by_user());
    }

    #[test]
    fn a_window_without_a_name_is_nobodys() {
        let mut w = Work::default();
        w.begin("1:10:5:", 10.0);
        w.follow("", 0.0, 0.0);
        assert!(!w.there && !same_window("", ""));
    }
}
