#!/bin/bash
# Build the EMBER OS live ISO (Debian 13 based) for x86-64 PCs.
#
#   sudo ./build.sh              build everything
#
# Needs: debootstrap squashfs-tools xorriso grub-pc-bin grub-efi-amd64-bin mtools
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="$HERE/work"
CHROOT="$WORK/chroot"
ISODIR="$WORK/iso"
OUT="$HERE/out"
MIRROR="${MIRROR:-https://deb.debian.org/debian}"
SUITE=trixie
# Versioning and OTA updates. Bump EMBER_BUILD for every release: consoles
# install an update when its build number is higher than their own.
EMBER_VERSION="${EMBER_VERSION:-1.1}"
EMBER_BUILD="${EMBER_BUILD:-2}"
UPDATE_URL="${UPDATE_URL:-}"            # e.g. https://github.com/OWNER/REPO/releases/latest/download/
UPDATE_NOTES="${UPDATE_NOTES:-Bug fixes and improvements.}"
SIGNING_KEY="$HERE/keys/update.key"

log() { printf '\n\033[1;33m==> %s\033[0m\n' "$*"; }

mount_chroot() {
  for d in proc sys dev dev/pts; do
    mountpoint -q "$CHROOT/$d" || mount --bind "/$d" "$CHROOT/$d"
  done
}
umount_chroot() {
  for d in dev/pts dev sys proc; do
    mountpoint -q "$CHROOT/$d" && umount -l "$CHROOT/$d" || true
  done
}
trap umount_chroot EXIT
inchroot() { chroot "$CHROOT" /usr/bin/env -i HOME=/root PATH=/usr/sbin:/usr/bin:/sbin:/bin LANG=C.UTF-8 DEBIAN_FRONTEND=noninteractive "$@"; }

# ---------------------------------------------------------------- base ----
if [ ! -x "$CHROOT/usr/bin/apt-get" ]; then
  log "Bootstrapping Debian $SUITE"
  debootstrap --variant=minbase --components=main,contrib,non-free,non-free-firmware \
    "$SUITE" "$CHROOT" "$MIRROR"
fi
mount_chroot

cat > "$CHROOT/etc/apt/sources.list" <<EOF
deb $MIRROR $SUITE main contrib non-free non-free-firmware
deb $MIRROR $SUITE-updates main contrib non-free non-free-firmware
deb https://security.debian.org/debian-security $SUITE-security main contrib non-free non-free-firmware
EOF

# Build hosts behind an HTTPS proxy: pass it (and its CA) into the chroot for the build only.
if [ -n "${HTTPS_PROXY:-${https_proxy:-}}" ]; then
  echo "Acquire::https::Proxy \"${HTTPS_PROXY:-$https_proxy}\";" > "$CHROOT/etc/apt/apt.conf.d/99build-proxy"
  if [ -n "${SSL_CERT_FILE:-}" ] && [ -f "$SSL_CERT_FILE" ]; then
    install -m644 "$SSL_CERT_FILE" "$CHROOT/etc/ssl/build-ca.crt"
    echo 'Acquire::https::CAInfo "/etc/ssl/build-ca.crt";' >> "$CHROOT/etc/apt/apt.conf.d/99build-proxy"
  fi
fi

