"""Main window: header bar, two tab panes (split view), floating tool palette."""
from __future__ import annotations

import os
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk

from .document import (
    Document, PasswordRequired, CropPages, DeletePages, InsertBlank, InsertPDF, MovePage, RotatePages,
)
from .docpage import DocPage
from . import settings, style, themes
from .recent import RecentView
from . import signature as sigmod
from .printing import print_document
from .pageview import PALETTE
from .toolbar import ToolBar

ZOOM_PRESETS = [50, 75, 100, 125, 150, 200, 300, 400]


class Pane(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.tab_view = Adw.TabView()
        self.tab_bar = Adw.TabBar()
        self.tab_bar.set_view(self.tab_view)
        self.tab_bar.set_autohide(False)
        self.tab_view.set_vexpand(True)
        self.tab_view.set_hexpand(True)
        self.append(self.tab_bar)
        self.append(self.tab_view)
        self.set_hexpand(True)

    def docpages(self):
        return [self.tab_view.get_nth_page(i).get_child() for i in range(self.tab_view.get_n_pages())]

    def current(self):
        p = self.tab_view.get_selected_page()
        return p.get_child() if p else None


class FolioWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Folio")
        self.set_default_size(1280, 820)
        self.maximize()   # open full screen-size (maximized) by default
        win_state = settings.load().get("window") or {}
        if win_state.get("w") and win_state.get("h"):
            self.set_default_size(int(win_state["w"]), int(win_state["h"]))
        if win_state.get("max") is False:
            self.unmaximize()
        self.docs = {}
        self._menu_page = None
        self._force_close = set()
        self._prefer_home = False   # Start Page while documents stay open in their tabs
        self.tool = "select"
        self.link_scroll = False
        self.invert = False
        self._syncing = False
        self._closing = False
        self.styles = style.merge_saved(style.default_styles(), settings.load().get("styles"))
        self.table_size = (3, 3)

        self._build_ui()
        self._build_actions()
        self.connect("close-request", self._on_close_request)

        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self._on_drop)
        self.add_controller(drop)
        self.refresh_ui()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_ui(self):
        self.pane1, self.pane2 = Pane(), Pane()
        self.panes = [self.pane1, self.pane2]
        self.active_pane = self.pane1
        for p in self.panes:
            p.tab_view.connect("close-page", self._on_close_page)
            p.tab_view.set_menu_model(self._tab_menu())
            p.tab_view.connect("setup-menu", self._on_setup_menu, p)
            p.tab_view.connect("notify::selected-page", lambda *_: self.refresh_ui())
            p.tab_view.connect("page-detached", self._on_detached)
            p.tab_view.connect("page-attached", lambda *_: self.refresh_ui())
            click = Gtk.GestureClick()
            click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            click.connect("pressed", lambda g, n, x, y, pane=p: self._set_active(pane))
            p.add_controller(click)
        self.pane2.set_visible(False)

        self.paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        self.paned.set_start_child(self.pane1)
        self.paned.set_end_child(self.pane2)
        self.paned.set_resize_start_child(True)
        self.paned.set_resize_end_child(True)
        self.paned.set_shrink_start_child(False)
        self.paned.set_shrink_end_child(False)

        overlay = Gtk.Overlay()
        overlay.set_child(self.paned)
        self.toolbars = []

        welcome = self.recent_view = RecentView(self.open_dialog, self._open_recent, self.new_blank_dialog,
                                                on_back=self.show_documents)

        self.stack = Gtk.Stack()
        self.stack.add_named(welcome, "welcome")
        self.stack.add_named(overlay, "main")

        self.toasts = Adw.ToastOverlay()
        self.toasts.set_child(self.stack)

        self.header = Adw.HeaderBar()
        self.win_title = Adw.WindowTitle(title="Folio", subtitle="")
        self.header.set_title_widget(self.win_title)

        open_btn = Gtk.Button(icon_name="document-open-symbolic", tooltip_text="Open (Ctrl+O)")
        open_btn.set_action_name("win.open")
        self.home_btn = Gtk.Button(icon_name="go-home-symbolic", tooltip_text="Start page (Ctrl+Shift+H)")
        self.home_btn.set_action_name("win.home")
        self.sidebar_btn = Gtk.ToggleButton(icon_name="sidebar-show-symbolic", tooltip_text="Page thumbnails (F9)")
        self.sidebar_btn.set_action_name("win.sidebar")
        undo = Gtk.Button(icon_name="edit-undo-symbolic", tooltip_text="Undo (Ctrl+Z)")
        undo.set_action_name("win.undo")
        redo = Gtk.Button(icon_name="edit-redo-symbolic", tooltip_text="Redo (Ctrl+Shift+Z)")
        redo.set_action_name("win.redo")
        ur = Gtk.Box(); ur.add_css_class("linked"); ur.append(undo); ur.append(redo)
        self.header.pack_start(open_btn)
        self.header.pack_start(self.home_btn)
        self.header.pack_start(self.sidebar_btn)
        self.header.pack_start(ur)

        menu = Gio.Menu()
        sec = Gio.Menu()
        sec.append("New Blank PDF…", "win.new")
        sec.append("Start Page", "win.home")
        menu.append_section(None, sec)
        sec = Gio.Menu()
        sec.append("Save (overwrite original)", "win.save")
        sec.append("Save a Copy…", "win.save-copy")
        sec.append("Save As…", "win.save-as")
        menu.append_section(None, sec)
        sec = Gio.Menu()
        sec.append("Print…", "win.print")
        sec.append("Merge PDFs…", "win.merge")
        sec.append("Export Pages as Images…", "win.export-images")
        sec.append("Split into Single Pages…", "win.split-doc")
        menu.append_section(None, sec)
        sec = Gio.Menu()
        tm = Gio.Menu()
        for key in themes.ORDER:
            item = Gio.MenuItem.new(themes.LABELS[key], None)
            item.set_action_and_target_value("win.theme", GLib.Variant.new_string(key))
            tm.append_item(item)
        sec.append_submenu("Theme", tm)
        menu.append_section(None, sec)
        sec = Gio.Menu()
        sec.append("Document Outline", "win.show-outline")
        sec.append("Find and Replace in Text Boxes…", "win.find-replace")
        sec.append("Keyboard Shortcuts", "win.shortcuts")
        sec.append("Author Name…", "win.author")
        sec.append("Link Scrolling in Split View", "win.link-scroll")
        sec.append("Invert Page Colors", "win.invert")
        sec.append("Fullscreen", "win.fullscreen")
        menu.append_section(None, sec)
        sec = Gio.Menu()
        sec.append("About Folio", "app.about")
        sec.append("Quit", "app.quit")
        menu.append_section(None, sec)
        menu_btn = Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, primary=True,
                                  tooltip_text="Main menu")
        self.header.pack_end(menu_btn)

        self.split_btn = Gtk.ToggleButton(icon_name="folio-split-symbolic", tooltip_text="Split view (Ctrl+\\)")
        self.split_btn.set_action_name("win.split")
        self.header.pack_end(self.split_btn)
        self.tools_btn = Gtk.ToggleButton(icon_name="folio-tools-symbolic", tooltip_text="Annotation tools (Ctrl+E)")
        self.tools_btn.set_action_name("win.show-tools")
        self.header.pack_end(self.tools_btn)
        find_btn = Gtk.Button(icon_name="edit-find-symbolic", tooltip_text="Find (Ctrl+F)")
        find_btn.set_action_name("win.find")
        self.header.pack_end(find_btn)

        zout = Gtk.Button(icon_name="zoom-out-symbolic", tooltip_text="Zoom out (Ctrl+-)")
        zout.set_action_name("win.zoom-out")
        zin = Gtk.Button(icon_name="zoom-in-symbolic", tooltip_text="Zoom in (Ctrl++)")
        zin.set_action_name("win.zoom-in")
        zm = Gio.Menu()
        sv = Gio.Menu()
        for key, label in (("single", "Single Page"), ("continuous", "Continuous"),
                           ("facing-single", "Two Pages"), ("facing", "Two Pages Continuous")):
            item = Gio.MenuItem.new(label, None)
            item.set_action_and_target_value("win.view-mode", GLib.Variant.new_string(key))
            sv.append_item(item)
        sv.append("First Page Alone (cover)", "win.view-cover")
        zm.append_section("Page Layout", sv)
        s1 = Gio.Menu()
        s1.append("Fit Width", "win.zoom-fit-width")
        s1.append("Fit Page", "win.zoom-fit-page")
        zm.append_section(None, s1)
        s2 = Gio.Menu()
        for p in ZOOM_PRESETS:
            s2.append(f"{p}%", f"win.zoom-set({p})")
        zm.append_section(None, s2)
        self.zoom_btn = Gtk.MenuButton(label="100%", menu_model=zm, tooltip_text="Zoom")
        self.zoom_btn.set_size_request(72, -1)
        zbox = Gtk.Box(); zbox.add_css_class("linked")
        zbox.append(zout); zbox.append(self.zoom_btn); zbox.append(zin)
        self.header.pack_end(zbox)

        save_menu = Gio.Menu()
        save_menu.append("Save (overwrite original)", "win.save")
        save_menu.append("Save a Copy…", "win.save-copy")
        save_menu.append("Save As…", "win.save-as")
        self.save_btn = Adw.SplitButton(icon_name="document-save-symbolic", menu_model=save_menu,
                                        tooltip_text="Save to the original file (Ctrl+S) — arrow for more")
        self.save_btn.set_action_name("win.save")
        self.header.pack_end(self.save_btn)

        tv = Adw.ToolbarView()
        tv.add_top_bar(self.header)
        tv.set_content(self.toasts)
        self.set_content(tv)

    # ---- drawing styles ----------------------------------------------------
    def set_style(self, tool, **kw):
        """Change colour / opacity / width / size of one tool (shared by every open view)."""
        st = self.styles.get(tool)
        if st is None:
            return
        for k, v in kw.items():
            if k == "color":
                st["color"] = tuple(float(x) for x in v)
            elif k in ("opacity", "width", "size") and (k in st or k == "opacity"):
                st[k] = float(v)
        self._styles_changed()

    def _styles_changed(self):
        data = settings.load()
        data["styles"] = style.serializable(self.styles)
        settings.save(data)
        self.sync_toolbars()
        for dp in self.all_docpages():
            dp.view.refresh_bars()

    def set_table_size(self, rows, cols):
        self.table_size = (int(rows), int(cols))
        for dp in self.all_docpages():
            dp.view.table_size = self.table_size
        self.set_tool("table")

    # ------------------------------------------------------------------
    # actions
    # ------------------------------------------------------------------
    def _act(self, name, cb, accels=None, param=None, state=None):
        if state is not None:
            a = Gio.SimpleAction.new_stateful(name, param, state)
            a.connect("change-state", cb)
        else:
            a = Gio.SimpleAction.new(name, param)
            a.connect("activate", cb)
        self.add_action(a)
        if accels:
            self.get_application().set_accels_for_action(f"win.{name}", accels)
        return a

    def _build_actions(self):
        V = GLib.Variant
        self._act("open", lambda *_: self.open_dialog(), ["<primary>o"])
        self._act("new", lambda *_: self.new_blank_dialog(), ["<primary>n"])
        self._act("home", lambda *_: self.show_home(), ["<primary><shift>h"])
        self.a_save = self._act("save", lambda *_: self.save_current(), ["<primary>s"])
        self._act("save-as", lambda *_: self.save_as(), ["<primary><shift>s"])
        self._act("save-copy", lambda *_: self.save_copy(), ["<primary><alt>s"])
        self._act("tab-show-folder", lambda *_: self._tab_show_folder())
        self._act("tab-copy-path", lambda *_: self._tab_copy_path())
        self._act("tab-close", lambda *_: self._tab_close())
        self._act("tab-close-save", lambda *_: self._tab_close_save())
        self._act("tab-close-save-copy", lambda *_: self._tab_close_save_copy())
        self._act("close-tab", lambda *_: self.close_current_tab(), ["<primary>w"])
        self._act("find", lambda *_: self._with_page(lambda dp: dp.show_search()), ["<primary>f"])
        self._act("find-replace", lambda *_: self._find_replace_dialog(), ["<primary>h"])
        self._act("shortcuts", lambda *_: self._show_shortcuts(), ["<primary>question"])
        self._act("find-next", lambda *_: self._with_page(lambda dp: dp._step(1)), ["<primary>g", "F3"])
        self._act("find-prev", lambda *_: self._with_page(lambda dp: dp._step(-1)), ["<primary><shift>g", "<shift>F3"])
        self.a_undo = self._act("undo", self._undo, ["<primary>z"])
        self.a_redo = self._act("redo", self._redo, ["<primary><shift>z", "<primary>y"])
        self._act("copy", self._copy, ["<primary>c"])
        self._act("fullscreen", lambda *_: self._toggle_fullscreen(), ["F11"])

        # zoom
        self._act("zoom-in", lambda *_: self._with_page(lambda dp: dp.view.zoom_in()),
                  ["<primary>plus", "<primary>equal", "<primary>KP_Add"])
        self._act("zoom-out", lambda *_: self._with_page(lambda dp: dp.view.zoom_out()),
                  ["<primary>minus", "<primary>KP_Subtract"])
        self._act("zoom-fit-width", lambda *_: self._with_page(lambda dp: dp.view.fit_width()), ["<primary>0"])
        self._act("zoom-fit-page", lambda *_: self._with_page(lambda dp: dp.view.fit_page()), ["<primary>9"])
        self._act("zoom-set", lambda a, p: self._with_page(lambda dp: dp.view.set_zoom_pct(p.get_int32())),
                  param=V.new_int32(0).get_type())
        self.add_action(Gio.SimpleAction.new("noop", None))

        # pages
        self._act("page-rotate-left", lambda *_: self._rotate(-90), ["<primary>bracketleft"])
        self._act("page-rotate-right", lambda *_: self._rotate(90), ["<primary>bracketright"])
        self._act("page-delete", lambda *_: self._delete_pages(), ["<primary>Delete"])
        self._act("page-insert-before", lambda *_: self._insert_blank(False))
        self._act("page-insert-after", lambda *_: self._insert_blank(True), ["<primary><shift>n"])
        self._act("page-insert-pdf", lambda *_: self._insert_pdf())
        self._act("page-extract", lambda *_: self._extract())
        self._act("page-crop-reset", lambda *_: self._reset_crop())
        self._act("print", lambda *_: self._print_current(), ["<primary>p"])
        self._act("merge", lambda *_: self._merge_dialog())
        self._act("split-doc", lambda *_: self._split_dialog())
        self._act("export-images", lambda *_: self._export_images_dialog())
        self._act("page-move-up", lambda *_: self._move_page(-1), ["<alt>Up"])
        self._act("page-move-down", lambda *_: self._move_page(1), ["<alt>Down"])

        # toggles
        self.a_tools = self._act("show-tools", self._toggle_tools, ["<primary>e"], state=V.new_boolean(True))
        self._act("show-outline", lambda *_: self._with_page(lambda dp: dp.show_outline()), ["F8"])
        self._act("author", lambda *_: self._ask_author())
        self.a_view = self._act("view-mode", self._view_mode_changed, param=V.new_string("").get_type(),
                                state=V.new_string(settings.load().get("view_mode", "continuous")))
        self.a_cover = self._act("view-cover", self._cover_changed,
                                 state=V.new_boolean(bool(settings.load().get("cover", False))))
        self.a_theme = self._act("theme", lambda a, v: self.get_application().set_theme(v.get_string()),
                                 param=V.new_string("").get_type(),
                                 state=V.new_string(self.get_application().theme))
        self.a_sidebar = self._act("sidebar", self._toggle_sidebar, ["F9"], state=V.new_boolean(True))
        self.a_split = self._act("split", self._toggle_split, ["<primary>backslash"], state=V.new_boolean(False))
        self._act("link-scroll", self._toggle_link, state=V.new_boolean(False))
        self._act("invert", self._toggle_invert, ["<primary>i"], state=V.new_boolean(False))
        self.a_tool = self._act("tool", self._tool_changed, param=V.new_string("").get_type(),
                                state=V.new_string("select"))

    # helpers
    def all_docpages(self):
        return self.pane1.docpages() + self.pane2.docpages()

    def current(self):
        dp = self.active_pane.current()
        if dp is None:
            other = self.pane2 if self.active_pane is self.pane1 else self.pane1
            dp = other.current()
        return dp

    def _with_page(self, fn):
        dp = self.current()
        if dp:
            fn(dp)

    def toast(self, text):
        self.toasts.add_toast(Adw.Toast.new(text))

    def error(self, heading, body):
        dlg = Adw.AlertDialog.new(heading, body)
        dlg.add_response("ok", "OK")
        dlg.present(self)

    # ---- clipboard / undo with text-entry awareness ---------------------------
    def _focus_text(self):
        f = self.get_focus()
        return f if isinstance(f, (Gtk.Text, Gtk.TextView)) else None

    def _copy(self, *_):
        f = self._focus_text()
        if f is not None:
            f.activate_action("clipboard.copy", None) if isinstance(f, Gtk.Text) else f.emit("copy-clipboard")
            return
        self._with_page(lambda dp: dp.view.copy_selection())

    def _undo(self, *_):
        f = self._focus_text()
        if f is not None and isinstance(f, Gtk.Text):
            f.activate_action("text.undo", None)
            return
        self._with_page(lambda dp: dp.doc.undo())

    def _redo(self, *_):
        f = self._focus_text()
        if f is not None and isinstance(f, Gtk.Text):
            f.activate_action("text.redo", None)
            return
        self._with_page(lambda dp: dp.doc.redo())

    # ---- toggles -------------------------------------------------------------
    def _ask_author(self):
        app = self.get_application()
        dlg = Adw.AlertDialog.new("Author name", "This name is saved on the notes and annotations you add.")
        entry = Gtk.Entry(text=app.author_name(), activates_default=True)
        dlg.set_extra_child(entry)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("save", "Save")
        dlg.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("save")
        dlg.set_close_response("cancel")
        dlg.connect("response", lambda d, r: r == "save" and app.set_author(entry.get_text()))
        dlg.present(self)

    def _view_mode_changed(self, action, value):
        mode = value.get_string()
        action.set_state(value)
        data = settings.load()
        data["view_mode"] = mode
        settings.save(data)
        for dp in self.all_docpages():       # one preference for every open document
            dp.view.set_view_mode(mode)

    def _cover_changed(self, action, value):
        action.set_state(value)
        data = settings.load()
        data["cover"] = value.get_boolean()
        settings.save(data)
        for dp in self.all_docpages():
            dp.view.set_cover(value.get_boolean())

    def sync_theme_action(self):
        self.a_theme.set_state(GLib.Variant.new_string(self.get_application().theme))

    def _toggle_sidebar(self, action, value):
        action.set_state(value)
        for dp in self.all_docpages():
            dp.split.set_show_sidebar(value.get_boolean())

    def _toggle_tools(self, action, value):
        action.set_state(value)
        if not value.get_boolean() and self.tool != "select":
            self.set_tool("select")
        self.refresh_ui()

    def _toggle_link(self, action, value):
        action.set_state(value)
        self.link_scroll = value.get_boolean()

    def _toggle_invert(self, action, value):
        action.set_state(value)
        self.invert = value.get_boolean()
        for dp in self.all_docpages():
            dp.view.set_invert(self.invert)

    def _toggle_fullscreen(self):
        if self.is_fullscreen():
            self.unfullscreen()
        else:
            self.fullscreen()

    # ---- shortcuts dialog ----------------------------------------------------
    SHORTCUTS = (
        ("File", (("Open a PDF", "<Control>o"), ("New blank PDF", "<Control>n"),
                  ("Start page", "<Control><Shift>h"),
                  ("Save", "<Control>s"), ("Save As", "<Control><Shift>s"),
                  ("Print", "<Control>p"), ("Close tab", "<Control>w"), ("Quit", "<Control>q"))),
        ("Editing", (("Undo", "<Control>z"), ("Redo", "<Control><Shift>z"),
                     ("Copy selected text", "<Control>c"), ("Find", "<Control>f"),
                     ("Find next / previous", "<Control>g"),
                     ("Find and replace in text boxes", "<Control>h"),
                     ("Delete selected annotation", "Delete"))),
        ("View", (("Annotation tools", "<Control>e"), ("Pages sidebar", "F9"), ("Outline", "F8"),
                  ("Invert page colours", "<Control>i"), ("Fullscreen", "F11"),
                  ("Split view", "<Control>backslash"), ("Zoom in / out", "<Control>plus"),
                  ("Fit width / fit page", "<Control>0"), ("Keyboard shortcuts", "<Control>question"))),
        ("Pages", (("Rotate page left / right", "<Control>bracketleft"),
                   ("Insert blank page after", "<Control><Shift>n"), ("Delete pages", "<Control>Delete"),
                   ("Move page up / down", "<Alt>Up"))),
    )

    def _show_shortcuts(self):
        dlg = Adw.Dialog()
        dlg.set_title("Keyboard Shortcuts")
        dlg.set_content_width(520)
        dlg.set_content_height(560)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        for m in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{m}")(16)
        for section, rows in self.SHORTCUTS:
            head = Gtk.Label(label=section, xalign=0)
            head.add_css_class("heading")
            box.append(head)
            lst = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
            lst.add_css_class("boxed-list")
            for label, accel in rows:
                row = Gtk.Box(spacing=12)
                row.set_margin_start(10); row.set_margin_end(10)
                row.set_margin_top(7); row.set_margin_bottom(7)
                row.append(Gtk.Label(label=label, xalign=0, hexpand=True))
                sc = Gtk.ShortcutLabel(accelerator=accel)
                sc.set_disabled_text("")
                row.append(sc)
                lst.append(row)
            box.append(lst)
        sw = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        sw.set_child(box)
        dlg.set_child(sw)
        dlg.present(self)
        self._shortcuts_dlg = dlg

    def _find_replace_dialog(self):
        dp = self.current()
        if not dp:
            return
        dlg = Adw.AlertDialog.new(
            "Find and replace",
            "Replaces text inside the text boxes, notes and table cells you added "
            "(page text and form fields are not changed). One undo step for all of it.")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        find = Gtk.Entry(placeholder_text="Find", activates_default=True)
        repl = Gtk.Entry(placeholder_text="Replace with")
        box.append(find)
        box.append(repl)
        dlg.set_extra_child(box)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("ok", "Replace All")
        dlg.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("ok")
        dlg.set_close_response("cancel")

        def resp(_d, r):
            if r != "ok":
                return
            needle = find.get_text()
            if not needle:
                self.toast("Type something to find first")
                return
            changed, total = dp.replace_in_annotations(needle, repl.get_text())
            self.toast(f"Replaced {total} occurrence(s) in {changed} item(s)" if total
                       else f"“{needle}” not found in any text box, note or table")

        dlg.connect("response", resp)
        dlg.present(self)
        self._replace_dlg = dlg

    # ---- remembering the window and where you were ---------------------------
    def _save_window_state(self):
        data = settings.load()
        prev = data.get("window") or {}
        if self.is_maximized():
            # the live size is the screen's, not a useful restored window size
            w, h = prev.get("w", 1280), prev.get("h", 820)
        else:
            w, h = self.get_width(), self.get_height()
        data["window"] = {"w": int(w), "h": int(h), "max": bool(self.is_maximized())}
        settings.save(data)

    def _save_positions(self):
        try:
            data = settings.load()
            pos = data.get("positions") or {}
            for dp in self.all_docpages():
                if dp.doc.path:
                    pos[dp.doc.path] = {"page": int(dp.view.current_page),
                                        "zoom": round(float(dp.view.zoom_pct), 1),
                                        "t": int(time.time())}
            if len(pos) > 120:
                pos = dict(sorted(pos.items(), key=lambda kv: kv[1].get("t", 0))[-120:])
            data["positions"] = pos
            settings.save(data)
        except Exception:
            pass

    def _schedule_save_positions(self):
        if getattr(self, "_pos_timer", 0):
            GLib.source_remove(self._pos_timer)
        self._pos_timer = GLib.timeout_add(600, lambda: (self._save_positions(),
                                                         setattr(self, "_pos_timer", 0),
                                                         GLib.SOURCE_REMOVE)[2])

    def _restore_position(self, dp):
        if not dp.doc.path:
            return
        saved = (settings.load().get("positions") or {}).get(dp.doc.path)
        if not saved:
            return

        def apply():
            try:
                if saved.get("zoom"):
                    dp.view.set_zoom_pct(float(saved["zoom"]))
                if saved.get("page"):
                    dp.view.scroll_to_page(min(int(saved["page"]), dp.doc.n_pages - 1))
            except Exception:
                pass
            return GLib.SOURCE_REMOVE

        GLib.timeout_add(450, apply)

    def _tool_changed(self, action, value):
        name = value.get_string()
        action.set_state(value)
        self.tool = name
        for dp in self.all_docpages():
            dp.view.tool = name
            dp.view.clear_selection()
            if name != "select":
                dp.view._clear_annot_sel()
            dp.view.refresh_bars()
        self.sync_toolbars()
        self.refresh_ui()
        if name == "signature" and not sigmod.has_signature():
            GLib.idle_add(lambda: (self._ensure_signature(), GLib.SOURCE_REMOVE)[1])

    def _ensure_signature(self):
        """Open the signature pad if there's no saved signature yet."""
        if sigmod.has_signature():
            return
        if getattr(self, "_sig_dlg", None) is not None:
            return

        def saved():
            self._sig_dlg = None
            self.toast("Signature saved — click a page to sign it")

        def closed():
            was_saving = self._sig_dlg is None
            self._sig_dlg = None
            if not was_saving and not sigmod.has_signature() and self.tool == "signature":
                self.set_tool("select")

        self._sig_dlg = True  # placeholder until the dialog object exists
        dlg = sigmod.show_signature_dialog(self, saved, closed)
        self._sig_dlg = dlg

    def set_tool(self, name):
        self.a_tool.change_state(GLib.Variant.new_string(name))

    def sync_toolbars(self):
        for bar in self.toolbars:
            bar.sync()

    def _update_color_ui(self):
        self.sync_toolbars()

    # ------------------------------------------------------------------
    # opening documents
    # ------------------------------------------------------------------
    def open_dialog(self):
        dlg = Gtk.FileDialog(title="Open PDF")
        flt = Gtk.FileFilter(name="PDF documents")
        flt.add_mime_type("application/pdf")
        flt.add_suffix("pdf")
        store = Gio.ListStore.new(Gtk.FileFilter)
        store.append(flt)
        dlg.set_filters(store)
        dlg.set_default_filter(flt)

        def done(d, res):
            try:
                files = d.open_multiple_finish(res)
            except GLib.Error:
                return
            for i in range(files.get_n_items()):
                self.open_path(files.get_item(i).get_path())

        dlg.open_multiple(self, None, done)

    def _on_drop(self, target, value, x, y):
        for f in value.get_files():
            p = f.get_path()
            if p:
                self.open_path(p)
        return True

    def open_path(self, path, pane=None, password=None):
        path = os.path.abspath(path)
        pane = pane or self.active_pane
        doc = self.docs.get(path)
        if doc is None:
            try:
                doc = Document.open_path(path, password)
            except PasswordRequired:
                self._ask_password(path, pane, wrong=password is not None)
                return None
            except Exception as e:
                self.error("Couldn't open file", f"{os.path.basename(path)}\n\n{e}")
                return None
            self.docs[path] = doc
        settings.recent_add(path)
        dp = self._add_view(doc, pane)
        self._restore_position(dp)
        return dp

    def _ask_password(self, path, pane, wrong=False):
        dlg = Adw.AlertDialog.new("Password required",
                                  ("Wrong password. " if wrong else "") + f"“{os.path.basename(path)}” is encrypted.")
        entry = Gtk.PasswordEntry(show_peek_icon=True, activates_default=True)
        dlg.set_extra_child(entry)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("open", "Open")
        dlg.set_response_appearance("open", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("open")
        dlg.set_close_response("cancel")
        dlg.connect("response", lambda d, r: r == "open" and self.open_path(path, pane, entry.get_text()))
        dlg.present(self)

    def _open_recent(self, path):
        if not os.path.exists(path):
            settings.recent_remove(path)
            self.recent_view.refresh()
            self.toast("That file no longer exists")
            return
        self.open_path(path)

    def _add_view(self, doc, pane):
        self._prefer_home = False
        dp = DocPage(doc)
        dp.view.tool = self.tool
        dp.view.styles = self.styles
        dp.view.table_size = self.table_size
        dp.view.connect("style-changed", lambda *_: self._styles_changed())
        dp.view.set_invert(self.invert)
        dp.split.set_show_sidebar(self.a_sidebar.get_state().get_boolean())
        dp.view.view_mode = self.a_view.get_state().get_string()
        dp.view.cover = self.a_cover.get_state().get_boolean()
        dp.connect("state", lambda *_: self.refresh_ui())
        dp.connect("scrolled", self._on_scrolled, pane)
        dp.connect("toast", lambda _d, m: self.toast(m))
        dp.connect("tool-done", lambda *_: self.set_tool("select"))
        dp.view.connect("page-changed", lambda *_: self._schedule_save_positions())
        dp.view.connect("zoom-changed", lambda *_: self._schedule_save_positions())
        dp.view.connect("need-signature", lambda *_: self._ensure_signature())
        if doc.has_forms:
            GLib.idle_add(lambda: (self.toast("This PDF has form fields — click a field to fill it in"),
                                   GLib.SOURCE_REMOVE)[1])
        bar = ToolBar(self)
        dp.overlay.add_overlay(bar)
        dp.toolbar = bar
        self.toolbars.append(bar)
        bar.set_visible(self.a_tools.get_state().get_boolean())
        page = pane.tab_view.append(dp)
        dp.tab_page = page
        dp.update_title()
        pane.tab_view.set_selected_page(page)
        self._set_active(pane)
        self.refresh_ui()
        GLib.idle_add(lambda: (dp.view.grab_focus(), GLib.SOURCE_REMOVE)[1])
        return dp

    # ------------------------------------------------------------------
    # panes / split
    # ------------------------------------------------------------------
    def _set_active(self, pane):
        self.active_pane = pane
        for p in self.panes:
            (p.remove_css_class if p is pane else p.add_css_class)("pane-inactive")
        self.refresh_ui()

    def _toggle_split(self, action, value):
        on = value.get_boolean()
        action.set_state(value)
        self.pane2.set_visible(on)
        if on:
            w = self.get_width() or 1280
            self.paned.set_position(w // 2)
            if self.pane2.tab_view.get_n_pages() == 0:
                cur = self.pane1.current()
                if cur:
                    self._add_view(cur.doc, self.pane2)
            self._set_active(self.pane2 if self.pane2.current() else self.pane1)
        else:
            for page in [self.pane2.tab_view.get_nth_page(i) for i in range(self.pane2.tab_view.get_n_pages())]:
                dp = page.get_child()
                if any(p.doc is dp.doc for p in self.pane1.docpages()):
                    self.pane2.tab_view.close_page(page)
                else:
                    self.pane2.tab_view.transfer_page(page, self.pane1.tab_view, self.pane1.tab_view.get_n_pages())
            self._set_active(self.pane1)
        self.refresh_ui()

    def _on_scrolled(self, dp, frac, pane):
        if not self.link_scroll or self._syncing or not self.pane2.get_visible():
            return
        other = self.pane2 if pane is self.pane1 else self.pane1
        if dp is not pane.current():
            return
        target = other.current()
        if target:
            self._syncing = True
            try:
                target.view.set_scroll_fraction(frac)
            finally:
                self._syncing = False

    def _on_detached(self, tab_view, page, pos):
        GLib.idle_add(self._after_detach)

    def _after_detach(self):
        if self._closing:
            return False
        # forget documents that no longer have a view
        alive = {id(dp.toolbar) for dp in self.all_docpages()}
        self.toolbars = [b for b in self.toolbars if id(b) in alive]
        used = {id(dp.doc) for dp in self.all_docpages()}
        for path, doc in list(self.docs.items()):
            if id(doc) not in used:
                del self.docs[path]
        if self.pane2.get_visible() and self.pane2.tab_view.get_n_pages() == 0:
            self.a_split.change_state(GLib.Variant.new_boolean(False))
        elif self.pane1.tab_view.get_n_pages() == 0 and self.pane2.tab_view.get_n_pages() > 0:
            for page in [self.pane2.tab_view.get_nth_page(i) for i in range(self.pane2.tab_view.get_n_pages())]:
                self.pane2.tab_view.transfer_page(page, self.pane1.tab_view, 0)
            self.a_split.change_state(GLib.Variant.new_boolean(False))
        self.refresh_ui()
        return False

    # ------------------------------------------------------------------
    # closing
    # ------------------------------------------------------------------
    def close_current_tab(self):
        pane = self.active_pane
        if pane.tab_view.get_selected_page() is None:
            pane = self.pane2 if pane is self.pane1 else self.pane1
        page = pane.tab_view.get_selected_page()
        if page:
            pane.tab_view.close_page(page)

    def _on_close_page(self, tab_view, page):
        self._save_positions()
        dp = page.get_child()
        shared = sum(1 for p in self.all_docpages() if p.doc is dp.doc) > 1
        if id(page) in self._force_close:
            self._force_close.discard(id(page))
            dp.close()
            tab_view.close_page_finish(page, True)
            return True
        if dp.doc.modified and not shared:
            dlg = Adw.AlertDialog.new(f"Save changes to “{dp.doc.title}”?",
                                      "If you close without saving, your changes will be lost.")
            dlg.add_response("cancel", "Cancel")
            dlg.add_response("discard", "Discard")
            dlg.add_response("save", "Save")
            dlg.set_response_appearance("discard", Adw.ResponseAppearance.DESTRUCTIVE)
            dlg.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
            dlg.set_default_response("save")
            dlg.set_close_response("cancel")

            def finish(ok):
                if ok:
                    dp.close()
                tab_view.close_page_finish(page, ok)

            def resp(d, r):
                if r == "save":
                    self._save_doc_async(dp.doc, finish)
                else:
                    finish(r == "discard")

            dlg.connect("response", resp)
            dlg.present(self)
        else:
            dp.close()
            tab_view.close_page_finish(page, True)
        return True

    def _on_close_request(self, *_):
        self._save_window_state()
        self._save_positions()
        dirty = [d for d in self.docs.values() if d.modified]
        if not dirty or self._closing:
            return False
        dlg = Adw.AlertDialog.new("Save changes before closing?",
                                  "Unsaved changes: " + ", ".join(d.title for d in dirty))
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("discard", "Discard")
        dlg.add_response("save", "Save All")
        dlg.set_response_appearance("discard", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("save")
        dlg.set_close_response("cancel")

        def resp(d, r):
            if r == "save":
                if any(not x.path for x in dirty):
                    self.toast("Save the new document first (Save As…), or choose Discard")
                    return
                if not all(self._save_doc(x) for x in dirty):
                    return
            elif r != "discard":
                return
            self._closing = True
            self.close()

        dlg.connect("response", resp)
        dlg.present(self)
        return True

    # ------------------------------------------------------------------
    # saving
    # ------------------------------------------------------------------
    def _save_doc(self, doc):
        try:
            doc.save()
            return True
        except Exception as e:
            self.error("Couldn't save", f"{doc.title}\n\n{e}")
            return False

    def save_current(self):
        dp = self.current()
        if not dp:
            return
        if not dp.doc.path:                       # brand new document: needs a name first
            self._save_as_doc(dp.doc)
        elif self._save_doc(dp.doc):
            self.toast(f"Saved {dp.doc.title}")

    def _ask_copy_path(self, dp, cb):
        dlg = Gtk.FileDialog(title="Save a Copy")
        stem = os.path.splitext(dp.doc.title)[0]
        dlg.set_initial_name(f"{stem} (copy).pdf")
        if dp.doc.path and os.path.isdir(os.path.dirname(dp.doc.path)):
            dlg.set_initial_folder(Gio.File.new_for_path(os.path.dirname(dp.doc.path)))

        def done(d, res):
            try:
                f = d.save_finish(res)
            except GLib.Error:
                return
            path = f.get_path()
            if not path.lower().endswith(".pdf"):
                path += ".pdf"
            cb(path)

        dlg.save(self, None, done)

    def _write_copy(self, dp, path):
        try:
            dp.doc.save_copy(path)
        except Exception as e:
            self.error("Couldn't save the copy", str(e))
            return False
        self.toast(f"Saved a copy: {os.path.basename(path)}")
        return True

    def save_copy(self):
        dp = self.current()
        if dp:
            self._ask_copy_path(dp, lambda path: self._write_copy(dp, path))

    # ---- tab context menu ----------------------------------------------------
    @staticmethod
    def _tab_menu():
        m = Gio.Menu()
        s = Gio.Menu()
        s.append("Show in Folder", "win.tab-show-folder")
        s.append("Copy File Path", "win.tab-copy-path")
        m.append_section(None, s)
        s = Gio.Menu()
        s.append("Close File", "win.tab-close")
        s.append("Close and Save Original", "win.tab-close-save")
        s.append("Close and Save a Copy…", "win.tab-close-save-copy")
        m.append_section(None, s)
        return m

    def _on_setup_menu(self, tab_view, page, pane):
        if page is not None:      # None = menu closed; the action still needs the page
            self._menu_page = (pane, page)

    def _menu_target(self):
        if self._menu_page and self._menu_page[1].get_child() is not None:
            pane, page = self._menu_page
            if page in [pane.tab_view.get_nth_page(i) for i in range(pane.tab_view.get_n_pages())]:
                return pane, page
        pane = self.active_pane
        return pane, pane.tab_view.get_selected_page()

    def _tab_show_folder(self):
        pane, page = self._menu_target()
        if not page or not page.get_child().doc.path:
            return
        f = Gio.File.new_for_path(page.get_child().doc.path)
        try:
            Gtk.FileLauncher.new(f).open_containing_folder(self, None, lambda *_: None)
        except Exception as e:
            self.error("Couldn't open the folder", str(e))

    def _tab_copy_path(self):
        pane, page = self._menu_target()
        if page and page.get_child().doc.path:
            self.get_clipboard().set(page.get_child().doc.path)
            self.toast("File path copied")

    def _tab_close(self):
        pane, page = self._menu_target()
        if page:
            pane.tab_view.close_page(page)

    def _tab_close_save(self):
        pane, page = self._menu_target()
        if not page:
            return
        doc = page.get_child().doc
        if doc.modified:
            self._save_doc_async(doc, lambda ok: ok and pane.tab_view.close_page(page))
        else:
            pane.tab_view.close_page(page)

    def _tab_close_save_copy(self):
        pane, page = self._menu_target()
        if not page:
            return
        dp = page.get_child()

        def go(path):
            if self._write_copy(dp, path):
                self._force_close.add(id(page))
                pane.tab_view.close_page(page)

        self._ask_copy_path(dp, go)

    def save_as(self):
        dp = self.current()
        if dp:
            self._save_as_doc(dp.doc)

    def _save_as_doc(self, doc, then=None):
        """Ask for a file name and save; then(True/False) tells the caller how it went."""
        dlg = Gtk.FileDialog(title="Save As")
        name = doc.title
        dlg.set_initial_name(name if name.lower().endswith(".pdf") else name + ".pdf")

        def done(d, res):
            try:
                f = d.save_finish(res)
            except GLib.Error:
                if then:
                    then(False)
                return
            path = f.get_path()
            if not path.lower().endswith(".pdf"):
                path += ".pdf"
            old = doc.key
            try:
                doc.save(path)
            except Exception as e:
                self.error("Couldn't save", str(e))
                if then:
                    then(False)
                return
            self.docs.pop(old, None)
            self.docs[path] = doc
            settings.recent_add(path)
            for p in self.all_docpages():
                if p.doc is doc:
                    p.update_title()
            self.toast(f"Saved as {os.path.basename(path)}")
            if then:
                then(True)

        dlg.save(self, None, done)

    def _save_doc_async(self, doc, then):
        """Save to the document's own file, or ask for a name first when it has none yet."""
        if doc.path:
            then(self._save_doc(doc))
        else:
            self._save_as_doc(doc, then)

    # ---- new blank documents ------------------------------------------------------
    PAGE_SIZES = [("A4", 595.276, 841.89, "210 × 297 mm"), ("A5", 419.528, 595.276, "148 × 210 mm"),
                  ("A3", 841.89, 1190.551, "297 × 420 mm"), ("Letter", 612.0, 792.0, "8.5 × 11 in"),
                  ("Legal", 612.0, 1008.0, "8.5 × 14 in"), ("Tabloid", 792.0, 1224.0, "11 × 17 in"),
                  ("Custom size", None, None, "mm")]

    def new_blank_dialog(self):
        prefs = settings.load().get("new_pdf", {})
        dlg = Adw.AlertDialog.new("New blank PDF", "Choose the page size and how many pages to start with.")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)

        def row(label, widget):
            r = Gtk.Box(spacing=12)
            r.append(Gtk.Label(label=label, xalign=0, hexpand=True))
            r.append(widget)
            box.append(r)
            return r

        sizes = Gtk.DropDown.new_from_strings([f"{n} — {d}" if w else n for n, w, _h, d in self.PAGE_SIZES])
        sizes.set_selected(min(int(prefs.get("size", 0)), len(self.PAGE_SIZES) - 1))
        row("Page size", sizes)
        port = Gtk.ToggleButton(label="Portrait")
        land = Gtk.ToggleButton(label="Landscape", group=port)
        (land if prefs.get("landscape") else port).set_active(True)
        seg = Gtk.Box()
        seg.add_css_class("linked")
        seg.append(port)
        seg.append(land)
        row("Orientation", seg)
        wmm = Gtk.SpinButton.new_with_range(20, 3000, 1)
        hmm = Gtk.SpinButton.new_with_range(20, 3000, 1)
        wmm.set_value(float(prefs.get("w_mm", 210)))
        hmm.set_value(float(prefs.get("h_mm", 297)))
        crow = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        crow.append(Gtk.Label(label="Width × height (mm)"))
        crow.append(wmm)
        crow.append(Gtk.Label(label="×"))
        crow.append(hmm)
        box.append(crow)
        pages = Gtk.SpinButton.new_with_range(1, 500, 1)
        pages.set_value(int(prefs.get("pages", 1)))
        row("Number of pages", pages)

        def sync(*_):
            crow.set_visible(self.PAGE_SIZES[sizes.get_selected()][1] is None)

        sizes.connect("notify::selected", sync)
        sync()
        dlg.set_extra_child(box)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("create", "Create")
        dlg.set_response_appearance("create", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("create")
        dlg.set_close_response("cancel")
        self._nb = {"dlg": dlg, "sizes": sizes, "port": port, "land": land, "wmm": wmm, "hmm": hmm, "pages": pages}

        def resp(d, r):
            if r != "create":
                return
            idx = sizes.get_selected()
            name, w, h, _d = self.PAGE_SIZES[idx]
            if w is None:
                w, h = wmm.get_value() * 72 / 25.4, hmm.get_value() * 72 / 25.4
            landscape = land.get_active()
            if landscape != (w > h):
                w, h = h, w
            data = settings.load()
            data["new_pdf"] = {"size": idx, "landscape": landscape, "w_mm": wmm.get_value(),
                               "h_mm": hmm.get_value(), "pages": int(pages.get_value())}
            settings.save(data)
            self.create_blank(w, h, int(pages.get_value()))

        dlg.connect("response", resp)
        dlg.present(self)
        return dlg

    def create_blank(self, width, height, pages=1):
        doc = Document.new_blank(width, height, pages)
        self.docs[doc.key] = doc
        dp = self._add_view(doc, self.active_pane)
        self.toast(f"New blank PDF — use Save As to give it a name")
        return dp

    # ------------------------------------------------------------------
    # page operations
    # ------------------------------------------------------------------
    def _rotate(self, delta):
        self._with_page(lambda dp: dp.doc.execute(RotatePages(dp.target_pages(), delta)))

    def _delete_pages(self):
        dp = self.current()
        if not dp:
            return
        pages = dp.target_pages()
        if len(pages) >= dp.doc.n_pages:
            self.toast("A document needs at least one page")
            return
        dp.doc.execute(DeletePages(pages))

    def _insert_blank(self, after):
        dp = self.current()
        if not dp:
            return
        pages = dp.target_pages()
        ref = max(pages) if after else min(pages)
        w, h = dp.doc.sizes[ref]
        # sizes are post-rotation, which is what a user expects for a new page
        at = ref + 1 if after else ref
        dp.doc.execute(InsertBlank(at, w, h))
        dp.view.scroll_to_page(at)

    def _pick_pdf(self, cb):
        dlg = Gtk.FileDialog(title="Choose PDF")
        flt = Gtk.FileFilter(name="PDF documents")
        flt.add_mime_type("application/pdf")
        store = Gio.ListStore.new(Gtk.FileFilter)
        store.append(flt)
        dlg.set_filters(store)

        def done(d, res):
            try:
                f = d.open_finish(res)
            except GLib.Error:
                return
            cb(f.get_path())

        dlg.open(self, None, done)

    def _insert_pdf(self):
        dp = self.current()
        if not dp:
            return
        at = max(dp.target_pages()) + 1

        def go(path):
            try:
                with open(path, "rb") as f:
                    cmd = InsertPDF(at, f.read())
                dp.doc.execute(cmd)
                dp.view.scroll_to_page(at)
                self.toast(f"Inserted {cmd.count} page(s)")
            except Exception as e:
                self.error("Couldn't insert pages", str(e))

        self._pick_pdf(go)

    def _extract(self):
        dp = self.current()
        if not dp:
            return
        pages = dp.target_pages()
        dlg = Gtk.FileDialog(title="Extract Pages")
        dlg.set_initial_name(f"{os.path.splitext(dp.doc.title)[0]}-extract.pdf")

        def done(d, res):
            try:
                f = d.save_finish(res)
            except GLib.Error:
                return
            try:
                dp.doc.extract_pages(pages, f.get_path())
                self.toast(f"Extracted {len(pages)} page(s)")
            except Exception as e:
                self.error("Couldn't extract pages", str(e))

        dlg.save(self, None, done)

    # ---- print / merge / split / export ------------------------------------
    def _print_current(self):
        dp = self.current()
        if dp:
            print_document(self, dp.doc)

    def _merge_dialog(self):
        dlg = Gtk.FileDialog(title="Merge PDFs — pick two or more, in order")
        flt = Gtk.FileFilter(name="PDF documents")
        flt.add_mime_type("application/pdf")
        flt.add_suffix("pdf")
        store = Gio.ListStore.new(Gtk.FileFilter)
        store.append(flt)
        dlg.set_filters(store)
        dlg.set_default_filter(flt)

        def done(d, res):
            try:
                files = d.open_multiple_finish(res)
            except GLib.Error:
                return
            paths = [files.get_item(k).get_path() for k in range(files.get_n_items())]
            paths = [p for p in paths if p]
            if len(paths) < 2:
                if paths:
                    self.open_path(paths[0])
                return
            try:
                doc = Document.merged(paths)
            except PasswordRequired:
                self.error("Couldn't merge", "One of those files is password-protected.")
                return
            except Exception as e:
                self.error("Couldn't merge", str(e))
                return
            self.docs[doc.key] = doc
            self._add_view(doc, self.active_pane)
            self.toast(f"Merged {len(paths)} files into {doc.n_pages} pages — Save As to keep it")

        dlg.open_multiple(self, None, done)

    def _pick_folder(self, title, cb):
        dlg = Gtk.FileDialog(title=title)

        def done(d, res):
            try:
                f = d.select_folder_finish(res)
            except GLib.Error:
                return
            if f and f.get_path():
                cb(f.get_path())

        dlg.select_folder(self, None, done)

    def _split_dialog(self):
        dp = self.current()
        if not dp:
            return
        stem = os.path.splitext(dp.doc.title)[0]

        def go(folder):
            try:
                names = dp.doc.split_to_files(folder, stem)
                self.toast(f"Saved {len(names)} single-page PDFs to {folder}")
            except Exception as e:
                self.error("Couldn't split document", str(e))

        self._pick_folder("Split into single pages — choose a folder", go)

    def _export_images_dialog(self):
        dp = self.current()
        if not dp:
            return
        pages = dp.target_pages()
        stem = os.path.splitext(dp.doc.title)[0]
        dlg = Adw.AlertDialog.new("Export pages as images",
                                  f"{len(pages)} page(s) will be saved as PNG images, "
                                  "with your annotations and form entries included.")
        spin = Gtk.SpinButton.new_with_range(72, 600, 36)
        spin.set_value(200)
        row = Gtk.Box(spacing=8)
        row.append(Gtk.Label(label="Resolution (DPI)", xalign=0, hexpand=True))
        row.append(spin)
        dlg.set_extra_child(row)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("ok", "Choose Folder…")
        dlg.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("ok")
        dlg.set_close_response("cancel")

        def resp(_d, r):
            if r != "ok":
                return
            dpi = int(spin.get_value())

            def go(folder):
                try:
                    names = dp.doc.export_images(pages, folder, stem, dpi=dpi)
                    self.toast(f"Exported {len(names)} image(s) to {folder}")
                except Exception as e:
                    self.error("Couldn't export images", str(e))

            self._pick_folder("Export images — choose a folder", go)

        dlg.connect("response", resp)
        dlg.present(self)

    def _reset_crop(self):
        dp = self.current()
        if not dp:
            return
        pages = dp.target_pages()
        dp.doc.execute(CropPages({i: dp.doc.mediabox(i) for i in pages}))

    def _move_page(self, d):
        dp = self.current()
        if not dp:
            return
        pages = dp.target_pages()
        if len(pages) != 1:
            return
        src = pages[0]
        dst = src + d
        if 0 <= dst < dp.doc.n_pages:
            dp.doc.execute(MovePage(src, dst))
            dp.thumbs.select_page(dst)
            dp.view.scroll_to_page(dst)

    # ------------------------------------------------------------------
    # header state
    # ------------------------------------------------------------------
    def show_home(self):
        """Go to the start / recent page without closing open documents."""
        any_doc = bool(self.all_docpages())
        self._prefer_home = True
        self.recent_view.refresh()
        self.recent_view.set_back_visible(any_doc)
        self.stack.set_visible_child_name("welcome")
        self.refresh_ui()

    def show_documents(self):
        """Leave the start page and show the open document tabs again."""
        if not self.all_docpages():
            return
        self._prefer_home = False
        self.stack.set_visible_child_name("main")
        self.refresh_ui()

    def refresh_ui(self):
        if not hasattr(self, "a_undo"):
            return
        any_doc = bool(self.all_docpages())
        if not any_doc:
            self._prefer_home = False
        on_home = self._prefer_home or not any_doc
        if on_home:
            if self.stack.get_visible_child_name() != "welcome":
                self.recent_view.refresh()
            self.recent_view.set_back_visible(any_doc)
            self.stack.set_visible_child_name("welcome")
        else:
            self.stack.set_visible_child_name("main")
        if hasattr(self, "home_btn"):
            self.home_btn.set_sensitive(any_doc and not on_home)
        dp = None if on_home else self.current()
        if dp is None:
            self.win_title.set_title("Folio")
            self.win_title.set_subtitle("Start page" if any_doc and on_home else "")
            self.zoom_btn.set_label("—")
            for a in ("save", "undo", "redo"):
                self.lookup_action(a).set_enabled(False)
            self.set_title("Folio")
            return
        doc, v = dp.doc, dp.view
        show_tools = self.a_tools.get_state().get_boolean()
        for d in self.all_docpages():
            d.toolbar.set_visible(show_tools)
        if self.a_view.get_state().get_string() != v.view_mode:
            self.a_view.set_state(GLib.Variant.new_string(v.view_mode))
        self.win_title.set_title(("• " if doc.modified else "") + doc.title)
        self.win_title.set_subtitle(f"Page {v.current_page + 1} of {doc.n_pages}")
        self.set_title(f"{doc.title} — Folio")
        self.zoom_btn.set_label(f"{int(round(v.zoom_pct))}%")
        self.sync_toolbars()
        self.lookup_action("save").set_enabled(doc.modified)
        self.lookup_action("undo").set_enabled(doc.can_undo)
        self.lookup_action("redo").set_enabled(doc.can_redo)
        self.save_btn.set_sensitive(True)
        self._update_color_ui()
