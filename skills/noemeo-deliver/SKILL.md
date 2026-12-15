---
name: noemeo-deliver
description: Takes a change in a Noemeo repo from request to open pull request -- plan, branch, implement, tests by noemeo-test-engineer, review by noemeo-code-reviewer until it's Ready, then commit, push and PR -- one step at a time, without skipping the test or review step. Use when asked to deliver, implement and land, or "take to PR" a change, fix or feature end to end, or when a change is implemented and only tests, review and the PR remain. Not for research studies (noemeo-research) or design-only work (noemeo-backend-architect), and not Claude Code's /ship command (Claude Ship), which starts from finished work and watches the open PR.
---

# Deliver a change

The main session runs this chain itself. It plans and implements, then
hands testing and review to their roles' agents in fresh contexts.
Each step has an exit condition; don't move on until it's met. Tell
the user in one line when each step starts.

## 1. Plan

- Read the repo's `CLAUDE.md`, its decision log (`docs/decisions/`) and
  the foundation's (`../noemeo-foundation/decisions/`, if checked out).
- A `CLAUDE.local.md` at the worktree root is the task's brief: plan
  against its requirements and criteria.
- Restate the change: what changes, what doesn't, which repos, and how
  you'll know it works.
- A non-trivial design (new boundaries, data custody, a new service or
  provider) goes through `noemeo-design-review` first. A design that
  still needs deciding goes to `noemeo-backend-architect`, not into code.
- Make the door call (see "Merge danger" below): a one-way door is
  named in the plan and is the user's to confirm before you build it.
- Say whether the change moves files, adds a new kind of path or adds a
  component. If so, step 3 checks decision scopes ("Decision scopes").
- Ask the user only what's undecided and theirs to decide: scope, data
  use, paid calls and their budget. A choice with a conventional
  default is made and stated.

**Exit:** a short plan the user has seen, with its open decisions
settled and, for a one-way door, the user's confirmation.

### Merge danger

Every change gets two calls, made in the plan and restated in the PR:

- **Door.** A **two-way door** is undone by reverting the merge. A
  **one-way door** isn't, because something outside the branch has
  already changed by the time you'd revert:
  - stored data written in a new format that older code, or releases
    still installed, must read;
  - stored data deleted or migrated in place;
  - a contract that other repos or clients still in use depend on,
    removed or changed;
  - anything sent, published or released, including what a merge
    triggers on its own (a deploy, a package or app release, a message
    to users).

  A staged or flagged rollout is two-way only until the first write in
  the new format. The repo's `CLAUDE.md` and decision log may name more
  one-way changes; they count too.
- **Blast radius.** What breaks if the change is wrong, and who
  notices: users' data, installed clients, other repos, cost, or only
  this repo's own checks.

The author grading its own change is the weakest judge of it. Be most
doubtful of "two-way, small blast radius", and name the reason for each
call so a reader can disagree with it. Confirming a one-way door
approves building it, not the deploy, release or send itself; those
still need the approval the working agreement asks for.

## 2. Branch

- Never commit to a default branch. Branch from the PR's base, fetched
  fresh: the repo's default (`origin/HEAD`), or `dev` where the repo
  promotes `dev` to `prod`.
- Several repos get one branch each, with the same name.
- Note anything already uncommitted in the tree, and leave work that
  isn't yours alone.
- If the worktree root has no `CLAUDE.local.md`, offer the user a brief
  (`noemeo-brief`). It is never required: go on without one if they
  decline.

**Exit:** on a fresh branch from the right base.

## 3. Implement

Work as the implementation role (`../../roles/engineering/implementation.md`
relative to this skill's base directory); read it before the first edit.

- Write code that reads like the code around it.
- Keep the change to what the plan needs: no unrequested refactors or
  speculative abstractions.
- If the agreed design turns out wrong or incomplete once you build it,
  stop and say so; a change to boundaries, data models or technology
  goes back to step 1, not into the code.
- Keep to the repo's boundaries (drivers read configuration, agents
  receive plain parameters) and its rules on secrets and data, and to
  `../../roles/working-agreement.md` (relative to this skill's base
  directory) for AWS profiles and paid calls.
- Run the repo's own checks (lint, format, tests) until they pass.
- Fold back: working knowledge the task produced that will outlast it
  (a new hazard, convention or boundary) goes into the relevant
  permanent `CLAUDE.md`, so review sees it. The task's requirements
  stay in its spec; a `CLAUDE.md` gets at most one line pointing there.
- With a brief, keep it out of Git: as untracked work it would change
  the reviewed fingerprint, and `git add -A` would commit it.
  - `git check-ignore -q CLAUDE.local.md` must succeed; if it doesn't,
    add the exclude entry the way `noemeo-brief` does.
  - `git ls-files --error-unmatch CLAUDE.local.md` must fail. If it
    succeeds, the brief is tracked or staged: ask the user before
    `git rm --cached CLAUDE.local.md`.

### Decision scopes

