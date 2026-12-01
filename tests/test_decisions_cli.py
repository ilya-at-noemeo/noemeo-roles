"""The decisions command line (index, resolve, deps, show, lint), the
`lint_corpus` library function, and what each prints.

Run: /usr/local/bin/python3 -m unittest tests.test_decisions_cli

Every repo is a throwaway `git init` in a temp directory; names are
invented (`acme`). The CLI runs as a subprocess, the way a person or a
hook runs it. No network.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HOOKS = Path(__file__).resolve().parent.parent / "hooks"
CLI = HOOKS / "decisions.py"
sys.dont_write_bytecode = True
sys.path.insert(0, str(HOOKS))
import decisions  # noqa: E402
from decisions import load  # noqa: E402


def _value(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(f'"{x}"' for x in v) + "]"
    return str(v)


def record(id, *, status="accepted", summary=None, how=True, **extra):
    """Text of a decision record with front matter."""
    fields = {
        "id": id,
        "kind": "policy",
        "status": status,
        "binding": True,
        "summary": f"Summary of {id}" if summary is None else summary,
    }
    fields.update(extra)
    front = "\n".join(f"{k}: {_value(v)}" for k, v in fields.items())
    body = f"# Record {id}\n\n## Context\nWhy {id}.\n"
    if how:
        body += f"\n## How to apply\nDo {id}.\n"
    return f"---\n{front}\n---\n{body}"


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


class CliCase(unittest.TestCase):
    """One repo, `acme`, with a clean decision corpus, committed."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.acme = Path(tmp.name).resolve() / "acme"
        self.acme.mkdir()
        git(self.acme, "init", "-q")
        (self.acme / ".claude").mkdir()
        (self.acme / ".claude" / "noemeo-guard.json").write_text(
            json.dumps({"decision_roots": ["docs/decisions", "docs/more"]})
        )
        self.write("src/app.py", "print('acme')\n")
        self.write("docs/decisions/acme-1.md", record("acme-1", paths=["src/**"]))
        self.write(
            "docs/decisions/acme-2.md",
            record("acme-2", amends=["acme-1"], depends_on=["acme-1"]),
        )
        self.write("docs/more/acme-3.md", record("acme-3", commands=["terraform *"]))
        self.write("docs/decisions/notes.md", "# Plain notes\n\nJust notes.\n")
        git(self.acme, "add", "-A")
        git(self.acme, "commit", "-q", "-m", "base")

    def write(self, rel, text):
        path = self.acme / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def cli(self, *args, project=True, env_project=None):
        env = dict(os.environ)
        env.pop("CLAUDE_PROJECT_DIR", None)
        if project:
            env["CLAUDE_PROJECT_DIR"] = str(env_project or self.acme)
        return subprocess.run(
            [sys.executable, str(CLI), *args],
            capture_output=True,
            text=True,
            env=env,
            cwd=str(self.acme.parent),
        )

    def lint_with(self, files):
        """Lint with extra files written, then remove them again."""
        paths = [self.write(rel, text) for rel, text in files.items()]
        try:
            return self.cli("lint")
        finally:
            for p in paths:
                p.unlink()

    @staticmethod
    def lines(proc, prefix):
        return [ln for ln in proc.stdout.splitlines() if ln.startswith(prefix)]

    def has_line(self, proc, prefix, *needles):
        return any(all(n in ln for n in needles) for ln in self.lines(proc, prefix))


class Index(CliCase):
    def test_index_prints_each_decision_with_summary_and_path(self):
        proc = self.cli("index")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("- acme-1: Summary of acme-1 → docs/decisions/acme-1.md", proc.stdout)
        self.assertIn("- acme-3: Summary of acme-3 → docs/more/acme-3.md", proc.stdout)

    def test_project_option_replaces_the_environment_variable(self):
        other = self.acme.parent / "elsewhere"
        other.mkdir()
        for argv in (
            ["--project", str(self.acme), "index"],
            ["index", "--project", str(self.acme)],
        ):
            with self.subTest(argv=argv):
                proc = self.cli(*argv, env_project=other)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn("- acme-1: Summary of acme-1", proc.stdout)

    def test_a_malformed_file_is_named_not_fatal(self):
        self.write("docs/decisions/bad.md", "---\nid: acme-bad\nkind: nonsense\n---\n# Bad\n")
        proc = self.cli("index")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("bad.md", proc.stdout)
        self.assertIn("acme-1", proc.stdout)


