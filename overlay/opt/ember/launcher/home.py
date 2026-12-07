"""EMBER launcher: the Home screen, a handheld carousel.

    [ status bar: logo ............................ wifi  pad  date time ]

         ( cover )  (  SELECTED COVER  )  ( cover )  ( cover )

                    Title · system          [A  Play]

               ( Store )  ( Library )  ( Settings )  ( Power )

Two rows: the carousel of games (recently played first) and the dock. Left /
right moves along a row, up / down between them, A opens. Touch: tap a cover
to bring it to the middle, tap it again (or Play) to start it; swipe the
carousel; tap a dock button.
"""
import math
import time

import scaled as pygame

W, H = 1280, 720
TEXT = (240, 236, 232)
TEXT_DIM = (160, 152, 146)
TEXT_FAINT = (105, 99, 95)
EMBER = (255, 112, 40)
EMBER_HOT = (255, 170, 60)
DARK = (25, 20, 18)

BIG = (480, 300)                 # the selected cover (16:10, like the cover art)
SMALL_SCALE = 0.56               # covers either side
CY = 258                         # carousel centre line
FIRST_GAP = 400                  # centre of the selected cover to its neighbours
GAP = 285                        # between further covers
DOCK_Y = 578
DOCK = [("store", "Store"), ("library", "Library"), ("settings", "Settings"), ("power", "Power")]
MAX_RECENT, MAX_MORE = 12, 12


