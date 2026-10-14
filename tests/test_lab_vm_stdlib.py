"""Fabricated VM bytes only. Never dispatches SSH, Docker or the remote reader."""
import ast
import builtins
from pathlib import Path
import struct
import sys
from types import SimpleNamespace

import pytest

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion import lab_domain_vm_reader as v
from scripts import read_lab_vm_metadata_stdlib as x
from tests.test_lab_vm_metadata import vm_fixture


def packet_fixture():
    spec, raw = vm_fixture()
    spec["docker_sha256"] = x.sha(b"invented-docker-binary")
    packet = {"spec": spec, "spec_sha256": b.digest(spec), "operator_approval": "synthetic-owner",
              "binding": {"run_id": "A1", "phase": "before", "challenge": "invented-challenge", "support_start": 100, "support_end": 200}}
    return packet, raw


def source_bytes():
    return Path(x.__file__).read_bytes()


def execute_fixture(program, modules):
    """Closed module injection, leaving os.name and the suite import hook intact."""
    imports = {key: sys.modules[key] for key in ("os", "sys", "time", "selectors", "struct", "json", "hashlib", "signal", "math", "builtins")}
    imports.update(modules)
    def imported(name, globals=None, locals=None, fromlist=(), level=0):
        if level or name not in imports:
            raise AssertionError("Only named stdlib fixture modules are admitted")
        return imports[name]
    namespace = {"__builtins__": {**vars(builtins), "__import__": imported}}
    exec(compile(program, "<sealed-stdlib-fixture>", "exec"), namespace)


def test_standalone_and_both_sealed_programs_import_only_stdlib():
    for source in (source_bytes(), x.BOOTSTRAP, x.WORKER_LOADER):
        tree = ast.parse(source)
        names = {node.module.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}
        names.update(alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names)
        assert names <= sys.stdlib_module_names | {"__future__"}
    assert "chaosgen" not in source_bytes().decode()


def test_sealed_handoff_roundtrip_binds_actual_source_and_payload_without_dispatch():
    packet, _ = packet_fixture(); source = source_bytes()
    framed, handoff = x.prepare(source, packet)
    assert x.decode_frame(framed, x.sha(source), x.sha(x.canonical(packet))) == (source, packet)
    assert handoff["frame_sha256"] == x.sha(framed)
    assert handoff["source_code"]["script_sha256"] == x.sha(source)
    assert handoff["execution_authorized"] is False
    argv = handoff["ssh_argv"]
    assert argv[-2] == "10.50.1.220" and "StrictHostKeyChecking=yes" in argv and "ForwardAgent=no" in argv and "-T" in argv
    import shlex
    decoded = shlex.split(argv[-1])
    assert decoded == ["/usr/bin/python3", "-I", "-S", "-B", "-c", x.BOOTSTRAP, x.sha(source), x.sha(x.canonical(packet))]


@pytest.mark.parametrize("case", ["header-large", "zero-header", "truncated", "trailing", "source-tamper", "payload-tamper", "source-pin", "payload-pin", "source-length", "packet-length", "schema", "duplicate"])
def test_frame_rejects_partial_extra_replayed_or_republished_bytes(case):
    packet, _ = packet_fixture(); source = source_bytes(); data = x.frame(source, packet)
    left, right = x.sha(source), x.sha(x.canonical(packet))
    if case == "header-large": data = struct.pack("!I", 1025) + data[4:]
    elif case == "zero-header": data = b"\0\0\0\0" + data[4:]
    elif case == "truncated": data = data[:-1]
    elif case == "trailing": data += b"x"
    elif case == "source-tamper": data = data.replace(b"Owner-run", b"Alter-run", 1)
    elif case == "payload-tamper": data = data.replace(b"invented-challenge", b"altered--challenge")
    elif case == "source-pin": left = "a" * 64
    elif case == "payload-pin": right = "b" * 64
    else:
        size = struct.unpack("!I", data[:4])[0]; header = x.parse(data[4:4 + size]); tail = data[4 + size:]
        if case == "source-length": header["source_bytes"] = True
        elif case == "packet-length": header["packet_bytes"] = x.PACKET_LIMIT + 1
        elif case == "schema": header["schema"] = "unknown"
        raw_header = x.canonical(header)
        if case == "duplicate": raw_header = raw_header[:-1] + b',"schema":"lab-domain-vm-stdin-frame/1"}'
        data = struct.pack("!I", len(raw_header)) + raw_header + tail
    with pytest.raises(ValueError): x.decode_frame(data, left, right)


