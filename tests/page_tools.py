import os, sys, time, traceback
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gi
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, GLib
import pymupdf
from folio.app import FolioApp
from folio.document import Document
from folio.printing import print_to_file
from make_samples import make

OUT = "/tmp/shots"; os.makedirs(OUT, exist_ok=True)
os.makedirs("/tmp/pt_split", exist_ok=True)
os.makedirs("/tmp/pt_imgs", exist_ok=True)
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
        check("sample open", doc.n_pages == 12, str(doc.n_pages))

        # merge: model + opening the merged doc as an unsaved tab
        merged = Document.merged(["/tmp/sampleA.pdf", "/tmp/sampleB.pdf"])
        check("merged page count adds up", merged.n_pages == 19, str(merged.n_pages))
        check("merged doc is unsaved", merged.path is None and merged.modified)
        win.docs[merged.key] = merged
        mdp = win._add_view(merged, win.pane1); pump()
        check("merged doc opens in a tab", win.pane1.current() is mdp)
        win._force_close.add(id(mdp.tab_page))
        win.close_current_tab(); pump()
        dp = win.pane1.current(); v = dp.view; doc = dp.doc

        # split + export work on real files
        for f in os.listdir("/tmp/pt_split"): os.unlink("/tmp/pt_split/" + f)
        names = doc.split_to_files("/tmp/pt_split", "sampleA")
        check("split writes one PDF per page", len(names) == 12 and
              all(pymupdf.open("/tmp/pt_split/" + n).page_count == 1 for n in names[:3]),
              f"{len(names)} files, doc has {doc.n_pages} pages")
        for f in os.listdir("/tmp/pt_imgs"): os.unlink("/tmp/pt_imgs/" + f)
        imgs = doc.export_images([0, 1], "/tmp/pt_imgs", "sampleA", dpi=72)
        pix = pymupdf.Pixmap("/tmp/pt_imgs/" + imgs[0])
        check("export writes PNGs at the asked DPI", len(imgs) == 2 and pix.width > 500, f"{pix.width}x{pix.height}")

        # crop by dragging with the crop tool, applied to this page
        before = doc.sizes[0]
        win.set_tool("crop"); pump()
        x0, y0 = wpt(v, 0, 100, 100); x1, y1 = wpt(v, 0, 400, 500)
        v._drag_begin(None, x0, y0); v._drag_update(None, x1 - x0, y1 - y0); v._drag_end(None, x1 - x0, y1 - y0); pump()
        check("crop dialog appeared", getattr(v, "_crop_dialog", None) is not None)
        v._crop_dialog.emit("response", "page"); pump(300)
        check("page cropped to the dragged area", abs(doc.sizes[0][0] - 300) < 3 and abs(doc.sizes[0][1] - 400) < 3,
              str(doc.sizes[0]))
        shot("63_cropped")
        doc.undo(); pump()
        check("crop undo restores the page", doc.sizes[0] == before, str(doc.sizes[0]))

        # crop again and reset via the page action (reset applies to the current page)
        from folio.document import CropPages
        doc.execute(CropPages({0: (50, 50, 350, 450)})); pump()
        dp.view.scroll_to_page(0); dp.thumbs.select_page(0); pump(300)
        win.lookup_action("page-crop-reset").activate(None); pump()
        check("reset crop restores full page", doc.sizes[0] == before, str(doc.sizes[0]))
        win.set_tool("select")

        # print to a PDF file (the same operation the print dialog uses)
        small = Document.open_path("/tmp/landscape.pdf")
        res = print_to_file(small, "/tmp/pt_print.pdf")
        exists = os.path.exists("/tmp/pt_print.pdf")
        n = pymupdf.open("/tmp/pt_print.pdf").page_count if exists else -1
        check("print-to-file produces one page per sheet", exists and n == small.n_pages, f"res={res} pages={n}")
    except Exception:
        traceback.print_exc(); check("exception", False)
    finally:
        bad = [n for n, ok in results if not ok]
        print("\nSUMMARY:", len(results) - len(bad), "passed,", len(bad), "failed", bad)
        app.quit()

make("/tmp/sampleA.pdf", 12, "Report A"); make("/tmp/sampleB.pdf", 7, "Report B (draft)")
make("/tmp/landscape.pdf", 3, "Landscape", (842, 595))
GLib.timeout_add(2500, lambda: (run(), False)[1])
app.run(["folio", "/tmp/sampleA.pdf"])
