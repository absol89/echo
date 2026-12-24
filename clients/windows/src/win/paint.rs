//! Echo: smooth, see-through drawing for the companion, the Allow / Deny
//! pill, and the Echo bar, in Echo's glossy peach-pink-purple palette.
//! Direct2D draws into a 32-bit premultiplied bitmap that a layered window
//! shows with per-pixel alpha (UpdateLayeredWindow).
//!
//! Units are physical pixels; callers scale by [`scale`].

use windows::Win32::Foundation::{COLORREF, HWND, POINT, RECT, SIZE};
use windows::Win32::Graphics::Direct2D::Common::{
    D2D_RECT_F, D2D_SIZE_F, D2D1_ALPHA_MODE_PREMULTIPLIED, D2D1_BEZIER_SEGMENT, D2D1_COLOR_F, D2D1_FIGURE_BEGIN_FILLED,
    D2D1_FIGURE_BEGIN_HOLLOW, D2D1_FIGURE_END_CLOSED, D2D1_FIGURE_END_OPEN, D2D1_GRADIENT_STOP, D2D1_PIXEL_FORMAT,
};
use windows::Win32::Graphics::Direct2D::{
    D2D1_ANTIALIAS_MODE_PER_PRIMITIVE, D2D1_ARC_SEGMENT, D2D1_ARC_SIZE_LARGE, D2D1_ARC_SIZE_SMALL,
    D2D1_CAP_STYLE_ROUND, D2D1_DASH_STYLE_SOLID, D2D1_DRAW_TEXT_OPTIONS_NONE, D2D1_ELLIPSE, D2D1_EXTEND_MODE_CLAMP,
    D2D1_FACTORY_TYPE_SINGLE_THREADED, D2D1_FEATURE_LEVEL_DEFAULT, D2D1_GAMMA_2_2, D2D1_LINE_JOIN_ROUND,
    D2D1_LINEAR_GRADIENT_BRUSH_PROPERTIES, D2D1_RADIAL_GRADIENT_BRUSH_PROPERTIES, D2D1_RENDER_TARGET_PROPERTIES,
    D2D1_RENDER_TARGET_TYPE_DEFAULT, D2D1_RENDER_TARGET_TYPE_SOFTWARE, D2D1_RENDER_TARGET_USAGE_NONE,
    D2D1_ROUNDED_RECT, D2D1_STROKE_STYLE_PROPERTIES, D2D1_SWEEP_DIRECTION_CLOCKWISE,
    D2D1_TEXT_ANTIALIAS_MODE_GRAYSCALE, D2D1CreateFactory, ID2D1Brush, ID2D1DCRenderTarget, ID2D1Factory,
    ID2D1GeometrySink, ID2D1PathGeometry, ID2D1StrokeStyle,
};
use windows::Win32::Graphics::DirectWrite::{
    DWRITE_FACTORY_TYPE_SHARED, DWRITE_FONT_STRETCH_NORMAL, DWRITE_FONT_STYLE_NORMAL, DWRITE_FONT_WEIGHT,
    DWRITE_TEXT_METRICS, DWRITE_TRIMMING, DWRITE_TRIMMING_GRANULARITY_CHARACTER, DWRITE_WORD_WRAPPING_NO_WRAP,
    DWRITE_WORD_WRAPPING_WRAP, DWriteCreateFactory, IDWriteFactory, IDWriteTextLayout,
};
use windows::Win32::Graphics::Dxgi::Common::DXGI_FORMAT_B8G8R8A8_UNORM;
use windows::Win32::Graphics::Gdi::{
    AC_SRC_ALPHA, AC_SRC_OVER, BI_RGB, BITMAPINFO, BITMAPINFOHEADER, BLENDFUNCTION, CreateCompatibleDC,
    CreateDIBSection, DIB_RGB_COLORS, DeleteDC, DeleteObject, HBITMAP, HDC, HGDIOBJ, SelectObject,
};
use windows::Win32::System::Registry::{HKEY_CURRENT_USER, RRF_RT_REG_DWORD, RegGetValueW};
use windows::Win32::UI::HiDpi::GetDpiForSystem;
use windows::Win32::UI::WindowsAndMessaging::{ULW_ALPHA, UpdateLayeredWindow};
use windows::core::{HSTRING, w};
use windows_numerics::{Matrix3x2, Vector2};

/// A straight-alpha colour, 0..1.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Rgba(pub f32, pub f32, pub f32, pub f32);

impl Rgba {
    pub fn hex(rgb: u32, a: f32) -> Rgba {
        let c = |s: u32| ((rgb >> s) & 0xff) as f32 / 255.0;
        Rgba(c(16), c(8), c(0), a)
    }
    pub fn alpha(self, a: f32) -> Rgba {
        Rgba(self.0, self.1, self.2, self.3 * a)
    }
    pub fn mix(self, other: Rgba, t: f32) -> Rgba {
        let t = t.clamp(0.0, 1.0);
        Rgba(
            self.0 + (other.0 - self.0) * t,
            self.1 + (other.1 - self.1) * t,
            self.2 + (other.2 - self.2) * t,
            self.3 + (other.3 - self.3) * t,
        )
    }
    fn d2d(self) -> D2D1_COLOR_F {
        D2D1_COLOR_F {
            r: self.0,
            g: self.1,
            b: self.2,
            a: self.3,
        }
    }
}

