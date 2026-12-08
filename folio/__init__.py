"""Folio — a small, smooth PDF viewer/editor for GNOME."""
__version__ = "0.1.0"
APP_ID = "io.github.folio.Folio"

import sys as _sys
try:  # older PyMuPDF releases only ship the "fitz" name
    import pymupdf as _pm  # noqa: F401
except ImportError:  # pragma: no cover
    import fitz as _pm
    _sys.modules["pymupdf"] = _pm
