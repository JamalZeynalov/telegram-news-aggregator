"""Draws AppIcon.icns: the same navy tile with four coloured lines merging into one."""
import os, shutil, subprocess, tempfile
from PIL import Image, ImageDraw

def bezier(p0, p1, p2, p3, n=80):
    for i in range(n + 1):
        t = i / n
        yield tuple((1-t)**3*a + 3*(1-t)**2*t*b + 3*(1-t)*t**2*c + t**3*d for a, b, c, d in zip(p0, p1, p2, p3))

def draw(size):
    s = size / 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    g = ImageDraw.Draw(img)
    g.rounded_rectangle([8*s, 8*s, 248*s, 248*s], radius=56*s, fill="#0b1433")
    w = max(1, round(16*s))
    for col, y in [("#4fc1c6", 70), ("#f7e463", 108), ("#e8452c", 146), ("#9fb0ff", 184)]:
        pts = [(x*s, yy*s) for x, yy in bezier((52, y), (120, y), (130, 128), (168, 128))]
        g.line(pts, fill=col, width=w, joint="curve")
        for x, yy in (pts[0], pts[-1]):
            g.ellipse([x-w/2, yy-w/2, x+w/2, yy+w/2], fill=col)
    g.line([(168*s, 128*s), (208*s, 128*s)], fill="#eef1ff", width=w)
    g.ellipse([208*s-w/2, 128*s-w/2, 208*s+w/2, 128*s+w/2], fill="#eef1ff")
    return img

tmp = tempfile.mkdtemp()
iconset = os.path.join(tmp, "AppIcon.iconset")
os.mkdir(iconset)
for base in (16, 32, 128, 256, 512):
    draw(base).save(f"{iconset}/icon_{base}x{base}.png")
    draw(base * 2).save(f"{iconset}/icon_{base}x{base}@2x.png")
subprocess.run(["iconutil", "-c", "icns", iconset, "-o", "AppIcon.icns"], check=True)
shutil.rmtree(tmp)
print("AppIcon.icns")
