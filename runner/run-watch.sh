#!/usr/bin/env bash
# Locked-down headless SOTA-watch runner.
#
# Hardening notes (per locked-down-headless-agent skill):
#
# --disallowedTools (NOT --tools ""):
#   Live smoke 2026-07-12 proved --tools "" removes tools entirely and
#   --allowedTools cannot resurrect removed tools — the runner ended up
#   with the research MCP but no Read/Write/Bash and politely gave up.
#   So: allowlist auto-approves the minimal set under dontAsk; explicit
#   denies close the dangerous surface (web, subagents, skills, edits).
#
# --allowedTools layers on top of --tools "":
#   - Bash(uv run python3 -m watch.cli due|prompt topics/*|mark topics/*):
#     the three helper invocations, exact. NOT a `uv run*` prefix: that
#     approved `uv run python3 -c <anything>` and `uv run --with <pkg>`,
#     i.e. arbitrary code from a model whose input includes untrusted
#     research reports (security review K04, 2026-10-03). watch/cli.py
#     refuses any topic path that is not an existing topics/<name>.md.
#     Claude Code itself denies compound commands, $(...) and env-var
#     prefixes that would smuggle extra code past these exact rules
#     (measured on 2.1.288).
#   - Bash(notify-send -u normal *): medium/high severity notification only.
#   - No git at all: proposals/ and topics/ are gitignored local state, so
#     there is nothing for the agent to commit. Dropped 2026-08-10 when the
#     watchlist and its output stopped being tracked (README "Private by
#     design") — a git-capable agent with nothing to commit is pure surface.
#   - Read,Glob,Grep: topic file reading and proposal scaffolding.
#   - Edit(./proposals/*.md): proposal output only. File-write path rules
#     are Edit(...) rules (they cover the Write tool). The former bare
#     `Write` allow let the agent rewrite runner/run-watch.sh and
#     watch/*.py, the trusted code this wrapper executes on the next run.
#   - mcp__research-agent__research: the ONE allowed external call.
#   - ToolSearch: required when MCP tool count is large — lets the agent
#     load deferred tool schemas without which mcp__research-agent__research
#     would be visible by name but uncallable (skill §ToolSearch note).
#
# --mcp-config inline JSON:
#   Provides the research-agent stdio server definition. Needed because
#   --strict-mcp-config (below) suppresses ~/.claude.json MCP inheritance.
#   The entry is copied verbatim from the host's managed MCP server list
#   (SOTA_WATCH_MCP_SERVERS, default /etc/claude-code/mcp-servers.json) by
#   watch/mcp.py, never written here. Since 2026-11-23 the host enforces a
#   managed allowlist (allowManagedMcpServersOnly) matching each stdio
#   server by exact argv; the former hand-written bare `research-agent-mcp`
#   (PATH lookup) did not match the allowed absolute store path, so every
#   run got "MCP server blocked by enterprise policy: research-agent" and
#   no research tool. The binary reads its API secrets from agenix.
#
# --strict-mcp-config:
#   Only the server in --mcp-config loads; all user/project MCP inheritance
#   is suppressed. Prevents unintended tool surface from other MCP servers
#   (safe-bash, etc.). Draft did not include this; added by skill.
#
# --permission-mode dontAsk:
#   Auto-denies anything not in the explicit allow list. Never use
#   bypassPermissions — it propagates to subagents and cannot be cancelled.
#
# RSI inbox delivery is NOT done by the agent:
#   The agent under dontAsk cannot write outside the repo (--add-dir on
#   the inbox was tried 2026-07-28 and Claude Code still denied the
#   Write). Instead the agent only writes its normal proposals/ files,
#   and the post-run section of THIS wrapper (plain bash, no permission
#   sandbox) derives inbox copies from the medium/high proposals written
#   during the run (watch/deliver.py). The inbox is the proposals spine's
#   rsi/ bucket (SOTA_WATCH_RSI_INBOX, default
#   ~/.local/state/claude-proposals/rsi); a missing inbox fails the run
#   before claude starts.
#
# No --bare:
#   --bare requires ANTHROPIC_API_KEY and skips OAuth/keychain entirely.
#   This runner authenticates with an OAuth token (personal/single-user
#   cron; see "Auth" below). Using --bare would break auth. Draft included --bare; dropped.
#   CLAUDE.md auto-discovery is suppressed instead via:
#     - cd to repo root (not a CLAUDE.md-bearing ancestor directory).
#     - CLAUDE_CODE_DISABLE_CLAUDE_MDS=1
#
# env -i + timeout:
#   Scrubs inherited shell env (SSH agents, other tokens). Exports only
#   what the runner genuinely needs. timeout 7200 caps wall-clock — the
#   runner processes ALL due topics per invocation (one research call
#   each, 3.5-6 min at normal depth), and Persistent=true catch-up after
#   an offline stretch can make every topic due at once. Topics are
#   marked done one at a time, so a timeout only loses the in-flight topic.
#   DBUS_SESSION_BUS_ADDRESS + XDG_RUNTIME_DIR are re-exported because
#   env -i scrubs them and notify-send needs the session bus — without
#   them the medium/high desktop notification fails silently.
#   Draft had no env -i or timeout; added by skill Layer 4.
#
# CLAUDE_CONFIG_DIR isolation:
#   Points to runner/.claude-profile/ — an empty isolated profile.
#   Prevents auto-memory, plugin sync, and stale hook inheritance.
#
# Auth: long-lived CLAUDE_CODE_OAUTH_TOKEN, not a shared credentials file.
#   The profile used to symlink ~/.claude/.credentials.json. Claude Code
#   rewrites that file atomically on token refresh, which replaces the
#   symlink with a private copy; OAuth refresh tokens rotate, so the next
#   refresh by either side left the other with a dead refresh token
#   ("OAuth session expired and could not be refreshed", 2026-09-27/29).
#   The token (from `claude setup-token`) is read from CLAUDE_TOKEN_FILE
#   (default: the agenix secret) at exec time inside the env -i shell, so
#   it never appears in any process argv. Env token beats stored creds.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PROFILE_DIR="$REPO_ROOT/runner/.claude-profile"

