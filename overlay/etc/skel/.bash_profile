if [ -z "$DISPLAY" ] && [ "$(tty)" = "/dev/tty1" ]; then
  exec startx /usr/local/bin/ember-session -- -nocursor -nolisten tcp vt1 -keeptty >/dev/null 2>&1
fi
