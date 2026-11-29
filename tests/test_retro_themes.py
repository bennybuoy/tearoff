"""Unit tests for retro visual themes (dotmatrix, typewriter, mac84, teletext, victorian)."""

from __future__ import annotations

import os
import sys

import pytest

SCRIPTS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "skills", "tearoff", "scripts"))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import briefing
import retro_themes
import widgets


def test_retro_themes_registered_in_briefing():
    for name in retro_themes.RETRO_THEMES:
        assert name in briefing.THEMES


@pytest.mark.parametrize("theme", retro_themes.RETRO_THEMES)
@pytest.mark.parametrize("width", [576, 384])
def test_retro_theme_renders_at_80mm_and_58mm(theme, width):
    spec = {
        "date": "2026-11-29",
        "theme": theme,
        "widgets": [
            {"type": "title", "text": f"TEST {theme.upper()}", "sub": "RETRO SPECIMEN"},
            {"type": "heading", "text": "SECTION ONE"},
            {"type": "checklist", "items": ["First item", "Second item"], "style": "box"},
            {"type": "signoff", "text": "Signed.", "stamp": theme.upper()},
        ],
    }
    jobs = widgets.render_spec(spec, width=width, theme=theme)
    assert len(jobs) == 1
    img = jobs[0]
    assert img.mode == "1"
    assert img.size[0] == width
    assert img.size[1] > 200
    # Must contain both black ink and white background
    hist = img.histogram()
    assert hist[0] > 500
    assert hist[255] > 500


def test_retro_themes_produce_visibly_distinct_bitmaps():
    spec_base = {
        "date": "2026-11-29",
        "widgets": [
            {"type": "title", "text": "HELLO WORLD", "sub": "COMPARE"},
            {"type": "heading", "text": "NOTES"},
            {"type": "text", "text": "Same content, completely different retro personality."},
        ],
    }
    rendered = {}
    for theme in ("editorial",) + retro_themes.RETRO_THEMES:
        img = widgets.render_spec(dict(spec_base, theme=theme), width=576, theme=theme)[0]
        rendered[theme] = (img.size, img.tobytes())
    # Every single theme must produce a unique rendered bitmap
    assert len(set(rendered.values())) == len(rendered)


def test_dotmatrix_tractor_opt_in(monkeypatch):
    spec = {
        "date": "2026-11-29",
        "theme": "dotmatrix",
        "widgets": [{"type": "title", "text": "FX-80", "sub": "FULL WIDTH"}],
    }
    monkeypatch.delenv("TEAROFF_DOTMATRIX_TRACTOR", raising=False)
    s_default = briefing.Sheet(576, 200, theme="dotmatrix")
    assert s_default.M == s_default.s(14)
    img_default = widgets.render_spec(spec, width=576, theme="dotmatrix")[0]

    monkeypatch.setenv("TEAROFF_DOTMATRIX_TRACTOR", "1")
    s_tractor = briefing.Sheet(576, 200, theme="dotmatrix")
    assert s_tractor.M == s_tractor.s(50)
    img_tractor = widgets.render_spec(spec, width=576, theme="dotmatrix")[0]
    assert img_default.tobytes() != img_tractor.tobytes()
