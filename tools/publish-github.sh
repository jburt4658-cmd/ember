#!/bin/bash
# Publish out/update/ as a GitHub release. Consoles read
#   https://github.com/OWNER/REPO/releases/latest/download/manifest.json
# so build with:
#   UPDATE_URL=https://github.com/OWNER/REPO/releases/latest/download/ ./build.sh
#
# usage: tools/publish-github.sh OWNER/REPO   (needs the gh CLI, logged in)
set -euo pipefail
REPO="${1:?usage: publish-github.sh OWNER/REPO}"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
U="$HERE/out/update"
[ -f "$U/manifest.json" ] && [ -f "$U/manifest.sig" ] || { echo "build first (out/update is missing or unsigned)"; exit 1; }
BUILD=$(python3 -c "import json;print(json.load(open('$U/manifest.json'))['build'])")
VERSION=$(python3 -c "import json;print(json.load(open('$U/manifest.json'))['version'])")
NOTES=$(python3 -c "import json;print(json.load(open('$U/manifest.json'))['notes'])")
TAG="v$VERSION-build$BUILD"
ASSETS=("$U"/manifest.json "$U"/manifest.sig "$U"/ember"$BUILD"-*)
[ -f "$HERE/out/ember-os.iso" ] && ASSETS+=("$HERE/out/ember-os.iso")
echo "Publishing EMBER $VERSION (build $BUILD) to $REPO as $TAG: ${#ASSETS[@]} files"
gh release create "$TAG" --repo "$REPO" --title "EMBER $VERSION (build $BUILD)" --notes "$NOTES" --latest "${ASSETS[@]}"
echo "Done. Consoles will see it at https://github.com/$REPO/releases/latest/download/manifest.json"
