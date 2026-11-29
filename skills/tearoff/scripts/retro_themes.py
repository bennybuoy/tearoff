#!/usr/bin/env python3
"""Distinctive retro visual themes for tearoff thermal strips.

Unlike plain font swaps, each retro theme transforms margins, section chrome,
rules, typography texture, and outer paper framing inside ``Sheet``:

  - ``dotmatrix``  1985 Epson FX-80 continuous tractor-feed sprocket holes,
                   9-pin impact dot texture, subtle greenbar bands, ASCII rules
  - ``typewriter`` 1950s mechanical ribbon typewriter with subtle per-char
                   carriage jitter, double-struck headlines & cotton-ribbon wear
  - ``mac84``      1984 Apple Macintosh System 1 / HyperCard window with
                   checkerboard desktop, 6-stripe title bar, close box & scrollbar
  - ``teletext``   1980s DOS / ANSI BBS double-line box frame, 2400-baud header,
                   CRT scanlines on heavy blocks, and C:\\TEAROFF> prompt
  - ``victorian``  1880s letterpress broadsheet with ornate double-filigree
                   corner rosettes, diamond-centered rules & antique ink grain
"""

from __future__ import annotations

import hashlib
import math
import os
from PIL import Image, ImageDraw

RETRO_THEMES = (
    "dotmatrix", "typewriter", "mac84", "teletext", "victorian",
    "8bit", "16bit", "32bit",
)

# Font-role mappings merged into briefing.THEMES
RETRO_FONT_MAPS = {
    "dotmatrix": {
        "display": "mono",
        "displayi": "mono",
        "serif": "mono",
        "serifi": "mono",
        "serifbi": "mono",
        "sans": "mono",
        "bold": "mono",
        "black": "mono",
        "mono": "mono",
    },
    "typewriter": {
        "display": "typewriter_bold",
        "displayi": "typewriter_bold",
        "serif": "typewriter",
        "serifi": "typewriter",
        "serifbi": "typewriter_bold",
        "sans": "typewriter",
        "bold": "typewriter_bold",
        "black": "typewriter_bold",
        "mono": "typewriter",
    },
    "mac84": {
        "display": "black",
        "displayi": "bold",
        "serif": "sans",
        "serifi": "bold",
        "serifbi": "black",
        "sans": "sans",
        "bold": "bold",
        "black": "black",
        "mono": "mono",
    },
    "teletext": {
        "display": "mono",
        "displayi": "mono",
        "serif": "mono",
        "serifi": "mono",
        "serifbi": "mono",
        "sans": "mono",
        "bold": "mono",
        "black": "mono",
        "mono": "mono",
    },
    "victorian": {
        "display": "display",
        "displayi": "displayi",
        "serif": "serif",
        "serifi": "serifi",
        "serifbi": "serifbi",
        "sans": "serif",
        "bold": "display",
        "black": "display",
        "mono": "serif",
    },
    "8bit": {
        "display": "mono",
        "displayi": "mono",
        "serif": "mono",
        "serifi": "mono",
        "serifbi": "mono",
        "sans": "mono",
        "bold": "mono",
        "black": "mono",
        "mono": "mono",
    },
    "16bit": {
        "display": "black",
        "displayi": "bold",
        "serif": "bold",
        "serifi": "bold",
        "serifbi": "black",
        "sans": "sans",
        "bold": "bold",
        "black": "black",
        "mono": "mono",
    },
    "32bit": {
        "display": "black",
        "displayi": "bold",
        "serif": "sans",
        "serifi": "sans",
        "serifbi": "bold",
        "sans": "sans",
        "bold": "bold",
        "black": "black",
        "mono": "mono",
    },
}


def _dotmatrix_tractor_enabled() -> bool:
    """Tractor-feed sprocket holes are opt-in (default off for larger text)."""
    return os.environ.get("TEAROFF_DOTMATRIX_TRACTOR", "").strip().lower() in ("1", "true", "yes")


def init_sheet_theme(sheet) -> None:
    """Configure initial side margins for a retro theme."""
    t = sheet.theme
    if t == "dotmatrix":
        sheet.M = sheet.s(50) if _dotmatrix_tractor_enabled() else sheet.s(14)
    elif t == "typewriter":
        sheet.M = sheet.s(22)
    elif t == "mac84":
        sheet.M = sheet.s(30)
    elif t == "teletext":
        sheet.M = sheet.s(26)
    elif t == "victorian":
        sheet.M = sheet.s(28)
    elif t == "8bit":
        sheet.M = sheet.s(26)
    elif t == "16bit":
        sheet.M = sheet.s(28)
    elif t == "32bit":
        sheet.M = sheet.s(24)


def top_chrome_pad(sheet) -> int:
    """Extra top vertical padding reserved for the strip's retro header chrome."""
    t = sheet.theme
    if t == "dotmatrix":
        return sheet.s(14)
    if t == "typewriter":
        return sheet.s(26)
    if t == "mac84":
        return sheet.s(52)
    if t == "teletext":
        return sheet.s(46)
    if t == "victorian":
        return sheet.s(24)
    if t == "8bit":
        return sheet.s(54)
    if t == "16bit":
        return sheet.s(54)
    if t == "32bit":
        return sheet.s(68)
    return 0


