"""Owner-run, sealed SSH-stdin VM projection. Python standard library only.

Preparation never dispatches SSH or Docker. The remote bootstrap and owned worker
are POSIX-only. Hashes are owner-supplied provenance, not source authentication.
No raw configuration, inspect response, environment or stderr is published.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import selectors
import shlex
import signal
import stat
import struct
import subprocess
import sys
import time

MAX_BYTES = 2**20
SOURCE_LIMIT = 256 * 1024
PACKET_LIMIT = 16384
SECONDS = 10.0
SCHEMA = "lab-domain-vm-operator-projection/2"
SPEC_FIELDS = {"schema", "host", "name", "docker_binary", "docker_sha256", "config_host_path", "config_container_path"}
BINDING_FIELDS = {"run_id", "phase", "challenge", "support_start", "support_end"}
CONTAINER_FORMAT = ('{"id":{{json .Id}},"image_id":{{json .Image}},"mounts":['
                    '{{range $i,$m:=.Mounts}}{{if $i}},{{end}}'
                    '{"source":{{json $m.Source}},"destination":{{json $m.Destination}},'
                    '"type":{{json $m.Type}},"rw":{{$m.RW}}}{{end}}]}')
IMAGE_FORMAT = "{{json .RepoDigests}}"

# Fixed bootstrap is passed as one shell-quoted -c argument by the OWNER. Its
# timer starts before any framing input, independently of local SSH lifetime.
BOOTSTRAP = '''import os,sys,time,selectors,struct,json,hashlib,signal
if os.name != "posix" or sys.version_info < (3,10) or not sys.flags.isolated or not sys.flags.no_site or not sys.dont_write_bytecode or len(sys.argv)!=3:
    raise SystemExit(2)
stop=time.monotonic()+10.0
def interrupt(signum,frame): raise KeyboardInterrupt()
for signum in (signal.SIGALRM,signal.SIGHUP,signal.SIGTERM): signal.signal(signum,interrupt)
signal.setitimer(signal.ITIMER_REAL,10.0)
fd=sys.stdin.fileno(); os.set_blocking(fd,False)
selector=selectors.DefaultSelector(); selector.register(fd,selectors.EVENT_READ)
def read(n):
    data=bytearray()
    while len(data)<n:
        remaining=stop-time.monotonic()
        if remaining<=0 or not selector.select(remaining): raise ValueError("framing timeout")
        chunk=os.read(fd,n-len(data))
        if not chunk: raise ValueError("partial frame")
        data.extend(chunk)
    return bytes(data)
def pairs(items):
    out={}
    for key,value in items:
        if key in out: raise ValueError("duplicate key")
        out[key]=value
    return out
try:
    size=struct.unpack("!I",read(4))[0]
    if not 0<size<=1024: raise ValueError("header limit")
    header=json.loads(read(size),object_pairs_hook=pairs,parse_constant=lambda x: (_ for _ in ()).throw(ValueError("nonfinite")))
    if set(header)!={"schema","source_bytes","packet_bytes","source_sha256","packet_sha256"} or header["schema"]!="lab-domain-vm-stdin-frame/1": raise ValueError("header shape")
    for key,limit in (("source_bytes",262144),("packet_bytes",16384)):
        if type(header[key]) is not int or not 0<header[key]<=limit: raise ValueError("length limit")
    if header["source_sha256"]!=sys.argv[1] or header["packet_sha256"]!=sys.argv[2]: raise ValueError("expected pins")
    source=read(header["source_bytes"]); packet=read(header["packet_bytes"])
    if hashlib.sha256(source).hexdigest()!=sys.argv[1] or hashlib.sha256(packet).hexdigest()!=sys.argv[2]: raise ValueError("content pins")
    remaining=stop-time.monotonic()
    if remaining<=0 or not selector.select(remaining) or os.read(fd,1): raise ValueError("trailing input or absent EOF")
    selector.close()
    scope={"__name__":"_sealed_vm_reader"}
    exec(compile(source,"<owner-pinned-vm-reader>","exec"),scope)
    scope["remote_main"](source,packet,stop)
    signal.setitimer(signal.ITIMER_REAL,0)
except (Exception,KeyboardInterrupt):
    # No input text, paths, raw response or exception messages in failure output.
    try:
        os.set_blocking(2,False); os.write(2,b"VM_READER_REJECTED\\n")
    except OSError: pass
    raise SystemExit(2)
'''

WORKER_LOADER = '''import sys,struct,hashlib,signal,os,time,math
if os.name!="posix" or not sys.flags.isolated or not sys.flags.no_site or not sys.dont_write_bytecode or len(sys.argv)!=3: raise SystemExit(2)
if os.getpgrp()!=os.getpid() or os.getsid(0)!=os.getpid(): raise SystemExit(2)
# Independent fallback even if SSH/bootstrap disappears. This group owns the
# worker and ordinary Docker children; escaped sessions remain an explicit limit.
def terminate(signum,frame): os.killpg(os.getpgrp(),signal.SIGKILL)
signal.signal(signal.SIGHUP,signal.SIG_IGN)
signal.signal(signal.SIGALRM,terminate); signal.signal(signal.SIGTERM,terminate)
remaining=float(sys.argv[2])-time.monotonic()
if not math.isfinite(remaining) or not 0<remaining<=10.0: raise SystemExit(2)
signal.setitimer(signal.ITIMER_REAL,remaining)
def read(n):
    data=sys.stdin.buffer.read(n)
    if len(data)!=n: raise ValueError("partial worker input")
    return data
if read(3)!=b"GO\\n": raise SystemExit(2)
size=struct.unpack("!I",read(4))[0]
if not 0<size<=262144: raise SystemExit(2)
source=read(size)
if hashlib.sha256(source).hexdigest()!=sys.argv[1]: raise SystemExit(2)
size=struct.unpack("!I",read(4))[0]
if not 0<size<=16384: raise SystemExit(2)
packet=read(size)
if sys.stdin.buffer.read(1): raise SystemExit(2)
scope={"__name__":"_sealed_vm_worker"}
exec(compile(source,"<owner-pinned-vm-reader>","exec"),scope)
try:
    value=scope["acquire"](scope["parse"](packet,16384))
    sys.stdout.buffer.write(scope["canonical"](value)); sys.stdout.buffer.flush()
    signal.setitimer(signal.ITIMER_REAL,0)
except Exception:
    raise SystemExit(2)
'''


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def closed(value, fields):
    if not isinstance(value, dict) or set(value) != fields:
        raise ValueError("Closed projection shape required")
    return value


def parse(data, limit=MAX_BYTES):
    if not isinstance(data, bytes) or not 0 < len(data) <= limit:
        raise ValueError("Bounded nonempty JSON required")
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("Duplicate JSON key")
            result[key] = value
        return result
    def nonfinite(value):
        raise ValueError("Nonfinite JSON rejected")
    return json.loads(data.decode("utf-8"), object_pairs_hook=pairs, parse_constant=nonfinite)


def digest(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("Exact SHA256 required")
    return value


def reference(value, config=False):
    if not isinstance(value, str) or len(value) > 512 or any(ord(c) < 32 for c in value):
        raise ValueError("Bounded POSIX reference required")
    path = PurePosixPath(value)
    if not path.is_absolute() or str(path) != value or ".." in path.parts:
        raise ValueError("Exact absolute POSIX reference required")
    if config and (path.suffix not in {".yaml", ".yml", ".json"} or any(
            part.lower().startswith(".env") or part.lower() in {"secrets", ".ssh", ".kube", "backups"} for part in path.parts)):
        raise ValueError("Secret configuration reference rejected")
    return value


def validate_spec(spec):
    closed(spec, SPEC_FIELDS)
    if spec["schema"] != "lab-domain-vm-read-spec/1" or spec["host"] != "10.50.1.220":
        raise ValueError("Fixed VM schema/host required")
    name(spec["name"], 128)
    reference(spec["docker_binary"])
    if PurePosixPath(spec["docker_binary"]).name != "docker":
        raise ValueError("Pinned Docker CLI required")
    digest(spec["docker_sha256"])
    reference(spec["config_host_path"], True); reference(spec["config_container_path"], True)
    return spec


def name(value, limit=64):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0," + str(limit - 1) + "}", value):
        raise ValueError("Bounded identifier required")
    return value


def validate_packet(packet):
    closed(packet, {"spec", "spec_sha256", "binding", "operator_approval"})
    validate_spec(packet["spec"])
    if digest(packet["spec_sha256"]) != sha(canonical(packet["spec"])):
        raise ValueError("Spec content pin mismatch")
    binding = closed(packet["binding"], BINDING_FIELDS)
    for key in ("run_id", "challenge"):
        name(binding[key])
    if binding["phase"] not in {"before", "after"}:
        raise ValueError("Explicit BEFORE/AFTER required")
    for key in ("support_start", "support_end"):
        value = binding[key]
        if type(value) not in {int, float} or not math.isfinite(value) or value <= 0:
            raise ValueError("Finite positive support timestamps required")
    if not 0 < binding["support_end"] - binding["support_start"] <= 7200:
        raise ValueError("Bounded support interval required")
    name(packet["operator_approval"])
    return packet


def code_pins(source):
    if not isinstance(source, bytes) or not 0 < len(source) <= SOURCE_LIMIT:
        raise ValueError("Bounded sealed source required")
    return {"script_sha256": sha(source), "bootstrap_sha256": sha(BOOTSTRAP.encode()),
            "worker_loader_sha256": sha(WORKER_LOADER.encode())}


def frame(source, packet):
    validate_packet(packet)
    payload = canonical(packet)
    if len(payload) > PACKET_LIMIT:
        raise ValueError("Packet limit")
    pins = code_pins(source)
    header = canonical({"schema": "lab-domain-vm-stdin-frame/1", "source_bytes": len(source),
                        "packet_bytes": len(payload), "source_sha256": pins["script_sha256"], "packet_sha256": sha(payload)})
    return struct.pack("!I", len(header)) + header + source + payload


def decode_frame(data, expected_source, expected_packet):
    """Pure framing verifier used in fixtures; bootstrap performs streaming checks."""
    digest(expected_source); digest(expected_packet)
    if not isinstance(data, bytes) or len(data) < 4 or len(data) > SOURCE_LIMIT + PACKET_LIMIT + 1028:
        raise ValueError("Frame byte budget")
    size = struct.unpack("!I", data[:4])[0]
    if not 0 < size <= 1024:
        raise ValueError("Header byte budget")
    header = closed(parse(data[4:4 + size], 1024), {"schema", "source_bytes", "packet_bytes", "source_sha256", "packet_sha256"})
    if header["schema"] != "lab-domain-vm-stdin-frame/1":
        raise ValueError("Frame schema")
    for key, limit in (("source_bytes", SOURCE_LIMIT), ("packet_bytes", PACKET_LIMIT)):
        if type(header[key]) is not int or not 0 < header[key] <= limit:
            raise ValueError("Frame length budget")
    end = 4 + size + header["source_bytes"]
    source, payload = data[4 + size:end], data[end:]
    if len(payload) != header["packet_bytes"] or header["source_sha256"] != expected_source or header["packet_sha256"] != expected_packet or sha(source) != expected_source or sha(payload) != expected_packet:
        raise ValueError("Truncated/tampered/trailing frame")
    return source, validate_packet(parse(payload, PACKET_LIMIT))


def docker_argv(spec, kind, image_id=None):
    validate_spec(spec)
    prefix = [spec["docker_binary"], "--host", "unix:///var/run/docker.sock", "inspect", "--type"]
    if kind == "container":
        return prefix + ["container", "--format", CONTAINER_FORMAT, spec["name"]]
    if kind == "image" and isinstance(image_id, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", image_id):
        return prefix + ["image", "--format", IMAGE_FORMAT, image_id]
    raise ValueError("Fixed inspect kind required")


def snapshot(spec, payload):
    validate_spec(spec)
    raw = closed(parse(payload), {"id", "image_id", "mounts"})
    if not isinstance(raw["id"], str) or not re.fullmatch(r"[0-9a-f]{64}", raw["id"]) or not isinstance(raw["image_id"], str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", raw["image_id"]):
        raise ValueError("Immutable container/image required")
    if not isinstance(raw["mounts"], list) or not 0 < len(raw["mounts"]) <= 64:
        raise ValueError("Mount budget")
    matched = []
    for mount in raw["mounts"]:
        closed(mount, {"source", "destination", "type", "rw"})
        if type(mount["rw"]) is not bool:
            raise ValueError("Boolean mount access required")
        reference(mount["source"]); reference(mount["destination"])
        if mount["destination"] == spec["config_container_path"]:
            matched.append(mount)
    if matched != [{"source": spec["config_host_path"], "destination": spec["config_container_path"], "type": "bind", "rw": False}]:
        raise ValueError("Exact read-only bind mount required")
    return {"container_id": raw["id"], "image_id": raw["image_id"], "mount": matched[0]}


def projection(spec, before, after, image, configuration):
    left, right = snapshot(spec, before), snapshot(spec, after)
    if left != right:
        raise ValueError("Container/image/mount drift")
    repos = parse(image)
    if not isinstance(repos, list) or not 0 < len(repos) <= 32:
        raise ValueError("Repository digest budget")
    values = set()
    for value in repos:
        if not isinstance(value, str) or len(value) > 512 or not re.fullmatch(r"[A-Za-z0-9._:/-]+@sha256:[0-9a-f]{64}", value):
            raise ValueError("Immutable repository digest required")
        values.add(value.split("@", 1)[1])
    if len(values) != 1 or not isinstance(configuration, bytes) or not 0 < len(configuration) <= MAX_BYTES:
        raise ValueError("Unambiguous image/bounded configuration required")
    return {"host": spec["host"], "name": spec["name"], "container_id": left["container_id"],
            "image_digest": next(iter(values)), "configuration_sha256": sha(configuration)}


def no_live():
    if getattr(sys, "_repository_synthetic_guard", False):
        raise PermissionError("Actual VM/SSH runtime forbidden in synthetic harness")
    if os.name != "posix" or sys.version_info < (3, 10) or not sys.flags.isolated or not sys.flags.no_site or not sys.dont_write_bytecode:
        raise PermissionError("Owner-run POSIX Python 3.10+ with -I -S -B required")


def read_regular(path, limit):
    """Walk absolute path through directory fds: reject symlinks at every level."""
    no_live(); reference(path)
    parts = PurePosixPath(path).parts[1:]
    directory = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts[:-1]:
            following = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory); directory = following
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        try:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= limit:
                raise ValueError("Bounded regular local file required")
            pieces = bytearray()
            while len(pieces) <= limit:
                chunk = os.read(fd, min(65536, limit + 1 - len(pieces)))
                if not chunk:
                    break
                pieces.extend(chunk)
            after = os.fstat(fd)
            if len(pieces) != before.st_size or len(pieces) > limit or (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                raise ValueError("Local file changed or exceeded budget")
            return bytes(pieces)
        finally:
            os.close(fd)
    finally:
        os.close(directory)


def command(argv):
    """Only called inside the owned worker group, under the remote supervisor."""
    no_live()
    with subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          env={"PATH": "/usr/bin:/bin", "LANG": "C", "HOME": "/nonexistent"}, shell=False) as child:
        data = child.stdout.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES or child.wait() != 0:
            raise ValueError("Fixed inspect failed or exceeded byte budget")
        return data


def acquire(packet, *, process=None, file_read=None, clock=time.time):
    validate_packet(packet)
    if process is None or file_read is None:
        no_live()
    process = process or command; file_read = file_read or read_regular
    spec = packet["spec"]; start = clock()
    binary = file_read(spec["docker_binary"], 128 * MAX_BYTES)
    if sha(binary) != spec["docker_sha256"]:
        raise ValueError("Docker binary pin mismatch")
    before = process(docker_argv(spec, "container")); identity = snapshot(spec, before)
    first = file_read(spec["config_host_path"], MAX_BYTES)
    image = process(docker_argv(spec, "image", identity["image_id"]))
    second = file_read(spec["config_host_path"], MAX_BYTES)
    after = process(docker_argv(spec, "container"))
    if first != second or sha(file_read(spec["docker_binary"], 128 * MAX_BYTES)) != spec["docker_sha256"]:
        raise ValueError("Configuration/binary drift")
    value = projection(spec, before, after, image, first)
    end = clock(); binding = packet["binding"]
    if not binding["support_start"] <= start <= end <= binding["support_end"]:
        raise ValueError("Acquisition outside support")
    total = sum(len(x) for x in (before, first, image, second, after))
    if not 0 < total <= 5 * MAX_BYTES:
        raise ValueError("VM raw read budget")
    return {"projection": value, "raw_bytes": total, "started_at": start, "ended_at": end}


def cleanup_group(child, *, clock=time.monotonic):
    try:
        os.killpg(child.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    child.wait(timeout=1)
    stop = clock() + 1
    while True:
        try:
            os.killpg(child.pid, 0)
        except ProcessLookupError:
            return True
        if clock() >= stop:
            raise ValueError("Owned process group not proven empty")
        time.sleep(0.01)


def supervised_worker(source, payload, stop):
    no_live()
    input_bytes = b"GO\n" + struct.pack("!I", len(source)) + source + struct.pack("!I", len(payload)) + payload
    begun = time.monotonic(); output = bytearray(); errors = bytearray()
    child = subprocess.Popen([sys.executable, "-I", "-S", "-B", "-c", WORKER_LOADER, sha(source), str(stop)],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             start_new_session=True, env={"PATH": "/usr/bin:/bin", "LANG": "C", "HOME": "/nonexistent"}, shell=False)
    with selectors.DefaultSelector() as selector:
        for stream, mode, label in ((child.stdin, selectors.EVENT_WRITE, "input"), (child.stdout, selectors.EVENT_READ, "output"), (child.stderr, selectors.EVENT_READ, "error")):
            os.set_blocking(stream.fileno(), False); selector.register(stream, mode, label)
        sent = 0
        try:
            while selector.get_map():
                remaining = stop - time.monotonic()
                if remaining <= 0:
                    raise ValueError("Remote independent deadline")
                for key, _ in selector.select(min(remaining, 0.05)):
                    if key.data == "input":
                        sent += os.write(key.fd, input_bytes[sent:sent + 65536])
                        if sent == len(input_bytes):
                            selector.unregister(key.fileobj); key.fileobj.close()
                    else:
                        data = os.read(key.fd, 65536)
                        if not data:
                            selector.unregister(key.fileobj); key.fileobj.close(); continue
                        target, maximum = (output, MAX_BYTES) if key.data == "output" else (errors, 65536)
                        if len(target) + len(data) > maximum:
                            raise ValueError("Remote output budget")
                        target.extend(data)
            # WNOWAIT observes exit without releasing the PID before group kill.
            # A missing Linux waitid capability fails closed, rather than risking
            # killing a reused PID/process group after wait() reaps the worker.
            while True:
                status = os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
                if status is not None:
                    if status.si_code != os.CLD_EXITED or status.si_status != 0:
                        raise ValueError("Owned worker failed")
                    break
                if time.monotonic() >= stop:
                    raise ValueError("Owned worker exit deadline")
                time.sleep(0.01)
        finally:
            try:
                cleanup_group(child)
            finally:
                for stream in (child.stdin, child.stdout, child.stderr):
                    stream.close()
    elapsed = time.monotonic() - begun
    return bytes(output), {"elapsed_seconds": elapsed, "deadline_seconds": SECONDS, "pid": child.pid,
                           "reaped": True, "owned_tree_cleanup": True, "stdout_bytes": len(output), "stderr_bytes": len(errors), "mechanism": "owned_process_group"}


def document(packet, source, result, evidence, elapsed):
    validate_packet(packet)
    closed(result, {"projection", "raw_bytes", "started_at", "ended_at"})
    if type(elapsed) not in {int, float} or not math.isfinite(elapsed) or not 0 <= elapsed <= SECONDS:
        raise ValueError("End-to-end remote deadline rejected")
    return {"schema": SCHEMA, "provenance": "operator_supplied_projection", "spec_sha256": packet["spec_sha256"],
            "source_code": code_pins(source), "delivery": "ssh_stdin", **packet["binding"], "operator_approval": packet["operator_approval"],
            **result, "deadline": evidence, "remote_elapsed_seconds": elapsed,
            "python_version": list(sys.version_info[:3]), "isolated": bool(sys.flags.isolated), "no_site": bool(sys.flags.no_site),
            "no_bytecode": bool(sys.dont_write_bytecode),
            "effective_loaded_config_verified": False, "source_independently_authenticated": False, "capture_authorized": False, "scoring_allowed": False}


def publish_fd(fd, data, stop):
    """Bound remote stdout backpressure; only a complete pinned JSON is accepted."""
    os.set_blocking(fd, False)
    with selectors.DefaultSelector() as selector:
        selector.register(fd, selectors.EVENT_WRITE)
        sent = 0
        while sent < len(data):
            remaining = stop - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                raise ValueError("Output deadline/disconnect")
            sent += os.write(fd, data[sent:sent + 65536])


def remote_main(source, payload, stop):
    no_live()
    packet = validate_packet(parse(payload, PACKET_LIMIT))
    response, evidence = supervised_worker(source, payload, stop)
    result = parse(response)
    value = document(packet, source, result, evidence, SECONDS - (stop - time.monotonic()))
    publish_fd(sys.stdout.fileno(), canonical(value), stop)


def prepare(source, packet, *, python="/usr/bin/python3"):
    """Pure owner handoff. No credentials, network, SSH dispatch or VM reads."""
    reference(python)
    if PurePosixPath(python).name not in {"python3", "python3.10", "python3.11", "python3.12", "python3.13", "python3.14"}:
        raise ValueError("Explicit supported Python executable required")
    sealed = frame(source, packet); payload_sha = sha(canonical(packet)); pins = code_pins(source)
    remote = " ".join(shlex.quote(x) for x in [python, "-I", "-S", "-B", "-c", BOOTSTRAP, pins["script_sha256"], payload_sha])
    argv = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ClearAllForwardings=yes",
            "-o", "ForwardAgent=no", "-o", "RequestTTY=no", "-o", "ConnectTimeout=10", "-o", "ControlMaster=no",
            "-o", "ControlPath=none", "-o", "PermitLocalCommand=no", "-o", "ProxyCommand=none", "-o", "ProxyJump=none",
            "-o", "RemoteCommand=none", "10.50.1.220", remote]
    return sealed, {"schema": "lab-domain-vm-stdin-handoff/1", "source_code": pins, "packet_sha256": payload_sha,
                    "frame_sha256": sha(sealed), "frame_bytes": len(sealed), "ssh_argv": argv,
                    "execution_authorized": False, "source_independently_authenticated": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument("--spec-sha256", required=True)
    parser.add_argument("--binding", type=Path, required=True)
    parser.add_argument("--binding-sha256", required=True)
    parser.add_argument("--operator-approval", required=True)
    parser.add_argument("--source-sha256", required=True)
    parser.add_argument("--output-directory", type=Path, required=True)
    parser.add_argument("--python", default="/usr/bin/python3")
    args = parser.parse_args()
    def pinned(path, expected, limit):
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
        if len(data) > limit or sha(data) != digest(expected):
            raise ValueError("Owner input pin/budget mismatch")
        return data
    source = pinned(Path(__file__), args.source_sha256, SOURCE_LIMIT)
    spec = parse(pinned(args.spec, args.spec_sha256, PACKET_LIMIT), PACKET_LIMIT)
    binding = parse(pinned(args.binding, args.binding_sha256, PACKET_LIMIT), PACKET_LIMIT)
    packet = {"spec": spec, "spec_sha256": sha(canonical(spec)), "binding": binding, "operator_approval": args.operator_approval}
    sealed, handoff = prepare(source, packet, python=args.python)
    # Exclusive directory creation burns a partial attempt, never overwrites.
    args.output_directory.mkdir(parents=False, exist_ok=False)
    try:
        for filename, data in (("stdin.frame", sealed), ("handoff.json", canonical(handoff))):
            with (args.output_directory / filename).open("xb") as stream:
                stream.write(data)
    except OSError:
        with (args.output_directory / "failure.json").open("xb") as stream:
            stream.write(canonical({"status": "failed", "execution_authorized": False}))
        raise
    print(canonical({"status": "prepared_only", "handoff_sha256": sha(canonical(handoff)), "execution_authorized": False}).decode(), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
