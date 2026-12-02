# MLflow tracing of Claude Code sessions: design

Status: approved by the owner 2026-11-30, with a $1 test budget.

## Why

The owner wants to see in MLflow how this plugin is used in Claude Code:
which skills, subagents and tools run, for how long and for how many
tokens. They don't want to maintain a server: MLflow runs on the
developer's machine, when wanted, and keeps its data in SQLite.

## Approaches

- **Chosen: Claude Code's own OpenTelemetry traces (beta), sent straight
  to MLflow.** Settings only. Exact tokens, but no replies.
- MLflow's `@mlflow/claude-code` bundle from a Stop hook: captures
  replies, but is a hook to maintain, and its tokens come from the
  transcript.
- Importing saved transcripts on demand: code to maintain.

## What gets built

One page, `docs/tracing.md`, linked from the README. No hook, script or
dependency. `agent_usage.py` is unchanged. The page gives:

1. **Install:** `pipx install mlflow==3.18.0`.
2. **Server:** started by hand, loopback only, data under
   `~/.noemeo/mlflow/`, on port 5055 (macOS uses 5000), with
   `MLFLOW_DISABLE_TELEMETRY=true` and an empty
   `MLFLOW_MODEL_CATALOG_URI`, then how to create the experiment
   `claude-code` and find its id.
3. **Switch:** an `env` block for `~/.claude/settings.json`, added by the
   developer. Claude Code ignores these exporter settings in a
   repository's own settings files.

       CLAUDE_CODE_ENABLE_TELEMETRY=1
       CLAUDE_CODE_ENHANCED_TELEMETRY_BETA=1
       OTEL_TRACES_EXPORTER=otlp
       OTEL_METRICS_EXPORTER=none
       OTEL_LOGS_EXPORTER=none
       OTEL_EXPORTER_OTLP_TRACES_PROTOCOL=http/protobuf
       OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://127.0.0.1:5055/v1/traces
       OTEL_EXPORTER_OTLP_TRACES_HEADERS=x-mlflow-experiment-id=<id>
       OTEL_LOG_USER_PROMPTS=1
       OTEL_LOG_TOOL_DETAILS=1

4. **Turning it off:** remove the block. A single repository opts out
   with `OTEL_TRACES_EXPORTER=none` in its `.claude/settings.json`.
   Assume this covers only sessions started there, not one started
   elsewhere with that repository as an added directory (not tested).
5. **Limits and data**, as below, and how to delete traces.

`OTEL_LOG_TOOL_CONTENT` stays off, so file contents and command output
aren't recorded. Text inside a command, such as a heredoc, is: commands
are stored (whole, by the attribute's name; only a short one was tested).

## Limits

- **Every session is traced**, in every repository that hasn't opted
  out, whether or not it uses this plugin.
- **Not recorded:** Claude's replies, prompts given to subagents, skill
  text. The session id leads to the saved transcript, which has them.
- One trace per turn, not per task. A background subagent's result
  starts another; the session id joins them.
- MLflow's cost was about 20% low in the trial. Use its token counts.
- Traces are a beta feature and may change with Claude Code.

## Data

A trace holds the user's prompts, tool inputs (including whole commands,
and any secret in one) and, on every span, the user's email and account
ids. It stays in the SQLite file until deleted there.

Nothing in code enforces the loopback address. The page says to use only
`127.0.0.1`.

## Evidence

Measured 2026-11-30, MLflow 3.18.0, Claude Code 2.1.332, one `claude -p`
session on Haiku ($0.0078), with tool content on:

- input, output, cache-read and cache-write tokens equal Claude Code's
  totals;
- skill name, subagent type and nested subagent calls are recorded.

Separately, one synthetic span was sent to a throwaway server with its
Python connections logged. By default the server contacted `github.com`
and `release-assets.githubusercontent.com`, for the price catalog. With
an empty `MLFLOW_MODEL_CATALOG_URI` it made no internet connection and
still computed a cost.

Seven more short Haiku sessions ($0.036):

- **Content off:** in a session using Read, Bash, Write and Edit, marker
  text from the files and the command's output was nowhere in its 18
  spans, while paths, the command and the prompt were.
- **Server off:** three pairs with the server up and down. All exited 0
  with no error; 4.3, 4.5, 3.7 s up and 3.6, 4.5, 3.7 s down.

Owner's checks, 2026-12-02, with the block in their user settings:

- **VS Code:** sessions were traced (12 traces in 22 minutes).
- **Pause:** with `CLAUDE_CODE_ENABLE_TELEMETRY` set to `0`, new sessions
  sent no trace.
- **A repository's opt-out:** not tested.
