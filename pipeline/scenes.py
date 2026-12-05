#!/usr/bin/env python3
"""Coded scenes: blocky original characters on a stage, drawn with Pillow.

A spec segment can carry `scene:` instead of an image `visual:`; build.py calls
render_scene() to make a still for that line, then the normal pipeline does the
voice, camera move, captions and mix. No AI, no network, no external assets
(DejaVu font only). Characters are original blocky figures, not Roblox assets.

scene:
  bg: courtyard            # see BACKGROUNDS
  title: "THE OLD HARBOUR - 1820"   # optional top banner
  chars:                   # left to right (built-in ids below, or your own in `cast:`)
    - {id: hero, name: "CAPTAIN", speaking: true}
    - {id: queen}
  tint: red                # optional mood overlay (red|dark)
"""
from PIL import Image, ImageDraw, ImageFont

OUT = (12, 12, 16)
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

# id -> body color, hat, default label
CHARS = {
    "hero":  {"body": (150, 30, 35), "hat": "plume", "label": "HERO"},
    "queen": {"body": (110, 50, 140), "hat": "crown", "label": "QUEEN"},
    "pm":    {"body": (40, 80, 150), "hat": "turban", "label": "PRIME MINISTER"},
    "king":  {"body": (190, 150, 40), "hat": "crown", "label": "KING"},
    "noble": {"body": (110, 110, 120), "hat": "turban", "label": ""},
    "noble2": {"body": (60, 120, 90), "hat": "turban", "label": ""},
    "noble3": {"body": (150, 100, 60), "hat": "none", "label": ""},
    "soldier": {"body": (45, 45, 55), "hat": "plume", "label": ""},
    "rival": {"body": (150, 90, 30), "hat": "turban", "label": "RIVAL"},
}


def add_cast(cast):
    """A spec's own characters: `cast: {id: {body: [r,g,b], hat: plume|crown|turban|none, label: NAME}}`."""
    for cid, c in (cast or {}).items():
        CHARS[str(cid)] = {"body": tuple(c.get("body", (110, 110, 120))),
                           "hat": c.get("hat", "none"), "label": c.get("label", "")}

BACKGROUNDS = {  # sky top, sky bottom, ground, props
    "street_night": ((8, 10, 30), (30, 30, 70), (28, 26, 34), ["moon", "houses"]),
    "palace_hall": ((50, 20, 20), (90, 40, 30), (60, 40, 32), ["pillars", "torches"]),
    "courtyard": ((15, 12, 28), (50, 30, 40), (50, 44, 48), ["walls", "torches"]),
    "gates": ((15, 12, 28), (40, 25, 35), (50, 44, 48), ["gate", "torches"]),
    "dawn": ((60, 40, 70), (230, 140, 90), (60, 50, 50), ["walls"]),
    "throne": ((40, 12, 20), (90, 30, 40), (70, 45, 40), ["pillars", "throne"]),
    "dark": ((6, 6, 10), (20, 14, 22), (22, 20, 24), []),
}


def _font(size):
    try:
        return ImageFont.truetype(FONT, size)
    except OSError:
        return ImageFont.load_default()


def _gradient(d, w, h, top, bot, horizon):
    for y in range(horizon):
        t = y / max(horizon - 1, 1)
        d.line([(0, y), (w, y)], fill=tuple(int(top[i] + (bot[i] - top[i]) * t) for i in range(3)))


def _flame(d, x, y, s=1.0):
    d.polygon([(x, y - 70 * s), (x + 26 * s, y - 10 * s), (x, y + 10 * s), (x - 26 * s, y - 10 * s)],
              fill=(255, 150, 30))
    d.polygon([(x, y - 40 * s), (x + 12 * s, y - 8 * s), (x, y + 4 * s), (x - 12 * s, y - 8 * s)],
              fill=(255, 230, 120))


