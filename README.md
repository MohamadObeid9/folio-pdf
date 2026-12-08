# Folio

A small, smooth PDF viewer/editor (GTK4 + libadwaita, rendering by MuPDF). Runs on Fedora and Windows.

## Install (Fedora)

```bash
sudo dnf install python3-gobject python3-cairo gtk4 libadwaita python3-pymupdf
./install.sh
folio report.pdf            # one file
folio a.pdf b.pdf           # side by side
```

Try it without installing: `python3 run.py file.pdf`

## Install (Windows)

Folio uses the MSYS2 UCRT64 GTK stack (same approach as upstream PyGObject).

1. Copy the whole `folio-pdf` folder to the Desktop (or Documents). Do **not** run the
   installer from inside a WhatsApp / browser temp folder.
2. Double-click `install.cmd`, or in PowerShell in that folder run:

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

The script will:

- install [MSYS2](https://www.msys2.org/) if needed (via `winget`, or a direct download)
- install GTK4, libadwaita, PyGObject, pycairo, and PyMuPDF in the UCRT64 environment
- copy Folio into `%LOCALAPPDATA%\Folio`
- add `folio` to your user PATH, a Start Menu shortcut, and a per-user “Open with” PDF entry

Then open **Folio** from the Start Menu, or in a new terminal:

```bat
folio report.pdf
```

Uninstall (leaves MSYS2 installed for other apps):

```powershell
powershell -ExecutionPolicy Bypass -File .\uninstall.ps1
```

## What it does
- Opens maximized at 125% zoom; five looks to choose from in the main menu → Theme
  (Folio Default, Aurora, Citrus, Ocean, Mint) — your choice is remembered
- Floating tool bar on the left of each page view (Select, Hand, and grouped tools whose menu opens on click:
  comment, markup incl. squiggly underline, draw/line/arrow/shapes/eraser). Hide or show it with the pencil
  button in the header (Ctrl+E); selecting text also pops up a quick highlight/underline/copy bar
- Sidebar with **Pages** and **Outline** (bookmarks) tabs — bookmarks can be added for the current
  page, renamed, deleted or pointed at the page you are on (right-click an entry, or use the buttons
  under the outline; all undoable)
- Middle-click auto-scroll (click again or Esc to stop; or hold and drag), hover a link to preview its target
- Eraser tool: drag across annotations to remove them (one undo step)
- Tabs, two panes (split view, Ctrl+\), drag tabs between panes, optional linked scrolling
- Thumbnails sidebar: drag to reorder, rotate, delete, insert blank/from PDF, extract
- Text select/copy, search (Ctrl+F), links, fit width/page, pinch + Ctrl+scroll zoom, invert colors
- Annotations: highlight, underline, strikethrough, text box, note, draw, rectangle, ellipse;
  click to select, drag to move, double-click to edit text, Delete to remove, change color
- Unlimited undo/redo (Ctrl+Z / Ctrl+Shift+Z); saves atomically (Ctrl+S / Ctrl+Shift+S)

## Editing page text
The **Edit page text** tool (in the note/text tool group, or right-click a line → *Edit text here…*)
rewrites one printed line at a time: the old line is removed and your text is drawn in the closest
standard font at the same size and colour. Undo restores the original page exactly. Lines with
heavily mixed formatting come back in one style, and rotated text can't be edited yet.

## Known limits (v0.1)
- Only the first selected page range of one page can be text-selected at a time
- Zoom is capped at 400%; no *digital* (certificate) signatures yet — drawn / scanned visual signatures are supported

## New in this version
- **Page layouts** (zoom menu → Page Layout): Single Page, Continuous, Two Pages, Two Pages Continuous, optional cover page.
  In single-page layouts the wheel/arrow keys turn pages at the edges.
- **Recent files** start page with first-page previews.
- **Save**: the Save button has an arrow → *Save (overwrite original)*, *Save a Copy…*, *Save As…*.
  Right-click a tab: Show in Folder, Copy File Path, Close File, Close and Save Original, Close and Save a Copy.
- **Links** ask before leaving Folio; right-click a link → Open Link… / Copy Link Address.
- **Tools**: 20 colors + custom color, opacity and line-width sliders for every tool, standalone Eraser,
  Table tool (pick rows × columns on a grid or enter exact numbers), squiggly/underline/strike with width.
- **Selection bar** appears right above selected text (copy, comment, highlight/underline/strike/squiggly,
  each with its own color/opacity/width).
- **Editing annotations**: click one to get a bar with color/opacity/width/size, edit text and delete; drag the
  handles to resize rectangles, ovals, text boxes, tables, drawings and line/arrow ends.

## Polish
Folio remembers the window size and, for every file, the page and zoom you were last at — reopen a
document and you land where you left off. The main menu has a **Keyboard Shortcuts** list (Ctrl+?),
**Find and Replace in Text Boxes…** (Ctrl+H), and **Start Page** (Ctrl+Shift+H / home button in the
header) so you can browse recent files without closing the PDFs you already have open — use
*Back to open documents* on the start page to return.

## Page tools & printing
Main menu: **Print…** (Ctrl+P), **Merge PDFs…** (pick two or more files, they open as one unsaved
document), **Export Pages as Images…** (PNGs at your chosen DPI, annotations included, for the pages
selected in the sidebar) and **Split into Single Pages…** (one PDF per page into a folder).
The **Crop** tool in the floating bar lets you drag the area to keep and apply it to one page or all
pages (same relative area); cropping only hides the rest — Undo or *Reset Crop* in the Pages menu
brings it back.

## Forms & signatures
If a PDF has real form fields they are outlined in the Select tool — click a field to fill it in
(text boxes, checkboxes, radio buttons and dropdowns; every change is one undo step and is written
into the PDF when you save). For *flat* forms with no fields (printed forms, exam cover sheets) the
stamp tools drop a ✓, a ×, a dot, a signing line or today's date wherever you click. The Signature
tool asks you to draw your signature once (or load a scan of it), remembers it, and then drops it onto
any page — or straight into a signature field — where you can drag it around and resize it.

## Tables
Type into cells (double-click a cell, Tab / Shift+Tab to move between cells; text wraps and the row grows to fit).
Right-click a table: Edit Cell Text, Text Alignment (Top / Middle / Bottom, Left / Center / Right / Justify, applied to
this cell, row, column or whole table), Insert (row above/below, column left/right), Delete (row, column, table).

## New blank PDF
Main menu → *New Blank PDF…* (Ctrl+N) or the button on the start page: pick a page size (A4, A5, A3, Letter, Legal,
Tabloid or a custom size in mm), portrait/landscape and the number of pages. The new document is "Untitled" and unsaved
until you give it a name with Save As (Ctrl+Shift+S); closing it asks whether to save. Add text boxes, tables, drawings,
pages from other PDFs, etc. as usual.
