import collections
import math
import sys
import time
from pathlib import Path

import pytest
from PIL import Image

REPO = Path(__file__).resolve().parent.parent
SCRIPTS = REPO / "skills" / "tearoff" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import dither  # noqa: E402


def _ink_fraction(img: Image.Image) -> float:
    """Return fraction of black pixels (0..1) in a 1-bit Pillow image."""
    w, h = img.size
    if w == 0 or h == 0:
        return 0.0
    raw = img.convert("L").tobytes()
    return raw.count(0) / (w * h)


def _mean_luma(img: Image.Image) -> float:
    raw = img.convert("L").tobytes()
    return sum(raw) / len(raw) if raw else 0.0


# ──────────────────── 1. Core API, Methods & Aliases ────────────────────────


def test_methods_tuple_and_zero_numpy():
    expected = {
        "atkinson",
        "bluenoise",
        "engraving",
        "halftone",
        "bayer",
        "bayer8",
        "floyd",
        "threshold",
    }
    assert expected.issubset(set(dither.METHODS))

    src = (SCRIPTS / "dither.py").read_text(encoding="utf-8")
    assert "import numpy" not in src
    assert "from numpy" not in src


@pytest.mark.parametrize("method", dither.METHODS)
def test_all_methods_mode_dimensions_and_binary_output(method):
    src = Image.linear_gradient("L").resize((137, 93))
    out = dither.dither_image(src, method=method, contrast=1.15)
    assert out.mode == "1"
    assert out.size == (137, 93)
    vals = set(out.convert("L").tobytes())
    assert vals == {0, 255}
    ink = _ink_fraction(out)
    assert 0.25 < ink < 0.75


@pytest.mark.parametrize(
    "alias,canonical",
    [
        ("bayer4", "bayer"),
        ("floyd-steinberg", "floyd"),
        ("fs", "floyd"),
        ("blue-noise", "bluenoise"),
        ("blue_noise", "bluenoise"),
        ("banknote", "engraving"),
        ("copperplate", "engraving"),
        ("newspaper", "halftone"),
        ("dots", "halftone"),
    ],
)
def test_method_aliases_match_canonical(alias, canonical):
    src = Image.radial_gradient("L").resize((96, 80))
    a = dither.dither_image(src, method=alias, contrast=1.1)
    c = dither.dither_image(src, method=canonical, contrast=1.1)
    assert a.mode == "1" and a.size == (96, 80)
    assert a.tobytes() == c.tobytes()


@pytest.mark.parametrize("method", dither.METHODS)
def test_all_methods_solid_endpoints_rgb_and_zero_size(method):
    black = Image.new("L", (64, 64), 0)
    white = Image.new("L", (64, 64), 255)
    assert _ink_fraction(dither.dither_image(black, method=method)) == 1.0
    assert _ink_fraction(dither.dither_image(white, method=method)) == 0.0

    rgb = Image.new("RGB", (53, 41), (110, 130, 150))
    out_rgb = dither.dither_image(rgb, method=method, contrast=1.0)
    assert out_rgb.mode == "1" and out_rgb.size == (53, 41)

    empty = Image.new("L", (0, 0))
    out_empty = dither.dither_image(empty, method=method)
    assert out_empty.mode == "1" and out_empty.size == (0, 0)


# ──────────────────── 2. Monotone Luminance Response ────────────────────────


@pytest.mark.parametrize("method", dither.METHODS)
def test_monotone_luminance_response(method):
    levels = [0, 32, 64, 96, 128, 160, 192, 224, 255]
    inks = [
        _ink_fraction(
            dither.dither_image(Image.new("L", (128, 128), lvl), method=method, contrast=1.0)
        )
        for lvl in levels
    ]
    assert inks[0] == 1.0
    assert inks[-1] == 0.0
    # Darker input must produce >= as many black dots as lighter input.
    for darker, lighter in zip(inks, inks[1:]):
        assert darker >= lighter - 1e-9, f"{method}: non-monotone inks {inks}"
    # Every method except hard threshold should produce distinct intermediate densities.
    if method != "threshold":
        assert inks[2] > inks[4] > inks[6]


