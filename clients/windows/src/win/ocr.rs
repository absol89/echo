//! Echo: the words in a picture, through Windows' own text recognition
//! (Windows.Media.Ocr): on this PC, nothing downloaded, nothing sent. For
//! programs that draw their own text and list none of it in UI Automation.
//!
//! One thread keeps the engine and reads one picture after the other, so the
//! session goes on sending frames and hearing Esc meanwhile. What may be told
//! of the words is decided in the core (`privacy::words_told`).

use std::sync::mpsc::{Receiver, Sender, channel};

use freefall_client_core::backend::ReadLines;
use freefall_client_core::protocol::SeenWord;
use windows::Graphics::Imaging::{BitmapPixelFormat, SoftwareBitmap};
use windows::Media::Ocr::OcrEngine;
use windows::Storage::Streams::DataWriter;
use windows::Win32::Graphics::Gdi::HMONITOR;
use windows::Win32::System::Com::{COINIT_MULTITHREADED, CoInitializeEx};
use windows::Win32::UI::HiDpi::{GetDpiForMonitor, MDT_EFFECTIVE_DPI};

use crate::frame::{Bgra, Gray};

/// A part of the screen to read. A pixel (x, y) of it is `at + (x, y) * scale` in the frame.
pub struct Job {
    pub part: Bgra,
    pub larger: bool,
    pub at: [f64; 2],
    pub scale: [f64; 2],
}

pub struct Reader(Sender<(Job, Sender<ReadLines>)>);

impl Reader {
    /// None: this Windows has no language it can read.
    pub fn new() -> Option<Reader> {
        let (jobs, todo) = channel::<(Job, Sender<ReadLines>)>();
        let (ready, is_ready) = channel();
        std::thread::Builder::new()
            .name("echo-ocr".into())
            .spawn(move || {
                // SAFETY: a COM apartment for this thread.
                let _ = unsafe { CoInitializeEx(None, COINIT_MULTITHREADED) };
                let engine = OcrEngine::TryCreateFromUserProfileLanguages().ok();
                let _ = ready.send(engine.is_some());
                let Some(engine) = engine else { return };
                while let Ok((job, answer)) = todo.recv() {
                    // No answer (the channel closes) when it could not be read.
                    if let Ok(lines) = read(&engine, &job) {
                        let _ = answer.send(lines);
                    }
                }
            })
            .ok()?;
        is_ready.recv().ok().filter(|r| *r).map(|_| Reader(jobs))
    }

    pub fn start(&self, job: Job) -> Option<Receiver<ReadLines>> {
        let (answer, lines) = channel();
        self.0.send((job, answer)).ok()?;
        Some(lines)
    }
}

/// Text of the usual size is read far better at one and a half times its size (bench 2026-12-23: 0 to 40 % more
/// labels, 33 of 33 instead of 29); on a display that is set to 150 % it has that size already.
pub fn wants_larger(monitor: HMONITOR) -> bool {
    let (mut x, mut y) = (96u32, 96u32);
    // SAFETY: valid out pointers; a stale monitor handle fails harmlessly.
    let _ = unsafe { GetDpiForMonitor(monitor, MDT_EFFECTIVE_DPI, &mut x, &mut y) };
    x < 140
}

fn read(engine: &OcrEngine, job: &Job) -> windows::core::Result<ReadLines> {
    let most = OcrEngine::MaxImageDimension()?;
    let gray = Gray::of(&job.part);
    let edge = gray.width.max(gray.height);
    if edge > most {
        return Ok(Vec::new());
    }
    let (gray, k) = if job.larger && edge * 3 / 2 < most { (gray.larger(), 1.5) } else { (gray, 1.0) };
    let writer = DataWriter::new()?;
    writer.WriteBytes(&gray.data)?;
    let bitmap =
        SoftwareBitmap::CreateCopyFromBuffer(&writer.DetachBuffer()?, BitmapPixelFormat::Gray8, gray.width as i32, gray.height as i32)?;
    let found = engine.RecognizeAsync(&bitmap)?.join()?;
    let _ = bitmap.Close();
    let tenth = |v: f64| (v * 10.0).round() / 10.0;
    let mut lines = Vec::new();
    for line in found.Lines()? {
        let mut words = Vec::new();
        for word in line.Words()? {
            let r = word.BoundingRect()?;
            words.push(SeenWord(
                word.Text()?.to_string(),
                tenth(job.at[0] + r.X as f64 / k * job.scale[0]),
                tenth(job.at[1] + r.Y as f64 / k * job.scale[1]),
                tenth(r.Width as f64 / k * job.scale[0]),
                tenth(r.Height as f64 / k * job.scale[1]),
            ));
        }
        lines.push(words);
    }
    Ok(lines)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Instant;

    /// Manual: reads raw BGRA pictures from files (ECHO_OCR_DIR: name_WIDTHxHEIGHT.bgra) and writes name.json beside
    /// them with the time it took; the screen is not looked at.
    #[test]
    #[ignore]
    fn read_pictures_from_files() {
        let dir = std::env::var("ECHO_OCR_DIR").expect("ECHO_OCR_DIR");
        let reader = Reader::new().expect("no language to read");
        for f in std::fs::read_dir(dir).unwrap().flatten().map(|f| f.path()).filter(|p| p.extension().is_some_and(|e| e == "bgra")) {
            let stem = f.file_stem().unwrap().to_string_lossy().to_string();
            let (w, h) = stem.rsplit_once('_').unwrap().1.split_once('x').unwrap();
            let part = Bgra { width: w.parse().unwrap(), height: h.parse().unwrap(), data: std::fs::read(&f).unwrap() };
            let t = Instant::now();
            let job = Job { part, larger: true, at: [0., 0.], scale: [1., 1.] };
            let lines = reader.start(job).unwrap().recv().unwrap();
            let ms = t.elapsed().as_secs_f64() * 1000.0;
            std::fs::write(f.with_extension("json"), serde_json::json!({"ms": ms, "lines": lines}).to_string()).unwrap();
        }
    }
}
