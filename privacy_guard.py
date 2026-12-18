#!/usr/bin/env python3
"""PrivacyGuard - local webcam person-count screen cover for Windows.

Run:  .venv/Scripts/pythonw.exe privacy_guard.py
Stop: Ctrl+Alt+Q (global), or run: privacy_guard.py --stop

Privacy design:
  * Camera frames stay in RAM only; nothing from the camera is written to disk.
  * Logs contain only state changes, counts, timings and error messages.
  * The cover image is re-read from its configured path on every show.
  * Unknown state and camera failures are fail-safe (cover stays on).
"""

from __future__ import annotations

import argparse
import ctypes
import json
import logging
import os
import queue
import signal
import sys
import threading
import time
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

# Windows camera access works with the base CPython executable but was denied for
# the venv launcher on this machine, so launchers call the base interpreter and
# we add the venv's packages to sys.path explicitly (no PYTHONPATH needed).
_BASE_DIR = Path(__file__).resolve().parent
_VENV_SITE = _BASE_DIR / ".venv" / "Lib" / "site-packages"
if _VENV_SITE.is_dir() and str(_VENV_SITE) not in sys.path:
    sys.path.insert(0, str(_VENV_SITE))

import tkinter as tk

from guard_policy import GuardPolicy, HIDE, SHOW
from screen_cover import CoverManager, enable_dpi_awareness
from keyboard_guard import KeyboardGuard

APP_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG = APP_DIR / "config.json"
LOG_DIR = APP_DIR / "logs"
EVENT_LOG = LOG_DIR / "events.log"
STATUS_FILE = LOG_DIR / "status.json"
PID_FILE = LOG_DIR / "guard.pid"
STOP_FILE = LOG_DIR / "stop.request"
MUTEX_NAME = "Local\\PrivacyGuard_SingleInstance_v1"

DEFAULTS = {
    "cover_image": "",
    "camera_index": 0,
    "camera_width": 1280,
    "camera_height": 720,
    "model_path": "models/yolo11n-pose.onnx",
    "confidence_threshold": 0.30,
    "nms_iou": 0.45,
    "keypoint_confidence": 0.50,
    "min_keypoints": 4,
    "inference_size": 640,
    "threads": 0,
    "target_fps": 15,
    "restore_stable_seconds": 0.6,
    "cover_on_unknown": True,
    "image_fit": "contain",
    "block_keyboard_while_covered": True,
    "camera_retry_seconds": 1.5,
}


def load_config(path: str | Path) -> dict:
    cfg_path = Path(path).resolve()
    raw = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
    if not isinstance(raw, dict):
        raise ValueError("config.json must contain a JSON object")
    cfg = dict(DEFAULTS)
    cfg.update(raw)

    base = cfg_path.parent
    cover_raw = os.path.expandvars(os.path.expanduser(str(cfg.get("cover_image", ""))))
    cover_path = Path(cover_raw)
    if not cover_path.is_absolute():
        cover_path = (base / cover_path).resolve()
    if not cover_path.exists() and not cover_path.suffix:
        for ext in (".png", ".jpg", ".jpeg", ".bmp", ".webp"):
            candidate = cover_path.with_suffix(ext)
            if candidate.exists():
                cover_path = candidate
                break
    cfg["cover_image"] = str(cover_path)

    model_path = Path(os.path.expandvars(os.path.expanduser(str(cfg.get("model_path", "")))))
    if not model_path.is_absolute():
        relative_model = model_path
        model_path = (base / model_path).resolve()
        if not model_path.is_file():
            # A config stored elsewhere can still use the bundled model.
            fallback_model = (APP_DIR / relative_model).resolve()
            if fallback_model.is_file():
                model_path = fallback_model
    cfg["_model_path"] = str(model_path)
    cfg["image_fit"] = "cover" if str(cfg.get("image_fit", "contain")).lower() == "cover" else "contain"
    return cfg


