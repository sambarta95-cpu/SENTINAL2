import io
import os
import unicodedata
from typing import Any, Optional
from PIL import Image, ImageDraw, ImageFilter, ImageFont

# 6 Built-in Rank Card Templates (users pick via /card)
CARD_TEMPLATES: dict[str, dict[str, Any]] = {
    "cyber_teal": {
        "label": "Cyber Teal",
        "bg_top": (10, 20, 26),
        "bg_bot": (15, 42, 52),
        "accent": (36, 198, 245),
        "accent2": (14, 165, 233),
        "pill_bg": (28, 102, 124, 155),
        "track_bg": (26, 74, 90, 175),
        "glow": (20, 165, 210),
    },
    "midnight_violet": {
        "label": "Midnight Violet",
        "bg_top": (15, 11, 28),
        "bg_bot": (34, 21, 64),
        "accent": (168, 128, 255),
        "accent2": (124, 58, 237),
        "pill_bg": (78, 48, 138, 155),
        "track_bg": (56, 36, 102, 175),
        "glow": (139, 92, 246),
    },
    "crimson_ops": {
        "label": "Crimson Ops",
        "bg_top": (22, 10, 14),
        "bg_bot": (48, 16, 26),
        "accent": (251, 92, 118),
        "accent2": (225, 29, 72),
        "pill_bg": (124, 34, 54, 155),
        "track_bg": (88, 26, 40, 175),
        "glow": (244, 63, 94),
    },
    "emerald_matrix": {
        "label": "Emerald Matrix",
        "bg_top": (8, 22, 18),
        "bg_bot": (14, 48, 36),
        "accent": (52, 211, 153),
        "accent2": (16, 185, 129),
        "pill_bg": (22, 102, 76, 155),
        "track_bg": (20, 72, 56, 175),
        "glow": (16, 185, 129),
    },
    "gold_luxe": {
        "label": "Gold Luxe",
        "bg_top": (20, 17, 11),
        "bg_bot": (44, 34, 16),
        "accent": (250, 204, 21),
        "accent2": (217, 119, 6),
        "pill_bg": (118, 86, 24, 155),
        "track_bg": (82, 62, 22, 175),
        "glow": (234, 179, 8),
    },
    "sunset_rose": {
        "label": "Sunset Rose",
        "bg_top": (22, 12, 28),
        "bg_bot": (54, 22, 46),
        "accent": (244, 114, 182),
        "accent2": (251, 146, 60),
        "pill_bg": (122, 44, 86, 155),
        "track_bg": (86, 32, 66, 175),
        "glow": (236, 72, 153),
    },
}

BOARD_THEMES = {
    "all": {"accent": (36, 198, 245), "glow": (20, 145, 210), "title": "Leaderboard", "sub": "ALL-TIME TOP 10", "col": "MESSAGES"},
    "daily": {"accent": (34, 211, 238), "glow": (14, 165, 233), "title": "Daily Board", "sub": "TODAY TOP 10 (IST)", "col": "TODAY"},
    "weekly": {"accent": (168, 128, 255), "glow": (124, 58, 237), "title": "Weekly Board", "sub": "THIS WEEK TOP 10", "col": "WEEK"},
    "monthly": {"accent": (250, 204, 21), "glow": (217, 119, 6), "title": "Monthly Board", "sub": "THIS MONTH TOP 10", "col": "MONTH"},
    "rep": {"accent": (244, 114, 182), "glow": (192, 38, 211), "title": "Rep Board", "sub": "REPUTATION TOP 10", "col": "REP"},
}

_FONT_CACHE: dict[str, Optional[str]] = {}


