#!/usr/bin/env python3
"""Interactive local Virtual Thermal Printer Studio for tearoff.

Zero-dependency stdlib ``ThreadingHTTPServer`` serving an offline-capable
single-page thermal paper studio with live preview, multi-mode editing
(Quick / Strip JSON / Markdown), preset library, CSRF/Origin-protected
printing, and PrintGuard safety checks.

Usage:
  python3 studio.py [--host 127.0.0.1] [--port 7890] [--open]
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import hmac
import io
import json
import os
import re
import secrets
import shlex
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import briefing as N  # noqa: E402
import briefing_gig as G  # noqa: E402
import transports  # noqa: E402
import widgets as W  # noqa: E402

EXAMPLES_DIR = SCRIPTS_DIR.parent / "examples"
_RENDER_LOCK = threading.Lock()
MAX_REQUEST_BYTES = 2 * 1024 * 1024  # 2 MiB


# ─────────────────────────── Studio state ──────────────────────────────────
class StudioState:
    """Mutable server state holding CSRF secret, printer target, and PrintGuard."""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 7890,
        printer_target: str | None = None,
        default_port: int | None = None,
        default_width: int | None = None,
        guard: transports.PrintGuard | None = None,
        examples_dir: Path | None = None,
        csrf_token: str | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.printer_target = printer_target
        self.default_port = default_port
        self.default_width = default_width
        self.guard = guard if guard is not None else transports.PrintGuard()
        self.examples_dir = examples_dir if examples_dir is not None else EXAMPLES_DIR
        self.csrf_token = csrf_token or secrets.token_hex(24)

    def effective_config(self) -> tuple[str | None, int, int]:
        cfg = N.load_config()
        target = self.printer_target if self.printer_target is not None else cfg.get("printer_host")
        port = self.default_port if self.default_port is not None else int(cfg.get("printer_port", 9100))
        width = self.default_width if self.default_width is not None else int(cfg.get("width", 576))
        return target, port, width

    def allowed_origins(self) -> set[str]:
        origins = {f"http://{self.host}:{self.port}"}
        if self.host in ("127.0.0.1", "localhost", "::1", "0.0.0.0"):
            origins.update({
                f"http://127.0.0.1:{self.port}",
                f"http://localhost:{self.port}",
                f"http://[::1]:{self.port}",
            })
        return origins


# ─────────────────────────── Built-in presets ──────────────────────────────
_BUILTIN_JSON_PRESETS: list[dict[str, Any]] = [
    {
        "id": "job-receipt",
        "name": "Job Receipt",
        "mode": "json",
        "description": "Agent work summary styled like a thermal café receipt",
        "content": json.dumps(
            {
                "date": "2026-03-16",
                "widgets": [
                    {
                        "type": "receipt",
                        "store": "TEAROFF STUDIO",
                        "header": ["SESSION #042", "LOCAL WORKBENCH"],
                        "lines": [
                            ["Pure-Python QR encoder", "V1–V10"],
                            ["Multi-transport layer", "5 URIs"],
                            ["PrintGuard safety ledger", "3 m/hr"],
                            ["---", ""],
                            ["Unit tests passing", "100%"],
                            ["External CDNs used", "0"],
                        ],
                        "total": ["STATUS", "SHIPPED"],
                        "stripes": True,
                        "footer": "Tear along the dotted line.",
                    },
                    {
                        "type": "signoff",
                        "text": "Clean build, zero warnings.",
                        "stamp": "PRINTED BY AN AGENT",
                    },
                ],
            },
            indent=2,
        ),
    },
    {
        "id": "kanban-cards",
        "name": "Kanban Cards",
        "mode": "json",
        "description": "Three tear-off desk cards separated by auto-cuts",
        "content": json.dumps(
            {
                "date": "2026-03-16",
                "widgets": [
                    {"type": "label", "text": "IN PROGRESS", "sub": "CARD #101  ·  HIGH PRIORITY"},
                    {
                        "type": "callout",
                        "label": "TASK",
                        "text": "Wire pure-Python QR encoder into the widget engine and run smoke tests.",
                    },
                    {"type": "checklist", "items": ["Verify V1–V10 decode", "Check 58 mm scale", "Tag release"], "blank": 1},
                    {"type": "cut"},
                    {"type": "label", "text": "NEXT UP", "sub": "CARD #102  ·  DESIGN"},
                    {
                        "type": "callout",
                        "label": "TASK",
                        "text": "Review thermal paper roll safety thresholds and duplicate window defaults.",
                    },
                    {"type": "checklist", "items": ["Test --force bypass", "Verify failed prints do not record"], "blank": 0},
                    {"type": "cut"},
                    {"type": "label", "text": "DONE", "sub": "CARD #100  ·  SHIPPED"},
                    {
                        "type": "text",
                        "text": "Virtual thermal printer studio running locally with zero external dependencies.",
                        "font": "serif",
                        "size": 23,
                    },
                ],
            },
            indent=2,
        ),
    },
    {
        "id": "generative-art",
        "name": "Generative Art",
        "mode": "json",
        "description": "Algorithmic thermal pen-plotter artwork strip",
        "content": json.dumps(
            {
                "date": "2026-03-16",
                "widgets": [
                    {"type": "title", "text": "PLOTTER STUDY", "sub": "PHYLLOTAXIS · SEED 7"},
                    {"type": "art", "style": "phyllotaxis", "seed": 7, "caption": "Golden angle spiral (137.5°)"},
                    {"type": "divider", "style": "wave"},
                    {"type": "art", "style": "contours", "seed": 19, "caption": "Topographic elevation lines"},
                    {"type": "signoff", "text": "Edition 1 of 1", "stamp": "TEAROFF ATELIER"},
                ],
            },
            indent=2,
        ),
    },
]

_STARTER_MODE_PRESETS: list[dict[str, Any]] = [
    {
        "id": "quick-shopping",
        "name": "Quick: Shopping List",
        "mode": "quick",
        "description": "Auto-sorted supermarket aisle checklist",
        "content": 'shop "Sourdough" "2 avocados" "Bananas" "Chicken thighs" "Eggs" "Milk" "Tinned tomatoes" "Dishwasher tablets" --store "Corner Market" --blank 2',
    },
    {
        "id": "quick-note",
        "name": "Quick: Big Desk Note",
        "mode": "quick",
        "description": "High-contrast inverted thermal sticky note",
        "content": 'note "Back in 15 minutes — gone for coffee" --invert --from "Sam"',
    },
    {
        "id": "quick-wifi",
        "name": "Quick: Guest Wi-Fi Card",
        "mode": "quick",
        "description": "Scannable QR code + network credentials",
        "content": 'wifi "StudioGuest" "thermal-paper-2026"',
    },
    {
        "id": "quick-todo",
        "name": "Quick: Morning Checklist",
        "mode": "quick",
        "description": "Bold title with tick boxes and write-in blanks",
        "content": 'todo "Saturday Jobs" "Mow the back lawn" "Put bins on the kerb" "Pick up parcel from post office" --blank 2',
    },
    {
        "id": "markdown-starter",
        "name": "Markdown: Daily Standup",
        "mode": "markdown",
        "description": "Write headings, checklists, callouts, tables, and cuts in Markdown",
        "content": (
            "# MORNING STANDUP\n"
            "\n"
            "> **FOCUS:** Keep changes modular and verify every transport path.\n"
            "\n"
            "## TODAY'S CHECKLIST\n"
            "- [ ] Review pull request #48\n"
            "- [ ] Test 58 mm thermal roll layout\n"
            "- [ ] Export sprint metrics for Friday\n"
            "\n"
            "## SPRINT BOARD\n"
            "| Area | Owner | Status |\n"
            "| --- | --- | --- |\n"
            "| QR Core | Track B | Ready |\n"
            "| Transports | Track B | Ready |\n"
            "| Studio UI | Track B | Live |\n"
            "\n"
            "---\n"
            "\n"
            "Keep the desk clear and ship one crisp piece at a time.\n"
        ),
    },
]

_EXAMPLE_FILE_PRESETS = (
    ("daily-newspaper", "Daily Newspaper", "newspaper-event-day.json", "Full morning newspaper edition with weather & schedule"),
    ("gig-poster", "Gig Poster", "gig-event-day.json", "High-contrast gig poster daily briefing"),
    ("week-ahead", "Week Ahead", "week-ahead.json", "Five-day schedule strip with weather icons"),
    ("shopping-list", "Shopping List", "meals-and-shopping.json", "Weekly dinners + aisle-sorted shopping list"),
)


def load_presets(examples_dir: Path | None = None) -> list[dict[str, Any]]:
    """Return built-in example presets from disk plus starter Quick/Markdown presets."""
    ex_dir = examples_dir if examples_dir is not None else EXAMPLES_DIR
    presets: list[dict[str, Any]] = []

    for pid, name, filename, desc in _EXAMPLE_FILE_PRESETS:
        fpath = ex_dir / filename
        if fpath.is_file():
            try:
                raw = fpath.read_text(encoding="utf-8")
                presets.append({
                    "id": pid,
                    "name": name,
                    "mode": "json",
                    "description": desc,
                    "content": raw,
                })
            except OSError:
                pass

    presets.extend(_BUILTIN_JSON_PRESETS)
    presets.extend(_STARTER_MODE_PRESETS)
    return presets


# ─────────────────────── Markdown -> Widget spec ───────────────────────────
def markdown_to_spec(md_text: str) -> dict[str, Any]:
    """Convert lightweight Markdown into a tearoff widget spec dict."""
    lines = md_text.replace("\r\n", "\n").split("\n")
    widgets_out: list[dict[str, Any]] = []
    seen_title = False
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            i += 1
            continue

        # Explicit cut marker
        if stripped in ("===", "<!-- cut -->", "<!--cut-->"):
            widgets_out.append({"type": "cut"})
            i += 1
            continue

        # Horizontal rule
        if re.fullmatch(r"(-{3,}|\*{3,}|_{3,})", stripped):
            widgets_out.append({"type": "divider", "style": "double" if stripped.startswith("*") else "rule"})
            i += 1
            continue

        # Fenced code block
        if stripped.startswith("```"):
            code_lines: list[str] = []
            i += 1
            while i < n and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i])
                i += 1
            if i < n:
                i += 1
            if code_lines:
                widgets_out.append({
                    "type": "text",
                    "font": "mono",
                    "size": 19,
                    "text": "\n".join(code_lines),
                })
            continue

        # Headings
        m_h = re.match(r"^(#{1,3})\s+(.+)$", stripped)
        if m_h:
            level = len(m_h.group(1))
            title_txt = _strip_md_inline(m_h.group(2).strip())
            if level == 1 and not seen_title:
                seen_title = True
                sub = ""
                if i + 1 < n and re.match(r"^\*[^*]+\*$", lines[i + 1].strip()):
                    sub = lines[i + 1].strip().strip("*")
                    i += 1
                widgets_out.append({"type": "title", "text": title_txt.upper(), "sub": sub})
            elif level == 1:
                widgets_out.append({"type": "heading", "text": title_txt.upper(), "style": "bar"})
            elif level == 2:
                widgets_out.append({"type": "heading", "text": title_txt.upper(), "style": "tab"})
            else:
                widgets_out.append({"type": "text", "font": "bold", "size": 25, "text": title_txt})
            i += 1
            continue

        # Blockquote -> callout
        if stripped.startswith(">"):
            q_lines: list[str] = []
            while i < n and lines[i].strip().startswith(">"):
                q_lines.append(lines[i].strip().lstrip(">").strip())
                i += 1
            joined = " ".join(q_lines).strip()
            label = "NOTE"
            m_lbl = re.match(r"^\*\*([^*:]+):?\*\*\s*(.*)$", joined)
            if m_lbl:
                label = m_lbl.group(1).strip().upper()
                joined = m_lbl.group(2).strip()
            widgets_out.append({"type": "callout", "label": label, "text": _strip_md_inline(joined)})
            continue

        # Markdown pipe table
        if stripped.startswith("|") and stripped.endswith("|") and i + 1 < n and re.match(
            r"^\|[\s:|-]+\|$", lines[i + 1].strip()
        ):
            head = [c.strip() for c in stripped.strip("|").split("|")]
            i += 2  # skip separator row
            rows: list[list[str]] = []
            while i < n and lines[i].strip().startswith("|") and lines[i].strip().endswith("|"):
                cells = [_strip_md_inline(c.strip()) for c in lines[i].strip().strip("|").split("|")]
                while len(cells) < len(head):
                    cells.append("")
                rows.append(cells[: len(head)])
                i += 1
            widgets_out.append({"type": "table", "head": head[:4], "rows": [r[:4] for r in rows]})
            continue

        # Task checklist items (- [ ] / * [ ])
        if re.match(r"^[-*]\s+\[[ xX]\]\s+", stripped):
            items: list[str] = []
            while i < n:
                m_chk = re.match(r"^[-*]\s+\[[ xX]\]\s+(.+)$", lines[i].strip())
                if not m_chk:
                    break
                items.append(_strip_md_inline(m_chk.group(1).strip()))
                i += 1
            widgets_out.append({"type": "checklist", "items": items, "blank": 0, "style": "box"})
            continue

        # Plain bullet list
        if re.match(r"^[-*]\s+", stripped):
            items = []
            while i < n:
                m_b = re.match(r"^[-*]\s+(.+)$", lines[i].strip())
                if not m_b:
                    break
                items.append(_strip_md_inline(m_b.group(1).strip()))
                i += 1
            widgets_out.append({"type": "checklist", "items": items, "blank": 0, "style": "circle"})
            continue

        # Paragraph (collect contiguous plain lines)
        para_lines: list[str] = []
        while i < n:
            cur = lines[i].strip()
            if (
                not cur
                or cur.startswith(("#", ">", "```", "|"))
                or cur in ("===", "<!-- cut -->", "<!--cut-->")
                or re.fullmatch(r"(-{3,}|\*{3,}|_{3,})", cur)
                or re.match(r"^[-*]\s+", cur)
            ):
                break
            para_lines.append(cur)
            i += 1
        if para_lines:
            widgets_out.append({
                "type": "text",
                "font": "serif",
                "size": 23,
                "text": _strip_md_inline(" ".join(para_lines)),
            })

    if not widgets_out:
        widgets_out.append({"type": "text", "font": "serif", "size": 23, "text": "(Empty strip)"})

    return {"date": dt.date.today().isoformat(), "widgets": widgets_out}


def _strip_md_inline(text: str) -> str:
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"__([^_]+)__", r"\1", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    return text


# ─────────────────────── Quick command -> Widget spec ──────────────────────
def quick_to_spec(content: str | dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Convert a Quick mode command string (or dict) into a tearoff widget spec."""
    warnings: list[str] = []
    today = dt.date.today()
    stamp = today.strftime("%a %-d %b %Y")

    if isinstance(content, dict):
        cmd = str(content.get("cmd", "note")).strip().lower()
        raw_args = content.get("args", [])
        tokens = [cmd] + [str(a) for a in raw_args]
    else:
        text = str(content).strip()
        if not text:
            raise ValueError("Quick command cannot be empty.")
        try:
            tokens = shlex.split(text)
        except ValueError as exc:
            raise ValueError(f"Could not parse quick command: {exc}") from exc

    cmd = tokens[0].lower()
    rest = tokens[1:]

    def _pop_opts(args: list[str], value_flags: set[str], bool_flags: set[str]) -> tuple[list[str], dict[str, Any]]:
        pos: list[str] = []
        opts: dict[str, Any] = {}
        idx = 0
        while idx < len(args):
            tok = args[idx]
            if tok in bool_flags:
                opts[tok.lstrip("-")] = True
                idx += 1
            elif tok in value_flags:
                if idx + 1 >= len(args):
                    raise ValueError(f"Flag {tok} requires a value.")
                opts[tok.lstrip("-")] = args[idx + 1]
                idx += 2
            else:
                pos.append(tok)
                idx += 1
        return pos, opts

    if cmd == "note":
        pos, opts = _pop_opts(rest, {"--from"}, {"--invert"})
        if not pos:
            raise ValueError('Usage: note "Your message" [--invert] [--from Name]')
        wlist: list[dict[str, Any]] = [{
            "type": "big_note",
            "text": " ".join(pos).upper(),
            "invert": bool(opts.get("invert", False)),
            "max_lines": 4,
        }]
        if opts.get("from"):
            wlist.append({
                "type": "text",
                "align": "center",
                "font": "serifi",
                "size": 24,
                "text": f"{opts['from']}, {stamp}",
            })
    elif cmd == "todo":
        pos, opts = _pop_opts(rest, {"--blank"}, {"--small"})
        if not pos:
            raise ValueError('Usage: todo "Title" "Item 1" "Item 2" [--blank 2]')
        wlist = [
            {"type": "title", "text": pos[0].upper(), "sub": stamp},
            {
                "type": "checklist",
                "items": pos[1:],
                "blank": int(opts.get("blank", 2)),
                "size": 23 if opts.get("small") else 28,
            },
        ]
    elif cmd == "shop":
        pos, opts = _pop_opts(rest, {"--store", "--title", "--blank"}, set())
        if not pos:
            raise ValueError('Usage: shop Milk Bananas "2 avocados" [--store Name]')
        loose: list[str] = []
        named: list[list[Any]] = []
        for it in pos:
            if ":" in it:
                head, tail = it.split(":", 1)
                named.append([head.strip().upper(), [x.strip() for x in tail.split(",") if x.strip()]])
            else:
                loose.extend(x.strip() for x in it.split(",") if x.strip())
        wlist = [{
            "type": "shopping_list",
            "title": str(opts.get("title", "SHOPPING")).upper(),
            "store": opts.get("store"),
            "when": stamp,
            "groups": named + W.sort_into_aisles(loose),
            "blank": int(opts.get("blank", 2)),
        }]
    elif cmd == "meals":
        pos, opts = _pop_opts(rest, {"--title"}, set())
        if not pos:
            raise ValueError('Usage: meals "Mon: Tacos" "Tue: Pasta (15 min)"')
        rows = []
        for r in pos:
            day_s, _, body = r.partition(":")
            meal, _, note = body.strip().partition("(")
            rows.append([day_s.strip(), meal.strip(), note.rstrip(") ").strip()])
        wlist = [{"type": "meal_plan", "title": str(opts.get("title", "DINNERS")).upper(), "rows": rows}]
    elif cmd == "qr":
        pos, opts = _pop_opts(rest, {"--caption", "--size"}, set())
        if not pos:
            raise ValueError('Usage: qr "https://example.com" [--caption "Open me"]')
        wlist = [{"type": "qr", "data": pos[0], "caption": opts.get("caption"), "size": int(opts.get("size", 320))}]
    elif cmd == "wifi":
        pos, _opts = _pop_opts(rest, set(), set())
        if len(pos) < 2:
            raise ValueError('Usage: wifi "SSID" "Password"')
        ssid, pwd = pos[0], pos[1]
        esc = lambda s: "".join("\\" + c if c in '\\;,:"' else c for c in s)
        wlist = [
            {"type": "title", "text": "WIFI", "sub": "point your camera at the code"},
            {"type": "qr", "data": f"WIFI:T:WPA;S:{esc(ssid)};P:{esc(pwd)};;", "size": 360},
            {"type": "keyvalue", "rows": [["Network", ssid], ["Password", pwd]]},
        ]
    elif cmd == "countdown":
        pos, _opts = _pop_opts(rest, set(), set())
        if len(pos) < 2:
            raise ValueError('Usage: countdown "the summer holidays" 2026-12-18')
        wlist = [{"type": "countdown", "label": pos[0], "date": pos[1]}]
    elif cmd == "art":
        pos, opts = _pop_opts(rest, {"--seed", "--caption"}, set())
        style = pos[0] if pos else "phyllotaxis"
        if style not in ("phyllotaxis", "flow", "contours", "ridges", "mandala"):
            raise ValueError(f"Unknown art style {style!r}; expected phyllotaxis|flow|contours|ridges|mandala.")
        wlist = [{
            "type": "art",
            "style": style,
            "seed": int(opts["seed"]) if "seed" in opts else 7,
            "caption": opts.get("caption"),
        }]
    elif cmd == "maze":
        _pos, opts = _pop_opts(rest, {"--size", "--seed"}, set())
        sz = int(opts.get("size", 14))
        wlist = [{
            "type": "maze",
            "cols": sz,
            "rows": round(sz * 1.25),
            "seed": int(opts["seed"]) if "seed" in opts else 7,
            "title": "FIND THE WAY OUT",
        }]
    elif cmd == "sudoku":
        _pos, opts = _pop_opts(rest, {"--level", "--seed"}, {"--solution"})
        wlist = [{
            "type": "sudoku",
            "level": opts.get("level", "medium"),
            "seed": int(opts["seed"]) if "seed" in opts else 7,
            "solution": bool(opts.get("solution", False)),
        }]
    elif cmd == "banner":
        pos, _opts = _pop_opts(rest, set(), set())
        if not pos:
            raise ValueError('Usage: banner "HELLO"')
        wlist = [{"type": "banner", "text": " ".join(pos).upper()}]
    elif cmd == "ruler":
        pos, _opts = _pop_opts(rest, set(), set())
        mm = int(pos[0]) if pos else 120
        wlist = [{"type": "ruler", "length_mm": mm}]
    elif cmd == "coupon":
        pos, opts = _pop_opts(rest, {"--to", "--from", "--expires"}, set())
        if not pos:
            raise ValueError('Usage: coupon "ONE SLEEP-IN" --to Sam --from "The kids"')
        wlist = [{
            "type": "coupon",
            "text": " ".join(pos).upper(),
            "to": opts.get("to"),
            "from": opts.get("from"),
            "expires": opts.get("expires"),
        }]
    elif cmd == "scorepad":
        pos, opts = _pop_opts(rest, {"--title", "--rows"}, set())
        if not pos:
            raise ValueError("Usage: scorepad Sam Ana Tom [--title UNO] [--rows 8]")
        wlist = [{
            "type": "scorepad",
            "title": str(opts.get("title", "SCORES")).upper(),
            "players": pos[:6],
            "rows": int(opts.get("rows", 8)),
        }]
    elif cmd == "labels":
        pos, opts = _pop_opts(rest, {"--sub"}, set())
        if not pos:
            raise ValueError('Usage: labels Flour Sugar "Lab coats" [--sub Pantry]')
        wlist = []
        for item in pos:
            wlist.extend([{"type": "label", "text": item.upper(), "sub": opts.get("sub", "")}, {"type": "cut"}])
    else:
        warnings.append(f"Unknown quick command {cmd!r}; rendered as a big note instead.")
        wlist = [{"type": "big_note", "text": " ".join(tokens).upper(), "invert": False, "max_lines": 4}]

    return {"date": today.isoformat(), "widgets": wlist}, warnings


