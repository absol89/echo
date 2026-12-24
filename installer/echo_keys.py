"""Windows DPAPI-encrypted local API key store for Echo.

Keys are encrypted with Windows Data Protection API (CryptProtectData,
CRYPTPROTECT_UI_FORBIDDEN) scoped to the current Windows user account and
stored in `%APPDATA%\\Echo\\keys.dpapi`. API keys are NEVER written in plain
text to files, environment dumps, or logs.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
from pathlib import Path

SUPPORTED_KEYS = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "DEEPSEEK_API_KEY")


def default_store_path() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(base) / "Echo" / "keys.dpapi"


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi_protect(data: bytes) -> bytes:
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(data, len(data))
    in_blob = _DATA_BLOB(len(data), buf)
    out_blob = _DATA_BLOB()
    # CRYPTPROTECT_UI_FORBIDDEN = 0x1
    if not crypt32.CryptProtectData(
        ctypes.byref(in_blob), "Echo API Keys", None, None, None, 0x1, ctypes.byref(out_blob)
    ):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(blob: bytes) -> bytes:
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(blob, len(blob))
    in_blob = _DATA_BLOB(len(blob), buf)
    out_blob = _DATA_BLOB()
    if not crypt32.CryptUnprotectData(
        ctypes.byref(in_blob), None, None, None, None, 0x1, ctypes.byref(out_blob)
    ):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def save_keys(keys: dict[str, str], path: Path | None = None) -> Path:
    """Encrypt and save non-empty supported API keys using Windows DPAPI."""
    target = path or default_store_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    clean = {k: v.strip() for k, v in keys.items() if k in SUPPORTED_KEYS and str(v).strip()}
    raw = json.dumps(clean).encode("utf-8")
    enc = _dpapi_protect(raw)
    tmp = target.with_suffix(".dpapi.tmp")
    tmp.write_bytes(enc)
    os.replace(tmp, target)
    return target


def load_keys(path: Path | None = None) -> dict[str, str]:
    """Decrypt stored API keys for the current Windows user (returns {} if absent)."""
    target = path or default_store_path()
    if not target.is_file():
        return {}
    try:
        raw = _dpapi_unprotect(target.read_bytes())
        data = json.loads(raw.decode("utf-8"))
        if isinstance(data, dict):
            return {k: str(v).strip() for k, v in data.items() if k in SUPPORTED_KEYS and str(v).strip()}
    except Exception:
        return {}
    return {}


def has_required_key(path: Path | None = None) -> bool:
    """One planner key is enough, whichever it is."""
    planners = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY")
    if any(os.environ.get(name, "").strip() for name in planners):
        return True
    saved = load_keys(path)
    return any(saved.get(name) for name in planners)
