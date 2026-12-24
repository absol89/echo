//! A stationary click-through layer alongside the moving companion. Redraw
//! only when the list changes or an annotation is fading.
use super::*;

const FADE: f64 = 0.35;

#[derive(Default)]
pub(super) struct Layer {
    /// (what, when it goes, since when it is there)
    entries: Vec<(Ink, f64, f64)>,
    drawn_at: f64,
    window: Option<(HWND, Surface)>,
    dirty: bool,
    /// The X of the drawing under the pointer.
    cross: cards::Cross,
    hot: Option<Hot>,
}

/// The drawing the pointer is on.
struct Hot {
    id: String,
    x: (f32, f32),
}

impl Layer {
    pub fn active(&self) -> bool {
        !self.entries.is_empty()
    }

    pub fn clear(&mut self) {
        self.entries.clear();
        self.dirty = true;
    }

    pub fn add(&mut self, ink: Ink, now: f64) {
        if ink.shape != "erase"
            && self
            .entries
            .first()
            .is_some_and(|(i, ..)| i.mapping.region != ink.mapping.region)
        {
            self.clear();
        }
        let a = &ink.args;
        self.dirty = true;
        let mut born = now;
        if let Some(id) = a["id"].as_str() {
            if ink.shape == "erase" {
                // A drawing fades away.
                for (i, end, _) in &mut self.entries {
                    if i.shape == "sketch" && (i.args["id"] == id || id.eq_ignore_ascii_case("all")) {
                        *end = end.min(now + FADE);
                    }
                }
            } else if self.entries.iter().any(|(i, ..)| i.shape == "sketch" && i.args["id"] == id) {
                born = now - 60.; // changed: shown at once, not drawn from the start again
            }
            let gone = ink.shape == "erase";
            self.entries.retain(|(i, ..)| i.args["id"] != id || gone && i.shape == "sketch");
        }
        if ink.shape == "erase" {
            if a["id"].as_str().is_some_and(|s| s.eq_ignore_ascii_case("all"))
                || (a["id"].is_null() && !a["x"].is_number())
            {
                self.entries.retain(|(i, end, _)| i.shape == "sketch" && *end <= now + FADE);
                return;
            }
            if a["x"].is_number() {
                let x = num(a, "x");
                let y = num(a, "y");
                self.entries.retain(|(i, ..)| {
                    let b = &i.args;
                    let (u, v) = if b["x2"].is_number() {
                        (num(b, "x2"), num(b, "y2"))
                    } else {
                        (num(b, "x"), num(b, "y"))
                    };
                    u < x || v < y || u > x + num(a, "w") || v > y + num(a, "h")
                });
            }
            return;
        }
        if self.entries.len() >= 32 {
            self.entries.remove(0);
        }
        let end = if a["keep"] == true {
            f64::INFINITY
        } else {
            now + ink.ttl_ms as f64 / 1000.
        };
        self.entries.push((ink, end, born));
    }

    /// The X at the corner of the drawing under the pointer, like the one of a card. Not while Echo clicks.
    pub fn point(&mut self, now: f64, pointer: (f64, f64), k: f32, acting: bool) {
        self.hot = if acting { None } else { self.under(now, pointer, k) };
        let spot = self.hot.as_ref().map(|h| h.x);
        if self.cross.tick(spot, k, pointer)
            && let Some(hot) = self.hot.take()
        {
            for (_, end, _) in self.entries.iter_mut().filter(|(i, ..)| i.shape == "sketch" && i.args["id"] == hot.id.as_str()) {
                *end = end.min(now + FADE);
            }
            self.dirty = true;
            self.cross.tick(None, k, pointer);
        }
    }

