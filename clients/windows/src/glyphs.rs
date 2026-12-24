//! Echo: icons whose name is a sign of an icon font. Many Windows programs name a button with the private-use
//! character it is drawn with ("\u{E74D}" for a trash can): nothing to a reader, but in a known font each sign has one
//! meaning. The Windows signs come from Windows itself: the `Windows.UI.Xaml.Controls.Symbol` names, matched to Segoe
//! MDL2 Assets and Segoe Fluent Icons by the shape of the sign, and some checked by eye. Web pages use other fonts under
//! the same numbers, so there only the range that belongs to Font Awesome is read. An unknown sign gets no name.

/// Segoe MDL2 Assets and Segoe Fluent Icons.
const SEGOE: &[(u32, &str)] = &[
    (0xE700, "menu"), (0xE701, "wifi"), (0xE702, "bluetooth"), (0xE706, "brightness"), (0xE707, "map"),
    (0xE708, "moon"), (0xE70D, "down arrow"), (0xE70E, "up arrow"), (0xE70F, "edit"), (0xE710, "add"),
    (0xE711, "close"), (0xE712, "more options"), (0xE713, "settings"), (0xE714, "video"), (0xE715, "mail"),
    (0xE716, "people"), (0xE717, "phone"), (0xE718, "pin"), (0xE719, "shop"), (0xE71A, "stop"), (0xE71B, "link"),
    (0xE71C, "filter"), (0xE71D, "all apps"), (0xE71E, "search"), (0xE71F, "zoom out"), (0xE720, "microphone"),
    (0xE721, "search"), (0xE722, "camera"), (0xE723, "attach file"), (0xE724, "send"), (0xE729, "page"),
    (0xE72A, "forward arrow"), (0xE72B, "back arrow"), (0xE72C, "refresh"), (0xE72D, "share"), (0xE72E, "lock"),
    (0xE730, "security report"), (0xE733, "block"), (0xE734, "star"), (0xE735, "favorite star"), (0xE738, "remove"),
    (0xE73E, "check mark"), (0xE73F, "exit full screen"), (0xE740, "full screen"), (0xE749, "print"),
    (0xE74A, "up arrow"), (0xE74D, "delete"), (0xE74E, "save"), (0xE74F, "mute"), (0xE753, "cloud"),
    (0xE75C, "eraser"), (0xE762, "bullets"), (0xE765, "keyboard"), (0xE767, "volume"), (0xE768, "play"),
    (0xE769, "pause"), (0xE76B, "left arrow"), (0xE76C, "right arrow"), (0xE76E, "emoji"), (0xE774, "globe"),
    (0xE777, "refresh"), (0xE778, "hang up"), (0xE779, "contact info"), (0xE77A, "un pin"), (0xE77B, "contact"),
    (0xE77C, "memo"), (0xE77F, "paste"), (0xE780, "phone book"), (0xE783, "error"), (0xE785, "unlock"),
    (0xE786, "slide show"), (0xE787, "calendar"), (0xE78A, "trim"), (0xE78B, "new window"), (0xE78C, "save local"),
    (0xE790, "color palette"), (0xE7A6, "redo"), (0xE7A7, "undo"), (0xE7A8, "crop"), (0xE7AA, "pictures"),
    (0xE7AC, "open with"), (0xE7AD, "rotate"), (0xE7B3, "view"), (0xE7B5, "set lock screen"), (0xE7B7, "map pin"),
    (0xE7BA, "warning"), (0xE7C1, "flag"), (0xE7C3, "document"), (0xE7C5, "browse photos"), (0xE7C9, "pointer"),
    (0xE7E6, "highlight"), (0xE7E8, "power"), (0xE7EE, "other user"), (0xE7EF, "administrator"), (0xE7F0, "captions"),
    (0xE7F4, "monitor"), (0xE7F5, "speaker"), (0xE7F6, "headphones"), (0xE7FC, "game controller"), (0xE804, "car"),
    (0xE80F, "home"), (0xE819, "map pin"), (0xE81B, "flag"), (0xE81C, "history"), (0xE81D, "target"),
    (0xE823, "clock"), (0xE82D, "dictionary"), (0xE838, "open folder"), (0xE840, "pin"), (0xE890, "view"),
    (0xE892, "previous"), (0xE893, "next"), (0xE894, "close"), (0xE895, "sync"), (0xE896, "download"),
    (0xE897, "help"), (0xE898, "upload"), (0xE899, "emoji"), (0xE89A, "two page"), (0xE89B, "leave chat"),
    (0xE89C, "mail forward"), (0xE89E, "rotate camera"), (0xE89F, "open pane"), (0xE8A0, "close pane"),
    (0xE8A1, "preview link"), (0xE8A2, "attach camera"), (0xE8A3, "zoom in"), (0xE8A4, "bookmarks"),
    (0xE8A5, "document"), (0xE8A6, "protected document"), (0xE8A7, "open in new window"), (0xE8A8, "mail filled"),
    (0xE8A9, "view all"), (0xE8AA, "video chat"), (0xE8AB, "switch"), (0xE8AC, "rename"), (0xE8AD, "go"),
    (0xE8AF, "remote"), (0xE8B1, "shuffle"), (0xE8B3, "select all"), (0xE8B4, "orientation"), (0xE8B5, "import"),
    (0xE8B6, "import all"), (0xE8B7, "folder"), (0xE8B8, "web cam"), (0xE8B9, "pictures"), (0xE8BA, "caption"),
    (0xE8BB, "close"), (0xE8BC, "show results"), (0xE8BD, "message"), (0xE8BF, "calendar day"),
    (0xE8C0, "calendar week"), (0xE8C1, "character"), (0xE8C2, "mail reply all"), (0xE8C3, "read"),
    (0xE8C4, "show bcc"), (0xE8C5, "hide bcc"), (0xE8C6, "cut"), (0xE8C7, "bank card"), (0xE8C8, "copy"),
    (0xE8C9, "important"), (0xE8CA, "mail reply"), (0xE8CB, "sort"), (0xE8CD, "disconnect drive"),
    (0xE8CE, "map drive"), (0xE8CF, "contact presence"), (0xE8D0, "priority"), (0xE8D1, "go to today"),
    (0xE8D2, "font"), (0xE8D3, "font color"), (0xE8D4, "contact"), (0xE8D5, "folder"), (0xE8D6, "audio"),
    (0xE8D7, "permissions"), (0xE8D8, "disable updates"), (0xE8D9, "remove from favorites"), (0xE8DA, "open local"),
    (0xE8DB, "italic"), (0xE8DC, "underline"), (0xE8DD, "bold"), (0xE8DE, "move to folder"),
    (0xE8DF, "like or dislike"), (0xE8E0, "dislike"), (0xE8E1, "like"), (0xE8E2, "align right"),
    (0xE8E3, "align center"), (0xE8E4, "align left"), (0xE8E5, "open file"), (0xE8E6, "clear selection"),
    (0xE8E7, "font decrease"), (0xE8E8, "font increase"), (0xE8E9, "font size"), (0xE8EA, "cell phone"),
    (0xE8EB, "share again"), (0xE8EC, "tag"), (0xE8ED, "repeat one"), (0xE8EE, "repeat all"), (0xE8EF, "calculator"),
    (0xE8F0, "directions"), (0xE8F1, "library"), (0xE8F3, "post update"), (0xE8F4, "new folder"),
    (0xE8F5, "calendar reply"), (0xE8F6, "stop syncing folder"), (0xE8F7, "sync folder"), (0xE8F8, "block contact"),
    (0xE8F9, "switch apps"), (0xE8FA, "add friend"), (0xE8FB, "check mark"), (0xE8FC, "go to start"),
    (0xE8FD, "list"), (0xE8FE, "scan"), (0xE8FF, "preview"), (0xE904, "zero bars"), (0xE905, "one bar"),
    (0xE906, "two bars"), (0xE907, "three bars"), (0xE908, "four bars"), (0xE909, "world"), (0xE90A, "comment"),
    (0xE90B, "music info"), (0xE90C, "dock left"), (0xE90D, "dock right"), (0xE90E, "dock bottom"),
    (0xE90F, "repair"), (0xE910, "account"), (0xE912, "manage"), (0xE913, "street"), (0xE917, "clock"),
    (0xE91B, "photo"), (0xE921, "minimize"), (0xE922, "maximize"), (0xE923, "restore window"), (0xE92E, "keyboard"),
    (0xE943, "code"), (0xE946, "information"), (0xE947, "close"), (0xE948, "add"), (0xE949, "remove"),
    (0xE96D, "up arrow"), (0xE96E, "down arrow"), (0xE96F, "left arrow"), (0xE970, "right arrow"),
    (0xE972, "down arrow"), (0xE973, "left arrow"), (0xE974, "right arrow"), (0xE97B, "tile"),
    (0xE990, "game console"), (0xE995, "volume"), (0xE9CE, "help"), (0xE9D2, "chart"), (0xE9D9, "activity"),
    (0xE9E9, "adjust sliders"), (0xE9F5, "processing gears"), (0xEA0D, "administrator"), (0xEA37, "list"),
    (0xEA39, "error"), (0xEA4B, "dock left"), (0xEA4C, "dock right"), (0xEA80, "light bulb"),
    (0xEA86, "puzzle piece"), (0xEA8F, "notifications bell"), (0xEB51, "heart"), (0xEB52, "heart"), (0xEBE8, "bug"),
    (0xEC43, "target"), (0xEC4F, "music note"), (0xEC50, "file explorer"), (0xECC8, "add"), (0xECC9, "remove"),
    (0xED25, "open folder"), (0xEDD9, "left arrow"), (0xEDDA, "right arrow"), (0xEDDB, "up arrow"),
    (0xEDDC, "down arrow"), (0xF12B, "folder"),
];