REAL_HOME="$HOME"

# cd into repo root BEFORE invoking claude so CLAUDE.md files in parent
# directories are not picked up. (skill: "cd $SCRATCH is mandatory")
cd "$REPO_ROOT"

# Wrapper-context PATH (pre/post sections run OUTSIDE env -i). Under the
# systemd user unit the inherited PATH is narrow; the due-list checks and
# RSI derivation below need uv. The per-user Nix profile is derived from the
# invoking user rather than hardcoded, so this runs as anyone.
RUN_USER="$(id -un)"
BASE_PATH="/etc/profiles/per-user/$RUN_USER/bin:/run/current-system/sw/bin:/usr/bin:/bin"
export PATH="$BASE_PATH:$PATH"

UV_PY=(uv run --project "$REPO_ROOT" python3)

# Due-list snapshot BEFORE the run. The post-run gate compares against
# due_topics() again: any topic still due afterwards was NOT processed —
# a purely programmatic completion check (no reliance on model-printed
# markers). "Skipped because research failed" leaves last_run untouched
# by design, so a degraded research backend also fails the unit and
# triggers the OnFailure notification.
DUE_BEFORE="$("${UV_PY[@]}" -c "from datetime import date; from pathlib import Path; from watch.topics import due_topics; print(len(due_topics(Path('topics'), date.today())))")"

# Nothing due → no model call. The due check is a plain date comparison
# (watch/topics.py), so the agent never needs to start just to learn that
# no topic is due. Until 2026-12 every daily run launched claude first and
# let it run `watch.cli due`; most runs found nothing and still cost
# ~$0.50 each. Runs before the token check: a run with nothing to do needs
# no credentials.
if [ "$DUE_BEFORE" -eq 0 ]; then
  echo "run-watch: $(date -Iseconds) no topics due — not starting claude"
  exit 0
fi