    fn under(&self, now: f64, pointer: (f64, f64), k: f32) -> Option<Hot> {
        let p = (pointer.0 as f32, pointer.1 as f32);
        let there = |id: &str| self.entries.iter().any(|(i, end, _)| i.shape == "sketch" && i.args["id"] == id && *end > now + FADE);
        // Still on the same one, on its X, or on the way there: no other drawing takes over.
        if let Some(h) = &self.hot
            && there(&h.id)
        {
            let (x, y) = h.x;
            let way = p.0 >= x - 40. * k && p.0 <= x + 14. * k && p.1 >= y - 14. * k && p.1 <= y + 34. * k;
            if way || cards::Cross::on(h.x, k, pointer) {
                return Some(Hot { id: h.id.clone(), x: h.x });
            }
        }
        self.entries.iter().rev().filter(|(i, end, _)| i.shape == "sketch" && *end > now + FADE).find_map(|(i, ..)| {
            let [l, t, r, b] = bounds(i)?;
            let edge = 6. * k;
            if p.0 < l - edge || p.0 > r + edge || p.1 < t - edge || p.1 > b + edge {
                return None;
            }
            let [left, top, w, _] = i.mapping.region.map(|n| n as f32);
            let d = (cards::Cross::R + 4.) * k;
            let x = ((r + 6. * k).min(left + w - d), (t - 8. * k).max(top + d));
            Some(Hot { id: i.args["id"].as_str().unwrap_or_default().into(), x })
        })
    }

    pub fn tick(&mut self, now: f64) {
        let moving = |(i, end, born): &(Ink, f64, f64)| *end - now < FADE || i.shape == "sketch" && now - born < drawing_s(i) + 0.1;
        if !self.dirty && (!self.entries.iter().any(moving) || now - self.drawn_at < 0.03) {
            return;
        }
        self.drawn_at = now;
        self.dirty = false;
        self.entries.retain(|(_, end, _)| *end > now);
        let Some((ink, ..)) = self.entries.first() else {
            self.close();
            return;
        };
        let [left, top, w, h] = ink.mapping.region;
        let (w, h) = (w.round() as i32, h.round() as i32);
        if self.window.as_ref().is_some_and(|(_, s)| s.w != w || s.h != h) {
            self.close();
        }
        if self.window.is_none() {
            match canvas(w, h) {
                Ok(pair) => self.window = Some(pair),
                Err(e) => {
                    eprintln!("drawing: {e}");
                    self.clear();
                    return;
                }
            }
        }
        if let Some((hwnd, surface)) = &mut self.window {
            let result = surface
                .draw(|pen| {
                    for (i, end, born) in &self.entries {
                        let alpha = ((*end - now) / FADE).clamp(0., 1.) as f32;
                        if i.shape == "sketch" {
                            render_sketch(pen, i, alpha, now - born)?;
                        } else {
                            render_ink(pen, i, alpha)?;
                        }
                    }
                    Ok(())
                })
                .and_then(|_| surface.present(*hwnd, left.round() as i32, top.round() as i32, 1.));
            if result.is_ok() {
                // SAFETY: this window is owned by the overlay thread.
                unsafe {
                    let _ = ShowWindow(*hwnd, SW_SHOWNOACTIVATE);
                }
            } else {
                self.close();
            }
        }
    }

    fn close(&mut self) {
        if let Some((hwnd, _)) = self.window.take() {
            // SAFETY: created by this thread, removed exactly once.
            unsafe {
                let _ = DestroyWindow(hwnd);
            }
        }
    }
}

impl Drop for Layer {
    fn drop(&mut self) {
        self.close();
    }
}

fn canvas(w: i32, h: i32) -> Result<(HWND, Surface), String> {
    let surface = Surface::new(w, h)?;
    // SAFETY: same registered class, thread and styles as the companion.
    unsafe {
        let hwnd = CreateWindowExW(
            WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
            CLASS,
            w!("Echo ink"),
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
        .map_err(|e| e.to_string())?;
        // Demo recordings only (ECHO_SHOW_OVERLAY_IN_CAPTURE=1): drawings show in captures.
        if crate::win::overlay::show_overlay_in_capture() {
        } else if let Err(e) = SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE) {
            let _ = DestroyWindow(hwnd);
            return Err(e.to_string());
        }
        Ok((hwnd, surface))
    }
}

