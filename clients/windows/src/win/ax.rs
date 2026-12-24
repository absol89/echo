//! UI Automation on the bound target only: ElementFromHandleBuildCache on each
//! of the target's top-level windows with one cache request (control view,
//! subtree), then `uia::to_ax`. Field values are read afterwards for plain
//! text fields only; a password field, and anything under one, is never read.
//!
//! A Store app is read from its CoreWindow (winlist::owner), never from the
//! frame host that draws every Store app.
//!
//! Acting never touches the pointer: InvokePattern, TogglePattern,
//! SelectionItemPattern, ExpandCollapsePattern, ValuePattern.SetValue and
//! SetFocus on the element the session picked from the table, and as the last
//! press choice LegacyIAccessible DoDefaultAction (classic Win32 controls with
//! none of those patterns). One action is chosen in `uia::plan_act`; never a
//! password field.

use freefall_client_core::backend::{Accessibility, AxAction, FocusInfo, left_as_typed};
use freefall_client_core::open::same_address;
use freefall_client_core::privacy::{self, AxNode, TargetBinding};
use freefall_client_core::protocol::AxElement;
use windows::Win32::System::Com::{CLSCTX_INPROC_SERVER, CoCreateInstance};
use windows::Win32::UI::Accessibility::{
    CUIAutomation, IUIAutomation, IUIAutomation2, IUIAutomationCacheRequest, IUIAutomationElement, IUIAutomationExpandCollapsePattern,
    IUIAutomationInvokePattern, IUIAutomationLegacyIAccessiblePattern, IUIAutomationRangeValuePattern,
    IUIAutomationSelectionItemPattern, IUIAutomationTextPattern, IUIAutomationTextRange, IUIAutomationTogglePattern,
    IUIAutomationValuePattern, TextPatternRangeEndpoint_End, TextPatternRangeEndpoint_Start, TreeScope_Descendants, UIA_TextPatternId,
    TreeScope_Subtree, UIA_RangeValuePatternId, UIA_AutomationIdPropertyId,
    UIA_BoundingRectanglePropertyId, UIA_ClassNamePropertyId, UIA_ControlTypePropertyId, UIA_ExpandCollapsePatternId,
    UIA_HasKeyboardFocusPropertyId, UIA_NativeWindowHandlePropertyId,
    UIA_HelpTextPropertyId, UIA_InvokePatternId, UIA_IsDialogPropertyId, UIA_IsEnabledPropertyId,
    UIA_IsOffscreenPropertyId, UIA_IsPasswordPropertyId, UIA_IsSelectionItemPatternAvailablePropertyId,
    UIA_IsTogglePatternAvailablePropertyId, UIA_LegacyIAccessiblePatternId, UIA_NamePropertyId, UIA_PROPERTY_ID,
    UIA_ProcessIdPropertyId, UIA_SelectionItemIsSelectedPropertyId, UIA_SelectionItemPatternId, UIA_TogglePatternId,
    UIA_FrameworkIdPropertyId, UIA_FullDescriptionPropertyId, UIA_LegacyIAccessibleDescriptionPropertyId,
    UIA_ToggleToggleStatePropertyId, UIA_ValuePatternId, UIA_WindowIsModalPropertyId,
};
use windows::Win32::System::Variant::VARIANT;
use windows::Win32::Foundation::HWND;
use windows::core::{BSTR, Interface};

use super::probe;
use crate::glyphs;
use crate::uia::{self, DateBox, Patterns, UiaAct, UiaElement, property};
use crate::winlist;

// The pure module's ids are the SDK's: checked when this compiles for Windows.
const _: () = {
    assert!(UIA_BoundingRectanglePropertyId.0 == property::BOUNDING_RECTANGLE);
    assert!(UIA_ProcessIdPropertyId.0 == property::PROCESS_ID);
    assert!(UIA_ControlTypePropertyId.0 == property::CONTROL_TYPE);
    assert!(UIA_NamePropertyId.0 == property::NAME);
    assert!(UIA_IsEnabledPropertyId.0 == property::IS_ENABLED);
    assert!(UIA_AutomationIdPropertyId.0 == property::AUTOMATION_ID);
    assert!(UIA_HelpTextPropertyId.0 == property::HELP_TEXT);
    assert!(UIA_IsOffscreenPropertyId.0 == property::IS_OFFSCREEN);
    assert!(UIA_IsPasswordPropertyId.0 == property::IS_PASSWORD);
    assert!(UIA_ClassNamePropertyId.0 == property::CLASS_NAME);
    assert!(UIA_WindowIsModalPropertyId.0 == property::WINDOW_IS_MODAL);
    assert!(UIA_IsDialogPropertyId.0 == property::IS_DIALOG);
    assert!(UIA_IsTogglePatternAvailablePropertyId.0 == property::HAS_TOGGLE);
    assert!(UIA_ToggleToggleStatePropertyId.0 == property::TOGGLE_STATE);
    assert!(UIA_FrameworkIdPropertyId.0 == property::FRAMEWORK_ID);
    assert!(UIA_LegacyIAccessibleDescriptionPropertyId.0 == property::LEGACY_DESCRIPTION);
    assert!(UIA_FullDescriptionPropertyId.0 == property::FULL_DESCRIPTION);
    assert!(UIA_IsSelectionItemPatternAvailablePropertyId.0 == property::HAS_SELECTION_ITEM);
    assert!(UIA_SelectionItemIsSelectedPropertyId.0 == property::IS_SELECTED);
    assert!(UIA_HasKeyboardFocusPropertyId.0 == property::HAS_KEYBOARD_FOCUS);
    assert!(UIA_NativeWindowHandlePropertyId.0 == property::NATIVE_WINDOW_HANDLE);
};

