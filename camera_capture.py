"""Camera capture and person-count worker.

Frames live only in memory. No frame, thumbnail, or screenshot is ever written
to disk by this module. Only a count (or an error string) is published to the
UI thread through a tiny queue.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass

import cv2


@dataclass(frozen=True)
class FrameResult:
    count: int | None
    error: str | None
    elapsed_ms: float
    timestamp: float
    detail: str = ""


_BACKENDS = [("DSHOW", cv2.CAP_DSHOW), ("MSMF", cv2.CAP_MSMF)]


def list_dshow_names() -> list[str]:
    """Friendly DirectShow camera names (optional helper; failures ignored)."""
    try:
        from pygrabber.dshow_graph import FilterGraph

        return list(FilterGraph().get_input_devices())
    except Exception:
        return []


def _configure(cap, width: int, height: int) -> None:
    try:
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    except Exception:
        pass
    try:
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, int(width))
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, int(height))
    except Exception:
        pass


def open_camera(preferred_index: int, width: int = 1280, height: int = 720, dshow_names: list[str] | None = None):
    """Try DirectShow/MSMF by index, then the DirectShow friendly name.

    Returns (cap, label) or (None, ""). Uses only the first working camera.
    """
    preferred = int(preferred_index)
    indices = [preferred] + [i for i in range(4) if i != preferred]
    # Index attempts with DSHOW first (usually the most forgiving on Windows),
    # then MSMF. Try the preferred index with both backends before moving on.
    for idx in indices:
        for backend_name, backend in _BACKENDS:
            try:
                cap = cv2.VideoCapture(idx, backend)
            except Exception:
                continue
            if cap is not None and cap.isOpened():
                _configure(cap, width, height)
                return cap, f"index={idx} backend={backend_name}"
            try:
                cap.release()
            except Exception:
                pass

    # Some DSHOW installations cannot be opened by index; try friendly names.
    names = dshow_names or []
    ordered: list[str] = []
    if 0 <= preferred < len(names):
        ordered.append(names[preferred])
    ordered.extend(n for n in names if n not in ordered)
    for nm in ordered:
        try:
            cap = cv2.VideoCapture("video=" + nm, cv2.CAP_DSHOW)
        except Exception:
            continue
        if cap is not None and cap.isOpened():
            _configure(cap, width, height)
            return cap, f"name={nm!r} backend=DSHOW"
        try:
            cap.release()
        except Exception:
            pass

    # Last resort: default backend by index.
    for idx in indices:
        try:
            cap = cv2.VideoCapture(idx)
        except Exception:
            continue
        if cap is not None and cap.isOpened():
            _configure(cap, width, height)
            return cap, f"index={idx} backend=DEFAULT"
        try:
            cap.release()
        except Exception:
            pass
    return None, ""


class CaptureWorker(threading.Thread):
    """Owns the camera; publishes FrameResult(count, error) to a queue."""

    def __init__(self, config: dict, out_queue: "queue.Queue[FrameResult]", stop_event: threading.Event, logger: logging.Logger):
        super().__init__(name="PrivacyGuardCapture", daemon=True)
        self.cfg = dict(config)
        self.out = out_queue
        self.stop_event = stop_event
        self.logger = logger
        self._last_error: str | None = None
        self._last_error_log_at = 0.0
        self.camera_label = ""

    def _publish(self, result: FrameResult) -> None:
        # Keep only the freshest count if the UI is momentarily busy.
        try:
            self.out.put_nowait(result)
            return
        except queue.Full:
            pass
        try:
            self.out.get_nowait()
        except queue.Empty:
            pass
        try:
            self.out.put_nowait(result)
        except queue.Full:
            pass

    def _log_error(self, err: str, detail: str = "") -> None:
        now = time.monotonic()
        if err != self._last_error or (now - self._last_error_log_at) >= 30.0:
            self.logger.warning("CAMERA ERROR: %s%s", err, (" | " + detail) if detail else "")
            if err == "camera_unavailable":
                self.logger.warning(
                    "摄像头提示: 无法打开摄像头。请检查 Windows 设置 > 隐私和安全性 > 相机，"
                    "联想电脑管家/Vantage 的摄像头隐私模式，或键盘上的摄像头开关及物理遮挡盖。"
                )
            self._last_error = err
            self._last_error_log_at = now

    def run(self) -> None:
        cfg = self.cfg
        retry_delay = max(0.2, float(cfg.get("camera_retry_seconds", 1.5)))
        target_fps = max(1.0, float(cfg.get("target_fps", 15)))
        frame_budget = 1.0 / target_fps
        detector = None
        names_loaded = False
        names: list[str] = []

        while not self.stop_event.is_set():
            cap = None
            try:
                if detector is None:
                    from person_detector import PersonDetector

                    t0 = time.perf_counter()
                    self.logger.info("Loading local person detector...")
                    detector = PersonDetector(
                        cfg["_model_path"],
                        confidence=float(cfg.get("confidence_threshold", 0.30)),
                        iou=float(cfg.get("nms_iou", 0.45)),
                        input_size=int(cfg.get("inference_size", 640)),
                        threads=int(cfg.get("threads", 0) or 0),
                        keypoint_confidence=float(cfg.get("keypoint_confidence", 0.50)),
                        min_keypoints=int(cfg.get("min_keypoints", 4)),
                    )
                    self.logger.info("Detector ready in %.2fs (input=%d)", time.perf_counter() - t0, detector.input_size)

                if not names_loaded:
                    names = list_dshow_names()
                    names_loaded = True
                    if names:
                        self.logger.info("DirectShow cameras: %s", " | ".join(names))

                cap, label = open_camera(
                    int(cfg.get("camera_index", 0)),
                    width=int(cfg.get("camera_width", 1280)),
                    height=int(cfg.get("camera_height", 720)),
                    dshow_names=names,
                )
                if cap is None:
                    raise RuntimeError("camera_unavailable")
                self.camera_label = label
                self.logger.info("Camera opened: %s", label)
                consecutive_fail = 0

                while not self.stop_event.is_set():
                    t0 = time.perf_counter()
                    try:
                        ok, frame = cap.read()
                    except Exception as e:
                        raise RuntimeError(f"camera_read_exception: {type(e).__name__}: {e}")
                    if not ok or frame is None:
                        consecutive_fail += 1
                        if consecutive_fail >= 3:
                            raise RuntimeError("camera_read_failed")
                        self.stop_event.wait(0.02)
                        continue
                    consecutive_fail = 0
                    try:
                        count, details = detector.analyze(frame)
                        detail_text = PersonDetector.format_details(details)
                    except Exception as e:
                        raise RuntimeError(f"detector_error: {type(e).__name__}: {e}")
                    elapsed = (time.perf_counter() - t0) * 1000.0
                    self._publish(
                        FrameResult(
                            count=int(count), error=None, elapsed_ms=round(elapsed, 1),
                            timestamp=time.monotonic(), detail=detail_text,
                        )
                    )
                    if self._last_error is not None:
                        self.logger.info("Camera/detector recovered")
                        self._last_error = None
                    remaining = frame_budget - (time.perf_counter() - t0)
                    if remaining > 0:
                        self.stop_event.wait(remaining)
            except Exception as e:
                err = str(e) or type(e).__name__
                self._log_error(err, detail="" if err == "camera_unavailable" else repr(e))
                self._publish(FrameResult(count=None, error=err, elapsed_ms=0.0, timestamp=time.monotonic()))
                if self.stop_event.wait(retry_delay):
                    break
            finally:
                if cap is not None:
                    try:
                        cap.release()
                    except Exception:
                        pass