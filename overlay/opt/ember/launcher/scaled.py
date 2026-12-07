"""Draw the dashboard at the screen's real resolution.

The launcher's layout is written in a fixed 1280x720 coordinate space. This
module stands in for `pygame` inside the launcher (`import scaled as pygame`):
surfaces, drawing, images and fonts take 1280x720 ("logical") coordinates and
sizes, but draw into real pixels at scale S (1.5 on a 1920x1080 screen). So
shapes have crisp edges, text is rendered at its true size, and images keep
their full resolution, instead of a 720p picture being stretched.

Everything else (events, constants, Rect, display, joystick...) is plain
pygame. Rects stay logical: they're just numbers.
"""
import math

import pygame as _pg

S = 1.0


def set_scale(s):
    global S
    S = float(s)


def scale():
    return S


def _n(v):
    return int(round(v * S))


def _w(width):
    """Line/outline widths: never thinner than asked (keeps 1-px gradient lines gapless)."""
    return 0 if not width else max(1, math.ceil(width * S - 1e-6))


def _pt(p):
    return (_n(p[0]), _n(p[1]))


def _rect(r):
    if isinstance(r, _pg.Rect):
        x, y, w, h = r.x, r.y, r.w, r.h
    elif len(r) == 2:
        (x, y), (w, h) = r
    else:
        x, y, w, h = r
    x0, y0 = _n(x), _n(y)
    return _pg.Rect(x0, y0, max(0, _n(x + w) - x0), max(0, _n(y + h) - y0))


def _u(s):
    return s.s if isinstance(s, Surface) else s


class Surface:
    """A surface with logical (1280x720-space) size, holding real pixels in .s."""
    __slots__ = ("s", "lw", "lh")

    def __init__(self, size=None, flags=0, depth=0, _real=None, _logical=None):
        if _real is not None:
            self.s = _real
            if _logical is not None:
                self.lw, self.lh = _logical
            else:
                self.lw, self.lh = _real.get_width() / S, _real.get_height() / S
            return
        w, h = size
        self.lw, self.lh = w, h
        real = (max(0, _n(w)), max(0, _n(h)))
        self.s = _pg.Surface(real, flags, depth) if depth else _pg.Surface(real, flags)

    # sizes ----------------------------------------------------------------
    def get_width(self):
        return int(round(self.lw))

    def get_height(self):
        return int(round(self.lh))

    def get_size(self):
        return (self.get_width(), self.get_height())

    def get_rect(self, **kw):
        r = _pg.Rect(0, 0, self.get_width(), self.get_height())
        for k, v in kw.items():
            setattr(r, k, v)
        return r

    # drawing --------------------------------------------------------------
    def blit(self, source, dest=(0, 0), area=None, special_flags=0):
        if isinstance(dest, _pg.Rect):
            dx, dy = dest.x, dest.y
        else:
            dx, dy = dest[0], dest[1]
        src = _u(source)
        self.s.blit(src, _pt((dx, dy)), _rect(area) if area is not None else None, special_flags)
        sw, sh = (source.get_size() if isinstance(source, Surface) else (src.get_width() / S, src.get_height() / S))
        return _pg.Rect(dx, dy, sw, sh)

    def fill(self, color, rect=None, special_flags=0):
        self.s.fill(color, _rect(rect) if rect is not None else None, special_flags)

    def set_alpha(self, *a):
        return self.s.set_alpha(*a)

    def get_alpha(self):
        return self.s.get_alpha()

    def copy(self):
        return Surface(_real=self.s.copy(), _logical=(self.lw, self.lh))

    def convert(self, *a):
        return Surface(_real=self.s.convert(*[_u(x) for x in a]), _logical=(self.lw, self.lh))

    def convert_alpha(self, *a):
        return Surface(_real=self.s.convert_alpha(*[_u(x) for x in a]), _logical=(self.lw, self.lh))

    def subsurface(self, rect):
        r = _pg.Rect(rect)
        return Surface(_real=self.s.subsurface(_rect(r)), _logical=(r.w, r.h))

    def __getattr__(self, name):          # anything else: the real surface
        return getattr(self.s, name)


class draw:
    @staticmethod
    def rect(surface, color, rect, width=0, border_radius=0, *a, **kw):
        return _pg.draw.rect(_u(surface), color, _rect(rect), _w(width),
                             _n(border_radius) if border_radius > 0 else 0)

    @staticmethod
    def circle(surface, color, center, radius, width=0):
        return _pg.draw.circle(_u(surface), color, _pt(center), max(0, _n(radius)), _w(width))

    @staticmethod
    def line(surface, color, start, end, width=1):
        return _pg.draw.line(_u(surface), color, _pt(start), _pt(end), _w(width))

    @staticmethod
    def lines(surface, color, closed, points, width=1):
        return _pg.draw.lines(_u(surface), color, closed, [_pt(p) for p in points], _w(width))

    @staticmethod
    def polygon(surface, color, points, width=0):
        return _pg.draw.polygon(_u(surface), color, [_pt(p) for p in points], _w(width))

    @staticmethod
    def arc(surface, color, rect, start_angle, stop_angle, width=1):
        return _pg.draw.arc(_u(surface), color, _rect(rect), start_angle, stop_angle, _w(width))


class transform:
    @staticmethod
    def smoothscale(surface, size):
        real = _pg.transform.smoothscale(_u(surface), (max(1, _n(size[0])), max(1, _n(size[1]))))
        return Surface(_real=real, _logical=(size[0], size[1]))

    @staticmethod
    def scale(surface, size):
        real = _pg.transform.scale(_u(surface), (max(1, _n(size[0])), max(1, _n(size[1]))))
        return Surface(_real=real, _logical=(size[0], size[1]))

    @staticmethod
    def flip(surface, flip_x, flip_y):
        real = _pg.transform.flip(_u(surface), flip_x, flip_y)
        return Surface(_real=real, _logical=surface.get_size() if isinstance(surface, Surface) else None)


class image:
    @staticmethod
    def load(path):
        """Images keep all their pixels: an image is as big as its pixels at real scale."""
        return Surface(_real=_pg.image.load(path))

    @staticmethod
    def save(surface, path):
        return _pg.image.save(_u(surface), path)


class _Font:
    def __init__(self, path, size):
        self.f = _pg.font.Font(path, max(1, _n(size)))

    def render(self, text, antialias, color, background=None):
        real = self.f.render(text, antialias, color, background) if background else self.f.render(text, antialias, color)
        return Surface(_real=real)

    def size(self, text):
        w, h = self.f.size(text)
        return (int(round(w / S)), int(round(h / S)))

    def get_height(self):
        return int(round(self.f.get_height() / S))

    def get_linesize(self):
        return int(round(self.f.get_linesize() / S))

    def __getattr__(self, name):
        return getattr(self.f, name)


class font:
    Font = _Font

    @staticmethod
    def init():
        return _pg.font.init()

    def __getattr__(self, name):          # pragma: no cover
        return getattr(_pg.font, name)


def __getattr__(name):                    # everything else is plain pygame
    return getattr(_pg, name)
