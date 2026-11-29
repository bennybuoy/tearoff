import json
import random
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

import pytest
from PIL import Image

REPO = Path(__file__).resolve().parent.parent
SCRIPTS = REPO / "skills" / "tearoff" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import briefing  # noqa: E402
import dither  # noqa: E402
import markdown_strip  # noqa: E402
import widgets  # noqa: E402
import widgets_extra  # noqa: E402


def _ink_fraction(img: Image.Image) -> float:
    """Return fraction of black pixels (0..1) in a 1-bit Pillow image."""
    w, h = img.size
    if w == 0 or h == 0:
        return 0.0
    # Convert to L so pixel values are unambiguously 0 or 255 across Pillow versions.
    raw = img.convert("L").tobytes()
    black = raw.count(0)
    return black / (w * h)


def _assert_valid_strip(img: Image.Image, expected_width: int, min_h: int = 30):
    assert img.mode == "1"
    assert img.size[0] == expected_width
    assert img.size[1] >= min_h
    ink = _ink_fraction(img)
    assert 0.005 < ink < 0.95, f"Unexpected ink density {ink:.4f} for {img.size}"


# ─────────────────────── 1. dither.py tests ─────────────────────────────────


@pytest.mark.parametrize("method", ["atkinson", "bayer", "floyd", "threshold"])
def test_dither_all_methods_shape_mode_and_binary_output(method):
    src = Image.linear_gradient("L").resize((128, 96))
    out = dither.dither_image(src, method=method, contrast=1.15)
    assert out.mode == "1"
    assert out.size == (128, 96)
    vals = set(out.convert("L").tobytes())
    assert vals == {0, 255}
    ink = _ink_fraction(out)
    assert 0.25 < ink < 0.75


def test_dither_preserves_solid_black_and_solid_white():
    black = Image.new("L", (64, 64), 0)
    white = Image.new("L", (64, 64), 255)
    for method in ("atkinson", "bayer", "floyd", "threshold"):
        ob = dither.dither_image(black, method=method)
        ow = dither.dither_image(white, method=method)
        assert _ink_fraction(ob) == 1.0
        assert _ink_fraction(ow) == 0.0


def test_bayer_dither_4x4_and_8x8_and_invalid_size():
    grad = Image.linear_gradient("L").resize((128, 128))
    b4 = dither.bayer_dither(grad, size=4)
    b8 = dither.bayer_dither(grad, size=8)
    assert b4.mode == "1" and b4.size == (128, 128)
    assert b8.mode == "1" and b8.size == (128, 128)
    assert b4.tobytes() != b8.tobytes()
    with pytest.raises(ValueError, match="2, 4, or 8"):
        dither.bayer_dither(grad, size=3)


def test_dither_rgb_input_and_invalid_method():
    rgb = Image.new("RGB", (48, 32), (120, 140, 160))
    out = dither.atkinson_dither(rgb, contrast=1.1)
    assert out.mode == "1" and out.size == (48, 32)
    with pytest.raises(ValueError, match="Unknown dither method"):
        dither.dither_image(rgb, method="does_not_exist")


def test_atkinson_dither_576x576_speed():
    photo = Image.radial_gradient("L").resize((576, 576))
    t0 = time.perf_counter()
    out = dither.atkinson_dither(photo, contrast=1.15)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert out.mode == "1"
    assert out.size == (576, 576)
    assert elapsed_ms < 250.0, f"atkinson_dither took {elapsed_ms:.1f} ms (> 250 ms)"


# ─────────────────────── 2. markdown_strip.py tests ─────────────────────────


def test_markdown_strip_inline_formatting():
    raw = (
        "Check **bold**, *italic*, ***both***, `inline_code`, "
        "[Tearoff](https://example.com), ![logo](img.png), ~~old~~, "
        "and keep snake_case_var intact."
    )
    cleaned = markdown_strip.strip_inline(raw)
    assert "**" not in cleaned
    assert "~~" not in cleaned
    assert "https://example.com" not in cleaned
    assert "Tearoff" in cleaned
    assert "logo" in cleaned
    assert "inline_code" in cleaned
    assert "snake_case_var" in cleaned


