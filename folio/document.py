"""PDF document model.

Wraps a PyMuPDF document, owns the undo/redo stack and exposes small cached
helpers (word boxes, annotation list, links) for the view.

Coordinate convention: everything stored in annotation specs and returned by the
text helpers is in PyMuPDF's *unrotated* page space.  The view converts between
that and what's on screen using `rotation_matrix()`.
"""
from __future__ import annotations

import datetime as _dt
import itertools
import json
import os
import re
import shutil
import tempfile
import threading
import uuid

import pymupdf
from gi.repository import GObject

_tokens = itertools.count(1)


def new_token() -> int:
    return next(_tokens)


AUTHOR = ""   # the name stamped on new annotations (set by the app from the settings)


def pdf_date(dt=None):
    dt = dt or _dt.datetime.now().astimezone()
    off = dt.utcoffset() or _dt.timedelta(0)
    mins = int(off.total_seconds() // 60)
    sign = "+" if mins >= 0 else "-"
    mins = abs(mins)
    return dt.strftime("D:%Y%m%d%H%M%S") + f"{sign}{mins // 60:02d}'{mins % 60:02d}'"


def parse_pdf_date(s):
    m = re.match(r"D:(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?", s or "")
    if not m:
        return None
    parts = [int(g) if g else d for g, d in zip(m.groups(), (0, 1, 1, 0, 0, 0))]
    try:
        return _dt.datetime(*parts)
    except ValueError:
        return None


def _stamp(doc, a, spec):
    """Write author + creation/modification date into a freshly made annotation."""
    author = spec.get("author") or AUTHOR
    if author:
        doc.xref_set_key(a.xref, "T", pymupdf.get_pdf_str(author))
    created = spec.get("created") or pdf_date()
    doc.xref_set_key(a.xref, "CreationDate", pymupdf.get_pdf_str(created))
    doc.xref_set_key(a.xref, "M", pymupdf.get_pdf_str(spec.get("modified") or created))


class PasswordRequired(Exception):
    pass


ANNOT_KINDS = {
    pymupdf.PDF_ANNOT_TEXT: "note",
    pymupdf.PDF_ANNOT_FREE_TEXT: "freetext",
    pymupdf.PDF_ANNOT_SQUARE: "rect",
    pymupdf.PDF_ANNOT_CIRCLE: "ellipse",
    pymupdf.PDF_ANNOT_HIGHLIGHT: "highlight",
    pymupdf.PDF_ANNOT_UNDERLINE: "underline",
    pymupdf.PDF_ANNOT_STRIKE_OUT: "strike",
    pymupdf.PDF_ANNOT_INK: "ink",
    pymupdf.PDF_ANNOT_SQUIGGLY: "squiggly",
    pymupdf.PDF_ANNOT_LINE: "line",
}
MARKUP = ("highlight", "underline", "strike", "squiggly")
MOVABLE = ("note", "freetext", "rect", "ellipse", "ink", "line", "arrow", "table", "image")
TABLE_PREFIX = "folio-table:"
IMAGE_PREFIX = "folio-image:"


def _kind_of(a):
    kind = ANNOT_KINDS.get(a.type[0])
    if kind == "rect" and (a.info.get("subject") or "").startswith(TABLE_PREFIX):
        return "table"
    if kind == "rect" and (a.info.get("subject") or "").startswith(IMAGE_PREFIX):
        return "image"
    return kind


# --------------------------------------------------------------------------
# annotation <-> spec
# --------------------------------------------------------------------------
def _note_appearance(doc, a, color):
    """Give a note the familiar yellow speech-bubble look (bubble + text lines)."""
    r, g, b = (float(c) for c in color)
    dr, dg, db = r * 0.55, g * 0.5, b * 0.45
    stream = (
        f"q {r:.3f} {g:.3f} {b:.3f} rg {dr:.3f} {dg:.3f} {db:.3f} RG 0.9 w 1 j\n"
        "3 18.5 m 17 18.5 l 19 16.5 l 19 8.5 l 17 6.5 l 9.5 6.5 l 5 1.8 l 5 6.5 l 3 6.5 l 1 8.5 l 1 16.5 l 3 18.5 h B\n"
        f"{dr:.3f} {dg:.3f} {db:.3f} RG 1.1 w 1 J\n"
        "5 14.5 m 15 14.5 l S 5 12 m 15 12 l S 5 9.5 m 11.5 9.5 l S Q"
    ).encode()
    xref = doc.get_new_xref()
    doc.update_object(xref, "<< /Type /XObject /Subtype /Form /BBox [0 0 20 20] /Resources << >> >>")
    doc.update_stream(xref, stream)
    doc.xref_set_key(a.xref, "AP", f"<</N {xref} 0 R>>")


def _form_xobject(doc, bbox, stream, opacity=1.0, xobjects=None):
    """Make a small appearance stream (with optional transparency) and return its xref."""
    xref = doc.get_new_xref()
    gs = f"<< /G0 << /Type /ExtGState /CA {opacity:.3f} /ca {opacity:.3f} >> >>"
    xo = ""
    if xobjects:
        xo = " /XObject << " + " ".join(f"/{k} {v} 0 R" for k, v in xobjects.items()) + " >>"
    doc.update_object(xref, f"<< /Type /XObject /Subtype /Form /BBox [{' '.join(f'{v:.3f}' for v in bbox)}] "
                            f"/Resources << /ExtGState {gs}{xo} >> >>")
    doc.update_stream(xref, stream.encode())
    return xref


def _markup_appearance(doc, page, a, kind, spec):
    """Underline / strikethrough / squiggly drawn with the chosen colour, opacity and line width."""
    r, g, b = (float(c) for c in spec.get("color", (1, 0, 0)))
    op = float(spec.get("opacity", 1.0))
    w = float(spec.get("width", 1.0))
    inv = ~page.transformation_matrix
    out, pts_all = [], []
    for q in spec["quads"]:
        x0, y0, x1, y1 = q
        h = max(y1 - y0, 1.0)
        if kind == "underline":
            y = y1 - 0.10 * h
            pts = [(x0, y), (x1, y)]
        elif kind == "strike":
            y = (y0 + y1) / 2 + 0.05 * h
            pts = [(x0, y), (x1, y)]
        else:  # squiggly
            base, amp, step = y1 - 0.07 * h, max(0.8, 0.075 * h), max(2.0, 0.22 * h)
            pts, x, up = [], x0, False
            while x < x1:
                pts.append((x, base - amp if up else base + amp * 0.2))
                x += step
                up = not up
            pts.append((x1, base))
        pts = [pymupdf.Point(px, py) * inv for px, py in pts]
        pts_all += pts
        out.append(f"{pts[0].x:.3f} {pts[0].y:.3f} m " + " ".join(f"{p.x:.3f} {p.y:.3f} l" for p in pts[1:]) + " S")
    pad = w + 2.0
    bbox = [min(p.x for p in pts_all) - pad, min(p.y for p in pts_all) - pad,
            max(p.x for p in pts_all) + pad, max(p.y for p in pts_all) + pad]
    stream = f"/G0 gs {r:.3f} {g:.3f} {b:.3f} RG {w:.3f} w 1 J 1 j\n" + "\n".join(out)
    xref = _form_xobject(doc, bbox, stream, op)
    doc.xref_set_key(a.xref, "AP", f"<</N {xref} 0 R>>")
    doc.xref_set_key(a.xref, "Rect", "[" + " ".join(f"{v:.3f}" for v in bbox) + "]")
    doc.xref_set_key(a.xref, "CA", f"{op:.3f}")
    doc.xref_set_key(a.xref, "FolioW", f"{w:.3f}")


def _mix(c, t):
    return tuple(c[i] * (1 - t) + t for i in range(3))


def _is_rtl(text):
    return any("\u0590" <= ch <= "\u08ff" for ch in text)


def table_cells(spec):
    """rows x cols grid of strings, padded / trimmed to the table size."""
    rows, cols = int(spec["rows"]), int(spec["cols"])
    src = spec.get("cells") or []
    return [[str((src[r][c] if r < len(src) and c < len(src[r]) else "") or "") for c in range(cols)]
            for r in range(rows)]


def table_aligns(spec):
    """rows x cols grid of '' (default) or 'h|v' with h in l/c/r/j and v in t/m/b."""
    rows, cols = int(spec["rows"]), int(spec["cols"])
    src = spec.get("aligns") or []
    return [[str((src[r][c] if r < len(src) and c < len(src[r]) else "") or "") for c in range(cols)]
            for r in range(rows)]


def table_set_align(spec, targets, h=None, v=None):
    """New aligns grid with horizontal and/or vertical alignment changed for the given (row, col) cells."""
    grid = table_aligns(spec)
    for r, c in targets:
        cur = (grid[r][c] or "l|m").split("|")
        grid[r][c] = f"{h or cur[0]}|{v or cur[1]}"
    return grid


def table_targets(spec, scope, r, c):
    rows, cols = int(spec["rows"]), int(spec["cols"])
    if scope == "row":
        return [(r, k) for k in range(cols)]
    if scope == "col":
        return [(k, c) for k in range(rows)]
    if scope == "table":
        return [(a, b) for a in range(rows) for b in range(cols)]
    return [(r, c)]


def table_edit_structure(spec, what, r, c):
    """Insert / delete a row or column. Row and column sizes stay the same, the table grows or shrinks."""
    rows, cols = int(spec["rows"]), int(spec["cols"])
    x0, y0, x1, y1 = spec["rect"]
    heights = table_heights(spec)
    rh, cw = heights[r], (x1 - x0) / cols
    cells, aligns = table_cells(spec), table_aligns(spec)
    if what in ("row_above", "row_below"):
        at = r if what == "row_above" else r + 1
        cells.insert(at, [""] * cols)
        aligns.insert(at, [""] * cols)
        heights.insert(at, rh)
        rows, y1 = rows + 1, y1 + rh
    elif what in ("col_left", "col_right"):
        at = c if what == "col_left" else c + 1
        for row in cells:
            row.insert(at, "")
        for row in aligns:
            row.insert(at, "")
        cols, x1 = cols + 1, x1 + cw
    elif what == "del_row" and rows > 1:
        del cells[r]
        del aligns[r]
        del heights[r]
        rows, y1 = rows - 1, y1 - rh
    elif what == "del_col" and cols > 1:
        for row in cells:
            del row[c]
        for row in aligns:
            del row[c]
        cols, x1 = cols - 1, x1 - cw
    else:
        return None
    return dict(spec, rows=rows, cols=cols, rect=(x0, y0, x1, y1), cells=cells, aligns=aligns, heights=heights)


def table_heights(spec):
    """Height of every row in points (equal rows unless the table has its own heights)."""
    rows = int(spec["rows"])
    x0, y0, x1, y1 = spec["rect"]
    H = y1 - y0
    h = spec.get("heights") or []
    if len(h) != rows or sum(h) <= 0:
        return [H / rows] * rows
    k = H / sum(h)
    return [v * k for v in h]


def table_row_tops(spec):
    tops = [0.0]
    for h in table_heights(spec):
        tops.append(tops[-1] + h)
    return tops


def table_autogrow(spec):
    """Grow only the rows whose text does not fit; the table gets taller by that much."""
    cells = table_cells(spec)
    cols = len(cells[0])
    x0, y0, x1, y1 = spec["rect"]
    fs = float(spec.get("fontsize", 11.0))
    avail = max(10.0, (x1 - x0) / cols - 8)
    heights = table_heights(spec)
    new = []
    for r, row in enumerate(cells):
        need = 0.0
        for t in row:
            if t:
                lines = sum(max(1, int(pymupdf.get_text_length(p, fontsize=fs) / avail) + 1) if p else 1
                            for p in t.split("\n"))
                need = max(need, lines * fs * 1.35 + 4)
        new.append(max(heights[r], need))
    if all(abs(a - b) < 0.01 for a, b in zip(new, heights)):
        return spec
    return dict(spec, heights=new, rect=(x0, y0, x1, y0 + sum(new)))


def _cell_text_xobjects(doc, spec, W, H):
    """Appearance streams for the text of every cell (MuPDF shapes and falls back to fonts for any script)."""
    cells = table_cells(spec)
    rows, cols = len(cells), len(cells[0])
    if not any(t for row in cells for t in row):
        return {}
    fs = float(spec.get("fontsize", 11.0))
    color = tuple(spec.get("color", (0.31, 0.51, 0.74)))
    lum = 0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2]
    head_col = (1, 1, 1) if lum < 0.62 else (0.1, 0.1, 0.1)
    cw = W / cols
    tops, heights = table_row_tops(spec), table_heights(spec)
    aligns = table_aligns(spec)
    tmp = pymupdf.open()
    tp = tmp.new_page(width=W, height=H)
    made = 0
    for r in range(rows):
        for c in range(cols):
            t = cells[r][c]
            if not t:
                continue
            avail = max(10.0, cw - 8)
            lines = sum(max(1, int(pymupdf.get_text_length(para, fontsize=fs) / avail) + 1) if para else 1
                        for para in t.split("\n"))
            need = fs * 1.35 * lines
            ha, va = (aligns[r][c] or "").split("|") if aligns[r][c] else ("", "m")
            rh, r0 = heights[r], tops[r]
            if va == "t":
                top = r0 + 2.0
            elif va == "b":
                top = r0 + rh - need - 2.0
            else:
                top = r0 + max(1.0, (rh - need) / 2)
            top = max(r0 + 1.0, top)
            rect = pymupdf.Rect(c * cw + 4, top, (c + 1) * cw - 4, min(r0 + rh - 1, top + max(need, fs * 1.6)) + 2)
            code = {"l": 0, "c": 1, "r": 2, "j": 3}.get(ha, 2 if _is_rtl(t) else 0)
            try:
                tp.add_freetext_annot(rect, t, fontsize=fs, text_color=head_col if r == 0 else (0.1, 0.1, 0.12),
                                      align=code)
                made += 1
            except Exception:
                pass
    if not made:
        return {}
    first = doc.page_count
    doc.insert_pdf(tmp)                       # borrow the finished appearance streams ...
    out = {}
    try:
        pg = doc.load_page(first)
        for k, an in enumerate(pg.annots()):
            ap = doc.xref_get_key(an.xref, "AP")
            if ap[0] == "dict" and "/N" in ap[1]:
                apx = int(ap[1].split("/N")[1].split()[0])
                out[f"C{k}"] = apx
                # the box is cut tight around the text; give accents and descenders room
                bb = [float(v) for v in doc.xref_get_key(apx, "BBox")[1].strip("[] ").split()]
                bb[1] -= 0.30 * fs
                bb[3] += 0.45 * fs
                doc.xref_set_key(apx, "BBox", "[" + " ".join(f"{v:.3f}" for v in bb) + "]")
                body = doc.xref_stream(apx)
                if body and b"W\nn\n" in body:       # MuPDF also clips the text to the box in the stream itself
                    doc.update_stream(apx, body.replace(b"W\nn\n", b"n\n", 1))
    finally:
        pass
    for pno in range(doc.page_count - 1, first - 1, -1):     # ... then drop the helper page again
        doc.delete_page(pno)
    return out


