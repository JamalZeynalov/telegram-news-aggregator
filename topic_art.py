"""Draws a 640x640 group photo for a topic: colour gradient, soft rings, a big emoji.

    python topic_art.py <out dir>    writes one JPEG per known topic and preview.png
"""
import hashlib, io, os, random, sys
from PIL import Image, ImageDraw, ImageFilter, ImageFont

# (path, the size its colour bitmaps come in): macOS, then Ubuntu's fonts-noto-color-emoji.
EMOJI_FONTS = [("/System/Library/Fonts/Apple Color Emoji.ttc", 160),
               ("/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf", 109)]
TOPICS = {  # name: (emoji, top colour, bottom colour)
    "Новини": ("🗞️", "#1e3c72", "#2a5298"),
    "Меми": ("🐸", "#11998e", "#38ef7d"),
    "Крипто": ("🪙", "#f7971e", "#ffd200"),
    "IT Новини": ("🤖", "#4776e6", "#8e54e9"),
    "Fun News": ("🎉", "#ff512f", "#dd2476"),
    "Хтось Прикольний": ("🦄", "#da22ff", "#ff6fd8"),
    "Радар": ("🚨", "#0d1b2a", "#3d1220"),  # air-raid alerts
}
S = 640

def hex2rgb(h): return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))

def gradient(c1, c2):
    a, b = hex2rgb(c1), hex2rgb(c2)
    img = Image.new("RGB", (S, S))
    px = img.load()
    for y in range(S):
        for x in range(S):
            t = min(1, max(0, (x * 0.35 + y) / (S * 1.35)))
            px[x, y] = tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))
    return img

def emoji(ch, size):
    path, px = next((p, n) for p, n in EMOJI_FONTS if os.path.exists(p))
    font = ImageFont.truetype(path, px)
    im = Image.new("RGBA", (220, 220), (0, 0, 0, 0))
    ImageDraw.Draw(im).text((110, 110), ch, font=font, embedded_color=True, anchor="mm")
    im = im.crop(im.getbbox())
    k = size / max(im.size)
    return im.resize((round(im.width * k), round(im.height * k)), Image.LANCZOS)

PALETTE = [("#1e3c72", "#2a5298"), ("#11998e", "#38ef7d"), ("#f7971e", "#ffd200"),
           ("#4776e6", "#8e54e9"), ("#ff512f", "#dd2476"), ("#da22ff", "#ff6fd8")]


def style(name: str) -> tuple[str, str, str]:
    """Known topics get their own emoji; others a stable colour from the name and 📰."""
    if name in TOPICS:
        return TOPICS[name]
    c1, c2 = PALETTE[int(hashlib.md5(name.encode()).hexdigest(), 16) % len(PALETTE)]
    return "📰", c1, c2


def jpeg(name: str) -> bytes:
    buf = io.BytesIO()
    draw(name, *style(name)).save(buf, "JPEG", quality=92)
    return buf.getvalue()


def draw(name, ch, c1, c2):
    rnd = random.Random(name)
    img = gradient(c1, c2).convert("RGBA")
    deco = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(deco)
    for _ in range(14):  # floating bubbles
        r = rnd.randint(12, 70); x, y = rnd.randint(0, S), rnd.randint(0, S)
        d.ellipse([x - r, y - r, x + r, y + r], fill=(255, 255, 255, rnd.randint(14, 34)))
    for r, a in ((250, 40), (205, 28)):  # halo rings
        d.ellipse([S / 2 - r, S / 2 - r, S / 2 + r, S / 2 + r], outline=(255, 255, 255, a), width=6)
    img.alpha_composite(deco.filter(ImageFilter.GaussianBlur(1.5)))
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([150, 150, 490, 490], fill=(255, 255, 255, 70))
    img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(50)))
    e = emoji(ch, 330)
    shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    mask = e.split()[3].point(lambda v: v * 0.45)
    shadow.paste((0, 0, 0, 255), ((S - e.width) // 2 + 10, (S - e.height) // 2 + 22), mask)
    img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(16)))
    img.alpha_composite(e, ((S - e.width) // 2, (S - e.height) // 2))
    return img.convert("RGB")

def main(out):
    tiles = []
    for name, (ch, c1, c2) in TOPICS.items():
        im = draw(name, ch, c1, c2)
        im.save(f"{out}/{name}.jpg", quality=92)
        tiles.append((name, im))

    # contact sheet with round previews, like Telegram shows them
    font = ImageFont.truetype("/System/Library/Fonts/HelveticaNeue.ttc", 26)
    cell, pad = 240, 30
    sheet = Image.new("RGB", (pad + len(tiles) * (cell + pad), cell + 2 * pad + 50), "#17212b")
    mask = Image.new("L", (cell, cell), 0); ImageDraw.Draw(mask).ellipse([0, 0, cell, cell], fill=255)
    for i, (name, im) in enumerate(tiles):
        x = pad + i * (cell + pad)
        sheet.paste(im.resize((cell, cell), Image.LANCZOS), (x, pad), mask)
        ImageDraw.Draw(sheet).text((x + cell / 2, pad + cell + 30), name, font=font, fill="#e8eef5", anchor="mm")
    sheet.save(f"{out}/preview.png")
    print("ok")


if __name__ == "__main__":
    main(sys.argv[1])