/// Where a drawing is on the screen: left, top, right, bottom.
fn bounds(i: &Ink) -> Option<[f32; 4]> {
    let k = i.mapping.region[2] / 1280.;
    let mut b = [f64::MAX, f64::MAX, f64::MIN, f64::MIN];
    let mut take = |x: f64, y: f64| b = [b[0].min(x), b[1].min(y), b[2].max(x), b[3].max(y)];
    for s in i.args["shapes"].as_array()? {
        if let Some(words) = s["text"].as_str() {
            let (x, y, size) = (s["at"][0].as_f64()?, s["at"][1].as_f64()?, s["size"].as_f64()?);
            let w = 0.55 * size * words.chars().count() as f64; // near enough for the pointer
            let x = x - match s["anchor"].as_str() {
                Some("middle") => w / 2.,
                Some("end") => w,
                _ => 0.,
            };
            take(x, y - size * 0.8);
            take(x + w, y + size * 0.25);
            continue;
        }
        let half = s["width"].as_f64().unwrap_or(0.) / 2.;
        for q in s["parts"].as_array()?.iter().filter_map(|l| l[0].as_array()).flatten() {
            let (x, y) = (q[0].as_f64()?, q[1].as_f64()?);
            take(x - half, y - half);
            take(x + half, y + half);
        }
    }
    // A shape may reach past the screen: its corner is where one can point.
    let [left, top, w, h] = i.mapping.region;
    let to = |v: f64, from: f64, size: f64| (from + (v * k).clamp(0., size)) as f32;
    (b[0] <= b[2]).then(|| [to(b[0], left, w), to(b[1], top, h), to(b[2], left, w), to(b[3], top, h)])
}

/// How long a drawing takes to appear, shape by shape.
fn drawing_s(i: &Ink) -> f64 {
    let n = i.args["shapes"].as_array().map_or(0, Vec::len) as f64;
    (0.35 + 0.11 * n).min(2.6)
}

