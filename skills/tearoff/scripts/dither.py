#!/usr/bin/env python3
"""Darkroom-grade 1-bit thermal printmaking & dithering engine (pure Python + Pillow).

Provides:
  - thermal_prepare(img, *, gamma=1.42, clahe=True, sharpen=True, contrast=1.0) -> Image ("L")
  - atkinson_dither(img, contrast=1.15, *, thermal_grade=False) -> Image ("1")
  - bluenoise_dither(img, contrast=1.15, *, thermal_grade=False) -> Image ("1")
  - engraving_dither(img, contrast=1.15, *, pitch=6, thermal_grade=False) -> Image ("1")
  - halftone_dither(img, contrast=1.15, *, spacing=7.0, angle=45.0, thermal_grade=False) -> Image ("1")
  - bayer_dither(img, contrast=1.15, size=4, *, thermal_grade=False) -> Image ("1")
  - dither_image(img, method="atkinson", contrast=1.15, *, thermal_grade=False) -> Image ("1")
"""
import base64
import math

from PIL import Image, ImageChops, ImageEnhance, ImageFilter

METHODS = (
    "atkinson",
    "bluenoise",
    "engraving",
    "halftone",
    "bayer",
    "bayer8",
    "floyd",
    "threshold",
)

# ---------------------------------------------------------------------------
# Embedded 64x64 Ulichney Void-and-Cluster Blue-Noise Threshold Mask
# Generated with toroidal Gaussian sigma=1.5; exact uniform histogram
# (every value 0..255 appears exactly 16 times across 4096 entries) and
# isotropic high-frequency blue-noise spectrum.
# ---------------------------------------------------------------------------
_BLUENOISE_64_B64 = (
    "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"
)

_BAYER_TILE_CACHE: dict[int, Image.Image] = {}
_BLUENOISE_MASK_CACHE: Image.Image | None = None
_BLUENOISE_THRESH_CACHE: Image.Image | None = None
_HALFTONE_TILE_CACHE: dict[int, Image.Image] = {}
_ENGRAVING_HATCH_TILE_CACHE: Image.Image | None = None


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _prepare_gray(img: Image.Image, contrast: float = 1.15) -> Image.Image:
    """Convert any Pillow image to 8-bit grayscale and apply contrast boost."""
    gray = img if img.mode == "L" else img.convert("L")
    if contrast is not None and abs(contrast - 1.0) > 1e-6:
        gray = ImageEnhance.Contrast(gray).enhance(contrast)
    return gray


def _prepare_input(
    img: Image.Image, contrast: float = 1.15, thermal_grade: bool = False
) -> Image.Image:
    """Prepare 8-bit grayscale input, optionally applying darkroom thermal_prepare."""
    if thermal_grade:
        return thermal_prepare(img, contrast=contrast)
    return _prepare_gray(img, contrast=contrast)


def _tile_to_size(tile: Image.Image, w: int, h: int) -> Image.Image:
    """Tile a small 'L' screen image to cover (w, h) via exponential doubling."""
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
    return cur.crop((0, 0, w, h))


def _clahe_tile_lut(hist: list[int], n_pixels: int, clip_limit: float) -> list[int]:
    """Compute a 256-entry contrast-limited equalized LUT for one tile."""
    if n_pixels <= 0:
        return list(range(256))
    clip = clip_limit * (n_pixels / 256.0)
    bins = [float(c) for c in hist]

    # Clip bins exceeding clip_limit and redistribute excess uniformly (up to 3 passes).
    for _ in range(3):
        excess = 0.0
        for i in range(256):
            if bins[i] > clip:
                excess += bins[i] - clip
                bins[i] = clip
        if excess <= 1e-6:
            break
        add = excess / 256.0
        for i in range(256):
            bins[i] += add

    # Cumulative distribution normalized so 0 -> 0 and 255 -> 255.
    cdf = [0.0] * 256
    acc = 0.0
    for i in range(256):
        acc += bins[i]
        cdf[i] = acc

    cdf0 = cdf[0]
    denom = acc - cdf0
    if denom <= 1e-9:
        return list(range(256))
    scale = 255.0 / denom
    lut = [0] * 256
    for i in range(256):
        v = int(round((cdf[i] - cdf0) * scale))
        lut[i] = 0 if v < 0 else (255 if v > 255 else v)
    return lut


