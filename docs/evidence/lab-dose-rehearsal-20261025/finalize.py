"""Seal actual completed scratch proof and the unapproved Gate B pack offline."""
import hashlib,importlib.util,json,shutil,subprocess
from pathlib import Path
root=Path(__file__).resolve().parents[2]
run=Path(__file__).resolve().parent
pin=hashlib.sha256((root/'scripts/lab_resource_guard.py').read_bytes()).hexdigest()
cases=[]
for node in ['k3s-worker1','k3s-worker2']:
    for dose in ['full','low']:
        candidates=sorted(run.glob(node+'-'+dose+'-attempt-*'))
        sequence=json.loads((candidates[-1]/'sequence.json').read_bytes())
        assert sequence['passed'] and not (candidates[-1]/'failure.json').exists()
        assert {v['case'] for v in sequence['cases']}=={'cpu_expiry','memory_expiry','owner_stop'}
        cases.extend(sequence['cases'])
assert len(cases)==12 and all(v['passed'] for v in cases)
clean=json.loads((run/'scratch-cleanup.json').read_bytes())
assert clean['workers_clear'] and clean['lock_idle'] and clean['scratch_pods_absent'] and clean['app_healthy']
gate=json.loads((root/'scratch/repo-synthetic-b6z92evr/verification.json').read_bytes())
assert gate['full_gate_passed']
assert all(hashlib.sha256((root/n).read_bytes()).hexdigest()==v for n,v in gate['code_sha256'].items())
evidence=root/'docs/evidence/lab-dose-rehearsal-20261025'
assert not evidence.exists()
shutil.copytree(run,evidence,ignore=shutil.ignore_patterns('__pycache__'))
def save(path,value):
    path.write_text(json.dumps(value,indent=2,allow_nan=False)+'\n',encoding='utf-8',newline='\n')
report={'schema':'lab-changed-helper-rehearsal/1','helper_sha256':pin,'passed':True,
    'cases':cases,'cleanup':clean,'real_service_faults':0,'gates_b_c_d_approved':False,
    'old_gate_a_commit':'58679b5','preparation_commit':'2c2d033',
    'gate_b_readiness':'BLOCKED_CLOCK_OFFSET',
    'clock_readback':json.loads((run/'clock-readback.json').read_bytes()),
    'prometheus_clock_readback':json.loads((run/'prometheus-clock-readback.json').read_bytes()),
    'failed_attempts':[str(p.relative_to(run)) for p in run.glob('*/failure.json')],
    'limits':['Scratch targets only; no physical network partition, reboot or real Prometheus outage.',
              'Owner stop used separate SSH; console operation was not injected.']}
save(evidence/'report.json',report)
shutil.copyfile(root/'scratch/repo-synthetic-b6z92evr/verification.json',evidence/'repository-verification.json')
shutil.copyfile(root/'scratch/repo-synthetic-b6z92evr/junit.xml',evidence/'repository-junit.xml')
def ref(name):return {'path':name,'sha256':hashlib.sha256((root/name).read_bytes()).hexdigest()}
identity=json.loads((run/'gate-b-identity.json').read_bytes())
save(root/'docs/lab-gate-b-identity-20261025.json',identity)
pack={'schema':'lab-gate-b-pack/1','node':'k3s-worker2','identity':identity,'helper_sha256':pin,
    'readiness_at_preparation':'BLOCKED_CLOCK_OFFSET',
    'clock_changes_performed':False,
    'code_sha256':{n:ref(n)['sha256'] for n in ['scripts/lab_resource_guard.py','scripts/lab_safety_control.py',
      'scripts/run_lab_first_light.py','scripts/lab_guard_maintenance.py','docs/lab-gate-b-identity-20261025.json']},
    'bundle':{'directory':'models/lab-pod-resource-session-20261025T1003',
      'manifest_sha256':'4d815bbad5e41bf026bff0840857d187f3df1ea59b9975e188d87b0bae5680ba'},
    'admission':ref('docs/evidence/lab-dose-admission-20261025T1003.json'),
    'rehearsal':ref('docs/evidence/lab-dose-rehearsal-20261025/report.json'),
    'recipe':ref('docs/lab-evaluation-recipe-20261025.json'),
    'label_schema':ref('docs/lab-fault-label-schema-20261025.json')}
save(root/'docs/lab-gate-b-20261025.json',pack)
spec=importlib.util.spec_from_file_location('first_light',root/'scripts/run_lab_first_light.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);m.validate_pack(pack)
print(json.dumps({'helper_sha256':pin,'pack_sha256':ref('docs/lab-gate-b-20261025.json')['sha256'],
                  'cases_passed':12,'real_service_faults':0,'gate_b_approved':False}))
