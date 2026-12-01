# Scholialang Antigravity Plugin

Local Antigravity (`agy`) plugin for explicit Scholialang traces,
SQLite-backed DAG storage, validation of the stable Scholia v0.6.2 language
grammar, and live Antigravity transcript exhaust capture.

This plugin is intentionally local-first. The MCP server runs over stdio
inside Antigravity, writes to a local SQLite database, and does not require a
hosted service, bearer token, webhook, or remote worker.

## What It Ships

- `scholia_dag_*` tools for project-aware Scholialang DAG traces.
- `scholia_trace_*` compatibility aliases for trace-oriented callers.
- `scholia_catalog` and `scholia_lookup` reference tools (the v0.6.2
  closed-set atom kinds, canonical operators, edge types, effect kinds, ref
  types, and criticality ladder).
- `scholia_lint_snippet` for stable Scholia v0.6.2 grammar validation. Pass
  `mode='tag_balance'` for the legacy tag-only check.
- `scholia_lint_trace` for per-rule structured error and warning output for CI
  gates and dashboards.
- `scholia_codex_import_thread` for importing Codex rollout JSONL into a
  durable exhaust DAG (cross-harness retro-analysis).
- Native Antigravity `SessionStart` and `Stop` lifecycle hooks (`hooks.json`)
  that bind a per-project session DAG (`host=antigravity`), optionally launch
  the local Scholia Live viewer, and capture live exhaust traces from
  Antigravity's `transcript.jsonl`.
- An always-on plugin rule (`rules/AGENTS.md`) and `/scholialang` skill
  (`skills/scholialang/SKILL.md`) that teach the agent when to capture,
  validate, compact, search, and export Scholialang traces.

## Install

Install directly from GitHub via the Antigravity CLI:

```sh
agy plugin install https://github.com/dougfirlabs/scholialang-mcp/tree/master/plugins/antigravity/scholialang
agy plugin list
```

Or install from a local clone:

```sh
git clone https://github.com/dougfirlabs/scholialang-mcp.git
agy plugin validate --strict ./scholialang-mcp/plugins/antigravity/scholialang
agy plugin install ./scholialang-mcp/plugins/antigravity/scholialang
agy plugin list
```

Start a new Antigravity session after installing so the bundled MCP server,
hooks, rule, and `/scholialang` skill load at session start.

The plugin bundles the stdio MCP server and vendored validator snapshot, so it
does not require a prior `pip install`. Use `python -m pip install scholialang-mcp`
only for the standalone atlas/LSP package or local package development.

## Storage

By default, trace data is stored locally in SQLite under the user's home
directory:

```text
~/.scholialang/scholialang.sqlite3
```

Because Antigravity, Claude Code, Codex, and Ollama plugins share the same
storage root and schema, traces captured in Antigravity are immediately
visible from the other harnesses and vice versa. Set `SCHOLIALANG_HOME` before
launching `agy` to override the storage root. Exports are written under:

```text
~/.scholialang/exports/
```

### Project-Local Storage

For repository-scoped working memory, point `SCHOLIALANG_HOME` inside the
checkout and keep SQLite files out of Git:

```sh
cd /path/to/project
export SCHOLIALANG_HOME="$PWD/.scholialang"
agy
```

Recommended `.gitignore` entries:

```gitignore
.scholialang/*.sqlite3
.scholialang/*.sqlite3-*
.scholialang/exports/
```

## Auto-Emit And Opt-Out

Auto-emit is on by default per project. At session startup, the `SessionStart`
hook calls `scholia_dag_ensure_session` with `host="antigravity"` and the
Antigravity `conversationId`, then injects the active `dag_id` into the
conversation via `injectSteps`.

Opt-out uses the same shared switches honored by every harness:

- Global: `export SCHOLIA_AUTOEMIT=0` (also accepts `false`, `off`, `no`)
- Per-project: create a `.scholia-off` file in the project root

Explicit, user-requested tracing still works when auto-emit is off.

## Scholia Live (Web Viewer)

An optional local web dashboard shows this project's session DAG and streams
new atoms live over Server-Sent Events. It is off by default and reads the
existing local SQLite store.

Enable it in your environment before launching `agy`:

```text
SCHOLIA_LIVE=1               # 1 / true / on / yes
SCHOLIA_LIVE_PORT=8765       # optional; default 8765, falls back to next free port
SCHOLIA_LIVE_SCOPE=project   # optional; "project" (default) or "all"
SCHOLIA_LIVE_RECENT_SECS=300 # optional; recency window for the live badge (seconds)
```

When enabled, `SessionStart` launches a singleton stdlib HTTP server bound to
`127.0.0.1` (recorded in `${SCHOLIALANG_HOME:-~/.scholialang}/live-server.json`)
and includes the viewer URL in the startup message.

## Live Exhaust Capture (Checkpoint/Exhaust Toggle)

Alongside the curated checkpoint DAG, the plugin captures a paired mechanical
exhaust DAG from Antigravity's `transcript.jsonl` (provided in the hook
payload as `transcriptPath`). It is on by default whenever auto-emit is on and
adds zero LLM tokens: capture parses the local JSONL transcript out-of-band
with no model or network calls.

- `SessionStart` starts a detached background tailer for `transcriptPath`,
  writing to a paired exhaust DAG tagged `exhaust` and `event-source`
  (`host="antigravity-exhaust"`).
- `Stop` performs a fast, idempotent flush of any newly written transcript
  lines so both single-turn (`agy -p`) and multi-turn sessions stay up to date
  without terminating the session prematurely.

Set `SCHOLIA_EXHAUST=0` (or `false`/`off`/`no`) to disable exhaust capture
while keeping checkpoint auto-emit active. Set `SCHOLIA_EXHAUST_MAX_EVENTS`
(default `2000`) to adjust the per-session event cap. All capture errors are
swallowed and hooks always exit `0`.

## Smoke Test

Ask Antigravity:

```text
Use Scholialang to start a local DAG for this project, add a hypothesis,
observation, evidence, and finding, then summarize the frontier.
```

Expected: a new local DAG is created in SQLite, four atoms are added, and the
frontier summary returns the final finding.

For the validator surface:

```text
Lint this Scholia snippet with the stable v0.6.2 language grammar:
<Step id="S1"><Hypothesis id="H1">x</Hypothesis></Step>
```

Expected: `scholia_lint_snippet` returns `ok=false` with the `goal_declared`
and `hypothesis_evaluated` rule violations populated.

## Safety Model

Scholialang traces are user-facing artifacts, not hidden chain-of-thought.

The Antigravity exhaust parser records visible user prompts, assistant
responses, tool call names/arguments, and tool outputs with bounded
truncation. Private `thinking` fields in `transcript.jsonl` are never copied
into traces; they are recorded as length and SHA-256 metadata only.
Sensitive-looking text (bearer tokens, API keys, secrets, passwords, private
keys, access and refresh tokens) is omitted from copied content and retained
only as length and hash metadata.

## Validation

Run from the repository root:

```sh
agy plugin validate --strict plugins/antigravity/scholialang
python3 -m py_compile plugins/antigravity/scholialang/scripts/scholialang_mcp_server.py \
  plugins/antigravity/scholialang/scripts/agy_exhaust.py \
  plugins/antigravity/scholialang/scripts/hooks/session_start.py \
  plugins/antigravity/scholialang/scripts/hooks/stop.py \
  plugins/antigravity/scholialang/scripts/hooks/exhaust_tailer.py
```
