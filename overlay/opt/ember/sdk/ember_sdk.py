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

EMBER Motion Controllers (game.motion):

    m = game.motion
    if m.connected:
        tx, ty = m.tilt                   # -1..1 left/right and back/forward (smoothed)
        ax, ay, az = m.accel              # in g (gravity included, not smoothed)
    m.calibrate()                         # how it's held now counts as level
    for g in m.gestures():                # "tap" "double_tap" "shake" "flick_left" ...
        ...
    m.leds.fill((255, 80, 0))             # the controller's LED panel (32 x 32)
    m.leds.rect(4, 4, 8, 8, (0, 0, 255))
    m.leds.text(2, 12, "HI", (255, 255, 255))
    m.leds.show()                         # draw everything since the last show()
    m.leds.ambient((0, 120, 255))         # or: the controller's own animations, in a colour
    m.leds.idle()                         # or: give the panel back to the controller
    m.identify()                          # flash it (which controller is player 2?)
    m.battery                             # percent, or None if it doesn't know

Several controllers: game.motion.controllers() lists them; game.motion.get(2)
is player 2's. Nothing connected: tilt is (0, 0) and drawing does nothing.
"""
import json
import math
import os
import socket
import threading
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


# ------------------------------------------------------- motion controllers ----
MOTION_PORT = 47800


class _Leds:
    """Drawing on a motion controller's LED panel. Commands are collected and
    sent together on show()."""

    def __init__(self, hub, slot):
        self._hub, self._slot, self._cmds = hub, slot, []

    @staticmethod
    def _c(colour):
        return [max(0, min(255, int(v))) for v in colour[:3]]

    def clear(self):
        self._cmds.append(bytes([0x01]))

    def fill(self, colour):
        self._cmds.append(bytes([0x02, *self._c(colour)]))

    def brightness(self, level):
        self._cmds.append(bytes([0x03, max(0, min(255, int(level)))]))

    def rect(self, x, y, w, h, colour):
        if w > 0 and h > 0:
            self._cmds.append(bytes([0x07, *(max(0, min(255, int(v))) for v in (x, y, w, h)), *self._c(colour)]))

    def pixel(self, x, y, colour):
        self.rect(x, y, 1, 1, colour)

    def text(self, x, y, text, colour, size=1):
        self._cmds.append(bytes([0x04, int(x) & 0xFF, int(y) & 0xFF, *self._c(colour), max(1, min(4, int(size)))])
                          + str(text).encode("ascii", "replace")[:40])

    def image(self, surface):
        """Show a pygame Surface (scaled to the panel's size)."""
        w, h = self._hub.size(self._slot)
        img = pygame.transform.smoothscale(surface, (w, h)) if surface.get_size() != (w, h) else surface
        for y in range(h):
            row = bytearray([0x05, 0, y, w])
            for x in range(w):
                r, g, b = img.get_at((x, y))[:3]
                v = ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)
                row += bytes([v >> 8, v & 0xFF])
            self._cmds.append(bytes(row))

    def show(self):
        self._cmds.append(bytes([0x06]))
        self._hub._send(self._slot, self._cmds)
        self._cmds = []

    def ambient(self, colour, effect=0):
        """The controller's own animations, tinted with this colour (effect:
        0 cycles; 1 fire, 2 embers, 3 plasma, 4 ripples, 5 stars)."""
        self._cmds = []
        self._hub._send(self._slot, [bytes([0x0A, max(0, min(5, int(effect))), *self._c(colour)])])

    def idle(self):
        """Give the panel back to the controller (its own animations)."""
        self._cmds = []
        self._hub._send(self._slot, [bytes([0x09])])


