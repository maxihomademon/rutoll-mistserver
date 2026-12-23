#!/usr/bin/python3
"""Build a new local file without touching the running controller."""
import argparse
import getpass
import hashlib
import ipaddress
import json
import os
from pathlib import Path
from urllib.parse import quote

def generate(network, server, user, password, admin, zones, cert):
    net = ipaddress.IPv4Network(network)
    if net.prefixlen != 24 or not all((user,password,admin)):
        raise ValueError("Нужны сеть /24 и непустые учётные данные")
    data = json.loads(Path(__file__).with_name('template.json').read_text())
    if not cert:
        rtc = data['config']['protocols'][-1]
        del rtc['cert'], rtc['key']
    data['ui_settings']['HTTPUrl'] = f'http://{ipaddress.IPv4Address(server)}:8080/'
    # MistController account format, never reuse the camera secret here.
    data['account'] = {'admin': {'password': hashlib.md5(admin.encode()).hexdigest()}}
    auth = quote(user,safe='') + ':' + quote(password,safe='')
    streams = data['streams'] = {}
    for lane in range(1,31):
        zone = zones[int(lane>15)] + '.' + str(lane)
        for role,offset,loc,size in [
            ('exit.grz-front',210,'grz-front','1920x1080'),
            ('exit.transaction',90,'transaction','1280x720'),
            ('payment.canopy',120,'payment-canopy','1920x1080'),
            ('payment.cashier',0,'payment-cashier','1920x1080')]:
            if not offset and lane not in (9,10,11,12,14,24,25,26,27,29):
                continue
            name = zone + '.stream.cam.' + role
            streams[name] = dict(name=name,always_on=True,processes=[],stop_sessions=False,
                source=f'rtsp://{auth}@{net[lane+offset]}:554/ISAPI/Streaming/Channels/101',
                tags=[size,'25fps','h264','loc:'+loc,'main','profile:main','type:exit','zone:'+zone])
    return data

if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--network', required=True)
    p.add_argument('--server', required=True)
    p.add_argument('--user', required=True)
    p.add_argument('--zones', nargs=2, default=['77.1.73','77.1.74'])
    p.add_argument('--cert', action='store_true')
    p.add_argument('--output', required=True)
    args = p.parse_args()
    secret = getpass.getpass('Пароль RTSP: ')
    admin = getpass.getpass('Новый пароль admin MistServer: ')
    if admin != getpass.getpass('Повторите пароль admin: ') or admin == secret:
        p.error('Пароли admin должны совпасть и отличаться от RTSP')
    data = generate(args.network,args.server,args.user,secret,admin,args.zones,args.cert)
    os.umask(0o077)
    with open(args.output,'x') as out:
        json.dump(data,out,indent=2)
    print(args.output,len(data['streams']))
