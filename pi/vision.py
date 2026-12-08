"""Decode local UVC camera frames and estimate body landmarks with MediaPipe or MoveNet."""
from dataclasses import dataclass
import logging
from pathlib import Path
from threading import Event, Thread
from time import monotonic

from wake_flow import Pose

LANDMARKS = (
    "nose", "left_eye", "right_eye", "left_ear", "right_ear", "left_shoulder",
    "right_shoulder", "left_elbow", "right_elbow", "left_wrist", "right_wrist",
    "left_hip", "right_hip", "left_knee", "right_knee", "left_ankle", "right_ankle",
)


TORSO = ("left_shoulder", "right_shoulder", "left_hip", "right_hip")
KEYPOINT_SCORE = 0.35
CROP_SCORE = 0.2
# Indices of the 17 MoveNet landmarks among Pose Landmarker's 33 BlazePose landmarks.
BLAZEPOSE = dict(zip(LANDMARKS, (0, 2, 5, 7, 8, 11, 12, 13, 14, 15, 16, 23, 24, 25, 26, 27, 28), strict=True))
VISIBILITY = 0.5


def load_model(path):
    """Pose Landmarker for a .task bundle, MoveNet for a .tflite model."""
    return PoseLandmarker(path) if Path(path).suffix == ".task" else MoveNet(path)


class PoseLandmarker:
    """Google MediaPipe Pose Landmarker, which tracks one person from frame to frame."""

    def __init__(self, model_path):
        import cv2
        from mediapipe import Image, ImageFormat
        from mediapipe.tasks.python import BaseOptions
        from mediapipe.tasks.python.vision import PoseLandmarker as Landmarker
        from mediapipe.tasks.python.vision import PoseLandmarkerOptions, RunningMode

        self.cv2, self.Image, self.rgb = cv2, Image, ImageFormat.SRGB
        self.landmarker = Landmarker.create_from_options(PoseLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=str(model_path)),
            running_mode=RunningMode.VIDEO,
            num_poses=1,
        ))
        self.last_ms = 0

    def estimate(self, frame) -> Pose:
        image = self.Image(image_format=self.rgb, data=self.cv2.cvtColor(frame, self.cv2.COLOR_BGR2RGB))
        # Video mode needs strictly increasing timestamps.
        self.last_ms = max(self.last_ms + 1, int(monotonic() * 1000))
        result = self.landmarker.detect_for_video(image, self.last_ms)
        if not result.pose_landmarks:
            return {}
        landmarks = result.pose_landmarks[0]
        points = {}
        for name, index in BLAZEPOSE.items():
            mark = landmarks[index]
            if (mark.visibility or 0) >= VISIBILITY and 0 <= mark.x <= 1 and 0 <= mark.y <= 1:
                points[name] = (float(mark.x), float(mark.y))
        return points

    def close(self):
        self.landmarker.close()


