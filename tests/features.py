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
    x, y, w, h = v._to_widget_rect(page, (px, py, px, py)); return x, y
def pump(ms=150):
    end = time.time() + ms / 1000
    ctx = GLib.MainContext.default()
    while time.time() < end:
        for _ in range(50):
            if not ctx.iteration(False): break
        time.sleep(0.005)

def run():
    try:
        win = app.win; dp = win.pane1.current(); v = dp.view; doc = dp.doc
        # --- defaults
        check("opens at 125% zoom", abs(v.zoom_pct - 125) < 1, f"{v.zoom_pct:.0f}%")
        check("left toolbar visible, selection bar hidden by default", dp.toolbar.get_visible() and (v._selbar is None or not v._selbar.get_visible()))
        # --- outline
        check("outline loaded", dp.outline.tree.get_n_items() >= 3, f"{dp.outline.tree.get_n_items()} rows")
        check("outline button enabled", dp.outline_btn.get_sensitive())
        got = []
        dp.outline.connect("goto", lambda o, pg, dest: got.append(pg))
        dp.outline._activate(dp.outline.lv, 1)
        pump(100)
        check("outline click navigates", got and got[0] == 1 and v.current_page in (1, 2), f"page {v.current_page}")
        dp.show_outline(); pump(50)
        check("outline pane shown", dp.side_stack.get_visible_child_name() == "outline")
        shot("10_outline")
        dp.pages_btn.set_active(True)
        # --- selection bar
        v.scroll_to_page(0); pump(100)
        x0, y0 = wpt(v, 0, 52, 208); x1, y1 = wpt(v, 0, 300, 208)
        v.tool = "select"; drag(v, x0, y0, x1, y1); pump(100)
        check("selection bar appears on text selection", v._selbar is not None and v._selbar.get_visible())
        n0 = len(doc.annots(0))
        v.apply_markup("highlight", (0.45, 0.85, 0.4)); pump(100)
        check("selection bar hides after highlight", not v._selbar.get_visible() and len(doc.annots(0)) == n0 + 1)
        shot("11_after_highlight")
        # --- tools toggle
        win.a_tools.change_state(GLib.Variant.new_boolean(False)); pump(50)
        check("tools toggle hides the toolbar", not dp.toolbar.get_visible())
        win.a_tools.change_state(GLib.Variant.new_boolean(True)); pump(50)
        check("tools toggle shows the toolbar", dp.toolbar.get_visible())
        # --- text tool stays active; typing works
        win.set_tool("text"); pump(50)
        for n in range(2):
            ax, ay = wpt(v, 0, 80 + n * 150, 600 + n * 40)
            drag(v, ax, ay, ax, ay); pump(250)
            ed = v._editor
            if ed is None:
                check(f"text editor opens (click {n+1})", False); continue
            check(f"text editor opens (click {n+1})", True)
            check(f"editor text view has focus (click {n+1})", ed.tv.has_focus() or ed.tv.is_focus(), "")
            ed.tv.get_buffer().set_text(f"Typed note number {n+1} مرحبا"); ed.finish(True); pump(200)
        fts = [a for a in doc.annots(0) if a["kind"] == "freetext"]
        check("two text boxes added in a row", len(fts) == 2, str(len(fts)))
        check("text tool still active afterwards", win.tool == "text")
        # clicking elsewhere commits the text that is being typed (and opens the next box)
        ax, ay = wpt(v, 0, 300, 800); drag(v, ax, ay, ax, ay); pump(200)
        v._editor.tv.get_buffer().set_text("committed by clicking away")
        bx, by = wpt(v, 0, 100, 900); drag(v, bx, by, bx, by); pump(200)
        check("click-away commits typed text", any(a["kind"] == "freetext" and "clicking away" in doc.spec_of(0, a["uid"])["text"] for a in doc.annots(0)))
        check("click-away opens next editor", v._editor is not None)
        v._editor.finish(False); pump(50)
        # note tool
        win.set_tool("note"); pump(50)
        ax, ay = wpt(v, 0, 400, 700); drag(v, ax, ay, ax, ay); pump(250)
        ed = v._editor
        ed.tv.get_buffer().set_text("A note"); ed.finish(True); pump(200)
        check("note added", any(a["kind"] == "note" for a in doc.annots(0)))
        # --- eraser
        n_before = len(doc.annots(0))
        win.set_tool("eraser"); pump(50)
        ft = fts[0]; cx, cy = wpt(v, 0, (ft["rect"][0] + ft["rect"][2]) / 2, (ft["rect"][1] + ft["rect"][3]) / 2)
        drag(v, cx - 30, cy, cx + 30, cy); pump(100)
        check("eraser removes annotation", len(doc.annots(0)) == n_before - 1)
        # drag across several annotations -> one undo step
        n_before = len(doc.annots(0))
        r = [a for a in doc.annots(0)]
        v._drag_begin(None, 5, 5)
        v._erase = {a["uid"]: (0, a["rect"]) for a in r[:3]}
        v._press = (5, 5); v._mode = "erase"; v._drag_end(None, 0, 0); pump(100)
        check("eraser multi-delete", len(doc.annots(0)) == n_before - 3, f"{n_before}->{len(doc.annots(0))}")
        doc.undo(); pump(100)
        check("eraser multi-delete is ONE undo step", len(doc.annots(0)) == n_before)
        win.set_tool("select"); pump(50)
        check("toolbar highlights Select again", dp.toolbar.singles["select"].get_active())
        # --- links
        v.scroll_to_page(0); pump(100)
        lx, ly = wpt(v, 0, 100, 120)
        v._motion(None, lx, ly); pump(600)
        check("link hover preview popover shows", v._hover_pop is not None)
        shot("12_link_preview")
        ux, uy = wpt(v, 0, 100, 185)
        v._motion(None, ux, uy); pump(100)
        check("uri link hover shows tooltip", v.get_tooltip_text() == "https://example.org/docs")
        v._motion(None, lx, ly + 400); pump(100)
        check("preview closes when leaving link", v._hover_pop is None)
        drag(v, lx, ly, lx, ly); pump(150)
        check("click on internal link jumps", v.current_page >= 4, f"page {v.current_page}")
        # --- autoscroll
        v.scroll_to_page(0); pump(100)
        v._mid_pressed(None, 1, 300, 300); v._ptr = (300, 420)
        before = v._vadj.get_value(); pump(500)
        check("middle-click autoscroll moves view", v._auto is not None and v._vadj.get_value() > before + 50,
              f"{before:.0f}->{v._vadj.get_value():.0f}")
        shot("13_autoscroll")
        v._mid_pressed(None, 1, 300, 420)
        check("second click stops autoscroll", v._auto is None)
        v._mid_pressed(None, 1, 300, 300); v._auto["t0"] -= 1; v._mid_released(None, 1, 300, 300)
        check("hold + release stops autoscroll", v._auto is None)
        # horizontal autoscroll at 400%
        v.set_zoom_pct(400); pump(100)
        v._mid_pressed(None, 1, 300, 300); v._ptr = (420, 300); hb = v._hadj.get_value(); pump(400)
        check("autoscroll scrolls sideways too", v._hadj.get_value() != hb)
        v.stop_autoscroll()
        # --- save keeps everything
        out = "/tmp/features_out.pdf"; doc.save(out)
        d2 = pymupdf.open(out); kinds = {a.type[1] for a in d2[0].annots()}
        check("saved file has text/note/highlight", {"FreeText", "Text", "Highlight"} <= kinds, str(kinds))
    except Exception:
        traceback.print_exc(); check("exception", False)
    finally:
        bad = [n for n, ok in results if not ok]
        print("\nSUMMARY:", len(results) - len(bad), "passed,", len(bad), "failed", bad)
        app.quit()

GLib.timeout_add(2500, lambda: (run(), False)[1])
app.run(["folio", "/tmp/sampleA.pdf"])
