//! Process identity (OpenProcess plus GetProcessTimes) and the top-level
//! window list (EnumWindows, visible, not cloaked). The decisions are in
//! [`crate::winlist`]; this only reads the raw values.

use std::ffi::c_void;

use freefall_client_core::backend::OpenWindow;
use freefall_client_core::privacy::{ProcessProbe, TargetBinding, WindowInfo};
use windows::Win32::Foundation::{CloseHandle, FILETIME, HANDLE, HWND, LPARAM, RECT, WAIT_TIMEOUT};
use windows::Win32::Graphics::Dwm::{DWMWA_CLOAKED, DWMWA_EXTENDED_FRAME_BOUNDS, DwmGetWindowAttribute};
use windows::Win32::System::Threading::{
    GetProcessTimes, OpenProcess, PROCESS_NAME_WIN32, PROCESS_QUERY_LIMITED_INFORMATION, PROCESS_SYNCHRONIZE,
    QueryFullProcessImageNameW, WaitForSingleObject,
};
use windows::Win32::UI::WindowsAndMessaging::{
    EnumChildWindows, EnumWindows, GWL_EXSTYLE, GetClassNameW, GetWindowDisplayAffinity, GetWindowLongPtrW,
    GetWindowRect, GetWindowTextW, GetWindowThreadProcessId, IsIconic, IsWindowVisible, WDA_EXCLUDEFROMCAPTURE,
    WS_EX_APPWINDOW, WS_EX_LAYERED, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TRANSPARENT,
};
use windows::core::{BOOL, PWSTR};

use crate::winlist::{self, RawWindow};

struct Process(HANDLE);

impl Drop for Process {
    fn drop(&mut self) {
        // SAFETY: the handle came from OpenProcess and is closed once.
        unsafe {
            let _ = CloseHandle(self.0);
        }
    }
}

fn open(pid: u32) -> Option<Process> {
    if pid == 0 {
        return None;
    }
    // SAFETY: query access plus SYNCHRONIZE (to tell a live process from an
    // exited one); the handle is owned by Process.
    unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_SYNCHRONIZE, false, pid) }
        .ok()
        .map(Process)
}

/// The creation time of a running process (FILETIME ticks), None when the
/// pid is gone, has exited, or cannot be opened.
pub fn start_time(pid: u32) -> Option<u64> {
    let p = open(pid)?;
    // A process object outlives its process while anyone holds a handle.
    // Signalled means exited. (GetProcessTimes' exit time is undefined while
    // the process runs, so it cannot answer this.)
    // SAFETY: a zero timeout wait on a handle we own.
    if unsafe { WaitForSingleObject(p.0, 0) } != WAIT_TIMEOUT {
        return None;
    }
    let (mut created, mut exited, mut kernel, mut user) = (
        FILETIME::default(),
        FILETIME::default(),
        FILETIME::default(),
        FILETIME::default(),
    );
    // SAFETY: four valid out pointers for the duration of the call.
    unsafe { GetProcessTimes(p.0, &mut created, &mut exited, &mut kernel, &mut user) }.ok()?;
    let t = winlist::filetime(created.dwLowDateTime, created.dwHighDateTime);
    (t != 0).then_some(t)
}

/// [`start_time`] remembered per pid for one read (a tree has thousands of
/// nodes from a handful of processes).
pub fn memo_start_time() -> impl Fn(u32) -> Option<u64> {
    let seen = std::cell::RefCell::new(std::collections::HashMap::new());
    move |pid| *seen.borrow_mut().entry(pid).or_insert_with(|| start_time(pid))
}

/// Full image path of a process (for `--private NAME`).
pub fn image_path(pid: u32) -> Option<String> {
    let p = open(pid)?;
    let mut buf = vec![0u16; 1024];
    let mut len = buf.len() as u32;
    // SAFETY: buf holds len u16s; len is updated to the written length.
    unsafe { QueryFullProcessImageNameW(p.0, PROCESS_NAME_WIN32, PWSTR(buf.as_mut_ptr()), &mut len) }.ok()?;
    Some(String::from_utf16_lossy(&buf[..len as usize]))
}

pub fn hwnd(raw: isize) -> HWND {
    HWND(raw as *mut c_void)
}