/// Bounds of one read, so a huge app cannot stall the session.
const MAX_NODES: usize = privacy::TREE_NODES;
const MAX_DEPTH: usize = privacy::TREE_LEVELS;

fn err(what: &'static str) -> impl Fn(windows::core::Error) -> String {
    move |e| format!("uia: {what}: {e}")
}

/// A cached boolean property; false when it is not cached, not supported or
/// not a boolean.
unsafe fn cached_bool(e: &IUIAutomationElement, id: i32) -> bool {
    // SAFETY: a cached read on an element from this thread's UIA client.
    unsafe { e.GetCachedPropertyValue(UIA_PROPERTY_ID(id)) }
        .ok()
        .and_then(|v| bool::try_from(&v).ok())
        .unwrap_or(false)
}

pub struct WinAx {
    /// Background mode (#747): focus-stealing UIA actions are refused.
    background: bool,
    uia: IUIAutomation,
    cache: IUIAutomationCacheRequest,
    /// Live elements of the last read, indexed by `UiaElement::handle`.
    store: Vec<IUIAutomationElement>,
    last: Vec<UiaElement>,
    /// Echo: how many more nameless icons of this read are asked for a description.
    asks: usize,
    /// Eve's branch: the field a line is typed into, and its text before.
    typing: Option<(IUIAutomationElement, String)>,
}

/// Echo: a question to the other program each (0.1 ms, more in a slow one).
const MAX_ASKS: usize = 40;