def _table_appearance(doc, a, spec):
    raw = doc.xref_get_key(a.xref, "Rect")[1]
    x0, y0, x1, y1 = [float(v) for v in raw.strip("[] ").split()]
    W, H = x1 - x0, y1 - y0
    rows, cols = int(spec["rows"]), int(spec["cols"])
    color = tuple(spec.get("color", (0.31, 0.51, 0.74)))
    w = float(spec.get("width", 1.4))
    op = float(spec.get("opacity", 1.0))
    cw = W / cols
    tops, heights = table_row_tops(dict(spec, rect=(x0, y0, x1, y1))), table_heights(dict(spec, rect=(x0, y0, x1, y1)))
    parts = ["/G0 gs"]
    for r in range(rows):
        if r == 0:
            c = color
        else:
            c = _mix(color, 0.78 if r % 2 else 0.9)
        parts.append(f"{c[0]:.3f} {c[1]:.3f} {c[2]:.3f} rg 0 {H - tops[r + 1]:.3f} {W:.3f} {heights[r]:.3f} re f")
    parts.append(f"1 1 1 RG {w:.3f} w")
    for k in range(1, cols):
        parts.append(f"{k * cw:.3f} 0 m {k * cw:.3f} {H:.3f} l S")
    for r in range(1, rows):
        parts.append(f"0 {H - tops[r]:.3f} m {W:.3f} {H - tops[r]:.3f} l S")
    xobjs = _cell_text_xobjects(doc, spec, W, H)
    for k in xobjs:
        parts.append(f"/{k} Do")
    xref = _form_xobject(doc, [0, 0, W, H], "\n".join(parts), op, xobjs)
    doc.xref_set_key(a.xref, "AP", f"<</N {xref} 0 R>>")
    doc.xref_set_key(a.xref, "CA", f"{op:.3f}")
    doc.xref_set_key(a.xref, "FolioW", f"{w:.3f}")
    doc.xref_set_key(a.xref, "Subj", pymupdf.get_pdf_str(f"{TABLE_PREFIX}{rows},{cols}"))
    cells = table_cells(spec)
    if any(t for row in cells for t in row):
        doc.xref_set_key(a.xref, "FolioCells", pymupdf.get_pdf_str(json.dumps(cells, ensure_ascii=False)))
        doc.xref_set_key(a.xref, "FolioFS", f"{float(spec.get('fontsize', 11.0)):.2f}")
    if spec.get("heights"):
        doc.xref_set_key(a.xref, "FolioRows", pymupdf.get_pdf_str(json.dumps([round(v, 3) for v in table_heights(dict(spec, rect=(x0, y0, x1, y1)))])))
    al = table_aligns(spec)
    if any(x for row in al for x in row):
        doc.xref_set_key(a.xref, "FolioAlign", pymupdf.get_pdf_str(json.dumps(al)))