# ------------------------------------------------------------ packages ----
# Keep the image small: never unpack files the console doesn't use.
mkdir -p "$CHROOT/etc/dpkg/dpkg.cfg.d"
cat > "$CHROOT/etc/dpkg/dpkg.cfg.d/ember-slim" <<'EOF'
path-exclude=/usr/share/doc/*
path-exclude=/usr/share/man/*
path-exclude=/usr/share/info/*
path-exclude=/usr/share/locale/*
path-include=/usr/share/locale/locale.alias
path-exclude=/usr/share/fonts/truetype/noto/*
path-include=/usr/share/fonts/truetype/noto/NotoSans-Black.ttf
EOF
log "Installing packages"
inchroot apt-get update
inchroot apt-get install -y --no-install-recommends $(grep -v '^#' "$HERE/config/packages.txt" | xargs)
inchroot apt-get upgrade -y
# Also strip those paths from packages installed before the exclude list existed.
find "$CHROOT/usr/share/fonts/truetype/noto" -type f ! -name NotoSans-Black.ttf -delete 2>/dev/null || true
find "$CHROOT/usr/share/locale" -mindepth 1 -maxdepth 1 ! -name locale.alias -exec rm -rf {} + 2>/dev/null || true

# Silent boot: GRUB's legacy-BIOS image prints "Welcome to GRUB!" before it
# reads any config, so blank the message in its kernel image (installs copy it
# from here; the ISO is built from the host's GRUB, patched the same way).
blank_grub_welcome() {
  python3 - "$@" <<'PYEOF2'
import sys
for path in sys.argv[1:]:
    try:
        data = open(path, "rb").read()
    except OSError:
        continue
    msg = b"Welcome to GRUB!"
    if msg in data:
        open(path, "wb").write(data.replace(msg, b"\0" + msg[1:]))
        print("  silenced GRUB welcome in", path)
PYEOF2
}
blank_grub_welcome "$CHROOT"/usr/lib/grub/*/kernel.img /usr/lib/grub/*/kernel.img

# RetroArch isn't part of the system any more (it's the Retro app). Remove it
# from build chroots made before that change.
inchroot apt-get purge -y --auto-remove 'retroarch*' 'libretro-*' >/dev/null 2>&1 || true

# ------------------------------------------------------------- overlay ----
log "Applying EMBER files"
# Copy as root-owned files whoever owns the checkout (on CI the source belongs
# to a normal user, and sudo refuses a sudoers file it doesn't trust).
cp -r --preserve=mode,timestamps,links --no-preserve=ownership "$HERE/overlay/." "$CHROOT/"
chown root:root "$CHROOT"
( cd "$HERE/overlay" && find . -mindepth 1 ! -path './home/*' -print0 ) \
  | ( cd "$CHROOT" && xargs -0 chown -h root:root )
chmod 440 "$CHROOT/etc/sudoers.d/ember"
echo ember > "$CHROOT/etc/hostname"
printf '127.0.0.1\tlocalhost\n127.0.1.1\tember\n' > "$CHROOT/etc/hosts"
echo 'LANG=C.UTF-8' > "$CHROOT/etc/default/locale"
rm -f "$CHROOT/etc/issue" "$CHROOT/etc/motd" && touch "$CHROOT/etc/motd"
rm -f "$CHROOT"/etc/update-motd.d/*   # no "Linux ember ..." banner on the screen at login
touch "$CHROOT/etc/skel/.hushlogin"

if ! inchroot id ember >/dev/null 2>&1; then
  inchroot useradd -m -s /bin/bash -u 1000 -G audio,video,input,render,plugdev ember
fi
inchroot passwd -d ember >/dev/null
# Refresh the user's config from skel on every build.
cp -a "$CHROOT/etc/skel/." "$CHROOT/home/ember/"
inchroot mkdir -p /home/ember/roms/nes /home/ember/roms/snes /home/ember/roms/gba /home/ember/roms/psx /home/ember/bios /home/ember/saves /home/ember/games /home/ember/apps
inchroot chown -R ember:ember /home/ember

# Boot quietly and fast: no unneeded timers or waits.
# Version + update server.
echo "$EMBER_VERSION $EMBER_BUILD" > "$CHROOT/etc/ember-version"
sed -i "s/^PRETTY_NAME=.*/PRETTY_NAME=\"EMBER OS $EMBER_VERSION\"/; s/^VERSION_ID=.*/VERSION_ID=\"$EMBER_VERSION\"/; s/^VERSION=.*/VERSION=\"$EMBER_VERSION\"/" "$CHROOT/etc/os-release"
mkdir -p "$CHROOT/etc/ember"
# The Store lives next to the updates: the "store" release of the same repo.
STORE_URL="${STORE_URL:-${UPDATE_URL/\/releases\/latest\/download\//\/releases\/download\/store\/}}"
printf 'URL=%s\nSTORE_URL=%s\n' "$UPDATE_URL" "$STORE_URL" > "$CHROOT/etc/ember/update.conf"
rm -f "$CHROOT/etc/ember/allow-http-updates"
[ "${ALLOW_HTTP_UPDATES:-0}" = 1 ] && touch "$CHROOT/etc/ember/allow-http-updates"   # testing only