impl WinAx {
    pub fn new(background: bool) -> Result<WinAx, String> {
        // SAFETY: COM is initialized (MTA) by win::init.
        unsafe {
            let uia: IUIAutomation =
                CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER).map_err(err("CUIAutomation"))?;
            let cache = uia.CreateCacheRequest().map_err(err("cache request"))?;
            for id in property::CACHED {
                cache.AddProperty(UIA_PROPERTY_ID(id)).map_err(err("cache property"))?;
            }
            for id in property::DIALOG {
                // An older system refuses IsDialog: the others still tell a dialog.
                let _ = cache.AddProperty(UIA_PROPERTY_ID(id));
            }
            for id in property::STATE {
                let _ = cache.AddProperty(UIA_PROPERTY_ID(id));
            }
            cache.SetTreeScope(TreeScope_Subtree).map_err(err("tree scope"))?;
            cache
                .SetTreeFilter(&uia.ControlViewCondition().map_err(err("control view"))?)
                .map_err(err("tree filter"))?;
            Ok(WinAx {
                background,
                uia,
                cache,
                store: Vec::new(),
                last: Vec::new(),
                asks: 0,
                typing: None,
            })
        }
    }

    /// One cached element to the pure struct; its value read only when allowed.
    fn read(&mut self, e: &IUIAutomationElement, under_password: bool, depth: usize) -> Result<UiaElement, String> {
        // SAFETY: cached reads on an element from this thread's UIA client.
        unsafe {
            let control_type = e.CachedControlType().map(|c| c.0).unwrap_or(0); // unknown: "group", never listed as a control
            let is_password = e.CachedIsPassword().map(|b| b.as_bool()).unwrap_or(true); // unknown: treat as secret
            let offscreen = cached_bool(&e, property::IS_OFFSCREEN);
            // Echo: a password field tells its place even then: the words read in the picture are kept away from it.
            let r = if offscreen && !is_password {
                Default::default()
            } else {
                e.CachedBoundingRectangle().unwrap_or_default()
            };
            let mut out = UiaElement {
                handle: self.store.len(),
                control_type,
                name: e.CachedName().map(|s| s.to_string()).unwrap_or_default(),
                automation_id: e.CachedAutomationId().map(|s| s.to_string()).unwrap_or_default(),
                help_text: e.CachedHelpText().map(|s| s.to_string()).unwrap_or_default(),
                is_enabled: e.CachedIsEnabled().map(|b| b.as_bool()).unwrap_or(false),
                is_password,
                has_keyboard_focus: e.CachedHasKeyboardFocus().map(|b| b.as_bool()).unwrap_or(false),
                native_window: e.CachedNativeWindowHandle().map(|h| h.0 as isize).unwrap_or(0),
                process_id: e.CachedProcessId().unwrap_or(0) as u32,
                class_name: e.CachedClassName().map(|s| s.to_string()).unwrap_or_default(),
                is_dialog: cached_bool(e, property::IS_DIALOG),
                is_modal: cached_bool(e, property::WINDOW_IS_MODAL),
                // Screen rect for now; mapped to frame pixels by `tree`.
                rect: [
                    r.left as i64,
                    r.top as i64,
                    (r.right - r.left) as i64,
                    (r.bottom - r.top) as i64,
                ],
                ..Default::default()
            };
            self.store.push(e.clone());
            if !is_password && !under_password && !offscreen {
                self.name_icon(e, &mut out);
            }
            // Echo: a writable Document is a text editor (see UiaElement::editable).
            if control_type == uia::control::DOCUMENT
                && !offscreen
                && !is_password
                && !under_password
                && let Ok(p) = e.GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
            {
                out.editable = p.CurrentIsReadOnly().is_ok_and(|b| !b.as_bool());
            }
            if !offscreen
                && uia::reads_value(control_type, is_password, under_password)
                && let Ok(p) = e.GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
                && let Ok(v) = p.CurrentValue()
            {
                out.value = Some(uia::clip_value(&v.to_string()));
                // Echo: does the page reject it, and is a combo box one to type in (0.1 ms each)?
                let now = |id: i32| e.GetCurrentPropertyValue(UIA_PROPERTY_ID(id)).ok();
                out.aria = now(property::ARIA_PROPERTIES).and_then(|v| BSTR::try_from(&v).ok()).map(|s| s.to_string()).unwrap_or_default();
                out.types = control_type == uia::control::COMBO_BOX
                    && now(property::HAS_TEXT).and_then(|v| bool::try_from(&v).ok()).unwrap_or(false);
            }
            // Echo: where a slider or number box stands, so that setting it can be checked.
            if !offscreen
                && !is_password
                && !under_password
                && matches!(control_type, uia::control::SLIDER | uia::control::SPINNER)
                && let Ok(p) = e.GetCurrentPatternAs::<IUIAutomationRangeValuePattern>(UIA_RangeValuePatternId)
                && let Ok(v) = p.CurrentValue()
            {
                out.value = Some(uia::number_value(v));
            }
            if out.value.is_none() && !offscreen && !is_password && !under_password {
                let toggle = cached_bool(e, property::HAS_TOGGLE)
                    .then(|| e.GetCachedPropertyValue(UIA_PROPERTY_ID(property::TOGGLE_STATE)).ok())
                    .flatten()
                    .and_then(|v| i32::try_from(&v).ok());
                let selected =
                    cached_bool(e, property::HAS_SELECTION_ITEM).then(|| cached_bool(e, property::IS_SELECTED));
                out.value = uia::state_value(control_type, toggle, selected).map(Into::into);
            }
            if depth < MAX_DEPTH
                && self.store.len() < MAX_NODES
                && let Ok(children) = e.GetCachedChildren()
            {
                let n = children.Length().unwrap_or(0);
                for i in 0..n {
                    if self.store.len() >= MAX_NODES {
                        break;
                    }
                    if let Ok(c) = children.GetElement(i) {
                        let child = self.read(&c, under_password || is_password, depth + 1)?;
                        out.children.push(child);
                    }
                }
            }
            uia::settle_signs(&mut out);
            Ok(out)
        }
    }

    /// Echo: words for an icon. A name that is only a sign of an icon font becomes what it means; a button with no
    /// name and no help text is asked for the description it has for screen readers.
    fn name_icon(&mut self, e: &IUIAutomationElement, out: &mut UiaElement) {
        // SAFETY: a property query on a live element; failures mean "nothing said".
        let ask = |id: i32| {
            unsafe { e.GetCurrentPropertyValue(UIA_PROPERTY_ID(id)) }
                .ok()
                .and_then(|v| BSTR::try_from(&v).ok())
                .map(|s| s.to_string().trim().to_string())
                .filter(|s| !s.is_empty())
        };
        if glyphs::has_glyph(&out.name) {
            let framework = if self.asks > 0 { ask(property::FRAMEWORK_ID) } else { None };
            self.asks = self.asks.saturating_sub(1);
            out.sign = !out.name.chars().any(char::is_alphanumeric);
            out.name = glyphs::plain(&out.name, &framework.unwrap_or_default());
        }
        if out.name.trim().is_empty() && out.help_text.trim().is_empty() && uia::iconic(out.control_type) && self.asks > 0 {
            self.asks -= 1;
            let said = ask(property::LEGACY_DESCRIPTION).or_else(|| ask(property::FULL_DESCRIPTION));
            out.help_text = said.filter(|s| !glyphs::has_glyph(s)).map(|s| uia::clip_value(&s)).unwrap_or_default();
        }
    }

    fn patterns(e: &IUIAutomationElement) -> Patterns {
        // SAFETY: pattern queries on a live element; failures mean "not supported".
        unsafe {
            Patterns {
                invoke: e
                    .GetCurrentPatternAs::<IUIAutomationInvokePattern>(UIA_InvokePatternId)
                    .is_ok(),
                toggle: e
                    .GetCurrentPatternAs::<IUIAutomationTogglePattern>(UIA_TogglePatternId)
                    .is_ok(),
                selection_item: e
                    .GetCurrentPatternAs::<IUIAutomationSelectionItemPattern>(UIA_SelectionItemPatternId)
                    .is_ok(),
                expand_collapse: e
                    .GetCurrentPatternAs::<IUIAutomationExpandCollapsePattern>(UIA_ExpandCollapsePatternId)
                    .is_ok(),
                value: e
                    .GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
                    .is_ok(),
                default_action: e
                    .GetCurrentPatternAs::<IUIAutomationLegacyIAccessiblePattern>(UIA_LegacyIAccessiblePatternId)
                    .and_then(|p| p.CurrentDefaultAction())
                    .is_ok_and(|a| !a.is_empty()),
            }
        }
    }
}

fn map_rects(e: &mut UiaElement, region: [f64; 4], frame: [u32; 2]) {
    let r = e.rect;
    e.rect = uia::frame_rect([r[0] as f64, r[1] as f64, r[2] as f64, r[3] as f64], region, frame);
    for c in &mut e.children {
        map_rects(c, region, frame);
    }
}

