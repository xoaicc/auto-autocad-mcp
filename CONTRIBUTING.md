# Contributing — for people, and for the agent driving this MCP

This server is extended while it is used: an agent runs a real shopdrawing job, meets
something the tools cannot express, and that job is the only place the requirement is
written down. This file says **when to capture that**, **where it belongs**, and **what
proof it needs before it ships**. The seat runbook is [`MIGRATIONS.md`](MIGRATIONS.md);
what changed in each version is [`CHANGELOG.md`](CHANGELOG.md).

## How a change gets in

`main` is what a machine reads, so it only moves through a reviewed pull request. This
applies to documentation as much as to code: a paragraph is still a change someone has
to read.

```text
branch  →  commits  →  push the branch  →  pull request  →  review  →  merge
```

1. **Branch off `main`**, never commit on it. Name the branch for the change, not for
   the person: `fix/publish-filedialog`, `feat/sheet-crop`, `docs/contribution-flow`.
2. **Commit small and say why** in the message; the diff already says what.
3. **Push the branch** and open the pull request with `gh pr create`. The body carries
   what the change does, the live evidence from §4 (numbers, artifact, seat state), and
   what it does not change.
4. **The owner reviews and merges.** An agent does not merge its own pull request, does
   not force-push `main`, and does not re-push straight to `main` because the PR is
   taking a while. If CI fails, fix it on the branch.

A direct push to `main` is a mistake, not a shortcut: it cannot be reviewed, and a
machine that pulled it cannot tell a reviewed change from an unreviewed one.

## 1. The two triggers

**A. Noticed in use — the agent asks.** One of these fired:

- the same sequence of tool calls, with the same arguments, for the second time in a
  session (or the third time in a week);
- a step done by hand outside the tools — a sysvar typed, a dialog clicked past, an
  Excel fix-up — that keeps coming back;
- the same throw-away script written twice for the same job;
- the same failure explained twice (that one is a `MIGRATIONS.md` entry, not a feature);
- the same project value passed as a tool argument on every call (that one is a
  profile key, not code).

Then: **finish the job first**, and ask once, in one line, with the proposal and the
risk — *"I have done this three times by hand now: `<what>`. Make it a `<profile key |
recipe | tool `<name>`>`, or leave it as it is?"* Never implement a noticed candidate
before the answer, and never interrupt a publish or a plot to ask.

**B. Asked to keep it — "save this", "make it reusable", "lưu lại để dùng sau".**
No detection debate: capture it immediately in the same turn, state which rung of the
ladder it lands on, and say what still needs the owner (a live run, a decision, a PR).

## 2. The promotion ladder — where a capture belongs

Take the lowest rung that works. A higher rung costs tests, a live run and a review.

| The thing you learned | Where it goes | What changes |
|---|---|---|
| A project value: code prefix, source layer, `.ctb`, frame cells, units, headings | **Profile key** (`auto-autocad.profile.json`) | Config only — no code |
| A project procedure: stage order, folder layout, naming, the checks before delivery | **Recipe** — `docs/recipes/<name>.md` in the project workspace, plus profile keys it needs | A short markdown runbook the agent follows |
| A capability the pipeline cannot express: a new read/write, format, or query | **Tool** — module in `auto_autocad/` + tool in `auto_autocad/server.py` | Code, tests, CHANGELOG |
| The seat misbehaved: a dialog, a timeout, a crash, a sysvar left changed | **[`MIGRATIONS.md`](MIGRATIONS.md)** symptom entry | Docs only |

A tool is the last resort. If the difference between two projects is a value or an
order, it is a profile key or a recipe.

## 3. Where the capture is written

`auto-autocad.candidates.md` at the **project root**, beside `auto-autocad.profile.json`
— append-only, one entry per candidate, never in this public repository. No client
names, no credentials, no paths from someone else's machine: write `<project>` and
`<seat>` instead. Copy this shape exactly, so entries stay skimmable:

```markdown
## <YYYY-MM-DD> — <one-line title>

- **trigger**: noticed | requested
- **job**: <drawing set, folder, tool call that showed it>
- **repeats**: <n times, dates>
- **done by hand**: <the steps, or the path of the throw-away script>
- **evidence**: <commands, artifact on disk with size and page count, seat_health before/after>
- **proposal**: profile key `<dotted.key>` | recipe `<name>` | tool `<prefix>_<name>` | MIGRATIONS
- **generalises?**: <a second drawing or project it would work on, or why it would not>
- **risk**: <a sysvar, a schema change, a long job, a new dependency>
- **decision**: pending | accepted (<date>, <commit or PR>) | rejected (<why>)
```

An entry with no evidence is a wish. Do not write one from memory of what a tool
"should" do — quote the call and the file.

## 4. Promoting an entry

1. Pick the rung from §2 and say it in the candidate's `decision` line.
2. Write the failing test first, against the scripted backend in `tests/fakes.py` —
   the offline suite never needs AutoCAD.
3. Implement the smallest change that passes.
4. **Live-verify on a copy**, never on a drawing the owner needs: a real drawing in a
   temp folder, the tool called once, the artifact checked on disk with numbers.
5. Add the `CHANGELOG.md` entry under *Unreleased*, naming the commit.
6. Add a `MIGRATIONS.md` entry if the seat now behaves differently (a sysvar, a dialog,
   leftover drawings) or an existing profile would break.
7. Commit on a branch and open a pull request (see *How a change gets in*); the PR body
   carries the evidence, and the owner merges. Never commit on `main`.
8. Write the outcome back into the candidate's `decision` line.

`python -m pytest tests -q` must pass before the PR, and the live evidence must be in
the PR body, not only in the chat.

## 5. Definition of done for a contribution

- [ ] a test that fails without the change
- [ ] live evidence with numbers: page count, byte size, entity counts, seat state
- [ ] a `CHANGELOG.md` line under *Unreleased*
- [ ] a `MIGRATIONS.md` line if the seat or an old profile is affected
- [ ] no new dependency without a sentence saying why
- [ ] the version in `pyproject.toml` and `auto_autocad/__init__.py` bumped only at a
      release, in both places at once

## 6. Never

- add a dialog to `KNOWN_DIALOGS` to get past it — find the sysvar or the argument
  that raised it (`MIGRATIONS.md`, rule 1);
- close several drawings inside the server's COM session — use
  `python -m auto_autocad.seat_drain`, one drawing per process;
- save a drawing that a scan, a publish or a preflight opened;
- claim a capability works from a tool's `ok` — check the artifact on disk;
- change the profile schema without a `MIGRATIONS.md` note: a profile written for the
  previous version must keep working;
- commit on `main` without a branch and a pull request (see *How a change gets in*);
- merge a pull request, force-push `main`, or open a PR on the owner's behalf without
  being told to.

## 7. Reviewing a contribution

Read the test first: does it encode the decision, or only the happy path? Then the live
evidence: is the artifact on disk, and is the seat still clean afterwards
(`seat_health` `ready: true`, no unknown dialog)? Then the ladder: is this a tool that
should have been a profile key? Then the docs: would the next agent find this without
being told?
