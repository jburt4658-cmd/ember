#!/usr/bin/env python3
"""Developer portal <-> EMBER Store (run by the devportal workflow).

    devportal_sync.py pending        prints "uploads=N approved=M"
    devportal_sync.py check          scan uploaded submissions, write their reports
    devportal_sync.py publish        publish approved submissions to the Store

Environment: SUPABASE_URL, SUPABASE_SERVICE_KEY (bypasses row-level security;
GitHub secret), SUBMISSION_KEY_FILE (decrypts uploads), GH_TOKEN (for the
store-sources release).
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
URL = os.environ.get("SUPABASE_URL", "").rstrip("/")
KEY = os.environ.get("SUPABASE_SERVICE_KEY", "")
SUBKEY = os.environ.get("SUBMISSION_KEY_FILE", os.path.join(ROOT, "keys", "submission.key"))


def api(method, path, body=None, raw=False, headers=None):
    h = {"apikey": KEY, "Authorization": f"Bearer {KEY}"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    h.update(headers or {})
    req = urllib.request.Request(URL + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            out = r.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{method} {path}: {e.code} {e.read()[:300]!r}")
    if raw:
        return out
    return json.loads(out) if out else None


def rows(status):
    return api("GET", "/rest/v1/submissions?select=*&status=eq." + status + "&order=created_at.asc&limit=20")


def update(sid, **fields):
    fields["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    api("PATCH", f"/rest/v1/submissions?id=eq.{sid}", fields, headers={"Prefer": "return=minimal"})


def fetch_parts(sub, folder):
    """Download a submission's parts into folder/parts and write folder/submission.json
    (the layout tools/submission.py expects)."""
    os.makedirs(os.path.join(folder, "parts"), exist_ok=True)
    for i in range(int(sub["parts"])):
        name = f"part-{i:03d}.bin"
        data = api("GET", f"/storage/v1/object/submissions/{sub['id']}/{name}", raw=True)
        open(os.path.join(folder, "parts", name), "wb").write(data)
    meta = {"id": sub["game_id"], "version": sub["version"], "title": sub["title"], "parts": sub["parts"],
            "wrapped_key": sub["wrapped_key"], "price": sub["price"], "submitted_by": sub["developer"]}
    json.dump(meta, open(os.path.join(folder, "submission.json"), "w"))
    return meta


def remove_parts(sub):
    names = [f"{sub['id']}/part-{i:03d}.bin" for i in range(int(sub["parts"]))]
    if names:
        try:
            api("DELETE", "/storage/v1/object/submissions", {"prefixes": names})
        except RuntimeError as e:
            print("couldn't delete parts:", e)


def taken_by_store(game_id):
    """Ids used by games that aren't from the developer portal."""
    return (os.path.isdir(os.path.join(ROOT, "store", "games", game_id))
            or os.path.isfile(os.path.join(ROOT, "store", "apps", game_id + ".json")))


def cmd_pending():
    up = len(rows("uploaded"))
    ap = len(rows("approved"))
    print(f"uploads={up} approved={ap}")


