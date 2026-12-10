# Migrations and seat runbook

This is the part of the project a GitHub issue cannot carry: the state of the
AutoCAD seat, the settings a plot leaves behind, and the failures that only
happen on a machine where AutoCAD is running. Read this before changing code or
settings on a working seat. Code changes are in [`CHANGELOG.md`](CHANGELOG.md).

## Rules for an agent working on a seat

1. **Never add a dialog to `KNOWN_DIALOGS` to get past it.** An unknown dialog is
   a blocked command, not a click. Find which sysvar or argument opened it.
2. **Never close several drawings from the server's COM session.** One drawing
   per process (`seat_drain`) is the only shape measured not to crash AutoCAD
   2027; the evidence is below.
3. **Never save a drawing that a scan, a publish or a preflight opened.** Those
   opens are read-only. `seat_drain` closes with `Close(False)` on purpose, and a
   drawing with unsaved changes is refused unless `--discard` says to drop them.
4. **Verify on disk.** A tool's `ok` is not a delivered PDF: check the file, its
   page count and its size (`check_pdf.py`).
5. **Probe the seat from one client at a time.** Two COM clients on one seat
   produce `RPC server is unavailable` and can destabilise it.

## Upgrading 0.4.0 → 0.5.0

Nothing in a profile has to change. 0.5.0 adds `auto_autocad.seat_drain`, sets
`FILEDIA=0` for a publish, and restores all three publish sysvars.

The version number is how an installer knows there is something new, so an
install that only follows `main` may keep a cached copy:

```powershell
# a clone: code, docs and the skill all arrive with the pull
cd "<the clone>"
git pull
pip install -e ".[full]"     # only when the dependencies changed

# uvx / pipx (clear the cached build, name the commit when in doubt)
uvx --refresh --from "git+https://github.com/xoaicc/auto-autocad-mcp@d042437[full]" auto-autocad-mcp

# pip
pip install -U --force-reinstall "git+https://github.com/xoaicc/auto-autocad-mcp@d042437#egg=auto-autocad-mcp[full]"
```

Then **restart the MCP server**: the running process keeps the old code.

Verify the upgrade — `seat_drain` does not exist before 0.5.0:

```powershell
python -c "import auto_autocad; print(auto_autocad.__version__)"   # 0.5.0 or newer
python -m auto_autocad.seat_drain                                   # lists the seat
```

### The skill is not code — link it once

