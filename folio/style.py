"""Per-tool drawing styles and the colour / opacity / width panel shared by every tool UI."""
from __future__ import annotations

import copy

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GObject, Gtk


def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


# 5 columns x 4 rows, in the same spirit as the colour picker people know from Office / Foxit
GRID = [hex_rgb(c) for c in (
    "#ffff54", "#6ff23e", "#6ff5f5", "#e150ee", "#a100ff",
    "#ef8a3c", "#7b7bff", "#ff5fa0", "#1dff9a", "#00d41d",
    "#249c00", "#c010c8", "#0a37d2", "#fff59a", "#ff0000",
    "#ffffff", "#d3d3d3", "#969696", "#606060", "#000000",
)]


def swatch_css():
    return "".join(
        f".sw-{i} {{ background-color: rgb({int(r * 255)},{int(g * 255)},{int(b * 255)}); }}\n"
        for i, (r, g, b) in enumerate(GRID))


# tool -> default colour, opacity, line width (None = no such setting for the tool)
_DEFAULTS = {
    "highlight": (hex_rgb("#ffff54"), 0.4, None),
    "underline": (hex_rgb("#ff0000"), 1.0, 1.2),
    "strike": (hex_rgb("#ff0000"), 1.0, 1.2),
    "squiggly": (hex_rgb("#00d41d"), 1.0, 1.2),
    "text": (hex_rgb("#000000"), 1.0, None),
    "note": (hex_rgb("#ffe31a"), 1.0, None),
    "ink": (hex_rgb("#0a37d2"), 1.0, 2.0),
    "line": (hex_rgb("#ff0000"), 1.0, 2.0),
    "arrow": (hex_rgb("#ff0000"), 1.0, 2.0),
    "rect": (hex_rgb("#ff0000"), 1.0, 1.5),
    "ellipse": (hex_rgb("#ff0000"), 1.0, 1.5),
    "table": (hex_rgb("#4f81bd"), 1.0, 1.4),
}
NO_OPACITY = ("note",)


def default_styles():
    st = {}
    for tool, (c, o, w) in _DEFAULTS.items():
        d = {"color": tuple(c), "opacity": o}
        if w is not None:
            d["width"] = w
        st[tool] = d
    st["text"]["size"] = 12.0
    st["table"]["size"] = 11.0
    return st


def merge_saved(styles, saved):
    """Overlay values read from the settings file on top of the defaults."""
    for tool, d in (saved or {}).items():
        if tool in styles and isinstance(d, dict):
            for k, v in d.items():
                if k == "color" and isinstance(v, (list, tuple)) and len(v) == 3:
                    styles[tool]["color"] = tuple(float(x) for x in v)
                elif k in ("opacity", "width", "size") and isinstance(v, (int, float)):
                    if k in styles[tool] or k == "opacity":
                        styles[tool][k] = float(v)
    return styles


def serializable(styles):
    return copy.deepcopy({t: {k: (list(v) if isinstance(v, tuple) else v) for k, v in d.items()}
                          for t, d in styles.items()})


def _close(a, b):
    return all(abs(x - y) < 0.012 for x, y in zip(a, b))


