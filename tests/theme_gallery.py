import os, sys, time, traceback
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gi
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, GLib
from folio.app import FolioApp
from folio import themes
from folio.document import AddAnnot
from demo_doc import make_demo
_orig = Gtk.Window.set_default_size
Gtk.Window.set_default_size = lambda self, w, h: _orig(self, 1600, 1000)
app = FolioApp()
def pump(ms=150):
    end = time.time() + ms / 1000; ctx = GLib.MainContext.default()
    while time.time() < end:
        for _ in range(50):
            if not ctx.iteration(False): break
        time.sleep(.003)
def shot(name):
    win = app.win; p = Gtk.WidgetPaintable.new(win); snap = Gtk.Snapshot(); p.snapshot(snap, win.get_width(), win.get_height())
    node = snap.to_node()
    if node is None: print("empty", name); return
    os.makedirs("/tmp/gallery", exist_ok=True)
    win.get_native().get_renderer().render_texture(node, None).save_to_png(f"/tmp/gallery/{name}.png"); print("saved", name, win.get_width(), win.get_height())
def run():
    try:
        win = app.win
        win.set_default_size(1600, 1000); pump(600)
        dpa = win.pane1.current(); va, doc = dpa.view, dpa.doc
        win.a_split.change_state(GLib.Variant.new_boolean(True)); pump(500)
        dpb = win.open_path("/tmp/demo_budget.pdf", win.pane2); pump(400)
        dup = win.pane2.tab_view.get_nth_page(0)          # the auto-duplicated copy of the first document
        win.pane2.tab_view.close_page(dup); pump(400)
        dpb = win.pane2.current(); win._set_active(win.pane1)
        for d in win.all_docpages():
            d.view.set_zoom_pct(66); d.view.scroll_to_page(0)
        pump(500)
        words = doc.words(0); find = lambda w: next(k for k, x in enumerate(words) if x[4].startswith(w))
        doc.execute(AddAnnot(0, {"type": "highlight", "quads": [tuple(words[find("Retention")][:4])], "color": (1, .89, .2), "opacity": .45}))
        doc.execute(AddAnnot(0, {"type": "note", "point": (505, 330), "text": "Great result — mention this in the board deck.\nCheck the retention numbers once more.", "color": (1, .88, .1)}))
        doc.execute(AddAnnot(0, {"type": "arrow", "p0": (330, 560), "p1": (420, 510), "color": (.9, .2, .3), "width": 2.2}))
        doc.execute(AddAnnot(0, {"type": "rect", "rect": (205, 318, 360, 404), "color": (.9, .2, .3), "width": 1.8, "fill": None}))
        win._set_active(win.pane1); win.set_tool("select"); pump(600)
        n = [a for a in doc.annots(0) if a["kind"] == "note"][0]
        va._select_annot(0, n); va.show_note(0, n["uid"]); pump(500)
        keys = ["default"] + themes.ORDER[1:]
        for key in keys:
            win.lookup_action("theme").change_state(GLib.Variant.new_string(key)); pump(1100); va.queue_draw(); dpb.view.queue_draw(); pump(500)
            shot(f"gallery_{key}")
    except Exception:
        traceback.print_exc()
    finally:
        app.quit()
make_demo("/tmp/demo_report.pdf")
make_demo("/tmp/demo_budget.pdf", "Budget Plan 2027", "Finance  |  Draft v3")
GLib.timeout_add(3000, lambda: (run(), False)[1])
app.run(["folio", "/tmp/demo_report.pdf"])
