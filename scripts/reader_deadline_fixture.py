"""Fixed fabricated children, admitted only by the repository synthetic runner."""
import json
import os
from pathlib import Path
import sys
import time


def main():
    if not sys.flags.isolated or not sys.flags.no_site or len(sys.argv) != 5 or sys.argv[1] != "--fixture-child":
        raise SystemExit("Fixed isolated synthetic child required")
    root = Path(__file__).resolve().parents[1]; run = Path(sys.argv[2]).resolve()
    mode, marker = sys.argv[3], Path(sys.argv[4]).resolve()
    if run.parent != root / "scratch" or not run.name.startswith("repo-synthetic-") or not run.is_dir() or not marker.is_relative_to(run):
        raise SystemExit("Generated synthetic run required")
    if mode not in {"ok", "hang", "flood", "exit", "tree", "descendant", "noinput"}:
        raise SystemExit("Fixed synthetic mode required")
    if mode == "noinput":
        time.sleep(60)
        return 0
    if sys.stdin.buffer.readline(4) != b"GO\n" or len(sys.stdin.buffer.readline(2**20 + 2)) > 2**20 + 1:
        raise SystemExit("Owned supervisor handshake required")
    sys.path.insert(0, str(root))
    from scripts.verify_repository_synthetic import configure_environment
    from tests.synthetic_boundary import SyntheticBoundary
    dependencies = [Path(x).resolve() for x in json.loads(os.environ["REPOSITORY_SYNTHETIC_DEPENDENCIES"])]
    configure_environment(run, dependencies)
    # This fixed driver never uses native atomic_io locks. Install the same
    # Python audit policy directly, avoiding storage/history dependencies on
    # the cold-start path inside the unchanged two-second worker deadline.
    boundary = SyntheticBoundary(root, run, dependencies)
    sys.addaudithook(boundary.hook)
    sys._lab_domain_synthetic_guard = True
    sys._repository_synthetic_guard = True
    sys._repository_synthetic_run = str(run)
    import socket
    try:
        socket.getaddrinfo("synthetic.invalid", 1)
    except PermissionError:
        denied = True
    else:
        raise RuntimeError("Child network denial failed")
    marker.write_text(json.dumps({"pid": os.getpid(), "network_denied": denied}), encoding="utf-8")
    if mode == "tree":
        import subprocess
        child = subprocess.Popen([sys.executable, "-I", "-S", str(Path(__file__).resolve()), "--fixture-child", str(run), "descendant", str(marker.with_suffix(".descendant.json"))],
                                 stdin=subprocess.PIPE, stdout=sys.stdout, stderr=sys.stderr)
        child.stdin.write(b"GO\n\n"); child.stdin.close()
        time.sleep(60)
    elif mode in {"hang", "descendant"}:
        time.sleep(60)
    elif mode == "flood":
        sys.stdout.buffer.write(b"x" * (2**20 + 8192)); sys.stdout.buffer.flush()
    elif mode == "exit":
        sys.stderr.write("SYNTHETIC-SECRET-CANARY"); return 2
    else:
        print('{"synthetic":true}')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
