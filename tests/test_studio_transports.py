import base64
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import types
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

import pytest
from PIL import Image

REPO = Path(__file__).resolve().parent.parent
SCRIPTS = REPO / "skills" / "tearoff" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import qr_pure  # noqa: E402
import studio  # noqa: E402
import transports  # noqa: E402


# ═══════════════════════════════ 1. qr_pure ════════════════════════════════
class TestQrPure:
    @pytest.mark.parametrize(
        "payload,expected_version",
        [
            ("Hello", 1),
            ("https://example.com/tearoff", 3),
            ("WIFI:T:WPA;S:StudioNet;P:correct-horse-battery;;", 4),
            ("A" * 80, 5),
            ("B" * 100, 6),
            ("C" * 120, 7),
            ("D" * 213, 10),
        ],
    )
    def test_versions_sizing_finders_timing_and_dark_module(self, payload, expected_version):
        mat = qr_pure.encode_qr_matrix(payload, ecc="M")
        size = 17 + 4 * expected_version
        assert len(mat) == size
        assert all(len(row) == size for row in mat)

        # Deterministic output
        assert mat == qr_pure.encode_qr_matrix(payload, ecc="M")

        # Verify all 3 7x7 finder patterns
        for r0, c0 in ((0, 0), (0, size - 7), (size - 7, 0)):
            for dr in range(7):
                for dc in range(7):
                    expected = max(abs(dr - 3), abs(dc - 3)) != 2
                    assert mat[r0 + dr][c0 + dc] is expected

        # Verify timing patterns on row 6 and col 6
        for i in range(8, size - 8):
            assert mat[6][i] is (i % 2 == 0)
            assert mat[i][6] is (i % 2 == 0)

        # Verify mandatory dark module at (size - 8, 8)
        assert mat[size - 8][8] is True

    def test_render_qr_image_crisp_binary_grayscale(self):
        img = qr_pure.render_qr_image("https://tearoff.local/test", size=340, border=2)
        assert img.mode == "L"
        assert img.size[0] == img.size[1]
        assert img.size[0] <= 340
        pixels = set(img.tobytes())
        assert pixels == {0, 255}
        # Top-left corner inside quiet zone must be white
        assert img.getpixel((0, 0)) == 255

    def test_qr_rejects_oversized_and_invalid_ecc(self):
        with pytest.raises(ValueError, match="Payload too long"):
            qr_pure.encode_qr_matrix("x" * 300, ecc="M")
        with pytest.raises(ValueError, match="Unsupported ECC"):
            qr_pure.encode_qr_matrix("hi", ecc="Z")

    @pytest.mark.skipif(shutil.which("zbarimg") is None, reason="zbarimg not installed")
    @pytest.mark.parametrize(
        "ecc,payload",
        [
            ("M", "Hi"),
            ("M", "https://example.com/tearoff?q=1&v=2"),
            ("M", "WIFI:T:WPA;S:LabGuest;P:pass\\;word;;"),
            ("M", "-leading-dash-utf8-café"),
            ("M", "V5-" + "a" * 77),
            ("M", "V6-" + "b" * 97),
            ("M", "V7-" + "c" * 117),
            ("M", "V10-" + "d" * 209),
            ("L", "ECC level L check"),
            ("Q", "ECC level Q check"),
            ("H", "ECC level H check"),
        ],
    )
    def test_qr_decodes_cleanly_with_zbarimg(self, tmp_path, ecc, payload):
        img = qr_pure.render_qr_image(payload, size=440, border=4, ecc=ecc)
        png = tmp_path / "qr.png"
        img.save(png)
        res = subprocess.run(
            ["zbarimg", "--raw", "-q", str(png)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, res.stderr
        assert res.stdout.rstrip("\n") == payload


# ═══════════════════════════════ 2. transports ═════════════════════════════
class TestTransports:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("192.168.1.50", {"scheme": "tcp", "host": "192.168.1.50", "port": 9100}),
            ("192.168.1.50:9105", {"scheme": "tcp", "host": "192.168.1.50", "port": 9105}),
            ("tcp://192.168.1.50:9100", {"scheme": "tcp", "host": "192.168.1.50", "port": 9100}),
            ("tcp://printer.local", {"scheme": "tcp", "host": "printer.local", "port": 9100}),
            ("[::1]:9102", {"scheme": "tcp", "host": "::1", "port": 9102}),
            ("usb:///dev/usb/lp0", {"scheme": "usb", "path": "/dev/usb/lp0"}),
            ("cups://Receipt_Printer", {"scheme": "cups", "queue": "Receipt_Printer"}),
            ("serial:///dev/rfcomm0", {"scheme": "serial", "path": "/dev/rfcomm0"}),
            ("file:///tmp/out.bin", {"scheme": "file", "path": "/tmp/out.bin"}),
            (None, {"scheme": "none", "raw": None}),
        ],
    )
    def test_parse_printer_target(self, raw, expected):
        got = transports.parse_printer_target(raw, default_port=9100)
        for k, v in expected.items():
            assert got[k] == v

    def test_parse_printer_target_rejects_bad_scheme(self):
        with pytest.raises(ValueError, match="Unsupported printer scheme"):
            transports.parse_printer_target("http://192.168.1.50:80")

    def test_encode_escpos_framing_and_width_check(self):
        # Rejects non-multiple of 8
        with pytest.raises(ValueError, match="multiple of 8"):
            transports.encode_escpos(Image.new("1", (575, 10), 255))

        # Multi-band image (200 rows -> 3 bands: 96, 96, 8) without whitespace skip
        img = Image.new("1", (64, 200), 255)
        img.putpixel((0, 0), 0)  # MSB of first byte should become 0x80
        raw_full = transports.encode_escpos(img, feed=4, cut=True, skip_whitespace=False)
        assert raw_full.startswith(transports.ESC_INIT)
        assert raw_full.count(transports.GS_RASTER) == 3
        assert raw_full.endswith(transports.ESC_FEED + bytes([4]) + transports.GS_CUT)
        # First raster byte after ESC_INIT (2) + GS_RASTER (4) + xL xH yL yH (4) = offset 10
        assert raw_full[10] == 0x80

        # Default skip_whitespace=True collapses trailing 199 blank rows into ESC J 199
        raw_fast = transports.encode_escpos(img, feed=4, cut=True)
        assert raw_fast.count(transports.GS_RASTER) == 1
        assert transports.ESC_FEED_DOTS + bytes([199]) in raw_fast
        assert len(raw_fast) < len(raw_full) // 5

        raw_nocut = transports.encode_escpos(img, feed=2, cut=False)
        assert raw_nocut.endswith(transports.ESC_FEED + bytes([2]))
        assert not raw_nocut.endswith(transports.GS_CUT)

    def test_file_transport_end_to_end(self, tmp_path):
        out_bin = tmp_path / "capture.bin"
        target = f"file://{out_bin}"

        st = transports.query_status(target)
        assert "online" in st
        assert str(out_bin) in st

        img = Image.new("1", (576, 32), 255)
        payload = transports.encode_escpos(img, feed=3, cut=True)
        written = transports.send_bytes(payload, target)
        assert written == len(payload)
        assert out_bin.read_bytes() == payload

    def test_usb_and_serial_transports(self, tmp_path):
        missing = tmp_path / "missing_dev"
        assert "UNREACHABLE" in transports.query_status(f"usb://{missing}")

        dev = tmp_path / "fake_rfcomm0"
        dev.write_bytes(b"")
        assert "online" in transports.query_status(f"serial://{dev}")
        n = transports.send_bytes(b"\x1b@hello", f"serial://{dev}")
        assert n == 7
        assert dev.read_bytes() == b"\x1b@hello"

    def test_cups_transport_mocked(self):
        ok_proc = types.SimpleNamespace(returncode=0, stdout="printer TM88 is idle.", stderr="")
        with mock.patch.object(subprocess, "run", return_value=ok_proc) as mrun:
            st = transports.query_status("cups://TM88")
            assert "online" in st
            assert mrun.call_args[0][0] == ["lpstat", "-p", "TM88"]

        send_proc = types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
        with mock.patch.object(subprocess, "run", return_value=send_proc) as mrun:
            sent = transports.send_bytes(b"ABC", "cups://TM88")
            assert sent == 3
            assert mrun.call_args[0][0] == ["lp", "-d", "TM88", "-o", "raw"]
            assert mrun.call_args[1]["input"] == b"ABC"

    def test_tcp_status_and_partial_send_failure(self):
        class FakeTcpSock:
            def __init__(self, replies):
                self._replies = list(replies)

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def settimeout(self, t):
                pass

            def sendall(self, data):
                pass

            def recv(self, n):
                return self._replies.pop(0)

        with mock.patch.object(
            socket,
            "create_connection",
            return_value=FakeTcpSock([b"\x12", b"\x12", b"\x12"]),
        ):
            st = transports.query_status("tcp://192.0.2.10:9100")
            assert st == "printer status: online, no error, paper ok"

        class FailingSock:
            def __init__(self):
                self.calls = 0

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def settimeout(self, t):
                pass

            def sendall(self, data):
                self.calls += 1
                if self.calls == 2:
                    raise OSError("broken pipe")

        with mock.patch.object(socket, "create_connection", return_value=FailingSock()):
            with pytest.raises(transports.TransportError, match="50%"):
                transports.send_bytes(b"x" * 8192, "192.0.2.10:9100")

    def test_sanitize_raster_dle_and_pace(self, monkeypatch):
        # Accidental real-time DLE commands (DLE EOT / DLE ENQ / DLE DC4) in raster
        # bitmaps are neutralized without altering unrelated 0x10 bytes.
        raw = bytes([0x00, 0x10, 0x04, 0x01, 0x10, 0x05, 0x02, 0x10, 0x14, 0x01, 0x10, 0xFF])
        cleaned = transports._sanitize_raster_dle(raw)
        assert b"\x10\x04" not in cleaned
        assert b"\x10\x05" not in cleaned
        assert b"\x10\x14" not in cleaned
        assert cleaned.endswith(b"\x10\xff")
        assert len(cleaned) == len(raw)

        # Full-image check: Barnsley fern used to emit DLE EOT/ENQ/DC4 inside GS v 0
        import widgets
        fern_img = widgets.render_spec({"widgets": [{"type": "art", "style": "fern", "seed": 7}]}, 576)[0]
        escpos = transports.encode_escpos(fern_img)
        assert b"\x10\x04" not in escpos
        assert b"\x10\x05" not in escpos
        assert b"\x10\x14" not in escpos

        # Default TCP pace is 0 ms (full unpaced speed); explicit override works
        monkeypatch.delenv("TEAROFF_PACE_MS", raising=False)
        assert transports._resolve_pace_ms(None) == 0.0
        assert transports._resolve_pace_ms(12) == 12.0
        monkeypatch.setenv("TEAROFF_PACE_MS", "25")
        assert transports._resolve_pace_ms(None) == 25.0

    def test_print_guard_dedup_force_hourly_cap_and_non_recording(self, tmp_path):
        ledger = tmp_path / "ledger.jsonl"
        guard = transports.PrintGuard(ledger_path=ledger, max_mm_per_hour=500.0, dedup_window_s=300)

        job_a = [Image.new("1", (576, 1600), 255)]  # 200 mm
        job_b = [Image.new("1", (576, 1600), 0)]    # 200 mm (different bitmap)
        job_c = [Image.new("1", (576, 1600), 255)]
        job_c[0].putpixel((10, 10), 0)              # 200 mm (different bitmap)

        # Dry check does NOT record into ledger (failed print safety!)
        meta = guard.check(job_a, now=1000.0)
        assert not ledger.exists()
        assert meta["mm"] == pytest.approx(200.0)

        # Record succeeds -> now duplicate within window is blocked
        guard.record(meta, target="file:///tmp/x", now=1000.0)
        assert ledger.exists()

        with pytest.raises(transports.PrintGuardError, match="Duplicate print blocked"):
            guard.check(job_a, now=1050.0)

        # Force overrides duplicate block
        guard.check(job_a, force=True, now=1050.0)

        # After dedup window expires (301s later), identical job is allowed again
        guard.check(job_a, now=1305.0)

        # Hourly cap: 200 mm recorded + 200 mm (job_b) = 400 <= 500 -> ok
        guard.check_and_record(job_b, now=1100.0)

        # Next 200 mm (job_c) -> 600 > 500 -> blocked!
        with pytest.raises(transports.PrintGuardError, match="Paper safety limit exceeded"):
            guard.check(job_c, now=1200.0)

        # max_mm_per_hour=0 disables cap
        guard.check(job_c, max_mm_per_hour=0, now=1200.0)

    def test_find_font_file_custom_and_fallback_scan(self, tmp_path):
        # 1. Explicit custom override
        custom = tmp_path / "CustomDisplay.ttf"
        custom.write_bytes(b"fake-ttf")
        got = transports.find_font_file(
            "display",
            custom_fonts={"display": str(custom)},
            use_fc_match=False,
        )
        assert got == str(custom)

        # 2. Native OS dir scan fallback mapping (Noto -> DejaVu -> Georgia/Courier)
        fdir = tmp_path / "fonts"
        fdir.mkdir()
        (fdir / "Georgia Bold.ttf").write_bytes(b"fake")
        (fdir / "Courier New Bold.ttf").write_bytes(b"fake")
        (fdir / "Arial.ttf").write_bytes(b"fake")

        assert transports.find_font_file("display", search_dirs=[str(fdir)], use_fc_match=False).endswith(
            "Georgia Bold.ttf"
        )
        assert transports.find_font_file("mono", search_dirs=[str(fdir)], use_fc_match=False).endswith(
            "Courier New Bold.ttf"
        )
        assert transports.find_font_file("sans", search_dirs=[str(fdir)], use_fc_match=False).endswith(
            "Arial.ttf"
        )

        # 3. Empty directory raises FileNotFoundError
        empty = tmp_path / "empty_fonts"
        empty.mkdir()
        with pytest.raises(FileNotFoundError):
            transports.find_font_file("sans", search_dirs=[str(empty)], use_fc_match=False)


