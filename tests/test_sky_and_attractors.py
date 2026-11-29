"""Thorough unit tests for skills/tearoff/scripts/sky_chart.py."""
from __future__ import annotations

import datetime as dt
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
import sky_chart  # noqa: E402


def _ink_fraction(img: Image.Image) -> float:
    """Fraction of black pixels (0..1) in a 1-bit Pillow image."""
    w, h = img.size
    if w == 0 or h == 0:
        return 0.0
    raw = img.convert("L").tobytes()
    return raw.count(0) / (w * h)


# ─────────────────────── 1. Astronomical math & catalog ─────────────────────


def test_star_catalog_and_constellations_integrity():
    assert len(sky_chart.STAR_CATALOG) >= 140
    assert len(sky_chart.STAR_BY_ID) == len(sky_chart.STAR_CATALOG)
    assert 22 <= len(sky_chart.CONSTELLATIONS) <= 30

    for sid, name, ra_h, dec_d, vmag in sky_chart.STAR_CATALOG:
        assert sid and isinstance(sid, str)
        assert 0.0 <= ra_h < 24.0, f"Invalid RA for {sid}: {ra_h}"
        assert -90.0 <= dec_d <= 90.0, f"Invalid Dec for {sid}: {dec_d}"
        assert -2.0 <= vmag <= 5.0, f"Unexpected magnitude for {sid}: {vmag}"

    # Every star referenced by a constellation polyline must exist in STAR_BY_ID
    for cname, polys in sky_chart.CONSTELLATIONS.items():
        assert polys, f"Constellation {cname} has no polylines"
        for poly in polys:
            assert len(poly) >= 2
            for sid in poly:
                assert sid in sky_chart.STAR_BY_ID, f"Missing star {sid} in {cname}"

    # Key Southern & Northern constellations must be present
    for expected in (
        "Crux", "Centaurus", "Carina", "Orion", "Scorpius",
        "Ursa Major", "Cassiopeia", "Cygnus", "Canis Major", "Pegasus",
    ):
        assert expected in sky_chart.CONSTELLATIONS


def test_julian_date_gmst_and_lst_accuracy():
    # J2000.0 epoch: 2000-01-01 12:00:00 UTC -> JD = 2451545.0
    j2000 = dt.datetime(2000, 1, 1, 12, 0, 0, tzinfo=dt.timezone.utc)
    jd = sky_chart.julian_date(j2000)
    assert math.isclose(jd, 2451545.0, abs_tol=1e-9)

    # At J2000.0, GMST = 280.46061837 deg = 18.697374558 hours
    gmst = sky_chart.gmst_hours(jd)
    assert math.isclose(gmst, 280.46061837 / 15.0, abs_tol=1e-6)

    # Naive datetime is treated as UTC
    assert math.isclose(
        sky_chart.julian_date(dt.datetime(2000, 1, 1, 12, 0, 0)),
        2451545.0,
        abs_tol=1e-9,
    )

    # Longitude offset shifts LST by lon/15 hours
    lst_east = sky_chart.local_sidereal_time(j2000, 150.0)
    assert math.isclose(lst_east, (gmst + 10.0) % 24.0, abs_tol=1e-6)