def test_markdown_to_spec_all_blocks_and_cut_toggle():
    md = """\
# Morning Plan

## Priorities

- [ ] Ship **dither.py**
- [x] Verify `snake_case` tests

### Notes

- First *bullet* with [a link](https://example.com)
- Second bullet

1. Step one
2. Step two

> Measure twice, print once.
> — Ben

> [!NOTE]
> Paper roll is 80 mm wide.

```python
def hello():
    return "world"
```

| File | Lines | Status |
| --- | ---: | --- |
| dither.py | 140 | ok |
| extra.py | 420 | ok |

---

# Second Section

Closing paragraph with **no raw stars**.
"""
    spec_cut = markdown_strip.markdown_to_spec(md, date="2026-11-29", cut_on_hr=True)
    types_cut = [w["type"] for w in spec_cut["widgets"]]

    assert spec_cut["date"] == "2026-11-29"
    assert types_cut[0] == "title"
    assert spec_cut["widgets"][0]["text"] == "Morning Plan"
    assert spec_cut["widgets"][0]["sub"] == "2026-11-29"
    assert "heading" in types_cut
    assert "checklist" in types_cut
    assert "quote" in types_cut
    assert "callout" in types_cut
    assert "table" in types_cut
    assert "cut" in types_cut

    # Second H1 becomes a heading (bar), not a second title
    assert types_cut.count("title") == 1
    second_h1 = [w for w in spec_cut["widgets"]
                 if w["type"] == "heading" and w["text"] == "SECOND SECTION"]
    assert len(second_h1) == 1 and second_h1[0]["style"] == "bar"

    # Checklist grouped properly with inline markers stripped
    chk = next(w for w in spec_cut["widgets"] if w["type"] == "checklist")
    assert chk["items"] == ["Ship dither.py", "[done] Verify snake_case tests"]

    # Quote attribution parsed
    q = next(w for w in spec_cut["widgets"] if w["type"] == "quote")
    assert q["text"] == "Measure twice, print once."
    assert q["by"] == "Ben"

    # Admonition converted to callout
    co = next(w for w in spec_cut["widgets"] if w["type"] == "callout")
    assert co["label"] == "NOTE"
    assert "80 mm" in co["text"]

    # Code lines rendered as monospace text widgets without collapsing lines
    mono_texts = [w["text"] for w in spec_cut["widgets"]
                  if w["type"] == "text" and w.get("font") == "mono"]
    assert "def hello():" in mono_texts
    assert 'return "world"' in mono_texts

    # Table parsed cleanly
    tbl = next(w for w in spec_cut["widgets"] if w["type"] == "table")
    assert tbl["head"] == ["File", "Lines", "Status"]
    assert tbl["rows"] == [["dither.py", "140", "ok"], ["extra.py", "420", "ok"]]

    # cut_on_hr=False emits divider instead of cut
    spec_nocut = markdown_strip.markdown_to_spec(md, cut_on_hr=False)
    types_nocut = [w["type"] for w in spec_nocut["widgets"]]
    assert "cut" not in types_nocut
    assert "divider" in types_nocut

    # Every emitted widget type must exist in widgets.py (or special cut/spacer)
    valid_types = set(widgets.WIDGETS.keys()) | {"cut", "spacer"}
    for w in spec_cut["widgets"]:
        assert w["type"] in valid_types, f"Unknown widget type: {w['type']}"

    # Full end-to-end render through widgets.render_spec at both 576 and 384
    for width in (576, 384):
        jobs = widgets.render_spec(spec_cut, width=width)
        assert len(jobs) == 2  # split on ---
        for job in jobs:
            _assert_valid_strip(job, width)


def test_markdown_strip_cli_and_title_override(tmp_path):
    md_file = tmp_path / "memo.md"
    md_file.write_text("# Original\n\n- [ ] Check A\n- [ ] Check B\n---\nPart 2\n",
                       encoding="utf-8")
    out_png = tmp_path / "memo.png"
    rc = markdown_strip.main([
        str(md_file), "--title", "OVERRIDE TITLE", "--no-cut",
        "--width", "384", "--out", str(out_png),
    ])
    assert rc == 0
    assert out_png.exists()
    with Image.open(out_png) as im:
        _assert_valid_strip(im, 384)


# ─────────────────────── 3. widgets_extra.py tests ──────────────────────────


def test_register_into_and_exports():
    assert set(widgets_extra.EXTRA_WIDGET_SPECS.keys()) == {
        "kanban_card", "boarding_pass", "heatmap", "recipe", "git_receipt",
        "star_chart", "sundial",
    }
    assert set(widgets_extra.EXTRA_ART_STYLES.keys()) == {
        "truchet", "fern", "life", "clifford", "dejong",
    }
    widgets_extra.register_into(widgets)
    for name in widgets_extra.EXTRA_WIDGET_SPECS:
        assert name in widgets.WIDGETS


def test_register_extra_standalone_decorator():
    captured = {}

    def fake_deco(name, group, doc, example):
        def wrap(fn):
            captured[name] = {"fn": fn, "group": group, "doc": doc, "example": example}
            return fn
        return wrap

    arts = widgets_extra.register_extra(fake_deco, widgets._fit)
    assert set(captured.keys()) == set(widgets_extra.EXTRA_WIDGET_SPECS.keys())
    assert set(arts.keys()) == {"truchet", "fern", "life", "clifford", "dejong"}


