#!/usr/bin/env python3
"""EMBER Motion Controller test: roll a marble around the LED panel by tilting.

Runs on your PC (Windows, Mac or Linux) with Bluetooth:
    pip install bleak
    python marble.py

It finds the controller ("EMBER Motion"), prints the tilt, and draws a marble
that rolls with gravity. Gestures flash the panel: tap = white, double tap =
green, shake = red, flick = blue. Ctrl+C to stop.
"""
import asyncio
import struct
import sys

try:
    from bleak import BleakClient, BleakScanner
except ImportError:
    sys.exit("Install bleak first:  pip install bleak")

MOTION = "4e9a0002-7f21-4c5b-9e1d-6d2a8e1b0000"
GESTURE = "4e9a0003-7f21-4c5b-9e1d-6d2a8e1b0000"
LEDS = "4e9a0004-7f21-4c5b-9e1d-6d2a8e1b0000"
INFO = "4e9a0005-7f21-4c5b-9e1d-6d2a8e1b0000"
GESTURES = {1: "tap", 2: "double tap", 3: "shake", 4: "flick left", 5: "flick right", 6: "flick up", 7: "flick down"}
FLASH = {1: (255, 255, 255), 2: (40, 255, 80), 3: (255, 40, 30)}


async def main():
    print("Looking for EMBER Motion…")
    dev = await BleakScanner.find_device_by_name("EMBER Motion", timeout=15)
    if not dev:
        sys.exit("Not found: is it powered on and showing the flame with dots?")
    async with BleakClient(dev) as c:
        print("Connected:", (await c.read_gatt_char(INFO)).decode())
        state = {"ax": 0, "ay": 0, "flash": None, "flash_t": 0}

        def on_motion(_h, data):
            seq, ax, ay, az, gx, gy, gz, flags, batt = struct.unpack("<H6hBB", data[:16])
            state["ax"], state["ay"] = ax, ay
            if seq % 20 == 0:
                print(f"\rtilt x {ax:+6d} mg   y {ay:+6d} mg   z {az:+6d} mg ", end="", flush=True)

        def on_gesture(_h, data):
            g = data[0]
            print(f"\n>> {GESTURES.get(g, g)}")
            state["flash"], state["flash_t"] = FLASH.get(g, (40, 120, 255)), 6

        await c.start_notify(MOTION, on_motion)
        await c.start_notify(GESTURE, on_gesture)
        x, y, vx, vy = 15.0, 15.0, 0.0, 0.0
        while True:
            # Gravity pulls the marble the way the panel tilts.
            vx = (vx + state["ax"] / 1000 * 0.6) * 0.92
            vy = (vy - state["ay"] / 1000 * 0.6) * 0.92
            x, y = x + vx, y + vy
            if not 1 <= x <= 30:
                x, vx = min(max(x, 1), 30), -vx * 0.5
            if not 1 <= y <= 30:
                y, vy = min(max(y, 1), 30), -vy * 0.5
            cmds = []
            if state["flash_t"] > 0:
                state["flash_t"] -= 1
                cmds.append(bytes([0x02, *state["flash"]]))          # fill
            else:
                cmds.append(bytes([0x02, 8, 4, 2]))                  # dim background
            cmds.append(bytes([0x07, int(x) - 1, int(y) - 1, 3, 3, 255, 120, 30]))  # marble
            cmds.append(bytes([0x06]))                               # show
            for cmd in cmds:
                await c.write_gatt_char(LEDS, cmd, response=False)
            await asyncio.sleep(1 / 30)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nbye")
