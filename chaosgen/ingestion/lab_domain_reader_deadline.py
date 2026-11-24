"""Bounded output and monotonic deadline for an owned, GO-gated process tree.

Windows uses a kill-on-close Job Object before releasing the worker. POSIX uses
an owned process group. No arbitrary PID lookup or external kill command occurs.
"""
from __future__ import annotations

import ctypes
import math
import os
import signal
import subprocess
import threading
import time


class DeadlineFailure(RuntimeError):
    def __init__(self, reason, evidence):
        super().__init__("Reader rejected: " + reason)
        self.reason, self.evidence = reason, evidence


class WindowsJob:
    def __init__(self, process):
        from ctypes import wintypes as w
        class Basic(ctypes.Structure):
            _fields_ = [("process_time", ctypes.c_longlong), ("job_time", ctypes.c_longlong),
                        ("flags", w.DWORD), ("min_ws", ctypes.c_size_t), ("max_ws", ctypes.c_size_t),
                        ("active", w.DWORD), ("affinity", ctypes.c_size_t), ("priority", w.DWORD), ("scheduling", w.DWORD)]
        class IO(ctypes.Structure):
            _fields_ = [(name, ctypes.c_ulonglong) for name in ("read_ops", "write_ops", "other_ops", "read_bytes", "write_bytes", "other_bytes")]
        class Extended(ctypes.Structure):
            _fields_ = [("basic", Basic), ("io", IO), ("process_memory", ctypes.c_size_t),
                        ("job_memory", ctypes.c_size_t), ("peak_process", ctypes.c_size_t), ("peak_job", ctypes.c_size_t)]
        class Accounting(ctypes.Structure):
            _fields_ = [(name, ctypes.c_longlong) for name in ("user", "kernel", "period_user", "period_kernel")] + [(name, w.DWORD) for name in ("faults", "total", "active", "terminated")]
        self.accounting = Accounting
        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        signatures = {"CreateJobObjectW": ([ctypes.c_void_p, w.LPCWSTR], w.HANDLE),
                      "SetInformationJobObject": ([w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD], w.BOOL),
                      "AssignProcessToJobObject": ([w.HANDLE, w.HANDLE], w.BOOL),
                      "TerminateJobObject": ([w.HANDLE, w.UINT], w.BOOL),
                      "QueryInformationJobObject": ([w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.c_void_p], w.BOOL),
                      "CloseHandle": ([w.HANDLE], w.BOOL)}
        for name, (arguments, result) in signatures.items():
            function = getattr(self.api, name)
            function.argtypes, function.restype = arguments, result
        self.handle = self.api.CreateJobObjectW(None, None)
        if not self.handle:
            raise OSError("Owned job creation failed")
        limits = Extended(); limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self.api.SetInformationJobObject(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)) or not self.api.AssignProcessToJobObject(self.handle, process._handle):
            self.api.CloseHandle(self.handle); self.handle = None
            raise OSError("Owned job assignment failed")

    def close(self):
        if self.handle:
            try:
                if not self.api.TerminateJobObject(self.handle, 1):
                    raise OSError("Owned job termination failed")
                end = time.monotonic() + 1
                while True:
                    state = self.accounting()
                    if not self.api.QueryInformationJobObject(self.handle, 1, ctypes.byref(state), ctypes.sizeof(state), None):
                        raise OSError("Owned job accounting failed")
                    if state.active == 0:
                        break
                    if time.monotonic() >= end:
                        raise OSError("Owned tree termination unproven")
                    time.sleep(0.001)
            finally:
                self.api.CloseHandle(self.handle); self.handle = None


