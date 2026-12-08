"""End-to-end preflight behaviour of runner/run-watch.sh.

Every case runs the real wrapper against a scratch copy of the repo with the
Claude token file pointed at a path that does not exist. The wrapper refuses
to start `claude` without a readable token, so no case here can ever reach
the model: a case either stops in a preflight (what is under test) or stops
at the token check.
"""
import json
import os
import shutil
import subprocess
from datetime import date, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

TOPIC = """---
name: {name}
cadence_days: 30
last_run: {last_run}
depth: normal
enabled: true
---

## Research prompt
Ask about things.
"""

MANAGED = {
    "research-agent": {
        "args": [],
        "command": "/nix/store/abc-research-agent-mcp/bin/research-agent-mcp",
        "env": {},
        "type": "stdio",
    }
}


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    (r / "runner").mkdir(parents=True)
    for f in ("run-watch.sh", "runner-prompt.md"):
        shutil.copy2(ROOT / "runner" / f, r / "runner" / f)
    shutil.copytree(ROOT / "watch", r / "watch",
                    ignore=shutil.ignore_patterns("__pycache__"))
    for f in ("pyproject.toml", "uv.lock"):
        if (ROOT / f).exists():
            shutil.copy2(ROOT / f, r / f)
    (r / "topics").mkdir()
    (r / "proposals").mkdir()
    return r


@pytest.fixture
def inbox(tmp_path):
    p = tmp_path / "inbox"
    p.mkdir()
    return p


@pytest.fixture
def servers(tmp_path):
    p = tmp_path / "mcp-servers.json"
    p.write_text(json.dumps(MANAGED))
    return p


def _topic(repo, last_run):
    (repo / "topics" / "t.md").write_text(TOPIC.format(name="t", last_run=last_run))


def _run(repo, tmp_path, inbox, servers):
    env = {
        **os.environ,
        "CLAUDE_TOKEN_FILE": str(tmp_path / "no-such-token"),
        "SOTA_WATCH_RSI_INBOX": str(inbox),
        "SOTA_WATCH_MCP_SERVERS": str(servers),
    }
    return subprocess.run(["bash", str(repo / "runner" / "run-watch.sh")],
                          capture_output=True, text=True, env=env, timeout=120)


def test_nothing_due_exits_clean_without_claude_or_auth(repo, tmp_path, inbox, servers):
    _topic(repo, date.today().isoformat())
    r = _run(repo, tmp_path, inbox, servers)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "no topics due" in r.stdout + r.stderr
    assert "token not readable" not in r.stdout + r.stderr


def test_missing_rsi_inbox_fails_before_claude(repo, tmp_path, inbox, servers):
    _topic(repo, "never")
    inbox.rmdir()
    r = _run(repo, tmp_path, inbox, servers)
    out = r.stdout + r.stderr
    assert r.returncode != 0
    assert f"RSI inbox {inbox} missing" in out
    assert "token not readable" not in out


def test_missing_managed_mcp_list_fails_before_claude(repo, tmp_path, inbox, servers):
    _topic(repo, "never")
    servers.unlink()
    r = _run(repo, tmp_path, inbox, servers)
    out = r.stdout + r.stderr
    assert r.returncode != 0
    assert str(servers) in out
    assert "token not readable" not in out


def test_healthy_preflight_reaches_the_auth_step(repo, tmp_path, inbox, servers):
    _topic(repo, "never")
    r = _run(repo, tmp_path, inbox, servers)
    assert r.returncode != 0
    assert "token not readable" in r.stdout + r.stderr


STUB_CLAUDE = """#!/usr/bin/env bash
# Researches one topic (medium proposal, then mark), then ends: {end}
printf -- '---\\ntopic: t\\ndate: x\\nseverity: medium\\n---\\n\\nFinding.\\n' \\
  > "proposals/$SOTA_WATCH_RUN_DATE-t.md"
{mark}
{end}
"""
DIES = "exit 124"
SUCCEEDS = """echo '{"type":"result","subtype":"success","is_error":false,"result":"done"}'"""


def _run_with_stub(repo, tmp_path, inbox, servers, mark, end=DIES, cadence=30, env=None):
    """run-watch.sh with `claude -p` replaced by STUB_CLAUDE. The stub runs
    under the wrapper's fixed child PATH (BASE_PATH), which need not hold uv
    on every host, so uv is called by absolute path."""
    uv = shutil.which("uv")
    assert uv, "uv not on the test's PATH"
    stub = tmp_path / "stub-claude.sh"
    stub.write_text(STUB_CLAUDE.replace("{end}", end).replace(
        "{mark}", f"{uv} run python3 -m watch.cli mark topics/t.md" if mark else ""))
    script = repo / "runner" / "run-watch.sh"
    text = script.read_text()
    assert text.count("\n    claude -p ") == 1, "claude invocation line changed shape"
    script.write_text(text.replace("\n    claude -p ", f"\n    bash {stub} -p ", 1))
    token = tmp_path / "token"
    token.write_text("dummy")
    _topic(repo, "never")
    t = repo / "topics" / "t.md"
    t.write_text(t.read_text().replace("cadence_days: 30", f"cadence_days: {cadence}"))
    return subprocess.run(["bash", str(script)], capture_output=True, text=True, timeout=120,
                          env={**os.environ, "CLAUDE_TOKEN_FILE": str(token),
                               "SOTA_WATCH_RSI_INBOX": str(inbox),
                               "SOTA_WATCH_MCP_SERVERS": str(servers), **(env or {})})


def test_failed_claude_run_keeps_what_it_marked(repo, tmp_path, inbox, servers):
    """A topic marked before claude died is already in the inbox: delivery is
    part of the mark, inside the agent's run. The unit still fails."""
    r = _run_with_stub(repo, tmp_path, inbox, servers, mark=True)
    assert r.returncode == 124, r.stdout + r.stderr
    assert [p.name for p in inbox.iterdir()] == [f"{date.today()}-sota-watch-t.md"]


def test_failed_run_withholds_the_topic_it_did_not_mark(repo, tmp_path, inbox, servers):
    """The in-flight topic (proposal written, mark never ran) is not delivered
    and stays due, so the next run redoes and delivers it."""
    r = _run_with_stub(repo, tmp_path, inbox, servers, mark=False)
    assert r.returncode == 124, r.stdout + r.stderr
    assert list(inbox.iterdir()) == []
    assert "last_run: never" in (repo / "topics" / "t.md").read_text()


def test_run_crossing_midnight_is_judged_by_its_run_date(repo, tmp_path, inbox, servers):
    """The run's date is fixed at start (SOTA_WATCH_RUN_DATE honoured, else
    today) and the completion gate uses it, not the clock after midnight
    (CodeRabbit PR 5): a cadence-1 topic marked with the run date is done."""
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    r = _run_with_stub(repo, tmp_path, inbox, servers, mark=True, end=SUCCEEDS,
                       cadence=1, env={"SOTA_WATCH_RUN_DATE": yesterday})
    assert r.returncode == 0, r.stdout + r.stderr
    assert [p.name for p in inbox.iterdir()] == [f"{yesterday}-sota-watch-t.md"]
