"""Drives the view through its real gesture handlers (no mouse needed)."""
import os, sys, time, traceback
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gi
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, GLib
from folio.app import FolioApp
import pymupdf

app = FolioApp(); results = []
def check(name, cond, extra=""):
    results.append((name, bool(cond))); print(("PASS " if cond else "FAIL ") + name, extra)

def shot(name):
    win = app.win; p = Gtk.WidgetPaintable.new(win); snap = Gtk.Snapshot()
    p.snapshot(snap, win.get_width(), win.get_height())
    node = snap.to_node()
    if node is None:
        return
    win.get_native().get_renderer().render_texture(node, None).save_to_png(f"/tmp/shots/{name}.png")

def drag(v, x0, y0, x1, y1):
    v._drag_begin(None, x0, y0); v._drag_update(None, x1 - x0, y1 - y0); v._drag_end(None, x1 - x0, y1 - y0)

def wpt(v, page, px, py):
    """unrotated pdf point -> widget coords"""
    x, y, w, h = v._to_widget_rect(page, (px, py, px, py)); return x, y

def run():
    try:
        win = app.win; dp = win.pane1.current(); v = dp.view; doc = dp.doc
        v.fit_width(); time.sleep(0.2)
        # 1. text selection by drag
        x0, y0 = wpt(v, 0, 52, 100 + 8); x1, y1 = wpt(v, 0, 300, 100 + 8)
        v.tool = "select"; drag(v, x0, y0, x1, y1)
        txt = v.selection_text()
        check("drag selects text", len(txt) > 10, repr(txt[:40]))
        # 2. highlight via tool
        n0 = len(doc.annots(0))
        v.tool = "highlight"; v.clear_selection()
        drag(v, x0, y0, x1, y1)
        check("highlight tool adds annotation", len(doc.annots(0)) == n0 + 1 and doc.modified)
        # 3. undo / redo
        doc.undo(); check("undo removes it", len(doc.annots(0)) == n0)
        doc.redo(); check("redo restores it", len(doc.annots(0)) == n0 + 1)
        # 4. rectangle tool
        v.tool = "rect"; a, b = wpt(v, 0, 300, 400), wpt(v, 0, 450, 500); drag(v, *a, *b)
        check("rect tool adds annotation", any(x["kind"] == "rect" for x in doc.annots(0)))
        # 5. ink tool
        v.tool = "ink"; v._drag_begin(None, *wpt(v, 0, 60, 600))
        for k in range(1, 12): v._drag_update(None, k * 8, (k % 3) * 6)
        v._drag_end(None, 88, 0)
        check("ink tool adds annotation", any(x["kind"] == "ink" for x in doc.annots(0)))
        # 6. select + move rect annotation
        v.tool = "select"
        r = [x for x in doc.annots(0) if x["kind"] == "rect"][0]
        cx, cy = wpt(v, 0, r["rect"][0], (r["rect"][1] + r["rect"][3]) / 2)
        drag(v, cx, cy, cx + 40, cy + 30)
        r2 = [x for x in doc.annots(0) if x["kind"] == "rect"][0]
        check("annotation moved", abs(r2["rect"][0] - r["rect"][0]) > 5, f'{r["rect"][0]:.0f} -> {r2["rect"][0]:.0f}')
        check("annotation stays selected", v.has_annot_selection)
        # 7. delete selected
        before = len(doc.annots(0)); v.delete_selected()
        check("delete selected annotation", len(doc.annots(0)) == before - 1)
        doc.undo(); check("undo delete", len(doc.annots(0)) == before)
        # 8. page ops
        n = doc.n_pages
        from folio.document import DeletePages, MovePage, RotatePages, InsertBlank
        doc.execute(DeletePages([1, 2])); check("delete 2 pages", doc.n_pages == n - 2 and len(v._tops) == n - 2)
        doc.undo(); check("undo delete pages", doc.n_pages == n and len(v._tops) == n)
        doc.execute(MovePage(0, 4)); doc.execute(RotatePages([0], 90))
        check("move+rotate keep layout", len(v._tops) == n and doc.sizes[0][0] > doc.sizes[0][1])
        doc.undo(); doc.undo()
        # 9. zoom anchor keeps position
        v.scroll_to_page(5); cp = v.current_page
        v.set_zoom_pct(150); check("zoom keeps current page", abs(v.current_page - cp) <= 1, f"{cp}->{v.current_page}")
        # 10. save round trip
        out = "/tmp/saved_test.pdf"; doc.save(out)
        d2 = pymupdf.open(out)
        kinds = sorted({a.type[1] for a in d2[0].annots()})
        check("saved file has annotations", "Highlight" in kinds and "Ink" in kinds, str(kinds))
        check("modified cleared after save", not doc.modified)
        # 11. link scrolling
        win.a_split.change_state(GLib.Variant.new_boolean(True))
        win.link_scroll = True
        a_, b_ = win.pane1.current().view, win.pane2.current().view
        def scroll_it():
            a_.set_scroll_fraction(0.5)
            GLib.timeout_add(300, verify)
            return False
        def verify():
            span = b_._vadj.get_upper() - b_._vadj.get_page_size()
            check("linked scroll follows", span > 0 and abs(b_._vadj.get_value() / span - 0.5) < 0.05, f"{b_._vadj.get_value():.0f}/{span:.0f}")
            shot("05_interact"); finish(); return False
        GLib.timeout_add(500, scroll_it)
    except Exception:
        traceback.print_exc(); check("exception", False); finish()

def finish():
    bad = [n for n, ok in results if not ok]
    print("\nSUMMARY:", len(results) - len(bad), "passed,", len(bad), "failed", bad)
    app.quit(); return True

GLib.timeout_add(2500, lambda: (run(), False)[1])
app.run(["folio", "/tmp/sampleA.pdf"])
