"""Stock Ratings app icon: ascending candlesticks with a gold breakout arrow.

Drawn at 4x and downsampled, since PIL doesn't antialias shapes.
"""
from PIL import Image, ImageDraw, ImageFilter

S = 1024
SS = 4              # supersample factor
W = S * SS

GOLD = (212, 175, 55)
GOLD_HI = (240, 208, 96)
GREEN = (0, 200, 83)
GREEN_HI = (0, 230, 118)
BG_TOP = (30, 34, 62)
BG_BOTTOM = (9, 11, 18)
SHADOW = (5, 6, 10)


def s(v):
    """Scale a 1024-space coordinate to the supersampled canvas"""
    return int(v * SS)


def box(x0, y0, x1, y1):
    return [s(x0), s(y0), s(x1), s(y1)]


# ---- background gradient ----
grad = Image.new("RGB", (W, W))
gd = ImageDraw.Draw(grad)
for y in range(W):
    t = y / W
    # ease the gradient so the top stays richer
    t = t ** 0.85
    gd.line(
        [(0, y), (W, y)],
        fill=tuple(int(a + (b - a) * t) for a, b in zip(BG_TOP, BG_BOTTOM)),
    )

# ---- squircle mask ----
mask = Image.new("L", (W, W), 0)
ImageDraw.Draw(mask).rounded_rectangle(box(36, 36, 988, 988), radius=s(232), fill=255)

img = Image.new("RGBA", (W, W), (0, 0, 0, 0))
img.paste(grad, (0, 0), mask)
d = ImageDraw.Draw(img)

# ---- candlesticks, ascending ----
# (center_x, body_top, body_bottom, wick_top, wick_bottom)
candles = [
    (268, 660, 790, 596, 852),
    (398, 580, 706, 516, 768),
    (528, 496, 626, 430, 690),
    (658, 404, 546, 336, 612),
    (788, 300, 470, 232, 536),
]
body_w = 78
wick_w = 18

for cx, top, bottom, wtop, wbottom in candles:
    d.rounded_rectangle(
        box(cx - wick_w / 2, wtop, cx + wick_w / 2, wbottom),
        radius=s(wick_w / 2), fill=GREEN,
    )
    d.rounded_rectangle(
        box(cx - body_w / 2, top, cx + body_w / 2, bottom),
        radius=s(20), fill=GREEN_HI,
    )

# ---- breakout arrow, drawn over the candles ----
arrow = [(196, 742), (438, 566), (652, 396), (846, 236)]
head_tip = (886, 206)
head = [head_tip, (846, 330), (742, 226)]

shadow_layer = Image.new("RGBA", (W, W), (0, 0, 0, 0))
sd = ImageDraw.Draw(shadow_layer)
off = 10
sd.line([(s(x + off), s(y + off)) for x, y in arrow], fill=SHADOW, width=s(52), joint="curve")
sd.polygon([(s(x + off), s(y + off)) for x, y in head], fill=SHADOW)
shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(s(7)))
img.alpha_composite(shadow_layer)

d.line([(s(x), s(y)) for x, y in arrow], fill=GOLD, width=s(36), joint="curve")
d.polygon([(s(x), s(y)) for x, y in head], fill=GOLD)

# ---- gold rim ----
d.rounded_rectangle(box(36, 36, 988, 988), radius=s(232), outline=GOLD, width=s(11))

# keep corners clean after all the drawing
final = Image.new("RGBA", (W, W), (0, 0, 0, 0))
final.paste(img, (0, 0), mask)

final = final.resize((S, S), Image.LANCZOS)
out = "/private/tmp/claude-501/-Users-alarks/85bc479c-c876-44ea-8d22-de1a38fa4d73/scratchpad/icon2_1024.png"
final.save(out)
print("wrote", out)
