#!/usr/bin/env python3
"""Zero-dependency pure-Python stdlib MCP JSON-RPC 2.0 stdio server for tearoff.

Exposes 6 MCP tools over newline-delimited JSON-RPC 2.0 on stdin/stdout:
  - tearoff_status
  - tearoff_widgets
  - tearoff_facts
  - tearoff_render_strip
  - tearoff_quick
  - tearoff_receipt

All logging/diagnostics go strictly to stderr; stdout is reserved exclusively
for valid JSON-RPC 2.0 responses.
"""
import base64
import contextlib
import datetime as dt
import io
import json
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from PIL import Image  # noqa: E402

import briefing as N  # noqa: E402
import facts as F  # noqa: E402
import job_receipt as JR  # noqa: E402
import lint_layout as LINT  # noqa: E402
import receipt_sources as RS  # noqa: E402
import widgets as W  # noqa: E402

SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "tearoff", "version": "0.2.0"}

QUICK_KINDS = [
    "todo",
    "shop",
    "note",
    "countdown",
    "calendar",
    "maze",
    "sudoku",
    "art",
    "qr",
    "wifi",
    "banner",
    "labels",
    "scorepad",
]

RECEIPT_SOURCES = ["git", "claude", "hermes", "codex", "agy"]

MAX_PREVIEW_PIECES = 4
MAX_PREVIEW_HEIGHT = 1800
MAX_PREVIEW_WIDTH = 576


def _log(msg):
    sys.stderr.write(f"[tearoff-mcp] {msg}\n")
    sys.stderr.flush()


def _encode_preview_png(img, max_width=MAX_PREVIEW_WIDTH, max_height=MAX_PREVIEW_HEIGHT):
    """Encode a PIL Image as a compact base64 PNG MCP ImageContent block."""
    preview = img
    w, h = preview.size
    scale = 1.0
    if w > max_width:
        scale = min(scale, max_width / w)
    if h > max_height:
        scale = min(scale, max_height / h)
    if scale < 1.0:
        new_w = max(1, int(round(w * scale)))
        new_h = max(1, int(round(h * scale)))
        preview = preview.convert("L").resize((new_w, new_h), Image.Resampling.LANCZOS)

    buf = io.BytesIO()
    preview.save(buf, format="PNG", optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return {
        "type": "image",
        "data": b64,
        "mimeType": "image/png",
    }


def _print_jobs(jobs):
    """Verify printer status and send all rendered images. Raises RuntimeError on failure."""
    if os.environ.get("TEAROFF_DRY_RUN"):
        raise RuntimeError("NOT PRINTED. Printing is disabled in dry-run mode (TEAROFF_DRY_RUN).")
    st = N.status()
    if any(bad in st for bad in ("UNREACHABLE", "OFFLINE", "PAPER OUT")):
        raise RuntimeError(f"NOT PRINTED. {st}. Nothing was sent.")
    bytes_sent = []
    for im in jobs:
        try:
            bytes_sent.append(N.send(im))
        except SystemExit as exc:
            raise RuntimeError(str(exc)) from exc
    return {"bytes_sent": bytes_sent, "total_bytes": sum(bytes_sent), "status_before": st}


def _piece_summaries(jobs):
    out = []
    for idx, im in enumerate(jobs, start=1):
        w, h = im.size
        out.append({
            "piece": idx,
            "width_px": w,
            "height_px": h,
            "length_mm": round(h / LINT.DOTS_PER_MM, 1),
        })
    return out


def _render_and_package(spec, width=None, do_print=False, force=False, extra_summary=None):
    """Lint, render, optionally print, and return MCP content blocks + isError flag."""
    width = int(width or N.CONFIG["width"])

    # Static spec check first so we catch invalid specs before rendering
    static_errors, _ = LINT._check_spec_only(spec)
    if static_errors:
        lint = LINT.lint_spec(spec, width=width)
        payload = {"ok": False, "printed": False, "lint": lint}
        if extra_summary:
            payload.update(extra_summary)
        return {
            "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}],
            "isError": True,
        }

    try:
        jobs = W.render_spec(spec, width=width)
    except (SystemExit, Exception) as exc:
        return {
            "content": [{"type": "text", "text": f"Render failed: {exc}"}],
            "isError": True,
        }

    lint = LINT.lint_spec(spec, width=width, jobs=jobs)
    if not lint["ok"] and not force:
        images = [_encode_preview_png(im) for im in jobs[:MAX_PREVIEW_PIECES]]
        payload = {
            "ok": False,
            "printed": False,
            "pieces": _piece_summaries(jobs),
            "lint": lint,
            "hint": "Fix the lint errors above, or pass force=true to override non-fatal layout limits.",
        }
        if extra_summary:
            payload.update(extra_summary)
        return {
            "content": images + [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}],
            "isError": True,
        }

    print_info = None
    if do_print:
        try:
            print_info = _print_jobs(jobs)
        except RuntimeError as exc:
            images = [_encode_preview_png(im) for im in jobs[:MAX_PREVIEW_PIECES]]
            payload = {
                "ok": False,
                "printed": False,
                "print_error": str(exc),
                "pieces": _piece_summaries(jobs),
                "lint": lint,
            }
            if extra_summary:
                payload.update(extra_summary)
            return {
                "content": images + [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}],
                "isError": True,
            }

    images = [_encode_preview_png(im) for im in jobs[:MAX_PREVIEW_PIECES]]
    summary = {
        "ok": True,
        "printed": bool(do_print),
        "width_px": width,
        "pieces": _piece_summaries(jobs),
        "preview_count": len(images),
        "lint": lint,
    }
    if len(jobs) > MAX_PREVIEW_PIECES:
        summary["preview_truncated"] = f"Showing first {MAX_PREVIEW_PIECES} of {len(jobs)} pieces."
    if print_info:
        summary["print"] = print_info
    if extra_summary:
        summary.update(extra_summary)

    return {
        "content": images + [{"type": "text", "text": json.dumps(summary, indent=2, ensure_ascii=False)}],
        "isError": False,
    }


