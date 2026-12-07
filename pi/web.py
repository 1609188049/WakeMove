"""Serve the WakeMove dashboard: live camera preview, alarm controls and history."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Event, Thread

LOG = logging.getLogger(__name__)
PAGE = Path(__file__).with_name("dashboard.html")
BOUNDARY = "wakemove-frame"


class Request:
    """A dashboard command, answered by the main loop that owns the alarm state."""

    def __init__(self, body):
        self.body = body
        self.error = None
        self.done = Event()


class Dashboard:
    def __init__(self, camera, host="127.0.0.1", port=8080):
        self.camera = camera
        self.state = {}
        self.requests = SimpleQueue()
        self.closing = Event()
        self.server = ThreadingHTTPServer((host, port), _handler(self, PAGE.read_bytes()))
        self.server.daemon_threads = True
        self.thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.25}, daemon=True)
        self.thread.start()
        LOG.info("Dashboard at http://%s:%d", host, self.server.server_address[1])

    def publish(self, state):
        self.state = state

    def pending(self):
        while True:
            try:
                yield self.requests.get_nowait()
            except Empty:
                return

    def close(self):
        self.closing.set()
        self.server.shutdown()
        self.server.server_close()


def _handler(dashboard, page):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):
            LOG.debug("%s %s", self.address_string(), format % args)

        def _send(self, status, body, content_type):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status, value):
            self._send(status, json.dumps(value).encode(), "application/json")

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path == "/":
                self._send(200, page, "text/html; charset=utf-8")
            elif path == "/api/state":
                self._json(200, dashboard.state)
            elif path == "/stream.mjpg":
                self._stream()
            else:
                self._json(404, {"error": "Not found"})

        def do_POST(self):
            if self.path != "/api/command":
                return self._json(404, {"error": "Not found"})
            # A JSON content type makes cross-site pages send a CORS preflight, which this server never grants.
            if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                return self._json(415, {"error": "Send JSON"})
            try:
                length = int(self.headers.get("Content-Length", 0))
                if not 0 < length <= 4096:
                    raise ValueError
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                return self._json(400, {"error": "Invalid request"})
            request = Request(body)
            dashboard.requests.put(request)
            if not request.done.wait(3):
                return self._json(503, {"error": "WakeMove is not responding"})
            if request.error:
                return self._json(409, {"error": request.error})
            self._json(200, {"ok": True})

        def _stream(self):
            self.send_response(200)
            self.send_header("Content-Type", f"multipart/x-mixed-replace; boundary={BOUNDARY}")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            last = None
            try:
                while not dashboard.closing.wait(0.08):
                    frame = dashboard.camera.frame
                    if frame is None or frame is last:
                        continue
                    last = frame
                    jpeg = dashboard.camera.encode(frame)
                    if jpeg:
                        self.wfile.write(f"--{BOUNDARY}\r\nContent-Type: image/jpeg\r\n"
                                         f"Content-Length: {len(jpeg)}\r\n\r\n".encode())
                        self.wfile.write(jpeg)
                        self.wfile.write(b"\r\n")
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                pass

    return Handler