/// Echo: the address of the page a browser window shows, from its address bar. None when it cannot be
/// told for sure: no such bar, somebody types in it, or the page itself gives another address (words
/// left in the bar without Enter). Only reads.
pub fn shown_address(window: HWND) -> Option<String> {
    // SAFETY: COM is initialized by win::init; every call is checked, and only properties are read.
    unsafe {
        let uia: IUIAutomation = CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER).ok()?;
        if let Ok(two) = uia.cast::<IUIAutomation2>() {
            let _ = two.SetTransactionTimeout(1500); // a browser that hangs: open the link as ever
        }
        let is = |id: UIA_PROPERTY_ID, v: &str| uia.CreatePropertyCondition(id, &VARIANT::from(v)).ok();
        // Chrome, Edge and their kin by the class of the bar, whatever the language; Firefox by its id.
        let bar = uia
            .CreateOrCondition(&is(UIA_ClassNamePropertyId, "OmniboxViewViews")?, &is(UIA_AutomationIdPropertyId, "urlbar-input")?)
            .and_then(|c| uia.CreateOrCondition(&c, &uia.CreatePropertyCondition(UIA_NamePropertyId, &VARIANT::from("Address and search bar"))?))
            .ok()?;
        let root = uia.ElementFromHandle(window).ok()?;
        let bar = root.FindFirst(TreeScope_Descendants, &bar).ok()?;
        if bar.CurrentIsPassword().ok()?.as_bool() || bar.CurrentHasKeyboardFocus().ok()?.as_bool() {
            return None;
        }
        // The browser's own, not a field of the page that calls itself one.
        let up = uia.ControlViewWalker().ok()?;
        let mut parent = up.GetParentElement(&bar).ok();
        for _ in 0..MAX_DEPTH {
            let Some(p) = parent else { break };
            if p.CurrentControlType().ok()?.0 == uia::control::DOCUMENT {
                return None;
            }
            parent = up.GetParentElement(&p).ok();
        }
        let value = |e: &IUIAutomationElement| {
            let p = e.GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId).ok()?;
            Some(p.CurrentValue().ok()?.to_string())
        };
        let shown = value(&bar)?;
        let is_page = uia.CreatePropertyCondition(UIA_ControlTypePropertyId, &VARIANT::from(uia::control::DOCUMENT)).ok()?;
        let page = root.FindFirst(TreeScope_Descendants, &is_page).ok().and_then(|d| value(&d)).unwrap_or_default();
        (!page.starts_with("http") || same_address(&page, &shown)).then_some(shown)
    }
}

impl WinAx {
    fn date_box(e: &IUIAutomationElement) -> Option<DateBox> {
        // SAFETY: reads of a live element of the bound target.
        unsafe {
            let p = e.GetCurrentPatternAs::<IUIAutomationRangeValuePattern>(UIA_RangeValuePatternId).ok()?;
            Some((e.CurrentName().ok()?.to_string(), p.CurrentMaximum().ok()?, p.CurrentValue().ok()?))
        }
    }

    /// Echo: a date or time field is several number boxes that only take keys. None when `live` is no such
    /// field; "same" when it holds the date; else Err("parts: box=07 | box=1994") for the keyboard.
    fn date_field(&self, live: &IUIAutomationElement, text: &str) -> Option<Result<&'static str, String>> {
        // SAFETY: pattern and tree calls on a live element of the bound target.
        unsafe {
            let is_box = self.uia.CreatePropertyCondition(UIA_ControlTypePropertyId, &VARIANT::from(uia::control::SPINNER)).ok()?;
            let found = live.FindAll(TreeScope_Descendants, &is_box).ok()?;
            let boxes: Vec<DateBox> = (0..found.Length().ok()?).filter_map(|i| Self::date_box(&found.GetElement(i).ok()?)).collect();
            uia::date_boxes(&boxes, text)
        }
    }

    /// Echo: pick an entry of a drop-down list by its words. None when the list does not tell its entries;
    /// Err("options: a | b") when none of them is meant, with the list closed again.
    fn choose(&self, live: &IUIAutomationElement, text: &str) -> Option<Result<&'static str, String>> {
        let norm = |s: &str| s.split_whitespace().collect::<Vec<_>>().join(" ").to_lowercase();
        let want = norm(text);
        // SAFETY: pattern and tree calls on a live element of the bound target.
        unsafe {
            let list = live.GetCurrentPatternAs::<IUIAutomationExpandCollapsePattern>(UIA_ExpandCollapsePatternId).ok()?;
            let is_item = self
                .uia
                .CreatePropertyCondition(UIA_ControlTypePropertyId, &VARIANT::from(uia::control::LIST_ITEM))
                .ok()?;
            list.Expand().ok()?;
            let mut items: Vec<(String, IUIAutomationElement)> = Vec::new();
            for _ in 0..12 {
                std::thread::sleep(std::time::Duration::from_millis(25));
                let Ok(found) = live.FindAll(TreeScope_Descendants, &is_item) else { continue };
                for i in 0..found.Length().unwrap_or(0) {
                    if let Ok(e) = found.GetElement(i) {
                        items.push((e.CurrentName().map(|n| n.to_string()).unwrap_or_default(), e));
                    }
                }
                if !items.is_empty() {
                    break;
                }
            }
            if items.is_empty() {
                let _ = list.Collapse();
                return None;
            }
            let hit = items.iter().find(|(n, _)| norm(n) == want).or_else(|| {
                let mut near = items.iter().filter(|(n, _)| entry_begins(&norm(n), &want));
                near.next().filter(|_| near.next().is_none())
            });
            let picked = hit.is_some_and(|(_, e)| {
                e.GetCurrentPatternAs::<IUIAutomationSelectionItemPattern>(UIA_SelectionItemPatternId)
                    .is_ok_and(|p| p.Select().is_ok())
            });
            std::thread::sleep(std::time::Duration::from_millis(40));
            let _ = list.Collapse();
            if picked {
                return Some(Ok("value"));
            }
            if hit.is_some() {
                return None; // it cannot be picked this way: the keyboard does it
            }
            let names: Vec<String> = items.iter().take(60).map(|(n, _)| n.chars().take(60).collect()).collect();
            Some(Err(format!("options: {}", names.join(" | "))))
        }
    }

    /// The target's focused UIA element: the system focus when it is the
    /// target's (the target is in front), else the element of the target
    /// thread's own focus window (Background mode: the app keeps a focus of
    /// its own while another app is in front).
    fn focused_element(&self, target: TargetBinding) -> Option<IUIAutomationElement> {
        let mine = |e: &IUIAutomationElement| {
            // SAFETY: a current property read on a live element.
            let pid = unsafe { e.CurrentProcessId() }.ok()? as u32;
            (pid == target.pid && probe::start_time(pid) == Some(target.start_time)).then_some(())
        };
        // SAFETY: UIA calls from this thread's client; failures mean "unknown".
        unsafe {
            if let Ok(e) = self.uia.GetFocusedElement()
                && mine(&e).is_some()
            {
                return Some(e);
            }
            let h = super::input::focus_window(target).ok()?;
            let e = self.uia.ElementFromHandle(h).ok()?;
            mine(&e).map(|_| e)
        }
    }
}

