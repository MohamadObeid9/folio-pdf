import os, sys, time, traceback
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gi
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1"); gi.require_version("Gdk", "4.0")
from gi.repository import Gtk, Adw, GLib, Gdk, Gio
import pymupdf
from folio.app import FolioApp
from folio.document import AddAnnot, table_cells, table_aligns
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
    os.makedirs("/tmp/tcells", exist_ok=True)
    win.get_native().get_renderer().render_texture(node, None).save_to_png(f"/tmp/tcells/{name}.png")
def W(v, page, px, py): return v._to_widget_rect(page, (px, py, px, py))[:2]
def drag(v, x0, y0, x1, y1):
    v._drag_begin(None, x0, y0); v._drag_update(None, x1 - x0, y1 - y0); v._drag_end(None, x1 - x0, y1 - y0)
def spec_of_table(doc):
    t = [x for x in doc.annots(0) if x["kind"] == "table"][-1]; return t, doc.spec_of(0, t["uid"])
def run():
    try:
        win = app.win; dp = win.pane1.current(); v = dp.view; doc = dp.doc
        win.a_sidebar.change_state(GLib.Variant.new_boolean(False)); v.set_zoom_pct(110); v.scroll_to_page(0); pump(400)
        win.set_table_size(3, 3); x, y = W(v, 0, 80, 250); drag(v, x, y, x, y); pump(200)
        t, sp = spec_of_table(doc); x0, y0, x1, y1 = sp["rect"]; cw, rh = (x1 - x0) / 3, (y1 - y0) / 3
        def cell(r, c):
            from folio.document import table_row_tops
            _t, cur = spec_of_table(doc); X0, Y0, X1, _Y1 = cur["rect"]; tp = table_row_tops(cur)
            return (X0 + (c + .5) * (X1 - X0) / cur["cols"], Y0 + (tp[r] + tp[r + 1]) / 2)
        # ---- double click opens the cell editor and types into it
        win.set_tool("select"); pump(80)
        px, py = W(v, 0, *cell(1, 2)); v._clicked(None, 2, px, py); pump(250)
        ed = v._editor
        check("double-click on a cell opens its editor", ed is not None and hasattr(ed, "tv"))
        check("editor says which cell", any("Row 2, column 3" in l.get_label() for l in [c for c in [ed.get_first_child()]] if hasattr(l, "get_label")))
        ed.tv.get_buffer().set_text("Café Élodie مرحبا"); ed.finish(True); pump(250)
        t, sp = spec_of_table(doc)
        check("typed text is stored in that cell", table_cells(sp)[1][2] == "Café Élodie مرحبا", str(table_cells(sp)))
        # ---- Tab goes to the next cell, Shift+Tab back
        v._select_annot(0, t); v._last_cell = (0, 0); v.edit_table_cell(0, t["uid"], 0, 0); pump(150)
        v._editor.tv.get_buffer().set_text("A1")
        v._editor._key(None, Gdk.KEY_Tab, 0, 0); pump(300)
        check("Tab saved the cell and opened the next one", table_cells(doc.spec_of(0, t["uid"]))[0][0] == "A1" and v._editor is not None and "column 2" in v._editor.get_first_child().get_label())
        v._editor.tv.get_buffer().set_text("B1"); v._editor._key(None, Gdk.KEY_ISO_Left_Tab, 0, Gdk.ModifierType.SHIFT_MASK); pump(300)
        check("Shift+Tab goes back", table_cells(doc.spec_of(0, t["uid"]))[0][1] == "B1" and "column 1" in v._editor.get_first_child().get_label())
        v._editor.tv.get_buffer().set_text(""); v._editor.finish(True); pump(200)
        check("clearing a cell works", table_cells(doc.spec_of(0, t["uid"]))[0][0] == "")
        # ---- undo / redo
        n = len(doc._undo); doc.undo(); pump(100)
        check("each edit is one undo step", table_cells(doc.spec_of(0, t["uid"]))[0][0] == "A1"); doc.redo(); pump(100)
        # ---- edit button on the annotation bar
        v._select_annot(0, t); v._last_cell = (2, 1); pump(200)
        v._annbar.edit_btn.emit("clicked"); pump(200)
        check("edit button opens the last clicked cell", v._editor is not None and "Row 3, column 2" in v._editor.get_first_child().get_label())
        v._editor.finish(False); pump(100)
        # ---- font size from the annotation bar
        v.restyle_selected("size", 14); pump(450)
        check("table font size can be changed", abs(doc.spec_of(0, t["uid"])["fontsize"] - 14) < .01)
        # ---- right-click menu: text alignment
        v._select_annot(0, t); px, py = W(v, 0, *cell(1, 1)); v._right_clicked(None, 1, px, py); pump(250)
        g = v._tbl_group
        check("table right-click builds the table menu", g is not None and all(g.lookup_action(n) for n in ("valign", "halign", "scope", "edit", "del_row", "ins_row_below")))
        check("menu shows default alignment (left / middle)", g.lookup_action("halign").get_state().get_string() == "left" and g.lookup_action("valign").get_state().get_string() == "middle")
        g.lookup_action("halign").change_state(GLib.Variant.new_string("center")); pump(200)
        g = v._tbl_group; t, sp = spec_of_table(doc)
        check("Center applied to the clicked cell only", table_aligns(sp)[1][1] == "c|m" and sum(1 for r in table_aligns(sp) for x in r if x) == 1, str(table_aligns(sp)))
        v._right_clicked(None, 1, px, py); pump(150); g = v._tbl_group
        g.lookup_action("valign").change_state(GLib.Variant.new_string("bottom")); pump(200)
        t, sp = spec_of_table(doc); check("Bottom applied", table_aligns(sp)[1][1] == "c|b")
        v._right_clicked(None, 1, px, py); pump(150); g = v._tbl_group
        check("menu reflects the cell's current alignment", g.lookup_action("halign").get_state().get_string() == "center" and g.lookup_action("valign").get_state().get_string() == "bottom")
        g.lookup_action("scope").change_state(GLib.Variant.new_string("row")); pump(50)
        g.lookup_action("halign").change_state(GLib.Variant.new_string("right")); pump(200)
        t, sp = spec_of_table(doc); check("scope 'row' aligns the whole row", [table_aligns(sp)[1][k].split("|")[0] for k in range(3)] == ["r", "r", "r"], str(table_aligns(sp)[1]))
        v._right_clicked(None, 1, px, py); pump(150); g = v._tbl_group
        g.lookup_action("scope").change_state(GLib.Variant.new_string("table")); g.lookup_action("halign").change_state(GLib.Variant.new_string("justify")); pump(200)
        t, sp = spec_of_table(doc); check("scope 'whole table' aligns every cell", all(x.startswith("j") for r in table_aligns(sp) for x in r))
        doc.undo(); pump(100); t, sp = spec_of_table(doc); check("alignment is undoable", not all(x.startswith("j") for r in table_aligns(sp) for x in r))
        # ---- insert / delete rows and columns
        v._right_clicked(None, 1, px, py); pump(150); g = v._tbl_group
        g.lookup_action("ins_row_below").activate(None); pump(200)
        t, sp = spec_of_table(doc); check("Insert row below", sp["rows"] == 4 and len(table_cells(sp)) == 4)
        v._right_clicked(None, 1, px, py); pump(150); g = v._tbl_group
        g.lookup_action("ins_col_right").activate(None); pump(200)
        t, sp = spec_of_table(doc); check("Insert column right", sp["cols"] == 4)
        v._right_clicked(None, 1, px, py); pump(150); g = v._tbl_group
        g.lookup_action("del_col").activate(None); g = None; pump(200)
        t, sp = spec_of_table(doc); check("Delete column", sp["cols"] == 3)
        # ---- survives save + reload
        doc.save("/tmp/tcells_out.pdf")
        d2 = pymupdf.open("/tmp/tcells_out.pdf"); pg = d2[0]
        tbl = [a for a in pg.annots() if (a.info.get("subject") or "").startswith("folio-table")][0]
        import json
        cells = json.loads(d2.xref_get_key(tbl.xref, "FolioCells")[1]); al = json.loads(d2.xref_get_key(tbl.xref, "FolioAlign")[1])
        check("file keeps cell text and alignment", any("Café Élodie مرحبا" in r for r in cells) and any(x for r in al for x in r))
        # ---- delete table from the menu
        n = len([x for x in doc.annots(0) if x["kind"] == "table"])
        t, sp = spec_of_table(doc); v._right_clicked(None, 1, *W(v, 0, *cell(0, 0))); pump(150); v._tbl_group.lookup_action("del_table").activate(None); pump(200)
        check("Delete Table from the menu", len([x for x in doc.annots(0) if x["kind"] == "table"]) == n - 1)
        doc.undo(); pump(100); t, sp = spec_of_table(doc); v._select_annot(0, t); pump(300)
        shot("70_table_cells")
    except Exception:
        traceback.print_exc(); check("exception", False)
    finally:
        bad = [n for n, ok in results if not ok]
        print("\nSUMMARY:", len(results) - len(bad), "passed,", len(bad), "failed", bad)
        app.quit()
GLib.timeout_add(2500, lambda: (run(), False)[1])
app.run(["folio", "/tmp/sampleA.pdf"])
