"""watch.deliver: copy this run's completed medium/high proposals into the RSI inbox.

The inbox moved out of ~/.claude when that tree became a read-only
projection (2026-10-29). Delivery treated a missing inbox as "skip, exit 0",
so every medium/high finding after that date was researched, written and
silently never surfaced (67 skipped deliveries in run.log). A missing inbox
is a broken install, not an optional feature: it must fail the unit.
"""
import os
import time
from datetime import date, timedelta

from watch import deliver

PROPOSAL = """---
topic: model-landscape
date: 2026-12-07
severity: {sev}
---

# Finding
Body text.
"""


def _proposal(repo, name, sev, mtime=None):
    p = repo / "proposals" / name
    p.write_text(PROPOSAL.format(sev=sev))
    if mtime is not None:
        os.utime(p, (mtime, mtime))
    return p


def _setup(tmp_path):
    repo = tmp_path / "repo"
    (repo / "proposals").mkdir(parents=True)
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    return repo, inbox


def test_medium_proposal_from_this_run_is_delivered(tmp_path):
    repo, inbox = _setup(tmp_path)
    start = time.time() - 1
    _topic(repo, "model-landscape", "2026-12-07", mtime=start + 1)  # marked this run
    _proposal(repo, "2026-12-07-model-landscape.md", "medium")

    assert deliver.deliver(repo, inbox, start) == 0

    out = inbox / "2026-12-07-sota-watch-model-landscape.md"
    text = out.read_text()
    assert text.startswith("---\nstatus: pending\ncategory: automation\n"
                           "date: 2026-12-07\nsource: sota-watch\n---\n")
    assert "Body text." in text


def test_low_and_older_proposals_stay_repo_only(tmp_path):
    repo, inbox = _setup(tmp_path)
    start = time.time()
    _proposal(repo, "a.md", "low", mtime=start + 5)
    _proposal(repo, "b.md", "high", mtime=start - 3600)

    assert deliver.deliver(repo, inbox, start) == 0
    assert list(inbox.iterdir()) == []


def test_missing_inbox_fails(tmp_path, capsys):
    repo, inbox = _setup(tmp_path)
    inbox.rmdir()

    assert deliver.deliver(repo, inbox, time.time()) != 0
    assert "missing" in capsys.readouterr().out


def test_topic_path_traversal_is_refused(tmp_path):
    repo, inbox = _setup(tmp_path)
    start = time.time() - 1
    p = repo / "proposals" / "evil.md"
    p.write_text(PROPOSAL.format(sev="high").replace(
        "topic: model-landscape", "topic: ../../skills/evil"))

    assert deliver.deliver(repo, inbox, start) != 0
    assert list(inbox.iterdir()) == []
    assert not (tmp_path / "skills").exists()




def _topic(repo, name, last_run, cadence=30, mtime=None):
    (repo / "topics").mkdir(exist_ok=True)
    p = repo / "topics" / f"{name}.md"
    p.write_text(f"---\nname: {name}\ncadence_days: {cadence}\nlast_run: {last_run}\n---\n")
    if mtime is not None:
        os.utime(p, (mtime, mtime))
    return p


def test_proposal_of_a_topic_not_marked_this_run_is_not_delivered(tmp_path, capsys):
    """The run died between writing the proposal and marking its topic. The
    run that redoes the topic delivers its own copy; this one is withheld,
    and reported, so a lost finding is never silent."""
    repo, inbox = _setup(tmp_path)
    start = time.time() - 1
    _topic(repo, "model-landscape", "never", mtime=start - 3600)
    _proposal(repo, "2026-12-07-model-landscape.md", "high")

    assert deliver.deliver(repo, inbox, start) != 0
    assert list(inbox.iterdir()) == []
    assert "not marked in this run" in capsys.readouterr().out


def test_proposal_naming_no_marked_topic_is_not_delivered(tmp_path, capsys):
    """A syntactically valid topic name that matches no topic marked in this
    run (CodeRabbit PR 5): being absent from the due set proves nothing."""
    repo, inbox = _setup(tmp_path)
    start = time.time() - 1
    _topic(repo, "other-topic", "2026-12-07", mtime=start + 1)
    _proposal(repo, "2026-12-07-model-landscape.md", "high")

    assert deliver.deliver(repo, inbox, start) != 0
    assert list(inbox.iterdir()) == []
    assert "not marked in this run" in capsys.readouterr().out


def test_topic_marked_this_run_but_due_again_is_delivered(tmp_path):
    """Marked before midnight, delivered after: a cadence-1 topic is due again
    by date, but it was completed in this run (CodeRabbit PR 5)."""
    repo, inbox = _setup(tmp_path)
    start = time.time() - 1
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    _topic(repo, "model-landscape", yesterday, cadence=1, mtime=start + 1)
    _proposal(repo, "2026-12-07-model-landscape.md", "high")

    assert deliver.deliver(repo, inbox, start) == 0
    assert [p.name for p in inbox.iterdir()] == ["2026-12-07-sota-watch-model-landscape.md"]


def test_malformed_topic_edited_mid_run_does_not_block_delivery(tmp_path):
    """One topic file made unparseable during the run must not abort delivery
    of every completed finding (CodeRabbit PR 5, round 2)."""
    repo, inbox = _setup(tmp_path)
    start = time.time() - 1
    _topic(repo, "model-landscape", "2026-12-07", mtime=start + 1)
    broken = repo / "topics" / "broken.md"
    broken.write_text("no frontmatter at all\n")
    _proposal(repo, "2026-12-07-model-landscape.md", "high")

    assert deliver.deliver(repo, inbox, start) == 0
    assert [p.name for p in inbox.iterdir()] == ["2026-12-07-sota-watch-model-landscape.md"]
