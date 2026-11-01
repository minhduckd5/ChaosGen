"""One owner-authorized offline scoring pass; immutable inputs, no fitting or network."""
import argparse
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
METRICS = ('container_cpu_system_seconds_total', 'container_cpu_usage_seconds_total',
    'container_cpu_user_seconds_total', 'container_memory_usage_bytes',
    'container_memory_working_set_bytes', 'container_network_receive_bytes_total',
    'container_network_transmit_bytes_total')
DETECTORS = ('isolation_forest', 'per_service_median_iqr', 'pooled_median_iqr')


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    return json.loads(Path(path).read_bytes())


def write(path, value):
    with Path(path).open('xb') as stream:
        stream.write((json.dumps(value, indent=2, allow_nan=False)+'\n').encode())


def verify(record):
    path = (ROOT/record['path']).resolve()
    if not path.is_relative_to(ROOT) or path.is_symlink() or sha(path) != record['sha256']:
        raise ValueError('Input escaped scope or hash changed')
    return path


def matrices(export, start, end, pins):
    """Load only the pinned seven physical channels and source clocks."""
    export = Path(export)
    weekly = (export/'manifest.json').exists()
    index = export/('manifest.json' if weekly else 'result.json')
    pins.append({'path': index.relative_to(ROOT).as_posix(), 'sha256': sha(index)})
    manifest = read(index)
    names = {'pod_resources': 'resources', 'pod_resources_sample_clock': 'resources_clock',
             'container_network': 'network', 'container_network_sample_clock': 'network_clock'}
    output = {name: {} for name in names.values()}
    for entry in manifest['files']:
        if weekly:
            role = names.get(Path(entry['path']).parent.name)
            if role is None or entry['end'] < start or entry['start'] > end:
                continue
            path = export/entry['path']
        else:
            role = entry['role']
            path = export/(role+'.json')
        if role not in output:
            continue
        if not path.resolve().is_relative_to(export.resolve()) or sha(path) != entry['sha256']:
            raise ValueError('Numeric export input drift')
        pins.append({'path': path.relative_to(ROOT).as_posix(), 'sha256': sha(path)})
        body = read(path)
        if (body.get('status') != 'success' or body.get('warnings') or body.get('infos')
                or body['data']['resultType'] != 'matrix'):
            raise ValueError('Incomplete numeric export')
        for row in body['data']['result']:
            key = json.dumps(row['metric'], sort_keys=True)
            target = output[role].setdefault(key, {'metric': row['metric'], 'values': {}})
            for tick, value in row['values']:
                if start <= tick <= end:
                    if tick in target['values']:
                        raise ValueError('Duplicate numeric support')
                    target['values'][tick] = float(value)
    return output


def physical(data, binding, start, end):
    """Match frozen training arithmetic; missing/reset/stale support becomes NaN."""
    import numpy as np
    import pandas as pd
    from chaosgen.evaluation.local_numeric import CHANNELS
    columns = []
    for metric in METRICS:
        role = 'network' if metric.startswith('container_network') else 'resources'
        matches = [(key, row) for key, row in data[role].items()
            if row['metric'].get('pod') == binding['pod']
            and row['metric'].get('namespace') == binding['namespace']
            and row['metric'].get('node') == binding['node']
            and row['metric'].get('source_metric') == metric
            and (role == 'network' or row['metric'].get('id') == binding['pod_cgroup_id'])]
        values = []
        for tick in range(start+60, end+1, 60):
            value = np.nan
            if len(matches) == 1:
                key, row = matches[0]
                clocks = data[role+'_clock'].get(key, {}).get('values', {})
                try:
                    now, old = row['values'][tick], row['values'][tick-60]
                    nc, oc = clocks[tick], clocks[tick-60]
                    if (all(math.isfinite(v) and v >= 0 for v in (now, old, nc, oc))
                            and 0 <= tick-nc <= 90 and 0 <= tick-60-oc <= 90):
                        if metric.endswith('_total'):
                            if now >= old and nc > oc:
                                value = (now-old)/(nc-oc)
                        else:
                            value = now
                except KeyError:
                    pass
            values.append(value)
        columns.append(values)
    return pd.DataFrame(np.array(columns).T,
        index=pd.to_datetime(list(range(start, end, 60)), unit='s', utc=True), columns=CHANNELS)


