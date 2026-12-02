"""Draw the Home Automation app icon (a house) (same design as the tether-web patch's favicon.svg) as PNGs + a Windows .ico.

python phonelink/make_icons.py <out_dir>   -> icon-192.png, icon-512.png, phone.ico
"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw

STOPS = [(0.0, (0x6C, 0xCA, 0xD5)), (0.5, (0x83, 0x75, 0xD8)), (1.0, (0xF0, 0x7E, 0xA1))]


def gradient_color(t):
    for (t0, c0), (t1, c1) in zip(STOPS, STOPS[1:]):
        if t <= t1:
            f = (t - t0) / (t1 - t0)
            return tuple(round(a + (b - a) * f) for a, b in zip(c0, c1))
    return STOPS[-1][1]


def draw(size, scale=4):
    s = size * scale  # draw big, then downsample for smooth edges
    k = s / 512
    grad = Image.new("RGB", (s, s))
    px = grad.load()
    for y in range(s):
        for x in range(s):
            px[x, y] = gradient_color((x + y) / (2 * (s - 1)))
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, s - 1, s - 1), radius=112 * k, fill=255)
    img.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(img)
    r = lambda x, y, w, h: (x * k, y * k, (x + w) * k, (y + h) * k)
    dark, light = (0x18, 0x18, 0x24), (0xF4, 0xF3, 0xF8)
    # House: roof + walls (same shape as favicon.svg), two windows, a door and a round attic window.
    house = [(256, 92), (432, 236), (392, 236), (392, 412), (120, 412), (120, 236), (80, 236)]
    d.polygon([(x * k, y * k) for x, y in house], fill=dark)
    d.rounded_rectangle(r(164, 262, 58, 52), radius=8 * k, fill=light)
    d.rounded_rectangle(r(290, 262, 58, 52), radius=8 * k, fill=light)
    d.rounded_rectangle(r(226, 330, 60, 82), radius=8 * k, fill=light)
    d.ellipse(r(234, 168, 44, 44), fill=light)
    return img.resize((size, size), Image.LANCZOS)


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    big = draw(512, scale=2)
    big.save(out / "icon-512.png")
    draw(192).save(out / "icon-192.png")
    big.save(out / "phone.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("icons written to", out)
