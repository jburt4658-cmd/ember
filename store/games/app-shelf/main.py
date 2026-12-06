"""App Shelf: copy Ember originals into the USB drive's games/ folder."""
import json
import io
import os
import shutil
import sys
import threading
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, "/opt/ember/sdk")
import ember_sdk as ember  # noqa: E402
import pygame  # noqa: E402

W, H = ember.W, ember.H
BG = (15, 19, 29)
PANEL = (27, 34, 48)
PANEL_HI = (39, 50, 68)
TEXT = (235, 240, 248)
MUTED = (163, 177, 197)
ACCENT = (103, 205, 174)
WARN = (255, 195, 114)


def package_info(folder):
    """Return package metadata if folder has a safe, usable Ember manifest."""
    folder = Path(folder)
    manifest_path = folder / "manifest.json"
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        app_id = data.get("id")
        title = data.get("title")
        entry = data.get("entry")
        if not all(isinstance(v, str) and v.strip() for v in (app_id, title, entry)):
            return None
        # Entry must be a relative path contained inside the package.
        entry_path = (folder / entry).resolve()
        if not entry_path.is_relative_to(folder.resolve()) or not entry_path.is_file():
            return None
        if Path(app_id).name != app_id or app_id in (".", "..") or "/" in app_id or "\\" in app_id:
            return None
        return {"id": app_id, "title": title, "version": str(data.get("version", "?")),
                "runtime": str(data.get("runtime", "unknown")), "entry": entry}
    except (OSError, ValueError, TypeError):
        return None


