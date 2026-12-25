//! Eve's branch: Echo's cards that Windows does not keep out of pictures.
//!
//! Windows 10 can refuse `WDA_EXCLUDEFROMCAPTURE` for a layered window, with
//! "Not enough memory resources" (0x80070008) however much memory is free. The
//! card is shown all the same: the user must see Echo's words. Where it stands
//! is noted here, and `win::capture` makes that part of every picture black, as
//! it does with password managers. Nothing here when Windows accepts it.

use std::sync::{Mutex, PoisonError};
use std::time::{Duration, Instant};

/// A picture can be a little older than the moment it is read: a place counts
/// this much longer after the card left it.
const LINGER: Duration = Duration::from_secs(1);

struct Place {
    hwnd: isize,
    /// `[x, y, width, height]`, physical pixels. None: known, not yet shown.
    rect: Option<[f64; 4]>,
    /// None while the card is there.
    until: Option<Instant>,
}

#[derive(Default)]
struct Places(Vec<Place>);

impl Places {
    fn add(&mut self, hwnd: isize) {
        self.0.push(Place { hwnd, rect: None, until: None });
    }

    fn moved(&mut self, hwnd: isize, to: [f64; 4], now: Instant) {
        let Some(here) = self.0.iter_mut().find(|p| p.hwnd == hwnd && p.until.is_none()) else { return };
        if here.rect == Some(to) {
            return;
        }
        let before = here.rect.replace(to);
        if before.is_some() {
            self.0.push(Place { hwnd, rect: before, until: Some(now + LINGER) });
        }
        self.0.retain(|p| p.until.is_none_or(|t| t > now));
    }

    fn gone(&mut self, hwnd: isize, now: Instant) {
        for p in self.0.iter_mut().filter(|p| p.hwnd == hwnd && p.until.is_none()) {
            p.until = Some(now + LINGER);
        }
    }

    fn rects(&mut self, now: Instant) -> Vec<[f64; 4]> {
        self.0.retain(|p| p.until.is_none_or(|t| t > now));
        self.0.iter().filter_map(|p| p.rect).collect()
    }
}

static PLACES: Mutex<Places> = Mutex::new(Places(Vec::new()));

fn with<T>(f: impl FnOnce(&mut Places) -> T) -> T {
    f(&mut PLACES.lock().unwrap_or_else(PoisonError::into_inner))
}

/// Windows refused to keep this window out of pictures.
pub fn add(hwnd: isize) {
    with(|p| p.add(hwnd));
}

/// Before the window is drawn at a place. Windows that are not known here are left alone.
pub fn moved(hwnd: isize, to: [f64; 4]) {
    with(|p| p.moved(hwnd, to, Instant::now()));
}

/// The window was taken away.
pub fn gone(hwnd: isize) {
    with(|p| p.gone(hwnd, Instant::now()));
}

/// What to make black in a picture of the screen.
pub fn rects() -> Vec<[f64; 4]> {
    with(|p| p.rects(Instant::now()))
}

#[cfg(test)]
mod tests {
    use super::*;

    const A: [f64; 4] = [10., 10., 300., 90.];
    const B: [f64; 4] = [40., 10., 300., 90.];

    #[test]
    fn a_card_is_covered_where_it_is_and_where_it_just_was() {
        let (mut p, t) = (Places::default(), Instant::now());
        p.moved(1, A, t);
        assert!(p.rects(t).is_empty(), "Windows keeps this one out itself");
        p.add(1);
        assert!(p.rects(t).is_empty(), "not on the screen yet");
        p.moved(1, A, t);
        p.moved(1, A, t);
        assert_eq!(p.rects(t), [A]);
        p.moved(1, B, t);
        assert_eq!(p.rects(t), [B, A]);
        let later = t + LINGER * 2;
        assert_eq!(p.rects(later), [B], "it stays covered as long as it is there");
        p.gone(1, later);
        assert_eq!(p.rects(later), [B]);
        assert!(p.rects(later + LINGER * 2).is_empty());
    }

    #[test]
    fn one_card_leaving_uncovers_no_other() {
        let (mut p, t) = (Places::default(), Instant::now());
        for (hwnd, at) in [(1, A), (2, B)] {
            p.add(hwnd);
            p.moved(hwnd, at, t);
        }
        p.gone(1, t);
        assert_eq!(p.rects(t + LINGER * 2), [B]);
    }

    #[test]
    fn a_card_dragged_for_long_does_not_pile_up() {
        let (mut p, t) = (Places::default(), Instant::now());
        p.add(1);
        for i in 0..600 {
            p.moved(1, [i as f64, 0., 9., 9.], t + Duration::from_millis(100 * i));
        }
        assert!(p.0.len() < 15);
    }
}