@pytest.mark.parametrize("data", [b'{"x":1,"x":2}', b'{"x":NaN}', b'{"x":Infinity}', b'{"x":-Infinity}', b"", b"x" * (2**20 + 1)],
                         ids=["duplicate", "nan", "infinity", "negative-infinity", "empty", "oversize"])
def test_json_ambiguity_nonfinite_and_oversize_denied(data):
    with pytest.raises(ValueError): x.parse(data)


@pytest.mark.parametrize("key,value", [("host", "10.50.1.211"), ("name", "--all"), ("docker_binary", "/usr/bin/bash"),
    ("config_host_path", "/secrets/config.yaml"), ("config_host_path", "/srv/../config.yaml"), ("config_host_path", "/srv/.env.yaml"),
    ("docker_sha256", "tag"), ("config_container_path", "relative.yaml")])
def test_standalone_scope_does_not_expand_old_vm_allowlist(key, value):
    packet, _ = packet_fixture(); packet["spec"][key] = value; packet["spec_sha256"] = b.digest(packet["spec"])
    with pytest.raises(ValueError): x.validate_packet(packet)


@pytest.mark.parametrize("case", ["extra", "wrong-spec-pin", "phase", "challenge-shell", "negative-start", "nan-end", "bool-start", "reversed", "long-window"])
def test_binding_and_permission_reference_are_closed(case):
    packet, _ = packet_fixture()
    if case == "extra": packet["credentials"] = "invented-secret-canary"
    elif case == "wrong-spec-pin": packet["spec_sha256"] = "a" * 64
    elif case == "phase": packet["binding"]["phase"] = "fault"
    elif case == "challenge-shell": packet["binding"]["challenge"] = "$(touch injected)"
    elif case == "negative-start": packet["binding"]["support_start"] = -1
    elif case == "nan-end": packet["binding"]["support_end"] = float("nan")
    elif case == "bool-start": packet["binding"]["support_start"] = True
    elif case == "reversed": packet["binding"]["support_start"] = 300
    else: packet["binding"]["support_end"] = 8000
    with pytest.raises(ValueError): x.validate_packet(packet)


def fake_acquire(packet, raw, *, mutate=None):
    commands = []; reads = []; moments = iter([120, 121])
    def process(argv):
        commands.append(argv)
        key = "before" if len(commands) == 1 else "image" if len(commands) == 2 else "after"
        return b.canonical(raw[key])
    def read(path, limit):
        reads.append((path, limit))
        if path == packet["spec"]["docker_binary"]:
            return b"invented-docker-binary"
        return raw["configuration"].encode() + (b"changed" if mutate == "config" and len(reads) == 3 else b"")
    return x.acquire(packet, process=process, file_read=read, clock=lambda: next(moments)), commands, reads


def test_fixed_read_pipeline_matches_v1_projection_and_removes_raw_canary():
    packet, raw = packet_fixture()
    result, commands, reads = fake_acquire(packet, raw)
    assert result["projection"] == v.fixture_document(packet["spec"], raw)["projection"]
    assert b"DO-NOT-RETAIN" not in x.canonical(result)
    assert len(commands) == 3 and len(reads) == 4
    assert all(command[1:3] == ["--host", "unix:///var/run/docker.sock"] for command in commands)
    assert commands[1][-1] == raw["before"]["image_id"] and all(".Env" not in arg for command in commands for arg in command)


@pytest.mark.parametrize("case", ["configuration", "container", "image", "mount-write", "tag", "ambiguous", "binary"])
def test_reject_drift_and_nonimmutable_identity_with_fabricated_io(case):
    packet, raw = packet_fixture()
    if case == "container": raw["after"]["id"] = "e" * 64
    elif case == "image": raw["after"]["image_id"] = "sha256:" + "e" * 64
    elif case == "mount-write": raw["before"]["mounts"][0]["rw"] = True
    elif case == "tag": raw["image"] = ["otel/collector:0.111.0"]
    elif case == "ambiguous": raw["image"].append("otel/collector@sha256:" + "f" * 64)
    elif case == "binary": packet["spec"]["docker_sha256"] = "a" * 64; packet["spec_sha256"] = b.digest(packet["spec"])
    with pytest.raises(ValueError): fake_acquire(packet, raw, mutate="config" if case == "configuration" else None)


