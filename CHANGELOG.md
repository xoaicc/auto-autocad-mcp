# Changelog

All notable changes to `auto-autocad-mcp`, newest first. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[SemVer](https://semver.org/): the minor version moves when a tool or a module
appears or changes behaviour, the patch version when a fix does not.

Problems that are not code — a seat that stopped answering, a publish that timed
out, drawings a scan left open — are in [`MIGRATIONS.md`](MIGRATIONS.md), which is
the runbook an agent should read before changing anything on a machine. How a job
teaches the pipeline something new is in [`CONTRIBUTING.md`](CONTRIBUTING.md).

## [Unreleased]

### Added

- `CONTRIBUTING.md` opens with *How a change gets in*: branch off `main`, commit, push
  the branch, open the pull request, the owner reviews and merges. It applies to
  documentation too, and an agent never merges its own pull request or force-pushes
  `main`.
- `CONTRIBUTING.md`: the capture-and-promote loop for an agent driving the pipeline.
  Two triggers — the agent notices a repeat and asks, or the user says to keep
  something — and a ladder deciding where the capture belongs: a project value is a
  profile key, a project procedure is a recipe beside the profile, only a capability
  the tools cannot express becomes a tool, and a seat failure is a `MIGRATIONS.md`
  entry. It carries the `auto-autocad.candidates.md` entry template, the evidence a
  change must bring (a test against `tests/fakes.py`, a live run on a copy, a
  CHANGELOG line), and the list of things never to do.
- The pipeline skill has a *Contributing back* section and a portable
  `references/contributing.md` beside it, so an agent running a job reads the two
  triggers, the ladder and the entry template without being told; the README points at
  both.
- `MIGRATIONS.md` documents running from a clone (pull, restart) and links the skill into
  the client's skills folder as a junction, so a pull updates the skill too instead of
  leaving a stale copy.

### Fixed

- The README's local-wheel install line still named the 0.4.0 wheel.

## [0.5.0] — 2026-12-04

### Added

- `python -m auto_autocad.seat_drain` closes the drawings a scan leaves open, one
  drawing per short-lived process: `--under <folder>` or `--all` selects, the
  default only prints the plan, `--yes` closes, and a drawing with unsaved
  changes is refused unless `--discard` is given. The seat is re-read between
  closes, so indexes are never reused, and a seat that answers nothing is retried
  before the run gives up. (`d543de9`, `5048085`, `359285c`)
- `MIGRATIONS.md`: the runbook for seat and environment problems that a GitHub
  issue cannot carry, linked from the README and the pipeline skill.

### Changed

- `sheet_discover` documents that it opens every drawing it reads and leaves it
  open, and the tool text, the module docstring and the README point at
  `seat_drain`. Closing them from the server's COM session was measured to crash
  AutoCAD 2027 (see `MIGRATIONS.md`). (`d543de9`)

### Fixed

- `publish_set` sets `FILEDIA=0` for the publish and restores it with the other
  two sysvars. A real 24-sheet job stalled on AutoCAD's *Select List of Sheets*
  picker even though the `.dsd` path was already in the `-PUBLISH` command, and
  the MCP call timed out with no PDF written. (`585d48c`)
- `publish_set` restores `PUBLISHCOLLATE` and `BACKGROUNDPLOT` to the values the
  seat had, instead of leaving the publish settings behind; the result says what
  was put back. (`c3091df`)
- `layer_takeoff`, `source_list` and `material_takeoff` read a `.dxf` where it is
  instead of pushing it through the DWG converter, which refused it with "a DWG
  is read by converting it to DXF and no converter is available". (`ca61976`)

### Verified

- Live on AutoCAD 2027 (32.0.156.0), COM backend: the five seat tools against a
  copy of a shopdrawing (`plot_preflight`, `xref_repair(dry_run)`,
  `layer_takeoff`, `drawing_export(.dxf)`, `sheet_build`); a 2-sheet publish
  (503,695-byte PDF, 2 pages) and a 14-sheet / 7-drawing publish (3,711,689-byte
  PDF, 14 pages, `check_pdf --expect-pages 14` PASS, `TOTAL NON-GREY OPS: 0`).
  No dialog appeared in either publish, and `FILEDIA`, `PUBLISHCOLLATE`,
  `BACKGROUNDPLOT` came back as 1/1/1.

## [0.4.0] — 2026-11-29

Initial public release: seat health and dialog guard, xref repair, plot
preflight, the Drawing List and the base-design list read back and re-minted,
title-block and project-frame sheets, the `.dsd` sheet set published to one
multi-page PDF through `-PUBLISH`, layer and material takeoff, and any table or
the bound drawing written as DWG/DXF. Every project constant comes from an
`auto-autocad.profile.json`; the pipeline skill ships in
`skills/auto-autocad-pipeline`.
