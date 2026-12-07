"""EMBER launcher: install, network and update screens.

Mixed into the App class in ember.py. Long jobs (installing, downloading
updates, Wi-Fi scans) run in background threads so the screen keeps animating.
"""
import json
import os
import queue
import subprocess
import threading
import time

import scaled as pygame  # 1280x720 layout, drawn at the real resolution

W, H = 1280, 720
TEXT = (240, 236, 232)
TEXT_DIM = (160, 152, 146)
TEXT_FAINT = (105, 99, 95)
EMBER = (255, 112, 40)
EMBER_HOT = (255, 170, 60)
PANEL = (38, 35, 35)
PANEL_HI = (52, 47, 46)
DANGER = (226, 74, 58)
DARK_TEXT = (25, 20, 18)

UP, DOWN, LEFT, RIGHT, A, B, X, Y, LB, RB, START = (
    "up", "down", "left", "right", "a", "b", "x", "y", "lb", "rb", "start")


def sudo(*args):
    return ["sudo", "-n", *args]


def human_size(n):
    gb = n / 1e9
    return f"{gb:.0f} GB" if gb >= 10 else f"{gb:.1f} GB"


def download_size(n):
    """A download's size for people: MB, or KB for a small file update."""
    if n >= 1048576:
        return f"{n // 1048576} MB"
    return f"{max(1, n // 1024)} KB"


def restarts_dashboard(lines):
    """A file update that only changed the dashboard: restarting it is enough."""
    return "RESTART dashboard" in lines


def is_installed():
    forced = os.environ.get("EMBER_FORCE_MODE")
    if forced:
        return forced == "installed"
    try:
        return "ember.installed=1" in open("/proc/cmdline").read().split()
    except OSError:
        return False


