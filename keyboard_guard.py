"""Low-level keyboard guard.

While the privacy cover is active, keyboard input is swallowed so that
Alt+Tab, the Windows key, Ctrl+Esc etc. cannot reveal what is behind the cover.
The emergency exit is a global Ctrl+Alt+Q chord (handled in the hook itself).
When the cover is not active, all keys pass through untouched.

This is a best-effort convenience guard, not a security boundary:
Ctrl+Alt+Del / the secure desktop are controlled by Windows and cannot be
intercepted by a low-level hook.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
import threading


user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, WPARAM, LPARAM)

WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_QUIT = 0x0012

user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, ctypes.c_void_p, wintypes.DWORD]
user32.SetWindowsHookExW.restype = ctypes.c_void_p
user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, WPARAM, LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
user32.UnhookWindowsHookEx.restype = wintypes.BOOL
user32.GetMessageW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = ctypes.c_int
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, WPARAM, LPARAM]
user32.PostThreadMessageW.restype = wintypes.BOOL
kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
kernel32.GetModuleHandleW.restype = ctypes.c_void_p
kernel32.GetCurrentThreadId.restype = wintypes.DWORD


class _KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", ctypes.c_void_p),
        ("message", wintypes.UINT),
        ("wParam", WPARAM),
        ("lParam", LPARAM),
        ("time", wintypes.DWORD),
        ("pt_x", wintypes.LONG),
        ("pt_y", wintypes.LONG),
        ("lPrivate", wintypes.DWORD),
    ]


_CTRL_VKS = {0x11, 0xA2, 0xA3}
_ALT_VKS = {0x12, 0xA4, 0xA5}
_VK_Q = 0x51


class KeyboardGuard:
    """Installs WH_KEYBOARD_LL on its own message-loop thread."""

    def __init__(
        self,
        block_when,
        on_emergency,
        block_enabled: bool = True,
        logger: logging.Logger | None = None,
    ) -> None:
        self._block_when = block_when
        self._on_emergency = on_emergency
        self.block_enabled = bool(block_enabled)
        self.logger = logger or logging.getLogger("privacyguard")
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self.thread_id: int | None = None
        self.hook = None
        self.installed = False
        self.error = ""
        self._proc = HOOKPROC(self._hook_callback)
        self._ctrl = False
        self._alt = False
        self._emergency_fired = False

    # ---------- lifecycle ----------
    def start(self, wait_seconds: float = 2.0) -> bool:
        self._thread = threading.Thread(target=self._run, name="PrivacyGuardKeyboardHook", daemon=True)
        self._thread.start()
        self._ready.wait(wait_seconds)
        return self.installed

    def stop(self) -> None:
        if self.thread_id:
            try:
                user32.PostThreadMessageW(self.thread_id, WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=1.0)

    def _run(self) -> None:
        self.thread_id = int(kernel32.GetCurrentThreadId())
        try:
            hmod = kernel32.GetModuleHandleW(None)
            self.hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc, hmod, 0)
            if not self.hook:
                self.error = f"SetWindowsHookExW failed (winerror {ctypes.get_last_error()})"
                self.logger.warning("Keyboard guard unavailable: %s", self.error)
                self._ready.set()
                return
            self.installed = True
            self._ready.set()
            msg = _MSG()
            while True:
                result = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if result <= 0:
                    break
        except Exception as e:  # never crash the main program from the hook thread
            self.error = f"{type(e).__name__}: {e}"
            self.logger.warning("Keyboard guard thread error: %s", self.error)
            self._ready.set()
        finally:
            self.installed = False
            if self.hook:
                try:
                    user32.UnhookWindowsHookEx(self.hook)
                except Exception:
                    pass
                self.hook = None

    # ---------- hook ----------
    def _hook_callback(self, n_code: int, w_param: int, l_param: int) -> int:
        try:
            if n_code >= 0:
                kb = ctypes.cast(l_param, ctypes.POINTER(_KBDLLHOOKSTRUCT)).contents
                vk = int(kb.vkCode)
                is_down = w_param in (WM_KEYDOWN, WM_SYSKEYDOWN)
                is_up = w_param in (WM_KEYUP, WM_SYSKEYUP)

                # Track physical modifier state ourselves: swallowed key events
                # must not leave the emergency chord stuck or blind.
                if vk in _CTRL_VKS:
                    if is_down:
                        self._ctrl = True
                    elif is_up:
                        self._ctrl = False
                elif vk in _ALT_VKS:
                    if is_down:
                        self._alt = True
                    elif is_up:
                        self._alt = False

                if is_down and vk == _VK_Q and self._ctrl and self._alt:
                    if not self._emergency_fired:
                        self._emergency_fired = True
                        try:
                            self._on_emergency()
                        except Exception:
                            pass
                    return 1

                if self.block_enabled and self._block_when():
                    # Swallow every key (down and up) while the cover is up.
                    return 1
            return int(user32.CallNextHookEx(None, n_code, w_param, l_param))
        except Exception:
            try:
                return int(user32.CallNextHookEx(None, n_code, w_param, l_param))
            except Exception:
                return 0
