import os, sys, time, traceback
os.environ.setdefault("XDG_CONFIG_HOME", "/tmp/folio-forms-test-config")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gi
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, GLib
import pymupdf
from folio.app import FolioApp
from folio.document import Document
from folio import signature

OUT = "/tmp/shots"; os.makedirs(OUT, exist_ok=True)
FORM = "/tmp/folio_form.pdf"


def make_form(path):
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((50, 40), "Name:", fontsize=12)
    page.insert_text((50, 105), "Agree:", fontsize=12)
    page.insert_text((50, 165), "Country:", fontsize=12)
    page.insert_text((50, 235), "Choice:", fontsize=12)

    def add(kind, rect, name, **kw):
        w = pymupdf.Widget()
        w.rect = pymupdf.Rect(*rect); w.field_name = name; w.field_type = kind
        for k, v in kw.items():
            setattr(w, k, v)
        page.add_widget(w)

    add(pymupdf.PDF_WIDGET_TYPE_TEXT, (110, 28, 320, 52), "fullname")
    add(pymupdf.PDF_WIDGET_TYPE_CHECKBOX, (110, 92, 130, 112), "agree")
    add(pymupdf.PDF_WIDGET_TYPE_COMBOBOX, (110, 152, 320, 176), "country",
        choice_values=["Egypt", "France", "Germany"])
    doc.save(path)
    doc.close()

    # PyMuPDF cannot create radio groups, so bolt one on at the PDF level.
    doc = pymupdf.open(path)
    page = doc.load_page(0)

    def appearance(filled):
        xref = doc.get_new_xref()
        doc.update_object(xref, "<< /Type /XObject /Subtype /Form /BBox [0 0 20 20] /Resources << >> >>")
        doc.update_stream(xref, b"0 0 0 rg 5 5 10 10 re f" if filled else b"0.8 g 2 2 16 16 re f")
        return xref

    parent = doc.get_new_xref()
    kids = []
    for idx, y in enumerate((222, 252)):
        kid = doc.get_new_xref(); kids.append(kid)
        doc.update_object(kid, f"<< /Type /Annot /Subtype /Widget /Parent {parent} 0 R "
                               f"/Rect [110 {842 - y - 20} 130 {842 - y}] /F 4 /AS /Off "
                               f"/AP << /N << /Opt{idx} {appearance(True)} 0 R /Off {appearance(False)} 0 R >> >> >>")
    doc.update_object(parent, f"<< /FT /Btn /T (choice) /Ff 32768 "
                              f"/Kids [{' '.join(f'{k} 0 R' for k in kids)}] /V /Off >>")
    catalog = doc.pdf_catalog()
    acro = doc.xref_get_key(catalog, "AcroForm")
    fields = " ".join(f"{x.split()[0]} 0 R" for x in [str(w.xref) for w in page.widgets()])
    doc.xref_set_key(catalog, "AcroForm",
                     f"<< /Fields [{fields} {parent} 0 R] /DA (0 g /Helv 0 Tf) >>")
    annots = doc.xref_get_key(page.xref, "Annots")
    kids_s = " ".join(f"{k} 0 R" for k in kids)
    base = annots[1].strip()
    doc.xref_set_key(page.xref, "Annots", (base[:-1] + f" {kids_s}]") if base.startswith("[") else f"[{kids_s}]")
    doc.saveIncr()
    doc.close()


app = FolioApp(); results = []
def check(n, c, extra=""):
    results.append((n, bool(c))); print(("PASS " if c else "FAIL ") + n, extra)
def pump(ms=150):
    end = time.time() + ms / 1000; ctx = GLib.MainContext.default()
    while time.time() < end:
        for _ in range(50):
            if not ctx.iteration(False): break
        time.sleep(.002)
def shot(name):
    win = app.win; p = Gtk.WidgetPaintable.new(win); snap = Gtk.Snapshot(); p.snapshot(snap, win.get_width(), win.get_height())
    node = snap.to_node()
    if node is None: return
    win.get_native().get_renderer().render_texture(node, None).save_to_png(f"{OUT}/{name}.png")