def _props(d, w, horizon, props):
    for p in props:
        if p == "moon":
            d.ellipse([w - 330, 330, w - 170, 490], fill=(235, 235, 210))
            d.ellipse([w - 300, 330, w - 140, 490], fill=(30, 30, 70))
            d.ellipse([w - 330, 330, w - 170, 490], outline=(235, 235, 210), width=4)
        elif p == "houses":
            for i, (x, hh) in enumerate([(60, 360), (330, 460), (640, 330), (860, 420)]):
                d.rectangle([x, horizon - hh, x + 230, horizon], fill=(18, 18, 28), outline=OUT, width=5)
                d.rectangle([x + 70, horizon - hh + 90, x + 110, horizon - hh + 140], fill=(250, 200, 90))
        elif p == "pillars":
            for x in (70, 330, 600, 860):
                d.rectangle([x, 260, x + 130, horizon], fill=(95, 70, 60), outline=OUT, width=6)
                d.rectangle([x - 20, 240, x + 150, 290], fill=(120, 90, 75), outline=OUT, width=6)
        elif p == "walls":
            d.rectangle([0, horizon - 520, w, horizon], fill=(55, 45, 55), outline=OUT, width=6)
            for x in range(0, w, 135):
                d.rectangle([x, horizon - 580, x + 80, horizon - 520], fill=(55, 45, 55), outline=OUT, width=5)
        elif p == "gate":
            d.rectangle([260, horizon - 700, 820, horizon], fill=(30, 22, 26), outline=OUT, width=8)
            for x in range(290, 820, 60):
                d.rectangle([x, horizon - 690, x + 22, horizon], fill=(80, 80, 90), outline=OUT, width=3)
            d.rectangle([260, horizon - 420, 820, horizon - 396], fill=(80, 80, 90), outline=OUT, width=3)
        elif p == "torches":
            for x in (150, w - 150):
                d.rectangle([x - 12, horizon - 520, x + 12, horizon - 380], fill=(80, 55, 35), outline=OUT, width=4)
                _flame(d, x, horizon - 540, 1.5)
        elif p == "throne":
            d.rectangle([380, horizon - 640, 700, horizon - 100], fill=(150, 110, 40), outline=OUT, width=7)
            d.rectangle([340, horizon - 130, 740, horizon], fill=(120, 85, 35), outline=OUT, width=7)


