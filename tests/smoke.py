import os, sys, time, traceback
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gi
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, GLib, Gdk
from folio.app import FolioApp

OUT = "/tmp/shots"; os.makedirs(OUT, exist_ok=True)
app = FolioApp()
log = []

def shot(name):
    win = app.win
    w, h = win.get_width(), win.get_height()
    p = Gtk.WidgetPaintable.new(win)
    snap = Gtk.Snapshot(); p.snapshot(snap, w, h)
    node = snap.to_node()
    tex = win.get_native().get_renderer().render_texture(node, None)
    tex.save_to_png(f"{OUT}/{name}.png")
    print("shot", name, w, h)

def step(fn, delay):
    def run():
        try: fn()
        except Exception: traceback.print_exc(); log.append("FAIL " + fn.__name__)
        return False
    GLib.timeout_add(delay, run)

def s1():
    shot("01_split")
    dp = app.win.pane1.current(); v = dp.view
    print("pane1 doc", dp.doc.title, dp.doc.n_pages, "zoom%", round(v.zoom_pct), "tops", len(v._tops))
    # text selection + highlight
    v._sel = (0, 2, 9); v._update_sel_groups(); v.apply_markup("highlight")
    v._sel = (0, 12, 20); v._update_sel_groups(); v.apply_markup("underline")
    from folio.document import AddAnnot, RotatePages
    dp.doc.execute(AddAnnot(0, {"type": "freetext", "rect": (300, 20, 520, 60), "text": "Check this section", "fontsize": 14, "color": (0.8, 0, 0), "fill": None}))
    dp.doc.execute(AddAnnot(0, {"type": "ink", "strokes": [[(60, 300), (120, 330), (200, 290), (260, 340)]], "color": (0.2, 0.4, 1), "width": 3}))
    dp.doc.execute(AddAnnot(0, {"type": "rect", "rect": (320, 300, 500, 380), "color": (0.9, 0.2, 0.2), "width": 2, "fill": None}))
    dp.doc.execute(RotatePages([2], 90))
    v.scroll_to_page(0)
def s2():
    shot("02_edits")
    dp = app.win.pane1.current(); v = dp.view
    dp.doc.undo(); dp.doc.undo()   # rotate + rect
    v.scroll_to_page(3); v.set_zoom_pct(80)
def s3():
    shot("03_zoom_scroll")
    app.win.a_tool.change_state(GLib.Variant.new_string("highlight"))
    app.win.pane2.current().show_search(); app.win.pane2.current().search_entry.set_text("smooth")
def s4():
    shot("04_search_tool")
    dp = app.win.pane2.current()
    print("search hits:", dp.view.hit_count)
    app.win.get_application().quit()

step(s1, 2500); step(s2, 4500); step(s3, 6500); step(s4, 9000)
rc = app.run(["folio", "/tmp/sampleA.pdf", "/tmp/sampleB.pdf"])
print("exit", rc, log)