A decision reaches an agent only where its scope matches, so a move can
silence a rule without an error. Do this when the change:

- moves, renames or deletes files or folders, within a repo or to another;
- adds a kind of path no scope anticipated: a new top-level folder, a
  package, a file type with its own rules;
- adds or splits off a component: a service, package, contract, client,
  repo, or anything deployed or versioned on its own;
- renames or replaces a command that decisions name in `commands`;
- renames a repo, changes `decision_roots`, or moves a document that
  holds decisions.

A new file or function inside a folder that existing globs cover isn't a
trigger. The plan says whether the change is one; the check runs here, on
the real diff (`git diff -M --name-status` against the merge base with
the PR's base, plus untracked files).

1. **List the decisions to look at**: those in this repo's
   `decision_roots`, and in the roots that sibling checkouts'
   `.claude/noemeo-guard.json` list, whose globs can match here (`repo`
   names a repo this change touches, or is `"*"`). Marked sections of
   documents count. If no roots anywhere apply, say so and skip the rest.
2. **Find the candidates from both sides.**
   - *From the old paths:* search the decisions' `paths` and `commands`
     for what moved or went away. `lint` warns about a glob that now
     matches nothing in the repo it is for, if that is checked out beside
     this one, but not about one that still matches something else.
     `resolve --diff` lists a moved file only under its new path.
   - *From the content, always:* for each tree that moved or was added,
     say what it now holds (a contract, request handlers, model settings,
     deployed code, a client). Then read every summary in the index
     (`decisions.py index`), and open each decision that could govern
     such a thing, **including those whose globs name neither path**. A
     search by path can't find a decision that should have covered this
     code and never did.
3. **Judge by what each decision governs, not by where its files went.**
   Read its text, its amendments and its review checks, and ask which
   files could break each check. Following a moved file can be wrong: a
   rule about deployed code doesn't move to a local adapter because one
   file did, and its scope may have lacked the deployed side all along.
4. **Check the repo.** Without `repo`, globs match only the repo that
   holds the decision, so files that live in another repo, moved there or
   there all along, need `repo`. That other repo must list this decision
   root in its own `decision_roots`, or its sessions get nothing. If it
   doesn't, propose that as its own change there.
5. **Propose, one row per decision:** old scope, new scope, why, the
   files each glob gained or lost, and anywhere else the new globs match.
   Keep it narrow. Name the scopes that widen, the paths left dead on
   purpose (code still to come), and the decisions you considered and
   left alone. Report decision *text* that names old paths; don't edit it.
6. **Wait for the owner's approval** of each current decision's scope.
   Then change the scope alone and add the date to `origin`
   (`noemeo-decisions` says what may change in place). It lands in this
   change or, when the decisions live in another repo, in its own
   reviewed PR; name it and the order in the PR body.
7. **Verify.** Each glob matches a tracked file
   (`git ls-files ':(glob)<glob>'` in the repo it is for) or is one left
   dead on purpose, no scope lost a file it governs (compare with what
   the old globs matched at the merge base), and
   `decisions.py --project <repo> resolve --path <file>` returns the
   decision in each repo it governs. In a linked worktree, a root in a
   sibling repo is read from that repo's main checkout, so the new scopes
   show there only once that checkout has them.

**Exit:** the change works and the repo's checks pass, and each decision
scope proposed is approved, or declined or deferred by the owner.

## 4. Tests: noemeo-test-engineer

Spawn `noemeo-test-engineer` for every behaviour the change adds or
alters that no existing test would catch. Give it:
- every repo's absolute path and branch, as one task when the change
  spans several;
- the behaviours to cover, and each boundary the change crosses (an
  API, a file or config format, settings kept in step across repos,
  older clients still supported), with who is on the other side;
- what may not be touched (real data, paid calls, secrets).

It writes tests only, proves each can fail, and wires them into the
repo's checks.

Skip it only for a change with no behaviour to test (documentation,
configuration text), and say so in the PR.

**Exit:** the new tests pass and the agent has shown they fail without
the change; each boundary the change crosses is pinned on both sides,
or the gap is named for the PR's test plan. A smoke test against a
live environment is never the agent's to run: it goes in the test plan
for the user.

## 5. Review: noemeo-code-reviewer

- Spawn `noemeo-code-reviewer` on the branch against its PR base, naming
  each repo by absolute path. Run it on Opus (the Agent tool's `model`)
  when the change touches shared code other components call (a trunk
  module such as metering or entitlements), money or credits,
  concurrency or leases, IAM or deploy access, or security; its default
  model is fine for leaf code, docs and config. Give it:
  - what the change is for and the risky parts to probe, including
    each boundary it crosses and where the other side lives;
  - your door call and blast radius, for it to confirm or challenge.
    If review turns a two-way door into a one-way one, get the user's
    confirmation before the PR;
  - the decision scopes you changed, proposed or judged unaffected, for
    it to look for ones you missed. A decision a move left without
    delivery is a defect unless the owner declined or deferred it;
  - what it may not do (paid calls, AWS calls, secrets).
- An access change also gets `noemeo-iam-review`: when the diff touches
  an `aws_iam_*` resource, a policy document, a trust policy, or a
  workflow that assumes a cloud role (`id-token: write`,
  `configure-aws-credentials`), tell the reviewer to run that skill too
  and include its findings table. Its verdict goes in the PR body. A
  hand read of the plan is not a substitute, and neither is a review
  run after the apply.
- Fix every defect and any nit worth fixing. Then send the fixes back
  to the same reviewer (SendMessage) for a re-review of the delta.
  When a fix touches shared, billing or concurrent code, the delta is
  not enough: ask for a full re-review of each function the fix
  changed and of its callers, because fixes written under review
  pressure are where regressions come in. The same holds for fixes to
  findings from a PR review bot or a person.
  Repeat until every repo is **Ready** or **Ready with nits**.
- The PR gate compares the reviewed fingerprint with the tree as it is.
  Any edit after the last verdict, formatting included, needs one more
  confirming round.
- Run a formatter only on files you changed, with the repo's own
  configuration. Another repo's settings rewrap files you never meant
  to touch.

**Exit:** a Ready or Ready-with-nits verdict on the final state of
every branch.

## 6. Pull request

- Commit in logical pieces, ending each message with the attribution
  lines the session gives, and keep the repo's commit identity.
- Write the PR body with the file tool, **outside the repo** (the
  session's scratchpad or a temp directory), and pass it with
  `--body-file <path>`. A file inside the repo is untracked work: it
  changes the reviewed fingerprint, and the gate denies the PR. Don't
  put the body in an inline quoted `--body "..."` either: the guard
  reads backticks and `$(` there as commands. It only skips a heredoc
  that feeds `git commit` or `gh pr`; a heredoc feeding anything else,
  `cat > file` included, is scanned.
- The body opens with the merge danger: the door call and the blast
  radius, each with its reason, and any change to them in review. The
  user may merge as soon as a PR looks ready, so this comes before
  anything else.
- Right after it, a section of its own, **Notes for QA**: what your
  tests don't cover. Ask the test engineer and the reviewer for it
  explicitly, and add what you know yourself: each behaviour the change
  affects that no test pins (a case caught only by a later check, not by
  its own test; a failure case without its own test; what a mock can't
  show, such as real concurrency, idempotency tokens or a service's own
  error details; anything left to a live run), each with why it isn't
  covered and what would show it working. Mark each one **QA can try**
  or **live or deploy only**. Write "None" when there is nothing. QA
  reads this section first, so it never sits at the end of a long body.
  The notes are leads for QA, not its scope: don't phrase them as the
  only things to test.
  Then the body covers:
  - what changed and why;
  - the evidence (measured numbers, test counts);
  - the review rounds, and what was fixed or accepted -- for every PR,
    docs and config included, and with each accepted residual's worst
    case;
  - for a change that triggers "Decision scopes": the scopes updated
    with the owner's approval, those declined or deferred, or that none
    needed it;
  - anything the change needs to go live (deploy order, a plugin
    update, another repo's PR first);
  - a test plan, with what's left unchecked marked as such (and listed
    in the Notes for QA);
  - with a brief, its final text, as the record of what the work was
    done against, folded in a `<details>` block with a blank line after
    `</summary>` so its Markdown renders. The brief itself is never
    committed.
- GitHub caps the whole body, and each comment, at 65,536 characters.
  If the brief doesn't fit beside the rest of the body, put as much as
  fits, split at a heading, and after the PR opens add the rest with
  `gh pr comment <number> --body-file <file outside the repo>`, one
  comment per chunk, in order.
- Push and open the PR in one command that **starts with
  `cd <repo> &&`**. The gate recognises only that leading form; with
  anything else (`cd X;`, a variable assignment first, a later `cd`),
  it checks the session's working directory instead.
- Several repos: open the PR others depend on first, and say the order
  in each body.
- Mark a PR as a draft whenever it isn't ready to merge: the user may
  merge any PR that looks ready, at any time.
  - Open it with `--draft` if more is still to come on its branch: a
    follow-up commit the user asked for, a fix waiting on a CI or
    deploy check, or a dependent repo's PR that may change it.
  - Before adding work to a PR that is already open, check its state
    (`gh pr view <number> --json state`). If it is merged or closed,
    start a new branch from the fresh base and a new PR; never push to
    the merged branch. If it is open, mark it a draft
    (`gh pr ready <number> --undo`) before the first new edit, not when
    you push.
  - Mark it ready (`gh pr ready <number>`) only after the reviewer's
    Ready or Ready-with-nits verdict on the tree as it now stands
    (step 5's confirming round), and tell the user it is ready. The
    gate doesn't check `gh pr ready`, so this rule is the only guard.

**Exit:** PR links in hand. Report them with what's left for the user:
merging, deploying, and decisions the change surfaced. Never merge or
deploy unless asked.