class MoveNet:
    """MoveNet Lightning or Thunder with Google's crop-region tracking.

    After a frame with a visible torso, the next frame is cropped to a square around
    the body, so the person fills the model input instead of a small part of it.
    """

    def __init__(self, model_path):
        import cv2
        import numpy as np
        from ai_edge_litert.interpreter import Interpreter

        self.cv2, self.np = cv2, np
        self.interpreter = Interpreter(model_path=str(model_path), num_threads=3)
        self.interpreter.allocate_tensors()
        self.input = self.interpreter.get_input_details()[0]
        self.output = self.interpreter.get_output_details()[0]
        shape = tuple(self.input["shape"])
        if (len(shape) != 4 or shape[0] != 1 or shape[1] != shape[2] or shape[1] not in (192, 256)
                or shape[3] != 3 or self.input["dtype"] != np.uint8):
            raise ValueError("Expected a MoveNet Lightning or Thunder uint8 model")
        self.size = int(shape[1])
        self.crop = None

    def estimate(self, frame) -> Pose:
        height, width = frame.shape[:2]
        left, top, side = self.crop or self._full_frame(width, height)
        left, top, side = round(left), round(top), max(1, round(side))
        self.interpreter.set_tensor(self.input["index"], self._crop(frame, left, top, side))
        self.interpreter.invoke()
        raw = self.interpreter.get_tensor(self.output["index"]).reshape(-1, 3)
        pixels, scores = {}, {}
        for name, (y, x, score) in zip(LANDMARKS, raw, strict=True):
            pixels[name] = (left + float(x) * side, top + float(y) * side)
            scores[name] = float(score)
        self.crop = self._next_crop(pixels, scores, width, height)
        points = {}
        for name, (x, y) in pixels.items():
            x, y = x / width, y / height
            if scores[name] >= KEYPOINT_SCORE and 0 <= x <= 1 and 0 <= y <= 1:
                points[name] = (x, y)
        return points

    @staticmethod
    def _full_frame(width, height):
        side = max(width, height)
        return (width - side) / 2, (height - side) / 2, side

    def _crop(self, frame, left, top, side):
        """Cut a square from the frame, padding with black past its edges, at the model's input size."""
        cv2, np = self.cv2, self.np
        height, width = frame.shape[:2]
        square = np.zeros((side, side, 3), dtype=np.uint8)
        x0, y0, x1, y1 = max(0, left), max(0, top), min(width, left + side), min(height, top + side)
        if x1 > x0 and y1 > y0:
            square[y0 - top:y1 - top, x0 - left:x1 - left] = frame[y0:y1, x0:x1]
        shrink = cv2.INTER_AREA if side > self.size else cv2.INTER_LINEAR
        small = cv2.resize(square, (self.size, self.size), interpolation=shrink)
        return cv2.cvtColor(small, cv2.COLOR_BGR2RGB)[np.newaxis]

    @staticmethod
    def _next_crop(pixels, scores, width, height):
        """Square around the body for the next frame, or None to use the whole frame."""
        def seen(*names):
            return any(scores[name] > CROP_SCORE for name in names)

        if not (seen("left_hip", "right_hip") and seen("left_shoulder", "right_shoulder")):
            return None
        cx = (pixels["left_hip"][0] + pixels["right_hip"][0]) / 2
        cy = (pixels["left_hip"][1] + pixels["right_hip"][1]) / 2

        def reach(names):
            return max((max(abs(cx - pixels[name][0]), abs(cy - pixels[name][1])) for name in names), default=0)

        half = max(1.9 * reach(TORSO), 1.2 * reach(n for n in LANDMARKS if scores[n] > CROP_SCORE))
        half = min(half, max(cx, width - cx, cy, height - cy))
        if half > max(width, height) / 2 or half < 0.05 * max(width, height):
            return None
        return cx - half, cy - half, 2 * half

    def close(self):
        pass


@dataclass(frozen=True)
class Reading:
    stamp: float = 0.0
    pose: Pose | None = None
    error: str = "Starting camera"


class Camera:
    def __init__(self, model_path, source):
        self.latest = Reading()
        self.frame = None
        self._cv2 = None
        self._stop = Event()
        self._worker = Thread(target=self._run, args=(model_path, source), daemon=True)
        self._worker.start()

    def _run(self, model_path, source):
        try:
            model = load_model(model_path)
        except Exception as error:
            logging.getLogger(__name__).exception("Could not load the pose model")
            self.latest = Reading(monotonic(), error=str(error))
            return
        try:
            cv2 = self._cv2 = model.cv2
            while not self._stop.is_set():
                capture = cv2.VideoCapture(source, cv2.CAP_V4L2)
                try:
                    if not capture.isOpened():
                        self.latest = Reading(monotonic(), error=f"Cannot open {source}")
                    else:
                        capture.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                        capture.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                        capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                        while not self._stop.is_set():
                            ok, frame = capture.read()
                            stamp = monotonic()
                            if not ok:
                                self.latest = Reading(stamp, error="Camera disconnected")
                                break
                            self.frame = frame
                            self.latest = Reading(stamp, model.estimate(frame), "")
                finally:
                    capture.release()
                    self.frame = None
                self._stop.wait(1)
        except Exception as error:
            logging.getLogger(__name__).exception("Camera worker failed")
            self.latest = Reading(monotonic(), error=str(error))
        finally:
            model.close()

    def encode(self, frame, quality=70):
        """Return a frame as JPEG bytes for the dashboard preview."""
        ok, data = self._cv2.imencode(".jpg", frame, [self._cv2.IMWRITE_JPEG_QUALITY, quality])
        return data.tobytes() if ok else None

    def close(self):
        self._stop.set()
        self._worker.join(timeout=1)
