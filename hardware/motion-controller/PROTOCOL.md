# EMBER Motion Controller: Bluetooth protocol (v1)

The controller is a Bluetooth Low Energy peripheral named **`EMBER Motion XXXX`**,
where XXXX is four hex digits from its Bluetooth address (firmware 0.5+; earlier
firmware is just `EMBER Motion`). The panel shows the same four characters while
it waits for a console, so players can tell controllers apart when pairing.
Everything is in one custom GATT service. Multi-byte numbers are
little-endian unless noted.

**Service** `4e9a0001-7f21-4c5b-9e1d-6d2a8e1b0000`

| Characteristic | UUID | Properties | What it carries |
|---|---|---|---|
| Motion | `4e9a0002-7f21-4c5b-9e1d-6d2a8e1b0000` | notify | motion samples, ~50 per second (100 before firmware 0.7) |
| Gesture | `4e9a0003-7f21-4c5b-9e1d-6d2a8e1b0000` | notify | one byte per gesture |
| LEDs | `4e9a0004-7f21-4c5b-9e1d-6d2a8e1b0000` | write, write without response | drawing commands |
| Info | `4e9a0005-7f21-4c5b-9e1d-6d2a8e1b0000` | read | JSON: matrix size, sensors, firmware version |
| Update | `4e9a0006-7f21-4c5b-9e1d-6d2a8e1b0000` | write, write without response, notify | firmware updates (firmware 0.6+) |

## Motion (notify, 16 bytes)

| Bytes | Type | Meaning |
|---|---|---|
| 0-1 | uint16 | sequence number (wraps) |
| 2-7 | 3 x int16 | acceleration x, y, z in milli-g (gravity included: lying flat, z is about +1000) |
| 8-13 | 3 x int16 | rotation x, y, z in tenths of a degree per second (0 when there's no gyroscope) |
| 14 | uint8 | flags: bit 0 = has gyroscope, bit 1 = charging |
| 15 | uint8 | battery percent (255 = unknown) |

Axes, holding the controller like a TV remote pointing at the screen: x to the
right, y forward (towards the screen), z up.

## Gesture (notify, 1 byte)

| Value | Gesture |
|---|---|
| 1 | tap |
| 2 | double tap |
| 3 | shake |
| 4 | flick left |
| 5 | flick right |
| 6 | flick up |
| 7 | flick down |

## LEDs (write)

Each write is one command: a command byte, then its data. Drawing commands
draw into a back buffer; **0x06 show** puts it on the matrix (no flicker).

| Command | Data | Effect |
|---|---|---|
| 0x01 clear | (none) | clear the back buffer |
| 0x02 fill | r, g, b | fill the back buffer with one colour |
| 0x03 brightness | level (0-255) | overall brightness for everything drawn after |
| 0x04 text | x (int8), y (int8), r, g, b, size (1-4), then UTF-8 text | draw text (5x7 font, size = scale) |
| 0x05 pixels | x, y, count, then count x RGB565 (big-endian) | a run of pixels left to right from (x, y) |
| 0x06 show | (none) | show the back buffer |
| 0x07 rect | x, y, w, h, r, g, b | filled rectangle |
| 0x09 idle | (none) | back to the controller's own screen (the console sends it when a game quits) |
| 0x0A ambient | effect (0 = cycle; 1 fire, 2 embers, 3 plasma, 4 ripples, 5 stars), r, g, b | the controller's own animations, tinted with this colour (the console sends the playing game's colour) |
| 0x0B identify | (none) | flash white with the controller's code for 2 seconds, then its own screen until the console draws again (firmware 0.5+) |
| 0x08 batch | length, command, length, command, ... | several commands in one write (firmware 0.2+, `"proto": 2` in Info): send a whole frame at once |

The controller leaves the connection timing to the console (it doesn't ask
for a short interval) and keeps its traffic low, so it shares the radio well
with gamepads connected to the same console. Send at most one frame per connection interval: Bluetooth can't carry many
separate writes a second, so batch each frame (0x08) and drop frames rather
than queue them.

