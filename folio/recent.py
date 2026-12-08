"""Start page: the files you opened last, as cards with a first-page preview."""
from __future__ import annotations

import os
import threading
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, GLib, GObject, Gtk
import pymupdf

from . import settings

THUMB_W = 168


def ago(epoch):
    d = max(0, time.time() - epoch)
    if d < 90:
        return "just now"
    if d < 3600:
        return f"{int(d // 60)} min ago"
    if d < 86400:
        h = int(d // 3600)
        return f"{h} hour{'s' if h != 1 else ''} ago"
    days = int(d // 86400)
    if days == 1:
        return "yesterday"
    if days < 30:
        return f"{days} days ago"
    return time.strftime("%b %-d, %Y", time.localtime(epoch))


def pretty_dir(path):
    d = os.path.dirname(path)
    home = os.path.expanduser("~")
    return "~" + d[len(home):] if d.startswith(home) else d


class _Thumbs:
    """Renders first pages on one background thread and hands textures back on the main loop."""
    cache = {}

    @classmethod
    def request(cls, path, done):
        try:
            key = (path, os.path.getmtime(path))
        except OSError:
            return
        if key in cls.cache:
            done(cls.cache[key])
            return

        def work():
            try:
                # Read as bytes so non-ASCII Windows paths work with PyMuPDF.
                with open(path, "rb") as fh:
                    doc = pymupdf.open(stream=fh.read(), filetype="pdf")
                if doc.needs_pass or doc.page_count == 0:
                    doc.close()
                    return
                page = doc.load_page(0)
                scale = THUMB_W * 2 / max(1.0, page.rect.width)
                pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
                data, w, h, stride = bytes(pix.samples), pix.width, pix.height, pix.stride
                doc.close()
            except Exception:
                return

            def finish():
                tex = Gdk.MemoryTexture.new(w, h, Gdk.MemoryFormat.R8G8B8, GLib.Bytes.new(data), stride)
                cls.cache[key] = tex
                done(tex)
                return GLib.SOURCE_REMOVE

            GLib.idle_add(finish)

        threading.Thread(target=work, daemon=True).start()


class RecentCard(Gtk.Button):
    def __init__(self, entry, on_open, on_remove):
        super().__init__()
        self.add_css_class("flat")
        self.add_css_class("recent-card")
        self.path = entry["path"]
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_margin_top(10); box.set_margin_bottom(10); box.set_margin_start(10); box.set_margin_end(10)
        self.pic = Gtk.Picture()
        self.pic.set_size_request(THUMB_W, int(THUMB_W * 1.3))
        self.pic.set_content_fit(Gtk.ContentFit.COVER)
        self.pic.add_css_class("folio-thumb")
        self.pic.set_halign(Gtk.Align.CENTER)
        box.append(self.pic)
        name = Gtk.Label(label=os.path.basename(self.path), xalign=0, ellipsize=3, max_width_chars=22)
        name.add_css_class("heading")
        box.append(name)
        sub = Gtk.Label(label=pretty_dir(self.path), xalign=0, ellipsize=1, max_width_chars=26)
        sub.add_css_class("caption"); sub.add_css_class("dim-label")
        box.append(sub)
        when = Gtk.Label(label=ago(entry.get("opened", 0)), xalign=0)
        when.add_css_class("caption"); when.add_css_class("dim-label")
        box.append(when)
        self.set_child(box)
        self.set_tooltip_text(self.path)
        self.connect("clicked", lambda *_: on_open(self.path))
        _Thumbs.request(self.path, lambda tex: self.pic.set_paintable(tex))


class RecentView(Gtk.Box):
    """Start page. Falls back to the plain 'Open a PDF' invitation when nothing was opened yet."""

    def __init__(self, on_open_dialog, on_open_path, on_new=None, on_back=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._open_dialog, self._open_path, self._new = on_open_dialog, on_open_path, on_new
        self._on_back = on_back
        self.stack = Gtk.Stack()
        self.stack.set_vexpand(True)

        empty = Adw.StatusPage(icon_name="io.github.folio.Folio", title="Open a PDF",
                               description="Press Ctrl+O, or drop PDF files anywhere in this window.")
        btn = Gtk.Button(label="Open…")
        btn.add_css_class("suggested-action"); btn.add_css_class("pill")
        btn.connect("clicked", lambda *_: self._open_dialog())
        row = Gtk.Box(spacing=10, halign=Gtk.Align.CENTER)
        row.append(btn)
        if self._new:
            nb = Gtk.Button(label="New Blank PDF…")
            nb.add_css_class("pill")
            nb.connect("clicked", lambda *_: self._new())
            row.append(nb)
        self.empty_back = Gtk.Button(label="Back to open documents")
        self.empty_back.add_css_class("pill")
        self.empty_back.connect("clicked", lambda *_: self._on_back and self._on_back())
        self.empty_back.set_visible(False)
        row.append(self.empty_back)
        empty.set_child(row)
        self.stack.add_named(empty, "empty")

        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        head = Gtk.Box(spacing=12)
        head.set_margin_top(28); head.set_margin_start(36); head.set_margin_end(36); head.set_margin_bottom(6)
        self.back_btn = Gtk.Button(label="Back to open documents")
        self.back_btn.add_css_class("pill")
        self.back_btn.connect("clicked", lambda *_: self._on_back and self._on_back())
        self.back_btn.set_visible(False)
        head.append(self.back_btn)
        title = Gtk.Label(label="Recent files", xalign=0, hexpand=True)
        title.add_css_class("title-1")
        head.append(title)
        clear = Gtk.Button(label="Clear List")
        clear.add_css_class("flat")
        clear.connect("clicked", lambda *_: (settings.recent_clear(), self.refresh()))
        head.append(clear)
        if self._new:
            nb2 = Gtk.Button(label="New Blank PDF…")
            nb2.add_css_class("pill")
            nb2.connect("clicked", lambda *_: self._new())
            head.append(nb2)
        open_btn = Gtk.Button(label="Open…")
        open_btn.add_css_class("suggested-action"); open_btn.add_css_class("pill")
        open_btn.connect("clicked", lambda *_: self._open_dialog())
        head.append(open_btn)
        page.append(head)
        sw = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                                min_children_per_line=2, max_children_per_line=10, row_spacing=8, column_spacing=8,
                                valign=Gtk.Align.START, halign=Gtk.Align.START)
        self.flow.set_margin_start(28); self.flow.set_margin_end(28); self.flow.set_margin_bottom(28)
        sw.set_child(self.flow)
        page.append(sw)
        self.stack.add_named(page, "recent")
        self.append(self.stack)
        self.refresh()

    def refresh(self):
        child = self.flow.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.flow.remove(child)
            child = nxt
        entries = [e for e in settings.recent_files() if os.path.exists(e["path"])]
        self.count = len(entries)
        for e in entries:
            self.flow.append(RecentCard(e, self._open_path, None))
        self.stack.set_visible_child_name("recent" if entries else "empty")

    def set_back_visible(self, visible):
        """Show a way back when documents are still open behind the start page."""
        on = bool(visible and self._on_back)
        self.back_btn.set_visible(on)
        self.empty_back.set_visible(on)
