"""Unit tests for the pure policy and the local person detector."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_VENV_SITE = ROOT / ".venv" / "Lib" / "site-packages"
if _VENV_SITE.is_dir() and str(_VENV_SITE) not in sys.path:
    sys.path.insert(0, str(_VENV_SITE))

import numpy as np  # noqa: E402

from guard_policy import GuardPolicy, HIDE, SHOW  # noqa: E402


class PolicyTests(unittest.TestCase):
    def test_start_covers_unknown_by_default(self):
        p = GuardPolicy()
        d = p.start(0.0)
        self.assertIsNotNone(d)
        self.assertEqual(d.action, SHOW)
        self.assertEqual(d.reason, "unknown")
        self.assertTrue(p.covering)

    def test_start_without_unknown_cover(self):
        p = GuardPolicy(cover_on_unknown=False)
        self.assertIsNone(p.start(0.0))
        self.assertFalse(p.covering)

    def test_more_than_one_covers_immediately(self):
        p = GuardPolicy(restore_stable_seconds=0.6, cover_on_unknown=True)
        p.start(0.0)
        p.update(0.1, 1); p.update(0.5, 1); p.update(0.8, 1)
        self.assertEqual(p.update(1.0, 2).action, SHOW)
        self.assertEqual(p.reason, "people:2")
        self.assertTrue(p.covering)
        self.assertEqual(p.update(1.1, 2), None)

    def test_zero_covers_immediately_and_persists(self):
        p = GuardPolicy(restore_stable_seconds=0.6, cover_on_unknown=True)
        p.start(0.0)
        p.update(0.1, 1); p.update(0.8, 1)
        self.assertFalse(p.covering)
        self.assertEqual(p.update(1.0, 0).action, SHOW)
        self.assertEqual(p.reason, "people:0")
        self.assertEqual(p.update(1.1, 0), None)
        # It stays covered across a transient single-person frame.
        self.assertEqual(p.update(1.2, 1), None)
        self.assertTrue(p.covering)

    def test_restore_requires_stable_single_person(self):
        p = GuardPolicy(restore_stable_seconds=0.6, cover_on_unknown=True)
        p.start(0.0)
        p.update(0.1, 1)
        self.assertTrue(p.covering)
        self.assertEqual(p.update(0.2, 1), None)
        self.assertEqual(p.update(0.5, 1), None)
        self.assertEqual(p.update(0.69, 1), None)   # only 0.59s of single-person frames
        self.assertTrue(p.covering)
        self.assertEqual(p.update(0.71, 1).action, HIDE)  # >= 0.60s stable
        self.assertFalse(p.covering)
        self.assertEqual(p.reason, "")

    def test_single_streak_resets_on_other_count(self):
        p = GuardPolicy(restore_stable_seconds=0.6)
        p.start(0.0)
        p.update(0.1, 1); p.update(0.3, 1)
        p.update(0.4, 0)                 # resets timer
        self.assertEqual(p.update(0.5, 1), None)
        self.assertEqual(p.update(0.7, 1), None)
        self.assertTrue(p.covering)
        self.assertEqual(p.update(1.1, 1).action, HIDE)

    def test_zero_restore_delay_hides_immediately(self):
        p = GuardPolicy(restore_stable_seconds=0.0)
        p.start(0.0)
        self.assertEqual(p.update(0.1, 1).action, HIDE)

    def test_camera_error_raises_cover_when_normal(self):
        p = GuardPolicy(restore_stable_seconds=0.0, cover_on_unknown=False)
        p.start(0.0)
        self.assertFalse(p.covering)
        p.update(0.1, 1)
        self.assertFalse(p.covering)
        d = p.update(0.2, None, error="camera_unavailable")
        self.assertEqual(d.action, SHOW)
        self.assertEqual(p.reason, "camera_error")
        self.assertTrue(p.covering)

    def test_error_while_covered_keeps_cover(self):
        p = GuardPolicy(restore_stable_seconds=0.6)
        p.start(0.0)
        p.update(0.1, 1)
        self.assertIsNone(p.update(0.2, None, error="camera_read_failed"))
        self.assertEqual(p.reason, "camera_error")
        self.assertTrue(p.covering)


@unittest.skipUnless((ROOT / "models" / "yolo11n-pose.onnx").is_file(), "pose model missing")
class DetectorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from person_detector import PersonDetector

        cls.det = PersonDetector(ROOT / "models" / "yolo11n-pose.onnx")
        cls.fixtures = ROOT / "tests" / "fixtures"

    @staticmethod
    def _read(path: Path):
        import cv2

        if not path.is_file():
            return None
        return cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)

    def test_blank_frame_has_zero_people(self):
        self.assertEqual(self.det.count_people(np.zeros((480, 640, 3), dtype=np.uint8)), 0)

    def test_bus_sample_has_three_pose_valid_people(self):
        # The fourth, heavily occluded person in the classic bus sample has no
        # trustworthy body keypoints; the privacy-first pose filter drops it.
        img = self._read(self.fixtures / "bus.jpg")
        if img is None:
            self.skipTest("fixture missing")
        self.assertEqual(self.det.count_people(img), 3)

    def test_public_zidane_sample_has_two_people(self):
        img = self._read(self.fixtures / "zidane.jpg")
        if img is None:
            self.skipTest("fixture missing")
        self.assertEqual(self.det.count_people(img), 2)

    def test_cropped_single_person(self):
        img = self._read(self.fixtures / "zidane.jpg")
        if img is None:
            self.skipTest("fixture missing")
        self.assertEqual(self.det.count_people(img[:, :640]), 1)

    def test_empty_frame_is_rejected(self):
        with self.assertRaises(ValueError):
            self.det.count_people(np.zeros((0, 0, 3), dtype=np.uint8))

    def test_public_hand_photos_are_rejected(self):
        # Empty/plain hand photos that a plain person detector mistakes for a person.
        hands = sorted(self.fixtures.glob("hand*.jpg"))
        if not hands:
            self.skipTest("hand fixtures removed")
        for path in hands:
            with self.subTest(path.name):
                self.assertEqual(self.det.count_people(self._read(path)), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
