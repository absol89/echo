"""Echo: `pc.info`: what this PC is, from Windows itself, without clicking through Settings."""

from __future__ import annotations

import ctypes
import string
import sys


def _reg(path: str, name: str):
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def _gpus() -> list[str]:
    base = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    out = []
    for i in range(12):
        name = _reg(rf"{base}\{i:04d}", "DriverDesc")
        if not name or "basic display" in name.lower() or any(o.startswith(name) for o in out):
            continue
        size = _reg(rf"{base}\{i:04d}", "HardwareInformation.qwMemorySize")
        out.append(name + (f" ({size / 1024**3:.0f} GB)" if isinstance(size, int) and size >= 2**30 else ""))
    return out


def _screens() -> list[str]:
    import win32api

    out = []
    for i in range(16):
        try:
            dev = win32api.EnumDisplayDevices(None, i)
        except Exception:  # noqa: BLE001 - no more of them
            break
        if dev.StateFlags & 1:
            m = win32api.EnumDisplaySettings(dev.DeviceName, -1)
            out.append(f"{m.PelsWidth} x {m.PelsHeight} at {m.DisplayFrequency} Hz")
    return out


def info() -> str:
    if sys.platform != "win32":
        return "only on Windows"
    k = ctypes.windll.kernel32
    nt = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"
    build = str(_reg(nt, "CurrentBuild") or "0")
    name = str(_reg(nt, "ProductName") or "Windows")
    if int(build) >= 22000:
        name = name.replace("Windows 10", "Windows 11")
    kb = ctypes.c_ulonglong()
    k.GetPhysicallyInstalledSystemMemory(ctypes.byref(kb))

    class Mem(ctypes.Structure):
        _fields_ = [("n", ctypes.c_ulong), ("load", ctypes.c_ulong), *((f"v{i}", ctypes.c_ulonglong) for i in range(7))]

    mem = Mem(ctypes.sizeof(Mem))
    k.GlobalMemoryStatusEx(ctypes.byref(mem))
    disks = []
    for d in string.ascii_uppercase:
        if k.GetDriveTypeW(f"{d}:\\") == 3:
            free, total = ctypes.c_ulonglong(), ctypes.c_ulonglong()
            if k.GetDiskFreeSpaceExW(f"{d}:\\", None, ctypes.byref(total), ctypes.byref(free)):
                disks.append(f"{d}: {free.value / 1024**3:.0f} GB free of {total.value / 1024**3:.0f} GB")

    class Power(ctypes.Structure):
        _fields_ = [("ac", ctypes.c_ubyte), ("flag", ctypes.c_ubyte), ("pct", ctypes.c_ubyte), ("x", ctypes.c_ubyte), ("a", ctypes.c_ulong), ("b", ctypes.c_ulong)]

    pw = Power()
    k.GetSystemPowerStatus(ctypes.byref(pw))
    k.GetTickCount64.restype = ctypes.c_ulonglong
    up = k.GetTickCount64() // 60000
    cpu = " ".join(str(_reg(r"HARDWARE\DESCRIPTION\System\CentralProcessor\0", "ProcessorNameString") or "?").split())
    bios = r"HARDWARE\DESCRIPTION\System\BIOS"
    model = next((str(v) for v in (_reg(bios, "SystemProductName"), _reg(bios, "BaseBoardProduct"))
                  if v and not str(v).lower().startswith(("system product", "to be filled", "default"))), "")
    rows = [("Processor", f"{cpu}, {k.GetActiveProcessorCount(0xFFFF)} threads"), ("Graphics card", ", ".join(_gpus())),
            ("Memory", f"{kb.value / 1024**2:.0f} GB installed, {mem.v1 / 1024**3:.0f} GB free now ({mem.load}% used)"),
            ("Windows", f"{name} {_reg(nt, 'DisplayVersion') or ''} (build {build}.{_reg(nt, 'UBR') or 0})"), ("Screen", "; ".join(_screens())),
            ("Disks", "; ".join(disks)), ("Model", model), ("Battery", f"{pw.pct}%" + (", charging" if pw.ac == 1 else "") if pw.pct <= 100 and not pw.flag & 128 else "none"),
            ("On since", f"{up // 1440} d {up // 60 % 24} h {up % 60} min")]
    return "\n".join(f"{a}: {b}" for a, b in rows if b)
