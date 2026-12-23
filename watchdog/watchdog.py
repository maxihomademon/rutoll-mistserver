#!/usr/bin/python3
"""RUTOLL MistServer Watchdog 1.1.0. Python 3.9+ standard library."""
import argparse, concurrent.futures as cf, http.client, http.server, ipaddress
import json, os, re, socket, sys, threading, time, urllib.parse as url
from pathlib import Path

VERSION = '1.1.0'
FIELDS = ['status','inputs','tracks','lastms']
STATE = Path('/var/lib/rutoll-mistserver-watchdog/state.json')
def log(*args):
    print(*args, flush=True)

def read_config(path):
    c=json.loads(Path(path).read_text())
    for k,lo,hi in [('interval',30,3600),('failures',2,100),('parallel',1,2),
                    ('tcp_timeout',1,10),('max_per_hour',1,3),('verify_after',5,300),
                    ('port',1024,65535),('api_port',1,65535)]:
        if type(c.get(k)) is not int or not lo<=c[k]<=hi: raise ValueError(k)
    for k in ('auto_recover','recover_stalled'):
        if type(c.get(k)) is not bool: raise ValueError(k)
    ipaddress.IPv4Address(c['listen'])
    for k in ('allow_clients','camera_networks'):
        c[k]=[ipaddress.IPv4Network(x) for x in c[k]]
        if not c[k]: raise ValueError(k)
    if not isinstance(c['exclude'],list): raise ValueError('exclude')
    return c

def inventory(c):
    streams=json.loads(Path(c['mist_config']).read_text())['streams']
    if not isinstance(streams,dict) or not streams: raise ValueError('streams')
    result={}
    for name,v in streams.items():
        if not v.get('always_on') or name in c['exclude']: continue
        if not re.fullmatch(r'[A-Za-z0-9._-]+',name): continue
        src=url.urlsplit(v.get('source',''))
        if src.scheme!='rtsp': continue
        ip=ipaddress.IPv4Address(src.hostname)
        if not any(ip in net for net in c['camera_networks']): continue
        result[name]=(str(ip),src.port or 554)
    if not result: raise ValueError('empty inventory')
    return result,len(streams)

def api(c,obj):
    data=url.urlencode({'command':json.dumps(dict(obj,minimal=True))})
    conn=http.client.HTTPConnection('127.0.0.1',c['api_port'],timeout=12)
    try:
        conn.request('POST','/api',data,{'Content-Type':'application/x-www-form-urlencoded'})
        res=conn.getresponse()
        if res.status!=200: raise RuntimeError('HTTP')
        raw=res.read(8388609)
        if len(raw)>8388608: raise ValueError('size')
        reply=json.loads(raw) if raw.strip() else {}
        if reply.get('authorize',{}).get('status','OK')!='OK' or 'error' in reply:
            raise RuntimeError('API')
        return reply
    finally: conn.close()

def stats(c):
    rows=api(c,{'active_streams':FIELDS})['active_streams']
    if not isinstance(rows,dict): raise ValueError('API schema')
    for r in rows.values():
        if not isinstance(r,list) or len(r)!=4 or not isinstance(r[0],str): raise ValueError('API row')
        for x in r[1:]:
            if x is not None and type(x) not in (float,int): raise ValueError('API value')
    return rows

def probe(addr,timeout):
    try:
        with socket.create_connection(addr,timeout): return True
    except OSError: return False

def classify(row,prev):
    if row is None or row[0].lower()=='offline': return 'offline'
    if not row[1]: return 'no_input'
    if not row[2]: return 'no_tracks'
    if row[3] is None: return 'unknown'
    if prev is None or row[3]<prev: return 'warming'
    return 'online' if row[3]>prev else 'stalled'

def metrics(data):
    lines=[]
    for key,(helptext,kind,values) in data.items():
        key='rutoll_mist_'+key
        lines.extend(['# HELP '+key+' '+helptext,'# TYPE '+key+' '+kind])
        for labels,value in values:
            lines.append('%s%s %s'%(key,labels,value))
    return ('\n'.join(lines)+'\n').encode()

