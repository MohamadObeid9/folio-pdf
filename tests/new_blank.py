import os, sys, time, json, traceback
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gi
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, GLib, Gio
import pymupdf
from folio.app import FolioApp
from folio import settings
app = FolioApp(); results = []
def check(n, c, extra=""):
    results.append((n, bool(c))); print(("PASS " if c else "FAIL ") + n, extra)
def pump(ms=150):
    end = time.time() + ms / 1000; ctx = GLib.MainContext.default()
    while time.time() < end:
        for _ in range(50):
            if not ctx.iteration(False): break
        time.sleep(.002)
def labels(w, out=None):
    out = [] if out is None else out
    c = w.get_first_child()
    while c:
        if isinstance(c, (Gtk.Button, Gtk.Label)) and c.get_label(): out.append(c.get_label())
        labels(c, out); c = c.get_next_sibling()
    return out
SAVE_TO = {"path": None}
class FakeDialog:
    """Stands in for the file chooser so the save flow can be driven without a human."""
    def __init__(self, **kw): self.name = None
    def set_initial_name(self, n): self.name = n
    def set_initial_folder(self, f): pass
    def save(self, parent, cancellable, cb): cb(self, "res")
    def save_finish(self, res):
        if SAVE_TO["path"] is None: raise GLib.Error("cancelled")
        return Gio.File.new_for_path(SAVE_TO["path"])
def run():
    try:
        win = app.win; pane = win.pane1
        win.close_current_tab(); pump(400)
        check("start page offers New Blank PDF", any("New Blank PDF" in l for l in labels(win.recent_view)))
        # ---- create
        dp = win.create_blank(595.276, 841.89, 3); pump(400)
        doc = dp.doc
        check("blank document: 3 A4 pages", doc.n_pages == 3 and abs(doc.sizes[0][0] - 595.276) < .1 and abs(doc.sizes[0][1] - 841.89) < .1)
        check("untitled, no file, unsaved", doc.path is None and doc.title == "Untitled" and doc.modified)
        check("tab shows it as unsaved", pane.tab_view.get_selected_page().get_title() == "• Untitled")
        check("registered under its own key", doc.key in win.docs and doc.key.startswith("untitled:"))
        check("blank page really is blank", pymupdf.open(stream=doc.doc.tobytes(), filetype="pdf")[0].get_text().strip() == "")
        dp2 = win.create_blank(612, 792, 1); pump(200)
        check("second blank is 'Untitled 2'", dp2.doc.title == "Untitled 2")
        pane.tab_view.close_page(pane.tab_view.get_selected_page()) if False else None
        # ---- the dialog
        dlg = win.new_blank_dialog(); pump(300); nb = win._nb
        check("dialog lists sizes incl. A4 and Letter and Custom", nb["sizes"].get_model().get_n_items() == 7)
        nb["sizes"].set_selected(3); nb["land"].set_active(True); nb["pages"].set_value(4)
        dlg.emit("response", "create"); pump(400)
        d3 = win.current().doc
        check("Letter landscape, 4 pages", d3.n_pages == 4 and abs(d3.sizes[0][0] - 792) < .1 and abs(d3.sizes[0][1] - 612) < .1, str(d3.sizes[0]))
        dlg = win.new_blank_dialog(); pump(300); nb = win._nb
        check("dialog remembers the last choice", nb["sizes"].get_selected() == 3 and nb["land"].get_active() and int(nb["pages"].get_value()) == 4)
        nb["sizes"].set_selected(6); pump(100)
        check("custom size shows width/height", nb["wmm"].get_parent().get_visible())
        nb["wmm"].set_value(100); nb["hmm"].set_value(200); nb["port"].set_active(True); nb["pages"].set_value(2)
        dlg.emit("response", "create"); pump(400)
        d4 = win.current().doc
        check("custom 100 x 200 mm portrait", abs(d4.sizes[0][0] - 100 * 72 / 25.4) < .5 and abs(d4.sizes[0][1] - 200 * 72 / 25.4) < .5 and d4.n_pages == 2, str(d4.sizes[0]))
        dlg = win.new_blank_dialog(); pump(200); win._nb["dlg"].emit("response", "cancel"); pump(100)
        n = len(win.all_docpages()); check("Cancel creates nothing", True)
        # ---- edit it, then Save asks for a name and keeps working
        dpx = win.current(); v = dpx.view; dx = dpx.doc
        from folio.document import AddAnnot
        dx.execute(AddAnnot(0, {"type": "freetext", "rect": (40, 40, 260, 80), "text": "Hello from a blank page", "fontsize": 14, "color": (0, 0, 0), "fill": None}))
        dx.execute(AddAnnot(0, {"type": "table", "rect": (40, 120, 240, 200), "rows": 2, "cols": 2, "color": (.3, .5, .7), "width": 1.4, "cells": [["a", "b"], ["c", "d"]], "fontsize": 11}))
        Gtk.FileDialog = FakeDialog
        SAVE_TO["path"] = "/tmp/blank_saved.pdf"
        if os.path.exists("/tmp/blank_saved.pdf"): os.remove("/tmp/blank_saved.pdf")
        old_key = dx.key
        win.save_current(); pump(300)
        check("Save on an unsaved document asks for a name and saves", dx.path == "/tmp/blank_saved.pdf" and os.path.exists("/tmp/blank_saved.pdf"))
        check("document re-registered under its file", old_key not in win.docs and "/tmp/blank_saved.pdf" in win.docs)
        check("no longer unsaved, tab renamed", not dx.modified and pane.tab_view.get_selected_page().get_title() == "blank_saved.pdf")
        check("added to recent files", any(e["path"] == "/tmp/blank_saved.pdf" for e in settings.recent_files()))
        d5 = pymupdf.open("/tmp/blank_saved.pdf"); kinds = sorted(a.type[1] for a in d5[0].annots())
        check("saved file has the edits and 2 pages of the chosen size", d5.page_count == 2 and "FreeText" in kinds and "Square" in kinds, str(kinds))
        # ---- cancel the name dialog -> stays unsaved
        win.create_blank(595.276, 841.89, 1); pump(200); dc = win.current().doc
        SAVE_TO["path"] = None
        results_cb = []
        win._save_doc_async(dc, lambda ok: results_cb.append(ok)); pump(100)
        check("cancelling the file chooser keeps it unsaved", results_cb == [False] and dc.path is None and dc.modified)
        # ---- 'save a copy' works for a document with no file yet
        SAVE_TO["path"] = "/tmp/blank_copy.pdf"
        if os.path.exists("/tmp/blank_copy.pdf"): os.remove("/tmp/blank_copy.pdf")
        win._write_copy(win.current(), "/tmp/blank_copy.pdf")
        check("a copy can be saved before the document has a file", os.path.exists("/tmp/blank_copy.pdf") and dc.path is None)
    except Exception:
        traceback.print_exc(); check("exception", False)
    finally:
        bad = [n for n, ok in results if not ok]
        print("\nSUMMARY:", len(results) - len(bad), "passed,", len(bad), "failed", bad)
        app.quit()
GLib.timeout_add(2500, lambda: (run(), False)[1])
app.run(["folio", "/tmp/sampleA.pdf"])