def _build_quick_spec(kind, args):
    """Build a tearoff widget spec for tearoff_quick, matching quick.py semantics."""
    args = dict(args or {})
    today = dt.date.today()
    stamp = today.strftime("%a %-d %b %Y")
    widgets = []

    if kind == "todo":
        title = str(args.get("title") or "TO DO")
        items = list(args.get("items") or [])
        blank = int(args.get("blank", 2))
        small = bool(args.get("small", False))
        widgets = [
            {"type": "title", "text": title.upper(), "sub": stamp},
            {"type": "checklist", "items": items, "blank": blank, "size": 23 if small else 28},
        ]
    elif kind == "shop":
        raw_items = list(args.get("items") or [])
        if not raw_items:
            raise ValueError("shop requires a non-empty 'items' list.")
        loose, named = [], []
        for it in raw_items:
            s = str(it)
            if ":" in s:
                head, rest = s.split(":", 1)
                named.append([
                    head.strip().upper(),
                    [x.strip() for x in rest.split(",") if x.strip()],
                ])
            else:
                loose += [x.strip() for x in s.split(",") if x.strip()]
        widgets = [{
            "type": "shopping_list",
            "title": str(args.get("title") or "SHOPPING").upper(),
            "store": args.get("store"),
            "when": stamp,
            "groups": named + W.sort_into_aisles(loose),
            "blank": int(args.get("blank", 2)),
        }]
    elif kind == "note":
        text = str(args.get("text") or "").strip()
        if not text:
            raise ValueError("note requires 'text'.")
        widgets = [{
            "type": "big_note",
            "text": text.upper(),
            "invert": bool(args.get("invert", False)),
            "max_lines": int(args.get("max_lines", 4)),
        }]
        sender = args.get("from") or args.get("sender")
        if sender:
            widgets.append({
                "type": "text",
                "align": "center",
                "font": "serifi",
                "size": 24,
                "text": f"{sender}, {stamp}",
            })
    elif kind == "countdown":
        label = str(args.get("label") or "").strip()
        date_str = str(args.get("date") or "").strip()
        if not label or not date_str:
            raise ValueError("countdown requires 'label' and 'date' (YYYY-MM-DD).")
        widgets = [{"type": "countdown", "label": label, "date": date_str}]
    elif kind == "calendar":
        month = str(args.get("month") or today.strftime("%Y-%m"))
        ring = [int(x) for x in (args.get("ring") or [])]
        marks = [int(x) for x in (args.get("mark") or args.get("marks") or [])]
        widgets = [{
            "type": "month",
            "month": month,
            "ring": ring,
            "marks": marks,
            "today": today.day if today.strftime("%Y-%m") == month else 0,
        }]
    elif kind == "maze":
        size = int(args.get("size", 16))
        widgets = [{
            "type": "maze",
            "cols": size,
            "rows": round(size * 1.25),
            "seed": args.get("seed"),
            "title": str(args.get("title") or "FIND THE WAY OUT"),
        }]
    elif kind == "sudoku":
        level = str(args.get("level") or "easy")
        if level not in ("easy", "medium", "hard"):
            raise ValueError("sudoku 'level' must be easy, medium, or hard.")
        widgets = [{
            "type": "sudoku",
            "level": level,
            "seed": args.get("seed"),
            "solution": bool(args.get("solution", False)),
        }]
    elif kind == "art":
        style = str(args.get("style") or "phyllotaxis")
        if style not in ("phyllotaxis", "flow", "contours", "ridges", "mandala"):
            raise ValueError("art 'style' must be phyllotaxis, flow, contours, ridges, or mandala.")
        widgets = [{
            "type": "art",
            "style": style,
            "seed": args.get("seed"),
            "caption": args.get("caption"),
        }]
    elif kind == "qr":
        data = str(args.get("data") or "").strip()
        if not data:
            raise ValueError("qr requires 'data'.")
        obj = {"type": "qr", "data": data, "caption": args.get("caption")}
        if args.get("size"):
            obj["size"] = int(args["size"])
        widgets = [obj]
    elif kind == "wifi":
        ssid = str(args.get("ssid") or "")
        password = str(args.get("password") or "")
        if not ssid:
            raise ValueError("wifi requires 'ssid'.")
        esc = lambda s: "".join("\\" + c if c in '\\;,:"' else c for c in s)
        widgets = [
            {"type": "title", "text": "WIFI", "sub": "point your camera at the code"},
            {"type": "qr", "data": f"WIFI:T:WPA;S:{esc(ssid)};P:{esc(password)};;", "size": 380},
            {"type": "keyvalue", "rows": [["Network", ssid], ["Password", password]]},
        ]
    elif kind == "banner":
        text = str(args.get("text") or "").strip()
        if not text:
            raise ValueError("banner requires 'text'.")
        widgets = [{"type": "banner", "text": text.upper()}]
    elif kind == "labels":
        texts = list(args.get("texts") or [])
        if not texts:
            raise ValueError("labels requires a non-empty 'texts' list.")
        sub = str(args.get("sub") or "")
        for t in texts:
            widgets += [{"type": "label", "text": str(t).upper(), "sub": sub}, {"type": "cut"}]
    elif kind == "scorepad":
        players = list(args.get("players") or [])
        if not players:
            raise ValueError("scorepad requires a non-empty 'players' list.")
        widgets = [{
            "type": "scorepad",
            "title": str(args.get("title") or "SCORES").upper(),
            "players": [str(p) for p in players],
            "rows": int(args.get("rows", 10)),
        }]
    else:
        raise ValueError(f"Unknown quick print kind {kind!r}. Choose from: {', '.join(QUICK_KINDS)}")

    return {"date": today.isoformat(), "widgets": widgets}


