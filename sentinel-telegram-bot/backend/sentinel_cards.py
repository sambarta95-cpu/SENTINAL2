import io
import math
import os
import random
from typing import Any, Optional
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from sentinel_tags import compute_framed_sleek_badge

CARD_TEMPLATES: dict[str, dict[str, Any]] = {
    "sentinel_signature": {
        "label": "Sentinel Violet",
        "bg_top": (12, 10, 28),
        "bg_bot": (34, 28, 78),
        "accent": (176, 140, 255),
        "accent2": (118, 96, 232),
        "accent_hex": "#b08cff",
        "accent2_hex": "#6c52e0",
        "glow_rgba": "rgba(176, 140, 255, 0.34)",
        "card_fill": (20, 17, 46, 210),
        "border": (205, 195, 255, 95),
        "text": (244, 243, 255),
        "muted": (172, 168, 214),
    },
    "anime_manga": {
        "label": "Anime / Manga",
        "bg_top": (18, 12, 24),
        "bg_bot": (44, 16, 36),
        "accent": (255, 94, 138),
        "accent2": (196, 48, 102),
        "accent_hex": "#ff5e8a",
        "accent2_hex": "#c43066",
        "glow_rgba": "rgba(255, 94, 138, 0.32)",
        "card_fill": (24, 16, 32, 220),
        "border": (255, 130, 165, 115),
        "text": (255, 248, 252),
        "muted": (212, 168, 186),
    },
    "retro_voxel": {
        "label": "Retro Voxel",
        "bg_top": (18, 18, 42),
        "bg_bot": (40, 38, 94),
        "accent": (198, 206, 255),
        "accent2": (116, 126, 236),
        "accent_hex": "#c6ceff",
        "accent2_hex": "#747eec",
        "glow_rgba": "rgba(160, 172, 255, 0.34)",
        "card_fill": (26, 26, 62, 224),
        "border": (210, 218, 255, 130),
        "text": (246, 248, 255),
        "muted": (176, 184, 230),
    },
    "cyber_hud": {
        "label": "Cyber HUD",
        "bg_top": (6, 14, 22),
        "bg_bot": (10, 32, 46),
        "accent": (48, 232, 255),
        "accent2": (14, 148, 214),
        "accent_hex": "#30e8ff",
        "accent2_hex": "#0e94d6",
        "glow_rgba": "rgba(48, 232, 255, 0.30)",
        "card_fill": (8, 22, 34, 218),
        "border": (72, 232, 255, 110),
        "text": (235, 252, 255),
        "muted": (132, 194, 214),
    },
    "noir_luxury": {
        "label": "Noir Luxury",
        "bg_top": (10, 10, 12),
        "bg_bot": (24, 22, 20),
        "accent": (232, 196, 120),
        "accent2": (166, 130, 68),
        "accent_hex": "#e8c478",
        "accent2_hex": "#a68244",
        "glow_rgba": "rgba(232, 196, 120, 0.28)",
        "card_fill": (18, 17, 18, 225),
        "border": (232, 196, 120, 105),
        "text": (250, 247, 240),
        "muted": (176, 168, 152),
    },
    "celestial_astral": {
        "label": "Celestial Astral",
        "bg_top": (7, 9, 26),
        "bg_bot": (24, 22, 68),
        "accent": (142, 188, 255),
        "accent2": (146, 102, 255),
        "accent_hex": "#8ebcff",
        "accent2_hex": "#9266ff",
        "glow_rgba": "rgba(142, 188, 255, 0.32)",
        "card_fill": (14, 16, 44, 210),
        "border": (176, 208, 255, 95),
        "text": (242, 246, 255),
        "muted": (164, 178, 220),
    },
    "kyoto_zen": {
        "label": "Kyoto Zen",
        "bg_top": (22, 18, 30),
        "bg_bot": (44, 34, 52),
        "accent": (244, 176, 198),
        "accent2": (182, 120, 160),
        "accent_hex": "#f4b0c6",
        "accent2_hex": "#b678a0",
        "glow_rgba": "rgba(244, 176, 198, 0.28)",
        "card_fill": (30, 24, 40, 205),
        "border": (244, 196, 214, 90),
        "text": (252, 246, 250),
        "muted": (196, 176, 192),
    },
}


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf" if bold else "/System/Library/Fonts/Supplemental/Arial.ttf",
        "C:/Windows/Fonts/segoeuib.ttf" if bold else "C:/Windows/Fonts/segoeui.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass
    return ImageFont.load_default()


