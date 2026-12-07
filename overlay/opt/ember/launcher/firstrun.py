"""EMBER launcher: first-run setup and the controller pairing screen.

First boot after installing: Welcome -> (controller) -> age, country, time
zone, Wi-Fi (oobe.py) -> system download. The controller step (animated guide,
automatic Bluetooth pairing of the strongest Xbox Wireless Controller) only
appears if the handheld's built-in controls ("EMBER USB Intergrated
Controller") aren't found. Settings > Controllers opens the same screen.

The animation frames are pre-rendered (tools/render-controller.py) into
assets/controller/: power_NNN.png and pair_NNN.png plus anim.json, which says
where the Xbox button and the pair button are in each frame.
"""
import json
import math
import os
import re
import time

import scaled as pygame  # 1280x720 layout, drawn at the real resolution

W, H = 1280, 720
TEXT = (240, 236, 232)
TEXT_DIM = (160, 152, 146)
TEXT_FAINT = (105, 99, 95)
EMBER = (255, 112, 40)
EMBER_HOT = (255, 170, 60)
GOOD = (96, 214, 120)
PANEL_HI = (52, 47, 46)
DARK_TEXT = (25, 20, 18)
ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "controller")
STEP_SECONDS = 4.0          # each instruction (and its clip) shows this long


# The EMBER handheld's own controls: a USB gamepad with this name. ("Intergrated"
# is how the hardware spells it; the usual spelling is accepted too.)
BUILTIN_CONTROLLER = re.compile(r"EMBER USB Int(?:er|e)grated Controller", re.I)


def builtin_controller_present():
    """Are the handheld's built-in controls connected?"""
    names = []
    try:
        names += re.findall(r'^N: Name="(.*)"$', open("/proc/bus/input/devices").read(), re.M)
    except OSError:
        pass
    try:
        for i in range(pygame.joystick.get_count()):
            names.append(pygame.joystick.Joystick(i).get_name())
    except pygame.error:
        pass
    return any(BUILTIN_CONTROLLER.search(n or "") for n in names)


def setup_done_path():
    return os.path.join(os.path.expanduser("~"), ".local/share/ember/setup-done")


class ControllerAnim:
    """Plays the two pre-rendered clips, loading frames from disk as needed
    (keeps memory low on small PCs)."""

    def __init__(self):
        self.ok = False
        self.cache = {}
        try:
            self.meta = json.load(open(os.path.join(ASSETS, "anim.json")))
            self.ok = True
        except (OSError, ValueError):
            self.meta = {"size": [560, 360], "frames": 1, "fps": 16, "clips": {}}

    def frame(self, clip, t):
        n = self.meta["frames"]
        i = int(t * self.meta["fps"]) % n
        key = (clip, i)
        if key not in self.cache:
            if len(self.cache) > 6:
                self.cache.clear()
            try:
                img = pygame.image.load(os.path.join(ASSETS, f"{clip}_{i:03d}.png"))
                try:
                    img = img.convert_alpha()   # only possible with a classic display surface
                except pygame.error:
                    pass
                self.cache[key] = img
            except (pygame.error, FileNotFoundError):
                self.cache[key] = None
        pos = self.meta["clips"].get(clip, [{}] * n)[i] if self.meta["clips"].get(clip) else {}
        return self.cache[key], pos


