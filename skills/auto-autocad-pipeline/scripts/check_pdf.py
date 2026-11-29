"""Check a published sheet-set PDF: page count, bookmark order, colour count.

Usage:
    python check_pdf.py <pdf> [--expect-pages N]

Prints the bookmark of every page, then the number of drawing operands whose
RGB triple is not grey.  Exits 1 when a colour operand survives or the page
count does not match --expect-pages, otherwise 0.  The bookmark order is printed
rather than judged, because only the drawing list knows the wanted order.
"""

import argparse
import re
import sys
from pathlib import Path

import pypdf

# "r g b rg" fills and "r g b RG" strokes, as emitted by AutoPlot.
COLOUR_OP = re.compile(rb"([\d.]+) ([\d.]+) ([\d.]+) (rg|RG)")


def non_grey_ops(data: bytes) -> int:
    count = 0
    for match in COLOUR_OP.finditer(data):
        r, g, b = (float(match.group(i)) for i in (1, 2, 3))
        if not (r == g == b):
            count += 1
    return count


def walk(outline, depth=0):
    for item in outline:
        if isinstance(item, list):
            yield from walk(item, depth + 1)
        else:
            yield depth, item


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("pdf")
    parser.add_argument("--expect-pages", type=int)
    args = parser.parse_args()

    path = Path(args.pdf)
    reader = pypdf.PdfReader(str(path))
    print(f"file : {path.name}  {path.stat().st_size} bytes")
    print(f"pages: {len(reader.pages)}")

    print("\nbookmarks:")
    for depth, item in walk(reader.outline):
        try:
            page = reader.get_destination_page_number(item) + 1
        except Exception:  # noqa: BLE001 -- an outline entry without a destination
            page = "?"
        print(f"  {'  ' * depth}[{page}] {item.title}")

    total = 0
    for number, page in enumerate(reader.pages, 1):
        contents = page.get_contents()
        ops = non_grey_ops(contents.get_data() if contents else b"")
        if ops:
            print(f"  page {number}: {ops} non-grey ops")
        total += ops
    print(f"\nTOTAL NON-GREY OPS: {total}")

    failed = False
    if total:
        failed = True
    if args.expect_pages is not None and len(reader.pages) != args.expect_pages:
        print(f"PAGE COUNT MISMATCH: wanted {args.expect_pages}, got {len(reader.pages)}")
        failed = True
    print("RESULT:", "FAIL" if failed else "PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
