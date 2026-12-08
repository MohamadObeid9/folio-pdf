import os, sys, time, traceback
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gi
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1"); gi.require_version("Gdk", "4.0")
from gi.repository import Gtk, Adw, GLib, Gdk
from folio.app import FolioApp
from folio.document import AddAnnot
app = FolioApp(); results = []
def check(n, c, extra=""):
    results.append((n, bool(c))); print(("PASS " if c else "FAIL ") + n, extra)
def pump(ms=150):
    end = time.time() + ms / 1000; ctx = GLib.MainContext.default()
    while time.time() < end:
        for _ in range(50):
            if not ctx.iteration(False): break
        time.sleep(.003)
def drag(v, x0, y0, x1, y1):
    v._drag_begin(None, x0, y0); v._drag_update(None, x1 - x0, y1 - y0); v._drag_end(None, x1 - x0, y1 - y0)
class Ctl:
    def __init__(s, st): s.st = st
    def get_current_event_state(s): return s.st
def run():
    try:
        win = app.win; dp = win.pane1.current(); v = dp.view; doc = dp.doc
        v.scroll_to_page(0); pump(100)
        doc.execute(AddAnnot(0, {"type": "note", "point": (400, 300), "text": "Remember to check the totals!\nSecond line.", "color": (1, .9, 0)})); pump(100)
        n = [a for a in doc.annots(0) if a["kind"] == "note"][0]
        check("annotation list carries note text", n["text"].startswith("Remember"))
        cx = n["rect"][0] + 4; cy = n["rect"][1] + 4
        x, y = v._to_widget_rect(0, (cx, cy, cx, cy))[:2]
        v._motion(None, x, y); pump(50)
        check("hovering a note shows its text as tooltip", v.get_tooltip_text() and "totals" in v.get_tooltip_text())
        drag(v, x, y, x, y); pump(200)
        from folio.pageview import NoteViewer
        check("clicking a note opens a read-only viewer", isinstance(v._editor, NoteViewer))
        labels = []
        def walk(w):
            c = w.get_first_child()
            while c:
                if isinstance(c, Gtk.Label): labels.append(c.get_label())
                walk(c); c = c.get_next_sibling()
        walk(v._editor)
        check("viewer shows the note text", any("Second line" in l for l in labels))
        check("note was NOT put in edit mode", not hasattr(v._editor, "tv"))
        v._close_editor(False); pump(50)
        check("viewer closes", v._editor is None)
        drag(v, x, y, x, y); pump(150)
        # Edit button -> editor with the text prefilled
        v._editor.finish(False); v.edit_selected(); pump(200)
        check("Edit opens the editor with existing text", hasattr(v._editor, "tv") and "totals" in v._editor.text())
        v._editor.finish(False); pump(50)
        # --- right button + wheel on the grey area zooms
        z0 = v.zoom_pct
        v._right_clicked(None, 1, 6, 300)          # far left edge: empty area
        check("right-click on empty area arms wheel zoom", v._rzoom)
        v._ptr = (6, 300)
        v._scroll(Ctl(Gdk.ModifierType.BUTTON3_MASK), 0, -1); pump(50)
        check("right button + wheel up zooms in", v.zoom_pct > z0 + 5, f"{z0:.0f}->{v.zoom_pct:.0f}")
        z1 = v.zoom_pct
        v._scroll(Ctl(Gdk.ModifierType.BUTTON3_MASK), 0, 1); v._scroll(Ctl(Gdk.ModifierType.BUTTON3_MASK), 0, 1); pump(50)
        check("right button + wheel down zooms out", v.zoom_pct < z1 - 5, f"{z1:.0f}->{v.zoom_pct:.0f}")
        v._right_released(None, 1, 6, 300)
        check("releasing the button disarms it", not v._rzoom)
        r = v._scroll(Ctl(0), 0, 1)
        check("plain wheel still scrolls normally", r is False)
        # right-click on the page still gives the page menu (no zoom mode)
        px, py = v._to_widget_rect(0, (100, 400, 100, 400))[:2]
        v._right_clicked(None, 1, px, py); pump(100)
        check("right-click on page does not arm zoom", not v._rzoom)
    except Exception:
        traceback.print_exc(); check("exception", False)
    finally:
        bad = [n for n, ok in results if not ok]
        print("\nSUMMARY:", len(results) - len(bad), "passed,", len(bad), "failed", bad)
        app.quit()
GLib.timeout_add(2500, lambda: (run(), False)[1])
app.run(["folio", "/tmp/sampleA.pdf"])
