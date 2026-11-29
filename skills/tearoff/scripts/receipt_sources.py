#!/usr/bin/env python3
"""Universal receipt data extractors for tearoff.

Read-only extractors returning structured dicts AND ready-to-render tearoff
widget specs for:
  - Git commits / diffs (`git_receipt`, `build_git_receipt_spec`)
  - OpenAI Codex CLI sessions (`codex_receipt`, `build_codex_receipt_spec`)
  - Google Antigravity (`agy`) transcripts (`agy_receipt`, `build_agy_receipt_spec`)
  - Generic agent receipts (`build_agent_receipt_spec`)
"""
import datetime as dt
import glob
import json
import os
import subprocess

EMPTY_TREE_SHA = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def short_count(n):
    """Format large integers compactly (e.g. 12500 -> '12.5k', 1500000 -> '1.50M')."""
    n = int(n or 0)
    if n >= 1_000_000:
        return f"{n / 1e6:.2f}M"
    if n >= 1_000:
        return f"{n / 1e3:.1f}k"
    return str(n)


def fmt_duration(secs):
    """Format elapsed seconds as a concise human-readable duration."""
    secs = max(0, int(round(secs or 0)))
    if secs >= 3600:
        return f"{secs // 3600} h {(secs % 3600) // 60:02d} min"
    if secs >= 60:
        return f"{secs // 60} min"
    return f"{secs} s"


def _fmt_when(ts=None):
    if ts is None:
        local = dt.datetime.now(dt.timezone.utc).astimezone()
    elif ts.tzinfo is not None:
        local = ts.astimezone()
    else:
        local = ts
    return local.strftime("%a %-d %b %Y  %-I:%M %p").replace("AM", "am").replace("PM", "pm")