/// Echo: the short form of a list entry ("ger" for "germany", "12" for "12 months"). A number has to end where the
/// entry's own ends and no other number may follow: "5" is not "50 or more", "5.5" or "5 to 10".
fn entry_begins(entry: &str, want: &str) -> bool {
    let Some(rest) = entry.strip_prefix(want).filter(|_| !want.is_empty()) else { return false };
    !want.ends_with(|c: char| c.is_numeric())
        || (!rest.starts_with(char::is_alphanumeric) && !rest.contains(char::is_numeric))
}

#[cfg(test)]
mod entry_tests {
    use super::entry_begins;

    #[test]
    fn a_number_is_not_the_start_of_a_larger_one() {
        for (entry, want) in [("germany", "ger"), ("12 months", "12"), ("5 or more", "5"), ("room 5 (free)", "room 5")] {
            assert!(entry_begins(entry, want), "{want} is short for {entry}");
        }
        for (entry, want) in [("50 or more", "5"), ("5.5 inches", "5"), ("5 to 10", "5"), ("room 51", "room 5"), ("1st", "1"), ("any", "")] {
            assert!(!entry_begins(entry, want), "{want} is not {entry}");
        }
    }
}

/// Echo: the shell's own windows inside explorer.exe (taskbars, desktop).
const SHELL_CLASSES: [&str; 4] = ["Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW"];
// (winlist::SHELL_CLASSES, upstream's list, also names "#32769".)

/// More text than this is not read before typing.
const TYPING_TEXT_MAX: i32 = 60_000;

/// The text of a range with plain line ends; None when it is too long.
unsafe fn plain_text(r: &IUIAutomationTextRange) -> Option<String> {
    // SAFETY: a read of a live text range, bounded.
    let t = unsafe { r.GetText(TYPING_TEXT_MAX + 1) }.ok()?.to_string();
    (t.chars().count() <= TYPING_TEXT_MAX as usize).then(|| plain(&t))
}

fn plain(t: &str) -> String {
    t.replace("\r\n", "\n").replace('\r', "\n")
}

impl Accessibility for WinAx {
    fn typing_begins(&mut self, target: TargetBinding) -> bool {
        self.typing = None;
        let Some(e) = self.focused_element(target) else { return false };
        // SAFETY: reads of a live element of the target; what a password field holds is never read.
        self.typing = unsafe {
            if e.CurrentIsPassword().map(|b| b.as_bool()).unwrap_or(true) {
                return false;
            }
            e.GetCurrentPatternAs::<IUIAutomationTextPattern>(UIA_TextPatternId)
                .and_then(|p| p.DocumentRange())
                .ok()
                .and_then(|r| plain_text(&r))
                .map(|t| (e, t))
        };
        self.typing.is_some()
    }