def test_real_reader_branches_remain_denied_under_the_synthetic_guard():
    packet, _ = packet_fixture()
    for operation in (lambda: x.acquire(packet), lambda: x.command(["docker"]),
                      lambda: x.read_regular("/srv/config.yaml", 100), lambda: x.remote_main(source_bytes(), b.canonical(packet), 999),
                      lambda: x.supervised_worker(source_bytes(), b.canonical(packet), 999)):
        with pytest.raises(PermissionError, match="forbidden"): operation()


def test_owner_prepare_is_exclusive_and_can_run_with_no_third_party_imports(tmp_path, monkeypatch):
    packet, _ = packet_fixture(); spec = tmp_path / "spec.json"; binding = tmp_path / "binding.json"
    spec.write_bytes(b.canonical(packet["spec"])); binding.write_bytes(b.canonical(packet["binding"]))
    output = tmp_path / "handoff"
    monkeypatch.setattr(sys, "argv", ["reader", "--spec", str(spec), "--spec-sha256", b.file_digest(spec),
        "--binding", str(binding), "--binding-sha256", b.file_digest(binding), "--operator-approval", "synthetic-owner",
        "--source-sha256", x.sha(source_bytes()), "--output-directory", str(output)])
    assert x.main() == 0
    handoff = x.parse((output / "handoff.json").read_bytes())
    assert handoff["execution_authorized"] is False
    with pytest.raises(FileExistsError): x.main()


def bootstrap_fixture(monkeypatch, data, source, payload, *, ready=True, fail_write=False):
    """Run exact framing bootstrap against invented descriptors, never subprocess."""
    position = 0; stderr = []
    class Selector:
        def register(self, fd, events): pass
        def select(self, remaining): return [(None, None)] if ready else []
        def close(self): pass
    def read(fd, count):
        nonlocal position
        assert fd == 12345
        chunk = data[position:position + min(count, 7)]; position += len(chunk)
        return chunk
    def write(fd, data):
        if fail_write: raise BrokenPipeError()
        stderr.append(data); return len(data)
    monkeypatch.setattr(builtins, "VM_STDIN_FIXTURE", None, raising=False)
    modules = {"sys": SimpleNamespace(argv=["-c", x.sha(source), x.sha(payload)], version_info=sys.version_info,
                    flags=SimpleNamespace(isolated=True, no_site=True), dont_write_bytecode=True, stdin=SimpleNamespace(fileno=lambda: 12345)),
               "os": SimpleNamespace(name="posix", set_blocking=lambda *args: None, read=read, write=write),
               "selectors": SimpleNamespace(DefaultSelector=Selector, EVENT_READ=1),
               "signal": SimpleNamespace(SIGALRM=14, SIGHUP=1, SIGTERM=15, ITIMER_REAL=0,
                                         signal=lambda *args: None, setitimer=lambda *args: None)}
    return stderr, modules


def test_exact_bootstrap_consumes_short_reads_and_requires_eof_before_exec(monkeypatch):
    packet, _ = packet_fixture()
    source = b"def remote_main(source,payload,stop):\n import builtins\n builtins.VM_STDIN_FIXTURE=(source,payload,stop)\n"
    payload = x.canonical(packet); data = x.frame(source, packet)
    with monkeypatch.context() as patch:
        stderr, modules = bootstrap_fixture(patch, data, source, payload)
        execute_fixture(x.BOOTSTRAP, modules)
        assert builtins.VM_STDIN_FIXTURE[:2] == (source, payload) and not stderr


@pytest.mark.parametrize("case", ["partial", "trailing", "unready", "wrong-source", "stderr-disconnect"])
def test_exact_bootstrap_failures_never_exec_and_only_emit_sanitized_marker(monkeypatch, case):
    packet, _ = packet_fixture(); source = b"raise RuntimeError('DO-NOT-RETAIN')\n"; payload = x.canonical(packet); data = x.frame(source, packet)
    if case == "partial": data = data[:-1]
    elif case == "trailing": data += b"x"
    elif case == "wrong-source": data = data.replace(b"DO-NOT-RETAIN", b"TAMPERED----")
    with monkeypatch.context() as patch:
        stderr, modules = bootstrap_fixture(patch, data, source, payload, ready=case != "unready", fail_write=case == "stderr-disconnect")
        with pytest.raises(SystemExit) as error: execute_fixture(x.BOOTSTRAP, modules)
        assert error.value.code == 2 and builtins.VM_STDIN_FIXTURE is None
        assert not stderr or stderr == [b"VM_READER_REJECTED\n"]


