[CmdletBinding()]
param(
    [switch]$ExecuteApproved,
    [ValidatePattern('^[0-9a-f]{64}$')][string]$ExpectedSourceSha256
)

$ErrorActionPreference = 'Stop'
$sourcePath = Join-Path $PSScriptRoot 'lab_resource_guard.py'
$sourceBytes = [System.IO.File]::ReadAllBytes($sourcePath)
$sourcePin = (Get-FileHash -LiteralPath $sourcePath -Algorithm SHA256).Hash.ToLowerInvariant()
$workerHosts = @('10.50.1.211', '10.50.1.212')
$plan = [ordered]@{
    gate = 'A'; execute = [bool]$ExecuteApproved; workers = $workerHosts
    source_sha256 = $sourcePin; destination = '/opt/chaosgen-lab/lab_resource_guard.py'
    changes = @('Root-owned helper installation', 'Private helper state and identity directories')
    starts_fault = $false; creates_pods = $false; modifies_application = $false
}
if (-not $ExecuteApproved) { $plan | ConvertTo-Json -Depth 4; exit 0 }
if (-not $ExpectedSourceSha256 -or $sourcePin -ne $ExpectedSourceSha256) {
    throw 'Owner-approved source pin required; source drift stops before any SSH connection.'
}

$installer = @'
import base64,hashlib,json,os,sys
from pathlib import Path
if os.geteuid()!=0:raise SystemExit('Root required')
packet=json.loads(sys.stdin.buffer.read(131073))
if set(packet)!={'code','pin'} or packet['pin']!=sys.argv[1]:raise SystemExit('Packet shape/pin mismatch')
code=base64.b64decode(packet['code'],validate=True)
if not 0<len(code)<=65536 or hashlib.sha256(code).hexdigest()!=packet['pin']:raise SystemExit('Source mismatch')
os.umask(0o077)
for name in ('/opt/chaosgen-lab','/var/lib/chaosgen-lab-resource','/var/lib/chaosgen-lab-resource/identities'):
 path=Path(name)
 if path.is_symlink():raise SystemExit('Directory symlink denied')
 path.mkdir(mode=0o700,exist_ok=True)
 stat=path.stat()
 if stat.st_uid!=0 or stat.st_mode&0o077:raise SystemExit('Existing directory ownership/permissions denied')
destination=Path('/opt/chaosgen-lab/lab_resource_guard.py')
if destination.is_symlink():raise SystemExit('Helper symlink denied')
try:
 fd=os.open(destination,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
except FileExistsError:
 stat=destination.stat()
 if stat.st_uid!=0 or stat.st_mode&0o077 or hashlib.sha256(destination.read_bytes()).hexdigest()!=packet['pin']:
  raise SystemExit('Existing helper differs; never overwrite')
else:
 with os.fdopen(fd,'wb') as handle:handle.write(code);handle.flush();os.fsync(handle.fileno())
print(json.dumps({'helper_installed':True,'sha256':packet['pin'],'fault_started':False,'application_changed':False}))
'@
$encodedInstaller = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($installer))
$packet = @{ code = [Convert]::ToBase64String($sourceBytes); pin = $sourcePin } | ConvertTo-Json -Compress
$remoteCommand = "sudo -n python3 -I -S -B -c `"import base64;exec(base64.b64decode('$encodedInstaller'))`" $sourcePin"
foreach ($workerHost in $workerHosts) {
    $packet | & ssh -T -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=5 "vagrant@$workerHost" $remoteCommand
    if ($LASTEXITCODE -ne 0) { throw "Installation stopped on $workerHost; reconcile partial state before continuing." }
}
