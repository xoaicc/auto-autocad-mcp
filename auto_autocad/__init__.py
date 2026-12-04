"""Electrical shopdrawing workflow tools for AutoCAD, as an MCP extension server.

Reuses the AutoCAD MCP Pro core (``backends``, ``engineering``, ``config``,
``security``) as a library and adds the shopdrawing feature groups the
public MCP does not carry:

* a seat health check, plus the dialog guard and COM retry that keep a long job
  running unattended;
* xref auto-repair (match an unresolved external reference by basename) and a
  plot preflight (missing plot style, device, scale, paper + the plot log's own
  warnings);
* the Drawing List built from supplied index entries, and the base design's own
  list read back from its DWG table and re-minted as the project's own codes;
* title-block sheets, one layout per entry -- the core's ISO block, or the
  project's own frame (an external reference) attached at the profile's
  coordinates;
* the shopdrawing set: a ``.dsd`` sheet list grouping layouts across drawings,
  discovered from a tree and published to one multi-page PDF through
  ``-PUBLISH``;
* a layer takeoff (count + summed length per layer) and a material takeoff
  (conduit, wire, devices with quantities computed from geometry), to CSV/XLSX;
* any table as a real AutoCAD file -- DWG/DXF -- and the bound drawing written
  out as DWG/DXF (``<prefix>_drawing_export``), for a project whose profile
  lists those formats.

Every constant above that is specific to one project (the code prefix, the
source layer, the frame file, the sheet-number pattern, the material rules...)
lives in a project profile, not in the code: put an
``auto-autocad.profile.json`` beside the drawings (or point
``AUTO_AUTOCAD_PROFILE`` at one) and the tools run with that project's values,
no code change. ``<prefix>_profile`` reports the profile in use. See
``auto_autocad.profile``.

Every tool edits or reads the drawing the core backend is currently bound to,
exactly like the core's own tools. Paths are validated by the core's
``security.validate_path`` against ``ALLOWED_PATHS``.
"""

__version__ = "0.5.0"

__all__ = ["__version__"]
