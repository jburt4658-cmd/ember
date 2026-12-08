#!/usr/bin/env python3
"""EMBER Motion Controller test: roll a marble around the LED panel by tilting.

Over the USB cable (no Bluetooth needed):
    pip install pyserial
    python marble.py --serial COM3          (Windows: the port in Arduino IDE > Tools > Port)

Over Bluetooth:
    pip install bleak
    python marble.py

Tilt to roll the marble. Gestures flash the panel: tap = white, double tap =
green, shake = red, flick = blue. Ctrl+C to stop.
"""
import argparse
import asyncio
import struct
import sys
import time

SERVICE = "4e9a0001-7f21-4c5b-9e1d-6d2a8e1b0000"
MOTION = "4e9a0002-7f21-4c5b-9e1d-6d2a8e1b0000"
GESTURE = "4e9a0003-7f21-4c5b-9e1d-6d2a8e1b0000"
LEDS = "4e9a0004-7f21-4c5b-9e1d-6d2a8e1b0000"
INFO = "4e9a0005-7f21-4c5b-9e1d-6d2a8e1b0000"
GESTURES = {1: "tap", 2: "double tap", 3: "shake", 4: "flick left", 5: "flick right", 6: "flick up", 7: "flick down"}
FLASH = {1: (255, 255, 255), 2: (40, 255, 80), 3: (255, 40, 30)}


class Marble:
    """The game: shared by both connections."""
    def __init__(self):
        self.ax = self.ay = 0
        self.flash, self.flash_t = None, 0
        self.x, self.y, self.vx, self.vy = 15.0, 15.0, 0.0, 0.0
        self.count = 0

    def motion(self, ax, ay, az):
        self.ax, self.ay = ax, ay
        self.count += 1
        if self.count % 20 == 0:
            print(f"\rtilt x {ax:+6d} mg   y {ay:+6d} mg   z {az:+6d} mg ", end="", flush=True)

    def gesture(self, g):
        print(f"\n>> {GESTURES.get(g, g)}")
        self.flash, self.flash_t = FLASH.get(g, (40, 120, 255)), 6

    def frame(self):
        """The LED commands for the next frame."""
        self.vx = (self.vx + self.ax / 1000 * 0.6) * 0.92
        self.vy = (self.vy - self.ay / 1000 * 0.6) * 0.92
        self.x, self.y = self.x + self.vx, self.y + self.vy
        if not 1 <= self.x <= 30:
            self.x, self.vx = min(max(self.x, 1), 30), -self.vx * 0.5
        if not 1 <= self.y <= 30:
            self.y, self.vy = min(max(self.y, 1), 30), -self.vy * 0.5
        if self.flash_t > 0:
            self.flash_t -= 1
            bg = bytes([0x02, *self.flash])
        else:
            bg = bytes([0x02, 8, 4, 2])
        return [bg, bytes([0x07, int(self.x) - 1, int(self.y) - 1, 3, 3, 255, 120, 30]), bytes([0x06])]


def run_serial(port):
    try:
        import serial
    except ImportError:
        sys.exit("Install pyserial first:  pip install pyserial")
    game = Marble()
    with serial.Serial(port, 115200, timeout=0) as s:
        print(f"Connected on {port}")
        s.write(b"S1\n")                       # start streaming
        buf = b""
        next_frame = last_hello = time.monotonic()
        try:
            while True:
                buf += s.read(4096)
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    parts = line.decode(errors="replace").split()
                    if len(parts) == 4 and parts[0] == "M":
                        game.motion(*(int(p) for p in parts[1:]))
                    elif len(parts) == 2 and parts[0] == "G":
                        game.gesture(int(parts[1]))
                if time.monotonic() - last_hello > 1:      # firmware 0.5 stops 3 s after the PC goes quiet
                    last_hello = time.monotonic()
                    s.write(b"S1\n")
                if time.monotonic() >= next_frame:
                    next_frame += 1 / 30
                    for cmd in game.frame():
                        s.write(b"L " + cmd.hex().encode() + b"\n")
                time.sleep(0.003)
        finally:
            s.write(b"S0\n")


async def run_ble():
    try:
        from bleak import BleakClient, BleakScanner
    except ImportError:
        sys.exit("Install bleak first:  pip install bleak   (or use --serial PORT over USB)")
    print("Looking for EMBER Motion…")

    def is_ours(d, adv):          # "EMBER Motion" (firmware 0.4) or "EMBER Motion 3F2A" (0.5+)
        return (adv.local_name or d.name or "").startswith("EMBER Motion") or \
            SERVICE in [u.lower() for u in (adv.service_uuids or [])]
    dev = await BleakScanner.find_device_by_filter(is_ours, timeout=15)
    if not dev:
        sys.exit("Not found: is it powered on and showing the flame?")
    game = Marble()
    async with BleakClient(dev) as c:
        info = (await c.read_gatt_char(INFO)).decode()
        print("Connected:", info)
        batch = '"proto":' in info and '"proto":1' not in info      # firmware 0.2+: a frame in one write

        def on_motion(_h, data):
            seq, ax, ay, az, gx, gy, gz, flags, batt = struct.unpack("<H6hBB", data[:16])
            game.motion(ax, ay, az)

        await c.start_notify(MOTION, on_motion)
        await c.start_notify(GESTURE, lambda _h, d: game.gesture(d[0]))
        while True:
            frame = game.frame()
            if batch:
                await c.write_gatt_char(LEDS, bytes([0x08]) + b"".join(bytes([len(x)]) + x for x in frame), response=False)
            else:
                for cmd in frame:
                    await c.write_gatt_char(LEDS, cmd, response=False)
            await asyncio.sleep(1 / 30)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="EMBER Motion Controller marble test")
    ap.add_argument("--serial", metavar="PORT", help="use the USB cable (e.g. COM3, /dev/ttyACM0) instead of Bluetooth")
    a = ap.parse_args()
    try:
        run_serial(a.serial) if a.serial else asyncio.run(run_ble())
    except KeyboardInterrupt:
        print("\nbye")