def setup_logging() -> logging.Logger:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("privacyguard")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for h in list(logger.handlers):
        logger.removeHandler(h)
        try:
            h.close()
        except Exception:
            pass
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
    fh = RotatingFileHandler(EVENT_LOG, maxBytes=1_500_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    logger.addHandler(fh)
    if sys.stdout is not None:
        try:
            sh = logging.StreamHandler(sys.stdout)
            sh.setFormatter(fmt)
            logger.addHandler(sh)
        except Exception:
            pass
    return logger


def _acquire_single_instance():
    """Returns (handle, already_running)."""
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        k32.CreateMutexW.restype = ctypes.c_void_p
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = k32.CreateMutexW(None, 0, MUTEX_NAME)
        err = ctypes.get_last_error()
        if not handle:
            return None, False
        if err == 183:  # ERROR_ALREADY_EXISTS
            k32.CloseHandle(handle)
            return None, True
        return handle, False
    except Exception:
        return None, False


def _is_pid_alive(pid: int) -> bool:
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        k32.GetExitCodeProcess.restype = ctypes.c_int
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        h = k32.OpenProcess(0x1000, 0, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_uint32()
        ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
        k32.CloseHandle(h)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    except Exception:
        return False


def cmd_status() -> int:
    if not STATUS_FILE.exists():
        print("PrivacyGuard 没有运行（未找到状态文件）。")
        return 1
    try:
        data = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"状态文件无法读取: {e}")
        return 1
    pid = int(data.get("pid") or 0)
    alive = _is_pid_alive(pid)
    state = "遮屏中" if data.get("state") == "covering" else "守护中"
    if not alive:
        print(f"PrivacyGuard 未运行（pid={pid} 已退出）。最后一次状态: {state} | 人数: {data.get('count')} | 原因: {data.get('reason') or '-'}")
        print(f"最后更新时间: {data.get('updated')}")
        return 1
    print(f"进程: 运行中 (pid={pid})")
    print(f"状态: {state} | 人数: {data.get('count')} | 原因: {data.get('reason') or '-'}")
    print(f"更新时间: {data.get('updated')} | 已遮屏次数: {data.get('cover_shows')}")
    return 0


def cmd_stop() -> int:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    try:
        STOP_FILE.write_text(str(os.getpid()), encoding="ascii")
    except Exception as e:
        print(f"无法写入退出请求: {e}")
        return 1
    print("已发送退出请求。PrivacyGuard 会在约 0.1 秒内关闭并恢复屏幕。")
    return 0


class PrivacyGuardApp:
    def __init__(self, config_path: str | Path):
        self.config_path = Path(config_path).resolve()
        self.cfg = load_config(self.config_path)
        self.log = setup_logging()
        self.stop_event = threading.Event()
        self.result_queue: "queue.Queue" = queue.Queue(maxsize=2)
        self.worker = None
        self.root = None
        self.cover = None
        self.policy = None
        self.keyboard = None
        self._mutex_handle = None
        self._last_sig = None
        self._last_status_write = 0.0
        self._started_at = time.time()
        self._shutting_down = False

    # ---------- lifecycle ----------
    def run(self) -> int:
        code = 0
        try:
            try:
                STOP_FILE.unlink()
            except FileNotFoundError:
                pass
            except Exception:
                pass

            handle, already = _acquire_single_instance()
            if already:
                self.log.info("Another PrivacyGuard instance is already running; exiting.")
                print("PrivacyGuard 已经在运行。")
                return 0
            self._mutex_handle = handle

            self.log.info("=" * 64)
            self.log.info("PrivacyGuard starting | pid=%d | config=%s", os.getpid(), self.config_path)

            enable_dpi_awareness()
            self.root = tk.Tk()
            self.root.withdraw()
            self.root.title("PrivacyGuard")
            self.root.report_callback_exception = self._tk_error
            self.cover = CoverManager(self.root, fit_mode=self.cfg["image_fit"])
            self.policy = GuardPolicy(
                restore_stable_seconds=float(self.cfg["restore_stable_seconds"]),
                cover_on_unknown=bool(self.cfg["cover_on_unknown"]),
            )
            self.log.info(
                "Config | cover_image=%s | camera_index=%s | restore_stable=%.2fs | cover_on_unknown=%s | block_keyboard=%s",
                self.cfg["cover_image"],
                self.cfg["camera_index"],
                float(self.cfg["restore_stable_seconds"]),
                bool(self.cfg["cover_on_unknown"]),
                bool(self.cfg["block_keyboard_while_covered"]),
            )
            if not Path(self.cfg["_model_path"]).is_file():
                self.log.warning("Model file not found: %s", self.cfg["_model_path"])

            # Raise the fail-safe cover before loading heavy vision libraries.
            first = self.policy.start(time.monotonic())
            if first is not None:
                self._apply_action(first)

            self.keyboard = KeyboardGuard(
                block_when=lambda: bool(self.cover.active),
                on_emergency=lambda: self._hard_exit(0, "EMERGENCY EXIT: Ctrl+Alt+Q pressed"),
                block_enabled=bool(self.cfg["block_keyboard_while_covered"]),
                logger=self.log,
            )
            if self.keyboard.start():
                self.log.info("Keyboard guard installed; emergency exit = Ctrl+Alt+Q")
            else:
                self.log.warning(
                    "Keyboard guard not installed (%s). Use stop_guard.bat or Ctrl+C to stop.",
                    self.keyboard.error or "unknown error",
                )

            # Lazy import: cv2/onnxruntime/numpy are loaded only after the cover is up.
            from camera_capture import CaptureWorker

            self.worker = CaptureWorker(self.cfg, self.result_queue, self.stop_event, self.log)
            self.worker.start()
            try:
                PID_FILE.write_text(str(os.getpid()), encoding="ascii")
            except Exception:
                pass
            self._install_signals()
            self._write_status()
            self._last_sig = (self.policy.covering, self.policy.reason, self.policy.last_count, self.cover.active)
            self.root.after(20, self._poll)
            self.root.mainloop()
        except SystemExit:
            raise
        except Exception:
            code = 1
            try:
                self.log.exception("FATAL: PrivacyGuard main loop crashed")
            except Exception:
                pass
        finally:
            self._shutdown()
        return code

    def _install_signals(self) -> None:
        def _handler(signum, _frame):
            self.log.info("Signal %s received; stopping", signum)
            self.stop_event.set()

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                signal.signal(sig, _handler)
            except Exception:
                pass

    def _tk_error(self, exc, val, tb) -> None:
        try:
            self.log.error("Tk callback error: %s", val, exc_info=(exc, val, tb))
        except Exception:
            pass

    def _hard_exit(self, code: int, reason: str) -> None:
        try:
            self.log.critical(reason)
            for h in self.log.handlers:
                try:
                    h.flush()
                except Exception:
                    pass
        finally:
            os._exit(int(code))

    # ---------- state handling ----------
    def _apply_action(self, decision, detail: str = "") -> None:
        if decision.action == SHOW:
            try:
                self.cover.show(self.cfg["cover_image"], reason=decision.reason)
            except Exception:
                try:
                    self.log.exception("FATAL: failed to create cover windows")
                except Exception:
                    pass
                self._hard_exit(2, "FATAL: cover window creation failed; exiting")
                return
            cnt = self.policy.last_count if self.policy is not None else None
            self.log.info(
                "COVER ON | reason=%s | count=%s | monitors=%d | image_load_ms=%.0f | image_error=%s | detections=%s",
                decision.reason,
                "?" if cnt is None else cnt,
                len(self.cover.windows),
                self.cover.last_load_ms,
                self.cover.last_error or "-",
                detail or "-",
            )
            if self.cover.last_error:
                self.log.warning("Cover image failed; opaque black fallback is being used: %s", self.cover.last_error)
        elif decision.action == HIDE:
            self.cover.hide()
            self.log.info(
                "COVER OFF | single person stable %.2fs | restored=%s",
                float(self.cfg["restore_stable_seconds"]),
                "yes",
            )

    def _poll(self) -> None:
        if self.stop_event.is_set():
            try:
                self.root.quit()
            except Exception:
                pass
            return
        if STOP_FILE.exists():
            self.log.info("Stop request file detected; stopping")
            try:
                self.root.quit()
            except Exception:
                pass
            return
        try:
            while True:
                try:
                    res = self.result_queue.get_nowait()
                except queue.Empty:
                    break
                prev_reason = self.policy.reason
                decision = self.policy.update(time.monotonic(), res.count, res.error)
                if decision is not None:
                    self._apply_action(decision, getattr(res, "detail", ""))
                elif self.policy.covering and self.policy.reason != prev_reason:
                    cnt = self.policy.last_count
                    self.log.info(
                        "COVER persists | reason=%s -> %s | count=%s | detections=%s",
                        prev_reason,
                        self.policy.reason,
                        "?" if cnt is None else cnt,
                        getattr(res, "detail", "") or "-",
                    )
            sig = (self.policy.covering, self.policy.reason, self.policy.last_count, self.cover.active)
            now = time.time()
            if sig != self._last_sig or (now - self._last_status_write) >= 2.0:
                self._write_status()
                self._last_sig = sig
                self._last_status_write = now
        except Exception:
            try:
                self.log.exception("Polling error (continuing)")
            except Exception:
                pass
        try:
            self.root.after(20, self._poll)
        except Exception:
            pass

    def _write_status(self) -> None:
        data = {
            "state": "covering" if self.policy.covering else "guarding",
            "count": self.policy.last_count,
            "reason": self.policy.reason,
            "cover_active": bool(self.cover.active),
            "cover_windows": len(self.cover.windows),
            "cover_shows": self.cover.show_count,
            "last_cover_load_ms": self.cover.last_load_ms,
            "updated": datetime.now().astimezone().isoformat(timespec="seconds"),
            "updated_epoch": round(time.time(), 3),
            "pid": os.getpid(),
            "started_epoch": round(self._started_at, 3),
        }
        tmp = STATUS_FILE.with_name(STATUS_FILE.name + ".tmp")
        try:
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, STATUS_FILE)
        except Exception:
            pass

    def _shutdown(self) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        try:
            self.log.info("PrivacyGuard shutting down")
        except Exception:
            pass
        try:
            if self.keyboard is not None:
                self.keyboard.stop()
        except Exception:
            pass
        try:
            self.stop_event.set()
            if self.worker is not None:
                self.worker.join(timeout=2.0)
        except Exception:
            pass
        try:
            if self.cover is not None:
                self.cover.hide()
        except Exception:
            pass
        try:
            if self.root is not None:
                try:
                    self.root.quit()
                except Exception:
                    pass
                self.root.destroy()
        except Exception:
            pass
        try:
            if PID_FILE.exists() and PID_FILE.read_text(encoding="ascii").strip() == str(os.getpid()):
                PID_FILE.unlink()
        except Exception:
            pass
        try:
            if STOP_FILE.exists():
                STOP_FILE.unlink()
        except Exception:
            pass
        try:
            if self._mutex_handle:
                ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(self._mutex_handle))
        except Exception:
            pass
        try:
            self.log.info("PrivacyGuard stopped")
            for h in self.log.handlers:
                try:
                    h.flush()
                except Exception:
                    pass
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PrivacyGuard: local person-count screen cover for Windows")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG), help="path to config.json")
    parser.add_argument("--stop", action="store_true", help="ask a running PrivacyGuard to stop gracefully")
    parser.add_argument("--status", action="store_true", help="print the current guard state")
    args = parser.parse_args(argv)

    if args.stop:
        return cmd_stop()
    if args.status:
        return cmd_status()
    return PrivacyGuardApp(args.config).run()


if __name__ == "__main__":
    sys.exit(main())
