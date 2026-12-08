import os, sys, time, traceback
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gi
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, GLib
from folio.app import FolioApp
import pymupdf
app = FolioApp(); results = []
def check(n, c, extra=""):
    results.append((n, bool(c))); print(("PASS " if c else "FAIL ") + n, extra)
def pump(ms=150):
    end = time.time() + ms / 1000; ctx = GLib.MainContext.default()
    while time.time() < end:
        for _ in range(50):
            if not ctx.iteration(False): break
        time.sleep(.003)
def shot(name):
    win = app.win; p = Gtk.WidgetPaintable.new(win); snap = Gtk.Snapshot()
    p.snapshot(snap, win.get_width(), win.get_height())
    node = snap.to_node()
    if node is None:
        return
    win.get_native().get_renderer().render_texture(node, None).save_to_png(f"/tmp/shots/{name}.png")
def drag(v, x0, y0, x1, y1):
    v._drag_begin(None, x0, y0); v._drag_update(None, x1 - x0, y1 - y0); v._drag_end(None, x1 - x0, y1 - y0)
def wpt(v, page, px, py):
    x, y, w, h = v._to_widget_rect(page, (px, py, px, py)); return x, y
def run():
    try:
        win = app.win; dp = win.pane1.current(); v = dp.view; doc = dp.doc; bar = dp.toolbar
        check("toolbar is on screen at the left", bar.get_visible() and bar.get_halign() == Gtk.Align.START)
        # group buttons switch tools
        g_draw = bar.groups[2]
        g_draw.btn.emit("clicked"); pump(100)
        check("clicking a group selects its current tool", win.tool == "ink" and g_draw.btn.get_active())
        g_draw._choose("arrow", Gtk.Popover()); pump(50)
        check("flyout choice switches tool and group icon", win.tool == "arrow" and g_draw.current == "arrow")
        check("other buttons deselect", not bar.singles["select"].get_active() and not bar.groups[1].btn.get_active())
        v.scroll_to_page(0); pump(100)
        # arrow + line
        a = wpt(v, 0, 100, 450); b = wpt(v, 0, 300, 520)
        drag(v, *a, *b); pump(80)
        check("arrow tool adds an arrow annotation", any(x["kind"] == "line" for x in doc.annots(0)))
        uid = [x for x in doc.annots(0) if x["kind"] == "line"][0]["uid"]
        check("arrow reads back as an arrow", doc.spec_of(0, uid)["type"] == "arrow")
        win.set_tool("line"); drag(v, *wpt(v, 0, 100, 560), *wpt(v, 0, 300, 560)); pump(80)
        specs = [doc.spec_of(0, x["uid"])["type"] for x in doc.annots(0) if x["kind"] == "line"]
        check("line tool adds a plain line", sorted(specs) == ["arrow", "line"], str(specs))
        # squiggly markup
        win.set_tool("squiggly"); pump(50)
        x0, y0 = wpt(v, 0, 52, 208); x1, y1 = wpt(v, 0, 300, 208)
        drag(v, x0, y0, x1, y1); pump(80)
        check("squiggly underline added", any(x["kind"] == "squiggly" for x in doc.annots(0)))
        # move a line with select
        win.set_tool("select"); pump(50)
        ln = [x for x in doc.annots(0) if x["kind"] == "line"][0]
        cx = (ln["rect"][0] + ln["rect"][2]) / 2; cy = (ln["rect"][1] + ln["rect"][3]) / 2
        sx, sy = wpt(v, 0, cx, cy)
        before = doc.spec_of(0, ln["uid"])
        drag(v, sx, sy, sx + 30, sy + 20); pump(100)
        after = doc.spec_of(0, ln["uid"])
        check("line can be moved", abs(after["p0"][0] - before["p0"][0]) > 5 and after["type"] == before["type"])
        # recolor selected
        v.recolor_selected((0.2, 0.5, 1.0)); pump(50)
        check("selected annotation recolors", abs(doc.spec_of(0, ln["uid"])["color"][2] - 1.0) < 0.01)
        # hand tool pans
        win.set_tool("hand"); pump(50)
        v0 = v._vadj.get_value()
        drag(v, 400, 400, 400, 300); pump(50)
        check("hand tool drags the page", v._vadj.get_value() > v0 + 50, f"{v0:.0f}->{v._vadj.get_value():.0f}")
        check("hand tool does not annotate", len(doc.annots(0)) == 3, str(len(doc.annots(0))))
        # save + reload
        out = "/tmp/toolbar_out.pdf"; doc.save(out)
        kinds = sorted(a.type[1] for a in pymupdf.open(out)[0].annots())
        check("saved with Line + Squiggly", kinds.count("Line") == 2 and "Squiggly" in kinds, str(kinds))
        # two panes -> each has its own toolbar and they stay in sync
        win.a_split.change_state(GLib.Variant.new_boolean(True)); pump(400)
        bars = [d.toolbar for d in win.all_docpages()]
        win.set_tool("rect"); pump(50)
        check("split view: both toolbars follow the active tool", len(bars) == 2 and all(b.groups[2].btn.get_active() for b in bars))
        # colour popover swatch changes the colour for the tool
        win.set_style("rect", color=(0.0, 0.8, 0.1)); pump(50)
        check("colour choice applies", win.styles["rect"]["color"] == (0.0, 0.8, 0.1))
        win.set_tool("select"); pump(300); shot("30_toolbar"); win.set_tool("highlight"); pump(300); shot("31_toolbar_hl")
        check("window opens maximized", win.is_maximized())
    except Exception:
        traceback.print_exc(); check("exception", False)
    finally:
        bad = [n for n, ok in results if not ok]
        print("\nSUMMARY:", len(results) - len(bad), "passed,", len(bad), "failed", bad)
        app.quit()
GLib.timeout_add(2500, lambda: (run(), False)[1])
app.run(["folio", "/tmp/sampleA.pdf"])
