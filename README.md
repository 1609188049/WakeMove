# WakeMove Demo

WakeMove uses the MacBook’s built-in camera and Apple Vision to track body poses locally. The Mac sends alarm updates over USB to an Adafruit Feather ESP32 V2, which drives the buzzer, onboard red LED, and I²C OLED. The demo saves alarm events and jumping-jack counts. Camera frames are processed in memory.

## Run the demo

1. Connect the Feather to your Mac with a USB data cable and open **WakeMove.app**. Once you see **ESP32 connected**, click **Enable camera**. Allow camera access when macOS prompts you.
2. Position the MacBook so the camera can see the edge of the bed and the space next to it. Drag a box around the bed edge or a demo chair. Your hips should be inside the box when seated, with enough space beside it to keep your whole body in frame while standing and exercising.
3. Click **Start 10-second demo** and sit inside the box. Wait for **Bed zone detected** and then for the alarm to sound. To schedule a specific time, turn on **Set a wake time**.
4. When the alarm sounds, stand up, step outside the yellow box, and stand still briefly. When **Do 5 jumping jacks** appears, face the camera. Start with your hands down and feet together. Raise both hands and spread your feet, then return to the starting position to complete one rep.
5. After the fifth rep, the ESP32 silences the alarm. The completed run appears under **Recent runs**.

To stop early, click **Stop manually**, press Esc, or hold the Feather’s user button for about one second. If USB communication drops, the Feather silences the alarm within about eight seconds. Reconnect USB to start another run.

## Hardware and history

- The firmware supports 128×32 SSD1306 OLEDs at I²C address `0x3C` or `0x3D`. The Feather V2 uses GPIO22 for SDA and GPIO20 for SCL. If you see **OLED undetected**, you can still follow progress in the Mac app. Check the display’s model and pin labels, then disconnect USB power before adjusting the power, ground, or signal wires.
- The firmware drives the buzzer on GPIO14, matching this board’s previous course setup. The onboard red LED flashes while the alarm is sounding.
- Keep WakeMove running and the MacBook lid open while an alarm is armed. Keep the camera unobstructed during the demo. WakeMove uses the Mac’s clock and communicates with the Feather over USB serial.
- The local SQLite database is at `~/Library/Application Support/WakeMove/history.sqlite`. It records when the alarm was armed and triggered, when bed exit was verified, and how the run ended. The folder button under **Recent runs** reveals the database in Finder.

## Source code and firmware recovery

- `mac/` contains the SwiftUI interface, Apple Vision pose tracking, USB serial connection, and SQLite history code. To rebuild the app with Xcode Command Line Tools, run `./build-mac.sh` from this folder. The bundled app is ready to run on this Mac.
- `firmware/wakemove.py` is the MicroPython firmware. It uses the `ssd1306.py` driver already on the Feather. Quit WakeMove and close any serial monitors, then run `python3 firmware/deploy.py` using a Python environment with `pyserial` installed. If more than one USB serial device is connected, pass the Feather’s device path with `--port`.
- The original `main.py` is saved on the Feather as `wakemove_previous_main.py`. To restore it, quit WakeMove and run `python3 firmware/deploy.py --restore`. The original `boot.py` and SSD1306 driver are still on the board.