def test_remote_doc_never_claims_full_repository_executed_on_vm():
    packet, raw = packet_fixture(); result, _, _ = fake_acquire(packet, raw)
    evidence = {"elapsed_seconds": 0.1, "deadline_seconds": 10, "pid": 123, "reaped": True, "owned_tree_cleanup": True,
                "stdout_bytes": len(b.canonical(result)), "stderr_bytes": 0, "mechanism": "owned_process_group"}
    doc = x.document(packet, source_bytes(), result, evidence, 0.2)
    assert doc["schema"] == x.SCHEMA and "code_sha256" not in doc
    assert doc["source_code"] == x.code_pins(source_bytes())
    assert all(doc[key] is False for key in ("capture_authorized", "scoring_allowed", "effective_loaded_config_verified", "source_independently_authenticated"))
    with pytest.raises(ValueError): x.document(packet, source_bytes(), result, evidence, 10.01)


@pytest.mark.parametrize("case", ["ok", "partial-write", "hang", "flood", "error-flood", "nonzero", "broken-input", "group-not-empty"])
def test_remote_supervisor_control_flow_uses_only_fabricated_process_and_fds(monkeypatch, case):
    """POSIX control logic only; this is NOT a Linux containment measurement."""
    packet, _ = packet_fixture(); payload = b.canonical(packet); source = source_bytes()
    class Stream:
        def __init__(self, fd): self.fd = fd; self.closed = False
        def fileno(self): return self.fd
        def close(self): self.closed = True
    child = SimpleNamespace(pid=123, stdin=Stream(101), stdout=Stream(102), stderr=Stream(103))
    streams = {}; cleaned = []; written = bytearray(); moments = [0.0]; counts = {102: 0, 103: 0}
    def monotonic():
        moments[0] += 0.001 if case == "partial-write" else 0.02; return moments[0]
    class Selector:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def register(self, stream, mode, label): streams[stream.fd] = SimpleNamespace(fd=stream.fd, fileobj=stream, data=label)
        def unregister(self, stream): del streams[stream.fd]
        def get_map(self): return streams
        def select(self, remaining):
            if case == "hang": return []
            return [(value, None) for value in list(streams.values())]
    def popen(argv, **kwargs):
        assert argv == [sys.executable, "-I", "-S", "-B", "-c", x.WORKER_LOADER, x.sha(source), "10"]
        assert kwargs["start_new_session"] is True and kwargs["shell"] is False
        assert kwargs["env"] == {"PATH": "/usr/bin:/bin", "LANG": "C", "HOME": "/nonexistent"}
        return child
    def write(fd, data):
        assert fd == 101
        if case == "broken-input": raise BrokenPipeError()
        count = min(len(data), 31 if case == "partial-write" else 65536); written.extend(data[:count]); return count
    def read(fd, limit):
        assert fd in counts
        counts[fd] += 1
        if (case == "flood" and fd == 102) or (case == "error-flood" and fd == 103): return b"x" * limit
        return b'{"synthetic":true}' if fd == 102 and counts[fd] == 1 else b""
    def cleanup(value):
        assert value is child; cleaned.append(value.pid)
        if case == "group-not-empty": raise ValueError("Owned process group not proven empty")
        return True
    with monkeypatch.context() as patch:
        patch.setattr(x, "no_live", lambda: None)
        patch.setattr(x.subprocess, "Popen", popen)
        patch.setattr(x.selectors, "DefaultSelector", Selector)
        patch.setattr(x.os, "set_blocking", lambda fd, mode: None)
        patch.setattr(x.os, "write", write); patch.setattr(x.os, "read", read)
        patch.setattr(x.os, "waitid", lambda *args: SimpleNamespace(si_code=1, si_status=2 if case == "nonzero" else 0), raising=False)
        for name, value in (("P_PID", 1), ("WEXITED", 4), ("WNOHANG", 1), ("WNOWAIT", 16777216), ("CLD_EXITED", 1)):
            patch.setattr(x.os, name, value, raising=False)
        patch.setattr(x.time, "monotonic", monotonic); patch.setattr(x, "cleanup_group", cleanup)
        if case in {"ok", "partial-write"}:
            value, evidence = x.supervised_worker(source, payload, 10)
            assert value == b'{"synthetic":true}' and evidence["reaped"] and evidence["owned_tree_cleanup"]
            expected = b"GO\n" + struct.pack("!I", len(source)) + source + struct.pack("!I", len(payload)) + payload
            assert written == expected
        else:
            with pytest.raises((ValueError, BrokenPipeError)): x.supervised_worker(source, payload, 10)
        assert cleaned == [123] and all(stream.closed for stream in (child.stdin, child.stdout, child.stderr))


