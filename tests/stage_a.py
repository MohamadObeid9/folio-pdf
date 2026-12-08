"""Stage A: save a copy, tab menu actions, link confirmation, themed popover CSS."""
import os, sys, time, traceback, shutil
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gi
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, GLib
import pymupdf
from folio.app import FolioApp
from folio.document import AddAnnot
from folio import themes
app = FolioApp(); results = []
def check(n, c, extra=""):
    results.append((n, bool(c))); print(("PASS " if c else "FAIL ") + n, extra)
def pump(ms=120):
    end = time.time() + ms / 1000; ctx = GLib.MainContext.default()
    while time.time() < end:
        for _ in range(50):
            if not ctx.iteration(False): break
        time.sleep(.002)
def run():
    try:
        win = app.win; dp = win.pane1.current(); v = dp.view; doc = dp.doc
        shutil.copy("/tmp/sampleA.pdf", "/tmp/stage_a.pdf")
        # ---- save a copy keeps the original untouched and the doc pointing at the original
        doc.path = "/tmp/stage_a.pdf"; win.docs = {"/tmp/stage_a.pdf": doc}
        doc.execute(AddAnnot(0, {"type": "rect", "rect": (100, 100, 200, 160), "color": (1, 0, 0), "width": 2, "fill": None}))
        orig_size = os.path.getsize("/tmp/stage_a.pdf")
        check("document is modified", doc.modified)
        check("Save split button exists", hasattr(win.save_btn, "get_menu_model") and win.save_btn.get_menu_model().get_n_items() == 3)
        win._write_copy(dp, "/tmp/stage_a_copy.pdf"); pump(100)
        check("copy file written with the edit", len(list(pymupdf.open("/tmp/stage_a_copy.pdf")[0].annots())) == 1)
        check("original file untouched by the copy", os.path.getsize("/tmp/stage_a.pdf") == orig_size)
        check("document still points at the original", doc.path == "/tmp/stage_a.pdf")
        check("document still counted as modified after a copy", doc.modified)
        win.save_current(); pump(100)
        check("Save overwrites the original", len(list(pymupdf.open("/tmp/stage_a.pdf")[0].annots())) == 1 and not doc.modified)
        # ---- tab menu
        pane = win.pane1
        check("tab view has a context menu", pane.tab_view.get_menu_model() is not None and pane.tab_view.get_menu_model().get_n_items() == 2)
        page = pane.tab_view.get_selected_page()
        win._on_setup_menu(pane.tab_view, page, pane)
        copied = []
        orig_clip = win.get_clipboard
        win._tab_copy_path(); pump(50)
        # close + save original on a modified doc
        doc.execute(AddAnnot(0, {"type": "rect", "rect": (100, 200, 200, 260), "color": (0, 0, 1), "width": 2, "fill": None}))
        win.docs = {"/tmp/stage_a.pdf": doc}
        win.open_path("/tmp/sampleB.pdf"); pump(300)               # keep the window alive after the close
        pane.tab_view.set_selected_page(page); win._on_setup_menu(pane.tab_view, page, pane)
        n_tabs = pane.tab_view.get_n_pages()
        win._tab_close_save(); pump(400)
        check("close-and-save-original saved the file", len(list(pymupdf.open("/tmp/stage_a.pdf")[0].annots())) == 2)
        check("close-and-save-original closed the tab", pane.tab_view.get_n_pages() == n_tabs - 1)
        # close + save copy (no prompt for the discarded original edits)
        dpb = pane.current(); docb = dpb.doc
        docb.execute(AddAnnot(0, {"type": "rect", "rect": (100, 100, 200, 160), "color": (1, 0, 0), "width": 2, "fill": None}))
        pb = pane.tab_view.get_selected_page(); win._on_setup_menu(pane.tab_view, pb, pane)
        dirty_before = os.path.getsize("/tmp/sampleB.pdf")
        win._write_copy(dpb, "/tmp/sampleB_copy.pdf"); win._force_close.add(id(pb)); pane.tab_view.close_page(pb); pump(300)
        check("close-and-save-copy wrote the copy, left the original alone", os.path.getsize("/tmp/sampleB.pdf") == dirty_before and os.path.exists("/tmp/sampleB_copy.pdf"))
        # ---- link confirmation
        win.open_path("/tmp/sampleA.pdf"); pump(400)
        dp = win.current(); v = dp.view
        opened, copied = [], []
        v._open_uri = lambda u: opened.append(u)
        v._copy_text = lambda t, note="": copied.append(t)
        v._follow_link({"kind": pymupdf.LINK_URI, "uri": "https://example.org/x"}); pump(200)
        check("clicking a web link asks first", v._link_dialog is not None and opened == [])
        body = v._link_dialog.get_body()
        check("dialog says you are leaving Folio and shows the address", "leaving Folio" in body and "https://example.org/x" in body)
        v._link_dialog.emit("response", "cancel"); check("cancel opens nothing", opened == [])
        v._link_dialog.emit("response", "copy"); check("copy button copies the link", copied == ["https://example.org/x"])
        v._link_dialog.emit("response", "open"); check("open button opens it", opened == ["https://example.org/x"])
        # internal links jump without asking
        v._link_dialog = None
        v._follow_link({"kind": pymupdf.LINK_GOTO, "page": 5, "to": pymupdf.Point(0, 0)}); pump(150)
        check("internal links still jump straight away", v._link_dialog is None and v.current_page >= 4)
        # ---- theme CSS no longer paints popovers
        for key in themes.ORDER[1:]:
            css = themes.THEMES[key][2]
            check(f"theme {key}: popover background cleared", "popover.background" in css and "window.background" in css and ".background {{" not in css)
    except Exception:
        traceback.print_exc(); check("exception", False)
    finally:
        bad = [n for n, ok in results if not ok]
        print("\nSUMMARY:", len(results) - len(bad), "passed,", len(bad), "failed", bad)
        app.quit()
GLib.timeout_add(2500, lambda: (run(), False)[1])
app.run(["folio", "/tmp/sampleA.pdf"])
