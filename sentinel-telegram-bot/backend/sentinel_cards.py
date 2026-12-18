import io
import os
import unicodedata
from typing import Any, Optional
from PIL import Image, ImageDraw, ImageFilter, ImageFont

THEMES = {
    "all": {"accent": (56, 189, 248), "glow": (99, 102, 241), "title": "Leaderboard", "sub": "ALL-TIME TOP 10", "col": "MESSAGES"},
    "daily": {"accent": (34, 211, 238), "glow": (14, 165, 233), "title": "Daily Board", "sub": "TODAY'S TOP 10 (IST)", "col": "TODAY"},
    "weekly": {"accent": (167, 139, 250), "glow": (124, 58, 237), "title": "Weekly Board", "sub": "THIS WEEK TOP 10", "col": "WEEK"},
    "monthly": {"accent": (250, 204, 21), "glow": (234, 88, 12), "title": "Monthly Board", "sub": "THIS MONTH TOP 10", "col": "MONTH"},
    "rep": {"accent": (244, 114, 182), "glow": (192, 38, 211), "title": "Rep Board", "sub": "REPUTATION TOP 10", "col": "REP"},
}

FONT_PATHS_BOLD = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
]
FONT_PATHS_REG = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
]


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in (FONT_PATHS_BOLD if bold else FONT_PATHS_REG):
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _clean_name(name: str, max_len: int = 24) -> str:
    # Converts stylized Unicode math letters into clean readable text so Pillow never draws boxes
    norm = unicodedata.normalize("NFKC", name or "Member")
    cleaned = "".join(ch for ch in norm if ch.isprintable() and ord(ch) < 0x10000).strip()
    if not cleaned:
        cleaned = "Member"
    return (cleaned[: max_len - 1] + "…") if len(cleaned) > max_len else cleaned


def _gradient_bg(w: int, h: int, glow_rgb: tuple[int, int, int]) -> Image.Image:
    base = Image.new("RGBA", (w, h), (9, 11, 22, 255))
    draw = ImageDraw.Draw(base)
    for y in range(h):
        t = y / max(1, h)
        r = int(10 + 14 * (1 - t))
        g = int(12 + 10 * (1 - t))
        b = int(26 + 24 * (1 - t))
        draw.line([(0, y), (w, y)], fill=(r, g, b, 255))

    # Subtle cyber grid
    grid = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grid)
    for x in range(0, w, 48):
        gd.line([(x, 0), (x, h)], fill=(255, 255, 255, 9), width=1)
    for y in range(0, h, 48):
        gd.line([(0, y), (w, y)], fill=(255, 255, 255, 9), width=1)
    base = Image.alpha_composite(base, grid)

    # Top-left & bottom-right neon ambient orbs
    orbs = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(orbs)
    od.ellipse([-140, -140, 380, 380], fill=(*glow_rgb, 75))
    od.ellipse([w - 360, h - 320, w + 160, h + 160], fill=(*glow_rgb, 55))
    orbs = orbs.filter(ImageFilter.GaussianBlur(90))
    return Image.alpha_composite(base, orbs)


