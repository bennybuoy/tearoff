#!/usr/bin/env python3
"""Zero-dependency astronomy & procedural printmaker renderers for tearoff.

Pure Python stdlib + Pillow (NO numpy). Designed for crisp 203 dpi 1-bit
thermal receipt paper (576 px / 80 mm and 384 px / 58 mm).

Public API:
  - render_star_chart(width, *, lat, lon, place="", when=None, fonts=None) -> Image ("1")
  - render_attractor_grayscale(width, height, *, style="clifford", seed=7, iterations=280000) -> Image ("L")
  - render_sundial(width, *, lat, place="", fonts=None) -> Image ("1")

Astronomical & geometric helpers (also exported for inspection/testing):
  - julian_date(when) -> float
  - gmst_hours(jd) -> float
  - local_sidereal_time(when, lon_deg) -> float
  - equatorial_to_horizontal(ra_hours, dec_deg, lat_deg, lst_hours) -> tuple[float, float]
  - moon_position_and_phase(when) -> dict
  - sundial_hour_angle(hour_offset, lat_deg) -> float
  - STAR_CATALOG, CONSTELLATIONS, CLIFFORD_PRESETS, DEJONG_PRESETS
"""
from __future__ import annotations

from array import array
import datetime as dt
import math
import os
from typing import Any

from PIL import Image, ImageDraw, ImageFont

try:
    import briefing as _briefing
except Exception:  # pragma: no cover - fallback when run completely standalone
    _briefing = None


# ───────────────────────── font / sheet adapter ────────────────────────────


class _FallbackSheet:
    """Minimal Sheet fallback if briefing.py is unavailable."""

    def __init__(self, width: int, height: int = 2400):
        self.W = width
        self.k = width / 576.0
        self._img = Image.new("L", (width, height), 255)
        self._d = ImageDraw.Draw(self._img)
        self.d = self._d
        self.y = 0
        self.M = self.s(14)
        self._fc: dict[tuple[str, int], Any] = {}

    @property
    def img(self) -> Image.Image:
        return self._img

    def ensure(self, need: float) -> None:
        need_i = int(math.ceil(need))
        if need_i > self._img.size[1]:
            new_h = max(need_i + 400, self._img.size[1] * 2)
            big = Image.new("L", (self.W, new_h), 255)
            big.paste(self._img, (0, 0))
            self._img = big
            self._d = ImageDraw.Draw(big)
            self.d = self._d

    def s(self, n: float) -> int:
        return max(1, round(n * self.k))

    def f(self, name: str, size: int):
        key = (name, size)
        if key not in self._fc:
            try:
                self._fc[key] = ImageFont.load_default(size=self.s(size))
            except TypeError:  # older Pillow
                self._fc[key] = ImageFont.load_default()
        return self._fc[key]

    def text(self, x: float, y: float, t: str, font, fill: int = 0, anchor: str = "la"):
        self.ensure(y + getattr(font, "size", 20) * 2 + 20)
        self.d.text((x, y), t, font=font, fill=fill, anchor=anchor)

    def spaced(self, x: float, y: float, t: str, font, track: int = 3, fill: int = 0, anchor: str = "l"):
        tr = self.s(track)
        w = sum(font.getlength(c) + tr for c in t) - tr if t else 0
        cx = x if anchor == "l" else x - w / 2 if anchor == "m" else x - w
        self.ensure(y + getattr(font, "size", 20) * 2 + 20)
        for c in t:
            self.d.text((cx, y), c, font=font, fill=fill)
            cx += font.getlength(c) + tr
        return w

    def wrap(self, t: str, font, width: float) -> list[str]:
        lines: list[str] = []
        cur = ""
        for word in t.split():
            trial = (cur + " " + word).strip()
            if font.getlength(trial) <= width or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = word
        if cur:
            lines.append(cur)
        return lines

    def rule(self, weight: int = 2, gap: int = 0, x0: float | None = None, x1: float | None = None):
        x0 = self.M if x0 is None else x0
        x1 = self.W - self.M if x1 is None else x1
        w = self.s(weight)
        self.ensure(self.y + w + 8)
        self.d.rectangle([x0, self.y, x1, self.y + w - 1], fill=0)
        self.y += w + self.s(gap)

    def finish(self) -> Image.Image:
        h = max(1, int(math.ceil(self.y)))
        self.ensure(h)
        img = self._img.crop((0, 0, self.W, h))
        return img.point(lambda p: 0 if p < 150 else 255).convert("1")


def _make_sheet(width: int, fonts: dict | None = None):
    """Create a tearoff Sheet with optional custom font overrides."""
    if _briefing is not None:
        S = _briefing.Sheet(width, height=2200)
    else:
        S = _FallbackSheet(width, height=2200)

    if fonts:
        orig_f = S.f
        custom_cache: dict[tuple[str, int], Any] = {}

        def _custom_f(name: str, size: int):
            key = (name, size)
            if key in custom_cache:
                return custom_cache[key]
            spec = fonts.get(name)
            if spec is not None:
                px = S.s(size)
                if isinstance(spec, str) and os.path.exists(spec):
                    fnt = ImageFont.truetype(spec, px)
                elif callable(spec):
                    fnt = spec(px)
                else:
                    fnt = spec
                custom_cache[key] = fnt
                return fnt
            return orig_f(name, size)

        S.f = _custom_f  # type: ignore[assignment]
    return S


def _fit(S, font_name: str, text: str, max_w: float, start: int, floor: int = 10):
    size = start
    while S.f(font_name, size).getlength(text) > max_w and size > floor:
        size -= 1
    return S.f(font_name, size)


def _draw_dashed_line(
    draw: ImageDraw.ImageDraw,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    *,
    dash: float = 8.0,
    gap: float = 6.0,
    fill: int = 0,
    width: int = 2,
) -> None:
    dx = x1 - x0
    dy = y1 - y0
    dist = math.hypot(dx, dy)
    if dist < 1e-6:
        return
    ux, uy = dx / dist, dy / dist
    pos = 0.0
    step = dash + gap
    while pos < dist:
        end = min(dist, pos + dash)
        draw.line(
            [x0 + ux * pos, y0 + uy * pos, x0 + ux * end, y0 + uy * end],
            fill=fill,
            width=width,
        )
        pos += step


# ───────────────────────── J2000 star catalog ──────────────────────────────
# Each tuple: (id, proper_name_or_empty, ra_hours, dec_deg, vmag)
# Coordinates are J2000.0 (FK5 / Hipparcos). Strong coverage of both Southern
# and Northern skies (168 bright stars, mag <= ~4.5 for constellation shapes,
# heavy density at mag <= 3.5).

