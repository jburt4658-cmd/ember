#!/usr/bin/env python3
"""EMBER console launcher.

A controller-driven, tile-based front end for RetroArch. Built to stay light on
low-end hardware: it renders at 1280x720 (the GPU scales it to the screen), it
only redraws while something is changing, and it closes its window entirely
while a game is running.
"""
import json
import os
import subprocess
import sys
import time

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
os.environ.setdefault("SDL_VIDEO_X11_NET_WM_BYPASS_COMPOSITOR", "0")
# Smooth (not blocky) scaling of the 1280x720 canvas up to the screen's size.
os.environ.setdefault("SDL_RENDER_SCALE_QUALITY", "1")
# Keep hearing the controllers while a game has the screen (for the Xbox button).
os.environ.setdefault("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1")
import scaled as pygame  # noqa: E402  # 1280x720 layout, drawn at the real resolution

from pygame._sdl2.video import Renderer, Texture, Window  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from system import SystemMixin  # noqa: E402
from store import StoreMixin  # noqa: E402
from firstrun import FirstRunMixin, builtin_controller_present  # noqa: E402
from guide import GuideMixin  # noqa: E402
from touch import TouchMixin  # noqa: E402
from oobe import OobeMixin  # noqa: E402
from home import HomeMixin  # noqa: E402
from matrix import MatrixMixin  # noqa: E402
from motionui import MotionUiMixin  # noqa: E402
from ubuntu import UbuntuMixin  # noqa: E402
import factory  # noqa: E402

try:
    from pygame._sdl2 import controller as sdlcontroller
except Exception:  # pragma: no cover - very old pygame
    sdlcontroller = None

def _read_version():
    try:
        return open("/etc/ember-version").read().split()[0]
    except (OSError, IndexError):
        return "dev"


VERSION = _read_version()
W, H = 1280, 720
HOME = os.path.expanduser("~")
HERE = os.path.dirname(os.path.abspath(__file__))
FONT_DIR = "/usr/share/fonts/opentype/inter"
LOCAL_DATA = os.path.join(HOME, ".local/share/ember")

# ---------------------------------------------------------------- theme ----
BG_TOP = (20, 19, 20)
BG_BOTTOM = (30, 25, 23)
PANEL = (38, 35, 35)
PANEL_HI = (52, 47, 46)
TEXT = (240, 236, 232)
TEXT_DIM = (160, 152, 146)
TEXT_FAINT = (105, 99, 95)
EMBER = (255, 112, 40)
EMBER_HOT = (255, 170, 60)
DARK = (25, 20, 18)
# Controller button colours for the on-screen hints.
BTN_COLOURS = {"A": (92, 176, 66), "B": (218, 66, 56), "X": (52, 124, 222), "Y": (236, 184, 44)}

SYSTEMS = [
    # key, label, subtitle, folders, extensions, core, colour
    ("nes", "NES", "8-bit classics", ["nes", "famicom"],
     {".nes", ".fds", ".unf", ".unif", ".zip", ".7z"}, "nestopia_libretro.so", (214, 72, 58)),
    ("snes", "SNES", "16-bit classics", ["snes", "sfc", "superfamicom"],
     {".sfc", ".smc", ".fig", ".swc", ".bs", ".zip", ".7z"}, "bsnes_mercury_performance_libretro.so|snes9x_libretro.so", (124, 92, 232)),
    ("gba", "GBA", "Handheld", ["gba", "gameboyadvance"],
     {".gba", ".zip", ".7z"}, "mgba_libretro.so", (38, 164, 150)),
    ("psx", "PS1", "32-bit discs", ["psx", "ps1", "playstation"],
     {".cue", ".chd", ".pbp", ".m3u", ".ccd", ".toc", ".img", ".iso"}, "pcsx_rearmed_libretro.so", (64, 120, 222)),
]
SYS = {s[0]: s for s in SYSTEMS}
# Original games made for EMBER (installed from the Store, or a games/ folder on a drive).
SYS["ember"] = ("ember", "Originals", "Made for EMBER", [], set(), None, (232, 96, 36))
GAME_DIR_NAMES = ["games", "Games", "ember/games", "EMBER/games"]
ROM_DIR_NAMES = ["roms", "ROMs", "ROMS", "Roms", "ember/roms", "EMBER/roms"]


def lerp(a, b, t):
    return a + (b - a) * t


def mix(c1, c2, t):
    return tuple(int(lerp(c1[i], c2[i], t)) for i in range(3))


# ------------------------------------------------------------ game data ----
def mounted_roots():
    roots = [HOME]
    try:
        with open("/proc/mounts") as f:
            for line in f:
                mp = line.split()[1].replace("\\040", " ")
                if mp.startswith("/media/") or mp.startswith("/mnt/"):
                    roots.append(mp)
    except OSError:
        pass
    return roots


def mounts_signature():
    try:
        with open("/proc/mounts") as f:
            return hash(f.read())
    except OSError:
        return 0


def retro_dir():
    """Emulation is the separate Retro app from the Store (RetroArch + cores)."""
    return os.path.join(HOME, "apps", "retro")


def retro_installed():
    return os.path.isfile(os.path.join(retro_dir(), "run.sh"))


def find_core(name):
    """name: a core's file name, or several separated by | (first found wins)."""
    for n in name.split("|"):
        p = os.path.join(retro_dir(), "cores", n)
        if os.path.exists(p):
            return p
    return None


def retro_command(extra_cfg):
    """RetroArch from the Retro app, with paths pointing into the app."""
    app = retro_dir()
    cfg = os.path.join(HOME, ".config/retroarch/retroarch.cfg")
    if not os.path.exists(cfg):
        os.makedirs(os.path.dirname(cfg), exist_ok=True)
        try:
            with open(os.path.join(app, "retroarch.cfg")) as src, open(cfg, "w") as dst:
                dst.write(src.read())
        except OSError:
            pass
    paths = os.path.join(LOCAL_DATA, "retro-paths.cfg")
    os.makedirs(LOCAL_DATA, exist_ok=True)
    with open(paths, "w") as f:
        f.write(f'libretro_directory = "{app}/cores"\n')
        f.write(f'libretro_info_path = "{app}/info"\n')
        f.write(f'assets_directory = "{app}/assets"\n')
        f.write(f'joypad_autoconfig_dir = "{app}/autoconfig"\n')
        f.write(f'system_directory = "{os.path.join(HOME, "bios")}"\n')
        f.write(f'savefile_directory = "{os.path.join(HOME, "saves")}"\n')
        f.write(f'savestate_directory = "{os.path.join(HOME, "saves", "states")}"\n')
        # The Xbox button opens EMBER's sidebar (not RetroArch's menu); the
        # sidebar talks to RetroArch through its local command port.
        f.write('input_menu_toggle_btn = "127"\n')
        f.write('network_cmd_enable = "true"\n')
        f.write('network_cmd_port = "55355"\n')
        for k, v in (extra_cfg or {}).items():
            f.write(f'{k} = "{v}"\n')
    return [os.path.join(app, "run.sh"), "--config", cfg, "--appendconfig", paths]


def is_godot(path):
    """A Godot export: its game data (.pck) is next to it or appended to it."""
    base = os.path.splitext(path)[0]
    if os.path.isfile(base + ".pck"):
        return True
    try:
        with open(path, "rb") as f:
            f.seek(-4, os.SEEK_END)
            return f.read(4) == b"GDPC"
    except OSError:
        return False


def pretty_title(filename):
    name = os.path.splitext(filename)[0]
    # Drop "(USA)", "[!]" style tags for a cleaner tile, keep the original for launching.
    out, depth = [], 0
    for ch in name:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        elif depth == 0:
            out.append(ch)
    t = "".join(out).replace("_", " ").strip()
    return " ".join(t.split()) or name


def file_id(path):
    # Same file reached by different paths (e.g. roms/ vs ROMS/ on a FAT
    # drive, which ignores case) has the same device + inode.
    try:
        st = os.stat(path)
        return (st.st_dev, st.st_ino)
    except OSError:
        return os.path.realpath(path)


def scan_games():
    games = []
    seen = set()
    seen_dirs = set()
    for root in mounted_roots():
        for rd in ROM_DIR_NAMES:
            base = os.path.join(root, rd)
            if not os.path.isdir(base):
                continue
            try:
                entries = os.listdir(base)
            except OSError:
                continue
            for entry in entries:
                low = entry.lower()
                for key, _l, _s, folders, exts, _c, _col in SYSTEMS:
                    if low not in folders:
                        continue
                    sysdir = os.path.join(base, entry)
                    if file_id(sysdir) in seen_dirs:
                        continue
                    seen_dirs.add(file_id(sysdir))
                    for dirpath, dirnames, files in os.walk(sysdir):
                        dirnames[:] = [d for d in dirnames if not d.startswith(".") and d.lower() not in ("media", "images", "saves", "states")]
                        names = set(files)
                        for fn in files:
                            ext = os.path.splitext(fn)[1].lower()
                            if fn.startswith(".") or ext not in exts:
                                continue
                            # A disc listed in an .m3u playlist is reached through the playlist.
                            if key == "psx" and ext != ".m3u" and any(n.lower().endswith(".m3u") and os.path.splitext(n)[0] in fn for n in names):
                                continue
                            path = os.path.join(dirpath, fn)
                            fid = file_id(path)
                            if fid in seen:
                                continue
                            seen.add(fid)
                            games.append({
                                "path": path,
                                "title": pretty_title(fn),
                                "system": key,
                                "root": root,
                                "cover": find_cover(sysdir, dirpath, fn),
                            })
    games += scan_originals(seen)
    games.sort(key=lambda g: g["title"].lower())
    return games


def scan_originals(seen):
    """Games made for EMBER: folders with a manifest.json."""
    found = []
    for root in mounted_roots():
        for gd in GAME_DIR_NAMES:
            base = os.path.join(root, gd)
            if not os.path.isdir(base):
                continue
            try:
                entries = sorted(os.listdir(base))
            except OSError:
                continue
            for entry in entries:
                d = os.path.join(base, entry)
                mf = os.path.join(d, "manifest.json")
                if entry.startswith(".") or not os.path.isfile(mf):
                    continue
                fid = file_id(d)
                if fid in seen:
                    continue
                seen.add(fid)
                try:
                    with open(mf) as f:
                        m = json.load(f)
                except (OSError, ValueError):
                    continue
                if m.get("runtime") not in ("python", "exec", "libretro"):
                    continue
                cover = os.path.join(d, "cover.png")
                found.append({"path": d, "title": str(m.get("title") or entry), "system": "ember",
                              "root": root, "cover": cover if os.path.isfile(cover) else None,
                              "id": str(m.get("id") or entry), "manifest": m})
    return found