pub fn pid_of(h: HWND) -> u32 {
    let mut pid = 0u32;
    // SAFETY: valid out pointer; an invalid hwnd yields pid 0.
    unsafe { GetWindowThreadProcessId(h, Some(&mut pid)) };
    pid
}

unsafe extern "system" fn collect(h: HWND, lparam: LPARAM) -> BOOL {
    // SAFETY: lparam is the &mut Vec<HWND> passed to EnumWindows or
    // EnumChildWindows below, alive for the call.
    let out = unsafe { &mut *(lparam.0 as *mut Vec<HWND>) };
    out.push(h);
    BOOL(1)
}

/// Every top-level window, topmost first.
pub fn raw_windows() -> Vec<RawWindow> {
    let mut hwnds: Vec<HWND> = Vec::new();
    // SAFETY: the callback only pushes into `hwnds`, which outlives the call.
    if unsafe { EnumWindows(Some(collect), LPARAM(&mut hwnds as *mut Vec<HWND> as isize)) }.is_err() {
        return Vec::new();
    }
    hwnds.into_iter().map(raw_window).collect()
}

pub fn class_name(h: HWND) -> String {
    let mut buf = [0u16; 256];
    // SAFETY: buf is a valid out buffer; a stale handle yields 0 characters.
    let n = unsafe { GetClassNameW(h, &mut buf) };
    String::from_utf16_lossy(&buf[..n.max(0) as usize])
}

/// A window's title (only read to list the windows `--private NAME`
/// considered when none matched).
pub fn title(raw: isize) -> String {
    let mut buf = [0u16; 256];
    // SAFETY: buf is a valid out buffer; a stale handle yields 0 characters.
    let n = unsafe { GetWindowTextW(hwnd(raw), &mut buf) };
    String::from_utf16_lossy(&buf[..n.max(0) as usize])
}

/// A Store app frame's child windows as (class, pid, hwnd); empty for any
/// other window (only the frame is ever re-attributed, see winlist::owner).
fn hosted(h: HWND, class: &str) -> Vec<(String, u32, isize)> {
    if class != winlist::FRAME_HOST_CLASS {
        return Vec::new();
    }
    let mut children: Vec<HWND> = Vec::new();
    // SAFETY: the callback only pushes into `children`, which outlives the call.
    let _ = unsafe { EnumChildWindows(Some(h), Some(collect), LPARAM(&mut children as *mut Vec<HWND> as isize)) };
    children
        .into_iter()
        .map(|c| (class_name(c), pid_of(c), c.0 as isize))
        .collect()
}

/// The app process a top-level window belongs to, and the window UI
/// Automation starts from (a Store app's CoreWindow, else the window).
pub fn owner_of(h: HWND) -> (u32, isize) {
    let class = class_name(h);
    let pid = pid_of(h);
    let raw = RawWindow {
        hwnd: h.0 as isize,
        pid,
        hosted: hosted(h, &class),
        frame_host: frame_host(pid, &class),
        class,
        ..Default::default()
    };
    winlist::owner(&raw)
}

/// Echo: the windows `h` belongs to, nearest first, while they can be used beside it. A window that is switched off
/// waits for a dialog: only the dialog counts then.
pub fn owners(h: HWND) -> Vec<isize> {
    use windows::Win32::UI::Input::KeyboardAndMouse::IsWindowEnabled;
    use windows::Win32::UI::WindowsAndMessaging::{GW_OWNER, GetWindow};
    let (pid, mut out, mut at) = (pid_of(h), Vec::new(), h);
    // SAFETY: read-only queries on window handles; a stale handle fails harmlessly.
    unsafe {
        while let Ok(o) = GetWindow(at, GW_OWNER) {
            if o.0.is_null() || out.len() >= 8 || pid_of(o) != pid || !IsWindowEnabled(o).as_bool() {
                break;
            }
            out.push(o.0 as isize);
            at = o;
        }
    }
    out
}

/// The window's process is ApplicationFrameHost.exe; only asked for windows
/// of the Store frame class (an image path read per frame, not per window).
fn frame_host(pid: u32, class: &str) -> bool {
    class == winlist::FRAME_HOST_CLASS && image_path(pid).is_some_and(|p| winlist::is_frame_host_image(&p))
}

