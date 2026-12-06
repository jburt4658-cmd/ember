"""Generate EMBER logo images for the boot splash and boot menu."""
import sys
from PIL import Image, ImageDraw, ImageFont
font_path, out = sys.argv[1], sys.argv[2]
EMBER, HOT, TEXT = (255, 112, 40), (255, 170, 60), (240, 236, 232)
S = 4  # supersample
def logo(scale):
    f = ImageFont.truetype(font_path, int(64 * scale * S))
    tw = int(f.getlength("EMBER"))
    w, h = int(48 * scale * S) + tw + 20 * S, int(80 * scale * S)
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    k = scale * S
    d.polygon([(21*k, 6*k), (42*k, 36*k), (21*k, 72*k), (0, 36*k)], fill=EMBER)
    d.polygon([(21*k, 30*k), (32*k, 49*k), (21*k, 68*k), (10*k, 49*k)], fill=HOT)
    d.text((int(58 * k), h // 2), "EMBER", font=f, fill=TEXT, anchor="lm")
    return im.resize((w // S, h // S), Image.LANCZOS)
logo(1.0).save(f"{out}/logo.png")
dot = Image.new("RGBA", (14 * S, 14 * S), (0, 0, 0, 0))
ImageDraw.Draw(dot).ellipse((0, 0, 14 * S - 1, 14 * S - 1), fill=EMBER)
dot.resize((14, 14), Image.LANCZOS).save(f"{out}/dot.png")
