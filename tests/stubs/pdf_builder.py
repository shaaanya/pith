"""Tiny PDF writer for tests: pages of absolutely positioned Helvetica text, no dependency."""
from __future__ import annotations


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def build_pdf(pages: list[list[tuple[int, int, str]]], size: int = 10) -> bytes:
    """pages: per page a list of (x, y, text) placed with the baseline at y (points, origin bottom-left).
    An empty list makes a page with no text layer."""
    n = len(pages)
    objs = ["<</Type/Catalog/Pages 2 0 R>>",
            "<</Type/Pages/Kids[" + " ".join(f"{3 + 2 * i} 0 R" for i in range(n)) + f"]/Count {n}>>"]
    for i, items in enumerate(pages):
        objs.append(f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents {4 + 2 * i} 0 R"
                    f"/Resources<</Font<</F1 {3 + 2 * n} 0 R>>>>>>")
        body = "".join(f"BT /F1 {size} Tf {x} {y} Td ({_esc(t)}) Tj ET\n" for x, y, t in items)
        objs.append(f"<</Length {len(body)}>>\nstream\n{body}endstream")
    objs.append("<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>")
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offs)
    return out + f"trailer<</Size {len(objs) + 1}/Root 1 0 R>>\nstartxref\n{xref}\n%%EOF".encode()


def lines(x: int, top: int, texts: list[str], step: int = 14) -> list[tuple[int, int, str]]:
    """One text line per entry, going down the page from `top`."""
    return [(x, top - i * step, t) for i, t in enumerate(texts)]


def table(x: int, top: int, rows: list[list[str]], col_w: int = 90, step: int = 14):
    """A grid of cells: row r, column c at x + c * col_w."""
    return [(x + c * col_w, top - r * step, cell) for r, row in enumerate(rows) for c, cell in enumerate(row)]


def with_picture(text_lines: list[str], w: int, h: int, x: int = 72, y: int = 300) -> bytes:
    """One page: `text_lines` at the top and an uncompressed RGB picture of w x h points at (x, y)."""
    pix = b"\x80\x80\x80" * 16 * 16
    body = "".join(f"BT /F1 10 Tf 72 {720 - 14 * i} Td ({_esc(t)}) Tj ET\n" for i, t in enumerate(text_lines))
    body += f"q {w} 0 0 {h} {x} {y} cm /Im0 Do Q\n"
    objs = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
            b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R/Resources<</Font<</F1 6 0 R>>"
            b"/XObject<</Im0 5 0 R>>>>>>", f"<</Length {len(body)}>>\nstream\n{body}endstream".encode(),
            b"<</Type/XObject/Subtype/Image/Width 16/Height 16/ColorSpace/DeviceRGB/BitsPerComponent 8/Length "
            + str(len(pix)).encode() + b">>\nstream\n" + pix + b"\nendstream",
            b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offs)
    return out + f"trailer<</Size {len(objs) + 1}/Root 1 0 R>>\nstartxref\n{xref}\n%%EOF".encode()
