"""Draw store cover art (store/games/<id>/cover.png, 640x400) for the EMBER originals.

Run inside the EMBER system (needs pygame and the Inter font):
    SDL_VIDEODRIVER=dummy python3 tools/make-covers.py store/games
"""
import importlib.util
import math
import os
import random
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
import pygame  # noqa: E402

CW, CH = 640, 400
FONT = "/usr/share/fonts/opentype/inter/Inter-Black.otf"


def load(path):
    spec = importlib.util.spec_from_file_location(os.path.basename(os.path.dirname(path)).replace("-", "_"), path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def title(s, text, y, size=64, color=(245, 240, 235)):
    f = pygame.font.Font(FONT, size)
    shadow = f.render(text, True, (0, 0, 0))
    shadow.set_alpha(120)
    img = f.render(text, True, color)
    r = img.get_rect(midtop=(CW // 2, y))
    s.blit(shadow, r.move(0, 4))
    s.blit(img, r)


def cover_dash(mod):
    s = pygame.Surface((CW, CH))
    for y in range(CH):
        pygame.draw.line(s, mod.mix(mod.SKY_TOP, mod.SKY_BOTTOM, y / CH), (0, y), (CW, y))
    rnd = random.Random(2)
    for _ in range(60):
        a = rnd.randint(90, 220)
        s.set_at((rnd.randrange(CW), rnd.randrange(240)), (a, a, a))
    pts = [(0, CH)] + [(x, 260 + 30 * math.sin(x / 70) + 14 * math.sin(x / 23)) for x in range(0, CW + 1, 8)] + [(CW, CH)]
    pygame.draw.polygon(s, (34, 22, 44), pts)
    pygame.draw.rect(s, (20, 14, 22), (0, 320, CW, 80))
    pygame.draw.line(s, (90, 54, 60), (0, 320), (CW, 320), 3)
    for k in range(40):
        x = 120 + k * 9
        pygame.draw.circle(s, mod.mix((60, 30, 30), mod.FLAME_HOT, k / 40), (int(x - 180), int(250 - k * 1.2)), max(1, k // 8))
    dummy = type("D", (), {})()
    mod.Dash.draw_flame(dummy, s, 330, 250, 1.9, 0.0)
    pygame.draw.circle(s, mod.FLAME_CORE, (470, 200), 9)
    pygame.draw.circle(s, mod.FLAME_HOT, (470, 200), 14, 2)
    pygame.draw.ellipse(s, (60, 110, 200), (420, 312, 110, 18))
    title(s, "EMBER DASH", 24)
    return s


def cover_drift(mod):
    s = pygame.Surface((CW, CH))
    s.fill(mod.FLOOR)
    rnd = random.Random(5)
    for _ in range(9):
        x, y, r = rnd.randint(0, CW), rnd.randint(120, CH), rnd.randint(30, 70)
        pygame.draw.circle(s, mod.ROCK, (x, y), r)
        pygame.draw.circle(s, mod.ROCK_HI, (x - r // 4, y - r // 4), r // 2)
        pygame.draw.circle(s, mod.ROCK, (x - r // 6, y - r // 6), r // 2 - 4)
    flies = [(rnd.randint(40, CW - 40), rnd.randint(140, CH - 30)) for _ in range(9)]
    for x, y in flies:
        pygame.draw.circle(s, mod.FIREFLY, (x, y), 5)
    bx, by = 470, 210
    pygame.draw.polygon(s, (20, 16, 24), [(bx - 34, by - 6), (bx - 10, by - 8), (bx, by + 8),
                                          (bx + 10, by - 8), (bx + 34, by - 6), (bx, by - 2)])
    pygame.draw.circle(s, (20, 16, 24), (bx, by), 10)
    dark = pygame.Surface((CW, CH), pygame.SRCALPHA)
    dark.fill((4, 3, 8, 245))
    dark.blit(mod.light_sprite(190), (320 - 190, 250 - 190), special_flags=pygame.BLEND_RGBA_SUB)
    small = mod.light_sprite(30)
    for x, y in flies:
        dark.blit(small, (x - 30, y - 30), special_flags=pygame.BLEND_RGBA_SUB)
    s.blit(dark, (0, 0))
    x, y = 320, 250
    pygame.draw.rect(s, (90, 60, 40), (x - 15, y - 24, 30, 6), border_radius=3)
    pygame.draw.rect(s, mod.GLOW, (x - 13, y - 18, 26, 33), border_radius=7)
    pygame.draw.rect(s, (90, 60, 40), (x - 15, y + 15, 30, 6), border_radius=3)
    pygame.draw.circle(s, (255, 255, 230), (x, y - 1), 7)
    pygame.draw.circle(s, (255, 70, 60), (bx - 4, by - 2), 2)
    pygame.draw.circle(s, (255, 70, 60), (bx + 4, by - 2), 2)
    title(s, "LANTERN DRIFT", 24, 58)
    return s


COVERS = {"ember-dash": cover_dash, "lantern-drift": cover_drift}


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else "store/games"
    pygame.init()
    pygame.display.set_mode((1, 1))
    for gid, fn in COVERS.items():
        d = os.path.join(root, gid)
        sys.path.insert(0, "/opt/ember/sdk")
        surf = fn(load(os.path.join(d, "main.py")))
        pygame.image.save(surf, os.path.join(d, "cover.png"))
        print("wrote", os.path.join(d, "cover.png"))


if __name__ == "__main__":
    main()
