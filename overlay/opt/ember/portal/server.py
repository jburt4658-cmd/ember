#!/usr/bin/env python3
"""EMBER Device Portal: manage the console from a browser on the same network.

Runs (as the console user) only while Developer mode is on: Settings >
Developer mode starts ember-portal.service. Log in with the 6-digit PIN shown
on the TV. Standard library only.

    http://<console-ip>:8080
"""
import http.server
import json
import os
import re
import secrets
import shutil
import socketserver
import subprocess
import time
import urllib.parse
import zipfile

PORT = 8080
HOME = os.path.expanduser("~")
HERE = os.path.dirname(os.path.abspath(__file__))
PIN_FILE = "/run/ember-portal/pin"
SYSTEMS = {"nes": "NES", "snes": "SNES", "gba": "GBA", "psx": "PS1"}
LOGS = {
    "launcher": os.path.join(HOME, ".local/share/ember/launcher.log"),
    "retroarch": os.path.join(HOME, ".local/share/ember/retroarch.log"),
    "update": "/run/ember-update.log",
    "bluetooth": "/run/ember-bt.log",
}
MAX_UPLOAD = 4 * 1024 ** 3          # PS1 disc images can be large
SESSIONS = {}                        # token -> expiry
FAILED = {"count": 0, "until": 0.0}  # simple brute-force guard on the PIN


def make_pin():
    pin = f"{secrets.randbelow(1000000):06d}"
    os.makedirs(os.path.dirname(PIN_FILE), exist_ok=True)
    with open(PIN_FILE, "w") as f:
        f.write(pin)
    return pin


PIN = make_pin()


def run(cmd, timeout=10):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except Exception as e:
        return f"({e})"


def last_json(text):
    for line in reversed(text.splitlines()):
        if line.strip().startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                pass
    return {}


def safe_name(name):
    name = os.path.basename(name or "").strip()
    return name if name and not name.startswith(".") and len(name) < 200 else None


def human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


# --------------------------------------------------------------- data -----
def info():
    try:
        version, build = open("/etc/ember-version").read().split()[:2]
    except (OSError, ValueError):
        version, build = "?", "?"
    up = float(open("/proc/uptime").read().split()[0])
    mem = {k: int(v.split()[0]) * 1024 for k, v in
           (l.split(":", 1) for l in open("/proc/meminfo")) if k in ("MemTotal", "MemAvailable")}
    disk = shutil.disk_usage(HOME)
    load = open("/proc/loadavg").read().split()[:3]
    temps = []
    for z in sorted(os.listdir("/sys/class/thermal")) if os.path.isdir("/sys/class/thermal") else []:
        try:
            t = int(open(f"/sys/class/thermal/{z}/temp").read()) / 1000
            if 0 < t < 120:
                temps.append(round(t))
        except (OSError, ValueError):
            pass
    cpu = "?"
    for line in open("/proc/cpuinfo"):
        if line.startswith("model name"):
            cpu = line.split(":", 1)[1].strip()
            break
    net = last_json(run(["sudo", "-n", "/usr/local/sbin/ember-net", "status"]))
    bt = last_json(run(["sudo", "-n", "/usr/local/sbin/ember-bt", "status"]))
    try:
        edition = open("/etc/ember-edition").read().strip()
    except OSError:
        edition = "full"
    return {"version": version, "build": build, "edition": edition, "hostname": os.uname().nodename,
            "kernel": os.uname().release, "cpu": cpu, "cores": os.cpu_count(), "load": load,
            "uptime_s": int(up), "mem_total": mem.get("MemTotal", 0), "mem_free": mem.get("MemAvailable", 0),
            "disk_total": disk.total, "disk_free": disk.free, "temps": temps,
            "network": net, "bluetooth": bt}


def games():
    out = []
    for kind, root in (("game", os.path.join(HOME, "games")), ("app", os.path.join(HOME, "apps"))):
        for gid in sorted(os.listdir(root)) if os.path.isdir(root) else []:
            mf = os.path.join(root, gid, "manifest.json")
            try:
                m = json.load(open(mf))
            except (OSError, ValueError):
                continue
            size = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(os.path.join(root, gid)) for f in fs)
            out.append({"id": gid, "kind": kind, "title": m.get("title", gid), "version": m.get("version", ""),
                        "runtime": m.get("runtime", ""), "size": human(size)})
    return out


def roms():
    out = {}
    for sysk in list(SYSTEMS) + ["bios"]:
        d = os.path.join(HOME, "bios" if sysk == "bios" else os.path.join("roms", sysk))
        files = []
        for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
            p = os.path.join(d, f)
            if os.path.isfile(p) and not f.startswith("."):
                files.append({"name": f, "size": human(os.path.getsize(p))})
        out[sysk] = files
    return out


