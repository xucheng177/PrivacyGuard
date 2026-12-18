"""Full-screen, topmost cover windows for every connected monitor.

The image file is re-opened from disk on every show() call, so replacing the
file on disk takes effect the next time protection triggers. Nothing from the
camera is ever written to disk by this module.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps, ImageTk

try:  # tkinter is only imported when a Tk root exists (normal app runtime)
    import tkinter as tk
except Exception:  # pragma: no cover - diagnostics can import this module without Tk
    tk = None  # type: ignore[assignment]

user32 = ctypes.windll.user32


@dataclass(frozen=True)
class Monitor:
    left: int
    top: int
    width: int
    height: int
    primary: bool = False
    name: str = ""

    @property
    def rect(self) -> tuple[int, int, int, int]:
        return (self.left, self.top, self.width, self.height)


class _MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", wintypes.WCHAR * 32),
    ]


def enable_dpi_awareness() -> None:
    """Make Tk report physical pixels and enumerate monitors unscaled."""
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        if hasattr(user32, "SetProcessDpiAwarenessContext"):
            user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
            return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
        return
    except Exception:
        pass
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass


def list_monitors() -> list[Monitor]:
    """Return all monitors in physical pixels (primary first)."""
    monitors: list[Monitor] = []

    @ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ssize_t)
    def _callback(hmon, hdc, lprect, lparam):  # noqa: ANN001
        info = _MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(_MONITORINFOEXW)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            r = info.rcMonitor
            monitors.append(
                Monitor(
                    left=int(r.left),
                    top=int(r.top),
                    width=int(r.right - r.left),
                    height=int(r.bottom - r.top),
                    primary=bool(info.dwFlags & 1),
                    name=str(info.szDevice),
                )
            )
        return 1

    try:
        user32.EnumDisplayMonitors(None, None, _callback, 0)
    except Exception:
        monitors = []
    if not monitors:
        # Safe fallback: primary screen from Win32 metrics.
        w = int(user32.GetSystemMetrics(0)) or 1920
        h = int(user32.GetSystemMetrics(1)) or 1080
        monitors = [Monitor(0, 0, w, h, True, "primary-fallback")]
    monitors.sort(key=lambda m: (not m.primary, m.top, m.left))
    return monitors


def _window_hwnd(win) -> int | None:
    """Best-effort native top-level handle for a Tk toplevel window."""
    try:
        f = win.wm_frame()
        if f:
            text = str(f).strip()
            try:
                return int(text, 0) if text.lower().startswith("0x") else int(text)
            except ValueError:
                try:
                    return int(text, 16)
                except ValueError:
                    pass
    except Exception:
        pass
    try:
        child = int(win.winfo_id())
        parent = int(user32.GetParent(child))
        return parent or child
    except Exception:
        return None


class CoverManager:
    """Create/destroy opaque topmost full-screen windows on all monitors."""

    def __init__(self, root, fit_mode: str = "contain", background: tuple[int, int, int] = (0, 0, 0)) -> None:
        self.root = root
        self.fit_mode = (fit_mode or "contain").lower()
        self.background = tuple(background)
        self.windows: list = []
        self.photos: list = []
        self.active = False
        self.last_error = ""
        self.last_show_reason = ""
        self.last_load_ms = 0.0
        self._reassert_job = None
        self.show_count = 0

    # ---------- image helpers ----------
    @staticmethod
    def _load_cover(image_path: str | Path) -> Image.Image:
        path = Path(image_path)
        if not path.is_file():
            raise FileNotFoundError(f"cover image not found: {path}")
        with Image.open(path) as im:
            im.load()
            im = ImageOps.exif_transpose(im)
            if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                rgba = im.convert("RGBA")
                canvas = Image.new("RGBA", rgba.size, (0, 0, 0, 255))
                canvas.alpha_composite(rgba)
                base = canvas.convert("RGB")
            else:
                base = im.convert("RGB")
            return base.copy()

    def _render_for_monitor(self, base: Image.Image, monitor: Monitor) -> Image.Image:
        w, h = monitor.width, monitor.height
        if self.fit_mode == "cover":
            return ImageOps.fit(base, (w, h), method=Image.Resampling.BICUBIC, centering=(0.5, 0.5))
        # "contain": show the complete image, centered on opaque black.
        scale = min(w / base.width, h / base.height)
        nw = max(1, int(round(base.width * scale)))
        nh = max(1, int(round(base.height * scale)))
        resized = base.resize((nw, nh), Image.Resampling.LANCZOS if scale < 1 else Image.Resampling.BICUBIC)
        canvas = Image.new("RGB", (w, h), self.background)
        canvas.paste(resized, ((w - nw) // 2, (h - nh) // 2))
        return canvas

    # ---------- public API ----------
    def show(self, image_path: str | Path, reason: str = "") -> None:
        """Reload image from disk and cover every monitor immediately.

        If the image cannot be loaded, an opaque black cover is used instead
        (never leave the screen uncovered because of a broken image).
        """
        import time

        self._destroy_windows()
        started = time.perf_counter()
        base: Image.Image | None = None
        error = ""
        try:
            base = self._load_cover(image_path)
        except Exception as e:  # missing/corrupt image -> black cover fallback
            error = f"{type(e).__name__}: {e}"
        self.last_error = error
        self.last_load_ms = round((time.perf_counter() - started) * 1000.0, 1)

        monitors = list_monitors()
        created: list = []
        photos: list = []
        try:
            for m in monitors:
                win = tk.Toplevel(self.root)
                win.overrideredirect(True)
                win.configure(bg="black", cursor="none")
                win.attributes("-topmost", True)
                win.geometry(f"{m.width}x{m.height}+0+0")
                try:
                    if base is not None:
                        canvas = self._render_for_monitor(base, m)
                    else:
                        canvas = Image.new("RGB", (m.width, m.height), self.background)
                except Exception as e:
                    error = f"{type(e).__name__}: {e}"
                    self.last_error = error
                    canvas = Image.new("RGB", (m.width, m.height), self.background)
                try:
                    photo = ImageTk.PhotoImage(canvas, master=win)
                except Exception as e:
                    # If Tk cannot accept the scaled picture, still keep the screen covered.
                    error = f"{type(e).__name__}: {e}"
                    self.last_error = error
                    canvas = Image.new("RGB", (m.width, m.height), self.background)
                    photo = ImageTk.PhotoImage(canvas, master=win)
                label = tk.Label(
                    win,
                    image=photo,
                    bd=0,
                    highlightthickness=0,
                    padx=0,
                    pady=0,
                    bg="black",
                )
                label.pack(fill="both", expand=True)
                win.update_idletasks()
                hwnd = _window_hwnd(win)
                if hwnd:
                    try:
                        user32.SetWindowPos(
                            ctypes.c_void_p(hwnd),
                            ctypes.c_void_p(-1),  # HWND_TOPMOST
                            m.left,
                            m.top,
                            m.width,
                            m.height,
                            0x0040 | 0x0200,  # SWP_SHOWWINDOW | SWP_NOOWNERZORDER
                        )
                    except Exception:
                        pass
                created.append(win)
                photos.append(photo)
            self.windows = created
            self.photos = photos
            self.active = True
            self.last_show_reason = reason
            self.show_count += 1
            for win in created:
                try:
                    win.lift()
                    win.focus_force()
                except Exception:
                    pass
            self._schedule_reassert()
        except Exception:
            for w in created:
                try:
                    w.destroy()
                except Exception:
                    pass
            self.windows = []
            self.photos = []
            self.active = False
            raise

    def hide(self) -> None:
        if self._reassert_job is not None:
            try:
                self.root.after_cancel(self._reassert_job)
            except Exception:
                pass
            self._reassert_job = None
        self._destroy_windows()
        self.active = False

    def _destroy_windows(self) -> None:
        for win in self.windows:
            try:
                win.destroy()
            except Exception:
                pass
        self.windows = []
        self.photos = []

    # ---------- topmost upkeep ----------
    def _schedule_reassert(self) -> None:
        self._reassert_job = self.root.after(250, self._reassert_tick)

    def _reassert_tick(self) -> None:
        self._reassert_job = None
        if not self.active:
            return
        for win in self.windows:
            try:
                win.lift()
                win.attributes("-topmost", True)
            except Exception:
                pass
        self._reassert_job = self.root.after(250, self._reassert_tick)
