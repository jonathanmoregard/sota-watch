"""watch.mcp: the research-agent --mcp-config comes from the host's managed list.

Since 2026-11-23 the host enforces a managed MCP allowlist
(allowManagedMcpServersOnly) that matches a stdio server by its exact argv.
The runner's hand-written `"command": "research-agent-mcp"` (bare name, PATH
lookup) no longer matched the allowed absolute store path, so Claude Code
printed "MCP server blocked by enterprise policy: research-agent" and the
agent ran with no research tool. The definition must be copied from the
same managed list the allowlist is generated from, never written by hand.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from watch import mcp

ROOT = Path(__file__).resolve().parent.parent

# Shape of /etc/claude-code/mcp-servers.json as written by the host config.
MANAGED = {
    "research-agent": {
        "args": [],
        "command": "/nix/store/abc-research-agent-mcp/bin/research-agent-mcp",
        "env": {"RESEARCH_AGENT_TIMEOUT": "5700"},
        "timeout": 6000000,
        "type": "stdio",
    },
    "reddit": {
        "args": [],
        "command": "/nix/store/def-mcp-server-reddit/bin/mcp-server-reddit",
        "env": {},
        "type": "stdio",
    },
}


@pytest.fixture
def servers_file(tmp_path):
    p = tmp_path / "mcp-servers.json"
    p.write_text(json.dumps(MANAGED))
    return p


def test_uses_the_managed_research_agent_entry_verbatim(servers_file):
    cfg = mcp.research_agent_config(servers_file)
    assert cfg == {"mcpServers": {"research-agent": MANAGED["research-agent"]}}


def test_only_research_agent_is_exposed(servers_file):
    cfg = mcp.research_agent_config(servers_file)
    assert list(cfg["mcpServers"]) == ["research-agent"]


def test_missing_servers_file_fails(tmp_path):
    with pytest.raises(mcp.McpConfigError, match="not readable"):
        mcp.research_agent_config(tmp_path / "absent.json")


def test_missing_research_agent_entry_fails(tmp_path):
    p = tmp_path / "mcp-servers.json"
    p.write_text(json.dumps({"reddit": MANAGED["reddit"]}))
    with pytest.raises(mcp.McpConfigError, match="research-agent"):
        mcp.research_agent_config(p)


def test_module_entrypoint_prints_config(servers_file):
    r = subprocess.run([sys.executable, "-m", "watch.mcp", str(servers_file)],
                       cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["mcpServers"]["research-agent"]["command"] == \
        MANAGED["research-agent"]["command"]


def test_module_entrypoint_fails_loudly(tmp_path):
    r = subprocess.run([sys.executable, "-m", "watch.mcp", str(tmp_path / "absent.json")],
                       cwd=ROOT, capture_output=True, text=True)
    assert r.returncode != 0
    assert r.stdout == ""
    assert "not readable" in r.stderr
