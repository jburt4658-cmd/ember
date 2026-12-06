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
- `runtime`:
  - `python`: runs `entry` with Python 3 and pygame (built into EMBER).
  - `exec`: runs `entry` as a Linux x86-64 program. Use it for games exported
    from Godot, Unity, or written in C/Rust, etc. Mark the file executable.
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

    game.screen.fill((20, 18, 24))         # always 1280x720, scaled to fit the TV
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

Copy the game folder into a `games/` folder on a USB stick
(`games/my-game/manifest.json`), plug it in, and it appears under
**Library > Originals**. These sideloaded games aren't checked or signed, so
only copy games you trust.

## The Retro app

Emulation isn't built into EMBER: it's the **Retro** app in the Store
(RetroArch, its NES/SNES/GBA/PS1 cores, controller profiles and settings,
bundled with the libraries they need). It's built by the **Build Retro app**
workflow (Actions tab), which packages it in a Debian 13 container, compiles
the PS1 core, uploads it to the store release and refreshes the catalog. Run it
again with a higher version to ship an update. The sources are in
`store/app-src/retro` and `tools/build-retro-app.sh`.

## Publishing to the Store

1. Put the folder in `store/games/` in this repository (with a `cover.png`).
2. Commit and push to the default branch.
3. The **Publish EMBER Store** workflow packages every game, signs the catalog
   with your `UPDATE_SIGNING_KEY` secret, and uploads it to the `store`
   release. Consoles see it the next time they open the Store tab.

To update a game, change it, bump `version` in its manifest, and push.

`tools/make-covers.py` shows how the example covers were drawn.