def find_cover(sysdir, dirpath, fn):
    stem = os.path.splitext(fn)[0]
    for d in (os.path.join(sysdir, "media"), os.path.join(sysdir, "images"), dirpath):
        for ext in (".png", ".jpg", ".jpeg"):
            p = os.path.join(d, stem + ext)
            if os.path.isfile(p):
                return p
    return None


def writable(path):
    return os.path.isdir(path) and os.access(path, os.W_OK)


class Store:
    """Recently played list. Kept on the games drive when it is writable, so it
    survives reboots of the live system."""

    def __init__(self):
        self.recent = []

    def path_for(self, root):
        if root != HOME and writable(root):
            return os.path.join(root, "ember", "recent.json")
        return os.path.join(LOCAL_DATA, "recent.json")

    def load(self, games):
        paths = {g["path"] for g in games}
        merged = {}
        for root in set(g["root"] for g in games) | {HOME}:
            p = self.path_for(root)
            try:
                with open(p) as f:
                    for item in json.load(f):
                        if item.get("path") in paths:
                            if item["path"] not in merged or item["t"] > merged[item["path"]]["t"]:
                                merged[item["path"]] = item
            except (OSError, ValueError, KeyError, TypeError):
                pass
        self.recent = sorted(merged.values(), key=lambda i: -i["t"])[:12]

    def played(self, game):
        self.recent = [r for r in self.recent if r["path"] != game["path"]]
        self.recent.insert(0, {"path": game["path"], "t": time.time()})
        self.recent = self.recent[:12]
        p = self.path_for(game["root"])
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w") as f:
                json.dump([r for r in self.recent if r["path"].startswith(game["root"])] if game["root"] != HOME else self.recent, f)
        except OSError:
            pass


# ---------------------------------------------------------------- fonts ----
class Fonts:
    def __init__(self):
        self.cache = {}

    def get(self, size, weight="Regular"):
        key = (size, weight)
        if key not in self.cache:
            path = os.path.join(FONT_DIR, f"Inter-{weight}.otf")
            try:
                self.cache[key] = pygame.font.Font(path, size)
            except (OSError, FileNotFoundError):
                self.cache[key] = pygame.font.Font(None, int(size * 1.3))
        return self.cache[key]

    def render(self, text, size, color, weight="Regular"):
        return self.get(size, weight).render(text, True, color)


def fit_text(font, text, max_w):
    if font.size(text)[0] <= max_w:
        return text
    while text and font.size(text + "…")[0] > max_w:
        text = text[:-1]
    return text + "…"


