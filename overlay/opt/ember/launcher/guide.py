"""EMBER launcher: running games, and the in-game sidebar (the Xbox button).

While a game runs the dashboard has no window (the game gets the GPU and the
screen to itself) but keeps listening to the controllers. Pressing the Xbox
button pauses the game, takes a picture of the screen, and opens a sidebar on
top of it: Resume, save/load state and the Retro menu (Retro games), Quit game.
"""
import ctypes
import ctypes.util
import json
import math
import os
import signal
import socket
import subprocess
import sys
import time

import pygame as _rp      # real pixels (the screenshot)
import scaled as pygame  # 1280x720 layout, drawn at the real resolution

W, H = 1280, 720
TEXT = (240, 236, 232)
TEXT_DIM = (160, 152, 146)
TEXT_FAINT = (105, 99, 95)
EMBER = (255, 112, 40)
EMBER_HOT = (255, 170, 60)
DARK = (25, 20, 18)
SIDEBAR_W = 420
RETRO_CMD_PORT = 55355


# ------------------------------------------------------------ screenshot ----
class _XImage(ctypes.Structure):
    pass


class _Funcs(ctypes.Structure):
    _fields_ = [("create_image", ctypes.c_void_p),
                ("destroy_image", ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(_XImage))),
                ("get_pixel", ctypes.c_void_p), ("put_pixel", ctypes.c_void_p),
                ("sub_image", ctypes.c_void_p), ("add_pixel", ctypes.c_void_p)]


_XImage._fields_ = [("width", ctypes.c_int), ("height", ctypes.c_int), ("xoffset", ctypes.c_int),
                    ("format", ctypes.c_int), ("data", ctypes.POINTER(ctypes.c_char)),
                    ("byte_order", ctypes.c_int), ("bitmap_unit", ctypes.c_int),
                    ("bitmap_bit_order", ctypes.c_int), ("bitmap_pad", ctypes.c_int),
                    ("depth", ctypes.c_int), ("bytes_per_line", ctypes.c_int),
                    ("bits_per_pixel", ctypes.c_int), ("red_mask", ctypes.c_ulong),
                    ("green_mask", ctypes.c_ulong), ("blue_mask", ctypes.c_ulong),
                    ("obdata", ctypes.c_void_p), ("f", _Funcs)]


