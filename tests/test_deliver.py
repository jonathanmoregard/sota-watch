"""Delivery happens inside `watch.cli mark`, before the topic is marked.

There is no post-run delivery pass and no completion record: `mark` reads
the topic's proposal, links a medium/high one into the RSI inbox, and only
then advances last_run. A topic is marked if and only if its finding is
already in the inbox, so nothing between "finished" and "delivered" can be
lost, overwritten or borrowed by another run.
"""
import json
import os
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from watch import cli
from watch.deliver import DeliveryError, deliver_one

ROOT = Path(__file__).resolve().parent.parent
RUN_DATE = date(2026, 12, 7)

PROPOSAL = """---
topic: {topic}
date: 2026-12-07
severity: {sev}
---

# Finding
{body}
"""

TOPIC = """---
name: {name}
cadence_days: 30
last_run: never
depth: normal
enabled: true
---

## Research prompt
Ask about things.
"""


def _write_proposal(repo, name, sev, body="Body text.", topic=None):
    p = repo / "proposals" / f"{RUN_DATE}-{name}.md"
    p.write_text(PROPOSAL.format(topic=topic or name, sev=sev, body=body))
    return p


@pytest.fixture
def repo(tmp_path, monkeypatch):
    r = tmp_path / "repo"
    (r / "proposals").mkdir(parents=True)
    (r / "topics").mkdir()
    (r / "topics" / "model-landscape.md").write_text(TOPIC.format(name="model-landscape"))
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    monkeypatch.chdir(r)
    monkeypatch.setenv("SOTA_WATCH_RSI_INBOX", str(inbox))
    monkeypatch.setenv("SOTA_WATCH_RUN_DATE", RUN_DATE.isoformat())
    return r


def _inbox(repo):
    return repo.parent / "inbox"


def _last_run(repo, name="model-landscape"):
    text = (repo / "topics" / f"{name}.md").read_text()
    return next(l for l in text.splitlines() if l.startswith("last_run:"))


# --- deliver_one -----------------------------------------------------------

def test_medium_proposal_is_linked_into_the_inbox(repo):
    p = _write_proposal(repo, "model-landscape", "medium")
    assert deliver_one(p, _inbox(repo), "model-landscape", RUN_DATE) is True
    out = _inbox(repo) / "2026-12-07-sota-watch-model-landscape.md"
    assert out.read_text().startswith(
        "---\nstatus: pending\ncategory: automation\ndate: 2026-12-07\nsource: sota-watch\n---\n")
    assert "Body text." in out.read_text()


def test_low_proposal_stays_repo_only(repo):
    p = _write_proposal(repo, "model-landscape", "low")
    assert deliver_one(p, _inbox(repo), "model-landscape", RUN_DATE) is False
    assert list(_inbox(repo).iterdir()) == []


@pytest.mark.parametrize("text", ["no frontmatter\n", PROPOSAL.format(topic="x", sev="urgent", body="b")])
def test_malformed_proposal_is_refused(repo, text):
    p = repo / "proposals" / "2026-12-07-model-landscape.md"
    p.write_text(text)
    with pytest.raises(DeliveryError):
        deliver_one(p, _inbox(repo), "model-landscape", RUN_DATE)


def test_missing_proposal_is_refused(repo):
    with pytest.raises(DeliveryError, match="missing"):
        deliver_one(repo / "proposals" / "nope.md", _inbox(repo), "model-landscape", RUN_DATE)


def test_missing_inbox_is_refused(repo):
    p = _write_proposal(repo, "model-landscape", "high")
    with pytest.raises(DeliveryError, match="inbox"):
        deliver_one(p, repo / "no-inbox", "model-landscape", RUN_DATE)


def test_existing_destination_counts_as_delivered_and_is_not_rewritten(repo):
    """The intake gate annotates inbox files in place: never overwrite."""
    dst = _inbox(repo) / "2026-12-07-sota-watch-model-landscape.md"
    dst.write_text("annotated by the gate\n")
    p = _write_proposal(repo, "model-landscape", "high")
    assert deliver_one(p, _inbox(repo), "model-landscape", RUN_DATE) is True
    assert dst.read_text() == "annotated by the gate\n"


def test_no_temp_files_are_left_in_the_inbox(repo):
    p = _write_proposal(repo, "model-landscape", "high")
    deliver_one(p, _inbox(repo), "model-landscape", RUN_DATE)
    deliver_one(p, _inbox(repo), "model-landscape", RUN_DATE)  # destination exists path
    assert [f.name for f in _inbox(repo).iterdir()] == ["2026-12-07-sota-watch-model-landscape.md"]


# --- mark: deliver, then mark ----------------------------------------------