    fn go_on_after(&mut self, typed: &str) -> Result<(), String> {
        let (e, before) = self.typing.as_ref().ok_or("the field is not known")?;
        let typed = plain(typed);
        // SAFETY: reads and a selection on the element the line was typed into; when it is gone, every call fails.
        unsafe {
            if e.CurrentIsPassword().map(|b| b.as_bool()).unwrap_or(true) {
                return Err("the field is a password field now".into());
            }
            let text = e.GetCurrentPatternAs::<IUIAutomationTextPattern>(UIA_TextPatternId).map_err(err("the field is gone"))?;
            let whole = text.DocumentRange().map_err(err("the field's text"))?;
            let now = plain_text(&whole).ok_or("the field's text is not known")?;
            let end = left_as_typed(before, &typed, &now).ok_or("the text there changed")?;
            e.SetFocus().map_err(err("the field's focus"))?;
            let place = whole.Clone().map_err(err("the field's text"))?;
            if now[end..].is_empty() {
                place
                    .MoveEndpointByRange(TextPatternRangeEndpoint_Start, &whole, TextPatternRangeEndpoint_End)
                    .map_err(err("the insertion point"))?;
            } else {
                // Behind the last line of what was typed.
                let last = typed.rsplit('\n').next().filter(|l| !l.is_empty()).ok_or("the place is not clear")?;
                let found = whole.FindText(&BSTR::from(last), true, false).map_err(err("the place"))?;
                place
                    .MoveEndpointByRange(TextPatternRangeEndpoint_Start, &found, TextPatternRangeEndpoint_End)
                    .and_then(|_| place.MoveEndpointByRange(TextPatternRangeEndpoint_End, &found, TextPatternRangeEndpoint_End))
                    .map_err(err("the insertion point"))?;
            }
            place.Select().map_err(err("the insertion point"))?;
            // Where it really is now: what stands before it, and nothing selected.
            let at = text.GetSelection().and_then(|s| s.GetElement(0)).map_err(err("the insertion point"))?;
            let to = whole.Clone().map_err(err("the field's text"))?;
            to.MoveEndpointByRange(TextPatternRangeEndpoint_End, &at, TextPatternRangeEndpoint_Start)
                .map_err(err("the insertion point"))?;
            let selected = plain_text(&at).ok_or("the insertion point is not known")?;
            if plain_text(&to).as_deref() != Some(&now[..end]) || !selected.is_empty() {
                return Err("the insertion point did not go there".into());
            }
        }
        Ok(())
    }

    /// Echo: the window in front (and a Store app's CoreWindow inside it)
    /// answers WM_NULL only after its thread has handled the input queued
    /// before it. Bounded so a hung app costs at most SETTLE_TIMEOUT_MS.
    fn settle_input(&mut self) -> bool {
        use windows::Win32::Foundation::{LPARAM, WPARAM};
        use windows::Win32::UI::WindowsAndMessaging::{
            GetForegroundWindow, SMTO_ABORTIFHUNG, SendMessageTimeoutW, WM_NULL,
        };
        const SETTLE_TIMEOUT_MS: u32 = 300;
        // SAFETY: WM_NULL carries no data; a stale handle fails harmlessly.
        unsafe {
            let front = GetForegroundWindow();
            if front.0.is_null() {
                return false;
            }
            let (_, inner) = probe::owner_of(front);
            let mut ok = true;
            for h in [front, probe::hwnd(inner)] {
                let mut out = 0usize;
                ok &= SendMessageTimeoutW(
                    h,
                    WM_NULL,
                    WPARAM(0),
                    LPARAM(0),
                    SMTO_ABORTIFHUNG,
                    SETTLE_TIMEOUT_MS,
                    Some(&mut out),
                )
                .0 != 0;
                if inner == front.0 as isize {
                    break;
                }
            }
            ok
        }
    }

    fn can_fill(&self) -> bool {
        true
    }