# ─────────────────────── Rendering pipeline ────────────────────────────────
def render_payload(mode: str, content: Any, width: int) -> tuple[list, list[str]]:
    """Render (mode, content, width) into (list_of_PIL_images, warnings). Never prints."""
    if not isinstance(width, int) or width < 128 or width > 1024 or width % 8 != 0:
        raise ValueError(f"Width must be a multiple of 8 between 128 and 1024 (got {width!r}).")

    mode_l = str(mode or "json").strip().lower()
    warnings: list[str] = []

    with _RENDER_LOCK:
        if mode_l == "json":
            if isinstance(content, str):
                try:
                    data = json.loads(content)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"Invalid JSON: {exc}") from exc
            elif isinstance(content, dict):
                data = content
            else:
                raise ValueError("JSON mode content must be a JSON string or object.")

            if not isinstance(data, dict):
                raise ValueError("Top-level JSON must be an object.")

            try:
                if "widgets" in data:
                    jobs = W.render_spec(data, width=width)
                elif "headline" in data and "weather" in data:
                    ed = dict(data)
                    if isinstance(ed.get("date"), str):
                        ed["date"] = dt.date.fromisoformat(ed["date"])
                    jobs = [N.render(width, ed)]
                elif "headliner" in data and "stages" in data:
                    ed = dict(data)
                    if isinstance(ed.get("date"), str):
                        ed["date"] = dt.date.fromisoformat(ed["date"])
                    G.E.clear()
                    G.E.update(ed)
                    has_card = bool(G.E.get("card"))
                    jobs = [G.render(width, G.body() + ([G.card] if has_card else [G.main_end]))]
                else:
                    raise ValueError(
                        'JSON must contain "widgets" (strip spec), '
                        '"headline"+"weather" (newspaper edition), or "headliner"+"stages" (gig edition).'
                    )
            except SystemExit as exc:
                raise ValueError(str(exc)) from exc

        elif mode_l == "markdown":
            if not isinstance(content, str):
                raise ValueError("Markdown mode content must be a string.")
            spec = markdown_to_spec(content)
            try:
                jobs = W.render_spec(spec, width=width)
            except SystemExit as exc:
                raise ValueError(str(exc)) from exc

        elif mode_l == "quick":
            spec, q_warn = quick_to_spec(content)
            warnings.extend(q_warn)
            try:
                jobs = W.render_spec(spec, width=width)
            except SystemExit as exc:
                raise ValueError(str(exc)) from exc

        else:
            raise ValueError(f"Unsupported mode {mode!r}; expected 'json', 'markdown', or 'quick'.")

    if not jobs:
        warnings.append("Spec produced zero printable strips (e.g. only cut/empty widgets).")
    return jobs, warnings