def cmd_check():
    for sub in rows("uploaded"):
        sid = sub["id"]
        print(f"== checking {sub['game_id']} {sub['version']} ({sid})")
        update(sid, status="checking")
        tmp = tempfile.mkdtemp()
        try:
            fetch_parts(sub, tmp)
            game = os.path.join(tmp, "game.zip")
            subprocess.run([sys.executable, os.path.join(HERE, "submission.py"), "decrypt", tmp, SUBKEY, game], check=True)
            shutil.rmtree(os.path.join(tmp, "parts"))
            clam = os.path.join(tmp, "clamav.log")
            with open(clam, "w") as log:
                subprocess.run(["clamscan", "--scan-archive=yes", "--max-filesize=4000M", "--max-scansize=4000M",
                                "--max-files=50000", "--max-recursion=20", "--alert-exceeds-max=no", game],
                               stdout=log, stderr=subprocess.STDOUT)
            rep_path = os.path.join(tmp, "report.json")
            subprocess.run([sys.executable, os.path.join(HERE, "check-game.py"), game, rep_path, "--clamav", clam], check=True)
            rep = json.load(open(rep_path))
            g = rep.get("game", {})
            extra = []
            if g.get("id") != sub["game_id"]:
                extra.append({"name": "Game id", "result": "fail",
                              "detail": f"manifest.json says {g.get('id')!r} but this was submitted as {sub['game_id']!r}"})
            if str(g.get("version")) != str(sub["version"]):
                extra.append({"name": "Version", "result": "fail",
                              "detail": f"manifest.json says {g.get('version')!r}, submitted as {sub['version']!r}"})
            if taken_by_store(sub["game_id"]):
                extra.append({"name": "Game id", "result": "fail", "detail": "that id is used by a built-in EMBER game"})
            rep["checks"] += extra
            results = [c["result"] for c in rep["checks"]]
            rep["result"] = "fail" if "fail" in results else ("warn" if "warn" in results else "pass")
            update(sid, status={"pass": "passed", "warn": "warn", "fail": "failed"}[rep["result"]], report=rep)
            print(f"   {rep['result']}")
        except Exception as e:
            print(f"   error: {e}")
            update(sid, status="error", report={"result": "fail", "checks": [
                {"name": "Checks", "result": "fail", "detail": f"the check couldn't run: {str(e)[:200]}"}]})
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def cmd_publish():
    published = []
    for sub in rows("approved"):
        sid, gid = sub["id"], sub["game_id"]
        print(f"== publishing {gid} {sub['version']} ({sid})")
        tmp = tempfile.mkdtemp()
        try:
            if taken_by_store(gid):
                raise RuntimeError("that id is used by a built-in EMBER game")
            desc_path = os.path.join(ROOT, "store", "sources", gid + ".json")
            if os.path.exists(desc_path):
                old = json.load(open(desc_path))
                if old.get("owner") and old["owner"] != sub["developer"]:
                    raise RuntimeError("that game id belongs to another developer")
            fetch_parts(sub, tmp)
            enc = os.path.join(tmp, "game.enc")
            subprocess.run([sys.executable, os.path.join(HERE, "submission.py"), "join", tmp, enc], check=True)
            sha = hashlib.sha256(open(enc, "rb").read()).hexdigest()
            asset = f"{gid}-{sub['version']}-{sha[:10]}.enc"
            os.rename(enc, os.path.join(tmp, asset))
            if subprocess.run(["gh", "release", "view", "store-sources"], capture_output=True).returncode != 0:
                subprocess.run(["gh", "release", "create", "store-sources", "--prerelease", "--latest=false",
                                "--title", "EMBER Store sources", "--notes",
                                "Encrypted game uploads. The Store is built from these; nothing here is useful to download."],
                               check=True)
            subprocess.run(["gh", "release", "upload", "store-sources", os.path.join(tmp, asset), "--clobber"], check=True)
            prof = api("GET", f"/rest/v1/profiles?select=studio&id=eq.{sub['developer']}")
            os.makedirs(os.path.dirname(desc_path), exist_ok=True)
            json.dump({"id": gid, "version": sub["version"], "title": sub["title"], "asset": asset,
                       "size": os.path.getsize(os.path.join(tmp, asset)), "sha256": sha,
                       "wrapped_key": sub["wrapped_key"], "price": sub["price"],
                       "owner": sub["developer"], "studio": (prof[0]["studio"] if prof else ""),
                       "submitted_by": "developer portal",
                       "published": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())},
                      open(desc_path, "w"), indent=1)
            published.append((sub, desc_path))
        except Exception as e:
            print(f"   error: {e}")
            update(sid, status="error", review_note=f"Publishing failed: {str(e)[:200]}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    if not published:
        return
    subprocess.run(["git", "add", "store/sources"], cwd=ROOT, check=True)
    names = ", ".join(f"{s['game_id']} {s['version']}" for s, _ in published)
    subprocess.run(["git", "commit", "-m", f"Publish {names} (developer portal)"], cwd=ROOT, check=True)
    subprocess.run(["git", "push", "origin", "HEAD"], cwd=ROOT, check=True)
    for sub, _ in published:
        update(sub["id"], status="published")
        remove_parts(sub)
    print("published:", names)
    open(os.environ.get("GITHUB_OUTPUT", os.devnull), "a").write("published=1\n")


def main():
    if not URL or not KEY:
        sys.exit("SUPABASE_URL and SUPABASE_SERVICE_KEY must be set")
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    {"pending": cmd_pending, "check": cmd_check, "publish": cmd_publish}.get(cmd, lambda: sys.exit(__doc__))()


if __name__ == "__main__":
    main()