/// Echo's own drawing (`screen.draw`): outlines are traced, fills come in after them, and a white edge around it all
/// keeps it readable on any window. Its units are 1280 across the screen.
fn render_sketch(p: &Pen, i: &Ink, alpha: f32, age: f64) -> Result<(), String> {
    use windows::Win32::Graphics::Direct2D::Common::{
        D2D1_FIGURE_BEGIN_FILLED, D2D1_FIGURE_BEGIN_HOLLOW, D2D1_FIGURE_END_CLOSED, D2D1_FIGURE_END_OPEN,
    };
    let empty = Vec::new();
    let shapes = i.args["shapes"].as_array().unwrap_or(&empty);
    let k = i.mapping.region[2] as f32 / 1280.;
    let f = |v: &serde_json::Value| v.as_f64().unwrap_or_default() as f32;
    let paint = |v: &serde_json::Value, a: f32| v[0].as_u64().map(|c| Rgba::hex(c as u32, f(&v[1]) * a));
    let step = drawing_s(i) / (shapes.len() as f64 + 2.);
    let done = |n: usize| ((age - n as f64 * step) / (3. * step)).clamp(0., 1.) as f32;
    for edge in [true, false] {
        for (n, s) in shapes.iter().enumerate() {
            let part = done(n);
            if part <= 0. {
                break;
            }
            if let Some(words) = s["text"].as_str() {
                let size = f(&s["size"]) * k;
                let weight = if s["bold"] == true { 700 } else { 500 };
                let t = paint::text(words, size, weight, 4000., false)?;
                let x = f(&s["at"][0]) * k
                    - match s["anchor"].as_str() {
                        Some("middle") => t.width / 2.,
                        Some("end") => t.width,
                        _ => 0.,
                    };
                let y = f(&s["at"][1]) * k - t.height * 0.78; // SVG says where the letters stand
                let ink = paint(&s["fill"], alpha * part).unwrap_or(Rgba::hex(0xffffff, alpha));
                if edge {
                    let light = 0.3 * ink.0 + 0.59 * ink.1 + 0.11 * ink.2 > 0.6;
                    let c = Rgba::hex(if light { 0x14151c } else { 0xffffff }, 0.8 * alpha * part);
                    let d = 1.6 * k;
                    for (u, w) in [(-d, 0.), (d, 0.), (0., -d), (0., d), (-d, -d), (d, d), (-d, d), (d, -d)] {
                        p.text(&t, x + u, y + w, p.solid(c));
                    }
                } else {
                    p.text(&t, x, y, p.solid(ink));
                }
                continue;
            }
            let width = f(&s["width"]) * k;
            let lines = s["parts"].as_array().unwrap_or(&empty);
            let at = |q: &serde_json::Value| v(f(&q[0]) * k, f(&q[1]) * k);
            let whole = p.path(|g| {
                for l in lines {
                    let Some(pts) = l[0].as_array().filter(|q| q.len() > 1) else { continue };
                    // SAFETY: a sink this pass owns, begun and ended once a figure.
                    unsafe {
                        g.BeginFigure(at(&pts[0]), if s["fill"].is_null() { D2D1_FIGURE_BEGIN_HOLLOW } else { D2D1_FIGURE_BEGIN_FILLED });
                        for q in &pts[1..] {
                            g.AddLine(at(q));
                        }
                        g.EndFigure(if l[1] == true { D2D1_FIGURE_END_CLOSED } else { D2D1_FIGURE_END_OPEN });
                    }
                }
            });
            let line = paint(&s["line"], alpha);
            let filled = paint(&s["fill"], alpha * ((part - 0.4) / 0.6).clamp(0., 1.));
            // The part of the outline that is traced by now.
            let traced = if part >= 1. {
                None
            } else {
                p.path(|g| {
                    for l in lines {
                        let Some(pts) = l[0].as_array().filter(|q| q.len() > 1) else { continue };
                        let mut q: Vec<_> = pts.iter().map(at).collect();
                        if l[1] == true {
                            q.push(q[0]);
                        }
                        let far: f32 = q.windows(2).map(|w| (w[1].X - w[0].X).hypot(w[1].Y - w[0].Y)).sum();
                        let mut left = far * part;
                        // SAFETY: as above.
                        unsafe {
                            g.BeginFigure(q[0], D2D1_FIGURE_BEGIN_HOLLOW);
                            for w in q.windows(2) {
                                let d = (w[1].X - w[0].X).hypot(w[1].Y - w[0].Y);
                                let t = if d > 0. { (left / d).min(1.) } else { 1. };
                                g.AddLine(v(w[0].X + (w[1].X - w[0].X) * t, w[0].Y + (w[1].Y - w[0].Y) * t));
                                left -= d;
                                if left <= 0. {
                                    break;
                                }
                            }
                            g.EndFigure(D2D1_FIGURE_END_OPEN);
                        }
                    }
                })
            };
            let Some(whole) = whole else { continue };
            let outline = traced.as_ref().unwrap_or(&whole);
            if edge {
                let solid = line.map_or(0., |c| c.3).max(filled.map_or(0., |c| c.3));
                let extra = if line.is_some() { width } else { 0. } + 7. * k;
                p.stroke(outline, p.solid(Rgba::hex(0xffffff, 0.92 * solid)), extra);
            } else {
                if let Some(c) = filled {
                    p.fill(&whole, p.solid(c));
                }
                if let Some(c) = line {
                    p.stroke(outline, p.solid(c), width);
                }
            }
        }
    }
    Ok(())
}

fn num(a: &serde_json::Value, k: &str) -> f32 {
    a[k].as_f64().unwrap_or_default() as f32
}