# ──────────────────── 3. 64x64 Blue-Noise Uniformity & Spectrum ─────────────


def test_bluenoise_mask_uniform_histogram_and_high_frequency_spectrum():
    mask = dither.bluenoise_mask()
    assert mask.mode == "L"
    assert mask.size == (64, 64)

    raw = mask.tobytes()
    counts = collections.Counter(raw)
    assert len(counts) == 256
    assert set(counts.values()) == {16}, "Mask must contain 16 occurrences of every byte 0..255"

    # Check 8x8 sub-block spatial uniformity (no low-frequency clumps)
    N = 64
    for by in range(0, N, 8):
        for bx in range(0, N, 8):
            blk = [raw[(by + dy) * N + (bx + dx)] for dy in range(8) for dx in range(8)]
            mean = sum(blk) / 64.0
            assert 115.0 < mean < 140.0, f"Clump detected in 8x8 block ({bx},{by}): mean={mean}"

    # Verify genuine blue-noise power spectrum on 50% thresholded mask via 2D DFT
    grid = [1.0 if v >= 128 else 0.0 for v in raw]
    mean = sum(grid) / (N * N)
    centered = [v - mean for v in grid]

    c_tab = [[math.cos(-2.0 * math.pi * k * n / N) for n in range(N)] for k in range(N)]
    s_tab = [[math.sin(-2.0 * math.pi * k * n / N) for n in range(N)] for k in range(N)]

    tmp_r = [0.0] * (N * N)
    tmp_i = [0.0] * (N * N)
    for y in range(N):
        row = centered[y * N : (y + 1) * N]
        for kx in range(N):
            cr = c_tab[kx]
            si = s_tab[kx]
            tmp_r[y * N + kx] = sum(row[x] * cr[x] for x in range(N))
            tmp_i[y * N + kx] = sum(row[x] * si[x] for x in range(N))

    low_p, high_p = [], []
    for kx in range(N):
        fx = kx if kx <= N // 2 else kx - N
        col_r = [tmp_r[y * N + kx] for y in range(N)]
        col_i = [tmp_i[y * N + kx] for y in range(N)]
        for ky in range(N):
            fy = ky if ky <= N // 2 else ky - N
            rad = math.hypot(fx, fy)
            if rad == 0:
                continue
            cr = c_tab[ky]
            si = s_tab[ky]
            re = sum(col_r[y] * cr[y] - col_i[y] * si[y] for y in range(N))
            im = sum(col_r[y] * si[y] + col_i[y] * cr[y] for y in range(N))
            pwr = (re * re + im * im) / (N * N)
            if 1.0 <= rad <= 8.0:
                low_p.append(pwr)
            elif 19.0 <= rad <= 32.0:
                high_p.append(pwr)

    avg_low = sum(low_p) / len(low_p)
    avg_high = sum(high_p) / len(high_p)
    assert avg_high / max(avg_low, 1e-12) > 20.0, (
        f"Expected strong blue-noise high/low power ratio (>20x), got {avg_high/avg_low:.2f}x"
    )


def test_bluenoise_distinct_from_bayer():
    grad = Image.linear_gradient("L").resize((128, 128))
    bn = dither.bluenoise_dither(grad, contrast=1.0)
    b8 = dither.bayer_dither(grad, contrast=1.0, size=8)
    assert bn.tobytes() != b8.tobytes()


# ──────────────────── 4. Serpentine Atkinson ────────────────────────────────


