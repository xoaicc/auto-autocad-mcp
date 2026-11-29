# Live tests

Scripts here talk to a running AutoCAD seat (COM). They are never collected by
`pytest` (they are not named `test_*`) and should be run **only with the seat
owner's agreement**, against scratch or read-only sample drawings. Outputs are
written to `.live_out/` (or `$AUTO_AUTOCAD_LIVE_OUT`).

```powershell
python tests/live/verify_all.py                # default groups
python tests/live/verify_all.py seat drawing   # specific groups only
python tests/live/verify_all.py build          # opt-in: requires an open scratch drawing
```

`harness.py` defaults `AUTO_AUTOCAD_PROFILE` to `examples/sample.profile.json`
unless you set it explicitly.

## Optional sample drawing environment variables

Groups that require real `.dwg` files skip cleanly when their environment
variables are unset:

| Variable | Used by | Description |
|---|---|---|
| `AUTO_AUTOCAD_TEST_SET_ROOT` | `discover`, `set` | Folder containing shopdrawing `.dwg` files |
| `AUTO_AUTOCAD_TEST_LIST_DWG` | `source` | Base design drawing-list `.dwg` |
| `AUTO_AUTOCAD_TEST_SAMPLE_DWG` | `material` | Sample shopdrawing `.dwg` for material takeoff |
| `AUTO_AUTOCAD_TEST_FRAME_DWG` | `build` | Project xref title-block `.dwg` |
| `AUTO_AUTOCAD_LIVE_OUT` | all | Output directory (defaults to `.live_out/`) |

Each run writes `<out>/verify_all.json`.
