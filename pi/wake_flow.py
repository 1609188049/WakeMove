"""WakeMove's alarm and movement rules, independent of the camera and GPIO."""
from dataclasses import dataclass
from enum import StrEnum
from math import acos, degrees, hypot

TARGET = 5
MIN_TARGET, MAX_TARGET = 1, 50
Point = tuple[float, float]
Pose = dict[str, Point]


class Phase(StrEnum):
    READY = "Ready"
    ARMED = "Alarm set"
    BED = "Alarm on"
    MOVE = "Jumping jacks"
    DONE = "Alarm dismissed"
    STOPPED = "Alarm stopped"


@dataclass(frozen=True)
class Zone:
    x: float = 0.06
    y: float = 0.20
    width: float = 0.42
    height: float = 0.70

    def contains(self, point: Point, margin: float = 0) -> bool:
        x, y = point
        return (self.x - margin <= x <= self.x + self.width + margin
                and self.y - margin <= y <= self.y + self.height + margin)

    @classmethod
    def around(cls, point: Point) -> "Zone":
        x, y = point
        return cls(max(0, min(0.68, x - 0.16)), max(0, min(0.48, y - 0.26)), 0.32, 0.52)


def midpoint(pose: Pose, name: str) -> Point:
    a, b = pose[f"left_{name}"], pose[f"right_{name}"]
    return (a[0] + b[0]) / 2, (a[1] + b[1]) / 2


def knee_angle(pose: Pose, side: str) -> float:
    hip, knee, ankle = (pose[f"{side}_{joint}"] for joint in ("hip", "knee", "ankle"))
    a = (hip[0] - knee[0], hip[1] - knee[1])
    b = (ankle[0] - knee[0], ankle[1] - knee[1])
    lengths = hypot(*a) * hypot(*b)
    if lengths < 0.0001:
        return 0
    cosine = (a[0] * b[0] + a[1] * b[1]) / lengths
    return degrees(acos(max(-1, min(1, cosine))))


def torso(pose: Pose) -> tuple[Point, Point, float]:
    shoulders = midpoint(pose, "shoulder")
    hips = midpoint(pose, "hip")
    return shoulders, hips, hypot(hips[0] - shoulders[0], hips[1] - shoulders[1])


def is_standing(pose: Pose) -> bool:
    try:
        shoulders, hips, length = torso(pose)
        ankles = midpoint(pose, "ankle")
        return (length >= 0.07
                and hips[1] - shoulders[1] >= 0.75 * length
                and ankles[1] - hips[1] >= 0.75 * length
                and abs(ankles[0] - hips[0]) <= 0.9 * length
                and min(knee_angle(pose, "left"), knee_angle(pose, "right")) >= 145)
    except KeyError:
        return False


def jack_stance(pose: Pose) -> str | None:
    try:
        shoulders, hips, length = torso(pose)
        width = abs(pose["left_shoulder"][0] - pose["right_shoulder"][0])
        left_ankle, right_ankle = pose["left_ankle"], pose["right_ankle"]
        wrists = pose["left_wrist"][1], pose["right_wrist"][1]
    except KeyError:
        return None
    if length < 0.07 or width < 0.045 or min(left_ankle[1], right_ankle[1]) <= hips[1] + 0.55 * length:
        return None
    feet = abs(left_ankle[0] - right_ankle[0])
    if min(wrists) > shoulders[1] + 0.55 * length and feet <= 0.8 * width:
        return "closed"
    if max(wrists) < shoulders[1] - 0.30 * length and feet >= 1.35 * width:
        return "open"
    return None


class WakeFlow:
    def __init__(self) -> None:
        self.phase = Phase.READY
        self.zone = Zone()
        self.wake_at = 0.0
        self.reps = 0
        self.target = TARGET
        self.saw_bed = False
        self._inside_since = None
        self._outside_since = None
        self._last_pose = None
        self._stance = None
        self._stance_since = 0.0
        self._jack_step = 0

    @property
    def active(self) -> bool:
        return self.phase in (Phase.ARMED, Phase.BED, Phase.MOVE)

    @property
    def ringing(self) -> bool:
        return self.phase in (Phase.BED, Phase.MOVE)

    def arm(self, wake_at: float, zone: Zone, target: int = TARGET) -> None:
        if self.active:
            raise RuntimeError("An alarm is already active")
        if not MIN_TARGET <= target <= MAX_TARGET:
            raise ValueError(f"Choose {MIN_TARGET} to {MAX_TARGET} jumping jacks")
        self.__init__()
        self.phase = Phase.ARMED
        self.wake_at = wake_at
        self.zone = zone
        self.target = target

    def tick(self, now: float) -> str | None:
        if self.phase == Phase.ARMED and now >= self.wake_at:
            self.phase = Phase.BED
            return "Alarm ringing"
        return None

    def stop(self) -> bool:
        if self.active:
            self.phase = Phase.STOPPED
            return True
        return False

    def ingest(self, pose: Pose, now: float) -> str | None:
        if not self.active:
            return None
        if self._last_pose is not None and now - self._last_pose > 0.55:
            self._inside_since = self._outside_since = self._stance = None
            self._jack_step = 0
        try:
            hip = midpoint(pose, "hip")
        except KeyError:
            self._inside_since = self._outside_since = self._stance = None
            return None
        self._last_pose = now

        if self.phase != Phase.MOVE:
            return self._check_exit(pose, hip, now)
        return self._count_rep(pose, hip, now)

    def _check_exit(self, pose: Pose, hip: Point, now: float) -> str | None:
        if self.zone.contains(hip):
            if self._inside_since is None:
                self._inside_since = now
            if now - self._inside_since >= 0.35:
                self.saw_bed = True
        else:
            self._inside_since = None
        if (self.phase != Phase.BED or not self.saw_bed
                or self.zone.contains(hip, margin=0.035) or not is_standing(pose)):
            self._outside_since = None
            return None
        if self._outside_since is None:
            self._outside_since = now
        if now - self._outside_since >= 0.60:
            self.phase = Phase.MOVE
            return "Bed exit verified"
        return None

    def _count_rep(self, pose: Pose, hip: Point, now: float) -> str | None:
        stance = None if self.zone.contains(hip) else jack_stance(pose)
        if stance != self._stance:
            self._stance, self._stance_since = stance, now
            return None
        if stance is None or now - self._stance_since < 0.07:
            return None
        if self._jack_step == 0 and stance == "closed":
            self._jack_step = 1
        elif self._jack_step == 1 and stance == "open":
            self._jack_step = 2
        elif self._jack_step == 2 and stance == "closed":
            self._jack_step = 1
            self.reps += 1
            if self.reps == self.target:
                self.phase = Phase.DONE
                return "Completed"
        return None