def test_serpentine_atkinson_balanced_midtone_and_directionality():
    mid = Image.new("L", (128, 128), 128)
    out = dither.atkinson_dither(mid, contrast=1.0)
    ink = _ink_fraction(out)
    assert 0.45 < ink < 0.55

    # Serpentine scanning breaks left-only horizontal asymmetry on a centered impulse:
    # row 0 scans L->R, row 1 scans R->L so error spreads symmetrically across odd/even rows.
    raw = out.convert("L").tobytes()
    left_half_ink = sum(
        1 for y in range(128) for x in range(64) if raw[y * 128 + x] == 0
    ) / (128 * 64)
    right_half_ink = sum(
        1 for y in range(128) for x in range(64, 128) if raw[y * 128 + x] == 0
    ) / (128 * 64)
    assert abs(left_half_ink - right_half_ink) < 0.03


# ──────────────────── 5. Engraving & Halftone Contrast ──────────────────────


def test_engraving_wavy_lines_shadow_crosshatch_and_validation():
    # Midtone produces undulating horizontal lines (not straight rows)
    mid = Image.new("L", (160, 48), 128)
    eng_mid = dither.engraving_dither(mid, contrast=1.0)
    raw_mid = eng_mid.convert("L").tobytes()
    # A wavy horizontal line cannot make row 0 constant across x
    row0 = raw_mid[:160]
    assert 0 in row0 and 255 in row0
    # Periodic in y with default pitch=6
    assert raw_mid[:160] == raw_mid[6 * 160 : 7 * 160]

    # Deep shadow (<65) engages cross-hatching so ink increases sharply over midtone
    # while still keeping fine white pockets (neither all-black nor flat lines)
    shadow = Image.new("L", (160, 48), 40)
    eng_sh = dither.engraving_dither(shadow, contrast=1.0)
    ink_mid = _ink_fraction(eng_mid)
    ink_sh = _ink_fraction(eng_sh)
    assert 0.30 < ink_mid < 0.60
    assert 0.70 < ink_sh < 0.96
    assert ink_sh > ink_mid + 0.25

    # Cross-hatch tile has y-period 21 (coprime with 6), so row 0 != row 6 in deep shadow
    raw_sh = eng_sh.convert("L").tobytes()
    assert raw_sh[:160] != raw_sh[6 * 160 : 7 * 160]

    with pytest.raises(ValueError, match="pitch"):
        dither.engraving_dither(mid, pitch=2)


def test_halftone_45_deg_dots_checkerboard_shadow_holes_and_custom_angle():
    # Highlights: sparse crisp circular black dots
    hi = dither.halftone_dither(Image.new("L", (100, 100), 220), contrast=1.0)
    assert 0.04 < _ink_fraction(hi) < 0.22

    # Midtone 128: exact 50% 45-degree checkerboard with (5, 5) half-shift symmetry
    mid = dither.halftone_dither(Image.new("L", (100, 100), 128), contrast=1.0)
    assert abs(_ink_fraction(mid) - 0.50) < 0.02
    raw_mid = mid.convert("L").tobytes()
    # (x, y) and (x+5, y+5) lie on the exact same 45-degree sub-lattice
    matches = sum(
        1
        for y in range(90)
        for x in range(90)
        if raw_mid[y * 100 + x] == raw_mid[(y + 5) * 100 + (x + 5)]
    )
    assert matches == 90 * 90

    # Deep shadow: crisp white pinpoint holes in black
    lo = dither.halftone_dither(Image.new("L", (100, 100), 32), contrast=1.0)
    assert 0.78 < _ink_fraction(lo) < 0.96

    # Custom non-45 angle works cleanly and differs from 45-degree screen
    grad = Image.radial_gradient("L").resize((96, 96))
    h45 = dither.halftone_dither(grad, contrast=1.0, spacing=7.0, angle=45.0)
    h30 = dither.halftone_dither(grad, contrast=1.0, spacing=7.5, angle=30.0)
    assert h30.mode == "1" and h30.size == (96, 96)
    assert h30.tobytes() != h45.tobytes()

    with pytest.raises(ValueError, match="spacing"):
        dither.halftone_dither(grad, spacing=1.5)


# ──────────────────── 6. thermal_prepare Darkroom Pipeline ──────────────────


