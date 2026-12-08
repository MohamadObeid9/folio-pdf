import os, sys, time, traceback
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gi
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1"); gi.require_version("Gdk", "4.0")
from gi.repository import Gtk, Adw, GLib, Gdk
from folio.app import FolioApp
from folio.document import AddAnnot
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
    os.makedirs("/tmp/modes", exist_ok=True)
    win.get_native().get_renderer().render_texture(node, None).save_to_png(f"/tmp/modes/{name}.png")
class Ctl:
    def __init__(s, st=0): s.st = st
    def get_current_event_state(s): return s.st
def run():
    try:
        win = app.win; dp = win.pane1.current(); v = dp.view; doc = dp.doc
        n = doc.n_pages
        win.a_sidebar.change_state(GLib.Variant.new_boolean(False)); pump(200)
        v.set_zoom_pct(60); pump(300)
        check("starts in continuous mode", v.view_mode == "continuous")
        # ---- facing (two pages, continuous)
        win.lookup_action("view-mode").change_state(GLib.Variant.new_string("facing")); pump(400)
        check("facing: pages 0 and 1 share a row", abs(v._tops[0] - v._tops[1]) < 0.5 and v._lefts[1] > v._lefts[0])
        check("facing: next pair is lower down", v._tops[2] > v._tops[0] + 100)
        check("facing: rows of two", v._rows[0] == [0, 1] and v._rows[-1] == [n - 2, n - 1], str(v._rows[:2]))
        cx = v._lefts[1] + 30 - v._hadj.get_value(); cy = v._tops[1] - v._vadj.get_value() + 40
        hit = v._page_at(cx, cy); check("facing: click on the right page resolves to page 1", hit and hit[0] == 1, str(hit and hit[0]))
        cx = v._lefts[0] + 30 - v._hadj.get_value(); hit = v._page_at(cx, cy); check("facing: click on the left page resolves to page 0", hit and hit[0] == 0)
        gx = (v._lefts[0] + 595 * v.zoom / 72 * 72 / 72 * 0 + v._lefts[1]) / 2   # not asserted, gap click
        shot("facing")
        # cover page alone
        win.lookup_action("view-cover").change_state(GLib.Variant.new_boolean(True)); pump(300)
        check("cover option: first page alone, then pairs", v._rows[0] == [0] and v._rows[1] == [1, 2], str(v._rows[:2]))
        shot("facing_cover")
        win.lookup_action("view-cover").change_state(GLib.Variant.new_boolean(False)); pump(200)
        # ---- single page
        win.lookup_action("view-mode").change_state(GLib.Variant.new_string("single")); pump(400)
        check("single: only the current page is laid out", v._vis == (0, 0), str(v._vis))
        check("single: content is one page tall", v._ch < 1300, f"{v._ch:.0f}px")
        shot("single")
        check("single: next page via step", v.step_row(1) and v.current_page == 1 and v._vis == (1, 1))
        v.scroll_to_page(7); pump(150)
        check("single: scroll_to_page jumps to that page", v.current_page == 7 and v._vis == (7, 7))
        # wheel at the bottom flips to the next page
        v._vadj.set_value(v._vadj.get_upper() - v._vadj.get_page_size()); pump(50)
        v._nav_until = 0
        r = v._scroll(Ctl(0), 0, 1); pump(100)
        check("single: wheel at the bottom turns the page", r is True and v.current_page == 8, f"page {v.current_page}")
        v._nav_until = 0
        r = v._scroll(Ctl(0), 0, -1); pump(100)
        check("single: wheel at the top goes back and lands at the bottom of the previous page",
              v.current_page == 7 and v._vadj.get_value() >= v._vadj.get_upper() - v._vadj.get_page_size() - 1)
        # momentum right after a flip is swallowed (does not skip pages)
        v._nav_until = 0; v._vadj.set_value(v._vadj.get_upper() - v._vadj.get_page_size()); pump(30)
        v._scroll(Ctl(0), 0, 1); before = v.current_page; v._scroll(Ctl(0), 0, 1); v._scroll(Ctl(0), 0, 1)
        check("single: leftover wheel momentum does not skip pages", v.current_page == before)
        # keys
        v._nav_until = 0; v.scroll_to_page(3); pump(80)
        check("single: Right arrow goes to the next page when nothing to scroll sideways", v.key_nav(Gdk.KEY_Right, 0) is True and v.current_page == 4)
        check("single: Left arrow goes back", v.key_nav(Gdk.KEY_Left, 0) is True and v.current_page == 3)
        v.key_nav(Gdk.KEY_End, Gdk.ModifierType.CONTROL_MASK); check("single: Ctrl+End = last page", v.current_page == n - 1)
        v.key_nav(Gdk.KEY_Home, Gdk.ModifierType.CONTROL_MASK); check("single: Ctrl+Home = first page", v.current_page == 0)
        check("no stepping past the ends", v.step_row(-1) is False)
        # annotations still work on the visible page
        v.scroll_to_page(2); pump(100); win.set_tool("rect"); pump(50)
        a = v._to_widget_rect(2, (100, 300, 100, 300))[:2]; b = v._to_widget_rect(2, (260, 380, 260, 380))[:2]
        v._drag_begin(None, *a); v._drag_update(None, b[0] - a[0], b[1] - a[1]); v._drag_end(None, b[0] - a[0], b[1] - a[1]); pump(100)
        check("single: drawing on the visible page works", any(x["kind"] == "rect" for x in doc.annots(2)))
        win.set_tool("select")
        # ---- facing-single (one spread at a time)
        win.lookup_action("view-mode").change_state(GLib.Variant.new_string("facing-single")); pump(400)
        check("spread: shows two pages side by side", v._vis[1] - v._vis[0] == 1 and v._lefts[v._vis[1]] > v._lefts[v._vis[0]], str(v._vis))
        shot("spread")
        v.step_row(1); pump(100); check("spread: next spread", v._vis == (4, 5) or v._vis[0] in (4, 3), str(v._vis))
        # fit page / fit width in this mode
        v.fit_page(); pump(300); check("spread: fit page makes the spread fit the window", v._ch <= v._H + 2 and v._cw <= v._W + 2, f"{v._ch:.0f}/{v._H} {v._cw:.0f}/{v._W}")
        v.fit_width(); pump(300); check("spread: fit width fills the width", abs(v._cw - v._W) < 3, f"{v._cw:.0f}/{v._W}")
        # ---- back to continuous, page is kept
        v.scroll_to_page(5); pump(100)
        win.lookup_action("view-mode").change_state(GLib.Variant.new_string("continuous")); pump(400)
        check("continuous: all pages laid out again and page kept", v._vis == (0, n - 1) and abs(v.current_page - 5) <= 1, f"page {v.current_page}")
        # search jumps across pages in single mode
        win.lookup_action("view-mode").change_state(GLib.Variant.new_string("single")); pump(300)
        v.scroll_to_page(0); doc2 = doc
        v.set_search_hits({9: [(50, 60, 120, 80)]}); v.goto_hit(first=True); pump(150)
        check("single: search result on another page switches to that page", v.current_page == 9, f"page {v.current_page}")
        # preference is remembered
        import json
        cfg = json.load(open(os.path.join(os.environ["XDG_CONFIG_HOME"], "folio", "settings.json")))
        check("view mode saved in settings", cfg.get("view_mode") == "single")
        win.lookup_action("view-mode").change_state(GLib.Variant.new_string("continuous")); pump(200)
    except Exception:
        traceback.print_exc(); check("exception", False)
    finally:
        bad = [n for n, ok in results if not ok]
        print("\nSUMMARY:", len(results) - len(bad), "passed,", len(bad), "failed", bad)
        app.quit()
GLib.timeout_add(2500, lambda: (run(), False)[1])
app.run(["folio", "/tmp/sampleA.pdf"])
