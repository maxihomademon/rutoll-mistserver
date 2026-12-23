#!/bin/bash
set -euo pipefail
umask 077
dir=/var/backups/rutoll-mistserver
install -d -m700 "$dir"
tmp=$(mktemp "$dir/.copy.XXXXXX")
trap 'rm -f "$tmp"' EXIT
cat /etc/mistserver.conf > "$tmp"
/usr/bin/python3 -I /usr/local/sbin/rutoll-mistserver-validate "$tmp"
mv "$tmp" "$dir/daily-$(date +%F).conf"
find "$dir" -maxdepth 1 -type f -name 'daily-????-??-??.conf' -mtime +13 -delete
