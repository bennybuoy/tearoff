import base64
import io
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest
from PIL import Image, ImageDraw

REPO = Path(__file__).resolve().parent.parent
SCRIPTS = REPO / "skills" / "tearoff" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import briefing  # noqa: E402
import facts  # noqa: E402
import lint_layout  # noqa: E402
import mcp_server  # noqa: E402
import receipt_sources  # noqa: E402
import widgets  # noqa: E402


def _decode_png_block(block):
    assert block["type"] == "image"
    assert block["mimeType"] == "image/png"
    raw = base64.b64decode(block["data"])
    img = Image.open(io.BytesIO(raw))
    img.load()
    return img


def _make_temp_git_repo(tmp_path):
    repo = tmp_path / "demo-project"
    repo.mkdir()

    def git(*args):
        res = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            check=True,
        )
        return res

    git("init")
    git("config", "user.name", "Ada Lovelace")
    git("config", "user.email", "ada@example.com")

    (repo / "app.py").write_text("def hello():\n    return 'world'\n", encoding="utf-8")
    (repo / "README.md").write_text("# Demo\n\nInitial commit.\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "Initial scaffold")

    (repo / "app.py").write_text(
        "def hello(name='world'):\n    return f'hello {name}'\n\ndef add(a, b):\n    return a + b\n",
        encoding="utf-8",
    )
    (repo / "utils.py").write_text("PI = 3.14159\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "Add greeting parameter and utils")
    return repo


# ─────────────────────── 1. lint_layout.py ──────────────────────────────────
def test_lint_clean_spec_passes():
    spec = {
        "date": "2026-11-29",
        "widgets": [
            {"type": "title", "text": "MORNING LIST", "sub": "Sun 29 Nov"},
            {"type": "checklist", "items": ["Check gauges", "Water plants"], "blank": 1},
            {"type": "signoff", "text": "Have a good day.", "stamp": "TEAROFF"},
        ],
    }
    res = lint_layout.lint_spec(spec, width=576)
    assert res["ok"] is True
    assert res["errors"] == []
    assert res["warnings"] == []
    assert res["metrics"]["pieces"] == 1
    assert res["metrics"]["total_mm"] > 20.0
    assert res["metrics"]["max_piece_mm"] == res["metrics"]["total_mm"]
    assert 0.0 < res["metrics"]["max_ink_pct"] < 65.0


def test_lint_catches_replace_me_and_unknown_widget():
    spec_replace = {
        "widgets": [{"type": "text", "text": "Hello REPLACE ME world"}],
    }
    r1 = lint_layout.lint_spec(spec_replace)
    assert r1["ok"] is False
    assert any("REPLACE ME" in e for e in r1["errors"])

    spec_unknown = {
        "widgets": [{"type": "nonexistent_widget_xyz", "foo": "bar"}],
    }
    r2 = lint_layout.lint_spec(spec_unknown)
    assert r2["ok"] is False
    assert any("nonexistent_widget_xyz" in e for e in r2["errors"])


def test_lint_warns_on_emoji_and_box_drawing_glyphs():
    spec = {
        "widgets": [
            {"type": "title", "text": "STATUS"},
            {"type": "text", "text": "Ship it 🚀 → ┌──┐"},
        ],
    }
    res = lint_layout.lint_spec(spec, width=576)
    assert res["ok"] is True
    assert any("widget 2" in w and "🚀" in w for w in res["warnings"])


def test_lint_roll_length_warning_and_error():
    spec = {"widgets": [{"type": "text", "text": "Tall strip"}]}
    # 7600 px / 8 dots/mm = 950 mm -> warning (> 900 mm, <= 2500 mm)
    tall_warn = Image.new("1", (576, 7600), 255)
    ImageDraw.Draw(tall_warn).rectangle([40, 40, 120, 80], fill=0)
    res_warn = lint_layout.lint_spec(spec, width=576, jobs=[tall_warn])
    assert res_warn["ok"] is True
    assert res_warn["metrics"]["max_piece_mm"] == pytest.approx(950.0)
    assert any("900" in w for w in res_warn["warnings"])

    # 21000 px / 8 dots/mm = 2625 mm -> error (> 2500 mm)
    tall_err = Image.new("1", (576, 21000), 255)
    ImageDraw.Draw(tall_err).rectangle([40, 40, 120, 80], fill=0)
    res_err = lint_layout.lint_spec(spec, width=576, jobs=[tall_err])
    assert res_err["ok"] is False
    assert any("2500" in e for e in res_err["errors"])


def test_lint_right_edge_clip_ink_density_and_empty_strip():
    spec_normal = {"widgets": [{"type": "text", "text": "Normal"}]}

    # Right-edge clip: black pixel at x=575 on a non-full-bleed strip
    clipped = Image.new("1", (576, 200), 255)
    ImageDraw.Draw(clipped).rectangle([570, 50, 575, 70], fill=0)
    res_clip = lint_layout.lint_spec(spec_normal, width=576, jobs=[clipped])
    assert any("right-edge clip" in w for w in res_clip["warnings"])

    # Full-bleed widget should NOT trigger right-edge clip warning
    spec_bleed = {"widgets": [{"type": "art", "style": "flow"}]}
    res_bleed = lint_layout.lint_spec(spec_bleed, width=576, jobs=[clipped])
    assert not any("right-edge clip" in w for w in res_bleed["warnings"])

    # Heavy ink density (> 65% black in a 200px band) triggers warning on normal strip
    heavy = Image.new("1", (576, 200), 255)
    ImageDraw.Draw(heavy).rectangle([20, 10, 550, 190], fill=0)
    res_heavy = lint_layout.lint_spec(spec_normal, width=576, jobs=[heavy])
    assert res_heavy["metrics"]["max_ink_pct"] > 65.0
    assert any("ink density" in w for w in res_heavy["warnings"])

    # Empty strip (0 black pixels) triggers blank warning
    blank = Image.new("1", (576, 120), 255)
    res_blank = lint_layout.lint_spec(spec_normal, width=576, jobs=[blank])
    assert any("blank" in w for w in res_blank["warnings"])


def test_lint_cli_json(tmp_path):
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(
        json.dumps({"widgets": [{"type": "title", "text": "CLI OK"}]}),
        encoding="utf-8",
    )
    res = subprocess.run(
        [sys.executable, str(SCRIPTS / "lint_layout.py"), "--spec", str(spec_path), "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    parsed = json.loads(res.stdout)
    assert parsed["ok"] is True
    assert parsed["metrics"]["pieces"] == 1


# ─────────────────────── 2. receipt_sources.py ──────────────────────────────
def test_git_receipt_and_render(tmp_path):
    repo = _make_temp_git_repo(tmp_path)
    data = receipt_sources.git_receipt(
        repo=str(repo),
        rev="HEAD",
        count=1,
        pr_url="https://github.com/example/demo-project/pull/42",
    )
    assert data["repo"] == "demo-project"
    assert data["author"] == "Ada Lovelace"
    assert data["subject"] == "Add greeting parameter and utils"
    assert data["files_changed"] == 2
    assert data["additions"] >= 4
    assert data["deletions"] >= 1
    assert len(data["top_files"]) == 2
    assert {f[0] for f in data["top_files"]} == {"app.py", "utils.py"}

    spec = receipt_sources.build_git_receipt_spec(
        data,
        title="PR #42 merged",
        did=["Added greeting parameter", "Added PI constant"],
        attention=["Verify CI release tag"],
    )
    jobs = widgets.render_spec(spec, width=576)
    assert len(jobs) == 1
    assert jobs[0].mode == "1"
    assert jobs[0].size[0] == 576
    assert jobs[0].size[1] > 400

    # Non-git directory raises ValueError gracefully
    non_git = tmp_path / "plain_dir"
    non_git.mkdir()
    with pytest.raises(ValueError, match="Not a git repository"):
        receipt_sources.git_receipt(repo=str(non_git))


def test_codex_receipt_and_render(tmp_path):
    sessions_dir = tmp_path / "sessions" / "2026" / "11" / "29"
    sessions_dir.mkdir(parents=True)
    log_path = sessions_dir / "rollout-2026-11-29-codex-demo-1234.jsonl"
    lines = [
        json.dumps({
            "timestamp": "2026-11-29T01:00:00Z",
            "type": "session_meta",
            "payload": {"id": "codex-demo-1234", "cwd": "/tmp/proj"},
        }),
        json.dumps({
            "timestamp": "2026-11-29T01:00:02Z",
            "type": "turn_context",
            "payload": {"model": "gpt-5.4-codex"},
        }),
        json.dumps({
            "timestamp": "2026-11-29T01:00:05Z",
            "type": "response_item",
            "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Fix bug"}]},
        }),
        json.dumps({
            "timestamp": "2026-11-29T01:01:00Z",
            "type": "response_item",
            "payload": {"type": "custom_tool_call", "name": "exec_command", "input": "pytest"},
        }),
        json.dumps({
            "timestamp": "2026-11-29T01:02:00Z",
            "type": "response_item",
            "payload": {"type": "function_call", "name": "apply_patch"},
        }),
        # Unknown schema line + malformed line must not crash parser
        json.dumps({"timestamp": "2026-11-29T01:03:00Z", "type": "weird_future_event", "payload": [1, 2, 3]}),
        "{not-valid-json",
        json.dumps({
            "timestamp": "2026-11-29T01:05:00Z",
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "info": {
                    "total_token_usage": {
                        "input_tokens": 24000,
                        "cached_input_tokens": 15000,
                        "output_tokens": 1200,
                        "reasoning_output_tokens": 350,
                    }
                },
            },
        }),
    ]
    log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    data = receipt_sources.codex_receipt(session_id="codex-demo-1234", codex_home=str(tmp_path))
    assert data["source"] == "codex"
    assert data["model"] == "gpt-5.4-codex"
    assert data["duration_seconds"] == 300
    assert data["prompts"] == 1
    assert data["tool_calls"] == 2
    assert data["tokens"]["input_tokens"] == 24000
    assert data["tokens"]["cached_input_tokens"] == 15000
    assert data["tokens"]["output_tokens"] == 1200
    assert data["tokens"]["reasoning_output_tokens"] == 350

    jobs = widgets.render_spec(data["spec"], width=576)
    assert len(jobs) == 1
    assert jobs[0].mode == "1"
    assert jobs[0].size[0] == 576