# ────────────────────────── tool definitions ───────────────────────────────
TOOLS = [
    {
        "name": "tearoff_status",
        "description": "Check thermal printer online/paper status and return active tearoff configuration (printer_host, width, place).",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "tearoff_widgets",
        "description": "List available tearoff widgets (optionally filtered by group) or get the full working example JSON for a specific widget name.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "group": {
                    "type": "string",
                    "description": "Optional widget group filter (structure, day, data, words, fun, class, home, make).",
                },
                "name": {
                    "type": "string",
                    "description": "Optional specific widget name to retrieve its full description and working example JSON.",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "tearoff_facts",
        "description": "Fetch live Open-Meteo weather, moon phase, and day facts for a date (or 7-day week forecast).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "date": {
                    "type": "string",
                    "description": "Target date in YYYY-MM-DD format (start date when week=true).",
                },
                "week": {
                    "type": "boolean",
                    "description": "If true, fetch a 7-day summary starting at date.",
                    "default": False,
                },
                "lat": {"type": "number", "description": "Optional latitude override."},
                "lon": {"type": "number", "description": "Optional longitude override."},
                "place": {"type": "string", "description": "Optional place label override."},
            },
            "required": ["date"],
            "additionalProperties": False,
        },
    },
    {
        "name": "tearoff_render_strip",
        "description": "Lint and render a tearoff widget spec JSON into 1-bit strip PNG preview(s). Never prints unless print=true.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "spec": {
                    "type": "object",
                    "description": "Tearoff strip spec JSON object containing a 'widgets' list.",
                },
                "width": {
                    "type": "integer",
                    "description": "Paper width in dots (576 for 80 mm paper, 384 for 58 mm paper).",
                },
                "print": {
                    "type": "boolean",
                    "description": "If true, verify printer status and send the strip to the thermal printer. Defaults to false (preview only).",
                    "default": False,
                },
                "force": {
                    "type": "boolean",
                    "description": "If true, allow rendering/printing even when layout length errors occur.",
                    "default": False,
                },
            },
            "required": ["spec"],
            "additionalProperties": False,
        },
    },
    {
        "name": "tearoff_quick",
        "description": "One-call quick print/preview for common templates (todo, shop, note, countdown, calendar, maze, sudoku, art, qr, wifi, banner, labels, scorepad). Defaults to preview only (print=false).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "enum": QUICK_KINDS,
                    "description": "Quick print template kind.",
                },
                "args": {
                    "type": "object",
                    "description": "Template arguments (e.g. {'title': 'Weekend', 'items': ['Mow lawn']} for todo, {'items': ['Milk', 'Eggs']} for shop).",
                    "default": {},
                },
                "width": {
                    "type": "integer",
                    "description": "Paper width in dots (default from config; 576 for 80 mm).",
                },
                "print": {
                    "type": "boolean",
                    "description": "If true, verify printer status and print. Defaults to false (preview only).",
                    "default": False,
                },
            },
            "required": ["kind"],
            "additionalProperties": False,
        },
    },
    {
        "name": "tearoff_receipt",
        "description": "Generate and preview (or print) a job/session receipt from git, claude, hermes, codex, or agy transcripts. Defaults to preview only (print=false).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "source": {
                    "type": "string",
                    "enum": RECEIPT_SOURCES,
                    "description": "Receipt data source.",
                },
                "title": {"type": "string", "description": "Optional receipt title."},
                "did": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional checklist of completed items.",
                },
                "attention": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional callout notes requiring human attention.",
                },
                "session_id": {
                    "type": "string",
                    "description": "Optional session or conversation ID (or file path) for claude/hermes/codex/agy.",
                },
                "repo_path": {
                    "type": "string",
                    "description": "Git repository path when source='git' (defaults to '.').",
                },
                "rev": {
                    "type": "string",
                    "description": "Git revision when source='git' (defaults to 'HEAD').",
                },
                "count": {
                    "type": "integer",
                    "description": "Number of recent commits to summarize when source='git' (defaults to 1).",
                },
                "pr_url": {
                    "type": "string",
                    "description": "Optional pull request / commit URL to embed as a QR code when source='git'.",
                },
                "width": {
                    "type": "integer",
                    "description": "Paper width in dots (default from config; 576 for 80 mm).",
                },
                "print": {
                    "type": "boolean",
                    "description": "If true, verify printer status and print. Defaults to false (preview only).",
                    "default": False,
                },
            },
            "required": ["source"],
            "additionalProperties": False,
        },
    },
]


