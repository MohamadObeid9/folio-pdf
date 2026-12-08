import os, sys, time, traceback
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gi
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, GLib
import pymupdf
from folio.app import FolioApp
from folio.document import Document
from make_samples import make

OUT = "/tmp/shots"; os.makedirs(OUT, exist_ok=True)
app = FolioApp(); results = []
def check(n, c, extra=""):
    results.append((n, bool(c))); print(("PASS " if c else "FAIL ") + n, extra)
def pump(ms=150):
    end = time.time() + ms / 1000; ctx = GLib.MainContext.default()
    while time.time() < end:
        for _ in range(50):
            if not ctx.iteration(False): break
        time.sleep(.002)
def shot(name):
    win = app.win; p = Gtk.WidgetPaintable.new(win); snap = Gtk.Snapshot(); p.snapshot(snap, win.get_width(), win.get_height())
    node = snap.to_node()
    if node is None: return
    win.get_native().get_renderer().render_texture(node, None).save_to_png(f"{OUT}/{name}.png")
def wpt(v, page, px, py):
    x, y, w, h = v._to_widget_rect(page, (px, py, px, py)); return x, y

def run():
    try:
        win = app.win; dp = win.pane1.current(); v = dp.view; doc = dp.doc
        page0_text = doc.doc.load_page(0).get_text()
        check("title present before edit", "Report A" in page0_text)

        # find the title line and click it with the Edit Text tool
        line = doc.text_line_at(0, pymupdf.Point(120, 60))
        check("line found under the title", line is not None and "Report A" in line["text"], str(line and line["text"]))
        check("line style captured", line and line["fontsize"] > 20, str(line and line["fontsize"]))

        win.set_tool("edit-text"); pump()
        cx, cy = wpt(v, 0, 120, 60)
        v._drag_begin(None, cx, cy); v._drag_end(None, 0, 0); pump(300)
        check("editor opened with the line's text",
              v._editor is not None and "Report A" in v._editor.tv.get_buffer().get_text(
                  v._editor.tv.get_buffer().get_start_iter(), v._editor.tv.get_buffer().get_end_iter(), False))
        v._editor.tv.get_buffer().set_text("Quarterly Report (revised)")
        v._editor.finish(True); pump(300)
        txt = doc.doc.load_page(0).get_text()
        check("line rewritten", "Quarterly Report (revised)" in txt)
        check("neighbours untouched", "Folio is a small PDF viewer" in txt)
        shot("66_edited_text")

        doc.undo(); pump()
        check("undo restores the original line exactly", "Report A" in doc.doc.load_page(0).get_text()
              and "Quarterly Report" not in doc.doc.load_page(0).get_text())
        doc.redo(); pump()
        check("redo re-applies the edit", "Quarterly Report (revised)" in doc.doc.load_page(0).get_text())

        doc.save_copy("/tmp/edited_out.pdf")
        d2 = Document.open_path("/tmp/edited_out.pdf")
        check("edit survives save/reopen", "Quarterly Report (revised)" in d2.doc.load_page(0).get_text())

        # clicking where there is no text explains itself instead of failing
        v._begin_edit_text(0, pymupdf.Point(500, 800), 0, 0)
        check("clicking blank area opens no editor", v._editor is None)
    except Exception:
        traceback.print_exc(); check("exception", False)
    finally:
        bad = [n for n, ok in results if not ok]
        print("\nSUMMARY:", len(results) - len(bad), "passed,", len(bad), "failed", bad)
        app.quit()

make("/tmp/sampleA.pdf", 12, "Report A")
GLib.timeout_add(2500, lambda: (run(), False)[1])
app.run(["folio", "/tmp/sampleA.pdf"])
