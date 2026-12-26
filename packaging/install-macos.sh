#!/usr/bin/env bash
# Instala o Geppetto no macOS a partir do código-fonte. Rode da raiz do repositório:
#     ./packaging/install-macos.sh
set -euo pipefail

[ "$(uname)" = "Darwin" ] || { echo "ERRO: este script é só para macOS (uname = $(uname))." >&2; exit 1; }
cd "$(dirname "$0")/.."

# Python >= 3.12 (prefere 3.14, a versão do .python-version)
PY=""
for candidate in python3.14 python3; do
  if command -v "$candidate" >/dev/null 2>&1; then PY="$candidate"; break; fi
done
[ -n "$PY" ] || { echo "ERRO: Python não encontrado. Instale com: brew install python@3.14" >&2; exit 1; }
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 12))' \
  || { echo "ERRO: $PY é $("$PY" -V); é preciso Python 3.12 ou mais novo." >&2; exit 1; }
WANTED="$(tr -d '[:space:]' < .python-version 2>/dev/null || true)"
CURRENT="$("$PY" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
if [ -n "$WANTED" ] && [ "$WANTED" != "$CURRENT" ]; then
  echo "AVISO: .python-version pede Python $WANTED, mas este é $CURRENT."
fi

command -v npm >/dev/null 2>&1 || { echo "ERRO: npm não encontrado. Instale com: brew install node" >&2; exit 1; }

"$PY" -m venv .venv
# shellcheck disable=SC1091
. .venv/bin/activate
python -m pip install -r requirements.txt
python packaging/build.py

# Instala em /Applications (ou ~/Applications sem permissão de escrita), substituindo a versão anterior
DEST=/Applications
[ -w "$DEST" ] || { DEST="$HOME/Applications"; mkdir -p "$DEST"; }
rm -rf "$DEST/Geppetto.app"
ditto dist/Geppetto.app "$DEST/Geppetto.app"
xattr -dr com.apple.quarantine "$DEST/Geppetto.app" 2>/dev/null || true

echo
echo "Geppetto instalado em $DEST/Geppetto.app"
echo "Abra com: open -a Geppetto"
echo "Os CLIs de IA (claude, agy, ...) são instalados à parte; o Geppetto usa os que estiverem no seu PATH."