class Lint(CliCase):
    def test_clean_corpus(self):
        proc = self.cli("lint")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.lines(proc, "error:"), [])
        self.assertEqual(self.lines(proc, "warning:"), [])

    def test_superseding_a_decision_that_is_still_current_is_an_error(self):
        for old_status in ("accepted", "temporary"):
            with self.subTest(old_status):
                proc = self.lint_with({
                    "docs/decisions/y.md": record("acme-y", status=old_status),
                    "docs/decisions/x.md": record("acme-x", supersedes=["acme-y"]),
                })
                self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
                self.assertTrue(self.has_line(proc, "error:", "acme-x", "acme-y"), proc.stdout)
        proc = self.lint_with({
            "docs/decisions/y.md": record("acme-y", status="superseded"),
            "docs/decisions/x.md": record("acme-x", supersedes=["acme-y"]),
        })
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_errors(self):
        cases = {
            "duplicate id across roots": (
                {"docs/more/dup.md": record("acme-1")},
                ("dup.md", "acme-1"),
            ),
            "format error": (
                {"docs/decisions/bad.md": "---\nid: acme-bad\nkind: nonsense\n---\n# Bad\n"},
                ("bad.md",),
            ),
            "dangling depends_on": (
                {"docs/decisions/d1.md": record("acme-d1", depends_on=["acme-404"])},
                ("d1.md", "acme-d1", "acme-404"),
            ),
            "dangling supersedes": (
                {"docs/decisions/d2.md": record("acme-d2", supersedes=["acme-405"])},
                ("d2.md", "acme-d2", "acme-405"),
            ),
            "dangling amends": (
                {"docs/decisions/d3.md": record("acme-d3", amends=["acme-406"])},
                ("d3.md", "acme-d3", "acme-406"),
            ),
            "depends on a superseded decision": (
                {
                    "docs/decisions/old.md": record("acme-old", status="superseded"),
                    "docs/decisions/new.md": record("acme-new", depends_on=["acme-old"]),
                },
                ("new.md", "acme-new", "acme-old"),
            ),
            "depends on a retired decision": (
                {
                    "docs/decisions/gone.md": record("acme-gone", status="retired"),
                    "docs/decisions/user.md": record("acme-user", depends_on=["acme-gone"]),
                },
                ("user.md", "acme-user", "acme-gone"),
            ),
        }
        for name, (files, needles) in cases.items():
            with self.subTest(name):
                proc = self.lint_with(files)
                self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
                self.assertTrue(
                    self.has_line(proc, "error:", *needles),
                    f"no error line with {needles}:\n{proc.stdout}",
                )

    def test_a_non_current_decision_may_depend_on_a_superseded_one(self):
        proc = self.lint_with(
            {
                "docs/decisions/old.md": record("acme-old", status="superseded"),
                "docs/decisions/prop.md": record(
                    "acme-prop", status="proposed", depends_on=["acme-old"]
                ),
            }
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.lines(proc, "error:"), [])

    def test_warnings_do_not_fail(self):
        cases = {
            "record without front matter": (
                {"docs/decisions/0007-old-record.md": "# Old record\n\nSome text.\n"},
                "0007-old-record.md",
            ),
            "paths matching no tracked file": (
                {"docs/decisions/ghost.md": record("acme-ghost", paths=["ghost/**"])},
                "acme-ghost",
            ),
            "original whose amendment is no longer current": (
                {
                    "docs/decisions/orig.md": record("acme-orig"),
                    "docs/decisions/am.md": record(
                        "acme-am", status="retired", amends=["acme-orig"]
                    ),
                },
                "acme-orig",
            ),
            "empty delivered text": (
                {"docs/decisions/empty.md": record("acme-empty", how=False)},
                "acme-empty",
            ),
            "empty summary": (
                {"docs/decisions/nosum.md": record("acme-nosum", summary='""')},
                "acme-nosum",
            ),
        }
        for name, (files, needle) in cases.items():
            with self.subTest(name):
                proc = self.lint_with(files)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertEqual(self.lines(proc, "error:"), [])
                self.assertTrue(
                    self.has_line(proc, "warning:", needle),
                    f"no warning line with {needle!r}:\n{proc.stdout}",
                )

    def test_a_deliver_list_that_finds_text_is_not_an_empty_record(self):
        text = record("acme-del", how=False, deliver=["Context"])
        proc = self.lint_with({"docs/decisions/del.md": text})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertFalse(self.has_line(proc, "warning:", "acme-del"), proc.stdout)

    def test_lint_corpus_returns_errors_and_warnings_as_strings(self):
        self.write("docs/more/dup.md", record("acme-1"))
        self.write("docs/decisions/ghost.md", record("acme-ghost", paths=["ghost/**"]))
        errors, warnings = decisions.lint_corpus(load(self.acme), self.acme)
        self.assertTrue(errors and all(isinstance(e, str) for e in errors))
        self.assertTrue(warnings and all(isinstance(w, str) for w in warnings))
        self.assertTrue(any("acme-1" in e for e in errors), errors)
        self.assertTrue(any("acme-ghost" in w for w in warnings), warnings)
        self.assertFalse(any("acme-ghost" in e for e in errors), errors)

    def test_lint_corpus_on_a_clean_corpus_is_empty(self):
        self.assertEqual(decisions.lint_corpus(load(self.acme), self.acme), ([], []))


