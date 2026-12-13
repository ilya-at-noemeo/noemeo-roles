# Dynamic stage: Strix

[Strix](https://github.com/usestrix/strix) (Apache-2.0) runs AI agents
that attack a running target and report only findings they prove with
a working exploit. Static scanners find leads in code; Strix shows
what an attacker can actually do to the running system. Its agents
make live attacks and paid model calls, and in white-box mode they
send source code to the model provider. So it is an opt-in stage with
its own rules, which override Strix's own agent skill.

## When to use it

Only when the request explicitly asks for a Strix run and approves a
budget. Never as part of a change review that `noemeo-code-reviewer`
asks for, in CI or in a repo's normal checks. Worth asking for:

- before a release of a surface that can be reached from outside (a
  local server, a cloud API, a webhook, a checkout page), over the
  whole code (`--scope-mode full`: headless runs otherwise scan only
  the diff);
- after a change to a route, authentication or a webhook, scoped to
  the diff (`--scope-mode diff --diff-base <base>`).

It adds to the static stage; it never replaces it. A clean run is no
proof of safety.

## Rules

- **What the approval covers.** Approving a run with a code target
  also approves sending that code to the model provider. Allowed only
  if the repo's `CLAUDE.md` and decisions let its source go there;
  otherwise run black-box only (URLs, no code target).
- **Self-hosted CLI only.** Never `strix cloud`, `--source` uploads,
  a Strix account or `billing topup`: they store source code and
  findings with a third party, and the top-up pays from an agent
  wallet.
- **Model:** a direct provider API key the owner made for Strix
  alone, in its own provider workspace with its own spend limit. Never
  reuse a product's key or a cloud deployment's credentials. The owner
  exports the key in the shell that runs the scan; never put it in a
  file in a repo, a command line you write, or the report. Strix
  copies it into its config file on every run (by default
  `~/.strix/cli-config.json`, mode 0600), so the command below points
  `--config` at a file in a private temp directory that is deleted
  when the run ends. Before the first run, the owner confirms the
  default file holds no key from an earlier run, or deletes it.
  Telemetry off (`STRIX_TELEMETRY=0`): it reports finding counts by
  severity and weakness, the scan mode and the model.
- **Who runs it:** the owner, in their own shell. You write the exact
  command and the scope instructions, then triage the results.
- **Budget:** always `-n` (headless) and `--max-budget`. The first run
  on a target is `-m quick` with $3 at most; report its cost from
  `run.json` and ask before a `-m standard` run ($10 default).
  `-m deep`, a higher budget or any rerun needs its own approval.
  Strix checks the budget after each model call, so a run can end a
  little above it; the provider workspace's spend limit is the hard
  ceiling. Keep that limit low (the owner sets it, $20 or less).
- **Targets:** only systems the owner controls:
  - A local instance started for the scan, on a port the OS chooses,
    with a temp data directory, fixture inputs and test-mode or dummy
    credentials only (the agents can read and use whatever secrets
    the target holds). Never an instance
    the owner is using, real user data or the owner's own files: the
    model sees whatever the target serves. The repo's `CLAUDE.md`
    names its real data and the instances already running.
  - A dev deployment, never prod, and only after the owner confirms
    it holds no copied user data and its credentials reach nothing
    shared with prod. Its data reaches the model like a local
    target's; if either is unknown, don't scan it.
  - Code, as a fresh copy of the commit under test, holding only
    tracked files. For a full scan, `git archive <commit> | tar -x -C
    <empty dir>`. A diff scan needs Git history (Strix skips a folder
    that isn't a repository), so use `git clone --no-local <repo>
    <empty dir>`, then `git -C <dir> checkout --detach <commit>`; the
    history goes to the model too, so step 3's gitleaks history scan
    must be clean first. Strix mounts the target writable and sends
    its files to the model, so never the main checkout, uncommitted
    work or a worktree made by `noemeo-worktree` (it copies `.env`
    files in). Before the run, confirm the folder holds no `.env*` or
    other secret files.
- **Out of scope**, said in `--instruction`: third-party services the
  target calls (model providers, payment processors, identity
  providers), denial of service, load or flood tests, and endpoints
  that spend money per request (model calls, payments) unless a test
  account caps them. This is only an instruction to the model: the
  sandbox can still reach the network, so the worst case is calls to a
  third party. Prefer targets whose outbound calls go to test modes.
- **Results** go to `strix_runs/` outside every repo. They hold working
  exploits: never commit them, post them in an issue or PR, or copy
  them anywhere public. The report keeps severity, location and a
  one-line abuse path; the exploit stays in the run folder.

## Running it

The owner installs the CLI (`pipx install strix-agent`) and Docker
must be running (`docker info`). The owner has already exported
`LLM_API_KEY` in that shell. The command, from a directory outside
every repo:

```bash
(
  d=$(mktemp -d)  # private (0700); removed however the run ends
  trap 'rm -rf "$d"' EXIT INT TERM
  printf '{"env":{}}\n' > "$d/strix-config.json"
  STRIX_LLM=anthropic/<model> STRIX_TELEMETRY=0 \
    strix -n -m quick --max-budget 3 \
    --config "$d/strix-config.json" \
    -t <code copy> \
    -t <dev URL or local URL> \
    --scope-mode full \
    --instruction-file <scope file>
)
```

Strix refuses a `--config` file that doesn't exist or isn't a JSON
object with an `env` object, hence the `printf`.

Each target gets its own `-t`; drop the line a run doesn't cover.
That is a release scan. After a change, use the cloned copy and
replace `--scope-mode full` with
`--scope-mode diff --diff-base <base>`.

The scope file gives credentials of a test account if any, the focus
and what is out of scope; it cannot add a target. Write it in the
session's scratchpad, never in a repo: it is the only file this stage
writes.

## Reading the results

- Exit code `2`: findings. `0`: none in what was analysed. `1`: the
  run failed. A `0` is not full coverage. Check `run.json`: a
  `stopped` status or a cost at the budget means it ended early. Say
  so under **Not checked**.
- Read `penetration_test_report.md`, then each file in
  `vulnerabilities/`. Triage every finding like a scanner hit (step 4):
  a PoC proves the target can be exploited, not that real users are
  exposed. Map it to this skill's severities and its report table.
- Every finding that stays gets a hermetic regression test from
  `noemeo-test-engineer` once it is fixed. The test reproduces the
  attack without Strix, live calls or the exploit's real data.
