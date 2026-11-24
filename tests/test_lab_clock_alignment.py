"""Synthetic node-time vectors exercise admission without any network I/O."""
import copy
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('clock_alignment', Path(__file__).resolve().parents[1] / 'chaosgen/lab/clock_alignment.py')
clock = importlib.util.module_from_spec(spec)
spec.loader.exec_module(clock)


def fixture(offsets=(-.006, .020), duration=.03):
    rows = []
    for instance, stamp, offset in zip(clock.WORKERS, (1000., 1007.), offsets):
        values = {'node_time': stamp+offset, 'duration': duration, 'ntp': 1., 'up': 1.}
        for field, value in list(values.items()):
            values[field+'_stamp'] = stamp
        for field, value in values.items():
            rows.append({'metric': {'job': clock.JOB, 'instance': instance, 'clock_field': field},
                         'value': [1020., str(value)]})
    return {'status': 'success', 'data': {'resultType': 'vector', 'result': rows}}


class ClockAlignmentTests(unittest.TestCase):
    def test_duration_qualifies_both_workers_and_relative_bound(self):
        result = clock.evaluate(fixture())
        self.assertTrue(result['passed'])
        self.assertAlmostEqual(result['worker_relative']['absolute_offset_upper_bound_seconds'], .096)

    def test_laptop_offset_is_information_only(self):
        self.assertTrue(clock.evaluate(fixture(), laptop_offset_seconds=500)['passed'])

    def test_missing_duration_blocks(self):
        body = fixture()
        body['data']['result'] = [r for r in body['data']['result'] if r['metric']['clock_field'] != 'duration']
        self.assertEqual(clock.evaluate(body)['status'], 'UNKNOWN')

    def test_relative_can_fail_when_individual_bounds_pass(self):
        result = clock.evaluate(fixture((-.6, .6)))
        self.assertFalse(result['passed'])
        self.assertTrue(all(row['passed'] for row in result['workers'].values()))

    def test_source_offset_and_uncertainty_fail(self):
        self.assertFalse(clock.evaluate(fixture((.99, 0), duration=.03))['passed'])

    def test_unknown_or_unhealthy_inputs_fail_closed(self):
        mutations = [('node_time', 'NaN'), ('duration', '-1'), ('ntp', '0'),
                     ('up', '0'), ('duration_stamp', '999'), ('node_time_stamp', '900')]
        for field, value in mutations:
            with self.subTest(field=field):
                body = fixture()
                next(r for r in body['data']['result'] if r['metric']['clock_field'] == field)['value'][1] = value
                self.assertFalse(clock.evaluate(body)['passed'])

    def test_ambiguous_or_wrong_target_is_not_accepted(self):
        body = fixture()
        body['data']['result'].append(copy.deepcopy(body['data']['result'][0]))
        self.assertFalse(clock.evaluate(body)['passed'])
        body = fixture()
        body['data']['result'][0]['metric']['job'] = 'SYNTHETIC_OTHER_JOB'
        self.assertFalse(clock.evaluate(body)['passed'])

    def test_partial_warning_and_missing_worker_block(self):
        body = fixture()
        body['warnings'] = ['SYNTHETIC partial scrape']
        self.assertFalse(clock.evaluate(body)['passed'])
        body = fixture()
        body['data']['result'] = body['data']['result'][:8]
        self.assertFalse(clock.evaluate(body)['passed'])

    def test_query_is_one_fixed_job_and_two_instances(self):
        query = clock.query()
        self.assertEqual(query.count('label_replace('), 8)
        self.assertIn('scrape_duration_seconds', query)
        self.assertIn('node_timex_sync_status', query)
        self.assertNotIn('ssh', query)

    def test_stale_and_future_samples_fail_even_with_matching_stamps(self):
        for tick in (900., 1030.):
            with self.subTest(tick=tick):
                body = fixture()
                instance = next(iter(clock.WORKERS))
                for row in body['data']['result']:
                    if row['metric']['instance'] == instance and row['metric']['clock_field'].endswith('_stamp'):
                        row['value'][1] = str(tick)
                self.assertFalse(clock.evaluate(body)['passed'])

    def test_one_second_source_boundary_is_inclusive(self):
        body = fixture((0., 0.), duration=.995)
        result = clock.evaluate(body)
        self.assertEqual(result['workers']['k3s-worker1']['absolute_offset_upper_bound_seconds'], 1.)
        self.assertTrue(result['workers']['k3s-worker1']['passed'])
        self.assertFalse(result['worker_relative']['passed'])

    def test_slow_or_invalid_transport_does_not_qualify(self):
        result = clock.evaluate(fixture())
        self.assertTrue(clock.qualify_transport(result, 2.)['passed'])
        for elapsed in (2.001, -1., float('nan')):
            self.assertFalse(clock.qualify_transport(result, elapsed)['passed'])
        self.assertTrue(result['passed'])


if __name__ == '__main__':
    unittest.main()
