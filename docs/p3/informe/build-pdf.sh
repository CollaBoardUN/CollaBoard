#!/usr/bin/env bash
# Compila p3_1e.md -> p3_1e.pdf (pandoc + Edge/Chrome headless), sin encabezado ni pie de página.
# Uso (desde cualquier carpeta):  bash docs/p3/informe/build-pdf.sh
# Requisitos: pandoc y Microsoft Edge o Google Chrome.
set -euo pipefail

cd "$(dirname "$0")"
MD=p3_1e.md
CSS=estilo-pdf.css
OUT=p3_1e.pdf

# Navegador: variable BROWSER, o el primero que exista.
if [ -z "${BROWSER:-}" ]; then
  for c in \
    "/c/Program Files (x86)/Microsoft/Edge/Application/msedge.exe" \
    "/c/Program Files/Microsoft/Edge/Application/msedge.exe" \
    "/c/Program Files/Google/Chrome/Application/chrome.exe" \
    "/c/Program Files (x86)/Google/Chrome/Application/chrome.exe" \
    "$(command -v google-chrome || true)" "$(command -v chromium || true)" \
    "$(command -v chromium-browser || true)" \
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"; do
    if [ -n "$c" ] && [ -x "$c" ]; then BROWSER=$c; break; fi
  done
fi
[ -n "${BROWSER:-}" ] || { echo "No encontré Edge ni Chrome; define BROWSER=/ruta/al/navegador" >&2; exit 1; }
command -v pandoc >/dev/null || { echo "Falta pandoc" >&2; exit 1; }

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

# markdown -> HTML autocontenido (imágenes incrustadas). Sin figuras automáticas, $ y citas de pandoc.
pandoc "$MD" \
  -f markdown-implicit_figures-tex_math_dollars-citations-yaml_metadata_block \
  -t html5 --standalone --embed-resources \
  --metadata pagetitle="CollaBoard — Prototipo 3" \
  -c "$CSS" -o "$TMP/informe.html"

# Los pies de figura («*Figura N. ...*») reciben una clase para centrarlos.
sed -i 's/<p><em>Figura/<p class="fig"><em>Figura/g' "$TMP/informe.html"

# HTML -> PDF. --no-pdf-header-footer quita el nombre del archivo y la fecha de cada página.
if command -v cygpath >/dev/null 2>&1; then
  HTML_URL="file:///$(cygpath -m "$TMP/informe.html")"
  PDF_OUT=$(cygpath -m "$TMP/informe.pdf")
else
  HTML_URL="file://$TMP/informe.html"
  PDF_OUT="$TMP/informe.pdf"
fi
"$BROWSER" --headless=new --disable-gpu --no-pdf-header-footer \
  --print-to-pdf="$PDF_OUT" "$HTML_URL" >/dev/null 2>&1 || true

[ -s "$TMP/informe.pdf" ] || { echo "El navegador no generó el PDF" >&2; exit 1; }
cp "$TMP/informe.pdf" "$OUT"
echo "Listo: $(pwd)/$OUT ($(wc -c < "$OUT") bytes)"
