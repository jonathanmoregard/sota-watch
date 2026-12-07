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
from watch.topics import RUN_MARKS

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
    _marked(repo, "model-landscape")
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


def _topic(repo, name, last_run, cadence=30, stem=None):
    (repo / "topics").mkdir(exist_ok=True)
    p = repo / "topics" / f"{stem or name}.md"
    p.write_text(f"---\nname: {name}\ncadence_days: {cadence}\nlast_run: {last_run}\n---\n")
    return p


def _marked(repo, *names):
    """What `watch.cli mark` records for each topic it marks in this run."""
    (repo / RUN_MARKS).write_text("".join(f"{n}\n" for n in names))


def test_proposal_of_a_topic_not_marked_this_run_is_not_delivered(tmp_path, capsys):
    """The run died between writing the proposal and marking its topic. The
    run that redoes the topic delivers its own copy; this one is withheld,
    and reported, so a lost finding is never silent."""
    repo, inbox = _setup(tmp_path)
    start = time.time() - 1
    _topic(repo, "model-landscape", "never")
    _marked(repo)
    _proposal(repo, "2026-12-07-model-landscape.md", "high")

    assert deliver.deliver(repo, inbox, start) != 0
    assert list(inbox.iterdir()) == []
    assert "not marked in this run" in capsys.readouterr().out


def test_proposal_naming_no_marked_topic_is_not_delivered(tmp_path, capsys):
    """A syntactically valid topic name that matches no topic marked in this
    run (CodeRabbit PR 5): being absent from the due set proves nothing."""
    repo, inbox = _setup(tmp_path)
    start = time.time() - 1
    _marked(repo, "other-topic")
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
    _topic(repo, "model-landscape", yesterday, cadence=1)
    _marked(repo, "model-landscape")
    _proposal(repo, "2026-12-07-model-landscape.md", "high")

    assert deliver.deliver(repo, inbox, start) == 0
    assert [p.name for p in inbox.iterdir()] == ["2026-12-07-sota-watch-model-landscape.md"]


def test_malformed_topic_edited_mid_run_does_not_block_delivery(tmp_path):
    """One topic file made unparseable during the run must not abort delivery
    of every completed finding (CodeRabbit PR 5, round 2)."""
    repo, inbox = _setup(tmp_path)
    start = time.time() - 1
    _topic(repo, "model-landscape", "2026-12-07")
    (repo / "topics" / "broken.md").write_text("no frontmatter at all\n")
    _marked(repo, "model-landscape")
    _proposal(repo, "2026-12-07-model-landscape.md", "high")

    assert deliver.deliver(repo, inbox, start) == 0
    assert [p.name for p in inbox.iterdir()] == ["2026-12-07-sota-watch-model-landscape.md"]


def test_topic_modified_but_not_marked_is_not_delivered(tmp_path):
    """Editing a topic file during the run is not a mark (CodeRabbit PR 5,
    round 3): only a completed `watch.cli mark` records completion."""
    repo, inbox = _setup(tmp_path)
    start = time.time() - 1
    (repo / "topics").mkdir()
    (repo / "topics" / "model-landscape.md").write_text("edited, no frontmatter\n")
    _marked(repo)
    _proposal(repo, "2026-12-07-model-landscape.md", "high")

    assert deliver.deliver(repo, inbox, start) != 0
    assert list(inbox.iterdir()) == []


def test_marked_topic_whose_file_stem_differs_is_delivered(tmp_path):
    """Identity is the topic's frontmatter name, which proposals carry, not
    the file stem (CodeRabbit PR 5, round 3)."""
    repo, inbox = _setup(tmp_path)
    start = time.time() - 1
    _topic(repo, "model-landscape", "2026-12-07", stem="watch-a")
    _marked(repo, "model-landscape")
    _proposal(repo, "2026-12-07-model-landscape.md", "high")

    assert deliver.deliver(repo, inbox, start) == 0
    assert [p.name for p in inbox.iterdir()] == ["2026-12-07-sota-watch-model-landscape.md"]


def test_delivery_does_not_read_topic_files(tmp_path):
    """A topic file that vanishes mid-run cannot abort delivery: delivery reads
    only the marks record (CodeRabbit PR 5, round 3). No topics/ at all here."""
    repo, inbox = _setup(tmp_path)
    start = time.time() - 1
    _marked(repo, "model-landscape")
    _proposal(repo, "2026-12-07-model-landscape.md", "high")

    assert deliver.deliver(repo, inbox, start) == 0
    assert [p.name for p in inbox.iterdir()] == ["2026-12-07-sota-watch-model-landscape.md"]