STAR_CATALOG: tuple[tuple[str, str, float, float, float], ...] = (
    # --- Crux (Southern Cross) ---
    ("alp_Cru", "Acrux", 12.4433, -63.0991, 0.77),
    ("bet_Cru", "Mimosa", 12.7953, -59.6888, 1.25),
    ("gam_Cru", "Gacrux", 12.5194, -57.1132, 1.59),
    ("del_Cru", "Imai", 12.2524, -58.7489, 2.79),
    ("eps_Cru", "", 12.3561, -60.4012, 3.59),
    # --- Centaurus ---
    ("alp_Cen", "Rigil Kent.", 14.6601, -60.8339, -0.01),
    ("bet_Cen", "Hadar", 14.0637, -60.3730, 0.61),
    ("the_Cen", "Menkent", 14.1114, -36.3700, 2.06),
    ("gam_Cen", "", 12.6919, -48.9599, 2.20),
    ("eps_Cen", "", 13.6648, -53.4664, 2.29),
    ("eta_Cen", "", 14.5919, -42.1578, 2.33),
    ("zet_Cen", "", 13.9256, -47.2884, 2.55),
    ("del_Cen", "", 12.1393, -50.7224, 2.58),
    ("iot_Cen", "", 13.3433, -36.7123, 2.75),
    ("lam_Cen", "", 11.5964, -63.0198, 3.11),
    ("kap_Cen", "", 14.9859, -42.1042, 3.13),
    # --- Carina ---
    ("alp_Car", "Canopus", 6.3992, -52.6957, -0.72),
    ("bet_Car", "Miaplacidus", 9.2200, -69.7172, 1.67),
    ("eps_Car", "Avior", 8.3752, -59.5095, 1.86),
    ("iot_Car", "Aspidiske", 9.2848, -59.2752, 2.21),
    ("the_Car", "", 10.7160, -64.3945, 2.74),
    ("ups_Car", "", 9.7849, -65.0719, 2.92),
    ("ome_Car", "", 10.2287, -70.0379, 3.29),
    # --- Vela ---
    ("gam_Vel", "Regor", 8.1589, -47.3366, 1.75),
    ("del_Vel", "Alsephina", 8.7451, -54.7088, 1.93),
    ("lam_Vel", "Suhail", 9.1333, -43.4326, 2.23),
    ("kap_Vel", "Markeb", 9.3685, -55.0107, 2.47),
    ("mu_Vel", "", 10.7795, -49.4201, 2.69),
    ("phi_Vel", "", 9.9478, -54.5678, 3.52),
    ("psi_Vel", "", 9.5112, -40.4668, 3.60),
    # --- Puppis ---
    ("zet_Pup", "Naos", 8.0598, -40.0032, 2.21),
    ("pi_Pup", "", 7.2857, -37.0974, 2.71),
    ("rho_Pup", "", 8.1257, -24.3043, 2.83),
    ("tau_Pup", "", 6.8324, -50.6146, 2.94),
    ("nu_Pup", "", 6.6288, -43.1960, 3.17),
    ("sig_Pup", "", 7.4871, -43.3014, 3.25),
    ("xi_Pup", "", 7.8216, -24.8603, 3.34),
    # --- Canis Major ---
    ("alp_CMa", "Sirius", 6.7525, -16.7161, -1.46),
    ("eps_CMa", "Adhara", 6.9771, -28.9721, 1.50),
    ("del_CMa", "Wezen", 7.1399, -26.3932, 1.83),
    ("bet_CMa", "Mirzam", 6.3783, -17.9559, 1.98),
    ("eta_CMa", "Aludra", 7.4016, -29.3031, 2.45),
    ("zet_CMa", "", 6.3384, -30.0634, 3.02),
    ("gam_CMa", "", 7.0625, -15.6333, 4.11),
    # --- Canis Minor ---
    ("alp_CMi", "Procyon", 7.6550, 5.2250, 0.38),
    ("bet_CMi", "Gomeisa", 7.4525, 8.2893, 2.89),
    # --- Orion ---
    ("bet_Ori", "Rigel", 5.2423, -8.2016, 0.18),
    ("alp_Ori", "Betelgeuse", 5.9195, 7.4071, 0.45),
    ("gam_Ori", "Bellatrix", 5.4189, 6.3497, 1.64),
    ("eps_Ori", "Alnilam", 5.6036, -1.2019, 1.69),
    ("zet_Ori", "Alnitak", 5.6793, -1.9426, 1.74),
    ("kap_Ori", "Saiph", 5.7959, -9.6696, 2.07),
    ("del_Ori", "Mintaka", 5.5334, -0.2991, 2.25),
    ("iot_Ori", "", 5.5906, -5.9099, 2.75),
    ("lam_Ori", "", 5.5856, 9.9342, 3.39),
    # --- Taurus ---
    ("alp_Tau", "Aldebaran", 4.5987, 16.5093, 0.87),
    ("bet_Tau", "Elnath", 5.4382, 28.6075, 1.65),
    ("eta_Tau", "Alcyone", 3.7914, 24.1051, 2.85),
    ("zet_Tau", "", 5.6274, 21.1425, 2.97),
    ("lam_Tau", "", 4.0112, 12.4903, 3.41),
    ("eps_Tau", "", 4.4769, 19.1804, 3.53),
    ("gam_Tau", "", 4.3299, 15.6276, 3.65),
    # --- Gemini ---
    ("bet_Gem", "Pollux", 7.7553, 28.0262, 1.16),
    ("alp_Gem", "Castor", 7.5767, 31.8883, 1.58),
    ("gam_Gem", "Alhena", 6.6285, 16.3993, 1.93),
    ("mu_Gem", "", 6.3827, 22.5136, 2.87),
    ("eps_Gem", "", 6.7322, 25.1311, 3.06),
    ("xi_Gem", "", 6.7547, 12.8956, 3.35),
    ("del_Gem", "", 7.3354, 21.9823, 3.50),
    ("zet_Gem", "", 7.0684, 20.5703, 3.79),
    # --- Leo ---
    ("alp_Leo", "Regulus", 10.1395, 11.9672, 1.36),
    ("gam_Leo", "Algieba", 10.3329, 19.8415, 2.01),
    ("bet_Leo", "Denebola", 11.8177, 14.5721, 2.14),
    ("del_Leo", "Zosma", 11.2351, 20.5237, 2.56),
    ("eps_Leo", "", 9.7642, 23.7743, 2.97),
    ("the_Leo", "", 11.2373, 15.4296, 3.32),
    ("zet_Leo", "", 10.2782, 23.4173, 3.43),
    ("eta_Leo", "", 10.1222, 16.7627, 3.48),
    # --- Virgo ---
    ("alp_Vir", "Spica", 13.4199, -11.1613, 0.98),
    ("gam_Vir", "Porrima", 12.6943, -1.4494, 2.74),
    ("eps_Vir", "Vindemiatrix", 13.0363, 10.9591, 2.85),
    ("zet_Vir", "", 13.5782, -0.5958, 3.38),
    ("del_Vir", "", 12.9267, 3.3975, 3.39),
    ("bet_Vir", "", 11.8448, 1.7647, 3.59),
    ("eta_Vir", "", 12.3317, -0.6668, 3.89),
    # --- Scorpius ---
    ("alp_Sco", "Antares", 16.4901, -26.4320, 1.06),
    ("lam_Sco", "Shaula", 17.5601, -37.1038, 1.62),
    ("the_Sco", "Sargas", 17.6219, -42.9978, 1.86),
    ("del_Sco", "Dschubba", 16.0055, -22.6217, 2.29),
    ("eps_Sco", "Larawag", 16.8361, -34.2932, 2.29),
    ("kap_Sco", "", 17.7082, -39.0300, 2.39),
    ("bet_Sco", "Acrab", 16.0906, -19.8055, 2.56),
    ("ups_Sco", "", 17.5128, -37.2958, 2.70),
    ("tau_Sco", "", 16.5981, -28.2160, 2.82),
    ("pi_Sco", "", 15.9809, -26.1141, 2.89),
    ("iot_Sco", "", 17.7932, -40.1270, 2.99),
    ("mu_Sco", "", 16.8648, -38.0474, 3.00),
    ("eta_Sco", "", 17.2026, -43.2391, 3.32),
    # --- Sagittarius ---
    ("eps_Sgr", "Kaus Aust.", 18.4029, -34.3846, 1.79),
    ("sig_Sgr", "Nunki", 18.9211, -26.2967, 2.05),
    ("zet_Sgr", "Ascella", 19.0434, -29.8801, 2.60),
    ("del_Sgr", "", 18.3499, -29.8281, 2.72),
    ("lam_Sgr", "", 18.4662, -25.4217, 2.82),
    ("gam_Sgr", "", 18.0968, -30.4241, 2.98),
    ("phi_Sgr", "", 18.7609, -26.9908, 3.17),
    ("tau_Sgr", "", 19.1154, -27.6704, 3.32),
    # --- Grus ---
    ("alp_Gru", "Alnair", 22.1372, -46.9610, 1.73),
    ("bet_Gru", "Tiaki", 22.7106, -46.8845, 2.07),
    ("gam_Gru", "", 21.8986, -37.3649, 3.00),
    ("eps_Gru", "", 22.8094, -51.3169, 3.49),
    ("iot_Gru", "", 23.1738, -45.2468, 3.88),
    ("del_Gru", "", 22.4877, -43.4961, 3.97),
    # --- Pavo ---
    ("alp_Pav", "Peacock", 20.4275, -56.7351, 1.94),
    ("bet_Pav", "", 20.7491, -66.2032, 3.42),
    ("del_Pav", "", 20.1455, -66.1821, 3.55),
    ("eta_Pav", "", 17.7649, -64.7243, 3.61),
    ("eps_Pav", "", 19.9765, -72.9054, 3.95),
    ("gam_Pav", "", 21.4408, -65.3662, 4.21),
    # --- Tucana ---
    ("alp_Tuc", "", 22.3086, -60.2597, 2.87),
    ("gam_Tuc", "", 23.2903, -58.2357, 3.99),
    ("zet_Tuc", "", 0.3340, -64.8748, 4.23),
    ("bet_Tuc", "", 0.5256, -62.9582, 4.36),
    ("eps_Tuc", "", 23.9985, -65.5771, 4.49),
    ("del_Tuc", "", 22.4557, -64.9665, 4.51),
    # --- Phoenix ---
    ("alp_Phe", "Ankaa", 0.4381, -42.3060, 2.40),
    ("bet_Phe", "", 1.1014, -46.7184, 3.32),
    ("gam_Phe", "", 1.4728, -43.3182, 3.41),
    ("eps_Phe", "", 0.1570, -45.7474, 3.88),
    ("del_Phe", "", 1.5210, -49.0728, 3.93),
    # --- Eridanus ---
    ("alp_Eri", "Achernar", 1.6286, -57.2368, 0.45),
    ("bet_Eri", "Cursa", 5.1308, -5.0864, 2.78),
    ("the_Eri", "Acamar", 2.9710, -40.3047, 2.88),
    ("gam_Eri", "Zaurak", 3.9672, -13.5085, 2.97),
    ("del_Eri", "", 3.7207, -9.7634, 3.52),
    ("ups4_Eri", "", 4.2981, -33.7983, 3.55),
    ("phi_Eri", "", 2.2752, -51.5117, 3.56),
    ("chi_Eri", "", 1.9332, -51.6089, 3.69),
    ("tau4_Eri", "", 3.3257, -21.7580, 3.69),
    ("eta_Eri", "", 2.9408, -8.8982, 3.89),
    # --- Aquila ---
    ("alp_Aql", "Altair", 19.8464, 8.8683, 0.76),
    ("gam_Aql", "Tarazed", 19.7710, 10.6133, 2.72),
    ("zet_Aql", "", 19.0902, 13.8635, 2.99),
    ("the_Aql", "", 20.1884, -0.8215, 3.24),
    ("del_Aql", "", 19.4249, 3.1148, 3.36),
    ("lam_Aql", "", 19.1041, -4.8826, 3.43),
    ("bet_Aql", "", 19.9219, 6.4068, 3.71),
    # --- Cygnus ---
    ("alp_Cyg", "Deneb", 20.6905, 45.2803, 1.25),
    ("gam_Cyg", "Sadr", 20.3705, 40.2567, 2.23),
    ("eps_Cyg", "Gienah", 20.7702, 33.9703, 2.48),
    ("del_Cyg", "", 19.7496, 45.1308, 2.86),
    ("bet_Cyg", "Albireo", 19.5120, 27.9597, 3.05),
    ("zet_Cyg", "", 21.2155, 30.2269, 3.21),
    # --- Lyra ---
    ("alp_Lyr", "Vega", 18.6156, 38.7837, 0.03),
    ("gam_Lyr", "", 18.9824, 32.6896, 3.25),
    ("bet_Lyr", "", 18.8347, 33.3627, 3.52),
    ("del_Lyr", "", 18.9083, 36.8986, 4.22),
    ("zet_Lyr", "", 18.7462, 37.6051, 4.34),
    # --- Pegasus (+ Alpheratz corner) ---
    ("alp_And", "Alpheratz", 0.1398, 29.0904, 2.07),
    ("eps_Peg", "Enif", 21.7364, 9.8750, 2.38),
    ("bet_Peg", "Scheat", 23.0629, 28.0828, 2.44),
    ("alp_Peg", "Markab", 23.0793, 15.2053, 2.49),
    ("gam_Peg", "Algenib", 0.2206, 15.1836, 2.83),
    ("eta_Peg", "", 22.7167, 30.2212, 2.93),
    ("zet_Peg", "", 22.6912, 10.8314, 3.41),
    # --- Cassiopeia ---
    ("gam_Cas", "", 0.9451, 60.7167, 2.15),
    ("alp_Cas", "Schedar", 0.6751, 56.5373, 2.24),
    ("bet_Cas", "Caph", 0.1529, 59.1498, 2.28),
    ("del_Cas", "", 1.4303, 60.2353, 2.66),
    ("eps_Cas", "", 1.9066, 63.6701, 3.35),
    # --- Ursa Major ---
    ("eps_UMa", "Alioth", 12.9005, 55.9598, 1.76),
    ("alp_UMa", "Dubhe", 11.0621, 61.7510, 1.81),
    ("eta_UMa", "Alkaid", 13.7923, 49.3133, 1.85),
    ("zet_UMa", "Mizar", 13.3987, 54.9254, 2.23),
    ("bet_UMa", "Merak", 11.0307, 56.3824, 2.34),
    ("gam_UMa", "Phecda", 11.8972, 53.6948, 2.41),
    ("del_UMa", "", 12.2570, 57.0326, 3.32),
    # --- Triangulum Australe ---
    ("alp_TrA", "Atria", 16.8111, -69.0277, 1.91),
    ("bet_TrA", "", 15.9191, -63.4306, 2.83),
    ("gam_TrA", "", 15.3152, -68.6796, 2.87),
    # --- Additional iconic bright field stars (Northern & Southern) ---
    ("alp_Boo", "Arcturus", 14.2610, 19.1824, -0.05),
    ("alp_Aur", "Capella", 5.2782, 45.9980, 0.08),
    ("alp_PsA", "Fomalhaut", 22.9608, -29.6222, 1.17),
    ("alp_Per", "Mirfak", 3.4054, 49.8612, 1.79),
    ("bet_Aur", "", 5.9921, 44.9474, 1.90),
    ("alp_UMi", "Polaris", 2.5303, 89.2641, 1.97),
    ("alp_Hya", "Alphard", 9.4598, -8.6586, 1.99),
    ("alp_Ari", "Hamal", 2.1196, 23.4624, 2.01),
    ("bet_Cet", "Diphda", 0.7265, -17.9866, 2.04),
    ("bet_And", "Mirach", 1.1622, 35.6206, 2.07),
    ("bet_UMi", "Kochab", 14.8451, 74.1555, 2.07),
    ("alp_Oph", "Rasalhague", 17.5822, 12.5600, 2.08),
    ("bet_Per", "Algol", 3.1361, 40.9556, 2.09),
    ("gam_And", "", 2.0650, 42.3297, 2.10),
    ("alp_CrB", "Alphecca", 15.5781, 26.7147, 2.22),
    ("gam_Dra", "Eltanin", 17.9434, 51.4889, 2.24),
    ("alp_Lup", "", 14.6987, -47.3882, 2.30),
    ("eps_Boo", "", 14.7498, 27.0742, 2.35),
    ("eta_Oph", "", 17.1729, -15.7249, 2.43),
    ("alp_Cep", "Alderamin", 21.3096, 62.5856, 2.45),
    ("alp_Cet", "", 3.0380, 4.0897, 2.54),
    ("alp_Lep", "", 5.5455, -17.8223, 2.58),
    ("gam_Crv", "", 12.2634, -17.5419, 2.58),
    ("bet_Lib", "", 15.2834, -9.3829, 2.61),
    ("alp_Ser", "", 15.7378, 6.4256, 2.63),
    ("alp_Col", "", 5.6608, -34.0741, 2.65),
    ("bet_Crv", "", 12.5731, -23.3968, 2.65),
    ("bet_Lup", "", 14.9756, -43.1339, 2.68),
    ("alp_Mus", "", 12.6195, -69.1356, 2.69),
    ("alp_Lib", "", 14.8480, -16.0418, 2.75),
    ("bet_Hyi", "", 0.4293, -77.2542, 2.82),
    ("bet_Ara", "", 17.4216, -55.5299, 2.84),
    ("alp_Ara", "", 17.5307, -49.8761, 2.85),
    ("alp_Hyi", "", 1.9795, -61.5699, 2.86),
)

