"""hooks/touched.py: the PreToolUse hook that marks a session as having
possibly changed its repo, so the Stop hook runs tests only for it.

Run: python3 -m unittest discover tests

Runs the hook as Claude Code does (JSON on stdin, CLAUDE_PROJECT_DIR in
the environment) against throwaway git repos; nothing leaves the machine.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / "hooks" / "touched.py"
HOOKS_JSON = ROOT / "hooks" / "hooks.json"

sys.path.insert(0, str(ROOT / "hooks"))
import touched  # noqa: E402


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


class Fixture(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.locked: list[Path] = []
        self.root = Path(self._tmp.name).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        git(self.repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "init")

    def tearDown(self) -> None:
        for d in self.locked:
            d.chmod(0o755)

    def gitdir(self, repo: Path | None = None) -> Path:
        return Path(git(repo or self.repo, "rev-parse", "--absolute-git-dir"))

    def touched_dir(self, repo: Path | None = None) -> Path:
        return self.gitdir(repo) / "claude-touched"

    def fire(self, tool: str, tool_input: dict, session_id: str | None = "s1",
             project: Path | None = None, cwd: Path | None = None):
        event = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input,
                 "cwd": str(cwd or project or self.repo)}
        if session_id is not None:
            event["session_id"] = session_id
        env = dict(os.environ, CLAUDE_PROJECT_DIR=str(project or self.repo))
        return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event),
                              capture_output=True, text=True, env=env, cwd=project or self.repo)

    def marked(self, session_id: str = "s1", repo: Path | None = None) -> bool:
        return (self.touched_dir(repo) / session_id).exists()


class Marking(Fixture):
    def test_file_tools_mark_the_session(self) -> None:
        for tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
            with self.subTest(tool=tool):
                sid = f"sess-{tool}"
                done = self.fire(tool, {"file_path": str(self.repo / "a.py")}, session_id=sid)
                self.assertEqual((done.returncode, done.stdout), (0, ""))
                self.assertTrue(self.marked(sid))

    def test_a_mutating_bash_command_marks_the_session(self) -> None:
        self.fire("Bash", {"command": "sed -i s/a/b/ f.py"})
        self.assertTrue(self.marked())

    def test_a_read_only_bash_command_does_not_mark(self) -> None:
        done = self.fire("Bash", {"command": "git status --short && ls -la"})
        self.assertEqual((done.returncode, done.stdout), (0, ""))
        self.assertFalse(self.marked())

    def test_other_tools_do_not_mark(self) -> None:
        for tool in ("Read", "Grep", "Glob", "WebFetch", "Task"):
            with self.subTest(tool=tool):
                self.fire(tool, {"file_path": "x", "command": "rm -rf x"})
        self.assertFalse(self.touched_dir().exists())

    def test_an_event_without_a_session_id_marks_nothing(self) -> None:
        self.fire("Write", {"file_path": "a.py"}, session_id=None)
        self.fire("Write", {"file_path": "a.py"}, session_id="")
        self.assertFalse(self.touched_dir().exists())

    def test_outside_a_git_repo_nothing_is_written_and_the_tool_is_not_denied(self) -> None:
        plain = self.root / "plain"
        plain.mkdir()
        done = self.fire("Write", {"file_path": "a.py"}, project=plain)
        self.assertEqual((done.returncode, done.stdout), (0, ""))
        self.assertEqual(list(plain.iterdir()), [])

    def test_the_project_dir_decides_the_repo_not_the_tools_cwd(self) -> None:
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        self.fire("Write", {"file_path": "a.py"}, project=self.repo, cwd=elsewhere)
        self.assertTrue(self.marked())

    def test_falls_back_to_the_event_cwd_without_a_project_dir(self) -> None:
        event = {"session_id": "s1", "tool_name": "Write", "tool_input": {}, "cwd": str(self.repo)}
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
        subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event), env=env, check=True,
                       capture_output=True, text=True)
        self.assertTrue(self.marked())

    def test_a_linked_worktree_is_marked_in_its_own_git_dir(self) -> None:
        wt = self.root / "wt"
        git(self.repo, "worktree", "add", "-q", "--detach", str(wt))
        self.fire("Write", {"file_path": "a.py"}, project=wt)
        self.assertTrue(self.marked(repo=wt))
        self.assertNotEqual(self.gitdir(wt), self.gitdir(self.repo))
        self.assertFalse(self.marked(repo=self.repo))

    def test_a_session_id_cannot_escape_the_marker_directory(self) -> None:
        self.fire("Write", {"file_path": "a.py"}, session_id="first")  # claude-touched/ exists now
        before = {p for p in self.root.rglob("*")}
        for sid in ("../../escape", "a/b", "..", ".", "/abs/path", "..hidden"):
            with self.subTest(sid=sid):
                done = self.fire("Write", {"file_path": "a.py"}, session_id=sid)
                self.assertEqual(done.returncode, 0)
        base = self.touched_dir()
        created = {p for p in self.root.rglob("*")} - before
        self.assertTrue(created)
        for path in created:
            self.assertTrue(path == base or base in path.parents, f"outside claude-touched: {path}")
        self.assertTrue(all(p.is_file() for p in base.iterdir()))
        self.assertEqual(len(list(base.iterdir())), 1 + 5)  # one file per distinct sanitized id

    def test_marker_helper_is_the_file_the_hook_writes(self) -> None:
        self.fire("Write", {"file_path": "a.py"}, session_id="abc-123_x.y")
        self.assertTrue(touched.marker(self.gitdir(), "abc-123_x.y").exists())

    def test_an_internal_failure_exits_zero_with_nothing_on_stdout(self) -> None:
        gitdir = self.gitdir()
        gitdir.chmod(0o555)
        self.locked.append(gitdir)
        if os.access(gitdir, os.W_OK):
            self.skipTest("directory permissions not enforced (root?)")
        done = self.fire("Write", {"file_path": "a.py"})
        self.assertEqual((done.returncode, done.stdout), (0, ""))
        self.assertIn("touched.py", done.stderr)
        self.assertEqual(len(done.stderr.strip().splitlines()), 1)

    def test_malformed_input_exits_zero_with_nothing_on_stdout(self) -> None:
        done = subprocess.run([sys.executable, str(HOOK)], input="{not json", capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stdout), (0, ""))


class BashReadOnly(unittest.TestCase):
    READ_ONLY = [
        "ls", "ls -la src", "pwd", "cat README.md", "head -n 5 a.txt", "grep -rn foo src",
        "rg foo", "wc -l a.txt", "echo hi", "git status", "git status --short",
        "git log --oneline -5", "git diff HEAD", "git show HEAD:a.py", "git blame a.py",
        "git ls-files", "git rev-parse --show-toplevel", "git -C dir log",
        "git branch", "git branch -a", "git branch --show-current", "git branch --list 'x*'",
        "git stash list", "git worktree list", "git remote -v",
        "gh pr view 5", "gh pr list", "gh issue view 3", "gh pr checks 5",
        "find . -name '*.py'", "find src -type f -newer a",
        "ls && git status", "git status; git log -1", "git log | head -3",
        "ls 2>&1", "ls > /dev/null", "ls >/dev/null 2>&1", "grep foo a.txt 2>/dev/null",
        "ls\npwd\ngit status", "cd src && ls", "cat a.txt | sort | uniq -c",
        "", "   ",
    ]
    MUTATING = [
        "rm a.txt", "touch a", "mkdir d", "mv a b", "cp a b", "python3 script.py",
        "pytest", "npm install", "make", "git add .", "git commit -m x", "git checkout main",
        "git push", "git reset --hard", "git clean -fd", "git stash", "git stash pop",
        "git stash push -u", "git branch -D x", "git branch -d x", "git branch -m old new",
        "git branch newbranch", "git worktree add ../w", "git remote add o url", "git fetch",
        "git merge x", "git rebase main", "git -C dir commit -m x", "git config user.name x",
        "sed -i s/a/b/ f", "sed -i.bak s/a/b/ f", "tee out.txt", "ls | tee out.txt",
        "ls | xargs rm", "echo hi | xargs touch", "cat a | xargs -I{} mv {} d",
        "find . -exec rm {} ;", "find . -delete", "find . -name x -execdir rm {} +",
        "find . -fprint out.txt", "gh pr create", "gh pr merge 5", "gh issue create",
        "gh api -X POST x", "ls > out.txt", "ls >> out.txt", "echo hi > f", "echo hi>f",
        "cat a &> out", "ls 2> err.txt", "ls >| f",
        "ls; rm a", "ls && rm a", "ls || touch a", "git status | tee f", "git status & rm a",
        "ls\nrm a", "ls\ntouch a\npwd", "cd d && make", "(rm a)",
        "echo $(rm a)", "echo `rm a`", "cat <(rm a)", "cat <<EOF\nhi\nEOF", "cat > f <<EOF\nhi\nEOF",
        "echo 'unterminated", "FOO=1 ls", "FOO=1 rm a", "env rm a", "sudo ls", "bash -c 'ls'",
        "curl http://x", "awk '{print}' f",
    ]
    # Read-only commands that can still write a file or run a program through
    # an option; touched.py's list lets them through today (reported as gaps).
    WRITE_VIA_OPTION = [
        "sort -o out in", "uniq in out", "tree -o out", "git diff --output=out",
        "git log --output=out", "git show --output=out", "rg --pre ./script foo",
        # found in review: >&FILE, abbreviated long options, git hooks and programs
        "echo hi >& out.txt", "echo hi >&out.txt", "ls 2>&out",
        "sort --out=f a", "sort --o=f a", "tree --o f", "sort --compress-program=sh a",
        "git -c core.fsmonitor='touch x' status", "git -c core.pager=cat log", "git --git-dir log commit -m x",
        "git grep -O'cmd' x", "git diff --ext-diff", "file -C -m x",
    ]
    # Descriptor duplication and closing write no file.
    STILL_READ_ONLY = ["ls 2>&1", "ls >&2", "ls 2>&-", "git --no-pager log", "git -C dir -P diff"]

    def test_descriptor_duplication_and_pager_switches_stay_read_only(self) -> None:
        for command in self.STILL_READ_ONLY:
            with self.subTest(command=command):
                self.assertTrue(touched.bash_is_read_only(command))

    def test_read_only_commands_do_not_mark(self) -> None:
        for command in self.READ_ONLY:
            with self.subTest(command=command):
                self.assertTrue(touched.bash_is_read_only(command))

    def test_anything_that_may_write_or_is_unknown_marks(self) -> None:
        for command in self.MUTATING:
            with self.subTest(command=command):
                self.assertFalse(touched.bash_is_read_only(command))

    def test_options_that_make_a_read_only_command_write_a_file_mark(self) -> None:
        for command in self.WRITE_VIA_OPTION:
            with self.subTest(command=command):
                self.assertFalse(touched.bash_is_read_only(command))


class Registration(unittest.TestCase):
    def test_hooks_json_runs_touched_before_every_edit_and_bash_command(self) -> None:
        pre = json.loads(HOOKS_JSON.read_text())["hooks"]["PreToolUse"]
        found = [e["matcher"] for e in pre if any(h["command"].endswith("/hooks/touched.py") for h in e["hooks"])]
        self.assertEqual(found, ["Bash|Edit|Write|MultiEdit|NotebookEdit"])

    def test_every_hook_command_names_an_existing_file(self) -> None:
        hooks = json.loads(HOOKS_JSON.read_text())["hooks"]
        for entries in hooks.values():
            for entry in entries:
                for h in entry["hooks"]:
                    script = h["command"].replace('"${CLAUDE_PLUGIN_ROOT}"/', "").split()[0]
                    path = ROOT / script
                    self.assertTrue(path.is_file(), h["command"])


if __name__ == "__main__":
    unittest.main()
