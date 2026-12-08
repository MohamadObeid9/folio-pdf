"""Page thumbnail sidebar (also the place where pages are drag-reordered)."""
from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GObject, Gtk

from .document import MovePage
from .render import get_renderer

THUMB_W = 132


class PageItem(GObject.Object):
    index = GObject.Property(type=int, default=0)

    def __init__(self, index):
        super().__init__()
        self.index = index


class ThumbRow(Gtk.Box):
    def __init__(self, sidebar):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.sidebar = sidebar
        self.index = -1
        self.key = None
        self.bound = False
        self.set_margin_top(8); self.set_margin_bottom(4)
        self.set_margin_start(8); self.set_margin_end(8)
        self.pic = Gtk.Picture()
        self.pic.set_can_shrink(True)
        self.pic.set_content_fit(Gtk.ContentFit.FILL)
        self.pic.set_halign(Gtk.Align.CENTER)
        self.pic.add_css_class("folio-thumb")
        self.label = Gtk.Label()
        self.label.add_css_class("caption")
        self.append(self.pic)
        self.append(self.label)

        src = Gtk.DragSource()
        src.set_actions(Gdk.DragAction.MOVE)
        src.connect("prepare", lambda s, x, y: Gdk.ContentProvider.new_for_value(
            GObject.Value(GObject.TYPE_INT, self.index)))
        self.add_controller(src)
        dst = Gtk.DropTarget.new(GObject.TYPE_INT, Gdk.DragAction.MOVE)
        dst.connect("drop", self._drop)
        self.add_controller(dst)

    def _drop(self, target, value, x, y):
        src, dst = int(value), self.index
        if src != dst and 0 <= dst < self.sidebar.doc.n_pages:
            self.sidebar.doc.execute(MovePage(src, dst))
        return True

    def bind(self, index):
        if index != self.index:
            self.pic.set_paintable(None)
        self.index = index
        self.bound = True
        doc = self.sidebar.doc
        if index >= doc.n_pages:
            return
        pw, ph = doc.sizes[index]
        self.pic.set_size_request(THUMB_W, max(20, int(THUMB_W * ph / pw)))
        self.label.set_label(str(index + 1))
        self.refresh()

    def unbind(self):
        self.bound = False
        self.key = None

    def refresh(self):
        doc, i = self.sidebar.doc, self.index
        if i < 0 or i >= doc.n_pages:
            return
        pw, ph = doc.sizes[i]
        self.pic.set_size_request(THUMB_W, max(20, int(THUMB_W * ph / pw)))
        r = get_renderer()
        s = self.get_scale_factor()
        scale = THUMB_W / pw * s
        tok = doc.tokens[i]
        tex, exact = r.best(doc, tok, False, scale)
        if tex is not None:
            self.pic.set_paintable(tex)
        if not exact:
            self.key = r.make_key(doc, tok, False, scale)
            r.request(self, doc, i, tok, False, scale, 2)

    # renderer owner interface
    def is_wanted(self, key):
        return self.bound and key == self.key

    def on_rendered(self, key):
        if self.bound and key == self.key:
            self.refresh()


class ThumbSidebar(Gtk.Box):
    __gsignals__ = {"page-activated": (GObject.SignalFlags.RUN_FIRST, None, (int,))}

    def __init__(self, doc):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.doc = doc
        self.rows = set()
        self._sync = False
        self.store = Gio.ListStore.new(PageItem)
        self.sel = Gtk.MultiSelection.new(self.store)
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", lambda f, li: li.set_child(ThumbRow(self)))
        factory.connect("bind", self._bind)
        factory.connect("unbind", self._unbind)
        self.lv = Gtk.ListView.new(self.sel, factory)
        self.lv.add_css_class("navigation-sidebar")
        sw = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        sw.set_child(self.lv)
        self.append(sw)

        bar = Gtk.Box(spacing=2, halign=Gtk.Align.CENTER)
        bar.set_margin_top(6); bar.set_margin_bottom(6)
        for icon, action, tip in (
            ("object-rotate-left-symbolic", "win.page-rotate-left", "Rotate left"),
            ("object-rotate-right-symbolic", "win.page-rotate-right", "Rotate right"),
            ("list-add-symbolic", "win.page-insert-after", "Insert blank page after"),
            ("user-trash-symbolic", "win.page-delete", "Delete page"),
        ):
            b = Gtk.Button(icon_name=icon, tooltip_text=tip)
            b.add_css_class("flat")
            b.set_action_name(action)
            bar.append(b)
        menu = Gio.Menu()
        menu.append("Insert Blank Page Before", "win.page-insert-before")
        menu.append("Insert Pages from PDF…", "win.page-insert-pdf")
        menu.append("Extract Pages…", "win.page-extract")
        menu.append("Reset Crop", "win.page-crop-reset")
        menu.append("Move Page Up", "win.page-move-up")
        menu.append("Move Page Down", "win.page-move-down")
        mb = Gtk.MenuButton(icon_name="view-more-symbolic", menu_model=menu, tooltip_text="More page actions")
        mb.add_css_class("flat")
        bar.append(mb)
        self.append(bar)

        self.sel.connect("selection-changed", self._sel_changed)
        self.rebuild()

    def _bind(self, f, li):
        row = li.get_child()
        row.bind(li.get_item().index)
        self.rows.add(row)

    def _unbind(self, f, li):
        row = li.get_child()
        row.unbind()
        self.rows.discard(row)

    def rebuild(self):
        sel = self.selected_pages()
        n = self.store.get_n_items()
        self._sync = True
        self.store.splice(0, n, [PageItem(i) for i in range(self.doc.n_pages)])
        self._sync = False
        keep = [i for i in sel if i < self.doc.n_pages]
        if keep:
            self.select_page(keep[0])

    def invalidate(self, pages):
        for row in list(self.rows):
            if row.index in pages:
                row.refresh()

    def selected_pages(self):
        bs = self.sel.get_selection()
        return [bs.get_nth(k) for k in range(bs.get_size())]

    def select_page(self, i):
        if i < 0 or i >= self.doc.n_pages:
            return
        self._sync = True
        self.sel.unselect_all()
        self.sel.select_item(i, False)
        self._sync = False
        try:
            self.lv.scroll_to(i, Gtk.ListScrollFlags.NONE, None)
        except Exception:
            pass

    def _sel_changed(self, model, pos, n):
        if self._sync:
            return
        pages = self.selected_pages()
        if len(pages) == 1:
            self.emit("page-activated", pages[0])
