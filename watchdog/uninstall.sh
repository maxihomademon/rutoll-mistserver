#!/bin/bash
set -eu
[[ $EUID -eq 0 ]] || exit 1
name=rutoll-mistserver-watchdog
systemctl disable --now "$name.service"
rm -f "/etc/systemd/system/$name.service" "/opt/$name/watchdog.py"
systemctl daemon-reload
echo "Служба удалена. Настройки и история ограничений в /etc/$name и /var/lib/$name сохранены."
