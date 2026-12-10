# auto-autocad-mcp

An **electrical shopdrawing workflow** MCP server and Agent Skill for AutoCAD: seat health,
xref repair, plot preflight, Drawing List extraction & code minting, A3 title-block /
project-frame sheets, sheet-set publish to a single grey PDF, layer and material takeoff
(XLSX / CSV / DWG / DXF), and drawing export.

It is a thin **FastMCP 3.x** server built over [`autocad-mcp-pro`](https://pypi.org/project/autocad-mcp-pro/).
On Windows it controls a **live AutoCAD seat** via COM; on other platforms (or when
`AUTOCAD_MCP_BACKEND=ezdxf`) it falls back to the headless **ezdxf** engine.

It is project-agnostic: every project-specific constant (code prefix, source layer, title-block
cell coordinates, plot style, material rules, even the server's name and tool-name prefix) is
loaded from a JSON **project profile**, so adapting to a new project is a config change rather
than a code change.

## Repository layout

| Component | Path |
|---|---|
| MCP server package (`auto_autocad`) | `auto_autocad/` |
| Pipeline Agent Skill & PDF verifier | `skills/auto-autocad-pipeline/` |
| Worked sample profile | `examples/sample.profile.json` |
| Offline test suite & live harness | `tests/` and `tests/live/` |
| What changed in each version | [`CHANGELOG.md`](CHANGELOG.md) |
| Seat and environment runbook (read before touching a live seat) | [`MIGRATIONS.md`](MIGRATIONS.md) |
| How to extend it, and how an agent contributes what a job taught it | [`CONTRIBUTING.md`](CONTRIBUTING.md) |

## Requirements

- **Python >= 3.11** and [`uv`](https://docs.astral.sh/uv/) (recommended).
- **Windows + full AutoCAD** (not AutoCAD LT) for live COM operations and multi-sheet PDF
  publishing.
- `autocad-mcp-pro>=1.8.0,<1.9` (install with `[full]` extra for `openpyxl` XLSX export and
  `pywin32` COM support).

> [!NOTE]
> **Headless `.dwg` read/write support:** Stock `autocad-mcp-pro` 1.8.0 from PyPI supports
> headless `.dxf` via `ezdxf`, headless `.dwg` **reads** via the **ODA File Converter** or
> AutoCAD's `accoreconsole.exe` (`ACCORECONSOLE_PATH`), and headless `.dwg` **writes** via
> the **ODA File Converter** only. Headless `.dwg` writing via `accoreconsole.exe` is not
> included in released `autocad-mcp-pro` 1.8.0 and currently has no public release; without
> ODA File Converter, use `fmt="dxf"` or export on a live Windows AutoCAD COM seat.

## 1. Install

Run directly from GitHub with `uvx`, or build/install from a local checkout:

```powershell
# Run straight from GitHub (includes [full] for XLSX and COM)
uvx --from "git+https://github.com/xoaicc/auto-autocad-mcp[full]" auto-autocad-mcp

# Or from a clone: code, docs and the pipeline skill arrive with git pull
git clone https://github.com/xoaicc/auto-autocad-mcp
cd auto-autocad-mcp
pip install -e ".[full,dev]"

# Or build and install a local wheel
uv build
uv tool install "dist\auto_autocad_mcp-0.5.0-py3-none-any.whl[full]"
```

For local development (including the `dev` extra for `pytest`):

```powershell
pip install "autocad-mcp-pro[full]>=1.8.0,<1.9"
pip install -e ".[full,dev]"
```

## 2. Register the MCP server

Add to your MCP client config (Claude Code, Antigravity, Trae, Cursor, etc.):

```json
{
  "mcpServers": {
    "auto-autocad-mcp": {
      "command": "auto-autocad-mcp",
      "args": [],
      "env": {
        "AUTOCAD_MCP_BACKEND": "com",
        "COM_CALL_TIMEOUT": "300",
        "AUTO_AUTOCAD_PROFILE": "<absolute path to your auto-autocad.profile.json>"
      }
    }
  }
}
```

If running via `uvx` without installing locally, set `"command": "uvx"` and
`"args": ["--from", "git+https://github.com/xoaicc/auto-autocad-mcp[full]", "auto-autocad-mcp"]`.
`AUTO_AUTOCAD_PROFILE` is optional; if omitted, the built-in neutral profile (`auto_*` tools)
is used.

## 3. AutoCAD COM notes

When using the COM backend (`AUTOCAD_MCP_BACKEND=com`), start a full AutoCAD session first (or
leave `CAD_LAUNCH=auto`). Large shopdrawings open slower than the default timeout, so keep
`COM_CALL_TIMEOUT=300` (or higher).

During publish jobs, the modal `"Sheet Set Manager - DST File Not Found"` dialog is expected.
`auto_autocad/dialogs.py::KNOWN_DIALOGS` defines the exact whitelist of dialogs that may be
dismissed automatically; unknown dialogs are never clicked.

A folder scan reads every drawing it finds, and those drawings stay open in the seat: closing
them again from the server's COM session crashed AutoCAD 2027 in testing (heap corruption in
`acad.exe`; the evidence is in `auto_autocad/seat_drain.py`'s docstring). Drain them one drawing
per process instead — a plan first, then the same command with `--yes`:

```powershell
python -m auto_autocad.seat_drain --under "P:\AI Research\AutoCAD AI\INPUT"
python -m auto_autocad.seat_drain --under "P:\AI Research\AutoCAD AI\INPUT" --yes
```

A drawing with unsaved changes is reported and left open; `--discard` drops those edits on
purpose. Without `--under`, the command only lists what the seat holds.

## 4. Project profile

Every project-specific setting comes from one JSON file; omitted keys fall back to neutral
built-in defaults. Resolution order (highest wins):

```text
tool argument (non-empty)  >  $AUTO_AUTOCAD_PROFILE  >  <working dir>/auto-autocad.profile.json  >  built-in default
```

Minimal example:

```json
{
  "project": "My Building",
  "codes": { "prefix": "MB1-SD-EL" },
  "source": { "layer": "E-TEXT" },
  "plot": { "style": "MB1.ctb" }
}
```

See [`examples/sample.profile.json`](examples/sample.profile.json) for a full template, or call
`auto_profile` from your MCP client to inspect the active merged profile.

## 5. Install the pipeline skill

The five-stage workflow lives in [`skills/auto-autocad-pipeline`](skills/auto-autocad-pipeline/SKILL.md)
(Agent Skills standard) and includes [`scripts/check_pdf.py`](skills/auto-autocad-pipeline/scripts/check_pdf.py)
for post-publish verification and
[`references/contributing.md`](skills/auto-autocad-pipeline/references/contributing.md),
the capture-and-promote rules that travel with the skill. Copy
`skills/auto-autocad-pipeline` into your client's skills folder:

| Client | Skills directory |
|---|---|
| Antigravity | `<workspace-root>\.agents\skills\` |
| Claude Code | `.claude\skills\` |
| Trae | `.trae\skills\` |

## 6. Run & verify

```powershell
auto-autocad-mcp                               # STDIO (default)
python -m auto_autocad.server                  # STDIO, from checkout
auto-autocad-mcp --transport http --port 8010  # streamable HTTP
```

Verify any published shopdrawing PDF before delivering:

```powershell
python skills/auto-autocad-pipeline/scripts/check_pdf.py "<path-to-published.pdf>" --expect-pages <N>
```

Check that the page count matches the sheet count, `TOTAL NON-GREY OPS: 0`, bookmark order
matches the drawing list, and no `.bak` / `.ds$` / staging leftovers remain in the pack.

## 7. Extending it

The server is meant to grow from the jobs it runs. A new project constant is a profile
key; a new project procedure is a recipe beside the profile; only a capability the
existing tools cannot express becomes a new tool. [`CONTRIBUTING.md`](CONTRIBUTING.md)
carries the whole loop — the two triggers (an agent notices a repeat and asks; or the
user says "save this"), the `auto-autocad.candidates.md` entry template, the test and
live-evidence a change must carry, and what never to do (adding a dialog to
`KNOWN_DIALOGS`, closing drawings in the server's own COM session). The pipeline skill
points at it, so an agent driving the pipeline reads it without being told.

## Tests

Install the `dev` extra first if you have not already (`pip install -e ".[dev]"` or
`pip install -e ".[full,dev]"`), then run:

```powershell
pytest tests -q
```

The offline suite runs against a scripted fake backend (no AutoCAD required). Live tests against
a running AutoCAD seat live in [`tests/live/`](tests/live/README.md).

## License

MIT — see [LICENSE](LICENSE).