def read_log(name):
    if name == "system":
        return run(["sudo", "-n", "/usr/local/sbin/ember-logs", "system"], timeout=15)
    if name == "kernel":
        return run(["sudo", "-n", "/usr/local/sbin/ember-logs", "kernel"], timeout=15)
    path = LOGS.get(name)
    if not path:
        return "unknown log"
    try:
        with open(path, errors="replace") as f:
            data = f.read()
        return data[-200_000:] or "(empty)"
    except OSError:
        return "(no log yet)"


# --------------------------------------------------------------- licences ----
def licence_helper(*args, data=None):
    """The console's identity and licences (ember-licence, as root)."""
    try:
        r = subprocess.run(["sudo", "-n", "/usr/local/sbin/ember-licence", *args], input=data,
                           capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        return {"error": str(e)}
    text = r.stdout.decode(errors="replace").strip()
    if r.returncode != 0:
        return {"error": text.replace("ERROR ", "") or r.stderr.decode(errors="replace").strip() or "failed"}
    try:
        return json.loads(text.splitlines()[-1])
    except (ValueError, IndexError):
        return {"error": "unexpected answer from ember-licence"}


# ------------------------------------------------------------ performance ----
PERF_DIR = "/run/ember-session/perf"
_cpu_last = None


def _cpu_percent():
    """Whole-CPU busy % since the previous call (and per core)."""
    global _cpu_last
    try:
        lines = [l.split() for l in open("/proc/stat") if l.startswith("cpu")]
    except OSError:
        return None, []
    now = [(sum(map(int, l[1:])), int(l[4]) + int(l[5])) for l in lines]   # total, idle+iowait
    last, _cpu_last = _cpu_last, now
    if not last or len(last) != len(now):
        return None, []
    pct = []
    for (t1, i1), (t0, i0) in zip(now, last):
        dt = t1 - t0
        pct.append(round(100 * (1 - (i1 - i0) / dt)) if dt > 0 else 0)
    return pct[0], pct[1:]


def _read_int(path):
    try:
        return int(open(path).read().strip())
    except (OSError, ValueError):
        return None


def _gpu():
    """Intel graphics: current and maximum clock (MHz)."""
    import glob
    for card in sorted(glob.glob("/sys/class/drm/card[0-9]")):
        act = _read_int(card + "/gt_act_freq_mhz")
        if act is not None:
            return {"mhz": act, "max_mhz": _read_int(card + "/gt_max_freq_mhz") or _read_int(card + "/gt_RP0_freq_mhz")}
    return None


def _temp():
    """Hottest CPU/package sensor (°C)."""
    import glob
    best = None
    for z in glob.glob("/sys/class/thermal/thermal_zone*"):
        try:
            kind = open(z + "/type").read().strip()
        except OSError:
            continue
        if kind in ("x86_pkg_temp", "acpitz", "TCPU", "coretemp") or "cpu" in kind.lower():
            t = _read_int(z + "/temp")
            if t:
                best = max(best or 0, t / 1000)
    return round(best) if best else None


def _godot_fps():
    """Godot games started with --print-fps write 'Project FPS: N' to the game log."""
    try:
        if time.time() - os.path.getmtime(LOGS["retroarch"]) > 3:
            return None   # not updating: no game, or it's paused
        with open(LOGS["retroarch"], "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 4096))
            tail = f.read().decode("utf-8", "replace")
    except OSError:
        return None
    m = re.findall(r"Project FPS: (\d+)", tail)
    return int(m[-1]) if m else None


def perf():
    cpu, cores = _cpu_percent()
    out = {"playing": None, "fps": None, "fps_history": [], "cpu": cpu, "cores": cores,
           "gpu": _gpu(), "temp": _temp(), "time": time.time()}
    try:
        out["playing"] = json.load(open(os.path.join(PERF_DIR, "playing.json")))
    except (OSError, ValueError):
        return out
    hist = []
    try:
        with open(os.path.join(PERF_DIR, "fps"), "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 2048))
            for l in f.read().decode("ascii", "replace").splitlines()[1:]:
                try:
                    hist.append(round(float(l.split()[-1])))
                except (ValueError, IndexError):
                    pass
        fresh = time.time() - os.path.getmtime(os.path.join(PERF_DIR, "fps")) < 3
    except OSError:
        fresh = False
    if hist and fresh:
        out["fps"], out["fps_history"] = hist[-1], hist[-120:]
    else:
        g = _godot_fps()
        if g is not None:
            out["fps"], out["fps_source"] = g, "godot"
    return out


def install_game_zip(path):
    """Sideload a game: a zip of its folder (with manifest.json), like a store
    .ember package. Not signed: Developer mode is for your own games."""
    dest_root = os.path.join(HOME, "games")
    os.makedirs(dest_root, exist_ok=True)
    tmp = os.path.join(dest_root, ".upload-" + secrets.token_hex(4))
    os.makedirs(tmp)
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            # Accept the files at the top level or inside one folder.
            prefix = ""
            if "manifest.json" not in names:
                tops = {n.split("/")[0] for n in names if "/" in n}
                if len(tops) == 1 and f"{next(iter(tops))}/manifest.json" in names:
                    prefix = next(iter(tops)) + "/"
                else:
                    raise ValueError("no manifest.json in the zip")
            for zi in z.infolist():
                if not zi.filename.startswith(prefix) or zi.is_dir():
                    continue
                rel = zi.filename[len(prefix):]
                target = os.path.realpath(os.path.join(tmp, rel))
                if not target.startswith(os.path.realpath(tmp) + os.sep):
                    raise ValueError("unsafe path in zip")
                if (zi.external_attr >> 16) & 0o170000 == 0o120000:
                    raise ValueError("links aren't allowed")
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with z.open(zi) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                mode = (zi.external_attr >> 16) & 0o777
                if mode:
                    os.chmod(target, mode & 0o755)
        m = json.load(open(os.path.join(tmp, "manifest.json")))
        gid = m.get("id", "")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", gid) or m.get("runtime") not in ("python", "exec", "libretro"):
            raise ValueError("manifest.json needs a valid id and runtime")
        if m.get("runtime") == "exec":
            # Zips made on Windows don't keep the "program" flag: set it on the start file.
            entry = os.path.realpath(os.path.join(tmp, str(m.get("entry", ""))))
            if entry.startswith(os.path.realpath(tmp) + os.sep) and os.path.isfile(entry):
                os.chmod(entry, 0o755)
        final = os.path.join(dest_root, gid)
        shutil.rmtree(final, ignore_errors=True)
        os.rename(tmp, final)
        return m.get("title", gid)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def restart_dashboard():
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            cmd = open(f"/proc/{pid}/cmdline", "rb").read()
        except OSError:
            continue
        if b"/opt/ember/launcher/ember.py" in cmd:
            try:
                os.kill(int(pid), 15)
            except OSError:
                pass


# --------------------------------------------------------------- http -----
class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "EMBER-Portal"

    def log_message(self, fmt, *args):
        pass

    def send(self, code, body, ctype="application/json", headers=None):
        data = body if isinstance(body, bytes) else (json.dumps(body) if ctype == "application/json" else body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def authed(self):
        m = re.search(r"ember_session=([A-Za-z0-9_-]+)", self.headers.get("Cookie", ""))
        tok = m.group(1) if m else None
        if tok and SESSIONS.get(tok, 0) > time.time():
            SESSIONS[tok] = time.time() + 12 * 3600
            return True
        return False

    def same_origin(self):
        """Refuse cross-site requests that change things (CSRF)."""
        origin = self.headers.get("Origin")
        return origin is None or urllib.parse.urlparse(origin).netloc == self.headers.get("Host")

    def body_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(min(n, 65536)) or b"{}")

    # GET ---------------------------------------------------------------
    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(url.query)
        if url.path in ("/", "/index.html"):
            return self.send(200, open(os.path.join(HERE, "index.html"), "rb").read(), "text/html; charset=utf-8")
        if not self.authed():
            return self.send(401, {"error": "login needed"})
        if url.path == "/api/info":
            return self.send(200, info())
        if url.path == "/api/games":
            return self.send(200, games())
        if url.path == "/api/roms":
            return self.send(200, roms())
        if url.path == "/api/perf":
            return self.send(200, perf())
        if url.path == "/api/device":
            r = licence_helper("status")
            return self.send(200 if r.get("id") else 500, r)
        if url.path == "/api/log":
            return self.send(200, read_log(q.get("name", [""])[0]), "text/plain; charset=utf-8")
        return self.send(404, {"error": "not found"})

    # POST --------------------------------------------------------------
    def do_POST(self):
        url = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(url.query)
        if not self.same_origin():
            return self.send(403, {"error": "cross-site request refused"})
        if url.path == "/api/login":
            if time.time() < FAILED["until"]:
                return self.send(429, {"error": "too many tries: wait a minute"})
            pin = str(self.body_json().get("pin", ""))
            if secrets.compare_digest(pin, PIN):
                FAILED["count"] = 0
                tok = secrets.token_urlsafe(24)
                SESSIONS[tok] = time.time() + 12 * 3600
                return self.send(200, {"ok": True}, headers={
                    "Set-Cookie": f"ember_session={tok}; HttpOnly; SameSite=Strict; Path=/; Max-Age=43200"})
            FAILED["count"] += 1
            if FAILED["count"] >= 5:
                FAILED["count"], FAILED["until"] = 0, time.time() + 60
            return self.send(403, {"error": "wrong PIN"})
        if not self.authed():
            return self.send(401, {"error": "login needed"})
        if url.path == "/api/logout":
            m = re.search(r"ember_session=([A-Za-z0-9_-]+)", self.headers.get("Cookie", ""))
            if m:
                SESSIONS.pop(m.group(1), None)
            return self.send(200, {"ok": True})
        if url.path == "/api/upload":
            return self.upload(q.get("kind", [""])[0], q.get("system", [""])[0], q.get("name", [""])[0])
        if url.path == "/api/delete":
            return self.delete(self.body_json())
        if url.path == "/api/licence":
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > 65536:
                return self.send(400, {"error": "licence missing or too big"})
            r = licence_helper("install", data=self.rfile.read(n))
            return self.send(400 if r.get("error") else 200, r)
        if url.path == "/api/power":
            action = self.body_json().get("action")
            if action == "dashboard":
                restart_dashboard()      # the session restarts it straight away
                return self.send(200, {"ok": True, "message": "Dashboard restarting"})
            if action in ("reboot", "poweroff"):
                self.send(200, {"ok": True, "message": "Restarting" if action == "reboot" else "Shutting down"})
                subprocess.Popen(["sudo", "-n", "/usr/bin/systemctl", action])
                return
            return self.send(400, {"error": "unknown action"})
        return self.send(404, {"error": "not found"})

    def upload(self, kind, system, name):
        name = safe_name(urllib.parse.unquote(name))
        size = int(self.headers.get("Content-Length") or 0)
        if not name or size <= 0:
            return self.send(400, {"error": "missing file"})
        if size > MAX_UPLOAD:
            return self.send(413, {"error": "file is too big"})
        if kind == "rom" and system in SYSTEMS:
            dest_dir = os.path.join(HOME, "roms", system)
        elif kind == "bios":
            dest_dir = os.path.join(HOME, "bios")
        elif kind == "game":
            dest_dir = os.path.join(HOME, ".cache/ember/uploads")
        else:
            return self.send(400, {"error": "unknown upload type"})
        os.makedirs(dest_dir, exist_ok=True)
        if shutil.disk_usage(dest_dir).free < size + 100 * 1024 ** 2:
            return self.send(507, {"error": "not enough space on the console"})
        tmp = os.path.join(dest_dir, f".{name}.part")
        left = size
        with open(tmp, "wb") as f:
            while left > 0:
                chunk = self.rfile.read(min(1 << 20, left))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
        if left:
            os.remove(tmp)
            return self.send(400, {"error": "upload was cut off"})
        if kind == "game":
            try:
                title = install_game_zip(tmp)
            except (ValueError, zipfile.BadZipFile, OSError) as e:
                return self.send(400, {"error": f"couldn't install: {e}"})
            finally:
                if os.path.exists(tmp):
                    os.remove(tmp)
            return self.send(200, {"ok": True, "message": f"Installed {title}"})
        os.replace(tmp, os.path.join(dest_dir, name))
        return self.send(200, {"ok": True, "message": f"Uploaded {name}"})

    def delete(self, req):
        kind = req.get("kind")
        if kind in ("game", "app"):
            gid = req.get("id", "")
            root = os.path.join(HOME, "games" if kind == "game" else "apps")
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", gid) or not os.path.isdir(os.path.join(root, gid)):
                return self.send(404, {"error": "not installed"})
            shutil.rmtree(os.path.join(root, gid))
            return self.send(200, {"ok": True})
        if kind in ("rom", "bios"):
            name = safe_name(req.get("name", ""))
            system = req.get("system", "")
            d = os.path.join(HOME, "bios") if kind == "bios" else (os.path.join(HOME, "roms", system) if system in SYSTEMS else None)
            if not d or not name or not os.path.isfile(os.path.join(d, name)):
                return self.send(404, {"error": "no such file"})
            os.remove(os.path.join(d, name))
            return self.send(200, {"ok": True})
        return self.send(400, {"error": "unknown kind"})


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


if __name__ == "__main__":
    Server(("0.0.0.0", int(os.environ.get("PORT", PORT))), Handler).serve_forever()
