//! Live PC replies. Only the render thread touches WASAPI. A flush wakes
//! it even when the endpoint buffer is full and discards both queues.
use std::collections::VecDeque;
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::Duration;

use windows::Win32::Media::Audio::{
    AUDCLNT_SHAREMODE_SHARED, AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM, AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY,
    IAudioClient, IAudioRenderClient, IMMDeviceEnumerator, MMDeviceEnumerator, WAVE_FORMAT_PCM, WAVEFORMATEX, eConsole,
    eRender,
};
use windows::Win32::System::Com::{CLSCTX_ALL, COINIT_MULTITHREADED, CoCreateInstance, CoInitializeEx, CoUninitialize};

use super::mic::RATE;

/// The voice is made faster than it plays; an answer is at most about 45 s long.
const QUEUE_S: usize = 90;

#[derive(Default)]
struct Queue {
    pcm: VecDeque<u8>,
    reset: bool,
    stop: bool,
}

impl Queue {
    fn push(&mut self, pcm: &[u8]) {
        // Bound latency and memory even if the device stalls.
        if pcm.len() % 2 == 0 && self.pcm.len() + pcm.len() <= RATE as usize * 2 * QUEUE_S {
            self.pcm.extend(pcm);
        }
    }

    fn flush(&mut self) {
        self.pcm.clear();
        self.reset = true;
    }
}

pub struct Speaker {
    queue: Arc<Mutex<Queue>>,
    worker: JoinHandle<()>,
}

impl Speaker {
    pub fn start() -> Option<Self> {
        let queue = Arc::new(Mutex::new(Queue::default()));
        let shared = queue.clone();
        let worker = thread::Builder::new()
            .name("freefall-speaker".into())
            .spawn(move || {
                // SAFETY: all COM interfaces are created and released on this thread.
                unsafe {
                    if CoInitializeEx(None, COINIT_MULTITHREADED).is_ok() {
                        if let Err(e) = render(&shared) {
                            eprintln!("Live speaker: {e}");
                        }
                        CoUninitialize();
                    }
                }
            })
            .ok()?;
        Some(Self { queue, worker })
    }

    /// False: the sound device went away.
    pub fn alive(&self) -> bool {
        !self.worker.is_finished()
    }

    pub fn play(&self, pcm: &[u8]) {
        self.queue.lock().unwrap().push(pcm);
        self.worker.thread().unpark();
    }

    pub fn flush(&self) {
        self.queue.lock().unwrap().flush();
        self.worker.thread().unpark();
    }
}

impl Drop for Speaker {
    fn drop(&mut self) {
        self.queue.lock().unwrap().stop = true;
        self.worker.thread().unpark();
        // The worker owns its COM resources and exits independently.
    }
}

unsafe fn render(queue: &Mutex<Queue>) -> windows::core::Result<()> {
    unsafe {
        let devices: IMMDeviceEnumerator = CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL)?;
        let device = devices.GetDefaultAudioEndpoint(eRender, eConsole)?;
        let client: IAudioClient = device.Activate(CLSCTX_ALL, None)?;
        let format = WAVEFORMATEX {
            wFormatTag: WAVE_FORMAT_PCM as u16,
            nChannels: 1,
            nSamplesPerSec: RATE,
            nAvgBytesPerSec: RATE * 2,
            nBlockAlign: 2,
            wBitsPerSample: 16,
            cbSize: 0,
        };
        client.Initialize(
            AUDCLNT_SHAREMODE_SHARED,
            AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM | AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY,
            500_000,
            0,
            &format,
            None,
        )?;
        let writer: IAudioRenderClient = client.GetService()?;
        let capacity = client.GetBufferSize()?;
        let mut playing = false;
        loop {
            let mut q = queue.lock().unwrap();
            if q.reset || q.stop {
                let stop = q.stop;
                q.reset = false;
                drop(q);
                if playing {
                    client.Stop()?;
                    client.Reset()?;
                    playing = false;
                }
                if stop {
                    return Ok(());
                }
                continue;
            }
            if q.pcm.is_empty() {
                drop(q);
                thread::park();
                continue;
            }
            drop(q);
            let free = capacity.saturating_sub(client.GetCurrentPadding()?) as usize;
            if free == 0 {
                thread::park_timeout(Duration::from_millis(5));
                continue;
            }
            let mut q = queue.lock().unwrap();
            if q.reset || q.stop {
                continue;
            }
            let frames = free.min(q.pcm.len() / 2);
            let bytes: Vec<_> = q.pcm.drain(..frames * 2).collect();
            drop(q);
            // GetBuffer grants exactly frames * nBlockAlign writable bytes.
            let dst = writer.GetBuffer(frames as u32)?;
            std::ptr::copy_nonoverlapping(bytes.as_ptr(), dst, bytes.len());
            writer.ReleaseBuffer(frames as u32, 0)?;
            if !playing {
                client.Start()?;
                playing = true;
            }
        }
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn barge_in_discards_pending_pcm_and_keeps_new_turn() {
        let mut q = super::Queue::default();
        q.push(&[1, 2, 3, 4]);
        q.flush();
        q.push(&[5, 6]);
        q.push(&[7]);
        assert!(q.reset);
        assert_eq!(q.pcm, [5, 6]);
    }
}