/// Echo's brand palette, derived from the glossy peach -> pink -> lilac cloud
/// logo, tuned for Windows light and dark modes.
#[derive(Debug, Clone, Copy)]
pub struct Palette {
    pub canopy: Rgba,
    pub canopy_hi: Rgba,
    pub canopy_deep: Rgba,
    pub sky: Rgba,
    pub hold: Rgba,
    pub hold_deep: Rgba,
    pub cutaway: Rgba,
    pub landed: Rgba,
    pub ink: Rgba,
    pub ink2: Rgba,
    pub hairline: Rgba,
    pub hairline_strong: Rgba,
    pub surface: Rgba,
    pub dark: bool,
}

impl Palette {
    pub fn new(dark: bool) -> Palette {
        let d = |light: u32, dark_rgb: u32| Rgba::hex(if dark { dark_rgb } else { light }, 1.0);
        Palette {
            // Logo gradient: peach/apricot (canopy_hi) -> Echo pink (canopy) -> lilac/purple (canopy_deep).
            canopy: d(0xEB6EA3, 0xF37FB1),
            canopy_hi: d(0xFFB088, 0xFFBC96),
            canopy_deep: d(0x9D6BE0, 0xB482EB),
            // Harmonized orchid-lilac accent for shimmer and text selection.
            sky: d(0xB672E4, 0xCB92F5),
            // Warm apricot-amber for waiting / paused / countdown rings.
            hold: d(0xEFA124, 0xFFB840),
            hold_deep: d(0xC77A12, 0xE0921B),
            // Vivid crimson red-pink so Stop / danger stays unmistakable next to the pink-purple brand.
            cutaway: d(0xDE2448, 0xF23E60),
            // Clean emerald-mint for Done / verified.
            landed: d(0x1FA971, 0x38C98B),
            ink: d(0x15171C, 0xF3F4F7),
            ink2: d(0x5A606C, 0xA4A9B5),
            hairline: if dark {
                Rgba::hex(0xFFFFFF, 0.10)
            } else {
                Rgba::hex(0x15171C, 0.10)
            },
            hairline_strong: if dark {
                Rgba::hex(0xFFFFFF, 0.16)
            } else {
                Rgba::hex(0x15171C, 0.16)
            },
            surface: if dark {
                Rgba::hex(0x1E2028, 0.96)
            } else {
                Rgba::hex(0xFFFFFF, 0.96)
            },
            dark,
        }
    }

    /// Rich pink -> purple gradient stops for primary white-label pills (Allow, Done),
    /// keeping strong text contrast in every interaction state.
    pub fn primary_button_stops(&self, hover: bool, pressed: bool) -> [(f32, Rgba); 2] {
        let (a, b) = if pressed {
            if self.dark {
                (0xCA4C88, 0x8452C9)
            } else {
                (0xC24480, 0x7B4AC0)
            }
        } else if hover {
            if self.dark {
                (0xF070AA, 0xAC7CEB)
            } else {
                (0xE864A0, 0xA270E2)
            }
        } else if self.dark {
            (0xE4609E, 0x9C6CE0)
        } else {
            (0xDC5694, 0x905ED6)
        };
        [(0.0, Rgba::hex(a, 1.0)), (1.0, Rgba::hex(b, 1.0))]
    }

    /// Light or dark, as the user set apps in Windows (light if unknown).
    pub fn current() -> Palette {
        let mut value = 1u32;
        let mut size = std::mem::size_of::<u32>() as u32;
        // SAFETY: reads one DWORD into a local.
        let ok = unsafe {
            RegGetValueW(
                HKEY_CURRENT_USER,
                w!("Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize"),
                w!("AppsUseLightTheme"),
                RRF_RT_REG_DWORD,
                None,
                Some(&mut value as *mut u32 as *mut _),
                Some(&mut size),
            )
        }
        .is_ok();
        Palette::new(ok && value == 0)
    }
}

/// Physical pixels per logical pixel.
pub fn scale() -> f32 {
    // SAFETY: plain query.
    unsafe { GetDpiForSystem() }.max(96) as f32 / 96.0
}

fn err(what: &str) -> impl Fn(windows::core::Error) -> String + '_ {
    move |e| format!("paint: {what} ({e})")
}

thread_local! {
    static WRITE: std::cell::OnceCell<Option<IDWriteFactory>> = const { std::cell::OnceCell::new() };
}

fn write_factory() -> Result<IDWriteFactory, String> {
    WRITE.with(|f| {
        f.get_or_init(|| {
            // SAFETY: creates the shared DirectWrite factory.
            unsafe { DWriteCreateFactory::<IDWriteFactory>(DWRITE_FACTORY_TYPE_SHARED) }.ok()
        })
        .clone()
        .ok_or_else(|| "paint: no DirectWrite".to_string())
    })
}

/// One line (or wrapped lines) of text, laid out for drawing.
pub struct Text {
    layout: IDWriteTextLayout,
    pub width: f32,
    pub height: f32,
}

