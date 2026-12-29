#!/bin/bash
set -eu
dst="$HOME/Applications/Bambu Studio Z-Mod.app"
src="$PWD/native/src/BambuStudio.app"
test ! -e "$dst" && test -x "$src/Contents/MacOS/BambuStudio" || exit 1
ditto "$src" "$dst"
if [ -L "$dst/Contents/Resources" ]; then unlink "$dst/Contents/Resources"; fi
ditto "$PWD/studio/resources" "$dst/Contents/Resources"
pl="$dst/Contents/Info.plist"
plutil -replace CFBundleIdentifier -string org.zmodstudio.bambu "$pl"
plutil -replace CFBundleName -string 'Bambu Studio Z-Mod' "$pl"
plutil -replace CFBundleVersion -string '2.9.265' "$pl"
plutil -remove CFBundleURLTypes "$pl" || true
plutil -remove CFBundleDocumentTypes "$pl" || true
plutil -remove UTExportedTypeDeclarations "$pl" || true
plutil -remove UTImportedTypeDeclarations "$pl" || true
codesign --force --sign - "$dst" && codesign --verify --deep --strict "$dst"
otool -L "$dst/Contents/MacOS/BambuStudio"|grep -vE '/System/|/usr/lib/' |head -12
