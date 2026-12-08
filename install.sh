#!/usr/bin/env bash
# Installs Folio for the current user on Fedora (and other Linux desktops with
# GTK4 + libadwaita + PyGObject + PyMuPDF). No root needed except for the dnf line.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
DEST="$HOME/.local/share/folio"

echo "==> Checking dependencies"
PY=""
for candidate in /usr/bin/python3 python3; do
  if command -v "$candidate" >/dev/null 2>&1 || [ -x "$candidate" ]; then
    if "$candidate" - <<'PY' >/dev/null 2>&1; then
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw  # noqa: F401
import cairo  # noqa: F401
try:
    import pymupdf  # noqa: F401
except ImportError:
    import fitz  # noqa: F401
PY
      PY="$(command -v "$candidate" 2>/dev/null || true)"
      [ -z "$PY" ] && PY="$candidate"
      break
    fi
  fi
done
if [ -z "$PY" ]; then
  cat <<'MSG'
Missing dependencies.

  Fedora:
    sudo dnf install python3-gobject python3-cairo gtk4 libadwaita python3-pymupdf

  Debian/Ubuntu (approximate):
    sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1
    pip3 install --user pymupdf
MSG
  exit 1
fi
echo "    using $PY"

echo "==> Installing to $DEST"
rm -rf "$DEST"; mkdir -p "$DEST"
cp -r "$HERE/folio" "$HERE/data" "$DEST/"
mkdir -p "$HOME/.local/bin" "$HOME/.local/share/applications" "$HOME/.local/share/icons"
cp -r "$HERE/data/icons/hicolor" "$HOME/.local/share/icons/"
# GNOME hides launchers whose Exec isn't found on the *session* PATH (which often
# lacks ~/.local/bin), so write absolute paths into the .desktop file.
sed -e "s|^Exec=.*|Exec=$HOME/.local/bin/folio %F|" \
    -e "s|^Icon=.*|Icon=$HOME/.local/share/icons/hicolor/scalable/apps/io.github.folio.Folio.svg|" \
    -e "s|^TryExec=.*||" \
    "$HERE/data/io.github.folio.Folio.desktop" > "$HOME/.local/share/applications/io.github.folio.Folio.desktop"
cat > "$HOME/.local/bin/folio" <<LAUNCH
#!/usr/bin/env bash
exec $PY -c "import sys; sys.path.insert(0, '$DEST'); from folio.app import main; sys.exit(main())" "\$@"
LAUNCH
chmod +x "$HOME/.local/bin/folio"
gtk-update-icon-cache -q "$HOME/.local/share/icons/hicolor" 2>/dev/null || true
update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true
gtk-update-icon-cache -q -f "$HOME/.local/share/icons/hicolor" 2>/dev/null || true
echo "Done. Run 'folio file.pdf', or 'folio a.pdf b.pdf' for side by side."
echo "To make it your default PDF app:  xdg-mime default io.github.folio.Folio.desktop application/pdf"
