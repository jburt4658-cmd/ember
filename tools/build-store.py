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
    keyring-<hash>.json     paid games only: the store key, sealed to each console

Paid games: add "price" (e.g. "4.99", in pounds) to the manifest. Their
packages are encrypted, and only consoles listed in store/devices.json (added
by tools/ember-factory.py) that own the game can unlock them. See
overlay/opt/ember/lib/emberlicence.py.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "overlay", "opt", "ember", "lib"))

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


def package_game(d, m, out, store_key, where):
    """Package one game folder (encrypting it if it's paid); returns its catalog entry."""
    gid = m["id"]
    if m.get("runtime") not in RUNTIMES or not safe(gid) or not safe(str(m.get("version", ""))):
        raise SystemExit(f"{where}: bad manifest")
    if m["runtime"] in ("python", "exec") and not os.path.isfile(os.path.join(d, m.get("entry", ""))):
        raise SystemExit(f"{where}: entry file {m.get('entry')!r} not found")
    pkg = f"{gid}-{m['version']}.ember"
    package(d, os.path.join(out, pkg))
    entry = {k: m.get(k, "") for k in ("id", "title", "version", "author", "genre", "players", "description", "runtime")}
    if m.get("price"):
        import emberlicence as el
        try:
            price = f"{float(m['price']):.2f}"
        except ValueError:
            raise SystemExit(f"{where}: price must be a number like \"4.99\"")
        game_key = os.urandom(32)
        plain = os.path.join(out, pkg + ".plain")
        os.rename(os.path.join(out, pkg), plain)
        el.encrypt_file(game_key, plain, os.path.join(out, pkg))
        os.remove(plain)
        entry.update(paid=True, price=price, key=el.wrap_key(store_key, game_key, gid))
    entry.update(package=pkg, size=os.path.getsize(os.path.join(out, pkg)), sha256=sha256(os.path.join(out, pkg)))
    cover = os.path.join(d, "cover.png")
    if os.path.isfile(cover):
        entry["cover"] = f"{gid}-{m['version']}.png"
        shutil.copy(cover, os.path.join(out, entry["cover"]))
    entry["kind"] = m.get("kind", "game")
    return entry


def build_source(desc_path, out, store_key):
    """Download, decrypt and package one Developer Console game."""
    import tempfile
    import urllib.request
    desc = json.load(open(desc_path))
    key = os.environ.get("SUBMISSION_KEY_FILE", "keys/submission.key")
    if not os.path.isfile(key):
        raise SystemExit(f"{desc_path}: needs the submission key ({key}) to build Developer Console games")
    repo = os.environ.get("GITHUB_REPOSITORY", "jburt4658-cmd/ember")
    url = f"https://github.com/{repo}/releases/download/store-sources/{desc['asset']}"
    with tempfile.TemporaryDirectory() as tmp:
        enc = os.path.join(tmp, "game.enc")
        req = urllib.request.Request(url, headers={"User-Agent": "EMBER-store-build"})
        with urllib.request.urlopen(req, timeout=120) as r, open(enc, "wb") as f:
            shutil.copyfileobj(r, f)
        if sha256(enc) != desc["sha256"]:
            raise SystemExit(f"{desc_path}: downloaded source doesn't match its SHA-256")
        plain = os.path.join(tmp, "game.zip")
        subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "submission.py"),
                        "open-source", desc_path, enc, key, plain], check=True)
        os.remove(enc)
        folder = os.path.join(tmp, "src")
        with zipfile.ZipFile(plain) as z:
            names = z.namelist()
            prefix = ""
            if "manifest.json" not in names:
                tops = {n.split("/", 1)[0] for n in names}
                prefix = next(iter(tops)) + "/" if len(tops) == 1 else ""
            for info in z.infolist():
                if info.is_dir() or not info.filename.startswith(prefix):
                    continue
                rel = info.filename[len(prefix):]
                target = os.path.realpath(os.path.join(folder, rel))
                if not target.startswith(os.path.realpath(folder) + os.sep):
                    raise SystemExit(f"{desc_path}: unsafe path in the game")
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with z.open(info) as fi, open(target, "wb") as fo:
                    shutil.copyfileobj(fi, fo)
                mode = (info.external_attr >> 16) & 0o777
                if mode:
                    os.chmod(target, mode & 0o755)
        os.remove(plain)
        m = json.load(open(os.path.join(folder, "manifest.json")))
        if m.get("id") != desc["id"]:
            raise SystemExit(f"{desc_path}: the game's id doesn't match")
        if desc.get("price"):
            m["price"] = desc["price"]
        return package_game(folder, m, out, store_key, desc_path)


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else "store/games"
    out = sys.argv[2] if len(sys.argv) > 2 else "out/store"
    key = sys.argv[3] if len(sys.argv) > 3 else "keys/update.key"
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    games = []
    store_key = os.urandom(32)   # new every publish: paid game keys are wrapped with it
    any_paid = False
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
        entry = package_game(d, m, out, store_key, mf)
        any_paid = any_paid or bool(entry.get("paid"))
        games.append(entry)
        print(f"  {gid} {m['version']}: {entry['size'] // 1024} KB")
    # Games published from the Developer Console: encrypted uploads in the
    # "store-sources" release, listed in store/sources/<id>.json.
    sources_dir = os.path.join(os.path.dirname(src.rstrip("/")), "sources")
    for fn in sorted(os.listdir(sources_dir)) if os.path.isdir(sources_dir) else []:
        if not fn.endswith(".json"):
            continue
        entry = build_source(os.path.join(sources_dir, fn), out, store_key)
        print(f"  {entry['id']} {entry['version']}: {entry['size'] // 1024} KB (Developer Console)")
        if entry.get("paid"):
            any_paid = True
        games = [g for g in games if g["id"] != entry["id"]] + [entry]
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
    catalog = {"updated": int(time.time()), "games": games}
    if any_paid:
        import emberlicence as el
        devs_file = os.path.join(os.path.dirname(src.rstrip("/")), "devices.json")
        devices = json.load(open(devs_file)) if os.path.isfile(devs_file) else []
        ring = {"devices": {}}
        for dv in devices:
            pub = el.unb64(dv["pubkey"])
            if len(pub) != 32 or el.device_id(pub) != dv["id"]:
                raise SystemExit(f"store/devices.json: bad entry {dv.get('id')}")
            ring["devices"][dv["id"]] = el.seal(pub, store_key)
        raw = json.dumps(ring, indent=0).encode()
        name = f"keyring-{hashlib.sha256(raw).hexdigest()[:12]}.json"
        open(os.path.join(out, name), "wb").write(raw)
        catalog["keyring"] = {"file": name, "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
        print(f"  keyring: {len(ring['devices'])} consoles")
    json.dump(catalog, open(os.path.join(out, "catalog.json"), "w"), indent=1)
    if os.path.isfile(key):
        subprocess.run(["openssl", "pkeyutl", "-sign", "-inkey", key, "-rawin",
                        "-in", os.path.join(out, "catalog.json"), "-out", os.path.join(out, "catalog.sig")], check=True)
    else:
        print(f"WARNING: {key} missing: catalog is unsigned and consoles will reject it")
    print(f"Store: {len(games)} games in {out}")


if __name__ == "__main__":
    main()
