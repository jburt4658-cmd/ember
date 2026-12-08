# Making games for EMBER

EMBER runs two kinds of games:

- **Retro games** (NES, SNES, GBA, PS1) through RetroArch: just files in a `roms/` folder.
- **Originals**: games made for EMBER. They show up under **Originals** in the
  Library, and can be published to the **Store**.

## An original game

A game is a folder with a `manifest.json`:

```
my-game/
  manifest.json
  main.py        the game
  cover.png      store/library art, 640x400 (optional, recommended)
  ...            anything else it needs (images, sounds, levels)
```

```json
{
  "id": "my-game",
  "title": "My Game",
  "version": "1.0",
  "author": "Your name",
  "genre": "Puzzle",
  "players": "1",
  "description": "One or two sentences for the store page.",
  "runtime": "python",
  "entry": "main.py"
}
```

- `id`: letters, numbers and `-` only; must match the folder name.
- `version`: bump it when you publish a change, and consoles will offer an update.
- `price` (optional): makes it a paid game, e.g. `"price": "4.99"` (pounds).
  See **Paid games** below.
- `runtime`:
  - `python`: runs `entry` with Python 3 and pygame (built into EMBER).
  - `exec`: runs `entry` as a Linux x86-64 program. Use it for games exported
    from Godot, Unity, or written in C/Rust, etc. (EMBER marks the file as a
    program itself, so zips made on Windows work too.)
  - `libretro`: a homebrew ROM played by one of EMBER's emulators. Add
    `"system": "nes"` (or `snes`, `gba`) and `"rom": "game.nes"`.
    Only publish homebrew you have the rights to distribute.

## Writing it in Python: the EMBER SDK

```python
import pygame
import ember_sdk as ember

game = ember.Game("My Game")
x = 640
while game.running():                      # False after Start + Select, Esc, or the Guide button
    for action in game.pressed():          # buttons pressed this frame
        if action == "a":
            print("jump!")
    if game.held("left"):
        x -= 300 * game.dt                 # game.dt = seconds since the last frame
    if game.held("right"):
        x += 300 * game.dt

    game.screen.fill((20, 18, 24))         # always 1280x720, scaled to fit the screen
    game.text("Hello EMBER", (640, 300), 48, anchor="midtop")
    pygame.draw.circle(game.screen, (255, 112, 40), (int(x), 450), 30)
    game.present()

game.save("best", 1234)                    # small saved values, kept per game
best = game.load("best", 0)
```

### Your own keys and text input

The SDK reads each frame's events inside `game.running()`, so **don't call
`pygame.event.get()` yourself** (the queue is already empty). Use
`game.events()` for keys of your own, and set `game.typing = True` while a
text box is open, so typed keys don't also act as buttons and Esc doesn't quit:

```python
for ev in game.events():
    if ev.type == pygame.KEYDOWN and ev.key == pygame.K_r:
        restart()

game.typing = name_box_open
if name_box_open:
    for ev in game.events():
        if ev.type == pygame.KEYDOWN and ev.unicode.isprintable():
            name += ev.unicode
```

