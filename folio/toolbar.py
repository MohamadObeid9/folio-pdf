"""Floating vertical tool bar (one per open document): select, hand, grouped tools with a flyout
menu, a table picker, a stand-alone eraser, and the colour / opacity / width panel of the current tool."""
from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, GLib, Gtk

from .style import NO_OPACITY, StylePanel

SINGLE = [
    ("select", "folio-select-symbolic", "Select"),
    ("hand", "folio-hand-symbolic", "Hand — drag to move the page"),
]
GROUPS = [
    [("note", "folio-note-symbolic", "Add a sticky note"),
     ("text", "folio-text-symbolic", "Add a text box"),
     ("edit-text", "document-edit-symbolic", "Edit page text — click a printed line to rewrite it")],
    [("highlight", "folio-highlight-symbolic", "Highlight"),
     ("underline", "folio-underline-symbolic", "Underline"),
     ("strike", "folio-strike-symbolic", "Strikethrough"),
     ("squiggly", "folio-squiggly-symbolic", "Squiggly underline")],
    [("ink", "folio-ink-symbolic", "Draw"),
     ("line", "folio-line-symbolic", "Line"),
     ("arrow", "folio-arrow-symbolic", "Arrow"),
     ("rect", "folio-rect-symbolic", "Rectangle"),
     ("ellipse", "folio-ellipse-symbolic", "Oval")],
    [("stamp-check", "folio-check-symbolic", "Tick stamp — click a box on a flat form"),
     ("stamp-cross", "folio-cross-symbolic", "Cross stamp"),
     ("stamp-dot", "folio-dot-symbolic", "Dot stamp — for ⊙ choice boxes"),
     ("stamp-line", "folio-line-symbolic", "Line stamp — a line to sign / write on"),
     ("stamp-date", "folio-date-symbolic", "Date stamp — today's date")],
]
ERASER = ("eraser", "folio-eraser-symbolic", "Eraser — drag over annotations to remove them")
TABLE_MAX = 8


class _Flyout(Gtk.Overlay):
    """A tool button with a small arrow in the corner; clicking selects the tool and opens a menu."""

    def __init__(self, bar, icon, tip):
        super().__init__()
        self.bar = bar
        self.btn = Gtk.ToggleButton(icon_name=icon, tooltip_text=tip)
        self.btn.add_css_class("flat")
        self.set_child(self.btn)
        caret = Gtk.Image.new_from_icon_name("pan-end-symbolic")
        caret.set_pixel_size(8)
        caret.set_halign(Gtk.Align.END)
        caret.set_valign(Gtk.Align.END)
        caret.set_margin_end(3)
        caret.set_margin_bottom(3)
        caret.set_opacity(0.6)
        caret.set_can_target(False)
        self.add_overlay(caret)

    def _popover(self, child):
        pop = Gtk.Popover()
        pop.set_parent(self.btn)
        pop.set_position(Gtk.PositionType.RIGHT)
        pop.set_has_arrow(False)
        pop.set_child(child)
        pop.connect("closed", lambda p: GLib.idle_add(lambda: (p.unparent(), GLib.SOURCE_REMOVE)[1]))
        return pop