STAR_BY_ID: dict[str, tuple[str, str, float, float, float]] = {
    s[0]: s for s in STAR_CATALOG
}

# 26 constellation stick-figure polylines (each entry: name -> list of star-id polylines)
CONSTELLATIONS: dict[str, list[list[str]]] = {
    "Crux": [
        ["alp_Cru", "gam_Cru"],
        ["bet_Cru", "del_Cru"],
    ],
    "Centaurus": [
        ["alp_Cen", "bet_Cen", "eps_Cen", "gam_Cen", "del_Cen"],
        ["eps_Cen", "zet_Cen", "eta_Cen", "kap_Cen"],
        ["zet_Cen", "the_Cen", "iot_Cen", "gam_Cen"],
        ["del_Cen", "lam_Cen"],
    ],
    "Carina": [
        ["alp_Car", "eps_Car", "iot_Car", "bet_Car", "ome_Car", "the_Car", "ups_Car", "bet_Car"],
    ],
    "Vela": [
        ["gam_Vel", "del_Vel", "kap_Vel", "phi_Vel", "mu_Vel", "psi_Vel", "lam_Vel", "gam_Vel"],
    ],
    "Puppis": [
        ["rho_Pup", "xi_Pup", "zet_Pup", "sig_Pup", "pi_Pup", "nu_Pup", "tau_Pup"],
        ["zet_Pup", "pi_Pup"],
    ],
    "Canis Major": [
        ["bet_CMa", "alp_CMa", "gam_CMa"],
        ["alp_CMa", "del_CMa", "eta_CMa"],
        ["del_CMa", "eps_CMa", "zet_CMa"],
    ],
    "Canis Minor": [
        ["alp_CMi", "bet_CMi"],
    ],
    "Orion": [
        ["alp_Ori", "lam_Ori", "gam_Ori", "del_Ori", "eps_Ori", "zet_Ori", "alp_Ori"],
        ["del_Ori", "bet_Ori", "kap_Ori", "zet_Ori"],
        ["eps_Ori", "iot_Ori"],
    ],
    "Taurus": [
        ["bet_Tau", "eps_Tau", "gam_Tau", "alp_Tau", "zet_Tau"],
        ["gam_Tau", "lam_Tau"],
        ["eps_Tau", "eta_Tau"],
    ],
    "Gemini": [
        ["alp_Gem", "eps_Gem", "mu_Gem"],
        ["bet_Gem", "del_Gem", "zet_Gem", "gam_Gem"],
        ["alp_Gem", "bet_Gem"],
        ["del_Gem", "xi_Gem"],
    ],
    "Leo": [
        ["eps_Leo", "zet_Leo", "gam_Leo", "eta_Leo", "alp_Leo", "the_Leo", "bet_Leo", "del_Leo", "gam_Leo"],
    ],
    "Virgo": [
        ["bet_Vir", "eta_Vir", "gam_Vir", "del_Vir", "eps_Vir"],
        ["gam_Vir", "alp_Vir", "zet_Vir", "del_Vir"],
    ],
    "Scorpius": [
        ["bet_Sco", "del_Sco", "pi_Sco"],
        ["del_Sco", "alp_Sco", "tau_Sco", "eps_Sco", "mu_Sco", "eta_Sco", "the_Sco", "iot_Sco", "kap_Sco", "lam_Sco", "ups_Sco"],
    ],
    "Sagittarius": [
        ["gam_Sgr", "del_Sgr", "lam_Sgr", "phi_Sgr", "sig_Sgr", "tau_Sgr", "zet_Sgr", "eps_Sgr", "gam_Sgr"],
        ["del_Sgr", "eps_Sgr"],
        ["del_Sgr", "phi_Sgr", "zet_Sgr"],
    ],
    "Grus": [
        ["gam_Gru", "alp_Gru", "del_Gru", "bet_Gru", "eps_Gru"],
        ["bet_Gru", "iot_Gru"],
    ],
    "Pavo": [
        ["alp_Pav", "bet_Pav", "del_Pav", "eps_Pav", "eta_Pav"],
        ["bet_Pav", "gam_Pav"],
    ],
    "Tucana": [
        ["alp_Tuc", "gam_Tuc", "bet_Tuc", "zet_Tuc", "eps_Tuc", "del_Tuc", "alp_Tuc"],
    ],
    "Phoenix": [
        ["alp_Phe", "eps_Phe", "bet_Phe", "del_Phe", "gam_Phe", "bet_Phe", "alp_Phe"],
    ],
    "Eridanus": [
        ["bet_Eri", "gam_Eri", "del_Eri", "eta_Eri", "tau4_Eri", "ups4_Eri", "the_Eri", "phi_Eri", "chi_Eri", "alp_Eri"],
    ],
    "Aquila": [
        ["zet_Aql", "del_Aql", "lam_Aql"],
        ["gam_Aql", "alp_Aql", "bet_Aql", "the_Aql"],
        ["alp_Aql", "del_Aql"],
    ],
    "Cygnus": [
        ["alp_Cyg", "gam_Cyg", "bet_Cyg"],
        ["del_Cyg", "gam_Cyg", "eps_Cyg", "zet_Cyg"],
    ],
    "Lyra": [
        ["alp_Lyr", "zet_Lyr", "del_Lyr", "gam_Lyr", "bet_Lyr", "zet_Lyr"],
    ],
    "Pegasus": [
        ["alp_And", "bet_Peg", "alp_Peg", "gam_Peg", "alp_And"],
        ["alp_Peg", "zet_Peg", "eps_Peg"],
        ["bet_Peg", "eta_Peg"],
    ],
    "Cassiopeia": [
        ["bet_Cas", "alp_Cas", "gam_Cas", "del_Cas", "eps_Cas"],
    ],
    "Ursa Major": [
        ["alp_UMa", "bet_UMa", "gam_UMa", "del_UMa", "alp_UMa"],
        ["del_UMa", "eps_UMa", "zet_UMa", "eta_UMa"],
    ],
    "Triangulum Australe": [
        ["alp_TrA", "bet_TrA", "gam_TrA", "alp_TrA"],
    ],
}


# ───────────────────────── astronomical math ───────────────────────────────


def _to_utc(when: dt.datetime | None) -> dt.datetime:
    if when is None:
        return dt.datetime.now(dt.timezone.utc)
    if when.tzinfo is None:
        return when.replace(tzinfo=dt.timezone.utc)
    return when.astimezone(dt.timezone.utc)