class MotionController:
    """One EMBER Motion Controller. See the module docs."""

    def __init__(self, hub, slot):
        self._hub, self.slot = hub, slot
        self.leds = _Leds(hub, slot)

    @property
    def connected(self):
        return self.slot in self._hub._info

    @property
    def accel(self):
        """(x, y, z) acceleration in g, gravity included (lying flat: z = 1)."""
        return tuple(self._hub._accel.get(self.slot, (0.0, 0.0, 1.0)))

    @property
    def rotation(self):
        """(x, y, z) rotation in degrees per second (0 without a gyroscope)."""
        return tuple(self._hub._gyro.get(self.slot, (0.0, 0.0, 0.0)))

    @property
    def tilt(self):
        """(left/right, back/forward) tilt from -1 to 1 (about 90 degrees each
        way), smoothed a little so it doesn't jitter; level is lying flat, or
        how it was held at the last calibrate()."""
        if not self.connected:
            return (0.0, 0.0)
        rx, ry = self._hub._angles(self.slot)
        ox, oy = self._hub._zero.get(self.slot, (0.0, 0.0))
        return (max(-1.0, min(1.0, (rx - ox) / (math.pi / 2))),
                max(-1.0, min(1.0, (ry - oy) / (math.pi / 2))))

    def calibrate(self):
        """Count the way the controller is held right now as level (tilt 0, 0)."""
        self._hub._zero[self.slot] = self._hub._angles(self.slot)

    def identify(self):
        """Flash the controller's panel for 2 seconds (firmware 0.5+)."""
        self._hub._send_msg({"t": "identify", "c": self.slot})

    @property
    def battery(self):
        """Battery percent, or None if the controller doesn't know (USB powered)."""
        return self._hub._info.get(self.slot, {}).get("battery")

    @property
    def firmware(self):
        return self._hub._info.get(self.slot, {}).get("fw", "")

    def gestures(self):
        """Gestures since the last call: "tap" "double_tap" "shake" "flick_left"
        "flick_right" "flick_up" "flick_down"."""
        return self._hub._take_gestures(self.slot)

    @property
    def name(self):
        return self._hub._info.get(self.slot, {}).get("name", "")


class _MotionHub:
    """The connection to the EMBER Motion service (background thread)."""

    def __init__(self):
        self._info, self._accel, self._gyro, self._gest = {}, {}, {}, {}
        self._smooth, self._zero = {}, {}
        self._sock = None
        self._lock = threading.Lock()
        self._ctrl = {}
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while True:
            try:
                s = socket.create_connection(("127.0.0.1", MOTION_PORT), timeout=3)
                s.settimeout(None)
                self._sock = s
                buf = b""
                while True:
                    data = s.recv(65536)
                    if not data:
                        break
                    buf += data
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        self._handle(json.loads(line))
            except (OSError, ValueError):
                pass
            self._sock = None
            with self._lock:
                self._info.clear()
            time.sleep(2)

    def _handle(self, m):
        t, c = m.get("t"), m.get("c")
        with self._lock:
            if t == "m":
                self._accel[c], self._gyro[c] = m["a"], m.get("g", [0, 0, 0])
                # Tilt: an average over about the last 50 ms (samples come
                # ~50 a second; 100 from firmware before 0.7), so it's steady
                # without feeling slow.
                old = self._smooth.get(c)
                self._smooth[c] = m["a"] if old is None else [o + (n - o) * 0.5 for o, n in zip(old, m["a"])]
            elif t == "gesture":
                q = self._gest.setdefault(c, [])
                q.append(m["g"])
                del q[:-16]                  # a game that never asks doesn't keep them all
            elif t == "connected":
                self._info[c] = m
                self._smooth.pop(c, None)
            elif t == "disconnected":
                self._info.pop(c, None)
            elif t == "battery" and c in self._info:
                self._info[c]["battery"] = m.get("battery")
            elif t == "hello":
                self._info = {d["c"]: d for d in m.get("controllers", [])}

    def _angles(self, slot):
        ax, ay, az = self._smooth.get(slot) or self._accel.get(slot, (0.0, 0.0, 1.0))
        return math.atan2(ax, az), math.atan2(ay, az)

    def _send_msg(self, msg):
        s = self._sock
        if s:
            try:
                s.sendall((json.dumps(msg) + "\n").encode())
            except OSError:
                pass

    def _take_gestures(self, slot):
        with self._lock:
            return self._gest.pop(slot, [])

    def _send(self, slot, cmds):
        s = self._sock
        if not s or slot not in self._info or not cmds:
            return
        try:
            s.sendall((json.dumps({"t": "leds", "c": slot, "cmds": [c.hex() for c in cmds]}) + "\n").encode())
        except OSError:
            pass

    def size(self, slot):
        i = self._info.get(slot, {})
        return i.get("w", 32), i.get("h", 32)

    # Public: the first controller by default.
    def get(self, slot):
        if slot not in self._ctrl:
            self._ctrl[slot] = MotionController(self, slot)
        return self._ctrl[slot]

    def controllers(self):
        return [self.get(s) for s in sorted(self._info)]

    def __getattr__(self, name):          # game.motion.tilt etc. = player 1's controller
        return getattr(self.get(min(self._info) if self._info else 1), name)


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

    @property
    def motion(self):
        """EMBER Motion Controllers (see the module docs). Connects on first use."""
        if not hasattr(self, "_motion"):
            self._motion = _MotionHub()
        return self._motion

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