/// Lay out `s` in Segoe UI: one line cut with "…" at `max_w`, or wrapped.
pub fn text(s: &str, size: f32, weight: i32, max_w: f32, wrap: bool) -> Result<Text, String> {
    let dw = write_factory()?;
    // SAFETY: DirectWrite calls on objects this function owns.
    unsafe {
        let format = dw
            .CreateTextFormat(
                &HSTRING::from("Segoe UI Variable Text"),
                None,
                DWRITE_FONT_WEIGHT(weight),
                DWRITE_FONT_STYLE_NORMAL,
                DWRITE_FONT_STRETCH_NORMAL,
                size,
                w!("en-us"),
            )
            .map_err(err("text format"))?;
        if wrap {
            let _ = format.SetWordWrapping(DWRITE_WORD_WRAPPING_WRAP);
        } else {
            let _ = format.SetWordWrapping(DWRITE_WORD_WRAPPING_NO_WRAP);
            if let Ok(sign) = dw.CreateEllipsisTrimmingSign(&format) {
                let trim = DWRITE_TRIMMING {
                    granularity: DWRITE_TRIMMING_GRANULARITY_CHARACTER,
                    delimiter: 0,
                    delimiterCount: 0,
                };
                let _ = format.SetTrimming(&trim, &sign);
            }
        }
        let wide: Vec<u16> = s.encode_utf16().collect();
        let layout = dw
            .CreateTextLayout(&wide, &format, max_w.max(1.0), 10_000.0)
            .map_err(err("text layout"))?;
        let mut m = DWRITE_TEXT_METRICS::default();
        layout.GetMetrics(&mut m).map_err(err("text metrics"))?;
        Ok(Text {
            layout,
            width: m.width.min(max_w),
            height: m.height,
        })
    }
}

/// Echo's text cards: any installed family, slanted or not, `align` 0 left,
/// 1 centre, 2 right. Wraps at `max_w`; as wide as its longest line.
pub fn styled(s: &str, size: f32, weight: i32, max_w: f32, family: &str, italic: bool, align: u8) -> Result<Text, String> {
    use windows::Win32::Graphics::DirectWrite::{
        DWRITE_FONT_STYLE_ITALIC, DWRITE_TEXT_ALIGNMENT_CENTER, DWRITE_TEXT_ALIGNMENT_TRAILING,
    };
    let dw = write_factory()?;
    // SAFETY: DirectWrite calls on objects this function owns.
    unsafe {
        let format = dw
            .CreateTextFormat(
                &HSTRING::from(family),
                None,
                DWRITE_FONT_WEIGHT(weight),
                if italic { DWRITE_FONT_STYLE_ITALIC } else { DWRITE_FONT_STYLE_NORMAL },
                DWRITE_FONT_STRETCH_NORMAL,
                size,
                w!("en-us"),
            )
            .map_err(err("text format"))?;
        let _ = format.SetWordWrapping(DWRITE_WORD_WRAPPING_WRAP);
        let wide: Vec<u16> = s.encode_utf16().collect();
        let layout = dw
            .CreateTextLayout(&wide, &format, max_w.max(1.0), 10_000.0)
            .map_err(err("text layout"))?;
        let mut m = DWRITE_TEXT_METRICS::default();
        layout.GetMetrics(&mut m).map_err(err("text metrics"))?;
        if align > 0 {
            let _ = layout.SetMaxWidth(m.width.ceil() + 1.0);
            let _ = layout.SetTextAlignment(if align == 1 { DWRITE_TEXT_ALIGNMENT_CENTER } else { DWRITE_TEXT_ALIGNMENT_TRAILING });
        }
        Ok(Text { layout, width: m.width.min(max_w), height: m.height })
    }
}

impl Text {
    /// Echo's text cards: for each UTF-16 unit, where it ends: (x, line top, line height).
    pub fn ends(&self, n: u32) -> Vec<(f32, f32, f32)> {
        (0..n)
            .map(|i| {
                let (mut x, mut y) = (0.0f32, 0.0f32);
                let mut m = windows::Win32::Graphics::DirectWrite::DWRITE_HIT_TEST_METRICS::default();
                // SAFETY: a query on our own layout.
                let ok = unsafe { self.layout.HitTestTextPosition(i, true, &mut x, &mut y, &mut m) }.is_ok();
                if ok { (x, y, m.height) } else { (self.width, 0.0, self.height) }
            })
            .collect()
    }

    /// Echo (the bar's text box): x of the caret before UTF-16 index `pos`.
    pub fn caret_x(&self, pos: u32) -> f32 {
        let (mut x, mut y) = (0.0f32, 0.0f32);
        let mut m = windows::Win32::Graphics::DirectWrite::DWRITE_HIT_TEST_METRICS::default();
        // SAFETY: a query on our own layout.
        let ok = unsafe { self.layout.HitTestTextPosition(pos, false, &mut x, &mut y, &mut m) }.is_ok();
        if ok { x } else { self.width }
    }

    /// Echo: the UTF-16 index of the caret nearest to `x`.
    pub fn index_at(&self, x: f32) -> u32 {
        let (mut trailing, mut inside) = (windows::core::BOOL(0), windows::core::BOOL(0));
        let mut m = windows::Win32::Graphics::DirectWrite::DWRITE_HIT_TEST_METRICS::default();
        // SAFETY: a query on our own layout.
        let ok = unsafe { self.layout.HitTestPoint(x, 1.0, &mut trailing, &mut inside, &mut m) }.is_ok();
        if !ok {
            return 0;
        }
        m.textPosition + if trailing.as_bool() { m.length } else { 0 }
    }
}

pub fn v(x: f32, y: f32) -> Vector2 {
    Vector2 { X: x, Y: y }
}

