# EMBER Motion Controller (prototype)

A motion-only controller: no sticks or buttons, just movement, with an LED
matrix on top. Prototype hardware: **Adafruit Matrix Portal S3** (ESP32-S3,
LIS3DH accelerometer) + a **32x32 HUB75 RGB LED panel**.

- `PROTOCOL.md`: the Bluetooth protocol (the firmware and EMBER both follow it)
- `firmware/ember_motion/`: the controller's firmware (Arduino)
- `tools/marble.py`: test from your PC: tilt to roll a marble on the panel

What the panel shows on a console: on the Home screen, the cover of the game
in the middle of the carousel (or the dock button's icon); while a game runs,
the game's own drawing, or the controller's animations in the game's colour;
anywhere else, the controller's own idle screen.

## Build and flash

1. Arduino IDE > Boards Manager: install **esp32** by Espressif (3.x).
2. Library Manager: install **Adafruit Protomatter** and **Adafruit LIS3DH**
   (accept their dependencies, e.g. Adafruit GFX, Adafruit BusIO).
3. Tools > Board: **Adafruit MatrixPortal ESP32-S3**; Tools > USB CDC On Boot: **Enabled**;
   Tools > Partition Scheme: leave the default, **TinyUF2 8MB (2MB APP/3.7MB FATFS)**
   (updates over Bluetooth need its two app slots: not a "No OTA" scheme).
4. Plug the panel's ribbon cable and power into the Matrix Portal, connect USB-C,
   open `firmware/ember_motion/ember_motion.ino`, and Upload.
   (If uploading doesn't start: hold BOOT, press RESET, release BOOT.)

The panel shows an orange flame, a four-character code (e.g. `3F2A`) and
blinking dots: it's waiting for a console. It appears on the console as
**EMBER Motion 3F2A**, so you can tell which is which with several around.
When a console connects, the panel shows a green tick. Serial Monitor (115200)
shows whether the accelerometer was found and every gesture.

## Updates over Bluetooth

From firmware 0.6 you only flash by USB once: after that the console updates
it. Changing the firmware in this folder on the main branch runs the **Publish
motion controller firmware** workflow, which compiles it, signs it with the
motion firmware key and publishes it (the `motion-firmware` release). Consoles
then offer **Update firmware** for that controller in Settings > Motion
controllers; it takes a minute or two over Bluetooth, the panel shows the
progress, and the controller restarts with the new firmware. Firmware that
isn't signed with the key is refused (see PROTOCOL.md, "Firmware updates").
Remember to raise `FW_VERSION` when you change it.

On the console: **Settings > Motion controllers** pairs it, and choosing a
paired controller offers **Update firmware** (when there's a newer one), **Test** (a live view of its tilt and gestures, also
on its panel), **Identify** (it flashes) and **Forget**. It also says when
the controller's firmware is older than the latest.

## Test

**Over the USB cable** (no Bluetooth needed): `pip install pyserial`, then
`python tools/marble.py --serial COM3` (use the port Arduino IDE shows under
Tools > Port; close the Serial Monitor first).

**Over Bluetooth**: `pip install bleak`, then `python tools/marble.py`.

Tilt to roll the marble; tap, double-tap, shake and flick flash the panel.

The USB link uses the same drawing commands as Bluetooth (PROTOCOL.md): the PC
sends `S1` to start, motion comes back as `M ax ay az` lines and gestures as
`G n`, and drawing commands go out as `L <hex bytes>` lines.

## Prototype limits

- The LIS3DH is an accelerometer only (no gyroscope): tilt, swings, shakes,
  taps and flicks work; precise rotation (aiming by turning the wrist) needs a
  6-axis sensor (e.g. BMI270, LSM6DS3) in the real controller. The protocol
  already has room for gyroscope data.
- Runs on USB power (a HUB75 panel draws too much for a small battery).
  Wake-on-motion sleep and battery reporting come with the real hardware.
- Gesture thresholds are tuned on simulated movement: if real swings feel too
  sensitive or not enough, change `JOLT` (1500 milli-g) in `detectGestures()`.