def _image_appearance(doc, a, spec):
    """Stamp annotation whose appearance is the given image, stretched to the rect.

    The image is embedded via a throwaway page (the same borrow-an-XObject trick
    the table code uses); the XObject survives deleting that page because the
    stamp's appearance stream references it.
    """
    img = spec.get("image")
    if not img:
        raise RuntimeError("image annotation without image data")
    raw = doc.xref_get_key(a.xref, "Rect")[1]
    x0, y0, x1, y1 = [float(v) for v in raw.strip("[] ").split()]
    W, H = max(x1 - x0, 1.0), max(y1 - y0, 1.0)
    op = float(spec.get("opacity", 1.0))
    scratch = doc.new_page(width=W, height=H)
    img_xref = scratch.insert_image(scratch.rect, stream=bytes(img), keep_proportion=False)
    doc.delete_page(doc.page_count - 1)
    stream = f"/G0 gs q {W:.3f} 0 0 {H:.3f} 0 0 cm /Im0 Do Q"
    xref = _form_xobject(doc, [0, 0, W, H], stream, op, {"Im0": img_xref})
    doc.xref_set_key(a.xref, "AP", f"<</N {xref} 0 R>>")
    doc.xref_set_key(a.xref, "CA", f"{op:.3f}")
    doc.xref_set_key(a.xref, "Subj", pymupdf.get_pdf_str(IMAGE_PREFIX))


def _image_from_annot(doc, a):
    """Recover the PNG bytes embedded in an image (stamp) annotation, or None."""
    try:
        ap = doc.xref_get_key(a.xref, "AP")
        if ap[0] != "dict" or "/N" not in ap[1]:
            return None
        form = int(re.search(r"/N\s+(\d+)\s+0\s+R", ap[1]).group(1))
        res = doc.xref_get_key(form, "Resources")[1]
        m = re.search(r"/XObject\s*<<[^>]*?/\w+\s+(\d+)\s+0\s+R", res, re.S)
        if not m:
            return None
        pix = pymupdf.Pixmap(doc, int(m.group(1)))
        if pix.n > 3 and not pix.alpha:
            pix = pymupdf.Pixmap(pix, 1)
        return pix.tobytes("png")
    except Exception:
        return None


def _opacity(a, spec):
    op = spec.get("opacity")
    if op is not None and float(op) < 0.999:
        a.set_opacity(float(op))


