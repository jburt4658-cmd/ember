"""EMBER launcher: Settings > Motion controllers.

The list shows every paired controller (and one plugged in by USB) with its
state, firmware and battery. Choosing one: Update firmware (over Bluetooth,
when there's a newer one), Test (a live view of its tilt and gestures,
mirrored on its panel), Identify (it flashes) and Forget.
"""
import json
import math
import subprocess
import time

import scaled as pygame

W, H = 1280, 720
TEXT = (240, 236, 232)
TEXT_DIM = (160, 152, 146)
TEXT_FAINT = (105, 99, 95)
EMBER = (255, 112, 40)
EMBER_HOT = (255, 170, 60)
PANEL = (34, 31, 31)
PANEL_HI = (52, 47, 46)
LATEST_FW = "0.8"            # until the update server has said (ember-motion firmware)
GESTURE_NAMES = {"tap": "Tap", "double_tap": "Double tap", "shake": "Shake", "flick_left": "Flick left",
                 "flick_right": "Flick right", "flick_up": "Flick up", "flick_down": "Flick down"}


def sudo(*cmd):
    return ["sudo", "-n", *cmd]


def older(fw, than):
    try:
        return tuple(int(x) for x in fw.split(".")) < tuple(int(x) for x in than.split("."))
    except ValueError:
        return False


def describe(c, latest):
    """The detail line for a connected controller."""
    bits = ["connected by USB" if c.get("link") == "usb" else "connected"]
    if c.get("battery") is not None:
        bits.append(f"battery {c['battery']}%")
    fw = c.get("fw") or ""
    if not fw or older(fw, latest):
        bits.append("firmware update available")
    return "  ·  ".join(bits)