def score_dataset(bundle, export, start, end, output, pins):
    from chaosgen.ml import lab_local_bundle as lab
    data = matrices(export, start, end, pins)
    result = {name: [] for name in DETECTORS}
    for service in lab.SERVICES:
        binding = bundle['bindings'][service]
        raw = physical(data, binding, start, end)
        frame = lab.score(bundle, lab.features(raw).loc[:, list(lab.COLUMNS)], service=service, binding=binding)
        frame.to_csv(output/(service+'.csv'), index_label='bin_start_utc')
        for name in DETECTORS:
            result[name].extend({'entity': service, 'bin_start': t.timestamp(),
                'score': float(row[name]) if row['status'] == 'SCOREABLE' else None,
                'exceeds': bool(row[name+'__alarm']) if row['status'] == 'SCOREABLE' else None}
                for t, row in frame.iterrows())
    return result


def detection(rows, label, observed_end):
    from chaosgen.evaluation.adaptive_benchmark import measure_bins
    onset = datetime.fromisoformat(label['onset_utc']).timestamp()
    result = {}
    for name, selected in [('matched_service', [r for r in rows if r['entity'] == label['service']]),
                           ('any_service', rows)]:
        metrics = measure_bins(selected, episode=label['episode'], onset=onset,
                               end=min(observed_end, onset+900))
        for seconds, window in metrics['windows'].items():
            stop = onset+int(seconds)
            required = [r for r in selected if r['bin_start'] >= math.ceil(onset/60)*60
                        and r['bin_start']+60 <= stop]
            entities = 1 if name == 'matched_service' else 4
            expected = max(0, int((math.floor(stop/60)*60-math.ceil(onset/60)*60)/60))*entities
            if window['status'] == 'AVAILABLE' and (len(required) != expected or
                    any(r['exceeds'] is None for r in required)):
                window.update(status='UNKNOWN_MISSING_SUPPORT', detected=None,
                              confirmation_delay_seconds=None)
        result[name] = metrics
    return result


def healthy_metrics(rows, start, end, services):
    from chaosgen.evaluation.adaptive_benchmark import measure_bins
    from chaosgen.evaluation.eadro_followup import group_incidents, sample_plan
    selected = [r for r in rows if start <= r['bin_start'] < end]
    metrics = measure_bins(selected)
    incidents = group_incidents(metrics['events'])
    complete_minutes = sum(all(any(r['entity'] == service and r['bin_start'] == tick
        and r['exceeds'] is not None for r in selected) for service in set(services))
        for tick in range(start, end, 60))
    plan = sample_plan(start, end, services)
    hits = assigned = eligible = 0
    for sample in plan['samples']:
        onset = sample['onset_seconds']; stop = onset+300
        window = [r for r in selected if math.ceil(onset/60)*60 <= r['bin_start']
                  and r['bin_start']+60 <= stop]
        if len(window) != 16 or any(r['exceeds'] is None for r in window):
            continue
        eligible += 1
        events = measure_bins(window)['events']
        hits += bool(events)
        assigned += any(e['entity'] == sample['assigned_service'] for e in events)
    return {**metrics, 'grouped_incidents': incidents,
        'grouped_false_incidents_per_complete_wall_hour':len(incidents)/((end-start)/3600) if metrics['unknown'] == 0 else None,
        'complete_wall_minutes': complete_minutes,
        'coincidence': {'seed':42, 'sampled_windows':5000,'eligible_windows':eligible,
            'any_service_hits':hits,'assigned_service_hits':assigned,
            'any_service_rate':hits/eligible if eligible else None,
            'assigned_service_rate':assigned/eligible if eligible else None,
            'plan_sha256':plan['samples_sha256'],
            'uncertainty':'Overlapping pseudo-windows in one recording; not independent trials'}}