# Networking: wired DHCP (networkd), Wi-Fi (iwd), DNS (resolved), clock (timesyncd).
for u in systemd-networkd.service systemd-resolved.service iwd.service systemd-timesyncd.service bluetooth.service ember-motion.service ember-patch.service; do
  inchroot systemctl enable "$u" >/dev/null 2>&1 || true
done
ln -sf /run/systemd/resolve/stub-resolv.conf "$CHROOT/etc/resolv.conf"

inchroot systemctl set-default multi-user.target
# The splash isn't closed at the end of boot: the launcher closes it once the
# dashboard is on screen (no black gap between them).
for u in plymouth-quit.service plymouth-quit-wait.service getty@tty1.service; do
  inchroot systemctl mask "$u" >/dev/null 2>&1 || true
done
for u in apt-daily.timer apt-daily-upgrade.timer e2scrub_all.timer fstrim.timer \
         systemd-networkd-wait-online.service getty@tty2.service; do
  inchroot systemctl mask "$u" >/dev/null 2>&1 || true
done
inchroot plymouth-set-default-theme ember
cat > "$CHROOT/etc/initramfs-tools/conf.d/ember" <<'EOF'
COMPRESS=gzip
MODULES=most
EOF
inchroot update-initramfs -u -k all

# Safety check: system files must belong to root (sudo, systemd and the boot
# depend on it).
bad=$(find "$CHROOT" -xdev \( -path "$CHROOT/home" -o -path "$CHROOT/proc" -o -path "$CHROOT/sys" -o -path "$CHROOT/dev" -o -path "$CHROOT/run" -o -path "$CHROOT/tmp" -o -path "$CHROOT/var" \) -prune -o ! -uid 0 -print | head -5)
if [ -n "$bad" ]; then echo "ERROR: files not owned by root in the image:"; echo "$bad"; exit 1; fi

