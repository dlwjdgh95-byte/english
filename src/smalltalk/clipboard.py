"""Windows 클립보드에서 글자 읽기 (PowerShell 파이프가 한글을 깨뜨리는 문제를 피하려고)."""

from __future__ import annotations

import sys


def read_clipboard() -> str:
    if sys.platform != "win32":
        raise RuntimeError("클립보드 읽기는 Windows 에서만 됩니다. 파일 경로를 주세요.")
    import ctypes
    from ctypes import wintypes

    CF_UNICODETEXT = 13
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.GetClipboardData.restype = wintypes.HANDLE
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    if not user32.OpenClipboard(None):
        raise RuntimeError("클립보드를 열 수 없습니다.")
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            raise RuntimeError("클립보드에 글자가 없습니다.")
        ptr = kernel32.GlobalLock(handle)
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()
