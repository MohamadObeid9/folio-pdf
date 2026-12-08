"""One open document in one tab: thumbnails + view + search bar."""
from __future__ import annotations

import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, GObject, Gtk

from .document import Batch, SetToc, UpdateAnnot, pdf_date, table_autogrow, table_cells
from .outline import OutlineSidebar
from .pageview import PdfView
from .thumbs import ThumbSidebar


class DocPage(Gtk.Box):
    __gsignals__ = {
        "state": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "scrolled": (GObject.SignalFlags.RUN_FIRST, None, (float,)),
        "toast": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "tool-done": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self, doc):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.doc = doc
        self.tab_page = None
        self._search_gen = 0
        self.view = PdfView(doc)
        self.scroller = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
        self.scroller.set_child(self.view)
        self.scroller.add_css_class("folio-canvas")
        self.thumbs = ThumbSidebar(doc)
        self.outline = OutlineSidebar(doc)
        self.side_stack = Gtk.Stack()
        self.side_stack.add_named(self.thumbs, "pages")
        self.side_stack.add_named(self.outline, "outline")
        self.pages_btn = Gtk.ToggleButton(label="Pages", active=True)
        self.outline_btn = Gtk.ToggleButton(label="Outline", group=self.pages_btn)
        self.pages_btn.connect("toggled", lambda b: b.get_active() and self.side_stack.set_visible_child_name("pages"))
        self.outline_btn.connect("toggled", lambda b: b.get_active() and self.side_stack.set_visible_child_name("outline"))
        sw_box = Gtk.Box(halign=Gtk.Align.CENTER)
        sw_box.add_css_class("linked")
        sw_box.append(self.pages_btn)
        sw_box.append(self.outline_btn)
        sw_box.set_margin_top(8); sw_box.set_margin_bottom(4)
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        side.append(sw_box)
        side.append(self.side_stack)
        self.side_stack.set_vexpand(True)
        self._refresh_outline_btn()

        # search bar
        self.search_entry = Gtk.SearchEntry(hexpand=True, placeholder_text="Find in document")
        self.search_label = Gtk.Label(label="", width_chars=9)
        self.search_label.add_css_class("dim-label")
        prev = Gtk.Button(icon_name="go-up-symbolic", tooltip_text="Previous match")
        nxt = Gtk.Button(icon_name="go-down-symbolic", tooltip_text="Next match")
        for b in (prev, nxt):
            b.add_css_class("flat")
        sbox = Gtk.Box(spacing=6)
        sbox.set_size_request(380, -1)
        sbox.append(self.search_entry); sbox.append(self.search_label); sbox.append(prev); sbox.append(nxt)
        self.search_bar = Gtk.SearchBar()
        self.search_bar.set_child(sbox)
        self.search_bar.connect_entry(self.search_entry)
        self.search_entry.connect("search-changed", self._search_changed)
        self.search_entry.connect("next-match", lambda *_: self._step(1))
        self.search_entry.connect("previous-match", lambda *_: self._step(-1))
        self.search_entry.connect("activate", lambda *_: self._step(1))
        prev.connect("clicked", lambda *_: self._step(-1))
        nxt.connect("clicked", lambda *_: self._step(1))
        self.search_bar.connect("notify::search-mode-enabled", self._search_mode)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content.append(self.search_bar)
        self.overlay = Gtk.Overlay()
        self.overlay.set_child(self.scroller)
        self.overlay.set_hexpand(True); self.overlay.set_vexpand(True)
        self.view.overlay = self.overlay
        content.append(self.overlay)
        self.split = Adw.OverlaySplitView()
        self.split.set_min_sidebar_width(168)
        self.split.set_max_sidebar_width(220)
        self.split.set_sidebar_width_fraction(0.2)
        self.split.set_sidebar(side)
        self.split.set_content(content)
        self.split.set_show_sidebar(True)
        self.split.set_hexpand(True); self.split.set_vexpand(True)
        self.append(self.split)

        v = self.view
        v.connect("page-changed", self._page_changed)
        v.connect("zoom-changed", lambda *_: self.emit("state"))
        v.connect("selection-changed", lambda *_: self.emit("state"))
        v.connect("scrolled", lambda _v, f: self.emit("scrolled", f))
        v.connect("view-mode-changed", lambda *_: self.emit("state"))
        v.connect("message", lambda _v, m: self.emit("toast", m))
        v.connect("tool-done", lambda *_: self.emit("tool-done"))
        self.thumbs.connect("page-activated", lambda _t, i: self.view.scroll_to_page(i))
        self.outline.connect("goto", lambda _o, page, dest: self.view.scroll_to_point(page, dest))
        self.outline.connect("add-request", lambda *_: self._add_bookmark())
        self.outline.connect("rename-request", lambda _o, idx, title: self._rename_bookmark(idx, title))
        self.outline.connect("delete-request", lambda _o, idx: self._delete_bookmark(idx))
        self.outline.connect("retarget-request", lambda _o, idx: self._retarget_bookmark(idx))
        self._ids = [
            doc.connect("state-changed", self._doc_state),
            doc.connect("changed", self._doc_changed),
        ]

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._key)
        self.view.add_controller(keys)

    # ------------------------------------------------------------------
    def close(self):
        for h in self._ids:
            try:
                self.doc.disconnect(h)
            except Exception:
                pass
        self._ids = []
        self.view.detach()
        self._search_gen += 1

    def update_title(self):
        if self.tab_page:
            self.tab_page.set_title(("• " if self.doc.modified else "") + self.doc.title)
            self.tab_page.set_tooltip(self.doc.path or "")

    def _doc_state(self, *_):
        self.update_title()
        self.emit("state")

    def _doc_changed(self, doc, structure, pages):
        if structure:
            self.outline.rebuild()
            self._refresh_outline_btn()
            self.thumbs.rebuild()
            self.thumbs.select_page(self.view.current_page)
        else:
            self.thumbs.invalidate(set(pages))
        self.search_label.set_label("")

    def _page_changed(self, v, i):
        self.thumbs.select_page(i)
        self.emit("state")

    def _refresh_outline_btn(self):
        self.outline_btn.set_sensitive(True)
        self.outline_btn.set_tooltip_text(
            None if not self.outline.empty else "No bookmarks yet — you can add the first one here")

    def show_outline(self):
        self.split.set_show_sidebar(True)
        self.outline_btn.set_active(True)

    # ---- bookmarks ---------------------------------------------------------
    def _toc_copy(self):
        return [[e[0], e[1], e[2], dict(e[3])] if len(e) > 3 else list(e) for e in self.doc.toc()]

    def _entry_dialog(self, heading, initial, ok_label, commit):
        dlg = Adw.AlertDialog.new(heading, None)
        entry = Gtk.Entry(text=initial, activates_default=True)
        entry.set_size_request(280, -1)
        dlg.set_extra_child(entry)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("ok", ok_label)
        dlg.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("ok")
        dlg.set_close_response("cancel")
        dlg.connect("response", lambda _d, r: r == "ok" and entry.get_text().strip() and commit(entry.get_text().strip()))
        dlg.present(self.get_root())
        self._bookmark_dlg = dlg

    def _add_bookmark(self):
        page1 = self.view.current_page + 1

        def commit(title):
            before = self._toc_copy()
            after = self._toc_copy()
            at = next((k for k, e in enumerate(after) if e[2] > page1), len(after))
            after.insert(at, [1, title, page1])
            self.doc.execute(SetToc(before, after))
            self.show_outline()

        self._entry_dialog("Add bookmark", f"Page {page1}", "Add", commit)

    def _rename_bookmark(self, index, title):
        def commit(new_title):
            before = self._toc_copy()
            after = self._toc_copy()
            if 0 <= index < len(after):
                after[index][1] = new_title
                self.doc.execute(SetToc(before, after))

        self._entry_dialog("Rename bookmark", title, "Rename", commit)

    def _delete_bookmark(self, index):
        before = self._toc_copy()
        after = self._toc_copy()
        if not (0 <= index < len(after)):
            return
        level = after[index][0]
        del after[index]
        # promote the deleted entry's children one level so the tree stays valid
        for e in after[index:]:
            if e[0] <= level:
                break
            e[0] -= 1
        self.doc.execute(SetToc(before, after))

    def _retarget_bookmark(self, index):
        before = self._toc_copy()
        after = self._toc_copy()
        if 0 <= index < len(after):
            after[index][2] = self.view.current_page + 1
            del after[index][3:]   # drop the old destination so set_toc builds a fresh one
            self.doc.execute(SetToc(before, after))

    def target_pages(self):
        pages = self.thumbs.selected_pages() if self.split.get_show_sidebar() else []
        return pages or [self.view.current_page]

    def _key(self, ctl, keyval, code, state):
        if self.view.key_nav(keyval, state):
            return True
        if keyval in (Gdk.KEY_Delete, Gdk.KEY_BackSpace) and self.view.has_annot_selection:
            self.view.delete_selected()
            return True
        if keyval == Gdk.KEY_Escape:
            if self.view.stop_autoscroll():
                return True
            if self.view._editor is not None:
                self.view._close_editor(False)
                return True
            if self.search_bar.get_search_mode():
                self.search_bar.set_search_mode(False)
            self.view.clear_selection()
            self.view._clear_annot_sel()
            self.emit("tool-done")
            return True
        return False

    def replace_in_annotations(self, find, repl):
        """Replace text in text boxes, notes and table cells (one undo step).

        Returns (annotations changed, replacements made). Page text itself and
        form field values are not touched — this is for the text you added.
        """
        if not find:
            return (0, 0)
        cmds, changed, total = [], 0, 0
        for i in range(self.doc.n_pages):
            for a in self.doc.annots(i):
                if a["kind"] not in ("freetext", "note", "table"):
                    continue
                spec = self.doc.spec_of(i, a["uid"])
                if not spec:
                    continue
                after = None
                if spec["type"] in ("freetext", "note"):
                    text = spec.get("text", "")
                    if find in text:
                        n = text.count(find)
                        after = dict(spec, text=text.replace(find, repl), modified=pdf_date())
                        if spec["type"] == "freetext":
                            after["rect"] = self.view._fit_rect(after["text"], spec["fontsize"], spec["rect"])
                        total += n
                else:  # table: replace inside every cell
                    cells = table_cells(spec)
                    n = sum(c.count(find) for row in cells for c in row)
                    if n:
                        grid = [[c.replace(find, repl) for c in row] for row in cells]
                        after = table_autogrow(dict(spec, cells=grid, modified=pdf_date()))
                        total += n
                if after is not None:
                    cmds.append(UpdateAnnot(i, a["uid"], spec, after))
                    changed += 1
        if cmds:
            self.doc.execute(cmds[0] if len(cmds) == 1 else Batch(cmds))
        return (changed, total)

    # ---- search -----------------------------------------------------------
    def show_search(self):
        self.search_bar.set_search_mode(True)
        self.search_entry.grab_focus()

    def _search_mode(self, *_):
        if not self.search_bar.get_search_mode():
            self._search_gen += 1
            self.view.clear_search()
            self.search_label.set_label("")
            self.view.grab_focus()

    def _search_changed(self, entry):
        text = entry.get_text()
        self._search_gen += 1
        gen = self._search_gen
        if not text:
            self.view.clear_search()
            self.search_label.set_label("")
            return

        def work():
            hits = self.doc.search(text, lambda: gen != self._search_gen)
            if hits is not None:
                GLib.idle_add(self._search_done, hits, gen)

        threading.Thread(target=work, daemon=True).start()

    def _search_done(self, hits, gen):
        if gen != self._search_gen:
            return False
        self.view.set_search_hits(hits)
        self.view.goto_hit(first=True)
        self._update_count()
        return False

    def _update_count(self):
        n = self.view.hit_count
        if n == 0:
            self.search_label.set_label("No results" if self.search_entry.get_text() else "")
        else:
            self.search_label.set_label(f"{self.view.hit_index + 1} of {n}")

    def _step(self, d):
        self.view.goto_hit(step=d)
        self._update_count()