def create_annot(doc, page, spec, uid):
    kind = spec["type"]
    color = tuple(spec.get("color", (1, 0.9, 0)))
    a = None
    if kind in MARKUP:
        quads = [pymupdf.Rect(q).quad for q in spec["quads"]]
        fn = {
            "highlight": page.add_highlight_annot,
            "underline": page.add_underline_annot,
            "strike": page.add_strikeout_annot,
            "squiggly": page.add_squiggly_annot,
        }[kind]
        a = fn(quads=quads)
        a.set_colors(stroke=color)
        a.set_opacity(spec.get("opacity", 1.0))
        a.update()
        if kind != "highlight":
            _markup_appearance(doc, page, a, kind, dict(spec, color=color))
    elif kind == "table":
        a = page.add_rect_annot(pymupdf.Rect(spec["rect"]))
        a.set_colors(stroke=color)
        _table_appearance(doc, a, dict(spec, color=color))
    elif kind == "freetext":
        a = page.add_freetext_annot(
            pymupdf.Rect(spec["rect"]),
            spec["text"],
            fontsize=spec.get("fontsize", 12),
            text_color=color,
            fill_color=spec.get("fill") or None,
            opacity=float(spec.get("opacity", 1.0)),
        )
    elif kind == "note":
        a = page.add_text_annot(pymupdf.Point(spec["point"]), spec.get("text", ""), icon=spec.get("icon") or "Comment")
        a.set_colors(stroke=color)
        _note_appearance(doc, a, color)
    elif kind == "ink":
        a = page.add_ink_annot([list(map(tuple, s)) for s in spec["strokes"]])
        a.set_border(width=spec.get("width", 2.0))
        a.set_colors(stroke=color)
        _opacity(a, spec)
        a.update()
    elif kind in ("line", "arrow"):
        a = page.add_line_annot(tuple(spec["p0"]), tuple(spec["p1"]))
        a.set_border(width=spec.get("width", 2.0))
        a.set_colors(stroke=color)
        end = pymupdf.PDF_ANNOT_LE_OPEN_ARROW if kind == "arrow" else pymupdf.PDF_ANNOT_LE_NONE
        a.set_line_ends(pymupdf.PDF_ANNOT_LE_NONE, end)
        _opacity(a, spec)
        a.update()
    elif kind in ("rect", "ellipse"):
        fn = page.add_rect_annot if kind == "rect" else page.add_circle_annot
        a = fn(pymupdf.Rect(spec["rect"]))
        a.set_border(width=spec.get("width", 1.5))
        a.set_colors(stroke=color, fill=spec.get("fill") or None)
        _opacity(a, spec)
        a.update()
    elif kind == "image":
        a = page.add_rect_annot(pymupdf.Rect(spec["rect"]))
        _image_appearance(doc, a, spec)
    if a is None:
        raise RuntimeError("could not create annotation")
    doc.xref_set_key(a.xref, "NM", pymupdf.get_pdf_str(uid))
    _stamp(doc, a, spec)
    if spec.get("reply_to"):
        parent = _find_annot(page, spec["reply_to"])
        if parent is not None:
            doc.xref_set_key(a.xref, "IRT", f"{parent.xref} 0 R")
            doc.xref_set_key(a.xref, "RT", "/R")
            doc.xref_set_key(a.xref, "F", "2")      # hidden: it lives in the thread, not on the page
    return a


def _inner_rect(a):
    """MuPDF inflates square/circle annotations by 1pt on every side; undo that so edits don't make them creep."""
    r = a.rect
    return (r.x0 + 1, r.y0 + 1, r.x1 - 1, r.y1 - 1)


def _folio_w(doc, a, default):
    v = doc.xref_get_key(a.xref, "FolioW")
    try:
        return float(v[1]) if v[0] != "null" else default
    except ValueError:
        return default


def spec_from_annot(doc, a):
    kind = _kind_of(a)
    if kind is None:
        return None
    colors = a.colors or {}
    stroke = colors.get("stroke") or (1.0, 0.9, 0.0)
    spec = {"type": kind, "color": tuple(stroke)}
    info = a.info
    if info.get("title"):
        spec["author"] = info["title"]
    if info.get("creationDate"):
        spec["created"] = info["creationDate"]
    if info.get("modDate"):
        spec["modified"] = info["modDate"]
    op = a.opacity
    if op is not None and op >= 0:
        spec["opacity"] = op
    if kind in MARKUP:
        v = a.vertices or []
        quads = []
        for k in range(0, len(v) - 3, 4):
            pts = v[k:k + 4]
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            quads.append((min(xs), min(ys), max(xs), max(ys)))
        spec["quads"] = quads
        spec.setdefault("opacity", 1.0)
        if kind != "highlight":
            spec["width"] = _folio_w(doc, a, 1.0)
    elif kind == "table":
        rows, cols = (int(x) for x in a.info["subject"][len(TABLE_PREFIX):].split(","))
        spec["rows"], spec["cols"] = rows, cols
        spec["rect"] = _inner_rect(a)
        spec["width"] = _folio_w(doc, a, 1.4)
        raw = doc.xref_get_key(a.xref, "FolioCells")
        try:
            spec["cells"] = json.loads(raw[1]) if raw[0] != "null" else []
        except ValueError:
            spec["cells"] = []
        fs = doc.xref_get_key(a.xref, "FolioFS")
        spec["fontsize"] = float(fs[1]) if fs[0] != "null" else 11.0
        raw = doc.xref_get_key(a.xref, "FolioAlign")
        try:
            spec["aligns"] = json.loads(raw[1]) if raw[0] != "null" else []
        except ValueError:
            spec["aligns"] = []
        raw = doc.xref_get_key(a.xref, "FolioRows")
        try:
            spec["heights"] = json.loads(raw[1]) if raw[0] != "null" else []
        except ValueError:
            spec["heights"] = []
    elif kind == "freetext":
        da = doc.xref_get_key(a.xref, "DA")[1] or ""
        m = re.search(r"([\d.]+)\s+Tf", da)
        spec["fontsize"] = float(m.group(1)) if m else 12.0
        m = re.search(r"([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+rg", da)
        if m:
            spec["color"] = tuple(float(x) for x in m.groups())
        else:
            m = re.search(r"([\d.]+)\s+g\b", da)
            g = float(m.group(1)) if m else 0.0
            spec["color"] = (g, g, g)
        spec["fill"] = colors.get("fill") or None
        spec["rect"] = tuple(a.rect)
        spec["text"] = a.info.get("content", "")
    elif kind == "note":
        spec["point"] = (a.rect.x0, a.rect.y0)
        spec["text"] = a.info.get("content", "")
        spec["icon"] = a.info.get("name") or "Comment"
    elif kind == "ink":
        spec["strokes"] = [[(p[0], p[1]) for p in s] for s in (a.vertices or [])]
        spec["width"] = (a.border or {}).get("width", 2.0) or 2.0
    elif kind == "line":
        v = a.vertices or []
        if len(v) >= 2:
            spec["p0"], spec["p1"] = tuple(v[0]), tuple(v[1])
        else:
            spec["p0"], spec["p1"] = (a.rect.x0, a.rect.y0), (a.rect.x1, a.rect.y1)
        ends = a.line_ends or (0, 0)
        spec["type"] = "arrow" if ends[1] != pymupdf.PDF_ANNOT_LE_NONE else "line"
        spec["width"] = (a.border or {}).get("width", 2.0) or 2.0
    elif kind in ("rect", "ellipse"):
        spec["rect"] = _inner_rect(a)
        spec["width"] = (a.border or {}).get("width", 1.5) or 1.5
        spec["fill"] = colors.get("fill") or None
    elif kind == "image":
        spec["rect"] = _inner_rect(a)
        spec["image"] = _image_from_annot(doc, a)
        spec.setdefault("opacity", 1.0)
    return spec


def shifted_spec(spec, dx, dy):
    s = dict(spec)
    k = s["type"]
    if k in ("rect", "ellipse", "freetext", "table", "image"):
        x0, y0, x1, y1 = s["rect"]
        s["rect"] = (x0 + dx, y0 + dy, x1 + dx, y1 + dy)
    elif k == "note":
        s["point"] = (s["point"][0] + dx, s["point"][1] + dy)
    elif k in ("line", "arrow"):
        s["p0"] = (s["p0"][0] + dx, s["p0"][1] + dy)
        s["p1"] = (s["p1"][0] + dx, s["p1"][1] + dy)
    elif k == "ink":
        s["strokes"] = [[(x + dx, y + dy) for x, y in st] for st in s["strokes"]]
    return s


def _find_annot(page, uid):
    for a in page.annots():
        if a.info.get("id") == uid:
            return a
    return None