The client only reads skills from its own folder (`.agents\skills\`,
`.trae\skills\`, `.claude\skills\`), so a clone does not put the pipeline skill
in front of the agent by itself. Point a junction at the clone instead of
copying: the copy goes stale on the first `git pull`, the junction does not.

```powershell
New-Item -ItemType Junction -Path "<workspace>\.agents\skills\auto-autocad-pipeline" `
         -Target "<the clone>\skills\auto-autocad-pipeline"
# Trae: the same, under <workspace>\.trae\skills\
```

Check it with `Get-Item <path> | Select-Object LinkType, Target` (must say
`Junction`), then reopen the client. The skill is current when
`references\contributing.md` sits next to `SKILL.md` — a copy from before 0.5.0
does not have it.

## The publish never finishes

**Symptom.** `sheet_set(publish=True)` returns a timeout, no PDF, and the seat
shows a modal dialog.

**Cause, in the order to check:**

1. *Select List of Sheets* — the publish is waiting for a file picker because
   `FILEDIA` is 1. 0.5.0 sets it to 0 for the publish; on 0.4.0 nothing did.
2. *Sheet Set Manager - DST File Not Found* — expected, and in `KNOWN_DIALOGS`.
3. The job is simply long. Measured on this machine: **14 sheets / 7 drawings ≈
   2 min 34 s**, so 24 sheets needs 4 minutes or more. A client timeout of 3
   minutes reports failure while AutoCAD keeps plotting.

**Do this.** Check whether the PDF appeared anyway before re-running:

```powershell
Test-Path "<the pdf_path the call reported>"
python skills/auto-autocad-pipeline/scripts/check_pdf.py "<that pdf>" --expect-pages <N>
```

If it is there, nothing was lost — raise `COM_CALL_TIMEOUT` and the MCP client's
own timeout (≥ 6 minutes for a 24-sheet set) and do not publish again.

## Drawings pile up in the seat after a scan

**Symptom.** `sheet_discover` over a folder finishes, and `seat_health` reports
one open drawing per file read.

**Cause.** A layout list comes from the drawing, so discovery opens every drawing
it reads, and it leaves them open (see the crash below).

**Do this.**

```powershell
python -m auto_autocad.seat_drain --under "P:\path\to\drawings"          # plan only
python -m auto_autocad.seat_drain --under "P:\path\to\drawings" --yes    # close
```

A drawing scanned or plotted is marked modified by AutoCAD itself (plot and xref
work dirty it), so the drain will call it `dirty` and refuse it. That is correct:
`--discard` drops the in-memory change and leaves the file on disk untouched.

**Verify.** `seat_health` reports `document_count: 0`.

## AutoCAD crashes during COM work

**Symptom.** `acad.exe` disappears mid-job; the next call fails with
`RPC server is unavailable` or `The object invoked has disconnected from its
clients`; Windows records an Application Error for `acad.exe`.

**Measured 2026-12-04 on AutoCAD 2027 (32.0.156.0).** A scan that closed seven
drawings inside the server's COM session crashed `acad.exe` with heap corruption
(`0xc0000374`, `PCH_BF_FROM_ntdll`) in **two of three runs**. The same scan with
no closes finished cleanly, and closing the same seven drawings **one per fresh
process** never failed. The seat had crashed four times before in the same two
weeks, so the machine is not innocent either.

**Do this.** Restart AutoCAD, re-open the seat, and do not repeat the operation
that crashed it — drain with `seat_drain`, never with a loop of `Close()` inside
one session. Check what Windows recorded before blaming the tool:

```powershell
Get-WinEvent -FilterHashtable @{LogName='Application'; ProviderName='Windows Error Reporting'; StartTime=(Get-Date).AddHours(-2)} |
  Where-Object { $_.Message -match 'acad\.exe' } | Select-Object TimeCreated
```

## A sysvar is left changed

**Symptom.** Dialog boxes stop appearing in AutoCAD, or plots behave differently
after a tool ran.

**Cause.** `publish_set` changes three sysvars for the job: `PUBLISHCOLLATE=1`,
`BACKGROUNDPLOT=0`, `FILEDIA=0`. 0.5.0 reads the old values first and puts them
back (the result's `restored` says what went back); an interrupted or crashed run
can skip the restore.

**Do this.** In AutoCAD:

```text
(getvar "FILEDIA")          → should be 1 for normal work
(setvar "FILEDIA" 1)
```

`PUBLISHCOLLATE=1` and `BACKGROUNDPLOT=1` are the defaults to return to.

## A path is refused

**Symptom.** `Path rejected: '...' is not inside any allowed directory`.

**Cause.** The core's `security.validate_path` checks `ALLOWED_PATHS`.

**Do this.** Add the project root to the environment the server starts with:

```powershell
$env:ALLOWED_PATHS = "P:\AI Research\AutoCAD AI;D:\Projects"
```

Restart the server afterwards.

## The tools have the wrong names or project values

**Symptom.** Tools are named `auto_*` instead of the project prefix, or the code
prefix, plot style or sheet layout is wrong.

**Cause.** `AUTO_AUTOCAD_PROFILE` is unset or points somewhere else; the built-in
neutral profile is in use.

**Do this.** Point it at the project profile, then confirm with the profile tool:

```powershell
$env:AUTO_AUTOCAD_PROFILE = "P:\AI Research\AutoCAD AI\mcp\auto-autocad-mcp\examples\k8ct1.profile.json"
```

`<prefix>_profile` returns the merged profile actually in use.

## Plot preflight reports a missing device or style

**Symptom.** `plot_preflight` flags `device`, `plot_style`, `scale` or `paper` on
a layout.

**Cause.** The layout points at a `.ctb`/`.pc3` that is not installed on this
machine — a profile built elsewhere still names those files.

**Do this.** Install the missing file under
`%APPDATA%\Autodesk\AutoCAD <year>\R26.0\enu\Plotters\`, or change the layout's
plot style. A `device` of `"None"` is not a failure by itself: publish assigns
the PDF device from the profile.

## Before reporting a tool bug

Collect, in this order: `seat_health` (ready, dialogs, document count), the tool
call's full result, the artifact on disk if it should exist, and the Windows
Application Error entry for `acad.exe` if the seat died. A seat that is down
makes every tool look broken.