/// A bitmap the size of a layered window, and the Direct2D target on it.
pub struct Surface {
    pub w: i32,
    pub h: i32,
    dc: HDC,
    bmp: HBITMAP,
    old: HGDIOBJ,
    bits: *mut core::ffi::c_void,
    rt: ID2D1DCRenderTarget,
    factory: ID2D1Factory,
    round: Option<ID2D1StrokeStyle>,
}

impl Surface {
    pub fn new(w: i32, h: i32) -> Result<Surface, String> {
        Self::make(w, h, false)
    }

    /// A surface Direct2D draws on the CPU: for small windows, as quick and
    /// without loading the graphics driver into the process.
    pub fn new_software(w: i32, h: i32) -> Result<Surface, String> {
        Self::make(w, h, true)
    }

    fn make(w: i32, h: i32, software: bool) -> Result<Surface, String> {
        // SAFETY: GDI and Direct2D objects this surface owns and frees in Drop.
        unsafe {
            let factory: ID2D1Factory =
                D2D1CreateFactory(D2D1_FACTORY_TYPE_SINGLE_THREADED, None).map_err(err("Direct2D"))?;
            let props = D2D1_RENDER_TARGET_PROPERTIES {
                r#type: if software {
                    D2D1_RENDER_TARGET_TYPE_SOFTWARE
                } else {
                    D2D1_RENDER_TARGET_TYPE_DEFAULT
                },
                pixelFormat: D2D1_PIXEL_FORMAT {
                    format: DXGI_FORMAT_B8G8R8A8_UNORM,
                    alphaMode: D2D1_ALPHA_MODE_PREMULTIPLIED,
                },
                dpiX: 96.0,
                dpiY: 96.0,
                usage: D2D1_RENDER_TARGET_USAGE_NONE,
                minLevel: D2D1_FEATURE_LEVEL_DEFAULT,
            };
            let rt = factory.CreateDCRenderTarget(&props).map_err(err("render target"))?;
            rt.SetAntialiasMode(D2D1_ANTIALIAS_MODE_PER_PRIMITIVE);
            rt.SetTextAntialiasMode(D2D1_TEXT_ANTIALIAS_MODE_GRAYSCALE);
            let round = factory
                .CreateStrokeStyle(
                    &D2D1_STROKE_STYLE_PROPERTIES {
                        startCap: D2D1_CAP_STYLE_ROUND,
                        endCap: D2D1_CAP_STYLE_ROUND,
                        dashCap: D2D1_CAP_STYLE_ROUND,
                        lineJoin: D2D1_LINE_JOIN_ROUND,
                        miterLimit: 10.0,
                        dashStyle: D2D1_DASH_STYLE_SOLID,
                        dashOffset: 0.0,
                    },
                    None,
                )
                .ok();
            let dc = CreateCompatibleDC(None);
            if dc.is_invalid() {
                return Err("paint: no memory DC".into());
            }
            let bmi = BITMAPINFO {
                bmiHeader: BITMAPINFOHEADER {
                    biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                    biWidth: w,
                    biHeight: -h,
                    biPlanes: 1,
                    biBitCount: 32,
                    biCompression: BI_RGB.0,
                    ..Default::default()
                },
                ..Default::default()
            };
            let mut bits = std::ptr::null_mut();
            let bmp = match CreateDIBSection(Some(dc), &bmi, DIB_RGB_COLORS, &mut bits, None, 0) {
                Ok(b) => b,
                Err(e) => {
                    let _ = DeleteDC(dc);
                    return Err(format!("paint: no bitmap ({e})"));
                }
            };
            let old = SelectObject(dc, bmp.into());
            let rect = RECT {
                left: 0,
                top: 0,
                right: w,
                bottom: h,
            };
            rt.BindDC(dc, &rect).map_err(err("bind"))?;
            Ok(Surface {
                w,
                h,
                dc,
                bmp,
                old,
                bits,
                rt,
                factory,
                round,
            })
        }
    }

    /// Clear to transparent and draw.
    pub fn draw(&mut self, f: impl FnOnce(&Pen) -> Result<(), String>) -> Result<(), String> {
        // SAFETY: a draw pass on our own target.
        unsafe {
            self.rt.BeginDraw();
            self.rt.SetTransform(&Matrix3x2::identity());
            self.rt.Clear(Some(&Rgba(0.0, 0.0, 0.0, 0.0).d2d()));
            let pen = Pen {
                rt: &self.rt,
                factory: &self.factory,
                round: self.round.as_ref(),
            };
            let drawn = f(&pen);
            let ended = self.rt.EndDraw(None, None).map_err(err("end draw"));
            drawn.and(ended)
        }
    }

    /// Show the bitmap as the window's pixels, its top-left at (x, y), at
    /// `opacity` (0..1) overall.
    pub fn present(&self, hwnd: HWND, x: i32, y: i32, opacity: f32) -> Result<(), String> {
        let blend = BLENDFUNCTION {
            BlendOp: AC_SRC_OVER as u8,
            BlendFlags: 0,
            SourceConstantAlpha: (opacity.clamp(0.0, 1.0) * 255.0).round() as u8,
            AlphaFormat: AC_SRC_ALPHA as u8,
        };
        // SAFETY: our window and our bitmap DC.
        unsafe {
            UpdateLayeredWindow(
                hwnd,
                None,
                Some(&POINT { x, y }),
                Some(&SIZE { cx: self.w, cy: self.h }),
                Some(self.dc),
                Some(&POINT { x: 0, y: 0 }),
                COLORREF(0),
                Some(&blend),
                ULW_ALPHA,
            )
        }
        .map_err(err("present"))
    }
}