fn render_ink(p: &Pen, i: &Ink, alpha: f32) -> Result<(), String> {
    let a = &i.args;
    let [_, _, width, height] = i.mapping.region;
    let (w, h) = (width as f32, height as f32);
    let sx = w / i.mapping.frame[0] as f32;
    let sy = h / i.mapping.frame[1] as f32;
    let k = paint::scale();
    let mut x = (num(a, "x") + 0.5) * sx;
    let mut y = (num(a, "y") + 0.5) * sy;
    let color_name = a["color"].as_str().unwrap_or("").trim().to_ascii_lowercase();
    let color = match color_name.as_str() {
        "red" => 0xe5484d,
        "green" => 0x20cf81,
        "orange" | "peach" => 0xff9b71,
        "yellow" | "amber" => 0xffd132,
        "cyan" | "teal" => 0x38bdf8,
        "blue" => 0x408aff,
        "purple" | "violet" => 0x9d6be0,
        "pink" => 0xeb6ea3,
        "white" => 0xffffff,
        "black" => 0x000000,
        hex => hex
            .strip_prefix('#')
            .and_then(|s| s.get(..6))
            .and_then(|s| u32::from_str_radix(s, 16).ok())
            .unwrap_or(0xeb6ea3),
    };
    let ink = Rgba::hex(color, alpha);
    let dark = Rgba::hex(0x14151c, 0.93 * alpha);
    let white = Rgba::hex(0xffffff, alpha);
    let weight = if a["width"].is_number() { num(a, "width") } else { 3. } * k;
    let label = a["label"].as_str().or(a["text"].as_str()).unwrap_or("").to_string();
    match i.shape.as_str() {
        "circle" => {
            let r = num(a, "r") * sx;
            p.ring(x, y, r, white, weight + 3.);
            p.ring(x, y, r, ink, weight);
            x += r;
        }
        "box" | "highlight" | "ellipse" => {
            let (bw, bh) = (num(a, "w") * sx, num(a, "h") * sy);
            for (color, stroke) in [(white, weight + 3.), (ink, weight)] {
                p.round_rect_line(
                    x,
                    y,
                    bw,
                    bh,
                    if i.shape == "ellipse" { bw.max(bh) } else { 6. * k },
                    color,
                    stroke,
                );
            }
            x += bw;
        }
        "arrow" | "line" => {
            let (u, v0) = ((num(a, "x1") + 0.5) * sx, (num(a, "y1") + 0.5) * sy);
            x = (num(a, "x2") + 0.5) * sx;
            y = (num(a, "y2") + 0.5) * sy;
            let angle = (y - v0).atan2(x - u);
            for (color, stroke) in [(white, weight + 3.), (ink, weight)] {
                p.line(v(u, v0), v(x, y), color, stroke);
                if i.shape == "arrow" {
                    for d in [-0.5, 0.5] {
                        p.line(
                            v(x, y),
                            v(x - 17. * k * (angle + d).cos(), y - 17. * k * (angle + d).sin()),
                            color,
                            stroke,
                        );
                    }
                }
            }
        }
        "step" => {
            let n = paint::text(&a["n"].to_string(), 15. * k, 700, 40. * k, false)?;
            p.circle(x, y, 16. * k, p.solid(dark));
            p.ring(x, y, 16. * k, ink, 3. * k);
            p.text(&n, x - n.width / 2., y - n.height / 2., p.solid(white));
            x += 16. * k;
        }
        "stroke" | "marker" | "pen" => {
            let relative = i.shape != "stroke";
            let pts = &a[if relative { "moves" } else { "pts" }];
            let mut last = relative.then(|| v(x, y));
            for pt in pts.as_array().into_iter().flatten() {
                let u = pt[0].as_f64().unwrap_or_default() as f32 * sx;
                let b = pt[1].as_f64().unwrap_or_default() as f32 * sy;
                let next = if relative { v(x + u, y + b) } else { v(u, b) };
                if let Some(prev) = last {
                    if i.shape == "marker" {
                        p.line(prev, next, ink.alpha(0.45 * alpha), weight * 4.);
                    } else {
                        p.line(prev, next, ink, weight);
                    }
                }
                (x, y) = (next.X, next.Y);
                last = Some(next);
            }
        }
        "answer" if a["x"].is_null() => {
            x = 20. * k;
            y = 50. * k;
        }
        _ => {}
    }
    if !label.is_empty() {
        let pad = 10. * k;
        let text = paint::text(&label, 16. * k, 600, (440. * k).min(w * 0.8), true)?;
        let (tw, th) = (text.width + 2. * pad, text.height + 1.5 * pad);
        let left = (x + pad).clamp(0., (w - tw).max(0.));
        let top = (y - th / 2.).clamp(0., (h - th).max(0.));
        p.round_rect(left, top, tw, th, pad, p.solid(dark));
        p.round_rect_line(left, top, tw, th, pad, ink, 2. * k);
        p.text(&text, left + pad, top + 0.75 * pad, p.solid(white));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn render_annotations_offscreen() {
        let _ = super::super::super::init();
        let mut s = Surface::new_software(320, 200).unwrap();
        for shape in ["circle", "arrow", "label", "box", "answer", "step"] {
            let ink = Ink {
                shape: shape.into(),
                args: serde_json::json!({"x":50,"y":50,"r":10,"x1":10,"y1":20,"x2":50,"y2":60,"w":40,"h":20,"n":1}),
                mapping: freefall_client_core::plan::Mapping {
                    frame: [160, 100],
                    region: [0., 0., 320., 200.],
                },
                ttl_ms: 1000,
            };
            let mut ink = ink;
            if matches!(shape, "label" | "answer") {
                ink.args["text"] = serde_json::json!("Here");
            }
            s.draw(|pen| render_ink(pen, &ink, 1.)).unwrap();
            assert!(s.pixels().iter().any(|b| *b != 0), "{shape}");
        }
    }

    #[test]
    fn a_drawing_is_traced_and_fades_when_rubbed_out() {
        let _ = super::super::super::init();
        let ink = Ink {
            shape: "sketch".into(),
            args: serde_json::json!({"id":"sun","shapes":[
                {"parts":[[[[400,200],[800,200],[800,500],[400,500]],true]],"fill":[0xffc83d,1.0],"line":[0,1.0],"width":6},
                {"text":"Hi","at":[640,600],"size":40,"bold":true,"anchor":"middle","fill":[0xff0000,1.0]}]}),
            mapping: freefall_client_core::plan::Mapping { frame: [960, 540], region: [0., 0., 640., 360.] },
            ttl_ms: 5000,
        };
        let mut s = Surface::new_software(640, 360).unwrap();
        let mut seen = |age: f64| {
            s.draw(|pen| render_sketch(pen, &ink, 1., age)).unwrap();
            s.pixels().chunks(4).filter(|p| p[3] > 0).count()
        };
        let (none, some, all) = (seen(0.), seen(0.1), seen(9.));
        assert!(none == 0 && some > 0 && all > 2 * some, "{none} {some} {all}");
        // ECHO_SKETCH=file.json (the brain's params) draws that one, to look at.
        if let Ok(file) = std::env::var("ECHO_SKETCH") {
            let mut ink = ink.clone();
            ink.args = serde_json::from_str(&std::fs::read_to_string(&file).unwrap()).unwrap();
            ink.mapping.region = [0., 0., 1280., 720.];
            let mut s = Surface::new_software(1280, 720).unwrap();
            let age = std::env::var("ECHO_SKETCH_AGE").ok().and_then(|a| a.parse().ok()).unwrap_or(9.);
            let b = bounds(&ink).unwrap();
            let mut seen = Layer::default();
            seen.add(ink.clone(), 0.);
            let x = seen.under(1., ((b[0] + b[2]) as f64 / 2., (b[1] + b[3]) as f64 / 2.), 1.).unwrap().x;
            s.draw(|pen| {
                render_sketch(pen, &ink, 1., age)?;
                cards::draw_x(pen, x.0, x.1, cards::Cross::R, 1., false);
                Ok(())
            })
            .unwrap();
            paint::save_png(&s, &std::path::Path::new(&file).with_extension("png")).unwrap();
        }
        // The X: at the top right corner, once the pointer is on the drawing, and gone with it.
        let mut layer = Layer::default();
        layer.add(ink.clone(), 0.);
        assert!(layer.under(1., (20., 20.), 1.).is_none(), "beside it");
        let hot = layer.under(1., (300., 200.), 1.).unwrap();
        assert!((hot.x.0 - 407.5).abs() < 2. && (hot.x.1 - 90.5).abs() < 2., "{:?}", hot.x);
        let x = (hot.x.0 as f64 + 12., hot.x.1 as f64 - 10.);
        assert!(layer.under(1., x, 1.).is_none(), "not from outside");
        layer.hot = Some(hot);
        assert!(layer.under(1., x, 1.).is_some(), "but on the way to its X");
        assert!(layer.under(4.9, (300., 200.), 1.).is_none(), "fading already");

        let mut layer = Layer::default();
        layer.add(ink.clone(), 0.);
        layer.add(ink, 1.);
        assert!(layer.entries.len() == 1 && layer.entries[0].2 < 0., "changed: not drawn from the start again");
        layer.add(Ink { shape: "erase".into(), args: serde_json::json!({"id":"all"}), ..layer.entries[0].0.clone() }, 2.);
        assert!(layer.active() && layer.entries[0].1 <= 2. + FADE);
        layer.entries.retain(|(_, end, _)| *end > 3.);
        assert!(!layer.active());
    }

    /// A real press on the X's own window, far outside every screen: nothing shows and the mouse stays where it is.
    #[test]
    fn a_click_on_the_x_takes_only_that_drawing_away() {
        use windows::Win32::UI::WindowsAndMessaging::{SendMessageW, WM_LBUTTONDOWN, WM_LBUTTONUP};
        let _ = super::super::super::init();
        let ink = |id: &str, x: i32| Ink {
            shape: "sketch".into(),
            args: serde_json::json!({"id":id,"shapes":[{"parts":[[[[x,200],[x+100,200],[x+100,300]],true]],"fill":[0xffc83d,1.0],"line":null,"width":0}]}),
            mapping: freefall_client_core::plan::Mapping { frame: [1280, 720], region: [-30000., -30000., 1280., 720.] },
            ttl_ms: 60_000,
        };
        let mut layer = Layer::default();
        layer.add(ink("a", 100), 0.);
        layer.add(ink("b", 600), 0.);
        let on_b = (-30000. + 650., -30000. + 250.);
        layer.point(5., on_b, 1., true);
        assert!(layer.hot.is_none(), "Echo is clicking");
        layer.point(5., on_b, 1., false);
        let hwnd = layer.cross.hwnd().expect("an X");
        let on_x = layer.hot.as_ref().map(|h| (h.x.0 as f64, h.x.1 as f64)).unwrap();
        // SAFETY: this thread's own window.
        unsafe { SendMessageW(hwnd, WM_LBUTTONDOWN, None, None) };
        cards::Cards::default().tick(5.05, 0.016, on_x, false);
        // SAFETY: as above.
        unsafe { SendMessageW(hwnd, WM_LBUTTONUP, None, None) };
        layer.point(5.1, on_x, 1., false);
        let left = |l: &Layer, id: &str| l.entries.iter().find(|(i, ..)| i.args["id"] == id).unwrap().1;
        assert!(left(&layer, "b") < 6. && left(&layer, "a") > 50.);
        assert!(layer.cross.hwnd().is_none() && layer.dirty);
    }

    #[test]
    fn replacement_expiry_and_clear() {
        let mut layer = Layer::default();
        let ink = Ink {
            shape: "circle".into(),
            args: serde_json::json!({"id":"here","x":10,"y":20,"r":8}),
            mapping: freefall_client_core::plan::Mapping {
                frame: [100, 100],
                region: [0., 0., 200., 200.],
            },
            ttl_ms: 1000,
        };
        layer.add(ink.clone(), 0.);
        layer.add(ink.clone(), 0.1);
        assert_eq!(layer.entries.len(), 1);
        layer.tick(1.2);
        assert!(!layer.active());
        layer.add(ink, 2.);
        layer.clear();
        assert!(!layer.active());
    }
}