def julian_date(when: dt.datetime | None = None) -> float:
    """Compute exact Gregorian Julian Date for a datetime (UTC if naive)."""
    u = _to_utc(when)
    y = u.year
    m = u.month
    day_frac = (
        u.day
        + (u.hour + (u.minute + (u.second + u.microsecond / 1_000_000.0) / 60.0) / 60.0)
        / 24.0
    )
    if m <= 2:
        y -= 1
        m += 12
    a = y // 100
    b = 2 - a + (a // 4)
    return int(365.25 * (y + 4716)) + int(30.6001 * (m + 1)) + day_frac + b - 1524.5


def gmst_hours(jd: float) -> float:
    """Greenwich Mean Sidereal Time in hours [0, 24) (Meeus eq. 12.4)."""
    d = jd - 2451545.0
    t = d / 36525.0
    gmst_deg = (
        280.46061837
        + 360.98564736629 * d
        + 0.000387933 * t * t
        - (t * t * t) / 38710000.0
    )
    return (gmst_deg % 360.0) / 15.0


def local_sidereal_time(when: dt.datetime | None, lon_deg: float) -> float:
    """Local Sidereal Time in hours [0, 24) for longitude lon_deg (+East, -West)."""
    jd = julian_date(when)
    return (gmst_hours(jd) + lon_deg / 15.0) % 24.0


def equatorial_to_horizontal(
    ra_hours: float, dec_deg: float, lat_deg: float, lst_hours: float
) -> tuple[float, float]:
    """Convert equatorial (RA hours, Dec deg) to horizontal (Alt deg, Az deg).

    Azimuth is measured clockwise from True North: N=0, E=90, S=180, W=270.
    """
    ha_rad = math.radians(((lst_hours - ra_hours) % 24.0) * 15.0)
    dec_rad = math.radians(dec_deg)
    lat_rad = math.radians(lat_deg)

    sin_dec = math.sin(dec_rad)
    cos_dec = math.cos(dec_rad)
    sin_lat = math.sin(lat_rad)
    cos_lat = math.cos(lat_rad)
    cos_ha = math.cos(ha_rad)

    sin_alt = sin_dec * sin_lat + cos_dec * cos_lat * cos_ha
    sin_alt = max(-1.0, min(1.0, sin_alt))
    alt_deg = math.degrees(math.asin(sin_alt))

    y = -math.sin(ha_rad) * cos_dec
    x = sin_dec * cos_lat - cos_dec * sin_lat * cos_ha
    az_deg = math.degrees(math.atan2(y, x)) % 360.0
    return alt_deg, az_deg


def moon_position_and_phase(when: dt.datetime | None = None) -> dict[str, Any]:
    """Low-precision Jean Meeus geocentric lunar RA/Dec, phase, and illumination."""
    jd = julian_date(when)
    t = (jd - 2451545.0) / 36525.0

    # Fundamental arguments (degrees -> radians)
    l0 = (218.3164477 + 481267.88123421 * t) % 360.0
    d_el = math.radians((297.8501921 + 445267.1114034 * t) % 360.0)
    m_sun = math.radians((357.5291092 + 35999.0502909 * t) % 360.0)
    m_moon = math.radians((134.9633964 + 477198.8675055 * t) % 360.0)
    f_lat = math.radians((93.2720950 + 483202.0175233 * t) % 360.0)

    lam_deg = (
        l0
        + 6.288774 * math.sin(m_moon)
        + 1.274027 * math.sin(2.0 * d_el - m_moon)
        + 0.658314 * math.sin(2.0 * d_el)
        + 0.213618 * math.sin(2.0 * m_moon)
        - 0.185116 * math.sin(m_sun)
        - 0.114332 * math.sin(2.0 * f_lat)
    ) % 360.0
    beta_deg = (
        5.128122 * math.sin(f_lat)
        + 0.280602 * math.sin(m_moon + f_lat)
        + 0.277693 * math.sin(m_moon - f_lat)
        + 0.173237 * math.sin(2.0 * d_el - f_lat)
    )

    eps = math.radians(23.439291 - 0.0130042 * t)
    lam = math.radians(lam_deg)
    beta = math.radians(beta_deg)

    sin_dec = math.sin(beta) * math.cos(eps) + math.cos(beta) * math.sin(eps) * math.sin(lam)
    dec_deg = math.degrees(math.asin(max(-1.0, min(1.0, sin_dec))))
    ra_rad = math.atan2(
        math.sin(lam) * math.cos(eps) - math.tan(beta) * math.sin(eps),
        math.cos(lam),
    )
    ra_hours = (math.degrees(ra_rad) % 360.0) / 15.0

    # Solar ecliptic longitude for elongation & phase
    l_sun = (280.46646 + 36000.76983 * t) % 360.0
    lam_sun = (
        l_sun
        + 1.914602 * math.sin(m_sun)
        + 0.019993 * math.sin(2.0 * m_sun)
    ) % 360.0

    elong_deg = (lam_deg - lam_sun) % 360.0
    phase = elong_deg / 360.0
    illumination = (1.0 - math.cos(math.radians(elong_deg))) * 0.5
    names = (
        "New Moon",
        "Waxing Crescent",
        "First Quarter",
        "Waxing Gibbous",
        "Full Moon",
        "Waning Gibbous",
        "Last Quarter",
        "Waning Crescent",
    )
    phase_name = names[int(phase * 8.0 + 0.5) % 8]
    return {
        "ra_hours": ra_hours,
        "dec_deg": dec_deg,
        "phase": phase,
        "phase_name": phase_name,
        "illumination": illumination,
        "elongation_deg": elong_deg,
    }


def _galactic_to_equatorial(l_deg: float, b_deg: float) -> tuple[float, float]:
    """Convert J2000 galactic (l, b) degrees to equatorial (ra_hours, dec_deg)."""
    # IAU J2000 Galactic pole: RA_GP = 192.85948 deg, Dec_GP = +27.12825 deg, l_NCP = 122.93192 deg
    ra_gp = math.radians(192.85948)
    dec_gp = math.radians(27.12825)
    l_ncp = math.radians(122.93192)
    l_r = math.radians(l_deg)
    b_r = math.radians(b_deg)

    sin_dec = math.sin(dec_gp) * math.sin(b_r) + math.cos(dec_gp) * math.cos(b_r) * math.cos(l_ncp - l_r)
    dec_deg = math.degrees(math.asin(max(-1.0, min(1.0, sin_dec))))
    y = math.cos(b_r) * math.sin(l_ncp - l_r)
    x = math.cos(dec_gp) * math.sin(b_r) - math.sin(dec_gp) * math.cos(b_r) * math.cos(l_ncp - l_r)
    ra_deg = (math.degrees(math.atan2(y, x) + ra_gp)) % 360.0
    return ra_deg / 15.0, dec_deg


def _project_sky(
    alt_deg: float, az_deg: float, cx: float, cy: float, radius: float
) -> tuple[float, float]:
    """Stereographic zenith projection looking UP at the sky.

    N (az=0) at top, S (az=180) at bottom, E (az=90) at left, W (az=270) at right.
    """
    z_rad = math.radians(90.0 - alt_deg)
    r = radius * math.tan(z_rad * 0.5)
    az_rad = math.radians(az_deg)
    return cx - r * math.sin(az_rad), cy - r * math.cos(az_rad)


def _format_coord(lat: float, lon: float) -> str:
    ns = "N" if lat >= 0 else "S"
    ew = "E" if lon >= 0 else "W"
    return f"{abs(lat):.2f}°{ns} {abs(lon):.2f}°{ew}"


def _format_lst(lst_hours: float) -> str:
    h = int(lst_hours) % 24
    m = int((lst_hours - int(lst_hours)) * 60.0) % 60
    return f"{h:02d}h {m:02d}m"


# ─────────────────────── 1. render_star_chart ──────────────────────────────


def _draw_sky_star(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    mag: float,
    k: float,
    fill: int = 255,
) -> None:
    """Plot a star scaled by visual magnitude with crisp diffraction spikes."""
    if mag < 0.0:
        r = max(3.5, 4.8 * k)
        spike = max(7.0, 12.0 * k)
        diag = max(3.5, 5.5 * k)
        draw.ellipse([x - r, y - r, x + r, y + r], fill=fill)
        draw.line([x - spike, y, x + spike, y], fill=fill, width=max(1, round(1.4 * k)))
        draw.line([x, y - spike, x, y + spike], fill=fill, width=max(1, round(1.4 * k)))
        draw.line([x - diag, y - diag, x + diag, y + diag], fill=fill, width=1)
        draw.line([x - diag, y + diag, x + diag, y - diag], fill=fill, width=1)
    elif mag < 0.5:
        r = max(3.0, 4.0 * k)
        spike = max(6.0, 9.5 * k)
        draw.ellipse([x - r, y - r, x + r, y + r], fill=fill)
        draw.line([x - spike, y, x + spike, y], fill=fill, width=1)
        draw.line([x, y - spike, x, y + spike], fill=fill, width=1)
    elif mag < 1.5:
        r = max(2.2, 3.1 * k)
        draw.ellipse([x - r, y - r, x + r, y + r], fill=fill)
    elif mag < 2.3:
        r = max(1.6, 2.3 * k)
        draw.ellipse([x - r, y - r, x + r, y + r], fill=fill)
    elif mag < 3.1:
        r = max(1.1, 1.6 * k)
        draw.ellipse([x - r, y - r, x + r, y + r], fill=fill)
    else:
        xi, yi = round(x), round(y)
        draw.rectangle([xi, yi, xi + 1, yi + 1], fill=fill)


def _draw_sky_moon(
    img: Image.Image,
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    r: int,
    phase: float,
    lat: float,
    *,
    dark_sky: bool = False,
) -> None:
    """Draw a crisp lunar phase glyph on either a light atlas or dark sky disk."""
    cxi, cyi = round(cx), round(cy)
    w, h = img.size
    pix = img.load()
    bg = 0 if dark_sky else 255
    rim = 255 if dark_sky else 0
    # Mask background behind moon with a 2px halo so stars don't crowd it
    draw.ellipse([cxi - r - 2, cyi - r - 2, cxi + r + 2, cyi + r + 2], fill=bg)
    sign = -1 if lat < 0 else 1
    cos_p = math.cos(2.0 * math.pi * phase)
    for yy in range(-r, r + 1):
        hw = math.sqrt(max(0.0, r * r - yy * yy))
        py = cyi + yy
        if not (0 <= py < h):
            continue
        for xx in range(-r, r + 1):
            if abs(xx) > hw:
                continue
            bright = (xx > hw * cos_p) if phase < 0.5 else (xx < -hw * cos_p)
            px = cxi + sign * xx
            if 0 <= px < w:
                pix[px, py] = 255 if bright else 0
    draw.ellipse([cxi - r, cyi - r, cxi + r, cyi + r], outline=rim, width=2 if not dark_sky else 1)


def render_star_chart(
    width: int,
    *,
    lat: float,
    lon: float,
    place: str = "",
    when: dt.datetime | None = None,
    fonts: dict | None = None,
    dark_sky: bool = False,
) -> Image.Image:
    """Render a 1-bit circular celestial planisphere for (lat, lon, when).

    Defaults to crisp antique white-paper atlas mode (``dark_sky=False``) which
    avoids thermal dot-bloom and keeps small stars & labels razor-sharp on 203 dpi
    paper; pass ``dark_sky=True`` for an inverted black night-sky disk.
    """
    S = _make_sheet(width, fonts=fonts)
    W, M, k = S.W, S.M, S.k
    d = S.d

    sky_bg = 0 if dark_sky else 255
    sky_ink = 255 if dark_sky else 0

    when_utc = _to_utc(when)
    lst = local_sidereal_time(when_utc, lon)
    moon = moon_position_and_phase(when_utc)

    # ── Top editorial masthead ──
    S.y = S.s(8)
    S.rule(5, 3)
    S.rule(2, 10)

    f_kicker = S.f("mono", 14)
    hemi = "SOUTHERN HEMISPHERE" if lat < 0 else "NORTHERN HEMISPHERE"
    S.spaced(W / 2, S.y, f"CELESTIAL PLANISPHERE · {hemi}", f_kicker, track=2, anchor="m")
    S.y += S.s(22)

    title_str = place.upper().strip() if place.strip() else "NIGHT SKY ATLAS"
    f_title = _fit(S, "black", title_str, W - 2 * M, 34, 18)
    S.text(W / 2, S.y, title_str, f_title, fill=0, anchor="ma")
    S.y += round(f_title.size * 1.15) + S.s(6)

    # ── Planisphere disk geometry ──
    cardinal_pad = S.s(28)
    ring_gap = S.s(9)
    outer_r = int((W - 2 * M - 2 * cardinal_pad) / 2)
    sky_r = max(S.s(80), outer_r - ring_gap)
    cx = W / 2.0
    cy = S.y + cardinal_pad + outer_r
    S.ensure(cy + outer_r + cardinal_pad + S.s(220))

    # Double horizon engraved ring + degree ticks
    d.ellipse(
        [cx - outer_r, cy - outer_r, cx + outer_r, cy + outer_r],
        outline=0,
        width=max(2, S.s(3)),
    )
    d.ellipse(
        [cx - sky_r - S.s(2), cy - sky_r - S.s(2), cx + sky_r + S.s(2), cy + sky_r + S.s(2)],
        fill=sky_bg,
        outline=0,
        width=max(2, S.s(2.5)),
    )

    # Degree ticks around the outer horizon bezel (every 5°, bolder every 15°/30°)
    for deg in range(0, 360, 5):
        ang = math.radians(deg)
        # Same sky azimuth orientation (0=top, 90=left, 180=bottom, 270=right)
        ux = -math.sin(ang)
        uy = -math.cos(ang)
        if deg % 90 == 0:
            t_in = sky_r + S.s(2)
            t_out = outer_r + S.s(5)
            tw = max(2, S.s(2.5))
        elif deg % 30 == 0:
            t_in = sky_r + S.s(2)
            t_out = outer_r
            tw = max(1, S.s(2))
        elif deg % 15 == 0:
            t_in = sky_r + S.s(3)
            t_out = outer_r - S.s(1)
            tw = 1
        else:
            t_in = outer_r - S.s(4)
            t_out = outer_r
            tw = 1
        d.line(
            [cx + ux * t_in, cy + uy * t_in, cx + ux * t_out, cy + uy * t_out],
            fill=0,
            width=tw,
        )

    # Cardinal & intercardinal labels (looking UP: N top, S bottom, E left, W right)
    f_card = S.f("black", 18)
    f_inter = S.f("mono", 12)
    lbl_r = outer_r + S.s(16)
    for label, az_d, is_main in (
        ("N", 0, True),
        ("E", 90, True),
        ("S", 180, True),
        ("W", 270, True),
        ("NE", 45, False),
        ("SE", 135, False),
        ("SW", 225, False),
        ("NW", 315, False),
    ):
        ang = math.radians(az_d)
        lx = cx - lbl_r * math.sin(ang)
        ly = cy - lbl_r * math.cos(ang)
        if is_main:
            # Crisp inverted badge for main cardinals
            bw = S.s(13)
            bh = S.s(12)
            d.rectangle([lx - bw, ly - bh, lx + bw, ly + bh], fill=0)
            S.text(lx, ly - S.s(1), label, f_card, fill=255, anchor="mm")
        else:
            S.text(lx, ly, label, f_inter, fill=0, anchor="mm")

    # ── Stippled Galactic Plane / Milky Way ──
    pix = S.img.load()
    img_w, img_h = S.img.size
    # Deterministic lightweight LCG for natural organic stippling along galactic plane
    rng_state = 0x5EED1234
    for l_step in range(0, 360, 2):
        # Denser near Galactic Center (l ~ 0 / 360), lighter toward anticenter (l ~ 180)
        dist_gc = abs(((l_step + 180) % 360) - 180)
        n_dots = 9 if dist_gc < 55 else (6 if dist_gc < 115 else 3)
        for _ in range(n_dots):
            rng_state = (1103515245 * rng_state + 12345) & 0x7FFFFFFF
            u1 = (rng_state & 0xFFFF) / 65535.0
            rng_state = (1103515245 * rng_state + 12345) & 0x7FFFFFFF
            u2 = (rng_state & 0xFFFF) / 65535.0
            rng_state = (1103515245 * rng_state + 12345) & 0x7FFFFFFF
            u3 = (rng_state & 0xFFFF) / 65535.0
            l_val = l_step + (u1 - 0.5) * 2.4
            # Triangular distribution centered on b = 0° (±9°)
            b_val = (u2 + u3 - 1.0) * 10.0
            ra_h, dec_d = _galactic_to_equatorial(l_val, b_val)
            alt_d, az_d = equatorial_to_horizontal(ra_h, dec_d, lat, lst)
            if alt_d > 1.5:
                px, py = _project_sky(alt_d, az_d, cx, cy, sky_r)
                pxi, pyi = round(px), round(py)
                if 0 <= pxi < img_w and 0 <= pyi < img_h:
                    if (pxi - cx) ** 2 + (pyi - cy) ** 2 < (sky_r - 2) ** 2:
                        pix[pxi, pyi] = sky_ink

    # ── Subtle dotted Ecliptic arc ──
    eps_rad = math.radians(23.4393)
    sin_eps = math.sin(eps_rad)
    cos_eps = math.cos(eps_rad)
    for lam_d in range(0, 360, 2):
        lam_r = math.radians(lam_d)
        dec_d = math.degrees(math.asin(sin_eps * math.sin(lam_r)))
        ra_h = (math.degrees(math.atan2(math.sin(lam_r) * cos_eps, math.cos(lam_r))) % 360.0) / 15.0
        alt_d, az_d = equatorial_to_horizontal(ra_h, dec_d, lat, lst)
        if alt_d > 1.0:
            px, py = _project_sky(alt_d, az_d, cx, cy, sky_r)
            pxi, pyi = round(px), round(py)
            if 0 <= pxi < img_w and 0 <= pyi < img_h:
                if (pxi - cx) ** 2 + (pyi - cy) ** 2 < (sky_r - 2) ** 2:
                    pix[pxi, pyi] = sky_ink
                    if lam_d % 10 == 0 and pxi + 1 < img_w:
                        pix[pxi + 1, pyi] = sky_ink

    # ── Project all catalog stars ──
    visible_stars: dict[str, tuple[float, float, float, float, str]] = {}
    for sid, name, ra_h, dec_d, vmag in STAR_CATALOG:
        alt_d, az_d = equatorial_to_horizontal(ra_h, dec_d, lat, lst)
        if alt_d > 0.0:
            sx, sy = _project_sky(alt_d, az_d, cx, cy, sky_r)
            visible_stars[sid] = (sx, sy, alt_d, vmag, name)

    # ── Crisp dashed constellation stick-figure polylines ──
    dot_step = max(4.0, 4.8 * k)
    trim_end = max(5.0, 6.5 * k)
    for cname, polylines in CONSTELLATIONS.items():
        for poly in polylines:
            for a_id, b_id in zip(poly, poly[1:]):
                if a_id not in visible_stars or b_id not in visible_stars:
                    continue
                ax, ay, _, _, _ = visible_stars[a_id]
                bx, by, _, _, _ = visible_stars[b_id]
                dist = math.hypot(bx - ax, by - ay)
                if dist <= 2.0 * trim_end:
                    continue
                ux, uy = (bx - ax) / dist, (by - ay) / dist
                pos = trim_end
                end = dist - trim_end
                while pos <= end:
                    pxi = round(ax + ux * pos)
                    pyi = round(ay + uy * pos)
                    if 0 <= pxi < img_w and 0 <= pyi < img_h:
                        pix[pxi, pyi] = sky_ink
                        if not dark_sky and pxi + 1 < img_w and pyi + 1 < img_h:
                            pix[pxi + 1, pyi] = sky_ink
                    pos += dot_step

    # ── Subtle zenith crosshair at center ──
    z_arm = max(4, S.s(5))
    d.line([cx - z_arm, cy, cx - 1, cy], fill=sky_ink, width=1)
    d.line([cx + 1, cy, cx + z_arm, cy], fill=sky_ink, width=1)
    d.line([cx, cy - z_arm, cx, cy - 1], fill=sky_ink, width=1)
    d.line([cx, cy + 1, cx, cy + z_arm], fill=sky_ink, width=1)

    # ── Draw visible stars (faintest first so bright diffraction spikes sit on top) ──
    for sid, (sx, sy, alt_d, vmag, name) in sorted(
        visible_stars.items(), key=lambda kv: kv[1][3], reverse=True
    ):
        _draw_sky_star(d, sx, sy, vmag, k, fill=sky_ink)

    # ── Collision-aware labels for brightest stars & prominent constellations ──
    placed_boxes: list[tuple[float, float, float, float]] = []
    # Reserve bright star discs so labels never sit on top of stars
    for sid, (sx, sy, alt_d, vmag, _) in visible_stars.items():
        if vmag <= 2.3:
            sr = S.s(9) if vmag < 0.5 else (S.s(5.5) if vmag < 1.5 else S.s(4))
            placed_boxes.append((sx - sr, sy - sr, sx + sr, sy + sr))

    def _box_free(x0: float, y0: float, x1: float, y1: float) -> bool:
        # Must stay comfortably inside sky disk
        for bx, by in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)):
            if (bx - cx) ** 2 + (by - cy) ** 2 > (sky_r - S.s(5)) ** 2:
                return False
        for px0, py0, px1, py1 in placed_boxes:
            if not (x1 < px0 or x0 > px1 or y1 < py0 or y0 > py1):
                return False
        return True

    def _draw_sky_label(x0: float, y0: float, text: str, font, lw: float, lh: float) -> None:
        # Crisp matching halo behind label so Milky Way stipples never obscure text
        d.rectangle([x0 - 2, y0 - 1, x0 + lw + 2, y0 + lh + 1], fill=sky_bg)
        S.text(x0, y0, text, font, fill=sky_ink, anchor="la")
        placed_boxes.append((x0 - 3, y0 - 2, x0 + lw + 3, y0 + lh + 2))

    # ── Moon glyph if above horizon ──
    moon_alt, moon_az = equatorial_to_horizontal(moon["ra_hours"], moon["dec_deg"], lat, lst)
    if moon_alt > 0.0:
        mx, my = _project_sky(moon_alt, moon_az, cx, cy, sky_r)
        mr = max(6, S.s(9))
        _draw_sky_moon(S.img, d, mx, my, mr, moon["phase"], lat, dark_sky=dark_sky)
        placed_boxes.append((mx - mr - 4, my - mr - 4, mx + mr + 4, my + mr + 4))
        f_moon = S.f("mono", 12)
        mw = f_moon.getlength("MOON")
        mh = f_moon.size
        for ox, oy in ((mr + 5, -mh / 2), (-mr - 5 - mw, -mh / 2), (-mw / 2, mr + 4), (-mw / 2, -mr - 4 - mh)):
            bx0, by0 = mx + ox, my + oy
            if _box_free(bx0, by0, bx0 + mw, by0 + mh):
                _draw_sky_label(bx0, by0, "MOON", f_moon, mw, mh)
                break

    # Label top named stars (brightest first, prioritizing iconic beacons)
    f_star_lbl = S.f("bold", 14)
    star_candidates = [
        (vmag, sid, sx, sy, name)
        for sid, (sx, sy, alt_d, vmag, name) in visible_stars.items()
        if name and alt_d > 5.0 and (vmag <= 1.65 or sid in ("alp_UMi", "alp_Cru", "bet_Cru", "gam_Cru"))
    ]
    star_candidates.sort(key=lambda t: t[0])
    for vmag, sid, sx, sy, name in star_candidates[:18]:
        lw = f_star_lbl.getlength(name)
        lh = f_star_lbl.size
        pad = S.s(11) if vmag < 0.5 else S.s(8)
        for ox, oy in (
            (pad, -lh * 0.55),
            (-pad - lw, -lh * 0.55),
            (-lw / 2, pad),
            (-lw / 2, -pad - lh),
            (pad, pad * 0.7),
            (-pad - lw, -pad * 0.7 - lh),
        ):
            bx0, by0 = sx + ox, sy + oy
            if _box_free(bx0, by0, bx0 + lw, by0 + lh):
                _draw_sky_label(bx0, by0, name, f_star_lbl, lw, lh)
                break

    # Label prominent visible constellations (uppercase mono)
    f_con = S.f("mono", 12)
    priority_cons = (
        "Crux",
        "Orion",
        "Scorpius",
        "Centaurus",
        "Ursa Major",
        "Cassiopeia",
        "Cygnus",
        "Carina",
        "Sagittarius",
        "Canis Major",
        "Leo",
        "Taurus",
        "Pegasus",
    )
    for cname in priority_cons:
        polys = CONSTELLATIONS.get(cname, [])
        pts = []
        seen = set()
        for poly in polys:
            for sid in poly:
                if sid in visible_stars and sid not in seen:
                    seen.add(sid)
                    if visible_stars[sid][2] > 6.0:
                        pts.append((visible_stars[sid][0], visible_stars[sid][1]))
        if len(pts) < 3:
            continue
        gx = sum(p[0] for p in pts) / len(pts)
        gy = sum(p[1] for p in pts) / len(pts)
        lbl = cname.upper()
        lw = f_con.getlength(lbl)
        lh = f_con.size
        for ox, oy in (
            (-lw / 2, -lh / 2),
            (-lw / 2, S.s(12)),
            (-lw / 2, -lh - S.s(12)),
            (S.s(10), -lh / 2),
            (-lw - S.s(10), -lh / 2),
        ):
            bx0, by0 = gx + ox, gy + oy
            if _box_free(bx0, by0, bx0 + lw, by0 + lh):
                _draw_sky_label(bx0, by0, lbl, f_con, lw, lh)
                break

    # ── Editorial footer & mini magnitude legend ──
    S.y = cy + outer_r + cardinal_pad + S.s(8)
    S.rule(2, 10)

    # Compact magnitude legend bar (matching light/dark chart style)
    leg_h = S.s(32)
    if dark_sky:
        d.rectangle([M, S.y, W - M, S.y + leg_h], fill=0)
    else:
        d.rectangle([M, S.y, W - M, S.y + leg_h], fill=255, outline=0, width=max(2, S.s(2)))
    f_leg = S.f("mono", 13)
    ly = S.y + leg_h / 2.0
    x_cur = M + S.s(10)
    S.text(x_cur, ly, "MAG:", f_leg, fill=sky_ink, anchor="lm")
    x_cur += f_leg.getlength("MAG:") + S.s(12)
    for mag_val, mag_lbl in ((-0.5, "<0"), (0.9, "1"), (1.9, "2"), (2.8, "3")):
        _draw_sky_star(d, x_cur, ly, mag_val, k * 0.85, fill=sky_ink)
        x_cur += S.s(11)
        S.text(x_cur, ly, mag_lbl, f_leg, fill=sky_ink, anchor="lm")
        x_cur += f_leg.getlength(mag_lbl) + S.s(14)

    # Right side of legend: visible star count
    vis_str = f"{len(visible_stars)} STARS UP"
    if x_cur + f_leg.getlength(vis_str) + S.s(10) < W - M:
        S.text(W - M - S.s(10), ly, vis_str, f_leg, fill=sky_ink, anchor="rm")
    S.y += leg_h + S.s(12)

    # Editorial metadata rows
    place_tag = place.upper().strip() if place.strip() else "OBSERVER"
    coord_str = _format_coord(lat, lon)
    line1 = f"{place_tag}  ·  {coord_str}"
    f_meta_b = _fit(S, "bold", line1, W - 2 * M, 16, 11)
    S.text(W / 2, S.y, line1, f_meta_b, fill=0, anchor="ma")
    S.y += round(f_meta_b.size * 1.32)

    time_str = when_utc.strftime("%Y-%m-%d %H:%M UTC")
    line2 = f"{time_str}  ·  LST {_format_lst(lst)}"
    f_meta = _fit(S, "mono", line2, W - 2 * M, 14, 10)
    S.text(W / 2, S.y, line2, f_meta, fill=0, anchor="ma")
    S.y += round(f_meta.size * 1.35)

    illum_pct = round(moon["illumination"] * 100)
    moon_stat = f"ALT {round(moon_alt)}°" if moon_alt > 0 else "BELOW HORIZON"
    line3 = f"MOON: {moon['phase_name'].upper()} ({illum_pct}%)  ·  {moon_stat}"
    f_meta3 = _fit(S, "mono", line3, W - 2 * M, 13, 10)
    S.text(W / 2, S.y, line3, f_meta3, fill=0, anchor="ma")
    S.y += round(f_meta3.size * 1.45)

    S.rule(2, 4)
    S.rule(5, 10)
    return S.finish()


