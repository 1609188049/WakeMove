# WakeMove

WakeMove runs locally on a Raspberry Pi 4 Model B. A USB camera provides the frames for Google MediaPipe Pose Landmarker pose tracking. The 128×32 OLED shows the alarm state, three buttons control the demo, and SQLite records wake-up events. Camera frames are processed in memory.

## Raspberry Pi hardware

The display is the [Adafruit 128×32 SSD1306 OLED FeatherWing](https://www.adafruit.com/product/2900), I²C address `0x3C`. Power the FeatherWing from the Pi's 3.3 V rail. Check these connections against the pin labels with the Pi powered down.

| FeatherWing | Raspberry Pi 4 BCM signal | Physical header pin |
| --- | --- | ---: |
| 3V | 3.3 V | 1 |
| SDA | GPIO2 (I²C data) | 3 |
| SCL | GPIO3 (I²C clock) | 5 |
| GND | Ground | 6 |
| A | GPIO17 | 11 |
| B | GPIO27 | 13 |
| C | GPIO22 | 15 |
| Buzzer + | GPIO10 | 19 |
| Buzzer − | Ground | 20 |

The app treats the A, B and C switches as active-low inputs with pull-ups. The FeatherWing's **Reset** button is independent of the three controls. Connect the camera to a USB-A port. The buzzer sounds the alarm with the same pattern as the earlier ESP32 firmware: a 2.1 kHz tone for 0.26 s every 0.95 s. A PWM tone works for both passive and active buzzers. A GPIO pin supplies only a few milliamps, so drive a magnetic buzzer that draws more through a transistor. Use `--buzzer PIN` for a different BCM pin or `--buzzer 0` to turn it off. A speaker or headphones on the Pi's audio output, or a USB audio device, also plays the alarm. The OLED has no speaker.

## Set up and start on the Pi

Use 64-bit Raspberry Pi OS Bookworm or Trixie with Python 3.11 or newer. Run these commands in the project directory on the Pi. Package setup and model download need network access. After setup, the demo can run offline.

```sh
sudo raspi-config nonint do_i2c 0
sudo apt update
sudo apt install python3-venv python3-gpiozero python3-lgpio i2c-tools alsa-utils
python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install -r pi/requirements.txt
.venv/bin/python -m pip install --no-deps mediapipe==1.2.3
.venv/bin/python pi/get_model.py
.venv/bin/python pi/wakemove.py
```

MediaPipe is installed with `--no-deps` because its own dependency list pulls in the full `opencv-contrib-python`, which would replace the headless OpenCV that the Pi uses. `pi/requirements.txt` lists what Pose Landmarker needs instead.

`pi/get_model.py` downloads the **full** Pose Landmarker model by default, and WakeMove loads it from `~/.local/share/wakemove/pose_landmarker_full.task`. Use `--variant pose-lite` for a faster, less accurate model, or `--variant pose-heavy` for the most accurate and slowest one, then pass its path with `--model`. The earlier MoveNet models still work: `--variant lightning` or `--variant thunder` downloads a `.tflite` file, and WakeMove uses MoveNet whenever `--model` ends in `.tflite`. MoveNet crops each frame around the body after the first detection, so keypoints stay accurate when you are far from the camera.

If the Pi is offline during setup, the model can be downloaded on the Mac with `python3 pi/get_model.py --output ./pose_landmarker_full.task`, then copied to the Pi. Pass its new path with `--model`. If the Pi and Mac are connected only by USB-C, [Raspberry Pi USB Gadget Mode](https://www.raspberrypi.com/news/usb-gadget-mode-in-raspberry-pi-os-ssh-over-usb/) provides SSH over the cable on supported Raspberry Pi OS Trixie installations. The link can work without Wi-Fi.

## Open the dashboard from the Mac

While `pi/wakemove.py` runs, it also serves a web dashboard on the Pi at port 8080. The dashboard shows the live camera with the detected pose and bed zone, alarm controls, what the OLED shows, and recent runs. Drag a box over the camera view to set the bed zone, or choose **Auto-detect zone** and sit at the bed edge for eight seconds. Use **−** and **+** next to **Jumping jacks** to choose how many reps dismiss the alarm, from 1 to 50. The choice is saved and applies from the next alarm; the OLED buttons use it too.

When you finish the jumping jacks, the dashboard opens a **You're up!** window. It shows how many days in a row you have completed the alarm, with the last 12 weeks as a calendar, followed by today's date, the weather and your to-dos. A day you have not finished yet does not break the streak until it is over. Add or check off to-dos and choose **Set city** for the weather in that window. If you close it, **Show streak and briefing** in the alarm panel opens it again until the next alarm. The browser looks up the city and the forecast from [Open-Meteo](https://open-meteo.com), which needs no account, so the computer viewing the dashboard needs internet access for the weather. The Pi stores only the city name and coordinates, along with the to-dos, in its history database. The OLED and the A, B and C buttons keep working alongside the dashboard.

By default the dashboard listens only on the Pi itself, so the camera view is not exposed to the network. To open it on the Mac, forward the port over SSH and keep this terminal open:

```sh
ssh -N -L 8080:localhost:8080 grp18@wakemove.local
```

Then open <http://localhost:8080> on the Mac. VS Code Remote-SSH can forward the port for you: open the **Ports** panel and add port 8080. Pass `--web-port 0` to turn the dashboard off, or `--web-host 0.0.0.0` to allow other devices on the network to open it without a tunnel. The dashboard has no login, so only do this on a network you trust.

## Run a wake-up demo

1. Aim the camera so it can see your hips when seated as well as your head, hands, and feet in the exercise area.
2. Press **A** to cycle the menu to **Set bed zone**, then press **B**. Sit where the alarm should start and hold that position until the screen says **Bed zone saved**.
3. Select **Demo in 10 seconds** and stay in the bed zone until the alarm starts. To schedule a specific local time, choose **Set wake time**, use **A** to advance the hour and minute, and press **B** to confirm each field.
4. Stand up and move outside the bed zone. When the screen switches to **Jumping jacks**, face the camera. Start with your hands down and feet together. Raise both hands and spread your feet, then return to the starting position.
5. Do the chosen number of reps to dismiss the alarm. The default is five; change it on the dashboard. Press **C** at any point to stop it manually. Use **Last run** in the menu to see the outcome.

The alarm uses the Pi's system clock. Check the local time before scheduling when the Pi is offline. Leave WakeMove running while the alarm is armed. Calibration, the selected wake time, and run history are saved in `~/.local/share/wakemove/history.sqlite`.

## Check individual devices

- `.venv/bin/python pi/wakemove.py --test-buttons` displays and prints each button as you press it.
- `.venv/bin/python pi/wakemove.py --check` initializes the OLED, opens the GPIO inputs, and verifies one frame of camera inference.
- `.venv/bin/python pi/wakemove.py --test-sound` beeps the buzzer once, then plays one alarm pulse through the speaker. Run `aplay -L` to list outputs and pass `--alsa-device NAME` to choose one.
- `.venv/bin/python pi/wakemove.py --console --quiet` uses a terminal and the camera. Use **A**, **B** and **C** on the keyboard, and **Q** to quit.
- Use `--camera /dev/video2` if the USB camera uses a different V4L2 device. Use `--buttons 17 27 22` to specify different BCM pin assignments in A/B/C order.

## Earlier Mac and ESP32 demo

WakeMove uses the MacBook’s built-in camera and Apple Vision to track body poses locally. The Mac sends alarm updates over USB to an Adafruit Feather ESP32 V2, which drives the buzzer, onboard red LED, and I²C OLED. The demo saves alarm events and jumping-jack counts. Camera frames are processed in memory.

### Run the Mac demo

1. Connect the Feather to your Mac with a USB data cable and open **WakeMove.app**. Once you see **ESP32 connected**, click **Enable camera**. Allow camera access when macOS prompts you.
2. Position the MacBook so the camera can see the edge of the bed and the space next to it. Drag a box around the bed edge or a demo chair. Your hips should be inside the box when seated, with enough space beside it to keep your whole body in frame while standing and exercising.
3. Click **Start 10-second demo** and sit inside the box. Wait for **Bed zone detected** and then for the alarm to sound. To schedule a specific time, turn on **Set a wake time**.
4. When the alarm sounds, stand up, step outside the yellow box, and stand still briefly. When **Do 5 jumping jacks** appears, face the camera. Start with your hands down and feet together. Raise both hands and spread your feet, then return to the starting position to complete one rep.
5. After the fifth rep, the ESP32 silences the alarm. The completed run appears under **Recent runs**.

To stop early, click **Stop manually**, press Esc, or hold the Feather’s user button for about one second. If USB communication drops, the Feather silences the alarm within about eight seconds. Reconnect USB to start another run.

### Mac and ESP32 hardware and history

- The firmware supports 128×32 SSD1306 OLEDs at I²C address `0x3C` or `0x3D`. The Feather V2 uses GPIO22 for SDA and GPIO20 for SCL. If you see **OLED undetected**, you can still follow progress in the Mac app. Check the display’s model and pin labels, then disconnect USB power before adjusting the power, ground, or signal wires.
- The firmware drives the buzzer on GPIO14, matching this board’s previous course setup. The onboard red LED flashes while the alarm is sounding.
- Keep WakeMove running and the MacBook lid open while an alarm is armed. Keep the camera unobstructed during the demo. WakeMove uses the Mac’s clock and communicates with the Feather over USB serial.
- The local SQLite database is at `~/Library/Application Support/WakeMove/history.sqlite`. It records when the alarm was armed and triggered, when bed exit was verified, and how the run ended. The folder button under **Recent runs** reveals the database in Finder.

### Mac source code and firmware recovery

- `mac/` contains the SwiftUI interface, Apple Vision pose tracking, USB serial connection, and SQLite history code. To rebuild the app with Xcode Command Line Tools, run `./build-mac.sh` from this folder. The bundled app is ready to run on this Mac.
- `firmware/wakemove.py` is the MicroPython firmware. It uses the `ssd1306.py` driver already on the Feather. Quit WakeMove and close any serial monitors, then run `python3 firmware/deploy.py` using a Python environment with `pyserial` installed. If more than one USB serial device is connected, pass the Feather’s device path with `--port`.
- The original `main.py` is saved on the Feather as `wakemove_previous_main.py`. To restore it, quit WakeMove and run `python3 firmware/deploy.py --restore`. The original `boot.py` and SSD1306 driver are still on the board.