@pytest.mark.parametrize("case", ["ok", "backpressure", "disconnect"])
def test_publication_has_its_own_remaining_deadline(monkeypatch, case):
    moments = [0.0]; written = bytearray()
    class Selector:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def register(self, fd, event): assert fd == 123
        def select(self, timeout): return [] if case == "backpressure" else [(None, None)]
    def write(fd, data):
        if case == "disconnect": raise BrokenPipeError()
        written.extend(data[:3]); return min(3, len(data))
    def clock(): moments[0] += 0.01; return moments[0]
    monkeypatch.setattr(x.selectors, "DefaultSelector", Selector)
    monkeypatch.setattr(x.os, "set_blocking", lambda fd, mode: None)
    monkeypatch.setattr(x.os, "write", write); monkeypatch.setattr(x.time, "monotonic", clock)
    if case == "ok":
        x.publish_fd(123, b"invented-output", 10); assert written == b"invented-output"
    else:
        with pytest.raises((ValueError, BrokenPipeError)): x.publish_fd(123, b"invented-output", 10)


@pytest.mark.parametrize("case", ["ok", "wrong-group", "expired", "long-deadline", "wrong-source", "partial", "trailing"])
def test_exact_worker_loader_arms_remaining_timer_before_reading_sealed_input(monkeypatch, case):
    import io
    source = (b"import json\ndef parse(data,limit): return json.loads(data)\n"
              b"def acquire(packet): return {'synthetic': True}\n"
              b"def canonical(value): return json.dumps(value).encode()\n")
    payload = b'{"invented":true}'
    data = b"GO\n" + struct.pack("!I", len(source)) + source + struct.pack("!I", len(payload)) + payload
    if case == "partial": data = data[:-1]
    elif case == "trailing": data += b"x"
    output = io.BytesIO(); handlers = {}; alarms = []
    with monkeypatch.context() as patch:
        stop = "99" if case == "expired" else "111" if case == "long-deadline" else "105"
        fake_os = SimpleNamespace(name="posix", getpid=lambda: 123, getsid=lambda pid: 123, getpgrp=lambda: 124 if case == "wrong-group" else 123)
        fake_signal = SimpleNamespace(SIGALRM=14, SIGHUP=1, SIGTERM=15, SIGKILL=9, SIG_IGN=1, ITIMER_REAL=0,
                    signal=lambda number, handler: handlers.__setitem__(number, handler), setitimer=lambda number, duration: alarms.append(duration))
        modules = {"sys": SimpleNamespace(argv=["-c", "a" * 64 if case == "wrong-source" else x.sha(source), stop],
                          flags=SimpleNamespace(isolated=True, no_site=True), dont_write_bytecode=True,
                          stdin=SimpleNamespace(buffer=io.BytesIO(data)), stdout=SimpleNamespace(buffer=output)),
                   "os": fake_os, "signal": fake_signal, "time": SimpleNamespace(monotonic=lambda: 100)}
        if case == "ok":
            execute_fixture(x.WORKER_LOADER, modules)
            assert alarms == [5, 0] and x.parse(output.getvalue()) == {"synthetic": True}
            killed = []
            fake_os.killpg = lambda group, signum: killed.append((group, signum))
            handlers[fake_signal.SIGALRM](None, None)
            assert killed == [(123, fake_signal.SIGKILL)]
        else:
            with pytest.raises((ValueError, SystemExit)): execute_fixture(x.WORKER_LOADER, modules)
            assert not output.getvalue()
            assert alarms == ([] if case in {"wrong-group", "expired", "long-deadline"} else [5])