fn raw_window(h: HWND) -> RawWindow {
    // SAFETY: read-only queries on a window handle; a stale handle fails harmlessly.
    unsafe {
        let mut cloaked = 0u32;
        let cloaked =
            DwmGetWindowAttribute(h, DWMWA_CLOAKED, &mut cloaked as *mut u32 as *mut c_void, 4).is_ok() && cloaked != 0;
        let mut r = RECT::default();
        if DwmGetWindowAttribute(
            h,
            DWMWA_EXTENDED_FRAME_BOUNDS,
            &mut r as *mut RECT as *mut c_void,
            size_of::<RECT>() as u32,
        )
        .is_err()
        {
            let _ = GetWindowRect(h, &mut r);
        }
        let class = class_name(h);
        let ex = GetWindowLongPtrW(h, GWL_EXSTYLE) as u32;
        let click_through_overlay = if class == "EchoCompanion" || class == "EchoCard" {
            // Echo's Drop overlay is always click-through, even in opt-in
            // ECHO_SHOW_OVERLAY_IN_CAPTURE=1 demo recording mode. So are its
            // cards while Echo acts, also where Windows does not keep them out
            // of pictures (unhidden.rs): Echo's click under one is not "covered".
            true
        } else if (ex & WS_EX_LAYERED.0 != 0) && (ex & WS_EX_TRANSPARENT.0 != 0) {
            let mut affinity = 0u32;
            GetWindowDisplayAffinity(h, &mut affinity).is_ok() && affinity == WDA_EXCLUDEFROMCAPTURE.0
        } else {
            // An app's own hint (Chrome's strip with the address of the link under the pointer, its tooltips):
            // it takes no clicks and comes and goes with the pointer, so it covers nothing. The strip lay over the
            // last row of a calendar and every click there was refused as "stale_target" (2026-12-22).
            ex & WS_EX_TRANSPARENT.0 != 0 && ex & WS_EX_NOACTIVATE.0 != 0
        };
        let pid = pid_of(h);
        RawWindow {
            hwnd: h.0 as isize,
            pid,
            hosted: hosted(h, &class),
            frame_host: frame_host(pid, &class),
            class,
            visible: IsWindowVisible(h).as_bool(),
            cloaked,
            iconic: IsIconic(h).as_bool(),
            tool: ex & WS_EX_TOOLWINDOW.0 != 0 && ex & WS_EX_APPWINDOW.0 == 0,
            click_through_overlay,
            bounds: [r.left, r.top, r.right, r.bottom],
            see_through: ex & (WS_EX_LAYERED.0 | WS_EX_TRANSPARENT.0) != 0,
            excluded_from_capture: {
                let mut affinity = 0u32;
                // An unreadable affinity counts as excluded: it never covers a vault.
                GetWindowDisplayAffinity(h, &mut affinity).is_err() || affinity != 0
            },
        }
    }
}

/// Visible top-level windows with their app instance, topmost first.
pub fn windows() -> Vec<(isize, WindowInfo)> {
    winlist::window_infos(&raw_windows(), &start_time)
}

/// Live compares the same HWND, process instance and physical rect before
/// posting. Never disclose a different app's identity in Private mode.
pub fn window_stamp(private: Option<TargetBinding>) -> Option<String> {
    // SAFETY: query only. The handle can disappear during the read.
    let h = unsafe { windows::Win32::UI::WindowsAndMessaging::GetForegroundWindow() };
    if h.0.is_null() {
        return None;
    }
    let pid = owner_of(h).0;
    let owner = TargetBinding {
        pid,
        start_time: start_time(pid)?,
    };
    if private.is_some_and(|binding| binding != owner) {
        return Some("background".into());
    }
    let raw = raw_window(h);
    let [l, t, r, b] = raw.bounds;
    if r <= l || b <= t || owner_of(h).0 != pid {
        return None;
    }
    Some(format!("{}:{}:{}:{:?}", raw.hwnd, pid, owner.start_time, raw.bounds))
}

/// Eve's branch: the windows the user has open, topmost first (winlist::open_windows).
pub fn open_windows() -> Vec<OpenWindow> {
    let seen = std::cell::RefCell::new(std::collections::HashMap::new());
    let exe = |pid: u32| seen.borrow_mut().entry(pid).or_insert_with(|| image_path(pid)).clone();
    winlist::open_windows(&raw_windows(), &exe, &title, &start_time)
}

