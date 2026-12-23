#!/bin/bash
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
name=rutoll-mistserver-watchdog
etc=/etc/$name
opt=/opt/$name
unit=/etc/systemd/system/$name.service
[[ $EUID -eq 0 ]] || { echo "Запустите через sudo"; exit 1; }
sha256sum --check SHA256SUMS
test -r /etc/mistserver.conf
/usr/bin/python3 -I -c 'import sys; sys.exit(sys.version_info<(3,9))' || { echo "Нужен Python 3.9+"; exit 1; }
test -d /run/systemd/system
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
base=watchdog.json
if [[ -f $etc/watchdog.json ]]; then base=$etc/watchdog.json; fi
/usr/bin/python3 -I -B - "$base" "$tmp/config" "$@" <<'PY'
import sys,json,socket,argparse,ipaddress
sys.path.insert(0,'.')
import watchdog as w
p=argparse.ArgumentParser()
p.add_argument('--listen')
p.add_argument('--allow',action='append',default=[])
p.add_argument('--camera-network')
p.add_argument('--prometheus')
p.add_argument('--monitor-only',action='store_true')
p.add_argument('--enable-recovery',action='store_true')
args=p.parse_args(sys.argv[3:])
d=json.load(open(sys.argv[1]))
if args.listen: d['listen']=str(ipaddress.IPv4Address(args.listen))
if args.prometheus:
    d['allow_clients']=sorted({ip+'/32' for ip in ('127.0.0.1',d['listen'],str(ipaddress.IPv4Address(args.prometheus)))})
if args.camera_network: d['camera_networks']=[str(ipaddress.IPv4Network(args.camera_network))]
d['allow_clients']=sorted(set(d['allow_clients'])|{str(ipaddress.IPv4Network(x)) for x in args.allow}|{d['listen']+'/32'})
if args.monitor_only: d['auto_recover']=False
elif args.enable_recovery: d['auto_recover']=True
with open(sys.argv[2],'w') as f: json.dump(d,f,indent=2)
c=w.read_config(sys.argv[2])
inv,total=w.inventory(c)
a={} if __import__('os').getenv('RUTOLL_PREFLIGHT')=='1' else w.stats(c)
with socket.socket() as sock: sock.bind((c['listen'],0))
print('Потоков всего',total,'под наблюдением',len(inv),'записей API',len(a))
print('Автовосстановление',c['auto_recover'],'метрики',c['listen'],c['port'])
PY
if [[ ${RUTOLL_PREFLIGHT:-0} == 1 ]]; then exit 0; fi
install -d -m 755 "$opt"
install -d -m 700 "$etc"
install -m 644 watchdog.py "$opt/watchdog.py"
install -m 600 "$tmp/config" "$etc/watchdog.json"
install -m 644 "$name.service" "$unit"
systemctl daemon-reload
systemctl enable "$name.service"
systemctl restart "$name.service"
sleep 2
systemctl is-active --quiet "$name.service" || { journalctl -u "$name" -n 10 --no-pager; exit 1; }
/usr/bin/python3 -I - "$etc/watchdog.json" <<'PY'
import json,sys,urllib.request,time
c=json.load(open(sys.argv[1]))
address=c['listen'] if c['listen']!='0.0.0.0' else '127.0.0.1'
u='http://%s:%s/metrics'%(address,c['port'])
for i in range(60):
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(u,timeout=5) as r:
        if b'rutoll_mist_api_up 1\n' in r.read():
            print('OK',u);break
    time.sleep(1)
else: sys.exit('Первая проверка не завершена. Проверьте journalctl -u rutoll-mistserver-watchdog')
PY
