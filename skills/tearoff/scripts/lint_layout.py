#!/usr/bin/env python3
"""tearoff layout & spec linter.

Checks widget specs and rendered 1-bit strips for common print problems before
wasting thermal paper:
  - REPLACE ME placeholder text (error)
  - Unknown widget types (error)
  - Non-BMP emoji and box-drawing/arrow/dingbat glyphs that render as tofu in Noto (warn)
  - Paper roll length (> 900 mm warn, > 2500 mm error)
  - Thermal head ink-density guard (> 65% black in any 200 px band)
  - Right-edge text clipping detection (ink touching x >= width - 2 on non-full-bleed strips)
  - Empty strips with zero black pixels (warn)

Usage:
  lint_layout.py --spec strip.json [--width 576] [--json]
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import briefing as N  # noqa: E402
import widgets as W  # noqa: E402

# Widgets that intentionally draw edge-to-edge across the full print width.
FULL_BLEED_WIDGETS = {
    "poster_header",
    "exit_ticket",
    "photo",
    "banner",
    "paper_chain",
    "art",
}

# Widgets that intentionally render heavy solid black backgrounds.
DARK_FILL_WIDGETS = {
    "poster_header",
    "pocket_card",
}

SPECIAL_WIDGETS = {"cut", "spacer"}

WARN_MM = 900.0
ERROR_MM = 2500.0
INK_BAND_PX = 200
INK_WARN_PCT = 65.0
DOTS_PER_MM = 8.0  # 203 dpi thermal head (~8 dots/mm)


def _is_tofu_glyph(ch):
    """Return True if ch is an emoji/non-BMP or symbol glyph likely to print as tofu in Noto."""
    cp = ord(ch)
    if cp > 0xFFFF:
        return True
    if 0x2190 <= cp <= 0x21FF:  # Arrows
        return True
    if 0x2500 <= cp <= 0x259F:  # Box Drawing + Block Elements
        return True
    if 0x2600 <= cp <= 0x27BF:  # Misc Symbols + Dingbats
        return True
    if 0x2B00 <= cp <= 0x2BFF:  # Misc Symbols and Arrows
        return True
    if 0xFE00 <= cp <= 0xFE0F:  # Variation Selectors
        return True
    return False


def _walk_strings(obj):
    """Yield every string value nested inside a JSON-like object."""
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _walk_strings(v)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            yield from _walk_strings(item)


def _piece_widget_groups(widget_list):
    """Split widget list at 'cut' markers to mirror widgets.render_spec() pieces."""
    pieces = []
    current = []
    for w in widget_list:
        if not isinstance(w, dict):
            continue
        if w.get("type") == "cut":
            if current:
                pieces.append(current)
                current = []
        else:
            current.append(w)
    if current:
        pieces.append(current)
    return pieces


def _has_intentional_dark_fill(piece_widgets):
    for w in piece_widgets:
        kind = w.get("type")
        if kind in DARK_FILL_WIDGETS:
            return True
        if kind == "big_note" and w.get("invert"):
            return True
    return False


def _has_full_bleed(piece_widgets):
    return any(w.get("type") in FULL_BLEED_WIDGETS for w in piece_widgets)


def _to_mono(img):
    if img.mode == "1":
        return img
    return img.convert("L").point(lambda p: 0 if p < 150 else 255).convert("1")


def _check_spec_only(spec):
    """Run static checks on a widget spec without rendering."""
    errors = []
    warnings = []

    if not isinstance(spec, dict):
        errors.append("Spec must be a JSON object with a 'widgets' list.")
        return errors, warnings

    widget_list = spec.get("widgets")
    if not isinstance(widget_list, list):
        errors.append("Spec is missing a 'widgets' list.")
        return errors, warnings

    if not widget_list:
        warnings.append("Spec has an empty 'widgets' list.")

    # Check top-level non-widget fields for REPLACE ME too.
    for key, val in spec.items():
        if key == "widgets":
            continue
        for s in _walk_strings(val):
            if "REPLACE ME" in s:
                errors.append(f"Spec field '{key}' contains 'REPLACE ME' placeholder text.")
                break

    for idx, w in enumerate(widget_list, start=1):
        if not isinstance(w, dict):
            errors.append(f"widget {idx}: expected an object, got {type(w).__name__}.")
            continue
        kind = w.get("type")
        if not kind:
            errors.append(f"widget {idx}: missing 'type' key.")
        elif kind not in W.WIDGETS and kind not in SPECIAL_WIDGETS:
            errors.append(f"widget {idx}: unknown widget type {kind!r}.")

        found_replace = False
        bad_chars = []
        seen_bad = set()
        for s in _walk_strings(w):
            if not found_replace and "REPLACE ME" in s:
                found_replace = True
                errors.append(
                    f"widget {idx} ({kind or '?'}): contains 'REPLACE ME' placeholder text."
                )
            for ch in s:
                if _is_tofu_glyph(ch) and ch not in seen_bad:
                    seen_bad.add(ch)
                    bad_chars.append(ch)
        if bad_chars:
            sample = ", ".join(f"{c!r} (U+{ord(c):04X})" for c in bad_chars[:5])
            extra = f" (+{len(bad_chars) - 5} more)" if len(bad_chars) > 5 else ""
            warnings.append(
                f"widget {idx} ({kind or '?'}): non-BMP/symbol glyph(s) may print as "
                f"tofu boxes in Noto: {sample}{extra}."
            )

    return errors, warnings


def lint_spec(spec, width=576, jobs=None):
    """Lint a tearoff widget spec and its rendered 1-bit strip(s).

    Args:
        spec: Tearoff spec dict ``{"widgets": [...]}``.
        width: Paper width in dots (576 for 80 mm, 384 for 58 mm).
        jobs: Optional pre-rendered list of PIL Images (matching ``widgets.render_spec``).

    Returns:
        dict with keys ``ok``, ``warnings``, ``errors``, ``metrics``.
    """
    errors, warnings = _check_spec_only(spec)
    metrics = {
        "pieces": 0,
        "total_mm": 0.0,
        "max_piece_mm": 0.0,
        "max_ink_pct": 0.0,
    }

    if jobs is None:
        if errors:
            return {
                "ok": False,
                "warnings": warnings,
                "errors": errors,
                "metrics": metrics,
            }
        try:
            jobs = W.render_spec(spec, width=width)
        except (SystemExit, Exception) as exc:
            errors.append(f"Render failed: {exc}")
            return {
                "ok": False,
                "warnings": warnings,
                "errors": errors,
                "metrics": metrics,
            }

    piece_groups = _piece_widget_groups(spec.get("widgets", [])) if isinstance(spec, dict) else []
    total_mm = 0.0
    max_piece_mm = 0.0
    max_ink_pct = 0.0

    for idx, raw_img in enumerate(jobs, start=1):
        img = _to_mono(raw_img)
        w, h = img.size
        mm = h / DOTS_PER_MM
        total_mm += mm
        if mm > max_piece_mm:
            max_piece_mm = mm

        piece_widgets = piece_groups[idx - 1] if idx - 1 < len(piece_groups) else []

        # 1. Paper roll length checks
        if mm > ERROR_MM:
            errors.append(
                f"piece {idx}: length {mm:.1f} mm ({h} px) exceeds {ERROR_MM:.0f} mm maximum."
            )
        elif mm > WARN_MM:
            warnings.append(
                f"piece {idx}: length {mm:.1f} mm ({h} px) exceeds {WARN_MM:.0f} mm; "
                "consider splitting with a cut widget."
            )

        # 2. Empty strip check
        total_black = img.histogram()[0]
        if total_black == 0:
            warnings.append(f"piece {idx}: strip is completely blank (0 black pixels).")

        # 3. Thermal head ink-density guard (200 px vertical bands)
        piece_max_band_pct = 0.0
        worst_band_y = 0
        for y0 in range(0, h, INK_BAND_PX):
            y1 = min(h, y0 + INK_BAND_PX)
            band_area = w * (y1 - y0)
            if band_area <= 0:
                continue
            black_px = img.crop((0, y0, w, y1)).histogram()[0]
            pct = (black_px / band_area) * 100.0
            if pct > piece_max_band_pct:
                piece_max_band_pct = pct
                worst_band_y = y0
        if piece_max_band_pct > max_ink_pct:
            max_ink_pct = piece_max_band_pct
        if piece_max_band_pct > INK_WARN_PCT and not _has_intentional_dark_fill(piece_widgets):
            warnings.append(
                f"piece {idx}: high thermal ink density ({piece_max_band_pct:.1f}% black "
                f"in band y={worst_band_y}..{min(h, worst_band_y + INK_BAND_PX)}); "
                "heavy dark fills can smear or overheat the print head."
            )

        # 4. Right-edge clip detection (x >= width - 2 on non-full-bleed strips)
        if not _has_full_bleed(piece_widgets) and w >= 2 and h > 0:
            edge_black = img.crop((w - 2, 0, w, h)).histogram()[0]
            if edge_black > 0:
                warnings.append(
                    f"piece {idx}: right-edge clip detected ({edge_black} black px in "
                    f"rightmost 2 columns x>={w - 2}); text or graphics may be clipped."
                )

    metrics = {
        "pieces": len(jobs),
        "total_mm": round(total_mm, 1),
        "max_piece_mm": round(max_piece_mm, 1),
        "max_ink_pct": round(max_ink_pct, 1),
    }

    return {
        "ok": len(errors) == 0,
        "warnings": warnings,
        "errors": errors,
        "metrics": metrics,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--spec", required=True, help="widget spec JSON file")
    ap.add_argument("--width", type=int, default=N.CONFIG["width"],
                    help="paper width in dots (default from config; 576 = 80 mm)")
    ap.add_argument("--json", action="store_true", dest="as_json",
                    help="emit machine-readable JSON report")
    a = ap.parse_args(argv)

    with open(a.spec, encoding="utf-8") as fh:
        spec = json.load(fh)

    res = lint_spec(spec, width=a.width)
    if a.as_json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        m = res["metrics"]
        status = "OK" if res["ok"] else "FAIL"
        print(f"lint {status}: {m['pieces']} piece(s), {m['total_mm']:.1f} mm total "
              f"(max {m['max_piece_mm']:.1f} mm, peak ink {m['max_ink_pct']:.1f}%)")
        for err in res["errors"]:
            print(f"  ERROR: {err}")
        for warn in res["warnings"]:
            print(f"  WARN:  {warn}")
    raise SystemExit(0 if res["ok"] else 1)


if __name__ == "__main__":
    main()
