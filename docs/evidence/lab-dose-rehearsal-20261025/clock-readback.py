"""Read only synchronized-clock metadata; no clock changes."""
import importlib.util,json,shlex,time
from pathlib import Path
run=Path(__file__).resolve().parent
s=importlib.util.spec_from_file_location('ops',run/'ops.py');m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
program="import json,subprocess,time; p=subprocess.run(['timedatectl','show','--property=NTPSynchronized','--value'],capture_output=True,timeout=2); print(json.dumps({'ntp_synchronized':p.returncode==0 and p.stdout.strip()==b'yes','worker_unix_seconds':time.time()}))"
results={}
for node in m.control.HOSTS:
    began=time.time()
    value=m.control.command(['ssh','-T','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=2',
        'vagrant@'+m.control.HOSTS[node],'python3 -I -S -B -c '+shlex.quote(program)],timeout=6)
    ended=time.time()
    value.update(rtt_seconds=ended-began,offset_seconds=value['worker_unix_seconds']-(began+ended)/2)
    value['admitted']=value['ntp_synchronized'] and value['rtt_seconds']<=2 and abs(value['offset_seconds'])<=1
    results[node]=value
m.save(run/'clock-readback.json',results)
print(json.dumps(results))
assert all(v['admitted'] for v in results.values()),'Clock admission unavailable; do not change clocks automatically'
