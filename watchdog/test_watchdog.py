import json,tempfile,threading,urllib.request,urllib.parse,http.server,contextlib,io
from pathlib import Path
from unittest.mock import patch
import watchdog as w
class Fake(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def do_POST(self):
        q=json.loads(urllib.parse.parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode())['command'][0])
        if 'nuke_stream' in q:
            name=q['nuke_stream']; calls.append(name)
            if recover: alive.add(name)
            raw=b''
        else:
            assert q['active_streams']==w.FIELDS
            rows={n:['Online',1,1,tick] for n in alive}
            rows.update({n:['Waiting for data',0,0,0] for n in names[-2:]})
            raw=json.dumps({'active_streams':rows}).encode()
        self.send_response(200);self.end_headers();self.wfile.write(raw)
with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
    tmp=Path(tmp)
    names=['77.1.73.%d.stream.cam.payment.canopy'%i for i in range(1,101)]
    inv={n:{'source':'rtsp://user:TESTSECRET@192.0.2.%d:554/live'%i,'always_on':True} for i,n in enumerate(names,1)}
    cfg=tmp/'mist.json';cfg.write_text(json.dumps({'streams':inv}))
    alive=set(names[:90]);calls=[];recover=True;tick=0
    fake=http.server.HTTPServer(('127.0.0.1',0),Fake)
    threading.Thread(target=fake.serve_forever,daemon=True).start()
    c=w.read_config('watchdog.json')
    c.update(auto_recover=True,mist_config=str(cfg),api_port=fake.server_port,port=0)
    state=tmp/'state.json'
    watcher=w.Watch(c,state)
    def step():
        global tick
        tick+=1000
        watcher.cycle()
        assert watcher.up==1
    with patch.object(w,'probe',lambda a,t:int(a[0].split('.')[-1])<99),patch.object(w.time,'sleep',lambda t:None):
        step();step();assert not calls
        for expected in [2,4,6,8]:
            step();assert len(calls)==expected
        step();step()
        assert set(calls)==set(names[90:98]) and len(alive)==98
        srv=w.serve(watcher)
        address='http://127.0.0.1:%s/metrics'%srv.server_port
        body=urllib.request.urlopen(address).read()
        assert b'rutoll_mist_online_streams 98\n' in body and b'TESTSECRET' not in body
        assert body.count(b'rutoll_mist_stream_state{')==100
        assert body.count(b'rutoll_mist_tcp_up{')==100
        c['allow_clients']=[]
        try: urllib.request.urlopen(address); raise AssertionError()
        except urllib.error.HTTPError as e: assert e.code==403
        srv.shutdown();srv.server_close()
        recover=False;target=names[90];alive.remove(target)
        for i in range(7):step()
        assert calls.count(target)==3
        watcher=w.Watch(c,state)
        for i in range(5):step()
        assert calls.count(target)==3
        with patch.object(w,'stats',side_effect=TimeoutError()):
            watcher.cycle();assert not watcher.up
        c['auto_recover']=False;alive.remove(names[0])
        for i in range(5):step()
        assert len(calls)==10
        c['auto_recover']=True
        with patch.object(w,'stats',side_effect=[{n:['Online',1,1,tick+1] for n in alive},{names[0]:['Online',1,1,tick+1]}]):
            watcher.cycle()
        assert len(calls)==10
        alive.clear()
        for i in range(5):step()
        assert len(calls)==10
        assert w.classify(['Online',1,1,123],123)=='stalled'
        assert w.classify(['Online',1,1,124],123)=='online'
    fake.shutdown(); fake.server_close()
print('PASS: 100 streams, 90 -> 98, 2 unreachable, 2 per cycle, rate limit/restart, API failure, monitor-only, recheck, outage, stalled, HTTP metrics/ACL')