class Task:
    """Runs a command in a thread; output lines are handed to the UI thread."""

    def __init__(self, cmd, on_line=None, on_done=None, stdin_text=None):
        self.cmd, self.on_line, self.on_done = cmd, on_line, on_done
        self.lines, self.q, self.rc = [], queue.Queue(), None
        self.stdin_text = stdin_text
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        p = getattr(self, "proc", None)
        if p and p.poll() is None:
            p.terminate()

    def _run(self):
        try:
            p = self.proc = subprocess.Popen(self.cmd, stdin=subprocess.PIPE if self.stdin_text is not None else subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
            if self.stdin_text is not None:
                p.stdin.write(self.stdin_text + "\n")
                p.stdin.close()
            for line in p.stdout:
                self.q.put(("line", line.rstrip("\n")))
            self.q.put(("done", p.wait()))
        except OSError as e:
            self.q.put(("line", f"ERROR {e}"))
            self.q.put(("done", 127))

    def poll(self):
        """Deliver queued output; returns True when the task has finished."""
        while True:
            try:
                kind, val = self.q.get_nowait()
            except queue.Empty:
                return False
            if kind == "line":
                self.lines.append(val)
                if self.on_line:
                    self.on_line(val)
            else:
                self.rc = val
                if self.on_done:
                    self.on_done(val, self.lines)
                return True


def parse_progress(line, state):
    """"PROGRESS 42 msg" sets the bar and message; "PROGRESS - msg" only the message."""
    parts = line.split(" ", 2)
    if len(parts) > 1 and parts[1].isdigit():
        state["pct"] = int(parts[1])
    if len(parts) > 2:
        state["step"] = parts[2]


def last_json(lines):
    for line in reversed(lines):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                pass
    return {}


def error_of(lines, default="Something went wrong"):
    for line in reversed(lines):
        if line.startswith("ERROR "):
            return line[6:]
    return default


KEY_ROWS = {
    "lower": ["1234567890", "qwertyuiop", "asdfghjkl'", "zxcvbnm,.-"],
    "upper": ["1234567890", "QWERTYUIOP", "ASDFGHJKL\"", "ZXCVBNM;:_"],
    "symbols": ["!@#$%^&*()", "-_=+[]{}\\|", ";:'\",.<>/?", "`~€£¥§°±×÷"],
}
KEY_SPECIAL = ["Shift", "#+=", "Space", "Delete", "Done"]


class SystemMixin:
    # ------------------------------------------------------------ setup ----
    def system_init(self):
        self.tasks = []
        self.installed = is_installed()
        self.setup = None
        self.update_state = None     # result of the last update check
        self.update_available = False
        if not self.installed:
            self.start_setup()
        else:
            self.run_task(sudo("/usr/local/sbin/ember-update", "mark-good"))
            self.run_task(sudo("/usr/local/sbin/ember-update", "status"), on_done=self._after_status)
            self.auto_check_at = time.monotonic() + 45  # quiet update check once the network is up

    def run_task(self, cmd, on_line=None, on_done=None, stdin_text=None):
        t = Task(cmd, on_line, on_done, stdin_text)
        self.tasks.append(t)
        return t

    def poll_tasks(self):
        if not hasattr(self, "tasks"):
            return False
        busy = False
        for t in list(self.tasks):
            seen = len(t.lines)
            if t.poll():
                self.tasks.remove(t)
                self.dirty = True
            else:
                busy = True
            if len(t.lines) != seen:
                self.dirty = True  # new progress to show
        if getattr(self, "restart_at", None) and time.monotonic() > self.restart_at:
            self.restart_dashboard()
        if getattr(self, "retry_at", None) and time.monotonic() > self.retry_at:
            self.retry_at = None
            if self.setup and self.setup.get("required") and not self.modal:
                self.required_download()
        if self.installed and getattr(self, "auto_check_at", None) and time.monotonic() > self.auto_check_at:
            self.auto_check_at = time.monotonic() + 6 * 3600
            self.run_task(sudo("/usr/local/sbin/ember-update", "check"), on_done=self._after_auto_check)
        return busy

    def _after_status(self, rc, lines):
        st = last_json(lines)
        pending = os.path.join(os.path.expanduser("~"), ".local/share/ember/firstrun-pending")
        if st.get("edition") != "base" and os.path.exists(pending):
            os.remove(pending)
            self.start_first_run(then=None)
            return
        if st.get("edition") == "base":
            if self.setup_needed():
                self.start_first_run(then=self.start_required_update)
            else:
                self.start_required_update()
            return
        if self.profile_needed() and not self.setup and not self.setup_needed():
            self.start_oobe(then=None)     # set up before the age/country questions existed
            return
        if st.get("rolledback"):
            self.modal = {"title": "Update didn't start",
                          "lines": ["The last update didn't start properly, so EMBER went back to",
                                    f"the version that worked (EMBER {st.get('version', '')}). Your games and saves are safe."],
                          "options": [("OK", None)], "sel": 0, "wide": True}
            self.run_task(sudo("/usr/local/sbin/ember-update", "ack"))

    def _after_auto_check(self, rc, lines):
        res = last_json(lines)
        if res.get("required") and not self.setup:
            self.start_required_update()
            return
        if res.get("available"):
            self.update_state = res
            if not self.update_available:
                self.update_available = True
                self.build()
                self.show_toast(f"Update available: EMBER {res.get('new_version', '')}")

    # --------------------------------------------------- required update ----
    def start_required_update(self):
        """Blocks the dashboard until the update is installed (base system, or
        an update the server marked as required)."""
        self.setup = {"title": "One more step", "required": True, "pct": None,
                      "sub": "Checking for the latest EMBER…"}
        self.modal = None

        def checked(rc, lines):
            res = last_json(lines)
            if res.get("available"):
                self.setup.update(sub=f"Downloading EMBER {res.get('new_version', '')}  ({download_size(res.get('size', 0))})")
                self.required_download()
            elif res.get("error"):
                offline = any(k in res["error"] for k in ("urlopen", "resolution", "Name or service", "unreachable", "timed out", "Network"))
                why = "EMBER needs the internet to download the rest of the system." if offline else res["error"][:90]
                self.setup.update(title="Connect to the internet", sub=why)
                self.modal = {"title": "Connect to the internet" if offline else "Can't reach the update server",
                              "lines": [why, "", "Plug in a network cable, or choose a Wi-Fi network."],
                              "options": [("Choose Wi-Fi network", self.open_network),
                                          ("Try again", self.start_required_update),
                                          ("Power off", lambda: self.power("poweroff"))],
                              "sel": 1, "wide": True, "locked": True}
            else:
                self.setup = None   # nothing required after all
                self.build()

        self.run_task(sudo("/usr/local/sbin/ember-update", "check"), on_done=checked)

    def required_download(self):
        if any("ember-update" in " ".join(t.cmd) and "apply" in t.cmd for t in self.tasks):
            return  # already downloading
        self.setup.update(pct=self.setup.get("pct") or 0, step="Starting")

        def on_line(line):
            if line.startswith("PROGRESS "):
                parse_progress(line, self.setup)

        def on_done(rc, lines):
            if rc == 0 and "DONE" in lines:
                self.setup.update(title="Ready", sub="Restarting into EMBER…", pct=100, step="Done")
                self.draw()
                self.present()
                time.sleep(2)
                if restarts_dashboard(lines):
                    self.restart_dashboard()
                self.power("reboot")
            else:
                err = error_of(lines, "The download stopped.")
                tries = self.setup.get("auto_tries", 0)
                if tries < 5 and "already" not in err and "space" not in err:
                    # Downloads resume, so just carry on after a short pause.
                    self.setup.update(auto_tries=tries + 1, step=f"Connection problem, trying again (attempt {tries + 2} of 6)")
                    self.retry_at = time.monotonic() + 10
                    return
                self.setup.update(title="Download failed", sub=err[:90], pct=None, auto_tries=0)
                self.modal = {"title": "Download failed",
                              "lines": self.wrap_lines(err, 18, 560, 3) + ["", "Downloaded parts are kept: trying again carries on."],
                              "options": [("Try again", self.start_required_update),
                                          ("Choose Wi-Fi network", self.open_network)],
                              "sel": 0, "locked": True, "wide": True}

        self.run_task(sudo("/usr/local/sbin/ember-update", "apply"), on_line, on_done)

    def start_setup(self):
        self.setup = {"title": "Getting ready", "sub": "Looking at this PC's drives…", "pct": None, "plan": None}
        self.modal = None
        self.run_task(sudo("/usr/local/sbin/ember-install", "--plan"), on_done=self._after_plan)

    def _drive_name(self, plan):
        return f"{plan.get('model') or 'Drive'} ({human_size(plan.get('size', 0))})"

    def _after_plan(self, rc, lines):
        plan = last_json(lines)
        self.setup["plan"] = plan
        mode = plan.get("mode")
        if mode in ("whole", "alongside"):
            self.begin_install(plan["disk"], mode)
        elif mode == "needs-wipe":
            self.ask_wipe(plan)
        elif mode == "installed":
            self.setup.update(title="EMBER is already installed",
                              sub="Remove the USB stick and restart to start EMBER.")
            self.modal = {"title": "EMBER is installed", "lines": ["Remove the USB stick, then restart.", "",
                          "If EMBER won't start or update, Repair puts a fresh copy of the system",
                          "on this PC. Your games, saves and settings are kept."],
                          "options": [("Restart", lambda: self.power("reboot")),
                                      ("Repair EMBER", lambda: self.confirm_repair(plan)),
                                      ("Power off", lambda: self.power("poweroff"))], "sel": 0, "locked": True, "wide": True}
        else:
            why = {"none": "No internal drive was found to install EMBER on.",
                   "too-small": "The drive is too small: EMBER needs at least 8 GB."}.get(mode, error_of(lines, "Couldn't read the drives: " + " ".join(l for l in lines if l.strip())[-160:]))
            self.setup.update(title="Can't install", sub=why)
            self.modal = {"title": "Can't install EMBER", "lines": self.wrap_lines(why, 18, 560, 5),
                          "options": [("Try again", self.start_setup),
                                      ("Power off", lambda: self.power("poweroff"))], "sel": 0, "locked": True}

    def confirm_repair(self, plan):
        self.modal = {"title": "Repair EMBER?",
                      "lines": ["The EMBER system on this PC is replaced with the one on this USB stick.",
                                "Games, saves and settings are kept. Other systems on the drive aren't touched."],
                      "options": [("Cancel", lambda: self._after_plan(0, [json.dumps(plan)])),
                                  ("Repair", lambda: self.begin_install(plan.get("disk", ""), "repair"))],
                      "sel": 0, "wide": True, "locked": True}

    def ask_wipe(self, plan):
        os_name = plan.get("os") or "another system"
        free_gb = plan.get("free", 0) / 1e9
        self.setup.update(title="Not enough free space", sub=self._drive_name(plan))
        self.modal = {
            "title": "Not enough free space",
            "lines": [f"{self._drive_name(plan)} has {os_name} on it and only {free_gb:.1f} GB of",
                      "unpartitioned space. EMBER needs 5 GB next to it.",
                      "",
                      "You can erase the whole drive and give it to EMBER.",
                      "To keep it instead, shrink a partition by 5 GB in that system (in Windows:",
                      "Disk Management, right-click C:, Shrink Volume), then start this USB again."],
            "options": [("Erase drive and install EMBER", lambda: self.confirm_wipe(plan)),
                        ("Power off", lambda: self.power("poweroff"))],
            "sel": 1, "wide": True, "locked": True,
        }

    def confirm_wipe(self, plan):
        os_name = plan.get("os") or "everything"
        self.modal = {
            "title": "Erase this drive?",
            "lines": [f"Everything on {self._drive_name(plan)} will be deleted,",
                      f"including {os_name} and all files on it. This can't be undone."],
            "options": [("Cancel", lambda: self.ask_wipe(plan)),
                        ("Erase everything", lambda: self.begin_install(plan["disk"], "wipe"))],
            "sel": 0, "wide": True, "locked": True, "danger": 1,
        }

    def begin_install(self, disk, mode):
        plan = self.setup.get("plan") or {}
        where = {"repair": "Putting a fresh copy of EMBER on this PC",
                 "whole": f"on {self._drive_name(plan)}",
                 "wipe": f"on {self._drive_name(plan)}",
                 "alongside": f"next to {plan.get('os') or 'the existing system'} on {self._drive_name(plan)}"}[mode]
        self.modal = None
        self.setup.update(title="Repairing EMBER" if mode == "repair" else "Installing EMBER",
                          sub=where if mode == "repair" else f"Installing {where}", pct=0, step="Starting")

        def on_line(line):
            if line.startswith("PROGRESS "):
                parse_progress(line, self.setup)

        def on_done(rc, lines):
            if rc == 0 and "DONE" in lines:
                self.setup.update(title="EMBER is installed", sub="Remove the USB stick, then restart.", pct=100, step="Done")
                self.modal = {"title": "All done!", "lines": ["Remove the USB stick, then press A to restart."],
                              "options": [("Restart", lambda: self.power("reboot"))], "sel": 0, "locked": True}
            else:
                err = error_of(lines, "The install stopped unexpectedly.")
                self.setup.update(title="Install failed", sub=err, pct=None)
                self.modal = {"title": "Install failed", "lines": [err[:90]],
                              "options": [("Try again", self.start_setup),
                                          ("Power off", lambda: self.power("poweroff"))], "sel": 0, "locked": True}

        self.run_task(sudo("/usr/local/sbin/ember-install", "--install", disk, mode), on_line, on_done)

    # -------------------------------------------------------- developer mode ----
    def open_devmode(self):
        if self.is_child():
            self.modal = {"title": "Developer mode", "lines": ["Developer mode isn't available on this console."],
                          "options": [("OK", None)], "sel": 0}
            return
        active = subprocess.run(["systemctl", "is-active", "ember-portal"], capture_output=True,
                                text=True).stdout.strip() == "active"
        if not active:
            self.modal = {"title": "Developer mode",
                          "lines": ["The Device Portal lets you manage EMBER from a browser on your",
                                    "PC: upload games you're making, ROMs and BIOS files, read logs,",
                                    "and restart the console.",
                                    "",
                                    "Anyone on your network with the PIN shown here can use it while",
                                    "it's on. It turns off when the console restarts."],
                          "options": [("Turn on", self.devmode_on), ("Close", None)], "sel": 0, "wide": True}
            return
        try:
            pin = open("/run/ember-portal/pin").read().strip()
        except OSError:
            pin = "(starting…)"
        st = last_json(subprocess.run(["sudo", "-n", "/usr/local/sbin/ember-net", "status"],
                                      capture_output=True, text=True, timeout=10).stdout)
        ips = [w["ip"] for w in st.get("wired", []) if w.get("ip")] + ([st["wifi"]["ip"]] if st.get("wifi", {}).get("ip") else [])
        where = [f"    http://{ip}:8080" for ip in ips] or ["    (not connected to a network yet)"]
        self.modal = {"title": "Developer mode is on",
                      "lines": ["On a PC on the same network, open:"] + where +
                               ["", f"Then log in with this PIN:    {' '.join(pin)}"],
                      "options": [("Close", None), ("Turn off", self.devmode_off)], "sel": 0, "wide": True}

    def devmode_on(self):
        self.show_toast("Starting the Device Portal…")

        def done(rc, lines):
            for _ in range(20):                      # the PIN file appears once it's up
                if os.path.exists("/run/ember-portal/pin"):
                    break
                time.sleep(0.1)
            self.open_devmode()

        self.run_task(sudo("/usr/bin/systemctl", "start", "ember-portal"), on_done=done)

    def devmode_off(self):
        self.run_task(sudo("/usr/bin/systemctl", "stop", "ember-portal"),
                      on_done=lambda rc, l: self.show_toast("Developer mode is off"))

    # --------------------------------------------------------------- reset ----
    def open_reset(self):
        self.modal = {"title": "Reset EMBER",
                      "lines": ["Reset settings: Wi-Fi networks, controller pairings, RetroArch",
                                "settings and recently played go back to defaults. Games, apps and",
                                "saves are kept.",
                                "",
                                "Erase everything: also removes installed games and apps, and the",
                                "saves, ROMs and BIOS files stored on this console (not USB drives).",
                                "",
                                "Either way EMBER restarts into first-time setup."],
                      "options": [("Reset settings", lambda: self.confirm_reset("settings")),
                                  ("Erase everything", lambda: self.confirm_reset("everything")),
                                  ("Cancel", None)],
                      "sel": 2, "wide": True, "danger": 1}

    def confirm_reset(self, mode):
        what = "reset all settings" if mode == "settings" else "erase all games, apps, saves and settings on this console"
        self.modal = {"title": "Are you sure?", "lines": [f"This will {what}.", "It can't be undone."],
                      "options": [("Cancel", None), ("Reset settings" if mode == "settings" else "Erase everything",
                                                     lambda: self.do_reset(mode))],
                      "sel": 0, "danger": 1}

    def do_reset(self, mode):
        self.modal = None
        self.setup = {"title": "Resetting EMBER", "sub": "Back to default settings" if mode == "settings"
                      else "Erasing this console's games, apps, saves and settings", "pct": 0, "step": "Starting"}

        def on_line(line):
            if line.startswith("PROGRESS "):
                parse_progress(line, self.setup)

        def on_done(rc, lines):
            if rc == 0 and "DONE" in lines:
                self.setup.update(title="Done", sub="Restarting…", pct=100)
                self.draw()
                self.present()
                time.sleep(1.5)
                self.power("reboot")
            else:
                err = error_of(lines, "The reset stopped.")
                self.setup = None
                self.modal = {"title": "Reset didn't finish", "lines": [err[:90]], "options": [("OK", None)], "sel": 0}

        self.run_task(sudo("/usr/local/sbin/ember-reset", mode), on_line, on_done)

    def power(self, what):
        self.modal = None
        self.draw_message("Restarting…" if what == "reboot" else "Shutting down…")
        subprocess.call(["sudo", "-n", "/usr/bin/systemctl", what])

    def draw_setup(self, s):
        st = self.setup
        if st.get("firstrun") == "welcome":
            self.draw_welcome(s)
            return
        if st.get("oobe"):
            # The setup questions are pop-ups: show where we are above them.
            self.draw_logo(s, (60, 18), 26)
            self.text(s, st.get("sub", ""), (W - 60, 34), 18, TEXT_DIM, "SemiBold", "midright")
            return
        self.draw_logo(s, (W // 2 - 80, 150), 40)
        self.text(s, st["title"], (W // 2, 270), 40, TEXT, "ExtraBold", "midtop")
        self.text(s, st.get("sub", ""), (W // 2, 330), 22, TEXT_DIM, "Medium", "midtop")
        pct = st.get("pct")
        bar = pygame.Rect(W // 2 - 300, 400, 600, 12)
        if pct is not None:
            pygame.draw.rect(s, PANEL_HI, bar, border_radius=6)
            fill = bar.copy()
            fill.width = max(12, int(bar.width * pct / 100))
            pygame.draw.rect(s, EMBER, fill, border_radius=6)
            self.text(s, f"{st.get('step', '')}  ·  {pct}%", (W // 2, 428), 18, TEXT_DIM, "SemiBold", "midtop")
            if pct < 100:
                self.text(s, "Don't turn off the PC", (W // 2, 470), 18, TEXT_FAINT, "Medium", "midtop")
        elif not self.modal:
            # Indeterminate: three pulsing dots.
            t = time.monotonic()
            for i in range(3):
                a = 0.3 + 0.7 * (0.5 + 0.5 * __import__("math").sin(t * 4 - i * 0.9))
                pygame.draw.circle(s, tuple(int(c * a) for c in EMBER), (W // 2 - 27 + i * 27, 406), 7)

    # ---------------------------------------------------------- network ----
    def open_network(self):
        self.modal = {"kind": "wifi", "title": "Network", "status": None, "networks": [], "sel": 0,
                      "scanning": True, "msg": "Looking for networks…"}
        self.refresh_network(scan=True)

    def refresh_network(self, scan=False):
        def got_status(rc, lines):
            if self.modal and self.modal.get("kind") == "wifi":
                self.modal["status"] = last_json(lines)

        def got_scan(rc, lines):
            m = self.modal
            if not (m and m.get("kind") == "wifi"):
                return
            res = last_json(lines)
            m["scanning"] = False
            m["networks"] = res.get("networks", [])
            m["sel"] = min(m["sel"], max(0, len(m["networks"]) - 1))
            m["msg"] = res.get("error") or ("" if m["networks"] else "No Wi-Fi networks found")

        self.run_task(sudo("/usr/local/sbin/ember-net", "status"), on_done=got_status)
        if scan:
            self.modal["scanning"] = True
            self.run_task(sudo("/usr/local/sbin/ember-net", "scan"), on_done=got_scan)

    def network_details(self, d):
        """Plain-language hardware summary when no networks show up."""
        if not d:
            return []
        lines = ["Details:"]
        ads = d.get("adapters", [])
        if not ads:
            lines.append("  No network adapters were detected.")
        for a in ads:
            kind = "Wi-Fi" if a["wifi"] else ("cable plugged in" if a["cable"] else "wired, no cable")
            lines.append(f"  {a['name']}: {kind}, driver {a['driver']}, {a['state']}")
        if not any(a["wifi"] for a in ads):
            lines.append("  No Wi-Fi adapter is working (missing driver or firmware?).")
        for r in d.get("rfkill", []):
            if r["type"] == "wlan" and r["hard"]:
                lines.append("  Wi-Fi is switched off by a hardware switch or key (try Fn + the Wi-Fi key).")
            elif r["type"] == "wlan" and r["soft"]:
                lines.append("  Wi-Fi is blocked (airplane mode).")
        for nd in d.get("no_driver", [])[:2]:
            lines.append(f"  A network device has no driver: {nd}")
        for fw in d.get("firmware_errors", [])[:2]:
            lines.append(f"  Firmware problem: {fw}")
        if d.get("iwd") not in ("active", None):
            lines.append(f"  The Wi-Fi service isn't running ({d.get('iwd')}).")
        return lines

    def wifi_connect(self, net, password=""):
        m = self.modal = {"kind": "wifi", "title": "Network", "status": None, "networks": [], "sel": 0,
                          "scanning": True, "msg": f"Connecting to {net['ssid']}…"}

        def done(rc, lines):
            res = last_json(lines)
            if res.get("ok") and self.setup and self.setup.get("required"):
                self.show_toast(f"Connected to {net['ssid']}")
                self.start_required_update()
                return
            if res.get("ok"):
                self.show_toast(f"Connected to {net['ssid']}")
            else:
                self.show_toast(res.get("error") or "Couldn't connect")
            if self.modal is m:
                m["msg"] = ""
                self.refresh_network(scan=True)

        self.run_task(sudo("/usr/local/sbin/ember-net", "connect", net["ssid"]), on_done=done, stdin_text=password)

    def wifi_action(self, a):
        m = self.modal
        nets = m["networks"]
        if a in (UP, LEFT) and nets:
            m["sel"] = (m["sel"] - 1) % len(nets)
        elif a in (DOWN, RIGHT) and nets:
            m["sel"] = (m["sel"] + 1) % len(nets)
        elif a == A and nets and not m["scanning"]:
            net = nets[m["sel"]]
            if net["connected"]:
                return
            if net["security"] == "psk" and not net["known"]:
                self.open_keyboard(f"Password for {net['ssid']}", secret=True,
                                   on_done=lambda pw: self.wifi_connect(net, pw),
                                   on_cancel=self.open_network)
            else:
                self.wifi_connect(net)
        elif a == X and nets:
            net = nets[m["sel"]]
            if net["known"]:
                self.run_task(sudo("/usr/local/sbin/ember-net", "forget", net["ssid"]),
                              on_done=lambda rc, l: (self.show_toast(f"Forgot {net['ssid']}"), self.refresh_network(scan=True)))
        elif a == Y and not m["scanning"]:
            m["msg"] = "Looking for networks…"
            self.refresh_network(scan=True)
        elif a in (B, START):
            self.modal = None
            if self.setup and self.setup.get("required"):
                self.start_required_update()

    def draw_wifi(self, s, m):
        r = self.modal_frame(s, 860, 560, m["title"])
        st = m.get("status") or {}
        line = "Checking connection…"
        if st:
            wired = [w for w in st.get("wired", []) if w.get("ip")]
            wifi = st.get("wifi", {})
            if wired:
                line = f"Wired: connected  ·  {wired[0]['ip']}"
            elif wifi.get("ssid"):
                line = f"Wi-Fi: {wifi['ssid']}" + (f"  ·  {wifi['ip']}" if wifi.get("ip") else "  ·  getting address…")
            elif not wifi.get("present"):
                line = "Not connected  ·  plug in a network cable (no Wi-Fi adapter found)"
            else:
                line = "Not connected  ·  pick a Wi-Fi network below or plug in a cable"
        self.text(s, line, (r.left + 36, r.top + 82), 18, EMBER_HOT if st.get("online") else TEXT_DIM, "SemiBold")
        y = r.top + 124
        nets = m["networks"]
        if m.get("msg") or m["scanning"]:
            self.text(s, m.get("msg") or "Looking for networks…", (r.left + 36, y + 6), 18, TEXT_DIM, "Medium")
            y += 40
        rows = 6
        first = max(0, min(m["sel"] - rows // 2, len(nets) - rows))
        for i, net in enumerate(nets[first:first + rows]):
            idx = first + i
            row = pygame.Rect(r.left + 30, y, r.width - 60, 52)
            sel = idx == m["sel"]
            self.hit(row, (lambda idx=idx: m.__setitem__("sel", idx)))
            pygame.draw.rect(s, EMBER if sel else PANEL_HI, row, border_radius=12)
            col = DARK_TEXT if sel else TEXT
            self.text(s, net["ssid"][:40], (row.left + 20, row.centery), 20, col, "Bold", "midleft")
            tag = "Connected" if net["connected"] else ("Saved" if net["known"] else ("Open" if net["security"] == "open" else ""))
            if tag:
                self.text(s, tag, (row.right - 120, row.centery), 16, col, "SemiBold", "midright")
            for b in range(4):  # signal bars
                h = 6 + b * 5
                c = col if b < net["signal"] else (tuple(v // 2 for v in col) if sel else TEXT_FAINT)
                pygame.draw.rect(s, c, (row.right - 90 + b * 9, row.centery + 10 - h, 6, h), border_radius=2)
            if net["security"] != "open":
                lx, ly = row.right - 32, row.centery
                pygame.draw.rect(s, col, (lx - 7, ly - 2, 14, 11), border_radius=2)
                pygame.draw.arc(s, col, (lx - 5, ly - 10, 10, 14), 0, 3.14, 2)
            y += 60
        if not nets and not m["scanning"]:
            y = max(y, r.top + 170)
            for ln in self.network_details(st.get("diag") or {}):
                self.text(s, ln[:96], (r.left + 36, y), 16, TEXT_DIM, "Medium")
                y += 24
        hints = "A Connect   X Forget   Y Scan again   B Close"
        self.text(s, hints, (r.left + 36, r.bottom - 40), 16, TEXT_FAINT, "SemiBold")

    # ---------------------------------------------------------- keyboard ----
    def open_keyboard(self, title, secret=False, on_done=None, on_cancel=None):
        self.modal = {"kind": "keyboard", "title": title, "text": "", "secret": secret, "show": False,
                      "layer": "lower", "row": 1, "col": 0, "on_done": on_done, "on_cancel": on_cancel}

    def keyboard_rows(self, m):
        return KEY_ROWS[m["layer"]] + [KEY_SPECIAL]

    def keyboard_press(self, m):
        rows = self.keyboard_rows(m)
        key = rows[m["row"]][m["col"]]
        if m["row"] == len(rows) - 1:
            if key == "Shift":
                m["layer"] = "lower" if m["layer"] == "upper" else "upper"
            elif key == "#+=":
                m["layer"] = "lower" if m["layer"] == "symbols" else "symbols"
            elif key == "Space":
                m["text"] += " "
            elif key == "Delete":
                m["text"] = m["text"][:-1]
            elif key == "Done":
                self.keyboard_finish(m)
        else:
            m["text"] += key
            if m["layer"] == "upper":
                m["layer"] = "lower"  # one capital, like a phone keyboard

    def keyboard_finish(self, m):
        self.modal = None
        if m.get("on_done"):
            m["on_done"](m["text"])

    def keyboard_action(self, a):
        m = self.modal
        rows = self.keyboard_rows(m)
        if a in (UP, DOWN):
            old_len = len(rows[m["row"]])
            m["row"] = (m["row"] + (-1 if a == UP else 1)) % len(rows)
            new_len = len(rows[m["row"]])
            m["col"] = min(new_len - 1, int((m["col"] + 0.5) * new_len / old_len))
        elif a in (LEFT, RIGHT):
            m["col"] = (m["col"] + (-1 if a == LEFT else 1)) % len(rows[m["row"]])
        elif a == A:
            self.keyboard_press(m)
        elif a == B:
            if m["text"]:
                m["text"] = m["text"][:-1]
            else:
                self.modal = None
                if m.get("on_cancel"):
                    m["on_cancel"]()
        elif a == Y:
            m["layer"] = "lower" if m["layer"] == "upper" else "upper"
        elif a == X:
            m["show"] = not m["show"]
        elif a == START:
            self.keyboard_finish(m)

    def keyboard_event(self, ev):
        """Typing on a real keyboard while the on-screen one is open."""
        m = self.modal
        if ev.type == pygame.TEXTINPUT:
            m["text"] += ev.text
            return True
        if ev.type == pygame.KEYDOWN:
            if ev.key == pygame.K_BACKSPACE:
                m["text"] = m["text"][:-1]
            elif ev.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                self.keyboard_finish(m)
            elif ev.key == pygame.K_ESCAPE:
                self.modal = None
                if m.get("on_cancel"):
                    m["on_cancel"]()
            return True
        if ev.type == pygame.KEYUP:
            return True
        return False

    def draw_keyboard(self, s, m):
        r = self.modal_frame(s, 900, 560, m["title"], outside=None)   # (B deletes here)
        box = pygame.Rect(r.left + 36, r.top + 84, r.width - 72, 56)
        pygame.draw.rect(s, (24, 22, 22), box, border_radius=12)
        pygame.draw.rect(s, EMBER, box, 2, border_radius=12)
        shown = m["text"] if (m["show"] or not m["secret"]) else "•" * len(m["text"])
        f = self.fonts.get(24, "SemiBold")
        while shown and f.size(shown)[0] > box.width - 50:
            shown = shown[1:]
        img = self.text(s, shown, (box.left + 18, box.centery), 24, TEXT, "SemiBold", "midleft")
        if int(time.monotonic() * 2) % 2 == 0:
            cx = (img.right if shown else box.left + 18) + 3
            pygame.draw.line(s, EMBER_HOT, (cx, box.top + 14), (cx, box.bottom - 14), 2)
        rows = self.keyboard_rows(m)
        y = box.bottom + 22
        for ri, row in enumerate(rows):
            special = ri == len(rows) - 1
            n = len(row)
            gap = 8
            if special:
                widths = [120, 110, 290, 130, 130]
            else:
                widths = [(r.width - 72 - gap * (n - 1)) // n] * n
            total = sum(widths) + gap * (n - 1)
            x = r.left + (r.width - total) // 2
            for ci, key in enumerate(row):
                kr = pygame.Rect(x, y, widths[ci], 52)
                sel = ri == m["row"] and ci == m["col"]
                self.hit(kr, (lambda ri=ri, ci=ci: m.update(row=ri, col=ci)))
                active = special and ((key == "Shift" and m["layer"] == "upper") or (key == "#+=" and m["layer"] == "symbols"))
                bg = EMBER if sel else ((90, 70, 60) if active else PANEL_HI)
                if special and key == "Done" and not sel:
                    bg = (70, 52, 44)
                pygame.draw.rect(s, bg, kr, border_radius=10)
                self.text(s, key, kr.center, 18 if special else 22, DARK_TEXT if sel else TEXT, "Bold", "center")
                x += widths[ci] + gap
            y += 60
        hint = "A Type   B Delete   Y Shift   X Show password   Start Done" if m["secret"] else "A Type   B Delete   Y Shift   Start Done"
        self.text(s, hint, (r.left + 36, r.bottom - 36), 16, TEXT_FAINT, "SemiBold")

    # ----------------------------------------------------------- updates ----
    def open_update(self):
        self.modal = {"kind": "update", "title": "System update", "state": "checking", "info": {}, "pct": 0,
                      "step": "", "sel": 0}

        def done(rc, lines):
            m = self.modal
            if not (m and m.get("kind") == "update"):
                return
            info = last_json(lines)
            m["info"] = info
            self.update_state = info
            self.update_available = bool(info.get("available"))
            self.build()
            m["state"] = "available" if info.get("available") else ("error" if info.get("error") else "current")

        self.run_task(sudo("/usr/local/sbin/ember-update", "check"), on_done=done)

    def apply_update(self):
        m = self.modal
        m.update(state="downloading", pct=0, step="Starting")

        def on_line(line):
            if line.startswith("PROGRESS "):
                parse_progress(line, m)

        def on_done(rc, lines):
            if rc == 0 and "DONE" in lines:
                self.update_available = False
                if restarts_dashboard(lines):
                    # A file update for the dashboard: it's in place, just restart it.
                    m["state"] = "applied"
                    self.restart_at = time.monotonic() + 1.8
                    return
                m["state"] = "ready"
                self.build()
            else:
                m["state"] = "failed"
                m["info"] = dict(m["info"], error=error_of(lines, "The download stopped."))

        self.run_task(sudo("/usr/local/sbin/ember-update", "apply"), on_line, on_done)

    def restart_dashboard(self):
        """Start the dashboard again (a file update changed it): same process
        slot, so the session doesn't notice."""
        import sys
        import pygame as real
        real.quit()
        os.execv(sys.executable, [sys.executable] + sys.argv)

    def update_action(self, a):
        m = self.modal
        st = m["state"]
        if st in ("downloading", "applied"):
            return  # can't cancel mid-download (the new slot would be half-written)
        if st == "available":
            if a == A:
                self.apply_update()
            elif a in (B, START):
                self.modal = None
        elif st == "ready":
            if a in (LEFT, RIGHT, UP, DOWN):
                m["sel"] = 1 - m["sel"]
            elif a == A:
                if m["sel"] == 0:
                    self.power("reboot")
                else:
                    self.modal = None
            elif a in (B, START):
                self.modal = None
        elif a in (A, B, START):
            self.modal = None

    def draw_update(self, s, m):
        r = self.modal_frame(s, 760, 420, m["title"])
        info = m.get("info") or {}
        st = m["state"]
        cur = f"EMBER {info.get('version', '')}" if info.get("version") else "EMBER"
        x, y = r.left + 36, r.top + 86

        def button(label, sel, yy, wide=False):
            b = pygame.Rect(x - 6, yy, (r.width - 60) if wide else 300, 50)
            self.hit(b)
            pygame.draw.rect(s, EMBER if sel else PANEL_HI, b, border_radius=12)
            self.text(s, label, (b.left + 20, b.centery), 20, DARK_TEXT if sel else TEXT, "Bold", "midleft")
            return b

        if st == "checking":
            self.text(s, "Checking for updates…", (x, y), 22, TEXT_DIM, "Medium")
        elif st == "current":
            self.text(s, "EMBER is up to date", (x, y), 28, TEXT, "Bold")
            self.text(s, f"{cur}  (build {info.get('build', '?')})", (x, y + 44), 18, TEXT_DIM, "Medium")
            button("OK", True, r.bottom - 86, wide=True)
        elif st == "error":
            self.text(s, "Couldn't check for updates", (x, y), 28, TEXT, "Bold")
            err = info.get("error", "")
            if "urlopen" in err or "Name or service" in err or "resolution" in err or "unreachable" in err.lower():
                err = "No internet connection. Settings  ›  Network to connect."
            for i, ln in enumerate(self.wrap_lines(err, 18, r.width - 80, 3)):
                self.text(s, ln, (x, y + 46 + i * 26), 18, TEXT_DIM, "Medium")
            self.text(s, f"You have {cur}.", (x, y + 140), 18, TEXT_FAINT, "Medium")
            button("OK", True, r.bottom - 86, wide=True)
        elif st == "available":
            self.text(s, f"EMBER {info.get('new_version', '')} is available", (x, y), 28, TEXT, "Bold")
            how = "  ·  no restart needed" if info.get("restart") == "dashboard" else ""
            self.text(s, f"You have {cur}  ·  download {download_size(info.get('size', 0))}{how}", (x, y + 44), 18, TEXT_DIM, "Medium")
            for i, ln in enumerate(self.wrap_lines(info.get("notes", ""), 18, r.width - 80, 3)):
                self.text(s, ln, (x, y + 84 + i * 26), 18, TEXT, "Regular")
            button("Download and install", True, r.bottom - 86, wide=True)
        elif st == "downloading":
            self.text(s, "Updating…", (x, y), 28, TEXT, "Bold")
            self.text(s, "You can keep using EMBER. Don't turn it off until it's done.", (x, y + 44), 18, TEXT_DIM, "Medium")
            bar = pygame.Rect(x, y + 110, r.width - 72, 12)
            pygame.draw.rect(s, PANEL_HI, bar, border_radius=6)
            fill = bar.copy()
            fill.width = max(12, int(bar.width * m["pct"] / 100))
            pygame.draw.rect(s, EMBER, fill, border_radius=6)
            self.text(s, f"{m['step']}  ·  {m['pct']}%", (x, y + 136), 18, TEXT_DIM, "SemiBold")
        elif st == "applied":
            self.text(s, f"Updated to EMBER {info.get('new_version', '')}", (x, y), 28, TEXT, "Bold")
            self.text(s, "Restarting the dashboard…", (x, y + 44), 18, TEXT_DIM, "Medium")
        elif st == "ready":
            self.text(s, "Update ready", (x, y), 28, TEXT, "Bold")
            self.text(s, "Restart to finish. If anything goes wrong, EMBER goes back", (x, y + 44), 18, TEXT_DIM, "Medium")
            self.text(s, "to the current version automatically.", (x, y + 70), 18, TEXT_DIM, "Medium")
            b1 = pygame.Rect(x - 6, r.bottom - 86, 330, 50)
            b2 = pygame.Rect(b1.right + 16, b1.top, 330, 50)
            for i, (b, label) in enumerate(((b1, "Restart now"), (b2, "Later"))):
                self.hit(b, (lambda i=i: m.__setitem__("sel", i)))
                pygame.draw.rect(s, EMBER if m["sel"] == i else PANEL_HI, b, border_radius=12)
                self.text(s, label, (b.left + 20, b.centery), 20, DARK_TEXT if m["sel"] == i else TEXT, "Bold", "midleft")
        elif st == "failed":
            self.text(s, "Update failed", (x, y), 28, TEXT, "Bold")
            for i, ln in enumerate(self.wrap_lines(info.get("error", ""), 18, r.width - 80, 3)):
                self.text(s, ln, (x, y + 46 + i * 26), 18, TEXT_DIM, "Medium")
            self.text(s, "Nothing was changed. You can try again later.", (x, y + 140), 18, TEXT_FAINT, "Medium")
            button("OK", True, r.bottom - 86, wide=True)

    # ------------------------------------------------------------ shared ----
    def wrap_lines(self, text, size, width, max_lines):
        font = self.fonts.get(size, "Medium")
        words, lines, cur = (text or "").split(), [], ""
        for w in words:
            trial = (cur + " " + w).strip()
            if font.size(trial)[0] <= width:
                cur = trial
            else:
                if cur:
                    lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        return lines[:max_lines]

    def modal_frame(self, s, w, h, title, outside="b"):
        shade = pygame.Surface((W, H), pygame.SRCALPHA)
        shade.fill((8, 6, 6, 175))
        s.blit(shade, (0, 0))
        r = pygame.Rect(0, 0, w, h)
        r.center = (W // 2, H // 2)
        self.draw_card(s, r)
        self.hit_modal(r, outside)
        self.text(s, title, (r.left + 36, r.top + 30), 30, TEXT, "ExtraBold")
        return r

    def system_action(self, a):
        """Input for setup and the special screens; True if handled."""
        m = self.modal
        if m and m.get("kind") == "pairing":
            self.pairing_action(a)
            return True
        if m and m.get("kind") == "list":
            self.list_action(a)
            return True
        if self.setup and self.setup.get("firstrun") == "welcome" and a in (A, START):
            self.setup["t0"] -= 10      # skip the welcome animation
            return True
        if m and m.get("kind") == "wifi":
            self.wifi_action(a)
            return True
        if m and m.get("kind") == "keyboard":
            self.keyboard_action(a)
            return True
        if m and m.get("kind") == "update":
            self.update_action(a)
            return True
        if m and m.get("kind") == "storegame":
            self.store_action(a)
            return True
        if m and m.get("locked") and a in (B, START):
            return True  # setup questions must be answered
        if self.setup and not m:
            return True  # nothing to do while installing
        return False

    def system_event(self, ev):
        m = self.modal
        if m and m.get("kind") == "keyboard" and ev.type in (pygame.TEXTINPUT, pygame.KEYDOWN, pygame.KEYUP):
            if ev.type == pygame.KEYDOWN and ev.key in (pygame.K_UP, pygame.K_DOWN, pygame.K_LEFT, pygame.K_RIGHT):
                return False  # arrows still move around the on-screen keys
            return self.keyboard_event(ev)
        return False

    # -------------------------------------------------------------- lists ----
    def open_list(self, title, items, on_pick, sel=0, on_back=None, lines=None, locked=False, letters=False):
        """A scrolling list pop-up (for long lists, e.g. time zones).
        items: [(label, value, detail)]; on_pick(value); on_back(): B (default: close).
        letters: X / Y jump to the next / previous first letter (long alphabetical lists)."""
        self.modal = {"kind": "list", "title": title, "items": items, "sel": max(0, min(sel, len(items) - 1)),
                      "on_pick": on_pick, "on_back": on_back, "lines": lines or [], "locked": locked,
                      "letters": letters}

    def list_action(self, a):
        m = self.modal
        n = len(m["items"])
        if a in (UP, DOWN) and n:
            m["sel"] = (m["sel"] + (-1 if a == UP else 1)) % n
        elif a in (LB, RB, LEFT, RIGHT) and n:     # page up / down
            m["sel"] = max(0, min(n - 1, m["sel"] + (-6 if a in (LB, LEFT) else 6)))
        elif a in (X, Y) and n and m.get("letters"):
            cur = m["items"][m["sel"]][0][:1].upper()
            order = range(m["sel"] + 1, n) if a == X else range(m["sel"] - 1, -1, -1)
            for i in order:
                first = m["items"][i][0][:1].upper()
                if first != cur:
                    if a == Y:   # go to the first item of that letter
                        while i > 0 and m["items"][i - 1][0][:1].upper() == first:
                            i -= 1
                    m["sel"] = i
                    break
        elif a == A and n:
            m["on_pick"](m["items"][m["sel"]][1])
        elif a in (B, START):
            if m.get("on_back"):
                m["on_back"]()
            elif not m.get("locked"):
                self.modal = None

    def draw_list(self, s, m):
        r = self.modal_frame(s, 760, 600, m["title"])
        y = r.top + 84
        for ln in m["lines"]:
            self.text(s, ln, (r.left + 36, y), 18, TEXT_DIM, "Medium")
            y += 28
        rows = (r.bottom - 60 - y) // 56
        items = m["items"]
        first = max(0, min(m["sel"] - rows // 2, len(items) - rows))
        for i, item in enumerate(items[first:first + rows]):
            idx = first + i
            label, _v, detail = (tuple(item) + ("",))[:3]
            row = pygame.Rect(r.left + 30, y, r.width - 60, 48)
            sel = idx == m["sel"]
            self.hit(row, (lambda idx=idx: m.__setitem__("sel", idx)))
            pygame.draw.rect(s, EMBER if sel else PANEL_HI, row, border_radius=12)
            col = DARK_TEXT if sel else TEXT
            self.text(s, label, (row.left + 20, row.centery), 20, col, "Bold", "midleft")
            if detail:
                self.text(s, detail, (row.right - 20, row.centery), 16, col if sel else TEXT_DIM, "SemiBold", "midright")
            y += 56
        if len(items) > rows:       # scroll position
            track = pygame.Rect(r.right - 18, r.top + 84, 4, rows * 56 - 8)
            pygame.draw.rect(s, PANEL_HI, track, border_radius=2)
            h = max(24, track.height * rows // len(items))
            ty = track.top + (track.height - h) * first // max(1, len(items) - rows)
            pygame.draw.rect(s, TEXT_DIM, (track.left, ty, 4, h), border_radius=2)
        hint = "A Select   " + ("" if m.get("locked") and not m.get("on_back") else "B Back   ") + "LB RB Page"
        if m.get("letters"):
            hint += "   X Y Letter"
        self.text(s, hint, (r.left + 36, r.bottom - 36), 16, TEXT_FAINT, "SemiBold")

    # --------------------------------------------------- motion controllers ----
    def motion_status(self):
        try:
            return json.loads(subprocess.run(sudo("/usr/local/sbin/ember-motion", "status"), capture_output=True,
                                             text=True, timeout=10).stdout)
        except (OSError, ValueError, subprocess.SubprocessError):
            return {}

    def open_motion(self):
        st = self.motion_status()
        live = {c.get("address"): c for c in st.get("connected", [])}
        items = [("Find motion controllers", "__scan__", "")]
        for c in st.get("connected", []):
            if c.get("link") == "usb":
                items.append((c.get("name", "EMBER Motion"), None, "connected by USB"))
        for k in st.get("paired", []):
            items.append((k.get("name") or "EMBER Motion", ("forget", k["address"], k.get("name", "")),
                          "connected" if k["address"] in live else "not connected"))

        def pick(v):
            if v == "__scan__":
                self.scan_motion()
            elif isinstance(v, tuple) and v[0] == "forget":
                self.modal = {"title": f"Forget {v[2] or 'this controller'}?",
                              "lines": ["It won't connect to this console again until you pair it."],
                              "options": [("Cancel", self.open_motion), ("Forget it", lambda: self.forget_motion(v[1]))],
                              "sel": 0, "danger": 1}
        lines = ["EMBER Motion Controllers: no buttons, just movement."]
        if not st.get("paired") and not st.get("connected"):
            lines.append("Turn yours on, then choose Find motion controllers.")
        self.open_list("Motion controllers", items, pick, lines=lines)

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
                              "lines": ["Make sure it's on (its panel shows the EMBER flame with", "blinking dots) and close by."],
                              "options": [("Try again", self.scan_motion), ("Back", self.open_motion)], "sel": 0}
                return
            items = [(f.get("name", "EMBER Motion"), (f["address"], f.get("name", "")),
                      "strong signal" if (f.get("rssi") or -100) > -65 else "weak signal") for f in new]
            self.open_list("Pair which controller?", items, lambda v: self.pair_motion(*v), on_back=self.open_motion)
        self.run_task(sudo("/usr/local/sbin/ember-motion", "scan", "8"), on_done=done)

    def pair_motion(self, address, name):
        def done(rc, lines):
            if any(ln.startswith("PAIRED") for ln in lines):
                self.show_toast("Paired: it connects in a few seconds")
            else:
                self.show_toast("Couldn't pair it")
            self.open_motion()
        self.run_task(sudo("/usr/local/sbin/ember-motion", "pair", address, name or "EMBER Motion"), on_done=done)

    def forget_motion(self, address):
        self.run_task(sudo("/usr/local/sbin/ember-motion", "forget", address), on_done=lambda rc, l: self.open_motion())
        self.modal = None

    # ---------------------------------------------------------- time zone ----
    TZ_REGIONS = ["Africa", "America", "Asia", "Atlantic", "Australia", "Europe", "Indian", "Pacific"]

    def time_zone(self):
        try:
            return json.loads(subprocess.run(sudo("/usr/local/sbin/ember-time", "get"), capture_output=True,
                                             text=True, timeout=10).stdout).get("zone", "UTC")
        except (OSError, ValueError, subprocess.SubprocessError):
            return "UTC"

    @staticmethod
    def zone_label(zone):
        return " / ".join(p.replace("_", " ") for p in zone.split("/")[1:]) or zone

    def tz_auto(self):
        """Once per session, when online: if no time zone was ever chosen, find it."""
        if getattr(self, "tz_auto_done", False):
            return
        self.tz_auto_done = True

        def done(rc, lines):
            for ln in lines:
                if ln.startswith("SET "):
                    time.tzset()
                    self.show_toast(f"Time zone set to {self.zone_label(ln[4:].strip())}")
                    self.build()
        self.run_task(sudo("/usr/local/sbin/ember-time", "auto"), on_done=done)

    def set_time_zone(self, zone):
        def done(rc, lines):
            got = next((ln[4:].strip() for ln in lines if ln.startswith("SET ")), None)
            if got:
                time.tzset()
                self.show_toast(f"Time zone: {self.zone_label(got)}")
                self.build()
            else:
                err = next((ln[6:] for ln in lines if ln.startswith("ERROR ")), "Couldn't change the time zone")
                self.show_toast(err)
        self.modal = None
        args = ("detect",) if zone == "__detect__" else ("set", zone)
        self.run_task(sudo("/usr/local/sbin/ember-time", *args), on_done=done)

    def open_timezone(self):
        cur = self.time_zone()
        region_now = cur.split("/")[0]
        items = [] if self.is_child() else [("Find it automatically", "__detect__", "uses your internet connection")]
        items += [(r, r, "current" if r == region_now else "") for r in self.TZ_REGIONS] + [("UTC", "UTC", "")]

        def pick(v):
            if v in ("__detect__", "UTC"):
                self.set_time_zone(v)
            else:
                self.open_tz_region(v)
        sel = next((i for i, it in enumerate(items) if it[1] == region_now), 0)
        self.open_list("Time zone", items, pick, sel, lines=[f"Now: {self.zone_label(cur)}  ·  {time.strftime('%H:%M')}"])

    def open_tz_region(self, region):
        try:
            import zoneinfo
            zones = sorted(z for z in zoneinfo.available_timezones() if z.startswith(region + "/"))
        except Exception:
            zones = []
        cur = self.time_zone()
        items = [(self.zone_label(z), z, "current" if z == cur else "") for z in zones]
        sel = next((i for i, it in enumerate(items) if it[1] == cur), 0)
        self.open_list(f"Time zone: {region}", items, self.set_time_zone, sel, on_back=self.open_timezone)

    def draw_system_modal(self, s, m):
        kind = m.get("kind")
        if kind == "list":
            self.draw_list(s, m)
            return True
        if kind == "pairing":
            self.draw_pairing(s)
            return True
        if kind == "wifi":
            self.draw_wifi(s, m)
        elif kind == "keyboard":
            self.draw_keyboard(s, m)
        elif kind == "update":
            self.draw_update(s, m)
        elif kind == "storegame":
            self.draw_store_modal(s, m)
        else:
            return False
        return True

    def system_animating(self):
        m = self.modal
        if self.pairing_tick() or (self.setup and self.setup.get("firstrun") == "welcome"):
            return True
        if self.setup and self.setup.get("pct") is None and not m:
            return True
        if m and m.get("kind") in ("keyboard",):
            return True  # blinking cursor
        if m and m.get("kind") == "wifi" and m.get("scanning"):
            return False
        return False