def test_agy_receipt_and_render(tmp_path):
    cid = "abc12345-6789-4000-8000-deadbeef0001"
    log_dir = tmp_path / cid / ".system_generated" / "logs"
    log_dir.mkdir(parents=True)
    transcript = log_dir / "transcript.jsonl"
    lines = [
        json.dumps({
            "step_index": 0,
            "source": "USER_EXPLICIT",
            "type": "USER_INPUT",
            "created_at": "2026-11-29T04:00:00Z",
            "content": "Build Track C",
        }),
        json.dumps({
            "step_index": 1,
            "source": "MODEL",
            "type": "PLANNER_RESPONSE",
            "created_at": "2026-11-29T04:02:00Z",
            "model": "gemini-4-neon-high",
            "input_tokens": 12000,
            "cache_read_tokens": 4000,
            "output_tokens": 600,
            "tool_calls": [
                {"name": "read_file"},
                {"name": "read_file"},
                {"name": "invoke_subagent"},
            ],
        }),
        json.dumps({
            "step_index": 2,
            "source": "MODEL",
            "type": "PLANNER_RESPONSE",
            "created_at": "2026-11-29T04:06:00Z",
            "model": "gemini-4-neon-high",
            "input_tokens": 8000,
            "cache_read_tokens": 2000,
            "output_tokens": 900,
            "tool_calls": [
                {"name": "write_file"},
                {"name": "run_command"},
                {"name": "invoke_subagent"},
            ],
        }),
        json.dumps({"step_index": 3, "source": "MODEL", "type": "UNKNOWN_FUTURE_STEP"}),
    ]
    transcript.write_text("\n".join(lines) + "\n", encoding="utf-8")

    data = receipt_sources.agy_receipt(conversation_id=cid, brain_dir=str(tmp_path))
    assert data["source"] == "agy"
    assert data["conversation_id"] == cid
    assert data["model"] == "gemini-4-neon-high"
    assert data["duration_seconds"] == 360
    assert data["user_turns"] == 1
    assert data["model_calls"] == 2
    assert data["tool_calls"] == 6
    assert data["subagents"] == 2
    assert data["tokens"]["input_tokens"] == 20000
    assert data["tokens"]["output_tokens"] == 1500
    assert data["top_tools"][0][0] in ("invoke_subagent", "read_file")

    jobs = widgets.render_spec(data["spec"], width=576)
    assert len(jobs) == 1
    assert jobs[0].mode == "1"
    assert jobs[0].size[0] == 576