class InstructionFileReferences(CliCase):
    """Lint checks the decision ids that CLAUDE.md and AGENTS.md mention.

    One home per rule: an instruction file may point at a decision by id,
    never at one that is no longer current, and never by bare number.
    """

    def setUp(self):
        super().setUp()
        for id, status, extra in (
            ("acme-0007", "superseded", {}),
            ("acme-0008", "accepted", {"supersedes": ["acme-0007"]}),
            ("acme-0009", "retired", {}),
            ("acme-0010", "rejected", {}),
            ("acme-0011", "proposed", {}),
            ("acme-0012", "open", {}),
            ("acme-0013", "temporary", {}),
            ("0005", "accepted", {}),
        ):
            self.write(f"docs/decisions/{id}.md", record(id, status=status, **extra))
        git(self.acme, "add", "-A")
        git(self.acme, "commit", "-q", "-m", "more decisions")

    def lint_notes(self, files):
        proc = self.lint_with(files)
        self.assertIn(proc.returncode, (0, 1), proc.stdout + proc.stderr)
        return proc

    def test_a_superseded_reference_is_an_error_naming_file_line_status_and_successor(self):
        proc = self.lint_notes({"CLAUDE.md": "# Acme\n\nBuild with make.\nSee acme-0007 for hosting.\n"})
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn(
            "error: CLAUDE.md:4: refers to acme-0007, which is superseded; superseded by acme-0008",
            proc.stdout.splitlines(),
        )

    def test_superseded_without_a_current_successor_has_no_superseded_by_clause(self):
        self.write("docs/decisions/acme-0014.md", record("acme-0014", status="superseded"))
        proc = self.lint_notes({"CLAUDE.md": "See acme-0014.\n"})
        self.assertIn("error: CLAUDE.md:1: refers to acme-0014, which is superseded", proc.stdout.splitlines())

    def test_retired_and_rejected_references_are_errors(self):
        proc = self.lint_notes({"CLAUDE.md": "acme-0009 here\nand acme-0010 there\n"})
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn("error: CLAUDE.md:1: refers to acme-0009, which is retired", proc.stdout.splitlines())
        self.assertIn("error: CLAUDE.md:2: refers to acme-0010, which is rejected", proc.stdout.splitlines())

    def test_proposed_and_open_references_are_warnings_not_errors(self):
        proc = self.lint_notes({"CLAUDE.md": "acme-0011\nacme-0012\n"})
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn(
            "warning: CLAUDE.md:1: refers to acme-0011, which is proposed, not accepted",
            proc.stdout.splitlines(),
        )
        self.assertIn(
            "warning: CLAUDE.md:2: refers to acme-0012, which is open, not accepted",
            proc.stdout.splitlines(),
        )
        self.assertFalse(self.lines(proc, "error:"), proc.stdout)

    def test_references_to_accepted_and_temporary_decisions_are_silent(self):
        proc = self.lint_notes({"CLAUDE.md": "acme-1 acme-0008 acme-0013 acme-3\n"})
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertFalse(self.has_line(proc, "error:", "CLAUDE.md"), proc.stdout)
        self.assertFalse(self.has_line(proc, "warning:", "CLAUDE.md"), proc.stdout)

    def test_nested_agents_md_and_dot_claude_claude_md_are_checked(self):
        proc = self.lint_notes({
            "services/api/AGENTS.md": "x\nacme-0007\n",
            ".claude/CLAUDE.md": "acme-0009\n",
        })
        self.assertTrue(
            self.has_line(proc, "error:", "services/api/AGENTS.md:2: refers to acme-0007"), proc.stdout
        )
        self.assertTrue(
            self.has_line(proc, "error:", ".claude/CLAUDE.md:1: refers to acme-0009"), proc.stdout
        )

    def test_an_id_inside_a_longer_token_is_not_a_reference(self):
        text = "acme-00071 xacme-0007 acme-0007x acme-0007-b acme_0007 ACME-0007 acme-0007_\n"
        proc = self.lint_notes({"CLAUDE.md": text})
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertFalse(self.has_line(proc, "error:", "CLAUDE.md"), proc.stdout)

    def test_an_id_beside_punctuation_is_a_reference_even_in_a_code_span(self):
        proc = self.lint_notes({"CLAUDE.md": "Why: (acme-0007), `acme-0007`.\n"})
        self.assertTrue(self.has_line(proc, "error:", "CLAUDE.md:1: refers to acme-0007"), proc.stdout)

    def test_a_decision_number_that_is_not_an_id_gets_one_warning_per_line(self):
        proc = self.lint_notes({
            "CLAUDE.md": "Why: decision 0008.\nSee decisions 0006 and 0016, and Decision 0017 too.\nplain\n",
        })
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn(
            'warning: CLAUDE.md:1: refers to a decision by number ("decision 0008"); '
            "use its id so lint can check it",
            proc.stdout.splitlines(),
        )
        on_line_2 = [ln for ln in self.lines(proc, "warning:") if "CLAUDE.md:2:" in ln]
        self.assertEqual(len(on_line_2), 1, proc.stdout)
        self.assertIn("by number", on_line_2[0])
        self.assertFalse(self.has_line(proc, "warning:", "CLAUDE.md:3:"), proc.stdout)

    def test_a_decision_number_equal_to_a_known_id_is_not_a_numbered_warning(self):
        proc = self.lint_notes({"CLAUDE.md": "See decision 0005.\n"})
        self.assertFalse(self.has_line(proc, "warning:", "by number"), proc.stdout)
        self.assertFalse(self.has_line(proc, "error:", "CLAUDE.md"), proc.stdout)

    def test_the_second_number_in_decisions_x_and_y_is_checked_too(self):
        proc = self.lint_notes({"CLAUDE.md": "decisions 0005 and 0006\n"})
        numbered = [ln for ln in self.lines(proc, "warning:") if "by number" in ln]
        self.assertEqual(len(numbered), 1, proc.stdout)

    def test_files_under_ignored_directories_are_not_read(self):
        files = {
            f"{d}/CLAUDE.md": "acme-0007\n"
            for d in (".git/hooks", "node_modules/pkg", ".venv/lib", "venv/lib", "pkg/__pycache__")
        }
        proc = self.lint_notes(files)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertFalse(self.has_line(proc, "error:", "refers to"), proc.stdout)

    def test_an_untracked_agents_md_is_read_from_the_working_tree(self):
        self.write("AGENTS.md", "acme-0007\n")
        self.assertEqual(git(self.acme, "ls-files", "AGENTS.md"), "")
        proc = self.cli("lint")
        self.assertTrue(self.has_line(proc, "error:", "AGENTS.md:1: refers to acme-0007"), proc.stdout)

    def test_an_unreadable_instruction_file_is_skipped_silently(self):
        path = self.write("CLAUDE.md", "acme-0007\n")
        path.chmod(0)
        try:
            if os.access(path, os.R_OK):
                self.skipTest("file permissions not enforced (root?)")
            proc = self.cli("lint")
        finally:
            path.chmod(0o644)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(proc.stderr, "")

    def test_without_decision_roots_lint_does_not_read_instruction_files(self):
        (self.acme / ".claude" / "noemeo-guard.json").write_text("{}")
        before = self.cli("lint")
        self.write("CLAUDE.md", "acme-0007 and decision 0008\n")
        after = self.cli("lint")
        self.assertEqual((after.returncode, after.stdout), (before.returncode, before.stdout))
        self.assertNotIn("refers to", after.stdout)

    def test_lint_corpus_returns_instruction_file_findings_as_plain_strings(self):
        self.write("CLAUDE.md", "acme-0007\nacme-0011\ndecision 0016\n")
        errors, warnings = decisions.lint_corpus(load(self.acme), self.acme)
        self.assertIn("CLAUDE.md:1: refers to acme-0007, which is superseded; superseded by acme-0008", errors)
        self.assertIn("CLAUDE.md:2: refers to acme-0011, which is proposed, not accepted", warnings)
        self.assertTrue(any(w.startswith("CLAUDE.md:3:") and "by number" in w for w in warnings), warnings)

    def test_an_instruction_file_error_is_located_in_that_file(self):
        self.write("sub/AGENTS.md", "acme-0007\n")
        located, _warnings = decisions.lint_corpus_located(load(self.acme), self.acme)
        sources = [srcs for msg, srcs in located if "refers to acme-0007" in msg]
        self.assertEqual(len(sources), 1, located)
        self.assertEqual([Path(p).resolve() for p in sources[0]], [(self.acme / "sub" / "AGENTS.md").resolve()])


