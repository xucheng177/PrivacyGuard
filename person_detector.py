"""Local YOLO11n-pose ONNX person counter with body-keypoint validation.

A plain object detector can mistake a large waving hand for a second person.
To reduce such false triggers, a candidate person box is counted only when the
pose head also finds enough high-confidence body keypoints for it. The model
and all inference remain local and in memory.
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort


class PersonDetector:
    """Count pose-validated COCO persons in a BGR frame."""

    NUM_KEYPOINTS = 17  # COCO body layout (nose, eyes, ears, shoulders, ... ankles)

    def __init__(
        self,
        model_path: str | Path,
        confidence: float = 0.30,
        iou: float = 0.45,
        input_size: int = 640,
        threads: int = 0,
        keypoint_confidence: float = 0.50,
        min_keypoints: int = 4,
    ) -> None:
        self.model_path = Path(model_path)
        if not self.model_path.is_file():
            raise FileNotFoundError(f"model not found: {self.model_path}")
        self.confidence = float(confidence)
        self.iou = float(iou)
        self.input_size = int(input_size)
        self.keypoint_confidence = float(keypoint_confidence)
        self.min_keypoints = max(1, int(min_keypoints))

        opts = ort.SessionOptions()
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        if threads and int(threads) > 0:
            opts.intra_op_num_threads = int(threads)
        self.session = ort.InferenceSession(
            str(self.model_path), sess_options=opts, providers=["CPUExecutionProvider"]
        )
        self.input_name = self.session.get_inputs()[0].name
        out_shape = self.session.get_outputs()[0].shape
        self.output_columns = int(out_shape[1]) if len(out_shape) >= 2 and isinstance(out_shape[1], int) else 0
        if self.output_columns not in (0, 56):
            raise ValueError(
                f"expected a YOLO pose model with 56 output columns (4 box + 1 score + 17*3 keypoints); got shape {out_shape!r}"
            )

    @staticmethod
    def _letterbox(frame: np.ndarray, size: int) -> np.ndarray:
        h, w = frame.shape[:2]
        scale = min(size / w, size / h)
        nw, nh = int(round(w * scale)), int(round(h * scale))
        resized = cv2.resize(frame, (nw, nh), interpolation=cv2.INTER_LINEAR)
        dw, dh = size - nw, size - nh
        top, left = dh // 2, dw // 2
        bottom, right = dh - top, dw - left
        return cv2.copyMakeBorder(resized, top, bottom, left, right, cv2.BORDER_CONSTANT, value=(114, 114, 114))

    def _blob(self, frame_bgr: np.ndarray) -> np.ndarray:
        img = self._letterbox(frame_bgr, self.input_size)
        rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        chw = np.transpose(rgb, (2, 0, 1))
        return np.ascontiguousarray(chw[None].astype(np.float32) / 255.0)

    def _predict(self, frame_bgr: np.ndarray) -> np.ndarray:
        if frame_bgr is None or getattr(frame_bgr, "size", 0) == 0:
            raise ValueError("empty frame")
        outputs = self.session.run(None, {self.input_name: self._blob(frame_bgr)})
        raw = np.asarray(outputs[0], dtype=np.float32)
        if raw.ndim == 3:
            raw = raw[0]
        if raw.ndim != 2:
            raise ValueError(f"unexpected model output shape: {raw.shape!r}")
        # Official YOLO11-pose: (56, anchors) -> (anchors, 56).
        if raw.shape[0] == 56 and raw.shape[1] != 56:
            return raw.T
        if raw.shape[1] == 56:
            return raw
        raise ValueError(f"expected 56 pose columns, got output shape {raw.shape!r}")

    def analyze(self, frame_bgr: np.ndarray) -> tuple[int, list[dict]]:
        """Return (valid_person_count, per-candidate details).

        A candidate needs at least self.min_keypoints keypoints with confidence
        >= self.keypoint_confidence. Duplicate boxes are merged with NMS first.
        """
        pred = self._predict(frame_bgr)
        scores = pred[:, 4]
        mask = scores >= self.confidence
        if not np.any(mask):
            return 0, []
        cand = pred[mask]
        sel_scores = scores[mask].astype(np.float64)
        finite = np.isfinite(cand[:, :5]).all(axis=1) & np.isfinite(sel_scores)
        cand = cand[finite]
        sel_scores = sel_scores[finite]
        if len(cand) == 0:
            return 0, []

        xywh = cand[:, :4]
        boxes = np.empty_like(xywh, dtype=np.float32)
        boxes[:, 0] = xywh[:, 0] - xywh[:, 2] / 2.0
        boxes[:, 1] = xywh[:, 1] - xywh[:, 3] / 2.0
        boxes[:, 2] = xywh[:, 2]
        boxes[:, 3] = xywh[:, 3]
        indices = cv2.dnn.NMSBoxes(
            boxes.tolist(), sel_scores.astype(float).tolist(), float(self.confidence), float(self.iou)
        )
        if indices is None:
            return 0, []
        kept = np.asarray(indices).reshape(-1)

        valid_count = 0
        details: list[dict] = []
        for i in kept:
            kp = cand[int(i), 5:].reshape(self.NUM_KEYPOINTS, 3)
            kconf = kp[:, 2]
            n_high = int(np.count_nonzero(kconf >= self.keypoint_confidence))
            valid = n_high >= self.min_keypoints
            if valid:
                valid_count += 1
            details.append(
                {
                    "score": round(float(sel_scores[int(i)]), 3),
                    "keypoints": n_high,
                    "mean_kp": round(float(np.mean(kconf)), 3),
                    "valid": bool(valid),
                }
            )
        details.sort(key=lambda d: (not d["valid"], -d["score"]))
        return valid_count, details

    def count_people(self, frame_bgr: np.ndarray) -> int:
        """Return the number of pose-validated person detections."""
        return int(self.analyze(frame_bgr)[0])

    @staticmethod
    def format_details(details: list[dict], limit: int = 4) -> str:
        if not details:
            return "none"
        parts = []
        for d in details[:limit]:
            parts.append(f"score={d['score']:.2f}/kp={d['keypoints']}/{'valid' if d['valid'] else 'rejected'}")
        if len(details) > limit:
            parts.append(f"+{len(details) - limit} more")
        return "; ".join(parts)