# ─────────────────────── 3. mcp_server.py ───────────────────────────────────
def test_mcp_initialize_ping_and_tools_list():
    srv = mcp_server.McpServer()

    # Initialize (2025-03-26)
    resp = srv.handle_message({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {"protocolVersion": "2025-03-26"},
    })
    assert resp["id"] == 1
    assert resp["result"]["protocolVersion"] == "2025-03-26"
    assert resp["result"]["serverInfo"] == {"name": "tearoff", "version": "0.2.0"}
    assert "tools" in resp["result"]["capabilities"]

    # Notification returns None
    assert srv.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None

    # Ping
    ping = srv.handle_message({"jsonrpc": "2.0", "id": 2, "method": "ping"})
    assert ping["result"] == {}

    # tools/list verifies all 6 tools and valid schemas
    listed = srv.handle_message({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    tools = listed["result"]["tools"]
    names = [t["name"] for t in tools]
    assert names == [
        "tearoff_status",
        "tearoff_widgets",
        "tearoff_facts",
        "tearoff_render_strip",
        "tearoff_quick",
        "tearoff_receipt",
    ]
    for tool in tools:
        schema = tool["inputSchema"]
        assert schema["type"] == "object"
        assert isinstance(schema["properties"], dict)
        for req in schema.get("required", []):
            assert req in schema["properties"]


def test_mcp_status_widgets_and_facts():
    srv = mcp_server.McpServer()

    # tearoff_status
    with mock.patch.object(briefing, "status", return_value="printer status: online, no error, paper ok"):
        st = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {"name": "tearoff_status", "arguments": {}},
        })
    assert st["result"]["isError"] is False
    st_json = json.loads(st["result"]["content"][0]["text"])
    assert "online" in st_json["status"]
    assert "width" in st_json
    assert "place" in st_json

    # tearoff_widgets (list by group)
    wg = srv.handle_message({
        "jsonrpc": "2.0",
        "id": 11,
        "method": "tools/call",
        "params": {"name": "tearoff_widgets", "arguments": {"group": "structure"}},
    })
    assert wg["result"]["isError"] is False
    wg_json = json.loads(wg["result"]["content"][0]["text"])
    assert wg_json["count"] > 0
    assert all(item["group"] == "structure" for item in wg_json["widgets"])

    # tearoff_widgets (single widget example)
    w_one = srv.handle_message({
        "jsonrpc": "2.0",
        "id": 12,
        "method": "tools/call",
        "params": {"name": "tearoff_widgets", "arguments": {"name": "callout"}},
    })
    assert w_one["result"]["isError"] is False
    one_json = json.loads(w_one["result"]["content"][0]["text"])
    assert one_json["example"]["type"] == "callout"

    # tearoff_facts (mocked Open-Meteo response)
    fake_wx = {
        "hourly": {
            "temperature_2m": [18.0] * 24,
            "precipitation_probability": [10] * 24,
            "weathercode": [1] * 24,
        },
        "daily": {
            "temperature_2m_max": [24.0],
            "temperature_2m_min": [12.0],
            "sunrise": ["2026-11-29T05:45"],
            "sunset": ["2026-11-29T19:50"],
            "uv_index_max": [8],
        },
    }
    with mock.patch.object(facts, "get", return_value=fake_wx):
        fc = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 13,
            "method": "tools/call",
            "params": {
                "name": "tearoff_facts",
                "arguments": {"date": "2026-11-29", "lat": -33.87, "lon": 151.21, "place": "SYDNEY"},
            },
        })
    assert fc["result"]["isError"] is False
    fc_json = json.loads(fc["result"]["content"][0]["text"])
    assert fc_json["weather"]["place"] == "SYDNEY"
    assert fc_json["weather"]["hi"] == 24


