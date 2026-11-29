#!/usr/bin/env python3
"""Pluggable ESC/POS transports, runaway-roll PrintGuard, and cross-platform font lookup."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import socket
import subprocess
import time
from typing import Iterable, Mapping, Sequence
from urllib.parse import unquote, urlsplit

# ─────────────────────────── ESC/POS constants ─────────────────────────────
ESC_INIT = bytes([0x1B, 0x40])            # ESC @     reset
GS_RASTER = bytes([0x1D, 0x76, 0x30, 0])  # GS v 0    print raster bit image
ESC_FEED = bytes([0x1B, 0x64])            # ESC d n   feed n lines
ESC_FEED_DOTS = bytes([0x1B, 0x4A])       # ESC J n   feed n dot rows (max 255)
GS_CUT = bytes([0x1D, 0x56, 0x42, 0])     # GS V B 0  feed and partial cut
DLE_EOT = bytes([0x10, 0x04])             # DLE EOT n real-time status

NO_PRINTER = (
    "No printer configured. Run:  tearoff setup --printer <target>  "
    "(or set TEAROFF_PRINTER)."
)

SUPPORTED_SCHEMES = ("tcp", "usb", "cups", "serial", "file")


class TransportError(RuntimeError):
    """Raised when sending data to a printer transport fails."""


class PrintGuardError(RuntimeError):
    """Raised when PrintGuard blocks a duplicate or runaway print job."""


# ─────────────────────────── Target URI parsing ────────────────────────────
def parse_printer_target(target: str | None, default_port: int = 9100) -> dict:
    """Parse a printer target string into a structured transport descriptor.

    Supported formats:
      - ``"192.168.1.50"`` / ``"192.168.1.50:9100"`` / ``"tcp://192.168.1.50:9100"``
      - ``"usb:///dev/usb/lp0"``
      - ``"cups://PrinterName"``
      - ``"serial:///dev/rfcomm0"``
      - ``"file:///tmp/out.bin"``
      - ``None`` / ``""`` -> ``{"scheme": "none", "raw": None}``
    """
    if target is None or not str(target).strip():
        return {"scheme": "none", "raw": None, "host": None, "port": int(default_port)}

    raw = str(target).strip()

    if "://" not in raw:
        host, port = _split_host_port(raw, default_port)
        return {"scheme": "tcp", "host": host, "port": port, "raw": raw}

    parts = urlsplit(raw)
    scheme = parts.scheme.lower()
    if scheme not in SUPPORTED_SCHEMES:
        raise ValueError(
            f"Unsupported printer scheme {scheme!r} in {raw!r}. "
            f"Expected one of: {', '.join(SUPPORTED_SCHEMES)}."
        )

    if scheme == "tcp":
        host = parts.hostname
        if not host:
            raise ValueError(f"Missing host in tcp printer target {raw!r}.")
        port = parts.port if parts.port is not None else int(default_port)
        return {"scheme": "tcp", "host": host, "port": port, "raw": raw}

    if scheme == "cups":
        queue = unquote(parts.netloc + parts.path).strip("/")
        if not queue:
            raise ValueError(f"Missing CUPS queue name in {raw!r}.")
        return {"scheme": "cups", "queue": queue, "raw": raw}

    # usb://, serial://, file://
    if parts.netloc and parts.netloc not in ("localhost", "~"):
        # Handle e.g. usb://dev/usb/lp0 -> /dev/usb/lp0 or relative paths cleanly
        combined = "/" + parts.netloc + parts.path
    elif parts.netloc == "~":
        combined = "~" + parts.path
    else:
        combined = parts.path
    path = os.path.expanduser(unquote(combined))
    if not path:
        raise ValueError(f"Missing device/file path in {raw!r}.")
    return {"scheme": scheme, "path": path, "raw": raw}


def _split_host_port(addr: str, default_port: int) -> tuple[str, int]:
    addr = addr.strip()
    if addr.startswith("["):
        # IPv6 literal: [::1] or [::1]:9100
        end = addr.find("]")
        if end == -1:
            raise ValueError(f"Malformed IPv6 printer address {addr!r}.")
        host = addr[1:end]
        rest = addr[end + 1 :]
        if rest.startswith(":"):
            return host, int(rest[1:])
        return host, int(default_port)
    if addr.count(":") == 1:
        host, port_s = addr.rsplit(":", 1)
        if not host:
            raise ValueError(f"Missing host in printer target {addr!r}.")
        return host, int(port_s)
    return addr, int(default_port)


# ─────────────────────────── ESC/POS encoding ──────────────────────────────
_REALTIME_DLE_NEXT = frozenset((0x04, 0x05, 0x14))  # DLE EOT / DLE ENQ / DLE DC4


def _sanitize_raster_dle(raw: bytes) -> bytes:
    """Neutralize accidental ESC/POS real-time ``DLE`` sequences inside raster data.

    Thermal printer firmwares scan incoming streams out-of-band for ``DLE EOT``
    (``10 04``), ``DLE ENQ`` (``10 05`` — clear buffer!), and ``DLE DC4``
    (``10 14``) even inside ``GS v 0`` raster payloads. Stochastic/dithered art
    (e.g. Barnsley fern, Atkinson photos) can emit those exact byte pairs by
    chance, causing the printer to flush its buffer or reply mid-strip. Shifting
    the single dot in ``0x10`` (``00010000``) by one 0.125 mm dot to ``0x08``
    (``00001000``) is invisible at 203 dpi and prevents every real-time misfire.
    """
    idx = raw.find(b"\x10")
    if idx == -1:
        return raw
    buf = bytearray(raw)
    end = len(buf) - 1
    while idx != -1 and idx < end:
        if buf[idx + 1] in _REALTIME_DLE_NEXT:
            buf[idx] = 0x08
        idx = buf.find(b"\x10", idx + 1)
    return bytes(buf)


def encode_escpos(
    img,
    feed: int = 5,
    cut: bool = True,
    *,
    skip_whitespace: bool = True,
    min_skip_rows: int = 24,
) -> bytes:
    """Encode a Pillow image as ESC/POS ``GS v 0`` raster bytes + feed + optional cut.

    When ``skip_whitespace`` is True (default), contiguous runs of at least
    ``min_skip_rows`` all-white rows are replaced with compact 3-byte ``ESC J n``
    dot-feeds instead of kilobytes of zero raster bytes.

    Raises ``ValueError`` if ``img.size[0] % 8 != 0``.
    """
    w, h = img.size
    if w % 8 != 0:
        raise ValueError(f"image width must be a multiple of 8 dots, got {w}")
    if img.mode != "1":
        img = img.convert("L").point(lambda p: 0 if p < 150 else 255).convert("1")

    raw = _sanitize_raster_dle(img.point(lambda p: 255 - p).tobytes())  # 1 bit = black dot
    rowbytes = w // 8
    out = bytearray(ESC_INIT)
    band = 96

    def _emit_raster_span(y0: int, y1: int) -> None:
        for y in range(y0, y1, band):
            rows = min(band, y1 - y)
            out.extend(GS_RASTER)
            out.extend(bytes([
                rowbytes % 256,
                rowbytes // 256,
                rows % 256,
                rows // 256,
            ]))
            out.extend(raw[y * rowbytes : (y + rows) * rowbytes])

    def _emit_white_skip(nrows: int) -> None:
        rem = nrows
        while rem > 0:
            step = min(255, rem)
            out.extend(ESC_FEED_DOTS)
            out.append(step)
            rem -= step

    if not skip_whitespace or min_skip_rows <= 0:
        _emit_raster_span(0, h)
    else:
        blank_row = b"\x00" * rowbytes
        span_start = None
        white_start = None
        for y in range(h):
            is_blank = raw[y * rowbytes : (y + 1) * rowbytes] == blank_row
            if is_blank:
                if white_start is None:
                    white_start = y
            else:
                if white_start is not None:
                    gap = y - white_start
                    if gap >= min_skip_rows:
                        if span_start is not None:
                            _emit_raster_span(span_start, white_start)
                            span_start = None
                        _emit_white_skip(gap)
                    elif span_start is None:
                        span_start = white_start
                    white_start = None
                if span_start is None:
                    span_start = y
        # Flush trailing span / blank tail
        if white_start is not None:
            gap = h - white_start
            if span_start is not None:
                if gap >= min_skip_rows:
                    _emit_raster_span(span_start, white_start)
                    _emit_white_skip(gap)
                else:
                    _emit_raster_span(span_start, h)
            else:
                _emit_white_skip(gap)
        elif span_start is not None:
            _emit_raster_span(span_start, h)

    feed_lines = max(0, min(255, int(feed)))
    out += ESC_FEED + bytes([feed_lines])
    if cut:
        out += GS_CUT
    return bytes(out)


# ─────────────────────────── Transport senders ─────────────────────────────
def query_status(target: str | None, default_port: int = 9100) -> str:
    """Query printer availability/status for any supported transport URI."""
    info = parse_printer_target(target, default_port=default_port)
    scheme = info["scheme"]

    if scheme == "none":
        return "PRINTER UNREACHABLE: " + NO_PRINTER

    if scheme == "tcp":
        host, port = info["host"], info["port"]
        try:
            with socket.create_connection((host, port), timeout=5) as sock:
                sock.settimeout(5)
                got: dict[str, int] = {}
                for name, n in (("printer", 1), ("error", 3), ("paper", 4)):
                    sock.sendall(DLE_EOT + bytes([n]))
                    data = sock.recv(8)
                    if not data:
                        raise OSError(f"empty reply to {name} status query")
                    got[name] = data[-1]
        except OSError as exc:
            return f"PRINTER UNREACHABLE at {host}:{port} ({exc})"
        notes = [
            "OFFLINE" if got["printer"] & 0x08 else "online",
            "ERROR FLAGGED" if got["error"] & 0x6C else "no error",
        ]
        if got["paper"] & 0x60:
            notes.append("PAPER OUT")
        elif got["paper"] & 0x0C:
            notes.append("paper low")
        else:
            notes.append("paper ok")
        return "printer status: " + ", ".join(notes)

    if scheme in ("usb", "serial"):
        path = info["path"]
        if not os.path.exists(path):
            return f"PRINTER UNREACHABLE: {scheme} device not found at {path}"
        if not os.access(path, os.W_OK):
            return f"PRINTER UNREACHABLE: no write permission for {scheme} device {path}"
        return f"printer status: online ({scheme} device {path} ready)"

    if scheme == "cups":
        queue = info["queue"]
        try:
            res = subprocess.run(
                ["lpstat", "-p", queue],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except OSError as exc:
            return f"PRINTER UNREACHABLE: lpstat unavailable ({exc})"
        out = (res.stdout + " " + res.stderr).strip()
        if res.returncode != 0:
            return f"PRINTER UNREACHABLE: CUPS queue '{queue}' ({out or 'not found'})"
        low = out.lower()
        if "disabled" in low:
            return f"printer status: OFFLINE (CUPS queue '{queue}' disabled)"
        return f"printer status: online (CUPS queue '{queue}')"

    if scheme == "file":
        path = info["path"]
        parent = os.path.dirname(os.path.abspath(path)) or "."
        if os.path.exists(path):
            if os.path.isdir(path):
                return f"PRINTER UNREACHABLE: file target {path} is a directory"
            if not os.access(path, os.W_OK):
                return f"PRINTER UNREACHABLE: file target {path} is not writable"
            return f"printer status: online (file target {path} writable)"
        if os.path.isdir(parent) and os.access(parent, os.W_OK):
            return f"printer status: online (file target {path} writable)"
        return f"PRINTER UNREACHABLE: parent directory {parent} is not writable"

    return f"PRINTER UNREACHABLE: unsupported scheme {scheme!r}"


DEFAULT_TCP_CHUNK_BYTES = 4096
DEFAULT_TCP_PACE_MS = 0  # full unpaced speed (TCP flow control; override via TEAROFF_PACE_MS if needed)


def _resolve_pace_ms(pace_ms: int | float | None) -> float:
    """Return inter-chunk delay in ms (default ``0`` = full speed)."""
    if pace_ms is not None:
        return max(0.0, float(pace_ms))
    raw = os.environ.get("TEAROFF_PACE_MS")
    if raw is not None and raw.strip() != "":
        try:
            return max(0.0, float(raw))
        except ValueError:
            pass
    return float(DEFAULT_TCP_PACE_MS)


def send_bytes(
    data: bytes,
    target: str,
    default_port: int = 9100,
    *,
    pace_ms: int | float | None = None,
    chunk_size: int = DEFAULT_TCP_CHUNK_BYTES,
) -> int:
    """Send raw ESC/POS bytes to ``target`` and return total bytes written."""
    info = parse_printer_target(target, default_port=default_port)
    scheme = info["scheme"]

    if scheme == "none":
        raise TransportError("NOT PRINTED. " + NO_PRINTER)

    if scheme == "tcp":
        host, port = info["host"], info["port"]
        total = len(data)
        sent = 0
        delay_s = _resolve_pace_ms(pace_ms) / 1000.0
        step = max(256, int(chunk_size))
        try:
            with socket.create_connection((host, port), timeout=10) as sock:
                sock.settimeout(90)
                for i in range(0, total, step):
                    chunk = data[i : i + step]
                    sock.sendall(chunk)
                    sent += len(chunk)
                    if delay_s > 0 and sent < total:
                        time.sleep(delay_s)
                # Graceful half-close + drain any unsolicited reply bytes so the
                # kernel closes with FIN instead of RST.
                try:
                    sock.shutdown(socket.SHUT_WR)
                    sock.settimeout(0.05)
                    while sock.recv(1024):
                        pass
                except (OSError, AttributeError):
                    pass
        except OSError as exc:
            pct = min(100, round(sent / max(1, total) * 100))
            raise TransportError(
                f"PRINT FAILED: the printer stopped responding after about {pct}% "
                f"of the job ({exc}). Part of the strip may have printed. Do NOT "
                f"resend. Check the printer (power, paper, network) at {host}:{port}."
            ) from exc
        return total

    if scheme in ("usb", "serial"):
        path = info["path"]
        total = len(data)
        sent = 0
        try:
            with open(path, "wb", buffering=0) as dev:
                for i in range(0, total, 4096):
                    chunk = data[i : i + 4096]
                    written = dev.write(chunk)
                    if written is None:
                        written = len(chunk)
                    sent += written
        except OSError as exc:
            pct = min(100, round(sent / max(1, total) * 100))
            raise TransportError(
                f"PRINT FAILED: {scheme} device {path} failed at {pct}% ({exc})."
            ) from exc
        return total

    if scheme == "cups":
        queue = info["queue"]
        try:
            res = subprocess.run(
                ["lp", "-d", queue, "-o", "raw"],
                input=data,
                capture_output=True,
                timeout=60,
                check=False,
            )
        except OSError as exc:
            raise TransportError(
                f"PRINT FAILED: could not invoke lp for CUPS queue '{queue}' ({exc})."
            ) from exc
        if res.returncode != 0:
            err = res.stderr.decode("utf-8", errors="replace").strip()
            raise TransportError(
                f"PRINT FAILED: lp rejected job for CUPS queue '{queue}' ({err})."
            )
        return len(data)

    if scheme == "file":
        path = info["path"]
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        try:
            with open(path, "wb") as fh:
                fh.write(data)
        except OSError as exc:
            raise TransportError(
                f"PRINT FAILED: could not write file target {path} ({exc})."
            ) from exc
        return len(data)

    raise TransportError(f"Unsupported transport scheme: {scheme!r}")


def send_image(
    img,
    target: str,
    default_port: int = 9100,
    feed: int = 5,
    cut: bool = True,
) -> int:
    """Encode ``img`` to ESC/POS bytes and send to ``target``."""
    return send_bytes(encode_escpos(img, feed=feed, cut=cut), target, default_port=default_port)


# ─────────────────────── Runaway-roll safety guard ─────────────────────────
DEFAULT_LEDGER_PATH = "~/.cache/tearoff/print-ledger.jsonl"
DEFAULT_MAX_MM_PER_HOUR = 3000.0
DEFAULT_DEDUP_WINDOW_S = 300


def fingerprint_jobs(jobs: Sequence) -> tuple[str, float]:
    """Compute (sha256_hex, total_mm) over a sequence of rendered PIL images."""
    hasher = hashlib.sha256()
    total_px = 0
    for idx, im in enumerate(jobs):
        w, h = im.size
        total_px += h
        hasher.update(f"{idx}:{w}x{h}:{im.mode}:".encode("ascii"))
        hasher.update(im.tobytes())
    return hasher.hexdigest(), total_px / 8.0


class PrintGuard:
    """Append-only JSONL print ledger preventing duplicate prints and runaway rolls."""

    def __init__(
        self,
        ledger_path: str | os.PathLike | None = None,
        max_mm_per_hour: float | None = None,
        dedup_window_s: float = DEFAULT_DEDUP_WINDOW_S,
    ) -> None:
        raw_path = (
            os.fspath(ledger_path)
            if ledger_path is not None
            else os.environ.get("TEAROFF_LEDGER", DEFAULT_LEDGER_PATH)
        )
        self.ledger_path = os.path.expanduser(raw_path)
        self.default_max_mm_per_hour = max_mm_per_hour
        self.default_dedup_window_s = dedup_window_s

    def _effective_max_mm(self, override: float | None) -> float:
        if override is not None:
            return float(override)
        if self.default_max_mm_per_hour is not None:
            return float(self.default_max_mm_per_hour)
        env_val = os.environ.get("TEAROFF_MAX_MM_HOUR")
        if env_val is not None and env_val.strip() != "":
            return float(env_val)
        return DEFAULT_MAX_MM_PER_HOUR

    def _read_entries(self) -> list[dict]:
        if not os.path.exists(self.ledger_path):
            return []
        entries: list[dict] = []
        try:
            with open(self.ledger_path, encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(obj, dict) and "ts" in obj:
                        entries.append(obj)
        except OSError:
            return []
        return entries

    def check(
        self,
        jobs: Sequence,
        *,
        force: bool = False,
        max_mm_per_hour: float | None = None,
        dedup_window_s: float | None = None,
        now: float | None = None,
    ) -> dict:
        """Validate ``jobs`` against duplicate and hourly-length limits without recording.

        Returns a metadata dict that can be passed to ``record(...)`` once the
        print succeeds. Raises ``PrintGuardError`` when blocked.
        """
        ts = time.time() if now is None else float(now)
        digest, total_mm = fingerprint_jobs(jobs)
        cap = self._effective_max_mm(max_mm_per_hour)
        dedup = self.default_dedup_window_s if dedup_window_s is None else float(dedup_window_s)

        entries = self._read_entries()
        hour_entries = [e for e in entries if ts - float(e.get("ts", 0)) <= 3600.0]
        recent_mm = sum(float(e.get("mm", 0.0)) for e in hour_entries)

        if not force:
            if dedup > 0:
                for entry in reversed(entries):
                    age = ts - float(entry.get("ts", 0))
                    if age < 0:
                        continue
                    if age <= dedup and entry.get("sha256") == digest:
                        raise PrintGuardError(
                            f"Duplicate print blocked: identical strip (sha256 {digest[:10]}...) "
                            f"was printed {int(age)}s ago (window {int(dedup)}s). "
                            "Pass force=True / --force to print anyway."
                        )

            if cap > 0 and recent_mm + total_mm > cap:
                raise PrintGuardError(
                    f"Paper safety limit exceeded: {recent_mm:.0f} mm printed in the last hour + "
                    f"{total_mm:.0f} mm requested exceeds cap of {cap:.0f} mm/hr "
                    "(set TEAROFF_MAX_MM_HOUR=0 or pass force=True to override)."
                )

        return {
            "ts": ts,
            "sha256": digest,
            "mm": round(total_mm, 2),
            "jobs": len(jobs),
            "hour_mm": round(recent_mm, 2),
        }

    def record(
        self,
        jobs_or_meta: Sequence | Mapping,
        *,
        target: str | None = None,
        now: float | None = None,
    ) -> dict:
        """Append a completed print job to the JSONL ledger."""
        ts = time.time() if now is None else float(now)
        if isinstance(jobs_or_meta, Mapping):
            entry = {
                "ts": ts,
                "sha256": jobs_or_meta["sha256"],
                "mm": float(jobs_or_meta["mm"]),
                "jobs": int(jobs_or_meta.get("jobs", 1)),
            }
        else:
            digest, total_mm = fingerprint_jobs(jobs_or_meta)
            entry = {
                "ts": ts,
                "sha256": digest,
                "mm": round(total_mm, 2),
                "jobs": len(jobs_or_meta),
            }
        if target is not None:
            entry["target"] = target

        parent = os.path.dirname(os.path.abspath(self.ledger_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(self.ledger_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, separators=(",", ":")) + "\n")
        return entry

    def check_and_record(
        self,
        jobs: Sequence,
        *,
        force: bool = False,
        max_mm_per_hour: float | None = None,
        dedup_window_s: float | None = None,
        target: str | None = None,
        now: float | None = None,
    ) -> dict:
        """Check safety limits and immediately record the print in the ledger."""
        meta = self.check(
            jobs,
            force=force,
            max_mm_per_hour=max_mm_per_hour,
            dedup_window_s=dedup_window_s,
            now=now,
        )
        self.record(meta, target=target, now=meta["ts"])
        return meta


# ─────────────────────── Cross-platform font discovery ─────────────────────
DEFAULT_FONT_SPECS: dict[str, str] = {
    "display": "Noto Serif Display:black",
    "displayi": "Noto Serif Display:black:italic",
    "serif": "Noto Serif:medium",
    "serifi": "Noto Serif:medium:italic",
    "serifbi": "Noto Serif:black:italic",
    "sans": "Noto Sans:medium",
    "bold": "Noto Sans:bold",
    "black": "Noto Sans:black",
    "mono": "Noto Sans Mono:bold",
}

# Ordered filename patterns (case-insensitive substring match, preferred first)
# per logical tearoff style: Noto -> DejaVu / Liberation -> macOS/Windows system fonts.
_STYLE_CANDIDATES: dict[str, tuple[str, ...]] = {
    "display": (
        "NotoSerifDisplay-Black",
        "NotoSerifDisplay-ExtraBold",
        "NotoSerifDisplay-Bold",
        "NotoSerif-Black",
        "NotoSerif-Bold",
        "DejaVuSerif-Bold",
        "LiberationSerif-Bold",
        "Georgia Bold",
        "georgiab",
        "Times New Roman Bold",
        "timesbd",
        "Times.ttc",
        "Didot.ttc",
    ),
    "displayi": (
        "NotoSerifDisplay-BlackItalic",
        "NotoSerifDisplay-ExtraBoldItalic",
        "NotoSerifDisplay-BoldItalic",
        "NotoSerif-BlackItalic",
        "NotoSerif-BoldItalic",
        "DejaVuSerif-BoldItalic",
        "LiberationSerif-BoldItalic",
        "Georgia Bold Italic",
        "georgiaz",
        "Times New Roman Bold Italic",
        "timesbi",
    ),
    "serif": (
        "NotoSerif-Medium",
        "NotoSerif-Regular",
        "DejaVuSerif.",
        "DejaVuSerif-Regular",
        "LiberationSerif-Regular",
        "Georgia.",
        "georgia.",
        "Times New Roman.",
        "times.",
        "Times.ttc",
    ),
    "serifi": (
        "NotoSerif-MediumItalic",
        "NotoSerif-Italic",
        "DejaVuSerif-Italic",
        "LiberationSerif-Italic",
        "Georgia Italic",
        "georgiai",
        "Times New Roman Italic",
        "timesi",
    ),
    "serifbi": (
        "NotoSerif-BlackItalic",
        "NotoSerif-BoldItalic",
        "DejaVuSerif-BoldItalic",
        "LiberationSerif-BoldItalic",
        "Georgia Bold Italic",
        "georgiaz",
        "Times New Roman Bold Italic",
        "timesbi",
    ),
    "sans": (
        "NotoSans-Medium",
        "NotoSans-Regular",
        "DejaVuSans.",
        "DejaVuSans-Regular",
        "LiberationSans-Regular",
        "HelveticaNeue",
        "Helvetica.",
        "Arial.",
        "arial.",
        "SFNS.",
        "segoeui.",
    ),
    "bold": (
        "NotoSans-Bold",
        "DejaVuSans-Bold",
        "LiberationSans-Bold",
        "HelveticaNeue-Bold",
        "Helvetica Bold",
        "Arial Bold",
        "arialbd",
        "segoeuib",
    ),
    "black": (
        "NotoSans-Black",
        "NotoSans-ExtraBold",
        "NotoSans-Bold",
        "DejaVuSans-Bold",
        "LiberationSans-Bold",
        "Arial Black",
        "ariblk",
        "HelveticaNeue-CondensedBlack",
        "HelveticaNeue-Bold",
        "arialbd",
    ),
    "mono": (
        "NotoSansMono-Bold",
        "NotoSansMono-Medium",
        "NotoSansMono-Regular",
        "DejaVuSansMono-Bold",
        "DejaVuSansMono.",
        "LiberationMono-Bold",
        "LiberationMono-Regular",
        "Menlo",
        "Monaco",
        "Courier New Bold",
        "courbd",
        "Courier New.",
        "cour.",
        "Consolas Bold",
        "consolab",
        "consola.",
    ),
}

_FONT_EXTS = (".ttf", ".otf", ".ttc")


def _default_os_font_dirs() -> list[str]:
    system = platform.system()
    dirs: list[str] = []
    if system == "Darwin":
        dirs.extend([
            os.path.expanduser("~/Library/Fonts"),
            "/Library/Fonts",
            "/System/Library/Fonts",
            "/System/Library/Fonts/Supplemental",
        ])
    elif system == "Windows":
        windir = os.environ.get("WINDIR", r"C:\Windows")
        dirs.append(os.path.join(windir, "Fonts"))
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            dirs.append(os.path.join(local_app, "Microsoft", "Windows", "Fonts"))
    else:
        dirs.extend([
            os.path.expanduser("~/.local/share/fonts"),
            os.path.expanduser("~/.fonts"),
            "/usr/local/share/fonts",
            "/usr/share/fonts",
        ])
    return dirs


def _scan_font_files(search_dirs: Iterable[str]) -> list[str]:
    found: list[str] = []
    for root in search_dirs:
        if not root or not os.path.isdir(root):
            continue
        for dirpath, _dirnames, filenames in os.walk(root):
            for fname in sorted(filenames):
                if fname.lower().endswith(_FONT_EXTS):
                    found.append(os.path.join(dirpath, fname))
    return found


def find_font_file(
    name: str,
    font_specs: Mapping[str, str] | None = None,
    custom_fonts: Mapping[str, str] | None = None,
    *,
    search_dirs: Sequence[str] | None = None,
    use_fc_match: bool = True,
) -> str:
    """Resolve a logical tearoff font style to a concrete font file path.

    Resolution order:
      1. Explicit ``custom_fonts[name]`` if configured and existing on disk.
      2. ``fc-match`` via fontconfig (Linux/macOS when installed).
      3. Native OS font directory scan with Noto -> DejaVu/Liberation ->
         Helvetica/Georgia/Courier style fallback mapping.
    """
    specs = DEFAULT_FONT_SPECS if font_specs is None else font_specs
    custom = custom_fonts or {}

    # 1. Explicit user override
    override = custom.get(name)
    if override:
        expanded = os.path.expanduser(str(override))
        if os.path.isfile(expanded):
            return expanded

    # 2. fontconfig (fc-match)
    spec = specs.get(name)
    if use_fc_match and spec:
        try:
            res = subprocess.run(
                ["fc-match", "-f", "%{file}", spec],
                capture_output=True,
                text=True,
                timeout=10,
                check=True,
            )
            fc_path = res.stdout.strip()
            if fc_path and os.path.isfile(fc_path):
                return fc_path
        except (OSError, subprocess.SubprocessError):
            pass

    # 3. Native OS font directory scan
    dirs = _default_os_font_dirs() if search_dirs is None else list(search_dirs)
    files = _scan_font_files(dirs)
    if files:
        indexed = [(os.path.basename(p).lower(), p) for p in files]
        patterns = _STYLE_CANDIDATES.get(name, _STYLE_CANDIDATES["sans"])
        for pat in patterns:
            needle = pat.lower()
            for base, full in indexed:
                if needle in base:
                    return full
        # Broad secondary family fallback
        family_hints = {
            "display": ("serif", "georgia", "times"),
            "displayi": ("serif", "georgia", "times"),
            "serif": ("serif", "georgia", "times"),
            "serifi": ("serif", "georgia", "times"),
            "serifbi": ("serif", "georgia", "times"),
            "mono": ("mono", "courier", "consola", "menlo"),
            "sans": ("sans", "arial", "helvetica"),
            "bold": ("bold", "sans", "arial", "helvetica"),
            "black": ("black", "bold", "sans", "arial"),
        }.get(name, ("sans",))
        for hint in family_hints:
            for base, full in indexed:
                if hint in base:
                    return full
        # Final fallback: any discovered font file so rendering never crashes
        return files[0]

    raise FileNotFoundError(
        f"No font found for '{name}' ({spec or name}). Install the Noto fonts "
        '(noto-fonts / fonts-noto), or set "fonts" in ~/.config/tearoff/config.json '
        "to point at .ttf/.otf files."
    )