def _encode_png_data_url(img) -> str:
    buf = io.BytesIO()
    img.convert("L").save(buf, format="PNG", optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}"


# ─────────────────────── Request router (testable) ─────────────────────────
def handle_request_api(
    method: str,
    path: str,
    body: bytes | dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    state: StudioState | None = None,
) -> tuple[int, dict[str, Any] | str, str]:
    """Handle any Studio HTTP request cleanly without requiring a live socket.

    Returns ``(status_code, payload_dict_or_html, content_type)``.
    """
    st = state if state is not None else StudioState()
    hdrs = {k.lower(): v for k, v in (headers or {}).items()}
    route = urlsplit(path).path
    verb = method.upper()

    if verb == "GET" and route in ("/", "/index.html"):
        return 200, render_studio_html(st), "text/html; charset=utf-8"

    if verb == "GET" and route == "/api/status":
        target, port, width = st.effective_config()
        status_text = transports.query_status(target, default_port=port)
        ready = (
            "UNREACHABLE" not in status_text
            and "OFFLINE" not in status_text
            and "PAPER OUT" not in status_text
        )
        return (
            200,
            {
                "ok": True,
                "printer_target": target,
                "printer_status": status_text,
                "printer_ready": ready,
                "width": width,
                "studio_csrf": st.csrf_token,
            },
            "application/json; charset=utf-8",
        )

    if verb == "GET" and route == "/api/presets":
        return (
            200,
            {"ok": True, "presets": load_presets(st.examples_dir)},
            "application/json; charset=utf-8",
        )

    if verb == "POST" and route == "/api/render":
        try:
            payload = _parse_json_body(body)
        except ValueError as exc:
            return 400, {"ok": False, "error": str(exc)}, "application/json; charset=utf-8"

        _, _, default_width = st.effective_config()
        mode = payload.get("mode", "json")
        content = payload.get("content", "")
        width = payload.get("width", default_width)
        try:
            width = int(width)
            jobs, warnings = render_payload(mode, content, width)
        except (ValueError, KeyError, TypeError) as exc:
            return 400, {"ok": False, "error": str(exc)}, "application/json; charset=utf-8"

        rendered_jobs = []
        total_mm = 0.0
        for idx, im in enumerate(jobs):
            mm = round(im.size[1] / 8.0, 1)
            total_mm += mm
            rendered_jobs.append({
                "index": idx,
                "width": im.size[0],
                "height": im.size[1],
                "mm": mm,
                "data_url": _encode_png_data_url(im),
            })

        return (
            200,
            {
                "ok": True,
                "width": width,
                "jobs": rendered_jobs,
                "total_mm": round(total_mm, 1),
                "warnings": warnings,
            },
            "application/json; charset=utf-8",
        )

    if verb == "POST" and route == "/api/print":
        # 1. Strict Origin check (same-origin only)
        origin = hdrs.get("origin", "").strip()
        if not origin or origin.lower() not in {o.lower() for o in st.allowed_origins()}:
            return (
                403,
                {"ok": False, "error": "Forbidden: missing or cross-origin Origin header."},
                "application/json; charset=utf-8",
            )

        # 2. Strict CSRF token check
        csrf = hdrs.get("x-tearoff-csrf", "").strip()
        if not csrf or not hmac.compare_digest(csrf, st.csrf_token):
            return (
                403,
                {"ok": False, "error": "Forbidden: invalid or missing X-Tearoff-CSRF token."},
                "application/json; charset=utf-8",
            )

        # 3. Parse JSON body & require explicit confirm=true
        try:
            payload = _parse_json_body(body)
        except ValueError as exc:
            return 400, {"ok": False, "error": str(exc)}, "application/json; charset=utf-8"

        if payload.get("confirm") is not True:
            return (
                400,
                {"ok": False, "error": "Explicit confirmation required (confirm: true)."},
                "application/json; charset=utf-8",
            )

        target, port, default_width = st.effective_config()
        if not target:
            return (
                400,
                {"ok": False, "error": transports.NO_PRINTER},
                "application/json; charset=utf-8",
            )

        mode = payload.get("mode", "json")
        content = payload.get("content", "")
        width = payload.get("width", default_width)
        force = bool(payload.get("force", False))

        try:
            width = int(width)
            jobs, _warnings = render_payload(mode, content, width)
        except (ValueError, KeyError, TypeError) as exc:
            return 400, {"ok": False, "error": str(exc)}, "application/json; charset=utf-8"

        if not jobs:
            return 400, {"ok": False, "error": "Nothing to print (0 jobs)."}, "application/json; charset=utf-8"

        # 4. Runaway-roll & duplicate safety guard (dry check before sending)
        try:
            guard_meta = st.guard.check(jobs, force=force)
        except transports.PrintGuardError as exc:
            return 409, {"ok": False, "error": str(exc), "guard_blocked": True}, "application/json; charset=utf-8"

        # 5. Pre-flight status check
        pre_status = transports.query_status(target, default_port=port)
        if "UNREACHABLE" in pre_status or "OFFLINE" in pre_status or "PAPER OUT" in pre_status:
            return (
                503,
                {"ok": False, "error": f"NOT PRINTED. {pre_status}"},
                "application/json; charset=utf-8",
            )

        # 6. Send ESC/POS bytes to configured transport; record ONLY on full success
        sent_total = 0
        try:
            combined = b"".join(transports.encode_escpos(im) for im in jobs)
            sent_total = transports.send_bytes(combined, target, default_port=port)
        except (transports.TransportError, ValueError) as exc:
            return 502, {"ok": False, "error": str(exc)}, "application/json; charset=utf-8"

        st.guard.record(guard_meta, target=target)
        return (
            200,
            {
                "ok": True,
                "bytes_sent": sent_total,
                "jobs": len(jobs),
                "total_mm": guard_meta["mm"],
                "sha256": guard_meta["sha256"],
                "printer_target": target,
            },
            "application/json; charset=utf-8",
        )

    return 404, {"ok": False, "error": f"Not found: {verb} {route}"}, "application/json; charset=utf-8"