def _discover_font(bold: bool) -> Optional[str]:
    key = "bold" if bold else "reg"
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]

    preferred = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
            "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
            "/usr/share/fonts/dejavu/DejaVuSans.ttf",
        ]
    )
    for p in preferred:
        if os.path.exists(p):
            _FONT_CACHE[key] = p
            return p

    # Fallback scan anywhere under /usr/share/fonts
    if os.path.isdir("/usr/share/fonts"):
        found_any = None
        for root, _, files in os.walk("/usr/share/fonts"):
            for f in files:
                if not f.lower().endswith(".ttf"):
                    continue
                full = os.path.join(root, f)
                if found_any is None:
                    found_any = full
                if bold and "bold" in f.lower():
                    _FONT_CACHE[key] = full
                    return full
                if not bold and "bold" not in f.lower() and "italic" not in f.lower():
                    _FONT_CACHE[key] = full
                    return full
        if found_any:
            _FONT_CACHE[key] = found_any
            return found_any

    _FONT_CACHE[key] = None
    return None


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path = _discover_font(bold)
    if path:
        return ImageFont.truetype(path, size)
    # Pillow 10.1+ supports scalable load_default(size=...) even with zero system fonts
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _clean_text(text: str, max_len: int = 24) -> str:
    norm = unicodedata.normalize("NFKC", text or "Member")
    # Keep printable Latin/ASCII + basic punctuation so fonts never render tofu boxes
    cleaned = "".join(ch for ch in norm if 32 <= ord(ch) <= 126 or (0x00A0 <= ord(ch) <= 0x024F)).strip()
    if not cleaned:
        cleaned = "Member"
    return (cleaned[: max_len - 1] + "...") if len(cleaned) > max_len else cleaned


def _compact_num(n: int) -> str:
    n = int(n or 0)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}k"
    return str(n)


def _glass_rect(
    base: Image.Image,
    xy: list[int],
    radius: int,
    fill: tuple[int, int, int, int],
    outline: Optional[tuple[int, int, int, int]] = None,
    width: int = 1,
) -> Image.Image:
    """True RGBA composited rounded rectangle (never creates opaque white artifacts)."""
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.rounded_rectangle(xy, radius=radius, fill=fill, outline=outline, width=width)
    return Image.alpha_composite(base, layer)


def _make_bg(
    w: int,
    h: int,
    top_rgb: tuple[int, int, int],
    bot_rgb: tuple[int, int, int],
    glow_rgb: tuple[int, int, int],
    geometric: bool = True,
) -> Image.Image:
    base = Image.new("RGBA", (w, h), (*top_rgb, 255))
    draw = ImageDraw.Draw(base)
    for y in range(h):
        t = y / max(1, h - 1)
        r = int(top_rgb[0] * (1 - t) + bot_rgb[0] * t)
        g = int(top_rgb[1] * (1 - t) + bot_rgb[1] * t)
        b = int(top_rgb[2] * (1 - t) + bot_rgb[2] * t)
        draw.line([(0, y), (w, y)], fill=(r, g, b, 255))

    # Subtle geometric facets (like modern Telegram rank cards)
    if geometric:
        geo = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        gd = ImageDraw.Draw(geo)
        gd.polygon([(0, h), (int(w * 0.36), int(h * 0.45)), (int(w * 0.58), h)], fill=(255, 255, 255, 8))
        gd.polygon([(int(w * 0.48), 0), (w, int(h * 0.35)), (int(w * 0.82), h)], fill=(255, 255, 255, 7))
        gd.polygon([(int(w * 0.12), 0), (int(w * 0.42), int(h * 0.52)), (0, int(h * 0.65))], fill=(0, 0, 0, 18))
        base = Image.alpha_composite(base, geo)

    # Ambient neon glow orbs
    orbs = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(orbs)
    od.ellipse([-140, -140, 360, 320], fill=(*glow_rgb, 65))
    od.ellipse([w - 380, h - 300, w + 140, h + 160], fill=(*glow_rgb, 55))
    orbs = orbs.filter(ImageFilter.GaussianBlur(95))
    return Image.alpha_composite(base, orbs)


