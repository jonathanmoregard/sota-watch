"""Build the runner's --mcp-config from the host's managed MCP server list.

The host enforces a managed MCP allowlist that matches a stdio server by its
exact argv, so a hand-written definition (e.g. a bare `research-agent-mcp`
resolved through PATH) is refused with "MCP server blocked by enterprise
policy". The managed list the allowlist is generated from is the single
source of truth: copy the research-agent entry from it verbatim.

    python3 -m watch.mcp <servers.json>   prints the --mcp-config JSON
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

SERVER = "research-agent"


class McpConfigError(Exception):
    pass


def research_agent_config(servers_file: Path) -> dict:
    try:
        servers = json.loads(Path(servers_file).read_text())
    except (OSError, ValueError) as e:
        raise McpConfigError(
            f"managed MCP server list {servers_file} not readable ({type(e).__name__})"
        ) from None
    entry = servers.get(SERVER) if isinstance(servers, dict) else None
    if not isinstance(entry, dict):
        raise McpConfigError(f"managed MCP server list {servers_file} has no {SERVER!r} entry")
    return {"mcpServers": {SERVER: entry}}


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: python3 -m watch.mcp <servers.json>", file=sys.stderr)
        return 2
    try:
        cfg = research_agent_config(Path(args[0]))
    except McpConfigError as e:
        print(f"run-watch: {e}", file=sys.stderr)
        return 1
    print(json.dumps(cfg))
    return 0


if __name__ == "__main__":
    sys.exit(main())
