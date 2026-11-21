"""Serial eight-fault scheduler; imports never run and there is no live CLI."""
import copy
import json
import time
from pathlib import Path

from chaosgen.lab.approved_bridge import write
from chaosgen.lab.counted_admission import identity_hash, validate_cells, validate_label
from chaosgen.lab.error_safety import CounterIntervalError
from chaosgen.lab.recovery_observer import RecoveryPhase


_TRACE_FILES = {'counted_session.py', 'counted_executor.py', 'error_safety.py', 'recovery_observer.py',
                'lab_safety_control.py', 'run_lab_first_light.py', 'lab_resource_guard.py'}
_METADATA_REASONS = {
    'access_denied': 'Target metadata access denied',
    'request_timeout': 'Target metadata request timed out',
    'unclassified': 'Target metadata nonzero exit (unclassified)',
}
_SAFE_REASONS = {
    'Raw frontend counters unavailable', 'Raw frontend series escaped pinned scope',
    'Duplicate raw frontend series', 'Invalid raw frontend counter sample',
    'Counter and source-clock support differ', 'Source clock stepped or escaped evaluation',
    'Counter changed without a new source sample', 'Stale raw frontend counter',
    'Incomplete raw frontend interval', 'Frontend reset or scrape gap',
    'Frontend status series do not share sample endpoints', 'Counter safety policy differs',
    'Counter safety support invalid', 'Fewer than 500 completed requests; safety UNKNOWN',
    'Prospective frontend error safety threshold failed', 'Incomplete numeric safety response',
    'Ambiguous or mismatched safety response', 'Error observation/source evaluation differs',
    'Target metadata scope differs', 'Target metadata unavailable under the one-second API request deadline',
    'Target metadata nonzero exit (unclassified)', 'Target metadata output exceeds budget',
    'Target metadata access denied', 'Target metadata request timed out',
    'Exactly one target metadata row required', 'Target metadata node/runtime differs',
    'Missing/nonfinite health support', 'Health snapshot expired', 'Insufficient per-series rate support',
    'Stale source clock', 'Frontend/traffic/readiness safety threshold failed',
    'Target shape mismatch', 'Target identity/restart/OOM/readiness changed',
    'Unexpected active worker during session observations',
    'Session observation requires a currently idle global lock',
    'Target OOM/page-size changed during follow-up', 'Session cancelled; no further start',
    'Health observation failed; cancel remaining faults', 'Session source drift',
    'Session review changed', 'Frozen artifact changed or absent', 'Post-removal gap budget exceeded',
    'Post-removal gap count exceeded', 'Post-removal gap budget exhausted before next observation',
    'Post-removal observation interval exceeded',
}


def failure_diagnostic(exc):
    """Record bounded source locations, fixed reasons, and validated numeric diagnostics."""
    frames = []
    tb = exc.__traceback__
    root = Path(__file__).resolve().parents[2]
    while tb is not None:
        source = Path(tb.tb_frame.f_code.co_filename).resolve()
        function = tb.tb_frame.f_code.co_name
        if function.isidentifier() and len(function) <= 80:
            safe_source = source.relative_to(root).as_posix() if source.is_relative_to(root) and source.name in _TRACE_FILES else 'external'
            frames.append({'source': safe_source, 'function': function, 'line': tb.tb_lineno})
        tb = tb.tb_next
    reason = exc.args[0] if len(exc.args) == 1 and type(exc.args[0]) is str else None
    result = {'reason': reason if reason in _SAFE_REASONS else 'UNCLASSIFIED',
              'source_frames': frames[-12:]}
    if isinstance(exc, CounterIntervalError):
        result['counter_support'] = exc.support
    metadata = getattr(exc, 'metadata_failure', None)
    if isinstance(exc, ValueError) and type(metadata) is dict:
        category = metadata.get('category')
        exit_code = metadata.get('returncode')
        elapsed = metadata.get('elapsed_seconds')
        if (type(category) is str and category in _METADATA_REASONS
                and type(exit_code) is int and 0 < abs(exit_code) <= 2**32 - 1
                and type(elapsed) in (int, float) and 0 <= elapsed <= 60):
            result['reason'] = _METADATA_REASONS[category]
            result['metadata_failure'] = {'category': category, 'returncode': exit_code, 'elapsed_seconds': elapsed}
    return result


