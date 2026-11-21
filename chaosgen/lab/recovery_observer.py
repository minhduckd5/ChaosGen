"""Bounded post-removal observation; never starts a fault or changes a lock."""
from contextlib import contextmanager
import json
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

from chaosgen.lab.error_safety import CounterIntervalError

TRANSIENT_REASONS = frozenset({'metadata_process_timeout', 'metadata_request_timeout',
    'prometheus_transient_http', 'prometheus_transport', 'worker_read_timeout',
    'health_sample_missing', 'counter_series_missing'})
TRANSIENT_VALUE_REASONS = frozenset({'Health snapshot expired', 'Stale raw frontend counter',
    'Stale source clock', 'Insufficient per-series rate support'})


class TransientReadError(RuntimeError):
    """A classified read-only transport failure; not a health verdict."""
    def __init__(self, reason, support=None):
        super().__init__(reason)
        self.support = support


class GapBudgetExceeded(ValueError):
    """Incomplete observation or a gap exceeded the prospective budget."""


class InventoryReadTimeout(TimeoutError):
    """The bounded SSH inventory read expired."""


def append(path, event):
    with path.open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(event, allow_nan=False, sort_keys=True)+'\n')


@contextmanager
def instrumented_reads(control, record, baselines=None):
    """Only installed after confirmed removal; the armed controller stays unchanged."""
    if getattr(control, '_post_removal_observation', False):
        raise ValueError('Nested post-removal observation refused')
    original_get, original_command = control.get_json, control.command
    def event(operation, category, elapsed):
        record({'event': 'read', 'operation': operation, 'category': category,
                'elapsed_seconds': elapsed})
    def get_json(path, params=None):
        began = time.monotonic(); category = 'failed'
        try:
            params = dict(params or {})
            if 'timeout' in params: params['timeout'] = '5s'
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), control.NoRedirect())
            suffix = '?'+urllib.parse.urlencode(params) if params else ''
            try:
                with opener.open(control.PROMETHEUS+path+suffix, timeout=8) as response:
                    payload = response.read(1024*1024+1)
            except urllib.error.HTTPError as exc:
                if exc.code in (429, 502, 503, 504):
                    category = 'transient_http'; raise TransientReadError('prometheus_transient_http') from exc
                raise
            except urllib.error.URLError as exc:
                if isinstance(exc.reason, (TimeoutError, ConnectionError, socket.timeout)):
                    category = 'transient_transport'; raise TransientReadError('prometheus_transport') from exc
                raise
            except (TimeoutError, ConnectionError, socket.timeout) as exc:
                category = 'transient_transport'; raise TransientReadError('prometheus_transport') from exc
            if len(payload) > 1024*1024: raise ValueError('Numeric response exceeds budget')
            result = json.loads(payload); category = 'ok'; return result
        finally:
            event('prometheus', category, time.monotonic()-began)
    def command(args, *, payload=None, timeout=4):
        began = time.monotonic(); category = 'failed'
        try:
            args = list(args)
            if args and args[0] == 'ssh':
                args = ['ConnectTimeout=5' if x == 'ConnectTimeout=2' else x for x in args]
            elif args and args[0] == 'kubectl':
                args.insert(1, '--request-timeout=5s')
            if args and args[0] == 'ssh' and payload is not None:
                try:
                    response = subprocess.run(args, input=json.dumps(payload).encode(), capture_output=True, timeout=8)
                except subprocess.TimeoutExpired as exc:
                    category = 'transient_timeout'; raise TransientReadError('worker_read_timeout') from exc
                if response.returncode:
                    if any(x in response.stderr.lower() for x in (b'connection timed out', b'operation timed out')):
                        category = 'transient_timeout'; raise TransientReadError('worker_read_timeout')
                    raise RuntimeError('Read-only worker command failed')
                if len(response.stdout) > 1024*1024: raise ValueError('Control response exceeds budget')
                result = json.loads(response.stdout) if response.stdout.strip() else None
            else:
                try:
                    result = original_command(args, payload=payload, timeout=8)
                except subprocess.TimeoutExpired as exc:
                    if args and args[0] == 'ssh' and args[-1].endswith('/lab_resource_guard.py inventory'):
                        category = 'transient_timeout'
                        raise InventoryReadTimeout('Worker inventory read timed out') from exc
                    raise
            category = 'ok'; return result
        finally:
            event('worker_read' if args and args[0] == 'ssh' else 'lock_read', category, time.monotonic()-began)
    control.get_json, control.command = get_json, command
    control._post_removal_observation, control._recovery_event = True, event
    control._recovery_baselines = baselines or {}
    try:
        yield
    finally:
        control.get_json, control.command = original_get, original_command
        del control._post_removal_observation, control._recovery_event, control._recovery_baselines


