# new assets, procedural textures for the Blender assets (PIL only, no downloads): speaker fabric
import sys
from pathlib import Path
import numpy as np
from PIL import Image, ImageFilter

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "worlds/homeworld/data/assets/textures")
OUT.mkdir(parents=True, exist_ok=True)
rng = np.random.default_rng(7)


def fabric(base=(58, 60, 64), n=512):
    """A knit speaker fabric: fine weave rows plus soft noise."""
    y, x = np.mgrid[0:n, 0:n]
    weave = 0.5 + 0.5 * np.sin(x * 2 * np.pi / 4.0) * np.sin(y * 2 * np.pi / 4.0)
    noise = rng.normal(0, 1, (n, n))
    noise = np.asarray(Image.fromarray(((noise - noise.min()) / np.ptp(noise) * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(1.2))) / 255.0
    k = 0.88 + 0.10 * weave + 0.08 * (noise - 0.5)
    img = np.clip(np.stack([np.full((n, n), c) * k for c in base], -1), 0, 255).astype(np.uint8)
    Image.fromarray(img).save(OUT / "speaker_fabric.png")


fabric()
print("ok", sorted(p.name for p in OUT.iterdir()))


# ---------------------------------------------------------------- printer labels (no brand marks)
from PIL import ImageDraw, ImageFont

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
INK = {"c": (0, 160, 225), "m": (225, 0, 125), "y": (250, 215, 0), "k": (35, 35, 35)}


def font(px):
    try:
        return ImageFont.truetype(FONT, px)
    except OSError:
        return ImageFont.load_default()


def carriage_labels():
    """The strip under the four slots: a coloured disc with its letter per slot, C M Y K from left to right."""
    im = Image.new("RGB", (512, 128), (70, 72, 76))
    d = ImageDraw.Draw(im)
    for k, ch in enumerate("cmyk"):
        cx = 64 + k * 128
        d.ellipse([cx - 40, 24, cx + 40, 104], fill=INK[ch], outline=(240, 240, 240), width=4)
        d.text((cx, 64), ch.upper(), fill=(255, 255, 255), font=font(56), anchor="mm")
    im.save(OUT / "printer_carriage_labels.png")


def cartridge_front(ch, new=False):
    """A cartridge's front face (the end the user presses): dark grey, a coloured stripe and dot, the letter on top.
 A new cartridge carries an orange pull tab."""
    im = Image.new("RGB", (128, 384), (58, 60, 64))
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, 22, 384], fill=INK[ch] if ch != "k" else (20, 20, 20))
    d.ellipse([44, 300, 104, 360], fill=INK[ch] if ch != "k" else (15, 15, 15), outline=(230, 230, 230), width=4)
    d.ellipse([52, 30, 96, 74], fill=(140, 142, 146))
    d.text((74, 160), ch.upper(), fill=(235, 235, 235), font=font(64), anchor="mm")
    if new:
        d.rectangle([22, 110, 128, 230], fill=(245, 130, 20))
        d.text((76, 170), "PULL", fill=(255, 255, 255), font=font(26), anchor="mm")
    im.save(OUT / f"cart_front_{ch}{'_new' if new else ''}.png")


def cartridge_top(ch):
    im = Image.new("RGB", (128, 384), (58, 60, 64))
    d = ImageDraw.Draw(im)
    d.rectangle([10, 10, 118, 374], fill=INK[ch] if ch != "k" else (25, 25, 25), outline=(225, 225, 225), width=6)
    d.text((64, 192), ch.upper(), fill=(255, 255, 255) if ch != "y" else (40, 40, 40), font=font(72), anchor="mm")
    im.save(OUT / f"cart_top_{ch}.png")


def display():
    im = Image.new("RGB", (256, 160), (18, 26, 40))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([12, 12, 244, 148], 10, outline=(80, 140, 220), width=3)
    for k, ch in enumerate("cmyk"):  # ink level bars
        x = 40 + k * 50
        d.rectangle([x, 50, x + 28, 128], outline=(200, 200, 200), width=2)
        lvl = 0.12 if ch == "k" else 0.7
        d.rectangle([x + 3, 128 - int(75 * lvl), x + 25, 125], fill=INK[ch] if ch != "k" else (230, 230, 230))
    d.text((128, 30), "Ink levels", fill=(220, 230, 255), font=font(20), anchor="mm")
    im.save(OUT / "printer_display.png")