def _parse_json_body(body: bytes | dict[str, Any] | None) -> dict[str, Any]:
    if isinstance(body, dict):
        return body
    if not body:
        return {}
    try:
        obj = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Malformed JSON request body: {exc}") from exc
    if not isinstance(obj, dict):
        raise ValueError("Request body must be a JSON object.")
    return obj


# ─────────────────────── HTTP Server implementation ────────────────────────
class _StudioHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, server_address, handler_cls, studio_state: StudioState):
        super().__init__(server_address, handler_cls)
        self.studio_state = studio_state
        # Update actual bound port (critical for ephemeral port=0)
        self.studio_state.port = self.server_address[1]


class _StudioHandler(BaseHTTPRequestHandler):
    server: _StudioHTTPServer

    def log_message(self, fmt: str, *args: Any) -> None:
        # Quiet by default unless TEAROFF_STUDIO_LOG is set
        if os.environ.get("TEAROFF_STUDIO_LOG"):
            super().log_message(fmt, *args)

    def _dispatch(self, method: str) -> None:
        body: bytes | None = None
        if method in ("POST", "PUT", "PATCH"):
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length > MAX_REQUEST_BYTES:
                self._write_response(
                    413,
                    {"ok": False, "error": "Request body too large."},
                    "application/json; charset=utf-8",
                )
                return
            body = self.rfile.read(length) if length > 0 else b""

        hdrs = {k: v for k, v in self.headers.items()}
        status, payload, ctype = handle_request_api(
            method,
            self.path,
            body=body,
            headers=hdrs,
            state=self.server.studio_state,
        )
        self._write_response(status, payload, ctype)

    def _write_response(self, status: int, payload: dict[str, Any] | str, ctype: str) -> None:
        if isinstance(payload, dict):
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        else:
            raw = payload.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")