    /// Echo: set a field's value the way a screen reader would. The page or app
    /// gets its usual change events; what does not take it gets the keyboard.
    fn fill(&mut self, target: TargetBinding, element: &AxElement, text: &str) -> Result<&'static str, String> {
        let start = probe::memo_start_time();
        let found = uia::locate(&self.last, element, &start, target).ok_or("stale_target")?.clone();
        if found.is_password {
            return Err("secure text fields are never filled by name".into());
        }
        let live = self.store.get(found.handle).ok_or("stale_target")?.clone();
        // SAFETY: pattern calls on a live, non-password element of the bound target.
        unsafe {
            if element.role == "radio" {
                let p = live
                    .GetCurrentPatternAs::<IUIAutomationSelectionItemPattern>(UIA_SelectionItemPatternId)
                    .map_err(err("fill"))?;
                if p.CurrentIsSelected().map(|b| b.as_bool()).unwrap_or(false) {
                    return Ok("same");
                }
                p.Select().map_err(err("fill"))?;
                return Ok("value");
            }
            if matches!(element.role.as_str(), "checkbox" | "button") {
                let p = live.GetCurrentPatternAs::<IUIAutomationTogglePattern>(UIA_TogglePatternId).map_err(err("fill"))?;
                let want = !matches!(text.trim().to_lowercase().as_str(), "" | "no" | "off" | "false" | "0" | "unchecked");
                if (p.CurrentToggleState().map(|s| s.0).unwrap_or(0) == 1) == want {
                    return Ok("same");
                }
                p.Toggle().map_err(err("fill"))?;
                return Ok("value");
            }
            if element.role == "field" {
                if let Some(done) = self.date_field(&live, text) {
                    return done;
                }
            }
            let same = |v: String| v.replace("\r\n", "\n").trim_end() == text.replace("\r\n", "\n").trim_end();
            if let Ok(p) = live.GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId) {
                if p.CurrentValue().is_ok_and(|v| same(v.to_string())) {
                    return Ok("same");
                }
                if !p.CurrentIsReadOnly().map(|b| b.as_bool()).unwrap_or(true) && p.SetValue(&BSTR::from(text)).is_ok() {
                    for _ in 0..8 {
                        std::thread::sleep(std::time::Duration::from_millis(15));
                        if p.CurrentValue().is_ok_and(|v| same(v.to_string())) {
                            return Ok("value");
                        }
                    }
                }
            }
            if let (Ok(n), Ok(p)) = (
                text.trim().replace(',', ".").parse::<f64>(),
                live.GetCurrentPatternAs::<IUIAutomationRangeValuePattern>(UIA_RangeValuePatternId),
            ) {
                let holds = || p.CurrentValue().is_ok_and(|v| (v - n).abs() < 1e-6);
                if holds() {
                    return Ok("same");
                }
                if p.SetValue(n).is_ok() {
                    for _ in 0..8 {
                        std::thread::sleep(std::time::Duration::from_millis(15));
                        if holds() {
                            return Ok("value");
                        }
                    }
                }
            }
            if element.role == "combobox" {
                if let Some(done) = self.choose(&live, text) {
                    return done;
                }
            }
            live.SetFocus().map_err(err("fill"))?;
        }
        Ok("focus")
    }

    fn fill_parts(&mut self, target: TargetBinding, boxes: &[&AxElement], text: &str) -> Option<Result<&'static str, String>> {
        let start = probe::memo_start_time();
        let read = |e: &&AxElement| {
            let found = uia::locate(&self.last, e, &start, target).filter(|f| !f.is_password)?;
            Self::date_box(self.store.get(found.handle)?)
        };
        // Every one of them, or it is not known what the field is.
        uia::date_boxes(&boxes.iter().map(read).collect::<Option<Vec<_>>>()?, text)
    }

    /// Echo: role and name of the target's focused element; never a value,
    /// and a password field gives its role only.
    fn focus(&mut self, target: TargetBinding) -> Option<FocusInfo> {
        let e = self.focused_element(target)?;
        // SAFETY: current property reads on a live element of the target.
        unsafe {
            let control_type = e.CurrentControlType().map(|c| c.0).unwrap_or(0);
            let is_password = e.CurrentIsPassword().map(|b| b.as_bool()).unwrap_or(true);
            let editable = control_type == uia::control::DOCUMENT
                && !is_password
                && e.GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
                    .and_then(|p| p.CurrentIsReadOnly())
                    .is_ok_and(|b| !b.as_bool());
            let el = UiaElement {
                control_type,
                is_password,
                editable,
                name: if is_password {
                    String::new()
                } else {
                    e.CurrentName().map(|s| s.to_string()).unwrap_or_default()
                },
                class_name: e.CurrentClassName().map(|s| s.to_string()).unwrap_or_default(),
                ..Default::default()
            };
            Some(uia::focus_info(&el))
        }
    }

    fn tree(&mut self, target: TargetBinding, region: [f64; 4], frame: [u32; 2]) -> Result<Vec<AxNode>, String> {
        self.store.clear();
        self.asks = MAX_ASKS;
        self.last.clear();
        if probe::start_time(target.pid) != Some(target.start_time) {
            return Err("uia: the target app exited".into());
        }
        // Only the target's own top-level windows: no other process is read.
        // File Explorer's desktop and taskbars are left out (winlist::ax_windows).
        let windows = probe::windows();
        let classes: Vec<(isize, String)> = winlist::paint_order(&windows, target)
            .into_iter()
            .rev()
            .map(|(hwnd, _)| (hwnd, probe::class_name(probe::hwnd(hwnd))))
            .collect();
        let classes: Vec<(isize, &str)> = classes.iter().map(|(h, c)| (*h, c.as_str())).collect();
        // Echo: explorer.exe also owns the taskbar and the desktop. Reading
        // them on every Explorer step cost 5-8 s per action (measured); they
        // are read only when one of them is the window in front.
        // SAFETY: no arguments; returns a handle or null.
        let front = unsafe { windows::Win32::UI::WindowsAndMessaging::GetForegroundWindow() };
        // The desktop's icons can sit in WorkerW while Progman is in front
        // (or the other way round): with either in front, read them all
        // (upstream's folder-window rule would leave the desktop out then).
        let desktop_in_front = matches!(probe::class_name(front).as_str(), "Progman" | "WorkerW");
        let owners = probe::owners(front);
        let read = if desktop_in_front {
            classes.iter().map(|(h, _)| *h).collect()
        } else {
            let list = winlist::ax_windows(&classes);
            // `list` is sorted topmost-first (paint_order().rev()). When the
            // foreground window itself is in `list`, walk only it and any menus
            // or popups floating above it — skip buried background windows of
            // the same PID (e.g. 3 extra background Explorer windows). What the
            // front window belongs to stays: a browser's find bar is a window
            // of its own, and with the keyboard in it the page was not listed.
            winlist::front_and_owners(list, front.0 as isize, &owners)
        };
        let (mut above, mut behind): (Vec<[i64; 4]>, bool) = (Vec::new(), false);
        for hwnd in read {
            let h = probe::hwnd(hwnd);
            if h != front && SHELL_CLASSES.contains(&probe::class_name(h).as_str()) && !desktop_in_front {
                continue;
            }
            // A Store app is read from its CoreWindow: the frame around it
            // belongs to the frame host, and to_ax drops other processes' nodes.
            let (pid, root) = probe::owner_of(probe::hwnd(hwnd));
            if pid != target.pid {
                continue; // changed owner between the list and the read
            }
            // SAFETY: a window of the target, checked just above.
            let root = match unsafe { self.uia.ElementFromHandleBuildCache(probe::hwnd(root), &self.cache) } {
                Ok(r) => r,
                Err(_) => continue, // closed between the list and the read
            };
            let mut e = self.read(&root, false, 0)?;
            map_rects(&mut e, region, frame);
            if behind && owners.contains(&hwnd) {
                uia::drop_covered(&mut e, &above);
            }
            behind |= h == front;
            above.push(e.rect);
            self.last.push(e);
        }
        // Keys in Background go to the target's focus window even while
        // another app is in front (UIA then reports no keyboard focus).
        if let Ok(h) = super::input::focus_window(target) {
            for e in &mut self.last {
                uia::mark_focus_window(e, h.0 as isize);
            }
        }
        let start = probe::memo_start_time();
        Ok(self.last.iter().map(|e| uia::to_ax(e, &start)).collect())
    }

    fn act(&mut self, target: TargetBinding, element: &AxElement, action: &AxAction) -> Result<&'static str, String> {
        let start = probe::memo_start_time();
        let found = uia::locate(&self.last, element, &start, target)
            .ok_or("stale_target")?
            .clone();
        let live = self.store.get(found.handle).ok_or("stale_target")?.clone();
        let mut e = found;
        e.patterns = Self::patterns(&live);
        // The current text, to append to (never read for a password field:
        // plan_act refuses those before anything is read or written).
        let current = if matches!(action, AxAction::Insert(_)) && !e.is_password {
            // SAFETY: ValuePattern on a live, non-password element of the target.
            unsafe {
                let p = live
                    .GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
                    .ok();
                if let Some(p) = &p
                    && p.CurrentIsReadOnly().map(|b| b.as_bool()).unwrap_or(true)
                {
                    return Err("bad_command: the field is read-only".into());
                }
                p.and_then(|p| p.CurrentValue().ok()).map(|v| v.to_string())
            }
        } else {
            None
        };
        let act = uia::plan_act(&e, action, current.as_deref(), self.background)?;
        // SAFETY: pattern calls on a live element of the bound target.
        unsafe {
            match &act {
                UiaAct::Invoke => live
                    .GetCurrentPatternAs::<IUIAutomationInvokePattern>(UIA_InvokePatternId)
                    .and_then(|p| p.Invoke()),
                UiaAct::Toggle => live
                    .GetCurrentPatternAs::<IUIAutomationTogglePattern>(UIA_TogglePatternId)
                    .and_then(|p| p.Toggle()),
                UiaAct::Select => live
                    .GetCurrentPatternAs::<IUIAutomationSelectionItemPattern>(UIA_SelectionItemPatternId)
                    .and_then(|p| p.Select()),
                UiaAct::Expand => live
                    .GetCurrentPatternAs::<IUIAutomationExpandCollapsePattern>(UIA_ExpandCollapsePatternId)
                    .and_then(|p| p.Expand()),
                UiaAct::DefaultAction => live
                    .GetCurrentPatternAs::<IUIAutomationLegacyIAccessiblePattern>(UIA_LegacyIAccessiblePatternId)
                    .and_then(|p| p.DoDefaultAction()),
                UiaAct::Focus => live.SetFocus(),
                UiaAct::SetValue(v) => live
                    .GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
                    .and_then(|p| p.SetValue(&BSTR::from(v.as_str()))),
            }
        }
        .map_err(err("act"))?;
        Ok(act.via())
    }
}