# Preflight: everything the run needs after the model finishes is checked
# BEFORE it starts, so a broken install fails in seconds instead of after
# research has been paid for and its findings dropped.
#
# RSI inbox: the proposals spine's rsi/ bucket, where the SessionStart
# hook surfaces pending proposals. It moved from
# ~/.claude/recursive-self-improvement/proposals when ~/.claude became a
# read-only projection (2026-10-29); the old path vanished and delivery
# skipped silently for five weeks. Missing inbox = fail, never skip.
RSI_INBOX="${SOTA_WATCH_RSI_INBOX:-$REAL_HOME/.local/state/claude-proposals/rsi}"
if [ ! -d "$RSI_INBOX" ]; then
  echo "run-watch: RSI inbox $RSI_INBOX missing — refusing to research findings that cannot be delivered" >&2
  exit 1
fi

# MCP config: only research-agent, copied verbatim from the host's managed
# MCP server list (see "--mcp-config" in the header). watch/mcp.py fails
# with the file path when the list or its research-agent entry is missing.
MCP_SERVERS_FILE="${SOTA_WATCH_MCP_SERVERS:-/etc/claude-code/mcp-servers.json}"
MCP_CONFIG="$("${UV_PY[@]}" -m watch.mcp "$MCP_SERVERS_FILE")" || exit 1

# Create isolated profile on first run.
mkdir -p "$PROFILE_DIR"

CLAUDE_TOKEN_FILE="${CLAUDE_TOKEN_FILE:-/run/agenix/claude-token}"
if [ ! -r "$CLAUDE_TOKEN_FILE" ]; then
  echo "run-watch: Claude OAuth token not readable at $CLAUDE_TOKEN_FILE" >&2
  exit 1
fi

# Minimal settings for isolated profile: dontAsk default, no background tasks.
if [ ! -f "$PROFILE_DIR/settings.json" ]; then
  cat > "$PROFILE_DIR/settings.json" <<'SETTINGS'
{
  "permissions": {
    "defaultMode": "dontAsk"
  },
  "env": {
    "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1",
    "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",
    "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"
  }
}
SETTINGS
fi

# Epoch stamp: the RSI derivation below only considers proposal files
# modified at/after this instant (i.e. written by THIS run). Sub-second:
# whole seconds would count a file written earlier in the same second.
RUN_START_EPOCH="$(date +%s.%N)"

# Completion record for THIS run (watch/topics.py RUN_MARKS): `watch.cli
# mark` appends each topic it marks; delivery sends only those topics'
# proposals. Emptied here so nothing from an earlier run counts.
: > "$REPO_ROOT/.run-marks"

# Model fallback list, tried in order until one is not quota-blocked.
# Quotas are per-model: on 2026-07-31 claude-fable-5 returned 429
# "You've hit your org's monthly usage limit" in 589 ms while
# claude-opus-5 and claude-sonnet-5 answered the same trivial prompt
# normally — so a capped preferred model must roll to the next one
# instead of failing the unit for the rest of the month. Only
# classify()=="usage_limit" rolls over; auth failures (401 / not logged
# in) and every other error fail immediately, since no model change can
# fix them. Retrying is safe mid-run too: topics completed by the capped
# attempt are already mark_run, so the retry only picks up
# what is still due.
MODELS=(claude-fable-5 claude-opus-5 claude-sonnet-5)

