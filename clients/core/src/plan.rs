//! Frame pixels to global points, and a parsed line to the OS-neutral events
//! an input backend posts. Dry-run reports these as `observed.planned`.

use std::fmt;

use crate::lines::{Button, Line};

/// How the pixels of one frame map to global points.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Mapping {
    /// Area the frame shows, `[x, y, w, h]` in global points.
    pub region: [f64; 4],
    /// `[width, height]` of the frame in pixels.
    pub frame: [u32; 2],
}

impl Mapping {
    pub fn to_global(&self, px: i64, py: i64) -> Result<(f64, f64), String> {
        let [w, h] = self.frame;
        if px < 0 || py < 0 || px >= w as i64 || py >= h as i64 {
            return Err("bad_command: point outside the frame".into());
        }
        let sx = self.region[2] / w as f64;
        let sy = self.region[3] / h as f64;
        Ok((
            self.region[0] + (px as f64 + 0.5) * sx,
            self.region[1] + (py as f64 + 0.5) * sy,
        ))
    }
}

#[derive(Debug, Clone, PartialEq)]
pub enum PlannedEvent {
    MouseMove {
        x: f64,
        y: f64,
    },
    MouseDown {
        button: Button,
    },
    MouseUp {
        button: Button,
    },
    /// Wheel lines, positive up and left (CGEvent's sign, as the macOS
    /// client and the Python planner): `plan` turns the protocol's screenshot
    /// pixels (DY > 0 down, DX > 0 right) into these with [`scroll_lines`].
    Scroll {
        dx: i64,
        dy: i64,
    },
    KeyDown {
        key: String,
    },
    KeyUp {
        key: String,
    },
    /// Text typed as Unicode (no clipboard, no layout dependence).
    Unicode {
        text: String,
    },
    Sleep {
        ms: u64,
    },
}

impl fmt::Display for PlannedEvent {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let b = |b: &Button| match b {
            Button::Left => "left",
            Button::Right => "right",
            Button::Middle => "middle",
        };
        match self {
            PlannedEvent::MouseMove { x, y } => write!(f, "mouse_move {x:.1} {y:.1}"),
            PlannedEvent::MouseDown { button } => write!(f, "mouse_down {}", b(button)),
            PlannedEvent::MouseUp { button } => write!(f, "mouse_up {}", b(button)),
            PlannedEvent::Scroll { dx, dy } => write!(f, "scroll {dx} {dy}"),
            PlannedEvent::KeyDown { key } => write!(f, "key_down {key}"),
            PlannedEvent::KeyUp { key } => write!(f, "key_up {key}"),
            PlannedEvent::Unicode { text } => write!(f, "unicode {} chars", text.chars().count()),
            PlannedEvent::Sleep { ms } => write!(f, "sleep {ms}"),
        }
    }
}

/// What the agent holds down after the events it posted (drive mode): keys
/// pressed and not released (`hold control`), and mouse buttons. Input
/// backends keep one, leave these out of the "user holds a modifier" check,
/// and let go of all of them on Esc twice, takeover, a failed post and exit.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Held {
    keys: Vec<String>,
    buttons: Vec<Button>,
    /// Where the last posted move went, and where the first held button went
    /// down (global points): a stop lets go there.
    pointer: Option<(f64, f64)>,
    pressed_at: Option<(f64, f64)>,
}

/// `hold mouse right` parses to the key `mouse_right`: that button.
pub fn mouse_button(key: &str) -> Option<Button> {
    match key {
        "mouse_left" => Some(Button::Left),
        "mouse_right" => Some(Button::Right),
        "mouse_middle" => Some(Button::Middle),
        _ => None,
    }
}

fn button_name(b: Button) -> &'static str {
    match b {
        Button::Left => "mouse_left",
        Button::Right => "mouse_right",
        Button::Middle => "mouse_middle",
    }
}

