"""Headless drawing reads for the takeoff tools.

A ``.dxf`` is read by ezdxf itself: it is already the format the headless engine
works in, so sending it through the DWG converter would refuse a file that can
be read. A ``.dwg`` goes through the core's own routes (ODA File Converter, then
``accoreconsole``) and yields the same ``(document, report)`` shape, so a caller
reads either without caring which one it got.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

__all__ = ["odafc_available", "read_drawing"]


def odafc_available() -> bool:
    """Is the ODA File Converter on this machine right now? (the core's probe.)"""
    try:
        from ezdxf.addons import odafc

        return bool(odafc.is_installed())
    except Exception:  # noqa: BLE001 - an import failure is simply "not installed"
        return False


def _read(path: str):
    import ezdxf

    if Path(path).suffix.lower() == ".dxf":
        document = ezdxf.readfile(path)
        return document, {
            "route": "ezdxf",
            "seconds": 0.0,
            "dxf_version": getattr(document, "dxfversion", None),
        }

    from backends import dwg_read

    return dwg_read.read_dwg(path, odafc=odafc_available(), read=ezdxf.readfile)


async def read_drawing(path: str):
    """``(document, report)`` for `path`, read off the event loop."""
    return await asyncio.to_thread(_read, str(path))