def _make_avatar(avatar_bytes: Optional[bytes], name: str, size: int, ring_rgb: tuple[int, int, int]) -> Image.Image:
    canvas = Image.new("RGBA", (size + 8, size + 8), (0, 0, 0, 0))
    cd = ImageDraw.Draw(canvas)
    cd.ellipse([0, 0, size + 7, size + 7], outline=(*ring_rgb, 230), width=3)

    if avatar_bytes:
        try:
            img = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA").resize((size, size), Image.LANCZOS)
        except Exception:
            img = None
    else:
        img = None

    if img is None:
        img = Image.new("RGBA", (size, size), (32, 36, 68, 255))
        d = ImageDraw.Draw(img)
        letter = (_clean_name(name, 2)[0] if name else "M").upper()
        font = _load_font(int(size * 0.45), bold=True)
        bbox = d.textbbox((0, 0), letter, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        d.text(((size - tw) // 2, (size - th) // 2 - 4), letter, fill=(230, 238, 255, 255), font=font)

    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, size - 1, size - 1], fill=255)
    canvas.paste(img, (4, 4), mask)
    return canvas


def render_leaderboard_card(
    period: str,
    chat_title: str,
    rows: list[dict[str, Any]],
    avatars: dict[int, Optional[bytes]],
) -> bytes:
    theme = THEMES.get(period, THEMES["all"])
    accent = theme["accent"]
    w, h = 980, 1260
    img = _gradient_bg(w, h, theme["glow"])
    draw = ImageDraw.Draw(img)

    f_brand = _load_font(26, bold=True)
    f_title = _load_font(56, bold=True)
    f_sub = _load_font(20, bold=True)
    f_hdr = _load_font(18, bold=True)
    f_rank = _load_font(28, bold=True)
    f_name = _load_font(27, bold=True)
    f_lvl = _load_font(18, bold=True)
    f_score = _load_font(30, bold=True)
    f_foot = _load_font(18, bold=False)

    # Top header bar
    draw.rounded_rectangle([44, 36, 62, 70], radius=4, fill=(*accent, 255))
    draw.text((76, 38), "SENTINEL", fill=(245, 248, 255, 255), font=f_brand)
    chat_clean = _clean_name(chat_title or "Group", 22)
    cb = draw.textbbox((0, 0), chat_clean, font=f_sub)
    draw.text((w - 48 - (cb[2] - cb[0]), 44), chat_clean, fill=(175, 185, 215, 255), font=f_sub)
    draw.line([(44, 88), (w - 44, 88)], fill=(255, 255, 255, 28), width=1)

    # Main title
    draw.text((44, 110), theme["title"], fill=(255, 255, 255, 255), font=f_title)
    sb = draw.textbbox((0, 0), theme["sub"], font=f_sub)
    draw.rounded_rectangle([w - 76 - (sb[2] - sb[0]), 126, w - 44, 164], radius=14, fill=(*accent, 35), outline=(*accent, 150), width=1)
    draw.text((w - 60 - (sb[2] - sb[0]), 133), theme["sub"], fill=(*accent, 255), font=f_sub)

    # Column headers
    draw.text((54, 198), "MEMBER", fill=(140, 152, 188, 255), font=f_hdr)
    col_b = draw.textbbox((0, 0), theme["col"], font=f_hdr)
    draw.text((w - 54 - (col_b[2] - col_b[0]), 198), theme["col"], fill=(140, 152, 188, 255), font=f_hdr)

    # Rows (up to 10)
    y = 232
    row_h = 92
    for idx, row in enumerate(rows[:10], 1):
        is_first = idx == 1
        panel = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        pd = ImageDraw.Draw(panel)
        if is_first:
            pd.rounded_rectangle([42, y, w - 42, y + row_h - 8], radius=18, fill=(*accent, 38), outline=(*accent, 190), width=2)
        else:
            pd.rounded_rectangle([42, y, w - 42, y + row_h - 8], radius=14, fill=(255, 255, 255, 11), outline=(255, 255, 255, 22), width=1)
        img = Image.alpha_composite(img, panel)
        draw = ImageDraw.Draw(img)

        rank_color = (*accent, 255) if idx <= 3 else (156, 166, 198, 255)
        draw.text((64, y + 26), f"{idx:02d}", fill=rank_color, font=f_rank)

        av = _make_avatar(avatars.get(row["user_id"]), row["name"], 58, accent if idx <= 3 else (110, 122, 160))
        img.alpha_composite(av, (124, y + 10))
        draw = ImageDraw.Draw(img)

        draw.text((208, y + 26), _clean_name(row["name"], 24), fill=(246, 248, 255, 255), font=f_name)

        # Score on the right
        score_str = f"{int(row['score']):,}"
        scb = draw.textbbox((0, 0), score_str, font=f_score)
        score_x = w - 64 - (scb[2] - scb[0])
        draw.text((score_x, y + 25), score_str, fill=(255, 255, 255, 255), font=f_score)

        # Level pill badge (shown on message leaderboards)
        if period != "rep":
            lvl_str = f"LVL {row['level']}"
            lb = draw.textbbox((0, 0), lvl_str, font=f_lvl)
            pw = (lb[2] - lb[0]) + 22
            px = score_x - pw - 20
            draw.rounded_rectangle([px, y + 27, px + pw, y + 57], radius=10, fill=(255, 255, 255, 18), outline=(*accent, 120), width=1)
            draw.text((px + 11, y + 31), lvl_str, fill=(*accent, 255), font=f_lvl)

        y += row_h

    if not rows:
        draw.text((310, 560), "No messages recorded yet.", fill=(160, 170, 200, 255), font=f_name)

    # Footer
    draw.line([(44, h - 76), (w - 44, h - 76)], fill=(255, 255, 255, 24), width=1)
    draw.text((48, h - 54), "SENTINEL • AI MODERATION & STATS", fill=(135, 145, 178, 255), font=f_foot)
    ft = "Powered by Sentinel Engine"
    fb = draw.textbbox((0, 0), ft, font=f_foot)
    draw.text((w - 48 - (fb[2] - fb[0]), h - 54), ft, fill=(135, 145, 178, 255), font=f_foot)

    out = io.BytesIO()
    img.convert("RGB").save(out, format="PNG", optimize=True)
    return out.getvalue()


def render_rank_card(user: dict[str, Any], chat_title: str, avatar_bytes: Optional[bytes]) -> bytes:
    accent = (56, 189, 248)
    violet = (167, 139, 250)
    w, h = 1120, 520
    img = _gradient_bg(w, h, (99, 102, 241))

    # Outer glass card
    glass = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glass)
    gd.rounded_rectangle([28, 28, w - 28, h - 28], radius=30, fill=(17, 20, 38, 195), outline=(*accent, 120), width=2)
    img = Image.alpha_composite(img, glass)
    draw = ImageDraw.Draw(img)

    # Left avatar
    av = _make_avatar(avatar_bytes, user["name"], 220, (250, 204, 21) if user["rank"] == 1 else accent)
    img.alpha_composite(av, (74, 96))
    draw = ImageDraw.Draw(img)

    # Rank #1 badge above avatar
    if user["rank"] == 1:
        f_crown = _load_font(22, bold=True)
        draw.rounded_rectangle([126, 52, 246, 86], radius=14, fill=(250, 204, 21, 50), outline=(250, 204, 21, 220), width=2)
        draw.text((146, 57), "TOP #1", fill=(253, 224, 71, 255), font=f_crown)

    f_brand = _load_font(24, bold=True)
    f_sub = _load_font(18, bold=False)
    draw.text((118, 366), "SENTINEL", fill=(245, 248, 255, 255), font=f_brand)
    draw.text((86, 398), "Futuristic Level Card", fill=(148, 163, 184, 255), font=f_sub)

    # Divider
    draw.line([(348, 72), (348, h - 72)], fill=(255, 255, 255, 28), width=2)

    # User Name & Subtitle
    f_name = _load_font(44, bold=True)
    f_meta = _load_font(20, bold=False)
    draw.text((388, 66), _clean_name(user["name"], 24), fill=(255, 255, 255, 255), font=f_name)
    handle = f"@{user['username']}  •  " if user.get("username") else ""
    draw.text((390, 122), f"{handle}{_clean_name(chat_title or 'Group', 24)}  •  Rank Card", fill=(158, 170, 205, 255), font=f_meta)

    # 4 Stat Boxes: RANK | MESSAGES | REP | LEVEL
    boxes = [
        ("RANK", f"{user['rank']}/{user['total_members']}", False),
        ("MESSAGES", f"{int(user['total_messages']):,}", False),
        ("REP", f"{int(user['rep']):,}", False),
        ("LEVEL", f"{user['level']}", True),
    ]
    f_lbl = _load_font(16, bold=True)
    f_val = _load_font(34, bold=True)
    bx = 388
    bw = 156
    for label, value, highlight in boxes:
        fill = (*accent, 235) if highlight else (255, 255, 255, 16)
        outline = (*accent, 255) if highlight else (255, 255, 255, 36)
        lbl_col = (12, 18, 34, 255) if highlight else (150, 162, 198, 255)
        val_col = (9, 12, 24, 255) if highlight else (255, 255, 255, 255)

        draw.rounded_rectangle([bx, 174, bx + bw, 296], radius=18, fill=fill, outline=outline, width=2)
        lb = draw.textbbox((0, 0), label, font=f_lbl)
        vb = draw.textbbox((0, 0), value, font=f_val)
        draw.text((bx + (bw - (lb[2] - lb[0])) // 2, 194), label, fill=lbl_col, font=f_lbl)
        draw.text((bx + (bw - (vb[2] - vb[0])) // 2, 230), value, fill=val_col, font=f_val)
        bx += bw + 16

    # Level Progress Bar
    f_prog = _load_font(21, bold=True)
    draw.text((388, 336), f"Level {user['level']}", fill=(240, 244, 255, 255), font=f_prog)
    nxt = f"Level {user['level'] + 1}"
    nb = draw.textbbox((0, 0), nxt, font=f_prog)
    draw.text((w - 64 - (nb[2] - nb[0]), 336), nxt, fill=(*accent, 255), font=f_prog)

    bar_x1, bar_y1, bar_x2, bar_y2 = 388, 376, w - 64, 410
    draw.rounded_rectangle([bar_x1, bar_y1, bar_x2, bar_y2], radius=17, fill=(255, 255, 255, 22))
    fill_w = max(34, int((bar_x2 - bar_x1) * (user["percent"] / 100.0)))
    # Gradient fill bar
    bar_img = Image.new("RGBA", (fill_w, bar_y2 - bar_y1), (0, 0, 0, 0))
    bd = ImageDraw.Draw(bar_img)
    for x in range(fill_w):
        t = x / max(1, fill_w)
        r = int(violet[0] * (1 - t) + accent[0] * t)
        g = int(violet[1] * (1 - t) + accent[1] * t)
        b = int(violet[2] * (1 - t) + accent[2] * t)
        bd.line([(x, 0), (x, bar_y2 - bar_y1)], fill=(r, g, b, 255))
    bmask = Image.new("L", (fill_w, bar_y2 - bar_y1), 0)
    ImageDraw.Draw(bmask).rounded_rectangle([0, 0, fill_w - 1, bar_y2 - bar_y1 - 1], radius=17, fill=255)
    img.paste(bar_img, (bar_x1, bar_y1), bmask)
    draw = ImageDraw.Draw(img)

    # Progress footnotes
    left_txt = f"{user['current_xp']:,} / {user['needed_xp']:,} messages ({user['percent']}%)"
    right_txt = f"{user['to_next']:,} more to level up"
    draw.text((388, 428), left_txt, fill=(165, 175, 210, 255), font=f_meta)
    rb = draw.textbbox((0, 0), right_txt, font=f_meta)
    draw.text((w - 64 - (rb[2] - rb[0]), 428), right_txt, fill=(165, 175, 210, 255), font=f_meta)

    out = io.BytesIO()
    img.convert("RGB").save(out, format="PNG", optimize=True)
    return out.getvalue()
