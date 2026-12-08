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
| Motion | `4e9a0002-7f21-4c5b-9e1d-6d2a8e1b0000` | notify | motion samples, ~100 per second |
| Gesture | `4e9a0003-7f21-4c5b-9e1d-6d2a8e1b0000` | notify | one byte per gesture |
| LEDs | `4e9a0004-7f21-4c5b-9e1d-6d2a8e1b0000` | write, write without response | drawing commands |
| Info | `4e9a0005-7f21-4c5b-9e1d-6d2a8e1b0000` | read | JSON: matrix size, sensors, firmware version |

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

Send at most one frame per connection interval: Bluetooth can't carry many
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
unique names, firmware 0.5+).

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
