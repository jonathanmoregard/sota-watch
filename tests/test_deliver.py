"""watch.deliver: copy this run's medium/high proposals into the RSI inbox.

The inbox moved out of ~/.claude when that tree became a read-only
projection (2026-10-29). Delivery treated a missing inbox as "skip, exit 0",
so every medium/high finding after that date was researched, written and
silently never surfaced (67 skipped deliveries in run.log). A missing inbox
is a broken install, not an optional feature: it must fail the unit.
"""
import os
import time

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


def test_proposal_of_a_still_due_topic_is_held_back(tmp_path, capsys):
    """A topic not yet marked is in flight: the run died between writing its
    proposal and marking it. The next run redoes it and delivers that copy;
    delivering this one too would leave a stale or duplicate inbox entry."""
    repo, inbox = _setup(tmp_path)
    (repo / "topics").mkdir()
    (repo / "topics" / "model-landscape.md").write_text(
        "---\nname: model-landscape\ncadence_days: 30\nlast_run: never\n---\n")
    start = time.time() - 1
    _proposal(repo, "2026-12-07-model-landscape.md", "high")

    assert deliver.deliver(repo, inbox, start) == 0
    assert list(inbox.iterdir()) == []
    assert "still due" in capsys.readouterr().out
