"""Ember Dash: an EMBER original.

You're a little flame running through the night. Jump over puddles and
falling rocks, grab sparks to keep your fire burning, and see how far you get.

A: jump (hold for higher, press again in the air for a double jump)
Start: pause    Start + Select: quit
"""
import math
import random
import sys
import os

sys.path.insert(0, "/opt/ember/sdk")
import ember_sdk as ember  # noqa: E402
import pygame  # noqa: E402

W, H = ember.W, ember.H
GROUND = 560
SKY_TOP, SKY_BOTTOM = (14, 12, 26), (52, 28, 40)
FLAME, FLAME_HOT, FLAME_CORE = (255, 112, 40), (255, 178, 64), (255, 240, 200)


def lerp(a, b, t):
    return a + (b - a) * t


def mix(c1, c2, t):
    return tuple(int(lerp(c1[i], c2[i], t)) for i in range(3))


class Particle:
    __slots__ = ("x", "y", "vx", "vy", "life", "max", "size", "color")

    def __init__(self, x, y, vx, vy, life, size, color):
        self.x, self.y, self.vx, self.vy = x, y, vx, vy
        self.life = self.max = life
        self.size, self.color = size, color


class Dash:
    def __init__(self):
        self.game = ember.Game("Ember Dash", "ember-dash")
        self.best = self.game.load("best", 0)
        self.sky = self.make_sky()
        self.hills = [self.make_hills(seed, col, base, amp) for seed, col, base, amp in
                      ((3, (34, 22, 44), 430, 60), (7, (26, 18, 34), 480, 45))]
        self.stars = [(random.randrange(W), random.randrange(380), random.random()) for _ in range(90)]
        self.state = "title"
        self.reset()

    # ---------------------------------------------------------------- setup
    def make_sky(self):
        s = pygame.Surface((W, H))
        for y in range(H):
            pygame.draw.line(s, mix(SKY_TOP, SKY_BOTTOM, y / H), (0, y), (W, y))
        return s

    def make_hills(self, seed, color, base, amp):
        rnd = random.Random(seed)
        s = pygame.Surface((W * 2, H), pygame.SRCALPHA)
        phase = [rnd.random() * 6 for _ in range(3)]
        pts = [(0, H)]
        for x in range(0, W * 2 + 1, 8):
            t = x / (W * 2) * math.tau
            y = base + amp * (math.sin(t * 2 + phase[0]) * 0.6 + math.sin(t * 5 + phase[1]) * 0.3
                              + math.sin(t * 11 + phase[2]) * 0.1)
            pts.append((x, y))
        pts.append((W * 2, H))
        pygame.draw.polygon(s, color, pts)
        return s

    def reset(self):
        self.y = GROUND
        self.vy = 0.0
        self.on_ground = True
        self.jumps = 0
        self.speed = 420.0
        self.dist = 0.0
        self.fuel = 1.0          # the flame's strength: sparks refill it, it slowly fades
        self.sparks = 0
        self.obstacles = []
        self.pickups = []
        self.particles = []
        self.spawn_in = 1.2
        self.pickup_in = 0.6
        self.scroll = [0.0, 0.0, 0.0]
        self.shake = 0.0
        self.paused = False
        self.new_best = False

    # ---------------------------------------------------------------- logic
    def jump(self):
        if self.on_ground or self.jumps < 2:
            self.vy = -760 if self.on_ground else -640
            self.on_ground = False
            self.jumps += 1
            for _ in range(10):
                self.emit(150, self.y, random.uniform(-160, 60), random.uniform(-60, 120), 0.4, 5, FLAME_HOT)

    def emit(self, x, y, vx, vy, life, size, color):
        if len(self.particles) < 400:
            self.particles.append(Particle(x, y, vx, vy, life, size, color))

    def spawn_obstacle(self):
        kind = random.choice(["puddle", "puddle", "rock", "rock", "drip"])
        x = W + 60
        if kind == "puddle":
            w = random.randint(70, 130)
            self.obstacles.append({"kind": kind, "x": x, "w": w, "h": 16, "y": GROUND})
        elif kind == "rock":
            s = random.randint(44, 66)
            self.obstacles.append({"kind": kind, "x": x, "w": s, "h": s, "y": GROUND})
        else:  # a water drip falling from above
            self.obstacles.append({"kind": kind, "x": x + 200, "w": 26, "h": 36, "y": -40,
                                   "vy": 0.0, "target": GROUND})
        gap = max(0.55, 1.35 - self.dist / 9000) * random.uniform(0.85, 1.4)
        self.spawn_in = gap

    def hit_box(self):
        return pygame.Rect(150 - 20, int(self.y) - 54, 40, 50)

    def update(self, dt):
        g = self.game
        for a in g.pressed():
            if self.state == "title" and a in ("a", "start"):
                self.state = "play"
                self.reset()
            elif self.state == "over" and a in ("a", "start"):
                self.state = "play"
                self.reset()
            elif self.state == "play":
                if a == "start":
                    self.paused = not self.paused
                elif a == "a" and not self.paused:
                    self.jump()
        if self.state != "play" or self.paused:
            self.update_particles(dt)
            return

        # Variable jump height: let go of A early for a short hop.
        gravity = 2300 if (self.vy < 0 and not g.held("a")) else 1700
        self.vy += gravity * dt
        self.y += self.vy * dt
        if self.y >= GROUND:
            if not self.on_ground and self.vy > 500:
                for _ in range(8):
                    self.emit(150, GROUND, random.uniform(-200, 200), random.uniform(-200, -40), 0.35, 4, FLAME)
            self.y, self.vy, self.on_ground, self.jumps = GROUND, 0, True, 0

        self.speed = min(980, 420 + self.dist / 18)
        move = self.speed * dt
        self.dist += move
        for i, f in enumerate((0.15, 0.35, 1.0)):
            self.scroll[i] = (self.scroll[i] + move * f) % (W * 2)

        self.fuel -= dt * 0.035
        self.spawn_in -= dt
        if self.spawn_in <= 0:
            self.spawn_obstacle()
        self.pickup_in -= dt
        if self.pickup_in <= 0:
            height = random.choice([0, 0, 90, 180, 240])
            for k in range(random.randint(1, 4)):
                self.pickups.append({"x": W + 40 + k * 56, "y": GROUND - 40 - height, "t": random.random() * 6})
            self.pickup_in = random.uniform(0.9, 2.0)

        me = self.hit_box()
        for o in self.obstacles:
            o["x"] -= move
            if o["kind"] == "drip":
                o["vy"] += 1400 * dt
                o["y"] = min(o["target"], o["y"] + o["vy"] * dt)
                if o["y"] >= o["target"] and not o.get("splashed"):
                    o["splashed"] = True
                    o["kind"], o["w"], o["h"] = "puddle", 60, 14
            r = pygame.Rect(o["x"], o["y"] - o["h"], o["w"], o["h"])
            if o["kind"] == "puddle":
                r = pygame.Rect(o["x"] + 10, o["y"] - 8, o["w"] - 20, 8)
            if r.colliderect(me):
                self.fuel -= 0.45 if o["kind"] != "puddle" else 0.3
                self.shake = 0.35
                o["x"] = -999
                for _ in range(26):
                    self.emit(150, self.y - 25, random.uniform(-260, 260), random.uniform(-320, 60), 0.6, 6, (120, 170, 255))
        self.obstacles = [o for o in self.obstacles if o["x"] > -200]

        for p in self.pickups:
            p["x"] -= move
            p["t"] += dt
            if abs(p["x"] - 150) < 34 and abs(p["y"] - (self.y - 30)) < 44:
                p["x"] = -999
                self.sparks += 1
                self.fuel = min(1.0, self.fuel + 0.06)
                for _ in range(8):
                    self.emit(150, self.y - 30, random.uniform(-120, 120), random.uniform(-160, 40), 0.45, 4, FLAME_CORE)
        self.pickups = [p for p in self.pickups if p["x"] > -50]

        # Trail of embers behind the runner.
        if random.random() < 0.9:
            self.emit(140, self.y - random.uniform(10, 40), random.uniform(-260, -120), random.uniform(-90, -20),
                      random.uniform(0.3, 0.6), random.uniform(3, 6), random.choice((FLAME, FLAME_HOT)))
        self.update_particles(dt)
        self.shake = max(0, self.shake - dt)

        if self.fuel <= 0:
            self.state = "over"
            score = self.score()
            if score > self.best:
                self.best, self.new_best = score, True
                self.game.save("best", score)

    def update_particles(self, dt):
        for p in self.particles:
            p.life -= dt
            p.x += p.vx * dt
            p.y += p.vy * dt
            p.vy -= 80 * dt
        self.particles = [p for p in self.particles if p.life > 0]

    def score(self):
        return int(self.dist / 10) + self.sparks * 25

    # ---------------------------------------------------------------- draw
    def draw_flame(self, s, x, y, scale, t):
        flick = 1 + 0.08 * math.sin(t * 22) + 0.05 * math.sin(t * 37)
        h = 64 * scale * flick
        w = 40 * scale
        for col, k in ((FLAME, 1.0), (FLAME_HOT, 0.68), (FLAME_CORE, 0.36)):
            hh, ww = h * k, w * k
            pts = [(x, y - hh), (x + ww * 0.55, y - hh * 0.45), (x + ww * 0.5, y - hh * 0.12),
                   (x, y), (x - ww * 0.5, y - hh * 0.12), (x - ww * 0.55, y - hh * 0.45)]
            pygame.draw.polygon(s, col, pts)
        # eyes
        if scale >= 0.9:
            pygame.draw.circle(s, (40, 20, 20), (int(x - 7), int(y - h * 0.32)), 3)
            pygame.draw.circle(s, (40, 20, 20), (int(x + 7), int(y - h * 0.32)), 3)

    def draw(self):
        g = self.game
        s = g.screen
        t = g.time
        s.blit(self.sky, (0, 0))
        for x, y, tw in self.stars:
            a = 120 + int(100 * math.sin(t * 2 + tw * 9))
            s.set_at(((x - int(self.scroll[0] * 0.3)) % W, y), (a, a, min(255, a + 30)))
        for i, layer in enumerate(self.hills):
            off = -int(self.scroll[i]) % (W * 2)
            s.blit(layer, (off - W * 2, 0))
            s.blit(layer, (off, 0))
        # ground
        pygame.draw.rect(s, (20, 14, 22), (0, GROUND, W, H - GROUND))
        pygame.draw.line(s, (90, 54, 60), (0, GROUND), (W, GROUND), 3)
        for k in range(0, W + 80, 80):
            gx = k - int(self.scroll[2]) % 80
            pygame.draw.line(s, (40, 28, 36), (gx, GROUND + 18), (gx - 30, H), 2)

        for o in self.obstacles:
            x, y = int(o["x"]), int(o["y"])
            if o["kind"] == "puddle":
                pygame.draw.ellipse(s, (60, 110, 200), (x, y - 10, o["w"], 20))
                pygame.draw.ellipse(s, (120, 170, 240), (x + 12, y - 6, o["w"] - 40, 6))
            elif o["kind"] == "rock":
                w, h = o["w"], o["h"]
                pygame.draw.polygon(s, (88, 80, 96), [(x, y), (x + w * 0.15, y - h * 0.7), (x + w * 0.5, y - h),
                                                      (x + w * 0.9, y - h * 0.6), (x + w, y)])
                pygame.draw.line(s, (120, 112, 130), (x + w * 0.2, y - h * 0.65), (x + w * 0.5, y - h * 0.95), 3)
            else:
                pygame.draw.circle(s, (100, 150, 240), (x + 13, y - 12), 12)
                pygame.draw.polygon(s, (100, 150, 240), [(x + 2, y - 16), (x + 13, y - 38), (x + 24, y - 16)])

        for p in self.pickups:
            bob = math.sin(p["t"] * 5) * 6
            r = 9 + math.sin(p["t"] * 9) * 2
            pygame.draw.circle(s, FLAME_HOT, (int(p["x"]), int(p["y"] + bob)), int(r) + 5, 2)
            pygame.draw.circle(s, FLAME_CORE, (int(p["x"]), int(p["y"] + bob)), int(r))

        for p in self.particles:
            k = p.life / p.max
            pygame.draw.circle(s, mix((40, 20, 30), p.color, k), (int(p.x), int(p.y)), max(1, int(p.size * k)))

        scale = 0.6 + 0.4 * max(0.0, self.fuel)
        if self.state != "title":
            self.draw_flame(s, 150, self.y, scale, t)

        if self.shake > 0:
            dx = random.randint(-8, 8)
            s.scroll(dx, random.randint(-6, 6))

        # HUD
        if self.state in ("play", "over"):
            g.text(f"{self.score():,}", (40, 30), 44)
            g.text(f"BEST {max(self.best, self.score()):,}", (44, 84), 20, (200, 170, 150), "SemiBold")
            bar = pygame.Rect(W - 300, 42, 240, 16)
            pygame.draw.rect(s, (50, 36, 40), bar, border_radius=8)
            fill = bar.copy()
            fill.width = max(0, int(bar.width * self.fuel))
            pygame.draw.rect(s, mix((200, 60, 40), FLAME_HOT, self.fuel), fill, border_radius=8)
            g.text("FLAME", (W - 300, 64), 16, (200, 170, 150), "SemiBold")

        if self.state == "title":
            self.draw_flame(s, W // 2, 330, 2.2, t)
            g.text("EMBER DASH", (W // 2, 370), 84, anchor="midtop", weight="Black")
            g.text("Press A to run", (W // 2, 476), 28, (255, 190, 120), "SemiBold", "midtop")
            g.text("A jump  ·  A again in the air: double jump  ·  Start + Select quit", (W // 2, 660), 18,
                   (170, 150, 140), "Medium", "midtop")
            if self.best:
                g.text(f"Best {self.best:,}", (W // 2, 520), 22, (200, 170, 150), "SemiBold", "midtop")
        elif self.state == "over":
            shade = pygame.Surface((W, H), pygame.SRCALPHA)
            shade.fill((10, 6, 10, 150))
            s.blit(shade, (0, 0))
            g.text("YOUR FLAME WENT OUT", (W // 2, 230), 54, anchor="midtop", weight="Black")
            g.text(f"{self.score():,}", (W // 2, 310), 96, FLAME_HOT, "Black", "midtop")
            if self.new_best:
                g.text("NEW BEST!", (W // 2, 430), 30, FLAME_CORE, "Bold", "midtop")
            g.text(f"{int(self.dist / 10):,} m  ·  {self.sparks} sparks", (W // 2, 476), 22, (220, 200, 190), "SemiBold", "midtop")
            g.text("Press A to run again", (W // 2, 540), 26, (255, 190, 120), "SemiBold", "midtop")
        elif self.paused:
            shade = pygame.Surface((W, H), pygame.SRCALPHA)
            shade.fill((10, 6, 10, 150))
            s.blit(shade, (0, 0))
            g.text("PAUSED", (W // 2, 300), 64, anchor="midtop", weight="Black")
            g.text("Start to continue  ·  Start + Select to quit", (W // 2, 390), 22, (220, 200, 190), "Medium", "midtop")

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
    Dash().run()