def test_mcp_render_strip_returns_valid_png_and_checks_print_safety():
    srv = mcp_server.McpServer()
    spec = {
        "date": "2026-11-29",
        "widgets": [
            {"type": "title", "text": "MCP PREVIEW", "sub": "test strip"},
            {"type": "callout", "label": "NOTE", "text": "Rendered via pure-stdlib MCP server."},
        ],
    }

    resp = srv.handle_message({
        "jsonrpc": "2.0",
        "id": 20,
        "method": "tools/call",
        "params": {"name": "tearoff_render_strip", "arguments": {"spec": spec, "width": 576}},
    })
    res = resp["result"]
    assert res["isError"] is False
    img_blocks = [b for b in res["content"] if b["type"] == "image"]
    txt_blocks = [b for b in res["content"] if b["type"] == "text"]
    assert len(img_blocks) == 1
    assert len(txt_blocks) == 1

    img = _decode_png_block(img_blocks[0])
    assert img.size[0] == 576
    assert img.size[1] > 100

    summary = json.loads(txt_blocks[0]["text"])
    assert summary["printed"] is False
    assert summary["lint"]["ok"] is True
    assert summary["pieces"][0]["width_px"] == 576

    # print=True fails loud when printer is unreachable
    with mock.patch.object(briefing, "status", return_value="PRINTER UNREACHABLE: no printer"):
        resp_fail = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 21,
            "method": "tools/call",
            "params": {"name": "tearoff_render_strip", "arguments": {"spec": spec, "print": True}},
        })
    assert resp_fail["result"]["isError"] is True
    assert "UNREACHABLE" in resp_fail["result"]["content"][-1]["text"]


