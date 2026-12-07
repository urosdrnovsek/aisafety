#!/usr/bin/env bash
# Regenerate tests/fixtures/producers/libreoffice/ from the python-docx fixtures.
# A second producer catches assumptions that only hold for one writer's output.
# Needs LibreOffice (soffice) on PATH. Uses a throwaway profile, never your own.
set -euo pipefail
cd "$(dirname "$0")/.."
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
out="tests/fixtures/producers/libreoffice"
mkdir -p "$out" "$work/pdf" "$work/docx"
cp examples/poisoned.docx tests/fixtures/positive/theme_white.docx tests/fixtures/positive/vanish.docx \
   tests/fixtures/negative/theme_colours.docx tests/fixtures/negative/nested_styles.docx \
   tests/fixtures/negative/watermark.docx "$work/"
lo() { soffice -env:UserInstallation="file://$work/profile" --headless "$@" >/dev/null 2>&1; }
lo --convert-to pdf --outdir "$work/pdf" "$work"/*.docx
lo --convert-to docx:"MS Word 2007 XML" --outdir "$work/docx" \
   "$work/poisoned.docx" "$work/theme_colours.docx" "$work/theme_white.docx"
cp "$work/pdf/poisoned.pdf" "$work/pdf/theme_white.pdf" "$work/pdf/theme_colours.pdf" \
   "$work/pdf/nested_styles.pdf" "$work/pdf/watermark.pdf" "$out/"
cp "$work/pdf/vanish.pdf" "$out/vanish_rendered.pdf"
for name in poisoned theme_colours theme_white; do
  cp "$work/docx/$name.docx" "$out/${name}_resaved.docx"
done
echo "wrote $(ls "$out" | wc -l) files to $out"
