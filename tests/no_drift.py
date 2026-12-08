"""Regression: editing a table / rectangle / oval many times must not make it creep outward."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from folio.document import Document, AddAnnot, UpdateAnnot, table_autogrow, table_heights
d = Document.open_path("/tmp/demo_report.pdf")
for sp in ({"type": "table", "rect": (60, 430, 330, 520), "rows": 3, "cols": 3, "color": (.3, .5, .7), "width": 1.4, "cells": []},
           {"type": "rect", "rect": (350, 430, 450, 500), "color": (1, 0, 0), "width": 3, "fill": None},
           {"type": "ellipse", "rect": (350, 520, 450, 580), "color": (1, 0, 0), "width": 3, "fill": None}):
    d.execute(AddAnnot(0, sp))
want = {e["kind"]: d.spec_of(0, e["uid"])["rect"] for e in d.annots(0)}
for k in range(6):
    for e in d.annots(0):
        s = d.spec_of(0, e["uid"]); d.execute(UpdateAnnot(0, e["uid"], s, dict(s, modified=str(k))))
got = {e["kind"]: d.spec_of(0, e["uid"])["rect"] for e in d.annots(0)}
assert all(all(abs(a - b) < 0.01 for a, b in zip(want[k], got[k])) for k in want), (want, got)
# only the row that needs room grows
t = {"type": "table", "rect": (60, 430, 330, 520), "rows": 3, "cols": 3, "fontsize": 11, "cells": [["a", "b", "c"], ["x" * 90, "y", "z"], ["", "", ""]]}
h = table_heights(table_autogrow(t)); assert h[1] > h[0] + 20 and abs(h[0] - h[2]) < .01, h
print("PASS no drift after repeated edits; only the long row grows")
