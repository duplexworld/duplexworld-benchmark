"""Helpers for Kenney models (CC0) restyled into the world's palette; the crowd's dog (Kenney
Cube Pets) uses them.

A Kenney model is a glTF with one colour-map texture. The texture is a grid of colour
swatches, so each face's swatch (its "family") says what it is (a coat, an eye, a nose).
"""

# The colour map is 8 swatch columns by 4 rows; rows count from the bottom of the image.
ROW_NAMES = ["n", "h", "p", "q"]  # n: neutrals and skin tones, h: hues, p: pinks, q: unused


def family(u, v):
    """The swatch a texture coordinate falls in, as a short name such as n5 or h2."""
    col = min(7, max(0, int(u * 8)))
    row = min(3, max(0, int(v * 4)))
    return f"{ROW_NAMES[row]}{col}"


def soften(c):
    """A source colour pulled toward the painted palette: a little less saturated, a little warmer.

 The texture holds sRGB values; colour attributes are linear.
 """
    lin = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    lum = 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    out = [lum + (x - lum) * 0.7 for x in lin]
    return (out[0] * 1.04, out[1], out[2] * 0.93)