# ------------------------------------------------------------- cleanup ----
log "Cleaning up"
inchroot apt-get clean
rm -f "$CHROOT/etc/apt/apt.conf.d/99build-proxy" "$CHROOT/etc/ssl/build-ca.crt"
rm -rf "$CHROOT"/usr/share/doc/* "$CHROOT"/usr/share/man/* "$CHROOT"/usr/share/info/* \
       "$CHROOT"/var/lib/apt/lists/* "$CHROOT"/var/cache/debconf/*-old "$CHROOT"/tmp/* \
       "$CHROOT"/var/log/*.log "$CHROOT"/root/pkgs.sh
umount_chroot

# ----------------------------------------------------------------- ISO ----
log "Building system images"
rm -rf "$ISODIR" && mkdir -p "$ISODIR/live" "$ISODIR/boot/grub"
# Options first: everything after -e is a list of paths to leave out.
SQ_OPTS=(-comp xz -Xbcj x86 -b 1M -noappend -wildcards)
SQ_SKIP=(boot 'proc/*' 'sys/*' 'dev/*' 'run/*' 'tmp/*' 'usr/libexec/gcc' 'usr/share/i18n/locales' 'var/cache/apt/*'
         'usr/lib/python3/dist-packages/numpy' 'usr/lib/python3/dist-packages/numpy-*'   # pygame works without it
         'usr/lib/x86_64-linux-gnu/lapack' 'usr/lib/x86_64-linux-gnu/blas' 'usr/lib/x86_64-linux-gnu/libopenblas*'
         'usr/share/fonts/opentype/inter/*Italic.otf' 'usr/share/fonts/opentype/inter/InterDisplay-*'
         'usr/share/fonts/opentype/inter/Inter-Thin.otf' 'usr/share/fonts/opentype/inter/Inter-ExtraLight.otf'
         'usr/share/fonts/opentype/inter/Inter-Light.otf')
# Full system: everything. Shipped as the OTA update.
echo full > "$CHROOT/etc/ember-edition"
mksquashfs "$CHROOT" "$WORK/full.squashfs" "${SQ_OPTS[@]}" -e "${SQ_SKIP[@]}"
# Base system (for the small ISO): enough to install EMBER and get online, then
# it downloads the full system as a required update. No emulators, no 3D
# graphics stack, no GPU firmware (the screen uses the basic framebuffer).
echo base > "$CHROOT/etc/ember-edition"
mksquashfs "$CHROOT" "$ISODIR/live/filesystem.squashfs" "${SQ_OPTS[@]}" -e "${SQ_SKIP[@]}" \
     'usr/bin/retroarch*' 'usr/lib/x86_64-linux-gnu/libretro' 'usr/share/libretro' 'usr/local/lib/libretro' \
     'usr/lib/x86_64-linux-gnu/dri' 'usr/lib/x86_64-linux-gnu/libgallium*' 'usr/lib/x86_64-linux-gnu/libLLVM*' \
     'usr/lib/x86_64-linux-gnu/libz3.so*' 'usr/lib/x86_64-linux-gnu/libvulkan_*' \
     'usr/lib/x86_64-linux-gnu/libav*' 'usr/lib/x86_64-linux-gnu/libsw*' 'usr/lib/x86_64-linux-gnu/libpostproc*' \
     'usr/lib/x86_64-linux-gnu/libx26*' 'usr/lib/x86_64-linux-gnu/libcodec2*' 'usr/lib/x86_64-linux-gnu/libSvtAv1*' \
     'usr/lib/x86_64-linux-gnu/libdav1d*' 'usr/lib/x86_64-linux-gnu/librav1e*' 'usr/lib/x86_64-linux-gnu/libaom*' \
     'usr/lib/x86_64-linux-gnu/libvpx*' 'usr/lib/x86_64-linux-gnu/libjxl*' 'usr/lib/x86_64-linux-gnu/libopencv*' \
     'usr/lib/firmware/amdgpu' 'usr/lib/firmware/i915' 'usr/lib/firmware/radeon' 'usr/lib/firmware/xe' \
     'usr/lib/firmware/nvidia' 'usr/lib/firmware/amdtee' 'usr/lib/firmware/qcom' \
     'usr/lib/firmware/intel/vsc' 'usr/lib/firmware/intel/ipu' 'usr/lib/firmware/intel/avs' 'usr/lib/firmware/intel/sof*' 'usr/lib/firmware/cxgb4' \
     'usr/lib/firmware/mellanox' 'usr/lib/firmware/netronome' 'usr/lib/firmware/liquidio' 'usr/lib/firmware/qed' \
     'usr/lib/firmware/TAS*' 'usr/lib/firmware/cirrus' 'usr/lib/firmware/mediatek/mt8*' \
     'usr/lib/x86_64-linux-gnu/libQt5*' 'usr/lib/x86_64-linux-gnu/qt5' \
     'usr/lib/modules/*/kernel/drivers/media' 'usr/lib/modules/*/kernel/drivers/infiniband' \
     'usr/lib/modules/*/kernel/drivers/comedi' 'usr/lib/modules/*/kernel/drivers/iio' 'usr/lib/modules/*/kernel/sound' \
     'usr/lib/modules/*/kernel/drivers/gpu/drm/amd' 'usr/lib/modules/*/kernel/drivers/gpu/drm/nouveau' \
     'usr/lib/modules/*/kernel/drivers/gpu/drm/radeon' 'usr/lib/modules/*/kernel/drivers/gpu/drm/xe' \
     'usr/share/fonts/truetype/noto' 'usr/share/fonts/truetype/freefont' 'usr/share/fonts/truetype/droid'