def test_mcp_quick_todo_and_shop():
    srv = mcp_server.McpServer()

    # todo
    r_todo = srv.handle_message({
        "jsonrpc": "2.0",
        "id": 30,
        "method": "tools/call",
        "params": {
            "name": "tearoff_quick",
            "arguments": {
                "kind": "todo",
                "args": {"title": "Weekend Jobs", "items": ["Mow lawn", "Fix fence"], "blank": 2},
            },
        },
    })
    assert r_todo["result"]["isError"] is False
    img_todo = _decode_png_block(r_todo["result"]["content"][0])
    assert img_todo.size[0] == 576

    # shop
    r_shop = srv.handle_message({
        "jsonrpc": "2.0",
        "id": 31,
        "method": "tools/call",
        "params": {
            "name": "tearoff_quick",
            "arguments": {
                "kind": "shop",
                "args": {
                    "store": "Corner Market",
                    "items": ["Milk", "Bananas", "Sourdough", "Dishwasher tablets"],
                },
            },
        },
    })
    assert r_shop["result"]["isError"] is False
    img_shop = _decode_png_block(r_shop["result"]["content"][0])
    assert img_shop.size[0] == 576
    meta = json.loads(r_shop["result"]["content"][-1]["text"])
    assert meta["kind"] == "shop"
    assert meta["printed"] is False


def test_mcp_receipt_git_on_temp_repo(tmp_path):
    repo = _make_temp_git_repo(tmp_path)
    srv = mcp_server.McpServer()

    resp = srv.handle_message({
        "jsonrpc": "2.0",
        "id": 40,
        "method": "tools/call",
        "params": {
            "name": "tearoff_receipt",
            "arguments": {
                "source": "git",
                "repo_path": str(repo),
                "title": "Demo Commit Receipt",
                "did": ["Updated app.py", "Added utils.py"],
                "attention": ["Check test coverage"],
                "pr_url": "https://github.com/example/demo-project/pull/7",
                "print": False,
            },
        },
    })
    res = resp["result"]
    assert res["isError"] is False
    img = _decode_png_block(res["content"][0])
    assert img.size[0] == 576

    summary = json.loads(res["content"][-1]["text"])
    assert summary["printed"] is False
    assert summary["receipt"]["repo"] == "demo-project"
    assert summary["receipt"]["files_changed"] == 2


def test_mcp_stdio_loop_clean_framing():
    srv = mcp_server.McpServer()
    requests = [
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
    ]
    inp = io.StringIO("\n".join(requests) + "\n")
    out = io.StringIO()
    srv.serve_stdio(stdin=inp, stdout=out)

    lines = [ln for ln in out.getvalue().splitlines() if ln.strip()]
    assert len(lines) == 2  # notification emits nothing
    r1 = json.loads(lines[0])
    r2 = json.loads(lines[1])
    assert r1["id"] == 1 and r1["result"]["protocolVersion"] == "2024-11-05"
    assert r2["id"] == 2 and r2["result"] == {}


# ─────────────────────── 4. Antigravity plugin manifests ────────────────────
def test_antigravity_plugin_and_mcp_manifests():
    plugin_path = REPO / "plugin.json"
    mcp_path = REPO / "mcp_config.json"

    plugin = json.loads(plugin_path.read_text(encoding="utf-8"))
    assert plugin["name"] == "tearoff"
    assert isinstance(plugin["author"], str) and plugin["author"]
    assert plugin["homepage"].startswith("https://")
    assert plugin["repository"].startswith("https://")

    mcp_cfg = json.loads(mcp_path.read_text(encoding="utf-8"))
    assert "mcpServers" in mcp_cfg
    server_cfg = mcp_cfg["mcpServers"]["tearoff"]
    assert server_cfg["command"] == "python3"
    assert server_cfg["args"] == ["skills/tearoff/scripts/mcp_server.py"]
    assert (REPO / server_cfg["args"][0]).is_file()
