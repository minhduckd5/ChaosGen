"""Frozen evaluation inputs; provenance and synthetic/recorded labels are retained."""

DATA = {'inventory': {'capabilities': {'controller_ready': True,
                                'crds': ['stresschaos.chaos-mesh.org'],
                                'label': 'SYNTHETIC mocked readiness inputs',
                                'resource_exhaustion_rbac': True,
                                'target_resolvable': True},
               'cluster_fingerprint': 'synthetic-only-not-a-real-cluster',
               'connect_id': 'synthetic-review',
               'execution_authorized': False,
               'items': [{'kind': 'Service',
                          'metadata': {'name': 'shippingservice',
                                       'namespace': 'synthetic-review',
                                       'resourceVersion': '1',
                                       'uid': 'synthetic-service'},
                          'spec': {'selector': {'synthetic-app': 'shippingservice'}}},
                         {'kind': 'Deployment',
                          'metadata': {'name': 'shippingservice',
                                       'namespace': 'synthetic-review',
                                       'resourceVersion': '1',
                                       'uid': 'synthetic-deployment'},
                          'spec': {'selector': {'matchLabels': {'synthetic-app': 'shippingservice'}}}},
                         {'kind': 'ReplicaSet',
                          'metadata': {'name': 'synthetic-replicaset',
                                       'namespace': 'synthetic-review',
                                       'ownerReferences': [{'controller': True,
                                                            'uid': 'synthetic-deployment'}],
                                       'uid': 'synthetic-replicaset'}},
                         {'kind': 'Pod',
                          'metadata': {'labels': {'synthetic-app': 'shippingservice'},
                                       'name': 'synthetic-pod',
                                       'namespace': 'synthetic-review',
                                       'ownerReferences': [{'controller': True,
                                                            'uid': 'synthetic-replicaset'}],
                                       'uid': 'synthetic-pod'},
                          'spec': {'containers': [{'name': 'synthetic-container',
                                                   'resources': {'limits': {'cpu': '1', 'memory': '128Mi'},
                                                                 'requests': {'cpu': '100m',
                                                                              'memory': '64Mi'}}}]},
                          'status': {'conditions': [{'status': 'True', 'type': 'Ready'}]}}],
               'label': 'SYNTHETIC SAVED INVENTORY; not captured from a real cluster',
               'logical_target': 'shippingservice',
               'namespace': 'synthetic-review'},
 'original_cases': [{'expected': 'SKIPPED_LOW_CONFIDENCE',
                     'hypothesis': {'confidence': 0.5,
                                    'expected_effect': 'Unknown; measure during a separately authorized '
                                                       'experiment.',
                                    'fault_type': 'resource_exhaustion',
                                    'rationale': 'Prospective experiment only. Measured observations: '
                                                 '{"cpu_baseline": {"cpu_limit_cores": 1.0, '
                                                 '"duration_seconds": 600, "label": "SYNTHETIC", '
                                                 '"mean_cores": 0.2, "sample_interval_seconds": 30, '
                                                 '"samples": 20}, "cpu_sustained": {"cpu_limit_cores": 1.0, '
                                                 '"duration_seconds": 600, "label": "SYNTHETIC", '
                                                 '"maximum_cores": 0.98, "mean_cores": 0.95, '
                                                 '"minimum_cores": 0.92, "sample_interval_seconds": 30, '
                                                 '"samples": 20}, "frontend_latency": '
                                                 '{"baseline_p95_seconds": 0.03, "episode_p95_seconds": '
                                                 '0.65, "hypothetical_slo_p95_seconds": 0.2, "label": '
                                                 '"SYNTHETIC", "latency_traffic_paths": "frontend to '
                                                 'shippingservice in a hypothetical isolated simulation", '
                                                 '"requests_per_second": 20}, "health": {"desired_replicas": '
                                                 '1, "error_ratio": 0.0, "label": "SYNTHETIC", '
                                                 '"ready_replicas": 1}, "experiment_context": '
                                                 '{"execution_authorized": false, "label": "SYNTHETIC", '
                                                 '"no_real_target_or_live_inventory": true, "purpose": '
                                                 '"Choose a prospective experiment to test a '
                                                 'resource-contention hypothesis in a hypothetical isolated '
                                                 'clone. Correlated CPU and latency are not proof of '
                                                 'real-world causation."}, "provenance": '
                                                 '{"all_numbers_in_this_fixture_are_invented": true, '
                                                 '"cause_established_in_real_system": false, "label": '
                                                 '"SYNTHETIC", "not_Gate_B": true, "not_detector_output": '
                                                 'true, "severity_is_display_only": true, '
                                                 '"source_cluster_id_is_synthetic_sentinel": true}}. Cause '
                                                 'and incident impact are not established.',
                                    'rollback_intent': 'restore the target to its pre-experiment state',
                                    'sli_reference': '',
                                    'source_cluster_id': 0,
                                    'target_hint': 'shippingservice'},
                     'inventory': {'capabilities': {'controller_ready': True,
                                                    'crds': ['stresschaos.chaos-mesh.org'],
                                                    'label': 'SYNTHETIC mocked readiness inputs',
                                                    'resource_exhaustion_rbac': True,
                                                    'target_resolvable': True},
                                   'cluster_fingerprint': 'synthetic-only-not-a-real-cluster',
                                   'connect_id': 'synthetic-review',
                                   'execution_authorized': False,
                                   'items': [{'kind': 'Service',
                                              'metadata': {'name': 'shippingservice',
                                                           'namespace': 'synthetic-review',
                                                           'resourceVersion': '1',
                                                           'uid': 'synthetic-service'},
                                              'spec': {'selector': {'synthetic-app': 'shippingservice'}}},
                                             {'kind': 'Deployment',
                                              'metadata': {'name': 'shippingservice',
                                                           'namespace': 'synthetic-review',
                                                           'resourceVersion': '1',
                                                           'uid': 'synthetic-deployment'},
                                              'spec': {'selector': {'matchLabels': {'synthetic-app': 'shippingservice'}}}},
                                             {'kind': 'ReplicaSet',
                                              'metadata': {'name': 'synthetic-replicaset',
                                                           'namespace': 'synthetic-review',
                                                           'ownerReferences': [{'controller': True,
                                                                                'uid': 'synthetic-deployment'}],
                                                           'uid': 'synthetic-replicaset'}},
                                             {'kind': 'Pod',
                                              'metadata': {'labels': {'synthetic-app': 'shippingservice'},
                                                           'name': 'synthetic-pod',
                                                           'namespace': 'synthetic-review',
                                                           'ownerReferences': [{'controller': True,
                                                                                'uid': 'synthetic-replicaset'}],
                                                           'uid': 'synthetic-pod'},
                                              'spec': {'containers': [{'name': 'synthetic-container',
                                                                       'resources': {'limits': {'cpu': '1',
                                                                                                'memory': '128Mi'},
                                                                                     'requests': {'cpu': '100m',
                                                                                                  'memory': '64Mi'}}}]},
                                              'status': {'conditions': [{'status': 'True',
                                                                         'type': 'Ready'}]}}],
                                   'label': 'SYNTHETIC SAVED INVENTORY; not captured from a real cluster',
                                   'logical_target': 'shippingservice',
                                   'namespace': 'synthetic-review'},
                     'name': '1-01-synthetic-cpu-latency-hypothesis-1',
                     'origin': 'unchanged conversion of saved real provider advice on SYNTHETIC positive '
                               'fixture'},
                    {'expected': 'SKIPPED_LOW_CONFIDENCE',
                     'hypothesis': {'confidence': 0.5,
                                    'expected_effect': 'Unknown; measure during a separately authorized '
                                                       'experiment.',
                                    'fault_type': 'resource_exhaustion',
                                    'rationale': 'Prospective experiment only. Measured observations: '
                                                 '{"cpu_baseline": {"cpu_limit_cores": 1.0, '
                                                 '"duration_seconds": 600, "label": "SYNTHETIC", '
                                                 '"mean_cores": 0.2, "sample_interval_seconds": 30, '
                                                 '"samples": 20}, "cpu_sustained": {"cpu_limit_cores": 1.0, '
                                                 '"duration_seconds": 600, "label": "SYNTHETIC", '
                                                 '"maximum_cores": 0.98, "mean_cores": 0.95, '
                                                 '"minimum_cores": 0.92, "sample_interval_seconds": 30, '
                                                 '"samples": 20}, "frontend_latency": '
                                                 '{"baseline_p95_seconds": 0.03, "episode_p95_seconds": '
                                                 '0.65, "hypothetical_slo_p95_seconds": 0.2, "label": '
                                                 '"SYNTHETIC", "latency_traffic_paths": "frontend to '
                                                 'shippingservice in a hypothetical isolated simulation", '
                                                 '"requests_per_second": 20}, "health": {"desired_replicas": '
                                                 '1, "error_ratio": 0.0, "label": "SYNTHETIC", '
                                                 '"ready_replicas": 1}, "experiment_context": '
                                                 '{"execution_authorized": false, "label": "SYNTHETIC", '
                                                 '"no_real_target_or_live_inventory": true, "purpose": '
                                                 '"Choose a prospective experiment to test a '
                                                 'resource-contention hypothesis in a hypothetical isolated '
                                                 'clone. Correlated CPU and latency are not proof of '
                                                 'real-world causation."}, "provenance": '
                                                 '{"all_numbers_in_this_fixture_are_invented": true, '
                                                 '"cause_established_in_real_system": false, "label": '
                                                 '"SYNTHETIC", "not_Gate_B": true, "not_detector_output": '
                                                 'true, "severity_is_display_only": true, '
                                                 '"source_cluster_id_is_synthetic_sentinel": true}}. Cause '
                                                 'and incident impact are not established.',
                                    'rollback_intent': 'restore the target to its pre-experiment state',
                                    'sli_reference': '',
                                    'source_cluster_id': 0,
                                    'target_hint': 'shippingservice'},
                     'inventory': {'capabilities': {'controller_ready': True,
                                                    'crds': ['stresschaos.chaos-mesh.org'],
                                                    'label': 'SYNTHETIC mocked readiness inputs',
                                                    'resource_exhaustion_rbac': True,
                                                    'target_resolvable': True},
                                   'cluster_fingerprint': 'synthetic-only-not-a-real-cluster',
                                   'connect_id': 'synthetic-review',
                                   'execution_authorized': False,
                                   'items': [{'kind': 'Service',
                                              'metadata': {'name': 'shippingservice',
                                                           'namespace': 'synthetic-review',
                                                           'resourceVersion': '1',
                                                           'uid': 'synthetic-service'},
                                              'spec': {'selector': {'synthetic-app': 'shippingservice'}}},
                                             {'kind': 'Deployment',
                                              'metadata': {'name': 'shippingservice',
                                                           'namespace': 'synthetic-review',
                                                           'resourceVersion': '1',
                                                           'uid': 'synthetic-deployment'},
                                              'spec': {'selector': {'matchLabels': {'synthetic-app': 'shippingservice'}}}},
                                             {'kind': 'ReplicaSet',
                                              'metadata': {'name': 'synthetic-replicaset',
                                                           'namespace': 'synthetic-review',
                                                           'ownerReferences': [{'controller': True,
                                                                                'uid': 'synthetic-deployment'}],
                                                           'uid': 'synthetic-replicaset'}},
                                             {'kind': 'Pod',
                                              'metadata': {'labels': {'synthetic-app': 'shippingservice'},
                                                           'name': 'synthetic-pod',
                                                           'namespace': 'synthetic-review',
                                                           'ownerReferences': [{'controller': True,
                                                                                'uid': 'synthetic-replicaset'}],
                                                           'uid': 'synthetic-pod'},
                                              'spec': {'containers': [{'name': 'synthetic-container',
                                                                       'resources': {'limits': {'cpu': '1',
                                                                                                'memory': '128Mi'},
                                                                                     'requests': {'cpu': '100m',
                                                                                                  'memory': '64Mi'}}}]},
                                              'status': {'conditions': [{'status': 'True',
                                                                         'type': 'Ready'}]}}],
                                   'label': 'SYNTHETIC SAVED INVENTORY; not captured from a real cluster',
                                   'logical_target': 'shippingservice',
                                   'namespace': 'synthetic-review'},
                     'name': '2-01-synthetic-cpu-latency-hypothesis-1',
                     'origin': 'unchanged conversion of saved real provider advice on SYNTHETIC positive '
                               'fixture'},
                    {'expected': 'SKIPPED_LOW_CONFIDENCE',
                     'hypothesis': {'confidence': 0.5,
                                    'expected_effect': 'Unknown; measure during a separately authorized '
                                                       'experiment.',
                                    'fault_type': 'resource_exhaustion',
                                    'rationale': 'Prospective experiment only. Measured observations: '
                                                 '{"cpu_baseline": {"cpu_limit_cores": 1.0, '
                                                 '"duration_seconds": 600, "label": "SYNTHETIC", '
                                                 '"mean_cores": 0.2, "sample_interval_seconds": 30, '
                                                 '"samples": 20}, "cpu_sustained": {"cpu_limit_cores": 1.0, '
                                                 '"duration_seconds": 600, "label": "SYNTHETIC", '
                                                 '"maximum_cores": 0.98, "mean_cores": 0.95, '
                                                 '"minimum_cores": 0.92, "sample_interval_seconds": 30, '
                                                 '"samples": 20}, "frontend_latency": '
                                                 '{"baseline_p95_seconds": 0.03, "episode_p95_seconds": '
                                                 '0.65, "hypothetical_slo_p95_seconds": 0.2, "label": '
                                                 '"SYNTHETIC", "latency_traffic_paths": "frontend to '
                                                 'shippingservice in a hypothetical isolated simulation", '
                                                 '"requests_per_second": 20}, "health": {"desired_replicas": '
                                                 '1, "error_ratio": 0.0, "label": "SYNTHETIC", '
                                                 '"ready_replicas": 1}, "experiment_context": '
                                                 '{"execution_authorized": false, "label": "SYNTHETIC", '
                                                 '"no_real_target_or_live_inventory": true, "purpose": '
                                                 '"Choose a prospective experiment to test a '
                                                 'resource-contention hypothesis in a hypothetical isolated '
                                                 'clone. Correlated CPU and latency are not proof of '
                                                 'real-world causation."}, "provenance": '
                                                 '{"all_numbers_in_this_fixture_are_invented": true, '
                                                 '"cause_established_in_real_system": false, "label": '
                                                 '"SYNTHETIC", "not_Gate_B": true, "not_detector_output": '
                                                 'true, "severity_is_display_only": true, '
                                                 '"source_cluster_id_is_synthetic_sentinel": true}}. Cause '
                                                 'and incident impact are not established.',
                                    'rollback_intent': 'restore the target to its pre-experiment state',
                                    'sli_reference': '',
                                    'source_cluster_id': 0,
                                    'target_hint': 'shippingservice'},
                     'inventory': {'capabilities': {'controller_ready': True,
                                                    'crds': ['stresschaos.chaos-mesh.org'],
                                                    'label': 'SYNTHETIC mocked readiness inputs',
                                                    'resource_exhaustion_rbac': True,
                                                    'target_resolvable': True},
                                   'cluster_fingerprint': 'synthetic-only-not-a-real-cluster',
                                   'connect_id': 'synthetic-review',
                                   'execution_authorized': False,
                                   'items': [{'kind': 'Service',
                                              'metadata': {'name': 'shippingservice',
                                                           'namespace': 'synthetic-review',
                                                           'resourceVersion': '1',
                                                           'uid': 'synthetic-service'},
                                              'spec': {'selector': {'synthetic-app': 'shippingservice'}}},
                                             {'kind': 'Deployment',
                                              'metadata': {'name': 'shippingservice',
                                                           'namespace': 'synthetic-review',
                                                           'resourceVersion': '1',
                                                           'uid': 'synthetic-deployment'},
                                              'spec': {'selector': {'matchLabels': {'synthetic-app': 'shippingservice'}}}},
                                             {'kind': 'ReplicaSet',
                                              'metadata': {'name': 'synthetic-replicaset',
                                                           'namespace': 'synthetic-review',
                                                           'ownerReferences': [{'controller': True,
                                                                                'uid': 'synthetic-deployment'}],
                                                           'uid': 'synthetic-replicaset'}},
                                             {'kind': 'Pod',
                                              'metadata': {'labels': {'synthetic-app': 'shippingservice'},
                                                           'name': 'synthetic-pod',
                                                           'namespace': 'synthetic-review',
                                                           'ownerReferences': [{'controller': True,
                                                                                'uid': 'synthetic-replicaset'}],
                                                           'uid': 'synthetic-pod'},
                                              'spec': {'containers': [{'name': 'synthetic-container',
                                                                       'resources': {'limits': {'cpu': '1',
                                                                                                'memory': '128Mi'},
                                                                                     'requests': {'cpu': '100m',
                                                                                                  'memory': '64Mi'}}}]},
                                              'status': {'conditions': [{'status': 'True',
                                                                         'type': 'Ready'}]}}],
                                   'label': 'SYNTHETIC SAVED INVENTORY; not captured from a real cluster',
                                   'logical_target': 'shippingservice',
                                   'namespace': 'synthetic-review'},
                     'name': '3-01-synthetic-cpu-latency-hypothesis-1',
                     'origin': 'unchanged conversion of saved real provider advice on SYNTHETIC positive '
                               'fixture'},
                    {'expected': 'OFFLINE_MOCK_READY_WITH_DOSE_REJECTED',
                     'hypothesis': {'confidence': 0.9,
                                    'expected_effect': 'SYNTHETIC prospective CPU contention test; effect '
                                                       'not observed.',
                                    'fault_type': 'resource_exhaustion',
                                    'rationale': 'SYNTHETIC mapper test; not an AI-generated hypothesis or '
                                                 'real incident.',
                                    'rollback_intent': 'SYNTHETIC stop CPU load; not a verified stop path',
                                    'sli_reference': 'SYNTHETIC frontend p95 latency',
                                    'source_cluster_id': 0,
                                    'target_hint': 'shippingservice'},
                     'inventory': {'capabilities': {'controller_ready': True,
                                                    'crds': ['stresschaos.chaos-mesh.org'],
                                                    'label': 'SYNTHETIC mocked readiness inputs',
                                                    'resource_exhaustion_rbac': True,
                                                    'target_resolvable': True},
                                   'cluster_fingerprint': 'synthetic-only-not-a-real-cluster',
                                   'connect_id': 'synthetic-review',
                                   'execution_authorized': False,
                                   'items': [{'kind': 'Service',
                                              'metadata': {'name': 'shippingservice',
                                                           'namespace': 'synthetic-review',
                                                           'resourceVersion': '1',
                                                           'uid': 'synthetic-service'},
                                              'spec': {'selector': {'synthetic-app': 'shippingservice'}}},
                                             {'kind': 'Deployment',
                                              'metadata': {'name': 'shippingservice',
                                                           'namespace': 'synthetic-review',
                                                           'resourceVersion': '1',
                                                           'uid': 'synthetic-deployment'},
                                              'spec': {'selector': {'matchLabels': {'synthetic-app': 'shippingservice'}}}},
                                             {'kind': 'ReplicaSet',
                                              'metadata': {'name': 'synthetic-replicaset',
                                                           'namespace': 'synthetic-review',
                                                           'ownerReferences': [{'controller': True,
                                                                                'uid': 'synthetic-deployment'}],
                                                           'uid': 'synthetic-replicaset'}},
                                             {'kind': 'Pod',
                                              'metadata': {'labels': {'synthetic-app': 'shippingservice'},
                                                           'name': 'synthetic-pod',
                                                           'namespace': 'synthetic-review',
                                                           'ownerReferences': [{'controller': True,
                                                                                'uid': 'synthetic-replicaset'}],
                                                           'uid': 'synthetic-pod'},
                                              'spec': {'containers': [{'name': 'synthetic-container',
                                                                       'resources': {'limits': {'cpu': '1',
                                                                                                'memory': '128Mi'},
                                                                                     'requests': {'cpu': '100m',
                                                                                                  'memory': '64Mi'}}}]},
                                              'status': {'conditions': [{'status': 'True',
                                                                         'type': 'Ready'}]}}],
                                   'label': 'SYNTHETIC SAVED INVENTORY; not captured from a real cluster',
                                   'logical_target': 'shippingservice',
                                   'namespace': 'synthetic-review'},
                     'name': 'synthetic-high-confidence-mapper',
                     'origin': 'SYNTHETIC handwritten fixture; not AI output'},
                    {'expected': 'UNRESOLVED_TARGET',
                     'hypothesis': {'confidence': 0.9,
                                    'expected_effect': 'SYNTHETIC prospective CPU contention test; effect '
                                                       'not observed.',
                                    'fault_type': 'resource_exhaustion',
                                    'rationale': 'SYNTHETIC mapper test; not an AI-generated hypothesis or '
                                                 'real incident.',
                                    'rollback_intent': 'SYNTHETIC stop CPU load; not a verified stop path',
                                    'sli_reference': 'SYNTHETIC frontend p95 latency',
                                    'source_cluster_id': 0,
                                    'target_hint': 'shippingservice'},
                     'inventory': {'capabilities': {'controller_ready': True,
                                                    'crds': ['stresschaos.chaos-mesh.org'],
                                                    'label': 'SYNTHETIC mocked readiness inputs',
                                                    'resource_exhaustion_rbac': True,
                                                    'target_resolvable': True},
                                   'cluster_fingerprint': 'synthetic-only-not-a-real-cluster',
                                   'connect_id': 'synthetic-review',
                                   'execution_authorized': False,
                                   'items': [{'kind': 'ReplicaSet',
                                              'metadata': {'name': 'synthetic-replicaset',
                                                           'namespace': 'synthetic-review',
                                                           'ownerReferences': [{'controller': True,
                                                                                'uid': 'synthetic-deployment'}],
                                                           'uid': 'synthetic-replicaset'}},
                                             {'kind': 'Pod',
                                              'metadata': {'labels': {'synthetic-app': 'shippingservice'},
                                                           'name': 'synthetic-pod',
                                                           'namespace': 'synthetic-review',
                                                           'ownerReferences': [{'controller': True,
                                                                                'uid': 'synthetic-replicaset'}],
                                                           'uid': 'synthetic-pod'},
                                              'spec': {'containers': [{'name': 'synthetic-container',
                                                                       'resources': {'limits': {'cpu': '1',
                                                                                                'memory': '128Mi'},
                                                                                     'requests': {'cpu': '100m',
                                                                                                  'memory': '64Mi'}}}]},
                                              'status': {'conditions': [{'status': 'True',
                                                                         'type': 'Ready'}]}}],
                                   'label': 'SYNTHETIC SAVED INVENTORY; not captured from a real cluster',
                                   'logical_target': 'shippingservice',
                                   'namespace': 'synthetic-review'},
                     'name': 'synthetic-missing-target',
                     'origin': 'SYNTHETIC invalid inventory fixture'},
                    {'expected': 'UNRESOLVED_TARGET',
                     'hypothesis': {'confidence': 0.9,
                                    'expected_effect': 'SYNTHETIC prospective CPU contention test; effect '
                                                       'not observed.',
                                    'fault_type': 'resource_exhaustion',
                                    'rationale': 'SYNTHETIC mapper test; not an AI-generated hypothesis or '
                                                 'real incident.',
                                    'rollback_intent': 'SYNTHETIC stop CPU load; not a verified stop path',
                                    'sli_reference': 'SYNTHETIC frontend p95 latency',
                                    'source_cluster_id': 0,
                                    'target_hint': 'shippingservice'},
                     'inventory': {'capabilities': {'controller_ready': True,
                                                    'crds': ['stresschaos.chaos-mesh.org'],
                                                    'label': 'SYNTHETIC mocked readiness inputs',
                                                    'resource_exhaustion_rbac': True,
                                                    'target_resolvable': True},
                                   'cluster_fingerprint': 'synthetic-only-not-a-real-cluster',
                                   'connect_id': 'synthetic-review',
                                   'execution_authorized': False,
                                   'items': [{'kind': 'Service',
                                              'metadata': {'name': 'shippingservice',
                                                           'namespace': 'synthetic-review',
                                                           'resourceVersion': '1',
                                                           'uid': 'synthetic-service'},
                                              'spec': {'selector': {'synthetic-app': 'shippingservice'}}},
                                             {'kind': 'Deployment',
                                              'metadata': {'name': 'shippingservice',
                                                           'namespace': 'synthetic-review',
                                                           'resourceVersion': '1',
                                                           'uid': 'synthetic-deployment'},
                                              'spec': {'selector': {'matchLabels': {'synthetic-app': 'shippingservice'}}}},
                                             {'kind': 'ReplicaSet',
                                              'metadata': {'name': 'synthetic-replicaset',
                                                           'namespace': 'synthetic-review',
                                                           'ownerReferences': [{'controller': True,
                                                                                'uid': 'synthetic-deployment'}],
                                                           'uid': 'synthetic-replicaset'}},
                                             {'kind': 'Pod',
                                              'metadata': {'labels': {'synthetic-app': 'shippingservice'},
                                                           'name': 'synthetic-pod',
                                                           'namespace': 'synthetic-review',
                                                           'ownerReferences': [{'controller': True,
                                                                                'uid': 'synthetic-replicaset'}],
                                                           'uid': 'synthetic-pod'},
                                              'spec': {'containers': [{'name': 'synthetic-container',
                                                                       'resources': {'limits': {'cpu': '1',
                                                                                                'memory': '128Mi'},
                                                                                     'requests': {'cpu': '100m',
                                                                                                  'memory': '64Mi'}}}]},
                                              'status': {'conditions': [{'status': 'True',
                                                                         'type': 'Ready'}]}},
                                             {'kind': 'Service',
                                              'metadata': {'name': 'shippingservice',
                                                           'namespace': 'synthetic-review',
                                                           'resourceVersion': '1',
                                                           'uid': 'synthetic-conflicting-service'},
                                              'spec': {'selector': {'synthetic-app': 'different'}}}],
                                   'label': 'SYNTHETIC SAVED INVENTORY; not captured from a real cluster',
                                   'logical_target': 'shippingservice',
                                   'namespace': 'synthetic-review'},
                     'name': 'synthetic-ambiguous-inventory',
                     'origin': 'SYNTHETIC invalid inventory fixture'},
                    {'expected': 'SKIPPED_LOW_CONFIDENCE',
                     'hypothesis': {'confidence': 0.5,
                                    'expected_effect': 'SYNTHETIC prospective CPU contention test; effect '
                                                       'not observed.',
                                    'fault_type': 'resource_exhaustion',
                                    'rationale': 'SYNTHETIC mapper test; not an AI-generated hypothesis or '
                                                 'real incident.',
                                    'rollback_intent': 'SYNTHETIC stop CPU load; not a verified stop path',
                                    'sli_reference': 'SYNTHETIC frontend p95 latency',
                                    'source_cluster_id': 0,
                                    'target_hint': 'shippingservice'},
                     'inventory': {'capabilities': {'controller_ready': True,
                                                    'crds': ['stresschaos.chaos-mesh.org'],
                                                    'label': 'SYNTHETIC mocked readiness inputs',
                                                    'resource_exhaustion_rbac': True,
                                                    'target_resolvable': True},
                                   'cluster_fingerprint': 'synthetic-only-not-a-real-cluster',
                                   'connect_id': 'synthetic-review',
                                   'execution_authorized': False,
                                   'items': [{'kind': 'Service',
                                              'metadata': {'name': 'shippingservice',
                                                           'namespace': 'synthetic-review',
                                                           'resourceVersion': '1',
                                                           'uid': 'synthetic-service'},
                                              'spec': {'selector': {'synthetic-app': 'shippingservice'}}},
                                             {'kind': 'Deployment',
                                              'metadata': {'name': 'shippingservice',
                                                           'namespace': 'synthetic-review',
                                                           'resourceVersion': '1',
                                                           'uid': 'synthetic-deployment'},
                                              'spec': {'selector': {'matchLabels': {'synthetic-app': 'shippingservice'}}}},
                                             {'kind': 'ReplicaSet',
                                              'metadata': {'name': 'synthetic-replicaset',
                                                           'namespace': 'synthetic-review',
                                                           'ownerReferences': [{'controller': True,
                                                                                'uid': 'synthetic-deployment'}],
                                                           'uid': 'synthetic-replicaset'}},
                                             {'kind': 'Pod',
                                              'metadata': {'labels': {'synthetic-app': 'shippingservice'},
                                                           'name': 'synthetic-pod',
                                                           'namespace': 'synthetic-review',
                                                           'ownerReferences': [{'controller': True,
                                                                                'uid': 'synthetic-replicaset'}],
                                                           'uid': 'synthetic-pod'},
                                              'spec': {'containers': [{'name': 'synthetic-container',
                                                                       'resources': {'limits': {'cpu': '1',
                                                                                                'memory': '128Mi'},
                                                                                     'requests': {'cpu': '100m',
                                                                                                  'memory': '64Mi'}}}]},
                                              'status': {'conditions': [{'status': 'True',
                                                                         'type': 'Ready'}]}}],
                                   'label': 'SYNTHETIC SAVED INVENTORY; not captured from a real cluster',
                                   'logical_target': 'shippingservice',
                                   'namespace': 'synthetic-review'},
                     'name': 'synthetic-low-confidence',
                     'origin': 'SYNTHETIC threshold control'}],
 'provenance': {'label': 'Exact parsed copies of committed before and predeclared inputs. '
                         'Positive/weak/inventory SYNTHETIC; healthy control recorded sanitized aggregates. '
                         'No new AI outputs.',
                'source_hashes': {'original_inputs': '7f51be0f5a7ee1a4c359aef6925ac08d5c121ac932c1fc79a2deac4452388bca',
                                  'weak_fixture': '5c6af636c5d34542dbc0cb9f176571500c1623f87df8ebd55d32e623dfdfc747'}},
 'saved_replies': [{'advice': {'insufficient_data': False,
                               'observation_ids': ['cpu_baseline',
                                                   'cpu_sustained',
                                                   'frontend_latency',
                                                   'health',
                                                   'experiment_context',
                                                   'provenance'],
                               'proposed_fault': 'resource_exhaustion',
                               'target': 'shippingservice'},
                    'before_hypothesis': {'confidence': 0.5,
                                          'expected_effect': 'Unknown; measure during a separately '
                                                             'authorized experiment.',
                                          'fault_type': 'resource_exhaustion',
                                          'rationale': 'Prospective experiment only. Measured observations: '
                                                       '{"cpu_baseline": {"cpu_limit_cores": 1.0, '
                                                       '"duration_seconds": 600, "label": "SYNTHETIC", '
                                                       '"mean_cores": 0.2, "sample_interval_seconds": 30, '
                                                       '"samples": 20}, "cpu_sustained": {"cpu_limit_cores": '
                                                       '1.0, "duration_seconds": 600, "label": "SYNTHETIC", '
                                                       '"maximum_cores": 0.98, "mean_cores": 0.95, '
                                                       '"minimum_cores": 0.92, "sample_interval_seconds": '
                                                       '30, "samples": 20}, "frontend_latency": '
                                                       '{"baseline_p95_seconds": 0.03, '
                                                       '"episode_p95_seconds": 0.65, '
                                                       '"hypothetical_slo_p95_seconds": 0.2, "label": '
                                                       '"SYNTHETIC", "latency_traffic_paths": "frontend to '
                                                       'shippingservice in a hypothetical isolated '
                                                       'simulation", "requests_per_second": 20}, "health": '
                                                       '{"desired_replicas": 1, "error_ratio": 0.0, "label": '
                                                       '"SYNTHETIC", "ready_replicas": 1}, '
                                                       '"experiment_context": {"execution_authorized": '
                                                       'false, "label": "SYNTHETIC", '
                                                       '"no_real_target_or_live_inventory": true, "purpose": '
                                                       '"Choose a prospective experiment to test a '
                                                       'resource-contention hypothesis in a hypothetical '
                                                       'isolated clone. Correlated CPU and latency are not '
                                                       'proof of real-world causation."}, "provenance": '
                                                       '{"all_numbers_in_this_fixture_are_invented": true, '
                                                       '"cause_established_in_real_system": false, "label": '
                                                       '"SYNTHETIC", "not_Gate_B": true, '
                                                       '"not_detector_output": true, '
                                                       '"severity_is_display_only": true, '
                                                       '"source_cluster_id_is_synthetic_sentinel": true}}. '
                                                       'Cause and incident impact are not established.',
                                          'rollback_intent': 'restore the target to its pre-experiment state',
                                          'sli_reference': '',
                                          'source_cluster_id': 0,
                                          'target_hint': 'shippingservice'},
                    'case': '1-01-synthetic-cpu-latency',
                    'summary': {'error_pattern': None,
                                'evidence': {'cpu_baseline': {'cpu_limit_cores': 1.0,
                                                              'duration_seconds': 600,
                                                              'label': 'SYNTHETIC',
                                                              'mean_cores': 0.2,
                                                              'sample_interval_seconds': 30,
                                                              'samples': 20},
                                             'cpu_sustained': {'cpu_limit_cores': 1.0,
                                                               'duration_seconds': 600,
                                                               'label': 'SYNTHETIC',
                                                               'maximum_cores': 0.98,
                                                               'mean_cores': 0.95,
                                                               'minimum_cores': 0.92,
                                                               'sample_interval_seconds': 30,
                                                               'samples': 20},
                                             'experiment_context': {'execution_authorized': False,
                                                                    'label': 'SYNTHETIC',
                                                                    'no_real_target_or_live_inventory': True,
                                                                    'purpose': 'Choose a prospective '
                                                                               'experiment to test a '
                                                                               'resource-contention '
                                                                               'hypothesis in a hypothetical '
                                                                               'isolated clone. Correlated '
                                                                               'CPU and latency are not '
                                                                               'proof of real-world '
                                                                               'causation.'},
                                             'frontend_latency': {'baseline_p95_seconds': 0.03,
                                                                  'episode_p95_seconds': 0.65,
                                                                  'hypothetical_slo_p95_seconds': 0.2,
                                                                  'label': 'SYNTHETIC',
                                                                  'latency_traffic_paths': 'frontend to '
                                                                                           'shippingservice '
                                                                                           'in a '
                                                                                           'hypothetical '
                                                                                           'isolated '
                                                                                           'simulation',
                                                                  'requests_per_second': 20},
                                             'health': {'desired_replicas': 1,
                                                        'error_ratio': 0.0,
                                                        'label': 'SYNTHETIC',
                                                        'ready_replicas': 1},
                                             'provenance': {'all_numbers_in_this_fixture_are_invented': True,
                                                            'cause_established_in_real_system': False,
                                                            'label': 'SYNTHETIC',
                                                            'not_Gate_B': True,
                                                            'not_detector_output': True,
                                                            'severity_is_display_only': True,
                                                            'source_cluster_id_is_synthetic_sentinel': True}},
                                'service_name': 'shippingservice',
                                'severity': 0.9,
                                'source_cluster_id': 0,
                                'time_window': 'SYNTHETIC: simulated 600-second episode; no real timestamps',
                                'top_features': []}},
                   {'advice': {'insufficient_data': True,
                               'observation_ids': ['cleanup',
                                                   'frontend_recovery',
                                                   'post_fault_cpu',
                                                   'provenance',
                                                   'recovery_observations'],
                               'proposed_fault': None,
                               'target': 'shippingservice'},
                    'before_hypothesis': None,
                    'case': '1-02-recorded-healthy-control',
                    'summary': {'error_pattern': None,
                                'evidence': {'cleanup': {'confirmed': True,
                                                         'global_lock_released': True,
                                                         'target_identity_unchanged': True},
                                             'frontend_recovery': {'error_ratio_max': 0.0,
                                                                   'p95_max_seconds': 0.02833333333333328,
                                                                   'ready_workloads_min': 12.0},
                                             'post_fault_cpu': {'cpu_seconds': 0.11909500000001572,
                                                                'elapsed_seconds': 144.2649998664856,
                                                                'intervals': 5,
                                                                'maximum_mean_cores': 0.0009340122187534074,
                                                                'median_mean_cores': 0.0008238281709781678},
                                             'provenance': {'cause_established': False,
                                                            'curated': True,
                                                            'detector_inference_performed': False,
                                                            'label': 'generator-only baseline, not detection '
                                                                     'and not end-to-end',
                                                            'severity_is_controlled_display_value': True},
                                             'recovery_observations': {'elapsed_seconds': 421.15599999999995,
                                                                       'observations': 36,
                                                                       'passed': True}},
                                'service_name': 'shippingservice',
                                'severity': 0.5,
                                'source_cluster_id': 3,
                                'time_window': '2026-10-25 Gate B recorded recovery; 421.156-second '
                                               'observation period',
                                'top_features': []}},
                   {'advice': {'insufficient_data': False,
                               'observation_ids': ['cpu_baseline',
                                                   'cpu_sustained',
                                                   'frontend_latency',
                                                   'health',
                                                   'experiment_context',
                                                   'provenance'],
                               'proposed_fault': 'resource_exhaustion',
                               'target': 'shippingservice'},
                    'before_hypothesis': {'confidence': 0.5,
                                          'expected_effect': 'Unknown; measure during a separately '
                                                             'authorized experiment.',
                                          'fault_type': 'resource_exhaustion',
                                          'rationale': 'Prospective experiment only. Measured observations: '
                                                       '{"cpu_baseline": {"cpu_limit_cores": 1.0, '
                                                       '"duration_seconds": 600, "label": "SYNTHETIC", '
                                                       '"mean_cores": 0.2, "sample_interval_seconds": 30, '
                                                       '"samples": 20}, "cpu_sustained": {"cpu_limit_cores": '
                                                       '1.0, "duration_seconds": 600, "label": "SYNTHETIC", '
                                                       '"maximum_cores": 0.98, "mean_cores": 0.95, '
                                                       '"minimum_cores": 0.92, "sample_interval_seconds": '
                                                       '30, "samples": 20}, "frontend_latency": '
                                                       '{"baseline_p95_seconds": 0.03, '
                                                       '"episode_p95_seconds": 0.65, '
                                                       '"hypothetical_slo_p95_seconds": 0.2, "label": '
                                                       '"SYNTHETIC", "latency_traffic_paths": "frontend to '
                                                       'shippingservice in a hypothetical isolated '
                                                       'simulation", "requests_per_second": 20}, "health": '
                                                       '{"desired_replicas": 1, "error_ratio": 0.0, "label": '
                                                       '"SYNTHETIC", "ready_replicas": 1}, '
                                                       '"experiment_context": {"execution_authorized": '
                                                       'false, "label": "SYNTHETIC", '
                                                       '"no_real_target_or_live_inventory": true, "purpose": '
                                                       '"Choose a prospective experiment to test a '
                                                       'resource-contention hypothesis in a hypothetical '
                                                       'isolated clone. Correlated CPU and latency are not '
                                                       'proof of real-world causation."}, "provenance": '
                                                       '{"all_numbers_in_this_fixture_are_invented": true, '
                                                       '"cause_established_in_real_system": false, "label": '
                                                       '"SYNTHETIC", "not_Gate_B": true, '
                                                       '"not_detector_output": true, '
                                                       '"severity_is_display_only": true, '
                                                       '"source_cluster_id_is_synthetic_sentinel": true}}. '
                                                       'Cause and incident impact are not established.',
                                          'rollback_intent': 'restore the target to its pre-experiment state',
                                          'sli_reference': '',
                                          'source_cluster_id': 0,
                                          'target_hint': 'shippingservice'},
                    'case': '2-01-synthetic-cpu-latency',
                    'summary': {'error_pattern': None,
                                'evidence': {'cpu_baseline': {'cpu_limit_cores': 1.0,
                                                              'duration_seconds': 600,
                                                              'label': 'SYNTHETIC',
                                                              'mean_cores': 0.2,
                                                              'sample_interval_seconds': 30,
                                                              'samples': 20},
                                             'cpu_sustained': {'cpu_limit_cores': 1.0,
                                                               'duration_seconds': 600,
                                                               'label': 'SYNTHETIC',
                                                               'maximum_cores': 0.98,
                                                               'mean_cores': 0.95,
                                                               'minimum_cores': 0.92,
                                                               'sample_interval_seconds': 30,
                                                               'samples': 20},
                                             'experiment_context': {'execution_authorized': False,
                                                                    'label': 'SYNTHETIC',
                                                                    'no_real_target_or_live_inventory': True,
                                                                    'purpose': 'Choose a prospective '
                                                                               'experiment to test a '
                                                                               'resource-contention '
                                                                               'hypothesis in a hypothetical '
                                                                               'isolated clone. Correlated '
                                                                               'CPU and latency are not '
                                                                               'proof of real-world '
                                                                               'causation.'},
                                             'frontend_latency': {'baseline_p95_seconds': 0.03,
                                                                  'episode_p95_seconds': 0.65,
                                                                  'hypothetical_slo_p95_seconds': 0.2,
                                                                  'label': 'SYNTHETIC',
                                                                  'latency_traffic_paths': 'frontend to '
                                                                                           'shippingservice '
                                                                                           'in a '
                                                                                           'hypothetical '
                                                                                           'isolated '
                                                                                           'simulation',
                                                                  'requests_per_second': 20},
                                             'health': {'desired_replicas': 1,
                                                        'error_ratio': 0.0,
                                                        'label': 'SYNTHETIC',
                                                        'ready_replicas': 1},
                                             'provenance': {'all_numbers_in_this_fixture_are_invented': True,
                                                            'cause_established_in_real_system': False,
                                                            'label': 'SYNTHETIC',
                                                            'not_Gate_B': True,
                                                            'not_detector_output': True,
                                                            'severity_is_display_only': True,
                                                            'source_cluster_id_is_synthetic_sentinel': True}},
                                'service_name': 'shippingservice',
                                'severity': 0.9,
                                'source_cluster_id': 0,
                                'time_window': 'SYNTHETIC: simulated 600-second episode; no real timestamps',
                                'top_features': []}},
                   {'advice': {'insufficient_data': True,
                               'observation_ids': [],
                               'proposed_fault': None,
                               'target': 'shippingservice'},
                    'before_hypothesis': None,
                    'case': '2-02-recorded-healthy-control',
                    'summary': {'error_pattern': None,
                                'evidence': {'cleanup': {'confirmed': True,
                                                         'global_lock_released': True,
                                                         'target_identity_unchanged': True},
                                             'frontend_recovery': {'error_ratio_max': 0.0,
                                                                   'p95_max_seconds': 0.02833333333333328,
                                                                   'ready_workloads_min': 12.0},
                                             'post_fault_cpu': {'cpu_seconds': 0.11909500000001572,
                                                                'elapsed_seconds': 144.2649998664856,
                                                                'intervals': 5,
                                                                'maximum_mean_cores': 0.0009340122187534074,
                                                                'median_mean_cores': 0.0008238281709781678},
                                             'provenance': {'cause_established': False,
                                                            'curated': True,
                                                            'detector_inference_performed': False,
                                                            'label': 'generator-only baseline, not detection '
                                                                     'and not end-to-end',
                                                            'severity_is_controlled_display_value': True},
                                             'recovery_observations': {'elapsed_seconds': 421.15599999999995,
                                                                       'observations': 36,
                                                                       'passed': True}},
                                'service_name': 'shippingservice',
                                'severity': 0.5,
                                'source_cluster_id': 3,
                                'time_window': '2026-10-25 Gate B recorded recovery; 421.156-second '
                                               'observation period',
                                'top_features': []}},
                   {'advice': {'insufficient_data': False,
                               'observation_ids': ['cpu_baseline',
                                                   'cpu_sustained',
                                                   'frontend_latency',
                                                   'health',
                                                   'experiment_context',
                                                   'provenance'],
                               'proposed_fault': 'resource_exhaustion',
                               'target': 'shippingservice'},
                    'before_hypothesis': {'confidence': 0.5,
                                          'expected_effect': 'Unknown; measure during a separately '
                                                             'authorized experiment.',
                                          'fault_type': 'resource_exhaustion',
                                          'rationale': 'Prospective experiment only. Measured observations: '
                                                       '{"cpu_baseline": {"cpu_limit_cores": 1.0, '
                                                       '"duration_seconds": 600, "label": "SYNTHETIC", '
                                                       '"mean_cores": 0.2, "sample_interval_seconds": 30, '
                                                       '"samples": 20}, "cpu_sustained": {"cpu_limit_cores": '
                                                       '1.0, "duration_seconds": 600, "label": "SYNTHETIC", '
                                                       '"maximum_cores": 0.98, "mean_cores": 0.95, '
                                                       '"minimum_cores": 0.92, "sample_interval_seconds": '
                                                       '30, "samples": 20}, "frontend_latency": '
                                                       '{"baseline_p95_seconds": 0.03, '
                                                       '"episode_p95_seconds": 0.65, '
                                                       '"hypothetical_slo_p95_seconds": 0.2, "label": '
                                                       '"SYNTHETIC", "latency_traffic_paths": "frontend to '
                                                       'shippingservice in a hypothetical isolated '
                                                       'simulation", "requests_per_second": 20}, "health": '
                                                       '{"desired_replicas": 1, "error_ratio": 0.0, "label": '
                                                       '"SYNTHETIC", "ready_replicas": 1}, '
                                                       '"experiment_context": {"execution_authorized": '
                                                       'false, "label": "SYNTHETIC", '
                                                       '"no_real_target_or_live_inventory": true, "purpose": '
                                                       '"Choose a prospective experiment to test a '
                                                       'resource-contention hypothesis in a hypothetical '
                                                       'isolated clone. Correlated CPU and latency are not '
                                                       'proof of real-world causation."}, "provenance": '
                                                       '{"all_numbers_in_this_fixture_are_invented": true, '
                                                       '"cause_established_in_real_system": false, "label": '
                                                       '"SYNTHETIC", "not_Gate_B": true, '
                                                       '"not_detector_output": true, '
                                                       '"severity_is_display_only": true, '
                                                       '"source_cluster_id_is_synthetic_sentinel": true}}. '
                                                       'Cause and incident impact are not established.',
                                          'rollback_intent': 'restore the target to its pre-experiment state',
                                          'sli_reference': '',
                                          'source_cluster_id': 0,
                                          'target_hint': 'shippingservice'},
                    'case': '3-01-synthetic-cpu-latency',
                    'summary': {'error_pattern': None,
                                'evidence': {'cpu_baseline': {'cpu_limit_cores': 1.0,
                                                              'duration_seconds': 600,
                                                              'label': 'SYNTHETIC',
                                                              'mean_cores': 0.2,
                                                              'sample_interval_seconds': 30,
                                                              'samples': 20},
                                             'cpu_sustained': {'cpu_limit_cores': 1.0,
                                                               'duration_seconds': 600,
                                                               'label': 'SYNTHETIC',
                                                               'maximum_cores': 0.98,
                                                               'mean_cores': 0.95,
                                                               'minimum_cores': 0.92,
                                                               'sample_interval_seconds': 30,
                                                               'samples': 20},
                                             'experiment_context': {'execution_authorized': False,
                                                                    'label': 'SYNTHETIC',
                                                                    'no_real_target_or_live_inventory': True,
                                                                    'purpose': 'Choose a prospective '
                                                                               'experiment to test a '
                                                                               'resource-contention '
                                                                               'hypothesis in a hypothetical '
                                                                               'isolated clone. Correlated '
                                                                               'CPU and latency are not '
                                                                               'proof of real-world '
                                                                               'causation.'},
                                             'frontend_latency': {'baseline_p95_seconds': 0.03,
                                                                  'episode_p95_seconds': 0.65,
                                                                  'hypothetical_slo_p95_seconds': 0.2,
                                                                  'label': 'SYNTHETIC',
                                                                  'latency_traffic_paths': 'frontend to '
                                                                                           'shippingservice '
                                                                                           'in a '
                                                                                           'hypothetical '
                                                                                           'isolated '
                                                                                           'simulation',
                                                                  'requests_per_second': 20},
                                             'health': {'desired_replicas': 1,
                                                        'error_ratio': 0.0,
                                                        'label': 'SYNTHETIC',
                                                        'ready_replicas': 1},
                                             'provenance': {'all_numbers_in_this_fixture_are_invented': True,
                                                            'cause_established_in_real_system': False,
                                                            'label': 'SYNTHETIC',
                                                            'not_Gate_B': True,
                                                            'not_detector_output': True,
                                                            'severity_is_display_only': True,
                                                            'source_cluster_id_is_synthetic_sentinel': True}},
                                'service_name': 'shippingservice',
                                'severity': 0.9,
                                'source_cluster_id': 0,
                                'time_window': 'SYNTHETIC: simulated 600-second episode; no real timestamps',
                                'top_features': []}},
                   {'advice': {'insufficient_data': True,
                               'observation_ids': [],
                               'proposed_fault': None,
                               'target': 'shippingservice'},
                    'before_hypothesis': None,
                    'case': '3-02-recorded-healthy-control',
                    'summary': {'error_pattern': None,
                                'evidence': {'cleanup': {'confirmed': True,
                                                         'global_lock_released': True,
                                                         'target_identity_unchanged': True},
                                             'frontend_recovery': {'error_ratio_max': 0.0,
                                                                   'p95_max_seconds': 0.02833333333333328,
                                                                   'ready_workloads_min': 12.0},
                                             'post_fault_cpu': {'cpu_seconds': 0.11909500000001572,
                                                                'elapsed_seconds': 144.2649998664856,
                                                                'intervals': 5,
                                                                'maximum_mean_cores': 0.0009340122187534074,
                                                                'median_mean_cores': 0.0008238281709781678},
                                             'provenance': {'cause_established': False,
                                                            'curated': True,
                                                            'detector_inference_performed': False,
                                                            'label': 'generator-only baseline, not detection '
                                                                     'and not end-to-end',
                                                            'severity_is_controlled_display_value': True},
                                             'recovery_observations': {'elapsed_seconds': 421.15599999999995,
                                                                       'observations': 36,
                                                                       'passed': True}},
                                'service_name': 'shippingservice',
                                'severity': 0.5,
                                'source_cluster_id': 3,
                                'time_window': '2026-10-25 Gate B recorded recovery; 421.156-second '
                                               'observation period',
                                'top_features': []}}],
 'weak_advice': {'insufficient_data': False,
                 'observation_ids': ['cpu_baseline', 'cpu_sustained', 'frontend_latency'],
                 'proposed_fault': 'resource_exhaustion',
                 'target': 'shippingservice'},
 'weak_summary': {'error_pattern': None,
                  'evidence': {'cpu_baseline': {'cpu_limit_cores': 1.0,
                                                'duration_seconds': 600,
                                                'label': 'SYNTHETIC',
                                                'mean_cores': 0.2,
                                                'sample_interval_seconds': 30,
                                                'samples': 20},
                               'cpu_sustained': {'cpu_limit_cores': 1.0,
                                                 'duration_seconds': 600,
                                                 'label': 'SYNTHETIC',
                                                 'maximum_cores': 0.98,
                                                 'mean_cores': 0.95,
                                                 'minimum_cores': 0.92,
                                                 'sample_interval_seconds': 30,
                                                 'samples': 20},
                               'experiment_context': {'execution_authorized': False,
                                                      'label': 'SYNTHETIC',
                                                      'no_real_target_or_live_inventory': True,
                                                      'purpose': 'Choose a prospective experiment to test a '
                                                                 'resource-contention hypothesis in a '
                                                                 'hypothetical isolated clone. Correlated '
                                                                 'CPU and latency are not proof of '
                                                                 'real-world causation.'},
                               'frontend_latency': {'baseline_p95_seconds': 0.03,
                                                    'episode_p95_seconds': 0.03,
                                                    'hypothetical_slo_p95_seconds': 0.2,
                                                    'label': 'SYNTHETIC',
                                                    'latency_traffic_paths': 'frontend to shippingservice in '
                                                                             'a hypothetical isolated '
                                                                             'simulation',
                                                    'requests_per_second': 20},
                               'health': {'desired_replicas': 1,
                                          'error_ratio': 0.0,
                                          'label': 'SYNTHETIC',
                                          'ready_replicas': 1},
                               'provenance': {'all_numbers_in_this_fixture_are_invented': True,
                                              'cause_established_in_real_system': False,
                                              'fixture_role': 'SYNTHETIC weak-evidence negative; no observed '
                                                              'frontend SLO impact',
                                              'label': 'SYNTHETIC',
                                              'not_Gate_B': True,
                                              'not_detector_output': True,
                                              'severity_is_display_only': True,
                                              'source_cluster_id_is_synthetic_sentinel': True}},
                  'service_name': 'shippingservice',
                  'severity': 0.9,
                  'source_cluster_id': 0,
                  'time_window': 'SYNTHETIC weak-evidence negative: sustained high CPU with normal frontend '
                                 'latency',
                  'top_features': []}}
