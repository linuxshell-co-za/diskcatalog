#!/usr/bin/env bash
# Per-user install: creates a virtualenv, a `diskcatalog` command and a menu entry.
set -euo pipefail
SRC="$(cd "$(dirname "$0")" && pwd)"
DEST="${XDG_DATA_HOME:-$HOME/.local/share}/diskcatalog-app"
mkdir -p "$DEST" "$HOME/.local/bin" "${XDG_DATA_HOME:-$HOME/.local/share}/applications"
rm -rf "$DEST/diskcatalog"
cp -r "$SRC/diskcatalog" "$DEST/"
[ -d "$DEST/venv" ] || python3 -m venv "$DEST/venv"
"$DEST/venv/bin/pip" install -q -r "$SRC/requirements.txt"
cat > "$HOME/.local/bin/diskcatalog" <<EOS
#!/usr/bin/env bash
cd "$DEST" && exec "$DEST/venv/bin/python" -m diskcatalog "\$@"
EOS
chmod +x "$HOME/.local/bin/diskcatalog"
sed "s|^Exec=.*|Exec=$HOME/.local/bin/diskcatalog|" "$SRC/diskcatalog.desktop" \
  > "${XDG_DATA_HOME:-$HOME/.local/share}/applications/diskcatalog.desktop"
echo "Installed. Start it from your application menu or run: diskcatalog"