def _hat(d, cx, top, hw, kind):
    if kind == "plume":
        d.rectangle([cx - hw, top - 34, cx + hw, top + 6], fill=(30, 30, 40), outline=OUT, width=5)
        d.polygon([(cx + 10, top - 34), (cx + 70, top - 120), (cx + 40, top - 20)], fill=(210, 40, 45), outline=OUT)
    elif kind == "crown":
        d.rectangle([cx - hw, top - 34, cx + hw, top + 6], fill=(235, 190, 50), outline=OUT, width=5)
        for dx in (-hw + 6, -hw // 3, hw // 3 - 6, hw - 28):
            d.polygon([(cx + dx, top - 34), (cx + dx + 14, top - 78), (cx + dx + 28, top - 34)],
                      fill=(235, 190, 50), outline=OUT)
    elif kind == "turban":
        d.rounded_rectangle([cx - hw - 6, top - 52, cx + hw + 6, top + 8], radius=26,
                            fill=(235, 230, 215), outline=OUT, width=5)


def _char(d, cx, base, spec, scale, speaking, label, font):
    c = CHARS.get(spec, CHARS["noble"])
    s = scale
    head, bodyh, legh, bw = int(120 * s), int(170 * s), int(130 * s), int(130 * s)
    legs_top = base - legh
    body_top = legs_top - bodyh
    head_top = body_top - head - int(6 * s)
    dark = tuple(max(v - 55, 0) for v in c["body"])
    d.ellipse([cx - bw, base - 14, cx + bw, base + 22], fill=(0, 0, 0))            # shadow
    for dx in (-int(62 * s), int(8 * s)):                                          # legs
        d.rectangle([cx + dx, legs_top, cx + dx + int(54 * s), base], fill=dark, outline=OUT, width=5)
    arm_up = speaking
    for sign in (-1, 1):                                                           # arms
        ax = cx + sign * (bw // 2 + int(26 * s))
        top = body_top + (int(10 * s) if not (arm_up and sign == 1) else -int(50 * s))
        d.rectangle([ax - int(22 * s), top, ax + int(22 * s), top + int(150 * s)],
                    fill=c["body"], outline=OUT, width=5)
    d.rectangle([cx - bw // 2 - 5, body_top, cx + bw // 2 + 5, legs_top], fill=c["body"], outline=OUT, width=6)
    d.rectangle([cx - head // 2, head_top, cx + head // 2, head_top + head], fill=(245, 215, 175), outline=OUT, width=6)
    ey = head_top + int(46 * s)
    for dx in (-int(26 * s), int(14 * s)):
        d.rectangle([cx + dx, ey, cx + dx + int(14 * s), ey + int(20 * s)], fill=OUT)
    if speaking:
        d.rectangle([cx - int(18 * s), head_top + int(84 * s), cx + int(18 * s), head_top + int(104 * s)],
                    fill=(120, 20, 20), outline=OUT, width=3)
    else:
        d.line([(cx - int(18 * s), head_top + int(92 * s)), (cx + int(18 * s), head_top + int(92 * s))], fill=OUT, width=5)
    _hat(d, cx, head_top, head // 2, c["hat"])
    if label:
        tw = d.textlength(label, font=font)
        y = head_top - int(150 * s)
        d.rounded_rectangle([cx - tw / 2 - 22, y, cx + tw / 2 + 22, y + 62], radius=16,
                            fill=(250, 235, 120) if speaking else (230, 230, 230), outline=OUT, width=5)
        d.text((cx - tw / 2, y + 8), label, font=font, fill=OUT)


def render_scene(scene, out_path, size=(1080, 1920)):
    w, h = size
    horizon = int(h * 0.60)
    top, bot, ground, props = BACKGROUNDS.get(scene.get("bg", "dark"), BACKGROUNDS["dark"])
    img = Image.new("RGB", size, ground)
    d = ImageDraw.Draw(img)
    _gradient(d, w, h, top, bot, horizon)
    _props(d, w, horizon, props)
    d.rectangle([0, horizon, w, h], fill=ground)
    d.line([(0, horizon), (w, horizon)], fill=OUT, width=6)

    chars = scene.get("chars", [])
    n = max(len(chars), 1)
    scale = 1.35 if n <= 2 else 1.1 if n <= 3 else 0.9
    tag_font = _font(34)
    base = horizon + 330
    for i, ch in enumerate(chars):
        cx = int(w * (i + 1) / (n + 1))
        sp = bool(ch.get("speaking"))
        _char(d, cx, base + (10 if i % 2 else 0), ch["id"], scale * (1.12 if sp else 1.0), sp,
              ch.get("name", CHARS.get(ch["id"], {}).get("label", "")), tag_font)

    tint = scene.get("tint")
    if tint in ("red", "dark"):
        ov = Image.new("RGB", size, (150, 0, 10) if tint == "red" else (0, 0, 0))
        img = Image.blend(img, ov, 0.32 if tint == "red" else 0.45)
        d = ImageDraw.Draw(img)
    if scene.get("title"):
        f = _font(54)
        tw = d.textlength(scene["title"], font=f)
        d.rounded_rectangle([w / 2 - tw / 2 - 36, 110, w / 2 + tw / 2 + 36, 210], radius=22,
                            fill=(15, 15, 20), outline=(235, 190, 50), width=6)
        d.text((w / 2 - tw / 2, 130), scene["title"], font=f, fill=(245, 245, 245))
    img.save(out_path, quality=92)


if __name__ == "__main__":      # quick look:  python scenes.py out.jpg
    import sys
    render_scene({"bg": "courtyard", "title": "THE OLD HARBOUR - 1820",
                  "chars": [{"id": "hero", "speaking": True}, {"id": "queen"}, {"id": "pm"}]},
                 sys.argv[1] if len(sys.argv) > 1 else "scene-test.jpg")
