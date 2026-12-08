"""Printing: render each page with MuPDF and hand it to Gtk.PrintOperation."""
from __future__ import annotations

import io

import cairo
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk
import pymupdf

PRINT_DPI = 300


def _draw_page(doc, op, ctx, page_no):
    cr = ctx.get_cairo_context()
    avail_w, avail_h = ctx.get_width(), ctx.get_height()
    if avail_w <= 0 or avail_h <= 0:
        return
    with doc.lock:
        pix = doc.doc.load_page(page_no).get_pixmap(dpi=PRINT_DPI, annots=True)
        png = pix.tobytes("png")
    surf = cairo.ImageSurface.create_from_png(io.BytesIO(png))
    scale = min(avail_w / surf.get_width(), avail_h / surf.get_height())
    cr.translate((avail_w - surf.get_width() * scale) / 2, (avail_h - surf.get_height() * scale) / 2)
    cr.scale(scale, scale)
    cr.set_source_surface(surf, 0, 0)
    cr.paint()


def make_print_operation(doc):
    op = Gtk.PrintOperation()
    op.set_n_pages(doc.n_pages)
    op.set_unit(Gtk.Unit.POINTS)
    op.connect("draw-page", lambda o, ctx, n: _draw_page(doc, o, ctx, n))
    return op


def print_document(parent, doc):
    """Show the system print dialog for this document."""
    op = make_print_operation(doc)
    op.run(Gtk.PrintOperationAction.PRINT_DIALOG, parent)
    return op


def print_to_file(doc, path):
    """Print to a PDF file without a dialog (export action). Used by tests."""
    op = make_print_operation(doc)
    op.set_export_filename(path)
    return op.run(Gtk.PrintOperationAction.EXPORT, None)
