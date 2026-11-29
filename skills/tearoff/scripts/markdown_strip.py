#!/usr/bin/env python3
"""markdown_strip: render Markdown documents into tearoff thermal paper strips.

  markdown_strip.py notes.md --preview-dir /tmp/prev
  cat notes.md | markdown_strip.py - --title "MEETING NOTES" --print
  markdown_strip.py notes.md --no-cut --out strip.png

Pure-stdlib Markdown parser converting headings, checklists, bullet/numbered
lists, blockquotes, fenced code blocks, pipe tables, and horizontal rules into
standard tearoff widget specs.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

_RE_HR = re.compile(r"^[ \t]*([-*_])(?:[ \t]*\1){2,}[ \t]*$")
_RE_HEADING = re.compile(r"^[ \t]*(#{1,6})[ \t]+(.*?)[ \t]*#*[ \t]*$")
_RE_FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})[ \t]*([^`~\s]*).*$")
_RE_CHECK = re.compile(r"^[ \t]*[-*+][ \t]+\[([ xX])\][ \t]+(.*)$")
_RE_BULLET = re.compile(r"^[ \t]*[-*+][ \t]+(.*)$")
_RE_ORDERED = re.compile(r"^[ \t]*(\d+)[.)][ \t]+(.*)$")
_RE_QUOTE = re.compile(r"^[ \t]*>[ \t]?(.*)$")
_RE_TABLE_SEP = re.compile(r"^[ \t]*\|?(?:[ \t]*:?-{2,}:?[ \t]*\|)+[ \t]*:?-{2,}:?[ \t]*\|?[ \t]*$")
_RE_SINGLE_COL_SEP = re.compile(r"^[ \t]*\|[ \t]*:?-{2,}:?[ \t]*\|[ \t]*$")
_RE_ALERT = re.compile(r"^\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*(.*)$", re.IGNORECASE)
_RE_ATTRIB = re.compile(r"^(?:—|–|--|-)\s*(.+)$")


def strip_inline(text: str) -> str:
    """Strip inline Markdown markers cleanly without leaving raw punctuation."""
    if not text:
        return ""
    # Protect inline code spans first so markers inside code stay intact.
    code_spans: list[str] = []

    def _save_code(m: re.Match[str]) -> str:
        code_spans.append(m.group(1))
        return f"\x00CODE{len(code_spans) - 1}\x00"

    s = re.sub(r"`+([^`]+?)`+", _save_code, text)
    # Images ![alt](url) -> alt
    s = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", s)
    # Links [label](url "optional title") -> label
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)
    # Reference-style links [label][ref] -> label
    s = re.sub(r"\[([^\]]+)\]\[[^\]]*\]", r"\1", s)
    # Autolinks <https://...> -> https://...
    s = re.sub(r"<((?:https?://|mailto:)[^>]+)>", r"\1", s)
    # Bold + italic (***text*** or ___text___)
    s = re.sub(r"\*\*\*([^\*]+?)\*\*\*", r"\1", s)
    s = re.sub(r"(?<!\w)___([^_]+?)___(?!\w)", r"\1", s)
    # Bold (**text** or __text__)
    s = re.sub(r"\*\*([^\*]+?)\*\*", r"\1", s)
    s = re.sub(r"(?<!\w)__([^_]+?)__(?!\w)", r"\1", s)
    # Italic (*text* or _text_) while preserving snake_case_identifiers
    s = re.sub(r"\*([^\*\n]+?)\*", r"\1", s)
    s = re.sub(r"(?<!\w)_([^_\n]+?)_(?!\w)", r"\1", s)
    # Strikethrough ~~text~~
    s = re.sub(r"~~([^~]+?)~~", r"\1", s)
    # Unescape backslash-escaped markdown punctuation
    s = re.sub(r"\\([\\`*_{}\[\]()#+\-.!|>~])", r"\1", s)
    # Restore saved inline code spans
    for idx, content in enumerate(code_spans):
        s = s.replace(f"\x00CODE{idx}\x00", content)
    return re.sub(r"[ \t]{2,}", " ", s).strip()


def _split_table_row(line: str) -> list[str]:
    """Split a Markdown pipe table row into stripped cells."""
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith(r"\|"):
        s = s[:-1]
    # Split on unescaped pipes
    cells = re.split(r"(?<!\\)\|", s)
    return [strip_inline(c.replace(r"\|", "|").strip()) for c in cells]


def _is_table_sep(line: str) -> bool:
    return bool(_RE_TABLE_SEP.match(line) or _RE_SINGLE_COL_SEP.match(line))


def _is_block_start(lines: list[str], idx: int) -> bool:
    """Return True if lines[idx] starts a non-paragraph block construct."""
    line = lines[idx]
    if not line.strip():
        return True
    if _RE_HR.match(line) or _RE_HEADING.match(line) or _RE_FENCE.match(line):
        return True
    if _RE_CHECK.match(line) or _RE_BULLET.match(line) or _RE_ORDERED.match(line):
        return True
    if _RE_QUOTE.match(line):
        return True
    if "|" in line and idx + 1 < len(lines) and _is_table_sep(lines[idx + 1]):
        return True
    return False


def markdown_to_spec(
    md_text: str,
    title: str | None = None,
    date: str | None = None,
    cut_on_hr: bool = True,
) -> dict:
    """Convert Markdown text into a valid tearoff widget specification dict."""
    lines = md_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    widgets_out: list[dict] = []
    has_title = False

    if title:
        w: dict = {"type": "title", "text": strip_inline(title)}
        if date:
            w["sub"] = date
        widgets_out.append(w)
        has_title = True

    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]

        # Blank line
        if not line.strip():
            i += 1
            continue

        # Fenced code block
        m_fence = _RE_FENCE.match(line)
        if m_fence:
            fence_char = m_fence.group(1)[0]
            fence_len = len(m_fence.group(1))
            lang = m_fence.group(2).strip()
            code_lines: list[str] = []
            i += 1
            while i < n:
                end_m = re.match(
                    rf"^[ \t]*{re.escape(fence_char)}{{{fence_len},}}[ \t]*$",
                    lines[i],
                )
                if end_m:
                    i += 1
                    break
                code_lines.append(lines[i].rstrip())
                i += 1
            # Render code block cleanly with rule borders and monospace text
            widgets_out.append({"type": "divider", "style": "rule", "gap": 8})
            if lang:
                widgets_out.append({
                    "type": "text",
                    "text": lang.upper(),
                    "font": "mono",
                    "size": 15,
                    "gap": 6,
                })
            if code_lines:
                for idx_c, cl in enumerate(code_lines):
                    is_last = idx_c == len(code_lines) - 1
                    if cl.strip():
                        widgets_out.append({
                            "type": "text",
                            "text": cl.strip(),
                            "font": "mono",
                            "size": 17,
                            "gap": 8 if is_last else 3,
                        })
                    else:
                        widgets_out.append({"type": "spacer", "height": 10})
            else:
                widgets_out.append({
                    "type": "text",
                    "text": "(empty)",
                    "font": "mono",
                    "size": 16,
                    "gap": 8,
                })
            widgets_out.append({"type": "divider", "style": "rule", "gap": 18})
            continue

        # Horizontal rule -> cut or divider
        if _RE_HR.match(line):
            if cut_on_hr:
                widgets_out.append({"type": "cut"})
            else:
                widgets_out.append({"type": "divider", "style": "rule", "gap": 18})
            i += 1
            continue

        # ATX Heading
        m_head = _RE_HEADING.match(line)
        if m_head:
            level = len(m_head.group(1))
            htext = strip_inline(m_head.group(2))
            if level == 1 and not has_title:
                w = {"type": "title", "text": htext}
                if date:
                    w["sub"] = date
                widgets_out.append(w)
                has_title = True
            elif level == 1:
                widgets_out.append({
                    "type": "heading",
                    "text": htext.upper(),
                    "style": "bar",
                    "gap": 16,
                })
            else:
                widgets_out.append({
                    "type": "heading",
                    "text": htext.upper(),
                    "style": "tab",
                    "gap": 14,
                })
            i += 1
            continue

        # Pipe table (header + separator + 0+ body rows)
        if "|" in line and i + 1 < n and _is_table_sep(lines[i + 1]):
            head = _split_table_row(line)
            ncols = len(head)
            i += 2
            rows: list[list[str]] = []
            while i < n and lines[i].strip() and "|" in lines[i]:
                if _RE_HR.match(lines[i]):
                    break
                row = _split_table_row(lines[i])
                if len(row) < ncols:
                    row.extend([""] * (ncols - len(row)))
                elif len(row) > ncols:
                    row = row[:ncols]
                rows.append(row)
                i += 1
            if ncols > 0:
                widgets_out.append({
                    "type": "table",
                    "head": head,
                    "rows": rows,
                    "gap": 20,
                })
            continue

        # Task checklist (- [ ] / - [x])
        if _RE_CHECK.match(line):
            items: list[str] = []
            while i < n:
                mc = _RE_CHECK.match(lines[i])
                if not mc:
                    break
                done = mc.group(1).lower() == "x"
                body = strip_inline(mc.group(2))
                items.append(f"[done] {body}" if done else body)
                i += 1
            widgets_out.append({
                "type": "checklist",
                "items": items,
                "size": 23,
                "gap": 18,
            })
            continue

        # Unordered bullet list
        if _RE_BULLET.match(line):
            bullets: list[str] = []
            while i < n:
                if _RE_CHECK.match(lines[i]) or _RE_HR.match(lines[i]):
                    break
                mb = _RE_BULLET.match(lines[i])
                if not mb:
                    break
                bullets.append(strip_inline(mb.group(1)))
                i += 1
            for idx_b, item in enumerate(bullets):
                widgets_out.append({
                    "type": "text",
                    "text": f"• {item}",
                    "font": "sans",
                    "size": 22,
                    "gap": 18 if idx_b == len(bullets) - 1 else 6,
                })
            continue

        # Ordered list
        if _RE_ORDERED.match(line):
            ordered: list[tuple[str, str]] = []
            while i < n:
                mo = _RE_ORDERED.match(lines[i])
                if not mo:
                    break
                ordered.append((mo.group(1), strip_inline(mo.group(2))))
                i += 1
            for idx_o, (num, item) in enumerate(ordered):
                widgets_out.append({
                    "type": "text",
                    "text": f"{num}. {item}",
                    "font": "sans",
                    "size": 22,
                    "gap": 18 if idx_o == len(ordered) - 1 else 6,
                })
            continue

        # Blockquote -> callout (for [!NOTE] etc.) or quote
        if _RE_QUOTE.match(line):
            qlines: list[str] = []
            while i < n:
                mq = _RE_QUOTE.match(lines[i])
                if not mq:
                    break
                qlines.append(mq.group(1).strip())
                i += 1
            non_empty = [q for q in qlines if q]
            if non_empty:
                m_alert = _RE_ALERT.match(non_empty[0])
                if m_alert:
                    label = m_alert.group(1).upper()
                    rest_parts = ([m_alert.group(2)] if m_alert.group(2) else []) + non_empty[1:]
                    body = strip_inline(" ".join(rest_parts))
                    widgets_out.append({
                        "type": "callout",
                        "label": label,
                        "text": body or label,
                        "gap": 20,
                    })
                else:
                    by = None
                    if len(non_empty) >= 2:
                        m_attr = _RE_ATTRIB.match(non_empty[-1])
                        if m_attr:
                            by = strip_inline(m_attr.group(1))
                            non_empty = non_empty[:-1]
                    q_widget: dict = {
                        "type": "quote",
                        "text": strip_inline(" ".join(non_empty)),
                        "gap": 20,
                    }
                    if by:
                        q_widget["by"] = by
                    widgets_out.append(q_widget)
            continue

        # Paragraph (accumulate contiguous plain lines)
        para_lines: list[str] = [line.strip()]
        i += 1
        while i < n and not _is_block_start(lines, i):
            para_lines.append(lines[i].strip())
            i += 1
        para_text = strip_inline(" ".join(para_lines))
        if para_text:
            widgets_out.append({
                "type": "text",
                "text": para_text,
                "font": "serif",
                "size": 23,
                "gap": 16,
            })

    spec: dict = {"widgets": widgets_out}
    if date:
        spec["date"] = date
    return spec


def main(argv: list[str] | None = None) -> int:
    script_dir = os.path.dirname(os.path.realpath(__file__))
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)
    import briefing as N
    import widgets as W

    ap = argparse.ArgumentParser(
        description="Render a Markdown file (or stdin) to a tearoff thermal strip."
    )
    ap.add_argument(
        "file",
        nargs="?",
        default="-",
        help="Markdown file to render, or '-' for stdin (default: stdin)",
    )
    ap.add_argument("--title", help="Override or prepend a strip title")
    ap.add_argument("--date", help="Optional date/subtitle (e.g. 2026-03-13)")
    ap.add_argument(
        "--no-cut",
        action="store_true",
        help="Render horizontal rules (---) as dividers instead of paper cuts",
    )
    ap.add_argument(
        "--width",
        type=int,
        default=N.CONFIG["width"],
        help="Paper width in dots (576 for 80mm, 384 for 58mm)",
    )
    ap.add_argument("--out", help="Save rendered PNG strip to this path")
    ap.add_argument("--preview-dir", help="Save PNG preview slices here")
    ap.add_argument("--print", action="store_true", help="Send directly to printer")
    ap.add_argument(
        "--dump-spec",
        action="store_true",
        help="Print the generated tearoff widget spec JSON and exit",
    )
    a = ap.parse_args(argv)

    if a.file == "-":
        md_text = sys.stdin.read()
        stem = "markdown"
    else:
        with open(a.file, encoding="utf-8") as fh:
            md_text = fh.read()
        stem = os.path.splitext(os.path.basename(a.file))[0] or "markdown"

    spec = markdown_to_spec(
        md_text,
        title=a.title,
        date=a.date,
        cut_on_hr=not a.no_cut,
    )
    if a.dump_spec:
        print(json.dumps(spec, indent=2, ensure_ascii=False))
        return 0

    jobs = W.render_spec(spec, width=a.width)
    N.run(jobs, a, stem)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
