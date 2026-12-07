"""Decode local UVC camera frames and MoveNet Lightning landmarks."""
from dataclasses import dataclass
import logging
from threading import Event, Thread
from time import monotonic

from wake_flow import Pose

LANDMARKS = (
    "nose", "left_eye", "right_eye", "left_ear", "right_ear", "left_shoulder",
    "right_shoulder", "left_elbow", "right_elbow", "left_wrist", "right_wrist",
    "left_hip", "right_hip", "left_knee", "right_knee", "left_ankle", "right_ankle",
)


class MoveNet:
    def __init__(self, model_path):
        import cv2
        import numpy as np
        from ai_edge_litert.interpreter import Interpreter

        self.cv2, self.np = cv2, np
        self.interpreter = Interpreter(model_path=str(model_path), num_threads=3)
        self.interpreter.allocate_tensors()
        self.input = self.interpreter.get_input_details()[0]
        self.output = self.interpreter.get_output_details()[0]
        if tuple(self.input["shape"]) != (1, 192, 192, 3) or self.input["dtype"] != np.uint8:
            raise ValueError("Expected the MoveNet Lightning uint8 input model")

    def estimate(self, frame) -> Pose:
        height, width = frame.shape[:2]
        scale = 192 / max(width, height)
        resized_w, resized_h = round(width * scale), round(height * scale)
        left, top = (192 - resized_w) // 2, (192 - resized_h) // 2
        small = self.cv2.resize(frame, (resized_w, resized_h), interpolation=self.cv2.INTER_AREA)
        image = self.np.zeros((1, 192, 192, 3), dtype=self.np.uint8)
        image[0, top:top + resized_h, left:left + resized_w] = self.cv2.cvtColor(small, self.cv2.COLOR_BGR2RGB)
        self.interpreter.set_tensor(self.input["index"], image)
        self.interpreter.invoke()
        raw = self.interpreter.get_tensor(self.output["index"]).reshape(-1, 3)
        points = {}
        for name, (y, x, confidence) in zip(LANDMARKS, raw, strict=True):
            x, y = (float(x) * 192 - left) / resized_w, (float(y) * 192 - top) / resized_h
            if confidence >= 0.35 and 0 <= x <= 1 and 0 <= y <= 1:
                points[name] = (x, y)
        return points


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
            model = MoveNet(model_path)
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

    def encode(self, frame, quality=70):
        """Return a frame as JPEG bytes for the dashboard preview."""
        ok, data = self._cv2.imencode(".jpg", frame, [self._cv2.IMWRITE_JPEG_QUALITY, quality])
        return data.tobytes() if ok else None

    def close(self):
        self._stop.set()
        self._worker.join(timeout=1)
