#!/bin/bash
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
[[ $EUID == 0 && -d /run/systemd/system ]] || { echo 'Нужны root и systemd'; exit 1; }
umask 077
exec 9>/run/rutoll-mistserver-install.lock
flock -n 9
for bin in MistController MistInRTSP MistInBuffer MistOutHTTP MistOutRTSP MistOutWebRTC; do
    test -x "/usr/bin/$bin" || { echo "Не установлен $bin"; exit 1; }
done
/usr/bin/python3 -I -c 'import sys; sys.exit(sys.version_info<(3,9))'
cfg=/etc/mistserver.conf
/usr/bin/python3 -I validate.py "$cfg"
(cd watchdog && sha256sum -c SHA256SUMS)
RUTOLL_PREFLIGHT=1 bash watchdog/install.sh "$@"
dir=/var/backups/rutoll-mistserver
install -d -m700 "$dir"
snap=$(mktemp -d "$dir/install-XXXXXXXX")
echo "Резервная копия $snap"
install -m600 "$cfg" "$snap/mistserver.conf"
old=mistserver.service
new=rutoll-mistserver.service
wd=rutoll-mistserver-watchdog.service
for unit in "$old" "$new" "$wd"; do
    systemctl show "$unit" -p ActiveState -p UnitFileState > "$snap/$unit.state" || :
    systemctl cat --no-pager "$unit" > "$snap/$unit.txt" 2>/dev/null || :
done
if [[ -f /etc/rutoll-mistserver-watchdog/watchdog.json ]]; then
    cp /etc/rutoll-mistserver-watchdog/watchdog.json "$snap/"
fi
install -m755 validate.py /usr/local/sbin/rutoll-mistserver-validate
install -m755 backup.sh /usr/local/sbin/rutoll-mistserver-backup
install -m644 systemd/* /etc/systemd/system/
systemctl daemon-reload
rollback(){
    trap - ERR
    set +e
    systemctl disable --now "$new"
    grep -qx UnitFileState=enabled "$snap/$old.state" && systemctl enable "$old"
    grep -qx ActiveState=active "$snap/$old.state" && systemctl start "$old"
    grep -qx ActiveState=active "$snap/$wd.state" && systemctl start "$wd"
    echo "Проверьте состояние служб. Копия $snap"
    exit 1
}
if ! systemctl is-active --quiet "$new"; then
    trap rollback ERR
    if systemctl is-active --quiet "$wd"; then systemctl stop "$wd"; fi
    if systemctl is-active --quiet "$old"; then systemctl stop "$old"; fi
    if systemctl is-enabled --quiet "$old" 2>/dev/null; then systemctl disable "$old"; fi
    if pgrep -x MistController >/dev/null; then echo 'Обнаружен сторонний контроллер'; false; fi
    systemctl enable --now "$new"
    /usr/bin/python3 -I - <<'PY'
import http.client,json,time,sys
for i in range(20):
    try:
        conn=http.client.HTTPConnection('127.0.0.1',4242,timeout=2)
        conn.request('POST','/api','command=%7B%22active_streams%22%3A%5B%22status%22%5D%2C%22minimal%22%3Atrue%7D',{'Content-Type':'application/x-www-form-urlencoded'})
        if 'active_streams' in json.load(conn.getresponse()): break
    except (OSError,ValueError,http.client.HTTPException):
        pass
    time.sleep(1)
else: sys.exit('API 4242 недоступен')
PY
    trap - ERR
else
    systemctl enable "$new"
fi
systemctl enable --now rutoll-mistserver-backup.timer
systemctl start rutoll-mistserver-backup.service
if ! bash watchdog/install.sh "$@"; then
    echo "Ошибка установки Watchdog. Основная служба оставлена активной."
    exit 1
fi
