//! Windows.Graphics.Capture. Full screen (the default): one capture item for
//! the chosen monitor. Private mode (opt-in): one item per top-level window of
//! the bound app instance, composited on black; no window means no frame,
//! and a failed window capture means no frame (never a fallback to the
//! monitor). D3D11 staging readback, then JPEG through WIC.
//!
//! Capture sessions stay open between frames, so Windows keeps its yellow
//! capture border around what is being shared for the whole run: the
//! system's own live indicator, next to the client's disclosure line.

use std::collections::HashMap;
use std::time::{Duration, Instant};

use freefall_client_core::backend::{Capture, Frame, NativeCrop, OpenWindow, ReadLines};
use freefall_client_core::privacy::{CapturePlan, TargetBinding, WindowInfo, black_out};
use freefall_client_core::protocol::DisplayInfo;
use windows::Graphics::Capture::{Direct3D11CaptureFramePool, GraphicsCaptureItem, GraphicsCaptureSession};
use windows::Graphics::DirectX::Direct3D11::IDirect3DDevice;
use windows::Graphics::DirectX::DirectXPixelFormat;
use windows::Graphics::SizeInt32;
use windows::Win32::Foundation::{HMODULE, LPARAM, RECT};
use windows::Win32::Graphics::Direct3D::D3D_DRIVER_TYPE_HARDWARE;
use windows::Win32::Graphics::Direct3D11::{
    D3D11_CPU_ACCESS_READ, D3D11_CREATE_DEVICE_BGRA_SUPPORT, D3D11_MAP_READ, D3D11_MAPPED_SUBRESOURCE,
    D3D11_SDK_VERSION, D3D11_TEXTURE2D_DESC, D3D11_USAGE_STAGING, D3D11CreateDevice, ID3D11Device, ID3D11DeviceContext,
    ID3D11Multithread, ID3D11Texture2D,
};
use windows::Win32::Graphics::Dxgi::IDXGIDevice;
use windows::Win32::Graphics::Gdi::{EnumDisplayMonitors, GetMonitorInfoW, HDC, HMONITOR, MONITORINFO};
use windows::Win32::System::RemoteDesktop::ProcessIdToSessionId;
use windows::Win32::System::Threading::GetCurrentProcessId;
use windows::Win32::System::WinRT::Direct3D11::{CreateDirect3D11DeviceFromDXGIDevice, IDirect3DDxgiInterfaceAccess};
use windows::Win32::System::WinRT::Graphics::Capture::IGraphicsCaptureItemInterop;
use windows::Win32::UI::WindowsAndMessaging::MONITORINFOF_PRIMARY;
use windows::core::{BOOL, Interface};

use super::jpeg::Jpeg;
use super::ocr::{self, Reader};
use super::probe;
use crate::frame::{self, Bgra, Layer};
use crate::winlist;

const FORMAT: DirectXPixelFormat = DirectXPixelFormat::B8G8R8A8UIntNormalized;
const FIRST_FRAME_WAIT: Duration = Duration::from_secs(2);

fn err(what: &'static str) -> impl Fn(windows::core::Error) -> String {
    move |e| format!("capture: {what}: {e}")
}

struct D3d {
    device: ID3D11Device,
    context: ID3D11DeviceContext,
    winrt: IDirect3DDevice,
}

