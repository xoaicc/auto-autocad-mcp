# Capturing what a job teaches — quick reference

The long form, with the promotion steps and the review checklist, is `CONTRIBUTING.md`
at the repository root. This copy travels with the skill, so it works when the skill is
copied into a client's skills folder on its own.

## When

- **Noticed in use.** The same tool sequence or the same arguments for the second time
  in a session; a manual step outside the tools (a sysvar, a dialog clicked past, an
  Excel fix-up) that keeps returning; the same throw-away script written twice; the same
  project value typed on every call. Finish the job, then ask once, in one line:
  *"`<what>` has now been done by hand three times. Make it a `<profile key | recipe |
  tool>`?"* Never build it before the answer, never interrupt a publish to ask.
- **Asked to keep it.** "Save this", "make it reusable", "lưu lại để dùng sau": capture
  it in the same turn, name the rung, and say what still needs the user.

## Where — lowest rung first

| Learned | Goes to |
|---|---|
| A project value: prefix, layer, `.ctb`, frame cells, units | a profile key |
| A project procedure: stage order, folders, naming, delivery checks | `docs/recipes/<name>.md` in the project workspace |
| A capability the tools cannot express | a module in `auto_autocad/` + a tool in `server.py` |
| A seat failure: dialog, timeout, crash, sysvar | a `MIGRATIONS.md` entry |

## The entry

Append to `auto-autocad.candidates.md` at the project root, beside
`auto-autocad.profile.json` — never in the public repository, never with client names,
credentials, or another machine's paths.

```markdown
## <YYYY-MM-DD> — <one-line title>

- **trigger**: noticed | requested
- **job**: <drawing set, folder, tool call that showed it>
- **repeats**: <n times, dates>
- **done by hand**: <the steps, or the path of the throw-away script>
- **evidence**: <commands, artifact with size and page count, seat_health before/after>
- **proposal**: profile key `<dotted.key>` | recipe `<name>` | tool `<prefix>_<name>` | MIGRATIONS
- **generalises?**: <a second drawing or project it would work on, or why not>
- **risk**: <a sysvar, a schema change, a long job, a new dependency>
- **decision**: pending | accepted (<date>, <commit or PR>) | rejected (<why>)
```

No evidence, no entry: quote the call and the file, not what a tool "should" do.

## Before it ships

A test against `tests/fakes.py` that fails without the change; a live run on a **copy**
of a real drawing with numbers (pages, bytes, entity counts, seat state); a
`CHANGELOG.md` line under *Unreleased*; a `MIGRATIONS.md` line if the seat or an old
profile is affected.

## How it lands

`main` is what a machine reads, so it moves only through a reviewed pull request —
documentation included. Branch off `main` (`fix/...`, `feat/...`, `docs/...`), commit
there, push the branch, open the PR with `gh pr create` and put the live evidence in its
body. The owner reviews and merges. An agent never commits on `main`, never merges its
own pull request, never force-pushes.

## Never

Add a dialog to `KNOWN_DIALOGS` to get past it; close several drawings in the server's
COM session; save a drawing a scan opened; claim success from a tool's `ok`; change the
profile schema without a migration note; commit on `main`; merge your own PR, force-push,
or open a PR on the owner's behalf without being told to.