/// Font Awesome 4 and 5, the signs whose number and meaning did not change.
const AWESOME: &[(u32, &str)] = &[
    (0xF000, "glass"), (0xF001, "music"), (0xF002, "search"), (0xF003, "envelope"), (0xF004, "heart"),
    (0xF005, "star"), (0xF006, "star"), (0xF007, "user"), (0xF008, "film"), (0xF00A, "grid"), (0xF00B, "list"),
    (0xF00C, "check mark"), (0xF00D, "close"), (0xF00E, "zoom in"), (0xF010, "zoom out"), (0xF011, "power"),
    (0xF013, "settings"), (0xF014, "trash delete"), (0xF015, "home"), (0xF017, "clock"), (0xF019, "download"),
    (0xF01E, "repeat"), (0xF021, "refresh"), (0xF023, "lock"), (0xF024, "flag"), (0xF025, "headphones"),
    (0xF026, "mute"), (0xF027, "volume down"), (0xF028, "volume up"), (0xF02B, "tag"), (0xF02C, "tags"),
    (0xF02D, "book"), (0xF02E, "bookmark"), (0xF02F, "print"), (0xF030, "camera"), (0xF031, "font"), (0xF032, "bold"),
    (0xF033, "italic"), (0xF036, "align left"), (0xF037, "align center"), (0xF038, "align right"), (0xF03A, "list"),
    (0xF03D, "video camera"), (0xF03E, "picture"), (0xF040, "pencil edit"), (0xF041, "map pin"), (0xF044, "edit"),
    (0xF045, "share"), (0xF048, "previous"), (0xF049, "rewind"), (0xF04A, "rewind"), (0xF04B, "play"),
    (0xF04C, "pause"), (0xF04D, "stop"), (0xF04E, "fast forward"), (0xF050, "fast forward"), (0xF051, "next"),
    (0xF052, "eject"), (0xF053, "left arrow"), (0xF054, "right arrow"), (0xF055, "add"), (0xF056, "minus"),
    (0xF057, "close"), (0xF058, "check mark"), (0xF059, "help"), (0xF05A, "information"), (0xF05E, "block"),
    (0xF060, "left arrow"), (0xF061, "right arrow"), (0xF062, "up arrow"), (0xF063, "down arrow"), (0xF064, "share"),
    (0xF065, "expand"), (0xF066, "compress"), (0xF067, "plus add"), (0xF068, "minus"), (0xF06A, "error"),
    (0xF06B, "gift"), (0xF06E, "eye view"), (0xF070, "eye hide"), (0xF071, "warning"), (0xF072, "plane"),
    (0xF073, "calendar"), (0xF074, "shuffle"), (0xF075, "comment"), (0xF077, "up arrow"), (0xF078, "down arrow"),
    (0xF079, "retweet"), (0xF07A, "shopping cart"), (0xF07B, "folder"), (0xF07C, "open folder"),
    (0xF080, "bar chart"), (0xF082, "facebook"), (0xF083, "camera"), (0xF084, "key"), (0xF085, "settings"),
    (0xF086, "comments"), (0xF087, "thumbs up"), (0xF088, "thumbs down"), (0xF08B, "sign out"),
    (0xF08E, "open in new window"), (0xF090, "sign in"), (0xF093, "upload"), (0xF095, "phone"), (0xF099, "twitter"),
    (0xF09A, "facebook"), (0xF09B, "github"), (0xF09C, "unlock"), (0xF09D, "credit card"), (0xF09E, "rss feed"),
    (0xF0A2, "notifications bell"), (0xF0A8, "left arrow"), (0xF0A9, "right arrow"), (0xF0AA, "up arrow"),
    (0xF0AB, "down arrow"), (0xF0AC, "globe"), (0xF0AD, "wrench tools"), (0xF0B0, "filter"), (0xF0B1, "briefcase"),
    (0xF0B2, "full screen"), (0xF0C0, "users"), (0xF0C1, "link"), (0xF0C2, "cloud"), (0xF0C4, "cut"),
    (0xF0C5, "copy"), (0xF0C6, "attach file"), (0xF0C7, "save"), (0xF0C9, "menu"), (0xF0CA, "bullet list"),
    (0xF0CB, "numbered list"), (0xF0CC, "strikethrough"), (0xF0CD, "underline"), (0xF0CE, "table"),
    (0xF0D0, "magic wand"), (0xF0D1, "truck"), (0xF0D7, "down arrow"), (0xF0D8, "up arrow"), (0xF0D9, "left arrow"),
    (0xF0DA, "right arrow"), (0xF0DC, "sort"), (0xF0E0, "envelope"), (0xF0E1, "linkedin"), (0xF0E2, "undo"),
    (0xF0E5, "comment"), (0xF0E6, "comments"), (0xF0E7, "lightning"), (0xF0EA, "paste"),
    (0xF0F3, "notifications bell"),
];

