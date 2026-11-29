#!/usr/bin/env python3
"""Extra editorial widgets and zero-numpy generative art renderers for tearoff.

Exports:
  - EXTRA_WIDGET_SPECS: dict[str, dict] of 5 editorial widgets
      (kanban_card, boarding_pass, heatmap, recipe, git_receipt)
  - EXTRA_ART_STYLES: dict[str, Callable[[Sheet, int, int, random.Random], None]]
      (truchet, fern, life)
  - register_extra(widget_deco, fit_fn=None): register widgets via decorator
  - register_into(widgets_mod): standalone registration into a widgets module
"""
from __future__ import annotations

import hashlib
import math
import os
import random
import subprocess
import tempfile

from PIL import Image, ImageDraw

# ───────────────────────────── shared helpers ──────────────────────────────


def _default_fit(S, font, text, width, start, floor=12):
    size = start
    while S.f(font, size).getlength(text) > width and size > floor:
        size -= 2
    return S.f(font, size)


_fit = _default_fit


def _dashed_rule(S, x0, x1, y, dash=8, gap=6, weight=2):
    d = S.d
    step = max(2, S.s(dash + gap))
    dw = max(1, S.s(dash))
    h = max(1, S.s(weight))
    for x in range(int(x0), int(x1), step):
        d.rectangle([x, y, min(x + dw, x1), y + h - 1], fill=0)


def _draw_checkbox(S, x, y, size, checked=False):
    d = S.d
    w = max(1, S.s(2.5))
    d.rectangle([x, y, x + size, y + size], outline=0, width=w)
    if checked:
        pad = max(2, round(size * 0.22))
        d.line([x + pad, y + size * 0.52, x + size * 0.44, y + size - pad],
               fill=0, width=max(2, S.s(3)))
        d.line([x + size * 0.44, y + size - pad, x + size - pad, y + pad],
               fill=0, width=max(2, S.s(3)))


