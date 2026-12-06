if [ -z "$DISPLAY" ] && [ "$(tty)" = "/dev/tty1" ]; then
  # Seamless boot: the splash steps aside without clearing the screen, and X
  # starts with "-background none" so the splash stays visible until the
  # launcher's first frame replaces it (the launcher then closes the splash).
  sudo -n /usr/bin/plymouth deactivate 2>/dev/null
  exec startx /usr/local/bin/ember-session -- -nocursor -background none -nolisten tcp vt1 -keeptty >/dev/null 2>&1
fi