class CountedSession:
    """Executor supplies admit/observe/labels plus unchanged control.execute signature."""
    validate_input = staticmethod(validate_cells)
    validate_actual_label = staticmethod(validate_label)

    def __init__(self, session, cells, directory, *, clock=time):
        self.cells = copy.deepcopy(self.validate_input(session, cells))
        self.directory, self.clock = Path(directory), clock
        self.state = {'session': session, 'phase': 'NOT_STARTED', 'auto_resume': False,
            'cells': [{'slot': cell['slot'], 'episode': cell['identity']['episode'],
                       'identity_sha256': identity_hash(cell['identity']), 'status': 'NOT_RUN'} for cell in self.cells]}

    def save(self):
        write(self.directory / 'session.json', self.state)

    def check_cancel(self):
        if (self.directory / 'cancel.json').exists() or (self.directory.parent / 'launch-cancel.json').exists():
            raise ValueError('Session cancelled; no further start')

    def observe(self, executor, directory, phase, seconds):
        began, observations = self.clock.monotonic(), 0
        recovery = (RecoveryPhase(directory, phase, clock=self.clock,
                                  retry_inventory=phase == 'FOLLOWUP' and getattr(executor, 'retry_inventory', False))
                    if phase in {'FOLLOWUP', 'FINAL_RECOVERY', 'SOAK'} and getattr(executor, 'post_removal_policy', False)
                    else None)
        self.state['phase'] = phase
        self.save()
        while True:
            self.check_cancel()
            value = (recovery.poll(executor, copy.deepcopy(self.cells), self.check_cancel)
                     if recovery else executor.observe(copy.deepcopy(self.cells)))
            if value is None:
                recovery.check_budget()
                budget_left = 30-(self.clock.monotonic()-recovery.gap_start)
                if budget_left <= 0: raise ValueError('Post-removal gap budget exhausted before next observation')
                self.clock.sleep(min(12, budget_left))
                recovery.check_budget()
                continue
            observations += 1
            if recovery is not None and recovery.restarted_at is not None:
                began = max(began, recovery.restarted_at)
            write(directory / (phase + '-progress.json'), {'elapsed_seconds': self.clock.monotonic() - began,
                'observations': observations, 'latest': value, 'operator_utc_status': 'uncorrected'})
            with (directory / (phase + '-observations.jsonl')).open('a', encoding='utf-8') as stream:
                stream.write(json.dumps(value, allow_nan=False) + '\n')
            if value.get('passed') is not True:
                raise ValueError('Health observation failed; cancel remaining faults')
            self.check_cancel()
            remaining = seconds - (self.clock.monotonic() - began)
            if remaining <= 0:
                return {'gaps': recovery.gaps, 'gap_seconds': sum(g['seconds'] for g in recovery.gaps)} if recovery else None
            self.clock.sleep(min(12, remaining))

    def run(self, executor, *, owner_approved=False):
        if not owner_approved:
            raise PermissionError('Separate owner-approved counted session required')
        self.directory.mkdir(parents=True, exist_ok=False)
        self.state['phase'] = 'STARTED'
        self.save()
        next_start = self.clock.monotonic()
        row = None
        dispatched = False
        try:
            for cell, row in zip(self.cells, self.state['cells']):
                dispatched = False
                directory = self.directory / cell['slot']
                directory.mkdir()
                self.state['active_slot'] = cell['slot']
                self.observe(executor, directory, 'PRE_CALM', 420)
                self.observe(executor, directory, 'SPACING', max(0, next_start - self.clock.monotonic()))
                self.check_cancel()
                admission = executor.admit(copy.deepcopy(cell), directory)
                write(directory / 'admission.json', admission)
                if (admission.get('passed') is not True or admission.get('identity_sha256') != row['identity_sha256']):
                    raise ValueError('Admission failed or bound identity changed')
                self.check_cancel()
                row.update(status='RUNNING', dispatch_monotonic=self.clock.monotonic())
                self.state['phase'] = 'EXECUTING'
                self.save()
                self.check_cancel()
                # Same signature and ownership as the rehearsed single-fault controller.
                dispatched = True
                receipt = executor.execute(copy.deepcopy(cell['identity']), cell['worker'], directory / 'control')
                write(directory / 'controller-receipt.json', receipt)
                returned = self.clock.monotonic()
                row['receipt_return_monotonic'] = returned
                if (receipt.get('episode') != row['episode'] or any(receipt.get(k) is not True for k in
                        ('completed', 'cleanup_confirmed', 'global_lock_released'))):
                    raise ValueError('Incomplete/uncertain single-fault receipt; no next start')
                row['status'] = 'EXECUTED'
                self.save()
                label = executor.labels(copy.deepcopy(cell), receipt)
                write(directory / 'actual-label.json', label)
                self.validate_actual_label(cell['identity'], label)
                next_start = returned + 1200
                followup = self.observe(executor, directory, 'FOLLOWUP', 900)
                if followup is not None: row['followup_gaps'] = followup
                row['status'] = 'COMPLETE_WITH_GAP' if followup and followup['gaps'] else 'COMPLETE'
                self.save()
            final = self.observe(executor, self.directory, 'FINAL_RECOVERY', 420)
            if final is not None: self.state['final_recovery_gaps'] = final
            self.state['phase'] = ('COMPLETE_WITH_GAP' if (final and final['gaps']) or
                                   any(r['status'] == 'COMPLETE_WITH_GAP' for r in self.state['cells']) else 'COMPLETE')
            self.state.pop('active_slot', None)
            self.save()
            return copy.deepcopy(self.state)
        except BaseException as exc:
            if row is not None and row['status'] == 'RUNNING':
                row['status'] = 'UNKNOWN' if dispatched else 'NOT_RUN'
            operation = getattr(exc, 'cmd', None)
            executable = Path(operation[0]).name if isinstance(operation, (list, tuple)) and operation else None
            self.state.update(failed_phase=self.state['phase'], timeout_seconds=getattr(exc, 'timeout', None),
                              command_executable=executable,
                              diagnostic=failure_diagnostic(exc),
                              phase='STOPPED_NO_RESUME', exception_type=type(exc).__name__,
                              reconciliation_required=True)
            self.save()
            raise