impl Held {
    /// One event that went out (all of its OS records were accepted).
    pub fn apply(&mut self, e: &PlannedEvent) {
        match e {
            PlannedEvent::KeyDown { key } if !self.keys.contains(key) => self.keys.push(key.clone()),
            PlannedEvent::KeyUp { key } => self.keys.retain(|k| k != key),
            PlannedEvent::MouseMove { x, y } => self.pointer = Some((*x, *y)),
            PlannedEvent::MouseDown { button } if !self.buttons.contains(button) => {
                if self.buttons.is_empty() {
                    self.pressed_at = self.pointer;
                }
                self.buttons.push(*button)
            }
            PlannedEvent::MouseUp { button } => {
                self.buttons.retain(|b| b != button);
                if self.buttons.is_empty() {
                    self.pressed_at = None;
                }
            }
            _ => {}
        }
    }
    pub fn is_empty(&self) -> bool {
        self.keys.is_empty() && self.buttons.is_empty()
    }
    pub fn keys(&self) -> &[String] {
        &self.keys
    }
    /// Names for `computer.input.nack` `released` and `client.state` `held`
    /// (the macOS client's names: keys, then mouse_left and friends).
    pub fn names(&self) -> Vec<String> {
        self.keys
            .iter()
            .cloned()
            .chain(self.buttons.iter().map(|b| button_name(*b).to_string()))
            .collect()
    }
    /// Events that let go of everything: buttons up first, then keys up in
    /// the reverse order they went down.
    pub fn release_events(&self) -> Vec<PlannedEvent> {
        self.buttons
            .iter()
            .map(|b| PlannedEvent::MouseUp { button: *b })
            .chain(self.keys.iter().rev().map(|k| PlannedEvent::KeyUp { key: k.clone() }))
            .collect()
    }
    /// What a stop (Esc twice, takeover, a failed post, exit) lets go with:
    /// a held button first moves back to where it went down, since a button
    /// fires where it is released, then everything goes up as in
    /// `release_events`. A `release all` line uses `release_events`: it ends
    /// a drag where the pointer is.
    pub fn let_go_events(&self) -> Vec<PlannedEvent> {
        let back = match self.pressed_at {
            Some((x, y)) if !self.buttons.is_empty() => Some(PlannedEvent::MouseMove { x, y }),
            _ => None,
        };
        back.into_iter().chain(self.release_events()).collect()
    }
    pub fn clear(&mut self) {
        self.keys.clear();
        self.buttons.clear();
        self.pressed_at = None;
    }
}

const DRAG_STEP_MS: u64 = 12;
const DRAG_HOLD_MS: u64 = 50;
/// The stop at the end of a drag, before and after its last pixel. A thing with
/// momentum takes its speed from the last moves (often those of the last 100 ms):
/// let go sooner, or after a big last step, and it flies on. A 3D cube that
/// smooths its speed still turned 15 to 25 degrees by itself after a stop of
/// 160 ms and none after 360 ms (2026-12-22).
const DRAG_STOP_MS: [u64; 2] = [60, 300];

/// The moves of a drag after the press, in screen pixels: slow, fast, slow, one
/// pixel short of the end.
fn drag_path(from: (f64, f64), to: (f64, f64)) -> Vec<(f64, f64)> {
    let (dx, dy) = (to.0 - from.0, to.1 - from.1);
    let far = dx.hypot(dy);
    let steps = (far / 6.0).ceil().clamp(20.0, 60.0) as u32;
    let most = if far > 4.0 { 1.0 - 1.0 / far } else { 1.0 };
    (1..=steps)
        .map(|i| {
            let t = f64::from(i) / f64::from(steps);
            let part = t * t * (3.0 - 2.0 * t) * most;
            (from.0 + dx * part, from.1 + dy * part)
        })
        .collect()
}

/// Screenshot pixels per scroll line: the macOS client's
/// `EventPlan.scrollPxPerLine` and the Python planner's `SCROLL_PX_PER_LINE`.
pub const SCROLL_PX_PER_LINE: i64 = 40;
/// Lines per wheel notch (detent): the brain's `NOTCH_PX` of 120 px is three
/// lines of 40 px, and Windows and the X11 toolkits scroll three lines a notch.
pub const LINES_PER_NOTCH: i64 = 3;

