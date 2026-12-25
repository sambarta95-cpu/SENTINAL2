import io
import math
import os
import unicodedata
from typing import Any, Optional
from PIL import Image, ImageDraw, ImageFilter, ImageFont

# 6 Built-in Rank Card Templates (Midnight Violet is the default)
CARD_TEMPLATES: dict[str, dict[str, Any]] = {
    "midnight_violet": {
        "label": "Midnight Violet",
        "bg_top": (7, 6, 14),
        "bg_bot": (18, 12, 34),
        "accent": (176, 114, 255),
        "accent2": (124, 58, 237),
        "glow": (147, 74, 255),
    },
    "cyber_teal": {
        "label": "Cyber Teal",
        "bg_top": (6, 13, 18),
        "bg_bot": (12, 32, 42),
        "accent": (56, 212, 255),
        "accent2": (14, 165, 233),
        "glow": (34, 197, 245),
    },
    "crimson_ops": {
        "label": "Crimson Ops",
        "bg_top": (14, 6, 10),
        "bg_bot": (36, 11, 20),
        "accent": (251, 98, 128),
        "accent2": (225, 29, 72),
        "glow": (244, 63, 94),
    },
    "emerald_matrix": {
        "label": "Emerald Matrix",
        "bg_top": (6, 14, 12),
        "bg_bot": (11, 34, 26),
        "accent": (52, 224, 162),
        "accent2": (16, 185, 129),
        "glow": (16, 185, 129),
    },
    "gold_luxe": {
        "label": "Gold Luxe",
        "bg_top": (14, 11, 7),
        "bg_bot": (34, 25, 12),
        "accent": (252, 211, 77),
        "accent2": (217, 119, 6),
        "glow": (234, 179, 8),
    },
    "sunset_rose": {
        "label": "Sunset Rose",
        "bg_top": (15, 7, 18),
        "bg_bot": (40, 14, 34),
        "accent": (244, 114, 182),
        "accent2": (219, 39, 119),
        "glow": (236, 72, 153),
    },
}

