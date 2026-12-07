#!/bin/bash
# Bundle the EMBER "Retro" app: RetroArch + emulator cores + everything they
# need, as one self-contained folder that installs from the Store.
#
#   tools/build-retro-app.sh OUTDIR VERSION [extra_core.so ...]
#
# Run on Debian 13 (trixie) with these installed:
#   retroarch libretro-nestopia libretro-bsnes-mercury-performance libretro-mgba libretro-core-info
# The GitHub workflow .github/workflows/retro-app.yml does this in a container.
#
# Libraries are copied from the build system, except the ones that must match
# the console's own drivers and hardware (glibc, OpenGL/EGL/Vulkan, X11, ALSA,
# udev): those always come from EMBER itself.
set -euo pipefail

HERE="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${1:?usage: build-retro-app.sh OUTDIR VERSION [extra_core.so ...]}"
VERSION="${2:?version}"
shift 2
SRC="$HERE/store/app-src/retro"
APP="$OUT/retro"
CORE_DIR=/usr/lib/x86_64-linux-gnu/libretro

rm -rf "$APP" && mkdir -p "$APP"/{bin,lib,cores,info,licenses}

echo "==> RetroArch and cores"
install -m755 /usr/bin/retroarch "$APP/bin/retroarch"
for c in nestopia bsnes_mercury_performance mgba; do install -m644 "$CORE_DIR/${c}_libretro.so" "$APP/cores/"; done
for extra in "$@"; do install -m644 "$extra" "$APP/cores/"; done
for so in "$APP"/cores/*.so; do
  info="/usr/share/libretro/info/$(basename "${so%.so}").info"
  [ -f "$info" ] && cp "$info" "$APP/info/"
done

echo "==> Menu assets, controller profiles, settings"
mkdir -p "$APP/assets"
for d in ozone pkg glui menu_widgets rgui; do
  [ -d "/usr/share/libretro/assets/$d" ] && cp -rL "/usr/share/libretro/assets/$d" "$APP/assets/"
done
cp -r "$SRC/autoconfig" "$APP/autoconfig"
cp "$SRC/retroarch.cfg" "$APP/retroarch.cfg"
cp "$SRC/cover.png" "$APP/cover.png"

cat > "$APP/run.sh" <<'EOF'
#!/bin/sh
# Start the bundled RetroArch with the app's own libraries.
APP="$(cd "$(dirname "$0")" && pwd)"
export LD_LIBRARY_PATH="$APP/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
exec "$APP/bin/retroarch" "$@"
EOF
chmod 755 "$APP/run.sh"

echo "==> Libraries"
# Never bundle these: they must match the console's drivers and system.
# Only libraries EMBER itself ships are left out (other X libraries, e.g.
# libXinerama, are bundled).
SKIP='^(ld-linux.*|libc|libm|libdl|libpthread|librt|libresolv|libutil|libanl|libmvec|libGL|libGLX|libGLdispatch|libEGL|libOpenGL|libgbm|libdrm|libvulkan|libwayland-.*|libX11|libX11-xcb|libXau|libXdmcp|libXext|libXrender|libXrandr|libXi|libXcursor|libXfixes|libXxf86vm|libXss|libxcb.*|libxkbcommon.*|libasound|libudev|libsystemd|libdbus-1)(\.so.*|-.*)?$'
for elf in "$APP/bin/retroarch" "$APP"/cores/*.so; do
  ldd "$elf" | awk '/=> \// {print $3}'
done | sort -u | while read -r lib; do
  base=$(basename "$lib")
  if echo "$base" | grep -Eq "$SKIP"; then continue; fi
  [ -e "$APP/lib/$base" ] || cp -L "$lib" "$APP/lib/$base"
done
missing=$(LD_LIBRARY_PATH="$APP/lib" ldd "$APP/bin/retroarch" "$APP"/cores/*.so | grep "not found" || true)
[ -z "$missing" ] || { echo "Missing libraries:"; echo "$missing"; exit 1; }

echo "==> Licenses"
for pkg in retroarch libretro-nestopia libretro-bsnes-mercury-performance libretro-mgba; do
  [ -f "/usr/share/doc/$pkg/copyright" ] && cp "/usr/share/doc/$pkg/copyright" "$APP/licenses/$pkg.copyright"
done
cat > "$APP/licenses/README.txt" <<EOF
The Retro app bundles free and open-source software:

  RetroArch          GPLv3          https://www.retroarch.com
  Nestopia UE core   GPLv2+         https://github.com/libretro/nestopia
  bsnes-mercury core GPLv3+         https://github.com/libretro/bsnes-mercury
  mGBA core          MPL 2.0        https://github.com/libretro/mgba
  PCSX ReARMed core  GPLv2          https://github.com/libretro/pcsx_rearmed  (if included)

The binaries come from Debian 13 (trixie) packages; their source code is at
https://sources.debian.org/ (packages retroarch, libretro-nestopia,
bsnes-mercury, libretro-mgba). Bundled libraries are listed in lib/ and come
from Debian too. The *.copyright files here are Debian's license statements.
EOF

SYSTEMS='"nes", "snes", "gba"'
[ -f "$APP/cores/pcsx_rearmed_libretro.so" ] && SYSTEMS="$SYSTEMS, \"psx\""
cat > "$APP/manifest.json" <<EOF
{
  "id": "retro",
  "kind": "app",
  "title": "Retro",
  "version": "$VERSION",
  "author": "RetroArch, packaged for EMBER",
  "genre": "Emulator",
  "players": "1-4",
  "description": "Play your NES, SNES, Game Boy Advance$( [ -f "$APP/cores/pcsx_rearmed_libretro.so" ] && echo " and PS1") games. Includes RetroArch and its emulators, set up for controllers. Put your games in a roms folder on a USB drive and they appear in the Library.",
  "runtime": "exec",
  "entry": "run.sh",
  "systems": [$SYSTEMS]
}
EOF
du -sh "$APP" "$APP/lib" | sed 's/^/   /'
echo "Retro app ready: $APP"
