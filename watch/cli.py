"""The runner agent's only executable surface: `python3 -m watch.cli <cmd>`.

run-watch.sh allowlists these exact invocations (not a `uv run*` prefix),
so the agent, whose input includes untrusted research reports, cannot run
arbitrary Python. Topic paths are validated here: only an existing
`topics/<name>.md` file directly inside ./topics (not template.md, not a
symlink out of the directory) is read or written.

    due              JSON list of due topics: [{path, name, depth, proposal}, ...]
    prompt <path>    rendered research prompt for one topic
    mark <path>      deliver the topic's medium/high proposal to the RSI
                     inbox, then set its last_run to the run date

The run date is SOTA_WATCH_RUN_DATE (set by run-watch.sh at run start, so a
run crossing midnight keeps one date), else today.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date
from pathlib import Path

from watch.deliver import DeliveryError, deliver_one
from watch.prompt import research_prompt
from watch.topics import TEMPLATE_NAME, due_topics, mark_run, parse_topic

TOPICS = Path("topics")


def _run_date() -> date:
    raw = os.environ.get("SOTA_WATCH_RUN_DATE")
    return date.fromisoformat(raw) if raw else date.today()


def _proposal(name: str, run_date: date) -> Path:
    return Path("proposals") / f"{run_date.isoformat()}-{name}.md"


def _topic_path(raw: str) -> Path:
    p = Path(raw)
    if p.is_absolute() or p.parent != TOPICS or p.suffix != ".md" or p.name == TEMPLATE_NAME:
        raise SystemExit(f"watch.cli: refusing topic path {raw!r} (must be topics/<name>.md)")
    topics_dir = TOPICS.resolve()
    resolved = p.resolve()
    if resolved.parent != topics_dir or not resolved.is_file():
        raise SystemExit(f"watch.cli: refusing topic path {raw!r} (missing or escapes topics/)")
    return p


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m watch.cli")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("due")
    sub.add_parser("prompt").add_argument("topic")
    sub.add_parser("mark").add_argument("topic")
    args = ap.parse_args(argv)

    run_date = _run_date()
    if args.cmd == "due":
        ts = due_topics(TOPICS, run_date)
        print(json.dumps([{"path": str(t.path), "name": t.name, "depth": t.depth,
                           "proposal": str(_proposal(t.name, run_date))} for t in ts]))
    elif args.cmd == "prompt":
        print(research_prompt(_topic_path(args.topic), Path(".")))
    elif args.cmd == "mark":
        path = _topic_path(args.topic)
        name = parse_topic(path).name
        inbox = os.environ.get("SOTA_WATCH_RSI_INBOX")
        try:  # deliver first: the topic is marked only once its finding is in the inbox
            deliver_one(_proposal(name, run_date), Path(inbox) if inbox else None, name, run_date)
        except DeliveryError as e:
            raise SystemExit(f"watch.cli: not marking {path}: {e}") from None
        mark_run(path, run_date)
    return 0


if __name__ == "__main__":
    sys.exit(main())
