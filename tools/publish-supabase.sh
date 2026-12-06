#!/bin/bash
# Publish out/update/ to a public Supabase Storage bucket. Build with:
#   UPDATE_LAYOUT=folders UPDATE_URL=https://REF.supabase.co/storage/v1/object/public/BUCKET/ ./build.sh
#
# usage: SUPABASE_URL=https://REF.supabase.co SUPABASE_SERVICE_KEY=... tools/publish-supabase.sh BUCKET
# The chunks go up first; manifest.json last (with a short cache time), so a
# console never sees a manifest whose files aren't there yet.
set -euo pipefail
BUCKET="${1:?usage: publish-supabase.sh BUCKET}"
: "${SUPABASE_URL:?set SUPABASE_URL}" "${SUPABASE_SERVICE_KEY:?set SUPABASE_SERVICE_KEY}"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
U="$HERE/out/update"
[ -f "$U/manifest.json" ] && [ -f "$U/manifest.sig" ] || { echo "build first (out/update is missing or unsigned)"; exit 1; }
up() {  # up <local file> <remote path> <cache seconds>
  curl -fsS -X POST "$SUPABASE_URL/storage/v1/object/$BUCKET/$2" \
    -H "Authorization: Bearer $SUPABASE_SERVICE_KEY" -H "x-upsert: true" \
    -H "cache-control: max-age=$3" -H "Content-Type: application/octet-stream" \
    --data-binary @"$1" >/dev/null
  echo "  uploaded $2"
}
( cd "$U" && find builds -type f | sort ) | while read -r f; do up "$U/$f" "$f" 31536000; done
up "$U/manifest.sig" manifest.sig 60
up "$U/manifest.json" manifest.json 60
echo "Done: $SUPABASE_URL/storage/v1/object/public/$BUCKET/manifest.json"
