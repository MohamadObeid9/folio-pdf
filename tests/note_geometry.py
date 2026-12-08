"""Regression: editing a note's text must not move/resize it (notes from other apps use NoZoom flags)."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pymupdf
from folio.document import Document, UpdateAnnot, _note_appearance
src = pymupdf.open(); p = src.new_page(width=400, height=300)
a = p.add_text_annot((60, 60), "original comment", icon="Comment"); _note_appearance(src, a, (1, .85, 0))
src.xref_set_key(a.xref, "Rect", "[60 60 84 84]"); src.xref_set_key(a.xref, "F", "28"); src.save("/tmp/foreign_note.pdf")
d = Document.open_path("/tmp/foreign_note.pdf")
def raw():
    a = d.doc[0].first_annot
    return d.doc.xref_get_key(a.xref, "Rect")[1], d.doc.xref_get_key(a.xref, "F")[1], a.info["content"]
r0 = raw(); n = d.annots(0)[0]; s = d.spec_of(0, n["uid"])
d.execute(UpdateAnnot(0, n["uid"], s, dict(s, text="edited")))
r1 = raw()
assert r1[:2] == r0[:2], f"geometry changed: {r0} -> {r1}"
assert r1[2] == "edited"
print("PASS note text edit leaves geometry untouched")