def run():
    try:
        win = app.win
        dp = win.pane1.current(); v = dp.view; doc = dp.doc
        check("document has forms", doc.has_forms)
        widgets = doc.widgets(0)
        by_name = {w["name"]: w for w in widgets}
        check("all fields found", set(by_name) == {"fullname", "agree", "country", "choice"}, str(by_name.keys()))
        radios = [w for w in widgets if w["type"] == "RadioButton"]
        check("two radio buttons", len(radios) == 2)
        shot("60_form_empty")

        # a real mouse click on the checkbox (through the drag handlers)
        wx, wy, ww, wh = v._to_widget_rect(0, by_name["agree"]["rect"])
        cx, cy = wx + ww / 2, wy + wh / 2
        v._drag_begin(None, cx, cy); v._drag_end(None, 0, 0); pump()
        check("click toggles checkbox", {w["name"]: w for w in doc.widgets(0)}["agree"]["value"] is True)
        v._drag_begin(None, cx, cy); v._drag_end(None, 0, 0); pump()
        check("second click untoggles", {w["name"]: w for w in doc.widgets(0)}["agree"]["value"] is False)
        doc.undo(); doc.undo()

        # text field through its editor card
        v._activate_widget(0, by_name["fullname"], 0, 0); pump()
        check("text editor opened", v._editor is not None)
        v._editor.tv.get_buffer().set_text("Ada Lovelace")
        v._editor.finish(True); pump()
        check("text filled", doc.widgets(0)[by_name["fullname"]["id"]]["value"] == "Ada Lovelace")

        # checkbox toggles on click
        v._activate_widget(0, by_name["agree"], 0, 0); pump()
        check("checkbox ticked", {w["name"]: w for w in doc.widgets(0)}["agree"]["value"] is True)
        doc.undo()
        check("checkbox undo", {w["name"]: w for w in doc.widgets(0)}["agree"]["value"] is False)
        doc.redo()

        # combo: pick from the popover
        v._activate_widget(0, by_name["country"], 100, 100); pump()
        pop = getattr(v, "_field_pop", None)
        check("combo popover opened", pop is not None)
        btn = None
        child = pop.get_child().get_first_child() if pop else None
        while child:
            if isinstance(child, Gtk.Button) and "France" in (child.get_label() or ""):
                btn = child; break
            child = child.get_next_sibling()
        check("France offered", btn is not None)
        btn.emit("clicked"); pump()
        check("combo filled", {w["name"]: w for w in doc.widgets(0)}["country"]["value"] == "France")

        # radio: choose the second button, then undo back to none
        v._activate_widget(0, radios[1], 0, 0); pump()
        check("radio selected", doc.radio_selected(0, "choice") == radios[1]["id"])
        doc.undo()
        check("radio undo clears", doc.radio_selected(0, "choice") is None)
        doc.redo()
        shot("61_form_filled")

        # flat-form stamps
        n0 = len(doc.annots(0))
        for tool, kind in (("stamp-check", "ink"), ("stamp-cross", "ink"),
                           ("stamp-dot", "ink"), ("stamp-line", "line"), ("stamp-date", "freetext")):
            v._place_stamp(tool, 0, pymupdf.Point(420, 300))
            check(f"{tool} places a {kind}", doc.annots(0)[-1]["kind"] == kind)
        check("five stamps added", len(doc.annots(0)) == n0 + 5)

        # with no signature saved yet, asking for one opens the pad dialog
        signature.forget_signature()
        win._ensure_signature(); pump()
        check("signature dialog opens when none is saved", getattr(win, "_sig_dlg", None) is not None)
        if getattr(win, "_sig_dlg", None) is not None:
            win._sig_dlg.close(); pump()

        # signature: save one, place it, it must survive as a movable image
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 120, 40), 1)
        pix.set_pixel(10, 20, (0, 0, 180, 255)); pix.set_pixel(60, 10, (0, 0, 180, 255))
        signature.save_signature(pix.tobytes("png"))
        v._place_stamp("signature", 0, pymupdf.Point(300, 500)); pump()
        imgs = [a for a in doc.annots(0) if a["kind"] == "image"]
        check("signature placed as image", len(imgs) == 1)
        spec = doc.spec_of(0, imgs[0]["uid"]) if imgs else None
        check("signature image bytes recoverable", bool(spec and spec.get("image")))
        shot("62_stamps_signature")

        # everything must survive save + reopen
        doc.save_copy("/tmp/folio_form_out.pdf")
        d2 = Document.open_path("/tmp/folio_form_out.pdf")
        vals = {w["name"]: w["value"] for w in d2.widgets(0) if w["type"] != "RadioButton"}
        check("values survive reopen", vals.get("fullname") == "Ada Lovelace" and vals.get("country") == "France",
              str(vals))
        check("radio survives reopen", d2.radio_selected(0, "choice") is not None)
        check("annotations survive reopen", len(d2.annots(0)) == len(doc.annots(0)))
    except Exception:
        traceback.print_exc(); check("exception", False)
    finally:
        bad = [n for n, ok in results if not ok]
        print("\nSUMMARY:", len(results) - len(bad), "passed,", len(bad), "failed", bad)
        app.quit()

make_form(FORM)
GLib.timeout_add(2500, lambda: (run(), False)[1])
app.run(["folio", FORM])
