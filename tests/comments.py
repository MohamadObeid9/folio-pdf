"""Comment cards: author, dates, replies, thread delete, author setting."""
import os, sys, time, traceback
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gi
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, GLib
import pymupdf
from folio.app import FolioApp
from folio import document
from folio.document import AddAnnot
from folio.pageview import NoteViewer
app = FolioApp(); results = []
def check(n, c, extra=""):
    results.append((n, bool(c))); print(("PASS " if c else "FAIL ") + n, extra)
def pump(ms=120):
    end = time.time() + ms / 1000; ctx = GLib.MainContext.default()
    while time.time() < end:
        for _ in range(50):
            if not ctx.iteration(False): break
        time.sleep(.002)
def labels(w, out=None):
    out = [] if out is None else out
    c = w.get_first_child()
    while c:
        if isinstance(c, Gtk.Label): out.append(c.get_label())
        labels(c, out); c = c.get_next_sibling()
    return out
def shot(name):
    win = app.win; p = Gtk.WidgetPaintable.new(win); snap = Gtk.Snapshot(); p.snapshot(snap, win.get_width(), win.get_height())
    node = snap.to_node()
    if node is None: return
    win.get_native().get_renderer().render_texture(node, None).save_to_png(f"/tmp/shots/{name}.png")
def click(v, i, n):
    x, y = v._to_widget_rect(i, (n["rect"][0] + 5, n["rect"][1] + 5, n["rect"][0] + 5, n["rect"][1] + 5))[:2]
    v._drag_begin(None, x, y); v._drag_end(None, 0, 0); pump(200)
def run():
    try:
        win = app.win; dp = win.pane1.current(); v = dp.view; doc = dp.doc
        v.scroll_to_page(0); pump(150)
        check("default author is a real name", document.AUTHOR and document.AUTHOR != "Unknown", document.AUTHOR)
        app.set_author("Mo"); check("author can be changed", document.AUTHOR == "Mo")
        # a note made by someone else, like in the screenshot
        doc.execute(AddAnnot(0, {"type": "note", "point": (300, 250), "text": "Chap 1", "color": (1, .88, .1),
                                 "author": "Mo", "created": "D:20260104150300+02'00'", "modified": "D:20260104150300+02'00'"}))
        n = [a for a in doc.annots(0) if a["kind"] == "note"][0]
        click(v, 0, n)
        check("click opens the comment card", isinstance(v._editor, NoteViewer))
        L = labels(v._editor)
        check("card shows the author", "Mo" in L, str(L))
        check("card shows the creation date and time", any("1/4/26, 3:03 PM" in l for l in L))
        check("card shows the text", "Chap 1" in L)
        check("avatar shows the initial", "M" in L)
        shot("40_comment_card")
        # add a reply
        ed = v._editor; ed._start_reply(); pump(100)
        ed._rtv.get_buffer().set_text("Agreed, will fix."); ed._send(); pump(300)
        check("reply was added", len(doc.note_info(0, n["uid"])["replies"]) == 1)
        check("card re-opens with the reply", isinstance(v._editor, NoteViewer) and any("Agreed, will fix." in l for l in labels(v._editor)))
        check("reply carries the author", any(l.startswith("Mo ") for l in labels(v._editor)))
        shot("41_comment_reply")
        check("reply does not show as a second icon", len([a for a in doc.annots(0) if a["kind"] == "note" and not a["reply_to"]]) == 1)
        v._close_editor(False); pump(80)
        # new notes made in the app are stamped
        doc.execute(AddAnnot(0, {"type": "note", "point": (200, 400), "text": "fresh", "color": (1, .88, .1)}))
        m = [a for a in doc.annots(0) if a["kind"] == "note" and a["text"] == "fresh"][0]
        info = doc.note_info(0, m["uid"])
        check("new note is stamped with author + date", info["author"] == "Mo" and info["created"] is not None)
        # deleting the note takes its replies along, one undo brings both back
        v._select_annot(0, n); v.delete_selected(); pump(100)
        left = [a for a in doc.annots(0) if a["kind"] == "note"]
        check("delete removes the note and its reply", len(left) == 1 and left[0]["text"] == "fresh")
        doc.undo(); pump(100)
        check("one undo restores note + reply", len(doc.note_info(0, n["uid"])["replies"]) == 1 and doc.note_info(0, n["uid"])["author"] == "Mo")
        # saved file keeps everything
        out = "/tmp/comments_out.pdf"; doc.save(out)
        d2 = pymupdf.open(out); pg = d2[0]
        notes = [(a.info["title"], a.info["content"], bool(d2.xref_get_key(a.xref, "IRT")[0] == "xref")) for a in pg.annots() if a.type[0] == pymupdf.PDF_ANNOT_TEXT]
        check("saved file keeps authors and the reply link", ("Mo", "Chap 1", False) in notes and ("Mo", "Agreed, will fix.", True) in notes, str(notes))
    except Exception:
        traceback.print_exc(); check("exception", False)
    finally:
        bad = [n for n, ok in results if not ok]
        print("\nSUMMARY:", len(results) - len(bad), "passed,", len(bad), "failed", bad)
        app.quit()
GLib.timeout_add(2500, lambda: (run(), False)[1])
app.run(["folio", "/tmp/sampleA.pdf"])