class AppShelf:
    def __init__(self):
        self.game = ember.Game("App Shelf", "app-shelf")
        self.internal_root = str(Path.home())
        self.usb_root = "/media"
        self.source = "/media"
        self.destination = ""
        self.apps = []
        self.selected = 0
        self.message = "Internal target: ~/games. B switches to USB source roots."
        self.message_color = MUTED
        self.scroll = 0
        self.buttons = {}
        self.url_mode = False
        self.url_text = ""
        self.download_busy = False
        self.download_result = None

    def text(self, surface, value, pos, size=22, color=TEXT, anchor="topleft"):
        self.game.text(value, pos, size, color, "Medium", anchor)

    def button(self, surface, key, label, rect, enabled=True):
        r = pygame.Rect(rect)
        self.buttons[key] = (r, enabled)
        pygame.draw.rect(surface, PANEL_HI if enabled else PANEL, r, border_radius=12)
        col = TEXT if enabled else MUTED
        self.game.text(label, r.center, 19, col, "SemiBold", "center")

    def set_usb_root(self):
        # A fixed, documented Linux mount-root convention avoids relying on
        # an SDK folder-picker that the supplied docs do not describe.
        if self.usb_root == "/media":
            self.usb_root = "/mnt"
        else:
            self.usb_root = "/media"
        self.source = self.usb_root
        self.refresh()

    def target_root(self):
        # Ember scans each game's own directory beneath ~/games/.
        return (Path(self.internal_root) / "games").resolve()

    def refresh(self):
        self.apps = []
        try:
            root = Path(self.source)
            candidates = list(root.iterdir())
            # Also accept a USB root that already contains games/.
            if (root / "games").is_dir():
                candidates = list((root / "games").iterdir())
            for child in sorted(candidates, key=lambda p: p.name.casefold()):
                if child.is_dir():
                    info = package_info(child)
                    if info:
                        self.apps.append((child, info))
        except OSError as exc:
            self.message = f"Can't read source folder: {exc}"
            self.message_color = WARN
            return
        self.selected = min(self.selected, max(0, len(self.apps) - 1))
        self.scroll = 0
        self.message = f"Found {len(self.apps)} valid app package(s)."
        self.message_color = ACCENT if self.apps else MUTED

    def install(self):
        if not self.apps:
            self.message, self.message_color = "Choose a source and select an app first.", WARN
            return
        src, info = self.apps[self.selected]
        dst_root = self.target_root()
        try:
            dst_root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.message, self.message_color = f"Can't access USB games folder: {exc}", WARN
            return
        dst = (dst_root / info["id"]).resolve()
        if dst.parent != dst_root:
            self.message, self.message_color = "That app ID is not a safe folder name.", WARN
            return
        if dst.exists():
            self.message = f"'{info['title']}' already exists there; nothing was overwritten."
            self.message_color = WARN
            return
        try:
            shutil.copytree(src, dst)
            self.message = f"Copied {info['title']} into the chosen apps folder."
            self.message_color = ACCENT
        except OSError as exc:
            self.message = f"Copy failed: {exc}"
            self.message_color = WARN

    def start_url_prompt(self):
        self.url_mode = True
        self.url_text = ""
        self.message = "Type a direct HTTPS ZIP URL. Enter confirms; Backspace deletes."
        self.message_color = MUTED

    def begin_download(self):
        url = self.url_text.strip()
        if not url.lower().startswith("https://"):
            self.message, self.message_color = "Please use an HTTPS URL.", WARN
            return
        if self.download_busy:
            self.message, self.message_color = "A download is already in progress.", WARN
            return
        self.url_mode = False
        self.download_busy = True
        self.download_result = None
        threading.Thread(target=self.download_package, args=(url,), daemon=True).start()
        self.message, self.message_color = "Downloading and checking package...", WARN

    def download_package(self, url):
        """Fetch a ZIP, validate every path and manifest, then install atomically."""
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "EMBER-App-Shelf/1.0"})
            with urllib.request.urlopen(req, timeout=25) as response:
                if response.geturl().split(":", 1)[0].lower() != "https":
                    raise ValueError("URL redirected away from HTTPS")
                blob = response.read(64 * 1024 * 1024 + 1)
            if len(blob) > 64 * 1024 * 1024:
                raise ValueError("ZIP exceeds 64 MiB limit")
            with zipfile.ZipFile(io.BytesIO(blob)) as zf:
                infos = zf.infolist()
                if not infos or len(infos) > 2000:
                    raise ValueError("ZIP is empty or has too many files")
                total = sum(i.file_size for i in infos)
                if total > 256 * 1024 * 1024:
                    raise ValueError("Unpacked package exceeds 256 MiB")
                safe = []
                for info in infos:
                    name = info.filename.replace("\\", "/")
                    parts = Path(name).parts
                    if name.startswith("/") or ".." in parts or "" in parts:
                        raise ValueError("ZIP contains an unsafe path")
                    # Don't extract links, device nodes, or special entries.
                    mode = (info.external_attr >> 16) & 0xFFFF
                    if mode and (mode & 0o170000) not in (0, 0o100000, 0o040000):
                        raise ValueError("ZIP contains a special file")
                    safe.append((info, name))

                # Accept either package-root files or a single top-level folder.
                roots = {name.split("/", 1)[0] for _, name in safe if name}
                prefix = ""
                if len(roots) == 1:
                    candidate = next(iter(roots)) + "/"
                    if any(n == candidate + "manifest.json" for _, n in safe):
                        prefix = candidate
                files = {}
                for info, name in safe:
                    if info.is_dir():
                        continue
                    rel = name[len(prefix):] if prefix and name.startswith(prefix) else name
                    if not rel:
                        continue
                    files[rel] = zf.read(info)
            if "manifest.json" not in files:
                raise ValueError("ZIP has no manifest.json at package root")
            manifest = json.loads(files["manifest.json"].decode("utf-8"))
            app_id, title, entry = manifest.get("id"), manifest.get("title"), manifest.get("entry")
            if not all(isinstance(v, str) and v.strip() for v in (app_id, title, entry)):
                raise ValueError("Manifest needs id, title, and entry")
            if not all(ch.islower() or ch.isdigit() or ch == "-" for ch in app_id) or app_id[0] == "-" or app_id[-1] == "-":
                raise ValueError("Manifest id must use lowercase letters, numbers, and hyphens")
            if entry not in files:
                raise ValueError("Manifest entry file is missing")
            target_root = self.target_root()
            target_root.mkdir(parents=True, exist_ok=True)
            target = target_root / app_id
            if target.exists():
                raise ValueError(f"{app_id} already exists; existing files were left untouched")
            staging = target_root / ("." + app_id + ".download-staging")
            if staging.exists():
                shutil.rmtree(staging)
            staging.mkdir()
            for rel, content in files.items():
                out = (staging / rel).resolve()
                if not out.is_relative_to(staging.resolve()):
                    raise ValueError("Package path escaped staging folder")
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(content)
            # Recheck extracted package and only then make it visible.
            if package_info(staging) is None:
                raise ValueError("Downloaded package failed manifest validation")
            staging.rename(target)
            self.download_result = (True, f"Downloaded {title} into games/{app_id}/")
        except (OSError, ValueError, KeyError, json.JSONDecodeError, zipfile.BadZipFile,
                urllib.error.URLError) as exc:
            self.download_result = (False, f"Download not installed: {exc}")
        finally:
            self.download_busy = False

    def all_events(self):
        # The SDK collects each frame's events; pygame.event.get() would find
        # the queue already empty. (Older SDKs don't have events(): no keys.)
        return getattr(self.game, "events", lambda: [])()

    def key_events(self):
        return [e for e in self.all_events() if e.type == pygame.KEYDOWN]

    def handle_url_keys(self):
        for event in self.key_events():
            if event.key == pygame.K_ESCAPE:
                self.url_mode = False
            elif event.key == pygame.K_RETURN:
                self.begin_download()
            elif event.key == pygame.K_BACKSPACE:
                self.url_text = self.url_text[:-1]
            elif event.unicode and event.unicode.isprintable() and len(self.url_text) < 500:
                self.url_text += event.unicode

    def handle_keyboard(self):
        """Keyboard navigation for PCs/keyboards; gamepad mappings still work."""
        for event in self.key_events():
            if event.key in (pygame.K_UP, pygame.K_w):
                if self.apps:
                    self.selected = (self.selected - 1) % len(self.apps)
            elif event.key in (pygame.K_DOWN, pygame.K_s):
                if self.apps:
                    self.selected = (self.selected + 1) % len(self.apps)
            elif event.key in (pygame.K_RETURN, pygame.K_SPACE):
                self.install()
            elif event.key == pygame.K_u:
                self.start_url_prompt()
            elif event.key == pygame.K_r:
                self.refresh()
            elif event.key == pygame.K_b:
                self.set_usb_root()

    def activate(self, key):
        actions = {"usb": self.set_usb_root,
                   "refresh": self.refresh, "install": self.install}
        if key in actions:
            actions[key]()

    def handle_input(self):
        if self.download_result:
            ok, msg = self.download_result
            self.message, self.message_color = msg, ACCENT if ok else WARN
            self.download_result = None
            if ok:
                self.refresh()
        # While the URL box is open the keyboard types (and Esc closes the box
        # instead of quitting the app).
        self.game.typing = self.url_mode
        if self.url_mode:
            self.handle_url_keys()
            return
        self.handle_keyboard()
        for action in self.game.pressed():
            if action in ("down", "right") and self.apps:
                self.selected = (self.selected + 1) % len(self.apps)
            elif action in ("up", "left") and self.apps:
                self.selected = (self.selected - 1) % len(self.apps)
            elif action in ("a", "start"):
                self.install()
            elif action == "b":
                self.set_usb_root()
        # Optional pointer input for SDK builds that expose pygame mouse events.
        try:
            for event in [e for e in self.all_events() if e.type == pygame.MOUSEBUTTONDOWN]:
                if event.button == 1:
                    for key, (rect, enabled) in self.buttons.items():
                        if enabled and rect.collidepoint(event.pos):
                            if key.startswith("app-"):
                                self.selected = int(key[4:])
                            else:
                                self.activate(key)
        except (AttributeError, TypeError):
            pass

    def draw(self):
        s = self.game.screen
        s.fill(BG)
        self.game.text("APP SHELF", (38, 28), 42, TEXT, "Black")
        self.text(s, "Browse and copy Ember-style app folders", (40, 78), 19, MUTED)

        self.button(s, "usb", f"USB source: {self.usb_root} (toggle)", (40, 125, 260, 48))
        self.button(s, "refresh", "Refresh list", (310, 125, 155, 48), bool(self.source))
        self.button(s, "url", "Install from URL", (475, 125, 190, 48))
        self.button(s, "install", "Copy into games/", (W - 235, 125, 195, 48), bool(self.apps))

        self.text(s, "INTERNAL INSTALL TARGET  ·  USB SOURCE", (42, 192), 15, MUTED)
        self.text(s, f"{self.target_root()}/<app-id>/     source: {self.usb_root}", (42, 214), 17)

        list_rect = pygame.Rect(40, 310, W - 80, H - 390)
        pygame.draw.rect(s, PANEL, list_rect, border_radius=14)
        self.text(s, "AVAILABLE APPS", (58, 326), 15, MUTED)
        self.buttons = {k: v for k, v in self.buttons.items() if k in ("usb", "refresh", "url", "install")}
        if self.url_mode:
            shade = pygame.Surface((W, H), pygame.SRCALPHA)
            shade.fill((0, 0, 0, 210))
            s.blit(shade, (0, 0))
            box = pygame.Rect(110, H // 2 - 105, W - 220, 210)
            pygame.draw.rect(s, PANEL, box, border_radius=18)
            self.game.text("INSTALL GAME FROM HTTPS ZIP", (box.x + 26, box.y + 25), 25, TEXT, "Bold")
            self.game.text("Type URL with keyboard, then press Enter. Esc cancels.", (box.x + 26, box.y + 68), 17, MUTED, "Medium")
            shown = self.url_text[-90:] or "https://..."
            pygame.draw.rect(s, BG, (box.x + 24, box.y + 105, box.width - 48, 48), border_radius=8)
            self.game.text(shown, (box.x + 38, box.y + 116), 18, ACCENT if self.url_text else MUTED, "Medium")
            return
        if not self.apps:
            self.text(s, "No valid game folders found on this USB source.", (60, 370), 22, MUTED)
            self.text(s, "Expected <USB>/<game>/ or <USB>/games/<game>/ with manifest and entry script.", (60, 405), 17, MUTED)
        else:
            row_h = 66
            visible = max(1, (list_rect.height - 60) // row_h)
            if self.selected < self.scroll:
                self.scroll = self.selected
            if self.selected >= self.scroll + visible:
                self.scroll = self.selected - visible + 1
            for idx in range(self.scroll, min(len(self.apps), self.scroll + visible)):
                folder, info = self.apps[idx]
                y = 360 + (idx - self.scroll) * row_h
                r = pygame.Rect(54, y, W - 108, 56)
                pygame.draw.rect(s, PANEL_HI if idx == self.selected else BG, r, border_radius=10)
                self.buttons[f"app-{idx}"] = (r, True)
                self.text(s, info["title"], (70, y + 8), 20)
                self.text(s, f"{info['id']}  ·  v{info['version']}  ·  {info['runtime']}", (70, y + 33), 14, MUTED)
        self.game.text(self.message, (40, H - 52), 17, self.message_color, "Medium")
        self.game.text("Arrows/W-S: select   Enter/Space: copy   U: URL   R: refresh   B: source", (W - 40, H - 52), 15, MUTED, "Medium", "topright")

    def run(self):
        while self.game.running():
            self.handle_input()
            if self.download_busy:
                self.message = "Downloading and checking package..."
            self.draw()
            self.game.present()


if __name__ == "__main__":
    AppShelf().run()
