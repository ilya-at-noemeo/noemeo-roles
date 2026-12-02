# Tracing Claude Code in a local MLflow

Optional. Claude Code can send traces of its sessions to an MLflow server
on your machine. They show which skills, subagents and tools ran, for how
long and for how many tokens. Nothing in this plugin takes part: it is
all Claude Code's settings. Codex sessions aren't traced.

Read [What a trace holds](#what-a-trace-holds) before turning it on.

## Install

Once. Needs [pipx](https://pipx.pypa.io).

```bash
pipx install mlflow==3.18.0
mkdir -p ~/.noemeo && mkdir -p -m 700 ~/.noemeo/mlflow
```

## Start the server

When you want traces. It runs until you press Ctrl-C.

```bash
cd ~/.noemeo/mlflow && MLFLOW_DISABLE_TELEMETRY=true MLFLOW_MODEL_CATALOG_URI= \
  mlflow server --host 127.0.0.1 --port 5055 --workers 1 \
  --backend-store-uri sqlite:///$HOME/.noemeo/mlflow/mlflow.db \
  --default-artifact-root $HOME/.noemeo/mlflow/artifacts
```

- Keep `--host 127.0.0.1`: the server has no password, and any other
  address would let other machines read your traces.
- The empty `MLFLOW_MODEL_CATALOG_URI` stops MLflow downloading model
  prices from GitHub.
- The port is 5055 because macOS uses 5000.

The first time, in a second terminal, create the experiment. This prints
its id:

```bash
MLFLOW_DISABLE_TELEMETRY=true MLFLOW_TRACKING_URI=http://127.0.0.1:5055 \
  mlflow experiments create --experiment-name claude-code
```

To look the id up later:

```bash
MLFLOW_DISABLE_TELEMETRY=true MLFLOW_TRACKING_URI=http://127.0.0.1:5055 \
  mlflow experiments search
```

## Turn tracing on

Add these keys to `~/.claude/settings.json`, with your experiment's id in
place of `EXPERIMENT_ID`. If the file already has an `env` block, add
them to it and keep what's there. Claude Code ignores most of them in a
repository's own settings.

```json
{
  "env": {
    "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
    "CLAUDE_CODE_ENHANCED_TELEMETRY_BETA": "1",
    "OTEL_TRACES_EXPORTER": "otlp",
    "OTEL_METRICS_EXPORTER": "none",
    "OTEL_LOGS_EXPORTER": "none",
    "OTEL_EXPORTER_OTLP_TRACES_PROTOCOL": "http/protobuf",
    "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": "http://127.0.0.1:5055/v1/traces",
    "OTEL_EXPORTER_OTLP_TRACES_HEADERS": "x-mlflow-experiment-id=EXPERIMENT_ID",
    "OTEL_LOG_USER_PROMPTS": "1",
    "OTEL_LOG_TOOL_DETAILS": "1"
  }
}
```

Start a new session, then open <http://127.0.0.1:5055>, experiment
`claude-code`, **Traces**. If nothing appears, check that the server is running and the id is right. When the
server is off, those traces are lost.

Every session is then traced, in every repository, whether or not it uses
this plugin.

## Turn it off

To pause it, set `"CLAUDE_CODE_ENABLE_TELEMETRY": "0"`; new sessions
are then not traced. To stop for good, remove the keys.

To exclude one repository for yourself only, put this in its
`.claude/settings.local.json` (in `.claude/settings.json`, if committed,
it applies to everyone):

```json
{
  "env": {
    "OTEL_TRACES_EXPORTER": "none"
  }
}
```

This follows Claude Code's docs but hasn't been tested here. Assume it
covers only sessions started in that repository, not one started
elsewhere that has it as an added directory.

## What a trace holds

- Your prompts, file paths and commands. A secret or file text written
  inside a command is stored too.
- On every span, your email and account ids.
- Not file contents or command output: leave `OTEL_LOG_TOOL_CONTENT` and
  `ENABLE_BETA_TRACING_DETAILED` unset.
- Not Claude's replies, the prompts given to subagents, or skill text.
  The session id leads to the saved transcript, which has them.

There is one trace per turn, not per task. A background subagent's result
starts another trace; the session id joins them. Trust the token counts,
not MLflow's cost, which was about 20% low when measured. Traces are a
beta feature and may change with Claude Code.

**Deleting:** select traces in MLflow and delete them. To be sure
everything is gone, stop the server and delete `~/.noemeo/mlflow/`. That
deletes every trace there.
