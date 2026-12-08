"""Floating bars that appear next to what you are working on:
 * SelectionBar - right above selected text (copy / comment / highlight / underline / strike / squiggly,
   each with its own colour, opacity and width);
 * AnnotBar - above a selected annotation (colour, opacity, width / size, edit text, delete)."""
from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, Gtk

from .style import StylePanel

MARKUP_BTNS = (
    ("highlight", "folio-highlight-symbolic", "Highlight"),
    ("underline", "folio-underline-symbolic", "Underline"),
    ("strike", "folio-strike-symbolic", "Strikethrough"),
    ("squiggly", "folio-squiggly-symbolic", "Squiggly underline"),
)
WIDTH_KINDS = ("ink", "line", "arrow", "rect", "ellipse", "underline", "strike", "squiggly", "table")


def _rgb_css(c):
    return f"rgb({int(c[0] * 255)},{int(c[1] * 255)},{int(c[2] * 255)})"


class _ColorBar:
    """A thin coloured line under an icon, recoloured through its own CSS provider."""

    def __init__(self):
        self.widget = Gtk.Box()
        self.widget.add_css_class("folio-colorbar")
        self.widget.set_size_request(16, 3)
        self.widget.set_halign(Gtk.Align.CENTER)
        self._cls = f"cb-{id(self) & 0xffffff:x}"
        self.widget.add_css_class(self._cls)
        self._prov = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), self._prov,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)

    def set_color(self, c):
        self._prov.load_from_string(f".{self._cls} {{ background-color: {_rgb_css(c)}; border-radius: 2px; }}")


class MarkupSplit:
    """Adw.SplitButton can't be subclassed, so this wraps one: .widget is the button."""

    def __init__(self, view, kind, icon, tip):
        self.view, self.kind = view, kind
        self.widget = btn = Adw.SplitButton()
        btn.set_tooltip_text(tip + " — arrow for color, opacity and width")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        box.append(Gtk.Image.new_from_icon_name(icon))
        self.cbar = _ColorBar()
        box.append(self.cbar.widget)
        btn.set_child(box)
        self.panel = StylePanel()
        self.panel.configure(opacity=True, width=kind != "highlight")
        self.panel.connect("changed", self._changed)
        pop = Gtk.Popover()
        pop.set_child(self.panel)
        btn.set_popover(pop)
        btn.connect("clicked", lambda *_: view.apply_markup(kind))
        self.sync()

    def _changed(self, panel, which):
        v = panel.values()
        self.view.set_style(self.kind, **{which: v[which]})

    def sync(self):
        st = self.view.styles[self.kind]
        self.panel.set_values(color=st["color"], opacity=st.get("opacity", 1.0), width=st.get("width"))
        self.cbar.set_color(st["color"])


class SelectionBar(Gtk.Box):
    def __init__(self, view):
        super().__init__(spacing=2)
        self.add_css_class("folio-palette")
        self.add_css_class("folio-selbar")
        self.view = view
        cp = Gtk.Button(icon_name="edit-copy-symbolic", tooltip_text="Copy (Ctrl+C)")
        cp.add_css_class("flat")
        cp.connect("clicked", lambda *_: view.copy_selection())
        self.append(cp)
        cm = Gtk.Button(icon_name="folio-note-symbolic", tooltip_text="Add a comment here")
        cm.add_css_class("flat")
        cm.connect("clicked", lambda *_: view.comment_on_selection())
        self.append(cm)
        self.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        self.splits = []
        for kind, icon, tip in MARKUP_BTNS:
            b = MarkupSplit(view, kind, icon, tip)
            self.splits.append(b)
            self.append(b.widget)

    def sync(self):
        for b in self.splits:
            b.sync()


class AnnotBar(Gtk.Box):
    """Appears above the selected annotation."""

    def __init__(self, view):
        super().__init__(spacing=2)
        self.add_css_class("folio-palette")
        self.add_css_class("folio-annotbar")
        self.view = view
        self.kind = None
        self._guard = False
        self.cbar = _ColorBar()
        self.color_btn = Gtk.MenuButton(tooltip_text="Color, opacity and size")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        dot = Gtk.Box()
        dot.add_css_class("color-dot")
        dot.add_css_class(self.cbar._cls)
        dot.set_halign(Gtk.Align.CENTER)
        box.append(dot)
        self.color_btn.set_child(box)
        self.color_btn.add_css_class("flat")
        self.panel = StylePanel()
        self.panel.connect("changed", self._changed)
        pop = Gtk.Popover()
        pop.set_child(self.panel)
        self.color_btn.set_popover(pop)
        self.append(self.color_btn)
        self.edit_btn = Gtk.Button(icon_name="document-edit-symbolic", tooltip_text="Edit text")
        self.edit_btn.add_css_class("flat")
        self.edit_btn.connect("clicked", lambda *_: view.edit_selected())
        self.append(self.edit_btn)
        self.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        d = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Delete")
        d.add_css_class("flat")
        d.connect("clicked", lambda *_: view.delete_selected())
        self.append(d)

    def load(self, kind, spec):
        """Fill the panel from the selected annotation."""
        self.kind = kind
        self._guard = True
        self.panel.configure(opacity=kind != "note", width=kind in WIDTH_KINDS, size=kind in ("freetext", "table"))
        self.panel.set_values(color=spec.get("color"), opacity=spec.get("opacity", 1.0), width=spec.get("width"),
                              size=spec.get("fontsize"))
        self.cbar.set_color(spec.get("color", (1, 0, 0)))
        self.edit_btn.set_visible(kind in ("note", "freetext", "table"))
        self.edit_btn.set_tooltip_text("Edit cell text" if kind == "table" else "Edit text")
        self._guard = False

    def _changed(self, panel, which):
        if self._guard:
            return
        v = panel.values()
        self.view.restyle_selected(which, v[which])