impl Surface {
    /// The pixels as drawn: premultiplied BGRA, top row first (for tests).
    pub fn pixels(&self) -> Vec<u8> {
        let n = (self.w * self.h * 4) as usize;
        // SAFETY: the DIB section holds w * h 32-bit pixels while we live.
        unsafe { std::slice::from_raw_parts(self.bits as *const u8, n) }.to_vec()
    }

    /// Encode this surface as a 32-bit PNG using the Windows Imaging Component
    /// (no extra crates, purely offscreen).
    pub fn encode_png(&self) -> Result<Vec<u8>, String> {
        use windows::Win32::Foundation::HGLOBAL;
        use windows::Win32::Graphics::Imaging::{
            CLSID_WICImagingFactory, GUID_ContainerFormatPng, GUID_WICPixelFormat32bppBGRA, IWICBitmapFrameEncode,
            IWICImagingFactory, WICBitmapEncoderNoCache,
        };
        use windows::Win32::System::Com::StructuredStorage::CreateStreamOnHGlobal;
        use windows::Win32::System::Com::{
            CLSCTX_INPROC_SERVER, CoCreateInstance, STATFLAG_NONAME, STATSTG, STREAM_SEEK_SET,
        };
        use windows::core::GUID;

        let mut px = self.pixels();
        // Direct2D writes premultiplied BGRA; un-premultiply partially transparent pixels for PNG.
        for chunk in px.chunks_exact_mut(4) {
            let a = chunk[3];
            if a > 0 && a < 255 {
                let f = 255.0 / a as f32;
                chunk[0] = (chunk[0] as f32 * f).round().min(255.0) as u8;
                chunk[1] = (chunk[1] as f32 * f).round().min(255.0) as u8;
                chunk[2] = (chunk[2] as f32 * f).round().min(255.0) as u8;
            }
        }
        let w = u32::try_from(self.w).map_err(|_| "paint: negative width".to_string())?;
        let h = u32::try_from(self.h).map_err(|_| "paint: negative height".to_string())?;
        let stride = w * 4;
        // SAFETY: COM objects created and released inside this function; px lives across WritePixels.
        unsafe {
            let factory: IWICImagingFactory =
                CoCreateInstance(&CLSID_WICImagingFactory, None, CLSCTX_INPROC_SERVER).map_err(err("wic factory"))?;
            let stream = CreateStreamOnHGlobal(HGLOBAL::default(), true).map_err(err("png stream"))?;
            let encoder = factory
                .CreateEncoder(&GUID_ContainerFormatPng, std::ptr::null())
                .map_err(err("png encoder"))?;
            encoder
                .Initialize(&stream, WICBitmapEncoderNoCache)
                .map_err(err("png init"))?;
            let mut frame: Option<IWICBitmapFrameEncode> = None;
            encoder
                .CreateNewFrame(&mut frame, std::ptr::null_mut())
                .map_err(err("png frame"))?;
            let frame = frame.ok_or_else(|| "paint: no png frame".to_string())?;
            frame.Initialize(None).map_err(err("png frame init"))?;
            frame.SetSize(w, h).map_err(err("png size"))?;
            let mut format: GUID = GUID_WICPixelFormat32bppBGRA;
            frame.SetPixelFormat(&mut format).map_err(err("png format"))?;
            if format != GUID_WICPixelFormat32bppBGRA {
                return Err("paint: png encoder refused 32-bit BGRA".into());
            }
            frame.WritePixels(h, stride, &px).map_err(err("png pixels"))?;
            frame.Commit().map_err(err("png frame commit"))?;
            encoder.Commit().map_err(err("png commit"))?;

            let mut stat = STATSTG::default();
            stream.Stat(&mut stat, STATFLAG_NONAME).map_err(err("png stat"))?;
            let len = usize::try_from(stat.cbSize).map_err(|_| "paint: png too large".to_string())?;
            stream.Seek(0, STREAM_SEEK_SET, None).map_err(err("png seek"))?;
            let mut out = vec![0u8; len];
            let mut read = 0u32;
            stream
                .Read(out.as_mut_ptr().cast(), len as u32, Some(&mut read))
                .ok()
                .map_err(err("png read"))?;
            out.truncate(read as usize);
            if out.len() < 8 || &out[..8] != b"\x89PNG\r\n\x1a\n" {
                return Err("paint: encoder wrote no PNG".into());
            }
            Ok(out)
        }
    }
}

/// Write a surface to a 32-bit PNG (offscreen previews and tests).
pub fn save_png(s: &Surface, path: &std::path::Path) -> Result<(), String> {
    if let Some(parent) = path.parent()
        && !parent.as_os_str().is_empty()
    {
        std::fs::create_dir_all(parent).map_err(|e| format!("paint: mkdir ({e})"))?;
    }
    let bytes = s.encode_png()?;
    std::fs::write(path, bytes).map_err(|e| format!("paint: write png ({e})"))
}

impl Drop for Surface {
    fn drop(&mut self) {
        // SAFETY: frees what new() created.
        unsafe {
            SelectObject(self.dc, self.old);
            let _ = DeleteObject(self.bmp.into());
            let _ = DeleteDC(self.dc);
        }
    }
}

