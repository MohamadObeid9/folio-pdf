import os, sys, time, traceback
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import gi
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, GLib
from folio.app import FolioApp
from make_samples import make

app = FolioApp(); results = []
def check(n, c, extra=""):
    results.append((n, bool(c))); print(("PASS " if c else "FAIL ") + n, extra)
def pump(ms=150):
    end = time.time() + ms / 1000; ctx = GLib.MainContext.default()
    while time.time() < end:
        for _ in range(50):
            if not ctx.iteration(False): break
        time.sleep(.002)

def run():
    try:
        win = app.win
        check("starts on the document", win.stack.get_visible_child_name() == "main")
        check("a PDF is open", win.current() is not None)
        n_tabs = win.pane1.tab_view.get_n_pages()

        win.lookup_action("home").activate(None); pump(300)
        check("home shows the start page", win.stack.get_visible_child_name() == "welcome")
        check("open tabs are kept", win.pane1.tab_view.get_n_pages() == n_tabs)
        check("back button is offered", win.recent_view.back_btn.get_visible())
        check("home button disabled while already there", not win.home_btn.get_sensitive())

        win.show_documents(); pump(200)
        check("back returns to the open PDF", win.stack.get_visible_child_name() == "main"
              and win.current() is not None)

        win.show_home(); pump(200)
        win.open_path("/tmp/sampleB.pdf"); pump(500)
        check("opening a file leaves the start page", win.stack.get_visible_child_name() == "main")
        check("new file is the current tab", win.current() and win.current().doc.path.endswith("sampleB.pdf"))
    except Exception:
        traceback.print_exc(); check("exception", False)
    finally:
        bad = [n for n, ok in results if not ok]
        print("\nSUMMARY:", len(results) - len(bad), "passed,", len(bad), "failed", bad)
        app.quit()

make("/tmp/sampleA.pdf", 4, "Report A"); make("/tmp/sampleB.pdf", 3, "Report B")
GLib.timeout_add(2500, lambda: (run(), False)[1])
app.run(["folio", "/tmp/sampleA.pdf"])