def create_server(
    host: str = "127.0.0.1",
    port: int = 7890,
    *,
    printer_target: str | None = None,
    default_port: int | None = None,
    default_width: int | None = None,
    guard: transports.PrintGuard | None = None,
    examples_dir: Path | None = None,
) -> _StudioHTTPServer:
    """Create (without blocking) a configured Virtual Thermal Printer Studio HTTP server."""
    state = StudioState(
        host=host,
        port=port,
        printer_target=printer_target,
        default_port=default_port,
        default_width=default_width,
        guard=guard,
        examples_dir=examples_dir,
    )
    return _StudioHTTPServer((host, port), _StudioHandler, state)


# ─────────────────────── Offline Single-Page Studio UI ─────────────────────
def render_studio_html(state: StudioState) -> str:
    """Return the self-contained offline HTML/CSS/JS studio page (zero external CDNs)."""
    csrf_js = json.dumps(state.csrf_token)
    return _STUDIO_HTML_TEMPLATE.replace("__STUDIO_CSRF__", csrf_js)


_STUDIO_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Tearoff — Virtual Thermal Printer Studio</title>
<style>
  :root {
    --bg: #121417;
    --panel: #191c22;
    --panel-2: #21252e;
    --border: #2c313d;
    --text: #eceef2;
    --muted: #9aa2b2;
    --accent: #ef6339;
    --accent-hover: #ff764d;
    --ok: #38c172;
    --warn: #f0b429;
    --err: #ef4444;
    --paper: #fbfaf5;
    --paper-edge: #eae6da;
    --mono: ui-monospace, "SFMono-Regular", Menlo, Consolas, "Liberation Mono", monospace;
    --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  }

  * { box-sizing: border-box; }
  html, body {
    margin: 0;
    padding: 0;
    height: 100%;
    background: var(--bg);
    color: var(--text);
    font-family: var(--sans);
    -webkit-font-smoothing: antialiased;
  }

  .app {
    display: grid;
    grid-template-columns: minmax(380px, 46%) 1fr;
    height: 100vh;
    overflow: hidden;
  }

  /* ── Left Editor Pane ── */
  .editor-pane {
    display: flex;
    flex-direction: column;
    background: var(--panel);
    border-right: 1px solid var(--border);
    min-width: 0;
    height: 100vh;
  }

  .topbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 14px 18px;
    border-bottom: 1px solid var(--border);
    background: #15181d;
  }

  .brand {
    display: flex;
    align-items: baseline;
    gap: 10px;
  }
  .brand h1 {
    margin: 0;
    font-size: 16px;
    font-weight: 800;
    letter-spacing: 0.12em;
    text-transform: uppercase;
  }
  .brand .tag {
    font-family: var(--mono);
    font-size: 11px;
    color: var(--accent);
    background: rgba(239, 99, 57, 0.14);
    padding: 2px 7px;
    border-radius: 999px;
    letter-spacing: 0.06em;
  }

  .status-pill {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    font-family: var(--mono);
    font-size: 11.5px;
    color: var(--muted);
    background: var(--panel-2);
    border: 1px solid var(--border);
    padding: 5px 10px;
    border-radius: 999px;
    cursor: pointer;
    max-width: 260px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .status-pill:hover { border-color: #414859; color: var(--text); }
  .dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    flex-shrink: 0;
    background: var(--muted);
  }
  .dot.ok { background: var(--ok); box-shadow: 0 0 8px rgba(56,193,114,0.6); }
  .dot.warn { background: var(--warn); }
  .dot.err { background: var(--err); }

  .controls {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 10px;
    padding: 12px 18px;
    border-bottom: 1px solid var(--border);
  }

  .tabs {
    display: inline-flex;
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 3px;
    gap: 2px;
  }
  .tab {
    border: 0;
    background: transparent;
    color: var(--muted);
    font-size: 12.5px;
    font-weight: 600;
    padding: 6px 12px;
    border-radius: 6px;
    cursor: pointer;
    transition: all 0.15s ease;
  }
  .tab:hover { color: var(--text); }
  .tab.active {
    background: var(--panel-2);
    color: var(--text);
    box-shadow: 0 1px 2px rgba(0,0,0,0.35);
  }

  .width-toggle {
    display: inline-flex;
    margin-left: auto;
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 3px;
    gap: 2px;
  }
  .width-btn {
    border: 0;
    background: transparent;
    color: var(--muted);
    font-family: var(--mono);
    font-size: 11.5px;
    padding: 5px 10px;
    border-radius: 6px;
    cursor: pointer;
  }
  .width-btn.active {
    background: var(--accent);
    color: #fff;
    font-weight: 700;
  }

  .preset-row {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 10px 18px;
    border-bottom: 1px solid var(--border);
    background: rgba(0,0,0,0.12);
  }
  .preset-row label {
    font-size: 11.5px;
    font-weight: 600;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    color: var(--muted);
  }
  .preset-row select {
    flex: 1;
    background: var(--bg);
    color: var(--text);
    border: 1px solid var(--border);
    border-radius: 7px;
    padding: 7px 10px;
    font-size: 13px;
    outline: none;
  }
  .preset-row select:focus { border-color: var(--accent); }

  .quick-chips {
    display: none;
    flex-wrap: wrap;
    gap: 6px;
    padding: 10px 18px 0;
  }
  .quick-chips.visible { display: flex; }
  .chip {
    background: var(--panel-2);
    border: 1px solid var(--border);
    color: var(--muted);
    font-family: var(--mono);
    font-size: 11px;
    padding: 4px 9px;
    border-radius: 6px;
    cursor: pointer;
  }
  .chip:hover { color: var(--text); border-color: var(--accent); }

  .editor-wrap {
    flex: 1;
    display: flex;
    flex-direction: column;
    padding: 14px 18px;
    min-height: 0;
  }
  #editor {
    flex: 1;
    width: 100%;
    resize: none;
    background: #0f1115;
    color: #e6ebf5;
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 14px;
    font-family: var(--mono);
    font-size: 13px;
    line-height: 1.55;
    outline: none;
    tab-size: 2;
  }
  #editor:focus { border-color: var(--accent); }

  .banner {
    display: none;
    margin-top: 10px;
    padding: 9px 12px;
    border-radius: 8px;
    font-family: var(--mono);
    font-size: 12px;
    line-height: 1.45;
  }
  .banner.error {
    display: block;
    background: rgba(239, 68, 68, 0.14);
    border: 1px solid rgba(239, 68, 68, 0.4);
    color: #fca5a5;
  }
  .banner.warn {
    display: block;
    background: rgba(240, 180, 41, 0.14);
    border: 1px solid rgba(240, 180, 41, 0.4);
    color: #fde68a;
  }
  .banner.ok {
    display: block;
    background: rgba(56, 193, 114, 0.14);
    border: 1px solid rgba(56, 193, 114, 0.4);
    color: #86efac;
  }

  .editor-footer {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 12px 18px;
    border-top: 1px solid var(--border);
    background: #15181d;
    gap: 10px;
  }
  .hint {
    font-family: var(--mono);
    font-size: 11.5px;
    color: var(--muted);
  }
  kbd {
    background: var(--panel-2);
    border: 1px solid var(--border);
    border-radius: 4px;
    padding: 1px 5px;
    font-family: var(--mono);
    font-size: 11px;
    color: var(--text);
  }

  .btn {
    border: 1px solid var(--border);
    background: var(--panel-2);
    color: var(--text);
    font-size: 13px;
    font-weight: 600;
    padding: 8px 14px;
    border-radius: 8px;
    cursor: pointer;
    transition: all 0.15s ease;
    display: inline-flex;
    align-items: center;
    gap: 7px;
  }
  .btn:hover:not(:disabled) { border-color: #4b5468; background: #292f3b; }
  .btn:disabled { opacity: 0.45; cursor: not-allowed; }
  .btn.primary {
    background: var(--accent);
    border-color: var(--accent);
    color: #fff;
  }
  .btn.primary:hover:not(:disabled) {
    background: var(--accent-hover);
    border-color: var(--accent-hover);
  }

  /* ── Right Virtual Thermal Printer Bay ── */
  .preview-pane {
    display: flex;
    flex-direction: column;
    min-width: 0;
    height: 100vh;
    background-color: #0e1014;
    background-image: radial-gradient(rgba(255,255,255,0.06) 1px, transparent 1px);
    background-size: 20px 20px;
  }

  .preview-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 12px 22px;
    border-bottom: 1px solid var(--border);
    background: rgba(21, 24, 29, 0.92);
    gap: 12px;
  }
  .meter {
    display: flex;
    align-items: center;
    gap: 12px;
    font-family: var(--mono);
    font-size: 12.5px;
  }
  .meter-badge {
    background: var(--panel-2);
    border: 1px solid var(--border);
    padding: 4px 10px;
    border-radius: 6px;
    color: var(--text);
  }
  .meter-sub { color: var(--muted); font-size: 11.5px; }
  .preview-actions { display: flex; gap: 8px; }

  .stage {
    flex: 1;
    overflow-y: auto;
    padding: 26px 28px 64px;
    display: flex;
    flex-direction: column;
    align-items: center;
  }

  /* Thermal Printer Feed Slot Lip */
  .printer-lip {
    width: 440px;
    max-width: 92%;
    height: 20px;
    background: linear-gradient(180deg, #272b34 0%, #171a20 55%, #07080a 100%);
    border: 1px solid #353b47;
    border-radius: 10px;
    box-shadow: 0 12px 24px rgba(0, 0, 0, 0.55);
    position: relative;
    z-index: 2;
  }
  .printer-lip::after {
    content: "";
    position: absolute;
    left: 22px;
    right: 22px;
    bottom: 4px;
    height: 5px;
    background: #040507;
    border-radius: 3px;
    box-shadow: inset 0 2px 4px rgba(0,0,0,0.9);
  }

  .roll-container {
    margin-top: -6px;
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 26px;
    width: 100%;
  }

  @keyframes paperFeed {
    0% { opacity: 0.25; transform: translateY(-28px); }
    100% { opacity: 1; transform: translateY(0); }
  }

  .strip-row {
    display: flex;
    align-items: flex-start;
    gap: 14px;
    animation: paperFeed 0.34s cubic-bezier(0.22, 1, 0.36, 1);
  }

  /* Physical mm scale bar along left of paper */
  .mm-ruler {
    width: 38px;
    position: relative;
    font-family: var(--mono);
    font-size: 10px;
    color: #7c8599;
    user-select: none;
    margin-top: 12px;
    flex-shrink: 0;
  }
  .mm-tick {
    position: absolute;
    right: 0;
    display: flex;
    align-items: center;
    gap: 4px;
    transform: translateY(-50%);
  }
  .mm-tick::after {
    content: "";
    display: block;
    width: 8px;
    height: 1px;
    background: #555e72;
  }
  .mm-tick.major { color: #b4bdcf; font-weight: 700; }
  .mm-tick.major::after { width: 13px; background: #8f9bb3; }

  /* Realistic Thermal Paper Strip with CSS serrated zig-zag tear-off edges */
  .paper-wrap {
    position: relative;
    filter: drop-shadow(0 16px 28px rgba(0, 0, 0, 0.52));
  }
  .paper {
    position: relative;
    background: var(--paper);
    padding: 12px 10px;
    width: 384px;
    max-width: 84vw;
  }
  .paper.w58 { width: 274px; }
  .paper::before,
  .paper::after {
    content: "";
    position: absolute;
    left: 0;
    right: 0;
    height: 10px;
    background-size: 14px 10px;
    background-repeat: repeat-x;
  }
  .paper::before {
    top: -10px;
    background-image:
      linear-gradient(135deg, transparent 50%, var(--paper) 50%),
      linear-gradient(225deg, transparent 50%, var(--paper) 50%);
    background-position: 0 0, 7px 0;
  }
  .paper::after {
    bottom: -10px;
    background-image:
      linear-gradient(315deg, transparent 50%, var(--paper) 50%),
      linear-gradient(45deg, transparent 50%, var(--paper) 50%);
    background-position: 0 0, 7px 0;
  }
  .paper img {
    display: block;
    width: 100%;
    height: auto;
    image-rendering: pixelated;
    mix-blend-mode: multiply;
  }

  .cut-sep {
    display: flex;
    align-items: center;
    gap: 10px;
    width: 360px;
    max-width: 80vw;
    color: var(--muted);
    font-family: var(--mono);
    font-size: 11px;
    letter-spacing: 0.1em;
    text-transform: uppercase;
  }
  .cut-sep::before,
  .cut-sep::after {
    content: "";
    flex: 1;
    border-top: 1px dashed #3f4656;
  }

  /* ── Print Confirmation Modal ── */
  .modal-backdrop {
    display: none;
    position: fixed;
    inset: 0;
    background: rgba(7, 9, 13, 0.72);
    backdrop-filter: blur(4px);
    z-index: 100;
    align-items: center;
    justify-content: center;
    padding: 20px;
  }
  .modal-backdrop.open { display: flex; }
  .modal {
    width: 440px;
    max-width: 100%;
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 14px;
    padding: 22px;
    box-shadow: 0 24px 60px rgba(0, 0, 0, 0.65);
  }
  .modal h2 { margin: 0 0 8px; font-size: 17px; }
  .modal p { margin: 0 0 14px; color: var(--muted); font-size: 13.5px; line-height: 1.5; }
  .modal-facts {
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: 9px;
    padding: 12px 14px;
    font-family: var(--mono);
    font-size: 12px;
    display: grid;
    grid-template-columns: auto 1fr;
    gap: 6px 14px;
    margin-bottom: 14px;
  }
  .modal-facts .k { color: var(--muted); }
  .force-row {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 12.5px;
    color: var(--muted);
    margin-bottom: 18px;
    cursor: pointer;
  }
  .modal-actions {
    display: flex;
    justify-content: flex-end;
    gap: 10px;
  }

  @media (max-width: 900px) {
    .app { grid-template-columns: 1fr; height: auto; overflow: visible; }
    .editor-pane, .preview-pane { height: auto; min-height: 60vh; }
  }
</style>
</head>
<body>
<div class="app">
  <!-- Left panel: editor -->
  <section class="editor-pane">
    <header class="topbar">
      <div class="brand">
        <h1>TEAROFF</h1>
        <span class="tag">STUDIO</span>
      </div>
      <button id="status-pill" class="status-pill" title="Click to refresh printer status">
        <span id="status-dot" class="dot"></span>
        <span id="status-text">Checking printer…</span>
      </button>
    </header>

    <div class="controls">
      <div class="tabs" role="tablist">
        <button class="tab" data-mode="quick">Quick</button>
        <button class="tab active" data-mode="json">Strip JSON</button>
        <button class="tab" data-mode="markdown">Markdown</button>
      </div>
      <div class="width-toggle" role="group" aria-label="Paper width">
        <button class="width-btn active" data-width="576">80 mm (576px)</button>
        <button class="width-btn" data-width="384">58 mm (384px)</button>
      </div>
    </div>

    <div class="preset-row">
      <label for="preset-select">Preset</label>
      <select id="preset-select"></select>
    </div>

    <div id="quick-chips" class="quick-chips">
      <button class="chip" data-quick='note "Back in 10 minutes" --invert --from "Sam"'>note</button>
      <button class="chip" data-quick='todo "Desk Sprint" "Ship PR" "Update docs" --blank 2'>todo</button>
      <button class="chip" data-quick='shop Milk Bananas Sourdough "2 avocados" --store "Market"'>shop</button>
      <button class="chip" data-quick='wifi "StudioWiFi" "paper-roll-2026"'>wifi</button>
      <button class="chip" data-quick='qr "https://example.com" --caption "Scan me"'>qr</button>
      <button class="chip" data-quick='art phyllotaxis --seed 7 --caption "Golden spiral"'>art</button>
      <button class="chip" data-quick='maze --size 14 --seed 42'>maze</button>
      <button class="chip" data-quick='ruler 100'>ruler</button>
    </div>

    <div class="editor-wrap">
      <textarea id="editor" spellcheck="false" placeholder="Write a strip JSON spec, Markdown document, or Quick command..."></textarea>
      <div id="banner" class="banner"></div>
    </div>

    <footer class="editor-footer">
      <span class="hint">Press <kbd>Ctrl</kbd>+<kbd>Enter</kbd> to render preview</span>
      <button id="render-btn" class="btn primary">Render Preview</button>
    </footer>
  </section>

  <!-- Right panel: virtual thermal printer -->
  <section class="preview-pane">
    <div class="preview-bar">
      <div class="meter">
        <span id="length-meter" class="meter-badge">~0 mm</span>
        <span id="dim-meter" class="meter-sub">Ready</span>
      </div>
      <div class="preview-actions">
        <button id="download-btn" class="btn" disabled>Download PNG</button>
        <button id="print-btn" class="btn primary" disabled>Print to Printer</button>
      </div>
    </div>

    <div class="stage">
      <div class="printer-lip" aria-hidden="true"></div>
      <div id="roll" class="roll-container"></div>
    </div>
  </section>
</div>

<!-- Print Confirmation Modal -->
<div id="print-modal" class="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="modal-title">
  <div class="modal">
    <h2 id="modal-title">Confirm Thermal Print</h2>
    <p>Send the rendered strip to your configured receipt printer. Preview never prints automatically.</p>
    <div class="modal-facts">
      <span class="k">Printer</span><span id="m-target">—</span>
      <span class="k">Status</span><span id="m-status">—</span>
      <span class="k">Paper</span><span id="m-paper">—</span>
    </div>
    <label class="force-row">
      <input type="checkbox" id="force-check" />
      <span>Force print (override PrintGuard duplicate &amp; hourly mm limit)</span>
    </label>
    <div class="modal-actions">
      <button id="modal-cancel" class="btn">Cancel</button>
      <button id="modal-confirm" class="btn primary">Print Now</button>
    </div>
  </div>
</div>

<script>
(() => {
  let studioCsrf = __STUDIO_CSRF__;
  let currentMode = "json";
  let currentWidth = 576;
  let presets = [];
  let lastRender = null;
  let lastStatus = null;

  const editor = document.getElementById("editor");
  const presetSelect = document.getElementById("preset-select");
  const quickChips = document.getElementById("quick-chips");
  const banner = document.getElementById("banner");
  const roll = document.getElementById("roll");
  const lengthMeter = document.getElementById("length-meter");
  const dimMeter = document.getElementById("dim-meter");
  const renderBtn = document.getElementById("render-btn");
  const downloadBtn = document.getElementById("download-btn");
  const printBtn = document.getElementById("print-btn");
  const statusPill = document.getElementById("status-pill");
  const statusDot = document.getElementById("status-dot");
  const statusText = document.getElementById("status-text");

  const modal = document.getElementById("print-modal");
  const mTarget = document.getElementById("m-target");
  const mStatus = document.getElementById("m-status");
  const mPaper = document.getElementById("m-paper");
  const forceCheck = document.getElementById("force-check");
  const modalCancel = document.getElementById("modal-cancel");
  const modalConfirm = document.getElementById("modal-confirm");

  function showBanner(kind, msg) {
    banner.className = "banner" + (msg ? " " + kind : "");
    banner.textContent = msg || "";
  }

  function setMode(mode) {
    currentMode = mode;
    document.querySelectorAll(".tab").forEach(el => {
      el.classList.toggle("active", el.dataset.mode === mode);
    });
    quickChips.classList.toggle("visible", mode === "quick");
  }

  function setWidth(w) {
    currentWidth = Number(w);
    document.querySelectorAll(".width-btn").forEach(el => {
      el.classList.toggle("active", Number(el.dataset.width) === currentWidth);
    });
  }

  async function refreshStatus() {
    try {
      const res = await fetch("/api/status");
      const data = await res.json();
      lastStatus = data;
      if (data.studio_csrf) studioCsrf = data.studio_csrf;
      statusText.textContent = data.printer_status || "No printer";
      statusPill.title = data.printer_status || "";
      statusDot.className = "dot " + (data.printer_ready ? "ok" : (data.printer_target ? "err" : "warn"));
    } catch (err) {
      statusDot.className = "dot err";
      statusText.textContent = "Studio offline";
    }
  }

  async function loadPresetList() {
    const res = await fetch("/api/presets");
    const data = await res.json();
    presets = data.presets || [];
    presetSelect.innerHTML = "";
    for (const p of presets) {
      const opt = document.createElement("option");
      opt.value = p.id;
      opt.textContent = `${p.name} — ${p.mode.toUpperCase()}`;
      presetSelect.appendChild(opt);
    }
    if (presets.length > 0) {
      applyPreset(presets[0].id, true);
    }
  }

  function applyPreset(id, autoRender) {
    const p = presets.find(x => x.id === id);
    if (!p) return;
    setMode(p.mode);
    editor.value = p.content;
    if (autoRender) doRender();
  }

  function buildRuler(heightPx, displayHeightPx) {
    const ruler = document.createElement("div");
    ruler.className = "mm-ruler";
    ruler.style.height = `${Math.round(displayHeightPx)}px`;
    const totalMm = heightPx / 8.0;
    const stepMm = totalMm > 260 ? 50 : 20;
    for (let mm = 0; mm <= totalMm; mm += 10) {
      const top = (mm / Math.max(1, totalMm)) * displayHeightPx;
      const tick = document.createElement("div");
      const isMajor = (mm % stepMm === 0);
      tick.className = "mm-tick" + (isMajor ? " major" : "");
      tick.style.top = `${top.toFixed(1)}px`;
      tick.textContent = isMajor ? `${mm}` : "";
      ruler.appendChild(tick);
    }
    return ruler;
  }

  async function doRender() {
    renderBtn.disabled = true;
    renderBtn.textContent = "Rendering…";
    showBanner("", "");
    try {
      const res = await fetch("/api/render", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          mode: currentMode,
          content: editor.value,
          width: currentWidth,
        }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        showBanner("error", data.error || "Render failed.");
        return;
      }
      lastRender = data;
      roll.innerHTML = "";
      const is58 = data.width <= 384;
      const innerDisplayW = is58 ? 254 : 364;

      data.jobs.forEach((job, idx) => {
        if (idx > 0) {
          const sep = document.createElement("div");
          sep.className = "cut-sep";
          sep.textContent = "✂ auto cut";
          roll.appendChild(sep);
        }
        const row = document.createElement("div");
        row.className = "strip-row";
        const displayH = (job.height / job.width) * innerDisplayW;
        row.appendChild(buildRuler(job.height, displayH));

        const wrap = document.createElement("div");
        wrap.className = "paper-wrap";
        const paper = document.createElement("div");
        paper.className = "paper" + (is58 ? " w58" : "");
        const img = document.createElement("img");
        img.src = job.data_url;
        img.alt = `Thermal strip part ${idx + 1}`;
        paper.appendChild(img);
        wrap.appendChild(paper);
        row.appendChild(wrap);
        roll.appendChild(row);
      });

      const pieces = data.jobs.length;
      lengthMeter.textContent = `~${Math.round(data.total_mm)} mm`;
      dimMeter.textContent = `${data.width} px wide · ${pieces} piece${pieces === 1 ? "" : "s"}`;
      downloadBtn.disabled = pieces === 0;
      printBtn.disabled = pieces === 0;

      if (data.warnings && data.warnings.length) {
        showBanner("warn", data.warnings.join(" "));
      }
    } catch (err) {
      showBanner("error", "Could not reach studio server: " + err.message);
    } finally {
      renderBtn.disabled = false;
      renderBtn.textContent = "Render Preview";
    }
  }

  function downloadAllPng() {
    if (!lastRender || !lastRender.jobs.length) return;
    lastRender.jobs.forEach((job, idx) => {
      const a = document.createElement("a");
      a.href = job.data_url;
      a.download = lastRender.jobs.length === 1
        ? "tearoff-strip.png"
        : `tearoff-strip-part${idx + 1}.png`;
      document.body.appendChild(a);
      a.click();
      a.remove();
    });
  }

  function openPrintModal() {
    if (!lastRender) return;
    mTarget.textContent = (lastStatus && lastStatus.printer_target) || "(none configured)";
    mStatus.textContent = (lastStatus && lastStatus.printer_status) || "unknown";
    mPaper.textContent = `~${Math.round(lastRender.total_mm)} mm · ${lastRender.jobs.length} piece(s) · ${lastRender.width}px`;
    forceCheck.checked = false;
    modal.classList.add("open");
  }

  function closePrintModal() {
    modal.classList.remove("open");
  }

  async function confirmPrint() {
    modalConfirm.disabled = true;
    modalConfirm.textContent = "Printing…";
    try {
      const res = await fetch("/api/print", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Tearoff-CSRF": studioCsrf,
        },
        body: JSON.stringify({
          mode: currentMode,
          content: editor.value,
          width: currentWidth,
          confirm: true,
          force: forceCheck.checked,
        }),
      });
      const data = await res.json();
      closePrintModal();
      if (!res.ok || !data.ok) {
        showBanner("error", data.error || "Print failed.");
      } else {
        showBanner("ok", `Printed ${data.jobs} piece(s) (~${Math.round(data.total_mm)} mm, ${data.bytes_sent} bytes).`);
      }
      refreshStatus();
    } catch (err) {
      closePrintModal();
      showBanner("error", "Print request failed: " + err.message);
    } finally {
      modalConfirm.disabled = false;
      modalConfirm.textContent = "Print Now";
    }
  }

  // Event bindings
  document.querySelectorAll(".tab").forEach(btn => {
    btn.addEventListener("click", () => {
      const targetMode = btn.dataset.mode;
      setMode(targetMode);
      const starter = presets.find(p => p.mode === targetMode);
      if (starter && !editor.value.trim()) {
        editor.value = starter.content;
      }
    });
  });

  document.querySelectorAll(".width-btn").forEach(btn => {
    btn.addEventListener("click", () => {
      setWidth(btn.dataset.width);
      doRender();
    });
  });

  document.querySelectorAll(".chip").forEach(chip => {
    chip.addEventListener("click", () => {
      setMode("quick");
      editor.value = chip.dataset.quick;
      doRender();
    });
  });

  presetSelect.addEventListener("change", () => applyPreset(presetSelect.value, true));
  renderBtn.addEventListener("click", doRender);
  downloadBtn.addEventListener("click", downloadAllPng);
  printBtn.addEventListener("click", openPrintModal);
  statusPill.addEventListener("click", refreshStatus);
  modalCancel.addEventListener("click", closePrintModal);
  modalConfirm.addEventListener("click", confirmPrint);
  modal.addEventListener("click", e => { if (e.target === modal) closePrintModal(); });

  editor.addEventListener("keydown", e => {
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
      e.preventDefault();
      doRender();
    }
  });

  refreshStatus();
  loadPresetList();
})();
</script>
</body>
</html>
"""


# ─────────────────────────── CLI entrypoint ────────────────────────────────
def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Tearoff Virtual Thermal Printer Studio")
    ap.add_argument("--host", default="127.0.0.1", help="Bind address (default 127.0.0.1)")
    ap.add_argument("--port", type=int, default=7890, help="HTTP port (default 7890)")
    ap.add_argument("--printer", help="Override configured printer target URI")
    ap.add_argument("--open", action="store_true", help="Open the studio in the default browser")
    args = ap.parse_args(argv)

    srv = create_server(host=args.host, port=args.port, printer_target=args.printer)
    url = f"http://{args.host}:{srv.server_address[1]}/"
    print(f"Tearoff Studio running at {url}  (Ctrl+C to stop)")
    if args.open:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Tearoff Studio.")
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