fn private(c: char) -> bool {
    matches!(c as u32, 0xE000..=0xF8FF | 0xF0000..=0x10FFFD)
}

pub fn has_glyph(name: &str) -> bool {
    name.chars().any(private)
}

fn meaning(c: char, framework: &str) -> Option<&'static str> {
    let table = match framework {
        "XAML" | "WPF" | "WinForm" | "Win32" | "DirectUI" => SEGOE,
        "Chrome" | "Gecko" => AWESOME,
        _ => return None,
    };
    table.binary_search_by_key(&(c as u32), |e| e.0).ok().map(|i| table[i].1)
}

/// The name to tell for `name` in a program of this UI framework (UIA FrameworkId): the words in it without the
/// signs, or what its only sign means ("delete icon"), or nothing.
pub fn plain(name: &str, framework: &str) -> String {
    if !has_glyph(name) {
        return name.to_string();
    }
    let words = name.split(|c: char| private(c) || c.is_whitespace()).filter(|w| !w.is_empty()).collect::<Vec<_>>().join(" ");
    if words.chars().any(char::is_alphanumeric) {
        return words;
    }
    let mut signs = name.chars().filter(|c| private(*c));
    match (signs.next().and_then(|c| meaning(c, framework)), signs.next()) {
        (Some(means), None) => format!("{means} icon"),
        _ => String::new(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_sign_of_an_icon_font_is_told_as_what_it_means() {
        assert_eq!(plain("\u{E74D}", "XAML"), "delete icon");
        assert_eq!(plain(" \u{E724} ", "WPF"), "send icon");
        assert_eq!(plain("\u{F002}", "Chrome"), "search icon");
        assert_eq!(plain("News \u{E208}", "Chrome"), "News");
        assert_eq!(plain("Don't save", "XAML"), "Don't save");
        assert_eq!(plain("two  spaces stay", "XAML"), "two  spaces stay");
    }

    #[test]
    fn an_unknown_sign_or_another_font_gets_no_name() {
        assert_eq!(plain("\u{E74D}", "Chrome"), ""); // some font of that page
        assert_eq!(plain("\u{E74D}", ""), ""); // nobody says which font
        assert_eq!(plain("\u{E000}", "XAML"), "");
        assert_eq!(plain("\u{E74D}\u{E724}", "XAML"), "");
        assert_eq!(plain("\u{F002}", "XAML"), "");
    }

    #[test]
    fn the_tables_are_sorted() {
        for table in [SEGOE, AWESOME] {
            assert!(table.windows(2).all(|w| w[0].0 < w[1].0));
        }
    }
}