Actions: `up down left right a b x y lb rb start select`. Controllers, D-pads,
sticks and the keyboard all map to them, so you don't handle devices yourself.
Everything else is plain [pygame](https://www.pygame.org/docs/).

`store/games/ember-dash` and `store/games/lantern-drift` are complete examples.

## Trying a game on a console

Two ways (neither is checked or signed, so only install games you trust):

- **Device Portal** (easiest): turn on **Settings > Developer mode** on the
  console, open the address it shows in a browser on your PC, type the PIN,
  and drop a zip of the game folder on the **Games** tab.
- **USB stick**: copy the game folder into a `games/` folder on the stick
  (`games/my-game/manifest.json`) and plug it in.

The game appears under **Library > Originals**. If it won't start, the
dashboard says so, and **Logs > Last game** in the Device Portal shows why.

## Games from Godot, Unity and other engines

Export for **Linux, x86_64**, then add a `manifest.json` next to the exported
program and zip the whole export folder:

```json
{
  "id": "neon-bay",
  "title": "Neon Bay",
  "version": "1.0",
  "author": "Your name",
  "genre": "Action",
  "players": "1",
  "description": "One or two sentences for the store page.",
  "runtime": "exec",
  "entry": "Neon Bay.x86_64"
}
```

- `entry` is the exported program (spaces in the name are fine). The `title`
  shown on the dashboard doesn't have to match the file name.
- **Godot**: keep the `.pck` next to the program if your export has one (newer
  exports often build it into the program). The `.sh` Godot makes is only a
  helper script: EMBER doesn't need it.
- **Unity**: keep the `_Data` folder and `UnityPlayer.so` next to the program.
- Windows builds (`.exe`) don't run: export for Linux.

**Controls** need no special API: the handheld's buttons and sticks reach your
game as a normal gamepad, so use your engine's usual gamepad input. In Godot,
give every action a Joypad Button / Joypad Axis event in
**Project Settings > Input Map** (keyboard-only actions won't respond).
Don't use the **EMBER button**: EMBER uses it to open its sidebar (pause,
quit) over your game.

**Sound** works through PulseAudio or ALSA, which Godot and Unity use by default.

**Touchscreen**: every EMBER handheld has a 6.2-inch touchscreen, so you can
design for touch. Touches reach your game as normal touch events (Godot:
`InputEventScreenTouch` / `InputEventScreenDrag`; most engines also turn a tap
into a mouse click). Remember the player's hands are usually on the controls:
touch works best for menus and occasional actions, not as the only way to play.

**Small screen**: on 6.2 inches, text smaller than about 24 px at 1080p is hard
to read. Keep important text and buttons big, and test on the handheld itself.

**The EMBER button and the sidebar**: pressing the EMBER button pauses your game
(EMBER stops the process) and opens EMBER's sidebar. When the player resumes,
your game carries on where it was. It may have missed a few seconds of real
time, and the first frame after resuming can report a very large delta (Godot's
`_process` delta isn't capped; physics catches up at most 8 steps). If your game
counts time or moves things by `delta`, cap it, e.g. `delta = min(delta, 0.1)`.

## The EMBER Motion Controller

A controller with no sticks or buttons, just movement, and a 32×32 LED panel
on top. Players pair it in **Settings > Motion controllers**.

**Python (EMBER SDK):**

```python
m = game.motion
if m.connected:
    tx, ty = m.tilt                 # -1..1: tilted left/right, back/forward (smoothed)
    ax, ay, az = m.accel            # acceleration in g (lying flat: z = 1)
m.calibrate()                       # however it's held right now counts as level
for g in m.gestures():              # "tap" "double_tap" "shake" "flick_left"
    ...                             # "flick_right" "flick_up" "flick_down"
m.leds.fill((255, 80, 0))           # draw on the controller's LED panel...
m.leds.rect(4, 4, 8, 8, (0, 0, 255))
m.leds.text(2, 12, "HI", (255, 255, 255))
m.leds.show()                       # ...and show it (up to ~30 times a second)
```

When the game is done with the panel, `m.leds.idle()` gives it back to the
controller's own animations (`m.leds.ambient(colour)` tints them; EMBER also
does this when your game quits). `m.identify()` flashes a controller's panel,
handy for "which one is player 2?". `m.battery` is a percent, or `None` when
the controller doesn't know (the prototype runs on USB power).

**Calibrate.** Players hold the controller in different ways (on a lap,
pointing at the screen...). Call `m.calibrate()` at a calm moment, e.g. at the
end of a short "get ready" before each round, as Ember Roll does, so "level"
is however they're holding it. Don't calibrate while they're moving it.

`game.motion.controllers()` lists every connected controller (party games);
`game.motion.get(2)` is player 2's. With none connected, `tilt` is `(0, 0)`
and drawing does nothing, so offer stick controls too. **Ember Roll** in the
Store (`store/games/ember-roll`) is a complete example.

**Other engines (Godot, Unity...):** connect to `127.0.0.1:47800` (TCP). Each
line is one JSON message: `{"t": "m", "c": 1, "a": [x, y, z], "g": [x, y, z]}`
for motion, `{"t": "gesture", "c": 1, "g": "shake"}`, and `connected` /
`disconnected` messages, and `{"t": "battery", "c": 1, "battery": 80}`. Send
`{"t": "leds", "c": 1, "cmds": ["02ff0000", "06"]}` to draw (commands in
`hardware/motion-controller/PROTOCOL.md`) and `{"t": "identify", "c": 1}` to
flash it. Tilt from acceleration: `atan2(x, z)` left/right and `atan2(y, z)`
back/forward; average the last few samples so it doesn't jitter. Send at most
about 30 panel frames a second (Bluetooth drops the rest).

Design for movement: big, forgiving gestures; show the player what to do on
the LED panel; and don't need precise rotation, since the prototype has no
gyroscope (tilt, swings, shakes, taps and flicks all work).

## Making games run well

Games run on the **EMBER handheld**: an AMD processor whose built-in graphics
are roughly as fast as a **laptop GeForce GTX 1650**. That runs most indie 3D
games at 60 FPS, and bigger 3D games at low to medium settings.
It runs on a battery, though: the lighter your game, the longer the battery
lasts and the cooler the handheld stays. Aim for **60 FPS, or at least a steady
30**, on the handheld itself.

### Measuring

Play the game on the handheld with the **Device Portal** open on your PC
(**Overview**). It shows live:

- **Frame rate**, with a graph of the last minute.
- **CPU** load per core, the **graphics chip**'s speed against its maximum,
  and the **temperature**.
- A line saying what's holding the game back.

Godot games also write `Project FPS: …` to **Logs > Last game** every second.

| What you see | Bottleneck | What helps |
|---|---|---|
| Graphics chip at or near its max speed | GPU | Resolution, shadows, MSAA, effects (first list below) |
| One CPU core near 100%, graphics chip not maxed | CPU | Physics, AI, object counts (second list below) |
| Temperature 90 °C or more, FPS drops after a few minutes | Heat | The handheld slows itself to cool down: lighter settings overall |
| Nothing maxed out, low FPS | Something else | Loading during play, V-Sync, or waiting on the disk |

### Lighter on the graphics chip (GPU)

- **Renderer**: in Godot, **Forward+** runs well on the handheld. Its most
  expensive effects (SDFGI, volumetric fog, SSR, SSIL) are where the frame
  rate goes: turn them on only where they matter, or offer them as a setting.
  **Mobile** or **Compatibility** (Project Settings > Rendering > Renderer) are
  much lighter if you want maximum battery life.
- **Render at a lower resolution**: a 3D resolution scale of 0.6–0.8
  (Godot: `rendering/scaling_3d/scale`) is the single biggest win.
- **Shadows**: smaller shadow maps, harder (fewer filter samples), and a
  shorter shadow distance (50–80 m).
- **No MSAA**; use FXAA if you need smoothing.
- **Fewer lights that cast shadows**, lower texture sizes, simpler shaders,
  no SSAO or glow.
- **Level of detail**: lower-detail models and shorter draw distance far away.

### Lighter on the processor (CPU)

- **Physics at 60 ticks a second**, not 120 (Godot: `physics/common/physics_ticks_per_second`).
- **Fewer moving things**: pedestrians, cars and particles cost CPU every frame.
  Spawn fewer, and despawn things far from the player.
- **Cheaper scripts**: avoid work in every frame that could happen less often
  (timers, only checking nearby objects).

### A good order to try

1. Turn off the expensive Forward+ effects (or try the Mobile renderer) and
   check the FPS.
2. Lower the resolution scale, then the shadow settings, then turn MSAA off.
3. If the graphics chip still isn't maxed out but FPS is low, cut physics ticks
   and object counts.
4. Play for 15 minutes and check the temperature and FPS haven't drifted
   (handhelds heat up, then slow down to cool off).
5. Then turn things back up one at a time, watching the FPS, until you find
   the limit.

Example: Ash & Asphalt, an open-city Godot game, went from unplayable to a
steady 23–24 FPS on a 2015 test laptop (Intel HD 5500, far weaker than the
handheld) with smaller, harder shadows reaching only 70 m, no MSAA, 80%
resolution, physics at 60 ticks, and fewer pedestrians and parked cars.

## The Retro app

Emulation isn't built into EMBER: it's the **Retro** app in the Store
(RetroArch, its NES/SNES/GBA/PS1 cores, controller profiles and settings,
bundled with the libraries they need). The emulators are Nestopia (NES),
bsnes-mercury (SNES), mGBA (GBA) and PCSX ReARMed (PS1), all free software that
can ship in a product that's sold; the workflow only uses Debian's main archive
so a non-free one can't slip in. It's built by the **Build Retro app**
workflow (Actions tab), which packages it in a Debian 13 container, compiles
the PS1 core, uploads it to the store release and refreshes the catalog. Run it
again with a higher version to ship an update. The sources are in
`store/app-src/retro` and `tools/build-retro-app.sh`.

## Publishing to the Store

The easiest way is the **[Developer Console](developer-console.md)**: drop the
game's zip on the web page; it's scanned for malware and checked, and you
publish it once it passes. Or, for small games, straight in the repository:

1. Put the folder in `store/games/` in this repository (with a `cover.png`).
2. Commit and push to the default branch.
3. The **Publish EMBER Store** workflow packages every game, signs the catalog
   with your `UPDATE_SIGNING_KEY` secret, and uploads it to the `store`
   release. Consoles see it the next time they open the Store tab.

To update a game, change it, bump `version` in its manifest, and push.

### Paid games

Add `"price": "4.99"` to the manifest. When the Store is published, the game's
package is encrypted, so it can't be downloaded and played from the web or
copied to another console.

- **Kickstarter backers** choose one paid game free: it shows as
  **FREE FOR BACKERS** on their console. How backer consoles are set up at the
  factory is in [backer-units.md](backer-units.md).
- **Everyone else** sees the price and "Coming soon": buying games isn't
  available yet.
- Test a paid game before you price it: sideload it through the Device Portal
  (sideloaded games are never locked), then add the price and publish.

`tools/make-covers.py` shows how the example covers were drawn.
