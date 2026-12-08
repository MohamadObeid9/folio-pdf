"""Regression: clicking a note many times (with mouse jitter) must never change how it looks."""
import os, sys, time, random, traceback
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gi
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, GLib
import pymupdf
from folio.app import FolioApp
from folio.document import AddAnnot
app = FolioApp(); results = []
def check(n, c, extra=""):
    results.append((n, bool(c))); print(("PASS " if c else "FAIL ") + n, extra)
def pump(ms=100):
    end = time.time() + ms / 1000; ctx = GLib.MainContext.default()
    while time.time() < end:
        for _ in range(50):
            if not ctx.iteration(False): break
        time.sleep(.002)
def ap_and_pixels(doc, i):
    pg = doc.doc[i]; a = pg.first_annot
    while a is not None and a.type[0] != pymupdf.PDF_ANNOT_TEXT: a = a.next
    r = a.rect
    pix = pg.get_pixmap(matrix=pymupdf.Matrix(5, 5), clip=pymupdf.Rect(r.x0 - 3, r.y0 - 3, r.x0 + 25, r.y0 + 25))
    return doc.doc.xref_get_key(a.xref, "AP")[1], pix.samples
def run():
    try:
        win = app.win; dp = win.pane1.current(); v = dp.view; doc = dp.doc
        v.scroll_to_page(0); pump(150)
        doc.execute(AddAnnot(0, {"type": "note", "point": (400, 300), "text": "keep my look", "color": (1, .88, .1)})); pump(100)
        ap0, px0 = ap_and_pixels(doc, 0)
        random.seed(7)
        for k in range(25):
            n = [a for a in doc.annots(0) if a["kind"] == "note"][0]
            cx, cy = v._to_widget_rect(0, (n["rect"][0] + 6, n["rect"][1] + 6, n["rect"][0] + 6, n["rect"][1] + 6))[:2]
            jx, jy = random.uniform(-4, 4), random.uniform(-4, 4)       # shaky hand
            v._drag_begin(None, cx, cy); v._drag_update(None, jx, jy); v._drag_end(None, jx, jy); pump(40)
            if v._editor is not None: v._close_editor(False)
        ap1, _ = ap_and_pixels(doc, 0)
        check("drawing object (AP) never replaced after 25 clicks", ap1 == ap0, f"{ap0} vs {ap1}")
        # put it back on its exact original spot, then the pixels must match the very first rendering
        from folio.document import UpdateAnnot
        n = [a for a in doc.annots(0) if a["kind"] == "note"][0]
        cur = doc.spec_of(0, n["uid"])
        doc.execute(UpdateAnnot(0, n["uid"], cur, dict(cur, point=(400, 300)))); pump(100)
        ap2, px2 = ap_and_pixels(doc, 0)
        check("icon pixels identical to the original after 25 clicks", px2 == px0)
        # double-click edit + done
        n = [a for a in doc.annots(0) if a["kind"] == "note"][0]
        v._select_annot(0, n); v.edit_selected(); pump(150)
        v._editor.tv.get_buffer().set_text("edited by double click"); v._editor.finish(True); pump(150)
        ap3, px3 = ap_and_pixels(doc, 0)
        check("double-click edit keeps the same look", ap3 == ap0 and px3 == px0)
        check("text was updated", doc.spec_of(0, n["uid"])["text"] == "edited by double click")
    except Exception:
        traceback.print_exc(); check("exception", False)
    finally:
        bad = [n for n, ok in results if not ok]
        print("\nSUMMARY:", len(results) - len(bad), "passed,", len(bad), "failed", bad)
        app.quit()
GLib.timeout_add(2500, lambda: (run(), False)[1])
app.run(["folio", "/tmp/sampleA.pdf"])
