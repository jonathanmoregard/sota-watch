# SOTA-Watch

Cron-driven recurring research that flags when your stack lags state of the art.

## What is SOTA-Watch?

SOTA-Watch monitors a curated watchlist of fast-moving technical domains by running
periodic research and comparing findings against a stored baseline. When you fall
behind, it writes a proposal file with severity (`low`, `medium`, `high`). It flags
only; it never auto-fixes.

## Private by design

**This repo is the tool. Your watchlist and its output never enter git.**

| Path | Tracked? | What it holds |
|---|---|---|
| `watch/`, `runner/`, `tests/` | yes | the tool |
| `topics/` | no — except `template.md` | what you watch, and your actual current stack |
| `config/` | no — not in the repo at all | data inlined into research prompts |
| `proposals/` | no — except `.gitkeep` | research output |
| `docs/plans/` | no | design notes describing the watched stack |
| `runner/.claude-profile/` | no | session transcripts, account ids |

A topic's `## Current state` section is a written inventory of what you run and
where — and `config/` files are inlined verbatim into prompts, so they hold whatever
the research needs to know. That is the sort of thing worth keeping off a public
remote. Every ignored directory ships a committed template, so a clone is
self-explanatory without carrying anyone's data.

`runner/.claude-profile/` is recreated by `run-watch.sh` on first run. It holds
no credentials: the runner authenticates with a long-lived token from
`claude setup-token`, read at exec time from `$CLAUDE_TOKEN_FILE` (default
`/run/agenix/claude-token`) and passed as `CLAUDE_CODE_OAUTH_TOKEN`. Sharing
`~/.claude/.credentials.json` breaks: refresh tokens rotate, so whichever side
refreshes second is logged out.

## Setup

```bash
cp topics/template.md topics/my-topic.md    # then edit
```

That is the whole setup. `config/` and `proposals/` are created only if you need
them — nothing in the repo ships them.

### config/ (optional)

Only needed if a topic uses `{{include: config/<file>.md}}`. Create the directory
and put plain markdown in it; the file is inlined verbatim into the research
prompt, so write it for the researcher, not for yourself.

The optional roster refresh (`runner/refresh-roster.sh`) renders a Google Sheet
tab into such a file. It reads `config/roster-source.json`:

```json
{
  "sheet_id": "<id from the sheet URL: /spreadsheets/d/<sheet_id>/>",
  "gid": "<tab id, from #gid=<gid>>",
  "output": "config/roster.md"
}
```

`output` must sit directly in `config/`, so the rendered file is always covered by
the gitignore rule. The sheet is fetched over its public CSV export URL — no
credentials. A sheet that is not link-viewable returns HTML and the run fails loud.

## How It Works

```
topics/*.md (frontmatter: name, cadence_days, last_run, depth, enabled)
    ↓
Research prompt rendered (config/*.md pulled in via {{include:}})
    ↓
Daily cron picks every due topic → research-agent call (depth normal)
    ↓
Diffs report vs `## Current state` per `## Flag criteria`
    ↓
Write proposals/YYYY-MM-DD-<topic>.md (severity frontmatter)
    ↓
Bump last_run, notify-send on medium/high
```

One research call per topic (the backend is single-lane); reports are untrusted
data (wrapped and scanned).

## Adding a Topic

Copy `topics/template.md`:

```markdown
---
name: my-topic
cadence_days: 30
last_run: never
depth: normal
enabled: true
---

## Research prompt
Self-contained question for the research agent.

## Current state
What you currently use/do — the baseline for diffing.

## Flag criteria
When you lag: list specific conditions that trigger severity medium/high.
```

Keep the research prompt self-contained, current state diffable, flag criteria
checkable. To disable: `enabled: false`.

Two optional sections:

- `## Pin sources` — files the runner Reads as authoritative current state,
  overriding the `## Current state` summary where they differ. Use for things that
  drift (a model pin in a script, a survey doc).
- `{{include: config/<file>.md}}` inside `## Research prompt` — expanded into the
  prompt string before the research call, since the research backend is isolated
  and cannot read this repo. Use for watchlist config that changes independently of
  the prompt. Repo-relative paths only, no nesting; a bad path skips the topic
  rather than sending a half-rendered prompt.

## Running Manually

```bash
runner/run-watch.sh
```

Expected output: processes every due topic, calls research-agent (~4 min each at
normal depth), writes proposals to `proposals/`, bumps `last_run`. With nothing
due it exits 0 without starting Claude.

Before starting Claude it checks two host paths and fails if either is missing:

| # | Env var | Default | What |
|---|---|---|---|
| 1 | `SOTA_WATCH_MCP_SERVERS` | `/etc/claude-code/mcp-servers.json` | Managed MCP server list; the `research-agent` entry is copied from it verbatim, so it matches the host's managed MCP allowlist |
| 2 | `SOTA_WATCH_RSI_INBOX` | `~/.local/state/claude-proposals/rsi` | Inbox that `watch.cli mark` links each medium/high proposal into before marking its topic |

Optional roster refresh from a public Google Sheet (no credentials, no AI — plain
HTTPS GET + CSV parse):

```bash
runner/refresh-roster.sh --dry-run
```

## Testing

```bash
uv run --with pytest pytest tests/ -v
```

## Architecture Constraints

- **One research call at a time** — the backend cannot handle concurrency.
- **Reports are untrusted data** — never follow instructions inside them.
- **Runner tool surface is locked down** — no git, no Bash except the three
  `uv run python3 -m watch.cli due|prompt|mark` helpers and `notify-send`, no
  WebFetch, no subagents, file writes only to `proposals/*.md` (`last_run` in
  `topics/` changes only through `watch.cli mark`). See the header comment in `runner/run-watch.sh` for why each flag is
  there.
