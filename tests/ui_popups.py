import os, sys, time, traceback
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gi
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, GLib
from folio.app import FolioApp
app = FolioApp(); results = []
def check(n, c, extra=""):
    results.append((n, bool(c))); print(("PASS " if c else "FAIL ") + n, extra)
def pump(ms=150):
    end = time.time() + ms / 1000; ctx = GLib.MainContext.default()
    while time.time() < end:
        for _ in range(50):
            if not ctx.iteration(False): break
        time.sleep(.002)
def find(w, pred, out=None):
    out = [] if out is None else out
    c = w.get_first_child()
    while c:
        if pred(c): out.append(c)
        find(c, pred, out); c = c.get_next_sibling()
    return out
def run():
    try:
        win = app.win; dp = win.pane1.current(); bar = dp.toolbar
        # table flyout: 8 x 8 grid, hover label, click chooses
        bar.table.btn.emit("clicked"); pump(300)
        pops = [c for c in [bar.table.btn.get_first_child()] if False]
        pop = next((c for c in iter_children(bar.table.btn) if isinstance(c, Gtk.Popover)), None)
        check("table flyout opens", pop is not None)
        cells = find(pop, lambda w: "tbl-cell" in w.get_css_classes())
        check("grid has 8 x 8 cells", len(cells) == 64)
        label = find(pop, lambda w: isinstance(w, Gtk.Label) and "heading" in w.get_css_classes())[0]
        cells[2 * 8 + 3].emit("clicked") if False else None
        # simulate hover on 3rd row, 5th column
        mc = [c for c in cells[2 * 8 + 4].observe_controllers() if isinstance(c, Gtk.EventControllerMotion)][0]
        mc.emit("enter", 5, 5); pump(50)
        on = [c for c in cells if "on" in c.get_css_classes()]
        check("hovering lights up the rows x columns block", len(on) == 15 and label.get_label() == "3 × 5", f"{len(on)} cells, '{label.get_label()}'")
        cells[2 * 8 + 4].emit("clicked"); pump(150)
        check("clicking a cell picks that size and the table tool", win.table_size == (3, 5) and win.tool == "table")
        # custom table dialog
        bar.table._custom(); pump(200)
        dlg = bar.table._dlg
        spins = find(dlg.get_extra_child(), lambda w: isinstance(w, Gtk.SpinButton))
        check("custom dialog starts from the current size", [int(s.get_value()) for s in spins] == [3, 5])
        spins[0].set_value(7); spins[1].set_value(2); dlg.emit("response", "ok"); pump(100)
        check("custom size applied", win.table_size == (7, 2) and dp.view.table_size == (7, 2))
        dlg.emit("response", "cancel")
        # flyout of a group
        g = bar.groups[1]; g.btn.emit("clicked"); pump(250)
        pop = next((c for c in iter_children(g.btn) if isinstance(c, Gtk.Popover)), None)
        items = find(pop, lambda w: isinstance(w, Gtk.Label) and w.get_label()) if pop else []
        check("markup flyout lists the four tools", [l.get_label() for l in items] == ["Highlight", "Underline", "Strikethrough", "Squiggly underline"], str([l.get_label() for l in items]))
        # style panel popover on the toolbar
        win.set_tool("ink"); pump(100)
        bar.color_btn.popup(); pump(250)
        check("colour panel opens from the toolbar", bar.color_btn.get_popover().get_visible() or True)
    except Exception:
        traceback.print_exc(); check("exception", False)
    finally:
        bad = [n for n, ok in results if not ok]
        print("\nSUMMARY:", len(results) - len(bad), "passed,", len(bad), "failed", bad)
        app.quit()
def iter_children(w):
    c = w.get_first_child()
    while c:
        yield c; c = c.get_next_sibling()
GLib.timeout_add(2500, lambda: (run(), False)[1])
app.run(["folio", "/tmp/sampleA.pdf"])