impl D3d {
    fn new() -> Result<D3d, String> {
        let mut device: Option<ID3D11Device> = None;
        let mut context: Option<ID3D11DeviceContext> = None;
        // SAFETY: out pointers are valid for the call.
        unsafe {
            D3D11CreateDevice(
                None,
                D3D_DRIVER_TYPE_HARDWARE,
                HMODULE::default(),
                D3D11_CREATE_DEVICE_BGRA_SUPPORT,
                None,
                D3D11_SDK_VERSION,
                Some(&mut device),
                None,
                Some(&mut context),
            )
        }
        .map_err(err("D3D11 device"))?;
        let device = device.ok_or("capture: no D3D11 device")?;
        let context = context.ok_or("capture: no D3D11 context")?;
        // The frame pools are free-threaded: Windows uses this device from its
        // capture thread while ours copies and maps on the immediate context.
        // The immediate context is not thread-safe on its own.
        let guard: ID3D11Multithread = context.cast().map_err(err("D3D11 multithread"))?;
        // SAFETY: a valid context; the call only sets a flag.
        let _ = unsafe { guard.SetMultithreadProtected(true) };
        let dxgi: IDXGIDevice = device.cast().map_err(err("DXGI device"))?;
        // SAFETY: a valid DXGI device.
        let winrt: IDirect3DDevice = unsafe { CreateDirect3D11DeviceFromDXGIDevice(&dxgi) }
            .and_then(|i| i.cast())
            .map_err(err("WinRT device"))?;
        Ok(D3d { device, context, winrt })
    }

    fn read(&self, texture: &ID3D11Texture2D, size: SizeInt32) -> Result<Bgra, String> {
        let mut desc = D3D11_TEXTURE2D_DESC::default();
        // SAFETY: valid out pointer; the staging texture is created, copied,
        // mapped and unmapped on this thread, and read only while mapped.
        unsafe {
            texture.GetDesc(&mut desc);
            desc.Usage = D3D11_USAGE_STAGING;
            desc.BindFlags = 0;
            desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ.0 as u32;
            desc.MiscFlags = 0;
            let mut staging: Option<ID3D11Texture2D> = None;
            self.device
                .CreateTexture2D(&desc, None, Some(&mut staging))
                .map_err(err("staging texture"))?;
            let staging = staging.ok_or("capture: no staging texture")?;
            self.context.CopyResource(&staging, texture);
            let mut mapped = D3D11_MAPPED_SUBRESOURCE::default();
            self.context
                .Map(&staging, 0, D3D11_MAP_READ, 0, Some(&mut mapped))
                .map_err(err("map"))?;
            let w = (size.Width.max(1) as u32).min(desc.Width);
            let h = (size.Height.max(1) as u32).min(desc.Height);
            let pitch = mapped.RowPitch as usize;
            let row = w as usize * 4;
            // D3D11 guarantees `pitch` bytes per row except the last, which
            // may end right after its pixels: never claim more than that.
            let img = if mapped.pData.is_null() || h == 0 || row == 0 || pitch < row {
                Err("capture: short texture readback".into())
            } else {
                let len = pitch * (h as usize - 1) + row;
                let bytes = std::slice::from_raw_parts(mapped.pData as *const u8, len);
                Bgra::from_rows(w, h, pitch, bytes)
            };
            self.context.Unmap(&staging, 0);
            img
        }
    }
}

/// One open capture: an item (monitor or window), its frame pool and session,
/// and the last frame (Windows only sends a frame when something changed).
struct Stream {
    pool: Direct3D11CaptureFramePool,
    session: GraphicsCaptureSession,
    size: SizeInt32,
    last: Option<Bgra>,
}

/// Windows only drops the capture border after the app asked for borderless
/// capture once (granted to desktop apps without a prompt on Windows 11).
fn borderless_access() {
    use windows::Graphics::Capture::{GraphicsCaptureAccess, GraphicsCaptureAccessKind};
    static ASKED: std::sync::OnceLock<()> = std::sync::OnceLock::new();
    ASKED.get_or_init(|| {
        match GraphicsCaptureAccess::RequestAccessAsync(GraphicsCaptureAccessKind::Borderless).and_then(|op| op.join()) {
            Ok(status) => eprintln!("echo: borderless capture access: {status:?}"),
            Err(e) => eprintln!("echo: borderless capture access failed: {e}"),
        }
    });
}