def grab_screen():
    """The whole X screen as a 1280x720 pygame Surface (None if it can't)."""
    try:
        x11 = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XDefaultRootWindow.restype = ctypes.c_ulong
        x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        x11.XDisplayWidth.argtypes = x11.XDisplayHeight.argtypes = [ctypes.c_void_p, ctypes.c_int]
        x11.XGetImage.restype = ctypes.POINTER(_XImage)
        x11.XGetImage.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_uint, ctypes.c_uint, ctypes.c_ulong, ctypes.c_int]
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        dpy = x11.XOpenDisplay(None)
        if not dpy:
            return None
        try:
            w, h = x11.XDisplayWidth(dpy, 0), x11.XDisplayHeight(dpy, 0)
            img = x11.XGetImage(dpy, x11.XDefaultRootWindow(dpy), 0, 0, w, h, 0xFFFFFFFF, 2)  # ZPixmap
            if not img:
                return None
            try:
                im = img.contents
                if im.bits_per_pixel != 32:
                    return None
                raw = ctypes.string_at(im.data, im.bytes_per_line * h)
                surf = _rp.image.frombuffer(raw, (im.bytes_per_line // 4, h), "BGRA")
                surf = surf.subsurface((0, 0, w, h)).copy()
            finally:
                img.contents.f.destroy_image(img)
        finally:
            x11.XCloseDisplay(dpy)
        # Fit 1280x720 (the dashboard's canvas), like the screen does.
        # Fit the dashboard's canvas (real pixels), then hand it over in layout units.
        cw, ch = round(W * pygame.scale()), round(H * pygame.scale())
        fit = min(cw / w, ch / h)
        sw, sh = max(1, int(w * fit)), max(1, int(h * fit))
        out = _rp.Surface((cw, ch))
        flat = _rp.Surface((w, h))      # drop the (meaningless) alpha byte
        flat.blit(surf, (0, 0))
        out.blit(_rp.transform.smoothscale(flat, (sw, sh)) if (sw, sh) != (w, h) else flat, ((cw - sw) // 2, (ch - sh) // 2))
        return pygame.Surface(_real=out, _logical=(W, H))
    except Exception as e:  # never let a screenshot problem break the game
        print("screenshot failed:", e, file=sys.stderr)
        return None


def perf_dir():
    """Where the running game's performance numbers go (read by the Device Portal)."""
    d = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or "/run/ember-session", "perf")
    try:
        os.makedirs(d, exist_ok=True)
        return d
    except OSError:
        return None


def accent_colour(game, fallback=(255, 112, 40)):
    """The main colour of a game's cover art (for the motion controller's
    animations): the most common vivid hue, at full brightness."""
    import colorsys
    path = (game or {}).get("cover")
    if not path:
        return fallback
    try:
        img = _rp.transform.smoothscale(_rp.image.load(path), (64, 40))
    except Exception:
        return fallback
    bins = {}                                      # 12 hue bins: weight and colour sums
    for y in range(img.get_height()):
        for x in range(img.get_width()):
            r, g, b = img.get_at((x, y))[:3]
            h, sat, val = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
            if val < 0.35 or sat < 0.35:           # skip dark and greyish pixels
                continue
            w = sat * val
            k = int(h * 12) % 12
            t = bins.setdefault(k, [0.0, 0.0, 0.0, 0.0])
            t[0] += w
            t[1] += r * w; t[2] += g * w; t[3] += b * w
    if not bins:
        return fallback
    w, r, g, b = max(bins.values(), key=lambda t: t[0])
    if w < 2:                                      # hardly any colour on the cover
        return fallback
    c = (r / w, g / w, b / w)
    k = 255 / max(c)
    return tuple(int(v * k) for v in c)


def retro_command(cmd):
    """Send a command to RetroArch (its network command port, local only)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.sendto(cmd.encode(), ("127.0.0.1", RETRO_CMD_PORT))
    except OSError:
        pass


def is_guide(ev):
    return (hasattr(pygame, "CONTROLLERBUTTONDOWN") and ev.type == pygame.CONTROLLERBUTTONDOWN
            and ev.button == pygame.CONTROLLER_BUTTON_GUIDE)


class GuideMixin:
    # ---------------------------------------------------------- run a game ----
    def run_external(self, cmd, title=None, env=None, cwd=None, retro=False, game=None):
        self.draw_message(f"Starting {title}…" if title else "Opening RetroArch…")
        pygame.time.wait(250)
        self.close_display()     # the game gets the GPU and the screen
        env = dict(env or os.environ, EMBER_GUIDE="1")   # games leave the Xbox button to us
        # Performance numbers for the Device Portal: Mesa's frame counter, hidden,
        # writing the game's FPS to a file twice a second.
        perf = perf_dir()
        if perf:
            for f in os.listdir(perf):
                try:
                    os.remove(os.path.join(perf, f))
                except OSError:
                    pass
            env.update(GALLIUM_HUD="fps", GALLIUM_HUD_VISIBLE="false", GALLIUM_HUD_PERIOD="0.5",
                       GALLIUM_HUD_DUMP_DIR=perf)
            try:
                with open(os.path.join(perf, "playing.json"), "w") as f:
                    json.dump({"title": title or "RetroArch", "started": time.time(),
                               "system": (game or {}).get("system", ""),
                               "accent": accent_colour(game)}, f)
            except OSError:
                pass
        self.playing = {"title": title or "RetroArch", "retro": retro, "game": game}
        failed = None
        try:
            log = open(os.path.join(os.path.expanduser("~"), ".local/share/ember/retroarch.log"), "w")
            proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, env=env, cwd=cwd,
                                    start_new_session=True)
        except OSError as e:
            print("launch failed:", e, file=sys.stderr)
            proc, log = None, None
            failed = str(e.strerror or e)
        if proc:
            self.playing["proc"] = proc
            self.playing["started"] = time.monotonic()
            pygame.event.clear()
            while proc.poll() is None:
                guide = False
                for ev in pygame.event.get():
                    if ev.type in (pygame.JOYDEVICEADDED, pygame.JOYDEVICEREMOVED,
                                   getattr(pygame, "CONTROLLERDEVICEADDED", -1),
                                   getattr(pygame, "CONTROLLERDEVICEREMOVED", -1)):
                        self.input.refresh()
                    elif is_guide(ev):
                        guide = True
                if guide and time.monotonic() - self.playing["started"] > 1.0:
                    self.guide_menu(proc)
                time.sleep(0.03)
            log.close()
            ran = time.monotonic() - self.playing["started"]
            failed = None
            if proc.returncode not in (0, None) and ran < 5:
                failed = f"error {proc.returncode}" if proc.returncode > 0 else "it crashed"
        name = self.playing.get("title") or "The game"
        if perf:
            try:
                os.remove(os.path.join(perf, "playing.json"))
            except OSError:
                pass
        self.playing = None
        self.open_display()
        self.input.refresh()
        pygame.event.clear()
        self.input.clear()
        self.rescan()
        if failed:
            self.show_toast(f"{name} stopped right away ({failed}). Developer mode > Logs has details")
        self.dirty = True

    def _signal_game(self, proc, sig):
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            try:
                proc.send_signal(sig)
            except ProcessLookupError:
                pass

    def quit_game(self, proc):
        self._signal_game(proc, signal.SIGCONT)
        self._signal_game(proc, signal.SIGTERM)
        try:
            proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            self._signal_game(proc, signal.SIGKILL)
            proc.wait()

    # ------------------------------------------------------------- sidebar ----
    def guide_items(self):
        items = [("resume", "Resume", "Back to the game")]
        if self.playing.get("retro"):
            items += [("save", "Save state", "Save your exact spot"),
                      ("load", "Load state", "Go back to your saved spot"),
                      ("retromenu", "Retro menu", "Video, controls and more")]
        items += [("quit", "Quit game", "Back to the EMBER dashboard")]
        return items

    def guide_menu(self, proc):
        """Pause the game and show the sidebar over it. Returns when the player
        resumes (or quits: the game process is then gone)."""
        shot = grab_screen()
        self._signal_game(proc, signal.SIGSTOP)
        self.open_display()
        self.input.clear()
        pygame.event.clear()
        g = {"sel": 0, "t0": time.monotonic(), "closing": None, "confirm": False}
        if shot is None:
            shot = self.bg.copy()
        # Dimmed, slightly blurred copy for behind the sidebar.
        small = pygame.transform.smoothscale(shot, (W // 4, H // 4))
        blurred = pygame.transform.smoothscale(small, (W, H))
        action = None
        clock = pygame.time.Clock()
        while True:
            actions = []
            for ev in pygame.event.get():
                if is_guide(ev):
                    actions.append("guide")
                    continue
                if ev.type == pygame.MOUSEBUTTONUP and ev.button == 1:
                    # Touch / mouse: tap a row to pick it, tap the game to resume.
                    for r, i in g.get("rects", []):
                        if r.collidepoint(ev.pos):
                            g["sel"] = i
                            actions.append("a")
                            break
                    else:
                        if ev.pos[0] > SIDEBAR_W:
                            actions.append("b")
                    continue
                if ev.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEMOTION):
                    continue
                if ev.type in (pygame.JOYDEVICEADDED, pygame.JOYDEVICEREMOVED,
                               getattr(pygame, "CONTROLLERDEVICEADDED", -1),
                               getattr(pygame, "CONTROLLERDEVICEREMOVED", -1)):
                    self.input.refresh()
                    continue
                self.input.handle(ev, actions)
            self.input.repeats(actions)
            items = self.guide_items()
            for a in actions:
                if g["closing"]:
                    break
                if a in ("guide", "b", "start"):
                    if g["confirm"]:
                        g["confirm"] = False
                    else:
                        g["closing"], action = time.monotonic(), "resume"
                elif a == "up":
                    g["sel"] = (g["sel"] - 1) % len(items)
                    g["confirm"] = False
                elif a == "down":
                    g["sel"] = (g["sel"] + 1) % len(items)
                    g["confirm"] = False
                elif a == "a":
                    key = items[g["sel"]][0]
                    if key == "quit" and not g["confirm"]:
                        g["confirm"] = True      # ask once: unsaved progress is lost
                    else:
                        g["closing"], action = time.monotonic(), key
            if proc.poll() is not None:      # the game ended by itself
                action = "gone"
                break
            # Slide in / out.
            now = time.monotonic()
            if g["closing"]:
                k = 1 - min(1.0, (now - g["closing"]) / 0.16)
            else:
                k = min(1.0, (now - g["t0"]) / 0.22)
            ease = 1 - (1 - k) ** 3
            self.draw_guide(shot, blurred, items, g, ease)
            self.present()
            if g["closing"] and k <= 0:
                break
            clock.tick(60)
        self.close_display()
        if action == "quit":
            self.quit_game(proc)
            return
        self._signal_game(proc, signal.SIGCONT)
        if action == "save":
            time.sleep(0.15)
            retro_command("SAVE_STATE")
        elif action == "load":
            time.sleep(0.15)
            retro_command("LOAD_STATE")
        elif action == "retromenu":
            time.sleep(0.15)
            retro_command("MENU_TOGGLE")
        pygame.event.clear()
        self.input.clear()

    def draw_guide(self, shot, blurred, items, g, ease):
        s = self.screen
        s.blit(shot, (0, 0))
        blurred.set_alpha(int(255 * ease))
        s.blit(blurred, (0, 0))
        dim = pygame.Surface((W, H), pygame.SRCALPHA)
        dim.fill((8, 6, 6, int(150 * ease)))
        s.blit(dim, (0, 0))

        x0 = int(-SIDEBAR_W + SIDEBAR_W * ease)
        panel = pygame.Rect(x0, 0, SIDEBAR_W, H)
        sh = self.shadow((SIDEBAR_W, H), 0, spread=30, alpha=200)
        s.blit(sh, (panel.centerx - sh.get_width() // 2 + 10, panel.centery - sh.get_height() // 2))
        self.draw_panel(s, panel, (40, 36, 35), (27, 24, 24), 0)
        pygame.draw.line(s, (74, 67, 64), (panel.right - 1, 0), (panel.right - 1, H))
        glow = pygame.Surface((SIDEBAR_W, 220), pygame.SRCALPHA)
        for r in range(220, 0, -6):
            pygame.draw.circle(glow, (*EMBER, int(22 * (1 - r / 220) ** 1.6)), (40, 260), r)
        s.blit(glow, (x0, H - 220))

        x = x0 + 40
        self.draw_logo(s, (x, 34), 28)
        self.text(s, time.strftime("%H:%M"), (panel.right - 40, 51), 22, TEXT, "Bold", "midright")
        self.text(s, "NOW PLAYING", (x, 110), 14, EMBER_HOT, "Bold")
        title, f = self.playing.get("title", ""), self.fonts.get(30, "ExtraBold")
        while len(title) > 1 and f.size(title)[0] > SIDEBAR_W - 80:
            title = title[:-2].rstrip() + "…"
        self.text(s, title, (x, 132), 30, TEXT, "ExtraBold")
        game = self.playing.get("game") or {}
        sub = []
        if game.get("system"):
            sub.append(self.system_label(game["system"]))
        mins = int((time.monotonic() - self.playing.get("started", time.monotonic())) // 60)
        sub.append("just started" if mins < 1 else f"{mins} min played")
        self.text(s, "  ·  ".join(sub), (x, 176), 16, TEXT_DIM, "SemiBold")
        pygame.draw.line(s, (62, 57, 55), (x, 214), (panel.right - 40, 214))

        y = 236
        g["rects"] = []
        for i, (key, label, hint) in enumerate(items):
            r = pygame.Rect(x - 14, y, SIDEBAR_W - 52, 64)
            g["rects"].append((r, i))
            sel = i == g["sel"]
            danger = key == "quit"
            if sel:
                col = (226, 74, 58) if danger and g["confirm"] else EMBER
                pygame.draw.rect(s, col, r, border_radius=14)
                pygame.draw.rect(s, (255, 214, 190), r, 1, border_radius=14)
            self.draw_guide_icon(s, key, (r.left + 30, r.centery), DARK if sel else TEXT)
            lab = "Press A again to quit" if (danger and sel and g["confirm"]) else label
            self.text(s, lab, (r.left + 60, r.top + 13), 20, DARK if sel else TEXT, "Bold")
            sub = "Progress since your last save is lost" if (danger and sel and g["confirm"]) else hint
            self.text(s, sub, (r.left + 60, r.top + 38), 14, (70, 40, 26) if sel else TEXT_FAINT, "SemiBold")
            y += 72

        # Controllers and network at the bottom.
        n = self.input.pad_count
        line = f"{n} controller{'s' if n != 1 else ''} connected" if n else "No controller connected"
        self.text(s, line, (x, H - 96), 15, TEXT_DIM, "SemiBold")
        hx = x
        for btn, label in (("A", "Select"), ("B", "Resume")):
            br = self.draw_button_glyph(s, btn, (hx, H - 48))
            rr = self.text(s, label, (br.right + 8, H - 48), 15, TEXT_DIM, "SemiBold", "midleft")
            hx = rr.right + 24

    def draw_guide_icon(self, s, key, c, col):
        cx, cy = c
        if key == "resume":
            pygame.draw.polygon(s, col, [(cx - 6, cy - 9), (cx - 6, cy + 9), (cx + 9, cy)])
        elif key == "save":
            pygame.draw.rect(s, col, (cx - 9, cy - 9, 18, 18), 2, border_radius=3)
            pygame.draw.rect(s, col, (cx - 5, cy - 9, 10, 6))
            pygame.draw.rect(s, col, (cx - 5, cy + 2, 10, 5), 2)
        elif key == "load":
            pygame.draw.arc(s, col, (cx - 9, cy - 9, 18, 18), 0.6, 5.2, 2)
            pygame.draw.polygon(s, col, [(cx + 4, cy - 11), (cx + 11, cy - 6), (cx + 3, cy - 3)])
        elif key == "retromenu":
            for i in range(3):
                pygame.draw.line(s, col, (cx - 9, cy - 6 + i * 6), (cx + 9, cy - 6 + i * 6), 2)
        elif key == "quit":
            pygame.draw.line(s, col, (cx - 7, cy - 7), (cx + 7, cy + 7), 3)
            pygame.draw.line(s, col, (cx + 7, cy - 7), (cx - 7, cy + 7), 3)
