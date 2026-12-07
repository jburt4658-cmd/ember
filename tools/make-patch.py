#!/usr/bin/env python3
"""Make a file update: the system files changed since the latest build.

    make-patch.py OUT_DIR --notes "..." [--version 2.5.1] [--required]
                  [--repo OWNER/REPO] [--key keys/update.key]

Compares overlay/ now with overlay/ at the latest published build's tag and
writes OUT_DIR/patch.json (+ patch.sig if a key is given) and one file per
changed file, named by its SHA-256. The "Publish file update" workflow uploads
them to that build's release, next to its manifest.json, where consoles look.

File updates are cumulative (everything changed since the build), so each
one replaces the last. Changes a file update can't carry stop it with a list:
they need a full build (the "Build and publish EMBER release" workflow).
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Changes outside overlay/ that matter to the system image: a full build.
NEEDS_BUILD = ("build.sh", "config/", "iso/")
# Inside overlay/: things that only take effect in a new image.
OVERLAY_NEEDS_BUILD = ("boot/", "etc/systemd/", "lib/systemd/", "usr/lib/systemd/", "etc/initramfs-tools/",
                       "lib/modules/", "usr/lib/modules/", "etc/skel/", "home/", "var/", "root/", "run/", "tmp/")
DASHBOARD = "opt/ember/launcher/"          # only these changed: restarting the dashboard is enough
MODES = {"etc/sudoers.d/": 0o440}          # build.sh sets these


def git(*args):
    return subprocess.run(["git", "-C", HERE, *args], check=True, capture_output=True, text=True).stdout


def gh_json(*args):
    return json.loads(subprocess.run(["gh", "api", *args], check=True, capture_output=True, text=True).stdout)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def latest_build(repo):
    """(build, version, tag, existing patch level) of the newest published build."""
    best = None
    for r in gh_json(f"repos/{repo}/releases?per_page=40"):
        m = re.search(r"^v(.+)-build(\d+)$", r.get("tag_name", ""))
        names = {a["name"] for a in r.get("assets", [])}
        if m and not r.get("prerelease") and not r.get("draft") and "manifest.json" in names:
            b = int(m.group(2))
            if best is None or b > best[0]:
                best = (b, m.group(1), r["tag_name"], "patch.json" in names)
    if best is None:
        sys.exit("no published build to make a file update for")
    return best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--notes", required=True)
    ap.add_argument("--version")
    ap.add_argument("--required", action="store_true")
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", "jburt4658-cmd/ember"))
    ap.add_argument("--key")
    ap.add_argument("--base-tag", help="(testing) compare with this tag instead of the latest build's")
    ap.add_argument("--base-build", type=int)
    a = ap.parse_args()

    if a.base_tag:
        build, version, tag, level = a.base_build, a.version or "test", a.base_tag, 0
    else:
        build, version, tag, has_patch = latest_build(a.repo)
        level = 0
        if has_patch:
            import tempfile
            with tempfile.TemporaryDirectory() as d:
                subprocess.run(["gh", "release", "download", tag, "-R", a.repo, "-p", "patch.json", "-D", d],
                               check=True)
                level = int(json.load(open(os.path.join(d, "patch.json"))).get("patch", 0))
    git("rev-parse", "--verify", tag + "^{commit}")
    print(f"build {build} ({tag}), file update {level + 1}", flush=True)

    blocked = [p for p in git("diff", "--name-only", tag, "HEAD", "--", *NEEDS_BUILD).split("\n") if p]
    changes = []
    for line in git("diff", "--name-status", "--no-renames", tag, "HEAD", "--", "overlay/").split("\n"):
        if not line:
            continue
        st, path = line.split("\t", 1)
        rel = path[len("overlay/"):]
        if rel.startswith(OVERLAY_NEEDS_BUILD) or "/__pycache__/" in "/" + rel:
            blocked.append(path)
            continue
        changes.append((st, rel))
    if blocked:
        print("These changes need a full build, so a file update can't carry them:", file=sys.stderr)
        for p in blocked:
            print("  " + p, file=sys.stderr)
        print('Run "Build and publish EMBER release" instead.', file=sys.stderr)
        sys.exit(2)
    if not changes:
        sys.exit(f"nothing in the system changed since build {build}")

    os.makedirs(a.out, exist_ok=True)
    files, remove = {}, []
    for st, rel in changes:
        dest = "/" + rel
        if st == "D":
            remove.append(dest)
            continue
        src = os.path.join(HERE, "overlay", rel)
        info = os.lstat(src)
        if not stat.S_ISREG(info.st_mode):
            print(f"overlay/{rel} isn't a plain file: needs a full build", file=sys.stderr)
            sys.exit(2)
        mode = next((m for pre, m in MODES.items() if rel.startswith(pre)), 0o755 if info.st_mode & 0o111 else 0o644)
        sha = sha256(src)
        asset = f"p{build}-{sha[:24]}"
        shutil.copyfile(src, os.path.join(a.out, asset))
        files[dest] = {"size": info.st_size, "sha256": sha, "mode": mode, "asset": asset}
    dashboard_only = all(rel.startswith(DASHBOARD) for _, rel in changes)
    m = {
        "kind": "files",
        "base_build": build,
        "base_version": version,
        "patch": level + 1,
        "version": a.version or f"{version}.{level + 1}",
        "notes": a.notes,
        "required": a.required,
        "restart": "dashboard" if dashboard_only else "restart",
        "commit": git("rev-parse", "HEAD").strip(),
        "files": files,
        "remove": sorted(remove),
    }
    mp = os.path.join(a.out, "patch.json")
    with open(mp, "w") as f:
        json.dump(m, f, indent=1, sort_keys=True)
    for dest, f in sorted(files.items()):
        print(f"  {dest}  ({f['size']} bytes)")
    for dest in remove:
        print(f"  {dest}  (removed)")
    print(f"version {m['version']}, takes effect: {'dashboard restart' if dashboard_only else 'console restart'}")
    if a.key:
        subprocess.run(["openssl", "pkeyutl", "-sign", "-inkey", a.key, "-rawin", "-in", mp,
                        "-out", os.path.join(a.out, "patch.sig")], check=True)


if __name__ == "__main__":
    main()