def _vertical_gradient(w: int, h: int, top: tuple[int, int, int], bot: tuple[int, int, int]) -> Image.Image:
    base = Image.new("RGBA", (w, h))
    draw = ImageDraw.Draw(base)
    for y in range(h):
        t = y / max(1, h - 1)
        r = int(top[0] + (bot[0] - top[0]) * t)
        g = int(top[1] + (bot[1] - top[1]) * t)
        b = int(top[2] + (bot[2] - top[2]) * t)
        draw.line([(0, y), (w, y)], fill=(r, g, b, 255))
    return base


def _draw_voxel_speech_watermark(img: Image.Image, cx: int, cy: int, scale: int, accent: tuple[int, int, int]) -> None:
    """Draws a crisp 3D extruded pixel speech-bubble emblem inspired by the Sentinel logo."""
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    grid = [
        "....XXXXX....",
        "..XXXXXXXXX..",
        ".XXXXXXXXXXX.",
        ".XX.XX.XX.XX.",
        ".XXXXXXXXXXX.",
        "..XXXXXXXXX..",
        "...XXXXXXX...",
        "..XXX........",
        ".XX..........",
    ]
    depth = max(3, scale // 2)
    shadow_col = (accent[0] // 2, accent[1] // 2, min(255, accent[2]), 34)
    face_col = (232, 232, 255, 42)
    ox = cx - (len(grid[0]) * scale) // 2
    oy = cy - (len(grid) * scale) // 2

    for r_idx, row in enumerate(grid):
        for c_idx, ch in enumerate(row):
            if ch == "X":
                x0, y0 = ox + c_idx * scale, oy + r_idx * scale
                d.rectangle([x0 + depth, y0 + depth, x0 + scale + depth, y0 + scale + depth], fill=shadow_col)
    for r_idx, row in enumerate(grid):
        for c_idx, ch in enumerate(row):
            if ch == "X":
                x0, y0 = ox + c_idx * scale, oy + r_idx * scale
                d.rectangle([x0, y0, x0 + scale, y0 + scale], fill=face_col)

    img.alpha_composite(layer)


def _decorate_background(img: Image.Image, tpl_key: str, tpl: dict[str, Any]) -> None:
    w, h = img.size
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    ac = tpl["accent"]
    ac2 = tpl["accent2"]

    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([-120, -100, 360, 320], fill=(ac[0], ac[1], ac[2], 62))
    gd.ellipse([w - 340, h - 260, w + 100, h + 120], fill=(ac2[0], ac2[1], ac2[2], 58))
    glow = glow.filter(ImageFilter.GaussianBlur(54))
    img.alpha_composite(glow)

    if tpl_key == "sentinel_signature":
        _draw_voxel_speech_watermark(img, w - 155, 118, 12, ac)
        d.arc([w - 280, -40, w - 10, 230], 0, 360, fill=(215, 205, 255, 36), width=2)

    elif tpl_key == "anime_manga":
        for y in range(20, h, 20):
            for x in range(w - 260, w, 20):
                d.ellipse([x, y, x + 4, y + 4], fill=(ac[0], ac[1], ac[2], 32))
        d.polygon([(w - 260, 0), (w, 0), (w, h), (w - 350, h)], fill=(ac[0], ac[1], ac[2], 22))
        d.line([(w - 260, 0), (w - 350, h)], fill=(ac[0], ac[1], ac[2], 125), width=3)
        for ang in range(-30, 35, 10):
            rad = math.radians(ang)
            d.line(
                [(120, 130), (120 + int(math.cos(rad) * 260), 130 + int(math.sin(rad) * 260))],
                fill=(255, 255, 255, 24),
                width=2,
            )

    elif tpl_key == "retro_voxel":
        for x in range(0, w, 28):
            d.line([(x, 0), (x, h)], fill=(190, 200, 255, 18), width=1)
        for y in range(0, h, 28):
            d.line([(0, y), (w, y)], fill=(190, 200, 255, 18), width=1)
        _draw_voxel_speech_watermark(img, w - 150, 115, 13, ac)

    elif tpl_key == "cyber_hud":
        for y in range(0, h, 6):
            d.line([(0, y), (w, y)], fill=(ac[0], ac[1], ac[2], 12), width=1)
        for x in range(40, w, 80):
            d.line([(x, 0), (x, h)], fill=(ac[0], ac[1], ac[2], 16), width=1)
        d.arc([50, 42, 210, 202], 20, 150, fill=(ac[0], ac[1], ac[2], 120), width=2)
        d.arc([50, 42, 210, 202], 200, 330, fill=(ac[0], ac[1], ac[2], 120), width=2)

    elif tpl_key == "noir_luxury":
        for pad in (14, 22):
            d.rectangle([pad, pad, w - pad, h - pad], outline=(ac[0], ac[1], ac[2], 55 if pad == 14 else 24), width=1)
        d.line([(44, h - 44), (w - 44, h - 44)], fill=(ac[0], ac[1], ac[2], 70), width=1)

    elif tpl_key == "celestial_astral":
        rng = random.Random(42)
        pts = [(rng.randint(30, w - 30), rng.randint(25, h - 25)) for _ in range(42)]
        for i, (px, py) in enumerate(pts):
            r = 2 if i % 5 == 0 else 1
            d.ellipse([px - r, py - r, px + r, py + r], fill=(235, 244, 255, 165 if r == 2 else 95))
        for a, b in ((2, 7), (7, 14), (14, 21), (26, 31), (31, 37)):
            d.line([pts[a], pts[b]], fill=(ac[0], ac[1], ac[2], 52), width=1)

    elif tpl_key == "kyoto_zen":
        rng = random.Random(77)
        for _ in range(18):
            px, py = rng.randint(40, w - 40), rng.randint(20, h - 20)
            d.ellipse([px, py, px + 14, py + 7], fill=(ac[0], ac[1], ac[2], 58))
        d.ellipse([-80, h - 130, w + 80, h + 160], fill=(255, 225, 240, 20))

    img.alpha_composite(overlay)


def _prepare_avatar(
    avatar_bytes: Optional[bytes], size: int, shape: str, initials: str, accent: tuple[int, int, int]
) -> Image.Image:
    av = None
    if avatar_bytes:
        try:
            av = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA")
            side = min(av.size)
            left = (av.width - side) // 2
            top = (av.height - side) // 2
            av = av.crop((left, top, left + side, top + side)).resize((size, size), Image.Resampling.LANCZOS)
        except Exception:
            av = None

    if av is None:
        av = Image.new("RGBA", (size, size), (28, 24, 58, 255))
        d = ImageDraw.Draw(av)
        fnt = _load_font(int(size * 0.44), bold=True)
        d.text((size // 2, size // 2), initials, fill=(245, 245, 255, 255), font=fnt, anchor="mm")

    mask = Image.new("L", (size, size), 0)
    md = ImageDraw.Draw(mask)
    if shape == "rounded":
        md.rounded_rectangle([0, 0, size - 1, size - 1], radius=int(size * 0.24), fill=255)
    else:
        md.ellipse([0, 0, size - 1, size - 1], fill=255)

    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(av, (0, 0), mask)
    return out


def render_rank_card(
    rank_data: dict[str, Any],
    chat_title: str,
    avatar_bytes: Optional[bytes] = None,
    prefs: Optional[dict[str, str]] = None,
    badge_text: Optional[str] = None,
) -> bytes:
    prefs = prefs or {}
    tpl_key = prefs.get("template", "sentinel_signature")
    if tpl_key == "midnight_violet" or tpl_key not in CARD_TEMPLATES:
        tpl_key = "sentinel_signature"
    tpl = CARD_TEMPLATES[tpl_key]
    shape = prefs.get("avatar_shape", "circle")
    tagline = (prefs.get("tagline") or "").strip()

    w, h = 960, 420
    img = _vertical_gradient(w, h, tpl["bg_top"], tpl["bg_bot"])
    _decorate_background(img, tpl_key, tpl)

    panel = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    pd = ImageDraw.Draw(panel)
    if tpl_key == "retro_voxel":
        pd.rectangle([28, 26, w - 28, h - 26], fill=tpl["card_fill"], outline=tpl["border"], width=3)
        pd.rectangle([34, 32, w - 34, h - 32], outline=(tpl["accent"][0], tpl["accent"][1], tpl["accent"][2], 60), width=1)
    elif tpl_key == "cyber_hud":
        cut = 24
        poly = [
            (28 + cut, 26), (w - 28, 26),
            (w - 28, h - 26 - cut), (w - 28 - cut, h - 26),
            (28, h - 26), (28, 26 + cut),
        ]
        pd.polygon(poly, fill=tpl["card_fill"], outline=tpl["border"])
    else:
        radius = 28 if tpl_key != "noir_luxury" else 14
        pd.rounded_rectangle([28, 26, w - 28, h - 26], radius=radius, fill=tpl["card_fill"], outline=tpl["border"], width=2)
    img.alpha_composite(panel)

    d = ImageDraw.Draw(img)
    ac = tpl["accent"]
    txt = tpl["text"]
    mut = tpl["muted"]

    av_size = 136
    av_x, av_y = 62, 56
    name = (rank_data.get("name") or "Member").strip()
    initials = (name[0] if name else "S").upper()
    av = _prepare_avatar(avatar_bytes, av_size, shape, initials, ac)

    ring_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    rd = ImageDraw.Draw(ring_layer)
    if shape == "rounded":
        rd.rounded_rectangle([av_x - 5, av_y - 5, av_x + av_size + 5, av_y + av_size + 5], radius=34, outline=ac + (220,), width=4)
    else:
        rd.ellipse([av_x - 5, av_y - 5, av_x + av_size + 5, av_y + av_size + 5], outline=ac + (220,), width=4)
    img.alpha_composite(ring_layer)
    img.alpha_composite(av, (av_x, av_y))

    f_name = _load_font(34, bold=True)
    f_sub = _load_font(20, bold=False)
    f_badge = _load_font(19, bold=True)
    f_lbl = _load_font(16, bold=True)
    f_val = _load_font(25, bold=True)
    f_small = _load_font(16, bold=False)

    ix = 224
    display_name = name[:20] + ("…" if len(name) > 20 else "")
    d.text((ix, 58), display_name, fill=txt, font=f_name)

    username = (rank_data.get("username") or "").strip()
    handle = f"@{username}" if username else f"ID {rank_data.get('user_id', '')}"
    d.text((ix, 102), f"{handle}  •  {chat_title[:24]}", fill=mut, font=f_sub)

    if badge_text is None:
        badge_text = compute_framed_sleek_badge(rank_data).get("tag") or f"「★ ʟᴠʟ {rank_data.get('level', 1)}」"

    pill_y = 138
    pill_box = d.textbbox((0, 0), badge_text, font=f_badge)
    pill_w = max(145, (pill_box[2] - pill_box[0]) + 34)
    d.rounded_rectangle([ix, pill_y, ix + pill_w, pill_y + 38], radius=12, fill=(ac[0], ac[1], ac[2], 42), outline=ac + (170,), width=2)
    d.text((ix + pill_w // 2, pill_y + 19), badge_text, fill=txt, font=f_badge, anchor="mm")

    if tagline:
        d.text((ix + pill_w + 16, pill_y + 10), f"“{tagline[:30]}”", fill=mut, font=f_small)

    cat_lbl = f"SENTINEL // {tpl['label'].upper()}" if tpl_key == "cyber_hud" else tpl["label"].upper()
    d.text((w - 56, 48), cat_lbl, fill=ac, font=f_lbl, anchor="ra")

    bar_x, bar_y, bar_w, bar_h = 62, 224, w - 124, 26
    lvl = int(rank_data.get("level", 1))
    cur_xp = int(rank_data.get("current_xp", 0))
    need_xp = max(1, int(rank_data.get("needed_xp", 100)))
    pct = max(4, min(100, int(rank_data.get("percent", 0))))

    d.text((bar_x, bar_y - 24), f"LEVEL {lvl}", fill=ac, font=f_lbl)
    d.text((bar_x + bar_w, bar_y - 24), f"{cur_xp:,} / {need_xp:,} msgs ({pct}%)", fill=mut, font=f_small, anchor="ra")

    bar_glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    bgd = ImageDraw.Draw(bar_glow)
    fill_w = int(bar_w * (pct / 100.0))
    bgd.rounded_rectangle([bar_x - 4, bar_y - 4, bar_x + fill_w + 4, bar_y + bar_h + 4], radius=14, fill=ac + (95,))
    bar_glow = bar_glow.filter(ImageFilter.GaussianBlur(10))
    img.alpha_composite(bar_glow)

    if tpl_key in ("retro_voxel", "cyber_hud"):
        segs = 20
        gap = 5
        sw = (bar_w - gap * (segs - 1)) // segs
        lit = max(1, round(segs * pct / 100))
        for i in range(segs):
            sx = bar_x + i * (sw + gap)
            col = ac if i < lit else (255, 255, 255, 24)
            d.rectangle([sx, bar_y + 2, sx + sw, bar_y + bar_h - 2], fill=col)
    else:
        track_h = 10 if tpl_key == "noir_luxury" else bar_h
        ty = bar_y + (bar_h - track_h) // 2
        d.rounded_rectangle([bar_x, ty, bar_x + bar_w, ty + track_h], radius=track_h // 2, fill=(255, 255, 255, 24))
        d.rounded_rectangle([bar_x, ty, bar_x + max(track_h, fill_w), ty + track_h], radius=track_h // 2, fill=ac)

    stats = [
        ("RANK", f"#{rank_data.get('rank', 0)} / {rank_data.get('total_members', 0)}"),
        ("MESSAGES", f"{int(rank_data.get('total_messages', 0)):,}"),
        ("STREAK", f"{int(rank_data.get('current_streak', 0))} DAY"),
        ("REPUTATION", f"{int(rank_data.get('rep', 0)):,}"),
    ]
    pill_gap = 16
    card_w = (bar_w - pill_gap * 3) // 4
    sy = 278
    sh = 86
    for i, (slbl, sval) in enumerate(stats):
        px = bar_x + i * (card_w + pill_gap)
        rad = 6 if tpl_key in ("retro_voxel", "cyber_hud") else 16
        d.rounded_rectangle([px, sy, px + card_w, sy + sh], radius=rad, fill=(10, 10, 22, 130), outline=tpl["border"], width=1)
        d.text((px + card_w // 2, sy + 24), slbl, fill=mut, font=f_lbl, anchor="mm")
        d.text((px + card_w // 2, sy + 56), sval, fill=txt, font=f_val, anchor="mm")

    out = io.BytesIO()
    img.convert("RGB").save(out, format="PNG", optimize=True)
    return out.getvalue()


def render_leaderboard_card(
    period: str,
    chat_title: str,
    rows: list[dict[str, Any]],
    avatars: dict[int, Optional[bytes]],
) -> bytes:
    tpl = CARD_TEMPLATES["sentinel_signature"]
    w = 920
    row_h = 68
    top_pad = 112
    h = max(320, top_pad + len(rows) * row_h + 36)

    img = _vertical_gradient(w, h, tpl["bg_top"], tpl["bg_bot"])
    _decorate_background(img, "sentinel_signature", tpl)
    d = ImageDraw.Draw(img)

    f_title = _load_font(30, bold=True)
    f_sub = _load_font(18, bold=False)
    f_row = _load_font(21, bold=True)
    f_meta = _load_font(17, bold=False)

    titles = {
        "daily": "DAILY LEADERBOARD",
        "weekly": "WEEKLY LEADERBOARD",
        "monthly": "MONTHLY LEADERBOARD",
        "all": "ALL-TIME LEADERBOARD",
        "rep": "REPUTATION BOARD",
        "streaks": "ACTIVE STREAKS BOARD",
    }
    d.text((42, 30), titles.get(period, "LEADERBOARD"), fill=tpl["text"], font=f_title)
    d.text((42, 68), f"{chat_title[:36]}  •  SENTINEL", fill=tpl["muted"], font=f_sub)

    if not rows:
        d.text((w // 2, h // 2 + 20), "No activity recorded yet.", fill=tpl["muted"], font=f_row, anchor="mm")
    else:
        for idx, r in enumerate(rows):
            ry = top_pad + idx * row_h
            d.rounded_rectangle([36, ry, w - 36, ry + row_h - 10], radius=16, fill=(18, 16, 40, 195), outline=tpl["border"], width=1)
            rank_col = (
                (252, 211, 77) if idx == 0
                else ((215, 224, 240) if idx == 1 else ((226, 152, 108) if idx == 2 else tpl["accent"]))
            )
            d.text((68, ry + 29), f"#{r['rank']}", fill=rank_col, font=f_row, anchor="mm")

            av = _prepare_avatar(
                avatars.get(r["user_id"]), 42, "circle", (r["name"][0] if r.get("name") else "M").upper(), tpl["accent"]
            )
            img.alpha_composite(av, (104, ry + 8))

            nm = (r.get("name") or "Member")[:24]
            d.text((162, ry + 16), nm, fill=tpl["text"], font=f_row)
            d.text((162, ry + 41), f"LVL {r.get('level', 1)}", fill=tpl["muted"], font=f_meta)

            unit = "rep" if period == "rep" else ("days" if period == "streaks" else "msgs")
            d.text((w - 58, ry + 29), f"{int(r.get('score', 0)):,} {unit}", fill=tpl["accent"], font=f_row, anchor="rm")

    out = io.BytesIO()
    img.convert("RGB").save(out, format="PNG", optimize=True)
    return out.getvalue()
