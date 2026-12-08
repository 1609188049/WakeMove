"""Adafruit 128×32 SSD1306 FeatherWing, buttons, buzzer, and Pi audio."""
from array import array
import logging
from math import pi, sin
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time
import wave

LOG = logging.getLogger(__name__)


def render(lines):
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("1", (128, 32))
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default()
    for row, text in enumerate(lines):
        while draw.textlength(text, font=font) > image.width:
            text = text[:-1]
        draw.text((0, row * 10 - 1), text, fill=1, font=font)
    return image


class OLED:
    def __init__(self, bus_number=1):
        from smbus2 import SMBus

        self.bus = SMBus(bus_number)
        self.last_lines = None
        try:
            self._write(0, [
                0xAE, 0xD5, 0x80, 0xA8, 0x1F, 0xD3, 0,
                0x40, 0x8D, 0x14, 0x20, 0, 0xA1, 0xC8,
                0xDA, 0x02, 0x81, 0x8F, 0xD9, 0xF1, 0xDB, 0x40,
                0xA4, 0xA6, 0x2E, 0xAF,
            ])
        except OSError:
            self.bus.close()
            raise

    def _write(self, control, data):
        from smbus2 import i2c_msg

        self.bus.i2c_rdwr(i2c_msg.write(0x3C, bytes([control, *data])))

    def show(self, lines):
        if lines == self.last_lines:
            return
        pixels = render(lines).load()
        data = [sum(int(bool(pixels[x, y + bit])) << bit for bit in range(8))
                for y in range(0, 32, 8) for x in range(128)]
        self._write(0, [0x21, 0, 127, 0x22, 0, 3])
        for offset in range(0, len(data), 32):
            self._write(0x40, data[offset:offset + 32])
        self.last_lines = lines

    def close(self):
        self.bus.close()


class Buttons:
    def __init__(self, queue, pins=(17, 27, 22)):
        from gpiozero import Button
        from gpiozero.pins.lgpio import LGPIOFactory

        if len(set(pins)) != 3 or any(pin < 4 or pin > 27 for pin in pins):
            raise ValueError("Specify three distinct BCM input pins from 4 to 27")
        self.factory = LGPIOFactory()
        self.buttons = []
        try:
            for label, pin in zip("ABC", pins, strict=True):
                button = Button(pin, pull_up=True, bounce_time=0.06, pin_factory=self.factory)
                self.buttons.append(button)
                button.when_pressed = self._enqueue(queue, label)
        except Exception:
            self.close()
            raise

    @staticmethod
    def _enqueue(queue, label):
        def enqueue():
            queue.put(label)
        return enqueue

    def close(self):
        for button in self.buttons:
            button.close()
        self.factory.close()


class Buzzer:
    """Piezo buzzer on a GPIO pin, beeping like the ESP32 firmware: 2.1 kHz, 0.26 s every 0.95 s.

    A PWM tone sounds on both passive buzzers, which need one, and active buzzers.
    """

    FREQUENCY, DUTY = 2100, 0.5
    PERIOD, BEEP = 0.95, 0.26

    def __init__(self, pin=10):
        from gpiozero import PWMOutputDevice
        from gpiozero.pins.lgpio import LGPIOFactory

        if not 4 <= pin <= 27:
            raise ValueError("Specify a BCM output pin from 4 to 27 for the buzzer")
        self.factory = LGPIOFactory()
        try:
            self.device = PWMOutputDevice(pin, frequency=self.FREQUENCY, pin_factory=self.factory)
        except Exception:
            self.factory.close()
            raise
        self.sounding = False
        self.ring_since = None

    def update(self, ringing, now):
        if not ringing:
            self.ring_since = None
            self._sound(False)
            return
        if self.ring_since is None:
            self.ring_since = now
        self._sound((now - self.ring_since) % self.PERIOD < self.BEEP)

    def beep(self, seconds=BEEP):
        self._sound(True)
        try:
            time.sleep(seconds)
        finally:
            self._sound(False)

    def _sound(self, on):
        if on != self.sounding:
            self.device.value = self.DUTY if on else 0
            self.sounding = on

    def close(self):
        self._sound(False)
        self.device.close()
        self.factory.close()


class Audio:
    def __init__(self, device):
        self.device = device
        self.error = False
        self.process = None
        self.next_pulse = 0.0
        self.temp = TemporaryDirectory(prefix="wakemove-audio-")
        self.tone = Path(self.temp.name) / "alarm.wav"
        rate, duration = 16000, 0.28
        samples = array("h", (
            int(9500 * sin(2 * pi * 1400 * index / rate)
                * min(1, index / 160, (rate * duration - index) / 160))
            for index in range(round(rate * duration))
        ))
        with wave.open(str(self.tone), "wb") as output:
            output.setparams((1, 2, rate, 0, "NONE", "not compressed"))
            output.writeframes(samples.tobytes())

    def start_pulse(self):
        return subprocess.Popen(["aplay", "-q", "-D", self.device, str(self.tone)],
                                stdin=subprocess.DEVNULL)

    def update(self, ringing, now):
        if not ringing:
            self.stop()
            return
        if self.process:
            result = self.process.poll()
            if result is None:
                return
            self.process = None
            self.error = result != 0
            if self.error:
                self.next_pulse = now + 4
        if now >= self.next_pulse:
            try:
                self.process = self.start_pulse()
                self.next_pulse = now + 0.95
            except OSError as error:
                if not self.error:
                    LOG.error("Alarm audio: %s", error)
                self.error = True
                self.next_pulse = now + 4

    def stop(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=0.15)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.process = None
        self.next_pulse = 0
        self.error = False

    def close(self):
        self.stop()
        self.temp.cleanup()
