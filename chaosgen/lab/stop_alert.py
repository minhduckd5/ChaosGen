"""Nonblocking, deduplicated local stop dialog; no remote messaging."""
import json
from pathlib import Path
import subprocess
import sys


def show_dialog(evidence):
    if sys.platform == 'win32':
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, 'Gate C stopped. Review the saved session and cleanup evidence: '+str(evidence),
                                         'Gate C stopped', 0x10 | 0x10000)


def notify_stop(directory):
    directory = Path(directory)
    marker = directory/'stop-alert.json'
    try:
        stream = marker.open('x', encoding='utf-8')
    except FileExistsError:
        return False
    with stream:
        status = {'status': 'SESSION_STOPPED', 'dialog': 'NOT_AVAILABLE'}
        if sys.platform == 'win32':
            try:
                child = subprocess.Popen([sys.executable, '-I', '-S', '-B', str(Path(__file__).resolve()), str(directory)],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                status.update(dialog='SPAWNED_NOT_ACKNOWLEDGED', pid=child.pid)
            except OSError as exc:
                status.update(dialog='SPAWN_FAILED', exception_type=type(exc).__name__)
        json.dump(status, stream); stream.write('\n')
    print(json.dumps(status), flush=True)
    return True


if __name__ == '__main__':
    if len(sys.argv) != 2: raise SystemExit(2)
    show_dialog(sys.argv[1])
