"""One approved worker/profile sequence; no real service is accepted by ops."""
import importlib.util,json,shutil,sys
from pathlib import Path
root=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('dose_ops',root/'ops.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
node,dose=sys.argv[1:]
assert node in m.control.HOSTS and dose in {'full','low'}
attempt='02' if node=='k3s-worker1' and dose=='full' else '01'
m.DOSE=dose;m.RUN=root/(node+'-'+dose+'-attempt-'+attempt);m.RUN.mkdir(exist_ok=False)
shutil.copyfile(root/'pod-baseline.json',m.RUN/'pod-baseline.json')
cases=[]
try:
    for case in ['cpu_expiry','memory_expiry','owner_stop']:
        print(json.dumps({'starting_scratch_case':case,'worker':node,'dose':dose}),flush=True)
        value=m.run_case(node,case);cases.append(value)
        m.save(m.RUN/'sequence.json',{'passed':len(cases)==3,'cases':cases})
        print(json.dumps({k:value[k] for k in ['case','worker','dose','passed','elapsed_seconds','reaction_seconds']}),flush=True)
except Exception as exc:
    m.save(m.RUN/'failure.json',{'passed':False,'case':case,'reason':type(exc).__name__+': '+str(exc)[:200],'later_cases_started':False})
    raise
print(json.dumps({'worker':node,'dose':dose,'passed':True,'cases':len(cases)}),flush=True)
