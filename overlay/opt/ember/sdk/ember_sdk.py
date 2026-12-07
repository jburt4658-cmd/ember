"""EMBER SDK: the small toolkit original EMBER games are written with.

    import ember_sdk as ember

    game = ember.Game("My Game")
    while game.running():
        for action in game.pressed():     # "a", "b", "start", "left", ...
            ...
        if game.held("right"):
            ...
        game.screen.fill((0, 0, 0))       # draw on a 1280x720 surface
        game.present()                    # show it; game.dt = seconds since last frame

    best = game.load("best", 0)           # small saved values (JSON)
    game.save("best", 1234)

Everything else is plain pygame. The screen is always 1280x720 and is scaled
to fit any TV or monitor. Start + Select (or Esc) quits back to the dashboard.

Your own keyboard handling: don't call pygame.event.get() yourself (the SDK
already took this frame's events); use game.events() instead:

    for ev in game.events():
        if ev.type == pygame.KEYDOWN and ev.key == pygame.K_r:
            restart()

While the player types into a text box, set game.typing = True: keys then
only arrive through game.events() (not as actions) and Esc doesn't quit.

Actions: up down left right a b x y lb rb start select
"""
import json
import os
import time

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
import pygame  # noqa: E402
from pygame._sdl2.video import Renderer, Texture, Window  # noqa: E402

try:
    from pygame._sdl2 import controller as _sdlcontroller
except Exception:  # pragma: no cover
    _sdlcontroller = None

W, H = 1280, 720
ACTIONS = ("up", "down", "left", "right", "a", "b", "x", "y", "lb", "rb", "start", "select")
FONT_DIR = "/usr/share/fonts/opentype/inter"

_KEYS = {
    pygame.K_UP: "up", pygame.K_DOWN: "down", pygame.K_LEFT: "left", pygame.K_RIGHT: "right",
    pygame.K_w: "up", pygame.K_s: "down", pygame.K_a: "left", pygame.K_d: "right",
    pygame.K_z: "a", pygame.K_SPACE: "a", pygame.K_RETURN: "start", pygame.K_x: "b",
    pygame.K_c: "x", pygame.K_v: "y", pygame.K_q: "lb", pygame.K_e: "rb",
    pygame.K_RSHIFT: "select", pygame.K_TAB: "select", pygame.K_p: "start",
}


