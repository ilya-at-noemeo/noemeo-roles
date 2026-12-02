# MLflow tracing page Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A page a developer can follow to trace Claude Code in a local MLflow.

**Architecture:** Documentation only; Claude Code exports, MLflow receives.

**Tech Stack:** Markdown, MLflow 3.18.0, Claude Code OpenTelemetry (beta).

**Spec:** `docs/superpowers/specs/2026-11-30-mlflow-claude-tracing-design.md`

## Global Constraints

- The page names no product repository.
- Every value is copied from the spec: port 5055, `127.0.0.1`,
  `mlflow==3.18.0`, experiment `claude-code`, data in `~/.noemeo/mlflow/`.
- `OTEL_LOG_TOOL_CONTENT` is not set.
- No one but the owner edits `~/.claude/settings.json`.

## Review Focus

- An existing `env` block: the page says to merge, keeping what's there.
- A fresh machine: `~/.noemeo/mlflow/` doesn't exist; the command makes it.
- Wrong experiment id: the page shows how to look it up.
- Session already running: the page says to start a new one.
- Deleting traces: the page says the UI's delete, and that deleting the
  directory with the server stopped removes everything.

### Task 1: The page

**Files:**
- Create: `docs/tracing.md`
- Modify: `README.md` (beside the `docs/plugin.md` setup link, line 90)

- [ ] **Step 1:** Write the page: the spec's "What gets built" 1 to 5, its
  "Limits" and "Data", and each Review Focus line. The switch is JSON,
  ready to paste. Target: under 120 lines.
- [ ] **Step 2:** Run the install check and every server command as
  written, with `HOME` set to an empty scratch directory. Expected: the
  server listens only on 127.0.0.1:5055 (`lsof -nP -iTCP:5055`) and the
  experiment id is printed.
- [ ] **Step 3:** Parse the JSON block with `python3 -m json.tool`.
  Expected: exit 0, the spec's ten keys and no others.
- [ ] **Step 4:** Run the repo's tests. Expected: no new failures.
- [ ] **Step 5:** Link it from the README.

### Task 2: Owner's check, then PR

- [ ] **Step 1:** The owner follows the page, then starts one VS Code
  session in any repository. Expected: a trace appears.
- [ ] **Step 2:** The owner starts one session in a throwaway directory
  with the opt-out. Expected: no new trace.
- [ ] **Step 3:** Record both results in the spec; review by
  noemeo-code-reviewer; commit and PR when the owner asks.
