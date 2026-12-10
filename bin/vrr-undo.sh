#!/bin/sh
# Undo A8Power's boot-time VRR (30-120 Hz) by hand. Run as root from ssh or a TTY if the screen misbehaves.
# It also works without this script: pick the normal entry in the 5 second boot menu, then turn the option off in A8Power.
bootctl set-default "" 2>/dev/null && echo "removed the EFI default boot entry (back to the loader's own default)"
bootctl set-oneshot "" 2>/dev/null && echo "cleared the one-shot boot entry"
for f in /boot/loader/entries/a8power-vrr.conf /boot/a8power-edid.img; do
  if [ -e "$f" ]; then
    rm -f "$f" && echo "deleted $f"
  fi
done
echo "done: the next boot uses the normal entry"
