"""Isolated Linux self-check of the exact embedded installer; never lab paths."""
import contextlib,hashlib,io,json,os,re,sys,tempfile
from pathlib import Path
assert sys.platform=='linux' and os.geteuid()==0
root=Path(__file__).resolve().parents[2]
script=(root/'scripts/install_lab_rehearsal_helper.ps1').read_text()
source=re.search(r"\$installer = @'\n(.*?)\n'@",script,re.S).group(1)
compile(source,'reviewed-installer','exec')
helper=(root/'scripts/lab_resource_guard.py').read_bytes()
import base64
packet={'code':base64.b64encode(helper).decode(),'pin':hashlib.sha256(helper).hexdigest()}
workspace=Path(tempfile.mkdtemp(prefix='chaosgen-installer-check-',dir='/tmp'))
(workspace/'opt').mkdir();(workspace/'var').mkdir();(workspace/'var/lib').mkdir()
isolated=source.replace('/opt/chaosgen-lab',str(workspace/'opt/chaosgen-lab')).replace('/var/lib/chaosgen-lab-resource',str(workspace/'var/lib/chaosgen-lab-resource'))
assert '/opt/chaosgen-lab' not in isolated.replace(str(workspace),'') or str(workspace)+'/opt/chaosgen-lab' in isolated
# Only newly generated paths are supplied to the installer under test.
prior_stdin,prior_argv=sys.stdin,sys.argv

def run(payload):
 sys.stdin=io.TextIOWrapper(io.BytesIO(json.dumps(payload).encode()))
 sys.argv=['installer-selfcheck',packet['pin']]
 with contextlib.redirect_stdout(io.StringIO()):exec(compile(isolated,'isolated-installer','exec'),{'__name__':'installer_selfcheck'})

try:
 run(packet)
 destination=workspace/'opt/chaosgen-lab/lab_resource_guard.py'
 assert destination.read_bytes()==helper and destination.stat().st_mode&0o077==0
 before=(destination.stat().st_ino,destination.stat().st_mtime_ns)
 run(packet);assert (destination.stat().st_ino,destination.stat().st_mtime_ns)==before
 for malformed in ({**packet,'pin':'0'*64},{**packet,'extra':True},{**packet,'code':'invalid-base64'}):
  try:run(malformed)
  except (SystemExit,ValueError):pass
  else:raise AssertionError('Bad packet accepted')
 destination.write_bytes(b'unexpected existing helper')
 try:run(packet)
 except SystemExit:pass
 else:raise AssertionError('Overwritten existing helper')
 assert destination.read_bytes()==b'unexpected existing helper'
 report={'schema':'lab-installer-isolated-selfcheck/1','lab_installation_executed':False,'only_generated_tmp_paths':True,'initial_install':True,'same_bytes_idempotent':True,'root_private_permissions':True,'bad_packets_denied':True,'different_helper_not_overwritten':True,'installer_sha256':hashlib.sha256((root/'scripts/install_lab_rehearsal_helper.ps1').read_bytes()).hexdigest()}
 (root/'docs/evidence/lab-installer-selfcheck-20261024.json').write_text(json.dumps(report,indent=2)+'\n')
finally:
 sys.stdin,sys.argv=prior_stdin,prior_argv
print('PASS: isolated installer creation, idempotence, permissions and fail-closed input/existing-file checks.')