def test_mark_delivers_then_marks(repo):
    _write_proposal(repo, "model-landscape", "high")
    assert cli.main(["mark", "topics/model-landscape.md"]) == 0
    assert (_inbox(repo) / "2026-12-07-sota-watch-model-landscape.md").exists()
    assert _last_run(repo) == "last_run: 2026-12-07"


def test_mark_without_proposal_fails_and_leaves_the_topic_due(repo):
    with pytest.raises(SystemExit) as e:
        cli.main(["mark", "topics/model-landscape.md"])
    assert e.value.code != 0
    assert _last_run(repo) == "last_run: never"


def test_destination_comes_from_the_topic_file_not_the_proposal(repo):
    """Model-authored frontmatter cannot steer where the inbox copy goes."""
    _write_proposal(repo, "model-landscape", "high", topic="../../skills/evil")
    assert cli.main(["mark", "topics/model-landscape.md"]) == 0
    assert [f.name for f in _inbox(repo).iterdir()] == ["2026-12-07-sota-watch-model-landscape.md"]


def test_mark_uses_the_run_date_across_midnight(repo, monkeypatch):
    """The run started on 2026-12-07; marking after midnight still finds that
    run's proposal and records that run's date."""
    _write_proposal(repo, "model-landscape", "high")
    monkeypatch.setattr(cli, "date", type("D", (), {
        "today": staticmethod(lambda: date(2026, 12, 8)),
        "fromisoformat": staticmethod(date.fromisoformat)}))
    assert cli.main(["mark", "topics/model-landscape.md"]) == 0
    assert _last_run(repo) == "last_run: 2026-12-07"


def test_due_hands_out_the_proposal_path(repo, capsys):
    assert cli.main(["due"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out[0]["proposal"] == "proposals/2026-12-07-model-landscape.md"


# --- round-4 findings (CodeRabbit PR 5), now impossible ---------------------

def test_failed_delivery_leaves_the_topic_unmarked(repo):
    """Round 4, cli.py:57: last_run used to advance before the completion
    record was written. Now a failed delivery means no mark at all."""
    _write_proposal(repo, "model-landscape", "high")
    _inbox(repo).rmdir()
    _inbox(repo).write_text("not a directory\n")
    with pytest.raises(SystemExit):
        cli.main(["mark", "topics/model-landscape.md"])
    assert _last_run(repo) == "last_run: never"


def test_topic_names_with_spaces_are_refused(repo):
    """Round 4, deliver.py:38: a name like `foo bar` split into two marks.
    There are no marks to split now, and a non-kebab name is refused when
    the topic file is read."""
    (repo / "topics" / "foo.md").write_text(TOPIC.format(name="foo bar"))
    (repo / "proposals" / "2026-12-07-foo bar.md").write_text(
        PROPOSAL.format(topic="foo", sev="high", body="b"))
    with pytest.raises(ValueError, match="kebab"):
        cli.main(["mark", "topics/foo.md"])
    assert list(_inbox(repo).iterdir()) == []


def test_rewrite_after_the_mark_is_not_published(repo):
    """Round 4 body: a proposal rewritten after its mark was delivered in the
    rewritten form. The inbox copy is taken at mark time."""
    p = _write_proposal(repo, "model-landscape", "high", body="Researched version.")
    assert cli.main(["mark", "topics/model-landscape.md"]) == 0
    p.write_text(PROPOSAL.format(topic="model-landscape", sev="high", body="Rewritten later."))
    text = (_inbox(repo) / "2026-12-07-sota-watch-model-landscape.md").read_text()
    assert "Researched version." in text and "Rewritten later." not in text


def test_marks_from_another_run_cannot_affect_delivery(repo):
    """Round 4, run-watch.sh:198: overlapping runs erased each other's
    completion record. There is no shared record: a second process marking
    a different topic leaves this topic's delivered finding in place."""
    (repo / "topics" / "other.md").write_text(TOPIC.format(name="other"))
    _write_proposal(repo, "model-landscape", "high")
    _write_proposal(repo, "other", "high")
    assert cli.main(["mark", "topics/model-landscape.md"]) == 0
    r = subprocess.run([sys.executable, "-m", "watch.cli", "mark", "topics/other.md"],
                       cwd=repo, capture_output=True, text=True,
                       env={**os.environ, "PYTHONPATH": str(ROOT)})
    assert r.returncode == 0, r.stderr
    assert sorted(f.name for f in _inbox(repo).iterdir()) == [
        "2026-12-07-sota-watch-model-landscape.md", "2026-12-07-sota-watch-other.md"]
    assert not (repo / ".run-marks").exists()


def test_non_kebab_topic_name_fails_before_research(repo, capsys):
    """CodeRabbit PR 5: `due` used to list a topic `mark` can never complete,
    so it was researched on every run. The topic file is refused when read."""
    (repo / "topics" / "foo.md").write_text(TOPIC.format(name="foo bar"))
    with pytest.raises(ValueError, match="kebab"):
        cli.main(["due"])
