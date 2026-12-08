import os, sys, time, json, traceback
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gi
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1"); gi.require_version("Gdk", "4.0")
from gi.repository import Gtk, Adw, GLib, Gio
from folio.app import FolioApp
from folio import themes
from folio.document import AddAnnot
from demo_doc import make_demo
mode = sys.argv[1] if len(sys.argv) > 1 else "switch"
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
    win = app.win; p = Gtk.WidgetPaintable.new(win); snap = Gtk.Snapshot(); p.snapshot(snap, win.get_width(), win.get_height())
    node = snap.to_node()
    if node is None: return
    os.makedirs("/tmp/themes", exist_ok=True)
    win.get_native().get_renderer().render_texture(node, None).save_to_png(f"/tmp/themes/{name}.png")
def run():
    try:
        win = app.win; mgr = Adw.StyleManager.get_default()
        cfg = os.path.join(os.environ["XDG_CONFIG_HOME"], "folio", "settings.json")
        if mode == "persist":
            check("saved theme is restored on startup", app.theme == "citrus", app.theme)
            check("restored theme is applied (light scheme forced)", mgr.get_color_scheme() == Adw.ColorScheme.FORCE_LIGHT and app._theme_provider is not None)
            check("menu radio shows the restored theme", win.a_theme.get_state().get_string() == "citrus")
            return
        check("starts on the default theme", app.theme == "default" and app._theme_provider is None)
        # menu contains all five choices
        menu = win.header.get_first_child()  # not needed; check action + labels instead
        check("five themes offered", themes.ORDER == ["default", "aurora", "citrus", "ocean", "mint"], str(themes.ORDER))
        dp = win.pane1.current(); v = dp.view; doc = dp.doc
        v.set_zoom_pct(86); v.scroll_to_page(0); pump(300)
        words = doc.words(0); find = lambda w: next(k for k, x in enumerate(words) if x[4].startswith(w))
        doc.execute(AddAnnot(0, {"type": "highlight", "quads": [tuple(words[find("Retention")][:4])], "color": (1, .89, .2), "opacity": .45}))
        doc.execute(AddAnnot(0, {"type": "note", "point": (505, 330), "text": "Great result", "color": (1, .88, .1)}))
        doc.execute(AddAnnot(0, {"type": "arrow", "p0": (330, 560), "p1": (420, 510), "color": (.9, .2, .3), "width": 2.2}))
        doc.execute(AddAnnot(0, {"type": "rect", "rect": (205, 318, 360, 404), "color": (.9, .2, .3), "width": 1.8, "fill": None}))
        win.set_tool("select"); pump(500)
        k0 = find("Revenue"); v._sel = (0, k0, k0 + 9); v._update_sel_groups(); pump(500)
        shot("00_default")
        for key in themes.ORDER[1:]:
            win.lookup_action("theme").change_state(GLib.Variant.new_string(key)); pump(900); v.queue_draw(); pump(300)
            scheme = mgr.get_color_scheme()
            want = Adw.ColorScheme.FORCE_DARK if themes.THEMES[key][1] == "dark" else Adw.ColorScheme.FORCE_LIGHT
            check(f"theme '{key}' applies", app.theme == key and scheme == want and app._theme_provider is not None)
            check(f"theme '{key}' saved", json.load(open(cfg)).get("theme") == key)
            shot(f"theme_{key}")
        win.lookup_action("theme").change_state(GLib.Variant.new_string("default")); pump(300)
        check("back to default removes the theme", app._theme_provider is None and mgr.get_color_scheme() == Adw.ColorScheme.DEFAULT)
        win.lookup_action("theme").change_state(GLib.Variant.new_string("citrus")); pump(300)
    except Exception:
        traceback.print_exc(); check("exception", False)
    finally:
        bad = [n for n, ok in results if not ok]
        print("\nSUMMARY:", len(results) - len(bad), "passed,", len(bad), "failed", bad)
        app.quit()
make_demo("/tmp/demo_report.pdf")
GLib.timeout_add(3000, lambda: (run(), False)[1])
app.run(["folio", "/tmp/demo_report.pdf"])