class Watch:
    def __init__(self,c,state=STATE):
        self.c=c
        self.state=state
        self.history=json.loads(state.read_text()) if state.exists() else {}
        if not isinstance(self.history,dict): raise ValueError('history')
        self.prev={}; self.bad={}; self.rows={}; self.pending={}
        self.last=0; self.total=0; self.up=0; self.errors=0; self.tries=0
        self.outcomes={'ok':0,'failed':0,'unknown':0}
        self.body=b''
        self.publish()

    def save(self):
        tmp=self.state.with_suffix('.tmp')
        with tmp.open('w') as f:
            json.dump(self.history,f); f.flush(); os.fsync(f.fileno())
        os.replace(tmp,self.state)

    def publish(self):
        data={}
        def one(k,desc,val,kind='gauge'): data[k]=(desc,kind,[('',val)])
        one('watchdog_info','Watchdog version.',1)
        data['watchdog_info'][2][0]=('{version="'+VERSION+'"}',1)
        one('api_up','Last inventory and API poll succeeded.',self.up)
        one('last_success_timestamp_seconds','Last complete observation.',int(self.last))
        one('configured_streams','Streams in configuration.',self.total)
        one('monitored_streams','Eligible always-on RTSP streams.',len(self.rows))
        one('online_streams','Streams with advancing media time.',sum(v[1]=='online' for v in self.rows.values()))
        one('errors_total','Failed polls or recovery operations.',self.errors,'counter')
        one('auto_recover','Automatic recovery enabled.',int(self.c['auto_recover']))
        one('reset_attempts_total','Reserved stream reset attempts.',self.tries,'counter')
        data['reset_results_total']=('Post-reset observations.','counter',
           [('{result="'+k+'"}',v) for k,v in self.outcomes.items()])
        for k,desc in [('stream_up','Advancing lastms, -1 if undecided.'),('stream_state','Observed state.'),
                        ('tcp_up','Last probe, -1 if not tested.'),('stream_failure_checks','Consecutive failures.'),
                        ('resets_last_hour','Attempts within rolling hour.'),('downtime_seconds','Observed failure duration.')]:
            data[k]=(desc,'gauge',[])
        for name,(addr,status,tcp) in self.rows.items():
            zone,_,role=name.partition('.stream.cam.')
            labels='stream="%s",ip="%s",zone="%s",camera="%s"'%(name,addr[0],zone,role)
            count,since=self.bad.get(name,(0,0))
            for key,val in [('stream_up',-1 if status in ('warming','unknown') else int(status=='online')),
                            ('stream_state',1),('tcp_up',tcp),('stream_failure_checks',count),
                            ('resets_last_hour',len(self.history.get(name,[]))),
                            ('downtime_seconds',max(0,int(time.time()-since)) if since else 0)]:
                suffix=',state="'+status+'"' if key=='stream_state' else ''
                data[key][2].append(('{'+labels+suffix+'}',val))
        for kind,path in [('ram','/proc/meminfo'),('shm','/dev/shm')]:
            if kind=='ram':
                m={x.split(':')[0]:int(x.split()[1])*1024 for x in Path(path).read_text().splitlines()}
                total,free=m['MemTotal'],m['MemAvailable']
            else:
                st=os.statvfs(path); total=st.f_blocks*st.f_frsize; free=st.f_bavail*st.f_frsize
            one(kind+'_available_bytes','Available bytes.',free)
            one(kind+'_total_bytes','Total bytes.',total)
        counts = {}
        for path in Path('/proc').glob('[0-9]*/stat'):
            try:
                line = path.read_text()
                name = line.partition('(')[2].rpartition(')')[0]
                state = line.rpartition(')')[2].strip()[0]
            except (OSError, UnicodeError, IndexError):
                continue
            if re.fullmatch(r'Mist[A-Za-z0-9_-]+',name) and state.isalpha():
                counts[name,state] = counts.get((name,state),0)+1
        data['processes'] = ('Mist processes by name and state.', 'gauge',
            [('{name="%s",state="%s"}'%key,value) for key,value in sorted(counts.items())])
        for state,key in [('Z','zombies'),('D','blocked')]:
            one(key,'Processes in state '+state+'.',sum(v for (_,st),v in counts.items() if st==state))
        self.body=metrics(data)

    def cycle(self,apply=True):
        c=self.c
        try:
            inv,total=inventory(c)
            active=stats(c)
            now=time.time()
            rows={}; candidates=[]; healthy=0
            with cf.ThreadPoolExecutor(max_workers=8) as pool:
                for n,addr in inv.items():
                    r=active.get(n)
                    same=self.rows.get(n,[None])[0]==addr
                    state=classify(r,self.prev.get(n) if same else None)
                    if state=='online': healthy+=1
                    if not same: self.bad.pop(n,None)
                    test=None if state in ('online','warming','unknown') else pool.submit(probe,addr,c['tcp_timeout'])
                    rows[n]=(addr,state,test)
            for n,(addr,state,test) in rows.items():
                tcp=-1 if test is None else int(test.result())
                rows[n]=(addr,state,tcp)
                if self.rows.get(n,(None,None,None))[1:]!=(state,tcp) and state!='warming':
                    log(n,state,'tcp',tcp)
                hist=[t for t in self.history.get(n,[]) if t>now-3600]
                self.history[n]=hist
                if test is None:
                    self.bad.pop(n,None); continue
                count,since=self.bad.get(n,(0,now))
                self.bad[n]=(count+1,since)
                if (state=='offline' or (state=='stalled' and c['recover_stalled'])) and tcp and count+1>=c['failures'] and len(hist)<c['max_per_hour']:
                    candidates.append((since,n))
            self.prev={n:r[3] for n,r in active.items() if n in inv and r[1] and r[2]}
            self.rows=rows; self.total=total; self.up=1; self.last=time.time()
            self.publish()
            log('configured',total,'monitored',len(rows),'online',healthy,'candidates',len(candidates))
            if not (apply and c['auto_recover'] and candidates and healthy): return
            batch=[]
            for _,n in sorted(candidates)[:c['parallel']]:
                if inventory(c)[0].get(n)!=inv[n] or not probe(inv[n],c['tcp_timeout']): continue
                r=stats(c).get(n)
                if rows[n][1]=='offline':
                    if r is not None and (r[0].lower()!='offline' or r[1] or r[2]): continue
                elif classify(r,self.prev.get(n))!='stalled': continue
                self.history[n].append(time.time())
                self.save()
                self.tries+=1; self.bad.pop(n,None)
                batch.append(n)
            if not batch: return
            def reset(n):
                log('RESET',n)
                try: api(c,{'nuke_stream':n}); return True
                except Exception as exc:
                    log('RESET ERROR',n,type(exc).__name__); return False
            with cf.ThreadPoolExecutor(max_workers=c['parallel']) as pool:
                results=list(pool.map(reset,batch))
            self.errors+=results.count(False)
            self.publish()
            time.sleep(c['verify_after'])
            try:
                after=stats(c)
            except Exception:
                self.outcomes['unknown']+=len(batch); raise
            for n in batch:
                r=after.get(n)
                ok=bool(r and r[0].lower()=='online' and r[1] and r[2])
                outcome='ok' if ok else 'failed'
                log('VERIFY',n,outcome)
                self.outcomes[outcome]+=1
                self.prev.pop(n,None)
            self.publish()
        except Exception as exc:
            self.up=0; self.errors+=1; self.prev.clear(); self.bad.clear()
            log('CHECK ERROR',type(exc).__name__,'no further resets this cycle')
            self.publish()

