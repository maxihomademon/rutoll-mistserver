#!/usr/bin/python3
import json
import sys
from pathlib import Path
with open(sys.argv[1]) as f:
    data = json.load(f)
for key in ('account','streams'):
    if not isinstance(data.get(key),dict) or not data[key]:
        sys.exit('Пустой раздел '+key)
if not all(isinstance(s,dict) and s.get('source') for s in data['streams'].values()):
    sys.exit('Отсутствует source')
for protocol in data['config']['protocols']:
    for k in ('cert','key'):
        if protocol.get(k) and not Path(protocol[k]).is_file():
            sys.exit('Не найден '+protocol[k])
