"""Install or restore the WakeMove entry point over the Feather's raw REPL."""
import argparse
from pathlib import Path
import time

import serial
from serial.tools import list_ports


def port_for_feather():
    candidates = [port.device for port in list_ports.comports() if "usbserial" in port.device]
    if len(candidates) != 1:
        raise SystemExit("Specify the Feather port with --port /dev/cu.usbserial-...")
    return candidates[0]


def run(board, code):
    board.write(code.encode("utf-8") + b"\x04")
    if board.read(2) != b"OK":
        raise RuntimeError("The Feather did not acknowledge a raw REPL command.")
    result = board.read_until(b"\x04")
    error = board.read_until(b"\x04")
    if not result.endswith(b"\x04") or not error.endswith(b"\x04") or board.read(1) != b">":
        raise RuntimeError("Timed out waiting for the Feather.")
    if error != b"\x04":
        raise RuntimeError(error[:-1].decode("utf-8", errors="replace"))
    return result[:-1].decode("utf-8", errors="replace")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port")
    parser.add_argument("--restore", action="store_true")
    args = parser.parse_args()
    source = Path(__file__).with_name("wakemove.py").read_bytes()
    board = serial.Serial(port=None, baudrate=115200, timeout=3, exclusive=True)
    board.dtr = False
    board.rts = False
    board.port = args.port or port_for_feather()

    with board:
        for _ in range(4):
            board.write(b"\r\x03\x03")
            time.sleep(0.25)
            board.reset_input_buffer()
            board.write(b"\r\x01")
            if b"raw REPL; CTRL-B to exit" in board.read_until(b"\n>"):
                break
        else:
            raise RuntimeError("No MicroPython REPL. Close other serial clients and check the USB port.")
        try:
            if args.restore:
                run(board, """
import os
assert 'wakemove_previous_main.py' in os.listdir(), 'No previous main.py backup'
os.rename('wakemove_previous_main.py', 'main.py')
""")
                print("Restored the previous main.py.")
                return

            files = run(board, "import os; import ssd1306; print(os.listdir())")
            run(board, "with open('wakemove_stage.py', 'wb') as f: pass")
            for offset in range(0, len(source), 384):
                chunk = source[offset:offset + 384]
                run(board, f"with open('wakemove_stage.py', 'ab') as f: f.write({chunk!r})")
            run(board, """
with open('wakemove_stage.py', 'rb') as f:
    compile(f.read(), 'main.py', 'exec')
""")
            if "'main.py'" in files and "'wakemove_previous_main.py'" not in files:
                run(board, "os.rename('main.py', 'wakemove_previous_main.py')")
                try:
                    run(board, "os.rename('wakemove_stage.py', 'main.py')")
                except RuntimeError:
                    run(board, "os.rename('wakemove_previous_main.py', 'main.py')")
                    raise
            else:
                run(board, "os.rename('wakemove_stage.py', 'main.py')")
            print("Installed WakeMove. Existing boot.py and SSD1306 driver were kept.")
        finally:
            board.write(b"\r\x02\x04")
            time.sleep(0.65)


if __name__ == "__main__":
    main()
