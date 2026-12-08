"""Document outline (bookmarks) sidebar, with editing: add a bookmark for the
current page, rename / delete / point an entry at the page you are on."""
from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gio, GLib, GObject, Gtk


class OutlineItem(GObject.Object):
    def __init__(self, title, page, dest, index=-1, level=1):
        super().__init__()
        self.title = title
        self.page = page
        self.dest = dest
        self.index = index      # position in the flat toc list
        self.level = level
        self.children = Gio.ListStore.new(OutlineItem)


class OutlineSidebar(Gtk.Box):
    __gsignals__ = {
        "goto": (GObject.SignalFlags.RUN_FIRST, None, (int, object)),
        "add-request": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "rename-request": (GObject.SignalFlags.RUN_FIRST, None, (int, str)),
        "delete-request": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
        "retarget-request": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
    }

    def __init__(self, doc):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.doc = doc
        self.root = Gio.ListStore.new(OutlineItem)
        self.tree = Gtk.TreeListModel.new(self.root, False, False, lambda item: item.children
                                          if item.children.get_n_items() else None)
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup)
        factory.connect("bind", self._bind)
        self.sel = Gtk.SingleSelection.new(self.tree)
        self.sel.set_autoselect(False)
        self.sel.set_can_unselect(True)
        self.lv = Gtk.ListView.new(self.sel, factory)
        self.lv.set_single_click_activate(True)
        self.lv.add_css_class("navigation-sidebar")
        self.lv.connect("activate", self._activate)
        rclick = Gtk.GestureClick(button=3)
        rclick.connect("pressed", self._right_clicked)
        self.lv.add_controller(rclick)
        sw = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        sw.set_child(self.lv)
        self.append(sw)

        self.empty_label = Gtk.Label(label="No bookmarks yet.\nGo to a page and add one.",
                                     wrap=True, justify=Gtk.Justification.CENTER)
        self.empty_label.add_css_class("dim-label")
        self.empty_label.set_margin_top(18)
        self.empty_label.set_margin_bottom(8)
        self.append(self.empty_label)

        bar = Gtk.Box(spacing=2, halign=Gtk.Align.CENTER)
        bar.set_margin_top(6); bar.set_margin_bottom(6)
        add = Gtk.Button(icon_name="list-add-symbolic", tooltip_text="Add a bookmark for the current page")
        add.add_css_class("flat")
        add.connect("clicked", lambda *_: self.emit("add-request"))
        bar.append(add)
        self.rename_btn = Gtk.Button(icon_name="document-edit-symbolic", tooltip_text="Rename selected bookmark")
        self.rename_btn.add_css_class("flat")
        self.rename_btn.connect("clicked", lambda *_: self._emit_for_selected("rename-request"))
        bar.append(self.rename_btn)
        self.delete_btn = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Delete selected bookmark")
        self.delete_btn.add_css_class("flat")
        self.delete_btn.connect("clicked", lambda *_: self._emit_for_selected("delete-request"))
        bar.append(self.delete_btn)
        self.append(bar)
        self.sel.connect("selection-changed", lambda *_: self._sync_buttons())
        self.rebuild()

    @property
    def empty(self):
        return self.root.get_n_items() == 0

    def selected_item(self):
        row = self.tree.get_item(self.sel.get_selected()) if self.sel.get_selected() != Gtk.INVALID_LIST_POSITION else None
        return row.get_item() if row else None

    def _emit_for_selected(self, signal):
        item = self.selected_item()
        if item is None or item.index < 0:
            return
        if signal == "rename-request":
            self.emit(signal, item.index, item.title)
        else:
            self.emit(signal, item.index)

    def _sync_buttons(self):
        on = self.selected_item() is not None
        self.rename_btn.set_sensitive(on)
        self.delete_btn.set_sensitive(on)

    def rebuild(self):
        toc = self.doc.toc()
        self.root.remove_all()
        stack = []  # (level, item)
        for idx, entry in enumerate(toc):
            lvl, title, page = entry[0], entry[1], entry[2]
            dest = entry[3] if len(entry) > 3 and isinstance(entry[3], dict) else {}
            item = OutlineItem(title.strip() or "(untitled)", page - 1, dest.get("to"), idx, lvl)
            while stack and stack[-1][0] >= lvl:
                stack.pop()
            (stack[-1][1].children if stack else self.root).append(item)
            stack.append((lvl, item))
        self.empty_label.set_visible(self.empty)
        self._sync_buttons()

    def _setup(self, f, li):
        exp = Gtk.TreeExpander()
        box = Gtk.Box(spacing=8)
        title = Gtk.Label(xalign=0, hexpand=True, ellipsize=3, single_line_mode=True)
        pg = Gtk.Label(xalign=1)
        pg.add_css_class("dim-label")
        pg.add_css_class("caption")
        pg.add_css_class("numeric")
        box.append(title)
        box.append(pg)
        exp.set_child(box)
        li.set_child(exp)

    def _bind(self, f, li):
        row = li.get_item()
        exp = li.get_child()
        exp.set_list_row(row)
        item = row.get_item()
        exp._folio_item = item
        box = exp.get_child()
        title = box.get_first_child()
        title.set_label(item.title)
        title.set_tooltip_text(item.title)
        box.get_last_child().set_label(str(item.page + 1) if item.page >= 0 else "")

    def _activate(self, lv, pos):
        row = self.tree.get_item(pos)
        item = row.get_item()
        if item.page >= 0:
            self.emit("goto", item.page, item.dest)

    def _item_at(self, x, y):
        w = self.lv.pick(x, y, Gtk.PickFlags.DEFAULT)
        while w is not None:
            item = getattr(w, "_folio_item", None)
            if item is not None:
                return item
            w = w.get_parent()
        return None

    def _select_item(self, item):
        for pos in range(self.tree.get_n_items()):
            row = self.tree.get_item(pos)
            if row and row.get_item() is item:
                self.sel.set_selected(pos)
                return

    def _right_clicked(self, _g, _n, x, y):
        item = self._item_at(x, y)
        if item is None or item.index < 0:
            return
        self._select_item(item)
        pop = Gtk.Popover()
        pop.set_parent(self.lv)
        r = Gdk.Rectangle()
        r.x, r.y, r.width, r.height = int(x), int(y), 1, 1
        pop.set_pointing_to(r)
        pop.set_has_arrow(False)
        pop.set_halign(Gtk.Align.START)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.set_margin_top(4); box.set_margin_bottom(4); box.set_margin_start(4); box.set_margin_end(4)

        def add(label, fn):
            b = Gtk.Button(label=label)
            b.add_css_class("flat")
            b.get_child().set_halign(Gtk.Align.START)
            b.connect("clicked", lambda *_: (pop.popdown(), fn()))
            box.append(b)

        add("Rename…", lambda: self.emit("rename-request", item.index, item.title))
        add("Point at Current Page", lambda: self.emit("retarget-request", item.index))
        add("Delete", lambda: self.emit("delete-request", item.index))
        pop.set_child(box)
        pop.connect("closed", lambda p: GLib.idle_add(lambda: (p.unparent(), GLib.SOURCE_REMOVE)[1]))
        pop.popup()
        self._menu_pop = pop