class Deps(CliCase):
    def test_deps_lists_dependents_and_amenders(self):
        self.write("docs/decisions/dep.md", record("acme-dep", depends_on=["acme-1"]))
        self.write("docs/decisions/other.md", record("acme-other", depends_on=["acme-3"]))
        proc = self.cli("deps", "acme-1")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        # acme-2 amends and depends on acme-1; acme-dep depends on it
        self.assertEqual(sorted(proc.stdout.split()), ["acme-2", "acme-dep"])

    def test_a_decision_nothing_names_has_no_dependents(self):
        proc = self.cli("deps", "acme-2")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "")


class Show(CliCase):
    def test_show_returns_a_rejected_decision_labelled_rejected(self):
        self.write(
            "docs/decisions/rej.md",
            record("acme-rej", status="rejected", paths=["src/**"]),
        )
        proc = self.cli("show", "acme-rej")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        head = proc.stdout.strip().splitlines()[0]
        self.assertIn("acme-rej", head + proc.stdout)
        self.assertIn("rejected", head)
        self.assertIn("Do acme-rej.", proc.stdout)

    def test_show_labels_a_current_decision_with_its_status(self):
        proc = self.cli("show", "acme-1")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("accepted", proc.stdout.strip().splitlines()[0])
        self.assertIn("Do acme-1.", proc.stdout)

    def test_show_unknown_id_exits_1(self):
        proc = self.cli("show", "acme-999")
        self.assertEqual(proc.returncode, 1)
        self.assertNotIn("Do acme-999", proc.stdout)


