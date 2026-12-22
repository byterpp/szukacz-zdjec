"""Keeps the Nextcloud app password encrypted with Windows DPAPI: only this Windows account can read it."""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]


def _dpapi(name: str, data: bytes) -> bytes:
    if sys.platform != "win32":
        raise RuntimeError("hasło można zapisać tylko w Windows")
    buffer = ctypes.create_string_buffer(data, len(data))
    source, out = _Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))), _Blob()
    ui_forbidden = 1
    if not getattr(ctypes.windll.crypt32, name)(ctypes.byref(source), None, None, None, None, ui_forbidden,
                                                ctypes.byref(out)):
        raise OSError("Windows nie odszyfrował hasła. Dodaj serwer jeszcze raz.")
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        ctypes.windll.kernel32.LocalFree(out.data)


def protect(text: str) -> bytes:
    return _dpapi("CryptProtectData", text.encode())


def reveal(data: bytes) -> str:
    return _dpapi("CryptUnprotectData", data).decode()
