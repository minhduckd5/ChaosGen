"""Curated academic cgroup numbers; provenance checked outside the synthetic boundary.
Page sizes remain explicit test assumptions, not measured worker facts.
"""
READBACKS = [{'role': 'failed_memory',
  'source': 'docs/evidence/memory-pilot-failed-20261030-060e3234/run/final-helper-status.json',
  'source_sha256': 'f4c1296c5650bf26637df7c8b410f9d5fd74dfca3c68272dafbf29e889814eac',
  'requested_limits': {'cpu_quota_us': 1000,
                       'memory_budget_bytes': 6710886,
                       'payload_bytes': 2516582,
                       'target_inode': 6311},
  'kernel_metrics': {'cpu.max': '1000 100000',
                     'cpu.stat': 'usage_usec 15488\n'
                                 'user_usec 9293\n'
                                 'system_usec 6195\n'
                                 'core_sched.force_idle_usec 0\n'
                                 'nr_periods 31\n'
                                 'nr_throttled 2\n'
                                 'throttled_usec 79277\n'
                                 'nr_bursts 0\n'
                                 'burst_usec 0',
                     'memory.events': 'low 0\n'
                                      'high 0\n'
                                      'max 0\n'
                                      'oom 0\n'
                                      'oom_kill 0\n'
                                      'oom_group_kill 0',
                     'memory.max': '6709248',
                     'memory.peak': '2695168'},
  'worker_page_size_bytes': None,
  'page_size_status': 'NOT_RECORDED. Test page sizes are explicit synthetic '
                      'inputs, not measured worker facts.'},
 {'role': 'passed_cpu',
  'source': 'docs/evidence/cpu-pilot-success-20261030-b96f3f1f/run/final-helper-status.json',
  'source_sha256': '33377f0fd660e689f81a5f585de11e96c79ba3a084fbc181aa159f151e94ac49',
  'requested_limits': {'cpu_quota_us': 1000,
                       'memory_budget_bytes': 23592960,
                       'payload_bytes': 19398656,
                       'target_inode': 5902},
  'kernel_metrics': {'cpu.max': '1000 100000',
                     'cpu.stat': 'usage_usec 300960\n'
                                 'user_usec 300960\n'
                                 'system_usec 0\n'
                                 'core_sched.force_idle_usec 0\n'
                                 'nr_periods 301\n'
                                 'nr_throttled 300\n'
                                 'throttled_usec 29594486\n'
                                 'nr_bursts 0\n'
                                 'burst_usec 0',
                     'memory.events': 'low 0\n'
                                      'high 0\n'
                                      'max 0\n'
                                      'oom 0\n'
                                      'oom_kill 0\n'
                                      'oom_group_kill 0',
                     'memory.max': '23592960',
                     'memory.peak': '262144'},
  'worker_page_size_bytes': None,
  'page_size_status': 'NOT_RECORDED. Test page sizes are explicit synthetic '
                      'inputs, not measured worker facts.'}]
