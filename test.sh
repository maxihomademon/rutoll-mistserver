#!/bin/bash
set -eu
cd "$(dirname "$0")"
for f in *.sh watchdog/*.sh; do bash -n "$f"; done
python3 -B - <<'PY'
from generate import generate
import json,tempfile,subprocess
d=generate('192.0.2.0/24','192.0.2.49','test','a@b','fixture',['77.1.73','77.1.74'],False)
assert len(d['streams'])==100
assert len({v['source'] for v in d['streams'].values()})==100
assert sum(x['connector']=='WebRTC' for x in d['config']['protocols'])==1
assert 'a%40b@192.0.2.129:' in d['streams']['77.1.73.9.stream.cam.payment.canopy']['source']
assert '77.1.74.30.stream.cam.exit.transaction' in d['streams']
with tempfile.NamedTemporaryFile(mode='w') as f:
    json.dump(d,f)
    f.flush()
    subprocess.run(['python3','validate.py',f.name],check=True)
PY
cd watchdog
sha256sum -c SHA256SUMS
python3 -B test_watchdog.py
