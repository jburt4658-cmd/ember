#!/usr/bin/env python3
"""Safety checks for a game submitted through the EMBER Developer Console.

    python3 tools/check-game.py GAME.zip REPORT.json [--clamav CLAMSCAN_LOG]

Writes a report: a list of checks, each "pass", "warn" or "fail", and an
overall result. "fail" blocks publishing; "warn" is shown to the publisher to
look at (it's often fine, e.g. a game that legitimately uses the network).

Checks:
  - the package: a valid zip, no links, no paths outside the folder, size limits
  - the manifest: id, version, runtime, entry file, price
  - programs: Linux x86-64 programs only; no Windows programs; no setuid bits
  - antivirus: ClamAV's verdict (the workflow runs clamscan and passes its log)
  - known-bad patterns: crypto miners, reverse shells, attempts to touch the
    console's system (sudo, its licence or update keys, other users' files)
  - Python games: which risky abilities they use (running commands, network,
    eval) so the publisher can confirm they're expected
"""
import ast
import json
import re
import stat
import sys
import zipfile

MAX_FILES = 20000
MAX_UNPACKED = 8 * 1024 ** 3
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

# High-confidence signs of malware: these fail the check.
BAD = [
    (rb"stratum\+tcp://|stratum\+ssl://", "crypto-miner pool address"),
    (rb"xmrig|cpuminer|minerd\b|nicehash", "crypto-miner"),
    (rb"/dev/tcp/[0-9]", "reverse shell (/dev/tcp)"),
    (rb"nc(at)?\s+-e\s+/bin/(ba)?sh|bash\s+-i\s+>&", "reverse shell"),
    (rb"/usr/local/sbin/ember-|/etc/ember/(update|licence)", "tries to use EMBER's system tools or keys"),
    (rb"/run/live/medium/state", "tries to read the console's private state"),
    (rb"/etc/shadow|/etc/sudoers", "tries to read system password/permission files"),
    (rb"\.ssh/authorized_keys", "tries to install SSH access"),
]
# Worth a look, usually fine: these warn.
SUSPICIOUS = [
    (rb"\bsudo\b", "mentions sudo"),
    (rb"curl\s+[^|]*\|\s*(ba)?sh|wget\s+[^|]*\|\s*(ba)?sh", "downloads and runs a script"),
    (rb"LD_PRELOAD", "uses LD_PRELOAD"),
    (rb"crontab|systemctl\s+(enable|start)", "tries to set up background jobs"),
    (rb"chmod\s+[0-7]*[4-7][0-7]{3}\b|chmod\s+\+s", "changes file permissions (setuid?)"),
]
SCAN_EXT = (".py", ".sh", ".x86_64", ".so", ".gd", ".js", ".lua", ".pck", ".bin", "")
SCAN_LIMIT = 256 * 1024 * 1024        # don't pattern-scan more than this per file


class Report:
    def __init__(self):
        self.checks = []

    def add(self, name, result, detail=""):
        self.checks.append({"name": name, "result": result, "detail": detail})

    def overall(self):
        rs = [c["result"] for c in self.checks]
        return "fail" if "fail" in rs else ("warn" if "warn" in rs else "pass")


