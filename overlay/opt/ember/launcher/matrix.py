"""EMBER launcher: the Motion Controller's LED matrix follows the dashboard.

On Home the panel shows what's selected: the cover of the game in the middle
of the carousel, or the dock button's icon. Anywhere else (and when a game
starts) the controller goes back to its own animations.

Talks to the ember-motion service (127.0.0.1:47800, JSON lines) from a
background thread, so a missing service or controller never slows the
dashboard down. Frames are 32 rows of 0x05 pixel runs then 0x06 show; the
service batches them into as few Bluetooth writes as it can.
"""
import json
import queue
import socket
import threading
import time

import pygame as _rp      # real pixels

PORT = 47800
SETTLE = 0.18             # wait for the carousel to stop before drawing (s)


def rgb565(r, g, b):
    v = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
    return bytes([v >> 8, v & 0xFF])


def frame_cmds(img, brightness=1.0):
    """A w x h real pygame surface -> hex LED commands for one whole frame."""
    w, h = img.get_size()
    cmds = []
    for y in range(h):
        row = bytearray([0x05, 0, y, w])
        for x in range(w):
            r, g, b, *_ = img.get_at((x, y))
            row += rgb565(int(r * brightness), int(g * brightness), int(b * brightness))
        cmds.append(row.hex())
    cmds.append("06")
    return cmds