/// Wheel lines for a scroll of `pixels` screenshot pixels, the planners' rule:
/// `-round(pixels / 40)` with Python's half-to-even rounding, and one line the
/// right way for any small non-zero distance. Positive lines move up or left.
pub fn scroll_lines(pixels: i64) -> i64 {
    let lines = (pixels as f64 / SCROLL_PX_PER_LINE as f64).round_ties_even() as i64;
    if lines == 0 { -pixels.signum() } else { -lines }
}

/// Between arriving and pressing. An icon that swaps its picture under the pointer is not there for a moment: pressed at
/// once, 0 of 12 clicks counted in Chrome, after 20 ms 12 of 12 (2026-12-22).
const HOVER_MS: u64 = 40;
/// Between down and up of a key or a button. A game looks at the keyboard and the mouse once per picture it draws: down
/// and up in the same instant were never seen (issue #3; 80 ms worked in the game it was reported for).
const PRESS_MS: u64 = 80;
/// Between two clicks of a double click, for the same reason. Together well under the 500 ms Windows allows.
const BETWEEN_CLICKS_MS: u64 = 40;

/// Events for a pixel line. Element lines go through accessibility instead.
pub fn plan(line: &Line, map: &Mapping) -> Result<Vec<PlannedEvent>, String> {
    use PlannedEvent::*;
    let at = |x, y| map.to_global(x, y).map(|(x, y)| MouseMove { x, y });
    let click = |button: Button, n: u32| {
        (0..n).flat_map(move |i| {
            let gap = (i > 0).then_some(Sleep { ms: BETWEEN_CLICKS_MS });
            gap.into_iter().chain([MouseDown { button }, Sleep { ms: PRESS_MS }, MouseUp { button }])
        })
    };
    Ok(match line {
        Line::Move { x, y } => vec![at(*x, *y)?],
        Line::Click { x, y, button, count } => [at(*x, *y)?, Sleep { ms: HOVER_MS }].into_iter().chain(click(*button, *count)).collect(),
        Line::Double { x, y } => [at(*x, *y)?, Sleep { ms: HOVER_MS }].into_iter().chain(click(Button::Left, 2)).collect(),
        // Echo: a drag moves through the way, with short pauses after the
        // press and before the release. A pointer that jumps from start to
        // end in one event is missed by many apps (timelines, sliders, OS
        // drag-and-drop need a few moves past the drag threshold).
        Line::Drag { x1, y1, x2, y2 } => {
            let (from, to) = (map.to_global(*x1, *y1)?, map.to_global(*x2, *y2)?);
            let point = |(x, y)| MouseMove { x, y };
            let mut events = vec![point(from), Sleep { ms: HOVER_MS }, MouseDown { button: Button::Left }, Sleep { ms: DRAG_HOLD_MS }];
            for p in drag_path(from, to) {
                events.extend([point(p), Sleep { ms: DRAG_STEP_MS }]);
            }
            events.extend([
                Sleep { ms: DRAG_STOP_MS[0] },
                point(to),
                Sleep { ms: DRAG_STOP_MS[1] },
                MouseUp { button: Button::Left },
            ]);
            events
        }
        Line::Scroll { x, y, dx, dy } => vec![
            at(*x, *y)?,
            Scroll {
                dx: scroll_lines(*dx),
                dy: scroll_lines(*dy),
            },
        ],
        Line::Type { text } => vec![Unicode { text: text.clone() }],
        Line::Press { keys } => keys
            .iter()
            .map(|k| KeyDown { key: k.clone() })
            .chain([Sleep { ms: PRESS_MS }])
            .chain(keys.iter().rev().map(|k| KeyUp { key: k.clone() }))
            .collect(),
        Line::Hold { key } => vec![match mouse_button(key) {
            Some(button) => MouseDown { button },
            None => KeyDown { key: key.clone() },
        }],
        // `release all` lets go of what the input backend holds (session).
        Line::Release { key } if key == "all" => vec![],
        Line::Release { key } => vec![match mouse_button(key) {
            Some(button) => MouseUp { button },
            None => KeyUp { key: key.clone() },
        }],
        Line::Wait { ms } => vec![Sleep { ms: *ms }],
        Line::PressElement { .. }
        | Line::TypeElement { .. }
        | Line::FocusElement { .. }
        | Line::Open { .. }
        | Line::NoInput { .. } => vec![],
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::lines::parse;

    const MAP: Mapping = Mapping {
        region: [100.0, 50.0, 640.0, 400.0],
        frame: [1280, 800],
    };

    #[test]
    fn a_drag_moves_through_the_way_and_pauses_at_both_ends() {
        let e = plan(&parse("drag 0 0 800 400").unwrap(), &MAP).unwrap();
        let (from, to) = (MAP.to_global(0, 0).unwrap(), MAP.to_global(800, 400).unwrap());
        let moves: Vec<_> = e
            .iter()
            .filter_map(|e| if let PlannedEvent::MouseMove { x, y } = e { Some((*x, *y)) } else { None })
            .collect();
        assert_eq!((moves[0], moves[moves.len() - 1], moves.len()), (from, to, 60 + 2));
        assert!(matches!(e[1], PlannedEvent::Sleep { ms: HOVER_MS }));
        assert!(matches!(e[2], PlannedEvent::MouseDown { .. }));
        assert!(matches!(e[3], PlannedEvent::Sleep { ms: DRAG_HOLD_MS }));
        // It comes to rest: the last moves are small, and it stands still before it lets go.
        let last: Vec<_> = moves.windows(2).rev().take(2).map(|w| (w[1].0 - w[0].0).hypot(w[1].1 - w[0].1)).collect();
        assert!((last[0] - 1.0).abs() < 0.01 && last[1] < 4.0, "{last:?}");
        assert!(matches!(e[e.len() - 2], PlannedEvent::Sleep { ms: 300 }));
        assert!(matches!(e[e.len() - 1], PlannedEvent::MouseUp { .. }));
        let mut h = Held::default();
        for ev in &e {
            h.apply(ev);
        }
        assert!(h.buttons.is_empty());
        for far in [0.0, 1.0, 5.0, 90.0, 5000.0] {
            let path = drag_path((10.0, 10.0), (10.0 + far, 10.0));
            assert!((20..=60).contains(&path.len()) && path.is_sorted_by(|a, b| a.0 <= b.0));
            assert!(path[path.len() - 1].0 <= 10.0 + far && path[0].0 >= 10.0);
        }
    }

    #[test]
    fn keys_and_buttons_stay_down_for_a_moment() {
        let planned = |line: &str| plan(&parse(line).unwrap(), &MAP).unwrap().iter().map(|e| e.to_string()).collect::<Vec<_>>();
        let click = ["mouse_down left", "sleep 80", "mouse_up left"];
        assert_eq!(planned("click 0 0")[1..], [&["sleep 40"][..], &click].concat());
        assert_eq!(planned("double 0 0")[1..], [&["sleep 40"][..], &click, &["sleep 40"], &click].concat());
        assert_eq!(planned("press return"), ["key_down return", "sleep 80", "key_up return"]);
        assert_eq!(planned("press control+s"), ["key_down control", "key_down s", "sleep 80", "key_up s", "key_up control"]);
    }

    #[test]
    fn maps_frame_pixels_into_the_region() {
        assert_eq!(MAP.to_global(0, 0).unwrap(), (100.25, 50.25));
        assert_eq!(MAP.to_global(1279, 799).unwrap(), (739.75, 449.75));
        assert!(MAP.to_global(1280, 0).is_err());
        assert!(MAP.to_global(-1, 0).is_err());
    }

    #[test]
    fn a_stop_lets_go_where_the_button_went_down() {
        let mut h = Held::default();
        for line in ["move 10 72", "hold mouse", "move 70 74"] {
            for e in plan(&parse(line).unwrap(), &MAP).unwrap() {
                h.apply(&e);
            }
        }
        let back = MAP.to_global(10, 72).unwrap();
        assert_eq!(
            h.let_go_events(),
            [
                PlannedEvent::MouseMove { x: back.0, y: back.1 },
                PlannedEvent::MouseUp { button: Button::Left }
            ]
        );
        // A `release all` line ends the drag where the pointer is.
        assert_eq!(h.release_events(), [PlannedEvent::MouseUp { button: Button::Left }]);
        h.apply(&PlannedEvent::MouseUp { button: Button::Left });
        assert!(h.let_go_events().is_empty());
    }

    #[test]
    fn scroll_pixels_become_signed_lines_like_the_other_planners() {
        // Public #322: the protocol's DX/DY are screenshot pixels (DY > 0
        // down), and every client wants wheel lines, positive up and left.
        for (dx, dy, lines_x, lines_y) in [
            (0, 360, 0, -9), // "scroll down": three notches of 120 px
            (120, -5, -3, 1),
            (-1, 0, 1, 0),
            (59, -60, -1, 2),
            (100, -100, -2, 2), // half lines round to even, as in the Python planner
        ] {
            let line = Line::Scroll { x: 0, y: 0, dx, dy };
            assert_eq!(
                plan(&line, &MAP).unwrap(),
                [
                    PlannedEvent::MouseMove { x: 100.25, y: 50.25 },
                    PlannedEvent::Scroll {
                        dx: lines_x,
                        dy: lines_y
                    },
                ]
            );
        }
        // The frame scale does not change the distance: lines, not pixels.
        assert_eq!(scroll_lines(0), 0);
        assert!(scroll_lines(i64::MIN) > 0);
        assert!(scroll_lines(i64::MAX) < 0);
    }

    #[test]
    fn plans_clicks_combos_and_text() {
        let click = plan(&parse("click 640 360").unwrap(), &MAP).unwrap();
        assert_eq!(
            click.iter().map(ToString::to_string).collect::<Vec<_>>(),
            ["mouse_move 420.2 230.2", "sleep 40", "mouse_down left", "sleep 80", "mouse_up left"]
        );
        let combo = plan(&parse("press cmd+shift+t").unwrap(), &MAP).unwrap();
        assert_eq!(
            combo.iter().map(ToString::to_string).collect::<Vec<_>>(),
            [
                "key_down cmd",
                "key_down shift",
                "key_down t",
                "sleep 80",
                "key_up t",
                "key_up shift",
                "key_up cmd"
            ]
        );
        // The plan never carries typed text into logs, only its length.
        let typed = plan(&parse(r#"type "secret words""#).unwrap(), &MAP).unwrap();
        assert_eq!(typed[0].to_string(), "unicode 12 chars");
        assert!(plan(&parse("click 5000 5").unwrap(), &MAP).is_err());
    }

    #[test]
    fn held_tracks_holds_and_releases_in_reverse() {
        let mut h = Held::default();
        for line in [
            "hold control",
            "hold shift",
            "press a",
            "hold mouse",
            "hold mouse right",
            "release mouse right",
        ] {
            for e in plan(&parse(line).unwrap(), &MAP).unwrap() {
                h.apply(&e);
            }
        }
        assert_eq!(h.names(), ["control", "shift", "mouse_left"]);
        assert!(
            plan(&parse("release all").unwrap(), &MAP).unwrap().is_empty(),
            "the session releases all"
        );
        assert_eq!(
            h.release_events(),
            vec![
                PlannedEvent::MouseUp { button: Button::Left },
                PlannedEvent::KeyUp { key: "shift".into() },
                PlannedEvent::KeyUp { key: "control".into() },
            ]
        );
        h.apply(&PlannedEvent::KeyUp { key: "control".into() });
        assert_eq!(h.keys(), ["shift"]);
        h.clear();
        assert!(h.is_empty() && h.release_events().is_empty());
    }
}
