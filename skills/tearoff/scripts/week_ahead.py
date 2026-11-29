#!/usr/bin/env python3
"""Start a week-ahead strip: classes from the live timetable plus the forecast.

  week_ahead.py --start 2026-03-16 --out ~/tearoff-prints/2026-03-16-week.json

Writes a widget spec with the school week filled in. Then YOU add what the
timetable feed cannot know (duties, meetings, personal events, a real fun fact),
replace every REPLACE ME, and render it with widgets.py.

--schedule-file FILE reads timetable entries from a JSON file, or "schedule_cmd"
in ~/.config/tearoff/config.json names a command (parsed with shlex.split, run
without a shell) that prints a JSON list of {"start": "2026-03-16T08:35:00",
"class_code": "...", "location": "..."}. With no timetable it still builds the
week from the forecast.
"""
import argparse
import datetime as dt
import json
import os
import shlex
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from briefing import CONFIG, check_output_path  # noqa: E402


def run_schedule_cmd(cmd):
    """Run a configured timetable command without a shell and parse its JSON."""
    if isinstance(cmd, str):
        argv = shlex.split(cmd)
    elif isinstance(cmd, list):
        argv = [str(part) for part in cmd]
    else:
        raise ValueError("schedule_cmd must be a string or list of arguments")
    if not argv:
        return []
    argv = [os.path.expanduser(arg) if arg == "~" or arg.startswith("~/") else arg
            for arg in argv]
    out = subprocess.run(argv, shell=False, check=True, capture_output=True,
                         text=True, timeout=60).stdout
    return json.loads(out)


def load_lessons(schedule_file=None, schedule_cmd=None):
    if schedule_file:
        with open(os.path.expanduser(schedule_file), encoding="utf-8") as fh:
            return json.load(fh)
    if schedule_cmd:
        return run_schedule_cmd(schedule_cmd)
    return []


def build_spec(start, num_days, title, lessons, wx):
    days, total = [], 0
    for i in range(num_days):
        day = start + dt.timedelta(days=i)
        rows = sorted((l["start"][11:16], l["class_code"], l.get("location", ""))
                      for l in lessons if l["start"][:10] == day.isoformat())
        total += len(rows)
        entry = {"date": day.isoformat(), "entries": [list(r) for r in rows], "note": ""}
        if day.isoformat() in wx:
            entry["sky"] = [wx[day.isoformat()]["kind"], wx[day.isoformat()]["hi"]]
        days.append(entry)

    wx_days = [wx[d["date"]] for d in days if d["date"] in wx]
    warmest = max((d["hi"] for d in wx_days), default="–",
                  key=lambda v: int(v.rstrip("°")))
    end = start + dt.timedelta(days=num_days - 1)
    spec = {"date": start.isoformat(), "widgets": [
        {"type": "title", "text": title,
         "sub": f"{start.strftime('%a %-d %b')} to {end.strftime('%a %-d %b %Y')}"},
        {"type": "text", "font": "serif", "size": 23,
         "text": "REPLACE ME: one or two sentences on the shape of the week."},
        {"type": "week_plan", "days": days},
        {"type": "stats", "items": [[str(total), "lessons"],
                                    [str(sum(1 for d in days if d["entries"])), "teaching days"],
                                    [warmest, "warmest day"]]},
        {"type": "checklist", "groups": [["THIS WEEK", []]], "blank": 4},
        {"type": "fact", "head": "ONE TRUE THING",
         "text": "REPLACE ME: a true, checkable fact tied to something in this week."},
        {"type": "signoff", "text": "Have a good week.", "stamp": "PRINTED BY AN AGENT"},
    ]}
    return spec, total


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter,
                                 allow_abbrev=False)
    ap.add_argument("--start", required=True, help="Monday of the week, YYYY-MM-DD")
    ap.add_argument("--days", type=int, default=5)
    ap.add_argument("--out", required=True)
    ap.add_argument("--schedule-file", help="JSON file with timetable entries")
    ap.add_argument("--title", default="THE WEEK AHEAD")
    a = ap.parse_args(argv)
    start = dt.date.fromisoformat(a.start)
    check_output_path(a.out)

    lessons = []
    try:
        lessons = load_lessons(schedule_file=a.schedule_file,
                               schedule_cmd=CONFIG.get("schedule_cmd"))
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        print(f"note: timetable not available ({exc}); building without classes",
              file=sys.stderr)

    wx = {}
    try:
        out = subprocess.run([sys.executable, os.path.join(HERE, "facts.py"), "--week", a.start],
                             check=True, capture_output=True, text=True, timeout=120).stdout
        wx = {d["date"]: d for d in json.loads(out)["week"][:a.days]}
    except (subprocess.SubprocessError, ValueError):
        print("note: forecast not available; building without weather", file=sys.stderr)

    spec, total = build_spec(start, a.days, a.title, lessons, wx)
    out_path = os.path.expanduser(a.out)
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(spec, fh, indent=2, ensure_ascii=False)
    print(f"wrote {a.out}: {total} lessons over {a.days} days"
          f"{'' if wx else ' (no forecast)'}. Now edit it: add duties, meetings and "
          "personal events, and replace both REPLACE ME lines.")


if __name__ == "__main__":
    main()