def draw_text(sheet, x, y, t, font, fill=0, anchor="la") -> bool:
    """Custom text hook for retro themes. Returns True if handled."""
    if not t:
        return False

    # 8-bit chunky pixel-block quantization on big headlines (>28pt) only,
    # keeping body text 100% razor-sharp monospace on thermal paper!
    if sheet.theme == "8bit":
        size = getattr(font, "size", 18)
        if size > sheet.s(28):
            text = str(t)
            try:
                bbox = font.getbbox(text, anchor="lt")
                abbox = font.getbbox(text, anchor=anchor)
            except Exception:
                return False
            bw = int(bbox[2] - bbox[0]) + 4
            bh = int(bbox[3] - bbox[1]) + 4
            if bw <= 4 or bh <= 4:
                return False
            mask = Image.new("L", (bw, bh), 0)
            ImageDraw.Draw(mask).text((-bbox[0] + 2, -bbox[1] + 2), text, font=font, fill=255, anchor="lt")
            # Downscale by 3x then nearest-neighbor upscale -> chunky authentic 8-bit stairsteps!
            px_blk = max(2, sheet.s(3))
            small = mask.resize((max(1, bw // px_blk), max(1, bh // px_blk)), Image.BILINEAR)
            blocky = small.point(lambda v: 255 if v >= 105 else 0).resize((bw, bh), Image.NEAREST)
            ox = int(round(x + abbox[0] - 2))
            oy = int(round(y + abbox[1] - 2))
            sheet.ensure(oy + bh + 20)
            bpx = blocky.load()
            sp = sheet.img.load()
            W, H = sheet.img.size
            for yy in range(bh):
                sy = oy + yy
                if not (0 <= sy < H):
                    continue
                for xx in range(bw):
                    sx = ox + xx
                    if 0 <= sx < W and bpx[xx, yy] >= 128:
                        sp[sx, sy] = fill
            return True
        return False

    if sheet.theme != "typewriter":
        return False

    # Subtle mechanical carriage baseline jitter per character (+ double-strike
    # on large display headings for authentic cotton-ribbon typewriter feel).
    text = str(t)
    size = getattr(font, "size", 18)
    try:
        total_w = font.getlength(text)
    except Exception:
        return False

    # Resolve horizontal anchor into left-start x0
    h_anc = anchor[0] if len(anchor) >= 1 else "l"
    v_anc = anchor[1] if len(anchor) >= 2 else "a"
    if h_anc == "m":
        cx = float(x) - total_w * 0.5
    elif h_anc == "r":
        cx = float(x) - total_w
    else:
        cx = float(x)

    # Deterministic per-line hash so previews/tests are 100% reproducible
    seed_bytes = hashlib.blake2b(f"{int(y)}:{text}".encode("utf-8"), digest_size=4).digest()
    hval = int.from_bytes(seed_bytes, "little")
    double_strike = size >= sheet.s(26) and fill == 0

    for idx, ch in enumerate(text):
        hval = (hval * 1103515245 + 12345 + idx * 31) & 0x7FFFFFFF
        # Subtle vertical bounce: mostly 0, occasionally -1 or +1 px
        r = hval % 9
        dy = -1 if r == 0 else (1 if r == 1 else 0)
        dx = 0
        if size >= sheet.s(22) and (hval >> 4) % 7 == 0:
            dy *= 2
        sheet.d.text((cx + dx, y + dy), ch, font=font, fill=fill, anchor="l" + v_anc)
        if double_strike and ch != " ":
            sheet.d.text((cx + dx + 1, y + dy), ch, font=font, fill=fill, anchor="l" + v_anc)
        cx += font.getlength(ch)
    return True


def draw_rule(sheet, weight=2, gap=0, x0=None, x1=None) -> bool:
    """Custom horizontal rule hook for retro themes. Returns True if handled."""
    t = sheet.theme
    if t not in RETRO_THEMES:
        return False
    x0 = sheet.M if x0 is None else x0
    x1 = sheet.W - sheet.M if x1 is None else x1
    d = sheet.d

    if t == "dotmatrix":
        # ASCII-style dashed double or single rule
        step = max(6, sheet.s(10))
        dash = max(4, sheet.s(6))
        if weight >= 3:
            for xx in range(int(x0), int(x1), step):
                ex = min(int(x1), xx + dash)
                d.rectangle([xx, sheet.y, ex, sheet.y + 1], fill=0)
                d.rectangle([xx, sheet.y + sheet.s(4), ex, sheet.y + sheet.s(4) + 1], fill=0)
            sheet.y += sheet.s(6) + sheet.s(gap)
        else:
            for xx in range(int(x0), int(x1), step):
                ex = min(int(x1), xx + dash)
                d.rectangle([xx, sheet.y, ex, sheet.y + 1], fill=0)
            sheet.y += sheet.s(3) + sheet.s(gap)
        return True

    if t == "typewriter":
        # Classic typewriter underscore / hyphen dashed line
        step = max(8, sheet.s(14))
        dash = max(5, sheet.s(9))
        w = max(2, sheet.s(2)) if weight >= 3 else 1
        for xx in range(int(x0), int(x1), step):
            ex = min(int(x1), xx + dash)
            d.rectangle([xx, sheet.y, ex, sheet.y + w - 1], fill=0)
        sheet.y += w + sheet.s(gap)
        return True

    if t == "mac84":
        # Classic 1984 Mac dotted/solid hairline divider
        if weight >= 3:
            d.rectangle([x0, sheet.y, x1, sheet.y + sheet.s(2)], fill=0)
            for xx in range(int(x0), int(x1), 4):
                d.rectangle([xx, sheet.y + sheet.s(4), min(int(x1), xx + 1), sheet.y + sheet.s(4)], fill=0)
            sheet.y += sheet.s(6) + sheet.s(gap)
        else:
            for xx in range(int(x0), int(x1), 4):
                d.rectangle([xx, sheet.y, min(int(x1), xx + 1), sheet.y + 1], fill=0)
            sheet.y += sheet.s(2) + sheet.s(gap)
        return True

    if t == "teletext":
        # DOS double-line horizontal rule (═══════════)
        d.rectangle([x0, sheet.y, x1, sheet.y + 1], fill=0)
        if weight >= 2:
            d.rectangle([x0, sheet.y + sheet.s(4), x1, sheet.y + sheet.s(4) + 1], fill=0)
            sheet.y += sheet.s(6) + sheet.s(gap)
        else:
            sheet.y += sheet.s(2) + sheet.s(gap)
        return True

    if t == "victorian":
        # Tapered double rule with centered ornamental diamond fleuron
        mid_x = (x0 + x1) * 0.5
        mid_y = sheet.y + sheet.s(4)
        dia = sheet.s(5) if weight >= 3 else sheet.s(4)
        # Outer thin lines stopping cleanly before center diamond
        gap_c = dia + sheet.s(8)
        d.line([x0, mid_y, mid_x - gap_c, mid_y], fill=0, width=max(1, sheet.s(2)))
        d.line([mid_x + gap_c, mid_y, x1, mid_y], fill=0, width=max(1, sheet.s(2)))
        if weight >= 3:
            d.line([x0 + sheet.s(14), mid_y + sheet.s(4), mid_x - gap_c - sheet.s(6), mid_y + sheet.s(4)], fill=0, width=1)
            d.line([mid_x + gap_c + sheet.s(6), mid_y + sheet.s(4), x1 - sheet.s(14), mid_y + sheet.s(4)], fill=0, width=1)
        # Centered diamond + flanking dots
        d.polygon([
            (mid_x, mid_y - dia),
            (mid_x + dia, mid_y),
            (mid_x, mid_y + dia),
            (mid_x - dia, mid_y),
        ], fill=0)
        for sx in (-1, 1):
            dx = mid_x + sx * (dia + sheet.s(4))
            d.ellipse([dx - 2, mid_y - 2, dx + 2, mid_y + 2], fill=0)
        sheet.y += dia * 2 + sheet.s(4) + sheet.s(gap)
        return True

    if t == "8bit":
        # Chunky alternating 4x4 pixel-block arcade divider
        blk = max(3, sheet.s(4))
        if weight >= 3:
            for xx in range(int(x0), int(x1), blk * 2):
                d.rectangle([xx, sheet.y, min(int(x1), xx + blk - 1), sheet.y + blk - 1], fill=0)
                if xx + blk < int(x1):
                    d.rectangle([xx + blk, sheet.y + blk, min(int(x1), xx + 2 * blk - 1), sheet.y + 2 * blk - 1], fill=0)
            sheet.y += blk * 2 + sheet.s(gap)
        else:
            for xx in range(int(x0), int(x1), blk * 2):
                d.rectangle([xx, sheet.y, min(int(x1), xx + blk - 1), sheet.y + blk - 1], fill=0)
            sheet.y += blk + sheet.s(gap)
        return True

    if t == "16bit":
        # SNES / Amiga beveled double divider with dithered shadow underbar
        d.rectangle([x0, sheet.y, x1, sheet.y + 1], fill=0)
        h2 = sheet.s(4) if weight >= 3 else sheet.s(2)
        for yy in range(int(sheet.y + 2), int(sheet.y + 2 + h2)):
            for xx in range(int(x0), int(x1), 2):
                if (xx + yy) % 2 == 0:
                    d.point((xx, yy), fill=0)
        d.rectangle([x0, sheet.y + 2 + h2, x1, sheet.y + 3 + h2], fill=0)
        sheet.y += h2 + 4 + sheet.s(gap)
        return True

    if t == "32bit":
        # Classic Win95 chiseled 3D etched groove (dark top + 2px white + stippled bottom)
        d.rectangle([x0, sheet.y, x1, sheet.y + 1], fill=0)
        for xx in range(int(x0), int(x1), 2):
            d.point((xx, sheet.y + 3), fill=0)
        sheet.y += 5 + sheet.s(gap)
        return True

    return False


def draw_section(sheet, label: str) -> bool:
    """Custom section header hook for retro themes. Returns True if handled."""
    t = sheet.theme
    if t not in RETRO_THEMES:
        return False
    d, W, M = sheet.d, sheet.W, sheet.M

    if t == "dotmatrix":
        sheet.y += sheet.s(22)
        f = sheet.f("mono", 18)
        txt = f"*** {label.upper()} ***"
        sheet.text(M, sheet.y, txt, f, fill=0)
        sheet.y += sheet.s(26)
        draw_rule(sheet, weight=2, gap=12)
        return True

    if t == "typewriter":
        sheet.y += sheet.s(22)
        f = sheet.f("bold", 19)
        txt = f"[ {label.upper()} ]"
        sheet.text(M, sheet.y, txt, f, fill=0)
        tw = f.getlength(txt)
        sheet.y += sheet.s(29)
        # Hand-typed underline cleanly below the brackets
        for xx in range(int(M), int(min(W - M, M + tw)), max(6, sheet.s(10))):
            d.rectangle([xx, sheet.y - sheet.s(3), xx + sheet.s(6), sheet.y - sheet.s(2)], fill=0)
        sheet.y += sheet.s(10)
        return True

    if t == "mac84":
        # Classic HyperCard rounded-rect button with 2px shadow
        sheet.y += sheet.s(22)
        f = sheet.f("bold", 17)
        txt = label.upper()
        h = sheet.s(30)
        tw = f.getlength(txt)
        bw = min(W - 2 * M, int(tw + sheet.s(24)))
        # Drop shadow
        d.rounded_rectangle([M + 2, sheet.y + 2, M + bw + 2, sheet.y + h + 2], radius=sheet.s(7), fill=0)
        # Button face
        d.rounded_rectangle([M, sheet.y, M + bw, sheet.y + h], radius=sheet.s(7), fill=255, outline=0, width=2)
        sheet.text(M + bw / 2, sheet.y + h / 2 - 1, txt, f, fill=0, anchor="mm")
        # Dotted hairline extending right
        mid = sheet.y + h // 2
        for xx in range(int(M + bw + sheet.s(10)), int(W - M), 4):
            d.rectangle([xx, mid, min(int(W - M), xx + 1), mid + 1], fill=0)
        sheet.y += h + sheet.s(14)
        return True

    if t == "teletext":
        sheet.y += sheet.s(22)
        f = sheet.f("mono", 18)
        h = sheet.s(30)
        txt = f"[+] {label.upper()}"
        tw = int(f.getlength(txt) + sheet.s(16))
        d.rectangle([M, sheet.y, M + tw, sheet.y + h], fill=0)
        sheet.text(M + sheet.s(8), sheet.y + h / 2 - 1, txt, f, fill=255, anchor="lm")
        mid = sheet.y + h // 2
        d.rectangle([M + tw + sheet.s(6), mid - 2, W - M, mid - 1], fill=0)
        d.rectangle([M + tw + sheet.s(6), mid + 2, W - M, mid + 3], fill=0)
        sheet.y += h + sheet.s(14)
        return True

    if t == "victorian":
        sheet.y += sheet.s(22)
        f = sheet.f("serifbi", 21)
        txt = label.upper()
        tw = f.getlength(txt)
        cx = W * 0.5
        mid = sheet.y + sheet.s(12)
        sheet.text(cx, mid, txt, f, fill=0, anchor="mm")
        pad = tw * 0.5 + sheet.s(14)
        if cx - pad > M + sheet.s(12):
            d.line([M, mid, cx - pad, mid], fill=0, width=2)
            d.line([cx + pad, mid, W - M, mid], fill=0, width=2)
            for sx in (-1, 1):
                dx = cx + sx * (pad - sheet.s(4))
                dia = sheet.s(4)
                d.polygon([(dx, mid - dia), (dx + dia, mid), (dx, mid + dia), (dx - dia, mid)], fill=0)
        sheet.y += sheet.s(32)
        return True

    if t == "8bit":
        # Classic NES / Game Boy pixel-art '>' selection arrow + blocky title
        sheet.y += sheet.s(20)
        f = sheet.f("mono", 19)
        ax, ay = int(M), int(sheet.y + sheet.s(4))
        p = max(2, sheet.s(3))
        # Pixel-art right-pointing RPG menu triangle cursor
        for row, cols in enumerate((1, 2, 3, 4, 3, 2, 1)):
            d.rectangle([ax, ay + row * p, ax + cols * p - 1, ay + (row + 1) * p - 1], fill=0)
        sheet.text(M + p * 6, sheet.y + sheet.s(2), label.upper(), f, fill=0)
        sheet.y += max(p * 7, sheet.s(24)) + sheet.s(4)
        draw_rule(sheet, weight=2, gap=10)
        return True

    if t == "16bit":
        # SNES JRPG menu plate with crisp dithered 3D drop shadow
        sheet.y += sheet.s(22)
        f = sheet.f("black", 18)
        txt = label.upper()
        h = sheet.s(30)
        tw = min(W - 2 * M - sheet.s(10), int(f.getlength(txt) + sheet.s(26)))
        # Dithered 4px drop shadow
        sh = sheet.s(4)
        for yy in range(int(sheet.y + sh), int(sheet.y + h + sh)):
            for xx in range(int(M + sh), int(M + tw + sh)):
                if (xx + yy) % 2 == 0:
                    d.point((xx, yy), fill=0)
        d.rectangle([M, sheet.y, M + tw, sheet.y + h], fill=0)
        d.rectangle([M + 2, sheet.y + 2, M + tw - 2, sheet.y + h - 2], outline=255, width=1)
        sheet.text(M + tw * 0.5, sheet.y + h * 0.5 - 1, txt, f, fill=255, anchor="mm")
        # Beveled horizontal bar right of plate
        mid = int(sheet.y + h * 0.5)
        d.rectangle([M + tw + sheet.s(8), mid - 2, W - M, mid - 1], fill=0)
        for xx in range(int(M + tw + sheet.s(8)), int(W - M), 2):
            d.point((xx, mid + 1), fill=0)
        sheet.y += h + sheet.s(14)
        return True

    if t == "32bit":
        # Win95 3D raised tab / group-box header
        sheet.y += sheet.s(22)
        f = sheet.f("bold", 17)
        txt = label.upper()
        h = sheet.s(28)
        tw = min(W - 2 * M, int(f.getlength(txt) + sheet.s(22)))
        # 3D raised bevel button (thin top/left, thick bottom/right)
        d.rectangle([M, sheet.y, M + tw, sheet.y + h], fill=255, outline=0, width=1)
        d.line([M, sheet.y + h, M + tw, sheet.y + h], fill=0, width=3)
        d.line([M + tw, sheet.y, M + tw, sheet.y + h], fill=0, width=3)
        sheet.text(M + tw * 0.5, sheet.y + h * 0.5 - 1, txt, f, fill=0, anchor="mm")
        mid = int(sheet.y + h * 0.5)
        d.line([M + tw + sheet.s(6), mid, W - M, mid], fill=0, width=1)
        sheet.y += h + sheet.s(12)
        return True

    return False


# ─────────────────────────── finish() treatments ───────────────────────────


def _finish_dotmatrix(sheet, img: Image.Image) -> Image.Image:
    """Apply crisp 9-pin impact texture, greenbar zebra bands, and optional tractor holes."""
    w, h = img.size
    pad_bot = sheet.s(14)
    out = Image.new("L", (w, h + pad_bot), 255)
    out.paste(img, (0, 0))
    W, H = out.size
    pix = out.load()

    tractor = _dotmatrix_tractor_enabled()
    perf_l = sheet.s(38) if tractor else sheet.s(6)
    perf_r = W - sheet.s(38) if tractor else W - sheet.s(6)

    # 1. Crisp 9-pin impact head texture inside thick ink + subtle greenbar bands
    src = out.copy().load()
    band_h = max(24, sheet.s(44))
    x_start = perf_l + 3 if tractor else 2
    x_end = perf_r - 3 if tractor else W - 2
    for y in range(1, H - 1):
        in_greenbar = ((y // band_h) % 2) == 1
        row_gap = (y % 3) == 2
        for x in range(x_start, x_end):
            if src[x, y] < 150:
                if row_gap and src[x, y - 1] < 150 and src[x, y + 1] < 150:
                    pix[x, y] = 255
                elif (x % 3) == 2 and src[x - 1, y] < 150 and src[x + 1, y] < 150:
                    if src[x, y - 1] < 150 and src[x, y + 1] < 150:
                        pix[x, y] = 255
            elif in_greenbar and (y % 4) == 0 and (x % 7) == 0 and perf_l <= x <= perf_r:
                if (
                    src[x - 1, y] >= 150
                    and src[x + 1, y] >= 150
                    and src[x, y - 1] >= 150
                    and src[x, y + 1] >= 150
                ):
                    pix[x, y] = 0

    # 2. Optional tractor-feed perforation dashes + punched sprocket holes
    if tractor:
        d = ImageDraw.Draw(out)
        dash, gap = sheet.s(6), sheet.s(5)
        for y in range(0, H, dash + gap):
            d.rectangle([perf_l, y, perf_l + 1, min(H - 1, y + dash)], fill=0)
            d.rectangle([perf_r - 1, y, perf_r, min(H - 1, y + dash)], fill=0)

        hole_r = sheet.s(9)
        hole_step = sheet.s(36)
        hole_lx = perf_l // 2
        hole_rx = W - perf_l // 2
        for cy in range(hole_step // 2, H - hole_r, hole_step):
            for cx in (hole_lx, hole_rx):
                d.ellipse([cx - hole_r, cy - hole_r, cx + hole_r, cy + hole_r], fill=255, outline=0, width=2)
                d.arc([cx - hole_r + 2, cy - hole_r + 2, cx + hole_r - 2, cy + hole_r - 2],
                      start=190, end=295, fill=0, width=2)

    return out


def _finish_typewriter(sheet, img: Image.Image) -> Image.Image:
    """Apply cotton-ribbon micro-wear, vintage staple marks & carbon-copy stamp."""
    w, h = img.size
    pad_bot = sheet.s(26)
    out = Image.new("L", (w, h + pad_bot), 255)
    out.paste(img, (0, 0))
    W, H = out.size
    pix = out.load()
    src = out.copy().load()

    # Organic worn cotton ink-ribbon speckles inside thick ink interiors
    for y in range(1, H - 1):
        for x in range(1, W - 1):
            if src[x, y] < 150:
                if (
                    src[x - 1, y] < 150
                    and src[x + 1, y] < 150
                    and src[x, y - 1] < 150
                    and src[x, y + 1] < 150
                ):
                    # Deterministic fast hash -> ~11% ribbon pinholes
                    hv = ((x * 73856093) ^ (y * 19349663)) & 0xFF
                    if hv < 28:
                        pix[x, y] = 255

    d = ImageDraw.Draw(out)
    # Vintage top-left & top-right staple marks
    st_w = sheet.s(22)
    st_y = sheet.s(9)
    for sx in (sheet.M, W - sheet.M - st_w):
        d.rectangle([sx, st_y, sx + st_w, st_y + sheet.s(3)], fill=0)
        d.rectangle([sx, st_y, sx + 2, st_y + sheet.s(5)], fill=0)
        d.rectangle([sx + st_w - 2, st_y, sx + st_w, st_y + sheet.s(5)], fill=0)

    # Subtle bottom-right carbon-copy stamp
    f_cc = sheet.f("mono", 11)
    d.text((W - sheet.M, H - sheet.s(16)), "// CARBON COPY //", font=f_cc, fill=0, anchor="ra")
    return out


def _finish_mac84(sheet, img: Image.Image) -> Image.Image:
    """Wrap strip in a classic 1984 Apple Macintosh System 1 / HyperCard window."""
    w, h = img.size
    bar_bot = sheet.s(22)
    desk_bot = sheet.s(14)
    out = Image.new("L", (w, h + bar_bot + desk_bot), 255)
    out.paste(img, (0, 0))
    W, H = out.size

    win_x0 = sheet.s(12)
    win_y0 = sheet.s(10)
    win_x1 = W - sheet.s(16)
    win_y1 = H - desk_bot
    title_h = sheet.s(34)
    title_y1 = win_y0 + title_h
    scroll_y0 = win_y1 - bar_bot

    # 1. Classic 50% checkerboard Mac desktop stipple outside window frame
    pix = out.load()
    for y in range(H):
        for x in range(W):
            if x < win_x0 or x > win_x1 or y < win_y0 or y > win_y1:
                if (x + y) % 2 == 0:
                    pix[x, y] = 0
                else:
                    pix[x, y] = 255

    d = ImageDraw.Draw(out)
    # 2. Classic 4px solid black System 1 window drop-shadow (right + bottom)
    sh = sheet.s(4)
    d.rectangle([win_x1 + 1, win_y0 + sh, win_x1 + sh, win_y1 + sh], fill=0)
    d.rectangle([win_x0 + sh, win_y1 + 1, win_x1 + sh, win_y1 + sh], fill=0)

    # 3. Crisp 2px window outer border
    d.rectangle([win_x0, win_y0, win_x1, win_y1], outline=0, width=2)

    # 4. Iconic 1984 Macintosh 6-stripe horizontal title bar + Close Box
    d.rectangle([win_x0 + 2, win_y0 + 2, win_x1 - 2, title_y1], fill=255)
    d.line([win_x0, title_y1, win_x1, title_y1], fill=0, width=2)
    stripe_top = win_y0 + sheet.s(6)
    stripe_bot = title_y1 - sheet.s(5)
    for sy in range(stripe_top, stripe_bot, max(3, sheet.s(4))):
        d.line([win_x0 + sheet.s(6), sy, win_x1 - sheet.s(6), sy], fill=0, width=max(1, sheet.s(2)))

    # Top-left Close Box square inside white cutout
    cb_pad = sheet.s(14)
    cb_s = sheet.s(18)
    cb_y = win_y0 + (title_h - cb_s) // 2
    d.rectangle([win_x0 + cb_pad - 4, cb_y - 2, win_x0 + cb_pad + cb_s + 4, cb_y + cb_s + 2], fill=255)
    d.rectangle([win_x0 + cb_pad, cb_y, win_x0 + cb_pad + cb_s, cb_y + cb_s], fill=255, outline=0, width=2)

    # Centered window title cutout pill ("Tearoff")
    f_win = sheet.f("black", 18)
    wtitle = "Tearoff"
    tw = f_win.getlength(wtitle)
    cx = (win_x0 + win_x1) * 0.5
    d.rectangle([cx - tw / 2 - sheet.s(12), win_y0 + 3, cx + tw / 2 + sheet.s(12), title_y1 - 2], fill=255)
    d.text((cx, win_y0 + title_h / 2 - 1), wtitle, font=f_win, fill=0, anchor="mm")

    # 5. Classic bottom horizontal scrollbar rail with left/right arrows & thumb
    d.rectangle([win_x0 + 2, scroll_y0, win_x1 - 2, win_y1 - 2], fill=255)
    d.line([win_x0, scroll_y0, win_x1, scroll_y0], fill=0, width=2)
    arr_w = bar_bot
    # Stippled track between arrows
    for yy in range(scroll_y0 + 2, win_y1 - 2):
        for xx in range(win_x0 + arr_w + 2, win_x1 - arr_w - 2):
            if (xx + yy) % 2 == 0:
                pix[xx, yy] = 0
    # Left & right arrow boxes
    for ax0, ax1, is_left in (
        (win_x0, win_x0 + arr_w, True),
        (win_x1 - arr_w, win_x1, False),
    ):
        d.rectangle([ax0, scroll_y0, ax1, win_y1], fill=255, outline=0, width=2)
        mx = (ax0 + ax1) * 0.5
        my = (scroll_y0 + win_y1) * 0.5
        ar = sheet.s(5)
        if is_left:
            d.polygon([(mx - ar, my), (mx + ar - 1, my - ar), (mx + ar - 1, my + ar)], fill=0)
        else:
            d.polygon([(mx + ar, my), (mx - ar + 1, my - ar), (mx - ar + 1, my + ar)], fill=0)
    # Crisp white thumb box
    tx0 = win_x0 + arr_w + sheet.s(18)
    tx1 = tx0 + sheet.s(54)
    if tx1 < win_x1 - arr_w - 4:
        d.rectangle([tx0, scroll_y0 + 2, tx1, win_y1 - 2], fill=255, outline=0, width=2)

    return out


def _finish_teletext(sheet, img: Image.Image) -> Image.Image:
    """Wrap strip in a DOS / ANSI BBS double-line box with CRT scanlines & prompt."""
    w, h = img.size
    prompt_h = sheet.s(36)
    out = Image.new("L", (w, h + prompt_h), 255)
    out.paste(img, (0, 0))
    W, H = out.size

    # Subtle 1px CRT scanline cut ONLY inside large solid black fills (height >= 5px,
    # keeping white inverted text crisp by requiring horizontal black neighbors too)
    pix = out.load()
    src = out.copy().load()
    for y in range(2, H - 2):
        if y % 3 == 0:
            for x in range(sheet.M + 1, W - sheet.M - 1):
                if (
                    src[x, y] < 150
                    and src[x - 1, y] < 150
                    and src[x + 1, y] < 150
                    and src[x, y - 1] < 150
                    and src[x, y + 1] < 150
                    and src[x, y - 2] < 150
                    and src[x, y + 2] < 150
                ):
                    pix[x, y] = 255

    d = ImageDraw.Draw(out)
    # Double-line DOS / ANSI outer frame (╔═══╗ / ║ / ╚═══╝)
    o0 = sheet.s(8)
    o1 = sheet.s(14)
    d.rectangle([o0, o0, W - o0, H - o0], outline=0, width=2)
    d.rectangle([o1, o1, W - o1, H - o1], outline=0, width=2)

    # Top BBS inverted status strip
    hdr_y0 = o1
    hdr_y1 = hdr_y0 + sheet.s(26)
    d.rectangle([o1, hdr_y0, W - o1, hdr_y1], fill=0)
    f_bbs = sheet.f("mono", 13)
    d.text((o1 + sheet.s(10), (hdr_y0 + hdr_y1) / 2), "TEAROFF BBS", font=f_bbs, fill=255, anchor="lm")
    d.text((W - o1 - sheet.s(10), (hdr_y0 + hdr_y1) / 2), "2400 BAUD · 8-N-1", font=f_bbs, fill=255, anchor="rm")

    # Bottom DOS prompt bar (C:\TEAROFF> █)
    pr_y0 = H - o1 - sheet.s(26)
    d.line([o1, pr_y0, W - o1, pr_y0], fill=0, width=2)
    d.text((o1 + sheet.s(10), (pr_y0 + H - o1) / 2), "C:\\TEAROFF> PRINT /OK", font=f_bbs, fill=0, anchor="lm")
    cur_x = o1 + sheet.s(10) + int(f_bbs.getlength("C:\\TEAROFF> PRINT /OK "))
    d.rectangle([cur_x, pr_y0 + sheet.s(5), cur_x + sheet.s(10), H - o1 - sheet.s(5)], fill=0)
    return out


def _finish_victorian(sheet, img: Image.Image) -> Image.Image:
    """Wrap strip in an ornate 1880s letterpress filigree frame + corner rosettes."""
    w, h = img.size
    pad_bot = sheet.s(24)
    out = Image.new("L", (w, h + pad_bot), 255)
    out.paste(img, (0, 0))
    W, H = out.size
    d = ImageDraw.Draw(out)

    # Ornate thick-thin double border
    o0 = sheet.s(8)
    o1 = sheet.s(15)
    d.rectangle([o0, o0, W - o0, H - o0], outline=0, width=max(3, sheet.s(3.5)))
    d.rectangle([o1, o1, W - o1, H - o1], outline=0, width=max(1, sheet.s(1.5)))

    # Corner rosette boxes + inner diamonds in all 4 corners
    cs = sheet.s(18)
    for rx, ry in (
        (o0, o0),
        (W - o0 - cs, o0),
        (o0, H - o0 - cs),
        (W - o0 - cs, H - o0 - cs),
    ):
        d.rectangle([rx, ry, rx + cs, ry + cs], fill=255, outline=0, width=2)
        cx, cy = rx + cs * 0.5, ry + cs * 0.5
        dr = cs * 0.34
        d.polygon([(cx, cy - dr), (cx + dr, cy), (cx, cy + dr), (cx - dr, cy)], fill=0)

    # Subtle 5% antique letterpress ink texture on thick solids
    pix = out.load()
    src = out.copy().load()
    for y in range(o1 + 2, H - o1 - 2):
        for x in range(o1 + 2, W - o1 - 2):
            if src[x, y] < 150:
                if (
                    src[x - 1, y] < 150
                    and src[x + 1, y] < 150
                    and src[x, y - 1] < 150
                    and src[x, y + 1] < 150
                ):
                    if (((x * 374761393) ^ (y * 668265263)) & 0xFF) < 12:
                        pix[x, y] = 255

    return out


def _draw_pixel_heart(d: ImageDraw.ImageDraw, x0: int, y0: int, p: int = 2, fill: int = 255) -> None:
    """Draw a classic 7x6 8-bit RPG pixel-art heart."""
    rows = (
        0b0110110,
        0b1111111,
        0b1111111,
        0b0111110,
        0b0011100,
        0b0001000,
    )
    for r, mask in enumerate(rows):
        for c in range(7):
            if mask & (1 << (6 - c)):
                d.rectangle([x0 + c * p, y0 + r * p, x0 + (c + 1) * p - 1, y0 + (r + 1) * p - 1], fill=fill)


def _finish_8bit(sheet, img: Image.Image) -> Image.Image:
    """Wrap strip in a classic 1985 NES / Game Boy RPG dialog box with pixel HUD."""
    w, h = img.size
    foot_h = sheet.s(38)
    out = Image.new("L", (w, h + foot_h), 255)
    out.paste(img, (0, 0))
    W, H = out.size
    d = ImageDraw.Draw(out)

    p = max(3, sheet.s(4))  # chunky 4px pixel unit
    o0 = p * 2
    o1 = o0 + p * 2

    # Stepped NES / Game Boy RPG dialog box double-pixel frame
    # Outer notched box (corners stepped inward by 1 pixel unit!)
    d.rectangle([o0 + p, o0, W - o0 - p, o0 + p - 1], fill=0)
    d.rectangle([o0 + p, H - o0 - p, W - o0 - p, H - o0 - 1], fill=0)
    d.rectangle([o0, o0 + p, o0 + p - 1, H - o0 - p], fill=0)
    d.rectangle([W - o0 - p, o0 + p, W - o0 - 1, H - o0 - p], fill=0)
    # Inner crisp pixel border + corner blocks
    d.rectangle([o1, o1, W - o1, H - o1], outline=0, width=max(2, p // 2))
    for cx, cy in ((o0 + p, o0 + p), (W - o0 - 2 * p, o0 + p), (o0 + p, H - o0 - 2 * p), (W - o0 - 2 * p, H - o0 - 2 * p)):
        d.rectangle([cx, cy, cx + p - 1, cy + p - 1], fill=0)

    # Top 8-bit Arcade HUD bar (1UP · ♥ ♥ ♥)
    hud_y0 = o1
    hud_y1 = hud_y0 + sheet.s(30)
    d.rectangle([o1, hud_y0, W - o1, hud_y1], fill=0)
    f_hud = sheet.f("mono", 14)
    d.text((o1 + sheet.s(10), (hud_y0 + hud_y1) / 2), "1UP  HI-SCORE", font=f_hud, fill=255, anchor="lm")
    hp = max(2, sheet.s(2))
    hy = int((hud_y0 + hud_y1) / 2 - 3 * hp)
    hx = int(W - o1 - sheet.s(12) - 3 * (9 * hp))
    for i in range(3):
        _draw_pixel_heart(d, hx + i * (9 * hp), hy, p=hp, fill=255)

    # Bottom PRESS START arcade bar
    fy0 = H - o1 - sheet.s(28)
    d.rectangle([o1, fy0, W - o1, fy0 + 2], fill=0)
    d.text((W * 0.5, (fy0 + H - o1) / 2 + 1), "* PRESS START · 8-BIT *", font=f_hud, fill=0, anchor="mm")
    return out


def _finish_16bit(sheet, img: Image.Image) -> Image.Image:
    """Wrap strip in a 1992 SNES / Chrono Trigger JRPG beveled menu window."""
    w, h = img.size
    foot_h = sheet.s(34)
    out = Image.new("L", (w, h + foot_h), 255)
    out.paste(img, (0, 0))
    W, H = out.size
    pix = out.load()
    d = ImageDraw.Draw(out)

    o0 = sheet.s(8)
    o1 = sheet.s(16)
    # Dithered 16-bit metallic bevel band between outer and inner frame
    for y in range(o0, H - o0):
        for x in range(o0, W - o0):
            if x < o1 or x >= W - o1 or y < o1 or y >= H - o1:
                if (x + y) % 2 == 0:
                    pix[x, y] = 0
                else:
                    pix[x, y] = 255
    d.rectangle([o0, o0, W - o0, H - o0], outline=0, width=2)
    d.rectangle([o1, o1, W - o1, H - o1], outline=0, width=2)

    # Corner 16-bit diamond gems
    cs = max(10, sheet.s(12))
    for gx, gy in ((o0, o0), (W - o0 - cs, o0), (o0, H - o0 - cs), (W - o0 - cs, H - o0 - cs)):
        d.rectangle([gx, gy, gx + cs, gy + cs], fill=0)
        d.rectangle([gx + 2, gy + 2, gx + cs - 2, gy + cs - 2], fill=255)
        if cs >= 10:
            d.rectangle([gx + 4, gy + 4, gx + cs - 4, gy + cs - 4], fill=0)

    # Top SNES RPG status header (LV 99  HP [||||||]  MP [||||])
    hy0 = o1
    hy1 = hy0 + sheet.s(30)
    d.rectangle([o1, hy0, W - o1, hy1], fill=0)
    f_rpg = sheet.f("mono", 13)
    d.text((o1 + sheet.s(10), (hy0 + hy1) / 2), "LV 99  TEAROFF", font=f_rpg, fill=255, anchor="lm")
    # Crisp HP meter bar on right
    bx1 = W - o1 - sheet.s(10)
    bx0 = bx1 - sheet.s(86)
    by0 = int((hy0 + hy1) / 2 - sheet.s(6))
    by1 = by0 + sheet.s(12)
    d.text((bx0 - sheet.s(6), (hy0 + hy1) / 2), "HP", font=f_rpg, fill=255, anchor="rm")
    d.rectangle([bx0, by0, bx1, by1], outline=255, width=2)
    for seg in range(bx0 + 4, bx1 - 12, 6):
        d.rectangle([seg, by0 + 3, min(bx1 - 4, seg + 3), by1 - 3], fill=255)

    # Bottom RPG menu prompt
    fy0 = H - o1 - sheet.s(24)
    d.line([o1, fy0, W - o1, fy0], fill=0, width=2)
    d.text((o1 + sheet.s(10), (fy0 + H - o1) / 2), "16-BIT MODE · SAVE OK", font=f_rpg, fill=0, anchor="lm")
    d.text((W - o1 - sheet.s(10), (fy0 + H - o1) / 2), "GP 99999", font=f_rpg, fill=0, anchor="rm")
    return out


def _finish_32bit(sheet, img: Image.Image) -> Image.Image:
    """Wrap strip in a classic 1996 Windows 95 32-bit beveled desktop window."""
    w, h = img.size
    stat_h = sheet.s(28)
    out = Image.new("L", (w, h + stat_h + sheet.s(8)), 255)
    out.paste(img, (0, 0))
    W, H = out.size
    d = ImageDraw.Draw(out)

    x0, y0 = sheet.s(6), sheet.s(6)
    x1, y1 = W - sheet.s(8), H - sheet.s(8)
    # 3D raised Win95 outer window border (1px top/left, thick 3px bottom/right)
    d.rectangle([x0, y0, x1, y1], outline=0, width=1)
    d.line([x0, y1, x1, y1], fill=0, width=3)
    d.line([x1, y0, x1, y1], fill=0, width=3)
    d.rectangle([x0 + 3, y0 + 3, x1 - 3, y1 - 3], outline=0, width=1)

    # Classic inverted Win95 title bar with [_] [□] [×] 3D caption buttons
    tb_x0, tb_y0 = x0 + 5, y0 + 5
    tb_x1 = x1 - 5
    tb_y1 = tb_y0 + sheet.s(28)
    d.rectangle([tb_x0, tb_y0, tb_x1, tb_y1], fill=0)
    f_tb = sheet.f("bold", 15)
    # Tiny window icon box on left
    ic = sheet.s(16)
    iy = tb_y0 + (tb_y1 - tb_y0 - ic) // 2
    d.rectangle([tb_x0 + sheet.s(6), iy, tb_x0 + sheet.s(6) + ic, iy + ic], fill=255)
    d.rectangle([tb_x0 + sheet.s(8), iy + 2, tb_x0 + sheet.s(6) + ic - 2, iy + 5], fill=0)
    d.text((tb_x0 + sheet.s(28), (tb_y0 + tb_y1) / 2), "tearoff.exe - Printout", font=f_tb, fill=255, anchor="lm")

    # [_] [□] [×] caption buttons on top-right
    bs = sheet.s(20)
    by = tb_y0 + (tb_y1 - tb_y0 - bs) // 2
    for idx, kind in enumerate(("close", "max", "min")):
        bx1 = tb_x1 - sheet.s(5) - idx * (bs + 3)
        bx0 = bx1 - bs
        d.rectangle([bx0, by, bx1, by + bs], fill=255, outline=0, width=1)
        d.line([bx0, by + bs, bx1, by + bs], fill=0, width=2)
        d.line([bx1, by, bx1, by + bs], fill=0, width=2)
        if kind == "min":
            d.rectangle([bx0 + 4, by + bs - 6, bx1 - 5, by + bs - 4], fill=0)
        elif kind == "max":
            d.rectangle([bx0 + 4, by + 4, bx1 - 4, by + bs - 4], outline=0, width=1)
            d.rectangle([bx0 + 4, by + 4, bx1 - 4, by + 7], fill=0)
        else:
            d.line([bx0 + 5, by + 5, bx1 - 5, by + bs - 5], fill=0, width=2)
            d.line([bx0 + 5, by + bs - 5, bx1 - 5, by + 5], fill=0, width=2)

    # Classic Win95 Menu Bar right under title bar (File  Edit  View  Print  Help)
    mb_y0 = tb_y1 + 1
    mb_y1 = mb_y0 + sheet.s(24)
    d.rectangle([tb_x0, mb_y0, tb_x1, mb_y1], fill=255)
    d.line([tb_x0, mb_y1, tb_x1, mb_y1], fill=0, width=1)
    f_menu = sheet.f("sans", 13)
    mx = tb_x0 + sheet.s(10)
    for item in ("File", "Edit", "View", "Print", "Help"):
        d.text((mx, (mb_y0 + mb_y1) / 2), item, font=f_menu, fill=0, anchor="lm")
        # Underline first hotkey letter (Win95 style!)
        fw0 = f_menu.getlength(item[0])
        d.line([mx, mb_y1 - 4, mx + fw0, mb_y1 - 4], fill=0, width=1)
        mx += f_menu.getlength(item) + sheet.s(16)

    # Classic Win95 sunken bottom status bar (Ready | 203 DPI | NUM)
    sb_y0 = y1 - stat_h - 3
    sb_y1 = y1 - 5
    d.rectangle([tb_x0, sb_y0, tb_x1, sb_y1], fill=255)
    d.line([tb_x0, sb_y0, tb_x1, sb_y0], fill=0, width=1)
    p1 = tb_x1 - sheet.s(150)
    p2 = tb_x1 - sheet.s(58)
    for sx0, sx1, lbl in ((tb_x0 + 2, p1 - 3, "Ready"), (p1, p2 - 3, "203 DPI"), (p2, tb_x1 - 2, "NUM")):
        d.rectangle([sx0, sb_y0 + 3, sx1, sb_y1 - 2], outline=0, width=1)
        d.line([sx0, sb_y0 + 3, sx1, sb_y0 + 3], fill=0, width=2)
        d.text((sx0 + sheet.s(6), (sb_y0 + sb_y1) / 2 + 1), lbl, font=f_menu, fill=0, anchor="lm")
    return out


def finish_theme(sheet, img: Image.Image) -> Image.Image:
    """Apply post-render frame/texture treatment for retro themes."""
    t = sheet.theme
    if t == "dotmatrix":
        return _finish_dotmatrix(sheet, img)
    if t == "typewriter":
        return _finish_typewriter(sheet, img)
    if t == "mac84":
        return _finish_mac84(sheet, img)
    if t == "teletext":
        return _finish_teletext(sheet, img)
    if t == "victorian":
        return _finish_victorian(sheet, img)
    if t == "8bit":
        return _finish_8bit(sheet, img)
    if t == "16bit":
        return _finish_16bit(sheet, img)
    if t == "32bit":
        return _finish_32bit(sheet, img)
    return img
