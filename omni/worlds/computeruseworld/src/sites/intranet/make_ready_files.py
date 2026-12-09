# draws the files the intranet's ready-made web stages upload (two receipts), on the host only
"""Draw the receipts in data/sites/intranet/ready/, deterministically.

Plain words: two ready-made stages (see data/sites/intranet/ready_stages.yaml) attach a receipt to an expense claim:
a parking receipt for a new line, and the missing Tarnwick receipt the approver asked for on a returned claim. A
scenario that uses one copies the picture into the VM as a start file (with its sha256), the way a person would have
a photo of a receipt in Documents. The amount, date and merchant are printed only on the picture, so the agent has to
read them off the screen.

 $PY src/sites/intranet/make_ready_files.py # (re)draws the files
 $PY src/sites/intranet/make_ready_files.py --check # says whether the files on disk are what this draws

Needs PIL (the tau2av env has it); the VM never runs this.
"""
import argparse
import hashlib
import io
import os
import sys

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
READY = os.path.abspath(os.path.join(HERE, "..", "..", "..", "data", "sites", "intranet", "ready"))
MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
MONO_B = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"

# what the receipt says (the stage's gold reads the same numbers from ready_stages.yaml)
PARKING = [
    ("c", "PEARLGATE PARKING", "big"),
    ("c", "Garage 4 - NW 11th Ave", ""),
    ("c", "Portland, OR 97209", ""),
    ("c", "555-0142", ""),
    ("-", "", ""),
    ("l", "Ticket        PG4-118204", ""),
    ("l", "Entry   10/16/26  08:52 AM", ""),
    ("l", "Exit    10/16/26  04:37 PM", ""),
    ("l", "Duration          7h 45m", ""),
    ("l", "Rate        Daily maximum", ""),
    ("-", "", ""),
    ("l", "Subtotal           $29.82", ""),
    ("l", "City parking tax    $2.68", ""),
    ("l", "TOTAL              $32.50", "bold"),
    ("-", "", ""),
    ("l", "CARD ****4417   APPROVED", ""),
    ("l", "Auth 08812C", ""),
    ("c", "Thank you. Drive safely.", ""),
]

# the receipt the approver asked for on EXP-26-0837 (line 1: Tarnwick Supply, Sep 28, 2026, $128.40; Oregon has no
# sales tax, so the items add up to the total)
TARNWICK = [
    ("c", "TARNWICK SUPPLY", "big"),
    ("c", "Trade Counter - Portland", ""),
    ("c", "2290 NW Yeon Ave, Portland, OR", ""),
    ("c", "orders@tarnwick.test  555-0118", ""),
    ("-", "", ""),
    ("l", "Sale  TC-2209-4471  09/28/26", ""),
    ("l", "Account  FERNLOW WORKSPACE CO", ""),
    ("-", "", ""),
    ("l", "2 x Coffee filters 500ct  $18.90", ""),
    ("l", "3 x Paper towel 12-roll   $47.85", ""),
    ("l", "1 x Dish soap 1 gal       $14.25", ""),
    ("l", "12 x Stoneware mug 12oz   $41.40", ""),
    ("l", "1 x Sponge pack 24ct       $6.00", ""),
    ("-", "", ""),
    ("l", "TOTAL                    $128.40", "bold"),
    ("l", "Paid by company card ****2210", ""),
    ("c", "Keep this receipt for returns.", ""),
]

FILES = {"parking_receipt.png": PARKING, "tarnwick_kitchen_receipt.png": TARNWICK}


def draw(LINES):
    w, lh, pad = 560, 34, 36
    h = pad * 2 + lh * len(LINES) + 20
    img = Image.new("RGB", (w + 80, h + 80), (214, 210, 202))         # the desk the photo was taken on
    paper = Image.new("RGB", (w, h), (252, 251, 246))
    d = ImageDraw.Draw(paper)
    f = ImageFont.truetype(MONO, 22)
    fb = ImageFont.truetype(MONO_B, 23)
    fbig = ImageFont.truetype(MONO_B, 30)
    y = pad
    for align, text, style in LINES:
        if align == "-":
            d.line([(pad, y + lh // 2), (w - pad, y + lh // 2)], fill=(120, 120, 120), width=2)
        else:
            font = fbig if style == "big" else fb if style == "bold" else f
            tw = d.textlength(text, font=font)
            x = (w - tw) / 2 if align == "c" else pad
            d.text((x, y), text, fill=(30, 30, 34), font=font)
        y += lh
    img.paste(paper.rotate(1.2, expand=False, fillcolor=(214, 210, 202)), (40, 40))
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    stale = 0
    for name, lines in FILES.items():
        out = os.path.join(READY, name)
        data = draw(lines)
        if a.check:
            cur = open(out, "rb").read() if os.path.exists(out) else b""
            same = cur == data
            stale += not same
            print("%s %s" % (name, "current" if same else "stale"))
            continue
        os.makedirs(READY, exist_ok=True)
        with open(out, "wb") as fh:
            fh.write(data)
        print("wrote %s (%d bytes, sha256 %s)" % (out, len(data), hashlib.sha256(data).hexdigest()))
    return 1 if stale else 0


if __name__ == "__main__":
    sys.exit(main())
