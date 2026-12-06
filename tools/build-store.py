#!/usr/bin/env python3
"""Package store/games/* into the EMBER Store (out/store/).

    python3 tools/build-store.py [store/games] [out/store] [keys/update.key]

Apps that are built elsewhere (like the Retro app, made by the retro-app
workflow) are listed by a descriptor in store/apps/<id>.json: the app's
manifest plus "package", "size", "sha256" and "cover" for files already
uploaded to the store release.

Each game folder needs a manifest.json (id, title, version, author, genre,
description, runtime, entry) and should have a cover.png. Output, ready to
upload as the assets of the "store" GitHub release:
    <id>-<version>.ember    the game (a zip of its folder)
    <id>-<version>.png      its cover
    catalog.json            every game, with sizes and SHA-256s
    catalog.sig             Ed25519 signature of catalog.json
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile

REQUIRED = ("id", "title", "version", "runtime")
RUNTIMES = ("python", "exec", "libretro")


def safe(s):
    return bool(s) and all(c.isalnum() or c in "-_." for c in s) and not s.startswith(".")


def package(src, dest):
    """Deterministic zip: sorted names, fixed timestamps, keep the executable bit."""
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for root, dirs, files in os.walk(src):
            dirs[:] = sorted(d for d in dirs if d not in ("__pycache__", ".git"))
            for name in sorted(files):
                if name.endswith((".pyc", ".pyo")) or name.startswith("."):
                    continue
                full = os.path.join(root, name)
                if os.path.islink(full):
                    raise SystemExit(f"{full}: links aren't allowed in games")
                rel = os.path.relpath(full, src)
                info = zipfile.ZipInfo(rel, date_time=(2020, 1, 1, 0, 0, 0))
                info.external_attr = (0o755 if os.access(full, os.X_OK) else 0o644) << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                with open(full, "rb") as f:
                    z.writestr(info, f.read())


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else "store/games"
    out = sys.argv[2] if len(sys.argv) > 2 else "out/store"
    key = sys.argv[3] if len(sys.argv) > 3 else "keys/update.key"
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    games = []
    for gid in sorted(os.listdir(src)):
        d = os.path.join(src, gid)
        mf = os.path.join(d, "manifest.json")
        if not os.path.isfile(mf):
            continue
        m = json.load(open(mf))
        missing = [k for k in REQUIRED if not m.get(k)]
        if missing or m["id"] != gid or not safe(gid) or not safe(m["version"]) or m["runtime"] not in RUNTIMES:
            raise SystemExit(f"{mf}: bad manifest (missing {missing}, id must equal folder name, runtime one of {RUNTIMES})")
        if m["runtime"] in ("python", "exec") and not os.path.isfile(os.path.join(d, m.get("entry", ""))):
            raise SystemExit(f"{mf}: entry file {m.get('entry')!r} not found")
        pkg = f"{gid}-{m['version']}.ember"
        package(d, os.path.join(out, pkg))
        entry = {k: m.get(k, "") for k in ("id", "title", "version", "author", "genre", "players", "description", "runtime")}
        entry.update(package=pkg, size=os.path.getsize(os.path.join(out, pkg)), sha256=sha256(os.path.join(out, pkg)))
        cover = os.path.join(d, "cover.png")
        if os.path.isfile(cover):
            entry["cover"] = f"{gid}-{m['version']}.png"
            shutil.copy(cover, os.path.join(out, entry["cover"]))
        entry["kind"] = m.get("kind", "game")
        games.append(entry)
        print(f"  {gid} {m['version']}: {entry['size'] // 1024} KB")
    apps_dir = os.path.join(os.path.dirname(src.rstrip("/")), "apps")
    for fn in sorted(os.listdir(apps_dir)) if os.path.isdir(apps_dir) else []:
        if not fn.endswith(".json"):
            continue
        a = json.load(open(os.path.join(apps_dir, fn)))
        ok = (safe(a.get("id", "")) and safe(a.get("package", "")) and len(a.get("sha256", "")) == 64
              and isinstance(a.get("size"), int) and a.get("runtime") in RUNTIMES)
        if not ok:
            raise SystemExit(f"store/apps/{fn}: bad app descriptor")
        a["kind"] = "app"
        games.insert(0, a)
        print(f"  {a['id']} {a['version']}: app, {a['size'] // 1048576} MB (prebuilt)")
    json.dump({"updated": int(time.time()), "games": games}, open(os.path.join(out, "catalog.json"), "w"), indent=1)
    if os.path.isfile(key):
        subprocess.run(["openssl", "pkeyutl", "-sign", "-inkey", key, "-rawin",
                        "-in", os.path.join(out, "catalog.json"), "-out", os.path.join(out, "catalog.sig")], check=True)
    else:
        print(f"WARNING: {key} missing: catalog is unsigned and consoles will reject it")
    print(f"Store: {len(games)} games in {out}")


if __name__ == "__main__":
    main()
