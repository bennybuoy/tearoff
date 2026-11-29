import datetime as dt
import json
import os
import socket
import subprocess
import sys
import types
from pathlib import Path
from unittest import mock

import pytest
from PIL import Image

REPO = Path(__file__).resolve().parent.parent
SCRIPTS = REPO / "skills" / "tearoff" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import briefing  # noqa: E402
import facts  # noqa: E402
import job_receipt  # noqa: E402
import week_ahead  # noqa: E402
import widgets  # noqa: E402


# ─────────────────────── 1. Pricing prefix matching ─────────────────────────
def test_dated_model_pricing_longest_prefix():
    per = {
        "claude-opus-5-5-20261001": dict(
            input=1_000_000, output=1_000_000, cache_read=1_000_000,
            w5=0, w1=0, calls=1, sub_calls=0,
        ),
        "claude-opus-5-20260501": dict(
            input=1_000_000, output=0, cache_read=0,
            w5=0, w1=0, calls=1, sub_calls=0,
        ),
        "claude-sonnet-5-5-20261001": dict(
            input=1_000_000, output=0, cache_read=1_000_000,
            w5=0, w1=0, calls=1, sub_calls=0,
        ),
    }
    total, rows, unknown, _ = job_receipt.cost(per)
    assert unknown == []
    by_name = {name: usd for name, _tok, usd in rows}
    # Opus 5.5: $4 in + $20 out + $0.20 cache_read = $24.20 (NOT Opus 5's $5/$25)
    assert by_name["Opus 5.5"] == pytest.approx(24.20)
    assert by_name["Opus 5"] == pytest.approx(5.00)
    # Sonnet 5.5: $2 in + $0.10 cache_read = $2.10
    assert by_name["Sonnet 5.5"] == pytest.approx(2.10)
    assert total == pytest.approx(31.30)


# ─────────────────────── 2. Multi-word shopping aisles ──────────────────────
@pytest.mark.parametrize("item,expected_aisle", [
    ("Ice cream", "FROZEN"),
    ("Vanilla ice-cream", "FROZEN"),
    ("Ice cream cones", "SNACKS & DRINKS"),
    ("Peanut butter", "PANTRY"),
    ("Butter", "DAIRY & FRIDGE"),
    ("Baking paper", "HOUSEHOLD"),
    ("Baking powder", "PANTRY"),
    ("Muesli bar", "SNACKS & DRINKS"),
    ("Muesli bars", "SNACKS & DRINKS"),
    ("Muesli", "PANTRY"),
    ("Tomato paste", "PANTRY"),
    ("Coconut milk", "PANTRY"),
    ("Fish fingers", "FROZEN"),
    ("Salmon fillets", "MEAT & DELI"),
    ("Cling wrap", "HOUSEHOLD"),
    ("Tortilla wraps", "BAKERY"),
    ("Tinned tomatoes", "PANTRY"),
    ("Frozen peas", "FROZEN"),
    ("Toilet paper", "HOUSEHOLD"),
])
def test_multiword_aisle_sorting(item, expected_aisle):
    grouped = dict(widgets.sort_into_aisles([item]))
    assert expected_aisle in grouped, f"{item!r} landed in {list(grouped.keys())}"
    assert grouped[expected_aisle] == [item]


