#!/usr/bin/env python3
"""Camera/person-count diagnostic. Does NOT show any cover or save frames."""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import privacy_guard as pg  # noqa: E402
from camera_capture import list_dshow_names, open_camera  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="Check the webcam and print the local person count (no cover).")
    ap.add_argument("--config", default=str(pg.DEFAULT_CONFIG))
    ap.add_argument("--seconds", type=float, default=8.0)
    args = ap.parse_args()
    cfg = pg.load_config(args.config)

    print("== PrivacyGuard 摄像头诊断（只观察，不遮屏，不保存画面）==")
    names = list_dshow_names()
    print("DirectShow 摄像头:", names if names else "未枚举到")
    print("摄像头序号:", cfg.get("camera_index", 0))

    try:
        from person_detector import PersonDetector
        det = PersonDetector(
            cfg["_model_path"],
            confidence=float(cfg.get("confidence_threshold", 0.30)),
            iou=float(cfg.get("nms_iou", 0.45)),
            input_size=int(cfg.get("inference_size", 640)),
            threads=int(cfg.get("threads", 0) or 0),
            keypoint_confidence=float(cfg.get("keypoint_confidence", 0.50)),
            min_keypoints=int(cfg.get("min_keypoints", 4)),
        )
        print("检测模型已加载:", Path(cfg["_model_path"]).name)
        print(f"姿态校验: 每个候选至少 {det.min_keypoints} 个置信度 >= {det.keypoint_confidence:.2f} 的关键点")
    except Exception as e:
        print("模型加载失败:", repr(e))
        return 2

    cap, label = open_camera(
        int(cfg.get("camera_index", 0)),
        width=int(cfg.get("camera_width", 1280)),
        height=int(cfg.get("camera_height", 720)),
        dshow_names=names,
    )
    if cap is None:
        print("无法打开摄像头。")
        print("请检查：Windows 设置 > 隐私和安全性 > 相机；联想电脑管家/Vantage 的摄像头隐私模式；键盘摄像头开关（常见 Fn+F8）或物理遮挡盖；是否有其他软件正在占用摄像头。")
        return 3

    print("已打开摄像头:", label)
    print("开始识别，按 Ctrl+C 可提前结束。")
    started = time.monotonic()
    frames = 0
    counts = {}
    try:
        while time.monotonic() - started < max(1.0, args.seconds):
            ok, frame = cap.read()
            if not ok or frame is None:
                print("读取摄像头画面失败")
                return 4
            t0 = time.perf_counter()
            count, details = det.analyze(frame)
            ms = (time.perf_counter() - t0) * 1000.0
            frames += 1
            counts[count] = counts.get(count, 0) + 1
            if frames <= 5 or frames % 5 == 0:
                print(f"[{time.monotonic()-started:5.1f}s] 人数={count}  推理={ms:.0f}ms  画面={frame.shape[1]}x{frame.shape[0]}")
            if count != 1:
                print(f"    非单人候选: {det.format_details(details)}")
    except KeyboardInterrupt:
        pass
    finally:
        cap.release()
    print(f"完成: {frames} 帧；人数分布: {counts}")
    print("提示: 只有 1 人时守护应为正常显示；0 人或 2 人以上应立即遮屏。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
