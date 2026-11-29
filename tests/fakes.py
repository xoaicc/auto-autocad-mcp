"""A backend that answers from memory, so the tools run with no AutoCAD.

Only the calls ``auto_autocad``'s modules actually make are implemented, and every
call is recorded: a test asserts on what the module asked for, not only on what
it reported back.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from backends.capability import UnsupportedCapabilityError


class FakeDrawingInfo:
    """What ``backend.drawing_info()`` returns (the core's ``DrawingInfo`` shape)."""

    def __init__(self, *, name: str = "drawing.dwg", full_path: str = "", units: str = "mm"):
        self.name = name
        self.full_path = full_path
        self.units = units


def entity(layer: str = "0", kind: str = "LINE", length: float | None = None, **properties):
    """One ``EntityInfo``-shaped record; ``length`` lands in ``properties``."""
    props = dict(properties)
    if length is not None:
        props["length"] = length
    return SimpleNamespace(layer=layer, type=kind, properties=props, handle=f"{layer}:{kind}")


def page_setup(layout: str, size_mm=(420.0, 297.0), **fields) -> dict:
    """One ``page_setup_list()`` row, in the shape the COM backend reports."""
    row = {
        "layout": layout,
        "paper": "ISO_A3",
        "size_mm": list(size_mm),
        "orientation": "Landscape",
        "plot_style": "K8CT1.ctb",
        "scale": "1:1",
        "plot_area": "Layout",
        "device": "DWG To PDF.pc3",
        "margins_mm": [0.0, 0.0, 0.0, 0.0],
        "paper_units": "mm",
        "center": True,
    }
    row.update(fields)
    return row


class FakeBackend:
    """A scripted stand-in for the COM / ezdxf backend."""

    def __init__(
        self,
        *,
        name: str = "fake",
        entities=None,
        units: str = "mm",
        full_path: str = "",
        documents=None,
        setups=None,
        setups_by_drawing=None,
        styles=None,
        xrefs=None,
        run_lisp=None,
        save=None,
        layouts=None,
        attach=None,
        save_as=None,
        undo=None,
        export_dwg=None,
        export_dxf=None,
    ):
        self.name = name
        self.entities = list(entities or [])
        self.info = FakeDrawingInfo(full_path=full_path, units=units)
        self.documents = list(documents or [])
        self.setups = list(setups or [])
        self.setups_by_drawing = dict(setups_by_drawing or {})
        self.styles = list(styles or [])
        self.xrefs = list(xrefs or [])
        self.run_lisp = run_lisp
        self.save = save
        self.layouts = list(layouts or ["Model"])
        #: Optional hooks: ``attach(path, at, scale)`` / ``save_as(path, fmt)``.
        self.attach = attach
        self.save_as = save_as
        self.undo = undo
        #: Optional hooks for the CAD export: ``export_dwg(path, version)`` /
        #: ``export_dxf(path)``. Unset, a DWG export refuses (headless has no
        #: writer) and a DXF export writes a placeholder file, as the core does.
        self.export_dwg = export_dwg
        self.export_dxf = export_dxf

        # What the module asked for (assertions read these).
        self.calls: list[tuple] = []
        self.opened: list[str] = []
        self.activated: list[str] = []
        self.setvars: list[tuple] = []
        self.manage: list[tuple] = []
        self.created: list[str] = []
        self.current_layouts: list[str] = []
        self.deleted: list[str] = []
        self.attached: list[tuple] = []
        self.blockrefs: list[tuple] = []
        self.texts: list[tuple] = []
        self.undos: list[int] = []
        self.new: list[str | None] = []
        self.tables: list[dict] = []

        #: The drawing ``page_setup_list()`` answers for.
        self.current = ""

    def _call(self, name, *args, **kwargs):
        self.calls.append((name, args, kwargs))

    def called(self, name: str) -> list[tuple]:
        """Every recorded call of `name`."""
        return [call for call in self.calls if call[0] == name]

    # -- drawing / entities ------------------------------------------------
    async def drawing_info(self):
        self._call("drawing_info")
        return self.info

    async def entity_list(self, limit: int = 1000, offset: int = 0, **kwargs):
        self._call("entity_list", limit, offset)
        return self.entities[offset : offset + limit]

    async def drawing_save(self):
        self._call("drawing_save")
        return self.save if self.save is not None else {"ok": True}

    async def drawing_undo(self):
        self._call("drawing_undo")
        self.undos.append(len(self.undos) + 1)
        if callable(self.undo):
            return self.undo()
        return {"ok": True}

    # -- documents ---------------------------------------------------------
    async def document_list(self):
        self._call("document_list")
        return self.documents

    async def document_activate(self, path: str):
        self._call("document_activate", path)
        self.activated.append(str(path))
        self.current = str(path).lower()
        self.info.full_path = str(path)  # the bound drawing follows the switch
        return {"ok": True}

    async def drawing_open(self, path: str, **kwargs):
        self._call("drawing_open", path)
        self.opened.append(str(path))
        self.current = str(path).lower()
        return {"ok": True}

    async def drawing_new(self, template: str | None = None):
        self._call("drawing_new", template)
        self.new.append(template)
        self.info = FakeDrawingInfo(name="Drawing1.dwg", full_path="", units=self.info.units)
        return {"ok": True, "name": self.info.name, "units": self.info.units, "backend": self.name}

    # -- layouts / plot ----------------------------------------------------
    async def page_setup_list(self):
        self._call("page_setup_list")
        if self.setups_by_drawing:
            return list(self.setups_by_drawing.get(self.current, []))
        return list(self.setups)

    async def plot_style_list(self):
        self._call("plot_style_list")
        return list(self.styles)

    async def layout_list(self):
        self._call("layout_list")
        return {"ok": True, "layouts": list(self.layouts), "current": "Model"}

    async def layout_create(self, name: str):
        self._call("layout_create", name)
        if str(name) in self.layouts:
            return {"ok": False, "error": f"Layout already exists: {name}"}
        self.layouts.append(str(name))
        self.created.append(str(name))
        return {"ok": True, "layout": str(name)}

    async def layout_set_current(self, name: str):
        self._call("layout_set_current", name)
        if str(name) not in self.layouts:
            return {"ok": False, "error": f"Layout not found: {name}"}
        self.current_layouts.append(str(name))
        return {"ok": True, "layout": str(name)}

    # -- entities (frame + values) -----------------------------------------
    async def xref_attach(self, path, at, scale: float = 1.0, rotation: float = 0.0, kind="attach"):
        self._call("xref_attach", path, at, scale, rotation, kind)
        if callable(self.attach):
            return self.attach(path, at, scale)
        name = Path(str(path)).stem.upper()
        self.attached.append((name, str(path)))
        return {
            "ok": True, "name": name, "path": str(path), "kind": kind,
            "handle": f"xref:{name}", "at": [float(at[0]), float(at[1])],
            "scale": float(scale), "rotation": float(rotation), "backend": self.name,
        }

    async def entity_delete(self, handle):
        self._call("entity_delete", handle)
        self.deleted.append(str(handle))
        return {"ok": True, "deleted_handle": handle}

    async def entity_create_block_ref(
        self, name, x, y, scale_x: float = 1.0, scale_y: float = 1.0,
        rotation: float = 0.0, layer=None,
    ):
        self._call("entity_create_block_ref", name, x, y, scale_x, scale_y, rotation, layer)
        self.blockrefs.append((str(name), float(x), float(y), float(scale_x), float(scale_y), layer))
        return SimpleNamespace(
            handle=f"ref:{name}:{len(self.blockrefs)}", type="INSERT", layer=layer
        )

    async def entity_create_text(
        self, text, x, y, height: float = 2.5, rotation: float = 0.0,
        layer=None, color=None, xdata=None,
    ):
        self._call("entity_create_text", text, x, y, height, rotation, layer)
        self.texts.append((str(text), float(x), float(y), float(height), layer))
        return SimpleNamespace(handle=f"text:{len(self.texts)}", type="TEXT", layer=layer)

    async def drawing_save_as(self, path: str, fmt: str = "dxf"):
        self._call("drawing_save_as", path, fmt)
        if callable(self.save_as):
            return self.save_as(path, fmt)
        return {"ok": True, "path": str(path), "format": fmt}

    async def drawing_export_dwg(self, path, version: str = "R2018"):
        self._call("drawing_export_dwg", path, version)
        if callable(self.export_dwg):
            return self.export_dwg(path, version)
        raise UnsupportedCapabilityError(
            "dwg_write",
            "drawing_export_dwg: the fake backend writes DWG only through the ODA File "
            "Converter, which is not installed here.",
        )

    async def drawing_export_dxf(self, path: str):
        self._call("drawing_export_dxf", path)
        if callable(self.export_dxf):
            return self.export_dxf(path)
        return self._placeholder(path, "dxf")

    def _placeholder(self, path: str, fmt: str) -> dict:
        """Stand in for a writer: leave a small file and report it, as the core does."""
        target = Path(str(path))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"0\nEOF\n")
        return {
            "ok": True,
            "path": str(target),
            "format": fmt,
            "bytes": target.stat().st_size,
            "repointed": False,
        }

    async def entity_create_table(
        self, x, y, rows, headers=None, column_widths=None, row_height: float = 7.0,
        text_height: float = 2.5, title=None, layer: str = "TEXT", xdata=None,
    ):
        self._call(
            "entity_create_table", x, y, rows, headers, column_widths, row_height,
            text_height, title, layer,
        )
        self.tables.append(
            {
                "x": float(x),
                "y": float(y),
                "rows": len(rows),
                "headers": list(headers or []),
                "column_widths": column_widths,
                "row_height": float(row_height),
                "text_height": float(text_height),
                "title": title,
                "layer": layer,
            }
        )
        return SimpleNamespace(handle=f"table:{len(self.tables)}", type="TABLE", layer=layer)

    # -- xrefs -------------------------------------------------------------
    async def xref_manage(self, name: str, action: str, **kwargs):
        self._call("xref_manage", name, action, kwargs)
        self.manage.append((name, action, kwargs))
        if action == "list":
            return {"ok": True, "xrefs": list(self.xrefs)}
        return {"ok": True}

    # -- system ------------------------------------------------------------
    async def system_get_variable(self, name: str):
        self._call("system_get_variable", name)
        return 1

    async def system_set_variable(self, name: str, value):
        self._call("system_set_variable", name, value)
        self.setvars.append((name, value))
        return {"ok": True}

    async def system_run_lisp(self, expression: str):
        self._call("system_run_lisp", expression)
        if callable(self.run_lisp):
            return self.run_lisp(expression)
        return {"ok": True}
