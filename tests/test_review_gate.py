"""Which Bash commands review_gate.py treats as opening a PR.

Run: python3 -m unittest discover tests

The gate fails closed: a missed real `gh pr create` lets an unreviewed PR
through, a false match only costs a denial. So RUNS is the list that must
never shrink; SKIPS holds the everyday mentions the gate exists to let pass.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOKS = Path(__file__).resolve().parent.parent / "hooks"
sys.dont_write_bytecode = True
sys.path.insert(0, str(HOOKS))
from review_gate import _pr_create_args  # noqa: E402

G = "gh pr " + "create"  # split so this file's own text never trips a gate

RUNS = {
    "plain": f"{G} --base main --title x",
    "after push, body heredoc": f"git push -u origin b 2>&1 | tail -2 && {G} --base main --body-file - <<'EOF'\nbody mentions {G}\nEOF",
    "cd first": f"cd /tmp/x && {G} -B dev",
    "env prefix": f"GH_TOKEN=abc {G} --base=main",
    "after newline": f"echo hi\n{G} --base main",
    "after a heredoc": f"git commit -F - <<'EOF'\nmsg\nEOF\n{G} --base main",
    "bash -c": f"bash -c '{G} --base main'",
    "bash -lc": f"bash -lc '{G} --base main'",
    "bash -o pipefail -c": f"bash -o pipefail -c '{G} --base main'",
    "bash --login -c": f"bash --login -c '{G} --base main'",
    "/bin/bash -c": f"/bin/bash -c '{G} --base main'",
    "eval": f"eval {G} --base main",
    "substitution": f"url=$({G} --base main --fill)",
    "substitution in dq": f'URL="$({G} --base main --fill)"',
    "nested quotes in dq substitution": f'PR="$(cd "$R" && {G} --base main --fill)"',
    "backticks": f"`{G} --fill`",
    "subshell": f"( {G} )",
    "if/then": f"if git push; then {G} --base main; fi",
    "for/do": f"for b in x; do {G} --head $b; done",
    "timeout wrapper": f"timeout 30 {G} -R o/r --base dev",
    "absolute path": f"/opt/homebrew/bin/{G} --base main",
    "quoted gh": '"gh" pr ' + "create --base main",
    "gh pr new alias": "gh pr new --base main --fill",
    "gh.exe": "gh.exe pr " + "create --base main",
    "heredoc piped to bash": f"cat <<'EOF' | bash\n{G} --base main\nEOF",
    "python heredoc": f"python3 - <<'EOF'\nimport subprocess\nsubprocess.run('{G} --fill', shell=True)\nEOF",
    "python -c": f"python3 -c \"import os; os.system('{G} --fill')\"",
    "script written then run": f"cat > /tmp/pr.sh <<'EOF'\n{G} --fill\nEOF\nbash /tmp/pr.sh",
    "script run by path": f"cat > pr.sh <<'EOF'\n{G} --fill\nEOF\n./pr.sh",
    "variable as command": f"CMD='{G} --fill'; $CMD",
    "here-string is not a heredoc": f'cat <<< "EOF"\n{G} --base main',
    "arithmetic shift is not a heredoc": f"echo $((1<<2))\n{G} --base main",
    "comment with apostrophe": f"git push -u origin HEAD  # don't forget\n{G} --title 'Fix gate' --base main",
    "comment with heredoc operator": f"git push # body via <<EOF later\n{G} --base main --fill\nEOF",
    "ANSI-C quote with escaped quote": f"echo $'don\\'t'; {G} --base main; echo 'x'",
    "unterminated quote": f"echo 'unbalanced && {G}",
    "awk system()": f"awk 'BEGIN{{system(\"{G} --fill\")}}'",
    "make recipe": f"make -f - <<'EOF'\npr:\n\t{G} --fill\nEOF",
    "trap": f"trap '{G} --fill' EXIT; git push",
    "xargs sh -c": f"echo b | xargs -I{{}} sh -c '{G} --head {{}}'",
    "git alias": f"git -c alias.p='!{G} --fill' p",
    "backticks in dq": f'X="`{G} --fill`"',
    "quoted $SHELL -c": f'"$SHELL" -c \'{G} --base main\'',
    "piped to quoted $SHELL": f'echo \'{G} --fill\' | "$SHELL"',
    "quoted shell path": f'"/bin/bash" -c \'{G} --base main\'',
    "single-quoted bash": f"'bash' -c '{G} --base main'",
    "git rebase --exec": f"git rebase -x '{G} --fill' main",
    "pwsh -c": f"pwsh -c '{G} --fill'",
    "VAR=value then quoted bash": f"x=1 \"bash\" -c '{G} --base main'",
}

SKIPS = {
    "commit -m": f"git commit -m 'allow {G} again'",
    "commit -m with apostrophe": f"git commit -m \"don't allow {G} yet\"",
    "commit -F heredoc": f"git commit -q -F - <<'EOF'\nreview_gate then allowed {G}\nEOF",
    "commit -F unquoted heredoc": f"git commit -F - <<EOF\nthen {G}\nEOF",
    "heredoc message with apostrophe": f"git commit -F - <<'EOF'\nDon't allow {G} yet\nEOF",
    "apostrophe on a later line": f"git commit -F - <<'EOF'\nGate: allow {G}\n\nIt's fine.\nEOF",
    "quoted string in a written file": f"cat > f.py <<'EOF'\nPR='{G}'\nEOF",
    "multi-line -m with apostrophes": f"git commit -m \"Gate: allow {G}\n\nIt's fine, isn't it\"",
    "file written by heredoc": f"cat > notes.md <<'EOF'\nrun {G} later\nEOF",
    "grep": f"grep -rn '{G}' hooks/",
    "echo dq": f'echo "{G}"',
    "other gh pr command": "gh pr view 3",
    "nothing": "ls",
    "comment without later quotes": "git add -A # stage it's all\ngit commit -m 'x'",
    "runner words only inside the message": f"git commit -m 'open source env: {G}'",
}

BASES = {
    f"{G} --base dev": "dev",
    f"{G} -B dev --fill": "dev",
    f"{G} --base=dev": "dev",
    f"{G} --title Fix#12 --base dev": "dev",
    f"bash -c '{G} --base dev'": "dev",
}


class Detection(unittest.TestCase):
    def test_real_invocations_count(self):
        for name, command in RUNS.items():
            with self.subTest(name):
                self.assertIsNotNone(_pr_create_args(command), command)

    def test_inert_mentions_pass(self):
        for name, command in SKIPS.items():
            with self.subTest(name):
                self.assertIsNone(_pr_create_args(command), command)


class EndToEnd(unittest.TestCase):
    """The hook as Claude Code runs it, in a scratch repo with no review."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.repo = root / "w"

        def git(*args, cwd=root):
            subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)

        git("init", "-q", "--bare", "origin.git")
        git("init", "-q", "-b", "main", "w")
        ident = ["-c", "user.email=t@example.com", "-c", "user.name=t"]
        git(*ident, "commit", "-q", "--allow-empty", "-m", "init", cwd=self.repo)
        git("remote", "add", "origin", str(root / "origin.git"), cwd=self.repo)
        git("push", "-q", "-u", "origin", "main", cwd=self.repo)
        git("remote", "set-head", "origin", "main", cwd=self.repo)
        git("switch", "-q", "-c", "feat", cwd=self.repo)
        (self.repo / "f").write_text("x\n")

    def tearDown(self):
        self.tmp.cleanup()

    def gate(self, command: str) -> str:
        event = {"tool_name": "Bash", "cwd": str(self.repo), "tool_input": {"command": command}}
        out = subprocess.run(
            [sys.executable, str(HOOKS / "review_gate.py")],
            input=json.dumps(event),
            capture_output=True,
            text=True,
            check=True,
        )
        return "deny" if '"deny"' in out.stdout else "allow"

    def test_unreviewed_pr_is_denied(self):
        self.assertEqual(self.gate(f"git push && {G} --base main"), "deny")

    def test_base_is_read_from_the_invocation(self):
        from review_gate import _repo_and_base

        for command, base in BASES.items():
            with self.subTest(command):
                _, got = _repo_and_base(command, _pr_create_args(command), self.repo)
                self.assertEqual(got, f"origin/{base}")

    def test_commit_message_naming_it_is_allowed(self):
        self.assertEqual(self.gate(f"git commit -F - <<'EOF'\nthen {G}\nEOF"), "allow")