#[cfg(test)]
mod echo_focus_probe {
    /// Manual: what the client reports for the app in front right now.
    #[test]
    #[ignore]
    fn print_the_front_apps_focus() {
        use freefall_client_core::backend::Accessibility;
        use freefall_client_core::privacy::ProcessProbe;
        super::super::init().unwrap();
        let front = super::super::probe::WinProbe.frontmost();
        eprintln!("front: {front:?}");
        let mut ax = super::WinAx::new(false).unwrap();
        eprintln!("focus: {:?}", front.and_then(|b| ax.focus(b)));
    }
}

#[cfg(test)]
mod echo_table_probe {
    /// Manual: the element table the brain gets for a running app.
    /// ECHO_PROBE_PID=<pid> cargo test ... print_an_apps_table -- --ignored --nocapture
    #[test]
    #[ignore]
    fn print_an_apps_table() {
        use freefall_client_core::backend::Accessibility;
        use freefall_client_core::privacy::{TargetBinding, element_table};
        super::super::init().unwrap();
        let pid: u32 = std::env::var("ECHO_PROBE_PID").unwrap().parse().unwrap();
        let target = TargetBinding {
            pid,
            start_time: super::super::probe::start_time(pid).unwrap(),
        };
        let mut ax = super::WinAx::new(false).unwrap();
        let t0 = std::time::Instant::now();
        let tree = ax.tree(target, [0.0, 0.0, 2560.0, 1440.0], [1280, 720]).unwrap();
        let read = t0.elapsed();
        let (table, truncated) = element_table(&tree, target, [1280, 720]);
        eprintln!("read {read:?}, {} elements, truncated {truncated}", table.len());
        for e in table {
            eprintln!("#{:?} {} {:?} {:?} {:?}", e.n, e.role, e.title, e.label, e.value);
        }
    }
}