# ─────────────────────── 2. render_attractor_grayscale ─────────────────────
# Curated guaranteed-gorgeous strange attractor presets (verified rich density,
# wide spatial spread, never collapsing to fixed points or tiny cycles).

CLIFFORD_PRESETS: tuple[tuple[float, float, float, float], ...] = (
    (-1.4, 1.6, 1.0, 0.7),      # classic silk ribbon
    (-1.7, 1.8, -0.9, -0.4),    # sweeping dual-lobe nebula
    (-1.7, 1.3, -0.1, -1.2),    # folded origami butterfly
    (-1.8, -2.0, -0.5, -0.9),   # gothic cathedral arch
    (1.5, -1.8, 1.6, 0.9),      # braided silk vortex
    (-1.3, -1.3, -1.8, -1.9),   # lacy botanical lattice
    (1.7, 1.7, 0.6, 1.2),       # symmetric shell plume
    (-1.9, 1.8, -1.0, -0.7),    # swirling ink smoke
    (1.6, -1.5, -1.1, 1.4),     # twisted calligraphic wave
    (-1.5, 1.7, 1.2, -0.8),     # layered feathered fan
)

DEJONG_PRESETS: tuple[tuple[float, float, float, float], ...] = (
    (1.4, -2.3, 2.4, -2.1),         # iconic translucent veil
    (-2.24, 0.43, -0.65, -2.43),    # gossamer Bourke knot
    (2.01, -2.53, 1.61, -0.33),     # sweeping ink ribbon
    (-2.7, -0.09, -0.86, -2.2),     # dramatic smoky plume
    (-2.0, -2.0, -1.2, 2.0),        # geometric silk web
    (1.641, 1.902, 0.316, 1.525),   # swirling botanical flower
    (-0.827, -1.637, 1.659, -0.943),  # winged calligraphic plume
    (0.970, -1.899, 1.381, -1.506),   # flowing ribbon loop
    (-1.9, 1.9, -1.3, -1.6),          # layered smoke cloud
    (2.2, -1.8, -2.1, 1.5),           # intricate braided mesh
)


