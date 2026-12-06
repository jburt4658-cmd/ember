# EMBER OS

A lightweight retro game console OS for x86-64 PCs, built on Debian 13.
It boots straight into a controller-driven tile dashboard. RetroArch runs
retro games, and **original games** made for EMBER come from the built-in
**Store** (see [docs/making-games.md](docs/making-games.md)).

| System | Emulator core | Files |
|---|---|---|
| NES  | Nestopia      | `.nes .fds .zip` |
| SNES | Snes9x        | `.sfc .smc .zip` |
| GBA  | mGBA          | `.gba .zip` |
| PS1  | PCSX ReARMed* | `.cue .chd .pbp .m3u` |

\* The PS1 core isn't packaged by Debian. It's compiled from source when you
build with `--with-ps1`. Without it, the PS1 tile shows "Emulator missing".

## Put it on a USB stick (Windows)

1. Download **Rufus**.
2. Select `ember-os.iso`. When Rufus asks, choose **DD image mode**.
3. Boot the PC from the USB stick (often F12, F11, Esc or F8 at power-on).
   If it won't boot, turn off **Secure Boot** in the BIOS.

Or test it in a VM first. In VirtualBox, make a new "Debian 64-bit" VM with
2 GB of RAM and boot the ISO.

## Adding games

Use a **second** USB stick (FAT32 or exFAT), or any partition on the PC's own
drive, including your Windows drive:

```
roms/nes/   roms/snes/   roms/gba/   roms/psx/
bios/        PS1 BIOS, e.g. scph5501.bin (needed for PS1)
```

Plug it in and EMBER finds it within a couple of seconds. Saves go to a
`saves/` folder on that drive, so they survive reboots.
Optional cover art: put `roms/<system>/media/<same name as game>.png`.

You need to supply your own games and BIOS files.

## Controls

| Where | Button | Action |
|---|---|---|
| Dashboard | D-pad / stick | Move |
| | A / B | Select / Back |
| | LB / RB | Switch tabs |
| | Start | Power menu |
| In a game | Start + Select | Quit to dashboard |
| | Hold Select | RetroArch game menu (save states, controls) |

A keyboard works too: arrows, Enter, Esc, Q/E for tabs, F1 for the menu in a game.

## Boot options

Press **Esc** while it boots to see the boot menu:
- **safe graphics:** for PCs where the screen stays black
- **show boot messages:** for troubleshooting

## Building

On Debian or Ubuntu, as root:

```
apt install debootstrap squashfs-tools xorriso grub-pc-bin grub-efi-amd64-bin mtools
./build.sh              # -> out/ember-os.iso
./build.sh --with-ps1   # also compile the PS1 core (needs build-essential, git)
```

## Layout

```
build.sh                    whole build, start to finish
config/packages.txt         Debian packages in the image
overlay/                    files copied into the system
  opt/ember/launcher/       the dashboard (Python + pygame)
  etc/skel/.config/retroarch/retroarch.cfg
  usr/local/sbin/ember-automount
  usr/share/plymouth/themes/ember/   boot splash
iso/grub.cfg                boot menu
tools/make-art.py           generates the boot splash logo
```
