"""WakeMove firmware for the Adafruit Feather ESP32 V2 (MicroPython)."""
import select
import sys
import time
from machine import Pin, PWM, SoftI2C
import ssd1306

REPS_REQUIRED = 5
BUZZER_PIN = 14
OLED_HEIGHT = 32
LINK_TIMEOUT_MS = 8000

power = Pin(2, Pin.OUT, value=1)  # STEMMA QT / NeoPixel power
led = Pin(13, Pin.OUT, value=0)
button = Pin(38, Pin.IN)  # Feather V2 user switch with board pull-up
buzzer = PWM(Pin(BUZZER_PIN), freq=2100, duty_u16=0)
time.sleep_ms(40)

oled = None
oled_address = "-"
try:
    sda = Pin(22, Pin.OPEN_DRAIN, Pin.PULL_UP, value=1)
    scl = Pin(20, Pin.OPEN_DRAIN, Pin.PULL_UP, value=1)
    i2c = SoftI2C(sda=sda, scl=scl, freq=100000, timeout=2500)
    devices = i2c.scan()
    for address in (0x3C, 0x3D):
        if address in devices:
            oled = ssd1306.SSD1306_I2C(128, OLED_HEIGHT, i2c, addr=address)
            oled_address = "%02x" % address
            break
except OSError:
    pass

state = "READY"
reps = 0
wake_at = ""
last_contact = time.ticks_ms()
ring_since = last_contact
sounding = False
pressed_at = None

labels = {
    "READY": ("READY", "Start on your Mac"),
    "ARMED": ("ALARM SET", ""),
    "BED": ("ALARM ON", "Stand + leave bed"),
    "MOVE": ("JUMPING JACKS", ""),
    "DONE": ("NICE WORK", "Alarm dismissed"),
    "STOPPED": ("ALARM STOPPED", "Manual override"),
    "LOST": ("MAC DISCONNECTED", "Alarm silenced"),
}


def report():
    print("WM1 %s %d %s" % (state, reps, oled_address))


def draw():
    global oled, oled_address
    if oled is None:
        return
    title, detail = labels[state]
    if state == "ARMED":
        detail = wake_at
    elif state == "MOVE":
        detail = "%d of %d" % (reps, REPS_REQUIRED)
    try:
        oled.fill(0)
        oled.text("WakeMove", 0, 0)
        oled.text(title, 0, 12)
        oled.text(detail[:16], 0, 24)
        oled.show()
    except OSError:
        oled = None
        oled_address = "-"


def transition(next_state, count=0):
    global state, reps, ring_since
    state = next_state
    reps = count
    if state == "BED":
        ring_since = time.ticks_ms()
    draw()
    report()


def process(line):
    global last_contact, wake_at
    parts = line.split()
    if len(parts) < 2 or parts[0] != "WM":
        return
    last_contact = time.ticks_ms()
    cmd = parts[1]
    if cmd == "HELLO":
        report()
    elif cmd == "ARM" and len(parts) == 3 and state not in ("BED", "MOVE"):
        wake_at = parts[2][:8]
        transition("ARMED")
    elif cmd == "RING" and state == "ARMED":
        transition("BED")
    elif cmd == "EXIT" and state == "BED":
        transition("MOVE")
    elif cmd == "REP" and state == "MOVE" and len(parts) == 3 and parts[2] == str(reps + 1):
        count = reps + 1
        transition("DONE" if count == REPS_REQUIRED else "MOVE", count)
    elif cmd == "STOP" and state in ("ARMED", "BED", "MOVE"):
        transition("STOPPED", reps)
    else:
        report()


poll = select.poll()
poll.register(sys.stdin, select.POLLIN)
line = ""
discard_line = False
draw()
report()

try:
    while True:
        while poll.poll(0):
            char = sys.stdin.read(1)
            if not char:
                break
            if char in "\r\n":
                if line and not discard_line:
                    process(line)
                line = ""
                discard_line = False
            elif len(line) < 64:
                line += char
            else:
                discard_line = True

        now = time.ticks_ms()
        active = state in ("ARMED", "BED", "MOVE")
        if active and time.ticks_diff(now, last_contact) >= LINK_TIMEOUT_MS:
            transition("LOST", reps)
        if button.value():
            pressed_at = None
        elif pressed_at is None:
            pressed_at = now
        elif active and time.ticks_diff(now, pressed_at) >= 650:
            transition("STOPPED", reps)

        should_sound = state in ("BED", "MOVE") and time.ticks_diff(now, ring_since) % 950 < 260
        if sounding != should_sound:
            sounding = should_sound
            led.value(sounding)
            buzzer.duty_u16(16384 if sounding else 0)
        time.sleep_ms(12)
finally:
    buzzer.duty_u16(0)
    buzzer.deinit()
    led.off()