def render_attractor_grayscale(
    width: int,
    height: int,
    *,
    style: str = "clifford",
    seed: int = 7,
    iterations: int = 280000,
) -> Image.Image:
    """Render a Clifford or Peter de Jong strange attractor as an 8-bit 'L' image.

    Dark silky ink wisps on bright white paper (255 background, 0 peak density),
    ready to pass straight into dither.dither_image(..., method='atkinson').
    """
    if width <= 0 or height <= 0:
        raise ValueError(f"width and height must be positive, got {(width, height)}")

    style_key = style.lower().strip()
    if style_key == "clifford":
        presets = CLIFFORD_PRESETS
    elif style_key == "dejong":
        presets = DEJONG_PRESETS
    else:
        raise ValueError(f"Unknown attractor style '{style}'; expected 'clifford' or 'dejong'")

    a, b, c, d = presets[seed % len(presets)]

    sin = math.sin
    cos = math.cos
    x = 0.1
    y = 0.1

    # 1. Fast warmup pass to discard transients & measure exact attractor bounds
    warmup = 3500
    xmin = 1e9
    xmax = -1e9
    ymin = 1e9
    ymax = -1e9
    if style_key == "clifford":
        for i in range(warmup):
            nx = sin(a * y) + c * cos(a * x)
            ny = sin(b * x) + d * cos(b * y)
            x, y = nx, ny
            if i >= 100:
                if x < xmin:
                    xmin = x
                if x > xmax:
                    xmax = x
                if y < ymin:
                    ymin = y
                if y > ymax:
                    ymax = y
    else:
        for i in range(warmup):
            nx = sin(a * y) - cos(b * x)
            ny = sin(c * x) - cos(d * y)
            x, y = nx, ny
            if i >= 100:
                if x < xmin:
                    xmin = x
                if x > xmax:
                    xmax = x
                if y < ymin:
                    ymin = y
                if y > ymax:
                    ymax = y

    span_x = max(1e-6, xmax - xmin)
    span_y = max(1e-6, ymax - ymin)
    pad_frac = 0.06
    usable_w = width * (1.0 - 2.0 * pad_frac)
    usable_h = height * (1.0 - 2.0 * pad_frac)
    scale = min(usable_w / span_x, usable_h / span_y)
    ox = (width - span_x * scale) * 0.5 - xmin * scale
    oy = (height - span_y * scale) * 0.5 - ymin * scale

    # 2. Accumulate hit density in a flat array('I') buffer
    n_pix = width * height
    counts = array("I", [0]) * n_pix
    w_lim = width
    h_lim = height
    iters = max(1000, int(iterations))
    int_ = int

    if style_key == "clifford":
        for _ in range(iters):
            nx = sin(a * y) + c * cos(a * x)
            ny = sin(b * x) + d * cos(b * y)
            x = nx
            y = ny
            ix = int_(x * scale + ox)
            if 0 <= ix < w_lim:
                iy = int_(y * scale + oy)
                if 0 <= iy < h_lim:
                    counts[iy * w_lim + ix] += 1
    else:
        for _ in range(iters):
            nx = sin(a * y) - cos(b * x)
            ny = sin(c * x) - cos(d * y)
            x = nx
            y = ny
            ix = int_(x * scale + ox)
            if 0 <= ix < w_lim:
                iy = int_(y * scale + oy)
                if 0 <= iy < h_lim:
                    counts[iy * w_lim + ix] += 1

    max_c = max(counts)
    if max_c == 0:
        return Image.new("L", (width, height), 255)

    # 3. Log-density tone mapping with soft highlight/black-point stretch via LUT
    # Compute ~99.5th percentile of nonzero hits so rare hotspot spikes don't wash out wisps.
    cap = min(max_c, 65535)
    hist = [0] * (cap + 1)
    nonzero = 0
    for cnt in counts:
        if cnt:
            nonzero += 1
            hist[cnt if cnt <= cap else cap] += 1

    target = max(1, int(nonzero * 0.995))
    acc = 0
    p995 = cap
    for idx in range(1, cap + 1):
        acc += hist[idx]
        if acc >= target:
            p995 = idx
            break

    denom = math.log1p(max(2, p995))
    lut = bytearray(cap + 1)
    lut[0] = 255
    log1p = math.log1p
    for cnt in range(1, cap + 1):
        t = log1p(cnt) / denom
        if t > 1.0:
            t = 1.0
        # Gentle contrast curve for velvety dark ribbons on pure white paper
        val = int(255.0 * (1.0 - (t ** 0.88)))
        if val < 0:
            val = 0
        elif val > 255:
            val = 255
        lut[cnt] = val

    out = bytearray(n_pix)
    if max_c <= cap:
        for idx, cnt in enumerate(counts):
            out[idx] = lut[cnt]
    else:
        for idx, cnt in enumerate(counts):
            out[idx] = lut[cnt] if cnt <= cap else 0

    return Image.frombytes("L", (width, height), bytes(out))


