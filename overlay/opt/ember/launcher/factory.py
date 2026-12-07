"""EMBER factory test mode: check every part of a handheld before it ships.

Start it by holding Volume Up + Volume Down while the console boots (keep
holding until the test screen appears). The dashboard checks the two keys
directly on the keyboard devices as it starts, while the boot splash is still
up. (EMBER_FACTORY=1 also starts it, for testing.)

Each test passes or fails; the operator answers the ones a person has to judge
(A / tap Pass, B / tap Fail), so it works even if a button or the touchscreen
is broken. At the end a summary shows the console's id and every result, and
saves a report to ~/.local/share/ember/factory/.
"""
import array
import fcntl
import glob
import json
import math
import os
import struct
import subprocess
import sys
import tempfile
import time
import wave

import scaled as pygame

W, H = 1280, 720
TEXT = (240, 236, 232)
TEXT_DIM = (160, 152, 146)
TEXT_FAINT = (105, 99, 95)
EMBER = (255, 112, 40)
GOOD = (96, 214, 120)
BAD = (226, 74, 58)
PANEL = (38, 35, 35)
PANEL_HI = (52, 47, 46)
DARK = (25, 20, 18)

KEY_VOLUMEDOWN, KEY_VOLUMEUP = 114, 115
KEY_BYTES = 96                                     # (KEY_MAX + 1) / 8


def _ioc_read(nr, size):
    return (2 << 30) | (size << 16) | (ord("E") << 8) | nr