# --------------------------------------------------------------------------
# commands (each returns (structure_changed, [changed page indexes]))
# --------------------------------------------------------------------------
class RotatePages:
    label = "Rotate pages"

    def __init__(self, pages, delta):
        self.pages = sorted(set(pages))
        self.delta = delta

    def _apply(self, d, delta):
        for i in self.pages:
            p = d.doc.load_page(i)
            p.set_rotation((p.rotation + delta) % 360)
            d.refresh_page(i)
        return True, list(self.pages)

    def do(self, d):
        return self._apply(d, self.delta)

    def undo(self, d):
        return self._apply(d, -self.delta)


class DeletePages:
    label = "Delete pages"

    def __init__(self, pages):
        self.pages = sorted(set(pages))
        self.saved = []

    def do(self, d):
        if len(self.pages) >= d.doc.page_count:
            raise ValueError("A document needs at least one page")
        self.saved = []
        for i in self.pages:
            tmp = pymupdf.open()
            tmp.insert_pdf(d.doc, from_page=i, to_page=i)
            self.saved.append(tmp.tobytes(deflate=True))
            tmp.close()
        d.doc.delete_pages(self.pages)
        for i in reversed(self.pages):
            d.tokens.pop(i)
            d.sizes.pop(i)
        return True, []

    def undo(self, d):
        for i, data in zip(self.pages, self.saved):
            src = pymupdf.open(stream=data, filetype="pdf")
            d.doc.insert_pdf(src, from_page=0, to_page=0, start_at=i)
            src.close()
            d.tokens.insert(i, new_token())
            d.sizes.insert(i, d.measure(i))
        return True, []


class MovePage:
    label = "Move page"

    def __init__(self, src, dst):
        self.src, self.dst = src, dst

    @staticmethod
    def _move(d, s, t):
        if s == t:
            return
        n = d.doc.page_count
        to = t + 1 if t > s else t
        if to >= n:
            to = -1
        d.doc.move_page(s, to)
        d.tokens.insert(t, d.tokens.pop(s))
        d.sizes.insert(t, d.sizes.pop(s))

    def do(self, d):
        self._move(d, self.src, self.dst)
        return True, []

    def undo(self, d):
        self._move(d, self.dst, self.src)
        return True, []


class InsertBlank:
    label = "Insert blank page"

    def __init__(self, at, width, height):
        self.at, self.w, self.h = at, width, height

    def do(self, d):
        d.doc.new_page(pno=self.at if self.at < d.doc.page_count else -1, width=self.w, height=self.h)
        d.tokens.insert(self.at, new_token())
        d.sizes.insert(self.at, d.measure(self.at))
        return True, []

    def undo(self, d):
        d.doc.delete_page(self.at)
        d.tokens.pop(self.at)
        d.sizes.pop(self.at)
        return True, []


class InsertPDF:
    label = "Insert pages"

    def __init__(self, at, data):
        self.at, self.data = at, data
        src = pymupdf.open(stream=data, filetype="pdf")
        self.count = src.page_count
        src.close()

    def do(self, d):
        src = pymupdf.open(stream=self.data, filetype="pdf")
        n = d.doc.page_count
        d.doc.insert_pdf(src, start_at=self.at if self.at < n else -1)
        src.close()
        for k in range(self.count):
            d.tokens.insert(self.at + k, new_token())
            d.sizes.insert(self.at + k, d.measure(self.at + k))
        return True, []

    def undo(self, d):
        d.doc.delete_pages(list(range(self.at, self.at + self.count)))
        del d.tokens[self.at:self.at + self.count]
        del d.sizes[self.at:self.at + self.count]
        return True, []


class Batch:
    """Several commands that undo/redo as one step."""
    label = "Edit"

    def __init__(self, cmds):
        self.cmds = list(cmds)

    def do(self, d):
        structure, pages = False, []
        for c in self.cmds:
            st, pg = c.do(d)
            structure |= st
            pages += pg
        return structure, pages

    def undo(self, d):
        structure, pages = False, []
        for c in reversed(self.cmds):
            st, pg = c.undo(d)
            structure |= st
            pages += pg
        return structure, pages


class AddAnnot:
    label = "Add annotation"

    def __init__(self, page, spec):
        self.page, self.spec, self.uid = page, spec, uuid.uuid4().hex

    def do(self, d):
        create_annot(d.doc, d.doc.load_page(self.page), self.spec, self.uid)
        d.refresh_page(self.page)
        return False, [self.page]

    def undo(self, d):
        page = d.doc.load_page(self.page)
        a = _find_annot(page, self.uid)
        if a is not None:
            page.delete_annot(a)
        d.refresh_page(self.page)
        return False, [self.page]


class AddReply:
    label = "Add reply"

    def __init__(self, page, parent_uid, text):
        self.page, self.parent, self.text = page, parent_uid, text
        self.uid = uuid.uuid4().hex

    def do(self, d):
        page = d.doc.load_page(self.page)
        parent = _find_annot(page, self.parent)
        if parent is None:
            raise RuntimeError("the note this reply belongs to is gone")
        spec = {"type": "note", "point": (parent.rect.x0, parent.rect.y0), "text": self.text,
                "color": (1.0, 0.88, 0.1), "reply_to": self.parent}
        create_annot(d.doc, page, spec, self.uid)
        d.refresh_page(self.page)
        return False, [self.page]

    def undo(self, d):
        page = d.doc.load_page(self.page)
        a = _find_annot(page, self.uid)
        if a is not None:
            page.delete_annot(a)
        d.refresh_page(self.page)
        return False, [self.page]


class DeleteAnnot:
    label = "Delete annotation"

    def __init__(self, page, uid, spec):
        self.page, self.uid, self.spec = page, uid, spec

    def do(self, d):
        page = d.doc.load_page(self.page)
        a = _find_annot(page, self.uid)
        if a is not None:
            page.delete_annot(a)
        d.refresh_page(self.page)
        return False, [self.page]

    def undo(self, d):
        create_annot(d.doc, d.doc.load_page(self.page), self.spec, self.uid)
        d.refresh_page(self.page)
        return False, [self.page]


def _edit_note_in_place(doc, page, a, spec):
    """Change a note's text / position by editing its PDF objects directly.

    Going through MuPDF's setters (set_rect, set_info ...) marks the annotation
    dirty, and MuPDF then throws away the note's own drawing and regenerates the
    default icon -- so notes would change look after being touched.  Writing the
    raw /Contents and /Rect keys leaves /AP (the drawing), flags etc. untouched.
    """
    xref = a.xref
    if spec.get("text", "") != a.info.get("content", ""):
        doc.xref_set_key(xref, "Contents", pymupdf.get_pdf_str(spec.get("text", "")))
        doc.xref_set_key(xref, "M", pymupdf.get_pdf_str(pdf_date()))
    r = a.rect
    x, y = spec["point"]
    dx, dy = x - r.x0, y - r.y0
    if abs(dx) > 0.01 or abs(dy) > 0.01:
        inv = ~page.transformation_matrix
        p0 = pymupdf.Point(0, 0) * inv
        p1 = pymupdf.Point(dx, dy) * inv
        ddx, ddy = p1.x - p0.x, p1.y - p0.y
        raw = doc.xref_get_key(xref, "Rect")[1]
        n = [float(v) for v in raw.strip("[] ").split()]
        n = [n[0] + ddx, n[1] + ddy, n[2] + ddx, n[3] + ddy]
        doc.xref_set_key(xref, "Rect", "[" + " ".join(f"{v:.4f}" for v in n) + "]")