# ─────────────────────── 3. render_sundial ─────────────────────────────────

_ROMAN_HOURS = {
    6: "VI",
    7: "VII",
    8: "VIII",
    9: "IX",
    10: "X",
    11: "XI",
    12: "XII",
    13: "I",
    14: "II",
    15: "III",
    16: "IV",
    17: "V",
    18: "VI",
}


def sundial_hour_angle(hour_offset: float, lat_deg: float) -> float:
    """Exact horizontal sundial hour-line angle in degrees from the noon line.

    Equation: theta = atan(sin(|lat|) * tan(15 deg * h)) for h in [-6, +6].
    Returns negative angles for h < 0 and positive angles for h > 0, with exact
    limits +-90 deg at h = +-6.
    """
    if abs(hour_offset) >= 6.0:
        return math.copysign(90.0, hour_offset)
    sin_lat = math.sin(math.radians(abs(lat_deg)))
    tan_h = math.tan(math.radians(15.0 * hour_offset))
    return math.degrees(math.atan(sin_lat * tan_h))


def _draw_compass_rose(
    S, cx: float, cy: float, r: float, *, south_up: bool
) -> None:
    """Draw a tiny engraved compass rose aligned with the dial orientation."""
    d = S.d
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=0, width=1)
    # 4-point star
    arm = r * 0.82
    w = r * 0.22
    # Top pointer (solid black)
    d.polygon([(cx, cy - arm), (cx + w, cy), (cx, cy)], fill=0)
    d.polygon([(cx, cy - arm), (cx - w, cy), (cx, cy)], outline=0, fill=255)
    # Bottom pointer
    d.polygon([(cx, cy + arm), (cx - w, cy), (cx, cy)], fill=0)
    d.polygon([(cx, cy + arm), (cx + w, cy), (cx, cy)], outline=0, fill=255)
    # Horizontal crossbars
    d.line([cx - arm * 0.85, cy, cx + arm * 0.85, cy], fill=0, width=1)
    f_c = S.f("bold", 12)
    if south_up:
        top_l, bot_l, left_l, right_l = "S", "N", "E", "W"
    else:
        top_l, bot_l, left_l, right_l = "N", "S", "W", "E"
    pad = r + S.s(9)
    S.text(cx, cy - pad, top_l, f_c, fill=0, anchor="mm")
    S.text(cx, cy + pad, bot_l, f_c, fill=0, anchor="mm")
    S.text(cx - pad, cy, left_l, f_c, fill=0, anchor="mm")
    S.text(cx + pad, cy, right_l, f_c, fill=0, anchor="mm")


