"""Your saved signature: drawn once (or loaded from a scan), stored as a PNG
under the config dir, then stamped onto any page as an image annotation."""
from __future__ import annotations

import io
import os

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk
import pymupdf


def _path():
    return os.path.join(GLib.get_user_config_dir(), "folio", "signature.png")


def load_signature():
    """PNG bytes of the saved signature, or None if you haven't made one yet."""
    try:
        with open(_path(), "rb") as f:
            return f.read()
    except OSError:
        return None


def has_signature():
    return os.path.exists(_path())


def save_signature(png_bytes):
    path = _path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(png_bytes)


def forget_signature():
    try:
        os.unlink(_path())
    except OSError:
        pass


def image_file_to_png(path):
    """Normalise any image file (jpg scan, phone photo…) to PNG bytes."""
    pix = pymupdf.Pixmap(path)
    if pix.n > 3 and not pix.alpha:
        pix = pymupdf.Pixmap(pix, 1)
    return pix.tobytes("png")


class _Pad(Gtk.DrawingArea):
    """Transparent pad you scribble on with the mouse / touchpad."""

    def __init__(self):
        super().__init__(content_width=520, content_height=170)
        self.strokes = []
        self._cur = None
        self.add_css_class("signature-pad")
        self.set_draw_func(self._draw)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._begin)
        drag.connect("drag-update", self._update)
        drag.connect("drag-end", self._end)
        self.add_controller(drag)

    def _begin(self, _g, x, y):
        self._start = (x, y)
        self._cur = [(x, y)]
        self.strokes.append(self._cur)
        self.queue_draw()

    def _update(self, _g, dx, dy):
        if self._cur is not None:
            # GestureDrag reports offsets from the drag start point.
            sx, sy = self._start
            self._cur.append((sx + dx, sy + dy))
            self.queue_draw()

    def _end(self, *_):
        self._cur = None

    # GestureDrag's begin handler receives absolute coords; remember them.
    def _draw(self, _area, cr, w, h):
        cr.set_source_rgba(1, 1, 1, 1)
        cr.paint()
        cr.set_source_rgba(0.35, 0.35, 0.4, 0.5)
        cr.set_line_width(1)
        cr.move_to(24, h - 36)
        cr.line_to(w - 24, h - 36)
        cr.stroke()
        cr.set_source_rgba(0.08, 0.08, 0.1, 1)
        cr.set_line_width(3.2)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        for stroke in self.strokes:
            if not stroke:
                continue
            cr.move_to(*stroke[0])
            for pt in stroke[1:]:
                cr.line_to(*pt)
            cr.stroke()

    def clear(self):
        self.strokes = []
        self._cur = None
        self.queue_draw()

    def to_png(self, scale=3):
        w, h = self.get_width(), self.get_height()
        if w < 10 or not self.strokes:
            return None
        pts = [p for s in self.strokes for p in s]
        x0 = max(0.0, min(p[0] for p in pts) - 10)
        y0 = max(0.0, min(p[1] for p in pts) - 10)
        x1 = min(float(w), max(p[0] for p in pts) + 10)
        y1 = min(float(h), max(p[1] for p in pts) + 10)
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, max(1, int((x1 - x0) * scale)),
                                  max(1, int((y1 - y0) * scale)))
        cr = cairo.Context(surf)
        cr.scale(scale, scale)
        cr.translate(-x0, -y0)
        cr.set_source_rgba(0.05, 0.05, 0.08, 1)
        cr.set_line_width(3.2)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        for stroke in self.strokes:
            cr.move_to(*stroke[0])
            for pt in stroke[1:]:
                cr.line_to(*pt)
            cr.stroke()
        surf.flush()
        buf = io.BytesIO()
        surf.write_to_png(buf)
        return buf.getvalue()


def show_signature_dialog(parent, on_saved, on_close=None):
    """Draw / load a signature. Calls on_saved() after a new one is stored."""
    dlg = Adw.Dialog()
    if on_close is not None:
        dlg.connect("closed", lambda *_: on_close())
    dlg.set_title("Your signature")
    dlg.set_content_width(560)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    for m in ("top", "bottom", "start", "end"):
        getattr(box, f"set_margin_{m}")(14)
    pad = _Pad()
    frame = Gtk.Frame()
    frame.set_child(pad)
    box.append(frame)
    hint = Gtk.Label(label="Draw with the mouse or touchpad. It's saved once and can then be "
                           "dropped onto any page — or load a scan / photo of your signature instead.",
                     xalign=0, wrap=True)
    hint.add_css_class("dim-label")
    hint.add_css_class("caption")
    box.append(hint)
    row = Gtk.Box(spacing=8)
    clear = Gtk.Button(label="Clear")
    clear.connect("clicked", lambda *_: pad.clear())
    load = Gtk.Button(label="Load image…")
    row.append(clear)
    row.append(load)
    row.append(Gtk.Box(hexpand=True))
    cancel = Gtk.Button(label="Cancel")
    cancel.connect("clicked", lambda *_: dlg.close())
    save = Gtk.Button(label="Save signature")
    save.add_css_class("suggested-action")
    row.append(cancel)
    row.append(save)
    box.append(row)
    dlg.set_child(box)

    def do_save(*_):
        png = pad.to_png()
        if not png:
            return
        save_signature(png)
        dlg.close()
        on_saved()

    save.connect("clicked", do_save)

    def do_load(*_):
        fd = Gtk.FileDialog(title="Choose a signature image")
        flt = Gtk.FileFilter(name="Images")
        for pat in ("*.png", "*.jpg", "*.jpeg", "*.webp", "*.bmp"):
            flt.add_pattern(pat)
        store = Gio.ListStore.new(Gtk.FileFilter)
        store.append(flt)
        fd.set_filters(store)
        fd.set_default_filter(flt)

        def done(d, res):
            try:
                f = d.open_finish(res)
            except GLib.Error:
                return
            try:
                save_signature(image_file_to_png(f.get_path()))
            except Exception:
                return
            dlg.close()
            on_saved()

        fd.open(parent, None, done)

    load.connect("clicked", do_load)
    dlg.present(parent)
    return dlg
