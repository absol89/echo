//! Echo: the shortcuts. Right Alt + Space (AltGr + Space) is the Echo bar's,
//! seen by a keyboard hook of its own ([`right_alt_space`]). Ctrl+Alt+Space
//! also works where no other program holds it: the bar registers it, or
//! without the bar the Echo service ([`voice_hotkey`]), whose session counts
//! presses and acts on them only when voice commands are on.

use std::sync::atomic::{AtomicU32, Ordering};
use std::sync::{Arc, Mutex, OnceLock};

use windows::Win32::Foundation::{HINSTANCE, LPARAM, LRESULT, WPARAM};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::UI::Input::KeyboardAndMouse::{
    GetAsyncKeyState, INPUT, INPUT_0, INPUT_KEYBOARD, KEYBD_EVENT_FLAGS, KEYBDINPUT, KEYEVENTF_KEYUP, MOD_ALT,
    MOD_CONTROL, MOD_NOREPEAT, RegisterHotKey, SendInput, VIRTUAL_KEY, VK_CONTROL, VK_RMENU, VK_SPACE,
};
use windows::Win32::UI::WindowsAndMessaging::{
    CallNextHookEx, GetMessageW, HC_ACTION, KBDLLHOOKSTRUCT, MSG, SetWindowsHookExW, UnhookWindowsHookEx,
    WH_KEYBOARD_LL, WM_HOTKEY,
};

use crate::hooks::{self, Chord, ChordKey};
use crate::keys::EXTRA_INFO;
use freefall_client_core::runner::HOTKEY_DOWN;

/// The right Alt key (AltGr) is down now.
pub fn right_alt_down() -> bool {
    // SAFETY: only reads key state.
    unsafe { GetAsyncKeyState(VK_RMENU.0 as i32) < 0 }
}

/// Ctrl+Alt+Space is held now.
pub fn ctrl_alt_space_down() -> bool {
    // SAFETY: only reads key state.
    unsafe { [VK_SPACE, VK_CONTROL].iter().all(|k| GetAsyncKeyState(k.0 as i32) < 0) }
}

type OnPress = Box<dyn Fn(bool) + Send>;
static ON_PRESS: OnceLock<Mutex<(Chord, OnPress)>> = OnceLock::new();

/// Calls `on_press` (on the hook's thread; it must return at once) with true
/// for every right Alt + Space, and with false when that Space goes up. This Space, and only this one, is kept from the app in
/// front, which would type it. False when Windows refuses the hook. Once per
/// process, for its life. An administrator window in front hides its keys.
pub fn right_alt_space(on_press: impl Fn(bool) + Send + 'static) -> bool {
    if ON_PRESS
        .set(Mutex::new((Chord::new(), Box::new(on_press))))
        .is_err()
    {
        return false;
    }
    let (ok_tx, ok_rx) = std::sync::mpsc::channel();
    let started = std::thread::Builder::new().name("echo-shortcut".into()).spawn(move || {
        // SAFETY: the hook is installed and removed on this thread, which runs
        // the message loop it needs.
        unsafe {
            let module = GetModuleHandleW(None).ok().map(|m| HINSTANCE(m.0));
            let hook = SetWindowsHookExW(WH_KEYBOARD_LL, Some(shortcut), module, 0);
            let _ = ok_tx.send(hook.is_ok());
            let Ok(hook) = hook else { return };
            let mut msg = MSG::default();
            while hooks::pumped(GetMessageW(&mut msg, None, 0, 0).0) == hooks::Pumped::Message {}
            let _ = UnhookWindowsHookEx(hook);
        }
    });
    started.is_ok() && ok_rx.recv().unwrap_or(false)
}

unsafe extern "system" fn shortcut(code: i32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    if code == HC_ACTION as i32
        && let Some(cell) = ON_PRESS.get()
        && let Ok(mut cell) = cell.lock()
    {
        // SAFETY: for HC_ACTION, lparam points to a KBDLLHOOKSTRUCT.
        let k = unsafe { &*(lparam.0 as *const KBDLLHOOKSTRUCT) };
        let down = matches!(wparam.0 as u32, hooks::WM_KEYDOWN | hooks::WM_SYSKEYDOWN);
        let t = freefall_client_core::safety::clock();
        let ours = k.dwExtraInfo == EXTRA_INFO;
        match cell.0.key(k.vkCode, down, right_alt_down(), ours, t) {
            ChordKey::Pass => {}
            ChordKey::Rest => {
                if !down {
                    cell.1(false);
                }
                return LRESULT(1);
            }
            ChordKey::Press => {
                cell.1(true);
                drop(cell);
                mask_alt();
                return LRESULT(1);
            }
        }
    }
    // SAFETY: every other key goes on to the app.
    unsafe { CallNextHookEx(None, code, wparam, lparam) }
}

/// On a keyboard without AltGr, the app would see right Alt go down and up with
/// nothing in between and open its menu bar. A key that means nothing (0xE8 is
/// unassigned) goes in between. AltGr comes with Ctrl, which prevents that.
fn mask_alt() {
    // SAFETY: a key state read and two fully initialized, tagged key records.
    unsafe {
        if GetAsyncKeyState(VK_CONTROL.0 as i32) < 0 {
            return;
        }
        let key = |flags| INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT {
                    wVk: VIRTUAL_KEY(0xE8),
                    wScan: 0,
                    dwFlags: flags,
                    time: 0,
                    dwExtraInfo: EXTRA_INFO,
                },
            },
        };
        SendInput(&[key(KEYBD_EVENT_FLAGS(0)), key(KEYEVENTF_KEYUP)], size_of::<INPUT>() as i32);
    }
}

/// Starts the hotkey thread; the returned poll gives the presses since the
/// last poll, with `HOTKEY_DOWN` while it is held. None when another program holds the combination.
pub fn voice_hotkey() -> Option<Box<dyn FnMut() -> u32>> {
    let count = Arc::new(AtomicU32::new(0));
    let (ok_tx, ok_rx) = std::sync::mpsc::channel();
    let c = count.clone();
    std::thread::Builder::new()
        .name("freefall-hotkey".into())
        .spawn(move || {
            // SAFETY: a thread-bound hotkey (no window) and this thread's queue.
            unsafe {
                let ok = RegisterHotKey(None, 1, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_SPACE.0 as u32).is_ok();
                let _ = ok_tx.send(ok);
                if !ok {
                    return;
                }
                let mut msg = MSG::default();
                while GetMessageW(&mut msg, None, 0, 0).as_bool() {
                    if msg.message == WM_HOTKEY {
                        c.fetch_add(1, Ordering::Relaxed);
                    }
                }
            }
        })
        .ok()?;
    if !ok_rx.recv().unwrap_or(false) {
        return None;
    }
    Some(Box::new(move || {
        count.swap(0, Ordering::Relaxed) | if ctrl_alt_space_down() { HOTKEY_DOWN } else { 0 }
    }))
}