def test_thermal_prepare_gamma_clahe_sharpen_and_edge_cases():
    # Gamma lift brightens dark & midtone values to compensate thermal dot gain
    dark_rgb = Image.new("RGB", (128, 128), (80, 80, 80))
    lifted = dither.thermal_prepare(dark_rgb, gamma=1.42, clahe=False, sharpen=False)
    assert lifted.mode == "L"
    assert lifted.size == (128, 128)
    expected_val = round(255 * ((80 / 255.0) ** (1.0 / 1.42)))
    assert abs(_mean_luma(lifted) - expected_val) <= 1.0
    assert _mean_luma(lifted) > 105.0

    # CLAHE expands local contrast on a low-contrast gradient while preserving endpoints
    w, h = 128, 128
    low_c = Image.frombytes(
        "L", (w, h), bytes(90 + int(60 * x / (w - 1)) for _ in range(h) for x in range(w))
    )
    no_clahe = dither.thermal_prepare(low_c, gamma=1.0, clahe=False, sharpen=False)
    with_clahe = dither.thermal_prepare(low_c, gamma=1.0, clahe=True, sharpen=False)
    lo0, hi0 = no_clahe.getextrema()
    lo1, hi1 = with_clahe.getextrema()
    assert (hi1 - lo1) > (hi0 - lo0), "CLAHE should expand dynamic range of low-contrast image"

    # Endpoints stay anchored on solid black and solid white
    assert dither.thermal_prepare(Image.new("L", (64, 64), 0)).getextrema() == (0, 0)
    assert dither.thermal_prepare(Image.new("L", (64, 64), 255)).getextrema() == (255, 255)

    # Sharpening accentuates a step edge
    step = Image.new("L", (64, 64), 90)
    for y in range(64):
        for x in range(32, 64):
            step.putpixel((x, y), 170)
    unsharp = dither.thermal_prepare(step, gamma=1.0, clahe=False, sharpen=True)
    flat = dither.thermal_prepare(step, gamma=1.0, clahe=False, sharpen=False)
    assert unsharp.getpixel((32, 32)) > flat.getpixel((32, 32))
    assert unsharp.getpixel((31, 32)) < flat.getpixel((31, 32))

    # Tiny and empty images do not crash
    assert dither.thermal_prepare(Image.new("L", (3, 3), 100)).size == (3, 3)
    assert dither.thermal_prepare(Image.new("L", (0, 0))).size == (0, 0)

    with pytest.raises(ValueError, match="gamma"):
        dither.thermal_prepare(dark_rgb, gamma=0.0)


@pytest.mark.parametrize("method", dither.METHODS)
def test_dither_image_thermal_grade_flag(method):
    # Dark gray input gets lifted by thermal_grade=True -> lighter output (less ink)
    dark = Image.new("L", (96, 96), 96)
    plain = dither.dither_image(dark, method=method, contrast=1.0, thermal_grade=False)
    graded = dither.dither_image(dark, method=method, contrast=1.0, thermal_grade=True)
    assert graded.mode == "1" and graded.size == (96, 96)
    assert _ink_fraction(graded) < _ink_fraction(plain)


# ──────────────────── 7. Performance Benchmarks (576x400) ───────────────────


@pytest.mark.parametrize("method", dither.METHODS)
def test_performance_576x400_all_methods(method):
    photo = Image.radial_gradient("L").resize((576, 400))
    t0 = time.perf_counter()
    out = dither.dither_image(photo, method=method, contrast=1.15)
    elapsed = time.perf_counter() - t0
    assert out.mode == "1" and out.size == (576, 400)
    assert elapsed < 1.5, f"{method} took {elapsed:.3f}s (> 1.5s)"


def test_performance_thermal_prepare_576x400():
    photo = Image.radial_gradient("L").resize((576, 400))
    t0 = time.perf_counter()
    out = dither.thermal_prepare(photo)
    elapsed = time.perf_counter() - t0
    assert out.mode == "L" and out.size == (576, 400)
    assert elapsed < 0.15, f"thermal_prepare took {elapsed:.3f}s (> 0.15s)"