class RecoveryPhase:
    """Two gaps per phase, <=30 s each and <=60 s total; no open gap at completion."""
    def __init__(self, directory, phase, *, clock=time, retry_inventory=False):
        self.path = directory/(phase+'-attempts.jsonl')
        self.phase, self.clock = phase, clock
        self.phase_start = clock.monotonic()
        self.last_verified = None
        self.gap_start = None
        self.gaps = []
        self.retry_inventory = retry_inventory
        self.restarted_at = None

    def record(self, event):
        append(self.path, {'phase': self.phase, 'monotonic': self.clock.monotonic(), **event})

    def check_budget(self):
        if self.gap_start is not None:
            elapsed = self.clock.monotonic()-self.gap_start
            if elapsed > 30 or sum(g['seconds'] for g in self.gaps)+elapsed > 60:
                self.record({'event': 'budget_exceeded', 'open_gap_seconds': elapsed})
                raise GapBudgetExceeded('Post-removal gap budget exceeded')

    def poll(self, executor, cells, cancel):
        try:
            return self._poll(executor, cells, cancel)
        except InventoryReadTimeout:
            if not self.retry_inventory:
                raise
            self.retry_inventory = False
            self.record({'event': 'inventory_retry'})
            value = self._poll(executor, cells, cancel)
            if value is None:
                raise GapBudgetExceeded('Inventory retry did not verify recovery')
            self.restarted_at = self.last_verified
            self.record({'event': 'followup_restarted', 'verified_at': self.restarted_at})
            return value

    def _poll(self, executor, cells, cancel):
        self.check_budget()
        with instrumented_reads(executor.control, self.record, getattr(executor, 'baselines', {})):
            for number in range(1, 4):
                cancel(); self.check_budget()
                # Uncertain worker or lock state never enters the transient gap path.
                try:
                    if not executor.control.workers_clear(): raise ValueError('Unexpected active worker during session observations')
                    lock = executor.control.kubectl('get', 'configmap', executor.control.LOCK, '-o', 'json')
                    if lock['data'] != {'phase': 'idle', 'episode': '', 'worker': ''}:
                        raise ValueError('Session observation requires a currently idle global lock')
                except Exception as exc:
                    self.record({'event': 'guard_failure', 'exception_type': type(exc).__name__})
                    raise
                self.check_budget()
                started = self.clock.monotonic()
                try:
                    value = executor.observe(cells)
                except Exception as exc:
                    classified = (isinstance(exc, TransientReadError) and len(exc.args) == 1
                                  and type(exc.args[0]) is str and exc.args[0] in TRANSIENT_REASONS)
                    stale = (type(exc) is ValueError and len(exc.args) == 1 and type(exc.args[0]) is str
                             and exc.args[0] in TRANSIENT_VALUE_REASONS)
                    if not classified and not isinstance(exc, CounterIntervalError) and not stale:
                        self.record({'event': 'attempt', 'attempt': number, 'category': 'fatal',
                                     'exception_type': type(exc).__name__,
                                     'elapsed_seconds': self.clock.monotonic()-started})
                        raise
                    detail = {'event': 'attempt', 'attempt': number, 'category': type(exc).__name__,
                              'elapsed_seconds': self.clock.monotonic()-started}
                    if isinstance(exc, CounterIntervalError): detail['counter_support'] = exc.support
                    if stale: detail['reason'] = exc.args[0]
                    if isinstance(exc, TransientReadError):
                        detail['reason'] = exc.args[0]
                        if exc.support is not None: detail['counter_support'] = exc.support
                    self.record(detail)
                    if self.gap_start is None:
                        if len(self.gaps) >= 2: raise GapBudgetExceeded('Post-removal gap count exceeded') from exc
                        self.gap_start = self.last_verified if self.last_verified is not None else self.phase_start
                        self.record({'event': 'gap_open', 'start_monotonic': self.gap_start})
                    self.check_budget()
                    if number == 3: return None
                    continue
                self.record({'event': 'attempt', 'attempt': number, 'category': 'ok',
                             'elapsed_seconds': self.clock.monotonic()-started})
                if value.get('passed') is not True: raise ValueError('Health observation failed; cancel remaining faults')
                self.check_budget()
                now = self.clock.monotonic()
                previous = self.last_verified if self.last_verified is not None else self.phase_start
                if now-previous > 30:
                    self.record({'event': 'budget_exceeded', 'unverified_seconds': now-previous})
                    raise GapBudgetExceeded('Post-removal observation interval exceeded')
                if self.gap_start is not None:
                    gap = {'start_monotonic': self.gap_start, 'end_monotonic': now, 'seconds': now-self.gap_start}
                    self.gaps.append(gap); self.record({'event': 'gap_closed', **gap}); self.gap_start = None
                self.last_verified = now
                return value
        raise AssertionError('Observation attempt loop exhausted unexpectedly')