def volume_keys():
    """(volume_up_held, volume_down_held), read straight from the keyboard devices."""
    up = down = False
    for dev in glob.glob("/dev/input/event*"):
        try:
            fd = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
        except OSError:
            continue
        try:
            caps = array.array("B", bytes(KEY_BYTES))
            fcntl.ioctl(fd, _ioc_read(0x20 + 1, KEY_BYTES), caps)          # EVIOCGBIT(EV_KEY)
            if not (caps[KEY_VOLUMEUP // 8] >> (KEY_VOLUMEUP % 8) & 1):
                continue
            state = array.array("B", bytes(KEY_BYTES))
            fcntl.ioctl(fd, _ioc_read(0x18, KEY_BYTES), state)             # EVIOCGKEY
            up = up or bool(state[KEY_VOLUMEUP // 8] >> (KEY_VOLUMEUP % 8) & 1)
            down = down or bool(state[KEY_VOLUMEDOWN // 8] >> (KEY_VOLUMEDOWN % 8) & 1)
        except OSError:
            pass
        finally:
            os.close(fd)
    return up, down


def factory_requested():
    if os.environ.get("EMBER_FACTORY") == "1":
        return True
    # Both held now, or within the next moment if one already is (the second
    # finger may be a fraction late). Neither held: no delay at all.
    keys = volume_keys()
    if not any(keys):
        return False
    end = time.monotonic() + 0.6
    while time.monotonic() < end:
        if all(keys):
            return True
        time.sleep(0.1)
        keys = volume_keys()
    return False


def read(path, default=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def tone_file(channel):
    """A 1-second 660 Hz beep on one side (0 = left, 1 = right)."""
    path = os.path.join(tempfile.gettempdir(), f"ember-tone-{channel}.wav")
    if not os.path.exists(path):
        rate = 44100
        with wave.open(path, "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(rate)
            frames = bytearray()
            for i in range(rate):
                fade = min(1.0, i / 2000, (rate - i) / 2000)
                v = int(14000 * fade * math.sin(2 * math.pi * 660 * i / rate))
                frames += struct.pack("<hh", v if channel == 0 else 0, v if channel == 1 else 0)
            w.writeframes(bytes(frames))
    return path


BUTTONS = [("A", "A"), ("B", "B"), ("X", "X"), ("Y", "Y"), ("LB", "LEFTSHOULDER"), ("RB", "RIGHTSHOULDER"),
           ("View", "BACK"), ("Menu", "START"), ("EMBER", "GUIDE"), ("L-stick", "LEFTSTICK"), ("R-stick", "RIGHTSTICK"),
           ("Up", "DPAD_UP"), ("Down", "DPAD_DOWN"), ("Left", "DPAD_LEFT"), ("Right", "DPAD_RIGHT")]
TESTS = [("screen", "Screen"), ("touch", "Touchscreen"), ("buttons", "Buttons and sticks"),
         ("volume", "Volume buttons"), ("speakers", "Speakers"), ("brightness", "Brightness"),
         ("wifi", "Wi-Fi"), ("bluetooth", "Bluetooth"), ("battery", "Battery and charging"),
         ("system", "Processor, memory, storage")]
COLOURS = [((255, 0, 0), "Red"), ((0, 255, 0), "Green"), ((0, 0, 255), "Blue"), ((255, 255, 255), "White"),
           ((0, 0, 0), "Black")]


class FactoryMode:
    def __init__(self, app):
        self.app = app
        self.results = {}           # key -> (result, detail)
        self.idx = 0
        self.hits = []
        self.started = time.strftime("%Y-%m-%d %H:%M:%S")
        self.device_id = ""
        self.begin()

    # ------------------------------------------------------------- flow ----
    @property
    def key(self):
        return TESTS[self.idx][0] if self.idx < len(TESTS) else "summary"

    def begin(self):
        """Set up the current test."""
        self.t0 = time.monotonic()
        self.phase = 0
        self.info = {}
        k = self.key
        if k == "touch":
            self.info["done"] = set()
        elif k == "buttons":
            self.info.update(done=set(), sticks=set(), name=self.controller_name())
        elif k == "volume":
            self.info["done"] = set()
        elif k == "speakers":
            self.play(0)
        elif k == "brightness":
            self.hw_brightness(100, then=lambda r: self.info.update(device=r.get("device")))
        elif k == "wifi":
            self.run(["/usr/local/sbin/ember-net", "scan"], self.after_wifi)
        elif k == "bluetooth":
            self.run(["/usr/local/sbin/ember-bt", "status"], self.after_bt)
        elif k == "system":
            self.system_info()
        elif k == "summary":
            self.save_report()

    def record(self, result, detail=""):
        self.results[self.key] = (result, detail)
        self.idx += 1
        self.begin()

    def run(self, cmd, done):
        from system import sudo

        def finished(rc, lines):
            res = {}
            for line in reversed(lines):
                if line.strip().startswith("{"):
                    try:
                        res = json.loads(line)
                        break
                    except ValueError:
                        pass
            done(res)
        self.app.run_task(sudo(*cmd), on_done=finished)

    def hw_brightness(self, pct, then=None):
        self.run(["/usr/local/sbin/ember-hw", "brightness", str(pct)], then or (lambda r: None))

    def play(self, channel):
        self.info["playing"] = channel
        try:
            subprocess.Popen(["aplay", "-q", tone_file(channel)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            self.info["no_player"] = True

    @staticmethod
    def controller_name():
        try:
            for i in range(pygame.joystick.get_count()):
                return pygame.joystick.Joystick(i).get_name()
        except pygame.error:
            pass
        return ""

    def after_wifi(self, r):
        nets = r.get("networks") or []
        if nets:
            best = max(nets, key=lambda n: n.get("signal", 0))
            self.info["result"] = ("pass", f"{len(nets)} network(s) found; strongest: {best.get('ssid', '?')}")
        else:
            self.info["result"] = ("fail", r.get("error") or "no Wi-Fi networks found")

    def after_bt(self, r):
        if r.get("adapter"):
            self.info["result"] = ("pass", "adapter found" + (", powered on" if r.get("powered") else " (off)"))
        else:
            self.info["result"] = ("fail", "no Bluetooth adapter found")

    def battery(self):
        bat = next((p for p in sorted(glob.glob("/sys/class/power_supply/*")) if read(p + "/type") == "Battery"), None)
        ac = any(read(p + "/online") == "1" for p in glob.glob("/sys/class/power_supply/*")
                 if read(p + "/type") in ("Mains", "USB", "USB_C", "USB_PD"))
        if not bat:
            return None, ac, ""
        return read(bat + "/capacity", "?"), ac, read(bat + "/status", "")

    def system_info(self):
        cpu = next((ln.split(":", 1)[1].strip() for ln in read("/proc/cpuinfo").splitlines()
                    if ln.startswith("model name")), "unknown")
        cores = read("/proc/cpuinfo").count("\nprocessor") + 1
        mem = next((int(ln.split()[1]) for ln in read("/proc/meminfo").splitlines() if ln.startswith("MemTotal")), 0)
        gpus = sorted({os.path.basename(os.path.realpath(d)) for d in glob.glob("/sys/class/drm/card[0-9]/device/driver")})
        disks = []
        for d in glob.glob("/sys/block/*"):
            name = os.path.basename(d)
            if name.startswith(("loop", "ram", "zram", "sr")) or read(d + "/removable") == "1":
                continue
            disks.append((int(read(d + "/size", "0")) * 512, name))
        disk = max(disks) if disks else (0, "")
        self.info["rows"] = [("Processor", f"{cpu} ({cores} threads)"), ("Memory", f"{mem / 1048576:.1f} GB"),
                             ("Graphics driver", ", ".join(gpus) or "none loaded"),
                             ("Storage", f"{disk[1]} {disk[0] / 1e9:.0f} GB" if disk[0] else "no internal drive")]
        problems = []
        if mem < 1.5 * 1048576:
            problems.append("little memory")
        if not ({"amdgpu", "i915", "xe"} & set(gpus)):
            problems.append("graphics driver not loaded")
        if not disk[0]:
            problems.append("no internal drive")
        self.info["result"] = ("fail" if problems else "pass", "; ".join(problems) or "all present")

        def got_id(r):
            self.device_id = r.get("id", "")
        self.run(["/usr/local/sbin/ember-licence", "id"], got_id)

    def save_report(self):
        report = {"device": self.device_id, "started": self.started, "finished": time.strftime("%Y-%m-%d %H:%M:%S"),
                  "version": getattr(sys.modules.get("ember"), "VERSION", ""),
                  "result": "pass" if all(r == "pass" for r, _ in self.results.values()) else "fail",
                  "tests": {k: {"result": r, "detail": d} for k, (r, d) in self.results.items()}}
        folder = os.path.join(os.path.expanduser("~"), ".local/share/ember/factory")
        try:
            os.makedirs(folder, exist_ok=True)
            name = f"{self.device_id or 'unknown'}-{time.strftime('%Y%m%d-%H%M%S')}.json"
            with open(os.path.join(folder, name), "w") as f:
                json.dump(report, f, indent=1)
            self.report_path = os.path.join(folder, name)
        except OSError:
            self.report_path = ""
        self.report = report

    # ------------------------------------------------------------ input ----
    def pass_fail(self, ok):
        """The operator's answer for the current test (A / Pass, B / Fail)."""
        k = self.key
        if k == "summary":
            if ok:      # start again
                self.results.clear()
                self.idx = 0
                self.begin()
            else:       # leave test mode
                os.execv(sys.executable, [sys.executable] + sys.argv)
            return
        if k == "screen" and ok and self.phase < len(COLOURS):
            self.phase += 1
            return
        if k == "screen":
            return self.record("pass" if ok else "fail", "" if ok else "dead or stuck pixels reported")
        if k == "touch":
            n = len(self.info["done"])
            return self.record("pass" if (ok and n == 24) else "fail", f"{n} of 24 areas touched")
        if k == "buttons":
            missing = self.buttons_missing()
            if ok and missing:
                return          # not finished yet: A is one of the buttons being tested
            return self.record("fail" if missing else "pass", ("didn't work: " + ", ".join(missing)) if missing else "")
        if k == "volume":
            return self.record("pass" if len(self.info["done"]) == 2 else "fail",
                               "" if len(self.info["done"]) == 2 else "a volume button didn't respond")
        if k == "speakers":
            if ok and self.info.get("playing") == 0:
                return self.play(1)
            return self.record("pass" if ok else "fail", "" if ok else "a speaker didn't play")
        if k == "brightness":
            if not self.info.get("device"):
                return self.record("fail", "no brightness control found")
            if ok and self.phase == 0:
                self.phase = 1
                self.hw_brightness(15)
                self.info["dim_at"] = time.monotonic()
                return
            self.hw_brightness(100)
            return self.record("pass" if ok else "fail", "" if ok else "the screen didn't change brightness")
        if k in ("wifi", "bluetooth", "system"):
            res = self.info.get("result")
            if res:
                return self.record(*res) if ok else self.record("fail", res[1] + " (failed by operator)")
            return
        if k == "battery":
            cap, ac, status = self.battery()
            if cap is None:
                return self.record("fail", "no battery found")
            charging = status in ("Charging", "Full") or ac
            if ok and not charging:
                return
            return self.record("pass" if charging else "fail",
                               f"{cap}%, {status.lower() or 'unknown'}" + ("" if charging else ", charger not detected"))

    def buttons_missing(self):
        missing = [lbl for lbl, b in BUTTONS if b not in self.info["done"]]
        missing += [t for t in ("LT", "RT") if t not in self.info["done"]]
        missing += [s for s in ("left stick", "right stick") if s not in self.info["sticks"]]
        return missing

    def event(self, ev):
        t = ev.type
        k = self.key
        if t == pygame.KEYDOWN:
            if ev.key in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_SPACE):
                self.pass_fail(True)
            elif ev.key in (pygame.K_ESCAPE, pygame.K_BACKSPACE):
                self.pass_fail(False)
        elif t == getattr(pygame, "CONTROLLERBUTTONDOWN", -1):
            name = next((b for _l, b in BUTTONS if getattr(pygame, "CONTROLLER_BUTTON_" + b, -99) == ev.button), None)
            if k == "buttons":
                if name:
                    self.info["done"].add(name)
                if not self.buttons_missing():
                    self.pass_fail(True)
            elif name == "A":
                self.pass_fail(True)
            elif name == "B":
                self.pass_fail(False)
        elif t == getattr(pygame, "CONTROLLERAXISMOTION", -1) and k == "buttons":
            v = ev.value / 32767
            ax = {pygame.CONTROLLER_AXIS_LEFTX: ("left", "x"), pygame.CONTROLLER_AXIS_LEFTY: ("left", "y"),
                  pygame.CONTROLLER_AXIS_RIGHTX: ("right", "x"), pygame.CONTROLLER_AXIS_RIGHTY: ("right", "y")}.get(ev.axis)
            if ax and abs(v) > 0.9:
                self.info.setdefault("reach", set()).add((ax[0], ax[1], v > 0))
                for side in ("left", "right"):
                    if len([1 for s, _a, _p in self.info["reach"] if s == side]) == 4:
                        self.info["sticks"].add(side + " stick")
            if ev.axis in (pygame.CONTROLLER_AXIS_TRIGGERLEFT, pygame.CONTROLLER_AXIS_TRIGGERRIGHT) and v > 0.9:
                self.info["done"].add("LT" if ev.axis == pygame.CONTROLLER_AXIS_TRIGGERLEFT else "RT")
            if not self.buttons_missing():
                self.pass_fail(True)
        elif t == pygame.MOUSEBUTTONDOWN and ev.button == 1:
            x, y = ev.pos[0] / pygame.scale(), ev.pos[1] / pygame.scale()
            for rect, fn in reversed(self.hits):
                if rect.collidepoint(x, y):
                    fn()
                    return
            if k == "touch":
                c, r = int(x // (W / 6)), int(y // (H / 4))
                self.info["done"].add((c, r))
                if len(self.info["done"]) == 24:
                    self.pass_fail(True)
            elif k == "screen":
                self.pass_fail(True)

    def tick(self):
        if self.key == "volume":
            up, down = volume_keys()
            if up:
                self.info["done"].add("up")
            if down:
                self.info["done"].add("down")
            if len(self.info["done"]) == 2 and not self.info.get("passed_at"):
                self.info["passed_at"] = time.monotonic()
            if self.info.get("passed_at") and time.monotonic() - self.info["passed_at"] > 0.8:
                self.pass_fail(True)

    # ----------------------------------------------------------- drawing ----
    def button(self, s, label, rect, fn, colour=PANEL_HI, text=TEXT):
        r = pygame.Rect(rect)
        pygame.draw.rect(s, colour, r, border_radius=14)
        self.app.text(s, label, r.center, 22, text, "Bold", "center")
        self.hits.append((r, fn))

    def answer_buttons(self, s, yes="Pass", no="Fail"):
        self.button(s, f"A  {yes}", (W - 60 - 440, H - 96, 210, 60), lambda: self.pass_fail(True), EMBER, DARK)
        self.button(s, f"B  {no}", (W - 60 - 210, H - 96, 210, 60), lambda: self.pass_fail(False))

    def header(self, s, title, lines):
        self.app.text(s, f"FACTORY TEST  ·  {self.idx + 1} of {len(TESTS)}", (60, 40), 16, EMBER, "Bold")
        self.app.text(s, title, (60, 66), 40, TEXT, "ExtraBold")
        for i, ln in enumerate(lines):
            self.app.text(s, ln, (60, 124 + i * 30), 20, TEXT_DIM, "Medium")

    def draw(self, s):
        self.hits = []
        s.fill((20, 19, 20))
        k = self.key
        getattr(self, "draw_" + k)(s)

    def draw_screen(self, s):
        if self.phase < len(COLOURS):
            colour, name = COLOURS[self.phase]
            s.fill(colour)
            hint = (40, 40, 40) if sum(colour) > 380 else (200, 200, 200)
            self.app.text(s, f"{name}  ·  look for dead or stuck pixels  ·  A or tap: next", (W // 2, H - 30), 16,
                          hint, "SemiBold", "center")
            return
        self.header(s, "Screen", ["Were there any dead or stuck pixels, or uneven colour?"])
        self.answer_buttons(s, "Looked fine", "Problem")

    def draw_touch(self, s):
        cw, ch = W / 6, H / 4
        for c in range(6):
            for r in range(4):
                rect = pygame.Rect(c * cw + 4, r * ch + 4, cw - 8, ch - 8)
                done = (c, r) in self.info["done"]
                pygame.draw.rect(s, GOOD if done else PANEL, rect, border_radius=12)
        self.app.text(s, f"Touch every square  ·  {len(self.info['done'])} of 24", (W // 2, H // 2), 28, TEXT, "Bold", "center")
        self.app.text(s, "B: touchscreen doesn't work", (W // 2, H // 2 + 40), 18, TEXT_DIM, "SemiBold", "center")

    def draw_buttons(self, s):
        name = self.info["name"] or "no controller found"
        self.header(s, "Buttons and sticks", [f"Controller: {name}",
                    "Press every button and both triggers, and push both sticks all the way up, down, left and right."])
        items = [lbl for lbl, _b in BUTTONS] + ["LT", "RT", "left stick", "right stick"]
        done = self.info["done"] | self.info["sticks"]
        names = {lbl: b for lbl, b in BUTTONS}
        for i, lbl in enumerate(items):
            c, r = i % 7, i // 7
            rect = pygame.Rect(60 + c * 168, 230 + r * 84, 156, 68)
            ok = names.get(lbl, lbl) in done
            pygame.draw.rect(s, GOOD if ok else PANEL_HI, rect, border_radius=12)
            self.app.text(s, lbl, rect.center, 20, DARK if ok else TEXT, "Bold", "center")
        self.button(s, "Something doesn't work", (W - 60 - 340, H - 96, 340, 60), lambda: self.pass_fail(False))

    def draw_volume(self, s):
        self.header(s, "Volume buttons", ["Press Volume Up, then Volume Down."])
        for i, (key, lbl) in enumerate((("up", "Volume Up"), ("down", "Volume Down"))):
            rect = pygame.Rect(60 + i * 330, 230, 310, 90)
            ok = key in self.info["done"]
            pygame.draw.rect(s, GOOD if ok else PANEL_HI, rect, border_radius=14)
            self.app.text(s, lbl, rect.center, 26, DARK if ok else TEXT, "Bold", "center")
        self.button(s, "B  Doesn't respond", (W - 60 - 300, H - 96, 300, 60), lambda: self.pass_fail(False))

    def draw_speakers(self, s):
        side = "LEFT" if self.info.get("playing") == 0 else "RIGHT"
        lines = [f"Playing a beep on the {side} speaker.", "A / Pass if you heard it only from that side; B / Fail if not."]
        if self.info.get("no_player"):
            lines = ["Couldn't play sound (no audio player found)."]
        self.header(s, "Speakers", lines)
        self.button(s, "Play again", (60, 230, 220, 60), lambda: self.play(self.info.get("playing", 0)))
        self.answer_buttons(s, "Heard it", "Didn't")

    def draw_brightness(self, s):
        if not self.info.get("device") and time.monotonic() - self.t0 > 2:
            self.header(s, "Brightness", ["No brightness control was found on this console."])
            self.answer_buttons(s, "Continue", "Fail")
            return
        if self.phase == 0:
            self.header(s, "Brightness", ["Full brightness now. Press A to dim the screen."])
            self.answer_buttons(s, "Dim it", "Fail")
        else:
            self.header(s, "Brightness", ["Did the screen get much darker?"])
            self.answer_buttons(s, "Yes", "No")

    def draw_auto(self, s, title, waiting):
        res = self.info.get("result")
        self.header(s, title, [waiting] if not res else [])
        if res:
            col = GOOD if res[0] == "pass" else BAD
            self.app.text(s, res[0].upper(), (60, 150), 48, col, "ExtraBold")
            self.app.text(s, res[1], (60, 214), 22, TEXT, "Medium")
            for i, (k, v) in enumerate(self.info.get("rows", [])):
                self.app.text(s, k, (60, 270 + i * 40), 20, TEXT_FAINT, "SemiBold")
                self.app.text(s, v, (260, 270 + i * 40), 20, TEXT, "SemiBold")
            self.answer_buttons(s, "Continue", "Fail")

    def draw_wifi(self, s):
        self.draw_auto(s, "Wi-Fi", "Looking for Wi-Fi networks…")

    def draw_bluetooth(self, s):
        self.draw_auto(s, "Bluetooth", "Checking the Bluetooth adapter…")

    def draw_system(self, s):
        self.draw_auto(s, "Processor, memory, storage", "Reading the hardware…")

    def draw_battery(self, s):
        cap, ac, status = self.battery()
        if cap is None:
            self.header(s, "Battery and charging", ["No battery was found."])
            self.answer_buttons(s, "Continue", "Fail")
            return
        charging = status in ("Charging", "Full") or ac
        self.header(s, "Battery and charging", [f"Battery: {cap}%  ·  {status or 'unknown'}",
                    "Plug in the charger." if not charging else "Charger detected."])
        col = GOOD if charging else PANEL_HI
        pygame.draw.rect(s, col, (60, 230, 400, 80), border_radius=14)
        self.app.text(s, "Charging" if charging else "Waiting for the charger…", (260, 270), 24, DARK if charging else TEXT,
                      "Bold", "center")
        self.answer_buttons(s, "Continue", "Fail")

    def draw_summary(self, s):
        rep = getattr(self, "report", {})
        ok = rep.get("result") == "pass"
        self.app.text(s, "FACTORY TEST  ·  RESULT", (60, 40), 16, EMBER, "Bold")
        self.app.text(s, "PASSED" if ok else "FAILED", (60, 66), 48, GOOD if ok else BAD, "ExtraBold")
        self.app.text(s, f"Console {self.device_id or '(id unavailable)'}  ·  EMBER {rep.get('version', '')}", (60, 128),
                      20, TEXT_DIM, "SemiBold")
        for i, (k, title) in enumerate(TESTS):
            r, d = self.results.get(k, ("–", ""))
            y = 178 + i * 40
            self.app.text(s, title, (60, y), 20, TEXT, "SemiBold")
            self.app.text(s, r.upper(), (420, y), 20, GOOD if r == "pass" else BAD, "Bold")
            self.app.text(s, d[:70], (520, y), 18, TEXT_DIM, "Medium")
        if getattr(self, "report_path", ""):
            self.app.text(s, "Report saved: " + self.report_path, (60, H - 120), 15, TEXT_FAINT, "Medium")
        self.answer_buttons(s, "Test again", "Exit")
