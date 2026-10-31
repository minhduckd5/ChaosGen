"""Serial eight-fault scheduler; imports never run and there is no live CLI."""
import copy
import json
import time
from pathlib import Path

from chaosgen.lab.approved_bridge import write
from chaosgen.lab.counted_admission import identity_hash, validate_cells, validate_label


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
        self.state['phase'] = phase
        self.save()
        while True:
            self.check_cancel()
            value = executor.observe(copy.deepcopy(self.cells))
            observations += 1
            write(directory / (phase + '-progress.json'), {'elapsed_seconds': self.clock.monotonic() - began,
                'observations': observations, 'latest': value, 'operator_utc_status': 'uncorrected'})
            with (directory / (phase + '-observations.jsonl')).open('a', encoding='utf-8') as stream:
                stream.write(json.dumps(value, allow_nan=False) + '\n')
            if value.get('passed') is not True:
                raise ValueError('Health observation failed; cancel remaining faults')
            self.check_cancel()
            remaining = seconds - (self.clock.monotonic() - began)
            if remaining <= 0:
                return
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
                self.observe(executor, directory, 'FOLLOWUP', 900)
                row['status'] = 'COMPLETE'
                self.save()
            self.observe(executor, self.directory, 'FINAL_RECOVERY', 420)
            self.state['phase'] = 'COMPLETE'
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
                              phase='STOPPED_NO_RESUME', exception_type=type(exc).__name__,
                              reconciliation_required=True)
            self.save()
            raise
