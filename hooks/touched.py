#!/usr/bin/env python3
"""PreToolUse (Bash and the file tools): records that this session may
have changed the session's repo, so the Stop hook runs tests only for a
session that did.

The checkout's working tree is shared: without this, a session that only
read or answered questions saw another session's edits as a change, ran
the tests and was blocked on that session's half-finished work.

Every Edit, Write, MultiEdit or NotebookEdit marks. A Bash command marks
unless every command in it is on a short read-only list (git status,
log, diff and the like, ls, cat, grep, find without -exec or -delete,
gh ... view/list) and it writes no file by redirection. Anything the
list can't vouch for -- an unknown program, a substitution, a heredoc,
an unparseable line -- marks: in doubt the tests run.

The mark is a file per session under the repo's git dir
(claude-touched/<session_id>); stop_tests.py removes it after a green
run. Marking never denies a tool: a failure is a stderr line only.
"""

import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pyfloor  # noqa: E402

pyfloor.check("open", "touched.py")  # before anything that needs 3.12

FILE_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
SEPARATORS = {";", "&&", "||", "|", "&", "|&", "(", ")"}
REDIRECTS = {">", ">>", ">|", "&>", "&>>"}
READ_ONLY = {
    "cat", "cd", "cut", "diff", "du", "echo", "grep", "head", "jq",
    "ls", "pwd", "realpath", "rg", "sort", "stat", "tail", "tree", "uniq",
    "wc", "which",
}
GIT_READ_ONLY = {
    "blame", "cat-file", "describe", "diff", "grep", "log", "ls-files",
    "rev-parse", "shortlog", "show", "status",
}
FIND_WRITES = {"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls"}
GH_READS = {"view", "list", "status", "diff", "checks"}


def marker(git_dir: Path, session_id: str) -> Path:
    # A session id names one file: nothing that could climb out of the dir.
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", session_id).lstrip(".") or "_"
    return git_dir / "claude-touched" / safe


def _git_ok(args: list[str]) -> bool:
    # Only -C DIR and pager switches may come before the subcommand: -c can
    # set a hook (core.fsmonitor), and an option's value could pass for one.
    i = 0
    while i < len(args) and args[i].startswith("-"):
        if args[i] == "-C":
            i += 2
        elif args[i] in ("--no-pager", "-P", "--paginate", "-p"):
            i += 1
        else:
            return False
    if i >= len(args):
        return False
    sub, rest = args[i], args[i + 1:]
    if sub in GIT_READ_ONLY:
        # --output=FILE writes; --ext-diff and grep -O run a program.
        return not any(
            a.startswith(("--output", "--ext-diff", "--open-files-in-pager")) or (sub == "grep" and a.startswith("-O"))
            for a in rest
        )
    if sub in ("stash", "worktree"):
        return rest[:1] == ["list"]
    if sub == "branch":
        # Listing forms only: flags such as -a, -v, --show-current, or --list with patterns.
        writes = {"-d", "-D", "-m", "-M", "-c", "-C", "-f", "--delete", "--move", "--copy", "--force",
                  "-u", "--set-upstream-to", "--unset-upstream", "--edit-description"}
        return not any(a in writes for a in rest) and (
            all(a.startswith("-") for a in rest) or "--list" in rest or "-l" in rest
        )
    if sub == "remote":
        return all(a in ("-v", "--verbose") for a in rest)
    return False


def _command_ok(words: list[str]) -> bool:
    if not words:
        return True
    name, args = words[0], words[1:]
    if name == "git":
        return _git_ok(args)
    if name == "gh":
        return len(args) >= 2 and args[1] in GH_READS
    if name == "find":
        return not any(a in FIND_WRITES for a in args)
    # Read-only programs with an option that writes a file or runs one.
    if name in ("sort", "tree"):
        # -o FILE, also bundled (-no); --output and its abbreviations (--o, --out);
        # sort --compress-program runs one.
        return not any(a.startswith(("--o", "--c")) or (a[:1] == "-" and a[1:2] != "-" and "o" in a) for a in args)
    if name == "uniq":  # uniq IN OUT writes OUT
        return sum(1 for a in args if not a.startswith("-")) <= 1
    if name == "rg":
        return not any(a.startswith("--pre") for a in args)
    return name in READ_ONLY


def _line_ok(line: str) -> bool:
    if any(s in line for s in ("$(", "`", "<(", ">(", "<<")):
        return False
    lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:
        return False
    words: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in SEPARATORS:
            if not _command_ok(words):
                return False
            words = []
        elif tok in REDIRECTS:
            if tokens[i + 1:i + 2] != ["/dev/null"]:
                return False
            i += 1
        elif tok in (">&", "<&"):
            # 2>&1 or >&- duplicates or closes a descriptor; >&file writes one.
            if not re.fullmatch(r"\d+-?|-", "".join(tokens[i + 1:i + 2])):
                return False
            i += 1
        elif tok == "<":
            i += 1  # reads a file
        elif set(tok) <= set("<>&|;()"):
            return False  # an operator this list doesn't know
        else:
            words.append(tok)
        i += 1
    return _command_ok(words)


def bash_is_read_only(command: str) -> bool:
    """True only when every line and every command in `command` is on the
    read-only list and nothing is written by redirection."""
    return all(_line_ok(line) for line in command.splitlines() if line.strip())


def may_change(tool: str, tool_input: dict) -> bool:
    if tool in FILE_TOOLS:
        return True
    if tool == "Bash":
        return not bash_is_read_only(str(tool_input.get("command", "")))
    return False


def main() -> None:
    payload = json.load(sys.stdin)
    session_id = payload.get("session_id") or ""
    if not session_id or not may_change(payload.get("tool_name", ""), payload.get("tool_input") or {}):
        return
    project = os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or "."
    found = subprocess.run(
        ["git", "-C", project, "rev-parse", "--absolute-git-dir"], capture_output=True, text=True
    )
    if found.returncode:
        return  # not a git repo: the Stop hook does nothing there either
    path = marker(Path(found.stdout.strip()), session_id)
    path.parent.mkdir(exist_ok=True)
    path.touch()


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001  never deny a tool over a mark
        print(f"touched.py: could not record this session's edit ({e!r}); "
              "the Stop hook may skip tests for this session", file=sys.stderr)