def supervise(argv, *, payload=b"", seconds=10.0, stdout_limit=2**20, stderr_limit=65536):
    """Worker must read GO plus a single JSON line before any external action.

    Captured stderr is discarded, never attached to exceptions. Output caps are
    enforced while reading, rather than after an unbounded communicate().
    """
    if not isinstance(argv, list) or not argv or any(not isinstance(x, str) or "\x00" in x for x in argv):
        raise ValueError("Explicit argument vector required")
    if not isinstance(payload, bytes) or len(payload) > 2**20 or b"\n" in payload:
        raise ValueError("Bounded single-line worker input required")
    if not isinstance(seconds, (int, float)) or isinstance(seconds, bool) or not math.isfinite(seconds) or not 0 < seconds <= 120:
        raise ValueError("Bounded monotonic deadline required")
    if any(type(x) is not int or not 0 < x <= 2**20 for x in (stdout_limit, stderr_limit)):
        raise ValueError("Bounded output budgets required")
    start = time.monotonic(); process = None; job = None; threads = []
    overflow = threading.Event(); buffers = [bytearray(), bytearray()]; eof = [False, False]
    input_failed = threading.Event()
    reason = None; cleanup_ok = True
    def drain(stream, index, limit):
        try:
            while True:
                chunk = stream.read(4096)
                if not chunk:
                    break
                remaining = limit - len(buffers[index])
                buffers[index].extend(chunk[:max(remaining, 0)])
                if len(chunk) > remaining:
                    overflow.set(); break
        finally:
            eof[index] = True
    try:
        process = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   shell=False, close_fds=True, start_new_session=os.name != "nt",
                                   creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        if os.name == "nt":
            job = WindowsJob(process)
        for index, (stream, limit) in enumerate(((process.stdout, stdout_limit), (process.stderr, stderr_limit))):
            thread = threading.Thread(target=drain, args=(stream, index, limit), daemon=True)
            threads.append(thread); thread.start()
        def release_worker():
            try:
                process.stdin.write(b"GO\n" + payload + b"\n")
            except (OSError, ValueError):
                input_failed.set()
            finally:
                try:
                    process.stdin.close()
                except OSError:
                    input_failed.set()
        writer = threading.Thread(target=release_worker, daemon=True)
        threads.append(writer); writer.start()
        while True:
            if input_failed.is_set():
                reason = "worker_input_failure"; break
            if overflow.is_set():
                reason = "output_limit"; break
            if time.monotonic() - start >= seconds:
                reason = "deadline"; break
            if process.poll() is not None:
                if process.returncode:
                    reason = "worker_failure"
                break
            overflow.wait(min(0.01, max(0, seconds - (time.monotonic() - start))))
    except (OSError, ValueError, BrokenPipeError):
        reason = "supervisor_failure"
    finally:
        if process is not None:
            try:
                if job is not None:
                    job.close()
                elif os.name != "nt":
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                elif process.poll() is None:
                    process.kill()  # GO was never released if job assignment failed
                process.wait(timeout=1)
                if os.name == "nt":
                    # wait() caches exit status but retains the native handle.
                    # Release it so a traceback cannot retain an exited PID.
                    process._handle.Close()
            except (OSError, subprocess.TimeoutExpired):
                cleanup_ok = False
            for thread in threads:
                thread.join(timeout=1)
            cleanup_ok = cleanup_ok and all(not thread.is_alive() for thread in threads)
            for stream in (process.stdin, process.stdout, process.stderr):
                if stream is not None and not stream.closed:
                    stream.close()
    if overflow.is_set():
        reason = "output_limit"
    if not cleanup_ok:
        reason = "cleanup_unproven"
    evidence = {"elapsed_seconds": time.monotonic() - start, "deadline_seconds": seconds,
                "pid": process.pid if process else None, "reaped": process is not None and process.poll() is not None,
                "owned_tree_cleanup": cleanup_ok and process is not None,
                "stdout_bytes": len(buffers[0]), "stderr_bytes": len(buffers[1]),
                "mechanism": "windows_job" if os.name == "nt" else "owned_process_group"}
    if reason:
        raise DeadlineFailure(reason, evidence)
    return bytes(buffers[0]), evidence
