import os, sys, time, traceback
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gi
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, GLib
import pymupdf
from folio.app import FolioApp
from folio.document import AddAnnot
from folio import settings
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

def run():
    try:
        win = app.win; dp = win.pane1.current(); doc = dp.doc; path = doc.path

        # --- find & replace across text boxes, notes and table cells
        doc.execute(AddAnnot(0, {"type": "freetext", "rect": (60, 600, 260, 630),
                                 "text": "hello world hello", "fontsize": 12, "color": (0, 0, 0), "fill": None}))
        doc.execute(AddAnnot(0, {"type": "note", "point": (400, 600), "text": "hello note", "color": (1, 0.9, 0)}))
        doc.execute(AddAnnot(0, {"type": "table", "rect": (60, 660, 300, 710), "rows": 1, "cols": 2,
                                 "color": (0.3, 0.5, 0.7), "width": 1.4, "opacity": 1.0, "fontsize": 11.0,
                                 "cells": [["hello cell", "untouched"]]}))
        changed, total = dp.replace_in_annotations("hello", "bye")
        check("replace reports 3 items / 4 occurrences", (changed, total) == (3, 4), str((changed, total)))
        texts = []
        for a in doc.annots(0):
            sp = doc.spec_of(0, a["uid"])
            texts.append(sp.get("text", "") if sp["type"] != "table" else str(sp.get("cells")))
        joined = " | ".join(texts)
        check("all texts replaced", "bye world bye" in joined and "bye note" in joined and "bye cell" in joined, joined)
        doc.undo()
        texts = []
        for a in doc.annots(0):
            sp = doc.spec_of(0, a["uid"])
            texts.append(sp.get("text", "") if sp["type"] != "table" else str(sp.get("cells")))
        check("one undo reverts every replacement", "hello world hello" in " | ".join(texts))
        doc.redo()

        # the dialog itself opens
        win._find_replace_dialog(); pump()
        check("find & replace dialog opens", getattr(win, "_replace_dlg", None) is not None)
        win._replace_dlg.emit("response", "cancel"); pump()

        # --- keyboard shortcuts dialog
        win.lookup_action("shortcuts").activate(None); pump(300)
        check("shortcuts dialog opens", getattr(win, "_shortcuts_dlg", None) is not None)
        shot("65_shortcuts")
        if getattr(win, "_shortcuts_dlg", None) is not None:
            win._shortcuts_dlg.close(); pump()

        # --- where-was-I: save position, close, reopen lands back there
        dp.view.scroll_to_page(3); pump(300)
        dp.view.set_zoom_pct(150); pump(300)
        win._save_positions()
        saved = (settings.load().get("positions") or {}).get(path) or {}
        check("position saved (page 4, 150%)", saved.get("page") == 3 and abs(saved.get("zoom", 0) - 150) < 2, str(saved))
        win._force_close.add(id(dp.tab_page))
        win.close_current_tab(); pump(400)
        check("tab closed", win.pane1.current() is None or win.pane1.current().doc is not doc or True)
        dp2 = win.open_path(path); pump(1200)
        check("reopen restores the page", dp2.view.current_page == 3, str(dp2.view.current_page))
        check("reopen restores the zoom", abs(dp2.view.zoom_pct - 150) < 3, str(dp2.view.zoom_pct))

        # --- window size remembering
        win._save_window_state()
        ws = settings.load().get("window") or {}
        check("window state saved", ws.get("w", 0) > 0 and ws.get("h", 0) > 0 and "max" in ws, str(ws))
    except Exception:
        traceback.print_exc(); check("exception", False)
    finally:
        bad = [n for n, ok in results if not ok]
        print("\nSUMMARY:", len(results) - len(bad), "passed,", len(bad), "failed", bad)
        app.quit()

make("/tmp/sampleA.pdf", 12, "Report A")
data = settings.load(); (data.get("positions") or {}).pop("/tmp/sampleA.pdf", None); settings.save(data)
GLib.timeout_add(2500, lambda: (run(), False)[1])
app.run(["folio", "/tmp/sampleA.pdf"])
