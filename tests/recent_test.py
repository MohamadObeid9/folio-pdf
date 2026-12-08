import os, sys, time, json, traceback
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gi
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, GLib
from folio.app import FolioApp
from folio import settings
from demo_doc import make_demo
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
    win.get_native().get_renderer().render_texture(node, None).save_to_png(f"/tmp/shots/{name}.png")
def run():
    try:
        win = app.win
        # one document is open from the command line -> close it to get the start page
        win.close_current_tab(); pump(400)
        check("start page is shown when nothing is open", win.stack.get_visible_child_name() == "welcome")
        rv = win.recent_view
        check("recent list shows the files", rv.count == 5 and rv.stack.get_visible_child_name() == "recent", str(rv.count))
        paths = [c.get_child().path for c in iter(lambda: None, 1)] if False else []
        child = rv.flow.get_first_child(); order = []
        while child:
            order.append(child.get_child().path); child = child.get_next_sibling()
        check("newest first", order[0].endswith("sampleA.pdf") and order[1].endswith("demo_budget.pdf"), str([os.path.basename(p) for p in order]))
        pump(1200)
        card = rv.flow.get_first_child().get_next_sibling().get_child()   # 2nd card = demo_budget
        check("first-page preview rendered", card.pic.get_paintable() is not None)
        shot("50_recent")
        # missing files are dropped from the list
        check("deleted files are not listed", all(os.path.exists(p) for p in order))
        # opening a card opens the file and moves it to the top
        card.emit("clicked"); pump(500)
        check("clicking a card opens that file", win.current() is not None and win.current().doc.path.endswith("demo_budget.pdf"))
        check("main view replaces the start page", win.stack.get_visible_child_name() == "main")
        data = settings.load()
        check("opened file stays first in the saved list", data["recent"][0]["path"].endswith("demo_budget.pdf"))
        # clear list -> empty invitation
        win.close_current_tab(); pump(400)
        settings.recent_clear(); rv.refresh()
        check("cleared list shows the plain Open a PDF page", rv.stack.get_visible_child_name() == "empty")
        # opening a file that vanished
        settings.recent_add("/tmp/definitely_gone.pdf"); rv.refresh()
        check("vanished file is not shown", rv.count == 0)
    except Exception:
        traceback.print_exc(); check("exception", False)
    finally:
        bad = [n for n, ok in results if not ok]
        print("\nSUMMARY:", len(results) - len(bad), "passed,", len(bad), "failed", bad)
        app.quit()
make_demo("/tmp/demo_report.pdf"); make_demo("/tmp/demo_budget.pdf", "Budget Plan 2027", "Finance  |  Draft v3")
cfg = os.path.join(os.environ["XDG_CONFIG_HOME"], "folio"); os.makedirs(cfg, exist_ok=True)
now = int(time.time())
json.dump({"recent": [
    {"path": "/tmp/demo_budget.pdf", "opened": now - 300},
    {"path": "/tmp/demo_report.pdf", "opened": now - 7200},
    {"path": "/tmp/sampleB.pdf", "opened": now - 86400 * 2},
    {"path": "/tmp/landscape.pdf", "opened": now - 86400 * 40},
    {"path": "/tmp/gone_forever.pdf", "opened": now - 10},
]}, open(os.path.join(cfg, "settings.json"), "w"))
GLib.timeout_add(2500, lambda: (run(), False)[1])
app.run(["folio", "/tmp/sampleA.pdf"])
