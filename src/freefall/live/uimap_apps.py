"""What the map explorer has to know about an app before it starts: its program, how to open a fresh window that holds
nothing of the user's, where its settings are kept, and the few controls a person has reviewed. An app that is not
listed is never explored: its open window would be the user's own.
"""
from __future__ import annotations

import dataclasses
import os
from pathlib import Path

from .uimap import fold
from .uimap_keys import SENDERS


@dataclasses.dataclass(frozen=True)
class App:
    exe: str  # the program's file name, lower case
    start: tuple[str, ...] = ()  # {tmp} = a new empty folder
    settings: tuple[str, ...] = ()  # files, with %VARIABLES% and * allowed
    registry: tuple[str, ...] = ()  # keys below HKEY_CURRENT_USER
    known: tuple[str, ...] = ()  # each only opens a window or a page one can leave again
    windows: tuple[str, ...] = ()  # window classes that are this app, when its program also owns others
    web_ui: bool = False
    private_tabs: bool = False
    nav_only: bool = False
    store_app: bool = False  # its window belongs to Windows' frame program


APPS = {
    "mspaint": App("mspaint.exe", ("mspaint.exe",), ("%LOCALAPPDATA%/Packages/Microsoft.Paint_*/Settings/*", "%LOCALAPPDATA%/Packages/Microsoft.Paint_*/LocalState/*"),
                   (r"Software\Microsoft\Windows\CurrentVersion\Applets\Paint",),
                   ("Image properties", "Resize and skew", "Propiedades de imagen", "Propiedades de la imagen")),
    "clock": App("time.exe", ("ms-clock:",), ("%LOCALAPPDATA%/Packages/Microsoft.WindowsAlarms_*/Settings/*", "%LOCALAPPDATA%/Packages/Microsoft.WindowsAlarms_*/LocalState/*"),
                 store_app=True),
    "explorer": App("explorer.exe", ("explorer.exe", "{tmp}"), (), (r"Software\Microsoft\Windows\CurrentVersion\Explorer\CabinetState",
                                                                    r"Software\Microsoft\Windows\CurrentVersion\Explorer\Modules"),
                    ("Options", "Opciones"), ("CabinetWClass",), private_tabs=True),
    # A profile of its own in an empty folder: none of the user's settings, files or extensions are even loaded.
    "code": App("code.exe", ("%LOCALAPPDATA%/Programs/Microsoft VS Code/Code.exe", "--new-window", "--user-data-dir={tmp}", "--extensions-dir={tmp}/ext",
                             "--skip-welcome", "--skip-release-notes", "--disable-telemetry", "--force-renderer-accessibility"),
                ("%APPDATA%/Code/User/settings.json", "%APPDATA%/Code/User/keybindings.json"),
                (), ("Explorer", "Search", "Source Control"), web_ui=True, private_tabs=True),
    # Settings of its own in the empty folder, as the tester does; only its window layout is still the user's.
    "vlc": App("vlc.exe", ("%ProgramFiles%/VideoLAN/VLC/vlc.exe", "--no-one-instance", "--no-qt-privacy-ask", "--no-qt-updates-notif", "--config={tmp}/vlcrc"),
               ("%APPDATA%/vlc/vlcrc", "%APPDATA%/vlc/vlc-qt-interface.ini")),
    "notepad": App("notepad.exe", ("notepad.exe",), ("%LOCALAPPDATA%/Packages/Microsoft.WindowsNotepad_*/Settings/*",), private_tabs=True),
    "calculator": App("calculatorapp.exe", ("calculator:",), ("%LOCALAPPDATA%/Packages/Microsoft.WindowsCalculator_*/Settings/*",), store_app=True),
    "settings": App("systemsettings.exe", ("ms-settings:",), store_app=True, nav_only=True),
}
# What the crawler of 2026-12-18 changed. Watched for every app, after every press: any difference ends the run.
WINDOWS_KEYS = (r"Software\Microsoft\Windows\CurrentVersion\Themes", r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced",
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\StuckRects3", r"Control Panel\Desktop", r"Control Panel\Colors",
                r"AppEvents\Schemes", r"Software\Microsoft\Windows\DWM", r"Software\Microsoft\Windows\CurrentVersion\Run")
# Windows of these classes are never the app's: the taskbar, the desktop, the Start menu.
NEVER = frozenset({"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW", "Windows.UI.Core.CoreWindow", "NotifyIconOverflowWindow",
                   "TopLevelWindowForOverflowXamlIsland", "XamlExplorerHostIslandWindow", "ForegroundStaging", "SysShadow", "tooltips_class32", "IME", "MSCTFIME UI"})
# Never explored: password managers, banks, chat and mail hold the user's life; terminals and Regedit run things.
REFUSED = frozenset({"keepass.exe", "keepassxc.exe", "1password.exe", "bitwarden.exe", "regedit.exe", "cmd.exe", "powershell.exe", "pwsh.exe",
                     "windowsterminal.exe", "whatsapp.exe", "whatsapp.root.exe", "telegram.exe", "signal.exe", "discord.exe", "slack.exe", "outlook.exe", "olk.exe",
                     "ms-teams.exe", "taskmgr.exe", "mmc.exe", "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe"}) | {f"{x}.exe" for x in SENDERS}


def app(name: str) -> App:
    from .app_maps import canonical_app

    key = canonical_app(name)
    return APPS.get(key) or App(key + ".exe")


def known(a: App) -> frozenset[str]:
    return frozenset(map(fold, a.known))


def paths(a: App) -> list[Path]:
    """The settings files that exist now."""
    out: list[Path] = []
    for pattern in a.settings:
        p = os.path.expandvars(pattern).replace("\\", "/")
        if "*" not in p:
            out += [Path(p)] if Path(p).is_file() else []
            continue
        anchor = Path(p.split("*")[0]).parent if not p.split("*")[0].endswith("/") else Path(p.split("*")[0])
        try:
            out += [x for x in sorted(anchor.glob(p[len(anchor.as_posix()):].lstrip("/"))) if x.is_file()][:200]
        except OSError:
            continue
    return out