def _linear_ramp_x(w: int, h: int) -> Image.Image:
    """Horizontal 'L' blend mask ramping from 0 at x=0 to 255 at x=w-1."""
    if w <= 1:
        return Image.new("L", (w, h), 128)
    denom = float(w - 1)
    row = bytes(int(round(255.0 * i / denom)) for i in range(w))
    return Image.frombytes("L", (w, 1), row).resize((w, h), Image.Resampling.NEAREST)


def _linear_ramp_y(w: int, h: int) -> Image.Image:
    """Vertical 'L' blend mask ramping from 0 at y=0 to 255 at y=h-1."""
    if h <= 1:
        return Image.new("L", (w, h), 128)
    denom = float(h - 1)
    col = bytes(int(round(255.0 * i / denom)) for i in range(h))
    return Image.frombytes("L", (1, h), col).resize((w, h), Image.Resampling.NEAREST)


def _apply_clahe(
    gray: Image.Image,
    *,
    grid_x: int = 4,
    grid_y: int = 4,
    clip_limit: float = 2.0,
) -> Image.Image:
    """Fast tile-based CLAHE with exact bilinear interpolation via Pillow C ops."""
    w, h = gray.size
    if w == 0 or h == 0:
        return gray

    # Tiny images fall back to a single clipped-histogram pass.
    gx = min(grid_x, max(1, w // 4))
    gy = min(grid_y, max(1, h // 4))
    if gx == 1 and gy == 1:
        lut = _clahe_tile_lut(gray.histogram(), w * h, clip_limit)
        return gray.point(lut)

    # Compute tile boundaries and centers.
    xs = [int(round(i * w / gx)) for i in range(gx + 1)]
    ys = [int(round(j * h / gy)) for j in range(gy + 1)]
    cx = [(xs[i] + xs[i + 1]) // 2 for i in range(gx)]
    cy = [(ys[j] + ys[j + 1]) // 2 for j in range(gy)]

    # Compute one clipped-histogram LUT per tile.
    luts: list[list[list[int]]] = []
    for ty in range(gy):
        y0, y1 = ys[ty], ys[ty + 1]
        row_luts = []
        for tx in range(gx):
            x0, x1 = xs[tx], xs[tx + 1]
            tile = gray.crop((x0, y0, x1, y1))
            row_luts.append(_clahe_tile_lut(tile.histogram(), (x1 - x0) * (y1 - y0), clip_limit))
        luts.append(row_luts)

    # Partition image along tile centers into (gy+1) x (gx+1) bilinear strips.
    bx = [0] + cx + [w]
    by = [0] + cy + [h]
    out = Image.new("L", (w, h))

    for ry in range(gy + 1):
        ry0, ry1 = by[ry], by[ry + 1]
        rh = ry1 - ry0
        if rh <= 0:
            continue
        ty0 = max(0, ry - 1)
        ty1 = min(gy - 1, ry)
        y_blend = ty0 != ty1

        for rx in range(gx + 1):
            rx0, rx1 = bx[rx], bx[rx + 1]
            rw = rx1 - rx0
            if rw <= 0:
                continue
            tx0 = max(0, rx - 1)
            tx1 = min(gx - 1, rx)
            x_blend = tx0 != tx1

            region = gray.crop((rx0, ry0, rx1, ry1))
            if not x_blend and not y_blend:
                blended = region.point(luts[ty0][tx0])
            elif x_blend and not y_blend:
                left = region.point(luts[ty0][tx0])
                right = region.point(luts[ty0][tx1])
                blended = Image.composite(right, left, _linear_ramp_x(rw, rh))
            elif not x_blend and y_blend:
                top = region.point(luts[ty0][tx0])
                bot = region.point(luts[ty1][tx0])
                blended = Image.composite(bot, top, _linear_ramp_y(rw, rh))
            else:
                xr = _linear_ramp_x(rw, rh)
                yr = _linear_ramp_y(rw, rh)
                top = Image.composite(
                    region.point(luts[ty0][tx1]),
                    region.point(luts[ty0][tx0]),
                    xr,
                )
                bot = Image.composite(
                    region.point(luts[ty1][tx1]),
                    region.point(luts[ty1][tx0]),
                    xr,
                )
                blended = Image.composite(bot, top, yr)
            out.paste(blended, (rx0, ry0))

    return out


# ---------------------------------------------------------------------------
# 1. Thermal Darkroom Pre-Processing
# ---------------------------------------------------------------------------


def thermal_prepare(
    img: Image.Image,
    *,
    gamma: float = 1.42,
    clahe: bool = True,
    sharpen: bool = True,
    contrast: float = 1.0,
) -> Image.Image:
    """Darkroom pre-processing for 203 dpi thermal paper (returns mode 'L').

    Applies:
      1. Grayscale conversion ('L')
      2. Optional contrast adjustment (ImageEnhance.Contrast)
      3. Thermal dot-gain gamma lift (gamma > 1.0 lifts shadows/midtones to
         counteract 15-20% physical thermal ink bloom)
      4. Fast 4x4 tile-based bilinear CLAHE (clip limit 2.0)
      5. Gentle UnsharpMask (radius=1.2, percent=110, threshold=3)
    """
    if gamma is not None and gamma <= 0:
        raise ValueError(f"gamma must be > 0, got {gamma!r}")

    gray = img.copy() if img.mode == "L" else img.convert("L")
    w, h = gray.size
    if w == 0 or h == 0:
        return gray

    if contrast is not None and abs(contrast - 1.0) > 1e-6:
        gray = ImageEnhance.Contrast(gray).enhance(contrast)

    if gamma is not None and abs(gamma - 1.0) > 1e-6:
        inv_gamma = 1.0 / gamma
        lut = [
            min(255, max(0, int(round(255.0 * ((i / 255.0) ** inv_gamma)))))
            for i in range(256)
        ]
        gray = gray.point(lut)

    if clahe:
        gray = _apply_clahe(gray, grid_x=4, grid_y=4, clip_limit=2.0)

    if sharpen:
        gray = gray.filter(
            ImageFilter.UnsharpMask(radius=1.2, percent=110, threshold=3)
        )

    return gray


# ---------------------------------------------------------------------------
# 2. Serpentine Atkinson Error Diffusion
# ---------------------------------------------------------------------------


def atkinson_dither(
    img: Image.Image,
    contrast: float = 1.15,
    *,
    thermal_grade: bool = False,
) -> Image.Image:
    """Serpentine Bill Atkinson 1-bit error diffusion dithering (returns mode '1').

    Alternates left-to-right (even rows) and right-to-left (odd rows) scanlines
    to eliminate diagonal worm artifacts while diffusing 6/8 of quantization
    error to preserve crisp highlights and deep blacks on 203 dpi thermal paper.
    """
    gray = _prepare_input(img, contrast=contrast, thermal_grade=thermal_grade)
    w, h = gray.size
    if w == 0 or h == 0:
        return Image.new("1", (w, h), 255)

    src = gray.tobytes()
    out = bytearray(w * h)

    # Three rolling float row buffers with 2 left guards and 2 right guards
    # so both L->R and R->L serpentine loops need zero boundary checks.
    stride = w + 4
    zeros = [0.0] * stride
    row0 = zeros[:]
    row1 = zeros[:]
    row2 = zeros[:]

    # Pre-seed row0 and row1 from the first two image rows.
    row0[2 : w + 2] = src[0:w]
    if h > 1:
        row1[2 : w + 2] = src[w : 2 * w]

    w_end = w + 2
    w_last = w + 1
    for y in range(h):
        # Load y + 2 into row2 (or clear guards + body past bottom edge).
        y2 = y + 2
        if y2 < h:
            off2 = y2 * w
            row2[0] = 0.0
            row2[1] = 0.0
            row2[2:w_end] = src[off2 : off2 + w]
            row2[w_end] = 0.0
            row2[w_end + 1] = 0.0
        else:
            row2 = [0.0] * stride

        out_off = y * w - 2
        r0 = row0
        r1 = row1
        r2 = row2

        if (y & 1) == 0:
            # Left -> Right scanline
            for x in range(2, w_end):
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
        else:
            # Right -> Left serpentine scanline
            for x in range(w_last, 1, -1):
                old = r0[x]
                if old >= 128.0:
                    out[out_off + x] = 255
                    err = (old - 255.0) * 0.125
                else:
                    err = old * 0.125
                r0[x - 1] += err
                r0[x - 2] += err
                r1[x + 1] += err
                r1[x] += err
                r1[x - 1] += err
                r2[x] += err

        # Roll buffers down by one scanline.
        row0, row1, row2 = row1, row2, row0

    return Image.frombytes("L", (w, h), bytes(out)).convert(
        "1", dither=Image.Dither.NONE
    )


# ---------------------------------------------------------------------------
# 3. 64x64 Blue-Noise Halftoning (Void-and-Cluster)
# ---------------------------------------------------------------------------


def bluenoise_mask() -> Image.Image:
    """Return the cached 64x64 'L' Void-and-Cluster blue-noise threshold mask.

    Contains an exact uniform distribution over 0..255 (16 occurrences each).
    """
    global _BLUENOISE_MASK_CACHE
    if _BLUENOISE_MASK_CACHE is None:
        raw = base64.b64decode(_BLUENOISE_64_B64)
        _BLUENOISE_MASK_CACHE = Image.frombytes("L", (64, 64), raw)
    return _BLUENOISE_MASK_CACHE


def _bluenoise_thresh_tile() -> Image.Image:
    """Return the 64x64 threshold tile clamped to [0..254] for exact 0/255 endpoints.

    Note: for any integer gray in 0..254, (gray > min(t, 254)) == (gray > t);
    for gray == 255, (255 > min(t, 254)) is always True -> solid white preserved.
    """
    global _BLUENOISE_THRESH_CACHE
    if _BLUENOISE_THRESH_CACHE is None:
        mask = bluenoise_mask()
        _BLUENOISE_THRESH_CACHE = mask.point(lambda t: 254 if t == 255 else t)
    return _BLUENOISE_THRESH_CACHE


def bluenoise_dither(
    img: Image.Image,
    contrast: float = 1.15,
    *,
    thermal_grade: bool = False,
) -> Image.Image:
    """Instant O(W*H) 64x64 Void-and-Cluster blue-noise halftoning (mode '1').

    Produces organic film-grain / risograph shading with zero grid artifacts
    and zero directional error-diffusion worms.
    """
    gray = _prepare_input(img, contrast=contrast, thermal_grade=thermal_grade)
    w, h = gray.size
    if w == 0 or h == 0:
        return Image.new("1", (w, h), 255)

    thresh = _tile_to_size(_bluenoise_thresh_tile(), w, h)
    diff = ImageChops.subtract(gray, thresh)
    return diff.point(lambda v: 255 if v > 0 else 0, mode="1")


# ---------------------------------------------------------------------------
# 4. Banknote / Copperplate Engraving
# ---------------------------------------------------------------------------


def _engraving_hatch_tile() -> Image.Image:
    """Return cached 7x21 angled cross-hatch threshold tile for deep shadows (<65).

    Line family: (3*x + 2*y) mod 21 -> ~56.3 deg angle, 5.82 px perpendicular pitch.
    Values span [0..65] so cross-hatching activates exclusively in deep shadows.
    """
    global _ENGRAVING_HATCH_TILE_CACHE
    if _ENGRAVING_HATCH_TILE_CACHE is None:
        tw, th = 7, 21
        vals = bytearray(tw * th)
        idx = 0
        for y in range(th):
            for x in range(tw):
                u = ((3 * x + 2 * y) % 21) / 21.0
                d = abs(u - 0.5) * 2.0  # 0 on hatch centerline, 1 midway
                vals[idx] = int(round(65.0 * (1.0 - d)))
                idx += 1
        _ENGRAVING_HATCH_TILE_CACHE = Image.frombytes("L", (tw, th), bytes(vals))
    return _ENGRAVING_HATCH_TILE_CACHE


def engraving_dither(
    img: Image.Image,
    contrast: float = 1.15,
    *,
    pitch: int = 6,
    thermal_grade: bool = False,
) -> Image.Image:
    """Banknote / Victorian copperplate intaglio engraving (returns mode '1').

    Renders luminance as gently undulating horizontal engraving lines of
    continuous variable thickness (default pitch 6 px), adding subtle angled
    cross-hatching in deep shadows (luminance < 65).
    """
    if pitch < 3:
        raise ValueError(f"pitch must be >= 3, got {pitch!r}")

    gray = _prepare_input(img, contrast=contrast, thermal_grade=thermal_grade)
    w, h = gray.size
    if w == 0 or h == 0:
        return Image.new("1", (w, h), 255)

    # Primary wavy horizontal grooves are strictly periodic in y with period `pitch`.
    # Compute one (w x pitch) strip and tile vertically in C speed.
    p_f = float(pitch)
    two_pi = 2.0 * math.pi
    waves = [
        2.4 * math.sin(two_pi * x / 128.0) + 0.9 * math.sin(two_pi * x / 47.0 + 0.7)
        for x in range(w)
    ]

    strip = bytearray(w * pitch)
    # Piecewise linear threshold:
    #   d in [0.00, 0.65] -> T1 in [254, 65]  (primary wavy lines)
    #   d in [0.65, 1.00] -> T1 in [ 65,  1]  (leaves crisp shadow channels for cross-hatching)
    slope_hi = (254.0 - 65.0) / 0.65
    slope_lo = (65.0 - 1.0) / 0.35
    for y in range(pitch):
        row_off = y * w
        for x in range(w):
            u = ((y + waves[x]) % p_f) / p_f
            d = abs(u - 0.5) * 2.0
            if d <= 0.65:
                t = int(round(254.0 - d * slope_hi))
            else:
                t = int(round(65.0 - (d - 0.65) * slope_lo))
            strip[row_off + x] = 1 if t < 1 else (254 if t > 254 else t)

    primary_strip = Image.frombytes("L", (w, pitch), bytes(strip))
    t1_screen = _tile_to_size(primary_strip, w, h)
    t2_screen = _tile_to_size(_engraving_hatch_tile(), w, h)

    # Pointwise max combines wavy primary lines with deep-shadow (<65) cross-hatching.
    screen = ImageChops.lighter(t1_screen, t2_screen)
    diff = ImageChops.subtract(gray, screen)
    return diff.point(lambda v: 255 if v > 0 else 0, mode="1")


# ---------------------------------------------------------------------------
# 5. 45-Degree Newspaper Halftone Screen
# ---------------------------------------------------------------------------


def _halftone_45_tile(half_period: int) -> Image.Image:
    """Return a cached (2*a x 2*a) exact 45-degree circular dot screen tile.

    For half_period=5, dot spacing is 5*sqrt(2) = 7.071 px at exactly 45 deg.
    Uses a rank-equalized cosine/Euclidean spot function so highlights form
    crisp circular black dots, 50% midtones form a true 45-degree checkerboard,
    and shadows form crisp circular white pinpoint holes in black.
    """
    tile = _HALFTONE_TILE_CACHE.get(half_period)
    if tile is None:
        size = 2 * half_period
        two_pi = 2.0 * math.pi
        spots: list[float] = []
        for y in range(size):
            for x in range(size):
                u = (x + y) / size
                v = (y - x) / size
                spot = round(
                    0.5 - 0.25 * (math.cos(two_pi * u) + math.cos(two_pi * v)), 9
                )
                spots.append(spot)

        # Equalize tonal response using average rank for tied symmetric spot values.
        n = len(spots)
        sorted_s = sorted(spots)
        rank_map: dict[float, float] = {}
        i = 0
        while i < n:
            j = i
            while j < n and sorted_s[j] == sorted_s[i]:
                j += 1
            rank_map[sorted_s[i]] = 0.5 * (i + j - 1) / (n - 1)
            i = j

        # Thresholds strictly in [1..254] so solid black (0) -> black and white (255) -> white.
        vals = bytes(int(round(254.0 - rank_map[s] * 253.0)) for s in spots)
        tile = Image.frombytes("L", (size, size), vals)
        _HALFTONE_TILE_CACHE[half_period] = tile
    return tile


def halftone_dither(
    img: Image.Image,
    contrast: float = 1.15,
    *,
    spacing: float = 7.0,
    angle: float = 45.0,
    thermal_grade: bool = False,
) -> Image.Image:
    """Classic 45-degree circular dot newspaper halftone screen (returns mode '1').

    Computes rotated lattice coordinates (default spacing ~7.07 px at 45 deg)
    with a Euclidean/cosine spot function: tiny circular black dots in highlights,
    45-degree checkerboard at 50% midtones, and crisp white pinpoint holes in shadows.
    """
    if spacing < 2.0:
        raise ValueError(f"spacing must be >= 2.0, got {spacing!r}")

    gray = _prepare_input(img, contrast=contrast, thermal_grade=thermal_grade)
    w, h = gray.size
    if w == 0 or h == 0:
        return Image.new("1", (w, h), 255)

    # Fast exact periodic tile path for 45-degree screens (45, 135, 225, 315 deg).
    if abs((angle % 90.0) - 45.0) < 1e-6:
        half_period = max(2, int(round(spacing / math.sqrt(2.0))))
        thresh = _tile_to_size(_halftone_45_tile(half_period), w, h)
        diff = ImageChops.subtract(gray, thresh)
        return diff.point(lambda v: 255 if v > 0 else 0, mode="1")

    # General arbitrary-angle rotated dot screen using fast cosine LUT.
    rad = math.radians(angle)
    inv_s = 1.0 / spacing
    ca = math.cos(rad) * inv_s
    sa = math.sin(rad) * inv_s
    lut_n = 1024
    lut_mask = lut_n - 1
    cos_lut = [math.cos(2.0 * math.pi * i / lut_n) for i in range(lut_n)]

    src = gray.tobytes()
    out = bytearray(w * h)
    ca_l = ca * lut_n
    sa_l = sa * lut_n
    for y in range(h):
        row_off = y * w
        u0 = y * sa_l
        v0 = y * ca_l
        for x in range(w):
            u_idx = int(x * ca_l + u0) & lut_mask
            v_idx = int(-x * sa_l + v0) & lut_mask
            spot = 0.5 - 0.25 * (cos_lut[u_idx] + cos_lut[v_idx])
            thresh_val = int(round(254.0 - spot * 253.0))
            if src[row_off + x] > thresh_val:
                out[row_off + x] = 255
    return Image.frombytes("L", (w, h), bytes(out)).convert(
        "1", dither=Image.Dither.NONE
    )


# ---------------------------------------------------------------------------
# 6. Bayer Ordered Dithering
# ---------------------------------------------------------------------------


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


def _bayer_tile(size: int) -> Image.Image:
    """Return a cached size x size 'L' threshold tile in [1..253]."""
    tile = _BAYER_TILE_CACHE.get(size)
    if tile is None:
        mat = _bayer_matrix(size)
        scale = 255.0 / (size * size)
        vals = bytes(
            int((mat[r][c] + 0.5) * scale)
            for r in range(size)
            for c in range(size)
        )
        tile = Image.frombytes("L", (size, size), vals)
        _BAYER_TILE_CACHE[size] = tile
    return tile


def bayer_dither(
    img: Image.Image,
    contrast: float = 1.15,
    size: int = 4,
    *,
    thermal_grade: bool = False,
) -> Image.Image:
    """Crisp ordered Bayer halftone matrix dithering (2x2, 4x4, or 8x8, mode '1')."""
    tile = _bayer_tile(size)
    gray = _prepare_input(img, contrast=contrast, thermal_grade=thermal_grade)
    w, h = gray.size
    if w == 0 or h == 0:
        return Image.new("1", (w, h), 255)

    thresh = _tile_to_size(tile, w, h)
    # gray > thresh iff subtract(gray, thresh) > 0.
    # Because thresh is strictly in [1..253], 0 -> black and 255 -> white.
    diff = ImageChops.subtract(gray, thresh)
    return diff.point(lambda v: 255 if v > 0 else 0, mode="1")


# ---------------------------------------------------------------------------
# Unified Dispatcher
# ---------------------------------------------------------------------------


def dither_image(
    img: Image.Image,
    method: str = "atkinson",
    contrast: float = 1.15,
    *,
    thermal_grade: bool = False,
) -> Image.Image:
    """Dither an image to 1-bit ('1') using any supported printmaking method.

    Methods: atkinson, bluenoise, engraving, halftone, bayer (bayer4), bayer8,
    floyd (floyd-steinberg, fs), threshold. Set thermal_grade=True to apply
    thermal_prepare() darkroom pre-processing before dithering.
    """
    m = (method or "atkinson").strip().lower()
    if m == "atkinson":
        return atkinson_dither(img, contrast=contrast, thermal_grade=thermal_grade)
    if m in ("bluenoise", "blue-noise", "blue_noise", "void-and-cluster"):
        return bluenoise_dither(img, contrast=contrast, thermal_grade=thermal_grade)
    if m in ("engraving", "banknote", "copperplate"):
        return engraving_dither(img, contrast=contrast, thermal_grade=thermal_grade)
    if m in ("halftone", "newspaper", "dots"):
        return halftone_dither(img, contrast=contrast, thermal_grade=thermal_grade)
    if m in ("bayer", "bayer4"):
        return bayer_dither(
            img, contrast=contrast, size=4, thermal_grade=thermal_grade
        )
    if m == "bayer8":
        return bayer_dither(
            img, contrast=contrast, size=8, thermal_grade=thermal_grade
        )
    if m in ("floyd", "floyd-steinberg", "fs"):
        gray = _prepare_input(img, contrast=contrast, thermal_grade=thermal_grade)
        return gray.convert("1", dither=Image.Dither.FLOYDSTEINBERG)
    if m == "threshold":
        gray = _prepare_input(img, contrast=contrast, thermal_grade=thermal_grade)
        return gray.point(lambda p: 255 if p >= 128 else 0, mode="1")
    raise ValueError(
        f"Unknown dither method {method!r}; expected one of {', '.join(METHODS)}"
    )