def python_abilities(src):
    """Which risky modules/calls a Python file uses."""
    found = set()
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return {"(couldn't parse)"}
    risky_mods = {"subprocess": "runs other programs", "socket": "uses the network",
                  "urllib": "uses the network", "requests": "uses the network", "http": "uses the network",
                  "ctypes": "calls native code", "shutil": "moves/deletes files"}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            for n in names:
                top = n.split(".")[0]
                if top in risky_mods:
                    found.add(risky_mods[top])
        elif isinstance(node, ast.Call):
            f = node.func
            name = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else "")
            if name in ("eval", "exec", "compile", "__import__"):
                found.add(f"uses {name}()")
            if name in ("system", "popen", "execv", "execve", "spawnv"):
                found.add("runs shell commands")
    return found


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    path, out = sys.argv[1], sys.argv[2]
    clam_log = sys.argv[sys.argv.index("--clamav") + 1] if "--clamav" in sys.argv else None
    rep = Report()
    manifest = {}
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        rep.add("Package", "fail", "not a valid zip file")
        return finish(rep, manifest, out)

    infos = [i for i in z.infolist() if not i.is_dir()]
    names = [i.filename for i in infos]
    prefix = ""
    if "manifest.json" not in names:
        tops = {n.split("/", 1)[0] for n in names}
        if len(tops) == 1 and f"{next(iter(tops))}/manifest.json" in names:
            prefix = next(iter(tops)) + "/"
    problems = []
    total = 0
    for i in infos:
        mode = i.external_attr >> 16
        if stat.S_ISLNK(mode):
            problems.append(f"{i.filename}: links aren't allowed")
        if i.filename.startswith("/") or ".." in i.filename.split("/"):
            problems.append(f"{i.filename}: unsafe path")
        if mode & (stat.S_ISUID | stat.S_ISGID):
            problems.append(f"{i.filename}: setuid/setgid bit")
        total += i.file_size
    if len(infos) > MAX_FILES:
        problems.append(f"{len(infos)} files (limit {MAX_FILES})")
    if total > MAX_UNPACKED:
        problems.append(f"{total // 1024 ** 2} MB unpacked (limit {MAX_UNPACKED // 1024 ** 3} GB)")
    rep.add("Package", "fail" if problems else "pass",
            "; ".join(problems[:6]) or f"{len(infos)} files, {total // 1024 ** 2} MB unpacked")

    # Manifest.
    try:
        manifest = json.loads(z.read(prefix + "manifest.json"))
    except (KeyError, ValueError):
        rep.add("Manifest", "fail", "manifest.json is missing or isn't valid JSON")
        return finish(rep, manifest, out)
    errs = []
    if not ID_RE.match(str(manifest.get("id", ""))):
        errs.append("id must be letters, numbers, . _ - (no spaces)")
    for k in ("title", "version", "runtime"):
        if not manifest.get(k):
            errs.append(f"{k} is missing")
    if manifest.get("runtime") not in ("python", "exec", "libretro"):
        errs.append("runtime must be python, exec or libretro")
    entry = str(manifest.get("entry", ""))
    if manifest.get("runtime") in ("python", "exec") and prefix + entry not in names:
        errs.append(f"entry file {entry!r} isn't in the package")
    if manifest.get("price"):
        try:
            if float(manifest["price"]) <= 0:
                errs.append("price must be more than 0")
        except ValueError:
            errs.append('price must be a number like "4.99"')
    rep.add("Manifest", "fail" if errs else "pass", "; ".join(errs) or
            f"{manifest.get('title')} {manifest.get('version')} ({manifest.get('runtime')})")

    # Programs.
    windows, foreign, elfs = [], [], 0
    for i in infos:
        if i.file_size < 64:
            continue
        with z.open(i) as f:
            head = f.read(20)
        if head[:2] == b"MZ" and i.filename.lower().endswith((".exe", ".dll")):
            windows.append(i.filename)
        elif head[:4] == b"\x7fELF":
            elfs += 1
            machine = int.from_bytes(head[18:20], "little")
            if machine != 62:     # EM_X86_64
                foreign.append(i.filename)
    if foreign:
        rep.add("Programs", "fail", "not for x86-64: " + ", ".join(foreign[:4]))
    elif windows:
        rep.add("Programs", "warn", "Windows files included (they won't run): " + ", ".join(windows[:4]))
    else:
        rep.add("Programs", "pass", f"{elfs} Linux x86-64 program(s)/libraries")

    # Antivirus.
    if clam_log is None:
        rep.add("Antivirus (ClamAV)", "warn", "not run")
    else:
        try:
            log = open(clam_log, errors="replace").read()
        except OSError:
            log = ""
        infected = re.findall(r"^(.*): (.+) FOUND$", log, re.M)
        m = re.search(r"Infected files: (\d+)", log)
        if infected or (m and int(m.group(1)) > 0):
            rep.add("Antivirus (ClamAV)", "fail", "; ".join(f"{p.split('/')[-1]}: {v}" for p, v in infected[:6])
                    or "infected files found")
        elif m:
            sv = re.search(r"Known viruses: (\d+)", log)
            rep.add("Antivirus (ClamAV)", "pass", f"clean ({sv.group(1)} signatures)" if sv else "clean")
        else:
            rep.add("Antivirus (ClamAV)", "fail", "the scan didn't complete: try again")

    # Known-bad and suspicious patterns.
    bad, sus = [], []
    for i in infos:
        low = i.filename.lower()
        if not low.endswith(SCAN_EXT) and "." in low.rsplit("/", 1)[-1] and i.file_size > 4096:
            continue    # skip assets (images, audio...) unless small
        with z.open(i) as f:
            data = f.read(SCAN_LIMIT)
        for pat, what in BAD:
            if re.search(pat, data, re.I):
                bad.append(f"{i.filename}: {what}")
        for pat, what in SUSPICIOUS:
            if re.search(pat, data):
                sus.append(f"{i.filename}: {what}")
    rep.add("Known malware patterns", "fail" if bad else "pass", "; ".join(bad[:6]) or "none found")
    if sus:
        rep.add("Things to double-check", "warn", "; ".join(sorted(set(sus))[:8]))

    # Python abilities.
    abilities = {}
    for i in infos:
        if i.filename.endswith(".py"):
            found = python_abilities(z.read(i).decode("utf-8", "replace"))
            if found:
                abilities[i.filename[len(prefix):]] = sorted(found)
    if abilities:
        rep.add("Python code abilities", "warn",
                "; ".join(f"{f}: {', '.join(a)}" for f, a in list(abilities.items())[:6]))
    return finish(rep, manifest, out)


def finish(rep, manifest, out):
    res = {"result": rep.overall(), "checks": rep.checks,
           "game": {k: manifest.get(k) for k in ("id", "title", "version", "runtime", "price")} if manifest else {}}
    json.dump(res, open(out, "w"), indent=1)
    print(f"Result: {res['result']}")
    for c in rep.checks:
        print(f"  [{c['result']:4}] {c['name']}: {c['detail']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