class UpdateAnnot:
    """Replace an annotation by a changed copy (move, edit text …)."""
    label = "Edit annotation"

    def __init__(self, page, uid, before, after):
        self.page, self.uid, self.before, self.after = page, uid, before, after

    def _swap(self, d, spec):
        page = d.doc.load_page(self.page)
        a = _find_annot(page, self.uid)
        if a is not None and spec["type"] == "note":
            cur = spec_from_annot(d.doc, a)
            if cur and cur["type"] == "note" and tuple(cur["color"]) == tuple(spec["color"]):
                _edit_note_in_place(d.doc, page, a, spec)
                d.refresh_page(self.page)
                return False, [self.page]
        replies = [e["uid"] for e in d.annots(self.page) if e.get("reply_to") == self.uid]
        if a is not None:
            page.delete_annot(a)
        create_annot(d.doc, page, spec, self.uid)
        if replies:                                  # the new annotation has a new object number
            new = _find_annot(page, self.uid)
            for ru in replies:
                r = _find_annot(page, ru)
                if r is not None and new is not None:
                    d.doc.xref_set_key(r.xref, "IRT", f"{new.xref} 0 R")
        d.refresh_page(self.page)
        return False, [self.page]

    def do(self, d):
        return self._swap(d, self.after)

    def undo(self, d):
        return self._swap(d, self.before)


class CropPages:
    """Set the crop box of pages (dict page -> rect). Undo restores the old boxes."""
    label = "Crop pages"

    def __init__(self, crops):
        self.after = {int(k): tuple(float(v) for v in rect) for k, rect in crops.items()}
        self.before = {}

    def _apply(self, d, mapping):
        pages = []
        for i, rect in mapping.items():
            page = d.doc.load_page(i)
            page.set_cropbox(pymupdf.Rect(rect))
            d.refresh_page(i)
            pages.append(i)
        return True, pages

    def do(self, d):
        for i in self.after:
            self.before[i] = tuple(d.doc.load_page(i).cropbox)
        return self._apply(d, self.after)

    def undo(self, d):
        return self._apply(d, self.before)


def _base14(fontname):
    """Closest Base-14 font alias for an embedded font's name (he/tibo/cour families)."""
    n = (fontname or "").lower()
    bold = "bold" in n or "black" in n or "heavy" in n
    italic = "italic" in n or "oblique" in n
    if "courier" in n or "mono" in n or "consol" in n:
        base = "cour"
        return ("cobi" if italic else "cobo") if bold else ("coit" if italic else base)
    if any(s in n for s in ("times", "serif", "georgia", "garamond", "book", "charter", "cambria")):
        return ("tibi" if italic else "tibo") if bold else ("tiit" if italic else "tiro")
    return ("hebi" if italic else "hebo") if bold else ("heit" if italic else "helv")


class ReplacePageText:
    """Rewrite one line of the page's own text.

    The original line is redacted out and the new text drawn in the closest
    standard font at the same size and colour.  Undo restores a snapshot of the
    whole page taken before the edit, so it comes back byte-for-byte.
    """
    label = "Edit page text"

    def __init__(self, page, line, new_text):
        self.page, self.line, self.new_text = page, line, new_text
        self._before = None

    def do(self, d):
        if self._before is None:
            tmp = pymupdf.open()
            tmp.insert_pdf(d.doc, from_page=self.page, to_page=self.page)
            self._before = tmp.tobytes(deflate=True)
            tmp.close()
        with d.lock:
            page = d.doc.load_page(self.page)
            x0, y0, x1, y1 = self.line["rect"]
            page.add_redact_annot(pymupdf.Rect(x0 - 1, y0 - 1, x1 + 2, y1 + 2), fill=False)
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                                  graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                                  text=pymupdf.PDF_REDACT_TEXT_REMOVE)
            fs = float(self.line.get("fontsize", 11.0))
            alias = _base14(self.line.get("font", ""))
            page_w = float(self.line.get("page_size", (595.0, 842.0))[0])
            lines = self.new_text.split("\n") or [""]
            need = max((pymupdf.get_text_length(t, fontname=alias, fontsize=fs) for t in lines), default=0.0)
            avail = max(30.0, page_w - x0 - 8)
            w = min(avail, max(x1 - x0, min(need + 4, avail)))
            h = fs * 1.42 * len(lines) + 6
            page.insert_textbox(pymupdf.Rect(x0, y0, x0 + w, y0 + h), self.new_text,
                                fontsize=fs, fontname=alias, color=tuple(self.line.get("color", (0, 0, 0))))
            d.refresh_page(self.page)
        return False, [self.page]

    def undo(self, d):
        src = pymupdf.open(stream=self._before, filetype="pdf")
        with d.lock:
            d.doc.delete_page(self.page)
            d.doc.insert_pdf(src, from_page=0, to_page=0,
                             start_at=self.page if self.page < d.doc.page_count else -1)
            src.close()
            d.refresh_page(self.page)
        return True, [self.page]


class SetToc:
    """Replace the document outline (bookmarks). Entries keep their dest details."""
    label = "Edit bookmarks"

    def __init__(self, before, after):
        self.before, self.after = before, after

    def do(self, d):
        d.apply_toc(self.after)
        return True, []

    def undo(self, d):
        d.apply_toc(self.before)
        return True, []


class SetField:
    """Change one AcroForm field's value.

    `before` / `after` are in the normalised form returned by Document.widgets():
    str for text/combo/list, bool for a checkbox.  For a radio group they are the
    *widget id* of the selected button (or None when nothing is selected), and
    `page`/`wid` identify any one button of the group.
    """
    label = "Fill form field"

    def __init__(self, page, wid, before, after):
        self.page, self.wid, self.before, self.after = page, wid, before, after

    def _apply(self, d, value):
        d.set_field(self.page, self.wid, value)
        d.refresh_page(self.page)
        return False, [self.page]

    def do(self, d):
        return self._apply(d, self.after)

    def undo(self, d):
        return self._apply(d, self.before)


