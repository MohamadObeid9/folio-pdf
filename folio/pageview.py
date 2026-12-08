"""PdfView: a virtualised, GPU-drawn continuous page view with annotation tools."""
from __future__ import annotations

import bisect
import math
import textwrap
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Graphene, Gsk, Gtk, Pango
import pymupdf

from .document import (
    table_aligns, table_autogrow, table_cells, table_edit_structure, table_heights, table_row_tops,
    table_set_align, table_targets,
    MARKUP, MOVABLE, AddAnnot, AddReply, Batch, CropPages, DeleteAnnot, ReplacePageText, SetField, UpdateAnnot, pdf_date, shifted_spec,
)
from .signature import load_signature
from .render import get_renderer
from .bars import AnnotBar, SelectionBar, WIDTH_KINDS
from .style import default_styles

PX_PER_PT = 96.0 / 72.0
MARGIN = 24.0
GAP = 14.0
MIN_PCT, MAX_PCT = 25.0, 400.0
VIEW_MODES = ("continuous", "single", "facing", "facing-single")
VIEW_LABELS = {"continuous": "Continuous", "single": "Single Page", "facing": "Two Pages (continuous)",
               "facing-single": "Two Pages (one spread at a time)"}

STAMP_TOOLS = ("stamp-check", "stamp-cross", "stamp-dot", "stamp-line", "stamp-date", "signature")

PALETTE = {
    "yellow": (1.0, 0.89, 0.2),
    "green": (0.45, 0.85, 0.4),
    "pink": (1.0, 0.5, 0.75),
    "blue": (0.25, 0.55, 1.0),
    "orange": (1.0, 0.6, 0.15),
    "red": (0.9, 0.2, 0.2),
    "black": (0.0, 0.0, 0.0),
}


def rgba(r, g, b, a=1.0):
    c = Gdk.RGBA()
    c.red, c.green, c.blue, c.alpha = r, g, b, a
    return c


def grect(x, y, w, h):
    r = Graphene.Rect()
    r.init(x, y, w, h)
    return r


class InlineEditor(Gtk.Box):
    """Text entry card floating over the page (no popup grabs, so it can't be
    dismissed behind your back).  Commits on Done / Ctrl+Enter / clicking elsewhere."""

    def __init__(self, title, text, on_commit, on_close, allow_empty=False, on_nav=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.add_css_class("folio-editor")
        self._on_commit, self._on_close = on_commit, on_close
        self._allow_empty, self._on_nav = allow_empty, on_nav
        self._done = False
        self._tries = 0
        lbl = Gtk.Label(label=title, xalign=0)
        lbl.add_css_class("heading")
        self.append(lbl)
        sw = Gtk.ScrolledWindow(min_content_width=280, min_content_height=84, max_content_height=220)
        sw.set_propagate_natural_height(True)
        self.tv = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, top_margin=6, bottom_margin=6,
                               left_margin=8, right_margin=8, accepts_tab=False)
        self.tv.get_buffer().set_text(text)
        sw.set_child(self.tv)
        sw.add_css_class("card")
        self.append(sw)
        if on_nav:
            hint = Gtk.Label(label="Tab: next cell  ·  Shift+Tab: previous", xalign=0)
            hint.add_css_class("caption")
            hint.add_css_class("dim-label")
            self.append(hint)
        row = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        cancel = Gtk.Button(label="Cancel")
        ok = Gtk.Button(label="Done")
        ok.add_css_class("suggested-action")
        cancel.connect("clicked", lambda *_: self.finish(False))
        ok.connect("clicked", lambda *_: self.finish(True))
        row.append(cancel)
        row.append(ok)
        self.append(row)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._key)
        self.tv.add_controller(keys)

    def text(self):
        b = self.tv.get_buffer()
        return b.get_text(b.get_start_iter(), b.get_end_iter(), False)

    def _key(self, _c, keyval, _code, state):
        if keyval == Gdk.KEY_Escape:
            self.finish(False)
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and state & Gdk.ModifierType.CONTROL_MASK:
            self.finish(True)
            return True
        if self._on_nav and keyval in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab, Gdk.KEY_KP_Tab):
            d = -1 if (keyval == Gdk.KEY_ISO_Left_Tab or state & Gdk.ModifierType.SHIFT_MASK) else 1
            self.finish(True)
            self._on_nav(d)
            return True
        return False

    def finish(self, commit):
        if self._done:
            return
        self._done = True
        txt = self.text()
        self._on_close(self)
        if commit and (txt.strip() or self._allow_empty):
            self._on_commit(txt)

    def focus(self):
        # make sure the text view really owns the keyboard focus (retry briefly
        # until the card is mapped)
        GLib.idle_add(lambda: (self._grab(), GLib.SOURCE_REMOVE)[1])
        GLib.timeout_add(80, self._grab)

    def _grab(self):
        if self._done or self.tv.is_focus():
            return GLib.SOURCE_REMOVE
        self.tv.grab_focus()
        self._tries += 1
        return GLib.SOURCE_CONTINUE if self._tries < 8 else GLib.SOURCE_REMOVE


def fmt_date(dt):
    return dt.strftime("%-m/%-d/%y, %-I:%M %p") if dt else ""


def make_avatar(name, small=False):
    lab = Gtk.Label(label=(name.strip()[:1] or "?").upper())
    lab.add_css_class("folio-avatar")
    lab.add_css_class(f"avatar-{sum(map(ord, name or '?')) % 8}")
    if small:
        lab.add_css_class("small")
    lab.set_valign(Gtk.Align.START)
    lab.set_halign(Gtk.Align.START)
    return lab


class NoteViewer(Gtk.Box):
    """Comment card: who wrote it, when, the text, the replies and quick actions."""

    def __init__(self, info, on_edit, on_delete, on_close, on_reply):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add_css_class("folio-editor")
        self._on_close, self._on_reply = on_close, on_reply
        self._done = False
        author = info.get("author") or ""

        head = Gtk.Box(spacing=10)
        head.append(make_avatar(author or "?"))
        who = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, valign=Gtk.Align.CENTER, hexpand=True)
        name = Gtk.Label(label=author or "Unknown author", xalign=0)
        name.add_css_class("heading")
        when = fmt_date(info.get("created"))
        mod, cre = info.get("modified"), info.get("created")
        if mod and cre and (mod - cre).total_seconds() > 60:
            when += f"  ·  edited {fmt_date(mod)}"
        elif mod and not cre:
            when = fmt_date(mod)
        who.append(name)
        if when:
            dl = Gtk.Label(label=when, xalign=0)
            dl.add_css_class("dim-label")
            dl.add_css_class("caption")
            who.append(dl)
        head.append(who)
        for icon, tip, cb in (("document-edit-symbolic", "Edit", lambda: (self.finish(False), on_edit())),
                              ("user-trash-symbolic", "Delete", lambda: (self.finish(False), on_delete())),
                              ("window-close-symbolic", "Close", lambda: self.finish(False))):
            b = Gtk.Button(icon_name=icon, tooltip_text=tip, valign=Gtk.Align.START)
            b.add_css_class("flat")
            b.add_css_class("circular")
            b.connect("clicked", lambda _b, f=cb: f())
            head.append(b)
        self.append(head)

        body = Gtk.Label(label=(info.get("text") or "").strip() or "(empty)", xalign=0, yalign=0, wrap=True,
                         selectable=True, max_width_chars=40)
        body.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        sw = Gtk.ScrolledWindow(min_content_width=300, max_content_height=220, propagate_natural_height=True,
                                hscrollbar_policy=Gtk.PolicyType.NEVER)
        sw.set_child(body)
        self.append(sw)

        for r in info.get("replies", []):
            row = Gtk.Box(spacing=8)
            row.set_margin_start(6)
            row.append(make_avatar(r.get("author") or "?", small=True))
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, hexpand=True)
            top = Gtk.Label(label=f"{r.get('author') or 'Unknown author'}   {fmt_date(r.get('created'))}", xalign=0)
            top.add_css_class("caption")
            top.add_css_class("dim-label")
            txt = Gtk.Label(label=r.get("text", ""), xalign=0, wrap=True, selectable=True, max_width_chars=36)
            txt.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
            col.append(top)
            col.append(txt)
            row.append(col)
            self.append(row)

        self._reply_btn = Gtk.Button(label="Add Reply", halign=Gtk.Align.START)
        self._reply_btn.add_css_class("flat")
        self._reply_btn.add_css_class("link")
        self._reply_btn.connect("clicked", self._start_reply)
        self.append(self._reply_btn)

        self._reply_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._reply_box.set_visible(False)
        rsw = Gtk.ScrolledWindow(min_content_height=56, max_content_height=140, propagate_natural_height=True)
        rsw.add_css_class("card")
        self._rtv = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, top_margin=6, bottom_margin=6,
                                 left_margin=8, right_margin=8, accepts_tab=False)
        rsw.set_child(self._rtv)
        self._reply_box.append(rsw)
        send = Gtk.Button(label="Reply", halign=Gtk.Align.END)
        send.add_css_class("suggested-action")
        send.connect("clicked", self._send)
        self._reply_box.append(send)
        self.append(self._reply_box)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._key)
        self.add_controller(keys)

    def _key(self, c, keyval, code, state):
        if keyval == Gdk.KEY_Escape:
            self.finish(False)
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and state & Gdk.ModifierType.CONTROL_MASK \
                and self._reply_box.get_visible():
            self._send()
            return True
        return False

    def _start_reply(self, *_):
        self._reply_btn.set_visible(False)
        self._reply_box.set_visible(True)
        GLib.idle_add(lambda: (self._rtv.grab_focus(), GLib.SOURCE_REMOVE)[1])

    def _send(self, *_):
        b = self._rtv.get_buffer()
        text = b.get_text(b.get_start_iter(), b.get_end_iter(), False).strip()
        if not text:
            return
        self.finish(False)
        self._on_reply(text)

    def finish(self, commit=False):
        if self._done:
            return
        self._done = True
        self._on_close(self)

    def focus(self):
        pass