def fit_square(surf, size):
    """A square from the lower middle of a cover, scaled to size x size. (Cover
    titles are usually along the top, and text is just noise at 32 pixels: the
    picture under it reads better.)"""
    w, h = surf.get_size()
    side = int(min(w, h) * 0.8)
    crop = surf.subsurface(((w - side) // 2, h - side, side, side))
    if crop.get_bitsize() not in (24, 32):
        crop = crop.convert(32)
    small = _rp.transform.smoothscale(crop, (size * 4, size * 4))     # two steps: smoother
    return _rp.transform.smoothscale(small, (size, size))


class MatrixLink:
    """The dashboard's connection to the ember-motion service: draws on the
    panels, and keeps each controller's latest motion and gestures (for
    Settings > Motion controllers > Test)."""

    def __init__(self):
        self.ctrls = {}               # slot -> (w, h)
        self.info = {}                # slot -> what the service said about it (name, address, fw...)
        self.accel = {}               # slot -> latest [x, y, z] in g
        self.gestures = []            # [(time, slot, name)], newest last
        self.out = queue.Queue(maxsize=4)
        self.lock = threading.Lock()
        threading.Thread(target=self._run, daemon=True).start()

    @property
    def connected(self):
        return bool(self.ctrls)

    def size(self):
        with self.lock:
            sizes = list(self.ctrls.values())
        return sizes[0] if sizes else (32, 32)

    def slot_of(self, address):
        with self.lock:
            return next((c for c, i in self.info.items() if i.get("address") == address), None)

    def identify(self, slot):
        self.send(None, msg={"t": "identify", "c": slot})

    def send(self, cmds, slot=None, msg=None):
        """One whole frame (or [\"09\"] for idle) to every connected controller
        (or just `slot`). Drops it if the service is behind: only the newest
        frame matters."""
        while True:
            try:
                self.out.put_nowait((cmds, slot, msg))
                return
            except queue.Full:
                try:
                    self.out.get_nowait()
                except queue.Empty:
                    pass

    def _run(self):
        while True:
            try:
                s = socket.create_connection(("127.0.0.1", PORT), timeout=2)
            except OSError:
                time.sleep(5)
                continue
            s.settimeout(0.05)
            buf = b""
            try:
                while True:
                    try:
                        data = s.recv(65536)
                        if not data:
                            break
                        buf += data
                        while b"\n" in buf:
                            line, buf = buf.split(b"\n", 1)
                            self._message(line)
                    except socket.timeout:
                        pass
                    try:
                        cmds, only, msg = self.out.get(timeout=0.02)
                    except queue.Empty:
                        continue
                    if msg:
                        s.sendall((json.dumps(msg) + "\n").encode())
                        continue
                    with self.lock:
                        slots = [only] if only in self.ctrls else ([] if only else list(self.ctrls))
                    for c in slots:
                        s.sendall((json.dumps({"t": "leds", "c": c, "cmds": cmds}) + "\n").encode())
            except OSError:
                pass
            finally:
                s.close()
                with self.lock:
                    self.ctrls.clear()
                    self.info.clear()
                self.changed = True
            time.sleep(2)

    changed = False

    def _message(self, line):
        try:
            m = json.loads(line)
        except ValueError:
            return
        t = m.get("t")
        if t == "m":
            self.accel[m.get("c")] = m.get("a")
            return
        if t == "gesture":
            self.gestures = (self.gestures + [(time.monotonic(), m.get("c"), m.get("g"))])[-8:]
            return
        with self.lock:
            if t == "hello":
                self.info = {c["c"]: c for c in m.get("controllers", [])}
                self.ctrls = {c["c"]: (c.get("w", 32), c.get("h", 32)) for c in m.get("controllers", [])}
            elif t == "connected":
                self.info[m["c"]] = m
                self.ctrls[m["c"]] = (m.get("w", 32), m.get("h", 32))
            elif t == "disconnected":
                self.ctrls.pop(m.get("c"), None)
                self.info.pop(m.get("c"), None)
            elif t == "battery" and m.get("c") in self.info:
                self.info[m["c"]]["battery"] = m.get("battery")
                return
            else:
                return
        self.changed = True             # (re)draw for the new controller


class MatrixMixin:
    """Keeps the panel in step with the dashboard; call matrix_tick() each frame."""

    def matrix_init(self):
        self.matrix = MatrixLink()
        self.matrix_key = None           # what the panel shows now
        self.matrix_want = (None, 0.0)   # what it should show, and since when

    def matrix_target(self):
        if self.modal and self.modal.get("kind") == "motiontest":
            return "test"                 # the test screen draws on the panel itself
        if self.tab != 0 or self.setup or self.modal or getattr(self, "playing", None):
            return "idle"
        it = self.current()
        if it is None:
            return "idle"
        if it.kind == "carousel":
            return ("game", it.data["game"]["path"])
        if it.kind == "dock":
            return ("dock", it.data["key"])
        return ("dock", "store" if it.kind == "carousel_store" else "library")

    def matrix_tick(self):
        link = getattr(self, "matrix", None)
        if link is None:
            return
        if link.changed:
            link.changed = False
            self.matrix_key = None       # a controller came or went: draw again
        if not link.connected:
            return
        target = self.matrix_target()
        now = time.monotonic()
        if target != self.matrix_want[0]:
            self.matrix_want = (target, now)
        if target == self.matrix_key or now - self.matrix_want[1] < SETTLE:
            return
        if abs(getattr(self, "carousel_pos", 0) - round(getattr(self, "carousel_pos", 0))) > 0.05:
            return                       # still sliding
        self.matrix_key = target
        if target == "test":
            return
        if target == "idle":
            link.send(["09"])
            return
        try:
            img = self.matrix_image(target, link.size())
        except Exception as e:           # never let the panel break the dashboard
            print("matrix:", e, flush=True)
            img = None
        link.send(frame_cmds(img, 0.85) if img is not None else ["09"])

    def matrix_image(self, target, size):
        import scaled as pygame
        w, h = size
        kind, key = target
        if kind == "game":
            g = self.by_path.get(key)
            if not g:
                return None
            art = self.game_art(g, (320, 200), hero=True)
            return fit_square(art.s, min(w, h))
        # A dock button: its icon, like on screen.
        surf = pygame.Surface((60, 60))
        surf.fill((0, 0, 0))
        pygame.draw.circle(surf, (255, 112, 40), (30, 30), 28, 3)
        self.draw_dock_glyph(surf, key, (30, 31))
        return _rp.transform.smoothscale(surf.s.convert(32) if surf.s.get_bitsize() not in (24, 32) else surf.s, (w, h))