# ────────────────────────── MCP server class ───────────────────────────────
class McpServer:
    """In-process & stdio JSON-RPC 2.0 MCP server for tearoff."""

    def __init__(self):
        self.initialized = False
        self.protocol_version = DEFAULT_PROTOCOL_VERSION

    # ── tool implementations ──
    def _tool_status(self, arguments):
        cfg = N.load_config()
        printer_status = N.status()
        payload = {
            "status": printer_status,
            "printer_host": cfg.get("printer_host"),
            "printer_port": int(cfg.get("printer_port", 9100)),
            "width": int(cfg.get("width", 576)),
            "place": cfg.get("place"),
            "lat": cfg.get("lat"),
            "lon": cfg.get("lon"),
        }
        return {
            "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}],
            "isError": False,
        }

    def _tool_widgets(self, arguments):
        name = arguments.get("name")
        group = arguments.get("group")

        if name:
            if name in ("cut", "spacer"):
                special = {
                    "cut": {
                        "name": "cut",
                        "group": "special",
                        "doc": "Ends the current print job and cuts the paper; the next widget starts a new strip.",
                        "example": {"type": "cut"},
                    },
                    "spacer": {
                        "name": "spacer",
                        "group": "special",
                        "doc": "Inserts vertical blank paper space (height in dots at 576 width).",
                        "example": {"type": "spacer", "height": 30},
                    },
                }[name]
                return {
                    "content": [{"type": "text", "text": json.dumps(special, indent=2, ensure_ascii=False)}],
                    "isError": False,
                }
            if name not in W.WIDGETS:
                return {
                    "content": [{
                        "type": "text",
                        "text": f"Unknown widget {name!r}. Available groups: {', '.join(W.GROUPS)}",
                    }],
                    "isError": True,
                }
            w = W.WIDGETS[name]
            payload = {
                "name": name,
                "group": w["group"],
                "doc": w["doc"],
                "example": {"type": name, **w["example"]},
            }
            return {
                "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}],
                "isError": False,
            }

        items = []
        for wname, w in W.WIDGETS.items():
            if group and w["group"] != group:
                continue
            items.append({
                "name": wname,
                "group": w["group"],
                "doc": w["doc"],
            })
        if not group or group == "special":
            items.append({"name": "cut", "group": "special", "doc": "Cut the paper and start a new piece."})
            items.append({"name": "spacer", "group": "special", "doc": "Blank vertical space (height in dots)."})

        payload = {
            "count": len(items),
            "groups": list(W.GROUPS) + ["special"],
            "widgets": items,
        }
        return {
            "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}],
            "isError": False,
        }

    def _tool_facts(self, arguments):
        date_str = arguments.get("date")
        if not date_str:
            return {"content": [{"type": "text", "text": "Missing required 'date' (YYYY-MM-DD)."}], "isError": True}
        try:
            day = dt.date.fromisoformat(str(date_str))
        except ValueError as exc:
            return {"content": [{"type": "text", "text": f"Invalid date {date_str!r}: {exc}"}], "isError": True}

        cfg = N.load_config()
        lat = arguments.get("lat") if arguments.get("lat") is not None else cfg.get("lat")
        lon = arguments.get("lon") if arguments.get("lon") is not None else cfg.get("lon")
        place = arguments.get("place") or cfg.get("place") or "HOME"

        if lat is None or lon is None:
            return {
                "content": [{
                    "type": "text",
                    "text": "No location configured. Pass 'lat' and 'lon', or run: tearoff setup --lat <lat> --lon <lon> --place <NAME>",
                }],
                "isError": True,
            }

        try:
            if arguments.get("week"):
                d1 = day + dt.timedelta(days=6)
                url = (
                    "https://api.open-meteo.com/v1/forecast"
                    f"?latitude={lat}&longitude={lon}"
                    "&daily=temperature_2m_max,temperature_2m_min,weathercode,"
                    "precipitation_probability_max,uv_index_max"
                    f"&timezone=auto&start_date={day.isoformat()}&end_date={d1.isoformat()}"
                )
                w = F.get(url)["daily"]
                payload = {
                    "place": place,
                    "week": [
                        {
                            "date": w["time"][i],
                            "weekday": dt.date.fromisoformat(w["time"][i]).strftime("%A"),
                            "kind": F.kind_of(w["weathercode"][i], w["precipitation_probability_max"][i]),
                            "hi": f"{round(w['temperature_2m_max'][i])}°",
                            "lo": f"{round(w['temperature_2m_min'][i])}°",
                            "rain": w["precipitation_probability_max"][i] or 0,
                            "uv": round(w["uv_index_max"][i] or 0),
                        }
                        for i in range(len(w["time"]))
                    ],
                }
            else:
                url = (
                    "https://api.open-meteo.com/v1/forecast"
                    f"?latitude={lat}&longitude={lon}"
                    "&hourly=temperature_2m,precipitation_probability,weathercode,uv_index"
                    "&daily=temperature_2m_max,temperature_2m_min,sunrise,sunset,"
                    "uv_index_max,precipitation_probability_max"
                    f"&timezone=auto&start_date={day.isoformat()}&end_date={day.isoformat()}"
                )
                payload = F.build_day(day, place, F.get(url))
        except (SystemExit, Exception) as exc:
            return {"content": [{"type": "text", "text": f"Failed to fetch facts: {exc}"}], "isError": True}

        return {
            "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}],
            "isError": False,
        }

    def _tool_render_strip(self, arguments):
        spec = arguments.get("spec")
        if not isinstance(spec, dict):
            return {"content": [{"type": "text", "text": "'spec' must be a JSON object."}], "isError": True}
        return _render_and_package(
            spec,
            width=arguments.get("width"),
            do_print=bool(arguments.get("print", False)),
            force=bool(arguments.get("force", False)),
        )

    def _tool_quick(self, arguments):
        kind = arguments.get("kind")
        try:
            spec = _build_quick_spec(kind, arguments.get("args") or {})
        except (ValueError, KeyError, TypeError) as exc:
            return {"content": [{"type": "text", "text": f"Invalid quick print arguments: {exc}"}], "isError": True}
        return _render_and_package(
            spec,
            width=arguments.get("width"),
            do_print=bool(arguments.get("print", False)),
            extra_summary={"kind": kind},
        )

    def _tool_receipt(self, arguments):
        source = arguments.get("source")
        title = arguments.get("title")
        did = arguments.get("did") or []
        attention = arguments.get("attention") or []
        session_id = arguments.get("session_id")
        width = arguments.get("width")
        do_print = bool(arguments.get("print", False))

        try:
            if source == "git":
                data = RS.git_receipt(
                    repo=arguments.get("repo_path") or ".",
                    rev=arguments.get("rev") or "HEAD",
                    count=int(arguments.get("count") or 1),
                    pr_url=arguments.get("pr_url"),
                )
                spec = RS.build_git_receipt_spec(data, title=title, did=did, attention=attention)
                stats = {k: v for k, v in data.items() if k not in ("spec", "widgets")}

            elif source == "codex":
                data = RS.codex_receipt(session_id=session_id)
                spec = RS.build_codex_receipt_spec(data, title=title, did=did, attention=attention)
                stats = {k: v for k, v in data.items() if k not in ("spec", "widgets")}

            elif source == "agy":
                data = RS.agy_receipt(conversation_id=session_id)
                spec = RS.build_agy_receipt_spec(data, title=title, did=did, attention=attention)
                stats = {k: v for k, v in data.items() if k not in ("spec", "widgets")}

            elif source == "claude":
                path = JR.find_transcript(session_id)
                T = JR.tally(path)
                total_usd, rows, unknown, as_of = JR.cost(T["per"])
                P = T["per"].values()
                sums = {k: sum(p[k] for p in P) for k in ("input", "output", "cache_read", "w5", "w1", "calls")}
                secs = (T["last"] - T["first"]).total_seconds() if T["first"] and T["last"] else 0.0
                dur = RS.fmt_duration(secs)
                ntools = sum(T["tools"].values())
                local = (T["last"] or dt.datetime.now(dt.timezone.utc)).astimezone()
                when = local.strftime("%a %-d %b %Y  %-I:%M %p").replace("AM", "am").replace("PM", "pm")
                lines = [
                    ["Wall-clock time", dur],
                    ["Your prompts", str(T["prompts"])],
                    ["Model calls", str(sums["calls"])],
                    ["Tool calls", str(ntools)],
                ]
                if T["subagents"]:
                    lines.append(["Subagents", str(T["subagents"])])
                lines += [
                    ["---", ""],
                    ["Input tokens", JR.short(sums["input"])],
                    ["Cache writes", JR.short(sums["w5"] + sums["w1"])],
                    ["Cache reads", JR.short(sums["cache_read"])],
                    ["Output tokens", JR.short(sums["output"])],
                    ["---", ""],
                ]
                for name, _tok, c in rows:
                    lines.append([name, f"${c:,.2f}" if c is not None else "no price"])
                top = sorted(T["tools"].items(), key=lambda kv: -kv[1])[:5]
                spec = RS.build_agent_receipt_spec(
                    store="CLAUDE CODE",
                    title=title or "Job complete",
                    when=when,
                    lines=lines,
                    total=["APPROX COST", f"US${total_usd:,.2f}"],
                    footer=f"API-equivalent estimate at list prices ({as_of}). Not a bill.",
                    did=did,
                    attention=attention,
                    top_tools=top,
                )
                stats = {
                    "source": "claude",
                    "transcript": path,
                    "duration_seconds": round(secs),
                    "prompts": T["prompts"],
                    "model_calls": sums["calls"],
                    "tool_calls": ntools,
                    "subagents": T["subagents"],
                    "tokens": sums,
                    "approx_usd": round(total_usd, 2),
                    "unpriced_models": unknown,
                }

            elif source == "hermes":
                row, models = JR.hermes_session(session_id or "latest")
                end = row.get("ended_at") or row.get("last_activity_at") or row["started_at"]
                secs = max(0, end - row["started_at"])
                dur = RS.fmt_duration(secs)
                usd = row.get("actual_cost_usd") or row.get("estimated_cost_usd") or 0
                status_txt = (row.get("cost_status") or "").replace("_", " ")
                lines = [
                    ["Wall-clock time", dur],
                    ["Messages", str(row.get("message_count") or 0)],
                    ["Model calls", str(row.get("api_call_count") or 0)],
                    ["Tool calls", str(row.get("tool_call_count") or 0)],
                    ["---", ""],
                    ["Input tokens", JR.short(row.get("input_tokens") or 0)],
                    ["Cache writes", JR.short(row.get("cache_write_tokens") or 0)],
                    ["Cache reads", JR.short(row.get("cache_read_tokens") or 0)],
                    ["Output tokens", JR.short(row.get("output_tokens") or 0)],
                ]
                if row.get("reasoning_tokens"):
                    lines.append(["Reasoning tokens", JR.short(row["reasoning_tokens"])])
                lines.append(["---", ""])
                for m in models or [{"model": row.get("model") or "model", "act": None, "est": usd,
                                     "st": row.get("cost_status")}]:
                    c = m.get("act") or m.get("est") or 0
                    lines.append([
                        str(m["model"])[:26],
                        f"${c:,.2f}" if c else (m.get("st") or "no price").replace("_", " "),
                    ])
                total_txt = f"US${usd:,.2f}" if usd else (status_txt or "not priced")
                foot = (
                    "Cost as recorded by Hermes for this session."
                    if usd
                    else "Hermes recorded no charge for this session"
                    + (f" ({status_txt})." if status_txt else ".")
                )
                when = dt.datetime.fromtimestamp(end).strftime("%a %-d %b %Y  %-I:%M %p").replace("AM", "am").replace("PM", "pm")
                spec = RS.build_agent_receipt_spec(
                    store="HERMES AGENT",
                    title=title or "Job complete",
                    when=when,
                    lines=lines,
                    total=["COST", total_txt],
                    footer=foot,
                    did=did,
                    attention=attention,
                )
                stats = {
                    "source": "hermes",
                    "session_id": row["id"],
                    "duration_seconds": round(secs),
                    "messages": row.get("message_count"),
                    "model_calls": row.get("api_call_count"),
                    "tool_calls": row.get("tool_call_count"),
                    "usd": usd or None,
                }
            else:
                return {
                    "content": [{
                        "type": "text",
                        "text": f"Unknown receipt source {source!r}. Choose from: {', '.join(RECEIPT_SOURCES)}",
                    }],
                    "isError": True,
                }
        except (ValueError, FileNotFoundError, RuntimeError, SystemExit) as exc:
            return {"content": [{"type": "text", "text": f"Receipt error ({source}): {exc}"}], "isError": True}

        return _render_and_package(
            spec,
            width=width,
            do_print=do_print,
            extra_summary={"receipt": stats},
        )

    # ── JSON-RPC 2.0 dispatcher ──
    def _dispatch_tool(self, name, arguments):
        dispatch = {
            "tearoff_status": self._tool_status,
            "tearoff_widgets": self._tool_widgets,
            "tearoff_facts": self._tool_facts,
            "tearoff_render_strip": self._tool_render_strip,
            "tearoff_quick": self._tool_quick,
            "tearoff_receipt": self._tool_receipt,
        }
        handler = dispatch.get(name)
        if handler is None:
            return {
                "content": [{"type": "text", "text": f"Unknown tool: {name!r}"}],
                "isError": True,
            }
        # Capture any stray stdout from helper scripts so JSON-RPC stdout stays pristine
        captured = io.StringIO()
        try:
            with contextlib.redirect_stdout(captured):
                result = handler(arguments or {})
        except Exception as exc:
            _log(f"Tool {name} raised {exc!r}\n{traceback.format_exc()}")
            return {
                "content": [{"type": "text", "text": f"Internal tool error in {name}: {exc}"}],
                "isError": True,
            }
        leaked = captured.getvalue().strip()
        if leaked:
            _log(f"Captured stdout during {name}: {leaked[:300]}")
        return result

    def handle_message(self, msg):
        """Handle one parsed JSON-RPC 2.0 message dict.

        Returns a response dict, or None for notifications (no response required).
        """
        if not isinstance(msg, dict):
            return {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32600, "message": "Invalid Request: expected JSON object."},
            }

        msg_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        is_notification = "id" not in msg

        if not isinstance(method, str):
            if is_notification:
                return None
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32600, "message": "Invalid Request: missing method."},
            }

        if method == "initialize":
            client_ver = params.get("protocolVersion")
            if client_ver in SUPPORTED_PROTOCOL_VERSIONS:
                self.protocol_version = client_ver
            else:
                self.protocol_version = DEFAULT_PROTOCOL_VERSION
            self.initialized = True
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "protocolVersion": self.protocol_version,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": dict(SERVER_INFO),
                },
            }

        if method in ("notifications/initialized", "notifications/cancelled"):
            return None

        if method == "ping":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {}}

        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}

        if method == "tools/call":
            tool_name = params.get("name")
            arguments = params.get("arguments")
            if not isinstance(tool_name, str):
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {"code": -32602, "message": "Invalid params: 'name' must be a string."},
                }
            if arguments is not None and not isinstance(arguments, dict):
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {"code": -32602, "message": "Invalid params: 'arguments' must be an object."},
                }
            result = self._dispatch_tool(tool_name, arguments or {})
            return {"jsonrpc": "2.0", "id": msg_id, "result": result}

        if is_notification:
            return None

        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def serve_stdio(self, stdin=None, stdout=None):
        """Run the newline-delimited JSON-RPC 2.0 loop over stdio."""
        inp = stdin or sys.stdin
        out = stdout or sys.stdout

        for raw_line in inp:
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError as exc:
                err_resp = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {exc}"},
                }
                out.write(json.dumps(err_resp, ensure_ascii=False) + "\n")
                out.flush()
                continue

            resp = self.handle_message(msg)
            if resp is not None:
                out.write(json.dumps(resp, ensure_ascii=False) + "\n")
                out.flush()


def main():
    McpServer().serve_stdio()


if __name__ == "__main__":
    main()
