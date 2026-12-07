"""RSI inbox delivery, run by the trusted wrapper (run-watch.sh) after the agent exits.

The sandboxed agent cannot write outside the repo (dontAsk denies it;
--add-dir was tried 2026-07-28 and the Write was still denied), and a
model-written copy would duplicate authorship anyway. The proposal file on
disk is the single source of truth: every proposal file touched by this run
with severity medium/high, whose topic was marked in this run, gets a
mechanical frontmatter rewrite into the RSI
proposals inbox, where the SessionStart hook surfaces it. Idempotent:
existing inbox files are never overwritten.

    python3 -m watch.deliver <repo> <inbox> <run-start-epoch>
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

from watch.topics import TEMPLATE_NAME, parse_topic


def deliver(repo: Path, inbox: Path, start: float) -> int:
    # A missing inbox is a broken install, not an optional feature. Until
    # 2026-12 this branch said "skipping delivery" and returned 0: the inbox
    # moved out of ~/.claude on 2026-10-29 and every medium/high finding
    # after that was dropped with the unit green (67 skips in run.log).
    if not inbox.is_dir():
        print(f"run-watch: RSI inbox {inbox} missing — cannot deliver")
        return 1
    # Completion record: a topic was finished in THIS run iff its topic file
    # was modified since the run started. `watch.cli mark` is the only writer
    # the agent can reach (its Edit rule covers ./proposals/*.md only), so the
    # mtime records the mark itself. Cadence ("still due") is no substitute:
    # a topic marked before midnight can be due again at delivery, and a
    # name outside the due set proves nothing about this run. A medium/high
    # proposal whose topic was not marked in this run is not delivered (the
    # run died before marking it, or the name matches no finished topic); it
    # counts as undelivered, so the loss is loud, never silent.
    marked = {
        parse_topic(t).name
        for t in sorted((repo / "topics").glob("*.md"))
        if t.name != TEMPLATE_NAME and t.stat().st_mtime >= start
    }
    # A medium/high finding that is researched and written but never
    # reaches the inbox is exactly the silent-drop this project exists to
    # kill. So: any medium/high proposal from THIS run that fails to
    # deliver (malformed frontmatter, non-kebab topic, unreadable bytes)
    # makes this return nonzero → unit fails → OnFailure notifies.
    undelivered = []
    for p in sorted((repo / "proposals").glob("*.md")):
        try:
            if p.stat().st_mtime < start:
                continue
            text = p.read_text(encoding="utf-8", errors="strict")
        except (OSError, UnicodeDecodeError) as e:
            print(f"run-watch: UNREADABLE {p.name} — {type(e).__name__}")
            undelivered.append(p.name)
            continue
        m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
        if not m:
            continue  # no frontmatter → not a proposal we emit; ignore
        fm, body = m.groups()

        def field(name):
            f = re.search(rf"^{name}:\s*(\S+)\s*$", fm, re.M)
            return f.group(1) if f else None

        sev, topic, date = field("severity"), field("topic"), field("date")
        if sev not in ("medium", "high"):
            continue  # none/low stay repo-only by design
        # SECURITY: topic/date come from model-authored frontmatter whose
        # inputs include untrusted research reports. Without strict shape
        # gates, `topic: ../../skills/evil` would make THIS trusted wrapper
        # write attacker-influenced markdown into the user's agent config
        # (path traversal out of the inbox). Allow only kebab-case topics
        # and ISO dates, then assert the resolved parent is exactly inbox.
        if not topic or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", topic):
            print(f"run-watch: UNDELIVERED {p.name} — bad topic {topic!r}")
            undelivered.append(p.name)
            continue
        if not date or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", date):
            print(f"run-watch: UNDELIVERED {p.name} — bad date {date!r}")
            undelivered.append(p.name)
            continue
        if topic not in marked:
            print(f"run-watch: UNDELIVERED {p.name} — topic {topic} not marked in this run")
            undelivered.append(p.name)
            continue
        dst = inbox / f"{date}-sota-watch-{topic}.md"
        if dst.resolve().parent != inbox.resolve():
            print(f"run-watch: UNDELIVERED {p.name} — path escapes inbox")
            undelivered.append(p.name)
            continue
        if dst.exists():
            continue  # idempotent: already delivered on a prior run
        dst.write_text(
            f"---\nstatus: pending\ncategory: automation\ndate: {date}\nsource: sota-watch\n---\n{body}"
        )
        print(f"run-watch: delivered {dst.name} to RSI inbox (severity={sev})")
    if undelivered:
        print(f"run-watch: {len(undelivered)} medium/high proposal(s) NOT delivered: {undelivered}")
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 3:
        print("usage: python3 -m watch.deliver <repo> <inbox> <run-start-epoch>", file=sys.stderr)
        return 2
    return deliver(Path(args[0]), Path(args[1]), float(args[2]))


if __name__ == "__main__":
    sys.exit(main())