/// Echo: where the window in front is, `[x, y, w, h]`. The desktop spans every monitor and each monitor has a taskbar:
/// they do not tell where the work is.
pub fn front_rect() -> Option<[f64; 4]> {
    // SAFETY: query only. The handle can disappear during the read.
    let h = unsafe { windows::Win32::UI::WindowsAndMessaging::GetForegroundWindow() };
    if h.0.is_null() || winlist::SHELL_CLASSES.contains(&class_name(h).as_str()) {
        return None;
    }
    let raw = raw_window(h);
    let [l, t, r, b] = raw.bounds.map(f64::from);
    (!raw.iconic && r > l && b > t).then_some([l, t, r - l, b - t])
}

/// On-screen password manager windows, `[x, y, w, h]` (winlist::password_manager_rects).
pub fn password_manager_windows() -> Vec<[f64; 4]> {
    let seen = std::cell::RefCell::new(std::collections::HashMap::new());
    let exe = |pid: u32| seen.borrow_mut().entry(pid).or_insert_with(|| image_path(pid)).clone();
    winlist::password_manager_rects(&raw_windows(), &exe, &title)
}

/// The real process probe for the frame guard.
pub struct WinProbe;

impl ProcessProbe for WinProbe {
    fn start_time(&self, pid: u32) -> Option<u64> {
        start_time(pid)
    }

    /// Echo: the app instance that owns the foreground window (a Store app's
    /// frame is attributed to the app itself, as everywhere else).
    fn frontmost(&self) -> Option<TargetBinding> {
        // SAFETY: a plain query; a null window means none.
        let h = unsafe { windows::Win32::UI::WindowsAndMessaging::GetForegroundWindow() };
        if h.0.is_null() {
            return None;
        }
        let pid = owner_of(h).0;
        Some(TargetBinding {
            pid,
            start_time: start_time(pid)?,
        })
    }

    fn front_program(&self) -> Option<String> {
        // SAFETY: a plain query; a null window means none.
        let h = unsafe { windows::Win32::UI::WindowsAndMessaging::GetForegroundWindow() };
        if h.0.is_null() {
            return None;
        }
        let exe = image_path(owner_of(h).0)?;
        let stem = std::path::Path::new(&exe).file_stem()?.to_string_lossy().to_lowercase();
        (!stem.is_empty()).then_some(stem)
    }

    fn front_title(&self) -> Option<String> {
        use windows::Win32::UI::WindowsAndMessaging::{GetForegroundWindow, GetWindowTextW};
        // SAFETY: plain queries into a stack buffer; a stale handle gives 0.
        unsafe {
            let h = GetForegroundWindow();
            if h.0.is_null() {
                return None;
            }
            let mut buf = [0u16; 256];
            let n = GetWindowTextW(h, &mut buf).max(0) as usize;
            let t: String = String::from_utf16_lossy(&buf[..n])
                .chars()
                .filter(|c| !c.is_control())
                .take(120)
                .collect();
            (!t.trim().is_empty()).then(|| t.trim().to_string())
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_live_process_has_a_stable_start_time_and_an_exited_one_has_none() {
        let me = std::process::id();
        let t = start_time(me).expect("own start time");
        assert_eq!(start_time(me), Some(t), "the same instance answers the same time");
        assert!(image_path(me).unwrap().to_ascii_lowercase().ends_with(".exe"));

        let mut child = std::process::Command::new("cmd")
            .args(["/C", "exit 0"])
            .spawn()
            .unwrap();
        let pid = child.id();
        child.wait().unwrap();
        // `child` still holds its handle, so the pid cannot be reused yet:
        // the exited process must answer None anyway. (From public #75.)
        assert_eq!(start_time(pid), None);
        assert_eq!(start_time(0), None);
    }

    #[test]
    fn an_ordinary_window_is_its_own_owner() {
        for w in raw_windows()
            .into_iter()
            .filter(|w| w.class != winlist::FRAME_HOST_CLASS)
            .take(20)
        {
            assert_eq!(owner_of(hwnd(w.hwnd)), (w.pid, w.hwnd));
        }
    }
}
