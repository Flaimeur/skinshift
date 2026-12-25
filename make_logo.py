"""Draws the MR Skin Retarget logo (PNG sizes + .ico). Run once; output goes to app/assets/."""
import math
import os

from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'assets')
S = 1024  # drawing size, downsampled for smooth edges


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(len(a)))


def gradient(size, c1, c2, angle=135):
    w, h = size
    g = Image.new('RGBA', size)
    px = g.load()
    a = math.radians(angle)
    dx, dy = math.cos(a), math.sin(a)
    span = abs(dx) * w + abs(dy) * h
    for y in range(h):
        for x in range(w):
            t = ((x * dx + y * dy) - min(0, dx * w) - min(0, dy * h)) / span
            px[x, y] = lerp(c1, c2, max(0, min(1, t)))
    return g


def arc_arrow(draw, box, start, end, width, head, fill):
    """Thick arc from start to end degrees with an arrow head at the end."""
    draw.arc(box, start, end, fill=fill, width=width)
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    r = (box[2] - box[0]) / 2 - width / 2
    a = math.radians(end)
    tip_dir = a + math.pi / 2  # tangent, clockwise
    px, py = cx + r * math.cos(a), cy + r * math.sin(a)
    tx, ty = math.cos(tip_dir), math.sin(tip_dir)
    nx, ny = math.cos(a), math.sin(a)
    pts = [(px + tx * head * 1.1, py + ty * head * 1.1),
           (px + nx * head * 0.9 - tx * head * 0.2, py + ny * head * 0.9 - ty * head * 0.2),
           (px - nx * head * 0.9 - tx * head * 0.2, py - ny * head * 0.9 - ty * head * 0.2)]
    draw.polygon(pts, fill=fill)


def draw_logo():
    img = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    # base tile: deep red gradient, rounded
    tile = gradient((S, S), (255, 70, 85), (150, 8, 28))
    mask = Image.new('L', (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((40, 40, S - 40, S - 40), 220, fill=255)
    img.paste(tile, (0, 0), mask)
    # soft top sheen
    sheen = Image.new('L', (S, S), 0)
    ImageDraw.Draw(sheen).ellipse((-200, -700, S + 200, 380), fill=38)
    sheen = sheen.filter(ImageFilter.GaussianBlur(40))
    white = Image.new('RGBA', (S, S), (255, 255, 255, 255))
    img.paste(white, (0, 0), Image.composite(sheen, Image.new('L', (S, S), 0), mask))

    d = ImageDraw.Draw(img)
    # two arrows chasing each other: "move a skin to another"
    box = (230, 230, S - 230, S - 230)
    arc_arrow(d, box, 200, 330, 70, 78, (255, 255, 255, 255))
    arc_arrow(d, box, 20, 150, 70, 78, (255, 255, 255, 255))
    # central mask silhouette (stylised hero mask)
    cx, cy = S / 2, S / 2 + 10
    k = 1.45
    m = [(cx - 150 * k, cy - 70 * k), (cx - 60 * k, cy - 40 * k), (cx, cy - 55 * k), (cx + 60 * k, cy - 40 * k), (cx + 150 * k, cy - 70 * k),
         (cx + 130 * k, cy + 20 * k), (cx + 60 * k, cy + 60 * k), (cx + 15 * k, cy + 30 * k), (cx - 15 * k, cy + 30 * k), (cx - 60 * k, cy + 60 * k), (cx - 130 * k, cy + 20 * k)]
    d.polygon(m, fill=(255, 255, 255, 255))
    # eyes cut out
    for sgn in (-1, 1):
        e = [(cx + sgn * 30 * k, cy - 15 * k), (cx + sgn * 115 * k, cy - 38 * k), (cx + sgn * 95 * k, cy + 12 * k), (cx + sgn * 45 * k, cy + 22 * k)]
        d.polygon(e, fill=(0, 0, 0, 0))
    # the eye holes must show the tile, not transparency
    holes = Image.new('L', (S, S), 0)
    hd = ImageDraw.Draw(holes)
    for sgn in (-1, 1):
        hd.polygon([(cx + sgn * 30 * k, cy - 15 * k), (cx + sgn * 115 * k, cy - 38 * k), (cx + sgn * 95 * k, cy + 12 * k), (cx + sgn * 45 * k, cy + 22 * k)], fill=255)
    img.paste(gradient((S, S), (200, 20, 40), (120, 0, 20)), (0, 0), holes)
    return img


def main():
    os.makedirs(OUT, exist_ok=True)
    big = draw_logo()
    for n in (256, 128, 64, 48, 32):
        big.resize((n, n), Image.LANCZOS).save(os.path.join(OUT, f'logo_{n}.png'))
    big.resize((256, 256), Image.LANCZOS).save(os.path.join(OUT, 'logo.ico'), sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print('logo écrit dans', OUT)


if __name__ == '__main__':
    main()