impl Stream {
    fn open(d3d: &D3d, item: GraphicsCaptureItem) -> Result<Stream, String> {
        let size = item.Size().map_err(err("item size"))?;
        let pool =
            Direct3D11CaptureFramePool::CreateFreeThreaded(&d3d.winrt, FORMAT, 2, size).map_err(err("frame pool"))?;
        let session = pool.CreateCaptureSession(&item).map_err(err("session"))?;
        // Echo: no colored capture border around the screen. Echo's own arrow
        // and label already show when it is working, and the border stayed on
        // the whole time a session was open. Windows 11 allows this for desktop
        // apps; older builds refuse it and keep the border (harmless).
        borderless_access();
        if let Err(e) = session.SetIsBorderRequired(false) {
            eprintln!("echo: capture border could not be turned off: {e}");
        }
        session.StartCapture().map_err(err("start"))?;
        Ok(Stream {
            pool,
            session,
            size,
            last: None,
        })
    }

    /// The newest frame: drain what Windows queued, keep the last, read it
    /// back. Waits for the first frame; later, an unchanged screen reuses the
    /// previous one.
    fn latest(&mut self, d3d: &D3d) -> Result<&Bgra, String> {
        let deadline = Instant::now()
            + if self.last.is_none() {
                FIRST_FRAME_WAIT
            } else {
                Duration::ZERO
            };
        loop {
            let mut newest = None;
            while let Ok(f) = self.pool.TryGetNextFrame() {
                if let Some(old) = newest.replace(f) {
                    let _ = old.Close();
                }
            }
            if let Some(f) = newest {
                let content = f.ContentSize().map_err(err("content size"))?;
                if !frame::has_pixels(content.Width, content.Height) {
                    // A minimized or mid-resize window sends an empty frame:
                    // skip it (Recreate would fail with E_INVALIDARG) and keep
                    // the last frame, as for an unchanged screen.
                    let _ = f.Close();
                } else {
                    let surface = f.Surface().map_err(err("surface"))?;
                    let access: IDirect3DDxgiInterfaceAccess = surface.cast().map_err(err("surface access"))?;
                    // SAFETY: the surface wraps a D3D11 texture on our device.
                    let texture: ID3D11Texture2D = unsafe { access.GetInterface() }.map_err(err("texture"))?;
                    let img = d3d.read(&texture, content);
                    let _ = f.Close();
                    if content.Width != self.size.Width || content.Height != self.size.Height {
                        // The window or monitor changed size: new buffers for the next frames.
                        self.pool
                            .Recreate(&d3d.winrt, FORMAT, 2, content)
                            .map_err(err("recreate"))?;
                        self.size = content;
                    }
                    self.last = Some(img?);
                }
            }
            if self.last.is_some() || Instant::now() >= deadline {
                break;
            }
            std::thread::sleep(Duration::from_millis(10));
        }
        self.last
            .as_ref()
            .ok_or_else(|| "capture: Windows.Graphics.Capture sent no frame".into())
    }
}

