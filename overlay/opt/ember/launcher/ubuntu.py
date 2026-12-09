"""EMBER launcher: Settings > Install Ubuntu Server.

For getting Ubuntu on a PC without a USB stick: downloads the Ubuntu Server
installer onto the console's own drive and adds it to the boot menu
(ember-boot-iso). Nothing is erased until the person picks the installer at
the boot menu and installs.
"""


def _sudo(*cmd):
    return ["sudo", "-n", *cmd]


class UbuntuMixin:
    def open_ubuntu(self):
        if self.is_handheld():          # (the tile is hidden there; this is for a stray call)
            return
        self.modal = {"title": "Install Ubuntu Server", "wide": True, "sel": 0,
                      "lines": ["Downloads the Ubuntu Server installer (about 3 GB) onto this",
                                "console and adds it to the boot menu. Nothing is erased yet.",
                                "",
                                "Then restart and pick \"Ubuntu Server installer\" in the boot menu.",
                                "Installing Ubuntu from there replaces EMBER on this drive."],
                      "options": [("Download it", self.start_ubuntu), ("Cancel", None)]}

    def start_ubuntu(self):
        m = self.modal = {"title": "Downloading Ubuntu Server", "wide": True, "sel": 0,
                          "lines": ["Starting…", "", "You can keep using EMBER meanwhile."],
                          "options": [("Hide", None)]}

        def on_line(line):
            if line.startswith("PROGRESS "):
                parts = line.split(" ", 2)
                m["lines"] = [f"{parts[2] if len(parts) > 2 else ''}  ·  {parts[1]}%", "",
                              "You can keep using EMBER meanwhile."]
                self.dirty = True

        def on_done(rc, lines):
            if rc == 0 and "DONE" in lines:
                self.modal = {"title": "Ubuntu Server installer is ready", "wide": True, "sel": 0,
                              "lines": ["Restart, and in the boot menu pick \"Ubuntu Server installer\"",
                                        "(the first one copies itself to memory, so it can erase this drive).",
                                        "Installing Ubuntu there replaces EMBER."],
                              "options": [("Restart now", "reboot"), ("Later", None)]}
            else:
                err = next((ln[6:] for ln in lines if ln.startswith("ERROR ")), "The download stopped.")
                self.modal = {"title": "Couldn't get the installer", "wide": True, "sel": 0,
                              "lines": self.wrap_lines(err, 18, 560, 3) + ["", "Running it again carries on where it stopped."],
                              "options": [("Try again", self.start_ubuntu), ("Close", None)]}
        self.run_task(_sudo("/usr/local/sbin/ember-boot-iso", "prepare"), on_line, on_done)