def test_equatorial_to_horizontal_crux_lochinvar_vs_london():
    # June evening in Lochinvar (-32.7, 151.45) -> Crux is high in the southern sky!
    when_south = dt.datetime(2026, 6, 15, 11, 0, tzinfo=dt.timezone.utc)
    lst_loch = sky_chart.local_sidereal_time(when_south, 151.45)

    crux_ids = ("alp_Cru", "bet_Cru", "gam_Cru", "del_Cru")
    for sid in crux_ids:
        _, _, ra_h, dec_d, _ = sky_chart.STAR_BY_ID[sid]
        alt, az = sky_chart.equatorial_to_horizontal(ra_h, dec_d, -32.7, lst_loch)
        assert alt > 40.0, f"{sid} should be high in Lochinvar sky, got alt={alt:.2f}"
        # Crux is circumpolar in Lochinvar and sits in the southern half of the sky
        assert 90.0 < az < 270.0, f"{sid} should be southerly, got az={az:.2f}"

    # From London (+51.51, -0.13), Crux (dec ~ -60°) is NEVER above the horizon!
    for hour in range(0, 24, 3):
        t = dt.datetime(2026, 6, 15, hour, 0, tzinfo=dt.timezone.utc)
        lst_lon = sky_chart.local_sidereal_time(t, -0.13)
        for sid in crux_ids:
            _, _, ra_h, dec_d, _ = sky_chart.STAR_BY_ID[sid]
            alt, _ = sky_chart.equatorial_to_horizontal(ra_h, dec_d, 51.51, lst_lon)
            assert alt < -5.0, f"{sid} must be below London horizon, got alt={alt:.2f}"

    # Conversely, Polaris is always ~51.5° due North in London, and always below Lochinvar's horizon
    _, _, ra_pol, dec_pol, _ = sky_chart.STAR_BY_ID["alp_UMi"]
    alt_pol_lon, az_pol_lon = sky_chart.equatorial_to_horizontal(ra_pol, dec_pol, 51.51, 5.0)
    assert 50.0 < alt_pol_lon < 53.0
    assert az_pol_lon < 3.0 or az_pol_lon > 357.0

    alt_pol_loch, _ = sky_chart.equatorial_to_horizontal(ra_pol, dec_pol, -32.7, lst_loch)
    assert alt_pol_loch < -30.0


def test_moon_position_and_phase_sanity():
    # Known Full Moon around 2026-06-30 and New Moon around 2026-06-15
    new_m = sky_chart.moon_position_and_phase(dt.datetime(2026, 6, 15, 3, 0, tzinfo=dt.timezone.utc))
    full_m = sky_chart.moon_position_and_phase(dt.datetime(2026, 6, 30, 0, 0, tzinfo=dt.timezone.utc))
    assert 0.0 <= new_m["ra_hours"] < 24.0
    assert -30.0 <= new_m["dec_deg"] <= 30.0
    assert new_m["illumination"] < 0.05
    assert full_m["illumination"] > 0.95


# ─────────────────────── 2. render_star_chart tests ─────────────────────────


def test_render_star_chart_lochinvar_and_london():
    # Lochinvar with Moon above horizon (2026-06-23 11:00 UTC)
    t0 = time.perf_counter()
    img_loch = sky_chart.render_star_chart(
        576,
        lat=-32.7,
        lon=151.45,
        place="Lochinvar",
        when=dt.datetime(2026, 6, 23, 11, 0, tzinfo=dt.timezone.utc),
    )
    dt_loch = time.perf_counter() - t0
    assert img_loch.mode == "1"
    assert img_loch.size[0] == 576
    assert img_loch.size[1] >= 600
    assert dt_loch < 2.0
    ink_loch = _ink_fraction(img_loch)
    # Default light-paper antique star atlas keeps ink crisp (no thermal dot bloom)
    assert 0.03 < ink_loch < 0.25

    # Optional dark_sky=True renders inverted black night-sky disk
    img_dark = sky_chart.render_star_chart(
        576,
        lat=-32.7,
        lon=151.45,
        place="Lochinvar",
        when=dt.datetime(2026, 6, 23, 11, 0, tzinfo=dt.timezone.utc),
        dark_sky=True,
    )
    assert 0.20 < _ink_fraction(img_dark) < 0.80

    # London winter evening (Orion, Sirius, Taurus, Polaris high up)
    t0 = time.perf_counter()
    img_lon = sky_chart.render_star_chart(
        576,
        lat=51.51,
        lon=-0.13,
        place="London",
        when=dt.datetime(2026, 1, 15, 22, 0, tzinfo=dt.timezone.utc),
    )
    dt_lon = time.perf_counter() - t0
    assert img_lon.mode == "1"
    assert img_lon.size[0] == 576
    assert img_lon.size[1] >= 600
    assert dt_lon < 2.0
    ink_lon = _ink_fraction(img_lon)
    assert 0.03 < ink_lon < 0.25

    # Different hemispheres / times must render visibly distinct charts
    assert img_loch.tobytes() != img_lon.tobytes()


