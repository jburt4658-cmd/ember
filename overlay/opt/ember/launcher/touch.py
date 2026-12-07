"""EMBER launcher: touchscreen (and mouse) input.

Every screen registers the places that can be tapped while it draws
(self.hit(rect, select, action)); a tap selects that thing and presses A
(or the given action), exactly as if the controller had done it. Dragging
scrolls the Library and Store; a sideways swipe changes tab (on Home it
moves the carousel); a tap outside a
pop-up closes it.

SDL turns touches into mouse events in the dashboard's own 1280x720
coordinates (it scales them for the screen), so one code path handles both.
"""
import time

import scaled as pygame  # 1280x720 layout, drawn at the real resolution

W, H = 1280, 720
TAP_SLOP = 14          # px a finger may move and still count as a tap
SWIPE_MIN = 140        # px sideways for a tab-changing swipe


class TouchMixin:
    def touch_init(self):
        self.hits = []
        self.press = None

    def hit(self, rect, select=None, action="a"):
        """Register a tappable area for the frame being drawn. select(): make it
        the current choice; action: the button a tap then presses (None: none)."""
        self.hits.append((pygame.Rect(rect), select, action))

    def hit_modal(self, panel, outside="b"):
        """A pop-up: tapping outside closes it (B); the panel itself swallows taps."""
        if outside:
            self.hit((0, 0, W, H), None, outside)
        self.hit(panel, None, None)

    def goto_tab(self, i):
        if i != self.tab:
            self.switch_tab(i - self.tab)

    def max_scroll(self):
        items = [it for it in self.items() if getattr(it, "scroll", False)]
        if not items:
            return 0
        return max(0, max(it.rect.bottom for it in items) - (H - 70))

    def touch_event(self, ev):
        """Handle a mouse/touch event; True if it was one."""
        t = ev.type
        if t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP, pygame.MOUSEMOTION):
            # Events come in real pixels; the layout is in 1280x720 units.
            k = pygame.scale()
            ev = pygame.event.Event(t, dict(ev.dict, pos=(ev.pos[0] / k, ev.pos[1] / k)))
        if t == pygame.MOUSEBUTTONDOWN and ev.button == 1:
            self.press = {"pos": ev.pos, "t": time.monotonic(), "drag": False,
                          "scroll": self.scroll_target, "swipe": None}
            return True
        if t == pygame.MOUSEMOTION and self.press:
            p = self.press
            dx, dy = ev.pos[0] - p["pos"][0], ev.pos[1] - p["pos"][1]
            if not p["drag"] and (abs(dx) > TAP_SLOP or abs(dy) > TAP_SLOP):
                p["drag"] = True
                p["swipe"] = abs(dx) > abs(dy)
            if p["drag"] and p["swipe"] and self.tab == 0 and not self.modal and not self.setup \
                    and 90 < p["pos"][1] < 520:
                # Home: the carousel follows the finger.
                p["carousel"] = True
                self.home_drag(dx)
            elif p["drag"] and not p["swipe"] and self.modal and self.modal.get("kind") == "list":
                # Drag a list: one row per 56 px.
                m = self.modal
                start = p.setdefault("list_sel", m["sel"])
                m["sel"] = max(0, min(len(m["items"]) - 1, start - int(dy / 56)))
                self.dirty = True
            elif p["drag"] and not p["swipe"] and not self.modal and not self.setup and self.tab in (1, 2):
                self.scroll_target = max(0, min(self.max_scroll(), p["scroll"] - dy))
                self.scroll = self.scroll_target
                self.dirty = True
            return True
        if t == pygame.MOUSEBUTTONUP and ev.button == 1 and self.press:
            p, self.press = self.press, None
            dx = ev.pos[0] - p["pos"][0]
            if p.get("carousel"):
                self.home_drag(dx, done=True)
                return True
            if p["drag"]:
                if p["swipe"] and abs(dx) > SWIPE_MIN and not self.modal and not self.setup:
                    self.switch_tab(-1 if dx > 0 else 1)
                    self.dirty = True
                return True
            self.tap(ev.pos)
            return True
        if t == pygame.MOUSEWHEEL and not self.modal and self.tab in (1, 2):
            self.scroll_target = max(0, min(self.max_scroll(), self.scroll_target - ev.y * 80))
            self.dirty = True
            return True
        return t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP, pygame.MOUSEMOTION,
                     getattr(pygame, "FINGERDOWN", -1), getattr(pygame, "FINGERUP", -1),
                     getattr(pygame, "FINGERMOTION", -1))

    def tap(self, pos):
        for rect, select, action in reversed(self.hits):
            if rect.collidepoint(pos):
                if select:
                    select()
                if action:
                    self.on_action(action)
                self.dirty = True
                return True
        return False