def wrap(font, text, max_w, max_lines=3):
    words, lines, cur = text.split(), [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        if font.size(trial)[0] <= max_w:
            cur = trial
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = fit_text(font, lines[-1] + " …", max_w)
    return lines


# ---------------------------------------------------------------- input ----
UP, DOWN, LEFT, RIGHT, A, B, X, Y, LB, RB, START = (
    "up", "down", "left", "right", "a", "b", "x", "y", "lb", "rb", "start")
DIRS = (UP, DOWN, LEFT, RIGHT)


class Input:
    """Turns keyboard, game controller and raw joystick events into actions,
    with key-repeat for held directions."""

    REPEAT_DELAY = 0.38
    REPEAT_RATE = 0.085

    def __init__(self):
        self.controllers = {}
        self.controller_joy_ids = set()
        self.joysticks = {}
        self.held = {}
        self.axis_state = {}
        if sdlcontroller:
            sdlcontroller.init()
        pygame.joystick.init()
        self.refresh()

    def refresh(self):
        for i in range(pygame.joystick.get_count()):
            try:
                if sdlcontroller and sdlcontroller.is_controller(i):
                    c = sdlcontroller.Controller(i)
                    jid = c.as_joystick().get_instance_id()
                    self.controllers[jid] = c
                    self.controller_joy_ids.add(jid)
                else:
                    j = pygame.joystick.Joystick(i)
                    self.joysticks[j.get_instance_id()] = j
            except pygame.error:
                pass

    @property
    def pad_count(self):
        return len(self.controllers) + len([j for j in self.joysticks if j not in self.controller_joy_ids])

    def _press(self, action, out):
        out.append(action)
        if action in DIRS:
            self.held[action] = time.monotonic() + self.REPEAT_DELAY

    def _release(self, action):
        self.held.pop(action, None)

    def _axis(self, source, value, neg, pos, out):
        prev = self.axis_state.get(source)
        cur = neg if value < -0.55 else pos if value > 0.55 else None
        if cur == prev:
            return
        if prev:
            self._release(prev)
        if cur:
            self._press(cur, out)
        self.axis_state[source] = cur

    def handle(self, ev, out):
        t = ev.type
        if t == pygame.KEYDOWN or t == pygame.KEYUP:
            m = {
                pygame.K_UP: UP, pygame.K_DOWN: DOWN, pygame.K_LEFT: LEFT, pygame.K_RIGHT: RIGHT,
                pygame.K_RETURN: A, pygame.K_KP_ENTER: A, pygame.K_SPACE: A, pygame.K_z: A,
                pygame.K_ESCAPE: B, pygame.K_BACKSPACE: B, pygame.K_x: B,
                pygame.K_q: LB, pygame.K_e: RB, pygame.K_PAGEUP: LB, pygame.K_PAGEDOWN: RB,
                pygame.K_TAB: RB, pygame.K_F1: START, pygame.K_s: START,
            }.get(ev.key)
            if m:
                self._press(m, out) if t == pygame.KEYDOWN else self._release(m)
            return
        if hasattr(pygame, "CONTROLLERBUTTONDOWN") and t in (pygame.CONTROLLERBUTTONDOWN, pygame.CONTROLLERBUTTONUP):
            m = {
                pygame.CONTROLLER_BUTTON_A: A, pygame.CONTROLLER_BUTTON_B: B,
                pygame.CONTROLLER_BUTTON_X: X, pygame.CONTROLLER_BUTTON_Y: Y,
                pygame.CONTROLLER_BUTTON_LEFTSHOULDER: LB, pygame.CONTROLLER_BUTTON_RIGHTSHOULDER: RB,
                pygame.CONTROLLER_BUTTON_START: START, pygame.CONTROLLER_BUTTON_GUIDE: START,
                pygame.CONTROLLER_BUTTON_BACK: START,
                pygame.CONTROLLER_BUTTON_DPAD_UP: UP, pygame.CONTROLLER_BUTTON_DPAD_DOWN: DOWN,
                pygame.CONTROLLER_BUTTON_DPAD_LEFT: LEFT, pygame.CONTROLLER_BUTTON_DPAD_RIGHT: RIGHT,
            }.get(ev.button)
            if m:
                self._press(m, out) if t == pygame.CONTROLLERBUTTONDOWN else self._release(m)
            return
        if hasattr(pygame, "CONTROLLERAXISMOTION") and t == pygame.CONTROLLERAXISMOTION:
            v = ev.value / 32767.0
            if ev.axis == pygame.CONTROLLER_AXIS_LEFTX:
                self._axis(("c", ev.instance_id, "x"), v, LEFT, RIGHT, out)
            elif ev.axis == pygame.CONTROLLER_AXIS_LEFTY:
                self._axis(("c", ev.instance_id, "y"), v, UP, DOWN, out)
            elif ev.axis in (pygame.CONTROLLER_AXIS_TRIGGERLEFT, pygame.CONTROLLER_AXIS_TRIGGERRIGHT):
                self._axis(("c", ev.instance_id, ev.axis), v, None,
                           LB if ev.axis == pygame.CONTROLLER_AXIS_TRIGGERLEFT else RB, out)
            return
        # Raw joysticks that SDL has no controller mapping for.
        iid = getattr(ev, "instance_id", None)
        if iid in self.controller_joy_ids:
            return
        if t == pygame.JOYHATMOTION:
            hx, hy = ev.value
            self._axis(("h", iid, "x"), hx, LEFT, RIGHT, out)
            self._axis(("h", iid, "y"), -hy, UP, DOWN, out)
        elif t == pygame.JOYAXISMOTION and ev.axis in (0, 1):
            self._axis(("j", iid, ev.axis), ev.value, *((LEFT, RIGHT) if ev.axis == 0 else (UP, DOWN)), out)
        elif t in (pygame.JOYBUTTONDOWN, pygame.JOYBUTTONUP):
            m = {0: A, 1: B, 2: X, 3: Y, 4: LB, 5: RB, 6: START, 7: START, 9: START}.get(ev.button)
            if m:
                self._press(m, out) if t == pygame.JOYBUTTONDOWN else self._release(m)

    def repeats(self, out):
        now = time.monotonic()
        for action, due in list(self.held.items()):
            if now >= due:
                out.append(action)
                self.held[action] = now + self.REPEAT_RATE

    def clear(self):
        self.held.clear()
        self.axis_state.clear()


# ---------------------------------------------------------------- items ----
class Item:
    def __init__(self, rect, kind, data=None, scroll=True):
        self.rect = pygame.Rect(rect)
        self.kind = kind
        self.data = data or {}
        self.scroll = scroll
        self.focus_t = 0.0


def nav_pick(items, cur, direction):
    """Spatial navigation: move to the nearest item in the pressed direction."""
    if cur is None:
        return 0 if items else None
    c = items[cur].rect
    cx, cy = c.center
    best, best_score = None, None
    for i, it in enumerate(items):
        if i == cur:
            continue
        r = it.rect
        x, y = r.center
        if direction == RIGHT and r.left < c.right - 4:
            continue
        if direction == LEFT and r.right > c.left + 4:
            continue
        if direction == DOWN and r.top < c.bottom - 4:
            continue
        if direction == UP and r.bottom > c.top + 4:
            continue
        if direction in (LEFT, RIGHT):
            along = abs(x - cx)
            overlap = min(r.bottom, c.bottom) - max(r.top, c.top)
            across = 0 if overlap > 0 else abs(y - cy)
        else:
            along = abs(y - cy)
            overlap = min(r.right, c.right) - max(r.left, c.left)
            across = 0 if overlap > 0 else abs(x - cx)
            along += abs(x - cx) * 0.15
        score = along + across * 2.5
        if best_score is None or score < best_score:
            best, best_score = i, score
    return cur if best is None else best


# ------------------------------------------------------------------ app ----
class App(SystemMixin, StoreMixin, FirstRunMixin, GuideMixin, TouchMixin, OobeMixin, HomeMixin, MatrixMixin, MotionUiMixin, UbuntuMixin):
    TABS = ["Home", "Library", "Store", "Settings"]

    def __init__(self):
        pygame.display.init()
        pygame.font.init()
        pygame.set_scale(self.screen_scale())
        self.fonts = Fonts()
        self.input = Input()
        self.recents = Store()
        self.screen = None
        self.window = None
        self.open_display()
        self.show_boot_frame()   # looks exactly like the boot splash while we load
        # Volume Up + Volume Down held while booting: factory test mode.
        self.factory = factory.FactoryMode(self) if factory.factory_requested() else None
        self.bg = self.make_background()
        self.art_cache = {}
        self.tab = 0
        self.lib_filter = None
        self.focus = {0: 0, 1: 0, 2: 0, 3: 0}
        self.scroll = 0.0
        self.scroll_target = 0.0
        self.modal = None
        self.toast = None
        self.games = []
        self.mount_sig = None
        self.last_poll = 0
        self.dirty = True
        self.tab_anim = 1.0
        self.tasks = []
        self.installed = True
        self.update_available = False
        self.setup = None
        self.item_class = Item
        self.touch_init()
        self.store_init()
        self.rescan()
        if not self.factory:
            self.matrix_init()      # the Motion Controller's panel follows Home
            self.system_init()      # (no setup, updates or first run in factory test mode)

    # ---- setup ------------------------------------------------------------
    @staticmethod
    def screen_scale():
        """How many real pixels per layout pixel: the layout is 1280x720, drawn
        at the screen's own resolution (1.5 on a 1920x1080 screen)."""
        if os.environ.get("EMBER_WINDOWED") == "1":
            return float(os.environ.get("EMBER_SCALE", "1"))
        try:
            dw, dh = pygame.display.get_desktop_sizes()[0]
            return max(0.5, min(dw / W, dh / H))
        except (pygame.error, IndexError, AttributeError):
            return 1.0

    def open_display(self):
        """Fullscreen at the screen's own resolution, drawn at that resolution
        (see scaled.py), letterboxed if the screen isn't 16:9."""
        windowed = os.environ.get("EMBER_WINDOWED") == "1"
        if windowed:
            self.window = Window("EMBER", size=(W, H))
        else:
            info = pygame.display.get_desktop_sizes()[0] if hasattr(pygame.display, "get_desktop_sizes") else (W, H)
            self.window = Window("EMBER", size=info, fullscreen_desktop=True)
        try:
            self.renderer = Renderer(self.window, accelerated=1, vsync=True)
        except Exception:  # no GPU acceleration: fall back to software
            self.renderer = Renderer(self.window, accelerated=-1)
        real = (round(W * pygame.scale()), round(H * pygame.scale()))
        self.renderer.logical_size = real
        self.texture = Texture(self.renderer, real, streaming=True)
        if self.screen is None:
            self.screen = pygame.Surface((W, H))
        pygame.mouse.set_visible(False)

    def show_boot_frame(self):
        """Draw the boot splash (same logo, dots and colours as the Plymouth
        theme) as the very first frame, so the hand-over is invisible."""
        theme = "/usr/share/plymouth/themes/ember"
        s = self.screen
        top, bottom = (20, 19, 20), (30, 25, 23)   # the theme's background gradient
        for y in range(H):
            pygame.draw.line(s, mix(top, bottom, y / H), (0, y), (W, y))
        try:
            logo = pygame.image.load(os.path.join(theme, "logo.png"))
            dot = pygame.image.load(os.path.join(theme, "dot.png"))
            # Plymouth places these in real pixels: convert its offsets to layout units.
            k = 1 / pygame.scale()
            cx, cy = W / 2, H / 2
            s.blit(logo, (cx - logo.lw / 2, cy - logo.lh / 2 - 30 * k))
            for i in range(3):
                d = dot.copy()
                d.set_alpha(int(255 * (0.5 + 0.25 * i)))
                s.blit(d, (cx + (-34 + i * 27) * k, cy + 50 * k))
        except (pygame.error, FileNotFoundError):
            pass
        self.present()

    def close_display(self):
        self.texture = None
        self.renderer = None
        if self.window is not None:
            self.window.destroy()
        self.window = None

    def present(self):
        self.texture.update(self.screen.s)
        self.renderer.draw_color = (0, 0, 0, 255)
        self.renderer.clear()
        self.renderer.blit(self.texture)
        self.renderer.present()
        if not getattr(self, "splash_closed", False):
            # First frame is on screen: now the boot splash can go, and the
            # (hidden) X background gets the dashboard colour for later.
            self.splash_closed = True
            subprocess.Popen("sudo -n /usr/bin/plymouth quit --retain-splash; xsetroot -solid '#141314'",
                             shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def make_background(self):
        bg = pygame.Surface((W, H))
        for y in range(H):
            pygame.draw.line(bg, mix(BG_TOP, BG_BOTTOM, y / H), (0, y), (W, y))
        # Soft glows: ember in the bottom-left, a faint warm light top-right.
        glow = pygame.Surface((W, H), pygame.SRCALPHA)
        for r in range(620, 0, -8):
            a = int(30 * (1 - r / 620) ** 1.7)
            pygame.draw.circle(glow, (*EMBER, a), (40, H + 120), r)
        for r in range(520, 0, -8):
            a = int(12 * (1 - r / 520) ** 1.8)
            pygame.draw.circle(glow, (*EMBER_HOT, a), (W - 60, -140), r)
        bg.blit(glow, (0, 0))
        self.vignette(bg)
        return bg

    def vignette(self, surf, strength=120):
        """Darken the edges a little: a smooth radial falloff computed on a tiny
        image (in real pixels) and scaled up, so there are no bands or rings."""
        import pygame as real_pg
        tw, th = 96, 54
        tiny = real_pg.Surface((tw, th), real_pg.SRCALPHA)
        for y in range(th):
            for x in range(tw):
                dx, dy = (x + 0.5) / tw * 2 - 1, (y + 0.5) / th * 2 - 1
                d = min(1.0, (dx * dx + dy * dy) ** 0.5 / 1.25)
                t = max(0.0, (d - 0.45) / 0.55)
                tiny.set_at((x, y), (0, 0, 0, int(strength * t * t)))
        big = real_pg.transform.smoothscale(tiny, surf.s.get_size())
        surf.s.blit(big, (0, 0))

    # ---- polish helpers -----------------------------------------------------
    def shadow(self, size, radius=14, spread=18, alpha=150):
        """A soft drop shadow for a rounded box of this size (cached)."""
        w, h = (size[0] // 4) * 4, (size[1] // 4) * 4
        key = (w, h, radius, spread, alpha)
        cache = self.__dict__.setdefault("shadow_cache", {})
        surf = cache.get(key)
        if surf is None:
            pw, ph = w + spread * 2, h + spread * 2
            small = pygame.Surface((max(4, pw // 6), max(4, ph // 6)), pygame.SRCALPHA)
            k = small.get_width() / pw
            pygame.draw.rect(small, (0, 0, 0, alpha),
                             (int(spread * k), int(spread * k), max(1, int(w * k)), max(1, int(h * k))),
                             border_radius=max(1, int(radius * k)))
            surf = pygame.transform.smoothscale(pygame.transform.smoothscale(small, (pw // 2, ph // 2)), (pw, ph))
            if len(cache) > 240:
                cache.clear()
            cache[key] = surf
        return surf

    def blit_shadow(self, s, r, radius=14, lift=0.0):
        sh = self.shadow(r.size, radius)
        s.blit(sh, (r.centerx - sh.get_width() // 2, r.centery - sh.get_height() // 2 + 8 + int(6 * lift)))

    def draw_card(self, s, r, radius=20, top=(46, 42, 41), bottom=(31, 28, 28)):
        """A raised panel (pop-ups): shadow, gradient fill, hairline border."""
        sh = self.shadow(r.size, radius, spread=34, alpha=200)
        s.blit(sh, (r.centerx - sh.get_width() // 2, r.centery - sh.get_height() // 2 + 12))
        self.draw_panel(s, r, top, bottom, radius)
        pygame.draw.rect(s, (74, 67, 64), r, 1, border_radius=radius)
        pygame.draw.line(s, (88, 80, 76), (r.left + radius, r.top + 1), (r.right - radius, r.top + 1))

    def backdrop_for(self, g):
        """The Home screen's backdrop: the game's art, heavily blurred and dimmed."""
        key = ("backdrop", g["path"])
        surf = self.art_cache.get(key)
        if surf is not None:
            return surf
        src = None
        if g.get("cover"):
            try:
                src = pygame.image.load(g["cover"]).convert(self.screen)
            except pygame.error:
                src = None
        if src is None:
            src = self.game_art(g, (320, 180), hero=True)
        tiny = pygame.transform.smoothscale(pygame.transform.smoothscale(src, (48, 27)), (16, 9))
        big = pygame.transform.smoothscale(pygame.transform.smoothscale(tiny, (160, 90)), (W, H))
        surf = pygame.Surface((W, H))
        surf.blit(big, (0, 0))
        dim = pygame.Surface((W, H), pygame.SRCALPHA)
        for y in range(H):
            a = int(115 + 125 * (y / H) ** 0.9)
            pygame.draw.line(dim, (*BG_TOP, a), (0, y), (W, y))
        surf.blit(dim, (0, 0))
        self.vignette(surf, 150)
        self.art_cache[key] = surf
        return surf

    def update_backdrop(self):
        """Pick the backdrop for what's selected on Home; crossfade when it changes."""
        bd = self.__dict__.setdefault("bd", {"cur": None, "prev": None, "t": 1.0, "key": None, "vis": 0.0})
        g = None
        if self.tab == 0 and not self.setup:
            g = self.home_selected_game()
            if g is None:
                recent = self.recent_games()
                g = recent[0] if recent else None
        if self.tab != 0:
            return
        key = g["path"] if g else None
        if key != bd["key"]:
            bd["prev"] = bd["cur"] if bd["t"] > 0.5 else bd["prev"]
            bd["cur"] = self.backdrop_for(g) if g else None
            bd["key"], bd["t"] = key, 0.0

    def draw_backdrop(self, s):
        """At most one whole-screen blend per frame (blending a full screen
        costs several ms on a slow CPU); plain copies otherwise."""
        bd = getattr(self, "bd", None)
        if not bd or bd["vis"] <= 0.01 or (bd["cur"] is None and (bd["prev"] is None or bd["t"] >= 1.0)):
            s.blit(self.bg, (0, 0))
            return
        cur = bd["cur"]
        if bd["vis"] < 0.99:
            # Fading in/out with the tab: background, then the backdrop over it.
            s.blit(self.bg, (0, 0))
            top = cur if cur is not None else bd["prev"]
            top.set_alpha(int(255 * bd["vis"]))
            s.blit(top, (0, 0))
            return
        if bd["t"] >= 1.0 or bd["prev"] is None and cur is not None and bd["t"] >= 1.0:
            cur.set_alpha(None)
            s.blit(cur, (0, 0))
            return
        # Crossfade between two games' backdrops: copy the old, blend the new.
        base = bd["prev"] if bd["prev"] is not None else self.bg
        base.set_alpha(None)
        s.blit(base, (0, 0))
        if cur is not None:
            cur.set_alpha(int(255 * bd["t"]))
            s.blit(cur, (0, 0))
        else:   # fading back to the plain background
            self.bg.set_alpha(int(255 * bd["t"]))
            s.blit(self.bg, (0, 0))
            self.bg.set_alpha(None)

    def check_screen(self):
        """Follow the screen if its resolution changed (a screen plugged in/out)."""
        if os.environ.get("EMBER_WINDOWED") == "1" or self.window is None:
            return
        try:
            want = tuple(pygame.display.get_desktop_sizes()[0])
        except (pygame.error, IndexError, AttributeError):
            return
        if tuple(self.window.size) != want:
            if abs(self.screen_scale() - pygame.scale()) > 0.01:
                # A different resolution: start again so everything is drawn at it.
                os.execv(sys.executable, [sys.executable] + sys.argv)
            self.window.size = want
            self.window.position = (0, 0)
            self.dirty = True

    @staticmethod
    def current_zone():
        """The time zone the console is using (from the system, no sudo)."""
        try:
            return open("/etc/timezone").read().strip() or "UTC"
        except OSError:
            return "UTC"

    def system_label(self, key):
        return SYS[key][1] if key in SYS else key

    def check_online(self):
        online = False
        try:
            for name in os.listdir("/sys/class/net"):
                if name == "lo":
                    continue
                try:
                    if open(f"/sys/class/net/{name}/operstate").read().strip() == "up":
                        online = True
                        break
                except OSError:
                    pass
        except OSError:
            pass
        if online != getattr(self, "online", None):
            self.online = online
            self.dirty = True


    def rescan(self, announce=False):
        self.mount_sig = mounts_signature()
        before = len(self.games)
        self.games = scan_games()
        self.by_path = {g["path"]: g for g in self.games}
        self.recents.load(self.games)
        self.build()
        changed = getattr(self, "_scanned", False) and len(self.games) != before
        self._scanned = True
        if announce or changed:
            n = len(self.games)
            self.show_toast(f"{n} game{'s' if n != 1 else ''} found")
        self.dirty = True

    def show_toast(self, text):
        self.toast = [text, time.monotonic() + 2.6, time.monotonic()]
        self.dirty = True

    # ---- layout -----------------------------------------------------------
    def build(self):
        self.pages = {0: self.build_home(), 1: self.build_library(), 2: self.build_store(), 3: self.build_settings()}
        for k, items in self.pages.items():
            if items:
                self.focus[k] = min(self.focus.get(k, 0), len(items) - 1)

    def recent_games(self):
        return [self.by_path[r["path"]] for r in self.recents.recent if r["path"] in self.by_path]

    def count(self, key):
        return sum(1 for g in self.games if g["system"] == key)

    def build_home(self):
        return self.build_home_carousel()     # home.py

    def library_games(self):
        if self.lib_filter is None:
            return self.games
        if self.lib_filter == "retro":
            return [g for g in self.games if g["system"] in SYS and g["system"] != "ember"]
        return [g for g in self.games if g["system"] == self.lib_filter]

    def show_retro(self):
        """The Retro tile: its games if the app is installed, else its store page."""
        if retro_installed():
            self.lib_filter = "retro"
            self.build()
            self.tab, self.tab_anim = 1, 0.0
            self.focus[1] = self.n_chips if self.library_games() else 0
            self.scroll = self.scroll_target = 0.0
        else:
            self.open_store_item("retro")

    def build_library(self):
        items = []
        x = 60
        keys = [None, "ember"]
        if retro_installed() or any(g["system"] != "ember" for g in self.games):
            keys += ["retro"] + [s[0] for s in SYSTEMS]
        for key in keys:
            label = {None: "All", "retro": "Retro"}.get(key) or SYS[key][1]
            n = len(self.games) if key is None else len(self.library_games_for(key))
            w = self.fonts.get(20, "SemiBold").size(f"{label}  {n}")[0] + 44
            items.append(Item((x, 104, w, 44), "chip", {"filter": key, "label": label, "n": n}))
            x += w + 10
        self.n_chips = len(items)
        cols, gw, gh, gap = 5, 220, 158, 15
        for i, g in enumerate(self.library_games()):
            r, c = divmod(i, cols)
            items.append(Item((60 + c * (gw + gap), 172 + r * (gh + gap), gw, gh), "game", {"game": g}))
        return items

    def library_games_for(self, key):
        saved, self.lib_filter = self.lib_filter, key
        try:
            return self.library_games()
        finally:
            self.lib_filter = saved

    def is_handheld(self):
        """Is this the EMBER handheld (its built-in controls are connected)?
        Once seen, always: a loose controller connection doesn't change it."""
        if not getattr(self, "_is_handheld", False):
            self._is_handheld = builtin_controller_present()
        return self._is_handheld

    def build_settings(self):
        upd_sub = "New version available!" if self.update_available else "Get the latest EMBER"
        entries = [
            ("network", "Network", "Wi-Fi and wired"),
            ("update", "System update", upd_sub),
            ("ra", "Retro settings", "RetroArch video, audio, controls") if retro_installed()
            else ("ra", "Retro", "Get it in the Store"),
            ("help", "Adding games", "Store, USB drives, BIOS files"),
            ("controllers", "Controllers", "Pair a Bluetooth controller"),
            ("motion", "Motion controllers", "EMBER Motion"),
            ("info", "System info", "Drives and version"),
            ("devmode", "Developer mode", "Device Portal for your PC"),
            ("timezone", "Time zone", self.zone_label(self.current_zone())),
            ("reboot", "Restart", "Restart the console"),
            ("poweroff", "Power off", "Shut down the console"),
        ]
        # Not on the EMBER handheld itself (its built-in controls are there): this
        # is for putting another OS on a PC that's running EMBER.
        if not self.is_handheld():
            entries.insert(entries.index(next(e for e in entries if e[0] == "reboot")),
                           ("ubuntu", "Install Ubuntu", "Server, no USB drive needed"))
        items = []
        for i, (key, title, sub) in enumerate(entries):
            r, c = divmod(i, 4)
            items.append(Item((60 + c * 293, 104 + r * 176, 277, 162), "setting",
                              {"key": key, "title": title, "sub": sub}))
        return items

    # ---- actions ----------------------------------------------------------
    def items(self):
        return self.pages[self.tab]

    def current(self):
        items = self.items()
        if not items:
            return None
        return items[min(self.focus[self.tab], len(items) - 1)]

    def switch_tab(self, d):
        self.tab = (self.tab + d) % len(self.TABS)
        if self.tab == 2:
            self.store_refresh()
        self.scroll = self.scroll_target = 0.0
        self.tab_anim = 0.0
        self.ensure_visible()

    def activate(self, it):
        if self.home_activate(it):     # Home's carousel and dock (home.py)
            return
        k = it.kind
        if k in ("hero", "game"):
            self.launch(it.data["game"])
        elif k == "welcome":
            self.tab, self.tab_anim = 2, 0.0
            self.store_refresh()
        elif k == "retrotile":
            self.show_retro()
        elif k == "settingstile":
            self.tab, self.tab_anim = 3, 0.0
            self.scroll = self.scroll_target = 0.0
        elif k == "retrotile":
            self.draw_panel(s, r, (120, 60, 150), (52, 26, 70))
            self.draw_system_glyph(s, "snes", r)
            self.text(s, "Retro", (r.left + 22, r.top + 18), 34, TEXT, "ExtraBold")
            if retro_installed():
                n = len(self.library_games_for("retro"))
                line = f"{n} game{'s' if n != 1 else ''}" if n else "Add games on a USB drive"
            else:
                line = "Get it in the Store"
            self.text(s, line, (r.left + 22, r.bottom - 38), 18, (235, 228, 222), "SemiBold")
        elif k == "settingstile":
            self.draw_panel(s, r, PANEL_HI, PANEL)
            self.draw_setting_glyph(s, "ra", (r.right - 70, r.top + 26))
            self.text(s, "Settings", (r.left + 22, r.top + 18), 34, TEXT, "ExtraBold")
            sub = "Update available" if self.update_available else "Network, updates, power"
            self.text(s, sub, (r.left + 22, r.bottom - 38), 18, EMBER_HOT if self.update_available else TEXT_DIM, "SemiBold")
        elif k == "storetile":
            self.tab, self.tab_anim = 2, 0.0
            self.scroll = self.scroll_target = 0.0
            self.store_refresh()
        elif k == "storegame":
            self.open_store_game(it.data["g"])
        elif k == "allgames":
            self.lib_filter = None
            self.build()
            self.tab, self.tab_anim = 1, 0.0
            self.focus[1] = self.n_chips if self.games else 0
            self.scroll = self.scroll_target = 0.0
        elif k == "chip":
            self.lib_filter = it.data["filter"]
            idx = self.focus[1]
            self.build()
            self.focus[1] = idx
        elif k == "setting":
            key = it.data["key"]
            if key == "ra":
                if retro_installed():
                    self.run_external(retro_command({}) + ["--menu"], title="Retro settings", retro=True)
                else:
                    self.open_store_item("retro")
            elif key == "help":
                self.show_help()
            elif key == "rescan":
                self.rescan(announce=True)
            elif key == "info":
                self.show_info()
            elif key == "network":
                self.open_network()
            elif key == "controllers":
                self.open_pairing()
            elif key == "devmode":
                self.open_devmode()
            elif key == "timezone":
                self.open_timezone()
            elif key == "motion":
                self.open_motion()
            elif key == "ubuntu":
                self.open_ubuntu()
            elif key == "update":
                self.open_update()
            elif key in ("reboot", "poweroff"):
                self.confirm_power(key)

    def back(self):
        if self.tab == 1 and self.focus[1] >= getattr(self, "n_chips", 0):
            self.focus[1] = 0
            self.ensure_visible()
        elif self.tab != 0:
            self.tab, self.tab_anim = 0, 0.0
            self.scroll = self.scroll_target = 0.0

    def power_menu(self):
        self.modal = {
            "title": "Power",
            "lines": [],
            "options": [("Restart", "reboot"), ("Power off", "poweroff"), ("Cancel", None)],
            "sel": 0,
        }

    def confirm_power(self, key):
        word = "Restart" if key == "reboot" else "Power off"
        self.modal = {"title": f"{word} EMBER?", "lines": [],
                      "options": [(word, key), ("Cancel", None)], "sel": 0}

    def show_help(self):
        self.modal = {
            "title": "Adding games",
            "lines": [
                "Games made for EMBER: get them free in the Store.",
                "",
                "Retro games (NES, SNES, GBA, PS1): install the Retro app from the Store, then",
                "put your games on a USB drive (or a partition on this PC) in a roms folder:",
                "    roms/nes     roms/snes     roms/gba     roms/psx",
                "PS1 games also need a BIOS file (e.g. scph5501.bin) in a bios folder.",
                "In a retro game: Start + Select quits back here.  Hold Select: game menu.",
            ],
            "options": [("OK", None)], "sel": 0, "wide": True,
        }

    def show_info(self):
        drives = [r for r in mounted_roots() if r != HOME]
        lines = [f"EMBER OS {VERSION}  ·  {len(self.games)} games"]
        lines.append("")
        if retro_installed():
            try:
                rv = json.load(open(os.path.join(retro_dir(), "manifest.json"))).get("version", "?")
            except (OSError, ValueError):
                rv = "?"
            lines.append(f"Retro app {rv}:")
            for key, label, _s, _f, _e, core, _c in SYSTEMS:
                ok = find_core(core) is not None
                lines.append(f"    {label:<6}{core.replace('_libretro.so', ''):<16}{'ready' if ok else 'not included'}")
        else:
            lines.append("Retro app: not installed (get it in the Store)")
        lines.append("")
        lines.append("Drives: " + (", ".join(os.path.basename(d) for d in drives) if drives else "none found"))
        opts = [("OK", None)]
        if self.installed:
            opts.append(("Reset EMBER…", self.open_reset))
        self.modal = {"title": "System info", "lines": lines, "options": opts, "sel": 0, "wide": True}

    def modal_choice(self, value):
        self.modal = None
        if callable(value):
            value()
            return
        if value in ("reboot", "poweroff"):
            self.draw_message("Restarting…" if value == "reboot" else "Shutting down…")
            subprocess.call(["sudo", "-n", "/usr/bin/systemctl", value])

    def sync_bios(self, game):
        dest = os.path.join(HOME, "bios")
        os.makedirs(dest, exist_ok=True)
        for root in [game["root"]] + mounted_roots():
            for name in ("bios", "BIOS", "ember/bios", "system"):
                src = os.path.join(root, name)
                if not os.path.isdir(src):
                    continue
                for fn in os.listdir(src):
                    s, d = os.path.join(src, fn), os.path.join(dest, fn)
                    if os.path.isfile(s) and not os.path.exists(d):
                        try:
                            os.symlink(s, d)
                        except OSError:
                            pass

    def launch_original(self, game):
        m, d = game["manifest"], game["path"]
        gid = game["id"]
        env = dict(os.environ, EMBER_GAME_ID=gid, PYTHONDONTWRITEBYTECODE="1",
                   EMBER_SAVE_DIR=os.path.join(HOME, ".local/share/ember/saves", gid),
                   PYTHONPATH="/opt/ember/sdk" + (":" + os.environ["PYTHONPATH"] if os.environ.get("PYTHONPATH") else ""))
        rt = m.get("runtime")
        entry = os.path.realpath(os.path.join(d, str(m.get("entry", ""))))
        if rt in ("python", "exec") and not (entry.startswith(os.path.realpath(d) + os.sep) and os.path.isfile(entry)):
            self.show_toast("This game is missing its start file")
            return
        if rt == "python":
            cmd = ["python3", entry]
        elif rt == "exec":
            # Zips made on Windows don't keep the "program" flag: set it.
            try:
                st = os.stat(entry)
                if not st.st_mode & 0o100:
                    os.chmod(entry, st.st_mode | 0o755)
            except OSError:
                pass
            try:
                with open(entry, "rb") as f:
                    head = f.read(4)
            except OSError:
                head = b""
            if head[:2] == b"MZ":
                self.show_toast("This is a Windows game: EMBER runs Linux games (x86_64)")
                return
            cmd = [entry]
            if is_godot(entry):
                cmd.append("--print-fps")   # FPS in the log too (Vulkan games: Mesa's counter is GL-only)
        else:  # a homebrew ROM bundled with its emulator settings
            sysk, rom = m.get("system"), os.path.realpath(os.path.join(d, str(m.get("rom", ""))))
            core = find_core(SYS[sysk][5]) if sysk in SYS and SYS[sysk][5] else None
            if not core or not rom.startswith(os.path.realpath(d) + os.sep):
                self.show_toast("Can't start this game: emulator or game file missing")
                return
            cmd = retro_command({}) + ["-f", "-L", core, rom]
        self.recents.played(game)
        self.build()
        self.focus[0] = 0
        self.run_external(cmd, title=game["title"], env=env, cwd=d, retro=rt not in ("python", "exec"), game=game)

    def launch(self, game):
        key = game["system"]
        if key == "ember":
            self.launch_original(game)
            return
        if not retro_installed():
            self.modal = {"title": "Get the Retro app",
                          "lines": [f"{SYS[key][1]} games play in the Retro app (RetroArch).",
                                    "It's free in the Store."],
                          "options": [("Open in the Store", lambda: self.open_store_item("retro")), ("Cancel", None)],
                          "sel": 0}
            return
        core = find_core(SYS[key][5])
        if not core:
            self.modal = {"title": f"{SYS[key][1]} emulator missing",
                          "lines": [f"The {SYS[key][1]} emulator isn't installed. Update the Retro app in the Store."],
                          "options": [("OK", None)], "sel": 0}
            return
        if key == "psx" and not any(f.lower().startswith("scph") for f in self.bios_files(game)):
            self.show_toast("No PS1 BIOS found: the game may not start")
        self.sync_bios(game)
        root = game["root"]
        save_base = os.path.join(root, "saves") if (root != HOME and writable(root)) else os.path.join(HOME, "saves")
        for d in (os.path.join(save_base, key, "states"),):
            try:
                os.makedirs(d, exist_ok=True)
            except OSError:
                pass
        cmd = retro_command({"savefile_directory": os.path.join(save_base, key),
                             "savestate_directory": os.path.join(save_base, key, "states")})
        self.recents.played(game)
        self.build()
        self.focus[0] = 0
        self.run_external(cmd + ["-f", "-L", core, game["path"]], title=game["title"], retro=True, game=game)

    def bios_files(self, game):
        out = []
        for root in [game["root"], HOME]:
            for name in ("bios", "BIOS", "ember/bios", "system"):
                d = os.path.join(root, name)
                if os.path.isdir(d):
                    out += os.listdir(d)
        return out

    # ---- loop -------------------------------------------------------------
    def ensure_visible(self):
        if self.tab not in (1, 2):
            self.scroll_target = 0
            return
        it = self.current()
        if not it:
            return
        top, bottom = 160, H - 52
        if it.rect.top - self.scroll_target < top:
            self.scroll_target = max(0, it.rect.top - top) if it.kind != "chip" else 0
        elif it.rect.bottom - self.scroll_target > bottom:
            self.scroll_target = it.rect.bottom - bottom

    def on_action(self, a):
        self.dirty = True
        if self.system_action(a):
            return
        if self.modal:
            m = self.modal
            if a in (UP, LEFT):
                m["sel"] = (m["sel"] - 1) % len(m["options"])
            elif a in (DOWN, RIGHT):
                m["sel"] = (m["sel"] + 1) % len(m["options"])
            elif a == A:
                self.modal_choice(m["options"][m["sel"]][1])
            elif a in (B, START):
                self.modal = None
            return
        if a in DIRS and self.tab == 0:
            self.home_nav(a)
        elif a in DIRS:
            items = self.items()
            if items:
                self.focus[self.tab] = nav_pick(items, self.focus[self.tab], a)
                self.ensure_visible()
        elif a == A:
            it = self.current()
            if it:
                self.activate(it)
        elif a == B:
            self.back()
        elif a == LB:
            self.switch_tab(-1)
        elif a == RB:
            self.switch_tab(1)
        elif a == START:
            self.power_menu()
        elif a == Y and self.tab == 2:
            self.store_refresh(force=True)

    def run(self):
        clock = pygame.time.Clock()
        last_minute = None
        while True:
            if self.factory:
                for ev in pygame.event.get():
                    if ev.type == pygame.QUIT:
                        return
                    if ev.type in (pygame.JOYDEVICEADDED, getattr(pygame, "CONTROLLERDEVICEADDED", -1)):
                        self.input.refresh()
                    self.factory.event(ev)
                self.poll_tasks()
                self.factory.tick()
                self.factory.draw(self.screen)
                self.present()
                clock.tick(30)
                continue
            actions = []
            for ev in pygame.event.get():
                if ev.type == pygame.QUIT:
                    return
                if ev.type in (getattr(pygame, "CONTROLLERDEVICEADDED", -1), pygame.JOYDEVICEADDED,
                               getattr(pygame, "CONTROLLERDEVICEREMOVED", -1), pygame.JOYDEVICEREMOVED):
                    self.input.refresh()
                    self.dirty = True
                    continue
                if self.system_event(ev):
                    self.dirty = True
                    continue
                if self.touch_event(ev):
                    continue
                self.input.handle(ev, actions)
            self.input.repeats(actions)
            self.poll_tasks()
            self.oobe_tick()
            self.matrix_tick()
            for a in actions:
                self.on_action(a)

            now = time.monotonic()
            if now - self.last_poll > 2.0:
                self.last_poll = now
                self.check_screen()
                self.check_online()
                if mounts_signature() != self.mount_sig and not self.setup:
                    self.rescan()   # announces only if the number of games changed
            minute = time.strftime("%H:%M")
            if minute != last_minute:
                last_minute = minute
                self.dirty = True
            if self.toast and now > self.toast[1]:
                self.toast = None
                self.dirty = True

            animating = self.animate() or self.system_animating()
            if self.dirty or animating:
                self.draw()
                self.present()
                self.dirty = False
                clock.tick(60)
            else:
                clock.tick(20)  # idle: poll input without burning CPU

    def animate(self):
        moving = False
        cur = self.current()
        for it in self.items():
            target = 1.0 if (it is cur and not self.modal) else 0.0
            if abs(it.focus_t - target) > 0.01:
                it.focus_t = lerp(it.focus_t, target, 0.3)
                moving = True
            else:
                it.focus_t = target
        if abs(self.scroll - self.scroll_target) > 0.5:
            self.scroll = lerp(self.scroll, self.scroll_target, 0.25)
            moving = True
        else:
            self.scroll = self.scroll_target
        if self.tab_anim < 1.0:
            self.tab_anim = min(1.0, self.tab_anim + 0.12)
            moving = True
        if self.tab == 0 and self.home_animate():
            moving = True
        # Home backdrop crossfade, and fading it in/out when changing tabs.
        self.update_backdrop()
        bd = self.bd
        if bd["t"] < 1.0:
            bd["t"] = min(1.0, bd["t"] + 0.12)
            moving = True
        vis_target = 1.0 if (self.tab == 0 and not self.setup) else 0.0
        if abs(bd["vis"] - vis_target) > 0.01:
            bd["vis"] = lerp(bd["vis"], vis_target, 0.18)
            moving = True
        else:
            bd["vis"] = vis_target
        # Tab highlight sliding along the top bar.
        tx, tw = self.tab_rects()[self.tab]
        pill = self.__dict__.setdefault("tab_pill", [float(tx), float(tw)])
        if abs(pill[0] - tx) > 0.5 or abs(pill[1] - tw) > 0.5:
            pill[0], pill[1] = lerp(pill[0], tx, 0.3), lerp(pill[1], tw, 0.3)
            moving = True
        else:
            pill[0], pill[1] = tx, tw
        # Toast sliding in / fading out.
        if self.toast:
            age, left = time.monotonic() - self.toast[2], self.toast[1] - time.monotonic()
            if age < 0.35 or left < 0.35:
                moving = True
        return moving

    # ---- drawing ----------------------------------------------------------
    def text(self, surf, txt, pos, size, color=TEXT, weight="Regular", anchor="topleft"):
        img = self.fonts.render(txt, size, color, weight)
        r = img.get_rect(**{anchor: pos})
        surf.blit(img, r)
        return r

    def draw_message(self, msg):
        if not pygame.display.get_init() or self.window is None:
            return
        self.screen.blit(self.bg, (0, 0))
        self.draw_logo(self.screen, (W // 2 - 70, H // 2 - 60))
        self.text(self.screen, msg, (W // 2, H // 2 + 20), 26, TEXT_DIM, "Medium", "midtop")
        self.present()

    def draw_logo(self, surf, pos, size=34):
        x, y = pos
        # Flame mark: two stacked rounded diamonds.
        pts = [(x + 11, y), (x + 22, y + 16), (x + 11, y + 34), (x, y + 16)]
        pygame.draw.polygon(surf, EMBER, pts)
        pygame.draw.polygon(surf, EMBER_HOT, [(x + 11, y + 12), (x + 17, y + 22), (x + 11, y + 32), (x + 5, y + 22)])
        self.text(surf, "EMBER", (x + 32, y + 17), size, TEXT, "ExtraBold", "midleft")

    def draw(self):
        s = self.screen
        self.hits = []
        self.draw_backdrop(s)
        if self.setup:
            self.draw_setup(s)
            if self.modal and not self.draw_system_modal(s, self.modal):
                self.draw_modal(s, self.modal)
            if self.toast:
                self.draw_toast(s, self.toast[0])
            return
        self.draw_topbar(s)
        ease = 1 - (1 - self.tab_anim) ** 3
        page = pygame.Surface((W, H), pygame.SRCALPHA) if ease < 1 else s
        dx = int((1 - ease) * 40)
        items = self.items()
        if self.tab == 0:
            self.draw_home(page, dx)       # home.py
            items = []
        if self.tab == 2:
            self.draw_store_header(page, dx)
        if self.tab == 1 and not self.library_games():
            self.text(page, "No games here yet", (W // 2, 330), 30, TEXT, "Bold", "midtop")
            self.text(page, "Settings  ›  Adding games shows where to put them.", (W // 2, 374), 20, TEXT_DIM, "Regular", "midtop")
        cur = self.current() if items else None
        for it in items:
            if it is not cur:
                self.draw_item(page, it, dx)
        if cur:
            self.draw_item(page, cur, dx)
        if page is not s:
            page.set_alpha(int(255 * ease))
            s.blit(page, (0, 0))
        self.draw_hints(s)
        if self.toast:
            self.draw_toast(s, self.toast[0])
        if self.modal and not self.draw_system_modal(s, self.modal):
            self.draw_modal(s, self.modal)

    def tab_rects(self):
        """(x, width) of each tab's label in the top bar (fixed: computed once)."""
        if not hasattr(self, "_tab_rects"):
            f = self.fonts.get(21, "Bold")
            x, out = 262, []
            for name in self.TABS:
                w = f.size(name)[0]
                out.append((x, w))
                x += w + 46
            self._tab_rects = out
        return self._tab_rects

    def draw_topbar(self, s):
        self.draw_logo(s, (60, 24))
        if self.tab != 0:
            self.draw_tabs(s)       # (Home has its dock instead: just the status bar)
        self.draw_status(s)

    def draw_tabs(self, s):
        # Sliding highlight behind the selected tab.
        px, pw = getattr(self, "tab_pill", None) or self.tab_rects()[self.tab]
        pill = pygame.Surface((int(pw) + 36, 42), pygame.SRCALPHA)
        pygame.draw.rect(pill, (255, 255, 255, 26), pill.get_rect(), border_radius=21)
        pygame.draw.rect(pill, (255, 255, 255, 30), pill.get_rect(), 1, border_radius=21)
        s.blit(pill, (int(px) - 18, 20))
        for i, name in enumerate(self.TABS):
            x, w = self.tab_rects()[i]
            active = i == self.tab
            self.text(s, name, (x, 41), 21, TEXT if active else TEXT_FAINT, "Bold", "midleft")
            self.hit((x - 18, 14, w + 36, 54), (lambda i=i: self.goto_tab(i)), None)

    def draw_status(self, s):
        # Right: status icons, then the date and time.
        r = self.text(s, time.strftime("%H:%M"), (W - 60, 41), 24, TEXT, "Bold", "midright")
        d = self.text(s, time.strftime("%a %d %b").replace(" 0", " "), (r.left - 14, 42), 17, TEXT_DIM, "SemiBold", "midright")
        x = d.left - 34
        pygame.draw.line(s, (70, 64, 62), (x + 20, 30), (x + 20, 52), 1)
        # Controller.
        n = self.input.pad_count
        col = TEXT if n else TEXT_FAINT
        cx = x - 18
        pygame.draw.rect(s, col, (cx - 15, 33, 30, 17), 2, border_radius=8)
        pygame.draw.line(s, col, (cx - 9, 41), (cx - 3, 41), 2)
        pygame.draw.line(s, col, (cx - 6, 38), (cx - 6, 44), 2)
        pygame.draw.circle(s, col, (cx + 7, 39), 2)
        pygame.draw.circle(s, col, (cx + 9, 44), 2)
        if n > 1:
            self.text(s, str(n), (cx + 19, 46), 13, col, "Bold", "midleft")
        # Network.
        wx, wy = cx - 44, 48
        online = getattr(self, "online", False)
        col = TEXT if online else TEXT_FAINT
        for i in range(3):
            rr = 6 + i * 6
            pygame.draw.arc(s, col, (wx - rr, wy - rr, rr * 2, rr * 2), 0.8, 2.35, 2)
        pygame.draw.circle(s, col, (wx, wy - 1), 2)
        if not online:
            pygame.draw.line(s, (200, 90, 70), (wx - 11, wy - 17), (wx + 9, wy + 1), 2)

    def draw_button_glyph(self, s, btn, pos):
        """A controller button: coloured circle for A/B/X/Y, a dark pill otherwise.
        Returns its rect."""
        x, y = pos
        if btn in BTN_COLOURS:
            r = pygame.Rect(x, y - 12, 24, 24)
            pygame.draw.circle(s, BTN_COLOURS[btn], r.center, 12)
            pygame.draw.circle(s, mix(BTN_COLOURS[btn], (255, 255, 255), 0.3), r.center, 12, 1)
            self.text(s, btn, (r.centerx, r.centery), 14, (255, 255, 255), "ExtraBold", "center")
            return r
        f = self.fonts.get(13, "Bold")
        r = pygame.Rect(x, y - 11, f.size(btn)[0] + 16, 22)
        pygame.draw.rect(s, (62, 57, 55), r, border_radius=11)
        pygame.draw.rect(s, (88, 81, 78), r, 1, border_radius=11)
        self.text(s, btn, r.center, 13, TEXT, "Bold", "center")
        return r

    def draw_hints(self, s):
        hints = [("A", "Select"), ("B", "Back"), ("LB RB", "Tabs"), ("Menu", "Power")]
        x, y = 60, H - 34
        for btn, label in hints:
            br = self.draw_button_glyph(s, btn, (x, y))
            r = self.text(s, label, (br.right + 9, y), 16, TEXT_DIM, "SemiBold", "midleft")
            x = r.right + 28
        self.text(s, f"EMBER {VERSION}", (W - 60, y), 14, TEXT_FAINT, "SemiBold", "midright")

    def item_rect(self, it, dx):
        r = it.rect.move(dx, -int(self.scroll) if (self.tab in (1, 2) and it.scroll) else 0)
        grow = it.focus_t * 0.05
        r = r.inflate(int(r.width * grow), int(r.height * grow))
        return r.move(0, -int(4 * it.focus_t))   # selected tiles lift a little

    def draw_focus(self, s, r, t, radius=14):
        """Drop shadow for every tile; for the selected one an ember glow and a
        bright ring around it."""
        self.blit_shadow(s, r, radius, t)
        if t <= 0.01:
            return
        key = ("glow", (r.width // 4) * 4, (r.height // 4) * 4, radius)
        glow = self.art_cache.get(key)
        if glow is None:
            pad = 28
            small = pygame.Surface(((r.width + pad * 2) // 4, (r.height + pad * 2) // 4), pygame.SRCALPHA)
            pygame.draw.rect(small, (*EMBER, 120), (pad // 4 - 1, pad // 4 - 1, r.width // 4 + 2, r.height // 4 + 2),
                             border_radius=max(2, radius // 4 + 2))
            glow = pygame.transform.smoothscale(small, (r.width + pad * 2, r.height + pad * 2))
            self.art_cache[key] = glow
        glow.set_alpha(int(255 * t))
        s.blit(glow, (r.centerx - glow.get_width() // 2, r.centery - glow.get_height() // 2 + 4))
        ring = r.inflate(12, 12)
        pygame.draw.rect(s, mix((40, 36, 36), (255, 244, 236), t), ring, 3, border_radius=radius + 6)

    def draw_item(self, s, it, dx):
        r = self.item_rect(it, dx)
        if r.bottom < 60 or r.top > H:
            return
        if self.tab in (1, 2) and it.scroll and it.kind in ("game", "storegame") and r.top < (158 if self.tab == 1 else 136):
            return  # hide grid rows scrolled under the filter chips
        t = it.focus_t
        k = it.kind
        if not self.modal and not self.setup:
            items = self.items()
            if it in items:
                idx = items.index(it)
                self.hit(r, (lambda idx=idx: self.focus.__setitem__(self.tab, idx)))
        if k == "chip":
            active = it.data["filter"] == self.lib_filter
            col = EMBER if active else mix(PANEL, PANEL_HI, t)
            pygame.draw.rect(s, col, r, border_radius=r.height // 2)
            if t > 0.01:
                ring = TEXT if active else mix(PANEL, EMBER, t)
                pygame.draw.rect(s, ring, r.inflate(6, 6) if active else r, 3, border_radius=r.height // 2 + 3)
            label = f"{it.data['label']}  {it.data['n']}"
            self.text(s, label, r.center, 20, (25, 20, 18) if active else TEXT, "SemiBold", "center")
            return
        self.draw_focus(s, r, t)
        if k in ("hero", "game"):
            g = it.data["game"]
            s.blit(self.game_art(g, r.size, hero=(k == "hero")), r)
            if k == "hero":
                self.text(s, "CONTINUE", (r.left + 28, r.bottom - 112), 16, EMBER_HOT, "Bold")
                self.text(s, fit_text(self.fonts.get(36, "ExtraBold"), g["title"], r.width - 56), (r.left + 28, r.bottom - 90), 36, TEXT, "ExtraBold")
                self.text(s, SYS[g["system"]][1], (r.left + 28, r.bottom - 42), 18, TEXT_DIM, "SemiBold")
                b = pygame.Rect(0, 0, 124, 42)
                b.bottomright = (r.right - 24, r.bottom - 26)
                if t > 0.5:
                    pygame.draw.rect(s, (245, 240, 235), b, border_radius=21)
                else:
                    pill = pygame.Surface(b.size, pygame.SRCALPHA)
                    pygame.draw.rect(pill, (255, 255, 255, 40), pill.get_rect(), border_radius=21)
                    s.blit(pill, b)
                pygame.draw.polygon(s, DARK if t > 0.5 else TEXT,
                                    [(b.left + 24, b.centery - 8), (b.left + 24, b.centery + 8), (b.left + 37, b.centery)])
                self.text(s, "Play", (b.left + 50, b.centery), 19, DARK if t > 0.5 else TEXT, "Bold", "midleft")
        elif k == "welcome":
            self.draw_panel(s, r, (60, 40, 32), (34, 30, 30))
            self.draw_logo(s, (r.left + 32, r.top + 34), 30)
            self.text(s, "Welcome to EMBER", (r.left + 32, r.bottom - 120), 34, TEXT, "ExtraBold")
            self.text(s, "Get free games in the Store, or plug in a drive with yours.", (r.left + 32, r.bottom - 72), 18, TEXT_DIM)
            self.text(s, "Press A to open the Store", (r.left + 32, r.bottom - 44), 18, EMBER_HOT, "SemiBold")
        elif k == "system":
            key = it.data["system"]
            _k, label, sub, _f, _e, core, col = SYS[key]
            self.draw_panel(s, r, mix(col, (0, 0, 0), 0.15), mix(col, (0, 0, 0), 0.55))
            self.draw_system_glyph(s, key, r)
            self.text(s, label, (r.left + 22, r.top + 18), 34, TEXT, "ExtraBold")
            n = self.count(key)
            line = f"{n} game{'s' if n != 1 else ''}" if find_core(core) else "Emulator missing"
            self.text(s, line, (r.left + 22, r.bottom - 38), 18, (235, 228, 222), "SemiBold")
        elif k == "storegame":
            self.draw_store_item(s, it, r)
        elif k == "retrotile":
            self.draw_panel(s, r, (120, 60, 150), (52, 26, 70))
            self.draw_system_glyph(s, "snes", r)
            self.text(s, "Retro", (r.left + 22, r.top + 18), 34, TEXT, "ExtraBold")
            if retro_installed():
                n = len(self.library_games_for("retro"))
                line = f"{n} game{'s' if n != 1 else ''}" if n else "Add games on a USB drive"
            else:
                line = "Get it in the Store"
            self.text(s, line, (r.left + 22, r.bottom - 38), 18, (235, 228, 222), "SemiBold")
        elif k == "settingstile":
            self.draw_panel(s, r, PANEL_HI, PANEL)
            self.draw_setting_glyph(s, "ra", (r.right - 70, r.top + 26))
            self.text(s, "Settings", (r.left + 22, r.top + 18), 34, TEXT, "ExtraBold")
            sub = "Update available" if self.update_available else "Network, updates, power"
            self.text(s, sub, (r.left + 22, r.bottom - 38), 18, EMBER_HOT if self.update_available else TEXT_DIM, "SemiBold")
        elif k == "storetile":
            self.draw_panel(s, r, (92, 44, 26), (44, 26, 22))
            bx, by = r.left + 24, r.top + 26
            pygame.draw.rect(s, EMBER, (bx, by + 8, 40, 30), border_radius=5)
            pygame.draw.arc(s, EMBER_HOT, (bx + 10, by - 4, 20, 22), 0, 3.14, 3)
            self.text(s, "Store", (r.left + 22, r.bottom - 78), 30, TEXT, "ExtraBold")
            self.text(s, "Games and apps", (r.left + 22, r.bottom - 34), 17, (235, 210, 190), "SemiBold")
        elif k == "allgames":
            self.draw_panel(s, r, PANEL_HI, PANEL)
            self.draw_grid_glyph(s, (r.left + 24, r.top + 24))
            self.text(s, "Library", (r.left + 22, r.bottom - 78), 30, TEXT, "ExtraBold")
            self.text(s, f"{len(self.games)} game{'s' if len(self.games) != 1 else ''}", (r.left + 22, r.bottom - 34), 17, TEXT_DIM, "SemiBold")
        elif k == "setting":
            key = it.data["key"]
            danger = key in ("poweroff", "reboot")
            self.draw_panel(s, r, PANEL_HI if not danger else (62, 42, 38), PANEL)
            self.draw_setting_glyph(s, key, (r.left + 28, r.top + 28))
            self.text(s, it.data["title"], (r.left + 26, r.bottom - 66), 24, TEXT, "Bold")
            sub_col = EMBER_HOT if (key == "update" and self.update_available) else TEXT_DIM
            self.text(s, fit_text(self.fonts.get(16, "Medium"), it.data["sub"], r.width - 40),
                      (r.left + 26, r.bottom - 36), 16, sub_col, "Medium")
            if key == "update" and self.update_available:
                pygame.draw.circle(s, EMBER, (r.right - 26, r.top + 26), 8)

    def draw_panel(self, s, r, top, bottom, radius=14):
        key = ("panel", r.size, top, bottom, radius)
        surf = self.art_cache.get(key)
        if surf is None:
            surf = pygame.Surface(r.size, pygame.SRCALPHA)
            grad = pygame.Surface(r.size)
            for y in range(r.height):
                pygame.draw.line(grad, mix(top, bottom, y / max(1, r.height)), (0, y), (r.width, y))
            mask = pygame.Surface(r.size, pygame.SRCALPHA)
            pygame.draw.rect(mask, (255, 255, 255, 255), (0, 0, *r.size), border_radius=radius)
            surf.blit(grad, (0, 0))
            surf.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
            self.art_cache[key] = surf
        s.blit(surf, r)

    def game_art(self, g, size, hero=False):
        key = ("game", g["path"], size, hero)
        surf = self.art_cache.get(key)
        if surf is not None:
            return surf
        w, h = size
        col = SYS[g["system"]][6]
        base = pygame.Surface(size)
        cover = None
        if g.get("cover"):
            try:
                cover = pygame.image.load(g["cover"]).convert(self.screen)
            except pygame.error:
                cover = None
        if cover:
            cw, ch = cover.get_size()
            scale = max(w / cw, h / ch)
            img = pygame.transform.smoothscale(cover, (int(cw * scale) + 1, int(ch * scale) + 1))
            base.blit(img, ((w - img.get_width()) // 2, (h - img.get_height()) // 2))
        else:
            top, bottom = mix(col, (0, 0, 0), 0.25), mix(col, (8, 6, 6), 0.78)
            for y in range(h):
                pygame.draw.line(base, mix(top, bottom, y / h), (0, y), (w, y))
            # Big faded initial as simple generated art.
            initial = (g["title"][:1] or "?").upper()
            big = self.fonts.render(initial, int(h * (0.9 if hero else 0.8)), mix(col, (255, 255, 255), 0.25), "Black")
            big.set_alpha(70)
            base.blit(big, big.get_rect(midright=(w + int(h * 0.05), h // 2 - (20 if hero else 6))))
        # Bottom shade for legible text.
        shade = pygame.Surface((w, h), pygame.SRCALPHA)
        start = int(h * (0.35 if hero else 0.45))
        for y in range(start, h):
            a = int(215 * ((y - start) / (h - start)) ** 1.3)
            pygame.draw.line(shade, (10, 8, 8, a), (0, y), (w, y))
        base.blit(shade, (0, 0))
        if not hero:
            f = self.fonts.get(18, "Bold")
            lines = wrap(f, g["title"], w - 28, 2)
            y = h - 16 - 22 * len(lines) - 18
            for ln in lines:
                base.blit(self.fonts.render(ln, 18, TEXT, "Bold"), (14, y))
                y += 22
            base.blit(self.fonts.render(SYS[g["system"]][1], 14, mix(col, (255, 255, 255), 0.55), "Bold"), (14, h - 30))
        out = pygame.Surface(size, pygame.SRCALPHA)
        out.blit(base, (0, 0))
        mask = pygame.Surface(size, pygame.SRCALPHA)
        pygame.draw.rect(mask, (255, 255, 255, 255), (0, 0, w, h), border_radius=14)
        out.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
        if len(self.art_cache) > 400:
            self.art_cache.clear()
        self.art_cache[key] = out
        return out

    # Simple vector glyphs (no image assets needed).
    def draw_system_glyph(self, s, key, r):
        c = (255, 255, 255, 40)
        g = pygame.Surface((130, 100), pygame.SRCALPHA)
        if key == "nes":
            pygame.draw.rect(g, c, (5, 20, 120, 56), border_radius=8)
            pygame.draw.rect(g, (0, 0, 0, 0), (18, 38, 20, 6))
            pygame.draw.rect(g, (0, 0, 0, 0), (25, 31, 6, 20))
            pygame.draw.circle(g, (0, 0, 0, 0), (95, 48), 7)
            pygame.draw.circle(g, (0, 0, 0, 0), (112, 48), 7)
        elif key == "snes":
            pygame.draw.rect(g, c, (5, 22, 120, 54), border_radius=27)
            for i, (cx, cy) in enumerate([(92, 49), (104, 37), (104, 61), (116, 49)]):
                pygame.draw.circle(g, (0, 0, 0, 0), (cx, cy), 6)
            pygame.draw.rect(g, (0, 0, 0, 0), (20, 46, 22, 6))
            pygame.draw.rect(g, (0, 0, 0, 0), (28, 38, 6, 22))
        elif key == "gba":
            pygame.draw.rect(g, c, (5, 20, 120, 62), border_radius=24)
            pygame.draw.rect(g, (0, 0, 0, 0), (38, 30, 54, 40), border_radius=4)
        else:
            pygame.draw.circle(g, c, (65, 50), 44)
            pygame.draw.circle(g, (0, 0, 0, 0), (65, 50), 10)
        s.blit(g, (r.right - 140, r.top + (r.height - 100) // 2))

    def draw_grid_glyph(self, s, pos):
        x, y = pos
        for i in range(4):
            pygame.draw.rect(s, EMBER if i == 0 else TEXT_DIM, (x + (i % 2) * 22, y + (i // 2) * 22, 18, 18), border_radius=4)

    def draw_setting_glyph(self, s, key, pos):
        x, y = pos
        col = EMBER
        if key == "ubuntu":        # a circle of three dots: the "install an OS" mark
            pygame.draw.circle(s, col, (x + 18, y + 18), 17, 3)
            for dx, dy in ((18, 7), (9, 24), (27, 24)):
                pygame.draw.circle(s, TEXT_DIM, (x + dx, y + dy), 4)
            return
        if key == "ra":
            for i, h in enumerate((10, 22, 14)):
                pygame.draw.line(s, TEXT_DIM, (x + 4 + i * 14, y), (x + 4 + i * 14, y + 36), 3)
                pygame.draw.circle(s, col, (x + 4 + i * 14, y + h), 6)
        elif key == "help":
            pygame.draw.rect(s, col, (x, y + 8, 40, 28), border_radius=4)
            pygame.draw.rect(s, col, (x, y + 2, 18, 10), border_radius=3)
        elif key == "rescan":
            pygame.draw.arc(s, col, (x, y, 38, 38), 0.5, 5.6, 4)
            pygame.draw.polygon(s, col, [(x + 34, y + 2), (x + 40, y + 14), (x + 28, y + 14)])
        elif key == "info":
            pygame.draw.circle(s, col, (x + 19, y + 19), 19, 4)
            pygame.draw.rect(s, col, (x + 17, y + 16, 5, 13))
            pygame.draw.circle(s, col, (x + 19, y + 10), 3)
        elif key == "reboot":
            pygame.draw.arc(s, col, (x, y, 38, 38), 1.0, 6.0, 4)
            pygame.draw.polygon(s, col, [(x + 26, y - 2), (x + 36, y + 6), (x + 24, y + 11)])
        elif key == "motion":
            # A controller with motion waves.
            pygame.draw.rect(s, col, (x + 8, y + 6, 22, 30), border_radius=6)
            pygame.draw.rect(s, (30, 26, 26), (x + 12, y + 10, 14, 10), border_radius=2)
            pygame.draw.arc(s, col, (x - 6, y + 4, 14, 26), 1.9, 4.4, 3)
            pygame.draw.arc(s, col, (x + 30, y + 4, 14, 26), -1.25, 1.25, 3)
        elif key == "timezone":
            pygame.draw.circle(s, col, (x + 19, y + 19), 19, 4)
            pygame.draw.line(s, col, (x + 19, y + 19), (x + 19, y + 7), 4)
            pygame.draw.line(s, col, (x + 19, y + 19), (x + 28, y + 23), 4)
        elif key == "devmode":
            pygame.draw.rect(s, col, (x - 2, y + 2, 42, 32), 3, border_radius=5)
            pygame.draw.lines(s, col, False, [(x + 6, y + 12), (x + 12, y + 18), (x + 6, y + 24)], 3)
            pygame.draw.line(s, col, (x + 16, y + 25), (x + 28, y + 25), 3)
        elif key == "controllers":
            pygame.draw.rect(s, col, (x - 4, y + 8, 46, 26), border_radius=13)
            pygame.draw.rect(s, (30, 26, 26), (x + 3, y + 18, 12, 4))
            pygame.draw.rect(s, (30, 26, 26), (x + 7, y + 14, 4, 12))
            pygame.draw.circle(s, (30, 26, 26), (x + 30, y + 17), 3)
            pygame.draw.circle(s, (30, 26, 26), (x + 35, y + 23), 3)
        elif key == "network":
            for i in range(3):
                pygame.draw.arc(s, col, (x + 19 - 6 - i * 8, y + 26 - 6 - i * 8, 12 + i * 16, 12 + i * 16), 0.75, 2.4, 4)
            pygame.draw.circle(s, col, (x + 19, y + 30), 4)
        elif key == "update":
            pygame.draw.line(s, col, (x + 19, y), (x + 19, y + 26), 4)
            pygame.draw.polygon(s, col, [(x + 8, y + 18), (x + 30, y + 18), (x + 19, y + 30)])
            pygame.draw.line(s, col, (x + 2, y + 36), (x + 36, y + 36), 4)
        elif key == "poweroff":
            pygame.draw.arc(s, col, (x, y + 2, 38, 38), 2.1, 7.3, 4)
            pygame.draw.line(s, col, (x + 19, y - 2), (x + 19, y + 18), 4)

    def draw_toast(self, s, text):
        now = time.monotonic()
        age = now - self.toast[2] if self.toast and len(self.toast) > 2 else 1.0
        left = self.toast[1] - now if self.toast else 1.0
        e = 1 - (1 - min(1.0, age / 0.35)) ** 3
        fade = max(0.0, min(1.0, left / 0.35))
        f = self.fonts.get(18, "SemiBold")
        w = f.size(text)[0] + 70
        r = pygame.Rect(0, 0, w, 48)
        r.midtop = (W // 2, int(60 + 26 * e))
        layer = pygame.Surface((w + 80, 120), pygame.SRCALPHA)
        lr = r.move(-r.left + 40, -r.top + 30)
        sh = self.shadow(r.size, 24, spread=20, alpha=170)
        layer.blit(sh, (lr.centerx - sh.get_width() // 2, lr.centery - sh.get_height() // 2 + 8))
        pygame.draw.rect(layer, (50, 45, 43), lr, border_radius=24)
        pygame.draw.rect(layer, (84, 76, 72), lr, 1, border_radius=24)
        pygame.draw.circle(layer, EMBER, (lr.left + 26, lr.centery), 6)
        img = self.fonts.render(text, 18, TEXT, "SemiBold")
        layer.blit(img, img.get_rect(midleft=(lr.left + 44, lr.centery)))
        layer.set_alpha(int(255 * e * fade))
        s.blit(layer, (r.left - 40, r.top - 30))

    def draw_modal(self, s, m):
        shade = pygame.Surface((W, H), pygame.SRCALPHA)
        shade.fill((8, 6, 6, 175))
        s.blit(shade, (0, 0))
        wide = m.get("wide")
        pw = 820 if wide else 520
        lines = m["lines"]
        ph = 110 + len(lines) * 28 + len(m["options"]) * 58 + 20
        r = pygame.Rect(0, 0, pw, ph)
        r.center = (W // 2, H // 2)
        self.draw_card(s, r)
        self.hit_modal(r)
        self.text(s, m["title"], (r.left + 36, r.top + 30), 30, TEXT, "ExtraBold")
        y = r.top + 84
        for ln in lines:
            self.text(s, ln, (r.left + 36, y), 18, TEXT_DIM, "Medium")
            y += 28
        y += 14
        for i, (label, _v) in enumerate(m["options"]):
            o = pygame.Rect(r.left + 30, y, pw - 60, 48)
            sel = i == m["sel"]
            self.hit(o, (lambda i=i: m.__setitem__("sel", i)))
            hot = (226, 74, 58) if m.get("danger") == i else EMBER
            pygame.draw.rect(s, hot if sel else (56, 51, 50), o, border_radius=12)
            if sel:
                pygame.draw.rect(s, mix(hot, (255, 255, 255), 0.35), o, 1, border_radius=12)
            self.text(s, label, (o.left + 20, o.centery), 20, DARK if sel else TEXT, "Bold", "midleft")
            y += 58


def main():
    os.makedirs(LOCAL_DATA, exist_ok=True)
    App().run()


if __name__ == "__main__":
    main()