def test_render_star_chart_narrow_width_and_default_when():
    img = sky_chart.render_star_chart(384, lat=-33.87, lon=151.21, place="Sydney")
    assert img.mode == "1"
    assert img.size[0] == 384
    assert img.size[1] >= 400
    assert 0.03 < _ink_fraction(img) < 0.25


# ─────────────────────── 3. render_attractor_grayscale tests ────────────────


@pytest.mark.parametrize("style", ["clifford", "dejong"])
@pytest.mark.parametrize("seed", [0, 1, 3, 7, 9])
def test_render_attractor_grayscale_rich_density_and_speed(style: str, seed: int):
    t0 = time.perf_counter()
    img = sky_chart.render_attractor_grayscale(
        520, 460, style=style, seed=seed, iterations=280000
    )
    elapsed = time.perf_counter() - t0

    assert img.mode == "L"
    assert img.size == (520, 460)
    assert elapsed < 2.0, f"{style} seed={seed} took {elapsed:.3f}s (> 2.0s)"

    raw = img.tobytes()
    n = len(raw)
    nonwhite = sum(1 for b in raw if b < 250) / n
    dark = sum(1 for b in raw if b < 128) / n
    distinct_levels = len(set(raw))

    # Rich organic clouds: never collapsed to empty/tiny dot or solid black box
    assert 0.03 < nonwhite < 0.85, f"Poor coverage {nonwhite:.3f} for {style} seed={seed}"
    assert 0.01 < dark < 0.55, f"Poor dark ink {dark:.3f} for {style} seed={seed}"
    assert distinct_levels >= 16, f"Too few gray levels ({distinct_levels}) for {style} seed={seed}"
    assert min(raw) <= 25
    assert max(raw) == 255


def test_attractor_all_presets_non_degenerate_and_dither_compatible():
    for style, presets in (
        ("clifford", sky_chart.CLIFFORD_PRESETS),
        ("dejong", sky_chart.DEJONG_PRESETS),
    ):
        assert 8 <= len(presets) <= 12
        for idx in range(len(presets)):
            im = sky_chart.render_attractor_grayscale(
                240, 220, style=style, seed=idx, iterations=60000
            )
            raw = im.tobytes()
            nonwhite = sum(1 for b in raw if b < 250) / len(raw)
            assert nonwhite > 0.03, f"{style} preset {idx} collapsed (coverage={nonwhite:.4f})"

    # Determinism & seed diversity
    a1 = sky_chart.render_attractor_grayscale(200, 180, style="clifford", seed=2, iterations=40000)
    a2 = sky_chart.render_attractor_grayscale(200, 180, style="clifford", seed=2, iterations=40000)
    a3 = sky_chart.render_attractor_grayscale(200, 180, style="clifford", seed=4, iterations=40000)
    assert a1.tobytes() == a2.tobytes()
    assert a1.tobytes() != a3.tobytes()

    # Passes cleanly into tearoff's Atkinson dithering engine
    dithered = dither.dither_image(a1, method="atkinson")
    assert dithered.mode == "1"
    assert dithered.size == (200, 180)
    assert 0.02 < _ink_fraction(dithered) < 0.70


def test_attractor_invalid_args_raise():
    with pytest.raises(ValueError):
        sky_chart.render_attractor_grayscale(100, 100, style="unknown")
    with pytest.raises(ValueError):
        sky_chart.render_attractor_grayscale(0, 100, style="clifford")


# ─────────────────────── 4. render_sundial tests ────────────────────────────


