"""Application entry point."""
from __future__ import annotations

import os
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from . import APP_ID, __version__
from . import document, settings, style, themes
from .pageview import PALETTE
from .window import FolioWindow

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(os.path.dirname(HERE), "data")


class FolioApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)
        self.win = None
        self.theme = "default"
        self._theme_provider = None

    def do_startup(self):
        Adw.Application.do_startup(self)
        display = Gdk.Display.get_default()
        theme = Gtk.IconTheme.get_for_display(display)
        icon_dirs = [
            os.path.join(DATA, "icons"),
            os.path.expanduser("~/.local/share/icons"),
        ]
        local_appdata = os.environ.get("LOCALAPPDATA")
        if local_appdata:
            icon_dirs.append(os.path.join(local_appdata, "Folio", "data", "icons"))
        for d in icon_dirs:
            if os.path.isdir(d):
                theme.add_search_path(d)
        css_path = os.path.join(DATA, "style.css")
        css = ""
        if os.path.exists(css_path):
            with open(css_path, encoding="utf-8") as f:
                css = f.read()
        for n, (r, g, b) in PALETTE.items():
            css += f".swatch-{n} {{ background-color: rgb({int(r*255)},{int(g*255)},{int(b*255)}); }}\n"
        css += style.swatch_css()
        prov = Gtk.CssProvider()
        prov.load_from_string(css)
        Gtk.StyleContext.add_provider_for_display(display, prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        a = Gio.SimpleAction.new("quit", None)
        a.connect("activate", lambda *_: self.win and self.win.close())
        self.add_action(a)
        a = Gio.SimpleAction.new("about", None)
        a.connect("activate", self._about)
        self.add_action(a)
        self.set_accels_for_action("app.quit", ["<primary>q"])
        self.set_theme(settings.load().get("theme", "default"), save=False)
        document.AUTHOR = self.author_name()

    @staticmethod
    def default_author():
        n = GLib.get_real_name()
        return GLib.get_user_name() if not n or n == "Unknown" else n

    def author_name(self):
        return settings.load().get("author") or self.default_author()

    def set_author(self, name):
        name = name.strip() or self.default_author()
        data = settings.load()
        data["author"] = name
        settings.save(data)
        document.AUTHOR = name

    def set_theme(self, key, save=True):
        if key not in themes.LABELS:
            key = "default"
        self.theme = key
        display = Gdk.Display.get_default()
        if self._theme_provider is not None:
            Gtk.StyleContext.remove_provider_for_display(display, self._theme_provider)
            self._theme_provider = None
        mgr = Adw.StyleManager.get_default()
        if key == "default":
            mgr.set_color_scheme(Adw.ColorScheme.DEFAULT)
        else:
            _label, scheme, css = themes.THEMES[key]
            mgr.set_color_scheme(Adw.ColorScheme.FORCE_DARK if scheme == "dark" else Adw.ColorScheme.FORCE_LIGHT)
            self._theme_provider = Gtk.CssProvider()
            self._theme_provider.load_from_string(css)
            Gtk.StyleContext.add_provider_for_display(display, self._theme_provider,
                                                      Gtk.STYLE_PROVIDER_PRIORITY_USER)
        if save:
            data = settings.load()
            data["theme"] = key
            settings.save(data)
        if self.win is not None:
            self.win.sync_theme_action()

    def _window(self):
        if self.win is None:
            self.win = FolioWindow(self)
        return self.win

    def do_activate(self):
        self._window().present()

    def do_open(self, files, n_files, hint):
        win = self._window()
        paths = [f.get_path() for f in files if f.get_path()]
        win.present()
        if len(paths) >= 2:
            # two files given: show them side by side
            win.open_path(paths[0], win.pane1)
            win.a_split.change_state(GLib.Variant.new_boolean(True))
            if win.pane2.tab_view.get_n_pages():
                # replace the auto-duplicated tab with the second document
                page = win.pane2.tab_view.get_nth_page(0)
                win.pane2.tab_view.close_page(page)
            win.open_path(paths[1], win.pane2)
            for p in paths[2:]:
                win.open_path(p, win.pane1)
        else:
            for p in paths:
                win.open_path(p)

    def _about(self, *_):
        about = Adw.AboutDialog(
            application_name="Folio", application_icon=APP_ID, version=__version__,
            comments="A small, smooth PDF viewer and editor.", license_type=Gtk.License.AGPL_3_0,
            developer_name="You", website="")
        about.present(self.win)


def main():
    Adw.init()
    return FolioApp().run(sys.argv)