class StylePanel(Gtk.Box):
    """Colour grid + 'More colors…' + opacity slider + line-width slider."""
    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_FIRST, None, (str,))}

    def __init__(self, show_opacity=True, show_width=True, width_max=24.0):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(self, f"set_margin_{m}")(12)
        self._guard = False
        self.color = (1.0, 0.0, 0.0)
        self._swatches = []
        grid = Gtk.Grid(row_spacing=6, column_spacing=6)
        for i, rgb in enumerate(GRID):
            b = Gtk.Button()
            b.add_css_class("swatch")
            b.add_css_class(f"sw-{i}")
            b.set_tooltip_text("#%02x%02x%02x" % tuple(int(c * 255) for c in rgb))
            b.connect("clicked", lambda _b, c=rgb: self._pick(c))
            grid.attach(b, i % 5, i // 5, 1, 1)
            self._swatches.append((b, rgb))
        self.append(grid)

        self._custom_prov = Gtk.CssProvider()
        self._custom_cls = f"swc-{id(self) & 0xffffff:x}"
        self._provider_added = False
        row = Gtk.Box(spacing=8)
        self.more = Gtk.Button(label="More colors…")
        self.more.add_css_class("flat")
        self.more.connect("clicked", self._more)
        row.append(self.more)
        self.custom_dot = Gtk.Box()
        self.custom_dot.add_css_class("color-dot")
        self.custom_dot.add_css_class(self._custom_cls)
        self.custom_dot.set_valign(Gtk.Align.CENTER)
        self.custom_dot.set_visible(False)
        row.append(self.custom_dot)
        self.append(row)

        self.opacity_row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.opacity_row.append(Gtk.Label(label="Opacity", xalign=0))
        self.opacity = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 10, 100, 5)
        self.opacity.set_draw_value(True)
        self.opacity.set_value_pos(Gtk.PositionType.RIGHT)
        self.opacity.set_format_value_func(lambda s, v: f"{int(v)}%")
        self.opacity.set_size_request(230, -1)
        self.opacity.connect("value-changed", lambda *_: self._slider("opacity"))
        self.opacity_row.append(self.opacity)
        self.opacity_row.set_visible(show_opacity)
        self.append(self.opacity_row)

        self.width_row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.width_row.append(Gtk.Label(label="Line width", xalign=0))
        self.width = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.5, width_max, 0.5)
        self.width.set_draw_value(True)
        self.width.set_value_pos(Gtk.PositionType.RIGHT)
        self.width.set_format_value_func(lambda s, v: f"{v:.1f} pt")
        self.width.set_size_request(230, -1)
        self.width.connect("value-changed", lambda *_: self._slider("width"))
        self.width_row.append(self.width)
        self.width_row.set_visible(show_width)
        self.append(self.width_row)

        self.size_row = Gtk.Box(spacing=8)
        self.size_row.append(Gtk.Label(label="Text size", xalign=0, hexpand=True))
        self.size = Gtk.SpinButton.new_with_range(6, 96, 1)
        self.size.connect("value-changed", lambda *_: self._slider("size"))
        self.size_row.append(self.size)
        self.size_row.set_visible(False)
        self.append(self.size_row)

    # ---- API ------------------------------------------------------------------
    def configure(self, opacity=True, width=True, size=False):
        self.opacity_row.set_visible(opacity)
        self.width_row.set_visible(width)
        self.size_row.set_visible(size)

    def set_values(self, color=None, opacity=None, width=None, size=None):
        self._guard = True
        if color is not None:
            self._set_color_marks(tuple(color))
        if opacity is not None:
            self.opacity.set_value(round(opacity * 100))
        if width is not None:
            self.width.set_value(width)
        if size is not None:
            self.size.set_value(size)
        self._guard = False

    # ---- internals ---------------------------------------------------------------
    def _set_color_marks(self, rgb):
        self.color = rgb
        matched = False
        for b, c in self._swatches:
            hit = _close(rgb, c)
            matched = matched or hit
            (b.add_css_class if hit else b.remove_css_class)("current")
        self.custom_dot.set_visible(not matched)
        if not matched:
            self._paint_custom(rgb)

    def _paint_custom(self, rgb):
        self._custom_prov.load_from_string(
            f".{self._custom_cls} {{ background-color: rgb({int(rgb[0] * 255)},{int(rgb[1] * 255)},{int(rgb[2] * 255)}); }}")
        if not self._provider_added:
            from gi.repository import Gdk as _Gdk
            Gtk.StyleContext.add_provider_for_display(_Gdk.Display.get_default(), self._custom_prov,
                                                      Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
            self._provider_added = True

    def _pick(self, rgb):
        self._set_color_marks(tuple(rgb))
        if not self._guard:
            self.emit("changed", "color")

    def _more(self, *_):
        dlg = Gtk.ColorDialog()
        init = Gdk.RGBA()
        init.red, init.green, init.blue, init.alpha = (*self.color, 1.0)

        def done(d, res):
            try:
                c = d.choose_rgba_finish(res)
            except Exception:
                return
            self._pick((c.red, c.green, c.blue))

        dlg.choose_rgba(self.get_root(), init, None, done)

    def _slider(self, which):
        if not self._guard:
            self.emit("changed", which)

    def values(self):
        return {"color": self.color, "opacity": self.opacity.get_value() / 100.0,
                "width": self.width.get_value(), "size": self.size.get_value()}