def decision(repo: Path, rel: str, id: str, **fields: str) -> None:
    """A decision record under `repo`; extra fields are raw `key: value` text."""
    values = {"id": id, "kind": "policy", "status": "accepted", "binding": "true",
              "summary": f"Summary of {id}", **fields}
    front = "\n".join(f"{k}: {v}" for k, v in values.items())
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\n{front}\n---\n# Record {id}\n\n## How to apply\nDo {id}.\n")


class DecisionLint(unittest.TestCase):
    """The gate also lints decisions, in a repo that lists `decision_roots`.

    The repo is the scratch repo of EndToEnd; a Ready review is recorded for
    its exact state the way the reviewer hook records one.
    """

    setUp = EndToEnd.setUp
    tearDown = EndToEnd.tearDown

    def config(self, cfg, repo=None):
        repo = repo or self.repo
        (repo / ".claude").mkdir(exist_ok=True)
        (repo / ".claude" / "noemeo-guard.json").write_text(json.dumps(cfg))

    def ready(self, repo=None):
        from review_state import record

        self.assertTrue(record(repo or self.repo, "Ready", "ok"))

    def run_gate(self, hooks=HOOKS, cwd=None, args="--base main"):
        event = {"tool_name": "Bash", "cwd": str(cwd or self.repo),
                 "tool_input": {"command": f"{G} {args}"}}
        done = subprocess.run([sys.executable, str(hooks / "review_gate.py")], input=json.dumps(event),
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done

    def assertDenied(self, done, *texts):
        out = json.loads(done.stdout)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")
        for text in texts:
            self.assertIn(text, out["permissionDecisionReason"])
        return out["permissionDecisionReason"]

    def assertAllowed(self, done):
        self.assertNotIn('"deny"', done.stdout)

    def duplicates_inside(self):
        self.config({"decision_roots": ["docs/decisions"]})
        decision(self.repo, "docs/decisions/a.md", "acme-dup")
        decision(self.repo, "docs/decisions/b.md", "acme-dup")

    def test_lint_error_inside_the_repo_denies_even_with_a_ready_review(self):
        self.duplicates_inside()
        self.ready()
        reason = self.assertDenied(self.run_gate(), "Decision lint failed in", "error:", "acme-dup",
                                   "Fix these before opening the PR")
        self.assertNotIn("No noemeo-code-reviewer review", reason)

    def test_lint_error_denies_when_there_is_no_review_yet(self):
        self.duplicates_inside()
        self.assertDenied(self.run_gate(), "Decision lint failed in", "acme-dup")

    def test_a_clean_repo_with_decision_roots_is_allowed_after_a_ready_review(self):
        self.config({"decision_roots": ["docs/decisions"]})
        decision(self.repo, "docs/decisions/ok.md", "acme-ok")
        self.ready()
        done = self.run_gate()
        self.assertEqual(done.stdout, "")

    def test_lint_warnings_alone_do_not_deny(self):
        self.config({"decision_roots": ["docs/decisions"]})
        decision(self.repo, "docs/decisions/ok.md", "acme-ok")
        decision(self.repo, "docs/decisions/nosum.md", "acme-nosum", summary='""')
        self.ready()
        self.assertEqual(self.run_gate().stdout, "")

    def test_dead_glob_warnings_do_not_deny(self):
        self.config({"decision_roots": ["docs/decisions"]})
        decision(self.repo, "docs/decisions/one.md", "acme-one", paths="[\"f\", \"ghost/**\"]")
        decision(self.repo, "docs/decisions/all.md", "acme-all", paths="[\"ghost/**\"]")
        for name, repo in (("star", '"*"'), ("named", "widgets")):  # `repo` is decision()'s own name
            decision(self.repo, f"docs/decisions/{name}.md", f"acme-{name}", paths='["ghost/**"]')
            path = self.repo / f"docs/decisions/{name}.md"
            path.write_text(path.read_text().replace("paths:", f"repo: {repo}\npaths:", 1))
        sibling = self.repo.parent / "widgets"
        sibling.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=sibling, check=True, capture_output=True)
        self.ready()
        self.assertEqual(self.run_gate().stdout, "")

    def test_the_gate_does_not_list_sibling_checkouts(self):
        """A hook that times out fails open, so the gate skips the path check,
        which runs `git ls-files` in every sibling checkout."""
        self.config({"decision_roots": ["docs/decisions"]})
        decision(self.repo, "docs/decisions/star.md", "acme-star", paths='["ghost/**"]')
        path = self.repo / "docs/decisions/star.md"
        path.write_text(path.read_text().replace("paths:", 'repo: "*"\npaths:', 1))
        sibling = self.repo.parent / "widgets"
        sibling.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=sibling, check=True, capture_output=True)
        self.ready()
        shim_dir = self.repo.parent / "shim"
        shim_dir.mkdir()
        log = self.repo.parent / "git.log"
        shim = shim_dir / "git"
        shim.write_text(f'#!/bin/sh\necho "$@" >> "{log}"\nexec "{shutil.which("git")}" "$@"\n')
        shim.chmod(0o755)
        event = {"tool_name": "Bash", "cwd": str(self.repo),
                 "tool_input": {"command": f"{G} --base main"}}
        env = dict(os.environ, PATH=f"{shim_dir}{os.pathsep}{os.environ['PATH']}")
        done = subprocess.run([sys.executable, str(HOOKS / "review_gate.py")], input=json.dumps(event),
                              capture_output=True, text=True, env=env)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout, "")
        calls = log.read_text() if log.exists() else ""
        self.assertTrue(calls, "the shim saw no Git calls, so it proves nothing")
        self.assertNotIn("widgets", calls)  # the sibling's folder name, however the path is spelled

    def test_no_decision_roots_means_no_lint(self):
        decision(self.repo, "docs/decisions/a.md", "acme-dup")
        decision(self.repo, "docs/decisions/b.md", "acme-dup")
        self.ready()
        self.assertEqual(self.run_gate().stdout, "")  # no config at all
        self.config({"aws_profiles": []})
        self.ready()
        self.assertEqual(self.run_gate().stdout, "")  # config without decision_roots

    def test_an_error_outside_the_repo_does_not_deny_and_gives_one_notice(self):
        widget = self.repo.parent / "widget"
        self.config({"decision_roots": ["../widget/decisions"]})
        decision(widget, "decisions/a.md", "widget-dup")
        decision(widget, "decisions/b.md", "widget-dup")
        self.ready()
        done = self.run_gate()
        self.assertAllowed(done)
        lines = [ln for ln in done.stdout.splitlines() if ln.strip()]
        self.assertEqual(len(lines), 1, done.stdout)
        notice = json.loads(lines[0])["systemMessage"]
        self.assertIn("../widget/decisions", notice)

    def test_an_outside_error_is_not_noticed_when_the_review_is_missing_it_is_the_review_that_denies(self):
        self.config({"decision_roots": ["../widget/decisions"]})
        decision(self.repo.parent / "widget", "decisions/a.md", "widget-dup")
        decision(self.repo.parent / "widget", "decisions/b.md", "widget-dup")
        reason = self.assertDenied(self.run_gate(), "No noemeo-code-reviewer review")
        self.assertNotIn("Decision lint failed", reason)

    def test_an_error_in_a_sibling_root_from_a_nested_worktree_names_the_configured_root(self):
        wt = self.repo.parent / ".worktrees" / "w" / "wt"
        wt.parent.mkdir(parents=True)
        subprocess.run(["git", "-C", str(self.repo), "worktree", "add", "-q", "--detach", str(wt)],
                       check=True, capture_output=True)
        self.config({"decision_roots": ["../shared/decisions"]}, wt)
        shared = self.repo.parent / "shared"  # beside the main checkout only
        decision(shared, "decisions/a.md", "shared-dup")
        decision(shared, "decisions/b.md", "shared-dup")
        self.ready(wt)
        done = self.run_gate(cwd=wt)
        self.assertAllowed(done)
        lines = [ln for ln in done.stdout.splitlines() if ln.strip()]
        self.assertEqual(len(lines), 1, done.stdout)
        self.assertIn("(../shared/decisions)", json.loads(lines[0])["systemMessage"])

    def test_an_error_inside_the_repo_still_denies_beside_an_outside_root(self):
        self.config({"decision_roots": ["docs/decisions", "../widget/decisions"]})
        decision(self.repo, "docs/decisions/a.md", "acme-dup")
        decision(self.repo, "docs/decisions/b.md", "acme-dup")
        decision(self.repo.parent / "widget", "decisions/c.md", "widget-ok")
        self.ready()
        self.assertDenied(self.run_gate(), "acme-dup")

    def test_an_internal_lint_failure_does_not_deny(self):
        broken = self.repo.parent / "hooks-broken"
        broken.mkdir()
        for name in ("review_gate.py", "review_state.py", "pyfloor.py"):
            (broken / name).write_text((HOOKS / name).read_text())
        (broken / "decisions.py").write_text(
            "def load(project):\n    raise RuntimeError('boom')\n"
        )
        self.duplicates_inside()
        self.ready()
        done = self.run_gate(broken)
        self.assertAllowed(done)
        self.assertIn("Decision lint failed internally", json.loads(done.stdout)["systemMessage"])

    def test_lint_error_denies_even_when_the_base_is_unknown(self):
        lone = self.repo.parent / "lone"  # no remote: no base to review against
        lone.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(lone)], check=True, capture_output=True)
        self.config({"decision_roots": ["docs/decisions"]}, lone)
        decision(lone, "docs/decisions/a.md", "acme-dup")
        decision(lone, "docs/decisions/b.md", "acme-dup")
        self.assertDenied(self.run_gate(cwd=lone, args="--fill"), "Decision lint failed in", "acme-dup")

    def test_no_base_and_a_clean_repo_is_still_allowed(self):
        lone = self.repo.parent / "lone"
        lone.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(lone)], check=True, capture_output=True)
        self.config({"decision_roots": ["docs/decisions"]}, lone)
        decision(lone, "docs/decisions/ok.md", "acme-ok")
        self.assertEqual(self.run_gate(cwd=lone, args="--fill").stdout, "")

    def outside_duplicates(self):
        widget = self.repo.parent / "widget"
        self.config({"decision_roots": ["../widget/decisions"]})
        decision(widget, "decisions/a.md", "widget-dup")
        decision(widget, "decisions/b.md", "widget-dup")

    def test_a_root_inside_the_repo_that_is_a_symlink_outside_it_denies(self):
        ext = self.repo.parent / "ext"
        decision(ext, "a.md", "ext-dup")
        decision(ext, "b.md", "ext-dup")
        (self.repo / "decs").symlink_to("../ext")
        self.config({"decision_roots": ["decs"]})
        self.ready()
        self.assertDenied(self.run_gate(), "Decision lint failed in", "ext-dup")

    def test_the_outside_notice_is_printed_when_the_base_is_unknown(self):
        lone = self.repo.parent / "lone"
        lone.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(lone)], check=True, capture_output=True)
        self.config({"decision_roots": ["../widget/decisions"]}, lone)
        decision(self.repo.parent / "widget", "decisions/a.md", "widget-dup")
        decision(self.repo.parent / "widget", "decisions/b.md", "widget-dup")
        done = self.run_gate(cwd=lone, args="--fill")
        self.assertAllowed(done)
        self.assertIn("../widget/decisions", json.loads(done.stdout)["systemMessage"])

    def test_the_outside_notice_is_appended_when_there_is_no_review(self):
        self.outside_duplicates()
        reason = self.assertDenied(self.run_gate(), "No noemeo-code-reviewer review")
        self.assertIn("Decision lint: errors in decision roots outside this repo (../widget/decisions)", reason)
        self.assertTrue(reason.rstrip().endswith("in their repo."))

    def test_the_outside_notice_is_appended_when_the_review_is_not_ready(self):
        from review_state import record

        self.outside_duplicates()
        self.assertTrue(record(self.repo, "Not ready", "needs work"))
        reason = self.assertDenied(self.run_gate(), "Not ready", "needs work")
        self.assertIn("(../widget/decisions)", reason)

    def test_a_denial_without_outside_errors_carries_no_notice(self):
        reason = self.assertDenied(self.run_gate(), "No noemeo-code-reviewer review")
        self.assertNotIn("Decision lint", reason)

    def with_superseded(self, root="docs/decisions", base=None):
        base = base or self.repo
        decision(base, f"{root}/old.md", "acme-old", status="superseded")
        decision(base, f"{root}/new.md", "acme-new", supersedes='["acme-old"]')

    def test_a_superseded_reference_in_claude_md_denies(self):
        self.config({"decision_roots": ["docs/decisions"]})
        self.with_superseded()
        (self.repo / "CLAUDE.md").write_text("# Acme\nSee acme-old.\n")
        self.ready()
        self.assertDenied(
            self.run_gate(),
            "CLAUDE.md:2: refers to acme-old, which is superseded; superseded by acme-new")

    def test_a_superseded_reference_in_agents_md_denies_when_the_decisions_live_outside(self):
        self.config({"decision_roots": ["../widget/decisions"]})
        self.with_superseded("decisions", self.repo.parent / "widget")
        (self.repo / "AGENTS.md").write_text("acme-old\n")
        self.ready()
        self.assertDenied(self.run_gate(), "AGENTS.md:1: refers to acme-old")

    def test_a_reference_that_only_warns_does_not_deny(self):
        self.config({"decision_roots": ["docs/decisions"]})
        decision(self.repo, "docs/decisions/p.md", "acme-prop", status="proposed")
        (self.repo / "CLAUDE.md").write_text("acme-prop and decision 0008\n")
        self.ready()
        self.assertEqual(self.run_gate().stdout, "")

    def test_no_decision_roots_means_instruction_files_are_not_linted(self):
        self.with_superseded()
        (self.repo / "CLAUDE.md").write_text("acme-old\n")
        self.ready()
        self.assertEqual(self.run_gate().stdout, "")


class StopRemoved(unittest.TestCase):
    """No hook runs tests any more: the plugin registers no Stop event."""

    def test_hooks_json_has_no_stop_event(self):
        hooks = json.loads((HOOKS / "hooks.json").read_text())["hooks"]
        self.assertNotIn("Stop", hooks)

    def test_no_hook_command_mentions_the_removed_scripts(self):
        hooks = json.loads((HOOKS / "hooks.json").read_text())["hooks"]
        commands = [h["command"] for entries in hooks.values() for e in entries for h in e["hooks"]]
        for name in ("stop_tests.py", "touched.py"):
            self.assertFalse([c for c in commands if name in c], name)

    def test_every_hook_command_names_an_existing_file(self):
        hooks = json.loads((HOOKS / "hooks.json").read_text())["hooks"]
        for event, entries in hooks.items():
            for entry in entries:
                for h in entry["hooks"]:
                    script = h["command"].replace('"${CLAUDE_PLUGIN_ROOT}"/', "").split()[0]
                    self.assertTrue((HOOKS.parent / script).is_file(), f"{event}: {h['command']}")


if __name__ == "__main__":
    unittest.main()
