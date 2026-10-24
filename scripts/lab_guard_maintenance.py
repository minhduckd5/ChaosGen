"""Explicit owner reconciliation/uninstall; preview makes no connection.

Reconciliation installs a cancellation barrier before releasing the shared lock.
Uninstall removes executable code and archives, rather than deletes, audit data.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import shlex
import subprocess
import uuid

spec=importlib.util.spec_from_file_location('lab_safety_control',Path(__file__).with_name('lab_safety_control.py'))
control=importlib.util.module_from_spec(spec)
spec.loader.exec_module(control)

REMOTE=r'''
import fcntl,hashlib,json,os,sys,time,uuid
from pathlib import Path
packet=json.loads(sys.stdin.buffer.read(65537))
if os.geteuid()!=0 or packet['action'] not in {'cancel','uninstall'}:raise ValueError('Root and fixed action required')
os.umask(0o077)
helper=Path('/opt/chaosgen-lab/lab_resource_guard.py')
root=Path('/var/lib/chaosgen-lab-resource')
token=packet['maintenance_id']
if str(uuid.UUID(token))!=token:raise ValueError('Invalid maintenance identity')
archive=root.with_name(root.name+'-archive-'+token)
if not helper.exists():
 if packet['action']=='uninstall' and not root.exists() and archive.is_dir() and not archive.is_symlink():
  print(json.dumps({'uninstalled':True,'already_absent':True,'archive':str(archive)}));sys.exit(0)
 raise ValueError('Helper/state missing; reconcile manually')
if helper.is_symlink() or helper.stat().st_uid!=0 or helper.stat().st_mode&0o077:raise ValueError('Helper ownership denied')
source=helper.read_bytes()
if hashlib.sha256(source).hexdigest()!=packet['source_sha256']:raise ValueError('Installed helper drift')
ns={'__name__':'owner_maintenance','__file__':str(helper)}
exec(compile(source,'<verified-helper>','exec'),ns)
ns['STATE']=root
ns['secure_root'](root)
lock=(root/'active.lock').open('a')
until=time.monotonic()+3
while True:
 try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);break
 except BlockingIOError:
  if time.monotonic()>=until:raise ValueError('Supervisor still active; keep cluster lock')
  time.sleep(.05)

def owned_path(identity):
 ns['validate_request']({**identity,'app_pid':2,'app_start_ticks':1})
 return Path(identity['target_cgroup'])/('chaosgen-fault-'+identity['episode'])

if packet['action']=='cancel':
 identity=packet['identity'];episode=identity['episode'];child=owned_path(identity)
 directory=root/episode
 if directory.is_symlink():raise ValueError('Episode alias denied')
 if (directory/'state.json').exists():
  state=ns['read_json'](directory/'state.json')
  stored={k:v for k,v in state['request'].items() if k not in {'app_pid','app_start_ticks'}}
  if stored!=identity:raise ValueError('Episode identity differs; never unlock')
  if not (directory/'stopped.json').exists():ns['cleanup'](root,episode,'owner_reconcile')
  stopped=ns['read_json'](directory/'stopped.json')
  if stopped['owned_workers_remaining']:raise ValueError('Workers remain')
 elif child.exists():raise ValueError('Unowned/partial fault scope; manual reconciliation required')
 if child.exists():raise ValueError('Owned fault scope remains')
 directory.mkdir(mode=0o700,exist_ok=True)
 # Even a delayed controller cannot arm: run() requires a new episode directory.
 marker={'identity':identity,'reason':'owner_cancelled','maintenance_id':token}
 if (directory/'cancelled.json').exists():
  if ns['read_json'](directory/'cancelled.json')['identity']!=identity:raise ValueError('Cancellation identity differs')
 else:ns['write_json'](directory/'cancelled.json',marker)
 print(json.dumps({'cancelled':True,'episode':episode,'fault_scope_present':False,'barrier_installed':True}))
else:
 if archive.exists() or archive.is_symlink():raise ValueError('Archive exists; no overwrite')
 if helper.parent.is_symlink() or set(p.name for p in helper.parent.iterdir())!={helper.name}:
  raise ValueError('Unexpected helper-directory contents')
 allowed={'state.json','started.json','stopped.json','watch-ready.json','lease.json','lease.lock','cleanup.lock','cancelled.json'}
 entries=list(root.rglob('*'))
 if len(entries)>2000:raise ValueError('Audit tree budget exceeded')
 for path in entries:
  stat=path.lstat()
  if path.is_symlink() or stat.st_uid!=0 or stat.st_mode&0o022:raise ValueError('Audit ownership/alias denied')
  if path.is_dir() and stat.st_mode&0o077:raise ValueError('Audit directory must be private')
  relative=path.relative_to(root)
  if len(relative.parts)>2:raise ValueError('Unexpected audit nesting')
  if len(relative.parts)==1 and path.is_file() and path.name!='active.lock':raise ValueError('Unexpected root file')
  if len(relative.parts)==1 and path.is_dir() and path.name!='identities':
   if str(uuid.UUID(path.name))!=path.name:raise ValueError('Unexpected audit directory')
  if path.is_file():
   if stat.st_size>65536:raise ValueError('Audit file budget exceeded')
   if len(relative.parts)==2 and relative.parts[0]=='identities':
    if path.suffix!='.json' or str(uuid.UUID(path.stem))!=path.stem:raise ValueError('Unexpected identity filename')
   elif len(relative.parts)==2 and path.name not in allowed:raise ValueError('Unexpected episode file')
 for directory in root.iterdir():
  if not directory.is_dir() or directory.name=='identities':continue
  if (directory/'state.json').exists():
   state=ns['read_json'](directory/'state.json')
   identity={k:v for k,v in state['request'].items() if k not in {'app_pid','app_start_ticks'}}
   child=owned_path(identity)
   if not (directory/'stopped.json').exists() or child.exists():raise ValueError('Unreconciled episode')
   if ns['read_json'](directory/'stopped.json')['owned_workers_remaining']:raise ValueError('Owned workers remain')
   if ns['process_alive'](state['supervisor_pid'],state['supervisor_start_ticks']):raise ValueError('Supervisor still exists')
   if (directory/'watch-ready.json').exists():
    watch=ns['read_json'](directory/'watch-ready.json')
    if ns['process_alive'](watch['pid'],watch['start_ticks']):raise ValueError('Watcher still exists')
  elif (directory/'cancelled.json').exists():
   if owned_path(ns['read_json'](directory/'cancelled.json')['identity']).exists():raise ValueError('Cancelled scope exists')
  else:raise ValueError('Incomplete episode; preserve records and investigate')
 root.rename(archive)
 ns['write_json'](archive/'uninstall.json',{'maintenance_id':token,'source_sha256':packet['source_sha256']})
 helper.unlink()
 helper.parent.rmdir()
 print(json.dumps({'uninstalled':True,'archive':str(archive),'helper_removed':True,'audit_deleted':False}))
'''


def node_action(node,action,pin,maintenance_id,identity=None):
    if node not in control.HOSTS:raise ValueError('Worker not allowed')
    packet={'action':action,'source_sha256':pin,'maintenance_id':maintenance_id}
    if identity is not None:packet['identity']=identity
    command='sudo -n python3 -I -S -B -c '+shlex.quote(REMOTE)
    return control.command(['ssh','-T','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes',
                            '-o','ConnectTimeout=2','vagrant@'+control.HOSTS[node],command],payload=packet,timeout=8)


def reconcile(identity,node,pin,output):
    output=Path(output);output.mkdir(parents=True,exist_ok=False)
    held=control.kubectl('get','configmap',control.LOCK,'-o','json')
    expected={'phase':'active','episode':identity['episode'],'worker':node}
    if held.get('data')!=expected:raise ValueError('Lock differs; do not unlock')
    state=control.remote(node,'status','--episode',identity['episode'])
    if state['state']:
        stored={k:v for k,v in state['state']['request'].items() if k not in {'app_pid','app_start_ticks'}}
        if stored!=identity:raise ValueError('Node identity differs; do not stop or unlock')
        if not state['stopped']:control.remote(node,'stop','--episode',identity['episode'])
    barrier=node_action(node,'cancel',pin,str(uuid.uuid4()),identity)
    if (not barrier.get('barrier_installed') or barrier.get('episode')!=identity['episode']
            or barrier.get('fault_scope_present') or not control.workers_clear()):
        raise ValueError('Uncertain cancellation/cleanup; preserve global lock')
    control.release(held,all_workers_clear=True)
    result={'reconciled':True,'episode':identity['episode'],'barrier':barrier,'global_lock_released':True}
    (output/'receipt.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    return result


def uninstall(pin,output):
    output=Path(output);output.mkdir(parents=True,exist_ok=False)
    if not control.workers_clear():raise ValueError('Workers not clear; uninstall denied')
    token=str(uuid.uuid4())
    held=control.claim(token,'k3s-worker1')
    result={'maintenance_id':token,'nodes':{},'global_lock_released':False}
    try:
        if not control.workers_clear():raise ValueError('Worker state changed')
        for node in control.HOSTS:
            receipt=node_action(node,'uninstall',pin,token)
            if not receipt.get('uninstalled'):raise ValueError('Uninstall not confirmed')
            result['nodes'][node]=receipt
            (output/'receipt.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
        control.release(held,all_workers_clear=True)
        result['global_lock_released']=True
    finally:(output/'receipt.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('reconcile','uninstall'))
    parser.add_argument('--identity',type=Path)
    parser.add_argument('--worker',choices=tuple(control.HOSTS))
    parser.add_argument('--expected-source-sha256',required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--execute-approved',action='store_true')
    args=parser.parse_args()
    if len(args.expected_source_sha256)!=64 or any(c not in '0123456789abcdef' for c in args.expected_source_sha256):
        parser.error('Expected SHA256 required')
    if not args.execute_approved:
        print(json.dumps({'action':args.action,'execute':False,'workers':list(control.HOSTS),
                          'helper_pin':args.expected_source_sha256,'audit_policy':'archive, never delete'}));return 0
    if args.action=='reconcile' and (not args.identity or not args.worker):parser.error('Exact identity and worker required')
    try:
        result=(reconcile(json.loads(args.identity.read_bytes()),args.worker,args.expected_source_sha256,args.output)
                if args.action=='reconcile' else uninstall(args.expected_source_sha256,args.output))
        print(json.dumps(result));return 0
    except (OSError,ValueError,KeyError,RuntimeError,subprocess.SubprocessError) as exc:
        failure={'action':args.action,'success':False,'reason':type(exc).__name__+': '+str(exc)[:180],
                 'manual_reconciliation_required':True}
        if args.output.is_dir():
            (args.output/'failure.json').write_text(json.dumps(failure,indent=2)+'\n',encoding='utf-8')
        print(json.dumps(failure));return 2


if __name__=='__main__':raise SystemExit(main())
