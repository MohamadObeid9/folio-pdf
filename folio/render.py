"""Background page renderer + texture cache.

All MuPDF work happens on ONE worker thread (MuPDF isn't thread safe and one
thread is plenty).  Textures are created on the GTK main thread.
"""
from __future__ import annotations

import itertools
import queue
import threading
from collections import OrderedDict

import pymupdf
from gi.repository import Gdk, GLib

MAX_PIXELS = 36_000_000
CACHE_LIMIT = 320 * 1024 * 1024


class _Request:
    __slots__ = ("owner", "doc", "index", "token", "invert", "scale", "key")

    def __init__(self, owner, doc, index, token, invert, scale, key):
        self.owner, self.doc, self.index = owner, doc, index
        self.token, self.invert, self.scale, self.key = token, invert, scale, key


class Renderer:
    def __init__(self):
        self._cache: OrderedDict = OrderedDict()
        self._bytes = 0
        self._queue = queue.PriorityQueue()
        self._pending = {}
        self._seq = itertools.count()
        self._thread = threading.Thread(target=self._run, name="folio-render", daemon=True)
        self._thread.start()

    # ---- cache ------------------------------------------------------------
    @staticmethod
    def make_key(doc, token, invert, scale):
        return (doc.uid, token, bool(invert), int(round(scale * 100)))

    def best(self, doc, token, invert, scale):
        """-> (texture or None, exact: bool).  Falls back to the closest cached size."""
        want = self.make_key(doc, token, invert, scale)
        tex = self._cache.get(want)
        if tex is not None:
            self._cache.move_to_end(want)
            return tex[0], True
        best_key, best_d = None, None
        for k in self._cache:
            if k[0] == want[0] and k[1] == want[1] and k[2] == want[2]:
                d = abs(k[3] - want[3])
                if best_d is None or d < best_d:
                    best_key, best_d = k, d
        if best_key is not None:
            self._cache.move_to_end(best_key)
            return self._cache[best_key][0], False
        return None, False

    def _store(self, key, tex, nbytes):
        old = self._cache.pop(key, None)
        if old:
            self._bytes -= old[1]
        self._cache[key] = (tex, nbytes)
        self._bytes += nbytes
        while self._bytes > CACHE_LIMIT and len(self._cache) > 8:
            _, (_, nb) = self._cache.popitem(last=False)
            self._bytes -= nb

    # ---- requests -----------------------------------------------------------
    def request(self, owner, doc, index, token, invert, scale, priority=1):
        key = self.make_key(doc, token, invert, scale)
        if key in self._cache:
            return key
        prev = self._pending.get(key)
        if prev is not None and prev <= priority:
            return key
        self._pending[key] = priority
        req = _Request(owner, doc, index, token, invert, scale, key)
        self._queue.put((priority, next(self._seq), req))
        return key

    def _run(self):
        while True:
            _, _, req = self._queue.get()
            key = req.key
            try:
                if self._pending.get(key) is None or not req.owner.is_wanted(key):
                    self._pending.pop(key, None)
                    continue
                doc = req.doc
                with doc.lock:
                    if req.index >= len(doc.tokens) or doc.tokens[req.index] != req.token:
                        self._pending.pop(key, None)
                        continue
                    page = doc.doc.load_page(req.index)
                    scale = req.scale
                    r = page.rect
                    px = r.width * scale * r.height * scale
                    if px > MAX_PIXELS:
                        scale *= (MAX_PIXELS / px) ** 0.5
                    pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False, annots=True)
                    if req.invert:
                        pix.invert_irect(pix.irect)
                    data = bytes(pix.samples)
                    w, h, stride = pix.width, pix.height, pix.stride
                GLib.idle_add(self._deliver, req, data, w, h, stride)
            except Exception as e:  # keep the worker alive no matter what
                print("render error:", e)
                self._pending.pop(key, None)

    def _deliver(self, req, data, w, h, stride):
        self._pending.pop(req.key, None)
        tex = Gdk.MemoryTexture.new(w, h, Gdk.MemoryFormat.R8G8B8, GLib.Bytes.new(data), stride)
        self._store(req.key, tex, len(data))
        try:
            req.owner.on_rendered(req.key)
        except Exception as e:
            print("on_rendered error:", e)
        return False


_renderer = None


def get_renderer() -> Renderer:
    global _renderer
    if _renderer is None:
        _renderer = Renderer()
    return _renderer