class PdfView(Gtk.Widget, Gtk.Scrollable):
    __gtype_name__ = "FolioPdfView"
    __gsignals__ = {
        "zoom-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "page-changed": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
        "selection-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "scrolled": (GObject.SignalFlags.RUN_FIRST, None, (float,)),
        "message": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "tool-done": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "view-mode-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "style-changed": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "need-signature": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }
    hadjustment = GObject.Property(type=Gtk.Adjustment)
    vadjustment = GObject.Property(type=Gtk.Adjustment)
    hscroll_policy = GObject.Property(type=Gtk.ScrollablePolicy, default=Gtk.ScrollablePolicy.MINIMUM)
    vscroll_policy = GObject.Property(type=Gtk.ScrollablePolicy, default=Gtk.ScrollablePolicy.MINIMUM)

    def __init__(self, doc):
        super().__init__()
        self.doc = doc
        self.renderer = get_renderer()
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_focusable(True)
        self.set_overflow(Gtk.Overflow.HIDDEN)

        self._W = self._H = 0
        self._tops = []
        self._cw = self._ch = 0.0
        self.view_mode = "continuous"
        self.cover = False
        self._lefts, self._vis = [], (0, -1)
        self._rows, self._row_of = [], {}
        self._nav_until = 0.0
        self._hadj = Gtk.Adjustment()
        self._vadj = Gtk.Adjustment()
        self._hid = self._vid = None
        self._in_cfg = False
        self.connect("notify::hadjustment", lambda *_: self._rewire())
        self.connect("notify::vadjustment", lambda *_: self._rewire())
        self._rewire()

        self.zoom = 1.25 * PX_PER_PT
        self._fit = None
        self._h_centered = False
        self._W = self._H = 0
        self._tops = []
        self._cw = self._ch = 0.0
        self._x_off = 0.0
        self._cur_page = 0
        self._wanted = set()
        self._zooming = False
        self._zoom_timer = 0
        self.invert = False
        self.scale_factor = 1

        # tools
        self.tool = "select"
        self.styles = default_styles()
        self.table_size = (3, 3)
        self._selbar = self._annbar = None
        self._last_cell = None
        self._align_scope = "cell"
        self._tbl_group = None
        self._annbar_key = None
        self._rz = None
        self._pending_style, self._style_timer = {}, 0

        # state
        self._sel = None            # (page, k0, k1)
        self._sel_groups = []
        self._anchor_word = None    # (page, k)
        self._asel = None           # selected annotation dict + page
        self._move = None
        self._mode = None
        self._press = None
        self._press_pt = None
        self._draft = None
        self._ptr = (0, 0)
        self._hits = {}
        self._hit_flat = []
        self._hit_cur = -1
        self._auto = None
        self._rzoom = False
        self.overlay = None
        self._editor = None
        self._hover_key = None
        self._hover_timer = 0
        self._hover_pop = None
        self._erase = {}
        self._form = None           # (page, widget dict) pressed in select mode
        self._stamp_field = None    # form field rect a signature click landed in
        self._last_pt = None
        self._sel_notified = False
        self._accent = (0.21, 0.52, 0.89)

        self._doc_h = doc.connect("changed", self._on_doc_changed)
        self._build_controllers()
        self.add_css_class("folio-pdfview")

    # ------------------------------------------------------------------
    # Scrollable plumbing
    # ------------------------------------------------------------------
    def _rewire(self):
        h = self.props.hadjustment or self._hadj
        v = self.props.vadjustment or self._vadj
        if self._hid:
            self._hadj.disconnect(self._hid)
            self._vadj.disconnect(self._vid)
        self._hadj, self._vadj = h, v
        self._hid = h.connect("value-changed", self._on_scroll)
        self._vid = v.connect("value-changed", self._on_scroll)
        if self._W:
            self._configure()

    def do_measure(self, orientation, for_size):
        return (120, 480, -1, -1)

    def do_size_allocate(self, width, height, baseline):
        anchor = self._anchor_at(0) if self._tops else None
        self._W, self._H = width, height
        self.scale_factor = self.get_scale_factor()
        self._layout()
        if anchor:
            self._apply_anchor(anchor, 0)

    def _configure(self):
        W, H = self._W, self._H
        self._in_cfg = True
        v, h = self._vadj, self._hadj
        v.configure(min(v.get_value(), max(0.0, self._ch - H)), 0, max(self._ch, H), 56, H * 0.9, H)
        h.configure(min(h.get_value(), max(0.0, self._cw - W)), 0, max(self._cw, W), 32, W * 0.9, W)
        self._in_cfg = False

    def _on_scroll(self, *_):
        if self._in_cfg:
            return
        self.queue_draw()
        self._update_current_page()
        self._update_bars()
        span = self._vadj.get_upper() - self._vadj.get_page_size()
        self.emit("scrolled", self._vadj.get_value() / span if span > 0 else 0.0)

    def set_scroll_fraction(self, f):
        span = self._vadj.get_upper() - self._vadj.get_page_size()
        if span > 0:
            self._vadj.set_value(f * span)

    # ------------------------------------------------------------------
    # layout / zoom
    # ------------------------------------------------------------------
    @property
    def zoom_pct(self):
        return self.zoom / PX_PER_PT * 100.0

    # ---- view modes ------------------------------------------------------
    @property
    def single_mode(self):
        return self.view_mode in ("single", "facing-single")

    def _make_rows(self):
        n = self.doc.n_pages
        if self.view_mode in ("continuous", "single"):
            return [[i] for i in range(n)]
        rows, i = [], 0
        if self.cover and n:
            rows.append([0])
            i = 1
        while i < n:
            rows.append(list(range(i, min(i + 2, n))))
            i += 2
        return rows

    def set_view_mode(self, mode, cover=None):
        if mode not in VIEW_MODES:
            return
        if cover is not None:
            self.cover = bool(cover)
        keep = self._cur_page
        self.view_mode = mode
        if not self._tops:                      # not allocated yet: the first layout will pick it up
            self.emit("view-mode-changed")
            return
        self._layout()
        self._cur_page = min(keep, max(0, self.doc.n_pages - 1))
        self._show_page(self._cur_page, emit=False)
        self.emit("view-mode-changed")
        self.queue_draw()

    def set_cover(self, cover):
        self.set_view_mode(self.view_mode, cover=cover)

    def _row_pages_of(self, i):
        r = self._row_of.get(i)
        return self._rows[r] if r is not None else [i]

    def _show_page(self, i, to_bottom=False, emit=True):
        """Single modes: make the row holding page i the visible one.  Continuous: scroll to it."""
        n = self.doc.n_pages
        if not n:
            return
        i = max(0, min(i, n - 1))
        first = self._row_pages_of(i)[0]
        changed = first != self._cur_page
        self._cur_page = first if self.single_mode or self.view_mode == "facing" else i
        if self.single_mode:
            self._layout()
            self._vadj.set_value(max(0.0, self._vadj.get_upper() - self._vadj.get_page_size()) if to_bottom else 0.0)
            self._hadj.set_value(max(0.0, (self._hadj.get_upper() - self._hadj.get_page_size()) / 2))
        else:
            self._vadj.set_value(self._tops[i] - MARGIN / 2)
        if changed and emit:
            self.emit("page-changed", self._cur_page)

    def step_row(self, d, to_bottom=False):
        """Single modes: go to the previous / next page (or spread). Returns False at the ends."""
        r = self._row_of.get(self._cur_page, 0) + d
        if r < 0 or r >= len(self._rows):
            return False
        self._show_page(self._rows[r][0], to_bottom=to_bottom)
        return True

    def key_nav(self, keyval, state):
        """Keyboard paging in single-page modes (continuous modes are handled by the scroll window)."""
        if not self.single_mode:
            return False
        v, h = self._vadj, self._hadj
        at_top = v.get_value() <= 0.5
        at_bottom = v.get_value() >= v.get_upper() - v.get_page_size() - 0.5
        no_h = h.get_upper() - h.get_page_size() < 1
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        if keyval in (Gdk.KEY_Page_Down, Gdk.KEY_space) and at_bottom:
            return self.step_row(1)
        if keyval == Gdk.KEY_Page_Up and at_top:
            return self.step_row(-1, to_bottom=True)
        if keyval == Gdk.KEY_Right and no_h:
            return self.step_row(1)
        if keyval == Gdk.KEY_Left and no_h:
            return self.step_row(-1)
        if ctrl and keyval == Gdk.KEY_Home:
            self._show_page(0)
            return True
        if ctrl and keyval == Gdk.KEY_End:
            self._show_page(self.doc.n_pages - 1)
            return True
        return False

    def _layout(self):
        sizes = self.doc.sizes
        if not sizes or self._W <= 0:
            return
        W, H = self._W, self._H
        n = len(sizes)
        rows = self._make_rows()
        row_of = {i: r for r, pages in enumerate(rows) for i in pages}
        self._rows, self._row_of = rows, row_of
        single = self.single_mode
        self._cur_page = min(self._cur_page, n - 1)
        cur_row = row_of[self._cur_page]
        shown = [cur_row] if single else list(range(len(rows)))

        def row_w(r):
            return sum(sizes[i][0] for i in rows[r])

        def row_h(r):
            return max(sizes[i][1] for i in rows[r])

        old = self.zoom
        widest = max(len(pg) for pg in rows)
        if self._fit == "width":
            self.zoom = (W - 2 * MARGIN - GAP * (widest - 1)) / max(row_w(r) for r in range(len(rows)))
        elif self._fit == "page":
            self.zoom = min((W - 2 * MARGIN - GAP * (len(rows[cur_row]) - 1)) / row_w(cur_row),
                            (H - 2 * MARGIN) / row_h(cur_row))
        self.zoom = max(MIN_PCT, min(MAX_PCT, self.zoom / PX_PER_PT * 100)) / 100 * PX_PER_PT
        z = self.zoom

        def row_px(r):
            return row_w(r) * z + GAP * (len(rows[r]) - 1)

        self._cw = max(row_px(r) for r in shown) + 2 * MARGIN
        self._x_off = max(0.0, (W - self._cw) / 2)
        tops, lefts = [0.0] * n, [0.0] * n
        y = MARGIN
        for r in shown:
            x = self._x_off + (self._cw - row_px(r)) / 2
            for i in rows[r]:
                tops[i], lefts[i] = y, x
                x += sizes[i][0] * z + GAP
            y += row_h(r) * z + GAP
        self._ch = y - GAP + MARGIN
        if single:
            lo, hi = rows[cur_row][0], rows[cur_row][-1]
            for i in range(lo):
                tops[i] = -1e7 + i          # hidden pages keep the list sorted for bisect
            for i in range(hi + 1, n):
                tops[i] = 1e7 + i
            self._vis = (lo, hi)
        else:
            self._vis = (0, n - 1)
        self._tops, self._lefts = tops, lefts
        self._configure()
        GLib.idle_add(lambda: (self._update_bars(), GLib.SOURCE_REMOVE)[1])
        if not self._h_centered and self._cw > W:
            self._h_centered = True
            self._hadj.set_value((self._cw - W) / 2)
        self.queue_draw()
        if abs(old - self.zoom) > 1e-6:
            self.emit("zoom-changed")

    def _page_left(self, i):
        return self._lefts[i]

    def _anchor_at(self, y_view):
        if not self._tops:
            return None
        cy = self._vadj.get_value() + y_view
        i = max(0, bisect.bisect_right(self._tops, cy) - 1)
        return (i, (cy - self._tops[i]) / self.zoom)

    def _apply_anchor(self, anchor, y_view):
        i, off = anchor
        i = min(i, len(self._tops) - 1)
        self._vadj.set_value(self._tops[i] + off * self.zoom - y_view)

    def set_zoom_pct(self, pct, anchor=None, fit=None):
        pct = max(MIN_PCT, min(MAX_PCT, pct))
        if not self._tops:
            return
        ax, ay = anchor if anchor else (self._W / 2, self._H / 2)
        cy = self._vadj.get_value() + ay
        i = max(0, bisect.bisect_right(self._tops, cy) - 1)
        oz = self.zoom
        offy = (cy - self._tops[i]) / oz
        offx = (self._hadj.get_value() + ax - self._page_left(i)) / oz
        self._fit = fit
        self.zoom = pct / 100 * PX_PER_PT
        self._layout()
        self._vadj.set_value(self._tops[i] + offy * self.zoom - ay)
        self._hadj.set_value(self._page_left(i) + offx * self.zoom - ax)
        self._mark_zooming()

    def zoom_in(self):
        self.set_zoom_pct(self.zoom_pct * 1.2)

    def zoom_out(self):
        self.set_zoom_pct(self.zoom_pct / 1.2)

    def fit_width(self):
        anchor = self._anchor_at(0)
        self._fit = "width"
        self._layout()
        if anchor:
            self._apply_anchor(anchor, 0)
        self._hadj.set_value(0)
        self._mark_zooming()

    def fit_page(self):
        self._fit = "page"
        self._layout()
        self.scroll_to_page(self._cur_page)
        self._mark_zooming()

    def _mark_zooming(self):
        self._zooming = True
        if self._zoom_timer:
            GLib.source_remove(self._zoom_timer)
        self._zoom_timer = GLib.timeout_add(140, self._zoom_settled)

    def _zoom_settled(self):
        self._zoom_timer = 0
        self._zooming = False
        self.queue_draw()
        return False

    def scroll_to_page(self, i):
        if not self._tops:
            return
        self._show_page(i)

    def scroll_to_point(self, i, pt=None):
        if not self._tops:
            return
        i = max(0, min(i, len(self._tops) - 1))
        if self.single_mode:
            self._show_page(i)
        y = 0.0
        if pt is not None:
            try:
                y = (pymupdf.Point(pt) * self.doc.rotation_matrix(i)).y * self.zoom
            except Exception:
                y = 0.0
        self._vadj.set_value(self._tops[i] + y - 48)

    def _update_current_page(self):
        if not self._tops:
            return
        if self.single_mode:
            return
        probe = self._vadj.get_value() + self._H * 0.35
        i = max(0, min(len(self._tops) - 1, bisect.bisect_right(self._tops, probe) - 1))
        if self.view_mode == "facing":
            i = self._row_pages_of(i)[0]
        if i != self._cur_page:
            self._cur_page = i
            self.emit("page-changed", i)

    @property
    def current_page(self):
        return self._cur_page

    # ------------------------------------------------------------------
    # document changes
    # ------------------------------------------------------------------
    def _on_doc_changed(self, doc, structure, pages):
        self._cur_page = min(self._cur_page, doc.n_pages - 1)
        if structure:
            anchor = self._anchor_at(0)
            self._layout()
            if anchor:
                self._apply_anchor(anchor, 0)
            self._update_current_page()
        # selections refer to page content that may be gone
        self.clear_selection(emit=False)
        if self._asel and (self._asel["page"] >= doc.n_pages or
                           not any(a["uid"] == self._asel["uid"] for a in doc.annots(self._asel["page"]))):
            self._asel = None
        self._hits = {}
        self._hit_flat, self._hit_cur = [], -1
        self.emit("selection-changed")
        self.queue_draw()
        self._annbar_key = None
        self._update_bars()

    def detach(self):
        if self._doc_h:
            try:
                self.doc.disconnect(self._doc_h)
            except Exception:
                pass
            self._doc_h = 0

    # ------------------------------------------------------------------
    # coordinate helpers
    # ------------------------------------------------------------------
    def _page_at(self, x, y, clamp=False):
        """widget point -> (page, unrotated pdf point) or None"""
        if not self._tops:
            return None
        cy = self._vadj.get_value() + y
        cx = self._hadj.get_value() + x
        z = self.zoom
        sizes = self.doc.sizes
        i = max(self._vis[0], min(self._vis[1], bisect.bisect_right(self._tops, cy) - 1))
        row = self._row_pages_of(i)
        row = [j for j in row if self._vis[0] <= j <= self._vis[1]] or [i]
        pick = None
        for j in row:
            if self._lefts[j] <= cx <= self._lefts[j] + sizes[j][0] * z:
                pick = j
                break
        if pick is None:
            if not clamp:
                return None
            pick = min(row, key=lambda j: min(abs(cx - self._lefts[j]), abs(cx - self._lefts[j] - sizes[j][0] * z)))
        i = pick
        pw, ph = sizes[i]
        dx = (cx - self._lefts[i]) / z
        dy = (cy - self._tops[i]) / z
        if not clamp and not (0 <= dx <= pw and 0 <= dy <= ph):
            return None
        dx = max(0.0, min(pw, dx))
        dy = max(0.0, min(ph, dy))
        m = self.doc.rotation_matrix(i)
        pt = pymupdf.Point(dx, dy) * ~m
        return i, pt

    def _to_widget_rect(self, i, r):
        """unrotated rect tuple -> widget rect (x, y, w, h)"""
        m = self.doc.rotation_matrix(i)
        rr = pymupdf.Rect(r) * m
        z = self.zoom
        x = self._page_left(i) - self._hadj.get_value()
        y = self._tops[i] - self._vadj.get_value()
        return (x + rr.x0 * z, y + rr.y0 * z, rr.width * z, rr.height * z)

    # ------------------------------------------------------------------
    # drawing
    # ------------------------------------------------------------------
    def do_snapshot(self, snapshot):
        if not self._tops:
            return
        H = self._H
        vy = self._vadj.get_value()
        vx = self._hadj.get_value()
        n = len(self._tops)
        lo, hi = self._vis
        first = max(lo, min(hi, bisect.bisect_right(self._tops, vy) - 1))
        while first > lo and abs(self._tops[first - 1] - self._tops[first]) < 0.5:
            first -= 1                                   # left page of a two-page row
        s = self.scale_factor
        z = self.zoom
        wanted = set()
        paper = rgba(0.09, 0.09, 0.1) if self.invert else rgba(1, 1, 1)
        shadow = rgba(0, 0, 0, 0.28)
        try:
            self._accent = self._accent_rgb()
        except Exception:
            pass

        i = first
        last = first
        while i <= hi and self._tops[i] < vy + H:
            last = i
            pw, ph = self.doc.sizes[i]
            w, h = pw * z, ph * z
            x = self._page_left(i) - vx
            y = self._tops[i] - vy
            tok = self.doc.tokens[i]
            rs = z * s
            tex, exact = self.renderer.best(self.doc, tok, self.invert, rs)
            if tex is not None and exact:
                w, h = tex.get_width() / s, tex.get_height() / s
                x, y = round(x * s) / s, round(y * s) / s
            rect = grect(x, y, w, h)
            rr = Gsk.RoundedRect()
            rr.init_from_rect(rect, 0.0)
            snapshot.append_outset_shadow(rr, shadow, 0, 1, 0, 7)
            snapshot.append_color(paper, rect)
            if tex is not None:
                snapshot.append_scaled_texture(tex, Gsk.ScalingFilter.LINEAR, rect)
            if not exact:
                key = self.renderer.make_key(self.doc, tok, self.invert, rs)
                wanted.add(key)
                self._wanted.add(key)
                if not self._zooming:
                    self.renderer.request(self, self.doc, i, tok, self.invert, rs, 0)
            self._draw_overlays(snapshot, i)
            i += 1

        # prefetch neighbours
        if not self._zooming:
            for j in (first - 1, last + 1):
                if lo <= j <= hi:
                    tok = self.doc.tokens[j]
                    tex, exact = self.renderer.best(self.doc, tok, self.invert, z * s)
                    if not exact:
                        key = self.renderer.make_key(self.doc, tok, self.invert, z * s)
                        wanted.add(key)
                        self._wanted.add(key)
                        self.renderer.request(self, self.doc, j, tok, self.invert, z * s, 1)
        self._wanted = wanted
        self._draw_draft(snapshot)
        for uid, (pg, r) in self._erase.items():
            x, y, w, h = self._to_widget_rect(pg, r)
            snapshot.append_color(rgba(0.85, 0.15, 0.15, 0.25), grect(x - 2, y - 2, w + 4, h + 4))
        if self._auto:
            ox, oy = self._auto["ox"], self._auto["oy"]
            rr = Gsk.RoundedRect()
            rr.init_from_rect(grect(ox - 11, oy - 11, 22, 22), 11.0)
            ar, ag, ab = self._accent
            snapshot.append_color(rgba(1, 1, 1, 0.85), grect(ox - 11, oy - 11, 22, 22))
            snapshot.append_border(rr, [2.0] * 4, [rgba(ar, ag, ab, 1)] * 4)
            dot = Gsk.RoundedRect()
            dot.init_from_rect(grect(ox - 3, oy - 3, 6, 6), 3.0)
            snapshot.push_rounded_clip(dot)
            snapshot.append_color(rgba(ar, ag, ab, 1), grect(ox - 3, oy - 3, 6, 6))
            snapshot.pop()

    def is_wanted(self, key):
        return key in self._wanted

    def on_rendered(self, key):
        self.queue_draw()

    def _accent_rgb(self):
        try:
            from gi.repository import Adw
            c = Adw.StyleManager.get_default().get_accent_color_rgba()
            return (c.red, c.green, c.blue)
        except Exception:
            return (0.21, 0.52, 0.89)

    def _draw_overlays(self, snapshot, i):
        ar, ag, ab = self._accent
        # form fields: make them findable (and clickable) in select mode
        if self.tool in ("select", "signature"):
            for wdg in self.doc.widgets(i):
                x, y, w, h = self._to_widget_rect(i, wdg["rect"])
                snapshot.append_color(rgba(ar, ag, ab, 0.10), grect(x, y, w, h))
                rr = Gsk.RoundedRect()
                rr.init_from_rect(grect(x, y, w, h), 2.0)
                snapshot.append_border(rr, [1.2] * 4, [rgba(ar, ag, ab, 0.75)] * 4)
                if wdg["type"] in ("CheckBox", "RadioButton") and wdg.get("value"):
                    snapshot.append_color(rgba(ar, ag, ab, 0.55),
                                          grect(x + w * 0.28, y + h * 0.28, w * 0.44, h * 0.44))
        # search hits
        for k, r in enumerate(self._hits.get(i, ())):
            cur = self._hit_cur >= 0 and self._hit_flat[self._hit_cur] == (i, k)
            col = rgba(1.0, 0.55, 0.0, 0.55) if cur else rgba(1.0, 0.9, 0.0, 0.45)
            x, y, w, h = self._to_widget_rect(i, r)
            snapshot.append_color(col, grect(x, y, w, h))
        # text selection
        if self._sel and self._sel[0] == i:
            for g in self._sel_groups:
                x, y, w, h = self._to_widget_rect(i, g)
                snapshot.append_color(rgba(ar, ag, ab, 0.35), grect(x, y, w, h))
        # selected annotation
        if self._asel and self._asel["page"] == i:
            r = self._asel["rect"]
            if self._move:
                r = (r[0] + self._move[0], r[1] + self._move[1], r[2] + self._move[0], r[3] + self._move[1])
            x, y, w, h = self._to_widget_rect(i, r)
            x, y, w, h = x - 3, y - 3, w + 6, h + 6
            rr = Gsk.RoundedRect()
            rr.init_from_rect(grect(x, y, w, h), 3.0)
            c = rgba(ar, ag, ab, 1.0)
            snapshot.append_border(rr, [1.5] * 4, [c] * 4)
            if self._rz is None:
                for _name, hx, hy in self._handle_points():
                    hr = Gsk.RoundedRect()
                    hr.init_from_rect(grect(hx - 5, hy - 5, 10, 10), 2.0)
                    snapshot.append_color(rgba(1, 1, 1, 1), grect(hx - 5, hy - 5, 10, 10))
                    snapshot.append_border(hr, [1.5] * 4, [c] * 4)
            elif self._rz.get("after"):
                after = self._rz["after"]
                c2 = rgba(ar, ag, ab, 0.95)
                if after["type"] in ("line", "arrow"):
                    b = Gsk.PathBuilder.new()
                    p0 = self._to_widget_rect(i, (*after["p0"], *after["p0"]))
                    p1 = self._to_widget_rect(i, (*after["p1"], *after["p1"]))
                    b.move_to(p0[0], p0[1])
                    b.line_to(p1[0], p1[1])
                    st = Gsk.Stroke.new(2.0)
                    snapshot.push_stroke(b.to_path(), st)
                    snapshot.append_color(c2, grect(0, 0, self._W, self._H))
                    snapshot.pop()
                else:
                    r2 = self._ink_bbox(after) if after["type"] == "ink" else after["rect"]
                    x, y, w, h = self._to_widget_rect(i, r2)
                    rr2 = Gsk.RoundedRect()
                    rr2.init_from_rect(grect(x, y, w, h), 0.0)
                    snapshot.append_border(rr2, [2.0] * 4, [c2] * 4)

    def _draw_draft(self, snapshot):
        d = self._draft
        if not d:
            return
        i = d["page"]
        col = d["color"]
        c = rgba(col[0], col[1], col[2], 0.9)
        if d["kind"] in ("rect", "ellipse", "text", "table"):
            x, y, w, h = self._to_widget_rect(i, d["rect"])
            rr = Gsk.RoundedRect()
            rr.init_from_rect(grect(x, y, w, h), 0.0)
            if d["kind"] == "ellipse":
                rr.init_from_rect(grect(x, y, w, h), 0.0)
                rr.init(grect(x, y, w, h), *[Graphene.Size().init(w / 2, h / 2)] * 4)
            snapshot.append_border(rr, [d.get("width", 1.5) * self.zoom / PX_PER_PT] * 4, [c] * 4)
        elif d["kind"] in ("line", "arrow"):
            b = Gsk.PathBuilder.new()
            x0, y0, _, _ = self._to_widget_rect(i, (d["p0"][0], d["p0"][1], d["p0"][0], d["p0"][1]))
            x1, y1, _, _ = self._to_widget_rect(i, (d["p1"][0], d["p1"][1], d["p1"][0], d["p1"][1]))
            b.move_to(x0, y0)
            b.line_to(x1, y1)
            if d["kind"] == "arrow" and (x1 - x0 or y1 - y0):
                ang = math.atan2(y1 - y0, x1 - x0)
                hl = 10 + d["width"] * self.zoom
                for da in (2.6, -2.6):
                    b.move_to(x1, y1)
                    b.line_to(x1 + hl * math.cos(ang + da), y1 + hl * math.sin(ang + da))
            stroke = Gsk.Stroke.new(max(1.0, d["width"] * self.zoom))
            stroke.set_line_cap(Gsk.LineCap.ROUND)
            snapshot.push_stroke(b.to_path(), stroke)
            snapshot.append_color(c, grect(0, 0, self._W, self._H))
            snapshot.pop()
        elif d["kind"] == "ink" and len(d["pts"]) > 1:
            b = Gsk.PathBuilder.new()
            first = True
            for p in d["pts"]:
                x, y, _, _ = self._to_widget_rect(i, (p[0], p[1], p[0], p[1]))
                if first:
                    b.move_to(x, y)
                    first = False
                else:
                    b.line_to(x, y)
            stroke = Gsk.Stroke.new(max(1.0, d["width"] * self.zoom))
            stroke.set_line_cap(Gsk.LineCap.ROUND)
            stroke.set_line_join(Gsk.LineJoin.ROUND)
            snapshot.push_stroke(b.to_path(), stroke)
            snapshot.append_color(c, grect(0, 0, self._W, self._H))
            snapshot.pop()

    # ------------------------------------------------------------------
    # input
    # ------------------------------------------------------------------
    def _build_controllers(self):
        drag = Gtk.GestureDrag()
        drag.set_button(1)
        drag.connect("drag-begin", self._drag_begin)
        drag.connect("drag-update", self._drag_update)
        drag.connect("drag-end", self._drag_end)
        self.add_controller(drag)

        click = Gtk.GestureClick()
        click.set_button(1)
        click.connect("pressed", self._clicked)
        self.add_controller(click)

        rclick = Gtk.GestureClick()
        rclick.set_button(3)
        rclick.connect("pressed", self._right_clicked)
        rclick.connect("released", self._right_released)
        self.add_controller(rclick)

        mid = Gtk.GestureClick()
        mid.set_button(2)
        mid.connect("pressed", self._mid_pressed)
        mid.connect("released", self._mid_released)
        self.add_controller(mid)

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._motion)
        motion.connect("leave", lambda *_: self._hover_clear())
        self.add_controller(motion)

        scroll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        scroll.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        scroll.connect("scroll", self._scroll)
        self.add_controller(scroll)

        pinch = Gtk.GestureZoom()
        pinch.connect("begin", lambda g, s: setattr(self, "_pinch_base", self.zoom_pct))
        pinch.connect("scale-changed", self._pinch)
        self.add_controller(pinch)

    def _scroll(self, ctl, dx, dy):
        state = ctl.get_current_event_state()
        if self._rzoom:
            if state & Gdk.ModifierType.BUTTON3_MASK:
                self.set_zoom_pct(self.zoom_pct * (1.12 ** (-dy)), anchor=self._ptr)
                return True
            self._rzoom = False
        if not (state & Gdk.ModifierType.CONTROL_MASK):
            if self.single_mode and dy:
                v = self._vadj
                at_top = v.get_value() <= 0.5
                at_bottom = v.get_value() >= v.get_upper() - v.get_page_size() - 0.5
                now = time.monotonic()
                if (dy > 0 and at_bottom) or (dy < 0 and at_top):
                    if now >= self._nav_until:
                        self._nav_until = now + 0.35
                        self.step_row(1 if dy > 0 else -1, to_bottom=dy < 0)
                    return True                          # also swallows leftover momentum
            return False
        self.set_zoom_pct(self.zoom_pct * (1.12 ** (-dy)), anchor=self._ptr)
        return True

    def _pinch(self, g, scale):
        ok, cx, cy = g.get_bounding_box_center()
        self.set_zoom_pct(getattr(self, "_pinch_base", self.zoom_pct) * scale, anchor=(cx, cy) if ok else None)

    # -- helpers for hit testing
    def _word_at(self, i, pt, nearest=False):
        words = self.doc.words(i)
        best, bd = None, 1e18
        px, py = pt.x, pt.y
        for k, w in enumerate(words):
            if w[0] <= px <= w[2] and w[1] <= py <= w[3]:
                return k
            if nearest:
                dx = max(w[0] - px, 0.0, px - w[2])
                dy = max(w[1] - py, 0.0, py - w[3])
                d = dy * 4 + dx
                if d < bd:
                    best, bd = k, d
        return best

    def _annot_at(self, i, pt):
        pad = 3.0 / max(self.zoom / PX_PER_PT, 0.2)
        for a in reversed(self.doc.annots(i)):
            if a.get("reply_to"):
                continue
            x0, y0, x1, y1 = a["rect"]
            if not (x0 - pad <= pt.x <= x1 + pad and y0 - pad <= pt.y <= y1 + pad):
                continue
            if a["kind"] in ("rect", "ellipse") and not a["filled"]:
                inner = (x0 + pad * 2 < pt.x < x1 - pad * 2 and y0 + pad * 2 < pt.y < y1 - pad * 2)
                if inner:
                    continue
            return a
        return None

    def _link_at(self, i, pt):
        for l in self.doc.links(i):
            if l["from"].contains(pt):
                return l
        return None

    def _widget_at(self, i, pt):
        for wdg in reversed(self.doc.widgets(i)):
            x0, y0, x1, y1 = wdg["rect"]
            if x0 <= pt.x <= x1 and y0 <= pt.y <= y1:
                return wdg
        return None

    # ---- form filling ------------------------------------------------------
    def _activate_widget(self, i, wdg, x, y):
        fresh = next((w for w in self.doc.widgets(i) if w["id"] == wdg["id"]), wdg)
        kind, wid = fresh["type"], fresh["id"]
        wx, wy, ww, wh = self._to_widget_rect(i, fresh["rect"])
        if kind == "CheckBox":
            self.doc.execute(SetField(i, wid, bool(fresh["value"]), not fresh["value"]))
        elif kind == "RadioButton":
            if not fresh.get("selected"):
                self.doc.execute(SetField(i, wid, self.doc.radio_selected(i, fresh["name"]), wid))
        elif kind in ("ComboBox", "ListBox"):
            self._choose_field_value(i, fresh, x, y)
        elif kind == "PushButton":
            self.emit("message", "This button runs an action in the original app — nothing to fill in")
        else:  # Text, Signature and anything else editable as text
            title = fresh.get("label") or fresh.get("name") or "Form field"

            def commit(text, before=fresh["value"]):
                if text != before:
                    self.doc.execute(SetField(i, wid, before, text))

            self._open_editor(wx, wy + wh, fresh["value"], title, commit, allow_empty=True)

    def _choose_field_value(self, i, wdg, x, y):
        choices = wdg["choices"]
        editable = bool(wdg["flags"] & 131072)  # combo 'edit' flag: free text allowed too
        if not choices and not editable:
            return
        if not choices:
            self._activate_text_fallback(i, wdg, x, y)
            return
        pop = Gtk.Popover()
        pop.set_parent(self)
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

        for ch in choices:
            mark = "✓  " if ch == wdg["value"] else "     "
            add(mark + ch, lambda ch=ch: self.doc.execute(
                SetField(i, wdg["id"], wdg["value"], ch)) if ch != wdg["value"] else None)
        if wdg["value"]:
            add("Clear", lambda: self.doc.execute(SetField(i, wdg["id"], wdg["value"], "")))
        if editable:
            add("Type a value…", lambda: self._activate_text_fallback(i, wdg, x, y))
        pop.set_child(box)
        pop.connect("closed", lambda p: GLib.idle_add(lambda: (p.unparent(), GLib.SOURCE_REMOVE)[1]))
        pop.popup()
        self._field_pop = pop

    def _activate_text_fallback(self, i, wdg, x, y):
        wx, wy, ww, wh = self._to_widget_rect(i, wdg["rect"])

        def commit(text, before=wdg["value"]):
            if text != before:
                self.doc.execute(SetField(i, wdg["id"], before, text))

        self._open_editor(wx, wy + wh, wdg["value"], wdg.get("name") or "Form field", commit,
                          allow_empty=True)

    # ---- flat-form stamps & signature ---------------------------------------
    def _place_stamp(self, tool, i, pt):
        color = self._color("ink")
        width = float(self._st("ink").get("width", 2.0))
        b = self._page_bounds(i)
        cx = min(max(pt.x, b.x0 + 10), b.x1 - 10)
        cy = min(max(pt.y, b.y0 + 10), b.y1 - 10)
        if tool == "signature":
            self._place_signature(i, pt)
            return
        if tool == "stamp-line":
            spec = {"type": "line", "p0": (cx, cy), "p1": (min(cx + 90.0, b.x1 - 4), cy),
                    "color": color, "width": width, "opacity": 1.0}
        elif tool == "stamp-date":
            import datetime as _dt
            text = _dt.date.today().strftime("%d/%m/%Y")
            spec = {"type": "freetext", "rect": (cx, cy - 9, min(cx + 110.0, b.x1 - 4), cy + 12),
                    "text": text, "fontsize": 12.0, "color": color, "fill": None, "opacity": 1.0}
        else:
            if tool == "stamp-check":
                strokes = [[(cx - 8, cy), (cx - 3, cy + 6), (cx + 9, cy - 7)]]
            elif tool == "stamp-cross":
                strokes = [[(cx - 6, cy - 6), (cx + 6, cy + 6)], [(cx + 6, cy - 6), (cx - 6, cy + 6)]]
            else:  # stamp-dot: a fat little filled circle, drawn as a tight spiral of ink
                strokes = [[(cx + 3.2 * math.cos(a), cy + 3.2 * math.sin(a))
                            for a in (k * 0.7 for k in range(10))]]
                width = max(width, 3.5)
            spec = {"type": "ink", "strokes": strokes, "color": color, "width": width, "opacity": 1.0}
        try:
            self.doc.execute(AddAnnot(i, spec))
        except Exception as e:
            self.emit("message", f"Couldn't place stamp: {e}")

    def _place_signature(self, i, pt):
        img = load_signature()
        if not img:
            self.emit("need-signature")
            return
        field = self._stamp_field[1] if self._stamp_field and self._stamp_field[0] == i else None
        if field:
            rect = tuple(field)
        else:
            try:
                pix = pymupdf.Pixmap(img)
                ratio = pix.height / max(pix.width, 1)
            except Exception:
                ratio = 0.35
            w = 160.0
            h = min(max(w * ratio, 18.0), 90.0)
            b = self._page_bounds(i)
            x0 = min(max(pt.x - w / 2, b.x0 + 4), b.x1 - w - 4)
            y0 = min(max(pt.y - h / 2, b.y0 + 4), b.y1 - h - 4)
            rect = (x0, y0, x0 + w, y0 + h)
        try:
            self.doc.execute(AddAnnot(i, {"type": "image", "rect": rect, "image": img, "opacity": 1.0}))
            self.emit("message", "Signature placed — drag to move, handles to resize")
        except Exception as e:
            self.emit("message", f"Couldn't place signature: {e}")

    def _begin_edit_text(self, i, pt, x, y):
        """Click a printed line with the Edit Text tool: rewrite that line."""
        line = self.doc.text_line_at(i, pt)
        if line is None:
            self.emit("message", "No printed text there — the Edit Text tool rewrites lines of page text")
            return
        if abs(line["dir"][0]) < 0.99:
            self.emit("message", "Rotated text can't be edited yet")
            return
        wx, wy, ww, wh = self._to_widget_rect(i, line["rect"])

        def commit(text, before=line):
            if text.strip() and text != before["text"]:
                try:
                    self.doc.execute(ReplacePageText(i, before, text))
                except Exception as e:
                    self.emit("message", f"Couldn't edit text: {e}")

        self._open_editor(wx, wy + wh, line["text"], "Edit page text", commit)

    def _ask_crop(self, i, rect):
        """After dragging the crop area, ask whether it applies to this page or all of them."""
        dlg = Adw.AlertDialog.new("Crop pages",
                                  "Keep only the area you dragged? Content outside it is hidden, "
                                  "not deleted — undo or Reset Crop brings it back.")
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("page", "This Page")
        dlg.add_response("all", "All Pages")
        dlg.set_response_appearance("page", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("page")
        dlg.set_close_response("cancel")

        def resp(_d, r):
            if r == "cancel":
                return
            crops = {i: tuple(rect)}
            if r == "all":
                src = self._page_bounds(i)
                fx0 = (rect[0] - src.x0) / max(src.width, 1.0)
                fy0 = (rect[1] - src.y0) / max(src.height, 1.0)
                fx1 = (rect[2] - src.x0) / max(src.width, 1.0)
                fy1 = (rect[3] - src.y0) / max(src.height, 1.0)
                crops = {}
                for j in range(self.doc.n_pages):
                    b = self._page_bounds(j)
                    crops[j] = (b.x0 + fx0 * b.width, b.y0 + fy0 * b.height,
                                b.x0 + fx1 * b.width, b.y0 + fy1 * b.height)
            try:
                self.doc.execute(CropPages(crops))
            except Exception as e:
                self.emit("message", f"Couldn't crop: {e}")
            self.emit("tool-done")

        dlg.connect("response", resp)
        self._crop_dialog = dlg
        dlg.present(self.get_root())

    def _motion(self, ctl, x, y):
        self._ptr = (x, y)
        if self._auto:
            return
        if self._mode:
            self._hover_clear()
            return
        cur = "default"
        link = None
        tip = None
        if self.tool == "select" and self._asel and self._handle_at(x, y):
            self.set_cursor_from_name("crosshair")
            return
        if self.tool == "select":
            hit = self._page_at(x, y)
            if hit:
                i, pt = hit
                an = self._annot_at(i, pt)
                if an:
                    cur = "pointer"
                    if an["kind"] == "note" and an.get("text"):
                        tip = (("note", an["uid"]), an["text"])
                else:
                    link = self._link_at(i, pt)
                    if link:
                        cur = "pointer"
                    elif self._word_at(i, pt) is not None:
                        cur = "text"
        elif self.tool in MARKUP:
            cur = "text"
        elif self.tool == "hand":
            cur = "grab"
        else:
            cur = "crosshair"
        if link:
            self._hover_link(link, x, y)
        elif tip:
            if tip[0] != self._hover_key:
                self._hover_clear()
                self._hover_key = tip[0]
                self.set_tooltip_text(tip[1])
        else:
            self._hover_clear()
        self.set_cursor_from_name(cur)

    # ------------------------------------------------------------------
    # link hover preview
    # ------------------------------------------------------------------
    def _hover_link(self, l, x, y):
        key = (l.get("kind"), l.get("page"), l.get("uri"), tuple(l["from"]))
        if key == self._hover_key:
            return
        self._hover_clear()
        self._hover_key = key
        if l.get("kind") == pymupdf.LINK_URI and l.get("uri"):
            self.set_tooltip_text(l["uri"])
        elif l.get("kind") == pymupdf.LINK_GOTO and l.get("page", -1) >= 0:
            self._hover_timer = GLib.timeout_add(320, self._show_preview, l, x, y)

    def _hover_clear(self):
        if self._hover_timer:
            GLib.source_remove(self._hover_timer)
            self._hover_timer = 0
        if self._hover_pop is not None:
            pop, self._hover_pop = self._hover_pop, None
            pop.popdown()
            GLib.idle_add(lambda: (pop.unparent(), False)[1])
        if self._hover_key is not None:
            self.set_tooltip_text(None)
        self._hover_key = None

    def _show_preview(self, l, x, y):
        self._hover_timer = 0
        try:
            dest = min(l["page"], self.doc.n_pages - 1)
            sf = max(1, self.scale_factor)
            zoom = 1.3
            with self.doc.lock:
                page = self.doc.doc.load_page(dest)
                r = page.rect
                to = pymupdf.Point(l["to"]) if l.get("to") is not None else pymupdf.Point(0, 0)
                to = to * page.rotation_matrix
                w, h = min(360.0, r.width), min(210.0, r.height)
                x0 = max(0.0, min(to.x - 30, r.width - w))
                y0 = max(0.0, min(to.y - 18, r.height - h))
                clip = pymupdf.Rect(x0, y0, x0 + w, y0 + h)
                pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom * sf, zoom * sf), clip=clip, alpha=False, annots=True)
                data = bytes(pix.samples)
                pw, ph, stride = pix.width, pix.height, pix.stride
            tex = Gdk.MemoryTexture.new(pw, ph, Gdk.MemoryFormat.R8G8B8, GLib.Bytes.new(data), stride)
        except Exception as e:
            print("preview failed:", e)
            return False
        pic = Gtk.Picture.new_for_paintable(tex)
        pic.set_size_request(int(w * zoom), int(h * zoom))
        pic.set_can_shrink(False)
        pic.add_css_class("folio-thumb")
        cap = Gtk.Label(label=f"Page {dest + 1}")
        cap.add_css_class("caption")
        cap.add_css_class("dim-label")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        for m in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{m}")(6)
        box.append(pic)
        box.append(cap)
        pop = Gtk.Popover()
        pop.set_parent(self)
        pop.set_autohide(False)
        pop.set_can_target(False)
        pop.set_has_arrow(False)
        pop.set_position(Gtk.PositionType.BOTTOM)
        rr = Gdk.Rectangle()
        rr.x, rr.y, rr.width, rr.height = int(x), int(y) + 12, 1, 1
        pop.set_pointing_to(rr)
        pop.set_child(box)
        pop.popup()
        self._hover_pop = pop
        return False

    # ------------------------------------------------------------------
    # middle-button auto scroll
    # ------------------------------------------------------------------
    def _mid_pressed(self, g, n, x, y):
        self._hover_clear()
        if self._auto:
            self.stop_autoscroll()
            return
        self.grab_focus()
        self._auto = {"ox": x, "oy": y, "t0": time.monotonic(), "last": None}
        self._auto["tick"] = self.add_tick_callback(self._auto_tick)
        self.set_cursor_from_name("all-scroll")
        self.queue_draw()

    def _mid_released(self, g, n, x, y):
        # hold + drag = scroll while held; quick click = stay in auto-scroll mode
        if self._auto and time.monotonic() - self._auto["t0"] > 0.3:
            self.stop_autoscroll()

    def stop_autoscroll(self):
        if not self._auto:
            return False
        self.remove_tick_callback(self._auto["tick"])
        self._auto = None
        self.set_cursor_from_name("default")
        self.queue_draw()
        return True

    def _auto_tick(self, widget, clock):
        a = self._auto
        if not a:
            return GLib.SOURCE_REMOVE
        now = clock.get_frame_time() / 1e6
        dt = 0.0 if a["last"] is None else min(0.05, now - a["last"])
        a["last"] = now
        dx, dy = self._ptr[0] - a["ox"], self._ptr[1] - a["oy"]

        def speed(d):
            d = abs(d) - 14
            return 0.0 if d <= 0 else d * (6.0 + d * 0.06)

        vy = math.copysign(speed(dy), dy)
        vx = math.copysign(speed(dx), dx)
        if dt and (vy or vx):
            if vy:
                self._vadj.set_value(self._vadj.get_value() + vy * dt)
            if vx:
                self._hadj.set_value(self._hadj.get_value() + vx * dt)
        return GLib.SOURCE_CONTINUE

    # -- click / double click
    def _clicked(self, g, n_press, x, y):
        self.grab_focus()
        if n_press == 2 and self.tool == "select":
            hit = self._page_at(x, y)
            if not hit:
                return
            i, pt = hit
            a = self._annot_at(i, pt)
            if a and a["kind"] in ("freetext", "note"):
                self._select_annot(i, a)
                self.edit_selected(x, y)
            elif a and a["kind"] == "table":
                self._select_annot(i, a)
                r, c = self._cell_at(self._asel["spec"], pt)
                self._last_cell = (r, c)
                self.edit_table_cell(i, a["uid"], r, c)
            elif n_press == 2:
                k = self._word_at(i, pt)
                if k is not None:
                    self._sel = (i, k, k)
                    self._update_sel_groups()
                    self.emit("selection-changed")
                    self.queue_draw()

    def _right_released(self, g, n_press, x, y):
        if self._rzoom:
            self._rzoom = False
            self.set_cursor_from_name("default")

    def _right_clicked(self, g, n_press, x, y):
        self.grab_focus()
        self._hover_clear()
        if self.stop_autoscroll():
            return
        hit = self._page_at(x, y)
        if not hit:
            # right button on the grey area: hold it and turn the wheel to zoom
            self._rzoom = True
            self.set_cursor_from_name("zoom-in")
            return
        i, pt = hit
        a0 = self._annot_at(i, pt)
        if a0 and a0["kind"] == "table":
            self._table_menu(i, a0, pt, x, y)
            return
        pop = Gtk.Popover()
        pop.set_parent(self)
        r = Gdk.Rectangle(); r.x, r.y, r.width, r.height = int(x), int(y), 1, 1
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

        a = self._annot_at(i, pt)
        link = self._link_at(i, pt) if not a else None
        in_sel = False
        if self._sel and self._sel[0] == i:
            k = self._word_at(i, pt)
            in_sel = k is not None and self._sel[1] <= k <= self._sel[2]
        if a:
            self._select_annot(i, a)
            if a["kind"] in ("freetext", "note"):
                add("Edit text…", lambda: self.edit_selected(x, y))
            add("Delete", self.delete_selected)
        elif in_sel:
            add("Copy", self.copy_selection)
            add("Highlight", lambda: self.apply_markup("highlight"))
            add("Underline", lambda: self.apply_markup("underline"))
            add("Strikethrough", lambda: self.apply_markup("strike"))
        elif link is not None:
            if link.get("kind") == pymupdf.LINK_URI and link.get("uri"):
                add("Open Link…", lambda: self._confirm_link(link["uri"]))
                add("Copy Link Address", lambda: self._copy_text(link["uri"], "Link copied"))
            elif link.get("kind") == pymupdf.LINK_GOTO:
                add(f"Go to Page {link.get('page', 0) + 1}", lambda: self._follow_link(link))
        else:
            if self.doc.text_line_at(i, pt) is not None:
                add("Edit text here…", lambda: self._begin_edit_text(i, pt, x, y))
            add("Add text box here", lambda: self._begin_textbox(i, pt, None, x, y))
            add("Add note here", lambda: self._begin_note(i, pt, x, y))
        pop.set_child(box)
        pop.connect("closed", lambda p: GLib.idle_add(p.unparent))
        pop.popup()

    # -- drag
    def _st(self, tool=None):
        return self.styles.get(tool or self.tool) or {"color": (1.0, 0.0, 0.0), "opacity": 1.0, "width": 2.0}

    def _color(self, tool=None):
        return tuple(self._st(tool)["color"])

    def set_style(self, tool, **kw):
        """Change a tool's colour/opacity/width from inside the view (selection bar etc.)."""
        st = self.styles.get(tool)
        if st is None:
            return
        for k, v in kw.items():
            st[k] = tuple(v) if k == "color" else float(v)
        self.emit("style-changed", tool)

    def refresh_bars(self):
        if self._selbar is not None:
            self._selbar.sync()
        self._annbar_key = None
        self._update_bars()

    # ---- floating bars next to the selection / selected annotation -----------------
    def _ensure_bars(self):
        if self.overlay is None or self._selbar is not None:
            return
        self._selbar, self._annbar = SelectionBar(self), AnnotBar(self)
        for b in (self._selbar, self._annbar):
            b.set_halign(Gtk.Align.START)
            b.set_valign(Gtk.Align.START)
            b.set_visible(False)
            self.overlay.add_overlay(b)

    def _place_floating(self, bar, wx, wy, ww, wh):
        ok, pt = self.compute_point(self.overlay, Graphene.Point().init(wx, wy))
        ox, oy = (pt.x, pt.y) if ok else (wx, wy)
        bw = bar.measure(Gtk.Orientation.HORIZONTAL, -1)[1]
        bh = bar.measure(Gtk.Orientation.VERTICAL, -1)[1]
        ow, oh = self.overlay.get_width(), self.overlay.get_height()
        x = max(8, min(ox + ww / 2 - bw / 2, ow - bw - 8))
        y = oy - bh - 10
        if y < 8:
            y = oy + wh + 10
        y = max(8, min(y, oh - bh - 8))
        bar.set_margin_start(int(x))
        bar.set_margin_top(int(y))

    def _update_bars(self):
        if self.overlay is None:
            return
        want_sel = bool(self._sel and self._sel_groups) and self.tool in ("select", "hand") and self._mode != "sel"
        want_ann = (bool(self._asel) and self.tool == "select" and self._mode not in ("move", "resize")
                    and self._editor is None and self._rz is None)
        if not (want_sel or want_ann) and self._selbar is None:
            return
        self._ensure_bars()
        shown_sel = shown_ann = False
        if want_sel:
            page = self._sel[0]
            rs = [self._to_widget_rect(page, g) for g in self._sel_groups]
            x0, y0 = min(r[0] for r in rs), min(r[1] for r in rs)
            x1, y1 = max(r[0] + r[2] for r in rs), max(r[1] + r[3] for r in rs)
            if y1 > 0 and y0 < self._H:
                self._selbar.set_visible(True)          # a hidden widget measures as 0 x 0
                self._place_floating(self._selbar, x0, y0, x1 - x0, y1 - y0)
                shown_sel = True
        if want_ann:
            a = self._asel
            wx, wy, ww, wh = self._to_widget_rect(a["page"], a["rect"])
            if wy + wh > 0 and wy < self._H:
                key = (a["uid"], self.doc.tokens[a["page"]] if a["page"] < len(self.doc.tokens) else 0)
                if key != self._annbar_key and a.get("spec"):
                    self._annbar.load(a["kind"], a["spec"])
                    self._annbar_key = key
                self._annbar.set_visible(True)
                self._place_floating(self._annbar, wx, wy, ww, wh)
                shown_ann = True
        self._selbar.set_visible(shown_sel)
        self._annbar.set_visible(shown_ann)

    def comment_on_selection(self):
        if not (self._sel and self._sel_groups):
            return
        page = self._sel[0]
        g = self._sel_groups[0]
        wx, wy, ww, wh = self._to_widget_rect(page, (g[2], g[1], g[2], g[3]))
        pt = pymupdf.Point(g[2] + 3, g[1] - 2)
        self.clear_selection()
        self._begin_note(page, pt, wx, wy + wh)

    # ---- restyle the selected annotation (colour / opacity / width / size) --------
    def restyle_selected(self, which, value):
        if not self._asel:
            return
        self._pending_style[which] = value
        if self._style_timer:
            GLib.source_remove(self._style_timer)
            self._style_timer = 0
        if which == "color":
            self._flush_restyle()
        else:
            self._style_timer = GLib.timeout_add(250, self._flush_restyle)

    def _flush_restyle(self):
        self._style_timer = 0
        p, self._pending_style = self._pending_style, {}
        if not self._asel or not p:
            return False
        i, uid = self._asel["page"], self._asel["uid"]
        before = self.doc.spec_of(i, uid)
        if not before:
            return False
        after = dict(before)
        k = before["type"]
        if "color" in p:
            after["color"] = tuple(p["color"])
        if "opacity" in p and k != "note":
            after["opacity"] = float(p["opacity"])
        if "width" in p and k in WIDTH_KINDS:
            after["width"] = float(p["width"])
        if "size" in p and k == "freetext":
            after["fontsize"] = float(p["size"])
            after["rect"] = self._fit_rect(after.get("text", ""), after["fontsize"], before["rect"])
        elif "size" in p and k == "table":
            after["fontsize"] = float(p["size"])
            after = table_autogrow(after)
        after["modified"] = pdf_date()
        self.doc.execute(UpdateAnnot(i, uid, before, after))
        self._reselect(i, uid)
        return False

    def _reselect(self, i, uid):
        for a in self.doc.annots(i):
            if a["uid"] == uid:
                self._select_annot(i, a)
                return

    def _page_bounds(self, i):
        """The page rectangle in unrotated coordinates (annotations live there)."""
        pw, ph = self.doc.sizes[i]
        return pymupdf.Rect(0, 0, pw, ph) * ~self.doc.rotation_matrix(i)

    def _drag_begin(self, g, x, y):
        self._close_editor(True)   # clicking elsewhere commits the text being typed
        self.grab_focus()
        self._hover_clear()
        if self.stop_autoscroll():
            self._press = None
            return
        self._press = (x, y)
        if self.tool == "hand":
            self._mode = "pan"
            self._pan0 = (self._hadj.get_value(), self._vadj.get_value())
            self.set_cursor_from_name("grabbing")
            return
        if self.tool == "eraser":
            self._mode = "erase"
            self._erase = {}
            self._last_pt = (x, y)
            self._erase_probe(x, y)
            return
        self._mode = None
        self._draft = None
        hit = self._page_at(x, y)
        tool = self.tool
        if tool == "select" and self._asel:
            h = self._handle_at(x, y)
            if h:
                self._mode = "resize"
                self._rz = {"h": h, "page": self._asel["page"], "before": self._asel["spec"], "after": None}
                self._update_bars()
                return
        if tool in STAMP_TOOLS:
            if hit is None:
                self._press_pt = None
            else:
                i, pt = hit
                self._press_pt = (i, pt)
                self._mode = "stamp"
                wdg = self._widget_at(i, pt) if tool == "signature" else None
                self._stamp_field = (i, wdg["rect"]) if wdg is not None else None
            return
        if tool == "edit-text":
            if hit is None:
                self._press_pt = None
            else:
                self._press_pt = hit
                self._mode = "editline"
            return
        if tool == "crop":
            if hit is None:
                self._press_pt = None
            else:
                i, pt = hit
                self._press_pt = (i, pt)
                self._mode = "cropdrag"
                self._draft = {"kind": "rect", "page": i, "rect": (pt.x, pt.y, pt.x, pt.y),
                               "color": (0.21, 0.52, 0.89), "width": 1.5, "opacity": 1.0}
            return
        if tool == "select" or tool in MARKUP:
            if hit is None:
                self._press_pt = None
                self.clear_selection()
                self._clear_annot_sel()
                return
            i, pt = hit
            self._press_pt = (i, pt)
            if tool == "select":
                wdg = self._widget_at(i, pt)
                if wdg is not None:
                    self.clear_selection()
                    self._clear_annot_sel()
                    self._form = (i, wdg)
                    self._mode = "form"
                    return
                a = self._annot_at(i, pt)
                if a:
                    self.clear_selection()
                    self._select_annot(i, a)
                    if a["kind"] == "table" and self._asel.get("spec"):
                        self._last_cell = self._cell_at(self._asel["spec"], pt)
                    self._mode = "move" if a["kind"] in MOVABLE else "annot"
                    return
                l = self._link_at(i, pt)
                if l:
                    self._mode = "link"
                    self._link = l
                    return
            self._clear_annot_sel()
            self._mode = "sel"
            k = self._word_at(i, pt, nearest=True)
            self._anchor_word = (i, k) if k is not None else None
            self.clear_selection()
        elif hit is not None:
            i, pt = hit
            self._press_pt = (i, pt)
            self._mode = "draw"
            st = self._st(tool)
            common = {"color": self._color(), "width": st.get("width", 1.0), "opacity": st.get("opacity", 1.0)}
            if tool == "ink":
                self._draft = {"kind": "ink", "page": i, "pts": [(pt.x, pt.y)], **common}
            elif tool in ("rect", "ellipse", "text", "table"):
                self._draft = {"kind": tool, "page": i, "rect": (pt.x, pt.y, pt.x, pt.y), **common}
                if tool == "text":
                    self._draft["width"] = 1.0
            elif tool in ("line", "arrow"):
                self._draft = {"kind": tool, "page": i, "p0": (pt.x, pt.y), "p1": (pt.x, pt.y), **common}
        else:
            self._press_pt = None

    def _erase_probe(self, x, y):
        hit = self._page_at(x, y)
        if not hit:
            return
        i, pt = hit
        a = self._annot_at(i, pt)
        if a and a["uid"] not in self._erase:
            self._erase[a["uid"]] = (i, a["rect"])
            self.queue_draw()

    def _drag_update(self, g, dx, dy):
        if not self._press:
            return
        x, y = self._press[0] + dx, self._press[1] + dy
        mode = self._mode
        if mode == "annot" and math.hypot(dx, dy) > 4 and self._press_pt:
            i, pt = self._press_pt
            k = self._word_at(i, pt, nearest=True)
            self._anchor_word = (i, k) if k is not None else None
            self._clear_annot_sel()
            self._mode = mode = "sel"
        if mode == "link" and math.hypot(dx, dy) > 4 and self._press_pt:
            # dragging from a link selects text instead of following it
            i, pt = self._press_pt
            k = self._word_at(i, pt, nearest=True)
            self._anchor_word = (i, k) if k is not None else None
            self._mode = mode = "sel"
            self._hover_clear()
        if mode == "resize" and self._rz:
            hit = self._page_at(x, y, clamp=True)
            if hit and hit[0] == self._rz["page"]:
                self._rz["after"] = self._resized_spec(self._rz["before"], self._rz["h"], hit[1])
                self.queue_draw()
            return
        if mode == "pan":
            self._hadj.set_value(self._pan0[0] - dx)
            self._vadj.set_value(self._pan0[1] - dy)
            return
        if mode == "erase":
            lx, ly = self._last_pt
            steps = max(1, int(math.hypot(x - lx, y - ly) / 4))
            for k in range(1, steps + 1):
                self._erase_probe(lx + (x - lx) * k / steps, ly + (y - ly) * k / steps)
            self._last_pt = (x, y)
            return
        if mode == "sel" and self._anchor_word:
            i, k0 = self._anchor_word
            hit = self._page_at(x, y, clamp=True)
            if hit and hit[0] == i:
                k1 = self._word_at(i, hit[1], nearest=True)
            else:
                k1 = len(self.doc.words(i)) - 1 if (hit and hit[0] > i) else 0
            if k1 is not None:
                self._sel = (i, min(k0, k1), max(k0, k1))
                self._update_sel_groups()
                self.queue_draw()
        elif mode == "move" and self._press_pt:
            i, p0 = self._press_pt
            hit = self._page_at(x, y, clamp=True)
            if hit and hit[0] == i:
                self._move = (hit[1].x - p0.x, hit[1].y - p0.y)
                self.queue_draw()
        elif mode in ("draw", "cropdrag") and self._draft and self._press_pt:
            i, p0 = self._press_pt
            hit = self._page_at(x, y, clamp=True)
            if hit and hit[0] == i:
                p = hit[1]
                if self._draft["kind"] == "ink":
                    self._draft["pts"].append((p.x, p.y))
                elif self._draft["kind"] in ("line", "arrow"):
                    self._draft["p1"] = (p.x, p.y)
                else:
                    self._draft["rect"] = (min(p0.x, p.x), min(p0.y, p.y), max(p0.x, p.x), max(p0.y, p.y))
                self.queue_draw()

    def _drag_end(self, g, dx, dy):
        if not self._press:
            return
        x, y = self._press[0] + dx, self._press[1] + dy
        moved = math.hypot(dx, dy) > 3
        mode, tool, d = self._mode, self.tool, self._draft
        press_pt = self._press_pt
        self._mode = None
        self._draft = None
        self._press = None
        try:
            if mode == "resize":
                rz, self._rz = self._rz, None
                if rz and rz["after"] and moved and self._asel:
                    self.doc.execute(UpdateAnnot(rz["page"], self._asel["uid"], rz["before"], rz["after"]))
                    self._reselect(rz["page"], self._asel["uid"])
            elif mode == "form":
                form, self._form = self._form, None
                if not moved and form:
                    self._activate_widget(form[0], form[1], x, y)
            elif mode == "stamp":
                if not moved and press_pt:
                    self._place_stamp(tool, press_pt[0], press_pt[1])
                self._stamp_field = None
            elif mode == "cropdrag":
                if moved and d and (d["rect"][2] - d["rect"][0]) > 8 and (d["rect"][3] - d["rect"][1]) > 8:
                    self._ask_crop(d["page"], d["rect"])
            elif mode == "editline":
                if not moved and press_pt:
                    self._begin_edit_text(press_pt[0], press_pt[1], x, y)
            elif mode == "pan":
                self.set_cursor_from_name("grab")
            elif mode == "erase":
                cmds = []
                for uid, (pg, _r) in self._erase.items():
                    cmds += self._thread_deletes(pg, uid)
                self._erase = {}
                if cmds:
                    self.doc.execute(cmds[0] if len(cmds) == 1 else Batch(cmds))
            elif mode == "sel":
                if not moved:
                    self.clear_selection()
                elif self._sel and tool in MARKUP:
                    self.apply_markup(tool)
                self.emit("selection-changed")
            elif mode in ("move", "annot"):
                if moved and self._move and self._asel and mode == "move":
                    self._commit_move()
                elif not moved and self._asel and self._asel["kind"] == "note":
                    self.show_note(self._asel["page"], self._asel["uid"])
                self._move = None
            elif mode == "link" and not moved:
                self._follow_link(self._link)
            elif mode == "draw" and d and press_pt:
                if d["kind"] == "ink" and len(d["pts"]) > 1:
                    spec = {"type": "ink", "strokes": [d["pts"]], "color": d["color"], "width": d["width"],
                            "opacity": d["opacity"]}
                    self.doc.execute(AddAnnot(d["page"], spec))
                elif d["kind"] in ("line", "arrow") and moved:
                    spec = {"type": d["kind"], "p0": d["p0"], "p1": d["p1"], "color": d["color"],
                            "width": d["width"], "opacity": d["opacity"]}
                    self.doc.execute(AddAnnot(d["page"], spec))
                elif d["kind"] in ("rect", "ellipse") and moved:
                    spec = {"type": d["kind"], "rect": d["rect"], "color": d["color"], "width": d["width"],
                            "fill": None, "opacity": d["opacity"]}
                    self.doc.execute(AddAnnot(d["page"], spec))
                elif d["kind"] == "table":
                    self._add_table(d, press_pt, moved)
                elif d["kind"] == "text":
                    i, pt = press_pt
                    self._begin_textbox(i, pt, d["rect"] if moved else None, x, y)
            elif mode == "draw" and tool == "note" and press_pt:
                i, pt = press_pt
                self._begin_note(i, pt, x, y)
        finally:
            self.queue_draw()
            self._update_bars()

    # ------------------------------------------------------------------
    # text selection
    # ------------------------------------------------------------------
    def _update_sel_groups(self):
        self._sel_groups = []
        if not self._sel:
            return
        i, k0, k1 = self._sel
        words = self.doc.words(i)
        key = None
        cur = None
        for w in words[k0:k1 + 1]:
            kk = (w[5], w[6])
            if kk != key:
                cur = [w[0], w[1], w[2], w[3]]
                self._sel_groups.append(cur)
                key = kk
            else:
                cur[0] = min(cur[0], w[0]); cur[1] = min(cur[1], w[1])
                cur[2] = max(cur[2], w[2]); cur[3] = max(cur[3], w[3])
        self.queue_draw()
        self._notify_sel()

    def _notify_sel(self):
        now = self._sel is not None
        if now != self._sel_notified:
            self._sel_notified = now
            self.emit("selection-changed")
        self._update_bars()

    def clear_selection(self, emit=True):
        had = self._sel is not None
        self._sel = None
        self._sel_groups = []
        self._sel_notified = False
        if had and emit:
            self.emit("selection-changed")
        self._update_bars()
        self.queue_draw()

    @property
    def has_selection(self):
        return self._sel is not None

    def selection_text(self):
        if not self._sel:
            return ""
        i, k0, k1 = self._sel
        out = []
        prev = None
        for w in self.doc.words(i)[k0:k1 + 1]:
            kk = (w[5], w[6])
            if prev is not None:
                out.append(" " if kk == prev else "\n")
            out.append(w[4])
            prev = kk
        return "".join(out)

    def copy_selection(self):
        t = self.selection_text()
        if t:
            self.get_clipboard().set(t)
            self.emit("message", "Copied")

    def apply_markup(self, kind, color=None, opacity=None, width=None):
        if not self._sel or not self._sel_groups:
            return
        page = self._sel[0]
        st = self._st(kind)
        spec = {"type": kind, "quads": [tuple(g) for g in self._sel_groups],
                "color": tuple(color) if color else self._color(kind),
                "opacity": float(opacity if opacity is not None else st.get("opacity", 1.0))}
        if kind != "highlight":
            spec["width"] = float(width if width is not None else st.get("width", 1.0))
        self.clear_selection()
        self.doc.execute(AddAnnot(page, spec))

    def _add_table(self, d, press_pt, moved):
        rows, cols = self.table_size
        i, pt = press_pt
        b = self._page_bounds(i)
        if moved and (d["rect"][2] - d["rect"][0]) > 12 and (d["rect"][3] - d["rect"][1]) > 8:
            r = pymupdf.Rect(d["rect"])
        else:
            w = min(cols * 64.0, b.width - 20)
            h = min(rows * 24.0, b.height - 20)
            x0 = min(max(pt.x, b.x0 + 8), b.x1 - w - 8)
            y0 = min(max(pt.y, b.y0 + 8), b.y1 - h - 8)
            r = pymupdf.Rect(x0, y0, x0 + w, y0 + h)
        spec = {"type": "table", "rect": tuple(r), "rows": rows, "cols": cols, "color": d["color"],
                "width": d["width"], "opacity": d["opacity"],
                "fontsize": float(self._st("table").get("size", 11.0)), "cells": []}
        self.doc.execute(AddAnnot(i, spec))
        for a in self.doc.annots(i):
            if a["kind"] == "table":
                self._last_table = a["uid"]

    # ------------------------------------------------------------------
    # annotations
    # ------------------------------------------------------------------
    def _select_annot(self, i, a):
        self._asel = {"page": i, "uid": a["uid"], "kind": a["kind"], "rect": a["rect"],
                      "spec": self.doc.spec_of(i, a["uid"])}
        self._move = None
        self._rz = None
        self.emit("selection-changed")
        self.queue_draw()
        self._update_bars()

    def _clear_annot_sel(self):
        if self._asel:
            self._asel = None
            self._move = None
            self._rz = None
            self.emit("selection-changed")
            self.queue_draw()
            self._update_bars()

    @property
    def has_annot_selection(self):
        return self._asel is not None

    def _thread_deletes(self, i, uid):
        """Delete commands for an annotation and the replies hanging off it (replies first)."""
        cmds = []
        for a in self.doc.annots(i):
            if a.get("reply_to") == uid:
                sp = self.doc.spec_of(i, a["uid"])
                if sp:
                    cmds.append(DeleteAnnot(i, a["uid"], sp))
        spec = self.doc.spec_of(i, uid)
        if spec:
            cmds.append(DeleteAnnot(i, uid, spec))
        return cmds

    def delete_selected(self):
        if not self._asel:
            return False
        i, uid = self._asel["page"], self._asel["uid"]
        self._asel = None
        cmds = self._thread_deletes(i, uid)
        if cmds:
            self.doc.execute(cmds[0] if len(cmds) == 1 else Batch(cmds))
        return True

    # ---- resize handles --------------------------------------------------------------
    RESIZABLE = ("rect", "ellipse", "freetext", "table", "ink", "line", "arrow", "image")

    @staticmethod
    def _ink_bbox(spec):
        xs = [x for st in spec["strokes"] for x, _ in st]
        ys = [y for st in spec["strokes"] for _, y in st]
        return (min(xs), min(ys), max(xs), max(ys))

    def _handle_points(self):
        """[(name, widget x, widget y)] for the selected annotation."""
        a = self._asel
        if not a or a["kind"] not in self.RESIZABLE or not a.get("spec") or self._move:
            return []
        spec, i, out = a["spec"], a["page"], []

        def wpt(px, py):
            x, y, _, _ = self._to_widget_rect(i, (px, py, px, py))
            return x, y

        if spec["type"] in ("line", "arrow"):
            for name in ("p0", "p1"):
                out.append((name, *wpt(*spec[name])))
            return out
        x0, y0, x1, y1 = self._ink_bbox(spec) if spec["type"] == "ink" else spec["rect"]
        for fy in (0.0, 0.5, 1.0):
            for fx in (0.0, 0.5, 1.0):
                if (fx, fy) == (0.5, 0.5) or (spec["type"] == "ink" and 0.5 in (fx, fy)):
                    continue
                out.append((f"{fx},{fy}", *wpt(x0 + fx * (x1 - x0), y0 + fy * (y1 - y0))))
        return out

    def _handle_at(self, x, y):
        best, bd = None, 10.0
        for name, hx, hy in self._handle_points():
            d = max(abs(hx - x), abs(hy - y))
            if d < bd:
                best, bd = name, d
        return best

    def _resized_spec(self, before, name, pt):
        after = dict(before)
        if name in ("p0", "p1"):
            after[name] = (pt.x, pt.y)
            return after
        fx, fy = (float(v) for v in name.split(","))
        ink = before["type"] == "ink"
        ox0, oy0, ox1, oy1 = self._ink_bbox(before) if ink else before["rect"]
        nx0, nx1, ny0, ny1 = ox0, ox1, oy0, oy1
        if fx == 0:
            nx0 = pt.x
        elif fx == 1:
            nx1 = pt.x
        if fy == 0:
            ny0 = pt.y
        elif fy == 1:
            ny1 = pt.y
        x0, x1 = sorted((nx0, nx1))
        y0, y1 = sorted((ny0, ny1))
        x1 = max(x1, x0 + 6)
        y1 = max(y1, y0 + 6)
        if ink:
            sx = (x1 - x0) / max(ox1 - ox0, 0.01)
            sy = (y1 - y0) / max(oy1 - oy0, 0.01)
            after["strokes"] = [[(x0 + (px - ox0) * sx, y0 + (py - oy0) * sy) for px, py in st]
                                for st in before["strokes"]]
        else:
            after["rect"] = (x0, y0, x1, y1)
            if before["type"] == "table" and before.get("heights"):
                k = (y1 - y0) / max(oy1 - oy0, 0.01)
                after["heights"] = [h * k for h in table_heights(before)]
        return after

    # ---- table cells ---------------------------------------------------------------
    @staticmethod
    def _cell_at(spec, pt):
        x0, y0, x1, y1 = spec["rect"]
        rows, cols = spec["rows"], spec["cols"]
        tops = table_row_tops(spec)
        r = next((k for k in range(rows) if pt.y - y0 < tops[k + 1]), rows - 1)
        c = int((pt.x - x0) / max((x1 - x0) / cols, 0.01))
        return max(0, r), max(0, min(cols - 1, c))

    def edit_table_cell(self, i, uid, r, c):
        """Type into one cell; Tab / Shift+Tab move to the next / previous cell."""
        before = self.doc.spec_of(i, uid)
        if not before or before["type"] != "table":
            return
        rows, cols = before["rows"], before["cols"]
        cells = table_cells(before)
        self._last_cell = (r, c)
        x0, y0, x1, y1 = before["rect"]
        cw, tops = (x1 - x0) / cols, table_row_tops(before)
        wx, wy, ww, wh = self._to_widget_rect(i, (x0 + c * cw, y0 + tops[r], x0 + (c + 1) * cw, y0 + tops[r + 1]))

        def commit(text):
            if text == cells[r][c]:
                return
            cur = self.doc.spec_of(i, uid) or before
            grid = table_cells(cur)
            grid[r][c] = text
            after = table_autogrow(dict(cur, cells=grid, modified=pdf_date()))
            self.doc.execute(UpdateAnnot(i, uid, cur, after))
            self._reselect(i, uid)

        def nav(d):
            n = max(0, min(rows * cols - 1, r * cols + c + d))
            nr, nc = divmod(n, cols)
            if (nr, nc) != (r, c):
                GLib.idle_add(lambda: (self.edit_table_cell(i, uid, nr, nc), GLib.SOURCE_REMOVE)[1])

        self._open_editor(wx, wy + wh, cells[r][c], f"Row {r + 1}, column {c + 1}", commit,
                          allow_empty=True, on_nav=nav)

    def _table_menu(self, i, a, pt, x, y):
        """Right-click menu of a table: edit cell, text alignment, insert / delete rows and columns."""
        self._select_annot(i, a)
        spec = self._asel["spec"]
        uid = a["uid"]
        r, c = self._cell_at(spec, pt)
        self._last_cell = (r, c)
        cur = (table_aligns(spec)[r][c] or "l|m").split("|")
        vname = {"t": "top", "m": "middle", "b": "bottom"}[cur[1]]
        hname = {"l": "left", "c": "center", "r": "right", "j": "justify"}[cur[0]]
        grp = Gio.SimpleActionGroup()

        def current():
            return self.doc.spec_of(i, uid)

        def run(after):
            before = current()
            if before and after:
                after["modified"] = pdf_date()
                self.doc.execute(UpdateAnnot(i, uid, before, after))
                self._reselect(i, uid)

        def radio(name, initial, cb):
            act = Gio.SimpleAction.new_stateful(name, GLib.VariantType.new("s"), GLib.Variant.new_string(initial))

            def changed(action, value):
                action.set_state(value)
                cb(value.get_string())

            act.connect("change-state", changed)
            grp.add_action(act)

        def align(h=None, v=None):
            sp = current()
            if sp:
                run(dict(sp, aligns=table_set_align(sp, table_targets(sp, self._align_scope, r, c), h, v)))

        radio("valign", vname, lambda val: align(v=val[0]))
        radio("halign", hname, lambda val: align(h=val[0]))
        radio("scope", self._align_scope, lambda val: setattr(self, "_align_scope", val))

        def plain(name, fn, enabled=True):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", lambda *_: fn())
            act.set_enabled(enabled)
            grp.add_action(act)

        plain("edit", lambda: self.edit_table_cell(i, uid, r, c))

        def structure(what):
            sp = current()
            if sp:
                run(table_edit_structure(sp, what, r, c))

        for what in ("row_above", "row_below", "col_left", "col_right"):
            plain(f"ins_{what}", lambda w=what: structure(w))
        plain("del_row", lambda: structure("del_row"), spec["rows"] > 1)
        plain("del_col", lambda: structure("del_col"), spec["cols"] > 1)

        def del_table():
            self._asel = {"page": i, "uid": uid, "kind": "table", "rect": spec["rect"], "spec": spec}
            self.delete_selected()

        plain("del_table", del_table)

        def section(entries, action=None, label=None):
            m = Gio.Menu()
            for text, target in entries:
                item = Gio.MenuItem.new(text, None)
                if action:
                    item.set_action_and_target_value(action, GLib.Variant.new_string(target))
                else:
                    item.set_detailed_action(target)
                m.append_item(item)
            return m

        menu = Gio.Menu()
        menu.append_section(None, section([("Edit Cell Text…", "tbl.edit")]))
        al = Gio.Menu()
        al.append_section(None, section([("Top", "top"), ("Middle", "middle"), ("Bottom", "bottom")], "tbl.valign"))
        al.append_section(None, section([("Left", "left"), ("Center", "center"), ("Right", "right"),
                                         ("Justify", "justify")], "tbl.halign"))
        al.append_section("Apply to", section([("This cell", "cell"), ("This row", "row"), ("This column", "col"),
                                               ("Whole table", "table")], "tbl.scope"))
        mid = Gio.Menu()
        mid.append_submenu("Text Alignment", al)
        mid.append_submenu("Insert", section([("Row Above", "tbl.ins_row_above"), ("Row Below", "tbl.ins_row_below"),
                                              ("Column Left", "tbl.ins_col_left"), ("Column Right", "tbl.ins_col_right")]))
        mid.append_submenu("Delete", section([("Row", "tbl.del_row"), ("Column", "tbl.del_col")]))
        menu.append_section(None, mid)
        menu.append_section(None, section([("Delete Table", "tbl.del_table")]))

        self._tbl_group = grp
        self.insert_action_group("tbl", grp)
        pop = Gtk.PopoverMenu.new_from_model(menu)
        pop.set_parent(self)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        pop.set_pointing_to(rect)
        pop.set_has_arrow(False)
        pop.set_halign(Gtk.Align.START)
        pop.connect("closed", lambda p: GLib.idle_add(lambda: (p.unparent(), GLib.SOURCE_REMOVE)[1]))
        pop.popup()
        self._tbl_menu = pop

    def _commit_move(self):
        i, uid = self._asel["page"], self._asel["uid"]
        before = self.doc.spec_of(i, uid)
        if not before:
            return
        after = shifted_spec(before, self._move[0], self._move[1])
        self._move = None
        self.doc.execute(UpdateAnnot(i, uid, before, after))
        for a in self.doc.annots(i):
            if a["uid"] == uid:
                self._select_annot(i, a)

    def recolor_selected(self, rgb):
        if not self._asel:
            return
        i, uid = self._asel["page"], self._asel["uid"]
        before = self.doc.spec_of(i, uid)
        if not before:
            return
        after = dict(before)
        after["color"] = tuple(rgb)
        self.doc.execute(UpdateAnnot(i, uid, before, after))
        for a in self.doc.annots(i):
            if a["uid"] == uid:
                self._select_annot(i, a)

    def edit_selected(self, x=None, y=None):
        if not self._asel:
            return
        i, uid = self._asel["page"], self._asel["uid"]
        before = self.doc.spec_of(i, uid)
        if before and before["type"] == "table":
            r, c = self._last_cell if self._last_cell else (0, 0)
            self.edit_table_cell(i, uid, min(r, before["rows"] - 1), min(c, before["cols"] - 1))
            return
        if not before or before["type"] not in ("freetext", "note"):
            return
        if x is None:
            wx, wy, ww, wh = self._to_widget_rect(i, self._asel["rect"])
            x, y = wx, wy + wh

        def commit(text):
            after = dict(before)
            after["text"] = text
            after["modified"] = pdf_date()
            if before["type"] == "freetext":
                after["rect"] = self._fit_rect(text, before["fontsize"], before["rect"])
            self.doc.execute(UpdateAnnot(i, uid, before, after))
            for a in self.doc.annots(i):
                if a["uid"] == uid:
                    self._select_annot(i, a)

        self._open_editor(x, y, before.get("text", ""), "Edit text", commit)

    @staticmethod
    def _fit_rect(text, fontsize, rect):
        x0, y0, x1, y1 = rect
        width = max(x1 - x0, 40.0)
        cpl = max(4, int((width - 6) / (fontsize * 0.52)))
        lines = 0
        for para in text.split("\n"):
            lines += max(1, len(textwrap.wrap(para, cpl)) or 1)
        need = lines * fontsize * 1.3 + 8
        return (x0, y0, x0 + width, y0 + need)

    def _place_card(self, card, x, y):
        if self.overlay is None:
            return False
        self._close_editor(True)
        ok, pt = self.compute_point(self.overlay, Graphene.Point().init(x, y))
        ox, oy = (pt.x, pt.y) if ok else (x, y)
        ow, oh = self.overlay.get_width(), self.overlay.get_height()
        card.set_halign(Gtk.Align.START)
        card.set_valign(Gtk.Align.START)
        card.set_margin_start(int(max(8, min(ox, ow - 340))))
        card.set_margin_top(int(max(8, min(oy + 10, oh - 220))))
        self.overlay.add_overlay(card)
        self._editor = card
        card.focus()
        return True

    def _open_editor(self, x, y, text, title, commit, allow_empty=False, on_nav=None):
        self._place_card(InlineEditor(title, text, commit, self._editor_closed, allow_empty, on_nav), x, y)

    def show_note(self, i, uid):
        info = self.doc.note_info(i, uid)
        if not info:
            return
        spec_rect = self._asel["rect"] if self._asel else (0, 0, 0, 0)
        wx, wy, ww, wh = self._to_widget_rect(i, spec_rect)

        def reply(text):
            self.doc.execute(AddReply(i, uid, text))
            GLib.idle_add(lambda: (self.show_note(i, uid), GLib.SOURCE_REMOVE)[1])

        card = NoteViewer(info, lambda: self.edit_selected(wx, wy + wh), self.delete_selected,
                          self._editor_closed, reply)
        self._place_card(card, wx, wy + wh)

    def _editor_closed(self, ed):
        if self._editor is ed:
            self._editor = None
        if self.overlay is not None:
            self.overlay.remove_overlay(ed)
        self.grab_focus()

    def _close_editor(self, commit):
        if self._editor is not None:
            self._editor.finish(commit)

    def _begin_textbox(self, i, pt, rect, wx, wy):
        fs = float(self._st("text").get("size", 12.0))
        color = self._color("text")
        opacity = float(self._st("text").get("opacity", 1.0))

        def commit(text):
            if rect and (rect[2] - rect[0]) > 20:
                x0, y0, x1, _ = rect
                r = self._fit_rect(text, fs, (x0, y0, x1, y0))
            else:
                longest = max((len(l) for l in text.split("\n")), default=1)
                w = min(360.0, max(60.0, longest * fs * 0.55 + 12))
                r = self._fit_rect(text, fs, (pt.x, pt.y, pt.x + w, pt.y))
            spec = {"type": "freetext", "rect": r, "text": text, "fontsize": fs, "color": color, "fill": None,
                    "opacity": opacity}
            try:
                self.doc.execute(AddAnnot(i, spec))
            except Exception as e:
                self.emit("message", f"Couldn't add text: {e}")

        self._open_editor(wx, wy, "", "Add text", commit)

    def _begin_note(self, i, pt, wx, wy):
        color = self._color("note")

        def commit(text):
            spec = {"type": "note", "point": (pt.x, pt.y), "text": text, "color": color}
            self.doc.execute(AddAnnot(i, spec))

        self._open_editor(wx, wy, "", "Add note", commit)

    def _follow_link(self, l):
        kind = l.get("kind")
        if kind == pymupdf.LINK_GOTO:
            self.scroll_to_point(l.get("page", 0), l.get("to"))
        elif kind == pymupdf.LINK_URI and l.get("uri"):
            self._confirm_link(l["uri"])

    def _open_uri(self, uri):
        try:
            Gtk.UriLauncher.new(uri).launch(self.get_root(), None, None, None)
        except Exception as e:
            self.emit("message", str(e))

    def _copy_text(self, text, note="Copied"):
        self.get_clipboard().set(text)
        self.emit("message", note)

    def _confirm_link(self, uri):
        """Never jump to an external address silently."""
        dlg = Adw.AlertDialog.new(
            "Open this link?",
            f"You are leaving Folio. This address will open in your web browser (or another app):\n\n{uri}")
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("copy", "Copy Link")
        dlg.add_response("open", "Open Link")
        dlg.set_response_appearance("open", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("open")
        dlg.set_close_response("cancel")

        def resp(d, r):
            if r == "open":
                self._open_uri(uri)
            elif r == "copy":
                self._copy_text(uri, "Link copied")

        dlg.connect("response", resp)
        self._link_dialog = dlg
        dlg.present(self.get_root())

    # ------------------------------------------------------------------
    # search
    # ------------------------------------------------------------------
    def set_search_hits(self, hits):
        self._hits = hits or {}
        self._hit_flat = [(p, k) for p in sorted(self._hits) for k in range(len(self._hits[p]))]
        self._hit_cur = -1
        self.queue_draw()

    @property
    def hit_count(self):
        return len(self._hit_flat)

    @property
    def hit_index(self):
        return self._hit_cur

    def goto_hit(self, step=1, first=False):
        n = len(self._hit_flat)
        if not n:
            return
        if first:
            # first hit at/after the current page
            self._hit_cur = next((k for k, (p, _) in enumerate(self._hit_flat) if p >= self._cur_page), 0)
        else:
            self._hit_cur = (self._hit_cur + step) % n
        p, k = self._hit_flat[self._hit_cur]
        if self.single_mode and not (self._vis[0] <= p <= self._vis[1]):
            self._show_page(p)
        r = self._hits[p][k]
        x, y, w, h = self._to_widget_rect(p, r)
        top = self._tops[p] + (y + self._vadj.get_value() - self._tops[p])
        vy = self._vadj.get_value()
        if not (vy + 40 < top < vy + self._H - 80):
            self._vadj.set_value(top - self._H * 0.3)
        self.queue_draw()

    def clear_search(self):
        self.set_search_hits({})

    def set_invert(self, v):
        self.invert = bool(v)
        self.queue_draw()