class MotionUiMixin:
    def motion_status(self):
        try:
            return json.loads(subprocess.run(sudo("/usr/local/sbin/ember-motion", "status"), capture_output=True,
                                             text=True, timeout=10).stdout)
        except (OSError, ValueError, subprocess.SubprocessError):
            return {}

    def latest_motion_fw(self):
        """The newest controller firmware the update server has (asked in the
        background every half hour; the built-in guess until then)."""
        got = getattr(self, "_motion_fw", None)
        if not got or time.monotonic() - got[0] > 1800:
            self._motion_fw = (time.monotonic(), got[1] if got else {})

            def done(rc, lines):
                for ln in lines:
                    if ln.startswith("{"):
                        try:
                            info = json.loads(ln)
                        except ValueError:
                            continue
                        if info.get("version"):
                            self._motion_fw = (time.monotonic(), info)
                            if self.modal and self.modal.get("kind") == "list" and \
                                    self.modal.get("title") == "Motion controllers":
                                self.open_motion(self.modal.get("sel", 0))     # show what's new
            self.run_task(sudo("/usr/local/sbin/ember-motion", "firmware"), on_done=done)
        return self._motion_fw[1].get("version") or LATEST_FW

    # ------------------------------------------------------------ the list ----
    def open_motion(self, sel=0):
        latest = self.latest_motion_fw()
        st = self.motion_status()
        live = {c.get("address"): c for c in st.get("connected", [])}
        items = [("Find motion controllers", "__scan__", "")]
        for c in st.get("connected", []):
            if c.get("link") == "usb":
                items.append((c.get("name", "EMBER Motion"), ("ctrl", c, None), describe(c, latest)))
        for k in st.get("paired", []):
            c = live.get(k["address"])
            items.append((c.get("name") if c else (k.get("name") or "EMBER Motion"), ("ctrl", c, k),
                          describe(c, latest) if c else "not connected: turn it on"))

        def pick(v):
            if v == "__scan__":
                self.scan_motion()
            elif isinstance(v, tuple) and v[0] == "ctrl":
                self.open_motion_controller(v[1], v[2])

        lines = ["EMBER Motion Controllers: no buttons, just movement."]
        if not st.get("paired") and not st.get("connected"):
            lines.append("Turn yours on, then choose Find motion controllers.")
        elif st.get("service") == "not running":
            lines.append("The motion service isn't running: restart the console.")
        self.open_list("Motion controllers", items, pick, sel=sel, lines=lines)

    def open_motion_controller(self, live, paired):
        """One controller: what it is and what you can do with it."""
        name = (live or {}).get("name") or (paired or {}).get("name") or "EMBER Motion"
        latest = self.latest_motion_fw()
        items = []
        if live and older(live.get("fw") or "0.4", latest):
            items.append(("Update firmware", "update", f"{live.get('fw') or 'old'}  →  {latest}"))
        if live:
            items.append(("Test", "test", "Tilt, shake and flick it to see it working"))
            items.append(("Identify", "identify", "Its panel flashes"))
        if paired:
            items.append(("Forget", "forget", "It won't connect again until you pair it"))
        lines = []
        if live:
            fw = live.get("fw") or "unknown (turn it off and on again)"
            lines.append(f"Firmware {fw}" + ("  (the latest)" if live.get("fw") and not older(live["fw"], latest)
                                              else f"  ·  {latest} is available"))
        else:
            lines.append("Not connected. Turn it on: it connects by itself in a few seconds.")
        address = (live or paired or {}).get("address", "")

        def pick(v):
            if v == "update":
                self.start_motion_update(live, name, latest)
            elif v == "test":
                self.open_motion_test(live)
            elif v == "identify":
                self.identify_motion(address if live.get("link") != "usb" else "usb")
            elif v == "forget":
                self.modal = {"title": f"Forget {name}?",
                              "lines": ["It won't connect to this console again until you pair it."],
                              "options": [("Cancel", self.open_motion), ("Forget it", lambda: self.forget_motion(address))],
                              "sel": 0, "danger": 1}
        self.open_list(name, items, pick, lines=lines, on_back=self.open_motion)

    def identify_motion(self, address):
        def done(rc, lines):
            self.show_toast("Look for the flashing panel" if rc == 0 else "It isn't connected")
        self.run_task(sudo("/usr/local/sbin/ember-motion", "identify", address), on_done=done)

    # ----------------------------------------------------- firmware updates ----
    def start_motion_update(self, live, name, latest):
        back = lambda: self.open_motion()     # noqa: E731
        if live.get("link") == "usb":
            self.modal = {"title": "Update it from a PC", "options": [("OK", back)], "sel": 0, "wide": True,
                          "lines": ["Controllers plugged in by USB are updated with Arduino IDE",
                                    "(hardware/motion-controller/README.md). Over Bluetooth, the",
                                    "console can update it for you."]}
            return
        if int(live.get("proto") or 1) < 5:      # (0.8+: 0.6-0.7 have updates, but they always time out)
            self.modal = {"title": "Update it from a PC once", "options": [("OK", back)], "sel": 0, "wide": True,
                          "lines": [(f"Firmware {live['fw']} can't take updates over Bluetooth." if live.get("fw")
                                     else "The console couldn't read this controller's firmware version."),
                                    f"Flash {latest} from a PC with Arduino IDE once: after that, this",
                                    "console keeps it up to date over Bluetooth."]}
            return
        self.modal = {"kind": "fwupdate", "name": name, "latest": latest, "state": "working", "pct": 0,
                      "step": "Starting", "error": ""}
        m = self.modal

        def on_line(line):
            if line.startswith("PROGRESS "):
                parts = line.split(" ", 2)
                try:
                    m["pct"] = int(parts[1])
                except ValueError:
                    pass
                m["step"] = parts[2] if len(parts) > 2 else ""

        def on_done(rc, lines):
            if rc == 0 and "DONE" in lines:
                m.update(state="done", pct=100)
            else:
                err = next((ln[6:] for ln in lines if ln.startswith("ERROR ")), "The update stopped.")
                m.update(state="failed", error=err)
        self.run_task(sudo("/usr/local/sbin/ember-motion", "update", live["address"]), on_line, on_done)

    def motion_update_action(self, a):
        m = self.modal
        if m["state"] == "working":
            return              # (it carries on by itself; the controller keeps its old firmware if it stops)
        if a in ("a", "b", "start"):
            self.open_motion()

    def draw_motion_update(self, s, m):
        r = self.modal_frame(s, 760, 380, f"Updating {m['name']}", outside=None if m["state"] == "working" else "b")
        x, y = r.left + 36, r.top + 90
        if m["state"] == "working":
            self.text(s, f"Firmware {m['latest']}", (x, y), 28, TEXT, "Bold")
            self.text(s, "Keep it close to the console and switched on.", (x, y + 44), 18, TEXT_DIM, "Medium")
            self.text(s, "Its panel shows the progress too.", (x, y + 70), 18, TEXT_DIM, "Medium")
            bar = pygame.Rect(x, y + 124, r.width - 72, 12)
            pygame.draw.rect(s, PANEL_HI, bar, border_radius=6)
            fill = bar.copy()
            fill.width = max(12, int(bar.width * m["pct"] / 100))
            pygame.draw.rect(s, EMBER, fill, border_radius=6)
            self.text(s, f"{m['step']}  ·  {m['pct']}%", (x, y + 150), 18, TEXT_DIM, "SemiBold")
        elif m["state"] == "done":
            self.text(s, "Updated", (x, y), 28, TEXT, "Bold")
            self.text(s, f"It's restarting with firmware {m['latest']} and reconnects by itself.", (x, y + 44), 18,
                      TEXT_DIM, "Medium")
        else:
            self.text(s, "Update didn't finish", (x, y), 28, TEXT, "Bold")
            for i, ln in enumerate(self.wrap_lines(m["error"][:1].upper() + m["error"][1:] + ".", 18, r.width - 80, 3)):
                self.text(s, ln, (x, y + 46 + i * 26), 18, TEXT_DIM, "Medium")
            self.text(s, "It still has its old firmware and works as before.", (x, y + 140), 18, TEXT_FAINT, "Medium")
        if m["state"] != "working":
            b = pygame.Rect(x - 6, r.bottom - 86, r.width - 60, 50)
            self.hit(b)
            pygame.draw.rect(s, EMBER, b, border_radius=12)
            self.text(s, "OK", (b.left + 20, b.centery), 20, (25, 20, 18), "Bold", "midleft")

    # ------------------------------------------------------------- pairing ----
    def scan_motion(self):
        self.modal = {"title": "Looking for motion controllers…",
                      "lines": ["Turn the controller on and bring it close to the console."],
                      "options": [("Cancel", self.open_motion)], "sel": 0}

        def done(rc, lines):
            if not (self.modal and self.modal.get("title", "").startswith("Looking for motion")):
                return      # cancelled
            found = []
            for ln in lines:
                if ln.strip().startswith("["):
                    try:
                        found = json.loads(ln)
                    except ValueError:
                        pass
            new = [f for f in found if not f.get("paired")]
            if not new:
                self.modal = {"title": "No motion controllers found",
                              "lines": ["Make sure it's on (its panel shows the EMBER flame and a", "code like 3F2A) and close by."],
                              "options": [("Try again", self.scan_motion), ("Back", self.open_motion)], "sel": 0}
                return
            items = [(f.get("name", "EMBER Motion"), (f["address"], f.get("name", "")),
                      ("strong signal" if (f.get("rssi") or -100) > -65 else "weak signal")
                      + ("  ·  the code on its panel" if f.get("name", "").count(" ") >= 2 else "")) for f in new]
            self.open_list("Pair which controller?", items, lambda v: self.pair_motion(*v), on_back=self.open_motion,
                           lines=["Each controller shows its code (the end of its name) while it waits."])
        self.run_task(sudo("/usr/local/sbin/ember-motion", "scan", "8"), on_done=done)

    def pair_motion(self, address, name):
        def done(rc, lines):
            if any(ln.startswith("PAIRED") for ln in lines):
                self.show_toast("Paired: its panel shows a green tick when it connects")
            else:
                self.show_toast("Couldn't pair it")
            self.open_motion()
        self.run_task(sudo("/usr/local/sbin/ember-motion", "pair", address, name or "EMBER Motion"), on_done=done)

    def forget_motion(self, address):
        self.run_task(sudo("/usr/local/sbin/ember-motion", "forget", address), on_done=lambda rc, l: self.open_motion())
        self.modal = None

    # ---------------------------------------------------------------- test ----
    def open_motion_test(self, live):
        link = getattr(self, "matrix", None)
        slot = link.slot_of(live.get("address")) if link else None
        self.modal = {"kind": "motiontest", "name": live.get("name", "EMBER Motion"), "address": live.get("address"),
                      "slot": slot, "ball": [0.5, 0.5], "vel": [0.0, 0.0], "t": time.monotonic(), "sent": 0.0,
                      "since": time.monotonic()}

    def motion_test_action(self, a):
        if a in ("b", "start", "a"):
            self.matrix_key = None        # the panel: back to what the dashboard shows
            self.open_motion()

    def motion_test_tick(self):
        """Move the ball, and mirror it on the controller's panel (20 a second)."""
        m = self.modal
        link = getattr(self, "matrix", None)
        if link and m["slot"] not in link.ctrls:
            m["slot"] = link.slot_of(m["address"])
        a = link.accel.get(m["slot"]) if link and m["slot"] is not None else None
        now = time.monotonic()
        dt = min(0.05, now - m["t"])
        m["t"] = now
        if a:
            tx = max(-1.0, min(1.0, math.atan2(a[0], a[2]) / (math.pi / 2)))
            ty = max(-1.0, min(1.0, math.atan2(a[1], a[2]) / (math.pi / 2)))
            m["tilt"] = (tx, ty)
            for i, t in enumerate((tx, -ty)):
                m["vel"][i] = (m["vel"][i] + t * 2.2 * dt) * (1 - 1.5 * dt)
                m["ball"][i] += m["vel"][i] * dt
                if not 0.04 <= m["ball"][i] <= 0.96:
                    m["ball"][i] = min(0.96, max(0.04, m["ball"][i]))
                    m["vel"][i] *= -0.5
        if link and m["slot"] is not None and now - m["sent"] > 0.05:
            m["sent"] = now
            g = self.latest_gesture(m)
            bg = "02060408"                                  # (dark; a gesture flashes it)
            if g and now - g[0] < 0.3:
                bg = {"shake": "02501008", "tap": "02303030", "double_tap": "02083010"}.get(g[1], "02081840")
            bx, by = int(m["ball"][0] * 31), int(m["ball"][1] * 31)
            link.send([bg, "07%02x%02x0303ff7028" % (max(0, bx - 1), max(0, by - 1)), "06"], slot=m["slot"])
        return True

    def latest_gesture(self, m):
        link = getattr(self, "matrix", None)
        if not link:
            return None
        mine = [(t, g) for t, c, g in link.gestures if c == m["slot"] and t >= m["since"]]
        return mine[-1] if mine else None

    def draw_motion_test(self, s, m):
        r = self.modal_frame(s, 900, 560, m["name"], outside="b")
        x0, y0 = r.left + 40, r.top + 84
        link = getattr(self, "matrix", None)
        connected = link is not None and m["slot"] in link.ctrls
        # Left: a square "panel" with the ball.
        box = pygame.Rect(x0, y0, 360, 360)
        pygame.draw.rect(s, (14, 12, 14), box, border_radius=18)
        pygame.draw.rect(s, PANEL_HI, box, 2, border_radius=18)
        if connected:
            bx = box.left + 20 + m["ball"][0] * (box.width - 40)
            by = box.top + 20 + m["ball"][1] * (box.height - 40)
            pygame.draw.circle(s, EMBER, (int(bx), int(by)), 18)
            pygame.draw.circle(s, EMBER_HOT, (int(bx), int(by)), 9)
        else:
            self.text(s, "Not connected", box.center, 22, TEXT_DIM, "SemiBold", "center")
        # Right: tilt bars and gestures.
        x = box.right + 40
        self.text(s, "Tilt it to roll the ball", (x, y0), 22, TEXT, "Bold")
        self.text(s, "(on its panel too)", (x, y0 + 32), 17, TEXT_DIM, "Medium")
        tx, ty = m.get("tilt", (0.0, 0.0))
        for i, (label, v) in enumerate((("Left / right", tx), ("Back / forward", ty))):
            yy = y0 + 84 + i * 62
            self.text(s, label, (x, yy), 17, TEXT_DIM, "SemiBold")
            bar = pygame.Rect(x, yy + 28, 400, 10)
            pygame.draw.rect(s, PANEL_HI, bar, border_radius=5)
            mid = bar.centerx
            end = mid + int(v * bar.width / 2)
            pygame.draw.rect(s, EMBER, (min(mid, end), bar.top, max(3, abs(end - mid)), bar.height), border_radius=5)
            pygame.draw.line(s, TEXT_FAINT, (mid, bar.top - 4), (mid, bar.bottom + 4), 2)
        self.text(s, "Shake, flick or tap it", (x, y0 + 228), 22, TEXT, "Bold")
        g = self.latest_gesture(m)
        if g:
            age = time.monotonic() - g[0]
            col = EMBER_HOT if age < 0.6 else TEXT_DIM
            self.text(s, GESTURE_NAMES.get(g[1], g[1]), (x, y0 + 266), 40, col, "ExtraBold")
        else:
            self.text(s, "Nothing yet", (x, y0 + 270), 22, TEXT_FAINT, "SemiBold")
        self.text(s, "B  Back", (r.left + 40, r.bottom - 40), 17, TEXT_FAINT, "SemiBold")