def _make_avatar(
    avatar_bytes: Optional[bytes],
    name: str,
    size: int,
    ring_rgb: tuple[int, int, int],
    shape: str = "rounded",
) -> Image.Image:
    pad = 4
    canvas = Image.new("RGBA", (size + pad * 2, size + pad * 2), (0, 0, 0, 0))

    img = None
    if avatar_bytes:
        try:
            src = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA")
            # Center-crop square before resize
            side = min(src.width, src.height)
            left = (src.width - side) // 2
            top = (src.height - side) // 2
            img = src.crop((left, top, left + side, top + side)).resize((size, size), Image.LANCZOS)
        except Exception:
            img = None

    if img is None:
        img = Image.new("RGBA", (size, size), (24, 38, 52, 255))
        d = ImageDraw.Draw(img)
        letter = (_clean_text(name, 2)[0] if name else "M").upper()
        font = _load_font(int(size * 0.46), bold=True)
        d.text((size // 2, size // 2), letter, fill=(235, 245, 255, 255), font=font, anchor="mm")

    mask = Image.new("L", (size, size), 0)
    md = ImageDraw.Draw(mask)
    cd = ImageDraw.Draw(canvas)
    if shape == "circle":
        md.ellipse([0, 0, size - 1, size - 1], fill=255)
        canvas.paste(img, (pad, pad), mask)
        cd.ellipse([1, 1, size + pad * 2 - 2, size + pad * 2 - 2], outline=(*ring_rgb, 220), width=3)
    else:
        rad = max(16, int(size * 0.20))
        md.rounded_rectangle([0, 0, size - 1, size - 1], radius=rad, fill=255)
        canvas.paste(img, (pad, pad), mask)
        cd.rounded_rectangle([1, 1, size + pad * 2 - 2, size + pad * 2 - 2], radius=rad + 2, outline=(*ring_rgb, 150), width=2)

    return canvas


def _draw_stat_icon(draw: ImageDraw.ImageDraw, kind: str, cx: int, cy: int, color: tuple[int, int, int, int]) -> None:
    if kind == "rank":
        # 3 ascending signal bars
        draw.rounded_rectangle([cx - 12, cy + 2, cx - 6, cy + 12], radius=2, fill=color)
        draw.rounded_rectangle([cx - 3, cy - 4, cx + 3, cy + 12], radius=2, fill=color)
        draw.rounded_rectangle([cx + 6, cy - 11, cx + 12, cy + 12], radius=2, fill=color)
    elif kind == "chat":
        # Chat bubble
        draw.rounded_rectangle([cx - 12, cy - 10, cx + 12, cy + 6], radius=4, fill=color)
        draw.polygon([(cx - 6, cy + 5), (cx - 11, cy + 13), (cx + 1, cy + 5)], fill=color)
    else:
        # Diamond / Rep emblem
        draw.polygon([(cx, cy - 12), (cx + 11, cy), (cx, cy + 12), (cx - 11, cy)], fill=color)


def render_rank_card(
    user: dict[str, Any],
    chat_title: str,
    avatar_bytes: Optional[bytes],
    prefs: Optional[dict[str, Any]] = None,
) -> bytes:
    prefs = prefs or {}
    tpl = CARD_TEMPLATES.get(prefs.get("template", "cyber_teal"), CARD_TEMPLATES["cyber_teal"])
    shape = prefs.get("avatar_shape", "rounded")
    tagline = (prefs.get("tagline") or "").strip()

    accent = tpl["accent"]
    accent2 = tpl["accent2"]
    w, h = 1120, 490
    img = _make_bg(w, h, tpl["bg_top"], tpl["bg_bot"], tpl["glow"], geometric=True)

    # Subtle outer frame
    img = _glass_rect(img, [14, 14, w - 14, h - 14], radius=28, fill=(0, 0, 0, 35), outline=(*accent, 75), width=2)

    # Top-left Avatar (rounded square by default, matching reference)
    av = _make_avatar(avatar_bytes, user["name"], 136, accent, shape=shape)
    img.alpha_composite(av, (52, 46))

    # Top-right subtle badge
    badge_txt = "TOP #1" if user["rank"] == 1 else tpl["label"].upper()
    badge_col = (250, 204, 21) if user["rank"] == 1 else accent
    f_badge = _load_font(18, bold=True)
    tmp_draw = ImageDraw.Draw(img)
    bb = tmp_draw.textbbox((0, 0), badge_txt, font=f_badge)
    bw = (bb[2] - bb[0]) + 32
    img = _glass_rect(
        img,
        [w - 52 - bw, 50, w - 52, 86],
        radius=18,
        fill=(*badge_col, 42),
        outline=(*badge_col, 165),
        width=1,
    )

    draw = ImageDraw.Draw(img)
    draw.text((w - 52 - bw // 2, 68), badge_txt, fill=(*badge_col, 255), font=f_badge, anchor="mm")

    # Name, @handle, and optional custom tagline
    f_name = _load_font(44, bold=True)
    f_handle = _load_font(31, bold=True)
    f_tag = _load_font(20, bold=False)

    draw.text((224, 78), _clean_text(user["name"], 22), fill=(255, 255, 255, 255), font=f_name, anchor="lm")
    handle = f"@{user['username']}" if user.get("username") else _clean_text(chat_title or "Group", 24)
    draw.text((224, 128), _clean_text(handle, 26), fill=(*accent, 255), font=f_handle, anchor="lm")
    sub_line = _clean_text(tagline, 38) if tagline else f"{_clean_text(chat_title or 'Group', 24)}  |  Sentinel Rank"
    draw.text((224, 168), sub_line, fill=(175, 198, 210, 235), font=f_tag, anchor="lm")

    # Level Heading + XP meta
    f_lvl_lbl = _load_font(28, bold=True)
    f_lvl_num = _load_font(30, bold=True)
    f_meta = _load_font(20, bold=False)

    lvl_prefix = "Current Level: "
    draw.text((54, 232), lvl_prefix, fill=(242, 248, 252, 255), font=f_lvl_lbl, anchor="lm")
    pb = draw.textbbox((0, 0), lvl_prefix, font=f_lvl_lbl)
    draw.text((54 + (pb[2] - pb[0]) + 4, 232), str(user["level"]), fill=(*accent, 255), font=f_lvl_num, anchor="lm")

    xp_txt = f"{user['current_xp']:,} / {user['needed_xp']:,} msgs ({user['percent']}%)"
    draw.text((w - 54, 234), xp_txt, fill=(178, 200, 214, 230), font=f_meta, anchor="rm")

    # Progress Bar Track
    bx1, by1, bx2, by2 = 54, 266, w - 54, 306
    bar_h = by2 - by1
    img = _glass_rect(img, [bx1, by1, bx2, by2], radius=bar_h // 2, fill=tpl["track_bg"])

    # Progress Bar Gradient Fill
    usable_w = (bx2 - bx1) - 68
    fill_w = max(bar_h, int(usable_w * (max(5, user["percent"]) / 100.0)))
    fill_img = Image.new("RGBA", (fill_w, bar_h), (0, 0, 0, 0))
    fd = ImageDraw.Draw(fill_img)
    for x in range(fill_w):
        t = x / max(1, fill_w - 1)
        r = int(accent2[0] * (1 - t) + accent[0] * t)
        g = int(accent2[1] * (1 - t) + accent[1] * t)
        b = int(accent2[2] * (1 - t) + accent[2] * t)
        fd.line([(x, 0), (x, bar_h)], fill=(r, g, b, 255))
    fmask = Image.new("L", (fill_w, bar_h), 0)
    ImageDraw.Draw(fmask).rounded_rectangle([0, 0, fill_w - 1, bar_h - 1], radius=bar_h // 2, fill=255)
    img.paste(fill_img, (bx1, by1), fmask)

    # Glowing Circular Knob on Progress Tip (matches reference)
    knob_x = bx1 + fill_w - bar_h // 2
    knob_y = (by1 + by2) // 2
    knob_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    kd = ImageDraw.Draw(knob_layer)
    kd.ellipse([knob_x - 24, knob_y - 24, knob_x + 24, knob_y + 24], fill=(*accent, 255))
    img = Image.alpha_composite(img, knob_layer)

    # Next level number inside right side of bar
    draw = ImageDraw.Draw(img)
    f_next = _load_font(26, bold=True)
    draw.text((bx2 - 22, knob_y), str(user["level"] + 1), fill=(255, 255, 255, 255), font=f_next, anchor="rm")

    # Bottom 3 Stat Capsules (Rank | Chat Message Count | Reputation)
    cols = [
        ("Rank", f"#{user['rank']}/{user['total_members']}", "rank"),
        ("Chat Message Count", f"{_compact_num(user['total_messages'])} Messages", "chat"),
        ("Reputation", f"{int(user.get('rep', 0)):,} Rep", "rep"),
    ]
    f_col_lbl = _load_font(23, bold=True)
    f_col_val = _load_font(28, bold=True)

    gap = 28
    col_w = (w - 108 - gap * 2) // 3
    pill_y1, pill_y2 = 382, 448
    pill_cy = (pill_y1 + pill_y2) // 2

    for i, (label, val, icon_kind) in enumerate(cols):
        cx1 = 54 + i * (col_w + gap)
        cx2 = cx1 + col_w
        # Draw translucent pill
        img = _glass_rect(img, [cx1, pill_y1, cx2, pill_y2], radius=33, fill=tpl["pill_bg"], outline=(*accent, 85), width=1)
        # Bright accent circle icon badge on left
        icon_cx = cx1 + 34
        icon_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        idraw = ImageDraw.Draw(icon_layer)
        idraw.ellipse([icon_cx - 24, pill_cy - 24, icon_cx + 24, pill_cy + 24], fill=(*accent, 255))
        _draw_stat_icon(idraw, icon_kind, icon_cx, pill_cy, (12, 26, 36, 255))
        img = Image.alpha_composite(img, icon_layer)

        draw = ImageDraw.Draw(img)
        draw.text((cx1 + 4, 354), label, fill=(242, 248, 252, 255), font=f_col_lbl, anchor="lm")
        draw.text((cx1 + 72, pill_cy), val, fill=(255, 255, 255, 255), font=f_col_val, anchor="lm")

    out = io.BytesIO()
    img.convert("RGB").save(out, format="PNG", optimize=True)
    return out.getvalue()


def render_leaderboard_card(
    period: str,
    chat_title: str,
    rows: list[dict[str, Any]],
    avatars: dict[int, Optional[bytes]],
) -> bytes:
    theme = BOARD_THEMES.get(period, BOARD_THEMES["all"])
    accent = theme["accent"]

    visible_rows = rows[:10]
    row_h = 90
    row_count = max(1, len(visible_rows))
    w = 980
    # Dynamic height so short Rep/Daily boards never leave a massive blank void
    h = 250 + row_count * row_h + 88

    img = _make_bg(w, h, (11, 16, 28), (18, 28, 46), theme["glow"], geometric=True)

    f_brand = _load_font(26, bold=True)
    f_title = _load_font(50, bold=True)
    f_sub = _load_font(20, bold=True)
    f_hdr = _load_font(18, bold=True)
    f_rank = _load_font(28, bold=True)
    f_name = _load_font(26, bold=True)
    f_lvl = _load_font(18, bold=True)
    f_score = _load_font(28, bold=True)
    f_foot = _load_font(18, bold=False)

    # Top-right Period Pill (true alpha glass!)
    tmp_draw = ImageDraw.Draw(img)
    sb = tmp_draw.textbbox((0, 0), theme["sub"], font=f_sub)
    sub_w = (sb[2] - sb[0]) + 36
    img = _glass_rect(
        img,
        [w - 48 - sub_w, 114, w - 48, 156],
        radius=20,
        fill=(*accent, 42),
        outline=(*accent, 180),
        width=2,
    )

    draw = ImageDraw.Draw(img)
    # Brand Bar
    draw.rounded_rectangle([46, 36, 62, 70], radius=4, fill=(*accent, 255))
    draw.text((76, 53), "SENTINEL", fill=(246, 250, 255, 255), font=f_brand, anchor="lm")
    draw.text((w - 48, 53), _clean_text(chat_title or "Group", 24), fill=(175, 192, 218, 255), font=f_sub, anchor="rm")
    draw.line([(46, 88), (w - 46, 88)], fill=(255, 255, 255, 34), width=1)

    # Title + Sub-pill text
    draw.text((46, 134), theme["title"], fill=(255, 255, 255, 255), font=f_title, anchor="lm")
    draw.text((w - 48 - sub_w // 2, 135), theme["sub"], fill=(*accent, 255), font=f_sub, anchor="mm")

    # Column Headers
    draw.text((56, 206), "MEMBER", fill=(150, 168, 198, 255), font=f_hdr, anchor="lm")
    draw.text((w - 56, 206), theme["col"], fill=(150, 168, 198, 255), font=f_hdr, anchor="rm")

    y = 236
    for idx, row in enumerate(visible_rows, 1):
        cy = y + (row_h - 10) // 2
        if idx == 1:
            img = _glass_rect(
                img, [44, y, w - 44, y + row_h - 10], radius=18,
                fill=(*accent, 46), outline=(*accent, 200), width=2,
            )
        else:
            img = _glass_rect(
                img, [44, y, w - 44, y + row_h - 10], radius=15,
                fill=(255, 255, 255, 16), outline=(255, 255, 255, 32), width=1,
            )

        # Avatar
        av = _make_avatar(avatars.get(row["user_id"]), row["name"], 56, accent if idx <= 3 else (120, 138, 170), shape="circle")
        img.alpha_composite(av, (118, cy - 32))

        draw = ImageDraw.Draw(img)
        rank_color = (*accent, 255) if idx <= 3 else (165, 180, 210, 255)
        draw.text((82, cy), f"{idx:02d}", fill=rank_color, font=f_rank, anchor="mm")
        draw.text((202, cy), _clean_text(row["name"], 24), fill=(248, 250, 255, 255), font=f_name, anchor="lm")

        # Score right-aligned
        score_str = f"{int(row['score']):,}"
        scb = draw.textbbox((0, 0), score_str, font=f_score)
        score_w = scb[2] - scb[0]
        draw.text((w - 64, cy), score_str, fill=(255, 255, 255, 255), font=f_score, anchor="rm")

        # Frosted dark LVL pill (true alpha glass!)
        if period != "rep":
            lvl_str = f"LVL {row['level']}"
            lb = draw.textbbox((0, 0), lvl_str, font=f_lvl)
            pw = (lb[2] - lb[0]) + 26
            px2 = (w - 64) - score_w - 22
            px1 = px2 - pw
            img = _glass_rect(
                img, [px1, cy - 17, px2, cy + 17], radius=12,
                fill=(*accent, 34), outline=(*accent, 145), width=1,
            )
            draw = ImageDraw.Draw(img)
            draw.text(((px1 + px2) // 2, cy), lvl_str, fill=(*accent, 255), font=f_lvl, anchor="mm")

        y += row_h

    if not visible_rows:
        draw = ImageDraw.Draw(img)
        msg = "No reputation points yet. Reply to someone with /rep!" if period == "rep" else "No messages recorded yet."
        draw.text((w // 2, y + 36), msg, fill=(170, 185, 212, 255), font=f_name, anchor="mm")

    # Footer
    draw = ImageDraw.Draw(img)
    draw.line([(46, h - 68), (w - 46, h - 68)], fill=(255, 255, 255, 28), width=1)
    draw.text((48, h - 38), "SENTINEL  |  STATS & MODERATION", fill=(145, 160, 190, 255), font=f_foot, anchor="lm")
    draw.text((w - 48, h - 38), "Powered by Sentinel Engine", fill=(145, 160, 190, 255), font=f_foot, anchor="rm")

    out = io.BytesIO()
    img.convert("RGB").save(out, format="PNG", optimize=True)
    return out.getvalue()