impl Drop for Stream {
    fn drop(&mut self) {
        let _ = self.session.Close();
        let _ = self.pool.Close();
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
struct Monitor {
    handle: HMONITOR,
    /// `[left, top, right, bottom]`, physical pixels.
    rect: [i32; 4],
}

unsafe extern "system" fn collect_monitor(m: HMONITOR, _: HDC, _: *mut RECT, lparam: LPARAM) -> BOOL {
    // SAFETY: lparam is the &mut Vec<(HMONITOR, bool, RECT)> passed below.
    let out = unsafe { &mut *(lparam.0 as *mut Vec<(HMONITOR, bool, RECT)>) };
    let mut info = MONITORINFO {
        cbSize: size_of::<MONITORINFO>() as u32,
        ..Default::default()
    };
    // SAFETY: valid monitor handle from the enumeration and a sized struct.
    if unsafe { GetMonitorInfoW(m, &mut info) }.as_bool() {
        out.push((m, info.dwFlags & MONITORINFOF_PRIMARY != 0, info.rcMonitor));
    }
    BOOL(1)
}

/// Monitors, the primary first: display 1 is the primary monitor.
fn monitors() -> Vec<Monitor> {
    let mut found: Vec<(HMONITOR, bool, RECT)> = Vec::new();
    // SAFETY: the callback only pushes into `found`, which outlives the call.
    let _ = unsafe { EnumDisplayMonitors(None, None, Some(collect_monitor), LPARAM(&mut found as *mut _ as isize)) };
    found.sort_by_key(|(_, primary, r)| (!primary, r.left, r.top));
    found
        .into_iter()
        .map(|(handle, _, r)| Monitor {
            handle,
            rect: [r.left, r.top, r.right, r.bottom],
        })
        .collect()
}

/// Echo: an unchanged screen still sends one frame this often (macOS heartbeat).
const HEARTBEAT: std::time::Duration = std::time::Duration::from_secs(1);

/// Echo: what a frame shows: display, region (rounded), Private or not.
type Area = (u32, [i64; 4], bool);

struct Retained {
    pixels: Bgra,
    frame: [u32; 2],
    monitor: Monitor,
    sent: Option<(u32, Vec<WindowInfo>)>,
}

impl Retained {
    fn region(&self, seq: u32, monitor: Monitor, windows: &[WindowInfo], rect: [u32; 4]) -> Option<([u32; 4], Bgra)> {
        let (saved, geometry) = self.sent.as_ref()?;
        if *saved != seq || monitor != self.monitor || windows != geometry {
            return None;
        }
        let size = [self.pixels.width, self.pixels.height];
        let rect = frame::native_rect(rect, self.frame, size)?;
        let part = frame::crop(&self.pixels, [0., 0.], rect.map(f64::from)).ok()?;
        Some((rect, part))
    }
}

pub struct WinCapture {
    retained: HashMap<u32, Retained>,
    d3d: D3d,
    jpeg: Jpeg,
    monitors: Vec<Monitor>,
    /// Open streams: monitors keyed by -(display id), windows by HWND.
    streams: HashMap<isize, Stream>,
    /// Private mode: the bound app instance. None: full screen only.
    target: Option<TargetBinding>,
    /// Echo: the last frame sent and the area it showed (display, region,
    /// private), to report what changed (frame.meta changed_rect).
    last: Option<(Area, Bgra)>,
    /// Echo: when a frame was last encoded (the 1 s heartbeat).
    last_encoded: Option<std::time::Instant>,
    /// Echo: reads the words in a picture. None: not on this Windows.
    reader: Option<Reader>,
}

impl WinCapture {
    pub fn new(target: Option<TargetBinding>) -> Result<WinCapture, String> {
        let mut session = 0u32;
        // SAFETY: a plain out-parameter call on this process's own id.
        let session = unsafe { ProcessIdToSessionId(GetCurrentProcessId(), &mut session) }
            .ok()
            .map(|_| session);
        let supported =
            GraphicsCaptureSession::IsSupported().map_err(|e| format!("{} ({:#010x})", e.message(), e.code().0));
        if let Some(why) = frame::capture_unavailable(session, supported) {
            return Err(why);
        }
        let monitors = monitors();
        if monitors.is_empty() {
            return Err("capture: no monitor".into());
        }
        Ok(WinCapture {
            d3d: D3d::new()?,
            jpeg: Jpeg::new()?,
            monitors,
            streams: HashMap::new(),
            target,
            retained: HashMap::new(),
            last: None,
            last_encoded: None,
            reader: Reader::new(),
        })
    }

    fn interop() -> Result<IGraphicsCaptureItemInterop, String> {
        windows::core::factory::<GraphicsCaptureItem, IGraphicsCaptureItemInterop>().map_err(err("interop"))
    }

    /// Re-enumerate monitors and drop streams whose layout moved (#748).
    /// The session calls this at the top of every capture cycle, so
    /// bounds, the display list and the frame crop can never disagree
    /// with live window/input coordinates. Cheap (EnumDisplayMonitors
    /// only); a failed enumeration keeps the last known layout.
    fn refresh_layout(&mut self) {
        let fresh = monitors();
        if fresh.is_empty() {
            return;
        }
        let old_pairs: Vec<(isize, [i32; 4])> = self.monitors.iter().map(|m| (m.handle.0 as isize, m.rect)).collect();
        let new_pairs: Vec<(isize, [i32; 4])> = fresh.iter().map(|m| (m.handle.0 as isize, m.rect)).collect();
        for key in winlist::stale_monitor_keys(&old_pairs, &new_pairs) {
            self.streams.remove(&key);
            self.retained.remove(&((-key) as u32));
        }
        self.monitors = fresh;
    }

    fn monitor_stream(&mut self, display: u32) -> Result<(&Bgra, [i32; 4]), String> {
        self.refresh_layout();
        let m = *self
            .monitors
            .get(display.wrapping_sub(1) as usize)
            .ok_or("capture: unknown display")?;
        let key = -(display as isize);
        if !self.streams.contains_key(&key) {
            // SAFETY: a monitor handle from EnumDisplayMonitors.
            let item: GraphicsCaptureItem =
                unsafe { Self::interop()?.CreateForMonitor(m.handle) }.map_err(err("monitor item"))?;
            self.streams.insert(key, Stream::open(&self.d3d, item)?);
        }
        let d3d = &self.d3d;
        let img = self.streams.get_mut(&key).unwrap().latest(d3d)?;
        Ok((img, m.rect))
    }

    fn window_image(&mut self, hwnd: isize) -> Result<&Bgra, String> {
        if !self.streams.contains_key(&hwnd) {
            // SAFETY: a top-level window handle of the bound target, checked by the caller.
            let item: GraphicsCaptureItem =
                unsafe { Self::interop()?.CreateForWindow(probe::hwnd(hwnd)) }.map_err(err("window item"))?;
            self.streams.insert(hwnd, Stream::open(&self.d3d, item)?);
        }
        let d3d = &self.d3d;
        self.streams.get_mut(&hwnd).unwrap().latest(d3d)
    }

    fn encode(&mut self, img: Bgra, owner: Option<TargetBinding>, area: (u32, [f64; 4])) -> Result<Frame, String> {
        // Echo: the longer edge at MAX_WIDTH (macOS maxEdge), upstream's fit.
        let native = img;
        let img = frame::fit_ref(&native, frame::MAX_WIDTH);
        let r = area.1;
        let key = (
            area.0,
            [r[0], r[1], r[2], r[3]].map(|v| v.round() as i64),
            owner.is_some(),
        );
        let (changed_rect, changed_pixels) = match &self.last {
            Some((k, prev)) if *k == key => match frame::changed_stats(prev, &img, 12) {
                Some((rect, px)) => (Some(rect), Some(px)),
                None => (None, None),
            },
            _ => (None, None),
        };
        // Echo: an unchanged picture is not encoded again until the 1 s
        // heartbeat (macOS: changes go at once, else one frame a second);
        // an empty jpeg tells the session there is nothing to send.
        let heartbeat = self.last_encoded.is_none_or(|t| t.elapsed() >= HEARTBEAT);
        let jpeg = if changed_rect.as_ref().is_some_and(|r| r.is_empty()) && !heartbeat {
            Vec::new()
        } else {
            self.last_encoded = Some(std::time::Instant::now());
            let jpeg = self.jpeg.encode(&img, false)?;
            self.retained.insert(
                area.0,
                Retained {
                    pixels: native,
                    frame: [img.width, img.height],
                    monitor: self.monitors[area.0 as usize - 1],
                    sent: None,
                },
            );
            jpeg
        };
        let out = Frame {
            jpeg,
            width: img.width,
            height: img.height,
            owner,
            changed_rect,
            changed_pixels,
        };
        self.last = Some((key, img));
        Ok(out)
    }
}

fn intersect(a: [f64; 4], b: [f64; 4]) -> Option<[f64; 4]> {
    let x1 = a[0].max(b[0]);
    let y1 = a[1].max(b[1]);
    let x2 = (a[0] + a[2]).min(b[0] + b[2]);
    let y2 = (a[1] + a[3]).min(b[1] + b[3]);
    (x2 > x1 && y2 > y1).then_some([x1, y1, x2 - x1, y2 - y1])
}

impl Capture for WinCapture {
    fn refresh(&mut self) {
        self.refresh_layout();
    }

    fn displays(&self) -> Vec<DisplayInfo> {
        // Per-monitor DPI aware: points are physical pixels on Windows.
        self.monitors
            .iter()
            .enumerate()
            .map(|(i, m)| DisplayInfo {
                id: i as u32 + 1,
                width_pt: (m.rect[2] - m.rect[0]) as f64,
                height_pt: (m.rect[3] - m.rect[1]) as f64,
                scale: 1.0,
                origin: [m.rect[0] as f64, m.rect[1] as f64],
            })
            .collect()
    }

    fn display_bounds(&self, display: u32) -> Option<[f64; 4]> {
        // Layout is refreshed by the session (refresh()) before this read
        // each capture cycle; never the startup layout (#748).
        let m = self.monitors.get(display.checked_sub(1)? as usize)?;
        Some([
            m.rect[0] as f64,
            m.rect[1] as f64,
            (m.rect[2] - m.rect[0]) as f64,
            (m.rect[3] - m.rect[1]) as f64,
        ])
    }

    fn windows(&self) -> Vec<WindowInfo> {
        probe::windows().into_iter().map(|(_, w)| w).collect()
    }

    fn window_stamp(&self) -> Option<String> {
        Some(probe::window_stamp(self.target).unwrap_or_default())
    }

    fn supports_front(&self) -> bool {
        self.target.is_none()
    }

    fn bring_front(&mut self, stamp: &str) -> Result<(), String> {
        super::open::bring_window(stamp)
    }

    fn open_windows(&self) -> Vec<OpenWindow> {
        if self.target.is_some() { Vec::new() } else { probe::open_windows() }
    }

    fn front_rect(&self) -> Option<[f64; 4]> {
        probe::front_rect()
    }

    fn supports_crop(&self) -> bool {
        true
    }

    fn sent(&mut self, display: u32, seq: u32, windows: &[WindowInfo]) {
        if let Some(image) = self.retained.get_mut(&display) {
            image.sent = Some((seq, windows.to_vec()));
        }
    }

    fn crop(&self, display: u32, seq: u32, rect: [u32; 4]) -> Option<NativeCrop> {
        let image = self.retained.get(&display)?;
        let monitor = *monitors().get(display.checked_sub(1)? as usize)?;
        let (rect, part) = image.region(seq, monitor, &self.windows(), rect)?;
        let size = [image.pixels.width, image.pixels.height];
        let jpeg = self.jpeg.encode(&part, true).ok()?;
        Some(NativeCrop { jpeg, rect, size })
    }

    fn supports_text(&self) -> bool {
        self.reader.is_some()
    }

    fn read_text(&mut self, display: u32, seq: u32, rect: [u32; 4]) -> Option<std::sync::mpsc::Receiver<ReadLines>> {
        let image = self.retained.get(&display)?;
        let monitor = *monitors().get(display.checked_sub(1)? as usize)?;
        let (rect, part) = image.region(seq, monitor, &self.windows(), rect)?;
        let scale = [
            image.frame[0] as f64 / image.pixels.width as f64,
            image.frame[1] as f64 / image.pixels.height as f64,
        ];
        self.reader.as_ref()?.start(ocr::Job {
            part,
            larger: ocr::wants_larger(monitor.handle),
            at: [rect[0] as f64 * scale[0], rect[1] as f64 * scale[1]],
            scale,
        })
    }

    fn force_next(&mut self) {
        self.last_encoded = None;
    }

    fn pause(&mut self) {
        self.streams.clear();
        self.retained.clear();
        self.last_encoded = None;
    }

    fn grab(&mut self, display: u32, plan: &CapturePlan) -> Result<Frame, String> {
        let Some(keep) = &plan.keep else {
            // Full screen: the monitor, cropped to the plan's region.
            let (img, rect) = self.monitor_stream(display)?;
            let mut img = frame::crop(img, [rect[0] as f64, rect[1] as f64], plan.region)?;
            let mut hide = plan.hidden_after_grab(probe::password_manager_windows);
            hide.extend(crate::unhidden::rects()); // Echo's own cards, where Windows does not keep them out
            black_out(&mut img.data, img.width, img.height, 4, plan.region, &hide);
            return self.encode(img, None, (display, plan.region));
        };
        // Private mode: only the bound instance's own windows, each from its
        // own capture item. Anything missing fails closed.
        let target = self.target.ok_or("capture: Private mode without a bound target")?;
        let windows = probe::windows();
        let order = winlist::paint_order(&windows, target);
        let mut wanted: Vec<(isize, [f64; 4], [f64; 4])> = Vec::new();
        for (hwnd, rect) in order {
            // The app the window belongs to (a Store app frame: the app, not the frame host).
            let (pid, _) = probe::owner_of(probe::hwnd(hwnd));
            if pid != target.pid || probe::start_time(pid) != Some(target.start_time) {
                return Err("capture: a window changed owner".into());
            }
            for k in keep {
                if let Some(part) = intersect(rect, *k) {
                    wanted.push((hwnd, rect, part));
                }
            }
        }
        if wanted.is_empty() {
            return Err("capture: no window of the target app on screen".into());
        }
        // Close streams of windows that are gone; the monitor streams stay.
        let live: Vec<isize> = wanted.iter().map(|(h, _, _)| *h).collect();
        self.streams.retain(|k, _| *k < 0 || live.contains(k));
        let mut images: Vec<(Bgra, [f64; 4], [f64; 4])> = Vec::new();
        for (hwnd, rect, part) in wanted {
            let img = self.window_image(hwnd)?.clone();
            // Checked again after the read: a Store frame can be handed to
            // another app between the check above and the capture. Its pixels
            // are dropped, never composited.
            let (pid, _) = probe::owner_of(probe::hwnd(hwnd));
            if pid != target.pid || probe::start_time(pid) != Some(target.start_time) {
                self.streams.remove(&hwnd);
                continue;
            }
            images.push((img, rect, part));
        }
        if images.is_empty() {
            return Err("capture: no window of the target app on screen".into());
        }
        let layers: Vec<Layer> = images
            .iter()
            .map(|(image, rect, part)| Layer {
                image,
                origin: [rect[0], rect[1]],
                keep: *part,
            })
            .collect();
        let mut img = frame::composite(plan.region, &layers);
        let hide = plan.hidden_after_grab(probe::password_manager_windows);
        black_out(&mut img.data, img.width, img.height, 4, plan.region, &hide);
        self.encode(img, Some(target), (display, plan.region))
    }

    fn password_manager_windows(&self) -> Vec<[f64; 4]> {
        probe::password_manager_windows()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn native_pixels_require_the_sent_sequence_layout_and_owner() {
        let mut monitor = Monitor {
            handle: HMONITOR::default(),
            rect: [-30, -10, 0, 10],
        };
        let mut windows = vec![WindowInfo {
            owner: TargetBinding { pid: 3, start_time: 12 },
            rect: [-30., -10., 20., 15.],
            on_screen: true,
        }];
        let mut image = Retained {
            pixels: Bgra::black(30, 20),
            frame: [15, 10],
            monitor,
            sent: None,
        };
        let rect = [3, 5, 6, 4];
        assert!(image.region(8, monitor, &windows, rect).is_none());
        image.sent = Some((8, windows.clone()));
        let (bounds, pixels) = image.region(8, monitor, &windows, rect).unwrap();
        assert_eq!(bounds, [6, 10, 12, 8]);
        assert_eq!(pixels, Bgra::black(12, 8));
        assert!(image.region(7, monitor, &windows, rect).is_none());
        windows[0].rect[0] += 1.;
        assert!(image.region(8, monitor, &windows, rect).is_none());
        windows[0].rect[0] -= 1.;
        windows[0].owner.start_time += 1;
        assert!(image.region(8, monitor, &windows, rect).is_none());
        windows[0].owner.start_time -= 1;
        monitor.rect[0] -= 1;
        assert!(image.region(8, monitor, &windows, rect).is_none());
    }
}