# --------------------------------------------------------------------------
class Document(GObject.Object):
    __gsignals__ = {
        # (structure_changed, [page indexes whose content changed])
        "changed": (GObject.SignalFlags.RUN_FIRST, None, (bool, object)),
        "state-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }
    _ids = itertools.count(1)
    _untitled = itertools.count(1)

    @classmethod
    def new_blank(cls, width, height, pages=1):
        """A brand new empty document that has no file yet (it counts as unsaved until it gets one)."""
        doc = pymupdf.open()
        for _ in range(max(1, int(pages))):
            doc.new_page(width=float(width), height=float(height))
        d = cls(doc, None)
        d._untitled_n = next(cls._untitled)
        d._saved_depth = -1
        return d

    @property
    def key(self):
        return self.path or f"untitled:{self.uid}"

    def __init__(self, doc, path):
        super().__init__()
        self.doc = doc
        self.path = path
        self.uid = next(Document._ids)
        self.lock = threading.RLock()
        self._undo, self._redo = [], []
        self._saved_depth = 0
        self._words, self._annots, self._links, self._rotm = {}, {}, {}, {}
        self._widgets = {}
        self.tokens = [new_token() for _ in range(doc.page_count)]
        self.sizes = [self.measure(i) for i in range(doc.page_count)]

    # ---- opening / saving -------------------------------------------------
    @classmethod
    def open_path(cls, path, password=None):
        with open(path, "rb") as f:
            data = f.read()
        doc = pymupdf.open(stream=data, filetype="pdf")
        if doc.needs_pass:
            if not password or not doc.authenticate(password):
                doc.close()
                raise PasswordRequired()
        if doc.page_count == 0:
            raise ValueError("This PDF has no pages")
        return cls(doc, path)

    def save(self, path=None):
        path = path or self.path
        if not path:
            raise ValueError("This document has no file yet — use Save As")
        self._write_file(path)
        self.path = path
        self._saved_depth = len(self._undo)
        self.emit("state-changed")

    def save_copy(self, path):
        """Write the current state to another file; this document keeps pointing at the original."""
        self._write_file(path)

    def _write_file(self, path):
        with self.lock:
            data = self.doc.tobytes(garbage=2, deflate=True)
        folder = os.path.dirname(path) or "."
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".folio-", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            if os.path.exists(path):
                shutil.copymode(path, tmp)
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def extract_pages(self, pages, path):
        out = pymupdf.open()
        with self.lock:
            for i in sorted(pages):
                out.insert_pdf(self.doc, from_page=i, to_page=i)
        out.save(path, garbage=2, deflate=True)
        out.close()

    @classmethod
    def merged(cls, paths):
        """Join several PDFs (in the given order) into one unsaved document."""
        doc = pymupdf.open()
        try:
            for path in paths:
                with open(path, "rb") as fh:
                    src = pymupdf.open(stream=fh.read(), filetype="pdf")
                if src.needs_pass:
                    src.close()
                    raise PasswordRequired()
                doc.insert_pdf(src)
                src.close()
        except BaseException:
            doc.close()
            raise
        if doc.page_count == 0:
            raise ValueError("Those files have no pages to merge")
        d = cls(doc, None)
        d._untitled_n = next(cls._untitled)
        d._saved_depth = -1
        return d

    def split_to_files(self, folder, stem):
        """Write every page as its own PDF in `folder`. Returns the file names."""
        names = []
        with self.lock:
            for i in range(self.n_pages):
                name = f"{stem}-p{i + 1:03d}.pdf"
                out = pymupdf.open()
                out.insert_pdf(self.doc, from_page=i, to_page=i)
                out.save(os.path.join(folder, name), garbage=2, deflate=True)
                out.close()
                names.append(name)
        return names

    def export_images(self, pages, folder, stem, dpi=200):
        """Render pages (with annotations and form values) as PNGs. Returns file names."""
        names = []
        with self.lock:
            for i in sorted(pages):
                name = f"{stem}-p{i + 1:03d}.png"
                pix = self.doc.load_page(i).get_pixmap(dpi=int(dpi), annots=True)
                pix.save(os.path.join(folder, name))
                names.append(name)
        return names

    def cropbox(self, i):
        with self.lock:
            return tuple(self.doc.load_page(i).cropbox)

    def mediabox(self, i):
        with self.lock:
            return tuple(self.doc.load_page(i).mediabox)

    def toc(self):
        """A copy of the outline: [[level, title, page (1-based), dest-dict?], ...]"""
        with self.lock:
            try:
                raw = self.doc.get_toc(simple=False)
            except Exception:
                return []
        out = []
        for e in raw:
            entry = [int(e[0]), str(e[1]), int(e[2])]
            if len(e) > 3 and isinstance(e[3], dict):
                entry.append(dict(e[3]))
            out.append(entry)
        return out

    def apply_toc(self, toc):
        cleaned = []
        prev_level = 0
        for e in toc:
            level = max(1, int(e[0]))
            level = min(level, prev_level + 1) if cleaned else 1
            prev_level = level
            entry = [level, str(e[1]), max(1, min(int(e[2]), max(1, self.n_pages)))]
            if len(e) > 3 and isinstance(e[3], dict):
                entry.append(dict(e[3]))
            cleaned.append(entry)
        with self.lock:
            self.doc.set_toc(cleaned)

    # ---- basic info ---------------------------------------------------------
    @property
    def n_pages(self):
        return len(self.tokens)

    @property
    def title(self):
        if self.path:
            return os.path.basename(self.path)
        n = getattr(self, "_untitled_n", 1)
        return "Untitled" if n == 1 else f"Untitled {n}"

    @property
    def modified(self):
        return self._saved_depth != len(self._undo)

    def measure(self, i):
        r = self.doc.load_page(i).rect
        return (r.width, r.height)

    def refresh_page(self, i):
        self.tokens[i] = new_token()
        self.sizes[i] = self.measure(i)

    # ---- undo / redo -----------------------------------------------------
    @property
    def can_undo(self):
        return bool(self._undo)

    @property
    def can_redo(self):
        return bool(self._redo)

    def execute(self, cmd):
        with self.lock:
            result = cmd.do(self)
            if self._saved_depth > len(self._undo):
                self._saved_depth = -1  # saved state is no longer reachable
            self._undo.append(cmd)
            self._redo.clear()
        self._notify(result)

    def undo(self):
        if not self._undo:
            return
        with self.lock:
            cmd = self._undo.pop()
            result = cmd.undo(self)
            self._redo.append(cmd)
        self._notify(result)

    def redo(self):
        if not self._redo:
            return
        with self.lock:
            cmd = self._redo.pop()
            result = cmd.do(self)
            self._undo.append(cmd)
        self._notify(result)

    def _notify(self, result):
        structure, pages = result
        self.emit("changed", structure, pages)
        self.emit("state-changed")

    # ---- cached per-page helpers (keyed by page token) -------------------------
    def words(self, i):
        tok = self.tokens[i]
        w = self._words.get(tok)
        if w is None:
            with self.lock:
                w = self.doc.load_page(i).get_text("words")
            self._words[tok] = w
        return w

    def rotation_matrix(self, i):
        tok = self.tokens[i]
        m = self._rotm.get(tok)
        if m is None:
            with self.lock:
                m = self.doc.load_page(i).rotation_matrix
            self._rotm[tok] = m
        return m

    def links(self, i):
        tok = self.tokens[i]
        l = self._links.get(tok)
        if l is None:
            with self.lock:
                l = self.doc.load_page(i).get_links()
            self._links[tok] = l
        return l

    # ---- form fields (AcroForm widgets) --------------------------------------
    @property
    def has_forms(self):
        try:
            return bool(self.doc.is_form_pdf)
        except Exception:
            return any(self.widgets(i) for i in range(self.n_pages))

    def widgets(self, i):
        """Form fields of one page: [{id, name, type, rect, value, choices, ...}].

        `value` is normalised: str for Text/ComboBox/ListBox, bool for CheckBox,
        and for RadioButton `selected` says whether *this* button is the chosen
        one (the group's value is shared by all its buttons).
        """
        tok = self.tokens[i]
        lst = self._widgets.get(tok)
        if lst is not None:
            return lst
        lst = []
        with self.lock:
            try:
                page = self.doc.load_page(i)   # keep alive: widgets only weakly reference it
                found = list(page.widgets())
            except Exception:
                found = []
            for wid, w in enumerate(found):
                kind = w.field_type_string or ""
                entry = {"id": wid, "name": w.field_name or "", "type": kind,
                         "rect": tuple(w.rect), "choices": list(w.choice_values or []),
                         "flags": int(w.field_flags or 0),
                         "label": getattr(w, "field_label", "") or ""}
                if kind == "CheckBox":
                    entry["value"] = w.field_value not in (False, None, "", "Off", 0)
                elif kind == "RadioButton":
                    try:
                        on = w.on_state()
                    except Exception:
                        on = None
                    entry["on_state"] = on
                    entry["selected"] = bool(on) and w.field_value not in (False, None, "", "Off", 0) \
                        and str(w.field_value) == str(on)
                    entry["value"] = entry["selected"]
                else:
                    v = w.field_value
                    entry["value"] = "" if v is None else str(v)
                lst.append(entry)
        self._widgets[tok] = lst
        return lst

    def radio_selected(self, i, name):
        """Widget id of the selected button of a radio group, or None."""
        for e in self.widgets(i):
            if e["type"] == "RadioButton" and e["name"] == name and e.get("selected"):
                return e["id"]
        return None

    def _widget_obj(self, page, wid):
        for k, w in enumerate(page.widgets()):
            if k == wid:
                return w
        return None

    def set_field(self, i, wid, value):
        """Write one field value (same normalised form as widgets() returns).

        For a radio group `value` is the widget id to select, or None to clear.
        """
        with self.lock:
            page = self.doc.load_page(i)
            w = self._widget_obj(page, wid)
            if w is None:
                return
            kind = w.field_type_string or ""
            if kind == "RadioButton":
                if value is None:
                    # clearing the group: PyMuPDF ignores field_value="Off", so
                    # switch every button's appearance state and the parent value off by hand
                    parent = self.doc.xref_get_key(w.xref, "Parent")
                    for other in page.widgets():
                        if other.field_name == w.field_name:
                            self.doc.xref_set_key(other.xref, "AS", "/Off")
                    if parent[0] == "xref":
                        self.doc.xref_set_key(int(parent[1].split()[0]), "V", "/Off")
                    return
                target = self._widget_obj(page, int(value))
                if target is None:
                    return
                target.field_value = target.on_state()
                target.update()
            elif kind == "CheckBox":
                w.field_value = bool(value)
                w.update()
            elif kind in ("Text", "ComboBox", "ListBox", "Signature"):
                value = "" if value is None else str(value)
                if value:
                    w.field_value = value
                    w.update()
                else:
                    # PyMuPDF ignores assigning "", so clear /V by hand and let a
                    # freshly loaded widget regenerate an empty appearance.
                    self.doc.xref_set_key(w.xref, "V", pymupdf.get_pdf_str(""))
                    fresh = self._widget_obj(page, wid)
                    if fresh is not None:
                        fresh.update()
            else:  # PushButton and friends: nothing to store
                return
        self._widgets.pop(self.tokens[i], None)

    def text_line_at(self, i, pt):
        """The printed text line under a point, with its style, or None.

        Returns {rect, text, fontsize, color, font, dir, page_size} — everything
        ReplacePageText needs to rewrite the line in a matching style.
        """
        with self.lock:
            page = self.doc.load_page(i)
            data = page.get_text("dict")
            page_size = (data.get("width", page.rect.width), data.get("height", page.rect.height))
            best = None
            for block in data.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    spans = [s for s in line.get("spans", []) if s.get("text")]
                    if not spans:
                        continue
                    x0, y0, x1, y1 = line["bbox"]
                    if not (x0 - 2 <= pt.x <= x1 + 2 and y0 - 2 <= pt.y <= y1 + 2):
                        continue
                    area = (x1 - x0) * (y1 - y0)
                    if best is not None and area >= best[0]:
                        continue
                    dom = max(spans, key=lambda s: len(s["text"]))
                    c = int(dom.get("color", 0))
                    best = (area, {
                        "rect": tuple(line["bbox"]),
                        "text": "".join(s["text"] for s in spans),
                        "fontsize": float(dom.get("size", 11.0)),
                        "color": (((c >> 16) & 255) / 255, ((c >> 8) & 255) / 255, (c & 255) / 255),
                        "font": dom.get("font", ""),
                        "dir": tuple(line.get("dir", (1.0, 0.0))),
                        "page_size": page_size,
                    })
            return best[1] if best else None

    def annots(self, i):
        tok = self.tokens[i]
        lst = self._annots.get(tok)
        if lst is None:
            lst = []
            with self.lock:
                page = self.doc.load_page(i)
                for a in page.annots():
                    kind = _kind_of(a)
                    if not kind:
                        continue
                    uid = a.info.get("id") or ""
                    if not uid:
                        uid = uuid.uuid4().hex
                        self.doc.xref_set_key(a.xref, "NM", pymupdf.get_pdf_str(uid))
                    fill = (a.colors or {}).get("fill")
                    text = a.info.get("content", "") if kind in ("note", "freetext") else ""
                    irt = self.doc.xref_get_key(a.xref, "IRT")
                    parent = int(irt[1].split()[0]) if irt[0] == "xref" else None
                    lst.append({"uid": uid, "kind": kind, "rect": tuple(a.rect), "filled": bool(fill) or kind == "table",
                                "text": text, "xref": a.xref, "parent_xref": parent, "reply_to": None})
            by_xref = {e["xref"]: e["uid"] for e in lst}
            for e in lst:
                if e["parent_xref"] in by_xref:
                    e["reply_to"] = by_xref[e["parent_xref"]]
            self._annots[tok] = lst
        return lst

    def spec_of(self, i, uid):
        with self.lock:
            page = self.doc.load_page(i)
            a = _find_annot(page, uid)
            if a is None:
                return None
            spec = spec_from_annot(self.doc, a)
            if spec is not None:
                irt = self.doc.xref_get_key(a.xref, "IRT")
                if irt[0] == "xref":
                    px = int(irt[1].split()[0])
                    for b in page.annots():
                        if b.xref == px:
                            spec["reply_to"] = b.info.get("id")
                            break
            return spec

    def note_info(self, i, uid):
        """Everything a comment card needs: author, dates, text and the replies."""
        with self.lock:
            page = self.doc.load_page(i)
            a = _find_annot(page, uid)
            if a is None:
                return None

            def one(x):
                inf = x.info
                return {"uid": inf.get("id"), "author": inf.get("title") or "",
                        "created": parse_pdf_date(inf.get("creationDate")),
                        "modified": parse_pdf_date(inf.get("modDate")),
                        "text": inf.get("content", "")}

            res = one(a)
            reply_uids = [e["uid"] for e in self.annots(i) if e.get("reply_to") == uid]
            res["replies"] = []
            for r in page.annots():
                if r.info.get("id") in reply_uids:
                    res["replies"].append(one(r))
            res["replies"].sort(key=lambda r: r["created"] or _dt.datetime.min)
            return res

    # ---- search -----------------------------------------------------------------
    def search(self, text, should_stop=lambda: False):
        hits = {}
        for i in range(self.n_pages):
            if should_stop():
                return None
            with self.lock:
                if i >= self.doc.page_count:
                    break
                r = self.doc.load_page(i).search_for(text)
            if r:
                hits[i] = [tuple(x) for x in r]
        return hits
