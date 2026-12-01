#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"

version="$(python -c 'from version import APP_VERSION; print(APP_VERSION)')"
architecture="$(python -c 'import platform; print(platform.machine())')"
app="dist/PDFDesk.app"

python -m unittest discover -q
python -m PyInstaller --noconfirm --clean --onedir --windowed --name PDFDesk \
    --target-arch "$architecture" --osx-bundle-identifier org.onizukalab.pdfdesk \
    --workpath build/pyinstaller --specpath build --distpath dist --paths "$PWD" editor.py

python - "$app/Contents/Info.plist" "$version" <<'PY'
from pathlib import Path
import plistlib
import sys

path = Path(sys.argv[1])
with path.open("rb") as source:
    info = plistlib.load(source)
info.update(
    CFBundleShortVersionString=sys.argv[2],
    CFBundleVersion=sys.argv[2],
    CFBundleDocumentTypes=[{
        "CFBundleTypeName": "PDF Document",
        "CFBundleTypeRole": "Editor",
        "LSHandlerRank": "Alternate",
        "LSItemContentTypes": ["com.adobe.pdf"],
    }],
)
with path.open("wb") as output:
    plistlib.dump(info, output)
PY

codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
test "$(lipo -archs "$app/Contents/MacOS/PDFDesk")" = "$architecture"
test "$("$app/Contents/MacOS/PDFDesk" --version)" = "$version"
"$app/Contents/MacOS/PDFDesk" --smoke-test

staging="$(mktemp -d)"
trap 'rm -r "$staging"' EXIT
ditto "$app" "$staging/PDFDesk.app"
cp THIRD_PARTY_NOTICES.txt "$staging/"
ln -s /Applications "$staging/Applications"
image="dist/PDFDesk-$version-macOS-$architecture.dmg"
hdiutil create -volname PDFDesk -srcfolder "$staging" -format UDZO -ov "$image"
hdiutil verify "$image"
shasum -a 256 "$image"