def render_sundial(
    width: int,
    *,
    lat: float,
    place: str = "",
    fonts: dict | None = None,
) -> Image.Image:
    """Render a true latitude-calibrated foldable horizontal paper sundial ('1' mode).

    Supports both Southern Hemisphere (lat < 0: align top edge TRUE SOUTH,
    shadow sweeps counter-clockwise from morning right to afternoon left) and
    Northern Hemisphere (lat > 0: align top edge TRUE NORTH, shadow sweeps
    clockwise from morning left to afternoon right).
    Includes a matching cut-and-fold right-triangle gnomon of exact angle |lat|
    with dashed valley-fold glue tab and 3-step instructions.
    """
    S = _make_sheet(width, fonts=fonts)
    W, M, k = S.W, S.M, S.k
    d = S.d

    is_south = lat < 0.0
    abs_lat = abs(lat)
    # Effective gnomon angle for physical geometry (keeps extreme polar/equator builds drawable)
    gnomon_deg = max(5.0, min(80.0, abs_lat))
    hemi_word = "TRUE SOUTH" if is_south else "TRUE NORTH"
    hemi_short = "S" if is_south else "N"

    # ── Outer specimen frame top ──
    S.y = S.s(8)
    S.rule(5, 3)
    S.rule(2, 10)

    f_kicker = S.f("mono", 13)
    cal_str = f"CALIBRATED FOR {abs_lat:.1f}°{hemi_short}"
    if place.strip():
        cal_str = f"{place.strip().upper()}  ·  {cal_str}"
    S.spaced(W / 2, S.y, cal_str, _fit(S, "mono", cal_str, W - 2 * M, 13, 9), track=1, anchor="m")
    S.y += S.s(20)

    f_title = _fit(S, "black", "HORIZONTAL SUNDIAL", W - 2 * M, 32, 18)
    S.text(W / 2, S.y, "HORIZONTAL SUNDIAL", f_title, fill=0, anchor="ma")
    S.y += round(f_title.size * 1.12) + S.s(8)

    # ── Alignment banner ──
    align_txt = f"▲  POINT THIS EDGE {hemi_word}  ▲"
    bar_h = S.s(30)
    d.rectangle([M, S.y, W - M, S.y + bar_h], fill=0)
    f_align = _fit(S, "mono", align_txt, W - 2 * M - S.s(16), 15, 10)
    S.text(W / 2, S.y + bar_h / 2 - S.s(1), align_txt, f_align, fill=255, anchor="mm")
    S.y += bar_h + S.s(12)

    # ── Dial plate engraved frame ──
    plate_x0 = M
    plate_x1 = W - M
    plate_top = S.y
    plate_w = plate_x1 - plate_x0

    pad_in = S.s(18)
    dial_r = int((plate_w - 2 * pad_in) / 2)
    outer_ring_r = dial_r
    num_ring_r = dial_r - S.s(26)
    tick_ring_r = dial_r - S.s(46)
    inner_hub_r = S.s(22)

    cx = W / 2.0
    # Origin O sits near bottom of semicircular dial
    origin_y = plate_top + S.s(22) + outer_ring_r
    plate_bot = origin_y + S.s(54)
    S.ensure(plate_bot + S.s(40))

    # Engraved double border around dial plate (solid outer scissor cut)
    d.rectangle([plate_x0, plate_top, plate_x1, plate_bot], outline=0, width=max(3, S.s(4)))
    ins = S.s(7)
    d.rectangle([plate_x0 + ins, plate_top + ins, plate_x1 - ins, plate_bot - ins], outline=0, width=max(2, S.s(2)))

    # Decorative corner squares
    cs = S.s(7)
    for rx, ry in (
        (plate_x0 + ins, plate_top + ins),
        (plate_x1 - ins - cs, plate_top + ins),
        (plate_x0 + ins, plate_bot - ins - cs),
        (plate_x1 - ins - cs, plate_bot - ins - cs),
    ):
        d.rectangle([rx, ry, rx + cs, ry + cs], fill=0)

    # Semicircular concentric arcs (bold strokes for 203-dpi thermal clarity)
    for rad, lw in ((outer_ring_r, max(3, S.s(4))), (tick_ring_r, max(2, S.s(3))), (inner_hub_r, max(2, S.s(2.5)))):
        d.arc([cx - rad, origin_y - rad, cx + rad, origin_y + rad], start=180, end=360, fill=0, width=lw)
    # Crisp outer double bezel
    r_sub = outer_ring_r - S.s(6)
    d.arc([cx - r_sub, origin_y - r_sub, cx + r_sub, origin_y + r_sub], start=180, end=360, fill=0, width=max(2, S.s(2)))

    # Baseline across 6 AM — O — 6 PM
    d.line([cx - outer_ring_r, origin_y, cx + outer_ring_r, origin_y], fill=0, width=max(3, S.s(3.5)))

    # Compute gnomon base length L (also drawn as mounting slot along noon line)
    max_gnomon_h = W * 0.56
    base_len = float(tick_ring_r - S.s(6))
    tan_lat = math.tan(math.radians(gnomon_deg))
    if base_len * tan_lat > max_gnomon_h:
        base_len = max_gnomon_h / tan_lat
    base_len = max(float(S.s(90)), min(base_len, float(W - 2 * M - S.s(40))))
    gnomon_h = base_len * tan_lat

    # Hour lines (-6..+6) and half-hour ticks (-5.5..+5.5)
    dir_sign = -1.0 if is_south else 1.0

    # Half-hour ticks first (bold 2px strokes between tick_ring_r and outer_ring_r)
    for half_idx in range(-11, 12, 2):
        h_off = half_idx * 0.5
        theta_deg = sundial_hour_angle(h_off, lat)
        phi = math.radians(dir_sign * theta_deg)
        ux, uy = math.sin(phi), -math.cos(phi)
        r0 = tick_ring_r
        r1 = tick_ring_r + S.s(11)
        d.line([cx + ux * r0, origin_y + uy * r0, cx + ux * r1, origin_y + uy * r1], fill=0, width=max(2, S.s(2)))

    # Full hour lines & bold Roman numerals
    f_num = S.f("bold", 20)
    for h_off in range(-6, 7):
        theta_deg = sundial_hour_angle(float(h_off), lat)
        phi = math.radians(dir_sign * theta_deg)
        ux, uy = math.sin(phi), -math.cos(phi)
        is_noon = h_off == 0
        is_major = (h_off % 3 == 0)
        r_start = inner_hub_r
        r_end = tick_ring_r if not is_major else tick_ring_r + S.s(6)
        lw = max(3, S.s(3.5)) if is_major else max(2, S.s(2.4))
        if not is_noon:
            d.line(
                [cx + ux * r_start, origin_y + uy * r_start, cx + ux * r_end, origin_y + uy * r_end],
                fill=0,
                width=lw,
            )
        # Outer tick mark
        d.line(
            [cx + ux * (outer_ring_r - S.s(5)), origin_y + uy * (outer_ring_r - S.s(5)),
             cx + ux * (outer_ring_r - S.s(12)), origin_y + uy * (outer_ring_r - S.s(12))],
            fill=0,
            width=lw,
        )

        # Bold Roman numeral centered cleanly in chapter ring
        hour_24 = 12 + h_off
        roman = _ROMAN_HOURS[hour_24]
        nr = (outer_ring_r - S.s(6) + tick_ring_r) * 0.5
        nx = cx + ux * nr
        ny = origin_y + uy * nr
        if abs(h_off) == 6:
            ny -= S.s(13)
            nx += (-S.s(5) if ux > 0 else S.s(5))
        S.text(nx, ny, roman, f_num, fill=0, anchor="mm")

    # Bold gnomon mounting slot along the noon line (O -> O + base_len toward top)
    slot_w = max(4, S.s(4.5))
    slot_top = origin_y - min(base_len, float(tick_ring_r))
    d.rectangle([cx - slot_w / 2, slot_top, cx + slot_w / 2, origin_y], fill=0)

    # Decorative sunburst rosette at origin O
    for deg in range(195, 360, 15):
        ang = math.radians(deg)
        r_ray = inner_hub_r - S.s(3)
        d.line(
            [cx, origin_y, cx + r_ray * math.cos(ang), origin_y + r_ray * math.sin(ang)],
            fill=0,
            width=max(2, S.s(1.6)),
        )
    d.ellipse([cx - S.s(6), origin_y - S.s(6), cx + S.s(6), origin_y + S.s(6)], fill=0)
    d.ellipse([cx - S.s(2), origin_y - S.s(2), cx + S.s(2), origin_y + S.s(2)], fill=255)

    # Origin marker & AM / PM side labels below baseline
    f_sub = S.f("bold", 13)
    f_small = S.f("bold", 12)
    left_ampm = "AFTERNOON (PM)" if is_south else "MORNING (AM)"
    right_ampm = "MORNING (AM)" if is_south else "AFTERNOON (PM)"
    S.text(plate_x0 + S.s(16), origin_y + S.s(13), left_ampm, f_small, fill=0, anchor="la")
    S.text(plate_x1 - S.s(16), origin_y + S.s(13), right_ampm, f_small, fill=0, anchor="ra")
    S.text(cx, origin_y + S.s(13), "O · GNOMON FOOT", f_sub, fill=0, anchor="ma")
    sweep_txt = "SHADOW SWEEPS COUNTER-CLOCKWISE" if is_south else "SHADOW SWEEPS CLOCKWISE"
    S.text(cx, origin_y + S.s(32), sweep_txt, _fit(S, "mono", sweep_txt, plate_w - S.s(36), 13, 10), fill=0, anchor="ma")

    # Small compass rose tucked cleanly inside upper-left corner of plate
    rose_r = S.s(19)
    _draw_compass_rose(S, plate_x0 + S.s(42), plate_top + S.s(42), rose_r, south_up=is_south)

    # ── Scissor cut separator between dial plate and gnomon ──
    S.y = plate_bot + S.s(16)
    _draw_dashed_line(d, M, S.y + S.s(8), W - M, S.y + S.s(8), dash=S.s(8), gap=S.s(6), fill=0, width=max(1, S.s(2)))
    cut_lbl = " CUT SOLID LINES  ·  FOLD ON DASHES "
    f_cut = _fit(S, "mono", cut_lbl, W - 2 * M - S.s(20), 12, 9)
    cw = f_cut.getlength(cut_lbl)
    d.rectangle([W / 2 - cw / 2 - S.s(4), S.y, W / 2 + cw / 2 + S.s(4), S.y + S.s(18)], fill=255)
    S.text(W / 2, S.y + S.s(8), cut_lbl, f_cut, fill=0, anchor="mm")
    S.y += S.s(26)

    # ── Cut-and-fold right-triangle gnomon (exact angle = |lat|) ──
    f_ghdr = S.f("bold", 15)
    S.text(W / 2, S.y, f"FOLDABLE GNOMON  (EXACT ANGLE {abs_lat:.1f}°)", f_ghdr, fill=0, anchor="ma")
    S.y += S.s(24)

    tab_h = S.s(28)
    # Vertices: A = left acute corner (angle = gnomon_deg, aligns with origin O)
    #           B = right-angle corner (at A + base_len)
    #           C = top apex directly above B (height = gnomon_h)
    ax = (W - base_len) * 0.5
    bx = ax + base_len
    cy_top = S.y + S.s(8)
    by = cy_top + gnomon_h
    ay = by
    tab_y = by + tab_h
    S.ensure(tab_y + S.s(170))

    # Light diagonal hatch inside glue tab so it's unmistakably a fold-under tab
    pix = S.img.load()
    t_inset = S.s(10)
    tx0, tx1 = int(ax + t_inset), int(bx - t_inset)
    for yy in range(int(by) + 2, int(tab_y) - 1):
        for xx in range(tx0, tx1 + 1):
            if (xx + yy) % max(4, S.s(6)) == 0:
                pix[xx, yy] = 0

    # Solid scissor-cut outer perimeter of gnomon + trapezoidal glue tab
    cut_w = max(3, S.s(4))
    # Triangle hypotenuse A -> C, vertical back edge C -> B
    d.line([ax, ay, bx, cy_top], fill=0, width=cut_w)
    d.line([bx, cy_top, bx, by], fill=0, width=cut_w)
    # Glue tab solid cut edges (trapezoid below A-B)
    d.line([ax, ay, ax + t_inset, tab_y], fill=0, width=cut_w)
    d.line([ax + t_inset, tab_y, bx - t_inset, tab_y], fill=0, width=cut_w)
    d.line([bx - t_inset, tab_y, bx, by], fill=0, width=cut_w)

    # Dashed valley-fold line along base A — B
    _draw_dashed_line(d, ax, ay, bx, by, dash=S.s(8), gap=S.s(5), fill=0, width=max(2, S.s(3)))

    # Right-angle square marker at B
    sq = min(S.s(14), max(S.s(6), int(gnomon_h * 0.25)))
    d.rectangle([bx - sq, by - sq, bx, by], outline=0, width=max(2, S.s(2)))

    # Angle arc at vertex A showing exact |lat|
    arc_r = min(S.s(36), max(S.s(16), int(base_len * 0.22)))
    d.arc(
        [ax - arc_r, ay - arc_r, ax + arc_r, ay + arc_r],
        start=360 - gnomon_deg,
        end=360,
        fill=0,
        width=max(2, S.s(2.5)),
    )
    f_ang = S.f("bold", 15)
    if gnomon_h > S.s(38):
        ang_mid = math.radians(gnomon_deg * 0.45)
        lx = ax + (arc_r + S.s(18)) * math.cos(ang_mid)
        ly = ay - (arc_r + S.s(18)) * math.sin(ang_mid)
        S.text(lx, ly, f"{abs_lat:.1f}°", f_ang, fill=0, anchor="lm")
    else:
        S.text(ax + arc_r + S.s(6), ay - S.s(14), f"{abs_lat:.1f}°", f_ang, fill=0, anchor="lm")

    # White knockout label inside glue tab
    tab_lbl = "VALLEY FOLD 90° · GLUE TAB"
    f_tab = _fit(S, "bold", tab_lbl, max(S.s(60), base_len - 2 * t_inset - S.s(12)), 13, 9)
    tw = f_tab.getlength(tab_lbl)
    th = f_tab.size
    tmid_x = (ax + bx) * 0.5
    tmid_y = (by + tab_y) * 0.5
    d.rectangle([tmid_x - tw / 2 - S.s(4), tmid_y - th / 2 - S.s(2),
                 tmid_x + tw / 2 + S.s(4), tmid_y + th / 2 + S.s(2)], fill=255)
    S.text(tmid_x, tmid_y, tab_lbl, f_tab, fill=0, anchor="mm")

    # Small vertex callouts
    S.text(ax - S.s(8), ay, "O", S.f("bold", 16), fill=0, anchor="rm")
    if gnomon_h > S.s(65):
        S.text(bx - S.s(10), cy_top + gnomon_h * 0.58, "STYLE", S.f("bold", 13), fill=0, anchor="rm")
        S.text(bx - S.s(10), cy_top + gnomon_h * 0.58 + S.s(16), f"{abs_lat:.1f}°", S.f("bold", 13), fill=0, anchor="rm")

    # ── Concise 3-step fold instructions ──
    S.y = tab_y + S.s(16)
    S.rule(2, 10)
    f_step_h = S.f("bold", 14)
    S.spaced(M, S.y, "ASSEMBLY INSTRUCTIONS", f_step_h, track=2, anchor="l")
    S.y += S.s(22)

    f_step = S.f("sans", 17)
    lh = round(f_step.size * 1.28)
    steps = (
        "1. Cut out the dial plate and gnomon along solid outer lines.",
        "2. Fold the glue tab 90° on the dashed line and stand the gnomon upright on the O–XII noon slot (O at the acute corner).",
        f"3. Set flat in sunlight, point the arrow {hemi_word}, and read solar time from the shadow edge.",
    )
    for step in steps:
        for line in S.wrap(step, f_step, W - 2 * M):
            S.text(M, S.y, line, f_step, fill=0, anchor="la")
            S.y += lh
        S.y += S.s(4)

    S.y += S.s(4)
    S.rule(2, 4)
    S.rule(5, 10)
    return S.finish()