/// Drawing calls for one pass. Failures to make a brush skip that shape.
pub struct Pen<'a> {
    rt: &'a ID2D1DCRenderTarget,
    factory: &'a ID2D1Factory,
    round: Option<&'a ID2D1StrokeStyle>,
}

impl Pen<'_> {
    pub fn solid(&self, c: Rgba) -> Option<ID2D1Brush> {
        // SAFETY: creates a brush on our target.
        unsafe { self.rt.CreateSolidColorBrush(&c.d2d(), None) }
            .ok()
            .map(Into::into)
    }

    fn stops(&self, stops: &[(f32, Rgba)]) -> Option<windows::Win32::Graphics::Direct2D::ID2D1GradientStopCollection> {
        let stops: Vec<D2D1_GRADIENT_STOP> = stops
            .iter()
            .map(|(p, c)| D2D1_GRADIENT_STOP {
                position: *p,
                color: c.d2d(),
            })
            .collect();
        // SAFETY: creates a stop collection on our target.
        unsafe {
            self.rt
                .CreateGradientStopCollection(&stops, D2D1_GAMMA_2_2, D2D1_EXTEND_MODE_CLAMP)
        }
        .ok()
    }

    pub fn linear(&self, from: Vector2, to: Vector2, stops: &[(f32, Rgba)]) -> Option<ID2D1Brush> {
        let s = self.stops(stops)?;
        let p = D2D1_LINEAR_GRADIENT_BRUSH_PROPERTIES {
            startPoint: from,
            endPoint: to,
        };
        // SAFETY: creates a brush on our target.
        unsafe { self.rt.CreateLinearGradientBrush(&p, None, &s) }
            .ok()
            .map(Into::into)
    }

    pub fn radial(&self, center: Vector2, rx: f32, ry: f32, stops: &[(f32, Rgba)]) -> Option<ID2D1Brush> {
        let s = self.stops(stops)?;
        let p = D2D1_RADIAL_GRADIENT_BRUSH_PROPERTIES {
            center,
            gradientOriginOffset: v(0.0, 0.0),
            radiusX: rx,
            radiusY: ry,
        };
        // SAFETY: creates a brush on our target.
        unsafe { self.rt.CreateRadialGradientBrush(&p, None, &s) }
            .ok()
            .map(Into::into)
    }

    pub fn transform(&self, m: Matrix3x2) {
        // SAFETY: state on our target.
        unsafe { self.rt.SetTransform(&m) }
    }

    pub fn round_rect(&self, x: f32, y: f32, w: f32, h: f32, r: f32, brush: Option<ID2D1Brush>) {
        let Some(b) = brush else { return };
        let rr = rounded(x, y, w, h, r);
        // SAFETY: draws on our target.
        unsafe { self.rt.FillRoundedRectangle(&rr, &b) }
    }

    #[allow(clippy::too_many_arguments)]
    pub fn round_rect_line(&self, x: f32, y: f32, w: f32, h: f32, r: f32, c: Rgba, width: f32) {
        let Some(b) = self.solid(c) else { return };
        let rr = rounded(x, y, w, h, r);
        // SAFETY: draws on our target.
        unsafe { self.rt.DrawRoundedRectangle(&rr, &b, width, None) }
    }

    /// A soft shadow under a rounded shape (the macOS floating surface's
    /// two shadows: wide and faint, then tight).
    pub fn shadow(&self, x: f32, y: f32, w: f32, h: f32, r: f32, k: f32) {
        let steps = 7;
        for i in 0..steps {
            let grow = (steps - i) as f32 * 1.4 * k;
            let a = 0.014 + 0.003 * i as f32;
            self.round_rect(
                x - grow,
                y - grow + 5.0 * k,
                w + 2.0 * grow,
                h + 2.0 * grow,
                r + grow,
                self.solid(Rgba(0.0, 0.0, 0.0, a)),
            );
        }
        self.round_rect(
            x - 0.5 * k,
            y + 0.5 * k,
            w + k,
            h + k,
            r + 0.5 * k,
            self.solid(Rgba(0.0, 0.0, 0.0, 0.06)),
        );
    }

    pub fn circle(&self, cx: f32, cy: f32, r: f32, brush: Option<ID2D1Brush>) {
        let Some(b) = brush else { return };
        // SAFETY: draws on our target.
        unsafe { self.rt.FillEllipse(&ellipse(cx, cy, r, r), &b) }
    }

    pub fn ellipse(&self, cx: f32, cy: f32, rx: f32, ry: f32, brush: Option<ID2D1Brush>) {
        let Some(b) = brush else { return };
        // SAFETY: draws on our target.
        unsafe { self.rt.FillEllipse(&ellipse(cx, cy, rx, ry), &b) }
    }

    pub fn ring(&self, cx: f32, cy: f32, r: f32, c: Rgba, width: f32) {
        let Some(b) = self.solid(c) else { return };
        // SAFETY: draws on our target.
        unsafe { self.rt.DrawEllipse(&ellipse(cx, cy, r, r), &b, width, None) }
    }

    pub fn line(&self, a: Vector2, b: Vector2, c: Rgba, width: f32) {
        let Some(br) = self.solid(c) else { return };
        // SAFETY: draws on our target.
        unsafe { self.rt.DrawLine(a, b, &br, width, self.round) }
    }

    /// Part of a circle, clockwise from 12 o'clock, `frac` of the way round,
    /// with round ends (the countdown ring).
    pub fn arc(&self, cx: f32, cy: f32, r: f32, frac: f32, c: Rgba, width: f32) {
        let frac = frac.clamp(0.0, 1.0);
        if frac <= 0.001 {
            return;
        }
        if frac >= 0.999 {
            self.ring(cx, cy, r, c, width);
            return;
        }
        let a = frac * std::f32::consts::TAU;
        let end = v(cx + r * a.sin(), cy - r * a.cos());
        let Some(geo) = self.path(|s| unsafe {
            s.BeginFigure(v(cx, cy - r), D2D1_FIGURE_BEGIN_HOLLOW);
            s.AddArc(&D2D1_ARC_SEGMENT {
                point: end,
                size: D2D_SIZE_F { width: r, height: r },
                rotationAngle: 0.0,
                sweepDirection: D2D1_SWEEP_DIRECTION_CLOCKWISE,
                arcSize: if frac > 0.5 {
                    D2D1_ARC_SIZE_LARGE
                } else {
                    D2D1_ARC_SIZE_SMALL
                },
            });
            s.EndFigure(D2D1_FIGURE_END_OPEN);
        }) else {
            return;
        };
        self.stroke(&geo, self.solid(c), width);
    }

    /// Build a path; `build` adds figures to the sink.
    pub fn path(&self, build: impl FnOnce(&ID2D1GeometrySink)) -> Option<ID2D1PathGeometry> {
        // SAFETY: a geometry this pass owns.
        unsafe {
            let geo = self.factory.CreatePathGeometry().ok()?;
            let sink = geo.Open().ok()?;
            build(&sink);
            sink.Close().ok()?;
            Some(geo)
        }
    }

    pub fn fill(&self, geo: &ID2D1PathGeometry, brush: Option<ID2D1Brush>) {
        let Some(b) = brush else { return };
        // SAFETY: draws on our target.
        unsafe { self.rt.FillGeometry(geo, &b, None) }
    }

    pub fn stroke(&self, geo: &ID2D1PathGeometry, brush: Option<ID2D1Brush>, width: f32) {
        let Some(b) = brush else { return };
        // SAFETY: draws on our target.
        unsafe { self.rt.DrawGeometry(geo, &b, width, self.round) }
    }

    /// Echo: draw only inside this rectangle until [`Pen::unclip`].
    pub fn clip(&self, x: f32, y: f32, w: f32, h: f32) {
        let r = D2D_RECT_F {
            left: x,
            top: y,
            right: x + w,
            bottom: y + h,
        };
        // SAFETY: draws on our target; paired with unclip.
        unsafe { self.rt.PushAxisAlignedClip(&r, D2D1_ANTIALIAS_MODE_PER_PRIMITIVE) }
    }

    pub fn unclip(&self) {
        // SAFETY: pops the clip pushed by `clip`.
        unsafe { self.rt.PopAxisAlignedClip() }
    }

    pub fn text(&self, t: &Text, x: f32, y: f32, brush: Option<ID2D1Brush>) {
        let Some(b) = brush else { return };
        // SAFETY: draws on our target.
        unsafe {
            self.rt
                .DrawTextLayout(v(x, y), &t.layout, &b, D2D1_DRAW_TEXT_OPTIONS_NONE)
        }
    }
}