def observed_end(run, slot):
    path = run/slot/'FOLLOWUP-observations.jsonl'
    if not path.exists():
        return 0
    value = json.loads(path.read_text().splitlines()[-1])
    return min(o['collected_at'] for o in value['observations'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--protocol', type=Path, required=True)
    parser.add_argument('--sha256', required=True)
    args = parser.parse_args()
    if sha(args.protocol) != args.sha256:
        raise ValueError('Protocol pin changed')
    protocol = read(args.protocol)
    for record in protocol['input_pins']:
        verify(record)
    output = ROOT/protocol['output']
    output.mkdir(exist_ok=False)
    sys.path[:0] = [str(ROOT), protocol['dependencies']]
    def denied(event, values):
        if event.startswith('socket.') or event == 'subprocess.Popen':
            raise PermissionError('Offline scoring forbids network and subprocesses')
    sys.addaudithook(denied)
    from chaosgen.ml import lab_local_bundle as lab
    from chaosgen.evaluation import adaptive_benchmark as benchmark
    def no_fit(*args, **kwargs):
        raise RuntimeError('Refit or recalibration forbidden')
    lab.train = lab._fit = lab.calibrate = benchmark.calibrate = no_fit
    lab.IsolationForest.fit = no_fit
    pins = []; sessions = []
    try:
        for setting in protocol['sessions']:
            base = ROOT/setting['base']; pack = read(verify(setting['pack']))
            for record in pack['freeze']['files'].values():
                verify(record)
            verify(pack['error_policy'])
            recipe = read(ROOT/pack['freeze']['files']['recipe']['path'])
            if (recipe['row_calibration_budget'] != .02 or recipe['consecutive_valid_bins'] != 2
                    or recipe['bin_seconds'] != 60 or recipe['primary_recall_minutes'] != 5
                    or recipe['secondary_recall_minutes'] != 15):
                raise ValueError('Frozen scoring recipe differs')
            ref = pack['freeze']['files']['bundle_manifest']
            bundle = lab.load((ROOT/ref['path']).parent, manifest_sha256=ref['sha256'])
            if set(bundle['models']) != set(DETECTORS) or any(t['target'] != .02 for t in bundle['thresholds'].values()):
                raise ValueError('Frozen detector inventory or threshold budget differs')
            executed = setting['executed']
            labels = [read(verify(c['label'])) for c in executed]
            start = int(min(datetime.fromisoformat(l['onset_utc']).timestamp() for l in labels)//60)*60-420
            end = int(max(observed_end(base/'run',c['slot']) for c in executed)//60)*60
            folder = output/setting['name']; folder.mkdir()
            fault = score_dataset(bundle, ROOT/setting['export'], start, end, folder, pins)
            cells = []
            for c, label in zip(executed, labels):
                bound = observed_end(base/'run', c['slot'])
                cells.append({'slot':c['slot'],'inclusion':c['outcome'],'label':label,'observed_end_epoch':bound,
                    'detectors':{name:detection(rows,label,bound) for name,rows in fault.items()}})
            result = {'name':setting['name'],'model_manifest':ref,'thresholds':bundle['thresholds'],
                      'cells':cells,'not_run_count':setting['not_run_count']}
            if setting['name'] == 'primary':
                part = recipe['healthy_evaluation_reserved']; a,b = (int(datetime.fromisoformat(part[k]).timestamp()) for k in ('start','end'))
                healthy_folder = output/'healthy'; healthy_folder.mkdir()
                healthy = score_dataset(bundle, ROOT/protocol['healthy_export'], a,b,healthy_folder,pins)
                eval_start,eval_end = (int(datetime.fromisoformat(t).timestamp()) for t in part['evaluate'])
                result['healthy'] = {name:healthy_metrics(rows,eval_start,eval_end,[l['service'] for l in labels])
                    for name,rows in healthy.items()}
            sessions.append(result)
            write(folder/'results.json',result)
        for record in protocol['input_pins']:
            verify(record)
        write(output/'results.json',{'status':'COMPLETE_ONE_OFFLINE_PASS','protocol_sha256':args.sha256,
            'sessions':sessions,'numeric_input_pins':pins,'refit_permitted':False,'network_permitted':False,
            'historical_outcomes_changed':False,'runtime_promotion':False})
        print(json.dumps({'status':'COMPLETE_ONE_OFFLINE_PASS','output':str(output),'sessions':len(sessions)}))
    except BaseException as exc:
        write(output/'FAILED_NO_AUTOMATIC_RETRY.json',{'exception_type':type(exc).__name__,
            'completed_sessions':len(sessions),'partial_outputs_preserved':True})
        raise


if __name__ == '__main__':
    main()