def _parse_ts(value):
    """Parse an ISO-8601 timestamp string or epoch int/float into aware datetime."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        # Handle milliseconds vs seconds
        secs = value / 1000.0 if value > 1e12 else float(value)
        try:
            return dt.datetime.fromtimestamp(secs, tz=dt.timezone.utc)
        except (OSError, OverflowError, ValueError):
            return None
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        try:
            parsed = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=dt.timezone.utc)
            return parsed
        except ValueError:
            return None
    return None


def _short_path(path, limit=26):
    if len(path) <= limit:
        return path
    return "..." + path[-(limit - 3):]


# ────────────────────────── shared agent spec builder ──────────────────────
def build_agent_receipt_spec(store, title, when, lines, total, footer,
                             did=None, attention=None, top_tools=None):
    """Build a standard tearoff spec dict for an agent or work receipt."""
    if isinstance(total, (list, tuple)) and len(total) >= 2:
        total_pair = [str(total[0]), str(total[1])]
    else:
        total_pair = ["TOTAL", str(total)]

    header = [title]
    if when:
        header.append(when)

    widgets = [{
        "type": "receipt",
        "store": store,
        "header": header,
        "lines": [[str(k), str(v)] for k, v in lines],
        "total": total_pair,
        "footer": footer,
    }]

    if did:
        widgets.append({"type": "heading", "text": "WHAT GOT DONE"})
        widgets.append({
            "type": "checklist",
            "items": list(did),
            "style": "circle",
            "size": 22,
        })

    if attention:
        for note in attention:
            widgets.append({
                "type": "callout",
                "label": "NEEDS YOU",
                "text": str(note),
                "size": 23,
            })

    if top_tools:
        top = list(top_tools)[:5]
        if top:
            widgets.append({
                "type": "text",
                "font": "mono",
                "size": 15,
                "align": "center",
                "text": "  ".join(f"{str(k).split('__')[-1]}:{v}" for k, v in top),
            })

    return {
        "date": dt.date.today().isoformat(),
        "widgets": widgets,
    }


# ─────────────────────────────── git receipt ───────────────────────────────
def _run_git(repo, args):
    return subprocess.run(
        ["git", "-C", str(repo)] + list(args),
        capture_output=True,
        text=True,
        shell=False,
        timeout=15,
    )


def build_git_receipt_spec(data, title=None, did=None, attention=None):
    """Build a tearoff widget spec dict from git_receipt() output."""
    repo = data.get("repo", "repo")
    branch = data.get("branch", "HEAD")
    commits = data.get("commits") or []
    commit_label = data.get("commit") or (commits[0]["short_hash"] if commits else "HEAD")
    subject = data.get("subject") or (commits[0]["subject"] if commits else "")
    author = data.get("author") or (commits[0]["author"] if commits else "")
    date_iso = data.get("date") or (commits[0]["date"] if commits else "")
    parsed_date = _parse_ts(date_iso)
    when = _fmt_when(parsed_date) if parsed_date else date_iso

    header_title = title or subject or f"{repo} ({commit_label})"
    header_sub = f"{branch}  ·  {when}" if when else branch

    lines = [
        ["Repo", repo],
        ["Branch", branch],
    ]
    if len(commits) > 1:
        lines.append(["Commits", f"{len(commits)} ({commits[-1]['short_hash']}..{commits[0]['short_hash']})"])
    else:
        lines.append(["Commit", commit_label])
    if author:
        lines.append(["Author", author])

    lines += [
        ["---", ""],
        ["Files changed", str(data.get("files_changed", 0))],
        ["Additions", f"+{data.get('additions', 0)}"],
        ["Deletions", f"-{data.get('deletions', 0)}"],
    ]

    top_files = data.get("top_files") or []
    if top_files:
        lines.append(["---", ""])
        for path, adds, dels in top_files[:8]:
            lines.append([_short_path(path, 26), f"+{adds}/-{dels}"])

    if len(commits) > 1:
        footer = " | ".join(c["subject"] for c in commits[:3])
    else:
        footer = subject or f"Git receipt for {repo}."

    spec = build_agent_receipt_spec(
        store=f"GIT · {repo.upper()}",
        title=header_title,
        when=header_sub,
        lines=lines,
        total=["DIFF", f"+{data.get('additions', 0)} / -{data.get('deletions', 0)}"],
        footer=footer,
        did=did,
        attention=attention,
    )

    pr_url = data.get("pr_url")
    if pr_url:
        spec["widgets"].append({
            "type": "qr",
            "data": pr_url,
            "caption": "PR / Commit Link",
            "size": 240,
        })

    return spec


def git_receipt(repo=".", rev="HEAD", count=1, pr_url=None):
    """Inspect a git repo (read-only) and return structured commit/diff stats + widget spec."""
    repo_path = os.path.abspath(os.path.expanduser(str(repo)))
    if not os.path.isdir(repo_path):
        raise ValueError(f"Repository path does not exist: {repo_path}")

    top = _run_git(repo_path, ["rev-parse", "--show-toplevel"])
    if top.returncode != 0:
        err = (top.stderr or top.stdout or "not a git repository").strip()
        raise ValueError(f"Not a git repository ({repo_path}): {err}")
    repo_root = top.stdout.strip()
    repo_name = os.path.basename(repo_root)

    count = max(1, int(count))

    branch_res = _run_git(repo_root, ["rev-parse", "--abbrev-ref", "HEAD"])
    branch = branch_res.stdout.strip() if branch_res.returncode == 0 else "HEAD"

    log_res = _run_git(
        repo_root,
        ["log", "-n", str(count), "--format=%H%x1f%h%x1f%an%x1f%aI%x1f%s", str(rev)],
    )
    if log_res.returncode != 0 or not log_res.stdout.strip():
        err = (log_res.stderr or "no commits found").strip()
        raise ValueError(f"Could not read git log for {rev!r} in {repo_root}: {err}")

    commits = []
    for raw_line in log_res.stdout.splitlines():
        parts = raw_line.split("\x1f")
        if len(parts) < 5:
            continue
        commits.append({
            "hash": parts[0],
            "short_hash": parts[1],
            "author": parts[2],
            "date": parts[3],
            "subject": parts[4],
        })

    # Compute diff --numstat cleanly even on a 1-commit root repo
    if count == 1:
        numstat_res = _run_git(
            repo_root,
            ["show", "--numstat", "--first-parent", "--format=", str(rev)],
        )
    else:
        base_check = _run_git(repo_root, ["rev-parse", "--verify", f"{rev}~{count}"])
        base_ref = f"{rev}~{count}" if base_check.returncode == 0 else EMPTY_TREE_SHA
        numstat_res = _run_git(repo_root, ["diff", "--numstat", base_ref, str(rev)])

    file_stats = []
    total_adds = 0
    total_dels = 0
    if numstat_res.returncode == 0:
        for line in numstat_res.stdout.splitlines():
            line = line.strip()
            if not line or "\t" not in line:
                continue
            parts = line.split("\t", 2)
            if len(parts) < 3:
                continue
            a_str, d_str, path = parts
            adds = int(a_str) if a_str.isdigit() else 0
            dels = int(d_str) if d_str.isdigit() else 0
            total_adds += adds
            total_dels += dels
            file_stats.append((path, adds, dels))

    file_stats.sort(key=lambda item: (-(item[1] + item[2]), item[0]))
    top_files = file_stats[:8]

    head = commits[0]
    data = {
        "source": "git",
        "repo": repo_name,
        "repo_path": repo_root,
        "branch": branch,
        "rev": str(rev),
        "commit": head["short_hash"],
        "commit_hash": head["hash"],
        "subject": head["subject"],
        "author": head["author"],
        "date": head["date"],
        "commits": commits,
        "files_changed": len(file_stats),
        "additions": total_adds,
        "deletions": total_dels,
        "top_files": top_files,
        "pr_url": pr_url,
    }
    spec = build_git_receipt_spec(data)
    data["spec"] = spec
    data["widgets"] = spec["widgets"]
    return data


# ────────────────────────────── codex receipt ──────────────────────────────
def _find_codex_session(session_id=None, codex_home=None):
    if session_id and os.path.isfile(os.path.expanduser(str(session_id))):
        return os.path.expanduser(str(session_id))

    home = os.path.expanduser(
        codex_home or os.environ.get("CODEX_HOME", "~/.codex")
    )
    sessions_dir = os.path.join(home, "sessions")
    search_root = sessions_dir if os.path.isdir(sessions_dir) else home

    files = glob.glob(os.path.join(search_root, "**", "*.jsonl"), recursive=True)
    if not files:
        raise FileNotFoundError(f"No Codex session files found under {search_root}")

    if session_id:
        sid = str(session_id)
        matches = [f for f in files if sid in os.path.basename(f)]
        if matches:
            return max(matches, key=os.path.getmtime)
        # Fall back to scanning first line (session_meta) for session_id match
        for f in sorted(files, key=os.path.getmtime, reverse=True):
            try:
                with open(f, encoding="utf-8", errors="replace") as fh:
                    first = fh.readline()
                o = json.loads(first)
                payload = o.get("payload") if isinstance(o.get("payload"), dict) else {}
                if sid in (o.get("session_id"), payload.get("id"), payload.get("session_id")):
                    return f
            except (OSError, ValueError):
                continue
        raise FileNotFoundError(f"No Codex session matching {session_id!r} under {search_root}")

    return max(files, key=os.path.getmtime)


def build_codex_receipt_spec(data, title=None, did=None, attention=None):
    """Build a tearoff widget spec dict from codex_receipt() output."""
    tok = data.get("tokens") or {}
    lines = [
        ["Wall-clock time", data.get("duration", "0 s")],
        ["Model", str(data.get("model") or "codex")[:24]],
        ["User prompts", str(data.get("prompts", 0))],
        ["Tool calls", str(data.get("tool_calls", 0))],
        ["---", ""],
        ["Input tokens", short_count(tok.get("input_tokens", 0))],
        ["Cached input", short_count(tok.get("cached_input_tokens", 0))],
        ["Output tokens", short_count(tok.get("output_tokens", 0))],
    ]
    if tok.get("reasoning_output_tokens"):
        lines.append(["Reasoning", short_count(tok["reasoning_output_tokens"])])

    total_tok = tok.get("total_tokens") or (
        (tok.get("input_tokens") or 0) + (tok.get("output_tokens") or 0)
    )
    return build_agent_receipt_spec(
        store="CODEX CLI",
        title=title or "Codex session",
        when=data.get("when", ""),
        lines=lines,
        total=["TOKENS", short_count(total_tok)],
        footer=f"Session {str(data.get('session_id', ''))[:16]} · read-only rollout log.",
        did=did,
        attention=attention,
        top_tools=data.get("top_tools"),
    )


def codex_receipt(session_id=None, codex_home=None):
    """Parse a Codex CLI JSONL session log (read-only) and return stats + widget spec."""
    path = _find_codex_session(session_id=session_id, codex_home=codex_home)

    first_ts = None
    last_ts = None
    found_sid = None
    model = None
    prompts_explicit = 0
    prompts_msg = 0
    tools = {}

    # Cumulative token snapshot vs summed incremental usage
    cum_tokens = None
    sum_tokens = {
        "input_tokens": 0,
        "cached_input_tokens": 0,
        "output_tokens": 0,
        "reasoning_output_tokens": 0,
    }
    saw_inc = False

    def _extract_tok(d):
        if not isinstance(d, dict):
            return None
        keys = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens")
        if not any(k in d for k in keys):
            return None
        return {k: int(d.get(k) or 0) for k in keys}

    with open(path, encoding="utf-8", errors="replace") as fh:
        for raw_line in fh:
            raw_line = raw_line.strip()
            if not raw_line:
                continue
            try:
                o = json.loads(raw_line)
            except ValueError:
                continue
            if not isinstance(o, dict):
                continue

            ts = _parse_ts(o.get("timestamp") or o.get("created_at"))
            if ts is not None:
                if first_ts is None or ts < first_ts:
                    first_ts = ts
                if last_ts is None or ts > last_ts:
                    last_ts = ts

            etype = o.get("type")
            payload = o.get("payload") if isinstance(o.get("payload"), dict) else {}
            ptype = payload.get("type")

            # Session ID & model discovery
            if etype == "session_meta":
                found_sid = found_sid or payload.get("session_id") or payload.get("id")
                if payload.get("model"):
                    model = payload["model"]
            elif etype == "turn_context":
                if payload.get("model"):
                    model = payload["model"]
            if not model and isinstance(o.get("model"), str):
                model = o["model"]

            # User prompts
            if etype == "event_msg" and ptype == "user_message":
                prompts_explicit += 1
            elif etype == "response_item" and ptype == "message" and payload.get("role") == "user":
                prompts_msg += 1
            elif etype == "user" or o.get("role") == "user":
                prompts_msg += 1

            # Tool calls
            if etype == "response_item" and ptype in ("function_call", "custom_tool_call", "tool_call"):
                tname = str(payload.get("name") or "tool")
                tools[tname] = tools.get(tname, 0) + 1
            elif etype in ("function_call", "custom_tool_call", "tool_call"):
                tname = str(o.get("name") or payload.get("name") or "tool")
                tools[tname] = tools.get(tname, 0) + 1

            # Token usage: prefer cumulative snapshots (total_token_usage / thread_token_usage)
            if etype == "event_msg" and ptype == "token_count":
                info = payload.get("info") if isinstance(payload.get("info"), dict) else {}
                tot = _extract_tok(info.get("total_token_usage"))
                if tot:
                    cum_tokens = tot
                else:
                    inc = _extract_tok(info.get("last_token_usage")) or _extract_tok(info)
                    if inc:
                        saw_inc = True
                        for k in sum_tokens:
                            sum_tokens[k] += inc[k]
            elif etype == "token_usage_record":
                tot = _extract_tok(payload.get("thread_token_usage"))
                if tot:
                    cum_tokens = tot
                else:
                    inc = _extract_tok(payload.get("usage"))
                    if inc:
                        saw_inc = True
                        for k in sum_tokens:
                            sum_tokens[k] += inc[k]
            else:
                direct = _extract_tok(o.get("usage")) or _extract_tok(payload.get("usage")) or _extract_tok(payload)
                if direct:
                    saw_inc = True
                    for k in sum_tokens:
                        sum_tokens[k] += direct[k]

    tokens = cum_tokens if cum_tokens is not None else (sum_tokens if saw_inc else sum_tokens)
    tokens = dict(tokens)
    tokens["total_tokens"] = tokens["input_tokens"] + tokens["output_tokens"]

    prompts = prompts_explicit if prompts_explicit > 0 else prompts_msg
    secs = (last_ts - first_ts).total_seconds() if first_ts and last_ts else 0.0
    top_tools = sorted(tools.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
    sid_out = found_sid or os.path.splitext(os.path.basename(path))[0]
    when = _fmt_when(last_ts or first_ts)

    data = {
        "source": "codex",
        "session_id": sid_out,
        "path": path,
        "model": model or "codex",
        "duration_seconds": round(secs),
        "duration": fmt_duration(secs),
        "prompts": prompts,
        "tool_calls": sum(tools.values()),
        "tools": tools,
        "top_tools": top_tools,
        "tokens": tokens,
        "when": when,
    }
    spec = build_codex_receipt_spec(data)
    data["spec"] = spec
    data["widgets"] = spec["widgets"]
    return data


# ─────────────────────────── antigravity receipt ───────────────────────────
def _find_agy_transcript(conversation_id=None, brain_dir=None):
    if conversation_id and os.path.isfile(os.path.expanduser(str(conversation_id))):
        return os.path.expanduser(str(conversation_id)), os.path.basename(
            os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(str(conversation_id)))))
        )

    root = os.path.expanduser(
        brain_dir or os.environ.get("AGY_BRAIN_DIR", "~/.gemini/antigravity-cli/brain")
    )
    if conversation_id:
        cid = str(conversation_id)
        exact = os.path.join(root, cid, ".system_generated", "logs", "transcript.jsonl")
        if os.path.isfile(exact):
            return exact, cid
        # Allow prefix match on conversation ID
        hits = glob.glob(
            os.path.join(root, f"{cid}*", ".system_generated", "logs", "transcript.jsonl")
        )
        if hits:
            best = max(hits, key=os.path.getmtime)
            cid_found = os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(best))))
            return best, cid_found
        raise FileNotFoundError(f"No Antigravity transcript found for conversation {cid!r} under {root}")

    files = glob.glob(os.path.join(root, "*", ".system_generated", "logs", "transcript.jsonl"))
    if not files:
        raise FileNotFoundError(f"No Antigravity transcripts found under {root}")
    best = max(files, key=os.path.getmtime)
    cid_found = os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(best))))
    return best, cid_found


def build_agy_receipt_spec(data, title=None, did=None, attention=None):
    """Build a tearoff widget spec dict from agy_receipt() output."""
    tok = data.get("tokens") or {}
    lines = [
        ["Wall-clock time", data.get("duration", "0 s")],
        ["Model", str(data.get("model") or "antigravity")[:24]],
        ["User turns", str(data.get("user_turns", 0))],
        ["Planner calls", str(data.get("model_calls", 0))],
        ["Tool calls", str(data.get("tool_calls", 0))],
    ]
    if data.get("subagents"):
        lines.append(["Subagents", str(data["subagents"])])

    total_tok = tok.get("total_tokens", 0)
    if total_tok > 0:
        lines += [
            ["---", ""],
            ["Input tokens", short_count(tok.get("input_tokens", 0))],
            ["Cache reads", short_count(tok.get("cache_read_tokens", 0))],
            ["Output tokens", short_count(tok.get("output_tokens", 0))],
        ]

    total_pair = (
        ["TOKENS", short_count(total_tok)]
        if total_tok > 0
        else ["TOOL CALLS", str(data.get("tool_calls", 0))]
    )

    cid = str(data.get("conversation_id") or "")
    return build_agent_receipt_spec(
        store="ANTIGRAVITY",
        title=title or "Antigravity session",
        when=data.get("when", ""),
        lines=lines,
        total=total_pair,
        footer=f"Conversation {cid[:12]} · Google Antigravity transcript.",
        did=did,
        attention=attention,
        top_tools=data.get("top_tools"),
    )


def agy_receipt(conversation_id=None, brain_dir=None):
    """Parse an Antigravity transcript.jsonl (read-only) and return stats + widget spec."""
    path, cid = _find_agy_transcript(conversation_id=conversation_id, brain_dir=brain_dir)

    first_ts = None
    last_ts = None
    user_turns = 0
    model_calls = 0
    subagents = 0
    model = None
    tools = {}
    tokens = {
        "input_tokens": 0,
        "cache_read_tokens": 0,
        "output_tokens": 0,
    }

    with open(path, encoding="utf-8", errors="replace") as fh:
        for raw_line in fh:
            raw_line = raw_line.strip()
            if not raw_line:
                continue
            try:
                o = json.loads(raw_line)
            except ValueError:
                continue
            if not isinstance(o, dict):
                continue

            ts = _parse_ts(o.get("created_at") or o.get("timestamp"))
            if ts is not None:
                if first_ts is None or ts < first_ts:
                    first_ts = ts
                if last_ts is None or ts > last_ts:
                    last_ts = ts

            source = str(o.get("source") or "").upper()
            etype = str(o.get("type") or "").upper()

            if source in ("USER", "USER_EXPLICIT") or etype in ("USER_INPUT", "USER_MESSAGE") or o.get("role") == "user":
                user_turns += 1

            if o.get("model"):
                model = str(o["model"])

            if etype == "PLANNER_RESPONSE" or any(k in o for k in ("input_tokens", "output_tokens")):
                model_calls += 1
                tokens["input_tokens"] += int(o.get("input_tokens") or 0)
                tokens["cache_read_tokens"] += int(o.get("cache_read_tokens") or 0)
                tokens["output_tokens"] += int(o.get("output_tokens") or 0)

            tcalls = o.get("tool_calls")
            if isinstance(tcalls, list):
                for tc in tcalls:
                    if isinstance(tc, dict):
                        tname = str(tc.get("name") or tc.get("tool_name") or "tool")
                        args = tc.get("arguments") or tc.get("args") or {}
                    elif isinstance(tc, str):
                        tname = tc
                        args = {}
                    else:
                        continue
                    tools[tname] = tools.get(tname, 0) + 1
                    if tname == "invoke_subagent":
                        subagents += 1
                    elif tname == "swarm" and isinstance(args, dict) and args.get("action") == "add":
                        subagents += 1
            elif etype in ("TOOL_CALL", "TOOL_USE"):
                tname = str(o.get("name") or o.get("tool_name") or "tool")
                tools[tname] = tools.get(tname, 0) + 1
                if tname == "invoke_subagent":
                    subagents += 1
            elif etype == "SUBAGENT_SPAWN":
                subagents += 1

    tokens["total_tokens"] = tokens["input_tokens"] + tokens["output_tokens"]
    secs = (last_ts - first_ts).total_seconds() if first_ts and last_ts else 0.0
    top_tools = sorted(tools.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
    when = _fmt_when(last_ts or first_ts)

    data = {
        "source": "agy",
        "conversation_id": cid,
        "path": path,
        "model": model or "antigravity",
        "duration_seconds": round(secs),
        "duration": fmt_duration(secs),
        "user_turns": user_turns,
        "model_calls": model_calls,
        "tool_calls": sum(tools.values()),
        "subagents": subagents,
        "tools": tools,
        "top_tools": top_tools,
        "tokens": tokens,
        "when": when,
    }
    spec = build_agy_receipt_spec(data)
    data["spec"] = spec
    data["widgets"] = spec["widgets"]
    return data