class Game:
    def __init__(self, title="EMBER game", game_id=None):
        self.title = title
        self.id = game_id or os.environ.get("EMBER_GAME_ID") or title.lower().replace(" ", "-")
        self.save_dir = os.environ.get("EMBER_SAVE_DIR") or os.path.join(
            os.path.expanduser("~"), ".local/share/ember/saves", self.id)
        os.makedirs(self.save_dir, exist_ok=True)
        pygame.init()
        pygame.mixer.quit() if os.environ.get("EMBER_NO_AUDIO") else None
        windowed = os.environ.get("EMBER_WINDOWED") == "1"
        if windowed:
            self._window = Window(title, size=(W, H))
        else:
            size = pygame.display.get_desktop_sizes()[0]
            self._window = Window(title, size=size, fullscreen_desktop=True)
        try:
            self._renderer = Renderer(self._window, accelerated=1, vsync=True)
        except Exception:
            self._renderer = Renderer(self._window, accelerated=-1)
        self._renderer.logical_size = (W, H)
        self._texture = Texture(self._renderer, (W, H), streaming=True)
        self.screen = pygame.Surface((W, H))
        pygame.mouse.set_visible(False)
        self.clock = pygame.time.Clock()
        self.dt = 1 / 60
        self.time = 0.0
        self._held = set()
        self._pressed = []
        self._axes = {}
        self._running = True
        self._events = []
        self.typing = False
        self._controllers = {}
        self._controller_ids = set()
        self._joysticks = {}
        if _sdlcontroller:
            _sdlcontroller.init()
        pygame.joystick.init()
        self._refresh_pads()
        self._fonts = {}
        self._last = time.monotonic()

    # ---------------------------------------------------------------- input
    def _refresh_pads(self):
        for i in range(pygame.joystick.get_count()):
            try:
                if _sdlcontroller and _sdlcontroller.is_controller(i):
                    c = _sdlcontroller.Controller(i)
                    jid = c.as_joystick().get_instance_id()
                    self._controllers[jid] = c
                    self._controller_ids.add(jid)
                else:
                    j = pygame.joystick.Joystick(i)
                    self._joysticks[j.get_instance_id()] = j
            except pygame.error:
                pass

    def _down(self, a):
        if a not in self._held:
            self._pressed.append(a)
        self._held.add(a)

    def _up(self, a):
        self._held.discard(a)

    def _axis(self, key, v, neg, pos):
        prev = self._axes.get(key)
        cur = neg if v < -0.5 else pos if v > 0.5 else None
        if cur != prev:
            if prev:
                self._up(prev)
            if cur:
                self._down(cur)
            self._axes[key] = cur

    def _poll(self):
        self._pressed = []
        self._events = pygame.event.get()
        for ev in self._events:
            t = ev.type
            if t == pygame.QUIT:
                self._running = False
            elif t in (pygame.KEYDOWN, pygame.KEYUP) and self.typing:
                continue  # typing into a text box: keys aren't buttons
            elif t in (pygame.KEYDOWN, pygame.KEYUP):
                if t == pygame.KEYDOWN and ev.key == pygame.K_ESCAPE:
                    self._running = False
                a = _KEYS.get(ev.key)
                if a:
                    self._down(a) if t == pygame.KEYDOWN else self._up(a)
            elif t in (pygame.CONTROLLERBUTTONDOWN, pygame.CONTROLLERBUTTONUP):
                a = {
                    pygame.CONTROLLER_BUTTON_A: "a", pygame.CONTROLLER_BUTTON_B: "b",
                    pygame.CONTROLLER_BUTTON_X: "x", pygame.CONTROLLER_BUTTON_Y: "y",
                    pygame.CONTROLLER_BUTTON_LEFTSHOULDER: "lb", pygame.CONTROLLER_BUTTON_RIGHTSHOULDER: "rb",
                    pygame.CONTROLLER_BUTTON_START: "start", pygame.CONTROLLER_BUTTON_BACK: "select",
                    pygame.CONTROLLER_BUTTON_DPAD_UP: "up", pygame.CONTROLLER_BUTTON_DPAD_DOWN: "down",
                    pygame.CONTROLLER_BUTTON_DPAD_LEFT: "left", pygame.CONTROLLER_BUTTON_DPAD_RIGHT: "right",
                }.get(ev.button)
                if ev.button == pygame.CONTROLLER_BUTTON_GUIDE and t == pygame.CONTROLLERBUTTONDOWN \
                        and os.environ.get("EMBER_GUIDE") != "1":
                    self._running = False   # (on EMBER the Xbox button opens the sidebar instead)
                if a:
                    self._down(a) if t == pygame.CONTROLLERBUTTONDOWN else self._up(a)
            elif t == pygame.CONTROLLERAXISMOTION:
                v = ev.value / 32767
                if ev.axis == pygame.CONTROLLER_AXIS_LEFTX:
                    self._axis(("cx", ev.instance_id), v, "left", "right")
                elif ev.axis == pygame.CONTROLLER_AXIS_LEFTY:
                    self._axis(("cy", ev.instance_id), v, "up", "down")
            elif t in (pygame.CONTROLLERDEVICEADDED, pygame.JOYDEVICEADDED,
                       pygame.CONTROLLERDEVICEREMOVED, pygame.JOYDEVICEREMOVED):
                self._refresh_pads()
            elif getattr(ev, "instance_id", None) in self._controller_ids:
                continue
            elif t == pygame.JOYHATMOTION:
                self._axis(("hx", ev.instance_id), ev.value[0], "left", "right")
                self._axis(("hy", ev.instance_id), -ev.value[1], "up", "down")
            elif t == pygame.JOYAXISMOTION and ev.axis in (0, 1):
                self._axis(("j", ev.instance_id, ev.axis), ev.value,
                           *(("left", "right") if ev.axis == 0 else ("up", "down")))
            elif t in (pygame.JOYBUTTONDOWN, pygame.JOYBUTTONUP):
                a = {0: "a", 1: "b", 2: "x", 3: "y", 4: "lb", 5: "rb", 6: "select", 7: "start"}.get(ev.button)
                if a:
                    self._down(a) if t == pygame.JOYBUTTONDOWN else self._up(a)
        if "start" in self._held and "select" in self._held:
            self._running = False

    def pressed(self):
        """Actions pressed since the last frame."""
        return list(self._pressed)

    def events(self):
        """This frame's raw pygame events (keyboard, text, mouse...), for games
        that handle keys of their own. Use this instead of pygame.event.get()."""
        return list(self._events)

    def held(self, action):
        """True while the action's button is held down."""
        return action in self._held

    def running(self):
        self._poll()
        return self._running

    def quit(self):
        self._running = False

    # -------------------------------------------------------------- output
    def present(self, fps=60):
        self._texture.update(self.screen)
        self._renderer.draw_color = (0, 0, 0, 255)
        self._renderer.clear()
        self._renderer.blit(self._texture)
        self._renderer.present()
        self.clock.tick(fps)
        now = time.monotonic()
        self.dt = min(0.05, now - self._last)  # clamp big hitches
        self._last = now
        self.time += self.dt

    def font(self, size, weight="Bold"):
        key = (size, weight)
        if key not in self._fonts:
            try:
                self._fonts[key] = pygame.font.Font(os.path.join(FONT_DIR, f"Inter-{weight}.otf"), size)
            except (OSError, FileNotFoundError):
                self._fonts[key] = pygame.font.Font(None, int(size * 1.3))
        return self._fonts[key]

    def text(self, txt, pos, size=32, color=(240, 236, 232), weight="Bold", anchor="topleft", surf=None):
        img = self.font(size, weight).render(str(txt), True, color)
        r = img.get_rect(**{anchor: pos})
        (surf or self.screen).blit(img, r)
        return r

    # --------------------------------------------------------------- saves
    def _save_path(self):
        return os.path.join(self.save_dir, "save.json")

    def _all(self):
        try:
            with open(self._save_path()) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def load(self, key, default=None):
        return self._all().get(key, default)

    def save(self, key, value):
        data = self._all()
        data[key] = value
        tmp = self._save_path() + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f)
        os.replace(tmp, self._save_path())
