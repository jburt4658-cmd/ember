"""Lantern Drift: an EMBER original.

Deep in a cave, your lantern is the only light, and it's fading. Collect
fireflies to keep it burning, open the way down to the next cavern, and keep
away from the bats that hunt in the dark.

Stick / D-pad: move    A: flare (scares bats, short cooldown)
Start: pause    Start + Select: quit
"""
import math
import os
import random
import sys

sys.path.insert(0, "/opt/ember/sdk")
import ember_sdk as ember  # noqa: E402
import pygame  # noqa: E402

W, H = ember.W, ember.H
WARM, GLOW, FIREFLY = (255, 186, 90), (255, 225, 150), (200, 255, 120)
ROCK, ROCK_HI, FLOOR = (46, 40, 52), (70, 62, 78), (24, 22, 30)


def mix(c1, c2, t):
    return tuple(int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3))


def light_sprite(radius):
    """A soft circle used to cut the darkness: opaque centre, clear edge."""
    s = pygame.Surface((radius * 2, radius * 2), pygame.SRCALPHA)
    for r in range(radius, 0, -3):
        a = int(255 * (1 - (r / radius) ** 2.2))
        pygame.draw.circle(s, (0, 0, 0, a), (radius, radius), r)
    return s


class Drift:
    def __init__(self):
        self.game = ember.Game("Lantern Drift", "lantern-drift")
        self.best = self.game.load("best", 0)
        self.lights = {}
        self.dark = pygame.Surface((W, H), pygame.SRCALPHA)
        self.state = "title"
        self.level = 1
        self.new_game()

    def light(self, radius):
        radius = max(24, int(radius) // 8 * 8)
        if radius not in self.lights:
            self.lights[radius] = light_sprite(radius)
        return self.lights[radius]

    # ---------------------------------------------------------------- setup
    def new_game(self):
        self.level = 1
        self.caught = 0
        self.new_best = False
        self.start_level()

    def start_level(self):
        rnd = random.Random()
        self.px, self.py = W / 2, H / 2
        self.vx = self.vy = 0.0
        self.oil = 1.0
        self.flare = 0.0          # >0 while the flare burns
        self.cooldown = 0.0
        self.hurt = 0.0
        self.need = 5 + self.level * 2
        self.got = 0
        self.exit = None
        self.rocks = []
        for _ in range(9 + self.level):
            for _try in range(30):
                r = rnd.randint(30, 70)
                x, y = rnd.randint(r + 40, W - r - 40), rnd.randint(r + 60, H - r - 40)
                if math.hypot(x - self.px, y - self.py) > r + 120 and all(
                        math.hypot(x - a, y - b) > r + c + 30 for a, b, c in self.rocks):
                    self.rocks.append((x, y, r))
                    break
        self.flies = [self.free_spot(rnd) + [rnd.random() * 6] for _ in range(self.need + 3)]
        self.bats = []
        for _ in range(1 + self.level):
            x, y = self.free_spot(rnd, away=360)
            self.bats.append({"x": x, "y": y, "vx": 0.0, "vy": 0.0, "t": rnd.random() * 6})
        self.particles = []

    def free_spot(self, rnd, away=140):
        for _ in range(200):
            x, y = rnd.randint(60, W - 60), rnd.randint(90, H - 50)
            if math.hypot(x - self.px, y - self.py) > away and all(
                    math.hypot(x - a, y - b) > c + 24 for a, b, c in self.rocks):
                return [x, y]
        return [60.0, 90.0]

    # ---------------------------------------------------------------- logic
    def radius(self):
        base = 70 + 190 * max(0.0, self.oil)
        return base + (220 if self.flare > 0 else 0) * min(1.0, self.flare / 0.3)

    def collide_rocks(self, x, y, r):
        for a, b, c in self.rocks:
            d = math.hypot(x - a, y - b)
            if d < c + r and d > 0:
                push = (c + r - d)
                x += (x - a) / d * push
                y += (y - b) / d * push
        return max(r, min(W - r, x)), max(60 + r, min(H - r, y))

    def update(self, dt):
        g = self.game
        for a in g.pressed():
            if self.state in ("title", "over") and a in ("a", "start"):
                self.new_game()
                self.state = "play"
            elif self.state == "play":
                if a == "start":
                    self.state = "pause"
                elif a == "a" and self.cooldown <= 0:
                    self.flare, self.cooldown = 1.6, 5.0
                    for _ in range(40):
                        ang = random.random() * math.tau
                        sp = random.uniform(120, 420)
                        self.particles.append([self.px, self.py, math.cos(ang) * sp, math.sin(ang) * sp, 0.7, WARM])
            elif self.state == "pause" and a == "start":
                self.state = "play"
        if self.state != "play":
            return

        ax = (g.held("right") - g.held("left"))
        ay = (g.held("down") - g.held("up"))
        n = math.hypot(ax, ay) or 1
        self.vx += (ax / n * 1500 - self.vx * 6) * dt
        self.vy += (ay / n * 1500 - self.vy * 6) * dt
        self.px, self.py = self.collide_rocks(self.px + self.vx * dt, self.py + self.vy * dt, 16)

        self.oil -= dt * (0.028 + 0.004 * self.level)
        self.flare = max(0.0, self.flare - dt)
        self.cooldown = max(0.0, self.cooldown - dt)
        self.hurt = max(0.0, self.hurt - dt)
        rad = self.radius()

        for f in self.flies:
            f[2] += dt
            f[0] += math.cos(f[2] * 1.3) * 18 * dt
            f[1] += math.sin(f[2] * 1.7) * 18 * dt
            if math.hypot(f[0] - self.px, f[1] - self.py) < 30:
                f[0] = -999
                self.got += 1
                self.caught += 1
                self.oil = min(1.0, self.oil + 0.16)
                for _ in range(12):
                    ang = random.random() * math.tau
                    self.particles.append([self.px, self.py, math.cos(ang) * 160, math.sin(ang) * 160, 0.5, FIREFLY])
        self.flies = [f for f in self.flies if f[0] > -500]
        if self.got >= self.need and not self.exit:
            self.exit = self.free_spot(random.Random(), away=300)

        for b in self.bats:
            b["t"] += dt
            dx, dy = self.px - b["x"], self.py - b["y"]
            d = math.hypot(dx, dy) or 1
            speed = 150 + 22 * self.level
            if self.flare > 0 and d < rad + 80:
                tx, ty = -dx / d * speed * 2.2, -dy / d * speed * 2.2          # flee the flare
            elif d < rad * 1.6:
                tx, ty = dx / d * speed, dy / d * speed                          # hunt
            else:
                tx = math.cos(b["t"] * 0.9) * speed * 0.6                       # wander
                ty = math.sin(b["t"] * 1.3) * speed * 0.6
            b["vx"] += (tx - b["vx"]) * 2.5 * dt
            b["vy"] += (ty - b["vy"]) * 2.5 * dt
            b["x"], b["y"] = self.collide_rocks(b["x"] + b["vx"] * dt, b["y"] + b["vy"] * dt, 14)
            if d < 32 and self.hurt <= 0:
                self.oil -= 0.28
                self.hurt = 1.2
                self.vx, self.vy = -dx / d * 700, -dy / d * 700
                b["vx"], b["vy"] = dx / d * -500, dy / d * -500

        for p in self.particles:
            p[0] += p[2] * dt
            p[1] += p[3] * dt
            p[2] *= 0.94
            p[3] *= 0.94
            p[4] -= dt
        self.particles = [p for p in self.particles if p[4] > 0]

        if self.exit and math.hypot(self.exit[0] - self.px, self.exit[1] - self.py) < 36:
            self.level += 1
            self.start_level()
        if self.oil <= 0:
            self.state = "over"
            score = self.score()
            if score > self.best:
                self.best, self.new_best = score, True
                self.game.save("best", score)

    def score(self):
        return (self.level - 1) * 100 + self.caught * 10

    # ---------------------------------------------------------------- draw
    def draw_world(self, s, t):
        s.fill(FLOOR)
        for a, b, c in self.rocks:
            pygame.draw.circle(s, ROCK, (a, b), c)
            pygame.draw.circle(s, ROCK_HI, (a - c // 4, b - c // 4), c // 2)
            pygame.draw.circle(s, ROCK, (a - c // 6, b - c // 6), c // 2 - 4)
        if self.exit:
            x, y = self.exit
            for k in range(4):
                r = 34 - k * 7 + math.sin(t * 4 + k) * 3
                pygame.draw.circle(s, mix((30, 60, 90), (120, 220, 255), k / 3), (int(x), int(y)), int(r), 3)
        for f in self.flies:
            pulse = 0.6 + 0.4 * math.sin(f[2] * 6)
            pygame.draw.circle(s, mix((60, 90, 40), FIREFLY, pulse), (int(f[0]), int(f[1])), 5)
        for b in self.bats:
            flap = math.sin(b["t"] * 18) * 10
            x, y = int(b["x"]), int(b["y"])
            pygame.draw.polygon(s, (20, 16, 24), [(x - 26, y - 4 + flap), (x - 8, y - 6), (x, y + 6),
                                                  (x + 8, y - 6), (x + 26, y - 4 + flap), (x, y - 2)])
            pygame.draw.circle(s, (20, 16, 24), (x, y), 8)
            pygame.draw.circle(s, (255, 70, 60), (x - 3, y - 2), 2)
            pygame.draw.circle(s, (255, 70, 60), (x + 3, y - 2), 2)
        for p in self.particles:
            pygame.draw.circle(s, mix(FLOOR, p[5], min(1, p[4] * 2)), (int(p[0]), int(p[1])), 3)
        # the lantern
        x, y = int(self.px), int(self.py)
        if self.hurt <= 0 or int(t * 12) % 2 == 0:
            pygame.draw.rect(s, (90, 60, 40), (x - 10, y - 16, 20, 4), border_radius=2)
            pygame.draw.rect(s, GLOW, (x - 9, y - 12, 18, 22), border_radius=5)
            pygame.draw.rect(s, (90, 60, 40), (x - 10, y + 10, 20, 4), border_radius=2)
            pygame.draw.circle(s, (255, 255, 230), (x, y - 1), 5)

    def draw_darkness(self, s, t):
        rad = self.radius() * (1 + 0.03 * math.sin(t * 13))
        self.dark.fill((4, 3, 8, 248))
        spr = self.light(rad)
        self.dark.blit(spr, spr.get_rect(center=(int(self.px), int(self.py))), special_flags=pygame.BLEND_RGBA_SUB)
        # fireflies glow faintly through the dark, so you can find them
        small = self.light(40)
        for f in self.flies:
            self.dark.blit(small, small.get_rect(center=(int(f[0]), int(f[1]))), special_flags=pygame.BLEND_RGBA_SUB)
        if self.exit:
            big = self.light(64)
            self.dark.blit(big, big.get_rect(center=self.exit), special_flags=pygame.BLEND_RGBA_SUB)
        s.blit(self.dark, (0, 0))

    def draw(self):
        g = self.game
        s = g.screen
        t = g.time
        if self.state == "title":
            s.fill((6, 5, 10))
            if not hasattr(self, "title_glow"):
                self.title_glow = pygame.Surface((640, 640), pygame.SRCALPHA)
                for r in range(320, 0, -4):
                    a = int(70 * (1 - r / 320) ** 2)
                    pygame.draw.circle(self.title_glow, (*WARM, a), (320, 320), r)
            pulse = 1 + 0.03 * math.sin(t * 3)
            glow = pygame.transform.smoothscale(self.title_glow, (int(640 * pulse), int(640 * pulse)))
            s.blit(glow, glow.get_rect(center=(W // 2, 330)))
            g.text("LANTERN DRIFT", (W // 2, 300), 80, anchor="midtop", weight="Black")
            g.text("Press A to begin", (W // 2, 410), 28, GLOW, "SemiBold", "midtop")
            g.text("Move: stick / D-pad  ·  A: flare  ·  Start + Select: quit", (W // 2, 660), 18,
                   (170, 160, 150), "Medium", "midtop")
            if self.best:
                g.text(f"Best {self.best}", (W // 2, 456), 22, (200, 180, 150), "SemiBold", "midtop")
            return
        self.draw_world(s, t)
        self.draw_darkness(s, t)
        # HUD
        g.text(f"Cavern {self.level}", (40, 22), 28)
        msg = "Find the way down!" if self.exit else f"Fireflies {self.got}/{self.need}"
        g.text(msg, (40, 58), 20, FIREFLY if self.exit else (220, 210, 180), "SemiBold")
        bar = pygame.Rect(W - 300, 30, 240, 14)
        pygame.draw.rect(s, (40, 34, 30), bar, border_radius=7)
        fill = bar.copy()
        fill.width = max(0, int(bar.width * self.oil))
        pygame.draw.rect(s, mix((200, 70, 40), WARM, max(0, self.oil)), fill, border_radius=7)
        g.text("LIGHT", (W - 300, 50), 15, (200, 180, 150), "SemiBold")
        fl = "FLARE READY (A)" if self.cooldown <= 0 else f"Flare in {math.ceil(self.cooldown)}"
        g.text(fl, (W - 60, 50), 15, GLOW if self.cooldown <= 0 else (140, 130, 120), "SemiBold", "topright")
        if self.state in ("over", "pause"):
            shade = pygame.Surface((W, H), pygame.SRCALPHA)
            shade.fill((0, 0, 0, 170))
            s.blit(shade, (0, 0))
        if self.state == "over":
            g.text("THE LIGHT WENT OUT", (W // 2, 240), 56, anchor="midtop", weight="Black")
            g.text(str(self.score()), (W // 2, 320), 96, WARM, "Black", "midtop")
            if self.new_best:
                g.text("NEW BEST!", (W // 2, 440), 30, GLOW, "Bold", "midtop")
            g.text(f"Reached cavern {self.level}  ·  {self.caught} fireflies", (W // 2, 486), 22, (220, 210, 190), "SemiBold", "midtop")
            g.text("Press A to try again", (W // 2, 548), 26, GLOW, "SemiBold", "midtop")
        elif self.state == "pause":
            g.text("PAUSED", (W // 2, 300), 64, anchor="midtop", weight="Black")
            g.text("Start to continue  ·  Start + Select to quit", (W // 2, 390), 22, (220, 210, 190), "Medium", "midtop")

    def run(self):
        frames = int(os.environ.get("EMBER_TEST_FRAMES", "0"))
        n = 0
        while self.game.running():
            self.update(self.game.dt)
            self.draw()
            self.game.present()
            n += 1
            if frames and n >= frames:
                break


if __name__ == "__main__":
    Drift().run()
