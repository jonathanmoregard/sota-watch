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
from datetime import date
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
