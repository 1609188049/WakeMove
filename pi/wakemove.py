"""Run WakeMove on a Raspberry Pi 4 with a USB camera and OLED FeatherWing."""
import argparse
from contextlib import ExitStack, closing
from dataclasses import asdict, astuple
from datetime import datetime, timedelta
import json
import logging
from math import ceil, isfinite
from pathlib import Path
from queue import Empty, SimpleQueue
import select
import signal
import sqlite3
import subprocess
import sys
import termios
from threading import Event
import time
import tty
from uuid import uuid4

from briefing import Briefing
from hardware import Audio, Buttons, Buzzer, OLED
from vision import Camera
from wake_flow import MAX_TARGET, MIN_TARGET, Phase, TARGET, WakeFlow, Zone, midpoint
from web import Dashboard

DEFAULT_DATA = Path.home() / ".local/share/wakemove"
MENU = ("Demo in 10 seconds", "Set wake time", "Set bed zone", "Last run")
LOG = logging.getLogger("wakemove")


class History:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS events(
                id INTEGER PRIMARY KEY, run_id TEXT NOT NULL,
                at REAL NOT NULL, event TEXT NOT NULL, reps INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS settings(
                name TEXT PRIMARY KEY, value TEXT NOT NULL
            );
        """)
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(events)")}
        if "target" not in columns:
            with self.db:
                self.db.execute("ALTER TABLE events ADD COLUMN target INTEGER")

    def log(self, run_id, event, reps, target, now):
        with self.db:
            self.db.execute("INSERT INTO events (run_id, at, event, reps, target) VALUES (?, ?, ?, ?, ?)",
                            (run_id, now, event, reps, target))

    def load(self, name, default):
        row = self.db.execute("SELECT value FROM settings WHERE name = ?", (name,)).fetchone()
        return json.loads(row[0]) if row else default

    def save(self, name, value):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (name, json.dumps(value)))

    def recent(self):
        return self.db.execute("""
            SELECT at, event, reps, COALESCE(target, ?) FROM events
            WHERE event IN ('Completed', 'Manually stopped', 'Interrupted')
            ORDER BY id DESC LIMIT 5
        """, (TARGET,)).fetchall()

    def completed_days(self):
        rows = self.db.execute("SELECT at FROM events WHERE event = 'Completed'")
        return {datetime.fromtimestamp(at).date() for (at,) in rows}

    def close(self):
        self.db.close()


def next_alarm(now, hour, minute):
    current = datetime.fromtimestamp(now)
    candidate = current.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= current:
        candidate += timedelta(days=1)
    return candidate.timestamp()


class Controller:
    def __init__(self, history):
        self.flow = WakeFlow()
        self.history = history
        self.zone = Zone(*history.load("zone", astuple(Zone())))
        self.hour, self.minute = history.load("wake_time", (7, 0))
        saved = history.load("reps_target", TARGET)
        self.target = saved if isinstance(saved, int) and MIN_TARGET <= saved <= MAX_TARGET else TARGET
        self.menu = 0
        self.view = "menu"
        self.message = ""
        self.run_id = None
        self.started = 0.0
        self.last_stamp = 0.0
        self.zone_at = 0.0
        self.last_run = None
        self.recent = history.recent()
        self.briefing = Briefing(history)

    def arm(self, wake_at, now, uptime):
        self.flow.arm(wake_at, self.zone, self.target)
        self.run_id = str(uuid4())
        self.started = uptime
        self.message = ""
        self._log("Alarm armed", now)

    def _log(self, event, now):
        self.history.log(self.run_id, event, self.flow.reps, self.flow.target, now)
        self.recent = self.history.recent()
        if event == "Completed":
            self.briefing.completed(now)

    def stop(self, now, event="Manually stopped"):
        if self.flow.stop():
            self._log(event, now)
            self.message = ""
            self.view = "menu"

    def update(self, reading, now, uptime):
        if self.flow.active:
            event = self.flow.tick(now)
            if event:
                self._log(event, now)
            if reading.stamp > self.last_stamp and uptime - reading.stamp <= 0.55:
                self.last_stamp = reading.stamp
                if reading.stamp >= self.started:
                    event = self.flow.ingest(reading.pose or {}, reading.stamp)
                    if event:
                        self._log(event, now)

        if self.view == "calibrate" and uptime >= self.zone_at:
            self.view = "menu"
            pose = reading.pose if uptime - reading.stamp <= 0.55 else None
            if pose and "left_hip" in pose and "right_hip" in pose:
                self.zone = Zone.around(midpoint(pose, "hip"))
                self.history.save("zone", astuple(self.zone))
                self.message = "Bed zone saved"
            else:
                self.message = "No hips in frame"

    def button(self, key, reading, now, uptime):
        if self.flow.active:
            if key == "C":
                self.stop(now)
            return
        if key == "C":
            if self.view in ("hour", "minute"):
                self.hour, self.minute = self.history.load("wake_time", (7, 0))
            self.view = "menu"
            self.message = ""
            return
        if self.view == "hour":
            if key == "A":
                self.hour = (self.hour + 1) % 24
            if key == "B":
                self.view = "minute"
        elif self.view == "minute":
            if key == "A":
                self.minute = (self.minute + 1) % 60
            if key == "B":
                self.history.save("wake_time", (self.hour, self.minute))
                self.view = "menu"
                self.arm(next_alarm(now, self.hour, self.minute), now, uptime)
        elif self.view == "history":
            self.view = "menu"
        elif self.view == "menu":
            self.message = ""
            if key == "A":
                self.menu = (self.menu + 1) % len(MENU)
            if key == "B":
                if self.menu in (0, 1, 2) and (reading.error or uptime - reading.stamp > 1):
                    self.message = "Camera unavailable"
                elif self.menu == 0:
                    self.arm(now + 10, now, uptime)
                elif self.menu == 1:
                    self.view = "hour"
                elif self.menu == 2:
                    self.view = "calibrate"
                    self.zone_at = uptime + 8
                else:
                    self.view = "history"
                    self.last_run = next(iter(self.history.recent()), None)

    def web(self, request, reading, now, uptime):
        """Apply a dashboard command. Return an error message, or None on success."""
        action = request.get("action")
        if action == "stop":
            self.stop(now)
            return None
        if action in Briefing.ACTIONS:
            return self.briefing.apply(action, request)
        if self.flow.active:
            return "Stop the current alarm first"
        if action == "target":
            reps = request["reps"]
            if type(reps) is not int or not MIN_TARGET <= reps <= MAX_TARGET:
                return f"Choose {MIN_TARGET} to {MAX_TARGET} jumping jacks"
            self.target = reps
            self.history.save("reps_target", reps)
            return None
        if action == "zone":
            zone = Zone(*(float(request[key]) for key in ("x", "y", "width", "height")))
            if not (0 <= zone.x and 0 <= zone.y and zone.width >= 0.10 and zone.height >= 0.12
                    and zone.x + zone.width <= 1.001 and zone.y + zone.height <= 1.001):
                return "Draw a larger box inside the camera frame"
            self.zone = zone
            self.history.save("zone", astuple(zone))
            self.view, self.message = "menu", "Bed zone saved"
            return None
        if action not in ("arm", "calibrate"):
            return "Unknown command"
        if reading.error or uptime - reading.stamp > 1:
            return "Camera unavailable"
        self.message = ""
        if action == "calibrate":
            self.view = "calibrate"
            self.zone_at = uptime + 8
            return None
        wake_at = float(request.get("at") or now + 10)
        if not isfinite(wake_at) or wake_at > now + 7 * 86400:
            return "Choose a wake time within the next week"
        self.view = "menu"
        self.arm(max(wake_at, now + 2), now, uptime)
        return None

    def snapshot(self, reading, now, uptime, lines, audio_error=False):
        """The alarm state the dashboard renders, as plain JSON values."""
        flow = self.flow
        fresh = not reading.error and uptime - reading.stamp <= 1
        return {
            "now": now,
            "phase": flow.phase.name,
            "active": flow.active,
            "ringing": flow.ringing,
            "wake_at": flow.wake_at if flow.active else None,
            "reps": flow.reps,
            "target": flow.target,
            "target_setting": self.target,
            "target_range": [MIN_TARGET, MAX_TARGET],
            "saw_bed": flow.saw_bed,
            "zone": asdict(flow.zone if flow.active else self.zone),
            "calibrating": max(0, ceil(self.zone_at - uptime)) if self.view == "calibrate" else None,
            "message": self.message,
            "camera": "" if fresh else (reading.error or "Waiting for camera frames"),
            "pose": reading.pose if fresh else None,
            "oled": list(lines),
            "audio_error": audio_error,
            "history": [{"at": at, "event": event, "reps": reps, "target": target}
                        for at, event, reps, target in self.recent],
            "briefing": self.briefing.snapshot(now),
        }

    def lines(self, reading, now, uptime, audio_error=False):
        flow = self.flow
        if flow.phase == Phase.ARMED:
            seconds = max(0, ceil(flow.wake_at - now))
            countdown = f"{seconds}s" if seconds < 60 else datetime.fromtimestamp(flow.wake_at).strftime("%a %H:%M")
            detail = "Bed zone detected" if flow.saw_bed else "Sit in bed zone"
            return (f"Alarm in {countdown}" if seconds < 60 else f"Alarm {countdown}",
                    detail, "C Stop")
        if flow.ringing:
            if flow.phase == Phase.BED:
                instruction = "Stand and leave" if flow.saw_bed else "Sit in bed zone"
            else:
                instruction = f"{flow.reps} / {flow.target} reps"
            if reading.error or uptime - reading.stamp > 1:
                instruction = "Camera unavailable"
            bottom = "C Stop | No audio" if audio_error else "C Stop"
            return (flow.phase.value, instruction, bottom)
        if self.view == "calibrate":
            return ("Sit at bed edge", f"Hold  {max(0, ceil(self.zone_at - uptime))}s", "C Cancel")
        if self.view in ("hour", "minute"):
            return (f"Set {self.view} {self.hour:02}:{self.minute:02}", "A +1   B Next" if self.view == "hour"
                    else "A +1   B Arm", "C Cancel")
        if self.view == "history":
            if self.last_run is None:
                return ("Last run", "No finished runs", "C Back")
            stamp, event, reps, target = self.last_run
            return (event, f"{datetime.fromtimestamp(stamp):%m/%d %H:%M}  {reps}/{target}", "C Back")
        title = self.message or ("WakeMove" if flow.phase == Phase.READY else flow.phase.value)
        if reading.error and not self.message:
            title = "Waiting for camera"
        return (title, MENU[self.menu], "A Next   B Select")


class Terminal:
    def __init__(self, stack):
        self.fd = None
        self.lines = None
        if sys.stdin.isatty():
            self.fd = sys.stdin.fileno()
            previous = termios.tcgetattr(self.fd)
            tty.setcbreak(self.fd)
            stack.callback(termios.tcsetattr, self.fd, termios.TCSADRAIN, previous)

    def key(self):
        if self.fd is not None and select.select([self.fd], [], [], 0)[0]:
            return sys.stdin.read(1).upper()
        return None

    def show(self, lines):
        if lines != self.lines:
            print(" | ".join(lines), flush=True)
            self.lines = lines


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--camera", default="/dev/video0", help="Linux V4L2 device")
    parser.add_argument("--model", type=Path,
                        help="Pose Landmarker .task bundle (default) or MoveNet .tflite model")
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA, help="SQLite directory")
    parser.add_argument("--buttons", type=int, nargs=3, default=(17, 27, 22), metavar=("A", "B", "C"))
    parser.add_argument("--buzzer", type=int, default=10, metavar="PIN",
                        help="BCM pin of the alarm buzzer; 0 turns it off")
    parser.add_argument("--alsa-device", default="default", help="ALSA output device")
    parser.add_argument("--console", action="store_true", help="Use keyboard and terminal for output")
    parser.add_argument("--quiet", action="store_true", help="Disable audible alarm during testing")
    parser.add_argument("--web-port", type=int, default=8080, help="Dashboard port; 0 turns it off")
    parser.add_argument("--web-host", default="127.0.0.1",
                        help="Dashboard address; the default is reachable only through an SSH tunnel")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Verify OLED initialization and live camera inference")
    mode.add_argument("--test-buttons", action="store_true", help="Confirm physical A, B and C on the OLED")
    mode.add_argument("--test-sound", action="store_true", help="Beep the buzzer and play one alarm pulse")
    mode.add_argument("--history", action="store_true", help="Print recent local runs")
    return parser.parse_args()


def run(args):
    with ExitStack() as stack:
        if args.buzzer and args.buzzer in args.buttons:
            raise ValueError(f"GPIO{args.buzzer} is already used by a button")
        if args.test_sound:
            if args.buzzer:
                with closing(Buzzer(args.buzzer)) as buzzer:
                    buzzer.beep()
                print(f"Buzzer on GPIO{args.buzzer} beeped", flush=True)
            audio = stack.enter_context(closing(Audio(args.alsa_device)))
            audio.process = audio.start_pulse()
            return audio.process.wait(timeout=10)
        if args.history:
            if not (args.data / "history.sqlite").exists():
                print("No finished runs")
                return 0
            history = stack.enter_context(closing(History(args.data / "history.sqlite")))
            for stamp, event, reps, target in history.recent():
                print(f"{datetime.fromtimestamp(stamp):%Y-%m-%d %H:%M:%S}  {event}  {reps}/{target}")
            return 0

        path = args.model or args.data / "pose_landmarker_full.task"
        if args.test_buttons and args.console:
            raise ValueError("--test-buttons requires the OLED and physical inputs")
        if not args.test_buttons and not path.is_file():
            raise FileNotFoundError(f"{path}. Run pi/get_model.py or pass --model.")
        shutdown = Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            previous = signal.signal(sig, lambda *_: shutdown.set())
            stack.callback(signal.signal, sig, previous)
        terminal = Terminal(stack) if args.console else None
        keys = SimpleQueue()
        display = stack.enter_context(closing(OLED())) if not args.console else terminal
        if not args.console:
            stack.enter_context(closing(Buttons(keys, args.buttons)))
        if args.test_buttons:
            seen = set()
            display.show(("Button test", "Press A, B and C", ""))
            while not shutdown.wait(0.045):
                try:
                    key = keys.get_nowait()
                except Empty:
                    continue
                print(f"Button {key} pressed", flush=True)
                seen.add(key)
                display.show(("Button test", "Detected " + " ".join(sorted(seen)), ""))
                if seen == set("ABC"):
                    return 0
            return 1

        display.show(("WakeMove", "Starting camera", ""))
        camera = stack.enter_context(closing(Camera(path, args.camera)))

        if args.check:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and not shutdown.wait(0.1):
                if camera.latest.pose is not None:
                    display.show(("WakeMove check", "Camera inference OK", ""))
                    print(f"{args.camera}: live frame processed by {path.name}")
                    if not args.console:
                        print(f"OLED responded on bus 1, address 0x3C; GPIO inputs {args.buttons} opened")
                    return 0
            raise RuntimeError(camera.latest.error or "Timed out awaiting camera frames")

        history = stack.enter_context(closing(History(args.data / "history.sqlite")))
        app = Controller(history)
        audio = stack.enter_context(closing(Audio(args.alsa_device))) if not args.quiet else None
        buzzer = None
        if args.buzzer and not args.quiet and not args.console:
            buzzer = stack.enter_context(closing(Buzzer(args.buzzer)))
        dashboard = None
        if args.web_port:
            try:
                dashboard = stack.enter_context(closing(Dashboard(camera, args.web_host, args.web_port)))
            except OSError as error:
                LOG.warning("Dashboard unavailable on port %d: %s", args.web_port, error)
        try:
            last_error = camera.latest.error
            while not shutdown.wait(0.045):
                now, uptime = time.time(), time.monotonic()
                reading = camera.latest
                if reading.error != last_error:
                    if reading.error:
                        LOG.warning("Camera: %s", reading.error)
                    last_error = reading.error
                if terminal:
                    key = terminal.key()
                    if key == "Q":
                        break
                    if key in ("A", "B", "C"):
                        keys.put(key)
                try:
                    key = keys.get_nowait()
                except Empty:
                    pass
                else:
                    app.button(key, reading, now, uptime)
                for request in dashboard.pending() if dashboard else ():
                    try:
                        request.error = app.web(request.body, reading, now, uptime)
                    except (KeyError, TypeError, ValueError):
                        request.error = "Invalid request"
                    request.done.set()
                app.update(reading, now, uptime)
                if audio:
                    audio.update(app.flow.ringing, uptime)
                if buzzer:
                    buzzer.update(app.flow.ringing, uptime)
                # A missing speaker only matters when no buzzer can sound the alarm.
                audio_error = bool(audio and audio.error) and buzzer is None
                lines = app.lines(reading, now, uptime, audio_error=audio_error)
                display.show(lines)
                if dashboard:
                    dashboard.publish(app.snapshot(reading, now, uptime, lines, audio_error))
        finally:
            if audio:
                audio.stop()
            if buzzer:
                buzzer.update(False, 0)
            app.stop(time.time(), "Interrupted")
        return 0


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    try:
        return run(arguments())
    except (OSError, ImportError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        LOG.error("%s", error)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