@pytest.mark.parametrize("width", [576, 384])
@pytest.mark.parametrize("wname", list(widgets_extra.EXTRA_WIDGET_SPECS.keys()))
def test_extra_widgets_render_at_576_and_384(wname, width):
    widgets_extra.register_into(widgets)
    example = widgets_extra.EXTRA_WIDGET_SPECS[wname]["example"]
    spec = {"date": "2026-11-29", "widgets": [{"type": wname, **example}]}
    jobs = widgets.render_spec(spec, width=width)
    assert len(jobs) == 1
    _assert_valid_strip(jobs[0], width, min_h=80)


@pytest.mark.parametrize("width", [576, 384])
def test_extra_widgets_edge_cases(width):
    widgets_extra.register_into(widgets)
    spec = {
        "date": "2026-11-29",
        "widgets": [
            # Minimal kanban card + very long unbroken word
            {"type": "kanban_card", "title": "Supercalifragilisticexpialidocious task"},
            # Single-code boarding pass without QR and without cells
            {"type": "boarding_pass", "carrier": "EVENT", "from_code": "VIP26",
             "date": "SAT", "seat": "A1"},
            # Heatmap with row-major matrix and out-of-range values
            {"type": "heatmap", "title": "ROW MODE",
             "rows": [[-2, 0, 1, 2, 3, 4, 9], [4, 3, 2, 1, 0, 1, 2]]},
            # Heatmap with empty data
            {"type": "heatmap", "title": "EMPTY", "weeks": []},
            # Legacy recipe schema (serves/time/method)
            {"type": "recipe", "title": "Toast", "serves": "1", "time": "3 min",
             "ingredients": ["2 slices bread", "butter"],
             "method": ["Toast bread.", ["Spread butter while hot.", "1 min"]]},
            # Git receipt without explicit stats, with long path & failing check & no url
            {"type": "git_receipt", "repo": "org/very-long-repository-name-here",
             "branch": "feat/engine-craft-v2", "title": "Fix zero-diff edge case",
             "sha": "deadbeef1234",
             "files": [["a/very/deeply/nested/directory/structure/module.py", 0, 0],
                       ["short.py", 5, 12]],
             "checks": [["lint", False], ["unit", True]]},
        ],
    }
    jobs = widgets.render_spec(spec, width=width)
    assert len(jobs) == 1
    _assert_valid_strip(jobs[0], width, min_h=400)


def test_boarding_pass_qr_fallback_when_qrencode_missing():
    widgets_extra.register_into(widgets)
    with mock.patch.object(widgets_extra, "_render_qr_image", return_value=None):
        example = widgets_extra.EXTRA_WIDGET_SPECS["boarding_pass"]["example"]
        img = widgets.render_spec({"widgets": [{"type": "boarding_pass", **example}]},
                                  width=576)[0]
        _assert_valid_strip(img, 576, min_h=200)


# ─────────────────────── 4. Extra generative art tests ──────────────────────


@pytest.mark.parametrize("width", [576, 384])
@pytest.mark.parametrize("style", ["truchet", "fern", "life"])
def test_extra_art_styles_direct_and_via_widgets_render_spec(style, width):
    widgets_extra.register_into(widgets)

    # 1. Direct call with signature (S, W, M, rnd)
    S = briefing.Sheet(width, 2000)
    S.y = S.s(8)
    widgets_extra.EXTRA_ART_STYLES[style](S, S.W, S.M, random.Random(42))
    direct_img = S.finish()
    _assert_valid_strip(direct_img, width, min_h=120)

    # 2. Via widgets.render_spec({"type": "art", ...})
    img_a = widgets.render_spec(
        {"widgets": [{"type": "art", "style": style, "seed": 7, "caption": style.upper()}]},
        width=width,
    )[0]
    img_b = widgets.render_spec(
        {"widgets": [{"type": "art", "style": style, "seed": 7, "caption": style.upper()}]},
        width=width,
    )[0]
    img_c = widgets.render_spec(
        {"widgets": [{"type": "art", "style": style, "seed": 99, "caption": style.upper()}]},
        width=width,
    )[0]
    _assert_valid_strip(img_a, width, min_h=120)
    # Deterministic for same seed, distinct for different seeds
    assert img_a.tobytes() == img_b.tobytes()
    assert img_a.tobytes() != img_c.tobytes()


def test_widgets_extra_zero_numpy_dependency():
    src = (SCRIPTS / "widgets_extra.py").read_text(encoding="utf-8")
    assert "import numpy" not in src
    assert "from numpy" not in src