# No `exec`: the runner's exit code must reflect TASK success, not CLI
# success. `claude -p` exits 0 when the model completes its turn — even
# a turn that did nothing because the research tool was missing
# (observed 2026-07-19..26: is_error:false on every tool-missing run, so
# the systemd unit stayed green and OnFailure never fired). Capture the
# JSON, log it, then derive failure programmatically below.
rc=0
CLASS=error
for i in "${!MODELS[@]}"; do
  MODEL="${MODELS[$i]}"
  rc=0
  OUTPUT="$(env -i \
    HOME="$REAL_HOME" \
    USER="$RUN_USER" \
    LOGNAME="$RUN_USER" \
    PATH="$BASE_PATH" \
    DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-unix:path=/run/user/$(id -u)/bus}" \
    XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}" \
    CLAUDE_CONFIG_DIR="$PROFILE_DIR" \
    CLAUDE_CODE_DISABLE_CLAUDE_MDS="1" \
    CLAUDE_CODE_DISABLE_AUTO_MEMORY="1" \
    CLAUDE_CODE_DISABLE_BACKGROUND_TASKS="1" \
    CLAUDE_TOKEN_FILE="$CLAUDE_TOKEN_FILE" \
    bash -c 'CLAUDE_CODE_OAUTH_TOKEN="$(< "$CLAUDE_TOKEN_FILE")"; export CLAUDE_CODE_OAUTH_TOKEN; unset CLAUDE_TOKEN_FILE; exec "$@"' _ \
    timeout 7200 \
    claude -p "$(cat "$REPO_ROOT/runner/runner-prompt.md")" \
      --model "$MODEL" \
      --mcp-config "$MCP_CONFIG" \
      --strict-mcp-config \
      --permission-mode dontAsk \
      --allowedTools "Read,Glob,Grep,Edit(./proposals/*.md),ToolSearch,mcp__research-agent__research,mcp__research-agent__retry_research,Bash(uv run python3 -m watch.cli due),Bash(uv run python3 -m watch.cli prompt topics/*),Bash(uv run python3 -m watch.cli mark topics/*),Bash(notify-send -u normal *)" \
      --disallowedTools "WebFetch,WebSearch,Task,Agent,Skill,Edit,NotebookEdit,EnterWorktree,CronCreate" \
      --max-turns 150 \
      --output-format json)" || rc=$?
  printf '%s\n' "$OUTPUT"
  # Structured classification of the result JSON (last JSON line of
  # stdout) instead of substring-matching. See watch/result.py.
  CLASS="$(printf '%s\n' "$OUTPUT" | "${UV_PY[@]}" -c \
    'import sys; from watch.result import classify; print(classify(sys.stdin.read()))')" \
    || CLASS=error
  if [ "$CLASS" != "usage_limit" ]; then
    break
  fi
  NEXT=$((i + 1))
  if [ "$NEXT" -lt "${#MODELS[@]}" ]; then
    echo "run-watch: $MODEL is quota-blocked — falling back to ${MODELS[$NEXT]}" >&2
  else
    echo "run-watch: $MODEL is quota-blocked and no fallback models remain" >&2
  fi
done

# RSI inbox delivery — derived by this trusted wrapper, not the agent.
# The sandboxed agent cannot write outside the repo, so watch/deliver.py
# (run here, outside the permission sandbox) copies every medium/high
# proposal written during this run into $RSI_INBOX (checked in the
# preflight above). It fails on a missing inbox or any medium/high
# proposal it cannot deliver; see that module for the rules.
#
# Runs BEFORE the claude result is judged: a run that dies mid-way (timeout,
# usage limit, crash) has already marked the topics it finished, so the next
# run neither redoes them nor looks at proposals older than its own start.
# Whatever this run wrote is delivered now or never.
DELIVER_RC=0
"${UV_PY[@]}" -m watch.deliver "$REPO_ROOT" "$RSI_INBOX" "$RUN_START_EPOCH" || DELIVER_RC=$?

if [ "$rc" -ne 0 ]; then
  echo "run-watch: claude exited rc=$rc (model=$MODEL, class=$CLASS)" >&2
  exit "$rc"
fi
if [ "$CLASS" != "ok" ]; then
  echo "run-watch: claude result classified '$CLASS' (model=$MODEL) — failing unit for OnFailure" >&2
  exit 1
fi
if [ "$DELIVER_RC" -ne 0 ]; then
  echo "run-watch: RSI delivery failed — failing unit for OnFailure" >&2
  exit 1
fi

# Programmatic completion gate: if any topic is still due, the run did
# not finish its job (tool missing, research degraded, model gave up,
# max-turns clipped — all collapse to this one observable). Compare to
# zero, not DUE_BEFORE: a topic crossing its cadence boundary mid-run
# would fail loud, which is the correct direction.
DUE_AFTER="$("${UV_PY[@]}" -c "from datetime import date; from pathlib import Path; from watch.topics import due_topics; print(len(due_topics(Path('topics'), date.today())))")"
if [ "$DUE_AFTER" -ne 0 ]; then
  echo "run-watch: $DUE_AFTER of $DUE_BEFORE due topics still unprocessed — failing unit for OnFailure" >&2
  exit 1
fi
exit 0
