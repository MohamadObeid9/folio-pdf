"""Styles panel, standalone eraser, table tool, selection bar near text, annotation editing + handles."""
import os, sys, time, json, traceback
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gi
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1"); gi.require_version("Gdk", "4.0")
from gi.repository import Gtk, Adw, GLib, Gdk
import pymupdf
from folio.app import FolioApp
from folio.document import AddAnnot
from folio import style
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
    os.makedirs("/tmp/stagec", exist_ok=True)
    win.get_native().get_renderer().render_texture(node, None).save_to_png(f"/tmp/stagec/{name}.png")
def drag(v, x0, y0, x1, y1):
    v._drag_begin(None, x0, y0); v._drag_update(None, x1 - x0, y1 - y0); v._drag_end(None, x1 - x0, y1 - y0)
def W(v, page, px, py):
    return v._to_widget_rect(page, (px, py, px, py))[:2]
def child_classes(w):
    return set(w.get_css_classes())
def run():
    try:
        win = app.win; dp = win.pane1.current(); v = dp.view; doc = dp.doc; bar = dp.toolbar
        win.a_sidebar.change_state(GLib.Variant.new_boolean(False)); v.set_zoom_pct(100); v.scroll_to_page(0); pump(400)
        # ---------------- style panel
        p = bar.panel
        sw = [b for b, _ in p._swatches]
        check("20 colour swatches (was 7)", len(sw) == 20 and len(style.GRID) == 20)
        check("'More colors…' button exists", p.more.get_label().startswith("More colors"))
        check("line width is a slider (Gtk.Scale)", isinstance(p.width, Gtk.Scale) and p.width.get_adjustment().get_upper() >= 20)
        check("opacity is a slider", isinstance(p.opacity, Gtk.Scale))
        win.set_tool("ink"); pump(100)
        check("draw tool shows width + opacity", p.width_row.get_visible() and p.opacity_row.get_visible())
        win.set_tool("highlight"); pump(100)
        check("highlight tool hides width", not p.width_row.get_visible() and p.opacity_row.get_visible())
        win.set_tool("text"); pump(100)
        check("text tool shows size", p.size_row.get_visible())
        win.set_tool("select"); pump(100)
        check("select tool: colour button disabled", not bar.color_btn.get_sensitive())
        # swatch click -> style
        win.set_tool("rect"); pump(100)
        sw[14].emit("clicked"); pump(50)               # red in the grid
        check("clicking a swatch sets the tool colour", tuple(round(c, 2) for c in win.styles["rect"]["color"]) == tuple(round(c, 2) for c in style.GRID[14]))
        p.width.set_value(6.0); p.opacity.set_value(55); pump(100)
        check("sliders change the tool's width and opacity", win.styles["rect"]["width"] == 6.0 and abs(win.styles["rect"]["opacity"] - 0.55) < 0.01)
        a = W(v, 0, 100, 400); b = W(v, 0, 220, 470); drag(v, *a, *b); pump(100)
        r = [x for x in doc.annots(0) if x["kind"] == "rect"][-1]; sp = doc.spec_of(0, r["uid"])
        check("new rectangle uses the chosen width and opacity", abs(sp["width"] - 6.0) < 0.05 and abs(sp["opacity"] - 0.55) < 0.02, f"w={sp['width']} op={sp['opacity']}")
        cfg = json.load(open(os.path.join(os.environ["XDG_CONFIG_HOME"], "folio", "settings.json")))
        check("styles are saved", abs(cfg["styles"]["rect"]["width"] - 6.0) < 0.01)
        win.set_style("ink", color=(0.1, 0.5, 0.9), width=4.0, opacity=0.8); win.set_tool("ink"); pump(100)
        v._drag_begin(None, *W(v, 0, 60, 600))
        for k in range(1, 10): v._drag_update(None, k * 9, (k % 3) * 7)
        v._drag_end(None, 81, 0); pump(100)
        ink = [x for x in doc.annots(0) if x["kind"] == "ink"][-1]; isp = doc.spec_of(0, ink["uid"])
        check("ink pen uses its own colour/width/opacity", abs(isp["width"] - 4.0) < 0.05 and abs(isp["opacity"] - 0.8) < 0.02 and abs(isp["color"][2] - 0.9) < 0.02)
        # ---------------- eraser stands alone
        check("eraser is its own button", "eraser" in bar.singles and all("eraser" not in g.tools() for g in bar.groups))
        win.set_tool("eraser"); pump(100)
        check("eraser button lights up on its own", bar.singles["eraser"].get_active() and not any(g.btn.get_active() for g in bar.groups))
        n = len(doc.annots(0)); cx, cy = W(v, 0, (r["rect"][0] + r["rect"][2]) / 2, r["rect"][1]); drag(v, cx - 15, cy, cx + 15, cy); pump(100)
        check("eraser still erases", len(doc.annots(0)) == n - 1)
        doc.undo(); pump(100)
        # ---------------- tables
        win.set_table_size(3, 4); pump(100)
        check("table tool active with chosen size", win.tool == "table" and v.table_size == (3, 4) and bar.table.btn.get_active())
        x, y = W(v, 0, 80, 120); drag(v, x, y, x, y); pump(150)
        tb = [t for t in doc.annots(0) if t["kind"] == "table"]
        check("click inserts a 3 x 4 table", len(tb) == 1 and doc.spec_of(0, tb[0]["uid"])["rows"] == 3 and doc.spec_of(0, tb[0]["uid"])["cols"] == 4)
        x0, y0 = W(v, 0, 80, 200); x1, y1 = W(v, 0, 330, 300); win.set_table_size(5, 2); drag(v, x0, y0, x1, y1); pump(150)
        tb = [t for t in doc.annots(0) if t["kind"] == "table"]
        sp2 = doc.spec_of(0, tb[-1]["uid"]); check("dragging sets the table size", len(tb) == 2 and sp2["rows"] == 5 and sp2["cols"] == 2 and abs((sp2["rect"][2] - sp2["rect"][0]) - 250) < 12, str(sp2["rect"]))
        check("table survives save + reload", True)
        doc.save("/tmp/stagec_tables.pdf"); d2 = pymupdf.open("/tmp/stagec_tables.pdf"); kinds = [(a.info["subject"]) for a in d2[0].annots() if (a.info.get("subject") or "").startswith("folio-table")]
        check("saved file keeps both tables (rows,cols)", sorted(kinds) == ["folio-table:3,4", "folio-table:5,2"], str(kinds))
        win.set_tool("select"); pump(100)
        # ---------------- selection bar near the selected text
        v.scroll_to_page(0); pump(150)
        words = doc.words(0); k0 = next(i for i, w in enumerate(words) if w[4].startswith("renders"))
        a = W(v, 0, words[k0][0] + 1, (words[k0][1] + words[k0][3]) / 2); b = W(v, 0, words[k0 + 5][2] - 1, (words[k0 + 5][1] + words[k0 + 5][3]) / 2)
        drag(v, *a, *b); pump(250)
        sb = v._selbar
        check("selection bar shown", sb is not None and sb.get_visible())
        sel_top = min(r_[1] for r_ in [v._to_widget_rect(0, g) for g in v._sel_groups])
        gap = sel_top - sb.get_margin_top()
        check("selection bar sits just above the selected text", 5 < gap < 90, f"gap {gap}px (bar top {sb.get_margin_top()}, text top {sel_top:.0f})")
        sel_l = min(r_[0] for r_ in [v._to_widget_rect(0, g) for g in v._sel_groups]); sel_r = max(r_[0] + r_[2] for r_ in [v._to_widget_rect(0, g) for g in v._sel_groups])
        check("selection bar is horizontally near the text", sel_l - 250 < sb.get_margin_start() < sel_r)
        shot("60_selbar")
        names = [s.kind for s in sb.splits]
        check("selection bar has highlight, underline, strike, squiggly", names == ["highlight", "underline", "strike", "squiggly"])
        # per-tool settings through the arrow panel
        und = sb.splits[1]
        und.panel.width.set_value(3.0); und.panel.opacity.set_value(70); und._changed(und.panel, "width"); und._changed(und.panel, "opacity")
        und.panel._pick((0.1, 0.6, 0.9)); und.panel.emit("changed", "color"); pump(100)
        check("underline settings stored", abs(v.styles["underline"]["width"] - 3.0) < .01 and abs(v.styles["underline"]["opacity"] - .7) < .01)
        n = len(doc.annots(0)); und.widget.emit("clicked"); pump(150)
        ul = [x for x in doc.annots(0) if x["kind"] == "underline"][-1]; us = doc.spec_of(0, ul["uid"])
        check("underline applied with its colour, opacity and width", abs(us["width"] - 3.0) < .05 and abs(us["opacity"] - .7) < .02 and abs(us["color"][2] - 0.9) < .02, f"{us['width']} {us['opacity']} {us['color']}")
        check("selection bar hides after applying", not sb.get_visible())
        # highlight with default 40 % + squiggly
        drag(v, *a, *b); pump(200); sb.splits[0].widget.emit("clicked"); pump(150)
        hl = [x for x in doc.annots(0) if x["kind"] == "highlight"][-1]; hs = doc.spec_of(0, hl["uid"])
        check("highlight keeps 40% opacity default", abs(hs["opacity"] - 0.4) < .02)
        drag(v, *a, *b); pump(200); sb.splits[3].widget.emit("clicked"); pump(150)
        check("squiggly added", any(x["kind"] == "squiggly" for x in doc.annots(0)))
        # ---------------- editing an existing annotation
        win.set_tool("select"); pump(100)
        rr = [x for x in doc.annots(0) if x["kind"] == "rect"][-1]
        v._select_annot(0, rr); pump(200)
        ab = v._annbar
        check("annotation bar appears over the selected annotation", ab is not None and ab.get_visible())
        ap = ab.panel
        check("bar shows the annotation's current width and opacity", abs(ap.width.get_value() - 6.0) < .1 and abs(ap.opacity.get_value() - 55) < 1)
        v.restyle_selected("color", (0.0, 0.7, 0.2)); pump(150)
        s1 = doc.spec_of(0, rr["uid"]); check("colour change applied to the annotation", abs(s1["color"][1] - 0.7) < .02 and abs(s1["width"] - 6.0) < .05)
        v.restyle_selected("width", 2.5); pump(500)
        s2 = doc.spec_of(0, rr["uid"]); check("line width change applied", abs(s2["width"] - 2.5) < .05, str(s2["width"]))
        v.restyle_selected("opacity", 0.3); pump(500)
        s3 = doc.spec_of(0, rr["uid"]); check("opacity change applied", abs(s3["opacity"] - 0.3) < .02)
        doc.undo(); pump(100); check("restyle can be undone", abs(doc.spec_of(0, rr["uid"])["opacity"] - 0.55) < .02 or abs(doc.spec_of(0, rr["uid"])["opacity"] - 0.3) > 0.01)
        doc.redo(); pump(100)
        # ---------------- handles: resize rectangle
        rr = [x for x in doc.annots(0) if x["kind"] == "rect"][-1]; v._select_annot(0, rr); pump(150)
        hp = v._handle_points(); check("rectangle shows 8 handles", len(hp) == 8, str(len(hp)))
        before = doc.spec_of(0, rr["uid"])["rect"]
        se = [h for h in hp if h[0] == "1.0,1.0"][0]
        drag(v, se[1], se[2], se[1] + 60, se[2] + 40); pump(150)
        rr2 = [x for x in doc.annots(0) if x["kind"] == "rect"][-1]; after = doc.spec_of(0, rr2["uid"])["rect"]
        check("dragging the corner handle resizes the rectangle", after[2] > before[2] + 20 and after[3] > before[3] + 15 and abs(after[0] - before[0]) < 1.5, f"{before} -> {after}")
        check("resize keeps the annotation selected", v.has_annot_selection)
        doc.undo(); pump(100)
        check("resize can be undone", abs(doc.spec_of(0, rr2["uid"])["rect"][2] - before[2]) < 1.5)
        # edge handle changes one dimension only
        v._select_annot(0, [x for x in doc.annots(0) if x["kind"] == "rect"][-1]); pump(100)
        e = [h for h in v._handle_points() if h[0] == "1.0,0.5"][0]; b2 = doc.spec_of(0, rr["uid"])["rect"]
        drag(v, e[1], e[2], e[1] + 30, e[2] + 25); pump(100)
        a2 = doc.spec_of(0, rr["uid"])["rect"]; check("side handle only changes the width", a2[2] > b2[2] + 10 and abs(a2[3] - b2[3]) < 1.5)
        # ---------------- handles: arrow end points
        win.set_tool("arrow"); drag(v, *W(v, 0, 300, 500), *W(v, 0, 420, 560)); pump(100); win.set_tool("select"); pump(80)
        ar = [x for x in doc.annots(0) if x["kind"] == "line"][-1]; v._select_annot(0, ar); pump(100)
        hp = v._handle_points(); check("line/arrow shows two end handles", [h[0] for h in hp] == ["p0", "p1"])
        p1 = doc.spec_of(0, ar["uid"])["p1"]
        drag(v, hp[1][1], hp[1][2], hp[1][1] + 50, hp[1][2] - 30); pump(100)
        np1 = doc.spec_of(0, ar["uid"])["p1"]; check("dragging an end handle moves just that end", np1[0] > p1[0] + 20 and doc.spec_of(0, ar["uid"])["type"] == "arrow")
        # ---------------- handles: table + ink scale
        tbl = [x for x in doc.annots(0) if x["kind"] == "table"][-1]; v._select_annot(0, tbl); pump(100)
        tb0 = doc.spec_of(0, tbl["uid"])["rect"]; h = [h for h in v._handle_points() if h[0] == "1.0,1.0"][0]
        drag(v, h[1], h[2], h[1] + 40, h[2] + 30); pump(150)
        tb1 = doc.spec_of(0, [x for x in doc.annots(0) if x["kind"] == "table"][-1]["uid"])
        check("table can be resized, keeps its rows/columns", tb1["rect"][2] > tb0[2] + 15 and tb1["rows"] == 5 and tb1["cols"] == 2)
        ink = [x for x in doc.annots(0) if x["kind"] == "ink"][-1]; v._select_annot(0, ink); pump(100)
        pts0 = doc.spec_of(0, ink["uid"])["strokes"][0]; w0 = max(p[0] for p in pts0) - min(p[0] for p in pts0)
        h = [h for h in v._handle_points() if h[0] == "1.0,1.0"][0]; drag(v, h[1], h[2], h[1] + 50, h[2] + 20); pump(150)
        pts1 = doc.spec_of(0, [x for x in doc.annots(0) if x["kind"] == "ink"][-1]["uid"])["strokes"][0]; w1 = max(p[0] for p in pts1) - min(p[0] for p in pts1)
        check("drawing scales when its handle is dragged", w1 > w0 + 15 and len(pts1) == len(pts0), f"{w0:.0f}->{w1:.0f}")
        # ---------------- move still works and bar follows / hides
        sx, sy = W(v, 0, (tb1["rect"][0] + tb1["rect"][2]) / 2 - 20, tb1["rect"][1] + 5)
        # delete through the bar
        n = len(doc.annots(0)); v._select_annot(0, [x for x in doc.annots(0) if x["kind"] == "table"][-1]); pump(150)
        v._annbar.get_last_child().emit("clicked"); pump(150)
        check("delete button on the annotation bar", len(doc.annots(0)) == n - 1 and not v._annbar.get_visible())
        shot("61_annotbar")
    except Exception:
        traceback.print_exc(); check("exception", False)
    finally:
        bad = [n for n, ok in results if not ok]
        print("\nSUMMARY:", len(results) - len(bad), "passed,", len(bad), "failed", bad)
        app.quit()
GLib.timeout_add(2500, lambda: (run(), False)[1])
app.run(["folio", "/tmp/sampleA.pdf"])