Writes can be up to the negotiated MTU minus 3 bytes (the firmware asks for
247, so about 120 pixels per 0x05 write).

## Info (read)

JSON, for example:

```json
{"name": "EMBER Motion 3F2A", "id": "3F2A", "fw": "0.5", "w": 32, "h": 32, "accel": "LIS3DH", "gyro": false, "proto": 3}
```

`proto`: 1 (firmware 0.1), 2 (0x08 batch, firmware 0.2+), 3 (0x0B identify,
unique names, firmware 0.5+), 4 (firmware updates, firmware 0.6-0.7: their updates always time out, a
bug), 5 (firmware 0.8+: working firmware updates, `"ota": 1`).

## Firmware updates (Update characteristic, firmware 0.6+)

The new firmware goes into the controller's other app slot while the current
one keeps running. Only when all of it has arrived, its SHA-256 matches and
its **signature** checks out does the controller switch to it and restart.
The signature is ECDSA P-256 over the image's SHA-256 (DER), made with the
EMBER motion firmware key; the public half is built into the firmware
(`overlay/etc/ember/motion-firmware.pub`). Anything else is refused and the
controller carries on with its old firmware.

Writes to the controller (multi-byte numbers little-endian):

| Command | Data | |
|---|---|---|
| 0x01 begin | size (uint32), SHA-256 (32 bytes), signature length (uint8), signature | starts (or restarts) an update |
| 0x02 data | offset (uint32), bytes | the next part of the image (write without response) |
| 0x03 end | (none) | check it and switch to it |
| 0x04 abort | (none) | forget it |

Notifications from the controller, 6 bytes: type, status, value (uint32):

| Type | Meaning |
|---|---|
| 0x81 begun | status 0: ready (value = size); else an error below |
| 0x82 progress | value = bytes written so far (every 2 KB and at the end) |
| 0x83 done | status 0: installed, restarting in about a second; else an error |
| 0x84 resend | a write went missing: carry on from offset `value` |

Errors: 1 busy, 2 too big, 3 no app slot (a partition scheme without OTA),
4 SHA-256 doesn't match, 5 signature not valid, 6 flash write failed, 7 bad
request, 8 not started, 9 incomplete, 10 timed out (15 s without a write).

Flow control: keep at most about 4 KB unacknowledged (the controller queues 24
writes) and wait for progress notifications; on 0x84 go back to that offset.
If nothing comes back for a second or so, resend from the last acknowledged
offset. The controller pauses motion notifications and drawing while updating
and shows a progress bar on its panel.

## What the panel shows by itself

- Waiting for a console: the EMBER flame, the controller's code and waiting dots.
- A console connected: a green tick, until the console draws something.
- Connected, nothing drawing: the ambient animations (0x0A sets their colour).

## Gestures (how the firmware detects them)

Gravity (a slow average of the readings) is taken away first, so gestures work
however the controller is held. A *jolt* is movement over 1.5 g.

- **Shake**: 3 jolts within 700 ms; at most one shake a second while it goes on.
- **Flick**: a single jolt (the hand stopping afterwards can add a second), in
  the direction of its strongest moment, sent 250 ms after it ends if no shake
  followed.
- **Tap / double tap**: the accelerometer's own click detector.

## USB (serial) link

The same controller can be used over its USB cable (115200 baud, text lines),
e.g. for testing on a PC without Bluetooth:

| Direction | Line | Meaning |
|---|---|---|
| to the controller | `S1` / `S0` | start / stop streaming |
| to the controller | `I` | what it is: answers `I {json}` (the Info JSON; firmware 0.5+) |
| from the controller | `M ax ay az` | motion sample in milli-g, ~100 per second |
| from the controller | `G n` | gesture (numbers as above) |
| to the controller | `L <hex>` | one LEDs command, as hex bytes (e.g. `L 02ff0000` = fill red) |

Send `S1` again about once a second: from firmware 0.5 streaming stops (and the
panel goes back to waiting) 3 seconds after the PC goes quiet, e.g. when a
script is closed.