class HomeMixin:
    # -------------------------------------------------------------- items ----
    def build_home_carousel(self):
        """Carousel items first (focus index = position), then the dock."""
        Item = self.item_class
        recent = self.recent_games()[:MAX_RECENT]
        seen = {g["path"] for g in recent}
        more = [g for g in self.games if g["path"] not in seen]
        more.sort(key=lambda g: (g["system"] != "ember", g["title"].lower()))   # originals first
        shown = recent + more[:MAX_MORE]
        items = [Item((0, 0, 1, 1), "carousel", {"game": g}, scroll=False) for g in shown]
        if not shown:
            items.append(Item((0, 0, 1, 1), "carousel_store", {}, scroll=False))
        elif len(self.games) > len(shown):
            items.append(Item((0, 0, 1, 1), "carousel_all", {"n": len(self.games)}, scroll=False))
        self.n_carousel = len(items)
        for i, (key, label) in enumerate(DOCK):
            x = W // 2 + (i - (len(DOCK) - 1) / 2) * 136
            items.append(Item((x - 34, DOCK_Y - 34, 68, 68), "dock", {"key": key, "label": label}, scroll=False))
        if not hasattr(self, "carousel_pos"):
            self.carousel_pos = 0.0
        return items

    def home_sel(self):
        n = self.n_carousel
        return self.focus[0] if self.focus[0] < n else min(getattr(self, "last_carousel", 0), n - 1)

    def home_selected_game(self):
        items = self.pages.get(0) or []
        i = self.home_sel()
        if 0 <= i < len(items) and items[i].kind == "carousel":
            return items[i].data["game"]
        return None

    # --------------------------------------------------------- navigation ----
    def home_nav(self, a):
        n = self.n_carousel
        f = self.focus[0]
        on_dock = f >= n
        if a in ("left", "right"):
            step = -1 if a == "left" else 1
            if on_dock:
                self.focus[0] = n + (f - n + step) % len(DOCK)
            else:
                self.focus[0] = max(0, min(n - 1, f + step))
        elif a == "down" and not on_dock:
            self.last_carousel = f
            self.focus[0] = n + getattr(self, "last_dock", 1)
        elif a == "up" and on_dock:
            self.last_dock = f - n
            self.focus[0] = getattr(self, "last_carousel", 0)
        if self.focus[0] < n:
            self.last_carousel = self.focus[0]

    def home_activate(self, it):
        k = it.kind
        if k == "carousel":
            self.launch(it.data["game"])     # (returns when the game quits)
            self.matrix_key = None           # the panel showed the game: draw the cover again
        elif k == "carousel_store":
            self.goto_tab(2)
        elif k == "carousel_all":
            self.open_library()
        elif k == "dock":
            key = it.data["key"]
            if key == "store":
                self.goto_tab(2)
            elif key == "library":
                self.open_library()
            elif key == "settings":
                self.goto_tab(3)
            elif key == "power":
                self.power_menu()
        else:
            return False
        return True

    def open_library(self):
        self.lib_filter = None
        self.build()
        self.goto_tab(1)
        self.focus[1] = self.n_chips if self.games else 0
        self.ensure_visible()

    def home_animate(self):
        """Slide the carousel towards the selection. True while moving."""
        target = float(self.home_sel())
        if getattr(self, "carousel_drag", None) is not None:
            return True
        if abs(self.carousel_pos - target) > 0.002:
            self.carousel_pos += (target - self.carousel_pos) * 0.22
            return True
        self.carousel_pos = target
        return False

    # Touch: dragging the carousel sideways.
    def home_drag(self, dx, done=False):
        if getattr(self, "carousel_drag", None) is None:
            self.carousel_drag = self.carousel_pos
        pos = self.carousel_drag - dx / FIRST_GAP
        self.carousel_pos = max(-0.4, min(self.n_carousel - 0.6, pos))
        if done:
            self.focus[0] = self.last_carousel = int(round(max(0, min(self.n_carousel - 1, self.carousel_pos))))
            self.carousel_drag = None
        self.dirty = True

    # ------------------------------------------------------------ drawing ----
    @staticmethod
    def offset_x(d):
        a = abs(d)
        x = a * FIRST_GAP if a < 1 else FIRST_GAP + (a - 1) * GAP
        return W / 2 + (x if d >= 0 else -x)

    def cover_surface(self, it, size):
        """Cover art for a carousel item at (quantised) size, cached."""
        w, h = size
        key = ("carousel", it.kind, it.data.get("game", {}).get("path"), w, h)
        surf = self.art_cache.get(key)
        if surf is not None:
            return surf
        if it.kind == "carousel":
            surf = self.game_art(it.data["game"], (w, h), hero=True)
        else:
            surf = pygame.Surface((w, h), pygame.SRCALPHA)
            self.draw_panel(surf, pygame.Rect(0, 0, w, h), (70, 44, 34), (34, 28, 28), 18)
            pygame.draw.rect(surf, (90, 74, 68), (0, 0, w, h), 2, border_radius=18)
            k = w / BIG[0]
            if it.kind == "carousel_store":
                bx, by = w / 2 - 34 * k, h / 2 - 70 * k
                pygame.draw.rect(surf, EMBER, (bx, by + 16 * k, 68 * k, 52 * k), border_radius=int(8 * k))
                pygame.draw.arc(surf, EMBER_HOT, (bx + 16 * k, by - 4 * k, 36 * k, 40 * k), 0, 3.14, max(1, int(5 * k)))
                big = self.fonts.render("Get games", max(12, int(40 * k)), TEXT, "ExtraBold")
            else:
                for i in range(4):
                    pygame.draw.rect(surf, EMBER if i == 0 else TEXT_DIM,
                                     (w / 2 - 34 * k + (i % 2) * 38 * k, h / 2 - 76 * k + (i // 2) * 38 * k, 30 * k, 30 * k),
                                     border_radius=int(6 * k))
                big = self.fonts.render(f"All {it.data['n']} games", max(12, int(36 * k)), TEXT, "ExtraBold")
            surf.blit(big, big.get_rect(midtop=(w / 2, h / 2 + 18 * k)))
        if len(self.art_cache) > 400:
            self.art_cache.clear()
        self.art_cache[key] = surf
        return surf

    def draw_home(self, s, dx):
        items = self.pages[0]
        n = self.n_carousel
        sel = self.home_sel()
        on_dock = self.focus[0] >= n
        pos = self.carousel_pos
        t = time.monotonic()

        # Covers, furthest first so the selected one is on top.
        order = sorted(range(n), key=lambda i: -abs(i - pos))
        for i in order:
            d = i - pos
            if abs(d) > 3.2:
                continue
            k = 1 - (1 - SMALL_SCALE) * min(1.0, abs(d))
            k = round(k * 25) / 25                       # a few sizes only (cached art)
            w, h = int(BIG[0] * k), int(BIG[1] * k)
            cx = self.offset_x(d) + dx
            r = pygame.Rect(0, 0, w, h)
            r.center = (int(cx), CY + int((1 - k) * 30))
            it = items[i]
            focused = i == sel and not on_dock and abs(d) < 0.5
            lift = 1.0 if focused else 0.0
            self.blit_shadow(s, r, 18, lift)
            cover = self.cover_surface(it, (w, h))
            if abs(d) > 2.2:
                cover = cover.copy()
                cover.set_alpha(int(255 * max(0.0, 3.2 - abs(d))))
            s.blit(cover, r)
            if focused:
                pulse = 0.5 + 0.5 * math.sin(t * 3)
                pygame.draw.rect(s, (255, 244, 236), r.inflate(14, 14), 4, border_radius=24)
                pygame.draw.rect(s, EMBER, r.inflate(22, 22), 2 if pulse < 0.5 else 3, border_radius=28)
            # Touch: tap a cover to bring it to the middle; tap the middle one to start it.
            if i == sel:
                self.hit(r, (lambda: self.focus.__setitem__(0, sel)))
            else:
                self.hit(r, (lambda i=i: (self.focus.__setitem__(0, i), setattr(self, "last_carousel", i))), None)

        # The selected game's name, what it is, and Play.
        it = items[sel] if 0 <= sel < n else None
        ty = CY + BIG[1] // 2 + 24
        if it is not None:
            if it.kind == "carousel":
                g = it.data["game"]
                title = g["title"]
                recent = any(r["path"] == g["path"] for r in self.recents.recent[:1])
                sub = ("Continue  ·  " if recent else "") + self.system_label(g["system"])
                play = "Play"
            elif it.kind == "carousel_store":
                title, sub, play = "Welcome", "Free games are waiting in the Store", "Store"
            else:
                title, sub, play = "Your library", "Every game on this console", "Open"
            lx = W // 2 - BIG[0] // 2 + dx
            bw = self.fonts.get(20, "Bold").size(play)[0] + 84
            room = BIG[0] - bw - 20
            f = self.fonts.get(32, "ExtraBold")
            if f.size(title)[0] > room:
                while title and f.size(title + "…")[0] > room:
                    title = title[:-1]
                title = title.rstrip() + "…"
            self.text(s, title, (lx, ty - 4), 32, TEXT, "ExtraBold")
            self.text(s, sub, (lx, ty + 38), 17, EMBER_HOT if sub.startswith("Continue") else TEXT_DIM, "SemiBold")
            b = pygame.Rect(W // 2 + BIG[0] // 2 - bw + dx, ty + 2, bw, 52)
            hot = not on_dock
            pygame.draw.rect(s, (245, 240, 235) if hot else (60, 55, 54), b, border_radius=26)
            self.draw_button_glyph(s, "A", (b.left + 14, b.centery))
            self.text(s, play, (b.left + 48, b.centery), 20, DARK if hot else TEXT, "Bold", "midleft")
            self.hit(b, (lambda: self.focus.__setitem__(0, sel)))

        # Dock.
        for j, (key, label) in enumerate(DOCK):
            dit = items[n + j]
            r = dit.rect.move(dx, 0)
            focused = on_dock and self.focus[0] == n + j
            grow = 1.12 if focused else 1.0
            rr = int(34 * grow)
            c = r.center
            self.blit_shadow(s, pygame.Rect(c[0] - rr, c[1] - rr, rr * 2, rr * 2), rr, 1.0 if focused else 0.0)
            pygame.draw.circle(s, (66, 60, 58) if not focused else (84, 74, 70), c, rr)
            pygame.draw.circle(s, (96, 88, 84) if not focused else EMBER, c, rr, 2 if not focused else 4)
            self.draw_dock_glyph(s, key, c)
            if key == "settings" and self.update_available:
                pygame.draw.circle(s, EMBER, (c[0] + 24, c[1] - 24), 8)
            self.text(s, label, (c[0], c[1] + 52), 15, TEXT if focused else TEXT_DIM, "Bold" if focused else "SemiBold",
                      "center")
            self.hit(pygame.Rect(c[0] - 56, c[1] - 44, 112, 108),
                     (lambda j=j: self.focus.__setitem__(0, n + j)))

    def draw_dock_glyph(self, s, key, c):
        x, y = c
        col = TEXT
        if key == "store":
            pygame.draw.rect(s, EMBER, (x - 17, y - 8, 34, 26), border_radius=5)
            pygame.draw.arc(s, EMBER_HOT, (x - 9, y - 20, 18, 22), 0, 3.14, 3)
        elif key == "library":
            for i in range(4):
                pygame.draw.rect(s, EMBER if i == 0 else col, (x - 16 + (i % 2) * 18, y - 16 + (i // 2) * 18, 14, 14),
                                 border_radius=3)
        elif key == "settings":
            for i, h in enumerate((-8, 6, -2)):
                xx = x - 14 + i * 14
                pygame.draw.line(s, TEXT_DIM, (xx, y - 18), (xx, y + 18), 3)
                pygame.draw.circle(s, EMBER, (xx, y + h), 6)
        elif key == "power":
            pygame.draw.arc(s, col, (x - 17, y - 15, 34, 34), 2.1, 7.3, 4)
            pygame.draw.line(s, col, (x, y - 20), (x, y - 2), 4)
