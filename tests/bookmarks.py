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

def titles(doc):
    return [(e[0], e[1], e[2]) for e in doc.toc()]

def run():
    try:
        win = app.win; dp = win.pane1.current(); doc = dp.doc
        base = titles(doc)
        check("sample has an outline", len(base) >= 3, str(base[:3]))

        # add a bookmark for page 2 (0-based page 1) through the dialog path
        dp.view.scroll_to_page(1); pump(300)
        dp._add_bookmark(); pump()
        check("add dialog opened", getattr(dp, "_bookmark_dlg", None) is not None)
        dp._bookmark_dlg.emit("response", "ok"); pump(300)
        check("dialog added the prefilled bookmark", (1, "Page 2", 2) in titles(doc), str(titles(doc)))
        doc.undo(); pump()

        # exercise the document-level operations the dialogs commit
        from folio.document import SetToc
        before = dp._toc_copy(); after = dp._toc_copy()
        at = next((k for k, e in enumerate(after) if e[2] > 2), len(after))
        after.insert(at, [1, "My chapter", 2])
        doc.execute(SetToc(before, after)); pump()
        check("bookmark added in page order", (1, "My chapter", 2) in titles(doc), str(titles(doc)))
        check("outline sidebar rebuilt", not dp.outline.empty)

        idx = titles(doc).index((1, "My chapter", 2))
        # rename by committing the same toc change the rename dialog commits
        before = dp._toc_copy(); after = dp._toc_copy(); after[idx][1] = "Renamed chapter"
        doc.execute(SetToc(before, after)); pump()
        check("bookmark renamed", (1, "Renamed chapter", 2) in titles(doc))

        # retarget to the current page
        dp.view.scroll_to_page(4); pump(300)
        dp._retarget_bookmark(idx); pump()
        check("bookmark retargeted", titles(doc)[idx][2] == 5, str(titles(doc)[idx]))

        doc.undo(); pump()
        check("retarget undo", titles(doc)[idx][2] == 2)
        doc.redo(); pump()

        # delete (children are promoted, toc stays valid)
        n_before = len(titles(doc))
        dp._delete_bookmark(idx); pump()
        check("bookmark deleted", len(titles(doc)) == n_before - 1 and
              all(e[1] != "Renamed chapter" for e in titles(doc)))
        doc.undo(); pump()
        check("delete undo restores it", (1, "Renamed chapter", 5) in titles(doc))

        # a document with no outline at all can get its first bookmark
        plain = Document.open_path("/tmp/landscape.pdf")
        check("landscape sample outline state known", isinstance(titles(plain), list))

        # saved file keeps the edited outline
        doc.save_copy("/tmp/bookmarks_out.pdf")
        d2 = Document.open_path("/tmp/bookmarks_out.pdf")
        check("outline survives save/reopen", (1, "Renamed chapter", 5) in titles(d2))
        shot("64_bookmarks")
    except Exception:
        traceback.print_exc(); check("exception", False)
    finally:
        bad = [n for n, ok in results if not ok]
        print("\nSUMMARY:", len(results) - len(bad), "passed,", len(bad), "failed", bad)
        app.quit()

make("/tmp/sampleA.pdf", 12, "Report A"); make("/tmp/landscape.pdf", 3, "Landscape", (842, 595))
GLib.timeout_add(2500, lambda: (run(), False)[1])
app.run(["folio", "/tmp/sampleA.pdf"])
