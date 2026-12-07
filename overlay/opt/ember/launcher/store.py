"""EMBER launcher: the Store tab (browse, install, update, uninstall games).

Mixed into the App class in ember.py. Talks to /usr/local/bin/ember-store,
which fetches the signed catalog and installs games into ~/games.
"""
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
DARK_TEXT = (25, 20, 18)
STORE_TAB = 2
STORE = "/usr/local/bin/ember-store"


def newer(a, b):
    """Is version a newer than b? ("1.10" > "1.9")"""
    def parts(v):
        return [int(p) if p.isdigit() else p for p in str(v).replace("-", ".").split(".")]
    try:
        return parts(a) > parts(b)
    except TypeError:
        return str(a) != str(b)


class StoreMixin:
    def store_init(self):
        self.store = {"state": "idle", "games": [], "error": "", "fetched": 0.0}
        self.store_covers = {}

    # ------------------------------------------------------------- catalog
    def store_refresh(self, force=False):
        st = self.store
        if st["state"] == "loading":
            return
        if not force and st["state"] == "ready" and time.time() - st["fetched"] < 600:
            return
        st["state"] = "loading"

        def done(rc, lines):
            res = {}
            for line in reversed(lines):
                if line.strip().startswith("{"):
                    try:
                        import json
                        res = json.loads(line)
                        break
                    except ValueError:
                        pass
            if res.get("error") or not res:
                st.update(state="error", error=res.get("error") or "Couldn't open the store")
            else:
                st.update(state="ready", games=res.get("games", []), fetched=time.time(), error="",
                          credits=int(res.get("credits") or 0), backer=bool(res.get("backer")))
            self.build()
            want = getattr(self, "store_pending_open", None)
            if want:
                self.store_pending_open = None
                g = next((x for x in st["games"] if x["id"] == want), None)
                if g and not self.modal:
                    self.open_store_game(g)

        self.run_task([STORE, "catalog"], on_done=done)

    def open_store_item(self, item_id):
        """Jump to an item's store page (e.g. the Retro app), loading the store if needed."""
        self.tab, self.tab_anim = STORE_TAB, 0.0
        self.scroll = self.scroll_target = 0.0
        g = next((x for x in self.store["games"] if x["id"] == item_id), None)
        if g:
            self.open_store_game(g)
        else:
            self.store_pending_open = item_id
            self.store_refresh(force=self.store["state"] != "loading")

    def store_status(self, g):
        if g.get("paid") and not g.get("owned") and not g.get("installed"):
            return "claim" if self.store.get("credits", 0) > 0 else "locked"
        if not g.get("installed"):
            return "get"
        if newer(g.get("version", ""), g["installed"]):
            return "update"
        return "installed"

    def build_store(self):
        Item = self.item_class
        items = []
        for i, g in enumerate(self.store["games"]):
            r, c = divmod(i, 3)
            items.append(Item((60 + c * 393, 150 + r * 254, 377, 236), "storegame", {"g": g}))
        return items

    def store_cover(self, g, size):
        key = (g.get("cover_path"), size)
        if key not in self.store_covers:
            surf = None
            if g.get("cover_path"):
                try:
                    img = pygame.image.load(g["cover_path"])
                    iw, ih = img.get_size()
                    scale = max(size[0] / iw, size[1] / ih)
                    img = pygame.transform.smoothscale(img, (int(iw * scale) + 1, int(ih * scale) + 1))
                    surf = pygame.Surface(size)
                    surf.blit(img, ((size[0] - img.get_width()) // 2, (size[1] - img.get_height()) // 2))
                except pygame.error:
                    surf = None
            if surf is None:
                surf = pygame.Surface(size)
                for y in range(size[1]):
                    t = y / size[1]
                    pygame.draw.line(surf, (int(90 - 60 * t), int(46 - 30 * t), int(36 - 24 * t)), (0, y), (size[0], y))
                big = self.fonts.render(g.get("title", "?")[:1].upper(), int(size[1] * 0.8), (140, 80, 60), "Black")
                surf.blit(big, big.get_rect(center=(size[0] * 0.7, size[1] / 2)))
            out = pygame.Surface(size, pygame.SRCALPHA)
            out.blit(surf, (0, 0))
            mask = pygame.Surface(size, pygame.SRCALPHA)
            pygame.draw.rect(mask, (255, 255, 255, 255), (0, 0, *size), border_radius=14)
            out.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
            self.store_covers[key] = out
        return self.store_covers[key]

    # -------------------------------------------------------------- drawing
    def draw_store_header(self, s, dx):
        if self.store.get("credits", 0) > 0:
            self.text(s, "Kickstarter backer: choose 1 paid game free (look for FREE FOR BACKERS)", (60 + dx, 104), 20,
                      EMBER_HOT, "Bold")
        else:
            self.text(s, "Games made for EMBER", (60 + dx, 104), 20, TEXT_DIM, "SemiBold")
        st = self.store
        if st["state"] == "loading" and not st["games"]:
            self.text(s, "Opening the store…", (W // 2, 330), 26, TEXT_DIM, "Medium", "midtop")
        elif st["state"] == "error" and not st["games"]:
            self.text(s, "Couldn't open the store", (W // 2, 300), 30, TEXT, "Bold", "midtop")
            err = st["error"]
            if any(k in err for k in ("urlopen", "resolution", "Name or service", "unreachable", "timed out")):
                err = "No internet connection. Settings  ›  Network to connect."
            self.text(s, err[:90], (W // 2, 346), 20, TEXT_DIM, "Regular", "midtop")
            self.text(s, "Press Y to try again", (W // 2, 386), 20, EMBER_HOT, "SemiBold", "midtop")
        elif st["state"] == "ready" and not st["games"]:
            self.text(s, "No games in the store yet", (W // 2, 330), 26, TEXT_DIM, "Medium", "midtop")

    def draw_store_item(self, s, it, r):
        g = it.data["g"]
        s.blit(self.store_cover(g, r.size), r)
        shade = pygame.Surface((r.width, 84), pygame.SRCALPHA)
        for y in range(84):
            pygame.draw.line(shade, (10, 8, 8, int(220 * (y / 84) ** 1.2)), (0, y), (r.width, y))
        s.blit(shade, (r.left, r.bottom - 84))
        self.text(s, g.get("title", ""), (r.left + 18, r.bottom - 54), 22, TEXT, "Bold")
        self.text(s, g.get("genre", "") or g.get("author", ""), (r.left + 18, r.bottom - 26), 15, TEXT_DIM, "SemiBold")
        status = self.store_status(g)
        label, col = {"get": ("FREE APP" if g.get("kind") == "app" else ("OWNED" if g.get("paid") else "FREE"), EMBER),
                      "update": ("UPDATE", EMBER_HOT), "installed": ("INSTALLED", PANEL_HI),
                      "claim": ("FREE FOR BACKERS", EMBER_HOT),
                      "locked": (f"£{g.get('price', '')}", EMBER)}[status]
        f = self.fonts.get(14, "Bold")
        bw = f.size(label)[0] + 22
        badge = pygame.Rect(r.right - bw - 16, r.bottom - 44, bw, 26)
        pygame.draw.rect(s, col, badge, border_radius=13)
        self.text(s, label, badge.center, 14, DARK_TEXT if status != "installed" else TEXT, "Bold", "center")

    # --------------------------------------------------------------- detail
    def open_store_game(self, g):
        self.modal = {"kind": "storegame", "g": g, "sel": 0, "busy": False, "pct": 0, "step": ""}

    def store_buttons(self, m):
        status = self.store_status(m["g"])
        if status == "claim":
            return [("Claim as your free game", "claim")]
        if status == "locked":
            return [(f"£{m['g'].get('price', '')}  ·  Coming soon", "soon")]
        if status == "get":
            return [("Install", "install")]
        play = "Open" if m["g"].get("kind") == "app" else "Play"
        if status == "update":
            return [("Update", "install"), (play, "play"), ("Uninstall", "remove")]
        return [(play, "play"), ("Uninstall", "remove")]

    def store_action(self, a):
        m = self.modal
        if m.get("busy"):
            return
        buttons = self.store_buttons(m)
        if a in ("up", "left"):
            m["sel"] = (m["sel"] - 1) % len(buttons)
        elif a in ("down", "right"):
            m["sel"] = (m["sel"] + 1) % len(buttons)
        elif a in ("b", "start"):
            self.modal = None
        elif a == "a":
            what = buttons[min(m["sel"], len(buttons) - 1)][1]
            g = m["g"]
            if what == "install":
                self.store_install(m)
            elif what == "soon":
                self.show_toast("Buying games is coming soon")
            elif what == "claim":
                self.modal = {"title": f"Claim {g['title']}?",
                              "lines": ["This is your Kickstarter backer reward.",
                                        "You can choose one game, and you can't change it later."],
                              "options": [("Cancel", lambda: self.open_store_game(g)),
                                          ("Claim it", lambda: self.store_claim(g))], "sel": 0}
            elif what == "play" and g.get("kind") == "app":
                self.modal = None
                if g["id"] == "retro":
                    self.show_retro()
            elif what == "play":
                game = next((x for x in self.games if x["system"] == "ember" and x.get("id") == g["id"]), None)
                self.modal = None
                if game:
                    self.launch(game)
                else:
                    self.show_toast("Couldn't find the installed game: try Rescan games")
            elif what == "remove":
                m["confirm"] = True
                self.modal = {"title": f"Uninstall {g['title']}?", "lines": ["Your saves are kept if you install it again."],
                              "options": [("Cancel", lambda: self.open_store_game(g)),
                                          ("Uninstall", lambda: self.store_remove(g))], "sel": 0, "danger": 1}

    def store_install(self, m):
        g = m["g"]
        m.update(busy=True, pct=0, step="Starting")

        def on_line(line):
            if line.startswith("PROGRESS "):
                parts = line.split(" ", 2)
                if len(parts) > 1 and parts[1].isdigit():
                    m["pct"] = int(parts[1])
                m["step"] = parts[2] if len(parts) > 2 else m.get("step", "")

        def on_done(rc, lines):
            m["busy"] = False
            if rc == 0 and "DONE" in lines:
                g["installed"] = g.get("version")
                self.rescan()
                self.show_toast(f"{g['title']} is installed")
                m["sel"] = 0
            else:
                err = next((l[6:] for l in reversed(lines) if l.startswith("ERROR ")), "The download stopped")
                self.show_toast(f"Couldn't install: {err[:60]}")

        self.run_task([STORE, "install", g["id"]], on_line, on_done)

    def store_claim(self, g):
        self.open_store_game(g)
        m = self.modal
        m.update(busy=True, pct=0, step="Claiming your game")

        def done(rc, lines):
            m["busy"] = False
            if rc == 0 and "DONE" in lines:
                g["owned"] = True
                self.store["credits"] = max(0, self.store.get("credits", 0) - 1)
                self.build()
                self.show_toast(f"{g['title']} is yours")
                if self.modal is m:
                    self.store_install(m)      # straight on to installing it
            else:
                err = next((l[6:] for l in reversed(lines) if l.startswith("ERROR ")), "Couldn't claim it")
                self.show_toast(err[:70])
        self.run_task([STORE, "claim", g["id"]], on_done=done)

    def store_remove(self, g):
        def done(rc, lines):
            if rc == 0:
                g["installed"] = None
                self.rescan()
                self.show_toast(f"{g['title']} was uninstalled")
            self.open_store_game(g)
        self.run_task([STORE, "remove", g["id"]], on_done=done)

    def draw_store_modal(self, s, m):
        g = m["g"]
        r = self.modal_frame(s, 1080, 560, "")
        cover = self.store_cover(g, (480, 300))
        s.blit(cover, (r.left + 36, r.top + 40))
        x = r.left + 552
        self.text(s, g.get("title", ""), (x, r.top + 40), 38, TEXT, "ExtraBold")
        size_mb = g.get("size", 0) / 1048576
        meta = "  ·  ".join(p for p in ((f"£{g['price']}" if g.get("paid") and not g.get("owned") else
                                         ("Owned" if g.get("paid") else "")), g.get("author"), g.get("genre"),
                                        f"{size_mb:.1f} MB" if size_mb >= 0.1 else "under 0.1 MB",
                                        f"v{g.get('version', '')}") if p)
        self.text(s, meta, (x, r.top + 96), 17, TEXT_DIM, "SemiBold")
        y = r.top + 136
        for ln in self.wrap_lines(g.get("description", ""), 18, r.right - x - 36, 7):
            self.text(s, ln, (x, y), 18, TEXT, "Regular")
            y += 28
        status = self.store_status(g)
        if g.get("installed"):
            note = f"Installed (v{g['installed']})" + (f"  ·  v{g['version']} available" if status == "update" else "")
            self.text(s, note, (r.left + 36, r.top + 356), 17, EMBER_HOT, "SemiBold")
        if m.get("busy"):
            bar = pygame.Rect(r.left + 36, r.bottom - 92, r.width - 72, 12)
            pygame.draw.rect(s, PANEL_HI, bar, border_radius=6)
            fill = bar.copy()
            fill.width = max(12, int(bar.width * m["pct"] / 100))
            pygame.draw.rect(s, EMBER, fill, border_radius=6)
            self.text(s, f"{m['step']}  ·  {m['pct']}%", (r.left + 36, r.bottom - 66), 17, TEXT_DIM, "SemiBold")
        else:
            bx = r.left + 36
            for i, (label, _w) in enumerate(self.store_buttons(m)):
                b = pygame.Rect(bx, r.bottom - 96, max(230, self.fonts.get(20, "Bold").size(label)[0] + 56), 54)
                sel = i == m["sel"]
                self.hit(b, (lambda i=i: m.__setitem__("sel", i)))
                hot = (226, 74, 58) if label == "Uninstall" else EMBER
                pygame.draw.rect(s, hot if sel else PANEL_HI, b, border_radius=12)
                self.text(s, label, b.center, 20, DARK_TEXT if sel else TEXT, "Bold", "center")
                bx += b.width + 16
        self.text(s, "B Back", (r.right - 36, r.bottom - 36), 16, TEXT_FAINT, "SemiBold", "topright")