class FirstRunMixin:
    # --------------------------------------------------------------- state ----
    def setup_needed(self):
        return not os.path.exists(setup_done_path())

    def mark_setup_done(self):
        p = setup_done_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w").write(time.strftime("%Y-%m-%d %H:%M\n"))

    def start_first_run(self, then):
        """then(): what to do after the controller step (e.g. the required update)."""
        self.pairing = None
        self.setup = {"title": "", "sub": "", "pct": None, "firstrun": "welcome", "t0": time.monotonic()}
        self.firstrun_then = then
        self.modal = None

    # ------------------------------------------------------------- pairing ----
    def open_pairing(self, first_run=False):
        """The pairing screen (used by first run and by Settings > Controllers)."""
        self.pairing = {"state": "searching", "detail": "Looking for controllers…", "t0": time.monotonic(),
                        "first_run": first_run, "name": "", "done_at": None, "task": None,
                        "anim": getattr(self, "controller_anim", None) or ControllerAnim()}
        self.controller_anim = self.pairing["anim"]
        self.modal = {"kind": "pairing"}
        self.run_pairing()

    def run_pairing(self):
        p = self.pairing

        def on_line(line):
            if line.startswith("STATUS "):
                parts = line.split(" ", 2)
                p["state"] = parts[1]
                p["detail"] = {"searching": "Looking for controllers…", "pairing": "Pairing…",
                               "connecting": "Connecting…"}.get(parts[1], parts[2] if len(parts) > 2 else "")
                if parts[1] == "found" and len(parts) > 2:
                    p["detail"] = "Found " + parts[2]
            elif line.startswith("DONE"):
                p["state"] = "connected"
                p["name"] = line[5:].strip() or "Controller"
                p["detail"] = f"{p['name']} connected"
                p["done_at"] = time.monotonic()
                self.input.refresh()

        def on_done(rc, lines):
            p["task"] = None
            if p["state"] == "connected" or self.modal is None or self.modal.get("kind") != "pairing":
                return
            err = next((l[6:] for l in reversed(lines) if l.startswith("ERROR ")), "")
            if "No Bluetooth" in err:
                # Keep trying quietly (the adapter can appear late); say why for now.
                p["state"] = "nobt"
                p["detail"] = err.replace("No Bluetooth:", "").strip() or "No Bluetooth found"
                p["retry_at"] = time.monotonic() + 8
                return
            p["state"] = "retry"
            p["detail"] = "Still looking: make sure the Xbox button is flashing quickly"
            p["retry_at"] = time.monotonic() + 2

        from system import sudo
        p["task"] = self.run_task(sudo("/usr/local/sbin/ember-bt", "pair", "45"), on_line, on_done)

    def close_pairing(self, finished):
        p = getattr(self, "pairing", None)
        if p and p.get("task"):
            p["task"].stop()
        first = p and p.get("first_run")
        self.pairing = None
        self.modal = None
        if first:
            self.setup = None
            self.start_oobe(then=self.finish_controller_step)   # then age, country, time zone, Wi-Fi

    def finish_controller_step(self):
        then = getattr(self, "firstrun_then", None)
        self.firstrun_then = None
        if self.setup and self.setup.get("firstrun"):
            self.setup = None
        self.mark_setup_done()
        if then:
            then()
        else:
            self.build()

    def pairing_tick(self):
        p = getattr(self, "pairing", None)
        if not p:
            return False
        now = time.monotonic()
        if p["state"] in ("retry", "nobt") and now > p.get("retry_at", 0) and not p.get("task"):
            if p["state"] == "retry":
                p["state"], p["detail"] = "searching", "Looking for controllers…"
            self.run_pairing()
        if p["state"] == "connected" and p["done_at"] and now - p["done_at"] > 2.2:
            self.close_pairing(True)
            return True
        if p.get("first_run") and now - p.get("builtin_checked", 0) > 1.0:
            # The built-in controls showed up late (slow USB start): no pairing needed.
            p["builtin_checked"] = now
            if builtin_controller_present():
                self.close_pairing(True)
                return True
        if p["state"] == "nobt" and self.input.pad_count and not p.get("task"):
            p["state"], p["detail"] = "connected", "Controller connected"
            p["done_at"] = now
        return True   # animating

    def pairing_action(self, a):
        p = self.pairing
        if a in ("a", "start", "b"):
            # Skip (keyboard Enter/Esc, or a wired controller's A/B/Start).
            self.close_pairing(False)

    # -------------------------------------------------------------- drawing ----
    def draw_welcome(self, s):
        t = time.monotonic() - self.setup["t0"]
        fade = min(1.0, t / 0.8)
        self.draw_logo(s, (W // 2 - 80, 250), 40)
        title = self.fonts.render("Welcome to EMBER", 56, TEXT, "ExtraBold")
        title.set_alpha(int(255 * fade))
        s.blit(title, title.get_rect(midtop=(W // 2, 330)))
        sub = self.fonts.render("Let's get you set up.", 24, TEXT_DIM, "Medium")
        sub.set_alpha(int(255 * min(1.0, max(0.0, (t - 0.6) / 0.8))))
        s.blit(sub, sub.get_rect(midtop=(W // 2, 410)))
        self.hit((0, 0, W, H))   # tap: skip the animation
        if t > 3.2:
            if builtin_controller_present():
                self.start_oobe(then=self.finish_controller_step)   # age, country, time zone, Wi-Fi
            else:
                # No built-in controls found: set up a Bluetooth controller first.
                self.setup["firstrun"] = "controller"
                self.open_pairing(first_run=True)

    def draw_pairing(self, s):
        p = self.pairing
        anim = p["anim"]
        t = time.monotonic() - p["t0"]
        step = int(t // STEP_SECONDS) % 2          # 0: turn on, 1: pair
        clip = ("power", "pair")[step]
        # Backdrop (full screen: this is a setup step, not a pop-up).
        s.blit(self.bg, (0, 0))
        self.text(s, "Connect your controller", (60, 56), 40, TEXT, "ExtraBold")
        self.text(s, "Xbox Wireless Controller", (62, 108), 20, TEXT_DIM, "SemiBold")

        # Animation, with a pulsing ring on the button to press.
        box = pygame.Rect(40, 150, 700, 450)
        img, pos = anim.frame(clip, t) if anim.ok else (None, {})
        if img:
            scale = min(box.width / img.get_width(), box.height / img.get_height())
            iw, ih = int(img.get_width() * scale), int(img.get_height() * scale)
            frame = pygame.transform.smoothscale(img, (iw, ih))
            fx, fy = box.centerx - iw // 2, box.centery - ih // 2
            s.blit(frame, (fx, fy))
            target = pos.get("xbox" if step == 0 else "pair")
            if target and p["state"] not in ("connected",):
                cx, cy = fx + target[0] * scale, fy + target[1] * scale
                k = (t * 1.6) % 1.0
                ring = pygame.Surface((160, 160), pygame.SRCALPHA)
                pygame.draw.circle(ring, (*EMBER_HOT, int(220 * (1 - k))), (80, 80), int(16 + 46 * k), 4)
                pygame.draw.circle(ring, (*EMBER, 255), (80, 80), 15, 3)
                s.blit(ring, (cx - 80, cy - 80))
        else:
            self.text(s, "(controller animation missing)", box.center, 18, TEXT_FAINT, "Medium", "center")

        # Steps.
        x, y = 780, 200
        steps = [("Turn it on", "Press the Xbox button. It lights up."),
                 ("Put it in pairing mode", "Hold the pair button on the top until the Xbox button flashes quickly.")]
        for i, (head, body) in enumerate(steps):
            active = i == step and p["state"] != "connected"
            badge = pygame.Rect(x, y + 2, 40, 40)
            pygame.draw.rect(s, EMBER if active else PANEL_HI, badge, border_radius=20)
            self.text(s, str(i + 1), badge.center, 20, DARK_TEXT if active else TEXT, "Bold", "center")
            self.text(s, head, (x + 58, y), 26, TEXT if active else TEXT_DIM, "Bold")
            for j, ln in enumerate(self.wrap_lines(body, 18, 400, 3)):
                self.text(s, ln, (x + 58, y + 38 + j * 26), 18, TEXT_DIM if active else TEXT_FAINT, "Medium")
            y += 150

        # Status.
        st = p["state"]
        pill = pygame.Rect(x, 520, 440, 56)
        col = GOOD if st == "connected" else (PANEL_HI if st in ("searching", "retry", "found", "nobt") else EMBER)
        pygame.draw.rect(s, col, pill, border_radius=28)
        if st == "connected":
            pygame.draw.lines(s, DARK_TEXT, False, [(pill.left + 24, pill.centery), (pill.left + 33, pill.centery + 9),
                                                    (pill.left + 50, pill.centery - 10)], 5)
        else:
            for i in range(3):
                a = 0.3 + 0.7 * (0.5 + 0.5 * math.sin(t * 5 - i * 0.9))
                pygame.draw.circle(s, tuple(int(c * a) for c in EMBER_HOT), (pill.left + 24 + i * 14, pill.centery), 5)
        self.text(s, p["detail"][:40] + ("…" if len(p["detail"]) > 40 else ""), (pill.left + 72, pill.centery), 19,
                  DARK_TEXT if st == "connected" else TEXT, "SemiBold", "midleft")
        if st == "nobt":
            lines = self.wrap_lines(p["detail"], 17, 440, 3) + ["", "A controller plugged in with a USB cable works too."]
            for j, ln in enumerate(lines):
                self.text(s, ln, (pill.left, pill.bottom + 14 + j * 24), 17, TEXT_DIM, "Medium")

        hint = "Enter / A: skip" if st != "connected" else ""
        if p.get("first_run") and st != "connected":
            hint = "No Xbox controller? Press Enter on a keyboard, or A on a wired controller, to skip."
        elif st != "connected":
            hint = "B: close"
        self.text(s, hint, (60, H - 46), 17, TEXT_FAINT, "SemiBold")
        if st != "connected":
            # Touch: a Skip / Close button.
            b = pygame.Rect(W - 60 - 150, H - 74, 150, 48)
            pygame.draw.rect(s, PANEL_HI, b, border_radius=24)
            self.text(s, "Skip" if p.get("first_run") else "Close", b.center, 18, TEXT, "Bold", "center")
            self.hit(b, None, "b")