echo full > "$CHROOT/etc/ember-edition"
cp "$CHROOT"/boot/vmlinuz-* "$ISODIR/live/vmlinuz"
cp "$CHROOT"/boot/initrd.img-* "$ISODIR/live/initrd.img"
cp "$HERE/iso/grub.cfg" "$ISODIR/boot/grub/grub.cfg"

log "Building ISO"
mkdir -p "$OUT"
grub-mkrescue -o "$OUT/ember-os.iso" "$ISODIR" -volid EMBER_OS -- -compliance no_emul_toc >/dev/null 2>&1 \
  || grub-mkrescue -o "$OUT/ember-os.iso" "$ISODIR" -volid EMBER_OS
( cd "$OUT" && sha256sum ember-os.iso > ember-os.iso.sha256 )

# ------------------------------------------------------------- update ----
# Files to upload to the update server (e.g. as assets of a GitHub release).
log "Building OTA update package"
# Layout on the update server:
#   manifest.json, manifest.sig        always the newest release
#   ember<build>-<file>.000 ...        the files, in <=45 MB chunks (UPDATE_LAYOUT=github)
#   builds/<build>/<file>.000 ...      same, in folders (UPDATE_LAYOUT=folders, e.g. Supabase,
#                                      whose free plan allows 50 MB per file)
rm -rf "$OUT/update" && mkdir -p "$OUT/update"
cp "$WORK/full.squashfs" "$OUT/update/filesystem.squashfs"
cp "$ISODIR/live/vmlinuz" "$ISODIR/live/initrd.img" "$OUT/update/"
python3 - "$OUT/update" "$EMBER_VERSION" "$EMBER_BUILD" "$UPDATE_NOTES" "${UPDATE_REQUIRED:-0}" "${UPDATE_LAYOUT:-github}" <<'PYEOF2'
import hashlib, json, os, sys
d, version, build, notes, required = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4], sys.argv[5] == "1"
layout = sys.argv[6]
CHUNK = 45 * 1024 * 1024
files = {}
for name in ("filesystem.squashfs", "vmlinuz", "initrd.img"):
    src = os.path.join(d, name)
    whole, parts = hashlib.sha256(), []
    with open(src, "rb") as f:
        i = 0
        while True:
            data = f.read(CHUNK)
            if not data:
                break
            whole.update(data)
            # GitHub release assets can't be in folders; storage buckets can.
            pname = (f"builds/{build}/" if layout == "folders" else f"ember{build}-") + f"{name}.{i:03d}"
            os.makedirs(os.path.dirname(os.path.join(d, pname)), exist_ok=True)
            with open(os.path.join(d, pname), "wb") as o:
                o.write(data)
            parts.append({"path": pname, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
            i += 1
    files[name] = {"sha256": whole.hexdigest(), "size": os.path.getsize(src), "parts": parts}
    os.remove(src)
json.dump({"version": version, "build": build, "edition": "full", "required": required,
           "notes": notes, "files": files}, open(os.path.join(d, "manifest.json"), "w"), indent=1)
PYEOF2
# Delta updates: small patches from the last few published builds (see
# tools/make-deltas.py). Optional: without them, consoles download the files whole.
if [ -n "${DELTA_COUNT:-}" ] && [ "$DELTA_COUNT" != 0 ]; then
  log "Making delta updates from the last $DELTA_COUNT builds"
  python3 "$HERE/tools/make-deltas.py" "$OUT/update" --count "$DELTA_COUNT" \
    || echo "WARNING: no delta updates this time (consoles download the full files)"
fi
if [ -f "$SIGNING_KEY" ]; then
  openssl pkeyutl -sign -inkey "$SIGNING_KEY" -rawin -in "$OUT/update/manifest.json" -out "$OUT/update/manifest.sig"
else
  echo "WARNING: $SIGNING_KEY missing: update package is unsigned and consoles will reject it"
fi
log "Done: $OUT/ember-os.iso ($(du -h "$OUT/ember-os.iso" | cut -f1)), EMBER $EMBER_VERSION build $EMBER_BUILD"
