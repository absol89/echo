//! Eve's branch: the PC is shared, so Echo keeps track of the window it works
//! in. While it looks and acts, that window is in front; while it only thinks,
//! the user gets theirs back. A window the user switched to never becomes
//! Echo's, and nothing is typed or clicked in it.
//!
//! Told apart by the user's own input: a window that comes to the front after
//! they pressed something is theirs. One that comes without it, a dialog or
//! the window of a program that is slow to start, belongs to Echo's work.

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

#[cfg(test)]
mod tests {
    use super::*;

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