class ResolveCli(CliCase):
    def test_resolve_from_a_path_prints_id_version_source_and_text(self):
        d = next(d for d in load(self.acme).decisions if d.id == "acme-1")
        base = git(self.acme, "rev-parse", "HEAD")[:12]
        proc = self.cli("resolve", "--path", str(self.acme / "src" / "app.py"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn(f"## acme-1  version {base}", proc.stdout)
        self.assertNotIn(d.content_hash, proc.stdout)  # the hash is not the version
        self.assertIn("docs/decisions/acme-1.md", proc.stdout)
        self.assertIn("Do acme-1.", proc.stdout)
        # the amendment follows its original
        self.assertIn("acme-2", proc.stdout)
        self.assertNotIn("acme-3", proc.stdout)

    def test_resolve_by_command_and_task(self):
        self.write("docs/decisions/design.md", record("acme-design", tasks=["design"]))
        proc = self.cli("resolve", "--command", "cd infra && terraform plan", "--task", "design")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("acme-3", proc.stdout)
        self.assertIn("acme-design", proc.stdout)
        self.assertNotIn("acme-1", proc.stdout)

    def test_resolve_from_a_diff_includes_untracked_files(self):
        self.write("docs/decisions/lib.md", record("acme-lib", paths=["lib/**"]))
        self.write("docs/decisions/other.md", record("acme-other", paths=["other/**"]))
        self.write("other/x.py", "x = 1\n")
        git(self.acme, "add", "-A")
        git(self.acme, "commit", "-q", "-m", "more")
        base = git(self.acme, "rev-parse", "HEAD")
        self.write("src/app.py", "print('changed')\n")
        git(self.acme, "add", "-A")
        git(self.acme, "commit", "-q", "-m", "change src")
        self.write("lib/new.py", "y = 2\n")  # untracked
        proc = self.cli("resolve", "--diff", base)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("acme-1", proc.stdout)  # src/app.py changed since base
        self.assertIn("acme-lib", proc.stdout)  # lib/new.py is untracked
        self.assertNotIn("acme-other", proc.stdout)  # other/x.py did not change

    def head(self):
        return git(self.acme, "rev-parse", "HEAD")[:12]

    def header(self, proc, id):
        return next(ln for ln in proc.stdout.splitlines() if ln.startswith(f"## {id}  "))

    def test_resolve_header_shows_the_commit_that_introduced_each_decision(self):
        base = self.head()
        self.write("docs/decisions/second.md", record("acme-second", paths=["src/**"]))
        git(self.acme, "add", "-A")
        git(self.acme, "commit", "-q", "-m", "second")
        second = self.head()
        self.assertNotEqual(base, second)
        proc = self.cli("resolve", "--path", str(self.acme / "src" / "app.py"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn(f"## acme-1  version {base}", self.header(proc, "acme-1"))
        self.assertIn(f"## acme-second  version {second}", self.header(proc, "acme-second"))
        self.assertNotIn("uncommitted changes", proc.stdout)

    def test_resolve_marks_uncommitted_edits(self):
        base = self.head()
        self.write("docs/decisions/acme-1.md", record("acme-1", paths=["src/**"]) + "\nMore.\n")
        proc = self.cli("resolve", "--path", str(self.acme / "src" / "app.py"))
        self.assertIn(f"## acme-1  version {base}  (uncommitted changes)", proc.stdout)

    def test_resolve_marks_a_decision_that_was_never_committed(self):
        self.write("docs/decisions/new.md", record("acme-new", paths=["src/**"]))
        proc = self.cli("resolve", "--path", str(self.acme / "src" / "app.py"))
        self.assertIn("## acme-new  version none (not committed)", proc.stdout)
        self.assertNotIn("uncommitted changes", self.header(proc, "acme-new"))

    def test_dependency_label_keeps_its_place_next_to_the_version(self):
        proc = self.cli("resolve", "--path", str(self.acme / "src" / "app.py"))
        # acme-2 amends and depends on acme-1; acme-3 is out of scope
        self.assertIn(f"version {self.head()}", self.header(proc, "acme-2"))

    def test_commits_flag_is_gone(self):
        proc = self.cli("resolve", "--commits", "--path", str(self.acme / "src" / "app.py"))
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("--commits", proc.stderr)  # argparse: unrecognized arguments

    def test_resolve_never_prints_the_content_hash(self):
        proc = self.cli("resolve", "--path", str(self.acme / "src" / "app.py"))
        for d in load(self.acme).decisions:
            self.assertNotIn(d.content_hash, proc.stdout)

    def test_show_prints_the_version_line_in_the_same_wording(self):
        base = self.head()
        proc = self.cli("show", "acme-1")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn(f"version: {base}", proc.stdout.splitlines()[:4])
        self.write("docs/decisions/acme-1.md", record("acme-1", paths=["src/**"]) + "\nMore.\n")
        proc = self.cli("show", "acme-1")
        self.assertIn(f"version: {base}  (uncommitted changes)", proc.stdout)
        self.write("docs/decisions/new.md", record("acme-new"))
        proc = self.cli("show", "acme-new")
        self.assertIn("version: none (not committed)", proc.stdout)

    def test_index_shows_no_version_or_hash(self):
        proc = self.cli("index")
        self.assertNotIn("version", proc.stdout.lower())
        self.assertNotIn(self.head(), proc.stdout)
        for d in load(self.acme).decisions:
            self.assertNotIn(d.content_hash, proc.stdout)

    def test_lint_does_not_treat_uncommitted_decisions_as_errors(self):
        self.write("docs/decisions/new.md", record("acme-new"))
        self.write("docs/decisions/acme-1.md", record("acme-1", paths=["src/**"]) + "\nMore.\n")
        proc = self.cli("lint")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("uncommitted", (proc.stdout + proc.stderr).lower())

    def branch_with_scopes(self):
        """main holds lib/ and other/ files with a decision each; feature is checked out."""
        self.write("docs/decisions/lib.md", record("acme-lib", paths=["lib/**"]))
        self.write("docs/decisions/other.md", record("acme-other", paths=["other/**"]))
        self.write("lib/x.py", "x = 1\n")
        self.write("other/x.py", "x = 1\n")
        git(self.acme, "add", "-A")
        git(self.acme, "commit", "-q", "-m", "scopes")
        git(self.acme, "branch", "-M", "main")
        git(self.acme, "checkout", "-q", "-b", "feature")

    def test_diff_includes_uncommitted_edits_to_tracked_files(self):
        self.write("src/app.py", "print('edited, not committed')\n")
        proc = self.cli("resolve", "--diff", "HEAD")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("acme-1", proc.stdout)

    def test_diff_covers_committed_and_uncommitted_changes_on_a_branch(self):
        self.branch_with_scopes()
        self.write("lib/x.py", "x = 2\n")
        git(self.acme, "add", "-A")
        git(self.acme, "commit", "-q", "-m", "change lib")
        self.write("other/x.py", "x = 3\n")  # tracked, uncommitted
        proc = self.cli("resolve", "--diff", "main")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("acme-lib", proc.stdout)
        self.assertIn("acme-other", proc.stdout)
        self.assertNotIn("acme-1", proc.stdout)  # src/app.py is unchanged

    def test_diff_with_nothing_changed_resolves_nothing(self):
        self.branch_with_scopes()
        proc = self.cli("resolve", "--diff", "main")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("acme-", proc.stdout)

    def test_diff_finds_untracked_files_when_the_project_is_a_subdirectory(self):
        sub = self.acme / "sub"
        (sub / ".claude").mkdir(parents=True)
        (sub / ".claude" / "noemeo-guard.json").write_text(
            json.dumps({"decision_roots": ["docs/decisions"]})
        )
        self.write("sub/docs/decisions/sd.md", record("acme-sub", paths=["sub/src/**"]))
        self.write("sub/src/old.py", "a = 1\n")
        git(self.acme, "add", "-A")
        git(self.acme, "commit", "-q", "-m", "sub")
        self.write("sub/src/new.py", "b = 2\n")  # untracked, under the subdirectory
        proc = self.cli("resolve", "--diff", "HEAD", env_project=sub)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("acme-sub", proc.stdout)

    def test_resolve_includes_the_depends_on_closure_of_decisions_in_scope(self):
        self.write("docs/decisions/b1.md", record("b-1", paths=["src/**"], depends_on=["a-1", "d-1"]))
        self.write("docs/decisions/a1.md", record("a-1", depends_on=["z-1"]))
        self.write("docs/decisions/z1.md", record("z-1"))
        self.write("docs/decisions/c1.md", record("c-1"))
        self.write("docs/decisions/d1.md", record("d-1", status="superseded"))
        proc = self.cli("resolve", "--path", str(self.acme / "src" / "x.py"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for text in ("Do b-1.", "Do a-1.", "Do z-1."):  # in scope, dependency, transitive
            self.assertIn(text, proc.stdout)
        self.assertNotIn("Do c-1.", proc.stdout)  # unrelated, not in scope
        self.assertNotIn("Do d-1.", proc.stdout)  # superseded: not current


if __name__ == "__main__":
    unittest.main()


class DeadGlobs(unittest.TestCase):
    """Lint warns about each `paths` glob that matches no file in a repo it
    is for: the decision's own, the one `repo` names, or for `*` its own and
    every sibling checkout. Warnings only; silent where it can't be known.

    Each test owns a temp parent folder that holds the repos as siblings
    (`acme`, `widgets`, ...), so the real sibling checkouts are never read.
    """

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.parent = Path(tmp.name).resolve() / "checkouts"
        self.parent.mkdir()
        self.elsewhere = Path(tmp.name).resolve() / "elsewhere"  # for worktrees
        self.elsewhere.mkdir()

    def repo(self, name, files=None, decisions=None, roots=("docs/decisions",)):
        """A committed repo under the parent; `decisions` maps id -> record text."""
        path = self.parent / name
        path.mkdir()
        git(path, "init", "-q", "-b", "main")
        (path / ".claude").mkdir()
        (path / ".claude" / "noemeo-guard.json").write_text(
            json.dumps({"decision_roots": list(roots)})
        )
        (path / "README.md").write_text(f"{name}\n")
        for rel, text in (files or {}).items():
            self.put(path, rel, text)
        for id, text in (decisions or {}).items():
            self.put(path, f"docs/decisions/{id}.md", text)
        git(path, "add", "-A")
        git(path, "commit", "-q", "-m", "base")
        return path

    @staticmethod
    def put(repo, rel, text="x\n"):
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def warnings(self, project):
        env = dict(os.environ, CLAUDE_PROJECT_DIR=str(project))
        proc = subprocess.run(
            [sys.executable, str(CLI), "lint"],
            capture_output=True, text=True, env=env, cwd=str(project),
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertEqual([l for l in proc.stdout.splitlines() if l.startswith("error:")], [])
        return [l for l in proc.stdout.splitlines() if l.startswith("warning:")]

    def dead(self, project, id="acme-d"):
        """Warnings about dead globs of decision `id`."""
        return [w for w in self.warnings(project) if id in w and "no tracked file" in w]

    def one_decision(self, name="acme", files=None, **fields):
        return self.repo(name, files, {"acme-d": record("acme-d", **fields)})

    # 1 -- which globs are named

    def test_one_dead_glob_among_live_ones_is_named_alone(self):
        acme = self.one_decision(
            files={"src/a.py": "x\n", "lib/b.py": "x\n"},
            paths=["src/*.py", "ghost/*.md", "lib/*.py"],
        )
        found = self.dead(acme)
        self.assertEqual(len(found), 1, found)
        self.assertIn("ghost/*.md", found[0])
        self.assertNotIn("paths match no tracked file", found[0])
        self.assertNotIn("src/*.py", found[0])
        self.assertNotIn("lib/*.py", found[0])

    def test_all_globs_dead_gives_the_one_existing_message_and_no_per_glob_ones(self):
        acme = self.one_decision(paths=["ghost/*.md", "phantom/*.md"])
        found = self.dead(acme)
        self.assertEqual(len(found), 1, found)
        self.assertIn("acme-d paths match no tracked file", found[0])
        self.assertNotIn("ghost", found[0])

    def test_a_single_dead_glob_is_the_all_dead_message(self):
        acme = self.one_decision(paths=["ghost/*.md"])
        found = self.dead(acme)
        self.assertEqual(len(found), 1, found)
        self.assertIn("paths match no tracked file", found[0])

    # 2 -- no `repo`

    def test_without_repo_only_the_own_repo_counts(self):
        acme = self.one_decision(paths=["src/*.py"])
        self.repo("widgets", {"src/w.py": "x\n"})
        found = self.dead(acme)
        self.assertEqual(len(found), 1, "a match in a sibling must not help")

    def test_without_repo_a_match_in_the_own_repo_is_live(self):
        acme = self.one_decision(files={"src/a.py": "x\n"}, paths=["src/*.py"])
        self.repo("widgets")
        self.assertEqual(self.dead(acme), [])

    # 3 -- `repo: X`

    def test_repo_names_the_sibling_that_is_checked(self):
        acme = self.one_decision(repo="widgets", paths=["src/*.py"])
        self.repo("widgets", {"src/w.py": "x\n"})
        self.assertEqual(self.dead(acme), [])

    def test_repo_names_a_sibling_where_the_glob_is_dead(self):
        acme = self.one_decision(
            files={"src/a.py": "x\n"}, repo="widgets", paths=["src/*.py"]
        )
        self.repo("widgets")  # src/a.py exists only in acme
        self.assertEqual(len(self.dead(acme)), 1)

    def test_repo_not_checked_out_is_silent(self):
        acme = self.one_decision(repo="widgets", paths=["src/*.py"])
        self.repo("gadgets", {"src/g.py": "x\n"})
        self.assertEqual(self.dead(acme), [])
        (self.parent / "widgets").mkdir()  # a folder, not a checkout
        self.assertEqual(self.dead(acme), [])

    def test_repo_not_checked_out_is_silent_even_inside_an_enclosing_repo(self):
        acme = self.one_decision(repo="widgets", paths=["src/*.py"])
        git(self.parent, "init", "-q")  # the folder holding the checkouts is itself a repo
        (self.parent / "widgets").mkdir()
        self.assertEqual(self.dead(acme), [])

    def test_a_file_in_another_repo_does_not_count_for_repo(self):
        acme = self.one_decision(repo="widgets", paths=["src/*.py", "lib/*.py"])
        self.repo("widgets", {"lib/w.py": "x\n"})
        self.repo("gadgets", {"src/g.py": "x\n"})
        found = self.dead(acme)
        self.assertEqual(len(found), 1, found)
        self.assertIn("src/*.py", found[0])

    def test_repo_may_name_the_decisions_own_repo(self):
        acme = self.one_decision(
            files={"src/a.py": "x\n"}, repo="acme", paths=["src/*.py", "ghost/*"]
        )
        self.repo("widgets", {"ghost/w": "x\n"})
        found = self.dead(acme)
        self.assertEqual(len(found), 1, found)
        self.assertIn("ghost/*", found[0])

    # 4 -- `repo: "*"`

    def test_star_is_live_when_the_own_repo_matches(self):
        acme = self.one_decision(files={"src/a.py": "x\n"}, repo="*", paths=["src/*.py"])
        self.repo("widgets")
        self.assertEqual(self.dead(acme), [])

    def test_star_is_live_when_a_sibling_matches(self):
        acme = self.one_decision(repo="*", paths=["src/*.py"])
        self.repo("widgets", {"src/w.py": "x\n"})
        self.assertEqual(self.dead(acme), [])

    def test_star_warns_when_neither_own_nor_siblings_match(self):
        acme = self.one_decision(repo="*", paths=["src/*.py", "lib/*.py"])
        self.repo("widgets", {"lib/w.py": "x\n"})
        self.repo("gadgets", {"docs/g.md": "x\n"})
        found = self.dead(acme)
        self.assertEqual(len(found), 1, found)
        self.assertIn("src/*.py", found[0])

    def test_star_with_no_sibling_checkout_is_silent(self):
        acme = self.one_decision(repo="*", paths=["ghost/*"])
        (self.parent / "notes").mkdir()  # not a checkout
        (self.parent / "stray.txt").write_text("x\n")
        self.assertEqual(self.dead(acme), [])

    # 5 -- status

    def test_decisions_that_no_longer_apply_are_not_checked(self):
        for status in ("superseded", "retired", "rejected"):
            with self.subTest(status):
                acme = self.one_decision(f"acme-{status}", status=status, paths=["ghost/*"])
                self.assertEqual(self.dead(acme), [])

    def test_live_and_pending_decisions_are_checked(self):
        for status in ("proposed", "open", "temporary", "accepted"):
            with self.subTest(status):
                acme = self.one_decision(f"acme-{status}", status=status, paths=["ghost/*"])
                self.assertEqual(len(self.dead(acme)), 1)

    # 6 -- linked worktrees

    def worktree(self, main, name):
        path = self.elsewhere / name
        git(main, "worktree", "add", "-q", "-b", name, str(path))
        return path

    def test_a_decision_in_a_worktree_is_checked_against_the_worktrees_files(self):
        acme = self.one_decision(
            files={"src/old.py": "x\n"}, paths=["src/old.py", "src/new.py"]
        )
        wt = self.worktree(acme, "wt")
        git(wt, "mv", "src/old.py", "src/new.py")
        found = self.dead(wt)
        self.assertEqual(len(found), 1, found)
        self.assertIn("src/old.py", found[0])  # removed only in the worktree
        self.assertNotIn("src/new.py", found[0])  # present only in the worktree
        main_found = self.dead(acme)  # the main checkout still has the old layout
        self.assertEqual(len(main_found), 1, main_found)
        self.assertIn("src/new.py", main_found[0])

    def test_a_worktree_of_the_named_sibling_stands_for_that_sibling(self):
        acme = self.one_decision(repo="widgets", paths=["src/old.py", "src/new.py"])
        widgets = self.repo("widgets", {"src/old.py": "x\n"})
        wt = self.worktree(widgets, "wt")
        git(wt, "mv", "src/old.py", "src/new.py")
        # the project linted is the worktree; acme's records are read beside it
        self.put(wt, ".claude/noemeo-guard.json",
                 json.dumps({"decision_roots": ["docs/decisions", "../acme/docs/decisions"]}))
        found = self.dead(wt)
        self.assertEqual(len(found), 1, found)
        self.assertIn("src/old.py", found[0])

    def test_a_worktree_of_a_sibling_stands_for_it_under_star(self):
        acme = self.one_decision(repo="*", paths=["src/old.py", "src/new.py"])
        widgets = self.repo("widgets", {"src/old.py": "x\n"})
        wt = self.worktree(widgets, "wt")
        git(wt, "mv", "src/old.py", "src/new.py")
        self.put(wt, ".claude/noemeo-guard.json",
                 json.dumps({"decision_roots": ["docs/decisions", "../acme/docs/decisions"]}))
        found = self.dead(wt)
        self.assertEqual(len(found), 1, found)
        self.assertIn("src/old.py", found[0])

    # 7 -- untracked and ignored files

    def test_untracked_files_count_and_ignored_ones_do_not(self):
        acme = self.one_decision(
            files={".gitignore": "build/\n"}, paths=["src/new.py", "build/out.js"]
        )
        self.put(acme, "src/new.py")  # untracked, not ignored
        self.put(acme, "build/out.js")  # ignored
        found = self.dead(acme)
        self.assertEqual(len(found), 1, found)
        self.assertIn("build/out.js", found[0])

    def test_untracked_and_ignored_files_in_a_sibling(self):
        acme = self.one_decision(repo="widgets", paths=["src/new.py", "build/out.js"])
        widgets = self.repo("widgets", {".gitignore": "build/\n"})
        self.put(widgets, "src/new.py")
        self.put(widgets, "build/out.js")
        found = self.dead(acme)
        self.assertEqual(len(found), 1, found)
        self.assertIn("build/out.js", found[0])

    # 8 -- folders that are not (readable) repositories

    def test_siblings_that_are_not_repos_are_skipped(self):
        acme = self.one_decision(repo="*", paths=["src/*.py", "ghost/*"])
        (self.parent / "notes").mkdir()
        (self.parent / "stray.txt").write_text("x\n")
        self.repo("widgets", {"src/w.py": "x\n"})
        found = self.dead(acme)
        self.assertEqual(len(found), 1, found)
        self.assertIn("ghost/*", found[0])

    def broken(self, name):
        path = self.parent / name
        (path / ".git").mkdir(parents=True)  # a .git folder Git can't read
        return path

    def test_star_with_an_unreadable_sibling_and_no_match_elsewhere_is_silent(self):
        # the match might be in the repo that could not be read
        acme = self.one_decision(repo="*", paths=["src/*.py", "ghost/*"])
        self.broken("widgets")
        self.assertEqual(self.dead(acme), [])
        self.assertEqual(self.warnings(acme), [])

    def test_star_with_an_unreadable_sibling_and_a_match_elsewhere_is_silent(self):
        acme = self.one_decision(files={"src/a.py": "x\n"}, repo="*", paths=["src/*.py"])
        self.broken("widgets")
        self.assertEqual(self.warnings(acme), [])

    def test_star_with_an_unreadable_own_repo_and_no_match_elsewhere_is_silent(self):
        acme = self.one_decision(repo="*", paths=["src/*.py"])
        self.repo("widgets")
        shutil.rmtree(acme / ".git")
        (acme / ".git").mkdir()
        self.assertEqual(self.warnings(acme), [])

    def test_star_with_an_unreadable_own_repo_and_a_match_elsewhere_is_silent(self):
        acme = self.one_decision(repo="*", paths=["src/*.py"])
        self.repo("widgets", {"src/w.py": "x\n"})
        shutil.rmtree(acme / ".git")
        (acme / ".git").mkdir()
        self.assertEqual(self.warnings(acme), [])

    def test_a_broken_sibling_does_not_stop_a_named_healthy_sibling_being_checked(self):
        acme = self.one_decision(repo="widgets", paths=["src/*.py", "ghost/*"])
        self.broken("aaa-broken")
        self.repo("widgets", {"src/w.py": "x\n"})
        self.broken("zzz-broken")
        found = self.dead(acme)
        self.assertEqual(len(found), 1, found)
        self.assertIn("ghost/*", found[0])  # the live glob is seen, the dead one named

    def test_a_broken_sibling_is_not_a_reason_to_skip_a_decision_that_is_not_for_it(self):
        acme = self.one_decision(paths=["ghost/*"])  # no `repo`: only its own repo
        self.broken("widgets")
        self.assertEqual(len(self.dead(acme)), 1)

    def test_a_named_sibling_that_is_broken_is_silent(self):
        acme = self.one_decision(repo="widgets", paths=["src/*.py"])
        self.broken("widgets")
        self.assertEqual(self.dead(acme), [])

    def test_a_broken_own_repo_does_not_crash_or_warn(self):
        acme = self.one_decision(paths=["ghost/*"])
        shutil.rmtree(acme / ".git")
        (acme / ".git").mkdir()
        self.assertEqual(self.dead(acme), [])

    def test_an_unreadable_git_folder_does_not_crash(self):
        if os.geteuid() == 0:
            self.skipTest("root reads anything")
        acme = self.one_decision(repo="*", paths=["src/*.py"])
        widgets = self.repo("widgets", {"src/w.py": "x\n"})
        os.chmod(widgets / ".git", 0)
        self.addCleanup(os.chmod, widgets / ".git", 0o755)
        self.assertEqual(self.warnings(acme), [])  # exit 0, no crash, no false "dead"

    def test_an_unreadable_checkout_folder_does_not_crash(self):
        if os.geteuid() == 0:
            self.skipTest("root reads anything")
        acme = self.one_decision(repo="*", paths=["src/*.py"])
        widgets = self.repo("widgets", {"src/w.py": "x\n"})
        os.chmod(widgets, 0)
        self.addCleanup(os.chmod, widgets, 0o755)
        self.assertEqual(self.warnings(acme), [])

    def test_repo_is_matched_by_exact_name_among_siblings(self):
        # as in_scope_path matches it: no path, no other spelling
        self.repo("widgets")
        git_dir = self.elsewhere / "outside"
        git_dir.mkdir()
        git(git_dir, "init", "-q")
        for n, name in enumerate(("../elsewhere/outside", "Widgets", "./widgets")):
            with self.subTest(repo=name):
                acme = self.one_decision(f"acme{n}", repo=f'"{name}"', paths=["ghost/*"])
                self.assertEqual(self.dead(acme), [])
        acme = self.one_decision(repo="widgets", paths=["ghost/*"])
        self.assertEqual(len(self.dead(acme)), 1)

    def test_a_git_call_that_times_out_counts_as_unreadable(self):
        acme = self.one_decision(paths=["ghost/*"])
        found = load(acme).decisions[0]
        self.assertEqual(decisions._dead_globs(found, acme, {}), ["ghost/*"])
        hung = subprocess.TimeoutExpired("git", 1)
        with mock.patch.object(decisions.subprocess, "run", side_effect=hung) as run:
            self.assertEqual(decisions._dead_globs(found, acme, {}), [])
        self.assertIsNotNone(run.call_args.kwargs.get("timeout"))

    # check_paths

    def test_check_paths_false_skips_path_warnings_but_keeps_errors(self):
        acme = self.one_decision(repo="*", paths=["ghost/*"])
        self.put(acme, "docs/decisions/dup.md", record("acme-d"))  # duplicate id: an error
        self.repo("widgets")
        corpus = load(acme)
        errors, warnings = decisions.lint_corpus_located(corpus, acme)
        fast_errors, fast_warnings = decisions.lint_corpus_located(corpus, acme, check_paths=False)
        self.assertTrue(errors)
        self.assertTrue(any("no tracked file" in w for w in warnings), warnings)
        self.assertEqual(fast_errors, errors)
        self.assertFalse(any("no tracked file" in w for w in fast_warnings), fast_warnings)

    def test_the_cli_lint_still_checks_paths(self):
        acme = self.one_decision(paths=["ghost/*"])
        self.assertEqual(len(self.dead(acme)), 1)
