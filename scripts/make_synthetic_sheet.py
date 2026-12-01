"""Generate a SYNTHETIC product sheet PDF with a real text layer, for testing extract.py.

The manufacturer, product and all numbers are invented. No PDF library needed:
this writes a minimal PDF by hand (standard Helvetica font, ASCII text only).

Run from the repo root:
    python scripts/make_synthetic_sheet.py
Output:
    data/sample/synthetic-park-bench-nb-200.pdf

Built-in test cases (so you can check the extraction by eye):
    found       manufacturer, product_name, model_code, product_type, intended_use
    ambiguous   weight (page 1 and page 2 disagree)
    ambiguous   hardware material (two options)
    found       frame / seat slat materials, several dimensions
"""

from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "data" / "sample" / "synthetic-park-bench-nb-200.pdf"

# Each page: list of (font, size, text). "B" = bold, "R" = regular, "" = blank line.
PAGES = [
    [
        ("B", 9, "SYNTHETIC TEST DOCUMENT - FICTIONAL COMPANY AND PRODUCT - NOT FOR REAL USE"),
        ("", 0, ""),
        ("B", 18, "Northwind Site Furnishings Ltd."),
        ("R", 10, "Unit 4, 120 Example Road, Sampletown, ON  A1A 1A1  (fictional)"),
        ("", 0, ""),
        ("B", 16, "Harbourview Backed Bench"),
        ("R", 11, "Model: NB-200"),
        ("", 0, ""),
        ("B", 12, "Description"),
        ("R", 11, "A 6 ft backed park bench for outdoor public spaces such as parks,"),
        ("R", 11, "transit shelters and school grounds. Surface mount or in-ground mount."),
        ("", 0, ""),
        ("B", 12, "Materials"),
        ("R", 11, "Frame: hot-dip galvanized steel, powder coated."),
        ("R", 11, "Seat and back slats: recycled HDPE plastic lumber."),
        ("R", 11, "Hardware: stainless steel or zinc-plated steel, depending on order."),
        ("", 0, ""),
        ("B", 12, "Specifications"),
        ("R", 11, "Overall length: 72 in (1829 mm)"),
        ("R", 11, "Overall depth: 26 in (660 mm)"),
        ("R", 11, "Overall height: 33 in (838 mm)"),
        ("R", 11, "Seat height: 18 in (457 mm)"),
        ("R", 11, "Weight: 98 lbs"),
    ],
    [
        ("B", 9, "SYNTHETIC TEST DOCUMENT - FICTIONAL COMPANY AND PRODUCT - NOT FOR REAL USE"),
        ("", 0, ""),
        ("B", 14, "NB-200 Installation and Shipping"),
        ("", 0, ""),
        ("R", 11, "Mounting: four 1/2 in anchor bolts per bench (not included)."),
        ("R", 11, "Ships fully assembled on one pallet."),
        ("R", 11, "Bench weight: 112 lbs"),
        ("", 0, ""),
        ("B", 12, "Colours"),
        ("R", 11, "Frame: black, green or silver. Slats: cedar, grey or black."),
        ("", 0, ""),
        ("R", 9, "Northwind Site Furnishings Ltd. is a fictional company created for software testing."),
    ],
]


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _content_stream(lines) -> bytes:
    ops = ["BT", "72 740 Td"]
    for font, size, text in lines:
        if not text:
            ops.append("0 -10 Td")
            continue
        ops.append(f"/F{'2' if font == 'B' else '1'} {size} Tf")
        ops.append(f"0 -{size + 6} Td")
        ops.append(f"({_escape(text)}) Tj")
    ops.append("ET")
    return "\n".join(ops).encode("ascii")


def build_pdf(pages) -> bytes:
    n_pages = len(pages)
    # Object numbers: 1 catalog, 2 pages, 3 regular font, 4 bold font,
    # then for page i: page object 5+2i, content stream 6+2i.
    page_ids = [5 + 2 * i for i in range(n_pages)]
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: f"<< /Type /Pages /Count {n_pages} /Kids [{' '.join(f'{p} 0 R' for p in page_ids)}] >>".encode(),
        3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        4: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
    }
    for i, lines in enumerate(pages):
        page_id, content_id = page_ids[i], page_ids[i] + 1
        stream = _content_stream(lines)
        objects[page_id] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {content_id} 0 R >>"
        ).encode()
        objects[content_id] = f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream"

    out = bytearray(b"%PDF-1.4\n")
    offsets = {}
    for obj_id in sorted(objects):
        offsets[obj_id] = len(out)
        out += f"{obj_id} 0 obj\n".encode() + objects[obj_id] + b"\nendobj\n"

    xref_pos = len(out)
    size = max(objects) + 1
    out += f"xref\n0 {size}\n0000000000 65535 f \n".encode()
    for obj_id in range(1, size):
        out += f"{offsets[obj_id]:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {size} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode()
    return bytes(out)


if __name__ == "__main__":
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_bytes(build_pdf(PAGES))
    print(f"Wrote {OUT.relative_to(OUT.parents[2]).as_posix()}")