# ═══════════════════════════════ 3. studio ═════════════════════════════════
def _http_request(url: str, *, method: str = "GET", json_body=None, headers: dict | None = None):
    hdrs = dict(headers or {})
    data = None
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, resp.headers.get("Content-Type", ""), resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.headers.get("Content-Type", ""), err.read()


class TestStudioIntegration:
    @pytest.fixture
    def live_studio(self, tmp_path):
        out_bin = tmp_path / "printer_out.bin"
        ledger = tmp_path / "studio_ledger.jsonl"
        guard = transports.PrintGuard(ledger_path=ledger, max_mm_per_hour=3000.0, dedup_window_s=300)
        srv = studio.create_server(
            host="127.0.0.1",
            port=0,
            printer_target=f"file://{out_bin}",
            guard=guard,
        )
        port = srv.server_address[1]
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            yield {
                "base": f"http://127.0.0.1:{port}",
                "origin": f"http://127.0.0.1:{port}",
                "out_bin": out_bin,
                "ledger": ledger,
                "server": srv,
            }
        finally:
            srv.shutdown()
            srv.server_close()
            thread.join(timeout=5)

    def test_index_html_offline_and_ui_elements(self, live_studio):
        code, ctype, raw = _http_request(f"{live_studio['base']}/")
        html = raw.decode("utf-8")
        assert code == 200
        assert "text/html" in ctype
        assert "TEAROFF" in html
        assert "Strip JSON" in html
        assert "Markdown" in html
        assert "Quick" in html
        assert "Print to Printer" in html
        # Strictly zero external CDNs
        assert "https://" not in html.replace("https://example.com", "")
        assert "cdn." not in html.lower()

    def test_status_and_presets_endpoints(self, live_studio):
        code, _, raw = _http_request(f"{live_studio['base']}/api/status")
        assert code == 200
        st = json.loads(raw)
        assert st["ok"] is True
        assert st["printer_ready"] is True
        assert isinstance(st["studio_csrf"], str) and len(st["studio_csrf"]) >= 32
        assert st["width"] in (384, 576) or st["width"] % 8 == 0

        code, _, raw = _http_request(f"{live_studio['base']}/api/presets")
        assert code == 200
        pdata = json.loads(raw)
        assert pdata["ok"] is True
        names = {p["name"] for p in pdata["presets"]}
        for expected in (
            "Daily Newspaper",
            "Gig Poster",
            "Week Ahead",
            "Shopping List",
            "Job Receipt",
            "Kanban Cards",
            "Generative Art",
        ):
            assert expected in names

    def test_render_json_markdown_quick_never_prints(self, live_studio):
        spec = {
            "date": "2026-03-16",
            "widgets": [
                {"type": "title", "text": "STUDIO TEST", "sub": "80 mm preview"},
                {"type": "callout", "label": "CHECK", "text": "Preview never prints."},
            ],
        }
        code, _, raw = _http_request(
            f"{live_studio['base']}/api/render",
            method="POST",
            json_body={"mode": "json", "content": json.dumps(spec), "width": 576},
        )
        assert code == 200
        res = json.loads(raw)
        assert res["ok"] is True
        assert len(res["jobs"]) == 1
        job = res["jobs"][0]
        assert job["width"] == 576
        assert job["height"] > 40
        assert job["mm"] == pytest.approx(job["height"] / 8.0, abs=0.15)
        assert job["data_url"].startswith("data:image/png;base64,")

        # Decode base64 PNG and verify Pillow reads valid image
        png_bytes = base64.b64decode(job["data_url"].split(",", 1)[1])
        img = Image.open(io.BytesIO(png_bytes))
        assert img.size == (job["width"], job["height"])

        # Confirm render NEVER wrote to the file:// printer target
        assert not live_studio["out_bin"].exists()

        # Markdown mode at 58 mm (384px)
        code, _, raw = _http_request(
            f"{live_studio['base']}/api/render",
            method="POST",
            json_body={
                "mode": "markdown",
                "content": "# HI\n\n- [ ] Task one\n- [ ] Task two\n\n> **TIP:** Crisp!",
                "width": 384,
            },
        )
        assert code == 200
        md_res = json.loads(raw)
        assert md_res["jobs"][0]["width"] == 384

        # Quick mode
        code, _, raw = _http_request(
            f"{live_studio['base']}/api/render",
            method="POST",
            json_body={
                "mode": "quick",
                "content": 'note "Studio Quick OK" --invert',
                "width": 576,
            },
        )
        assert code == 200
        assert json.loads(raw)["ok"] is True

        # Bad JSON yields clean 400 error
        code, _, raw = _http_request(
            f"{live_studio['base']}/api/render",
            method="POST",
            json_body={"mode": "json", "content": "{not valid json", "width": 576},
        )
        assert code == 400
        assert json.loads(raw)["ok"] is False

        # Built-in Daily Newspaper and Gig Poster example presets render cleanly
        _, _, p_raw = _http_request(f"{live_studio['base']}/api/presets")
        presets_by_id = {p["id"]: p for p in json.loads(p_raw)["presets"]}
        for pid in ("daily-newspaper", "gig-poster", "job-receipt"):
            preset = presets_by_id[pid]
            code, _, raw = _http_request(
                f"{live_studio['base']}/api/render",
                method="POST",
                json_body={"mode": preset["mode"], "content": preset["content"], "width": 576},
            )
            assert code == 200, f"Preset {pid} failed: {raw}"
            assert json.loads(raw)["ok"] is True

    def test_print_csrf_origin_guards_and_safe_file_print_flow(self, live_studio):
        _, _, st_raw = _http_request(f"{live_studio['base']}/api/status")
        csrf = json.loads(st_raw)["studio_csrf"]

        spec = {"widgets": [{"type": "title", "text": "SAFE PRINT", "sub": "via file://"}]}
        body = {"mode": "json", "content": json.dumps(spec), "width": 576, "confirm": True}

        # 1. Missing Origin -> 403
        code, _, _ = _http_request(
            f"{live_studio['base']}/api/print",
            method="POST",
            json_body=body,
            headers={"X-Tearoff-CSRF": csrf},
        )
        assert code == 403

        # 2. Cross-origin Origin -> 403
        code, _, _ = _http_request(
            f"{live_studio['base']}/api/print",
            method="POST",
            json_body=body,
            headers={"Origin": "http://evil.example", "X-Tearoff-CSRF": csrf},
        )
        assert code == 403

        # 3. Missing / wrong CSRF -> 403
        code, _, _ = _http_request(
            f"{live_studio['base']}/api/print",
            method="POST",
            json_body=body,
            headers={"Origin": live_studio["origin"], "X-Tearoff-CSRF": "wrong-token"},
        )
        assert code == 403

        # 4. Missing confirm=true -> 400
        code, _, _ = _http_request(
            f"{live_studio['base']}/api/print",
            method="POST",
            json_body={"mode": "json", "content": json.dumps(spec), "width": 576, "confirm": False},
            headers={"Origin": live_studio["origin"], "X-Tearoff-CSRF": csrf},
        )
        assert code == 400
        assert not live_studio["out_bin"].exists()

        # 5. Valid print -> 200 & writes valid ESC/POS bytes to file:// target
        code, _, raw = _http_request(
            f"{live_studio['base']}/api/print",
            method="POST",
            json_body=body,
            headers={"Origin": live_studio["origin"], "X-Tearoff-CSRF": csrf},
        )
        assert code == 200
        res = json.loads(raw)
        assert res["ok"] is True
        assert res["jobs"] == 1
        assert res["bytes_sent"] > 0

        escpos = live_studio["out_bin"].read_bytes()
        assert escpos.startswith(transports.ESC_INIT)
        assert transports.GS_RASTER in escpos
        assert escpos.endswith(transports.GS_CUT)
        assert len(escpos) == res["bytes_sent"]

        # 6. Immediate duplicate print blocked by PrintGuard -> 409
        code, _, raw = _http_request(
            f"{live_studio['base']}/api/print",
            method="POST",
            json_body=body,
            headers={"Origin": live_studio["origin"], "X-Tearoff-CSRF": csrf},
        )
        assert code == 409
        assert json.loads(raw)["guard_blocked"] is True

        # 7. Duplicate print with force=True succeeds -> 200
        code, _, raw = _http_request(
            f"{live_studio['base']}/api/print",
            method="POST",
            json_body={**body, "force": True},
            headers={"Origin": live_studio["origin"], "X-Tearoff-CSRF": csrf},
        )
        assert code == 200
        assert json.loads(raw)["ok"] is True