def _render_qr_image(data: str, target_px: int) -> Image.Image | None:
    """Render a crisp 1-bit-friendly grayscale QR image, or None if unavailable.

    Tries optional pure-Python qr_pure / qrcode libraries first, then qrencode.
    """
    if not data:
        return None
    # 1. Optional sibling pure-Python QR module (if present in workspace)
    try:
        import qr_pure  # type: ignore

        fn = getattr(qr_pure, "render_qr_image", None)
        if callable(fn):
            im = fn(data, size=target_px, border=0)
            if isinstance(im, Image.Image):
                return im.convert("L")
        for fn_name in ("render_qr", "make_qr", "qr_image"):
            fn = getattr(qr_pure, fn_name, None)
            if callable(fn):
                im = fn(data, size=target_px)
                if isinstance(im, Image.Image):
                    return im.convert("L")
    except Exception:
        pass

    # 2. Optional qrcode Python package
    try:
        import qrcode  # type: ignore

        qr = qrcode.QRCode(border=0, box_size=1)
        qr.add_data(data)
        qr.make(fit=True)
        q = qr.make_image(fill_color="black", back_color="white").convert("L")
        scale = max(1, target_px // max(1, q.size[0]))
        return q.resize((q.size[0] * scale, q.size[1] * scale), Image.NEAREST)
    except Exception:
        pass

    # 3. qrencode CLI (same safe invocation as widgets.w_qr)
    path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
            path = tf.name
        subprocess.run(
            ["qrencode", "-o", path, "-s", "1", "-m", "0", "-l", "M", "--", data],
            check=True,
            capture_output=True,
            timeout=10,
        )
        with Image.open(path) as raw:
            q = raw.convert("RGBA").convert("L")
        scale = max(1, min(target_px // max(1, q.size[0]), 10))
        return q.resize((q.size[0] * scale, q.size[1] * scale), Image.NEAREST)
    except Exception:
        return None
    finally:
        if path and os.path.exists(path):
            try:
                os.unlink(path)
            except OSError:
                pass


def _draw_fallback_barcode(S, x0, y0, w, h, seed_text):
    """Crisp deterministic barcode bars used when QR encoding is unavailable."""
    digest = hashlib.sha256(seed_text.encode("utf-8", errors="replace")).digest()
    d = S.d
    S.ensure(y0 + h + 8)
    x = x0
    idx = 0
    while x < x0 + w - S.s(4):
        b = digest[idx % len(digest)]
        bw = S.s(2 + (b & 3))
        gw = S.s(2 + ((b >> 2) & 3))
        if x + bw > x0 + w:
            break
        d.rectangle([x, y0, x + bw - 1, y0 + h], fill=0)
        x += bw + gw
        idx += 1


def _truncate_path(path: str, font, max_w: float) -> str:
    """Truncate a file path from the left so the basename remains legible."""
    if font.getlength(path) <= max_w:
        return path
    parts = path.split("/")
    if len(parts) > 1:
        tail = parts[-1]
        for k in range(len(parts) - 2, -1, -1):
            cand = "…/" + "/".join(parts[k:])
            if font.getlength(cand) <= max_w:
                tail = cand
            else:
                break
        if font.getlength(tail) <= max_w:
            return tail
        path = tail
    ell = "…"
    while len(path) > 1 and font.getlength(ell + path) > max_w:
        path = path[1:]
    return ell + path


def _draw_heatmap_cell(S, x0: int, y0: int, x1: int, y1: int, level: int):
    """Render one 1-bit heatmap tile in 5 unmistakable thermal patterns (0..4)."""
    d = S.d
    img = S.img
    lvl = max(0, min(4, int(level)))
    if x1 <= x0 or y1 <= y0:
        return
    S.ensure(y1 + 2)
    if lvl == 4:
        d.rectangle([x0, y0, x1, y1], fill=0)
        return
    # Levels 0..3 start with a crisp 1px outer frame.
    d.rectangle([x0, y0, x1, y1], fill=255, outline=0, width=1)
    if lvl == 0:
        return
    ix0, iy0, ix1, iy1 = x0 + 1, y0 + 1, x1 - 1, y1 - 1
    if ix1 < ix0 or iy1 < iy0:
        return
    pix = img.load()
    if lvl == 1:
        # Sparse crisp stipple (~12% ink)
        for yy in range(iy0, iy1 + 1):
            if (yy - iy0) % 3 == 1:
                for xx in range(ix0, ix1 + 1):
                    if (xx - ix0) % 3 == 1:
                        pix[xx, yy] = 0
    elif lvl == 2:
        # Crisp 45-degree diagonal hatch (~33% ink)
        for yy in range(iy0, iy1 + 1):
            for xx in range(ix0, ix1 + 1):
                if (xx + yy) % 4 == 0:
                    pix[xx, yy] = 0
    else:
        # Level 3: dense 75% halftone dot screen (clearly darker than 2, lighter than 4)
        for yy in range(iy0, iy1 + 1):
            for xx in range(ix0, ix1 + 1):
                if not (xx % 2 == 0 and yy % 2 == 0):
                    pix[xx, yy] = 0


# ───────────────────────────── 5 editorial widgets ─────────────────────────


def w_kanban_card(S, o, ctx):
    """Cut-ready physical task card with inverted header, checklist, tags, footer."""
    d, W, M = S.d, S.W, S.M
    x0, x1 = M, W - M
    pad = S.s(18)
    inner_w = (x1 - x0) - 2 * pad
    top = S.y + S.s(4)
    rad = S.s(14)

    # Inverted black header strip
    hdr_h = S.s(48)
    d.rounded_rectangle([x0, top, x1, top + hdr_h + rad], radius=rad, fill=0)
    d.rectangle([x0, top + hdr_h, x1, top + hdr_h + rad + 2], fill=255)

    card_id = str(o.get("id", "TASK")).upper()
    priority = str(o.get("priority", "")).upper().strip()

    # Reserve right side for priority pill if present
    pill_w = 0
    if priority:
        fp = _fit(S, "mono", priority, inner_w * 0.42, 16, 11)
        pill_pad = S.s(10)
        pill_w = int(fp.getlength(priority)) + 2 * pill_pad
        pill_h = S.s(28)
        px0 = x1 - pad - pill_w
        py0 = top + (hdr_h - pill_h) // 2
        d.rounded_rectangle([px0, py0, x1 - pad, py0 + pill_h],
                            radius=S.s(6), fill=255)
        S.text(px0 + pill_w / 2, py0 + pill_h / 2 - S.s(1), priority,
               fp, fill=0, anchor="mm")

    id_max_w = inner_w - pill_w - (S.s(12) if pill_w else 0)
    fid = _fit(S, "mono", card_id, max(S.s(40), id_max_w), 20, 12)
    S.text(x0 + pad, top + hdr_h / 2 - S.s(1), card_id, fid, fill=255, anchor="lm")

    # Body: title
    y = top + hdr_h + S.s(18)
    title = str(o.get("title", "Untitled task"))
    ft_size = 32
    words = title.split() or [title]
    while ft_size > 16 and max(S.f("black", ft_size).getlength(wd) for wd in words) > inner_w:
        ft_size -= 2
    ft = S.f("black", ft_size)
    lh_t = round(ft.size * 1.18)
    for line in S.wrap(title, ft, inner_w):
        S.text(x0 + pad, y, line, ft)
        y += lh_t

    subtitle = o.get("subtitle") or o.get("notes") or ""
    if subtitle:
        y += S.s(4)
        fs = S.f("serifi", 20)
        lh_s = round(fs.size * 1.25)
        for line in S.wrap(str(subtitle), fs, inner_w):
            S.text(x0 + pad, y, line, fs)
            y += lh_s

    # Optional sub-checklist
    checklist = o.get("checklist") or o.get("items") or o.get("subtasks") or []
    if checklist:
        y += S.s(12)
        fc = S.f("sans", 20)
        lh_c = round(fc.size * 1.26)
        bs = S.s(19)
        tx = x0 + pad + bs + S.s(12)
        tw = x1 - pad - tx
        for entry in checklist:
            if isinstance(entry, (list, tuple)) and len(entry) >= 2:
                done, label = bool(entry[0]), str(entry[1])
            elif isinstance(entry, dict):
                done = bool(entry.get("done", False))
                label = str(entry.get("text", ""))
            else:
                done, label = False, str(entry)
            _draw_checkbox(S, x0 + pad, y + S.s(3), bs, checked=done)
            lines = S.wrap(label, fc, max(S.s(60), tw)) or [""]
            for line in lines:
                S.text(tx, y, line, fc)
                y += lh_c
            y += S.s(6)

    # Optional tags row
    tags = [str(t).strip() for t in (o.get("tags") or []) if str(t).strip()]
    if tags:
        y += S.s(10)
        ftag = S.f("mono", 15)
        tag_h = S.s(26)
        cx = x0 + pad
        for tag in tags:
            label = tag.upper()
            tw = int(ftag.getlength(label)) + S.s(16)
            if cx > x0 + pad and cx + tw > x1 - pad:
                cx = x0 + pad
                y += tag_h + S.s(8)
            d.rounded_rectangle([cx, y, min(cx + tw, x1 - pad), y + tag_h],
                                radius=S.s(6), outline=0, width=S.s(2))
            S.text(cx + min(tw, x1 - pad - cx) / 2, y + tag_h / 2 - S.s(1),
                   label, _fit(S, "mono", label, max(S.s(20), x1 - pad - cx - S.s(8)), 15, 10),
                   anchor="mm")
            cx += tw + S.s(8)
        y += tag_h + S.s(6)

    # Subtle dashed tear-off footer inside card
    y += S.s(12)
    _dashed_rule(S, x0 + S.s(8), x1 - S.s(8), y, dash=7, gap=6, weight=2)
    y += S.s(14)

    bs_f = S.s(18)
    _draw_checkbox(S, x0 + pad, y + S.s(1), bs_f, checked=False)
    S.spaced(x0 + pad + bs_f + S.s(10), y + S.s(1), "DONE", S.f("mono", 16), 3)

    right_bits = []
    if o.get("due"):
        right_bits.append(f"DUE {str(o['due']).upper()}")
    if o.get("owner"):
        right_bits.append(str(o["owner"]).upper())
    right_txt = "  ·  ".join(right_bits) if right_bits else "OWNER ________"
    rf = _fit(S, "mono", right_txt, inner_w * 0.62, 16, 11)
    S.text(x1 - pad, y + S.s(2), right_txt, rf, anchor="ra")

    bottom = y + S.s(36)
    # Crisp outer border over everything (with header corners aligned)
    d.rounded_rectangle([x0, top, x1, bottom], radius=rad, outline=0, width=S.s(4))
    S.y = bottom + S.s(4)


def w_boarding_pass(S, o, ctx):
    """Airline/train/event boarding pass with giant route, 4-col grid, stub, QR."""
    d, W, M = S.d, S.W, S.M
    x0, x1 = M, W - M
    pad = S.s(18)
    inner_w = (x1 - x0) - 2 * pad
    top = S.y + S.s(4)
    rad = S.s(16)

    # Top inverted marquee band
    band = S.s(46)
    d.rounded_rectangle([x0, top, x1, top + band + rad], radius=rad, fill=0)
    d.rectangle([x0, top + band, x1, top + band + rad + 2], fill=255)

    carrier = str(o.get("carrier", "BOARDING PASS")).upper()
    kind = str(o.get("kind", o.get("flight", "PASS"))).upper()
    fk_l = _fit(S, "mono", carrier, inner_w * 0.58, 18, 11)
    fk_r = _fit(S, "mono", kind, inner_w * 0.38, 17, 11)
    S.text(x0 + pad, top + band / 2, carrier, fk_l, fill=255, anchor="lm")
    S.text(x1 - pad, top + band / 2, kind, fk_r, fill=255, anchor="rm")

    # Giant FROM > TO (or single event code) header
    y = top + band + S.s(16)
    from_code = str(o.get("from_code") or o.get("from") or o.get("code") or "DEP").upper()
    to_code = str(o.get("to_code") or o.get("to") or "").upper()
    from_city = str(o.get("from_city", ""))
    to_city = str(o.get("to_city", ""))

    if to_code:
        col_w = inner_w * 0.41
        ff = _fit(S, "black", from_code, col_w, 72, 24)
        ft = _fit(S, "black", to_code, col_w, 72, 24)
        code_size = min(ff.size, ft.size)
        # Re-fetch uniform font size for crisp visual symmetry
        fcode = S.f("black", max(18, round(code_size / S.k)))
        S.text(x0 + pad, y - fcode.size * 0.16, from_code, fcode, anchor="la")
        S.text(x1 - pad, y - fcode.size * 0.16, to_code, fcode, anchor="ra")

        # Center vector chevron arrow
        cx = (x0 + x1) / 2
        cy = y + fcode.size * 0.38
        aw = S.s(18)
        ah = S.s(11)
        d.line([cx - aw, cy, cx + aw * 0.55, cy], fill=0, width=S.s(5))
        d.polygon([
            (cx + aw, cy),
            (cx + aw * 0.2, cy - ah),
            (cx + aw * 0.2, cy + ah),
        ], fill=0)

        y += round(fcode.size * 0.92)
        if from_city or to_city:
            S.text(x0 + pad, y, from_city, _fit(S, "sans", from_city, col_w, 18, 11), anchor="la")
            S.text(x1 - pad, y, to_city, _fit(S, "sans", to_city, col_w, 18, 11), anchor="ra")
            y += S.s(26)
    else:
        fcode = _fit(S, "black", from_code, inner_w, 72, 24)
        S.text((x0 + x1) / 2, y - fcode.size * 0.16, from_code, fcode, anchor="ma")
        y += round(fcode.size * 0.94)
        if from_city:
            S.text((x0 + x1) / 2, y, from_city,
                   _fit(S, "sans", from_city, inner_w, 19, 12), anchor="ma")
            y += S.s(26)

    # Optional passenger / flight line
    passenger = str(o.get("passenger", "")).upper()
    flight = str(o.get("flight", "")).upper()
    if passenger or flight:
        y += S.s(4)
        d.rectangle([x0 + pad, y, x1 - pad, y + S.s(2)], fill=0)
        y += S.s(10)
        if passenger:
            S.spaced(x0 + pad, y, "PASSENGER", S.f("mono", 13), 2)
            S.text(x0 + pad, y + S.s(17), passenger,
                   _fit(S, "bold", passenger, inner_w * 0.65, 22, 13))
        if flight:
            S.spaced(x1 - pad, y, "SERVICE", S.f("mono", 13), 2, anchor="r")
            S.text(x1 - pad, y + S.s(17), flight,
                   _fit(S, "mono", flight, inner_w * 0.34, 22, 13), anchor="ra")
        y += S.s(48)
    else:
        y += S.s(8)

    # Crisp bordered metadata grid (up to 4 columns)
    cells = o.get("cells")
    if not cells:
        cells = [
            ["DATE", str(o.get("date", "—"))],
            ["BOARD", str(o.get("board", "—"))],
            ["GATE", str(o.get("gate", "—"))],
            ["SEAT", str(o.get("seat", "—"))],
        ]
    ncols = max(1, len(cells))
    grid_h = S.s(66)
    cw = (x1 - x0 - 2 * pad) / ncols
    gx0 = x0 + pad
    d.rectangle([gx0, y, x1 - pad, y + grid_h], outline=0, width=S.s(3))
    for i, cell in enumerate(cells):
        k = str(cell[0]).upper() if len(cell) > 0 else ""
        v = str(cell[1]) if len(cell) > 1 else ""
        cx0 = gx0 + cw * i
        if i > 0:
            d.rectangle([cx0 - 1, y, cx0 + S.s(1), y + grid_h], fill=0)
        fl = _fit(S, "mono", k, cw - S.s(10), 13, 9)
        fv = _fit(S, "black", v, cw - S.s(10), 24, 12)
        S.text(cx0 + cw / 2, y + S.s(10), k, fl, anchor="ma")
        S.text(cx0 + cw / 2, y + S.s(30), v, fv, anchor="ma")
    y += grid_h + S.s(18)

    # Perforated divider with punch-out side notches
    perf_y = y
    _dashed_rule(S, x0 + S.s(16), x1 - S.s(16), perf_y, dash=9, gap=7, weight=3)

    # Tear-off stub below perforation
    stub_top = perf_y + S.s(16)
    qr_data = o.get("qr") or o.get("qr_data") or ""
    qr_img = _render_qr_image(str(qr_data), S.s(132)) if qr_data else None
    stub_route = f"{from_code} › {to_code}" if to_code else from_code
    stub_note = str(o.get("stub_note", "")).upper()

    if qr_img is not None:
        qw, qh = qr_img.size
        # Cap QR width to 36% of inner width so stub text has room on 384px paper
        max_qr = int(inner_w * 0.38)
        if qw > max_qr:
            qr_img = qr_img.resize((max_qr, max_qr), Image.NEAREST)
            qw, qh = qr_img.size
        qx = int(x1 - pad - qw)
        qy = int(stub_top)
        S.ensure(qy + qh + S.s(30))
        S.img.paste(qr_img, (qx, qy))

        tx_w = qx - (x0 + pad) - S.s(14)
        sy = stub_top
        S.spaced(x0 + pad, sy, "TEAR-OFF STUB", S.f("mono", 13), 2)
        sy += S.s(22)
        S.text(x0 + pad, sy, stub_route, _fit(S, "black", stub_route, tx_w, 28, 14))
        sy += S.s(34)
        if passenger:
            S.text(x0 + pad, sy, passenger, _fit(S, "bold", passenger, tx_w, 18, 11))
            sy += S.s(24)
        seat_txt = "  ·  ".join(
            f"{str(c[0]).upper()} {c[1]}" for c in cells[-2:] if len(c) >= 2
        )
        if seat_txt:
            S.text(x0 + pad, sy, seat_txt, _fit(S, "mono", seat_txt, tx_w, 15, 10))
            sy += S.s(22)
        if stub_note:
            S.text(x0 + pad, sy, stub_note, _fit(S, "mono", stub_note, tx_w, 14, 10))
            sy += S.s(20)
        bottom = max(sy, qy + qh) + S.s(18)
    else:
        sy = stub_top
        S.spaced(x0 + pad, sy, "TEAR-OFF STUB", S.f("mono", 13), 2)
        S.text(x1 - pad, sy, stub_route, _fit(S, "bold", stub_route, inner_w * 0.48, 18, 12),
               anchor="ra")
        sy += S.s(26)
        bar_h = S.s(44)
        _draw_fallback_barcode(
            S, x0 + pad, sy, inner_w, bar_h,
            str(qr_data or f"{carrier}:{stub_route}:{flight}:{passenger}"),
        )
        sy += bar_h + S.s(8)
        foot_line = stub_note or (f"{flight}  ·  {passenger}".strip(" ·")) or stub_route
        S.text((x0 + x1) / 2, sy, foot_line,
               _fit(S, "mono", foot_line, inner_w, 15, 10), anchor="ma")
        bottom = sy + S.s(28)

    # Outer frame + punch-out edge notches
    d.rounded_rectangle([x0, top, x1, bottom], radius=rad, outline=0, width=S.s(4))
    nr = S.s(12)
    # Left notch
    d.ellipse([x0 - nr, perf_y - nr, x0 + nr, perf_y + nr], fill=255)
    d.arc([x0 - nr, perf_y - nr, x0 + nr, perf_y + nr], 270, 90, fill=0, width=S.s(4))
    d.rectangle([max(0, x0 - nr - 2), perf_y - nr - 2, x0 - 1, perf_y + nr + 2], fill=255)
    # Right notch
    d.ellipse([x1 - nr, perf_y - nr, x1 + nr, perf_y + nr], fill=255)
    d.arc([x1 - nr, perf_y - nr, x1 + nr, perf_y + nr], 90, 270, fill=0, width=S.s(4))
    d.rectangle([x1 + 1, perf_y - nr - 2, min(W - 1, x1 + nr + 2), perf_y + nr + 2], fill=255)

    S.y = bottom + S.s(4)


def w_heatmap(S, o, ctx):
    """GitHub-contribution-style 1-bit dithered tile grid with 5 patterns + legend."""
    d, W, M = S.d, S.W, S.M

    # Normalize input into row-major matrix grid[r][c]
    if o.get("rows") is not None:
        raw_rows = o["rows"]
        nrows = len(raw_rows)
        ncols = max((len(r) for r in raw_rows), default=0)
        grid = [
            [raw_rows[r][c] if c < len(raw_rows[r]) else 0 for c in range(ncols)]
            for r in range(nrows)
        ]
    elif o.get("weeks") is not None:
        weeks = o["weeks"]
        ncols = len(weeks)
        nrows = max((len(wk) for wk in weeks), default=0)
        grid = [
            [weeks[c][r] if r < len(weeks[c]) else 0 for c in range(ncols)]
            for r in range(nrows)
        ]
    else:
        grid, nrows, ncols = [], 0, 0

    if o.get("title"):
        ft = _fit(S, "mono", str(o["title"]).upper(), W - 2 * M, 18, 11)
        S.text(M, S.y, str(o["title"]).upper(), ft)
        S.y += S.s(28)
        S.rule(2, 10)

    if nrows == 0 or ncols == 0:
        S.text(M, S.y, "No activity data.", S.f("serifi", 20))
        S.y += S.s(28)
        return

    day_labels = o.get("day_labels")
    if day_labels is None:
        day_labels = ["M", "", "W", "", "F", "", ""] if nrows == 7 else []

    lbl_w = S.s(26) if any(day_labels) else 0
    gx0 = M + lbl_w
    avail_w = W - M - gx0
    gap = max(2, S.s(3))
    cell = max(4, min(S.s(30), int((avail_w - gap * (ncols - 1)) // ncols)))
    grid_w = ncols * cell + (ncols - 1) * gap
    # Right-align/center slightly within available area
    gx0 = int(M + lbl_w + max(0, (avail_w - grid_w) // 2))

    # Optional column labels (e.g. months)
    labels = o.get("labels") or []
    if labels:
        fl = S.f("mono", 14)
        nlab = len(labels)
        for i, lab in enumerate(labels):
            if not lab:
                continue
            lx = gx0 + (grid_w * i / nlab)
            S.text(lx, S.y, str(lab), fl, anchor="la")
        S.y += S.s(22)

    gy0 = int(S.y)
    S.ensure(gy0 + nrows * (cell + gap) + S.s(70))

    # Draw day labels and 5-level 1-bit tiles
    fd = S.f("mono", max(10, min(14, round(cell / S.k * 0.72))))
    for r in range(nrows):
        cy0 = gy0 + r * (cell + gap)
        cy1 = cy0 + cell - 1
        if r < len(day_labels) and day_labels[r]:
            S.text(gx0 - S.s(8), (cy0 + cy1) / 2, str(day_labels[r]),
                   fd, anchor="rm")
        for c in range(ncols):
            cx0 = gx0 + c * (cell + gap)
            cx1 = cx0 + cell - 1
            _draw_heatmap_cell(S, cx0, cy0, cx1, cy1, grid[r][c])

    S.y = gy0 + nrows * (cell + gap) + S.s(10)

    # Legend: LESS [0][1][2][3][4] MORE
    leg_cell = max(S.s(14), min(S.s(18), cell))
    leg_gap = max(2, S.s(4))
    fl_leg = S.f("mono", 13)
    more_w = fl_leg.getlength("MORE")
    less_w = fl_leg.getlength("LESS")
    tiles_w = 5 * leg_cell + 4 * leg_gap
    total_leg_w = less_w + S.s(8) + tiles_w + S.s(8) + more_w
    lx = int(W - M - total_leg_w)
    ly = int(S.y)
    S.text(lx, ly + leg_cell / 2, "LESS", fl_leg, anchor="lm")
    tx = int(lx + less_w + S.s(8))
    for lvl in range(5):
        _draw_heatmap_cell(S, tx, ly, tx + leg_cell - 1, ly + leg_cell - 1, lvl)
        tx += leg_cell + leg_gap
    S.text(tx + S.s(4), ly + leg_cell / 2, "MORE", fl_leg, anchor="lm")
    S.y = ly + leg_cell + S.s(12)

    if o.get("footer"):
        S.para(str(o["footer"]), S.f("serifi", 20), lead=1.25)


def w_recipe(S, o, ctx):
    """Kitchen tear-off recipe card with checkboxes and optional step timers.

    Supports both:
      - {title, meta, ingredients, steps: [str | {text, timer} | [text, timer]], note}
      - legacy {title, serves, time, ingredients, method, note}
    """
    d, W, M = S.d, S.W, S.M
    S.rule(6, 3)
    S.rule(2, 10)

    title = str(o.get("title", "RECIPE"))
    ft_size = 44
    words = title.split() or [title]
    while ft_size > 20 and max(S.f("display", ft_size).getlength(wd) for wd in words) > W - 2 * M:
        ft_size -= 2
    ft = S.f("display", ft_size)
    for line in S.wrap(title, ft, W - 2 * M):
        S.text(M, S.y - ft.size * 0.16, line, ft)
        S.y += round(ft.size * 1.08)

    meta = o.get("meta")
    if not meta:
        parts = []
        if o.get("serves"):
            parts.append(f"SERVES {o['serves']}")
        if o.get("time"):
            parts.append(str(o["time"]).upper())
        meta = "  ·  ".join(parts)
    if meta:
        S.y += S.s(6)
        meta_u = str(meta).upper()
        fm_meta = _fit(S, "mono", meta_u, W - 2 * M - S.s(16), 17, 11)
        bar_h = S.s(30)
        d.rectangle([M, S.y, W - M, S.y + bar_h], fill=0)
        S.text((W) / 2, S.y + bar_h / 2 - S.s(1), meta_u, fm_meta, fill=255, anchor="mm")
        S.y += bar_h + S.s(12)
    else:
        S.rule(2, 12)

    # Ingredients section (checkboxed list)
    ing = o.get("ingredients") or []
    if ing:
        S.spaced(M, S.y, "INGREDIENTS", S.f("mono", 16), 4)
        S.y += S.s(26)
        fi = S.f("sans", 21)
        lh_i = round(fi.size * 1.24)
        bs = S.s(16)
        two_col = W >= 480 and len(ing) >= 4
        if two_col:
            gut = S.s(16)
            colw = (W - 2 * M - gut) / 2
            for i in range(0, len(ing), 2):
                rows = 1
                for k, item in enumerate(ing[i:i + 2]):
                    x = M + k * (colw + gut)
                    _draw_checkbox(S, x, S.y + S.s(5), bs, checked=False)
                    lines = S.wrap(str(item), fi, max(S.s(50), colw - bs - S.s(12)))
                    rows = max(rows, len(lines))
                    for j, ln in enumerate(lines):
                        S.text(x + bs + S.s(10), S.y + j * lh_i, ln, fi)
                S.y += rows * lh_i + S.s(8)
        else:
            tx = M + bs + S.s(12)
            for item in ing:
                _draw_checkbox(S, M, S.y + S.s(5), bs, checked=False)
                for ln in S.wrap(str(item), fi, W - M - tx):
                    S.text(tx, S.y, ln, fi)
                    S.y += lh_i
                S.y += S.s(6)
        S.y += S.s(6)
        S.rule(2, 14)

    # Numbered steps with optional tactile [ ] timer boxes
    steps = o.get("steps")
    if steps is None:
        steps = o.get("method") or []
    if steps:
        S.spaced(M, S.y, "METHOD", S.f("mono", 16), 4)
        S.y += S.s(28)
        fm = S.f("serif", 22)
        lh_m = round(fm.size * 1.28)
        r = S.s(16)
        tx = M + 2 * r + S.s(14)
        tw = W - M - tx
        for idx, raw_step in enumerate(steps, 1):
            timer = None
            if isinstance(raw_step, dict):
                step_txt = str(raw_step.get("text", ""))
                timer = raw_step.get("timer")
            elif isinstance(raw_step, (list, tuple)) and len(raw_step) >= 2:
                step_txt, timer = str(raw_step[0]), raw_step[1]
            else:
                step_txt = str(raw_step)

            d.ellipse([M, S.y + S.s(1), M + 2 * r, S.y + S.s(1) + 2 * r], fill=0)
            S.text(M + r, S.y + r, str(idx), S.f("bold", 19), fill=255, anchor="mm")
            y0 = S.y
            for ln in S.wrap(step_txt, fm, max(S.s(60), tw)):
                S.text(tx, S.y, ln, fm)
                S.y += lh_m
            S.y = max(S.y, y0 + 2 * r + S.s(4))

            if timer:
                S.y += S.s(4)
                t_label = str(timer).strip()
                ftim = S.f("mono", 16)
                t_bs = S.s(15)
                pill_h = S.s(28)
                pill_w = min(tw, t_bs + S.s(26) + ftim.getlength(t_label))
                d.rounded_rectangle([tx, S.y, tx + pill_w, S.y + pill_h],
                                    radius=S.s(6), outline=0, width=S.s(2))
                _draw_checkbox(S, tx + S.s(8), S.y + (pill_h - t_bs) // 2, t_bs)
                S.text(tx + S.s(16) + t_bs, S.y + pill_h / 2 - S.s(1),
                       t_label, ftim, anchor="lm")
                S.y += pill_h + S.s(4)

            S.y += S.s(12)

    if o.get("note"):
        S.y += S.s(2)
        S.para(str(o["note"]), S.f("serifi", 20), lead=1.28)
    S.y += S.s(4)
    S.rule(2, 0)


def w_git_receipt(S, o, ctx):
    """Physical commit/PR receipt with proportional +/- diffstat bars & checks."""
    d, W, M = S.d, S.W, S.M
    inner_w = W - 2 * M

    # Top inverted receipt banner
    hdr_h = S.s(44)
    d.rectangle([M, S.y, W - M, S.y + hdr_h], fill=0)
    kicker = "PR RECEIPT" if o.get("pr") else "GIT RECEIPT"
    sha = str(o.get("sha", ""))[:10]
    S.spaced(M + S.s(14), S.y + S.s(11), kicker, S.f("mono", 17), 3, fill=255)
    if sha:
        S.text(W - M - S.s(14), S.y + hdr_h / 2, sha, S.f("mono", 18),
               fill=255, anchor="rm")
    S.y += hdr_h + S.s(14)

    # Repo + branch pill
    repo = str(o.get("repo", ""))
    branch = str(o.get("branch", ""))
    if repo or branch:
        bw = 0
        if branch:
            fb = _fit(S, "mono", branch, inner_w * 0.44, 16, 10)
            bh = S.s(26)
            bw = int(fb.getlength(branch)) + S.s(16)
            d.rounded_rectangle([W - M - bw, S.y, W - M, S.y + bh],
                                radius=S.s(6), outline=0, width=S.s(2))
            S.text(W - M - bw / 2, S.y + bh / 2 - S.s(1), branch, fb, anchor="mm")
        if repo:
            fr = _fit(S, "bold", repo, max(S.s(60), inner_w - bw - S.s(10)), 22, 12)
            S.text(M, S.y + S.s(1), repo, fr)
        S.y += S.s(36)

    # Commit / PR title
    title = str(o.get("title", "Commit"))
    ft_size = 28
    words = title.split() or [title]
    while ft_size > 16 and max(S.f("black", ft_size).getlength(wd) for wd in words) > inner_w:
        ft_size -= 2
    ft = S.f("black", ft_size)
    for ln in S.wrap(title, ft, inner_w):
        S.text(M, S.y, ln, ft)
        S.y += round(ft.size * 1.22)

    # Author & timestamp
    author = str(o.get("author", ""))
    when = str(o.get("when", ""))
    if author or when:
        S.y += S.s(6)
        fa = _fit(S, "mono", author, inner_w * 0.55, 16, 11)
        fw = _fit(S, "mono", when, inner_w * 0.44, 16, 11)
        if author:
            S.text(M, S.y, author, fa)
        if when:
            S.text(W - M, S.y, when, fw, anchor="ra")
        S.y += S.s(26)

    S.y += S.s(6)
    _dashed_rule(S, M, W - M, S.y, dash=8, gap=6, weight=2)
    S.y += S.s(14)

    # Files + proportional +/- diffstat bars
    files = o.get("files") or []
    if files:
        S.spaced(M, S.y, "DIFFSTAT", S.f("mono", 15), 4)
        S.y += S.s(24)
        fp = S.f("mono", 16)
        max_delta = max((max(0, int(a)) + max(0, int(dl)) for _, a, dl in files), default=1)
        max_delta = max(1, max_delta)
        bar_max_w = inner_w * 0.58
        bar_h = S.s(12)

        for entry in files:
            fpath = str(entry[0])
            adds = max(0, int(entry[1])) if len(entry) > 1 else 0
            dels = max(0, int(entry[2])) if len(entry) > 2 else 0
            delta_txt = f"+{adds} -{dels}"
            dw = fp.getlength(delta_txt) + S.s(12)
            shown = _truncate_path(fpath, fp, max(S.s(80), inner_w - dw))
            S.text(M, S.y, shown, fp)
            S.text(W - M, S.y, delta_txt, fp, anchor="ra")
            S.y += S.s(26)

            # Proportional bar: solid black for '+', crisp hatch for '-'
            total = adds + dels
            if total > 0:
                total_w = max(S.s(6), bar_max_w * (total / max_delta))
                add_w = total_w * (adds / total)
                del_w = total_w - add_w
                bx0 = M
                by0 = int(S.y)
                by1 = by0 + bar_h
                if adds > 0 and add_w >= 1:
                    d.rectangle([bx0, by0, bx0 + add_w, by1], fill=0)
                if dels > 0 and del_w >= 1:
                    dx0 = bx0 + add_w + (S.s(2) if adds > 0 else 0)
                    dx1 = dx0 + max(S.s(4), del_w)
                    S.hatch([dx0, by0, dx1, by1], gap=4, weight=1)
                    d.rectangle([dx0, by0, dx1, by1], outline=0, width=1)
                S.y += bar_h + S.s(10)
            else:
                S.y += S.s(6)

    # Summary stats row
    stats = o.get("stats")
    if stats is None and files:
        stats = [
            len(files),
            sum(max(0, int(e[1])) for e in files if len(e) > 1),
            sum(max(0, int(e[2])) for e in files if len(e) > 2),
        ]
    if stats:
        nf = int(stats[0]) if len(stats) > 0 else 0
        na = int(stats[1]) if len(stats) > 1 else 0
        nd = int(stats[2]) if len(stats) > 2 else 0
        _dashed_rule(S, M, W - M, S.y, dash=8, gap=6, weight=2)
        S.y += S.s(12)
        summary = f"{nf} {'FILE' if nf == 1 else 'FILES'}   +{na}   -{nd}"
        S.text(W / 2, S.y, summary, _fit(S, "black", summary, inner_w, 22, 13), anchor="ma")
        S.y += S.s(34)

    # Optional CI checks
    checks = o.get("checks") or []
    if checks:
        _dashed_rule(S, M, W - M, S.y, dash=8, gap=6, weight=2)
        S.y += S.s(14)
        S.spaced(M, S.y, "CHECKS", S.f("mono", 15), 4)
        S.y += S.s(24)
        fc = S.f("mono", 17)
        bs = S.s(20)
        for name, ok in checks:
            bx0, by0 = M, S.y + S.s(1)
            if ok:
                d.rectangle([bx0, by0, bx0 + bs, by0 + bs], fill=0)
                pad_v = max(2, round(bs * 0.22))
                d.line(
                    [bx0 + pad_v, by0 + bs * 0.54,
                     bx0 + bs * 0.44, by0 + bs - pad_v],
                    fill=255, width=max(2, S.s(3)),
                )
                d.line(
                    [bx0 + bs * 0.44, by0 + bs - pad_v,
                     bx0 + bs - pad_v, by0 + pad_v],
                    fill=255, width=max(2, S.s(3)),
                )
                status_word = "PASS"
            else:
                d.rectangle([bx0, by0, bx0 + bs, by0 + bs], outline=0, width=S.s(2))
                d.line([bx0 + S.s(4), by0 + S.s(4), bx0 + bs - S.s(4), by0 + bs - S.s(4)],
                       fill=0, width=S.s(2))
                d.line([bx0 + bs - S.s(4), by0 + S.s(4), bx0 + S.s(4), by0 + bs - S.s(4)],
                       fill=0, width=S.s(2))
                status_word = "FAIL"
            S.text(bx0 + bs + S.s(10), S.y, str(name),
                   _fit(S, "mono", str(name), inner_w - bs - S.s(80), 17, 11))
            S.text(W - M, S.y, status_word, fc, anchor="ra")
            S.y += S.s(30)

    # Optional QR URL footer
    url = o.get("url")
    if url:
        S.y += S.s(8)
        qr_im = _render_qr_image(str(url), S.s(150))
        if qr_im is not None:
            qw, qh = qr_im.size
            S.ensure(S.y + qh + S.s(40))
            S.img.paste(qr_im, (int((W - qw) / 2), int(S.y)))
            S.y += qh + S.s(8)
        else:
            bh = S.s(42)
            _draw_fallback_barcode(S, M + S.s(24), S.y, inner_w - S.s(48), bh, str(url))
            S.y += bh + S.s(8)
        short_url = str(url).replace("https://", "").replace("http://", "")
        S.text(W / 2, S.y, _truncate_path(short_url, S.f("mono", 14), inner_w),
               S.f("mono", 14), anchor="ma")
        S.y += S.s(22)

    S.y += S.s(4)
    _dashed_rule(S, M, W - M, S.y, dash=8, gap=6, weight=2)
    S.y += S.s(6)


# ───────────────────── 3 zero-numpy generative art styles ──────────────────


def art_truchet(S, W, M, rnd):
    """Multi-scale Carlson Truchet quarter-circle arcs forming seamless mazes."""
    avail = W - 2 * M
    cols = 6
    # Tile size L divisible by 6 ensures exact pixel alignment across depths 0 & 1.
    L = max(24, (avail // cols) // 6 * 6)
    size = cols * L
    tile_img = Image.new("L", (size, size), 255)
    td = ImageDraw.Draw(tile_img)

    def draw_tile(x0, y0, span, fg, bg, draw_corners, orient):
        # Fill background
        td.rectangle([x0, y0, x0 + span - 1, y0 + span - 1], fill=bg)
        r_mid = span / 2.0
        w_arc = max(2, round(span / 3.0))
        r_out = r_mid + w_arc / 2.0
        r_in = max(0.0, r_mid - w_arc / 2.0)

        # Draw quarter-circle bands via filled pieslices (crisp, gap-free at any scale)
        corners = (
            [(x0, y0, 0, 90), (x0 + span, y0 + span, 180, 270)]
            if orient == 0
            else [(x0 + span, y0, 90, 180), (x0, y0 + span, 270, 360)]
        )
        for cx, cy, a0, a1 in corners:
            td.pieslice([cx - r_out, cy - r_out, cx + r_out, cy + r_out],
                        a0, a1, fill=fg)
            if r_in > 0.5:
                td.pieslice([cx - r_in, cy - r_in, cx + r_in, cy + r_in],
                            a0, a1, fill=bg)

        if draw_corners:
            # Wing quarter-discs of radius span/6 match depth-1 inverted children
            rc = span / 6.0
            for cx, cy, a0, a1 in (
                (x0, y0, 0, 90),
                (x0 + span, y0, 90, 180),
                (x0 + span, y0 + span, 180, 270),
                (x0, y0 + span, 270, 360),
            ):
                td.pieslice([cx - rc, cy - rc, cx + rc, cy + rc], a0, a1, fill=fg)

    for r in range(cols):
        for c in range(cols):
            x0, y0 = c * L, r * L
            if rnd.random() < 0.36:
                half = L // 2
                for sr in range(2):
                    for sc in range(2):
                        draw_tile(
                            x0 + sc * half,
                            y0 + sr * half,
                            half,
                            fg=255,
                            bg=0,
                            draw_corners=False,
                            orient=rnd.randrange(2),
                        )
            else:
                draw_tile(
                    x0,
                    y0,
                    L,
                    fg=0,
                    bg=255,
                    draw_corners=True,
                    orient=rnd.randrange(2),
                )

    px = int((W - size) // 2)
    py = int(S.y)
    S.ensure(py + size + S.s(20))
    S.img.paste(tile_img, (px, py))
    S.d.rectangle([px, py, px + size - 1, py + size - 1], outline=0, width=S.s(3))
    S.y = py + size + S.s(6)


def art_fern(S, W, M, rnd):
    """Barnsley IFS botanical fern rendered crisp at 203 dpi (pure Python)."""
    w_box = W - 2 * M
    h_box = int(w_box * 1.24)
    plate = Image.new("L", (w_box, h_box), 255)
    pix = plate.load()

    # Slight organic seed-driven variation in leaflet curl & sway
    curl = rnd.uniform(-0.016, 0.016)
    sway = rnd.uniform(-0.012, 0.012)
    flip = -1.0 if rnd.random() < 0.35 else 1.0

    n_pts = 44000
    xs = [0.0] * n_pts
    ys = [0.0] * n_pts
    x, y = 0.0, 0.0
    rand = rnd.random
    for i in range(n_pts):
        r = rand()
        if r < 0.01:
            nx, ny = 0.0, 0.16 * y
        elif r < 0.86:
            nx = (0.85 + sway) * x + (0.04 + curl) * y
            ny = (-0.04 - curl) * x + 0.85 * y + 1.60
        elif r < 0.93:
            nx = 0.20 * x - 0.26 * y
            ny = 0.23 * x + 0.22 * y + 1.60
        else:
            nx = -0.15 * x + 0.28 * y
            ny = 0.26 * x + 0.24 * y + 0.44
        x, y = nx, ny
        xs[i] = x * flip
        ys[i] = y

    # Discard initial 20 transient points for bounding box
    xmin = min(xs[20:])
    xmax = max(xs[20:])
    ymin = min(ys[20:])
    ymax = max(ys[20:])
    pad = max(12, S.s(22))
    span_x = max(1e-6, xmax - xmin)
    span_y = max(1e-6, ymax - ymin)
    scale = min((w_box - 2 * pad) / span_x, (h_box - 2 * pad) / span_y)
    ox = (w_box - span_x * scale) * 0.5 - xmin * scale
    oy = h_box - pad + ymin * scale

    for i in range(20, n_pts):
        px_i = int(ox + xs[i] * scale)
        py_i = int(oy - ys[i] * scale)
        if 0 <= px_i < w_box and 0 <= py_i < h_box:
            pix[px_i, py_i] = 0

    # Crisp double botanical specimen border
    pd = ImageDraw.Draw(plate)
    pd.rectangle([0, 0, w_box - 1, h_box - 1], outline=0, width=S.s(3))
    ins = S.s(8)
    pd.rectangle([ins, ins, w_box - 1 - ins, h_box - 1 - ins], outline=0, width=1)

    py = int(S.y)
    S.ensure(py + h_box + S.s(20))
    S.img.paste(plate, (M, py))
    S.y = py + h_box + S.s(6)


def art_life(S, W, M, rnd):
    """Conway's Game of Life space-time evolution strip + Rule 110 CA frieze."""
    d = S.d
    avail = W - 2 * M

    # 1. Top 1D Elementary CA (Rule 30 / Rule 110) space-time frieze
    rule_num = rnd.choice([30, 110])
    ca_cell = max(2, S.s(3))
    ca_cols = max(16, avail // ca_cell)
    ca_rows = 24
    ca_w = ca_cols * ca_cell
    ca_h = ca_rows * ca_cell
    ca_x0 = int((W - ca_w) // 2)
    ca_y0 = int(S.y)
    S.ensure(ca_y0 + ca_h + S.s(40))

    row = [0] * ca_cols
    row[ca_cols // 2] = 1
    for _ in range(max(2, ca_cols // 18)):
        row[rnd.randrange(ca_cols)] = 1

    for r in range(ca_rows):
        yy = ca_y0 + r * ca_cell
        for c, val in enumerate(row):
            if val:
                xx = ca_x0 + c * ca_cell
                d.rectangle([xx, yy, xx + ca_cell - 1, yy + ca_cell - 1], fill=0)
        nxt = [0] * ca_cols
        for c in range(ca_cols):
            pat = (row[(c - 1) % ca_cols] << 2) | (row[c] << 1) | row[(c + 1) % ca_cols]
            nxt[c] = (rule_num >> pat) & 1
        row = nxt
    d.rectangle([ca_x0, ca_y0, ca_x0 + ca_w - 1, ca_y0 + ca_h - 1],
                outline=0, width=S.s(2))
    S.y = ca_y0 + ca_h + S.s(14)

    # 2. 2x2 Conway's Game of Life evolution panels (GEN 00, 12, 32, 60)
    grid_n = 26
    board = [[0] * grid_n for _ in range(grid_n)]
    # Seed symmetric central soup + R-pentomino core so every seed stays lively
    mid = grid_n // 2
    for dr, dc in ((0, 0), (0, 1), (-1, 0), (1, 0), (1, -1)):
        board[mid + dr][mid + dc] = 1
    for r in range(3, grid_n - 3):
        for c in range(3, grid_n // 2):
            if rnd.random() < 0.28:
                board[r][c] = 1
                board[r][grid_n - 1 - c] = 1

    def step_life(cur):
        nxt = [[0] * grid_n for _ in range(grid_n)]
        for r in range(grid_n):
            rm = (r - 1) % grid_n
            rp = (r + 1) % grid_n
            row_m, row_0, row_p = cur[rm], cur[r], cur[rp]
            for c in range(grid_n):
                cm = (c - 1) % grid_n
                cp = (c + 1) % grid_n
                nb = (
                    row_m[cm] + row_m[c] + row_m[cp]
                    + row_0[cm] + row_0[cp]
                    + row_p[cm] + row_p[c] + row_p[cp]
                )
                if row_0[c]:
                    nxt[r][c] = 1 if (nb == 2 or nb == 3) else 0
                else:
                    nxt[r][c] = 1 if nb == 3 else 0
        return nxt

    target_gens = (0, 12, 32, 60)
    snapshots = []
    prev = [[0] * grid_n for _ in range(grid_n)]
    cur = board
    for g in range(target_gens[-1] + 1):
        if g in target_gens:
            snapshots.append((g, [r[:] for r in cur], [r[:] for r in prev]))
        prev = cur
        cur = step_life(cur)

    gut = S.s(14)
    panel_w = int((avail - gut) // 2)
    cell_px = max(3, (panel_w - S.s(8)) // grid_n)
    box_px = cell_px * grid_n + S.s(6)
    x_left = int((W - (2 * box_px + gut)) // 2)
    lbl_h = S.s(22)
    f_gen = S.f("mono", 14)

    for idx, (gen, snap, ghost) in enumerate(snapshots):
        pr, pc = divmod(idx, 2)
        px0 = x_left + pc * (box_px + gut)
        py0 = int(S.y) + pr * (box_px + lbl_h + S.s(14))
        S.ensure(py0 + lbl_h + box_px + S.s(20))

        S.text(px0, py0, f"GEN {gen:02d}", f_gen)
        alive_cnt = sum(sum(r) for r in snap)
        S.text(px0 + box_px, py0, f"{alive_cnt}", f_gen, anchor="ra")

        by0 = py0 + lbl_h
        d.rectangle([px0, by0, px0 + box_px - 1, by0 + box_px - 1],
                    outline=0, width=S.s(2))
        ox = px0 + S.s(3)
        oy = by0 + S.s(3)
        pad_c = 1 if cell_px >= 5 else 0
        for r in range(grid_n):
            for c in range(grid_n):
                cx0 = ox + c * cell_px
                cy0 = oy + r * cell_px
                if snap[r][c]:
                    d.rectangle(
                        [cx0 + pad_c, cy0 + pad_c,
                         cx0 + cell_px - 1 - pad_c, cy0 + cell_px - 1 - pad_c],
                        fill=0,
                    )
                elif ghost[r][c] and cell_px >= 4:
                    # Subtle space-time trail dot for recently alive cells
                    mx = cx0 + cell_px // 2
                    my = cy0 + cell_px // 2
                    d.rectangle([mx, my, mx + 1, my + 1], fill=0)

    S.y = int(S.y) + 2 * (box_px + lbl_h + S.s(14)) - S.s(8)


def _draw_attractor_frame(S, W, M, rnd, style: str, dither_method: str):
    import dither as _dither
    import sky_chart as _sky

    pad = S.s(8)
    fw = max(64, int(W - 2 * M - 2 * pad))
    fh = max(64, int(fw * 0.92))
    seed = rnd.randrange(1, 100000)
    gray = _sky.render_attractor_grayscale(fw, fh, style=style, seed=seed)
    bw = _dither.dither_image(gray, method=dither_method, contrast=1.0).convert("L")

    top = int(S.y)
    box_h = fh + 2 * pad
    S.ensure(top + box_h + S.s(40))
    d = S.d
    d.rectangle([M, top, W - M, top + box_h], outline=0, width=max(2, S.s(2)))
    d.rectangle(
        [M + S.s(4), top + S.s(4), W - M - S.s(4), top + box_h - S.s(4)],
        outline=0,
        width=1,
    )
    S.img.paste(bw, (int(M + pad), int(top + pad)))
    S.y = top + box_h + S.s(12)


def art_clifford(S, W, M, rnd):
    """Density-mapped Clifford strange attractor dithered with serpentine Atkinson."""
    _draw_attractor_frame(S, W, M, rnd, "clifford", "atkinson")


def art_dejong(S, W, M, rnd):
    """Density-mapped Peter de Jong attractor dithered with 64x64 blue-noise."""
    _draw_attractor_frame(S, W, M, rnd, "dejong", "bluenoise")


def w_star_chart(S, o, ctx):
    """Live circular night-sky planisphere for lat/lon and date/time."""
    import datetime as _dt
    import briefing as _briefing
    import sky_chart as _sky

    cfg = getattr(_briefing, "CONFIG", {})
    lat = float(o["lat"]) if o.get("lat") is not None else float(cfg.get("lat", -33.87))
    lon = float(o["lon"]) if o.get("lon") is not None else float(cfg.get("lon", 151.21))
    place = str(o.get("place") or cfg.get("place") or "").strip()
    when = None
    if o.get("when"):
        try:
            when = _dt.datetime.fromisoformat(str(o["when"]).replace("Z", "+00:00"))
        except ValueError:
            when = None
    chart = _sky.render_star_chart(
        S.W, lat=lat, lon=lon, place=place, when=when,
        dark_sky=bool(o.get("dark_sky", False)),
    ).convert("L")
    top = int(S.y)
    S.ensure(top + chart.size[1] + S.s(20))
    S.img.paste(chart, (0, top))
    S.y = top + chart.size[1] + S.s(12)


def w_sundial(S, o, ctx):
    """Latitude-calibrated foldable horizontal paper sundial + cut-out gnomon."""
    import briefing as _briefing
    import sky_chart as _sky

    cfg = getattr(_briefing, "CONFIG", {})
    lat = float(o["lat"]) if o.get("lat") is not None else float(cfg.get("lat", -33.87))
    place = str(o.get("place") or cfg.get("place") or "").strip()
    dial = _sky.render_sundial(S.W, lat=lat, place=place).convert("L")
    top = int(S.y)
    S.ensure(top + dial.size[1] + S.s(20))
    S.img.paste(dial, (0, top))
    S.y = top + dial.size[1] + S.s(12)


# ───────────────────────────── registry & exports ──────────────────────────

EXTRA_WIDGET_SPECS = {
    "kanban_card": {
        "fn": w_kanban_card,
        "group": "day",
        "doc": "Cut-ready physical task card with inverted header strip, wrapped "
               "title, optional sub-checklist, tags, and dashed DONE footer.",
        "example": {
            "id": "TASK-42",
            "priority": "HIGH",
            "title": "Ship Atkinson dithering & Markdown strip engine",
            "subtitle": "Keep pure Python + Pillow fast (<250 ms)",
            "checklist": [[True, "Atkinson & Bayer dithering"],
                          [False, "Wire CLI entrypoint"]],
            "tags": ["engine", "v2", "craft"],
            "owner": "BEN",
            "due": "FRI",
        },
    },
    "boarding_pass": {
        "fn": w_boarding_pass,
        "group": "day",
        "doc": "Airline/train/event boarding pass with giant FROM > TO header, "
               "4-column metadata grid, perforated tear-off stub, and optional QR.",
        "example": {
            "carrier": "TEAROFF EXPRESS",
            "kind": "BOARDING PASS",
            "from_code": "SYD",
            "from_city": "Sydney",
            "to_code": "MEL",
            "to_city": "Melbourne",
            "passenger": "SAM RIVERA",
            "flight": "QF 421",
            "cells": [["DATE", "14 MAR"], ["BOARD", "07:25"],
                      ["GATE", "G12"], ["SEAT", "14A"]],
            "stub_note": "GROUP 2  ·  WINDOW",
            "qr": "BP:QF421/SYD-MEL/14A/RIVERA",
        },
    },
    "heatmap": {
        "fn": w_heatmap,
        "group": "data",
        "doc": "GitHub-style 1-bit contribution tile grid with 5 distinct thermal "
               "patterns (0..4) and legend. Accepts 'weeks' or 'rows'.",
        "example": {
            "title": "COMMITS  ·  LAST 12 WEEKS",
            "weeks": [
                [0, 1, 2, 1, 3, 0, 0],
                [1, 2, 4, 2, 1, 1, 0],
                [0, 0, 1, 3, 2, 0, 1],
                [2, 3, 4, 4, 3, 2, 1],
                [1, 1, 2, 2, 1, 0, 0],
                [0, 2, 3, 4, 2, 1, 0],
                [1, 3, 3, 2, 4, 2, 1],
                [2, 2, 1, 3, 3, 1, 0],
                [0, 1, 2, 4, 4, 3, 1],
                [1, 2, 3, 2, 2, 1, 0],
                [2, 4, 4, 3, 2, 1, 1],
                [1, 3, 4, 4, 3, 2, 0],
            ],
            "labels": ["Sep", "Oct", "Nov"],
            "footer": "142 contributions  ·  19-day streak",
        },
    },
    "recipe": {
        "fn": w_recipe,
        "group": "home",
        "doc": "Kitchen tear-off recipe card with metadata strip, checkboxed "
               "ingredients, and numbered steps with optional [ ] timer boxes.",
        "example": {
            "title": "Crispy Chili Oil Noodles",
            "meta": "Prep 10m · Cook 12m · Serves 2",
            "ingredients": [
                "200g wheat noodles",
                "2 cloves garlic, minced",
                "1 tbsp chili flakes",
                "2 tbsp neutral oil",
                "1 tbsp soy sauce",
                "2 spring onions",
            ],
            "steps": [
                {"text": "Boil noodles in salted water until al dente.", "timer": "6 min"},
                {"text": "Heat oil until shimmering, pour over garlic and chili.", "timer": "2 min"},
                "Toss drained noodles with chili oil, soy sauce, and spring onions.",
            ],
            "note": "Top with a crispy fried egg.",
        },
    },
    "git_receipt": {
        "fn": w_git_receipt,
        "group": "data",
        "doc": "Physical commit/PR receipt with proportional +/- diffstat bars "
               "in solid/hatched ink, CI checks, and optional QR code.",
        "example": {
            "repo": "ben/tearoff",
            "branch": "main",
            "title": "feat: Atkinson dither & markdown strip engine",
            "sha": "a1b2c3d4",
            "author": "Ben",
            "when": "2026-11-29 14:03",
            "files": [
                ["skills/tearoff/scripts/dither.py", 142, 0],
                ["skills/tearoff/scripts/markdown_strip.py", 268, 12],
                ["skills/tearoff/scripts/widgets_extra.py", 410, 35],
            ],
            "stats": [3, 820, 47],
            "checks": [["pytest", True], ["ruff", True], ["smoke", True]],
            "url": "https://github.com/example/tearoff/commit/a1b2c3d4",
        },
    },
    "star_chart": {
        "fn": w_star_chart,
        "group": "make",
        "doc": "Live night-sky planisphere for your lat/lon and date/time: 213 real "
               "J2000 stars, 26 constellations, Milky Way, ecliptic, and moon phase.",
        "example": {
            "lat": -32.7,
            "lon": 151.45,
            "place": "LOCHINVAR",
            "when": "2026-11-29T21:00:00+11:00",
        },
    },
    "sundial": {
        "fn": w_sundial,
        "group": "make",
        "doc": "True latitude-calibrated foldable horizontal paper sundial with "
               "cut-out gnomon triangle angled to |lat| and fold instructions.",
        "example": {
            "lat": -32.7,
            "place": "LOCHINVAR",
        },
    },
}

EXTRA_ART_STYLES = {
    "truchet": art_truchet,
    "fern": art_fern,
    "life": art_life,
    "clifford": art_clifford,
    "dejong": art_dejong,
}


def register_extra(widget_deco, fit_fn=None):
    """Register all extra widgets using widgets.py's @widget decorator.

    Returns EXTRA_ART_STYLES so widgets.py can dispatch extra art styles cleanly.
    """
    global _fit
    if fit_fn is not None:
        _fit = fit_fn
    for name, spec in EXTRA_WIDGET_SPECS.items():
        widget_deco(name, spec["group"], spec["doc"], spec["example"])(spec["fn"])
    return EXTRA_ART_STYLES


def register_into(widgets_mod):
    """Standalone registration helper for tests or dynamic wiring into widgets.py."""
    fit_fn = getattr(widgets_mod, "_fit", None)
    register_extra(widgets_mod.widget, fit_fn=fit_fn)
    widgets_mod.EXTRA_ART_STYLES = EXTRA_ART_STYLES

    # Idempotently wrap w_art so render_spec supports EXTRA_ART_STYLES directly.
    art_entry = widgets_mod.WIDGETS.get("art")
    if art_entry and not getattr(art_entry["fn"], "_has_extra_art", False):
        orig_art = art_entry["fn"]

        def _art_with_extras(S, o, ctx):
            st = o.get("style", "phyllotaxis")
            if st in EXTRA_ART_STYLES:
                rnd = random.Random(o.get("seed"))
                EXTRA_ART_STYLES[st](S, S.W, S.M, rnd)
                if o.get("caption"):
                    S.spaced(S.W / 2, S.y + S.s(6), o["caption"],
                             S.f("mono", 15), 4, anchor="m")
                    S.y += S.s(30)
                return
            orig_art(S, o, ctx)

        _art_with_extras._has_extra_art = True
        art_entry["fn"] = _art_with_extras
    return EXTRA_ART_STYLES
