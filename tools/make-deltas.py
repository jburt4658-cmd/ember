#!/usr/bin/env python3
"""Make delta updates: small patches from recent builds to this one.

    make-deltas.py UPDATE_DIR [--count 3] [--repo OWNER/REPO]

Run by build.sh (in the release workflow) after the update package is made and
before manifest.json is signed. For each of the last COUNT published builds it
downloads that build's files, and for every file that changed makes a zstd
patch (`zstd --patch-from=OLD NEW`). The patches go next to the update's
other files, in 45 MB parts, and are listed in manifest.json under each file's
"deltas": {"from": SHA-256 of the old file, "from_build", "size", "sha256",
"window", "parts": [...]}.

A console whose current file matches "from" downloads the patch instead of the
whole file, rebuilds the new file and checks it against the file's own SHA-256
(so a patch can never produce anything but the signed file). Files that didn't
change aren't downloaded at all: the console copies them.
"""
import argparse
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile

CHUNK = 45 * 1024 * 1024
WORTH_IT = 0.6          # skip a patch bigger than 60% of the full file


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def gh_json(*args):
    return json.loads(subprocess.run(["gh", "api", *args], check=True, capture_output=True, text=True).stdout)


def assemble(parts_dir, parts, dest, want_sha):
    with open(dest, "wb") as out:
        for p in parts:
            with open(os.path.join(parts_dir, os.path.basename(p["path"])), "rb") as f:
                shutil.copyfileobj(f, out, 1 << 20)
    if sha256(dest) != want_sha:
        raise RuntimeError(f"{dest}: doesn't match its manifest")


def make_patch(old, new, out):
    """zstd patch; returns the window log used."""
    size = max(os.path.getsize(old), os.path.getsize(new))
    window = min(31, max(20, math.ceil(math.log2(size + 1)) + 1))
    r = subprocess.run(["zstd", "-q", "-f", "-19", "-T0", f"--long={window}", f"--patch-from={old}", new, "-o", out],
                       capture_output=True, text=True)       # (zstd prints tuning notes otherwise)
    if r.returncode != 0:
        raise RuntimeError("zstd: " + r.stderr.strip()[-300:])
    return window


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("update_dir")
    ap.add_argument("--count", type=int, default=3)
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", "jburt4658-cmd/ember"))
    a = ap.parse_args()
    d = a.update_dir
    mpath = os.path.join(d, "manifest.json")
    m = json.load(open(mpath))
    build = int(m["build"])

    releases = gh_json(f"repos/{a.repo}/releases?per_page=40")
    olds = []
    for r in releases:
        mt = re.search(r"build(\d+)$", r.get("tag_name", ""))
        if mt and not r.get("prerelease") and int(mt.group(1)) < build:
            names = {x["name"] for x in r.get("assets", [])}
            if "manifest.json" in names:
                olds.append((int(mt.group(1)), r["tag_name"]))
    olds = sorted(olds, reverse=True)[:a.count]
    print(f"making patches from builds {[b for b, _ in olds]} to {build}", flush=True)

    tmp = tempfile.mkdtemp(prefix="ember-deltas-", dir=os.environ.get("RUNNER_TEMP") or None)
    try:
        # This build's files, whole (the update dir only has them in parts).
        new_files = {}
        for name, info in m["files"].items():
            path = os.path.join(tmp, "new-" + name)
            assemble(d, info["parts"], path, info["sha256"])
            new_files[name] = path

        for old_build, tag in olds:
            odir = os.path.join(tmp, f"old{old_build}")
            os.makedirs(odir)
            subprocess.run(["gh", "release", "download", tag, "-R", a.repo, "-p", "manifest.json", "-D", odir],
                           check=True)
            om = json.load(open(os.path.join(odir, "manifest.json")))
            if om.get("edition", "full") != "full":
                continue
            for name, info in m["files"].items():
                oinfo = om.get("files", {}).get(name)
                if not oinfo or oinfo["sha256"] == info["sha256"]:
                    continue        # new file, or unchanged (the console copies it)
                if any(x["from"] == oinfo["sha256"] for x in info.get("deltas", [])):
                    continue        # same old file in another build: one patch is enough
                for p in oinfo["parts"]:
                    subprocess.run(["gh", "release", "download", tag, "-R", a.repo, "-p", os.path.basename(p["path"]),
                                    "-D", odir, "--clobber"], check=True)
                old_path = os.path.join(odir, "old-" + name)
                assemble(odir, oinfo["parts"], old_path, oinfo["sha256"])
                patch = os.path.join(tmp, f"{name}.from{old_build}.zst")
                window = make_patch(old_path, new_files[name], patch)
                psize = os.path.getsize(patch)
                print(f"  {name} from build {old_build}: {psize / 1048576:.1f} MB "
                      f"(full file {info['size'] / 1048576:.0f} MB)", flush=True)
                os.remove(old_path)
                if psize > WORTH_IT * info["size"]:
                    os.remove(patch)
                    continue
                parts = []
                with open(patch, "rb") as f:
                    i = 0
                    while True:
                        data = f.read(CHUNK)
                        if not data:
                            break
                        pname = f"ember{build}-{name}.from{old_build}.{i:03d}"
                        with open(os.path.join(d, pname), "wb") as o:
                            o.write(data)
                        parts.append({"path": pname, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
                        i += 1
                info.setdefault("deltas", []).append({"from": oinfo["sha256"], "from_build": old_build, "size": psize,
                                                      "sha256": sha256(patch), "window": window, "parts": parts})
                os.remove(patch)
            shutil.rmtree(odir, ignore_errors=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    json.dump(m, open(mpath, "w"), indent=1)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"delta updates skipped: {e}", file=sys.stderr)
        sys.exit(1)