fn rounded(x: f32, y: f32, w: f32, h: f32, r: f32) -> D2D1_ROUNDED_RECT {
    D2D1_ROUNDED_RECT {
        rect: D2D_RECT_F {
            left: x,
            top: y,
            right: x + w,
            bottom: y + h,
        },
        radiusX: r.min(h / 2.0).min(w / 2.0),
        radiusY: r.min(h / 2.0).min(w / 2.0),
    }
}

fn ellipse(cx: f32, cy: f32, rx: f32, ry: f32) -> D2D1_ELLIPSE {
    D2D1_ELLIPSE {
        point: v(cx, cy),
        radiusX: rx,
        radiusY: ry,
    }
}

/// A closed, filled outline through `pts` (straight segments).
pub fn polygon(pen: &Pen, pts: &[(f32, f32)]) -> Option<ID2D1PathGeometry> {
    let (first, rest) = pts.split_first()?;
    pen.path(|s| unsafe {
        s.BeginFigure(v(first.0, first.1), D2D1_FIGURE_BEGIN_FILLED);
        for p in rest {
            s.AddLine(v(p.0, p.1));
        }
        s.EndFigure(D2D1_FIGURE_END_CLOSED);
    })
}

/// Echo's Cursor V2 pointer silhouette in a 28-unit box at (x, y), `k` pixels
/// per unit: a classic arrow cursor with its precision tip at the hotspot
/// (3, 3), slightly rounded corners, and a clean tail notch.
pub fn drop_path(pen: &Pen, x: f32, y: f32, k: f32) -> Option<ID2D1PathGeometry> {
    let pt = |ux: f32, uy: f32| v(x + ux * k, y + uy * k);
    let bez = |c1: (f32, f32), c2: (f32, f32), end: (f32, f32)| D2D1_BEZIER_SEGMENT {
        point1: pt(c1.0, c1.1),
        point2: pt(c2.0, c2.1),
        point3: pt(end.0, end.1),
    };
    pen.path(|s| unsafe {
        // Start just below the tip on the left spine, curve smoothly around the
        // precision tip right at (3.0, 3.0) to the right hypotenuse.
        s.BeginFigure(pt(3.05, 4.15), D2D1_FIGURE_BEGIN_FILLED);
        s.AddBezier(&bez((2.98, 3.15), (3.18, 2.96), (4.05, 3.52)));
        // Crisp right hypotenuse down to the rounded right wing corner.
        s.AddLine(pt(21.45, 14.95));
        s.AddBezier(&bez((22.75, 15.80), (22.45, 17.25), (20.95, 17.50)));
        // Clean inward lower-right wing edge to the tail notch.
        s.AddLine(pt(13.25, 18.75));
        s.AddBezier(&bez((12.05, 18.95), (11.30, 19.45), (10.50, 20.40)));
        // Clean lower-left notch edge down to the rounded bottom-left corner.
        s.AddLine(pt(6.35, 25.25));
        s.AddBezier(&bez((5.20, 26.55), (3.85, 25.95), (3.78, 24.35)));
        // Straight left spine back up to the precision tip.
        s.AddLine(pt(3.05, 4.15));
        s.EndFigure(D2D1_FIGURE_END_CLOSED);
    })
}