# ─────────────────────── 3. Physical 203-dpi scaling ────────────────────────
def test_physical_ruler_scale_384_vs_576():
    spec = {"widgets": [{"type": "ruler", "length_mm": 100, "gap": 0}]}
    img_576 = widgets.render_spec(spec, width=576)[0]
    img_384 = widgets.render_spec(spec, width=384)[0]

    def ruler_spine_run(img):
        # Find the ruler's vertical spine: longest contiguous vertical run of black pixels
        w, h = img.size
        pix = img.load()
        best = 0
        for x in range(w // 4):
            run = 0
            for y in range(h):
                if pix[x, y] == 0:
                    run += 1
                    if run > best:
                        best = run
                else:
                    run = 0
        return best

    span_576 = ruler_spine_run(img_576)
    span_384 = ruler_spine_run(img_384)
    # 100 mm at 203 dpi = 800 dots (801 inclusive endpoints) regardless of paper width
    assert span_576 == 801
    assert span_384 == 801


def test_physical_grid_and_paper_chain_scale():
    grid_spec = {"widgets": [{"type": "lines", "style": "grid", "count": 5, "gap": 0}]}
    g576 = widgets.render_spec(grid_spec, width=576)[0]
    g384 = widgets.render_spec(grid_spec, width=384)[0]
    # 5 * 2 = 10 squares * 40 dots = 400 dots vertical on both paper widths
    assert abs(g576.size[1] - g384.size[1]) <= 12
    assert g384.size[1] >= 400

    chain_spec = {"widgets": [{"type": "paper_chain", "length_mm": 100, "seed": 1, "gap": 0}]}
    c576 = widgets.render_spec(chain_spec, width=576)[0]
    c384 = widgets.render_spec(chain_spec, width=384)[0]
    assert abs(c576.size[1] - c384.size[1]) <= 12
    assert c384.size[1] >= 800


# ─────────────────────── 4. Tall checklist overflow ─────────────────────────
def test_tall_150_item_checklist_no_black_overflow():
    items = [f"Task number {i}: check equipment and sign off" for i in range(1, 151)]
    spec = {"widgets": [{"type": "checklist", "items": items, "size": 24}]}
    img = widgets.render_spec(spec, width=576)[0]
    w, h = img.size
    # Must exceed the initial 5000px canvas height
    assert h > 5000

    # Check rows below y=5000: no solid-black rows, AND real ink was actually drawn
    pix = img.load()
    solid_black_rows = 0
    ink_rows_below_5000 = 0
    for y in range(5000, h):
        black_px = sum(1 for x in range(w) if pix[x, y] == 0)
        if black_px == w:
            solid_black_rows += 1
        if 0 < black_px < w:
            ink_rows_below_5000 += 1

    assert solid_black_rows == 0
    assert ink_rows_below_5000 > 50


# ─────────────────────── 5. status() empty recv & custom port ───────────────
def test_status_empty_socket_recv_and_port():
    class FakeSock:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def settimeout(self, t):
            pass

        def sendall(self, data):
            pass

        def recv(self, n):
            return b""

    with mock.patch.object(briefing, "PRINTER", ("192.0.2.55", 9105)), \
         mock.patch.object(socket, "create_connection", return_value=FakeSock()):
        msg = briefing.status()

    assert "PRINTER UNREACHABLE" in msg
    assert "192.0.2.55:9105" in msg
    assert ":9100" not in msg


# ─────────────────────── 6. sun_arc 12h / 24h parsing ───────────────────────
def test_sun_arc_12h_and_24h_parsing():
    assert widgets._hm("06:48") == pytest.approx(6 + 48 / 60)
    assert widgets._hm("19:21", default_pm=True) == pytest.approx(19 + 21 / 60)
    assert widgets._hm("7:21", default_pm=True) == pytest.approx(19 + 21 / 60)
    assert widgets._hm("6:48 am") == pytest.approx(6 + 48 / 60)
    assert widgets._hm("7:21 pm", default_pm=True) == pytest.approx(19 + 21 / 60)
    assert widgets._clock("7:21", default_pm=True) == "7:21 pm"
    assert widgets._clock("19:21", default_pm=True) == "7:21 pm"
    assert widgets._clock("06:48") == "6:48 am"

    # Rendering sun_arc with 24h vs 12h (from facts.py) should produce identical images
    im_24 = widgets.render_spec(
        {"widgets": [{"type": "sun_arc", "sunrise": "06:48", "sunset": "19:21"}]}
    )[0]
    im_12 = widgets.render_spec(
        {"widgets": [{"type": "sun_arc", "sunrise": "6:48", "sunset": "7:21"}]}
    )[0]
    im_ampm = widgets.render_spec(
        {"widgets": [{"type": "sun_arc", "sunrise": "6:48 am", "sunset": "7:21 pm"}]}
    )[0]
    assert im_24.tobytes() == im_12.tobytes()
    assert im_24.tobytes() == im_ampm.tobytes()


# ─────────────────────── 7. Sandbox & security hardening ────────────────────
def test_week_ahead_no_shell_true_and_no_schedule_flag(tmp_path):
    src = (SCRIPTS / "week_ahead.py").read_text(encoding="utf-8")
    assert "shell=True" not in src

    # Rejects arbitrary --schedule CLI flag
    res = subprocess.run(
        [sys.executable, str(SCRIPTS / "week_ahead.py"),
         "--start", "2026-03-16", "--out", str(tmp_path / "w.json"),
         "--schedule", "echo pwned"],
        capture_output=True, text=True,
    )
    assert res.returncode != 0

    # Accepts --schedule-file JSON safely
    sched = tmp_path / "sched.json"
    sched.write_text(json.dumps([
        {"start": "2026-03-16T08:35:00", "class_code": "12PHY", "location": "Lab 3"},
    ]), encoding="utf-8")
    lessons = week_ahead.load_lessons(schedule_file=str(sched))
    assert len(lessons) == 1
    assert lessons[0]["class_code"] == "12PHY"

    # Configured schedule_cmd runs with shell=False via shlex.split
    with mock.patch.object(subprocess, "run") as mrun:
        mrun.return_value = types.SimpleNamespace(stdout="[]")
        week_ahead.run_schedule_cmd("python3 /tmp/fake.py --json")
        args, kwargs = mrun.call_args
        assert args[0] == ["python3", "/tmp/fake.py", "--json"]
        assert kwargs.get("shell") is False


def test_morning_sh_sandbox_hardening():
    text = (REPO / "automation" / "morning.sh").read_text(encoding="utf-8")
    assert '"Write(/$WORK/**)"' in text
    assert "scripts/*" not in text
    assert "tearoff.py setup" not in text
    assert "TEAROFF_UNATTENDED=1" in text
    assert 'TEAROFF_OUT_DIR="$WORK"' in text


def test_unattended_blocks_setup_and_outside_out_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("TEAROFF_UNATTENDED", "1")
    res = subprocess.run(
        [sys.executable, str(SCRIPTS / "tearoff.py"), "setup", "--printer", "1.2.3.4"],
        capture_output=True, text=True,
    )
    assert res.returncode != 0
    assert "REFUSED" in (res.stderr + res.stdout)

    allowed = tmp_path / "work"
    allowed.mkdir()
    monkeypatch.setenv("TEAROFF_OUT_DIR", str(allowed))
    # Inside allowed dir succeeds
    briefing.check_output_path(str(allowed / "editions" / "day.json"))
    # Outside allowed dir is refused
    with pytest.raises(SystemExit, match="REFUSED"):
        briefing.check_output_path(str(tmp_path / "outside.json"))


# ─────────────────────── 8. Smaller verified fixes ──────────────────────────
def test_send_rejects_non_multiple_of_8_width():
    bad = Image.new("1", (575, 10), 255)
    with pytest.raises(ValueError, match="multiple of 8"):
        briefing.send(bad)


def test_run_multipart_out_uses_splitext(tmp_path):
    jobs = [Image.new("1", (576, 20), 255), Image.new("1", (576, 20), 255)]
    out_dir = tmp_path / "dir.png.out"
    out_dir.mkdir()
    out_file = out_dir / "STRIP.PNG"
    ns = types.SimpleNamespace(out=str(out_file), preview_dir=None, print=False)
    briefing.run(jobs, ns, "strip")
    assert (out_dir / "STRIP.PNG").exists()
    assert (out_dir / "STRIP-part2.PNG").exists()


def test_moon_hemisphere_follows_lat():
    # First quarter (~0.25): lit right in North, lit left in South
    def render_moon_pixels(lat):
        with mock.patch.dict(briefing.CONFIG, {"lat": lat}):
            S = briefing.Sheet(200, 200)
            briefing.draw_moon(S, 100, 100, 30, 0.25)
            return S.img.copy()

    north = render_moon_pixels(51.51)
    south = render_moon_pixels(-33.87)
    # Compare left half (x=85, y=100) vs right half (x=115, y=100)
    assert north.getpixel((115, 100)) == 255 and north.getpixel((85, 100)) == 0
    assert south.getpixel((85, 100)) == 255 and south.getpixel((115, 100)) == 0


def test_facts_guards_none_values():
    assert facts.kind_of(None, None) == "sun"
    assert facts.kind_of(61, None) == "rain"
    assert facts.kind_of(None, 80) == "rain"
    sample = {
        "hourly": {
            "temperature_2m": [20.0] * 24,
            "precipitation_probability": [None] * 24,
            "weathercode": [None] * 24,
        },
        "daily": {
            "temperature_2m_max": [25.0],
            "temperature_2m_min": [13.0],
            "sunrise": ["2026-03-12T06:48"],
            "sunset": ["2026-03-12T19:21"],
            "uv_index_max": [None],
        },
    }
    res = facts.build_day(dt.date(2026, 3, 12), "TEST", sample)
    assert res["weather"]["uv"] == 0
    assert res["weather"]["daylight"] == "12h 33m"
    assert res["weather"]["sunrise_24"] == "06:48"
    assert res["weather"]["sunset_24"] == "19:21"


def test_week_ahead_warmest_slices_to_num_days():
    start = dt.date(2026, 3, 16)
    wx = {
        "2026-03-16": {"kind": "sun", "hi": "22°"},
        "2026-03-17": {"kind": "sun", "hi": "24°"},
        "2026-03-18": {"kind": "sun", "hi": "21°"},
        "2026-03-19": {"kind": "sun", "hi": "23°"},
        "2026-03-20": {"kind": "sun", "hi": "25°"},
        # Weekend days beyond a.days=5 are hotter and must NOT affect warmest day
        "2026-03-21": {"kind": "sun", "hi": "39°"},
        "2026-03-22": {"kind": "sun", "hi": "41°"},
    }
    spec, _ = week_ahead.build_spec(start, 5, "THE WEEK AHEAD", [], wx)
    stats = next(w for w in spec["widgets"] if w["type"] == "stats")
    warmest = dict((lab, val) for val, lab in stats["items"])["warmest day"]
    assert warmest == "25°"


def test_qr_passes_double_dash_and_emits_no_warnings(recwarn):
    # Should not emit Pillow Palette/Transparency UserWarning or choke on leading '-'
    img = widgets.render_spec(
        {"widgets": [{"type": "qr", "data": "-leading-dash-test", "caption": "ok"}]}
    )[0]
    assert img.size[0] == 576
    palette_warnings = [w for w in recwarn if "Palette" in str(w.message)]
    assert palette_warnings == []


def test_briefing_no_hardcoded_set_by_claude():
    src = (SCRIPTS / "briefing.py").read_text(encoding="utf-8")
    assert "SET BY CLAUDE" not in src
    assert "PRINTED BY AN AGENT" in src


def test_briefing_run_print_records_guard_via_file_transport(tmp_path, monkeypatch):
    from types import SimpleNamespace
    out_bin = tmp_path / "out.bin"
    ledger = tmp_path / "ledger.jsonl"
    monkeypatch.setenv("TEAROFF_LEDGER", str(ledger))
    monkeypatch.setattr(briefing, "PRINTER", (f"file://{out_bin}", 9100))
    img = Image.new("1", (576, 80), 255)
    args = SimpleNamespace(out=None, preview_dir=None, print=True, force=False)
    briefing.run([img], args, "test-run")
    assert out_bin.exists() and out_bin.stat().st_size > 0
    assert ledger.exists() and ledger.read_text(encoding="utf-8").strip() != ""
    # Second identical print without --force must be blocked by PrintGuard
    with pytest.raises(SystemExit, match="NOT PRINTED"):
        briefing.run([img], args, "test-run")