BOARD_THEMES = {
    "all": {"accent": (176, 114, 255), "glow": (139, 92, 246), "title": "Leaderboard", "sub": "ALL-TIME TOP 10", "col": "MESSAGES"},
    "daily": {"accent": (56, 212, 255), "glow": (14, 165, 233), "title": "Daily Board", "sub": "TODAY TOP 10 (IST)", "col": "TODAY"},
    "weekly": {"accent": (176, 114, 255), "glow": (124, 58, 237), "title": "Weekly Board", "sub": "THIS WEEK TOP 10", "col": "WEEK"},
    "monthly": {"accent": (252, 211, 77), "glow": (217, 119, 6), "title": "Monthly Board", "sub": "THIS MONTH TOP 10", "col": "MONTH"},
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
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _fit_font(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_w: int,
    start_size: int,
    min_size: int = 16,
    bold: bool = True,
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    size = start_size
    while size > min_size:
        font = _load_font(size, bold=bold)
        bb = draw.textbbox((0, 0), text, font=font)
        if (bb[2] - bb[0]) <= max_w:
            return font
        size -= 2
    return _load_font(min_size, bold=bold)


def _draw_tracked_text(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    fill: tuple[int, int, int, int],
    tracking: int = 3,
) -> None:
    cx = float(x)
    for ch in text:
        draw.text((cx, y), ch, fill=fill, font=font, anchor="lm")
        cx += draw.textlength(ch, font=font) + tracking


def _clean_text(text: str, max_len: int = 24) -> str:
    norm = unicodedata.normalize("NFKC", text or "Member")
    cleaned = "".join(ch for ch in norm if 32 <= ord(ch) <= 126 or (0x00A0 <= ord(ch) <= 0x024F)).strip()
    if not cleaned:
        cleaned = "Member"
    return (cleaned[: max_len - 1] + "...") if len(cleaned) > max_len else cleaned


def _compact_num(n: int) -> str:
    n = int(n or 0)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 10_000:
        return f"{n / 1_000:.1f}k"
    return f"{n:,}"


def _glass_rect(
    base: Image.Image,
    xy: list[int],
    radius: int,
    fill: tuple[int, int, int, int],
    outline: Optional[tuple[int, int, int, int]] = None,
    width: int = 1,
) -> Image.Image:
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.rounded_rectangle(xy, radius=radius, fill=fill, outline=outline, width=width)
    return Image.alpha_composite(base, layer)


def _draw_star_4pt(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    r: float,
    fill: tuple[int, int, int, int],
    inner_ratio: float = 0.27,
) -> None:
    ir = r * inner_ratio
    pts = [
        (cx, cy - r),
        (cx + ir, cy - ir),
        (cx + r, cy),
        (cx + ir, cy + ir),
        (cx, cy + r),
        (cx - ir, cy + ir),
        (cx - r, cy),
        (cx - ir, cy - ir),
    ]
    draw.polygon(pts, fill=fill)


def _draw_crown_vector(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    scale: float,
    fill: tuple[int, int, int, int],
) -> None:
    # Classic 3-peak royal crown centered at (cx, cy)
    w = 18 * scale
    h = 13 * scale
    pts = [
        (cx - w * 0.78, cy + h * 0.65),
        (cx - w, cy - h * 0.38),
        (cx - w * 0.42, cy + h * 0.08),
        (cx, cy - h * 0.72),
        (cx + w * 0.42, cy + h * 0.08),
        (cx + w, cy - h * 0.38),
        (cx + w * 0.78, cy + h * 0.65),
    ]
    draw.polygon(pts, fill=fill)
    # Peak jewels
    jr = max(2.0, 2.2 * scale)
    for px, py in ((cx - w, cy - h * 0.46), (cx, cy - h * 0.80), (cx + w, cy - h * 0.46)):
        draw.ellipse([px - jr, py - jr, px + jr, py + jr], fill=fill)
    # Bottom band
    draw.rounded_rectangle(
        [cx - w * 0.78, cy + h * 0.74, cx + w * 0.78, cy + h * 1.02],
        radius=max(1, int(1.5 * scale)),
        fill=fill,
    )


def _make_cosmic_bg(
    w: int,
    h: int,
    top_rgb: tuple[int, int, int],
    bot_rgb: tuple[int, int, int],
    glow_rgb: tuple[int, int, int],
    with_crown_watermark: bool = True,
) -> Image.Image:
    base = Image.new("RGBA", (w, h), (*top_rgb, 255))
    draw = ImageDraw.Draw(base)
    for y in range(h):
        t = y / max(1, h - 1)
        r = int(top_rgb[0] * (1 - t) + bot_rgb[0] * t)
        g = int(top_rgb[1] * (1 - t) + bot_rgb[1] * t)
        b = int(top_rgb[2] * (1 - t) + bot_rgb[2] * t)
        draw.line([(0, y), (w, y)], fill=(r, g, b, 255))

    # Ambient neon blooms (rendered at half-res for ultra-smooth fast blur)
    bloom = Image.new("RGBA", (w // 2, h // 2), (0, 0, 0, 0))
    bd = ImageDraw.Draw(bloom)
    bd.ellipse([-80, -70, 210, 200], fill=(*glow_rgb, 88))
    bd.ellipse([w // 2 - 220, -60, w // 2 + 80, 190], fill=(*glow_rgb, 75))
    bd.ellipse([w // 2 - 260, h // 2 - 170, w // 2 + 120, h // 2 + 110], fill=(*glow_rgb, 68))
    bd.ellipse([-50, h // 2 - 120, 190, h // 2 + 90], fill=(*glow_rgb, 60))
    bloom = bloom.filter(ImageFilter.GaussianBlur(42)).resize((w, h), Image.LANCZOS)
    base = Image.alpha_composite(base, bloom)

    # Sweeping translucent glass ribbons / arcs (like reference)
    ribbons = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    rd = ImageDraw.Draw(ribbons)
    # Upper-left sweeping glass wave
    rd.ellipse([-260, -240, 620, 220], fill=(255, 255, 255, 11), outline=(255, 255, 255, 28), width=2)
    # Large diagonal right-side glass dome
    rd.ellipse([540, -140, 1280, 560], fill=(*glow_rgb, 14), outline=(235, 220, 255, 42), width=2)
    # Lower-right intersecting light arc
    rd.ellipse([780, 120, 1460, 680], fill=(255, 255, 255, 10), outline=(255, 255, 255, 32), width=2)
    base = Image.alpha_composite(base, ribbons)

    # Faint rotated crown watermark on the right side
    if with_crown_watermark:
        wm = Image.new("RGBA", (320, 260), (0, 0, 0, 0))
        wmd = ImageDraw.Draw(wm)
        _draw_crown_vector(wmd, 160, 130, 5.2, (215, 195, 255, 17))
        wm = wm.rotate(22, resample=Image.BICUBIC, expand=True)
        base.alpha_composite(wm, (w - 430, 18))

    # Crisp subtle sparkles
    sp = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    spd = ImageDraw.Draw(sp)
    _draw_star_4pt(spd, 44, 58, 12, (255, 255, 255, 230))
    _draw_star_4pt(spd, 616, 162, 6, (235, 220, 255, 175))
    _draw_star_4pt(spd, 888, 198, 5, (235, 220, 255, 140))
    base = Image.alpha_composite(base, sp)

    return base


def _make_avatar_with_orbit(
    avatar_bytes: Optional[bytes],
    name: str,
    size: int,
    accent: tuple[int, int, int],
    glow: tuple[int, int, int],
    shape: str = "circle",
) -> Image.Image:
    """Returns a generous RGBA tile containing the avatar, glow halo, and tilted orbital ring."""
    tile_w, tile_h = size + 120, size + 84
    cx, cy = tile_w // 2, tile_h // 2
    canvas = Image.new("RGBA", (tile_w, tile_h), (0, 0, 0, 0))

    # 1. Soft neon glow behind avatar
    halo = Image.new("RGBA", (tile_w, tile_h), (0, 0, 0, 0))
    hd = ImageDraw.Draw(halo)
    r = size // 2 + 6
    if shape == "circle":
        hd.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(*glow, 135))
    else:
        hd.rounded_rectangle([cx - r, cy - r, cx + r, cy + r], radius=28, fill=(*glow, 135))
    halo = halo.filter(ImageFilter.GaussianBlur(18))
    canvas = Image.alpha_composite(canvas, halo)

    # 2. Tilted Saturn-like orbital ring (for circle shape)
    if shape == "circle":
        s = 2
        ring_raw = Image.new("RGBA", (tile_w * s, tile_h * s), (0, 0, 0, 0))
        rd = ImageDraw.Draw(ring_raw)
        rx, ry = int((size * 0.88) * s), int((size * 0.25) * s)
        rcx, rcy = (tile_w * s) // 2, (tile_h * s) // 2
        rd.ellipse([rcx - rx, rcy - ry, rcx + rx, rcy + ry], outline=(*accent, 215), width=6)
        rd.ellipse([rcx - rx + 2, rcy - ry + 2, rcx + rx - 2, rcy + ry - 2], outline=(250, 240, 255, 220), width=2)
        ring_rot = ring_raw.rotate(36, resample=Image.BICUBIC)
        ring_small = ring_rot.resize((tile_w, tile_h), Image.LANCZOS)
        ring_glow = ring_small.filter(ImageFilter.GaussianBlur(5))
        canvas = Image.alpha_composite(canvas, ring_glow)
        canvas = Image.alpha_composite(canvas, ring_small)

    # 3. Load and center-crop avatar image
    img = None
    if avatar_bytes:
        try:
            src = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA")
            side = min(src.width, src.height)
            left = (src.width - side) // 2
            top = (src.height - side) // 2
            img = src.crop((left, top, left + side, top + side)).resize((size, size), Image.LANCZOS)
        except Exception:
            img = None

    if img is None:
        img = Image.new("RGBA", (size, size), (24, 18, 42, 255))
        d = ImageDraw.Draw(img)
        letter = (_clean_text(name, 2)[0] if name else "M").upper()
        font = _load_font(int(size * 0.45), bold=True)
        d.text((size // 2, size // 2), letter, fill=(245, 240, 255, 255), font=font, anchor="mm")

    # 4. Crisp 2x antialiased mask + border
    s = 2
    mask_hi = Image.new("L", (size * s, size * s), 0)
    md = ImageDraw.Draw(mask_hi)
    if shape == "circle":
        md.ellipse([0, 0, size * s - 1, size * s - 1], fill=255)
    else:
        md.rounded_rectangle([0, 0, size * s - 1, size * s - 1], radius=int(size * 0.22 * s), fill=255)
    mask = mask_hi.resize((size, size), Image.LANCZOS)

    ax, ay = cx - size // 2, cy - size // 2
    canvas.paste(img, (ax, ay), mask)

    border_hi = Image.new("RGBA", (tile_w * s, tile_h * s), (0, 0, 0, 0))
    bd = ImageDraw.Draw(border_hi)
    bx1, by1, bx2, by2 = ax * s, ay * s, (ax + size) * s, (ay + size) * s
    if shape == "circle":
        bd.ellipse([bx1 - 2, by1 - 2, bx2 + 2, by2 + 2], outline=(*accent, 235), width=7)
        bd.ellipse([bx1 + 1, by1 + 1, bx2 - 1, by2 - 1], outline=(255, 255, 255, 200), width=2)
    else:
        rad = int(size * 0.22 * s)
        bd.rounded_rectangle([bx1 - 2, by1 - 2, bx2 + 2, by2 + 2], radius=rad, outline=(*accent, 235), width=7)
        bd.rounded_rectangle([bx1 + 1, by1 + 1, bx2 - 1, by2 - 1], radius=rad, outline=(255, 255, 255, 180), width=2)
    canvas = Image.alpha_composite(canvas, border_hi.resize((tile_w, tile_h), Image.LANCZOS))

    return canvas


def _make_chamfer_stat_card(
    w: int,
    h: int,
    accent: tuple[int, int, int],
    glow: tuple[int, int, int],
    icon_kind: str,
    label: str,
    value: str,
    highlight_left: bool = False,
    slashes: int = 1,
) -> Image.Image:
    """2x-supersampled futuristic chamfered glass stat card with vector icon well & corner slashes."""
    s = 2
    sw, sh = w * s, h * s
    pad = 12 * s
    card = Image.new("RGBA", (sw + pad * 2, sh + pad * 2), (0, 0, 0, 0))

    x1, y1 = pad, pad
    x2, y2 = pad + sw, pad + sh
    c_tl = 26 * s
    c_br = 28 * s
    c_tr = 16 * s
    c_bl = 16 * s

    poly = [
        (x1 + c_tl, y1),
        (x2 - c_tr, y1),
        (x2, y1 + c_tr),
        (x2, y2 - c_br),
        (x2 - c_br, y2),
        (x1 + c_bl, y2),
        (x1, y2 - c_bl),
        (x1, y1 + c_tl),
    ]

    # Soft outer glow under card
    if highlight_left:
        g_layer = Image.new("RGBA", card.size, (0, 0, 0, 0))
        gd = ImageDraw.Draw(g_layer)
        gd.ellipse([x1 - 24, y1 + sh // 3, x1 + sw // 2, y2 + 30], fill=(*glow, 95))
        g_layer = g_layer.filter(ImageFilter.GaussianBlur(24))
        card = Image.alpha_composite(card, g_layer)

    # Frosted dark fill + subtle diagonal sheen clipped to chamfer polygon
    mask = Image.new("L", card.size, 0)
    ImageDraw.Draw(mask).polygon(poly, fill=255)

    fill_layer = Image.new("RGBA", card.size, (0, 0, 0, 0))
    fd = ImageDraw.Draw(fill_layer)
    fd.polygon(poly, fill=(14, 11, 26, 200))
    if highlight_left:
        fd.ellipse([x1 - 60, y1 + 30, x1 + sw * 0.65, y2 + 90], fill=(*glow, 45))
        fill_layer = fill_layer.filter(ImageFilter.GaussianBlur(14))
        fd = ImageDraw.Draw(fill_layer)
    # Subtle top-right diagonal glass sheen
    fd.polygon([(x1 + sw * 0.55, y1), (x2, y1), (x2, y2), (x1 + sw * 0.35, y2)], fill=(255, 255, 255, 8))

    # Diagonal tech slashes in bottom-right corner
    slash_color = (*accent, 215) if highlight_left else (210, 205, 230, 170)
    for k in range(slashes):
        offset = k * (20 * s)
        sx = x2 - offset
        fd.polygon(
            [
                (sx - 34 * s, y2),
                (sx - 22 * s, y2),
                (sx + 6 * s, y2 - 28 * s),
                (sx - 6 * s, y2 - 28 * s),
            ],
            fill=slash_color if k == 0 else (210, 205, 230, 105),
        )

    clipped = Image.new("RGBA", card.size, (0, 0, 0, 0))
    clipped.paste(fill_layer, (0, 0), mask)
    card = Image.alpha_composite(card, clipped)

    # Crisp glass border + bright bottom-right accent edge
    bd = ImageDraw.Draw(card)
    outline_col = (*accent, 175) if highlight_left else (210, 200, 235, 95)
    bd.polygon(poly, outline=outline_col, width=3)
    # Bright top-left highlight edge
    bd.line([(x1, y1 + c_tl), (x1 + c_tl, y1), (x1 + sw * 0.48, y1)], fill=(255, 255, 255, 130), width=2)

    # Circular icon well on the left
    icx = x1 + 60 * s
    icy = y1 + sh // 2
    ir = 35 * s
    bd.ellipse([icx - ir, icy - ir, icx + ir, icy + ir], fill=(20, 16, 36, 225), outline=(230, 220, 255, 72), width=3)

    # Crisp vector icon inside the well
    icon_col = (*accent, 255) if icon_kind != "rep" else (245, 242, 255, 255)
    if icon_kind == "rank":
        # Vector Trophy
        bd.chord([icx - 16 * s, icy - 22 * s, icx + 16 * s, icy + 8 * s], start=0, end=180, fill=icon_col)
        bd.rectangle([icx - 16 * s, icy - 18 * s, icx + 16 * s, icy - 6 * s], fill=icon_col)
        # Handles
        bd.arc([icx - 24 * s, icy - 16 * s, icx - 10 * s, icy - 1 * s], start=90, end=270, fill=icon_col, width=4)
        bd.arc([icx + 10 * s, icy - 16 * s, icx + 24 * s, icy - 1 * s], start=270, end=90, fill=icon_col, width=4)
        # Stem & Base
        bd.rectangle([icx - 4 * s, icy + 5 * s, icx + 4 * s, icy + 15 * s], fill=icon_col)
        bd.rounded_rectangle([icx - 13 * s, icy + 14 * s, icx + 13 * s, icy + 20 * s], radius=4, fill=icon_col)
    elif icon_kind == "chat":
        # Vector Speech Bubble with 3 dots
        bd.rounded_rectangle([icx - 19 * s, icy - 15 * s, icx + 19 * s, icy + 10 * s], radius=14, fill=icon_col)
        bd.polygon([(icx - 11 * s, icy + 8 * s), (icx - 17 * s, icy + 20 * s), (icx - 1 * s, icy + 9 * s)], fill=icon_col)
        for dx in (-9 * s, 0, 9 * s):
            bd.ellipse([icx + dx - 4, icy - 2 * s - 4, icx + dx + 4, icy - 2 * s + 4], fill=(18, 14, 34, 255))
    else:
        # 4-Point Sparkle / Reputation Emblem
        _draw_star_4pt(bd, icx, icy, 22 * s, icon_col, inner_ratio=0.30)

    # Downsample crisp vector card to 1x, then draw razor-sharp text
    small = card.resize((w + 24, h + 24), Image.LANCZOS)
    td = ImageDraw.Draw(small)
    tx = 12 + 110
    max_tw = w - 126
    f_lbl = _fit_font(td, label, max_tw, 19, min_size=14, bold=False)
    f_val = _fit_font(td, value, max_tw, 33, min_size=20, bold=True)
    td.text((tx, 12 + h // 2 - 20), label, fill=(185, 182, 208, 240), font=f_lbl, anchor="lm")
    td.text((tx, 12 + h // 2 + 16), value, fill=(255, 255, 255, 255), font=f_val, anchor="lm")

    return small


def render_rank_card(
    user: dict[str, Any],
    chat_title: str,
    avatar_bytes: Optional[bytes],
    prefs: Optional[dict[str, Any]] = None,
) -> bytes:
    prefs = prefs or {}
    tpl = CARD_TEMPLATES.get(prefs.get("template", "midnight_violet"), CARD_TEMPLATES["midnight_violet"])
    shape = prefs.get("avatar_shape", "circle")
    tagline = (prefs.get("tagline") or "").strip()

    accent = tpl["accent"]
    accent2 = tpl["accent2"]
    glow = tpl["glow"]

    w, h = 1120, 500
    img = _make_cosmic_bg(w, h, tpl["bg_top"], tpl["bg_bot"], glow, with_crown_watermark=True)

    # 1. Avatar + Glowing Orbital Ring (top-left)
    av_tile = _make_avatar_with_orbit(avatar_bytes, user["name"], 136, accent, glow, shape=shape)
    img.alpha_composite(av_tile, (2, 2))

    # 2. Vertical separator line between avatar and name
    sep = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sep)
    sd.line([(230, 58), (230, 174)], fill=(235, 230, 255, 130), width=2)
    img = Image.alpha_composite(img, sep)

    # 3. Top-Right Glowing Crown Badge ("TOP #1" etc.)
    badge_txt = f"TOP #{user['rank']}"
    f_badge = _load_font(23, bold=True)
    tmp_d = ImageDraw.Draw(img)
    bb = tmp_d.textbbox((0, 0), badge_txt, font=f_badge)
    badge_w = (bb[2] - bb[0]) + 92
    bx2, by1, by2 = w - 26, 22, 78
    bx1 = bx2 - badge_w

    badge_glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(badge_glow).rounded_rectangle([bx1 - 4, by1 - 4, bx2 + 4, by2 + 4], radius=30, fill=(*glow, 95))
    img = Image.alpha_composite(img, badge_glow.filter(ImageFilter.GaussianBlur(10)))
    img = _glass_rect(img, [bx1, by1, bx2, by2], radius=28, fill=(14, 11, 26, 215), outline=(*accent, 220), width=2)

    # Crisp 2x crown icon inside badge
    crown_tile = Image.new("RGBA", (88, 72), (0, 0, 0, 0))
    crown_col = (252, 206, 84, 255) if user["rank"] <= 3 else (*accent, 255)
    _draw_crown_vector(ImageDraw.Draw(crown_tile), 44, 36, 1.55, crown_col)
    img.alpha_composite(crown_tile.resize((44, 36), Image.LANCZOS), (bx1 + 16, by1 + 10))

    draw = ImageDraw.Draw(img)
    draw.text((bx1 + 68, (by1 + by2) // 2), badge_txt, fill=(255, 255, 255, 255), font=f_badge, anchor="lm")

    # 4. Name, @username, and flanked tagline
    name_clean = _clean_text(user["name"], 20).upper()
    max_hdr_w = bx1 - 290
    f_name = _fit_font(draw, name_clean, max_hdr_w - 30, 44, min_size=26, bold=True)
    _draw_tracked_text(draw, 262, 82, name_clean, f_name, (255, 255, 255, 255), tracking=4)

    handle = f"@{user['username']}" if user.get("username") else _clean_text(chat_title or "Group", 24)
    f_handle = _fit_font(draw, handle, max_hdr_w, 31, min_size=20, bold=True)
    draw.text((262, 132), _clean_text(handle, 26), fill=(*accent, 255), font=f_handle, anchor="lm")

    sub_txt = _clean_text(tagline, 32) if tagline else _clean_text(chat_title or "Sentinel Member", 28)
    f_tag = _load_font(20, bold=False)
    tb = draw.textbbox((0, 0), sub_txt, font=f_tag)
    tw = tb[2] - tb[0]
    tag_y = 172
    draw.line([(246, tag_y), (294, tag_y)], fill=(180, 175, 205, 95), width=2)
    draw.text((310, tag_y), sub_txt, fill=(185, 182, 205, 230), font=f_tag, anchor="lm")
    draw.line([(310 + tw + 16, tag_y), (min(bx1 - 24, 310 + tw + 74), tag_y)], fill=(180, 175, 205, 95), width=2)

    # 5. Middle Glass Level & Progress Panel
    px1, py1, px2, py2 = 30, 218, w - 30, 336
    img = _glass_rect(img, [px1, py1, px2, py2], radius=28, fill=(16, 13, 28, 170), outline=(220, 205, 255, 95), width=2)

    # Top specular flare on glass panel border
    flare = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    fld = ImageDraw.Draw(flare)
    fld.ellipse([520, py1 - 6, 740, py1 + 8], fill=(255, 255, 255, 160))
    fld.ellipse([px2 - 90, py2 - 14, px2 + 6, py2 + 6], fill=(245, 235, 255, 130))
    img = Image.alpha_composite(img, flare.filter(ImageFilter.GaussianBlur(7)))

    draw = ImageDraw.Draw(img)
    f_lvl = _load_font(28, bold=True)
    f_xp = _load_font(22, bold=False)
    f_xp_pct = _load_font(22, bold=True)

    lbl = "Current Level: "
    draw.text((68, 252), lbl, fill=(250, 248, 255, 255), font=f_lvl, anchor="lm")
    lb = draw.textbbox((0, 0), lbl, font=f_lvl)
    draw.text((68 + (lb[2] - lb[0]) + 4, 252), str(user["level"]), fill=(*accent, 255), font=f_lvl, anchor="lm")

    pct_part = f"({user['percent']}%)"
    xp_part = f"{user['current_xp']:,} / {user['needed_xp']:,} msgs "
    pb = draw.textbbox((0, 0), pct_part, font=f_xp_pct)
    pw = pb[2] - pb[0]
    draw.text((w - 68, 252), pct_part, fill=(*accent, 255), font=f_xp_pct, anchor="rm")
    draw.text((w - 68 - pw - 4, 252), xp_part, fill=(190, 188, 212, 230), font=f_xp, anchor="rm")

    # Recessed Progress Track
    tx1, ty1, tx2, ty2 = 66, 280, w - 66, 314
    bar_h = ty2 - ty1
    img = _glass_rect(img, [tx1, ty1, tx2, ty2], radius=bar_h // 2, fill=(28, 23, 46, 195), outline=(170, 155, 215, 75), width=1)
    # Subtle next-level pill cap at far right of track
    img = _glass_rect(img, [tx2 - 54, ty1, tx2, ty2], radius=bar_h // 2, fill=(255, 255, 255, 26))

    # Glowing Gradient Fill Bar
    usable_w = (tx2 - tx1) - 64
    pct_clamped = max(6, min(100, int(user["percent"])))
    fill_w = max(bar_h + 18, int(usable_w * (pct_clamped / 100.0)))

    bar_glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(bar_glow).rounded_rectangle(
        [tx1 - 2, ty1 - 3, tx1 + fill_w + 6, ty2 + 3], radius=bar_h // 2 + 3, fill=(*glow, 130)
    )
    img = Image.alpha_composite(img, bar_glow.filter(ImageFilter.GaussianBlur(10)))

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
    img.paste(fill_img, (tx1, ty1), fmask)

    # Luminous circular knob at progress tip
    kx = tx1 + fill_w - bar_h // 2
    ky = (ty1 + ty2) // 2
    knob = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    kd = ImageDraw.Draw(knob)
    kd.ellipse([kx - 20, ky - 20, kx + 20, ky + 20], fill=(*accent, 220))
    knob_blur = knob.filter(ImageFilter.GaussianBlur(8))
    img = Image.alpha_composite(img, knob_blur)
    knob_core = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    kcd = ImageDraw.Draw(knob_core)
    kcd.ellipse([kx - 16, ky - 16, kx + 16, ky + 16], fill=(235, 200, 255, 255))
    kcd.ellipse([kx - 10, ky - 10, kx + 10, ky + 10], fill=(255, 245, 255, 220))
    img = Image.alpha_composite(img, knob_core)

    # Next Level number inside right cap
    draw = ImageDraw.Draw(img)
    draw.text((tx2 - 27, ky), str(user["level"] + 1), fill=(255, 255, 255, 255), font=_load_font(24, bold=True), anchor="mm")

    # 6. Bottom 3 Chamfered Stat Cards
    gap = 24
    cw = (w - 60 - gap * 2) // 3
    ch = 122
    cy_top = 354

    cards_cfg = [
        ("rank", "Rank", f"#{user['rank']}/{user['total_members']}", True, 1),
        ("chat", "Chat Message Count", f"{_compact_num(user['total_messages'])} Messages", False, 1),
        ("rep", "Reputation", f"{int(user.get('rep', 0)):,} Rep", False, 3),
    ]
    for i, (kind, label, val, hl, slashes) in enumerate(cards_cfg):
        cx1 = 30 + i * (cw + gap)
        tile = _make_chamfer_stat_card(cw, ch, accent, glow, kind, label, val, highlight_left=hl, slashes=slashes)
        img.alpha_composite(tile, (cx1 - 12, cy_top - 12))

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
    h = 250 + row_count * row_h + 88

    img = _make_cosmic_bg(w, h, (8, 7, 16), (18, 13, 34), theme["glow"], with_crown_watermark=False)

    f_brand = _load_font(26, bold=True)
    f_title = _load_font(50, bold=True)
    f_sub = _load_font(20, bold=True)
    f_hdr = _load_font(18, bold=True)
    f_rank = _load_font(28, bold=True)
    f_name = _load_font(26, bold=True)
    f_lvl = _load_font(18, bold=True)
    f_score = _load_font(28, bold=True)
    f_foot = _load_font(18, bold=False)

    tmp_draw = ImageDraw.Draw(img)
    sb = tmp_draw.textbbox((0, 0), theme["sub"], font=f_sub)
    sub_w = (sb[2] - sb[0]) + 36
    img = _glass_rect(
        img,
        [w - 48 - sub_w, 114, w - 48, 156],
        radius=20,
        fill=(*accent, 42),
        outline=(*accent, 185),
        width=2,
    )

    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([46, 36, 62, 70], radius=4, fill=(*accent, 255))
    draw.text((76, 53), "SENTINEL", fill=(246, 250, 255, 255), font=f_brand, anchor="lm")
    draw.text((w - 48, 53), _clean_text(chat_title or "Group", 24), fill=(185, 182, 215, 255), font=f_sub, anchor="rm")
    draw.line([(46, 88), (w - 46, 88)], fill=(255, 255, 255, 34), width=1)

    draw.text((46, 134), theme["title"], fill=(255, 255, 255, 255), font=f_title, anchor="lm")
    draw.text((w - 48 - sub_w // 2, 135), theme["sub"], fill=(*accent, 255), font=f_sub, anchor="mm")

    draw.text((56, 206), "MEMBER", fill=(160, 165, 198, 255), font=f_hdr, anchor="lm")
    draw.text((w - 56, 206), theme["col"], fill=(160, 165, 198, 255), font=f_hdr, anchor="rm")

    y = 236
    for idx, row in enumerate(visible_rows, 1):
        cy = y + (row_h - 10) // 2
        if idx == 1:
            img = _glass_rect(
                img, [44, y, w - 44, y + row_h - 10], radius=18,
                fill=(*accent, 44), outline=(*accent, 205), width=2,
            )
        else:
            img = _glass_rect(
                img, [44, y, w - 44, y + row_h - 10], radius=15,
                fill=(255, 255, 255, 14), outline=(255, 255, 255, 32), width=1,
            )

        # Clean circle avatar for leaderboard rows
        av_size = 56
        av_img = None
        raw_av = avatars.get(row["user_id"])
        if raw_av:
            try:
                src = Image.open(io.BytesIO(raw_av)).convert("RGBA")
                side = min(src.width, src.height)
                av_img = src.crop(((src.width - side) // 2, (src.height - side) // 2, (src.width + side) // 2, (src.height + side) // 2)).resize((av_size, av_size), Image.LANCZOS)
            except Exception:
                av_img = None
        if av_img is None:
            av_img = Image.new("RGBA", (av_size, av_size), (26, 20, 44, 255))
            ImageDraw.Draw(av_img).text(
                (av_size // 2, av_size // 2),
                (_clean_text(row["name"], 2)[0] if row["name"] else "M").upper(),
                fill=(245, 240, 255, 255),
                font=_load_font(26, bold=True),
                anchor="mm",
            )
        amask = Image.new("L", (av_size * 2, av_size * 2), 0)
        ImageDraw.Draw(amask).ellipse([0, 0, av_size * 2 - 1, av_size * 2 - 1], fill=255)
        img.paste(av_img, (122, cy - av_size // 2), amask.resize((av_size, av_size), Image.LANCZOS))
        ring_col = (*accent, 220) if idx <= 3 else (140, 145, 180, 160)
        ImageDraw.Draw(img).ellipse([120, cy - av_size // 2 - 2, 122 + av_size + 2, cy + av_size // 2 + 2], outline=ring_col, width=2)

        draw = ImageDraw.Draw(img)
        rank_color = (*accent, 255) if idx <= 3 else (175, 180, 210, 255)
        draw.text((82, cy), f"{idx:02d}", fill=rank_color, font=f_rank, anchor="mm")
        draw.text((202, cy), _clean_text(row["name"], 24), fill=(248, 250, 255, 255), font=f_name, anchor="lm")

        score_str = f"{int(row['score']):,}"
        scb = draw.textbbox((0, 0), score_str, font=f_score)
        score_w = scb[2] - scb[0]
        draw.text((w - 64, cy), score_str, fill=(255, 255, 255, 255), font=f_score, anchor="rm")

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
        draw.text((w // 2, y + 36), msg, fill=(175, 182, 212, 255), font=f_name, anchor="mm")

    draw = ImageDraw.Draw(img)
    draw.line([(46, h - 68), (w - 46, h - 68)], fill=(255, 255, 255, 28), width=1)
    draw.text((48, h - 38), "SENTINEL  |  STATS & MODERATION", fill=(150, 156, 190, 255), font=f_foot, anchor="lm")
    draw.text((w - 48, h - 38), "Powered by Sentinel Engine", fill=(150, 156, 190, 255), font=f_foot, anchor="rm")

    out = io.BytesIO()
    img.convert("RGB").save(out, format="PNG", optimize=True)
    return out.getvalue()
