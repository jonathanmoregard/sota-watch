"""RSI inbox delivery of one finished proposal, called by `watch.cli mark`
before it marks the topic, so a topic is marked only once its finding is in
the inbox. The inbox file name comes from the human-authored topic name and
the run date, never from model-written frontmatter.
"""
from __future__ import annotations

import os
import re
from datetime import date
from pathlib import Path

from watch.topics import KEBAB


class DeliveryError(Exception):
    pass


def deliver_one(proposal: Path, inbox: Path | None, name: str, run_date: date) -> bool:
    """Link a medium/high proposal into the inbox. True if it is there (now or
    already); False for none/low, which stay repo-only. Raises DeliveryError."""
    if not KEBAB.fullmatch(name):
        raise DeliveryError(f"topic name {name!r} is not kebab-case")
    try:
        text = proposal.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise DeliveryError(f"proposal {proposal} missing or unreadable") from None
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    sev = m and re.search(r"^severity:\s*(\S+)\s*$", m.group(1), re.M)
    if not sev or sev.group(1) not in ("none", "low", "medium", "high"):
        raise DeliveryError(f"proposal {proposal} has no valid frontmatter severity")
    if sev.group(1) in ("none", "low"):
        return False
    if inbox is None or not inbox.is_dir():
        raise DeliveryError(f"RSI inbox {inbox} missing")
    dst = inbox / f"{run_date.isoformat()}-sota-watch-{name}.md"
    # Write a dotfile (the intake gate skips those), then hard-link it into
    # place: atomic, and never overwrites a file the gate has annotated.
    tmp = inbox / f".tmp-sota-watch-{name}-{os.getpid()}"
    tmp.write_text(f"---\nstatus: pending\ncategory: automation\n"
                   f"date: {run_date.isoformat()}\nsource: sota-watch\n---\n{m.group(2)}")
    try:
        os.link(tmp, dst)
    except FileExistsError:
        pass  # delivered by an earlier mark of this run date
    finally:
        tmp.unlink()
    return True