/// Write a surface to a 32-bit BMP (for looking at what was drawn; the
/// windows themselves are kept out of screenshots).
#[cfg(test)]
pub fn save_bmp(s: &Surface, path: &std::path::Path) {
    let px = s.pixels();
    let mut out = Vec::with_capacity(54 + px.len());
    let size = (54 + px.len()) as u32;
    out.extend_from_slice(b"BM");
    out.extend_from_slice(&size.to_le_bytes());
    out.extend_from_slice(&[0, 0, 0, 0]);
    out.extend_from_slice(&54u32.to_le_bytes());
    out.extend_from_slice(&40u32.to_le_bytes());
    out.extend_from_slice(&s.w.to_le_bytes());
    out.extend_from_slice(&(-s.h).to_le_bytes());
    out.extend_from_slice(&1u16.to_le_bytes());
    out.extend_from_slice(&32u16.to_le_bytes());
    out.extend_from_slice(&[0u8; 24]);
    out.extend_from_slice(&px);
    std::fs::write(path, out).unwrap();
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn colours_come_from_hex() {
        assert_eq!(Rgba::hex(0xFF0000, 1.0), Rgba(1.0, 0.0, 0.0, 1.0));
        assert_eq!(Rgba::hex(0x0000FF, 0.5).alpha(0.5), Rgba(0.0, 0.0, 1.0, 0.25));
        assert_eq!(
            Rgba::hex(0x000000, 1.0).mix(Rgba::hex(0xFFFFFF, 1.0), 0.5),
            Rgba(0.5, 0.5, 0.5, 1.0)
        );
        for dark in [false, true] {
            let p = Palette::new(dark);
            assert_eq!(p.dark, dark);
            // Echo brand gradient: peach (red > green > blue) -> pink (red > blue > green) -> lilac (blue > green).
            assert!(p.canopy_hi.0 > p.canopy_hi.1 && p.canopy_hi.1 > p.canopy_hi.2);
            assert!(p.canopy.0 > p.canopy.2 && p.canopy.2 > p.canopy.1);
            assert!(p.canopy_deep.2 > p.canopy_deep.1);
            let stops = p.primary_button_stops(false, false);
            assert_eq!(stops[0].0, 0.0);
            assert_eq!(stops[1].0, 1.0);
        }
    }

    #[test]
    fn text_is_measured_and_cut_to_its_width() {
        let _ = super::super::init();
        let short = text("Allow", 13.0, 600, 400.0, false).unwrap();
        assert!(short.width > 10.0 && short.width < 100.0, "{}", short.width);
        let long = text(&"word ".repeat(80), 13.0, 400, 200.0, false).unwrap();
        assert!(long.width <= 200.0);
        let wrapped = text(&"word ".repeat(80), 13.0, 400, 200.0, true).unwrap();
        assert!(wrapped.height > long.height * 3.0);
    }

    #[test]
    fn a_surface_draws_the_drop() {
        let _ = super::super::init();
        let mut s = Surface::new(64, 64).unwrap();
        s.draw(|pen| {
            let geo = drop_path(pen, 0.0, 0.0, 2.0).ok_or("no path")?;
            pen.fill(&geo, pen.solid(Palette::new(false).canopy));
            pen.arc(32.0, 32.0, 10.0, 0.6, Palette::new(false).hold, 2.0);
            Ok(())
        })
        .unwrap();
    }

    #[test]
    fn surface_encodes_a_valid_png_offscreen() {
        let _ = super::super::init();
        let mut s = Surface::new_software(32, 32).unwrap();
        s.draw(|pen| {
            pen.round_rect(0.0, 0.0, 32.0, 32.0, 0.0, pen.solid(Rgba::hex(0xE8EAED, 1.0)));
            pen.circle(16.0, 16.0, 8.0, pen.solid(Palette::new(false).canopy));
            Ok(())
        })
        .unwrap();
        let png = s.encode_png().unwrap();
        assert!(png.len() > 32);
        assert_eq!(&png[..8], b"\x89PNG\r\n\x1a\n");
    }
}