def test_sundial_hour_angle_exact_math_and_symmetry():
    for lat in (-32.7, 51.51, -45.0, 23.5):
        assert sky_chart.sundial_hour_angle(0.0, lat) == 0.0
        assert sky_chart.sundial_hour_angle(-6.0, lat) == -90.0
        assert sky_chart.sundial_hour_angle(6.0, lat) == 90.0

        prev = -91.0
        for h in (-6, -5, -4, -3, -2, -1, 0, 1, 2, 3, 4, 5, 6):
            th = sky_chart.sundial_hour_angle(float(h), lat)
            # Strictly monotonically increasing across -6..+6
            assert th > prev
            prev = th
            # Exact odd symmetry: theta(-h) == -theta(h)
            th_neg = sky_chart.sundial_hour_angle(float(-h), lat)
            assert math.isclose(th, -th_neg, abs_tol=1e-9)
            # Hemisphere magnitude equality: |lat| determines angle magnitude
            th_opp = sky_chart.sundial_hour_angle(float(h), -lat)
            assert math.isclose(th, th_opp, abs_tol=1e-9)
            # Exact theoretical formula check for |h| < 6
            if abs(h) < 6:
                expected = math.degrees(
                    math.atan(math.sin(math.radians(abs(lat))) * math.tan(math.radians(15.0 * h)))
                )
                assert math.isclose(th, expected, abs_tol=1e-9)


def test_render_sundial_south_and_north_labels_and_geometry(monkeypatch):
    # Capture all text strings drawn via Sheet.text to verify hemisphere labels accurately
    captured_texts: list[str] = []
    orig_make_sheet = sky_chart._make_sheet

    def _spying_sheet(width: int, fonts: dict | None = None):
        sheet = orig_make_sheet(width, fonts=fonts)
        orig_text = sheet.text

        def _spy_text(x, y, t, font, fill=0, anchor="la"):
            captured_texts.append(str(t))
            return orig_text(x, y, t, font, fill=fill, anchor=anchor)

        sheet.text = _spy_text
        return sheet

    monkeypatch.setattr(sky_chart, "_make_sheet", _spying_sheet)

    # Southern Hemisphere: Lochinvar (-32.7)
    captured_texts.clear()
    img_south = sky_chart.render_sundial(576, lat=-32.7, place="Lochinvar")
    south_blob = "\n".join(captured_texts)
    assert "TRUE SOUTH" in south_blob
    assert "TRUE NORTH" not in south_blob
    assert "32.7°" in south_blob
    assert "COUNTER-CLOCKWISE" in south_blob
    assert img_south.mode == "1"
    assert img_south.size[0] == 576
    assert img_south.size[1] >= 700
    assert 0.04 < _ink_fraction(img_south) < 0.45

    # Northern Hemisphere: London (+51.51)
    captured_texts.clear()
    img_north = sky_chart.render_sundial(576, lat=51.51, place="London")
    north_blob = "\n".join(captured_texts)
    assert "TRUE NORTH" in north_blob
    assert "TRUE SOUTH" not in north_blob
    assert "51.5°" in north_blob
    assert "SHADOW SWEEPS CLOCKWISE" in north_blob
    assert img_north.mode == "1"
    assert img_north.size[0] == 576
    assert img_north.size[1] >= 700
    assert 0.04 < _ink_fraction(img_north) < 0.45

    # Higher latitude produces a taller gnomon triangle (London 51.5° vs Lochinvar 32.7°)
    assert img_north.size[1] > img_south.size[1]


@pytest.mark.parametrize("width,lat", [(384, -32.7), (384, 51.51), (576, 8.0), (576, 68.0)])
def test_render_sundial_edge_widths_and_latitudes(width: int, lat: float):
    img = sky_chart.render_sundial(width, lat=lat)
    assert img.mode == "1"
    assert img.size[0] == width
    assert img.size[1] >= 400
    assert 0.03 < _ink_fraction(img) < 0.50