carriage_labels()
for ch in "cmyk":
    cartridge_front(ch)
    cartridge_top(ch)
cartridge_front("k", new=True)
display()
print("printer textures ok")


# ---------------------------------------------------------------- popcorn bag print, TV news picture
def popcorn_print():
    """The bag's face: red and white stripes, a popped-corn heap, POPCORN in white on a red band."""
    im = Image.new("RGB", (512, 320), (250, 248, 240))
    d = ImageDraw.Draw(im)
    for k in range(0, 512, 64):
        d.rectangle([k, 0, k + 31, 320], fill=(205, 30, 35))
    d.rounded_rectangle([40, 105, 472, 215], 18, fill=(190, 20, 28), outline=(255, 255, 255), width=6)
    d.text((256, 160), "POPCORN", fill=(255, 255, 255), font=font(74), anchor="mm")
    r = np.random.default_rng(3)
    for _ in range(70):  # kernels at the bottom
        x, y = r.uniform(80, 432), r.uniform(235, 300)
        s = r.uniform(10, 18)
        d.ellipse([x - s, y - s * 0.8, x + s, y + s * 0.8], fill=(255, 246, 205), outline=(230, 190, 90), width=2)
    d.text((256, 55), "MICROWAVE", fill=(255, 255, 255), font=font(34), anchor="mm")
    im.save(OUT / "popcorn_print.png")


def news_picture():
    """A generic TV news frame (no real channel): a studio backdrop, a presenter silhouette, a picture box and a
 lower third reading BREAKING NEWS with a ticker."""
    W_, H_ = 960, 540
    im = Image.new("RGB", (W_, H_), (18, 40, 92))
    d = ImageDraw.Draw(im)
    for k in range(0, W_, 6):  # studio gradient
        c = int(40 + 50 * (k / W_))
        d.line([(k, 0), (k, H_)], fill=(14, c, 110 + c // 3), width=6)
    for k in range(6):  # skyline blocks behind the desk
        x = 40 + k * 70
        d.rectangle([x, 220 - (k % 3) * 40, x + 50, 360], fill=(40, 80, 150))
    d.ellipse([200, 120, 330, 250], fill=(225, 185, 150))         # presenter head
    d.rectangle([215, 230, 315, 250], fill=(225, 185, 150))
    d.polygon([(130, 400), (180, 270), (350, 270), (400, 400)], fill=(30, 30, 45))  # suit
    d.polygon([(250, 270), (265, 330), (280, 270)], fill=(200, 30, 40))  # tie
    d.rectangle([90, 395, 440, 420], fill=(110, 70, 40))            # desk
    d.rounded_rectangle([520, 70, 900, 330], 10, fill=(70, 120, 60), outline=(255, 255, 255), width=5)  # story picture
    d.polygon([(540, 320), (650, 160), (760, 320)], fill=(120, 110, 100))
    d.polygon([(680, 320), (790, 190), (880, 320)], fill=(150, 140, 130))
    d.ellipse([800, 95, 860, 155], fill=(250, 220, 90))
    d.rectangle([0, 420, W_, 482], fill=(200, 20, 30))
    d.text((24, 451), "BREAKING NEWS", fill=(255, 255, 255), font=font(44), anchor="lm")
    d.rectangle([0, 482, W_, H_], fill=(245, 245, 245))
    d.text((24, 511), "Storm warning for the coast tonight   |   Roads closed after flooding   |   Markets", fill=(20, 20, 20), font=font(26), anchor="lm")
    d.rectangle([840, 20, 940, 60], fill=(200, 20, 30))
    d.text((890, 40), "LIVE", fill=(255, 255, 255), font=font(28), anchor="mm")
    im.save(OUT / "tv_news.png")


popcorn_print()
news_picture()
print("popcorn and news ok")


def blind_fabric(base=(205, 190, 160), n=512):
    """Woven blind fabric: fine horizontal ribs."""
    y, x = np.mgrid[0:n, 0:n]
    rib = 0.94 + 0.06 * np.sin(y * 2 * np.pi / 6.0)
    noise = rng.normal(0, 0.02, (n, n))
    img = np.clip(np.stack([np.full((n, n), c) * (rib + noise) for c in base], -1), 0, 255).astype(np.uint8)
    Image.fromarray(img).save(OUT / "blind_fabric.png")


blind_fabric()
print("blind ok")
