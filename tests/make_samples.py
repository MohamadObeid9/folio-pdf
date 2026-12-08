import pymupdf, sys
LOREM = ("Folio is a small PDF viewer and editor. It renders pages on a background thread, "
         "keeps scrolling smooth, and lets you annotate, rotate, delete and reorder pages. ") * 6
def make(path, n, title, size=(595, 842)):
    d = pymupdf.open()
    for i in range(n):
        p = d.new_page(width=size[0], height=size[1])
        p.insert_text((50, 70), f"{title} — page {i+1}", fontsize=26, color=(0.1, 0.2, 0.5))
        p.insert_textbox(pymupdf.Rect(50, 100, size[0]-50, size[1]-60), LOREM, fontsize=12)
        p.draw_rect(pymupdf.Rect(50, size[1]-50, 150, size[1]-30), color=(0.8, 0.2, 0.2), fill=(1, .9, .9))
    toc = [[1, f"{title} start", 1]]
    for k in range(2, n + 1, 3):
        toc.append([1, f"Chapter {k}", k])
        toc.append([2, f"Section {k}.1", min(n, k + 1), {"kind": 1, "page": min(n, k + 1) - 1, "to": pymupdf.Point(0, 300)}])
    d.set_toc(toc)
    if n > 6:
        d[0].insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(50, 100, 300, 160), "page": 5, "to": pymupdf.Point(50, 100)})
        d[0].insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(50, 170, 300, 200), "uri": "https://example.org/docs"})
    d.save(path)
if __name__ == "__main__":
    make("/tmp/sampleA.pdf", 12, "Report A")
    make("/tmp/sampleB.pdf", 7, "Report B (draft)")
    make("/tmp/landscape.pdf", 3, "Landscape", (842, 595))