def serve(w):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def do_GET(self):
            if not any(ipaddress.ip_address(self.client_address[0]) in net for net in w.c['allow_clients']):
                self.send_error(403); return
            if self.path!='/metrics': self.send_error(404); return
            b=w.body
            self.send_response(200)
            self.send_header('Content-Type','text/plain; version=0.0.4; charset=utf-8')
            self.send_header('Content-Length',str(len(b))); self.end_headers(); self.wfile.write(b)
    class Server(http.server.HTTPServer):
        def get_request(self):
            sock,addr=super().get_request(); sock.settimeout(4); return sock,addr
    srv=Server((w.c['listen'],w.c['port']),Handler)
    threading.Thread(target=srv.serve_forever,daemon=True).start()
    return srv

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--config',default='/etc/rutoll-mistserver-watchdog/watchdog.json')
    p.add_argument('--check',action='store_true')
    args=p.parse_args()
    c=read_config(args.config)
    w=Watch(c)
    if args.check:
        w.cycle(False)
        if not w.up: sys.exit(1)
        time.sleep(10); w.cycle(False)
        sys.exit(0 if w.up else 1)
    server=serve(w)
    while True:
        t=time.monotonic()
        w.cycle()
        time.sleep(max(1,c['interval']-time.monotonic()+t))
