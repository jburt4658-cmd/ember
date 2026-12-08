"""Ember Roll: an EMBER original for the EMBER Motion Controller.

Tilt the controller to roll the ember around the arena and catch the sparks
before time runs out. The arena is on the controller's LED panel too.
Shake to start a new round. Each round starts with a short "get ready": hold
the controller however is comfortable, and that counts as level.

No motion controller? The left stick or the arrow keys tilt the arena, and A
starts a new round.
"""
import math
import random
import sys

sys.path.insert(0, "/opt/ember/sdk")
import ember_sdk as ember  # noqa: E402
import pygame  # noqa: E402

W, H = ember.W, ember.H
ROUND = 45.0
READY = 1.5                                   # "get ready" before a round (then: calibrate)
ARENA = pygame.Rect(240, 60, 800, 600)        # square-ish play area on the TV
GRID = 32                                     # the LED panel is 32 x 32
EMBER, HOT, SPARK = (255, 112, 40), (255, 190, 70), (120, 220, 255)


class Roll:
    def __init__(self, game):
        self.game = game
        self.best = game.load("best", 0)
        self.reset()

    def reset(self):
        self.x, self.y, self.vx, self.vy = 0.5, 0.5, 0.0, 0.0
        self.score, self.time_left = 0, ROUND
        self.over = False
        self.trail = []
        self.ready = READY
        self.new_spark()

    def new_spark(self):
        while True:
            self.sx, self.sy = random.uniform(0.08, 0.92), random.uniform(0.08, 0.92)
            if math.hypot(self.sx - self.x, self.sy - self.y) > 0.3:
                break

    def tilt(self):
        m = self.game.motion
        if m.connected:
            tx, ty = m.tilt
            return tx, -ty            # tip forward = roll up the screen
        g = self.game
        return ((g.held("right") - g.held("left")) * 0.7, (g.held("down") - g.held("up")) * 0.7)

    def update(self, dt):
        for gesture in self.game.motion.gestures():
            if gesture == "shake" or (self.over and gesture in ("tap", "double_tap")):
                self.reset()
        if self.over:
            if "a" in self.game.pressed() or "start" in self.game.pressed():
                self.reset()
            return
        if self.ready > 0:
            self.ready -= dt
            if self.ready <= 0 and self.game.motion.connected:
                self.game.motion.calibrate()      # however it's held now is level
            return
        tx, ty = self.tilt()
        self.vx = (self.vx + tx * 1.6 * dt) * (1 - 1.2 * dt)
        self.vy = (self.vy + ty * 1.6 * dt) * (1 - 1.2 * dt)
        self.x += self.vx * dt
        self.y += self.vy * dt
        for axis in ("x", "y"):       # bounce off the walls
            v = getattr(self, axis)
            if v < 0.03 or v > 0.97:
                setattr(self, axis, min(max(v, 0.03), 0.97))
                setattr(self, "v" + axis, -getattr(self, "v" + axis) * 0.55)
        self.trail = (self.trail + [(self.x, self.y)])[-18:]
        if math.hypot(self.sx - self.x, self.sy - self.y) < 0.055:
            self.score += 1
            self.new_spark()
        self.time_left -= dt
        if self.time_left <= 0:
            self.time_left, self.over = 0, True
            if self.score > self.best:
                self.best = self.score
                self.game.save("best", self.best)

    # ------------------------------------------------------------- drawing --
    def to_screen(self, x, y):
        return ARENA.left + x * ARENA.width, ARENA.top + y * ARENA.height

    def draw(self):
        s, g = self.game.screen, self.game
        s.fill((14, 12, 20))
        pygame.draw.rect(s, (30, 26, 34), ARENA, border_radius=24)
        pygame.draw.rect(s, (60, 50, 60), ARENA, 3, border_radius=24)
        t = g.time
        sx, sy = self.to_screen(self.sx, self.sy)
        pygame.draw.circle(s, SPARK, (int(sx), int(sy)), int(14 + 3 * math.sin(t * 8)))
        for i, (x, y) in enumerate(self.trail):
            px, py = self.to_screen(x, y)
            pygame.draw.circle(s, (120, 50, 20), (int(px), int(py)), 4 + i)
        ex, ey = self.to_screen(self.x, self.y)
        pygame.draw.circle(s, EMBER, (int(ex), int(ey)), 26)
        pygame.draw.circle(s, HOT, (int(ex), int(ey)), 14)
        g.text(f"{self.score}", (60, 60), 72, HOT)
        g.text("sparks", (60, 140), 22, (170, 160, 150), "SemiBold")
        g.text(f"{math.ceil(self.time_left)}", (W - 60, 60), 72, (240, 236, 232), anchor="topright")
        g.text(f"best {self.best}", (W - 60, 140), 22, (170, 160, 150), "SemiBold", anchor="topright")
        how = "Tilt to roll  ·  shake for a new round" if g.motion.connected else "Stick or arrows to roll  ·  A: new round"
        g.text(how, (W // 2, H - 30), 20, (120, 112, 106), "SemiBold", anchor="center")
        if self.ready > 0 and not self.over:
            g.text("Get ready", (W // 2, H // 2 - 40), 80, (240, 236, 232), anchor="center")
            if g.motion.connected:
                g.text("Hold it however is comfortable: that's level", (W // 2, H // 2 + 36), 26, HOT, anchor="center")
        if self.over:
            g.text("Time!", (W // 2, H // 2 - 40), 96, (240, 236, 232), anchor="center")
            g.text(f"{self.score} sparks", (W // 2, H // 2 + 40), 36, HOT, anchor="center")

    def draw_leds(self):
        m = self.game.motion
        if not m.connected:
            return
        leds = m.leds
        if self.over:
            leds.fill((40, 10, 0))
            leds.text(4 if self.score < 10 else 1, 12, str(self.score), HOT, 1)
        elif self.ready > 0:
            leds.fill((6, 4, 8))
            n = math.ceil(self.ready / READY * 3)      # 3 2 1 dots
            for i in range(n):
                leds.rect(9 + i * 6, 15, 3, 3, HOT)
        else:
            leds.fill((6, 4, 8))
            sx, sy = int(self.sx * (GRID - 1)), int(self.sy * (GRID - 1))
            leds.rect(sx - 1, sy - 1, 3, 3, SPARK)
            ex, ey = int(self.x * (GRID - 1)), int(self.y * (GRID - 1))
            leds.rect(ex - 1, ey - 1, 3, 3, EMBER)
            leds.pixel(ex, ey, HOT)
            # Time left along the top edge.
            leds.rect(0, 0, int(GRID * self.time_left / ROUND), 1, (90, 60, 30))
        leds.show()


def main():
    game = ember.Game("Ember Roll")
    roll = Roll(game)
    frame = 0
    while game.running():
        roll.update(game.dt)
        roll.draw()
        frame += 1
        if frame % 3 == 0:          # the LED panel at 20 frames a second
            roll.draw_leds()
        game.present()


if __name__ == "__main__":
    main()
