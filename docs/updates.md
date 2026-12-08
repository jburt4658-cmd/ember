# Updating consoles

There are two kinds of update. Both are signed with the update key
(`UPDATE_SIGNING_KEY`, in the protected "signing" environment), and consoles
check every file before using it.

## File updates (most changes): "Publish file update"

Actions tab → **Publish file update** → Run workflow. It takes about a minute
and doesn't build anything: it sends consoles just the system files changed
since the latest build (everything under `overlay/`).

- **Dashboard-only changes** (`overlay/opt/ember/launcher/`) take effect
  straight away: the console downloads the files and the dashboard restarts.
- **Other files** (tools in `/usr/local/sbin`, the SDK, configuration...) take
  effect when the console restarts.
- File updates are **cumulative**: each one has every change since the build,
  so run it again whenever you've changed more. The version goes 2.6 → 2.6.1 →
  2.6.2 unless you type one.
- If a console doesn't reach the dashboard after a file update, the next boot
  drops it and uses the plain build (the player is told), and that file update
  isn't offered to it again; the next one is.

The workflow refuses (and lists why) changes that only a new system image can
carry: `build.sh`, `config/` (packages), `iso/`, systemd units, the boot ramdisk,
`/etc/skel` and the like. Use a full build for those.

How it works on the console: `ember-update` keeps the files next to the system
slot (`images/<slot>/patch/` on the system drive) and `ember-patch.service`
puts them over the system at every boot, before anything else starts. A full
build replaces all of it.

## Full builds: "Build and publish EMBER release"

Builds a new system image and installer ISO (about 25 minutes). Consoles
download only what changed (delta patches from the last 3 builds) into their
other system slot and restart into it; if it doesn't start, they go back.
Needed for package, kernel and boot changes, and every so often to fold file
updates into a build.

## Motion controller firmware

Changing `hardware/motion-controller/firmware/` on the main branch runs
**Publish motion controller firmware**: it compiles and signs the firmware and
consoles offer it to paired controllers (over Bluetooth, firmware 0.6+). See
`hardware/motion-controller/README.md`.

Consoles need build 39 or later for file updates (earlier builds only know
full builds).
