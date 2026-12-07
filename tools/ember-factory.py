#!/usr/bin/env python3
"""EMBER factory tool: set a console up as a Kickstarter backer unit.

Run it on your PC (Windows, Mac or Linux) for each backer console:

  1. On the console: Settings > Developer mode > turn it on. Note the address
     and PIN it shows.
  2. On your PC:   python ember-factory.py 192.168.1.50 123456
  3. Turn Developer mode off again on the console.

What it does:
  - reads the console's device id and public key (through the Device Portal),
  - signs a backer licence for it with your licence key (keys/licence.key,
    which never leaves your PC) and installs it on the console,
  - adds the console to store/devices.json in the GitHub repo (with the `gh`
    command-line tool, if it's installed and logged in) so the next Store
    publish includes it in the keyring. Without `gh`, it adds it to a local
    devices.json for you to commit.
  - keeps a record of every console it set up in provisioned.csv.

Needs Python 3.9+ and the cryptography package:  pip install cryptography
"""
import argparse
import base64
import csv
import datetime
import hashlib
import json
import os
import shutil
import subprocess
import sys
import urllib.request

try:
    from cryptography.hazmat.primitives import serialization
except ImportError:
    sys.exit("Install the cryptography package first:  pip install cryptography")

HERE = os.path.dirname(os.path.abspath(__file__))


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()


def device_id(pub_raw):
    return hashlib.sha256(b"ember-device" + pub_raw).hexdigest()[:16]


class Portal:
    def __init__(self, host, port):
        self.base = f"http://{host}:{port}"
        self.cookie = ""

    def call(self, method, path, body=None, raw=False):
        data = None if body is None else (body if raw else json.dumps(body).encode())
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if self.cookie:
            req.add_header("Cookie", self.cookie)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                set_cookie = r.headers.get("Set-Cookie", "")
                if set_cookie:
                    self.cookie = set_cookie.split(";", 1)[0]
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read()).get("error", "")
            except ValueError:
                msg = ""
            raise SystemExit(f"Console said: {msg or e}")
        except OSError as e:
            raise SystemExit(f"Couldn't reach the console at {self.base} ({e}). "
                             "Is Developer mode on, and is the PC on the same network?")


def register_github(entry, repo, branch):
    """Add the console to store/devices.json in the repo (commits through the GitHub API)."""
    gh = shutil.which("gh")
    if not gh:
        return False
    path = f"repos/{repo}/contents/store/devices.json"
    r = subprocess.run([gh, "api", f"{path}?ref={branch}"], capture_output=True, text=True)
    devices, sha = [], None
    if r.returncode == 0:
        info = json.loads(r.stdout)
        sha = info["sha"]
        devices = json.loads(base64.b64decode(info["content"]))
    elif "Not Found" not in (r.stdout + r.stderr):
        print("  (couldn't read devices.json from GitHub:", (r.stderr or r.stdout).strip()[:200], ")")
        return False
    if any(d["id"] == entry["id"] for d in devices):
        print("  already in store/devices.json")
        return True
    devices.append(entry)
    content = base64.b64encode((json.dumps(devices, indent=1) + "\n").encode()).decode()
    args = [gh, "api", "-X", "PUT", path, "-f", f"message=Add console {entry['id']}",
            "-f", f"content={content}", "-f", f"branch={branch}"]
    if sha:
        args += ["-f", f"sha={sha}"]
    r = subprocess.run(args, capture_output=True, text=True)
    if r.returncode != 0:
        print("  (couldn't update devices.json on GitHub:", (r.stderr or r.stdout).strip()[:200], ")")
        return False
    print(f"  added to store/devices.json on GitHub ({branch}): the Store republishes in a few minutes")
    return True


def register_local(entry, path):
    devices = json.load(open(path)) if os.path.exists(path) else []
    if not any(d["id"] == entry["id"] for d in devices):
        devices.append(entry)
        with open(path, "w") as f:
            json.dump(devices, f, indent=1)
            f.write("\n")
    print(f"  added to {path}: commit it to store/devices.json in the repo, then the Store republishes")


def main():
    ap = argparse.ArgumentParser(description="Set up an EMBER console as a Kickstarter backer unit.")
    ap.add_argument("address", help="the console's address, shown in Settings > Developer mode")
    ap.add_argument("pin", help="the PIN shown in Developer mode")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--key", default=None, help="licence signing key (default: keys/licence.key)")
    ap.add_argument("--credits", type=int, default=1, help="free paid games this console gets (default 1)")
    ap.add_argument("--repo", default="jburt4658-cmd/ember")
    ap.add_argument("--branch", default="claude/ember-os-initial")
    ap.add_argument("--devices", default="devices.json", help="local devices list, used when gh isn't available")
    a = ap.parse_args()

    key_path = a.key or next((p for p in (os.path.join(HERE, "..", "keys", "licence.key"),
                                          os.path.join(HERE, "licence.key"), "licence.key") if os.path.exists(p)), None)
    if not key_path or not os.path.exists(key_path):
        sys.exit("Licence key not found: put licence.key next to this script or pass --key")
    key = serialization.load_pem_private_key(open(key_path, "rb").read(), password=None)

    portal = Portal(a.address, a.port)
    print(f"Connecting to {portal.base}…")
    portal.call("POST", "/api/login", {"pin": a.pin.replace(" ", "")})
    dev = portal.call("GET", "/api/device")
    pub = base64.b64decode(dev["pubkey"])
    if len(pub) != 32 or device_id(pub) != dev["id"]:
        sys.exit("The console's identity doesn't check out: is it running EMBER build 25 or later?")
    print(f"  console {dev['id']}")
    if dev.get("backer"):
        print("  it's already a backer unit: installing the licence again does no harm")

    lic = {"v": 1, "kind": "backer", "device": dev["id"], "credits": a.credits,
           "issued": datetime.date.today().isoformat()}
    lic["sig"] = base64.b64encode(key.sign(canonical(lic))).decode()
    res = portal.call("POST", "/api/licence", json.dumps(lic).encode(), raw=True)
    st = res.get("status", {})
    print(f"  backer licence installed: {st.get('credits', '?')} free game(s) to choose")

    entry = {"id": dev["id"], "pubkey": dev["pubkey"], "backer": True,
             "added": datetime.date.today().isoformat()}
    if not register_github(entry, a.repo, a.branch):
        register_local(entry, a.devices)

    log = os.path.join(os.getcwd(), "provisioned.csv")
    new = not os.path.exists(log)
    with open(log, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["date", "device", "pubkey", "credits"])
        w.writerow([datetime.datetime.now().isoformat(timespec="seconds"), dev["id"], dev["pubkey"], a.credits])
    print("Done. Turn Developer mode off on the console.")


if __name__ == "__main__":
    main()
