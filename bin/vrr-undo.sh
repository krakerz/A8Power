#!/bin/sh
# Undo A8Power's boot-time VRR (30-120 Hz) by hand. Run as root from ssh or a TTY if the screen misbehaves.
# It also works without this script: pick the normal entry (or the previous deployment) in the boot menu, then turn the option off in A8Power.
ID=a8power-vrr
PREV=a8power_prev_default

# systemd-boot
if [ -e /boot/loader/entries/$ID.conf ] || bootctl is-installed >/dev/null 2>&1; then
  bootctl set-default "" 2>/dev/null && echo "removed the EFI default boot entry (back to the loader's own default)"
  bootctl set-oneshot "" 2>/dev/null && echo "cleared the one-shot boot entry"
fi

# GRUB (classic and BLS)
for d in /boot/grub /boot/grub2; do
  [ -f "$d/grubenv" ] || continue
  e=
  for c in /usr/bin/grub-editenv /usr/bin/grub2-editenv /usr/sbin/grub2-editenv; do
    [ -x "$c" ] && { e=$c; break; }
  done
  if [ -n "$e" ]; then
    env=$("$e" "$d/grubenv" list 2>/dev/null)
    if printf '%s\n' "$env" | grep -qx "saved_entry=$ID"; then
      prev=$(printf '%s\n' "$env" | sed -n "s/^$PREV=//p")
      if [ -n "$prev" ]; then
        "$e" "$d/grubenv" set "saved_entry=$prev" && echo "restored the GRUB default ($prev)"
      else
        "$e" "$d/grubenv" unset saved_entry && echo "cleared the GRUB default"
      fi
    fi
    if printf '%s\n' "$env" | grep -qx "next_entry=$ID"; then
      "$e" "$d/grubenv" unset next_entry && echo "cleared the GRUB one-shot entry"
    fi
    if printf '%s\n' "$env" | grep -q "^$PREV="; then
      "$e" "$d/grubenv" unset "$PREV"
    fi
  fi
  if [ -f "$d/custom.cfg" ] && grep -q '^### BEGIN A8Power VRR ###$' "$d/custom.cfg"; then
    sed -i '/^### BEGIN A8Power VRR ###$/,/^### END A8Power VRR ###$/d' "$d/custom.cfg" && echo "removed our block from $d/custom.cfg"
  fi
done

# Fedora Atomic / Bazzite
if [ -e /run/ostree-booted ] && command -v rpm-ostree >/dev/null 2>&1; then
  args=
  for k in $(rpm-ostree kargs 2>/dev/null | tr ' ' '\n' | grep -E '^drm\.edid_firmware=.*:edid/a8power-30-120\.bin$'); do
    args="$args --delete-if-present=$k"
  done
  args="$args --delete-if-present=firmware_class.path=/etc/a8power/firmware"
  # shellcheck disable=SC2086
  rpm-ostree kargs $args && echo "removed the kernel arguments (new deployment)"
  rpm-ostree initramfs-etc --untrack=/etc/a8power/firmware/edid/a8power-30-120.bin 2>/dev/null
  rm -rf /etc/a8power/firmware
  echo "to go back right away: pick the previous deployment in the boot menu, or run rpm-ostree rollback"
fi

# Limine
for f in /boot/limine/limine.conf /boot/limine.conf /boot/EFI/limine/limine.conf /efi/EFI/limine/limine.conf /efi/limine.conf /boot/efi/EFI/limine/limine.conf; do
  if [ -f "$f" ] && grep -q '^# A8Power VRR begin' "$f"; then
    sed -i '/^# A8Power VRR begin/,/^# A8Power VRR end$/d' "$f" && echo "removed our entry from $f"
  fi
done

# rEFInd
if [ -f /boot/refind_linux.conf ] && grep -q '^# A8Power VRR:' /boot/refind_linux.conf; then
  sed -i '/^# A8Power VRR:/{N;d}' /boot/refind_linux.conf && echo "removed our line from /boot/refind_linux.conf"
fi

# Files (systemd-boot / GRUB BLS entry, and the EDID image next to the kernel or Limine's config)
for f in /boot/loader/entries/$ID.conf /boot/a8power-edid.img /boot/limine/a8power-edid.img /boot/EFI/limine/a8power-edid.img /efi/EFI/limine/a8power-edid.img /efi/a8power-edid.img /boot/efi/EFI/limine/a8power-edid.img; do
  if [ -e "$f" ]; then
    rm -f "$f" && echo "deleted $f"
  fi
done
echo "done: the next boot uses the normal entry"
