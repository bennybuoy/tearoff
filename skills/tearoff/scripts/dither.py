#!/usr/bin/env python3
"""1-bit thermal dithering engine for tearoff (pure Python + Pillow).

Provides:
  - atkinson_dither(img, contrast=1.15) -> Image ("1")
  - bayer_dither(img, contrast=1.15, size=4) -> Image ("1")
  - dither_image(img, method="atkinson", contrast=1.15) -> Image ("1")
"""
from PIL import Image, ImageChops, ImageEnhance

METHODS = ("atkinson", "bayer", "floyd", "threshold")


def _prepare_gray(img: Image.Image, contrast: float = 1.15) -> Image.Image:
    """Convert any Pillow image to 8-bit grayscale and apply contrast boost."""
    gray = img if img.mode == "L" else img.convert("L")
    if contrast is not None and abs(contrast - 1.0) > 1e-6:
        gray = ImageEnhance.Contrast(gray).enhance(contrast)
    return gray


def atkinson_dither(img: Image.Image, contrast: float = 1.15) -> Image.Image:
    """Bill Atkinson 1-bit error diffusion dithering (returns mode '1').

    Diffuses 1/8 of the quantization error to each of 6 neighbors:
      (x+1, y), (x+2, y), (x-1, y+1), (x, y+1), (x+1, y+1), (x, y+2)
    Discarding 2/8 of the error preserves crisp highlights and deep blacks on
    203 dpi thermal paper.
    """
    gray = _prepare_gray(img, contrast=contrast)
    w, h = gray.size
    if w == 0 or h == 0:
        return Image.new("1", (w, h), 255)

    src = gray.tobytes()
    out = bytearray(w * h)

    # Three rolling float row buffers with 1 left guard and 2 right guards
    # so the inner loop needs zero boundary checks.
    stride = w + 3
    zeros = [0.0] * stride
    row0 = zeros[:]
    row1 = zeros[:]
    row2 = zeros[:]

    # Pre-seed row0 and row1 from the first two image rows.
    row0[1 : w + 1] = src[0:w]
    if h > 1:
        row1[1 : w + 1] = src[w : 2 * w]

    for y in range(h):
        # Load y + 2 into row2 (or keep zeros past bottom edge).
        y2 = y + 2
        if y2 < h:
            off2 = y2 * w
            row2[0] = 0.0
            row2[1 : w + 1] = src[off2 : off2 + w]
            row2[w + 1] = 0.0
            row2[w + 2] = 0.0
        else:
            row2 = [0.0] * stride

        out_off = y * w - 1
        r0 = row0
        r1 = row1
        r2 = row2
        for x in range(1, w + 1):
            old = r0[x]
            if old >= 128.0:
                out[out_off + x] = 255
                err = (old - 255.0) * 0.125
            else:
                err = old * 0.125
            r0[x + 1] += err
            r0[x + 2] += err
            r1[x - 1] += err
            r1[x] += err
            r1[x + 1] += err
            r2[x] += err

        # Roll buffers down by one scanline.
        row0, row1, row2 = row1, row2, row0

    return Image.frombytes("L", (w, h), bytes(out)).convert(
        "1", dither=Image.Dither.NONE
    )


def _bayer_matrix(size: int) -> list[list[int]]:
    """Generate a size x size Bayer ordered dithering matrix (size in 2, 4, 8)."""
    if size not in (2, 4, 8):
        raise ValueError(f"Bayer matrix size must be 2, 4, or 8, got {size!r}")
    mat = [[0, 2], [3, 1]]
    n = 2
    while n < size:
        nxt = [[0] * (n * 2) for _ in range(n * 2)]
        for r in range(n):
            for c in range(n):
                v = 4 * mat[r][c]
                nxt[r][c] = v
                nxt[r][c + n] = v + 2
                nxt[r + n][c] = v + 3
                nxt[r + n][c + n] = v + 1
        mat = nxt
        n *= 2
    return mat


_BAYER_TILE_CACHE: dict[int, Image.Image] = {}


def _bayer_tile(size: int) -> Image.Image:
    """Return a cached size x size 'L' threshold tile in [1..253]."""
    tile = _BAYER_TILE_CACHE.get(size)
    if tile is None:
        mat = _bayer_matrix(size)
        scale = 255.0 / (size * size)
        vals = bytes(int((mat[r][c] + 0.5) * scale)
                     for r in range(size) for c in range(size))
        tile = Image.frombytes("L", (size, size), vals)
        _BAYER_TILE_CACHE[size] = tile
    return tile


def bayer_dither(
    img: Image.Image, contrast: float = 1.15, size: int = 4
) -> Image.Image:
    """Crisp ordered Bayer halftone matrix dithering (4x4 or 8x8, mode '1')."""
    tile = _bayer_tile(size)
    gray = _prepare_gray(img, contrast=contrast)
    w, h = gray.size
    if w == 0 or h == 0:
        return Image.new("1", (w, h), 255)

    # Exponentially double the tile until it covers (w, h), then crop.
    cur = tile
    while cur.size[0] < w:
        tw, th = cur.size
        doubled = Image.new("L", (tw * 2, th))
        doubled.paste(cur, (0, 0))
        doubled.paste(cur, (tw, 0))
        cur = doubled
    cur = cur.crop((0, 0, w, cur.size[1]))
    while cur.size[1] < h:
        tw, th = cur.size
        doubled = Image.new("L", (tw, th * 2))
        doubled.paste(cur, (0, 0))
        doubled.paste(cur, (0, th))
        cur = doubled
    thresh = cur.crop((0, 0, w, h))

    # gray > thresh iff subtract(gray, thresh) > 0.
    # Because thresh is strictly in [1..253], 0 -> black and 255 -> white.
    diff = ImageChops.subtract(gray, thresh)
    return diff.point(lambda v: 255 if v > 0 else 0, mode="1")


def dither_image(
    img: Image.Image, method: str = "atkinson", contrast: float = 1.15
) -> Image.Image:
    """Dither an image to 1-bit ('1') using atkinson, bayer, floyd, or threshold."""
    m = (method or "atkinson").strip().lower()
    if m == "atkinson":
        return atkinson_dither(img, contrast=contrast)
    if m in ("bayer", "bayer4"):
        return bayer_dither(img, contrast=contrast, size=4)
    if m == "bayer8":
        return bayer_dither(img, contrast=contrast, size=8)
    if m in ("floyd", "floyd-steinberg", "fs"):
        gray = _prepare_gray(img, contrast=contrast)
        return gray.convert("1", dither=Image.Dither.FLOYDSTEINBERG)
    if m == "threshold":
        gray = _prepare_gray(img, contrast=contrast)
        return gray.point(lambda p: 255 if p >= 128 else 0, mode="1")
    raise ValueError(
        f"Unknown dither method {method!r}; expected one of {', '.join(METHODS)}"
    )