class ToolGroup(_Flyout):
    def __init__(self, bar, items):
        super().__init__(bar, items[0][1], items[0][2])
        self.items = items
        self.current = items[0][0]
        self.btn.connect("clicked", self._clicked)

    def tools(self):
        return [i[0] for i in self.items]

    def _item(self, tool):
        return next(i for i in self.items if i[0] == tool)

    def _refresh_look(self):
        _, icon, label = self._item(self.current)
        self.btn.set_icon_name(icon)
        self.btn.set_tooltip_text(label)

    def _clicked(self, btn):
        if self.bar.guard:
            return
        self.bar.win.set_tool(self.current)
        self.bar.sync()
        self.show_flyout()

    def show_flyout(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for m in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{m}")(4)
        pop = self._popover(box)
        for tool, icon, label in self.items:
            b = Gtk.Button()
            b.add_css_class("flat")
            row = Gtk.Box(spacing=10)
            row.append(Gtk.Image.new_from_icon_name(icon))
            row.append(Gtk.Label(label=label, xalign=0, hexpand=True))
            chk = Gtk.Image.new_from_icon_name("object-select-symbolic")
            chk.set_opacity(1.0 if tool == self.current else 0.0)
            row.append(chk)
            b.set_child(row)
            b.connect("clicked", lambda _b, t=tool, p=pop: self._choose(t, p))
            box.append(b)
        pop.popup()

    def _choose(self, tool, pop):
        self.current = tool
        self._refresh_look()
        pop.popdown()
        self.bar.win.set_tool(tool)

    def sync(self, tool):
        if tool in self.tools():
            self.current = tool
            self._refresh_look()
        self.btn.set_active(tool in self.tools())


class TableButton(_Flyout):
    """Pick the number of rows and columns on a grid (like Office), or type exact numbers."""

    def __init__(self, bar):
        super().__init__(bar, "folio-table-symbolic", "Table — choose rows and columns")
        self.btn.connect("clicked", self._clicked)

    def _clicked(self, btn):
        if self.bar.guard:
            return
        self.bar.sync()
        self.show_flyout()

    def show_flyout(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for m in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{m}")(10)
        label = Gtk.Label(label="Rows × columns")
        label.add_css_class("heading")
        box.append(label)
        pop = self._popover(box)
        grid = Gtk.Grid(row_spacing=3, column_spacing=3)
        cells = {}

        def paint(r, c):
            label.set_label(f"{r} × {c}" if r else "Rows × columns")
            for (rr, cc), w in cells.items():
                (w.add_css_class if rr <= r and cc <= c else w.remove_css_class)("on")

        for r in range(1, TABLE_MAX + 1):
            for c in range(1, TABLE_MAX + 1):
                b = Gtk.Button()
                b.add_css_class("tbl-cell")
                cells[(r, c)] = b
                mc = Gtk.EventControllerMotion()
                mc.connect("enter", lambda *_a, r=r, c=c: paint(r, c))
                b.add_controller(mc)
                b.connect("clicked", lambda _b, r=r, c=c, p=pop: self._choose(r, c, p))
                grid.attach(b, c - 1, r - 1, 1, 1)
        box.append(grid)
        custom = Gtk.Button(label="Insert custom table…")
        custom.add_css_class("flat")
        custom.connect("clicked", lambda *_: (pop.popdown(), self._custom()))
        box.append(custom)
        pop.popup()

    def _choose(self, rows, cols, pop):
        pop.popdown()
        self.bar.win.set_table_size(rows, cols)

    def _custom(self):
        win = self.bar.win
        dlg = Adw.AlertDialog.new("Insert custom table", "Choose how many rows and columns the table has.")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        rows = Gtk.SpinButton.new_with_range(1, 60, 1)
        cols = Gtk.SpinButton.new_with_range(1, 30, 1)
        r0, c0 = win.table_size
        rows.set_value(r0)
        cols.set_value(c0)
        for text, spin in (("Rows", rows), ("Columns", cols)):
            row = Gtk.Box(spacing=8)
            row.append(Gtk.Label(label=text, xalign=0, hexpand=True))
            row.append(spin)
            box.append(row)
        dlg.set_extra_child(box)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("ok", "Insert")
        dlg.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("ok")
        dlg.set_close_response("cancel")
        dlg.connect("response", lambda d, r: r == "ok" and win.set_table_size(int(rows.get_value()), int(cols.get_value())))
        dlg.present(win)
        self._dlg = dlg

    def sync(self, tool):
        self.btn.set_active(tool == "table")


class ToolBar(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.win = win
        self.guard = False
        self.add_css_class("folio-vtoolbar")
        self.set_halign(Gtk.Align.START)
        self.set_valign(Gtk.Align.START)
        self.set_margin_start(14)
        self.set_margin_top(16)

        self.singles = {}

        def single(name, icon, tip):
            b = Gtk.ToggleButton(icon_name=icon, tooltip_text=tip)
            b.add_css_class("flat")
            b.connect("clicked", lambda _b, n=name: self._single(n))
            self.append(b)
            self.singles[name] = b

        for name, icon, tip in SINGLE:
            single(name, icon, tip)
        self.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        self.groups = []
        for items in GROUPS:
            g = ToolGroup(self, items)
            self.groups.append(g)
            self.append(g)
        self.table = TableButton(self)
        self.append(self.table)
        single(*ERASER)
        single("signature", "folio-signature-symbolic",
               "Signature — click a page (or a signature field) to sign")
        single("crop", "folio-crop-symbolic", "Crop — drag the area to keep")
        self.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

        # colour dot -> style panel of the current tool
        self._dot_prov = Gtk.CssProvider()
        self._dot_cls = f"dot-{id(self) & 0xffffff:x}"
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), self._dot_prov,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
        self.color_dot = Gtk.Box()
        self.color_dot.add_css_class("color-dot")
        self.color_dot.add_css_class(self._dot_cls)
        self.color_dot.set_halign(Gtk.Align.CENTER)
        self.color_dot.set_valign(Gtk.Align.CENTER)
        self.color_btn = Gtk.MenuButton(tooltip_text="Color, opacity and size")
        self.color_btn.set_child(self.color_dot)
        self.color_btn.add_css_class("flat")
        self.color_btn.set_direction(Gtk.ArrowType.RIGHT)
        self.panel = StylePanel()
        self.panel.connect("changed", self._panel_changed)
        pop = Gtk.Popover()
        pop.set_child(self.panel)
        pop.set_position(Gtk.PositionType.RIGHT)
        self.color_btn.set_popover(pop)
        self.append(self.color_btn)
        self.sync()

    def _single(self, name):
        if not self.guard:
            self.win.set_tool(name)
            self.sync()

    def _panel_changed(self, panel, which):
        if self.guard:
            return
        v = panel.values()
        self.win.set_style(self.win.tool, **{which: v[which]})

    def sync(self):
        win = self.win
        tool = win.tool
        self.guard = True
        for n, b in self.singles.items():
            b.set_active(tool == n)
        for g in self.groups:
            g.sync(tool)
        self.table.sync(tool)
        st = win.styles.get(tool)
        self.color_btn.set_sensitive(st is not None)
        if st is not None:
            rgb = st["color"]
            self._dot_prov.load_from_string(
                f".{self._dot_cls} {{ background-color: rgb({int(rgb[0] * 255)},{int(rgb[1] * 255)},{int(rgb[2] * 255)}); }}")
            self.panel.configure(opacity=tool not in NO_OPACITY, width="width" in st, size=tool in ("text", "table"))
            self.panel.set_values(color=st["color"], opacity=st.get("opacity", 1.0), width=st.get("width"),
                                  size=st.get("size"))
        self.guard = False
