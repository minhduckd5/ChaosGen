# Runnable Scenario Contract cho Telemetry & Advisor — v3

## Tóm tắt

ChaosGen tuân theo closed loop trong `docs/archify`:

`Telemetry -> Anomaly Candidate -> Gatekeeper Eligibility -> Describe/Known Pattern -> Runnable Scenario Compiler -> REAL/CHRONIC + Runnable Scenario -> HITL -> Arm Preflight -> Inject -> Evaluate -> Rollback/Recovery -> Learning`.

Gatekeeper chỉ quyết định `NOISE`, `TRANSIENT` hoặc `ELIGIBLE`; nó chưa finalize `REAL/CHRONIC`. `REAL` hoặc `CHRONIC` chỉ tồn tại khi candidate đã compile thành công ít nhất một scenario runnable. Mỗi `REAL/CHRONIC` phải tham chiếu ít nhất một `scenario_id`, và mỗi generated scenario phải tham chiếu ngược về incident cùng telemetry provenance.

Không tìm thấy eligible anomaly thì 0 scenario và không có `REAL/CHRONIC`; đây là kết quả hợp lệ. Candidate không resolve/compile được dùng trạng thái `UNRESOLVED_TARGET`, `INSUFFICIENT_EVIDENCE`, `UNSUPPORTED_FAULT` hoặc `REQUIRES_SETUP`, không được trình bày như `REAL/CHRONIC`.

`generated_experiments` và Pending chỉ chứa scenario **đủ điều kiện Arm tại thời điểm tạo**. `REQUIRES_SETUP` là trạng thái chuẩn bị của eligible candidate, chưa phải final incident verdict và chưa vào Pending. Sau Prepare, hệ thống probe và compile lại; chỉ bản mới đạt contract mới được finalize `REAL/CHRONIC`. Ngay trước Arm, hệ thống kiểm lại; nếu cluster đã đổi, scenario bị vô hiệu hóa và không inject.

Contract áp dụng cho mọi môi trường. Triển khai, kiểm chứng live Kubernetes trước rồi đến Docker. Host, serverless và module mô phỏng trả trạng thái không hỗ trợ rõ ràng cho tới khi có executor được nối và nghiệm thu.

Chỉnh plan không tự cấp quyền triển khai. Mỗi gate bên dưới là một phần triển khai độc lập cần được duyệt riêng.

## Trạng thái thực tế đã kiểm tra ngày 2026-09-25

| Hạng mục | Trạng thái | Phần còn thiếu để hoàn tất |
|---|---|---|
| G1 — Telemetry/provenance | Partial | Chưa có policy resolver versioned theo Kubernetes/Docker/Host; chưa có quality envelope before/during/after đầy đủ. |
| G2 — Identity/inventory | Foundation | Có entity schema và chặn `_system`; chưa có live owner chain, UID/resourceVersion, dependency và stale snapshot hoàn chỉnh. |
| G3 — Eligibility/knowledge | Partial | Có `NOISE/TRANSIENT/ELIGIBLE` và compile-gated verdict; chưa khóa chronicity theo qualified windows, attempt history và Catalog loop đầy đủ. |
| G4 — Compiler/setup | Partial | Có compile statuses và Prepare/Reconcile recompile; phải loại fallback target mặc định và bắt mọi entry point dùng cùng compiler. |
| G5 — HITL/Arm/runtime | Partial | Có HITL, Connect pin và một phần injection truth; thiếu immutable target revision, stale preflight và effect proof thống nhất. |
| G6 — Evaluation/recovery | Chưa hoàn tất | Thiếu runtime quality envelope, causal remediation contract, recovery deadline và `INCONCLUSIVE_TELEMETRY_GAP` xuyên suốt. |
| G7 — Acceptance/docs | Chưa hoàn tất | Chưa có hai-cluster acceptance, Kubernetes end-to-end, Docker/Pumba acceptance và docs parity. |
| Entity v2 retraining | Chưa bắt đầu | Public corpus chỉ có smoke evidence của pipeline cũ; live 168h chưa được lưu thành corpus bất biến. |

Read-only Guided Custom probe gần nhất chạy 168 giờ với đủ 142 query: 166 metric series, khoảng 1.396 triệu samples, coverage 87.0%, 0 failed query, 16 partial query và 1 raw-log truncation. Quality gate pass sau khi raw log bị truncate bị loại khỏi causal evidence. Đây mới là evidence của lần chạy trong bộ nhớ, chưa phải reusable training corpus có manifest và content hashes.

End-to-end read-only run tạo 68,821 entity-keyed feature rows nhưng `unified_master_model.joblib` phải fallback sang `dynamic_fit` vì model cũ dùng wide layout. Các artifact hiện hữu đều thiếu `feature_layout` và `feature_semantics_version`: `unified_master_model.joblib` có 280 features, `merged_public.joblib` có 4,624, còn hai canonical-v1 artifacts có 35. Chúng chỉ làm comparison baseline; không được merge weights, warm-start hoặc chạy trên entity-keyed matrix bằng silent fallback.

## Thứ tự và dependency đã khóa

```text
G1 telemetry -> G2 identity -> T1 corpus audit -> T2 Entity v2 contract
                                      |             |-> T3 live 168h snapshot
                                      |             `-> T4 train/evaluate -> T5 promote
                                      `-> G3 eligibility -> G4 compiler/setup -> G5 Arm/runtime -> G6 evaluation

T5 candidate registration + G1..G6 -> G7 acceptance -> T5 default activation
```

Thứ tự thực hiện: hoàn tất G1; hoàn tất G2; chạy T1 rồi T2/T3; hoàn tất G3/G4 trên Entity v2 contract đã freeze; chạy T4/T5; hoàn tất G5/G6; cuối cùng chạy G7. Lệnh duyệt có thể tách theo `gogo G1`, `gogo T1`, v.v.; duyệt plan không tự duyệt implementation hoặc live inject.

T4 phụ thuộc cả T2 và T3. T1 chỉ inventory/audit khả năng đọc dữ liệu; chứng nhận transform tương thích v2 diễn ra sau T2. T3 không phải đợi executor G5 hoàn tất, nhưng phải có audit coverage contract trước khi chứng nhận baseline. T5 trước G7 chỉ đăng ký candidate và chuẩn bị promotion; đổi default diễn ra sau G7 để tránh dependency cycle. G3/G4 có thể nghiệm thu bằng model hiện tại, nhưng migration contract dưới đây phải pass trước lần activation đầu tiên.

## Bổ sung review — model lineage, corpus refresh và episode split

### Model lineage và chronicity (G3/G4/G5/T5)

- Snapshot `effective_model_version`, artifact/fit hash, transformer hash, feature semantics, quality-policy version và recurrence-policy version vào observations, candidate và scenario revision. `dynamic_fit` là một mode; mỗi lần fit phải có `fit_id` và hash của fitted state/input manifest, không dùng chuỗi `dynamic_fit` làm version chung.
- Cluster ID chỉ có ý nghĩa trong một fitted model/run. Lịch sử recurrence dùng entity identity, signal/failure-pattern signature được version và qualified observation-window IDs; không dùng cluster ID làm khóa bền vững. Các lần Analyze có cửa sổ chồng nhau phải deduplicate observations.
- Khi effective model/transformer đổi, giữ nguyên historical observations, incident verdicts và completed run evidence cùng lineage cũ. Đánh dấu active candidate/scenario revisions phụ thuộc lineage cũ là stale; chúng không còn Arm được. Không xóa history hoặc sửa ngược verdict đã nghiệm thu.
- Tính lại chronicity trong lineage mới bằng replay raw observations còn lưu và đạt G1, deduplicate trước khi đếm. Nếu không đủ dữ liệu để replay, mở history mới với trạng thái thiếu bằng chứng recurrence; không copy counters, không mặc nhiên hạ historical CHRONIC thành TRANSIENT. Cross-version linking chỉ phục vụ tra cứu cho tới khi có migration mapping đã kiểm chứng.
- Re-analysis/recompile tạo revision mới và cần HITL mới. Promotion/rollback đổi active model revision nguyên tử; Arm kiểm revision dưới cùng run claim để chặn race. Run đã bắt đầu giữ snapshot cũ đến cleanup/recovery, không bị đổi evaluator giữa chừng.

### Audit reconciliation mỗi lần refresh corpus (T3/T4)

- Mọi corpus build/refresh bắt buộc join audit theo Connect fingerprint, entity scope và thời gian; ghi audit snapshot hash, coverage interval, completeness/watermark và exclusion-policy version trong manifest. Cùng raw snapshot, audit snapshot và policy phải tạo cùng tập exclusions/content hash.
- Audit rỗng không chứng minh chưa từng inject. Chỉ coi là không có mutation trong khoảng được chứng minh audit đầy đủ; audit thiếu, mất retention hoặc run chưa có recovery end khiến khoảng liên quan bị quarantine khỏi baseline. Bổ sung bằng chứng từ executor/run records khi có; không suy diễn healthy từ việc không thấy event.
- Mở rộng exclusion từ Prepare/inject start qua recovery/settling window và feature lookback, theo affected target/dependency scope. Healthy baseline còn phải đạt quality/health criteria độc lập; không có chaos event chưa đủ chứng minh healthy.
- Audit đến muộn hoặc recovery end thay đổi tạo corpus revision mới, tính lại exclusions và splits. Candidate model dùng corpus cũ bị chặn promotion cho tới khi rebuild/evaluate; model đã active phải được đánh giá ảnh hưởng và quyết định rollback/retrain có audit, không sửa artifact tại chỗ.

### Episode-aware chronological holdout (T3/T4)

- Freeze episode grouping và split policy trước model evaluation; dùng ground truth/external incident boundaries khi có. Cùng episode hoặc correlated multi-entity incident không được nằm ở nhiều split. Không dùng predictions của candidate model hay test metrics để chọn boundary.
- Giữ thứ tự thời gian; nếu episode cắt boundary, dịch boundary ra ngoài toàn bộ episode hoặc quarantine toàn bộ episode. Không đẩy future rows về train để giữ tỷ lệ split. Khoảng không biết episode boundary áp dụng conservative purge và ghi uncertainty.
- Purge/embargo quanh boundary tối thiểu bằng dependency horizon lớn nhất của feature rolling window, lag, smoothing và label horizon; ghi giá trị cụ thể trong split manifest. Chia raw windows trước rồi tạo features theo policy để các split không dùng chung raw samples.
- Scaler, imputer, feature selection và estimator chỉ fit train; tuning dùng validation; test giữ kín đến final evaluation. Nếu episode quá dài khiến holdout không đủ support, trả insufficient evaluation data và mở rộng collection; không nới quy tắc để đạt tỷ lệ chia mong muốn.

### Acceptance bổ sung

- Model swap và rollback, kể cả hai lần `dynamic_fit`, không cộng chung cluster counters; replay cùng observations không tăng recurrence; historical verdict/evidence còn nguyên; stale Pending không Arm được; activation race không đổi snapshot của run đang chạy.
- Corpus refresh với audit rỗng/đầy đủ, audit thiếu, late event, open recovery và duplicate event phải cho exclusions đúng, idempotent; snapshot/manifest cũ không bị sửa.
- Episode vắt boundary, episode dài, overlapping rolling windows và incident nhiều entity không rò train/test. Kiểm tra raw-sample disjointness, fit-only-on-train và holdout support trước promotion.

## Contract trạng thái và verdict

- Trước compiler: `ANOMALY_CANDIDATE`, `NOISE`, `TRANSIENT`, `ELIGIBLE`.
- Compiler không thành công: `UNRESOLVED_TARGET`, `INSUFFICIENT_EVIDENCE`, `UNSUPPORTED_FAULT`, `UNSUPPORTED_CAPABILITY`, `OPERATOR_ACTION_REQUIRED`, `REQUIRES_SETUP` hoặc `SETUP_VERIFICATION_FAILED`; không tạo incident `REAL/CHRONIC` và không thêm Pending.
- Compiler thành công: finalize `REAL` hoặc `CHRONIC`, tạo liên kết incident-scenario hai chiều và chỉ xuất scenario `ready`.
- Runtime: `ABORTED_BASELINE_UNSTEADY`, `INCONCLUSIVE`, `INCONCLUSIVE_TELEMETRY_GAP`, `PASS_RESILIENT`, `FAIL_RECOVERED`, `FAIL_RECOVERY_FAILED` hoặc `PASS_HYPOTHESIS_CLEANUP_FAILED`.
- Lưu riêng `injection_outcome`, `hypothesis_outcome`, `cleanup_status` và `recovery_status`; UI có thể tổng hợp nhưng không làm mất chi tiết.
- Runtime `INCONCLUSIVE*` là “đã thử nhưng chưa đủ bằng chứng”, không xác nhận hoặc phủ định failure mode, không reset chronicity và không làm mất incident/scenario đã finalize. Nó chỉ tăng attempt/inconclusive counters và yêu cầu một lần HITL-approved rerun mới sau khi data-quality gap được xử lý.

## Các phần triển khai độc lập

1. **G1 — Telemetry và provenance.** Với mỗi query, lưu nguồn, khoảng thời gian thực nhận, độ mới, nhãn phạm vi, lỗi và tình trạng thiếu mẫu; không biến mẫu thiếu thành số 0. Mỗi cửa sổ before/during/after phải có immutable data-quality envelope gồm expected/observed samples, coverage ratio, max contiguous gap, freshness, query errors/timeouts, truncation, label/provenance completeness và source clock range. Tính `data_quality_confidence` riêng với signal/anomaly strength; confidence mạnh của signal không được bù cho coverage/provenance dưới hard threshold.

   Hard thresholds đến từ versioned `TelemetryQualityPolicy`, không hard-code một bộ số cho mọi môi trường. Policy resolution theo thứ tự: non-relaxable global causal-evidence floors -> source/runtime preset (Kubernetes Prometheus/cAdvisor/Loki, Docker, Host/node-exporter/journald) -> per-Connect/pack/signal expected cadence và operator override trong giới hạn floor. Host có thể dùng cadence/coverage expectation khác Kubernetes, nhưng không được bỏ provenance, required-query success hoặc continuity floor cần cho causal claim. LLM không được tạo hoặc hạ threshold. Mỗi envelope và compiled scenario snapshot `quality_policy_id`, version, resolved thresholds và expected cadence; đổi policy/version làm scenario stale và phải compile lại.

   Dùng LogQL metric theo app/namespace cho phân tích 24 giờ; raw log chỉ lấy mẫu có giới hạn để xem chi tiết và log bị truncate không đủ làm causal evidence nếu thiếu coverage. Thêm binding do operator khai báo giữa nguồn Prometheus/Loki và Connect profile. Khi metric có nhãn cluster/namespace, nhãn phải khớp binding; khi recording rule mất nhãn, chỉ cho phép nó dẫn tới scenario nếu nguồn được pin độc quyền với profile đó và inventory live xác nhận target. Nguồn chưa chứng minh được phạm vi vẫn dùng cho Triage. Cấu hình **mới** mặc định chọn app + cAdvisor + Loki; giữ nguyên mọi settings đã lưu.

2. **G2 — Identity và target inventory.** Phân biệt service ứng dụng, Deployment, StatefulSet, DaemonSet, Pod/container, node, nguồn tạo tải, observability/control plane và `_system`. Resolver Kubernetes đọc Service selector, owner chain, namespace, workload UID/version, replica/Pod health và dependency evidence từ active Connect để gắn signal với workload; không suy target từ việc trùng tên, metric label hoặc LLM text. Giữ identity snapshot, phạm vi và binding cùng candidate/scenario để kiểm stale tại Arm. Docker xác thực container thuộc Connect/Docker host/Compose profile. `loadgenerator`, collector và thành phần hạ tầng vẫn có thể cung cấp evidence/dependency context; chúng chỉ là experiment subject khi policy khai báo rõ và có adapter phù hợp. `_system` không bao giờ là target.

3. **G3 — Gatekeeper eligibility và knowledge loop.** Đổi Gatekeeper từ nơi phát verdict cuối `REAL/CHRONIC` thành evidence router: `NOISE`, `TRANSIENT` hoặc `ELIGIBLE`. Frequency/severity/log correlation tiếp tục cung cấp evidence và chronicity signal, nhưng chronicity chỉ được finalize sau compiler. Chronicity frequency chỉ tính các pre-experiment anomaly observation window đã vượt G1 quality policy; runtime attempt outcome không được cộng vào hoặc xóa recurrence history. `INCONCLUSIVE*` giữ nguyên chronicity signal và final incident classification đã có, đồng thời ghi attempt history riêng. Nhiều telemetry-gap attempt liên tiếp tạo/escalate một observability-quality finding riêng để operator sửa telemetry; chúng không tự xác nhận system failure và cũng không làm failure mode biến mất.

   Eligible candidate đi qua Known Catalog match và Describe/LLM để sinh một hoặc nhiều **declarative hypothesis** có thể bác bỏ. Hypothesis là input thô, chưa thực thi: nó chỉ giữ source anomaly/entity/provenance, causal statement, logical target/dependency intent, proposed fault family, expected effect, SLI reference và rollback intent. G3 không được bind resource UID/selector, chọn manifest/action cụ thể, xác nhận RBAC/capability, tự đặt executable threshold, tạo `ChaosExperiment`, gắn readiness, thêm Pending hoặc finalize `REAL/CHRONIC`. Describe không promote thẳng thành Known Catalog; chỉ evaluated scenario có evidence đầy đủ và operator sign-off mới được promote. Loại bỏ semantics “REAL/CHRONIC nhưng triage-only không có scenario”.

4. **G4 — Runnable Scenario Compiler và capability preparation.** Compiler là **nơi duy nhất** được materialize declarative hypothesis thành `ChaosExperiment`. LLM, described hypothesis, catalog, chat, API, Web và legacy GUI đều phải gọi cùng compiler/gate. Input gồm hypothesis + live target inventory + Connect/cluster fingerprint + operator policy + approved target criteria + capability registry. Output chỉ có hai dạng: immutable compiled scenario revision hoặc compile failure status. Compiler bind resource UID/selector, fault-target pair, executor/action, bounded parameters, RBAC proof, target-specific steady-state query/threshold, inject verification, abort condition, rollback và recovery probe. Threshold do operator config hoặc approved/versioned catalog cung cấp; LLM proposal không executable cho tới khi compiler xác thực. Không cho fallback `TargetType.SERVICE` ở namespace `default`, placeholder target, `node_failure` ánh xạ trá hình thành Pod kill hoặc action mô phỏng đạt contract. Capability registry khai báo theo environment + target type + fault type + executor + verification + rollback, không dựa trên việc class/module tồn tại.

   `REQUIRES_SETUP` dùng trigger tường minh, không dùng periodic polling. Mỗi setup gap là một versioned `setup_requirement` có `requirement_id`, setup kind, reason code, candidate/input revision, Connect fingerprint, status và idempotency key. Operator gọi Prepare qua API/UI hiện có; khi Prepare hoàn tất, backend phát completion result gắn requirement/candidate/revision/fingerprint/lab-session, chạy post-install inventory/capability probe rồi invoke compiler **đúng một lần cho completion-event key đó**. Duplicate delivery trả compile result đã lưu, không chạy lại. Frontend có thể poll operation/status để hiển thị tiến độ, nhưng polling không tự compile hoặc Arm. Nếu process restart hoặc post-install probe không hoàn tất, session chuyển `needs_recovery`; operator gọi Reconcile, backend chỉ read-only inventory/identity/health, rồi phát completion event mới để recompile nếu session `ready`, không cài lại release.

   Recompile failure phải phân loại theo requirement tiếp theo, không quay mơ hồ về cùng Prepare. Nếu requirement vừa Prepare vẫn không qua post-probe, trả `SETUP_VERIFICATION_FAILED`, disable lặp lại cùng Prepare và chỉ cho Reconcile/diagnostic action. Nếu requirement cũ đã verified nhưng compiler phát hiện gap khác có automated preparer, tạo `REQUIRES_SETUP` mới với `requirement_id`/reason/action mới và hiển thị completed requirements; ví dụ “Chaos Mesh ready; RBAC setup còn thiếu”. Nếu gap cần operator thay đổi config/RBAC nhưng không có safe automated preparer, trả `OPERATOR_ACTION_REQUIRED`; nếu executor/adapter không tồn tại, trả `UNSUPPORTED_CAPABILITY` hoặc `UNSUPPORTED_FAULT`. Sau external change, operator phải bấm Re-analyze/Retry Compile để tạo input revision mới; hệ thống không tự lặp. Recompile thành công tạo scenario ID/revision mới và giữ candidate, setup requirements và compile attempts cũ làm audit; tuyệt đối không mutate bản cũ và không tự Arm. Chỉ compile success mới finalize incident `REAL/CHRONIC` và thêm scenario `ready` vào `generated_experiments`/Pending.

5. **G5 — HITL, Arm preflight và controlled execution.** HITL hiển thị hypothesis, provenance, target identity, parameters, blast radius, steady-state criteria, abort trigger và rollback plan. Dưới run claim, Arm kiểm lại Connect pin, target UID/version, owner/selector, capability, RBAC, Prepare ownership, rollback readiness và blast radius. Chạy baseline steady-state trước inject; baseline unsteady trả `ABORTED_BASELINE_UNSTEADY`, không inject và không kết luận resilience. Arm Dead Man's Switch trước inject. Sau apply, chứng minh fault đã tác động đúng target bằng executor state/CR/container process và telemetry effect; không chứng minh được trả `INCONCLUSIVE` rồi cleanup. Điều kiện stale trả `preflight_stale`, loại item khỏi Pending và quay lại resolve/compile.

6. **G6 — Evaluation, rollback, recovery và remediation.** Đánh giá target-specific SLI/SLO theo cửa sổ before/during/after và bắt buộc consume data-quality envelope từ G1 cho đúng từng cửa sổ. Evaluator dùng `TelemetryQualityPolicy` đã được compiler snapshot cho đúng Connect/source/signal; Arm revalidate policy ID/version và làm scenario stale nếu policy đổi. Lưu riêng `signal_confidence` và `data_quality_confidence`; causal evaluation chỉ chạy khi mọi required window vượt resolved hard thresholds về coverage, gap, freshness, error, truncation và provenance. Nếu telemetry gap xuất hiện trong during/after, vẫn rollback/cleanup nhưng trả `INCONCLUSIVE_TELEMETRY_GAP`, không kết luận resilient/fail và không tạo causal remediation. Attempt được ghi riêng, không thay đổi `REAL/CHRONIC` hoặc chronicity recurrence; rerun luôn cần HITL mới. Nếu gap có thể là tác động của fault, ghi nó như observability finding; chỉ nâng thành causal finding khi có independent executor/alternate telemetry evidence. Nếu SLI bị vi phạm với quality đạt chuẩn, abort khi cần, rollback ngay và probe tới khi steady state phục hồi hoặc hết recovery deadline. Rollback là contract riêng của từng adapter; không dùng Kubernetes GC như fallback chung cho Docker/host. `PASS_RESILIENT` yêu cầu inject thật, SLI giữ trong ngưỡng, cleanup và recovery thành công. `FAIL_RECOVERED` lưu SLI breach, dependency/target và recovery time. Mỗi remediation bắt buộc có `evidence_refs`, quality-envelope refs, target/dependency, SLI bị breach, before/during/after delta, observed failure mechanism, signal confidence, data-quality confidence và source; recommendation không có evidence hoặc quality hợp lệ bị loại hoặc trả `NEEDS_MORE_EVIDENCE`, không được thay bằng danh sách timeout/retry/circuit-breaker chung chung. LLM chỉ diễn giải hoặc xếp hạng remediation đã liên kết evidence, không được tự tạo causal fact. `FAIL_RECOVERY_FAILED` giữ evidence, trạng thái khẩn cấp và response action rõ ràng. Chỉ evaluated scenario có operator sign-off mới được version và promote vào Known Catalog.

7. **G7 — Nghiệm thu theo môi trường.** Kiểm invariant, offline tests và API/Web/GUI parity trước. Kubernetes acceptance chỉ chạy trên dedicated lab Connect được operator khai báo, với verified cluster fingerprint, lab session ID và target UID được pin xuyên suốt telemetry binding -> compiler -> Pending -> Arm -> manifest ownership. Test bắt buộc tạo hai cluster/profile có cùng namespace, workload name và labels nhưng fingerprint khác; compiler/Arm phải chỉ đọc và mutate cluster đã pin, đồng thời từ chối profile/fingerprint drift. Production/non-lab Connect không được dùng trong acceptance path và không được kế thừa readiness từ lab. Trên Kubernetes lab, đối chiếu target identity, Pod/Chaos CR, telemetry effect, hypothesis verdict, cleanup và recovery. Sau khi K8s đạt, kiểm Docker/Pumba trên dedicated lab Compose với cùng evidence contract; môi trường chưa có executor thật tiếp tục bị chặn rõ lý do. Mỗi gate có diff và nghiệm thu riêng, giữ nguyên các thay đổi chưa commit hiện có.

## T1–T5 — Entity v2 corpus và model retraining

### Nguyên tắc

- Reuse **raw public datasets** và live telemetry đã snapshot; không ghép binary estimators hoặc trọng số từ model cũ.
- Train fresh scaler + IsolationForest + KMeans trên cùng `Entity Feature Contract v2`.
- IsolationForest fit chủ yếu bằng healthy/baseline rows. Labeled anomaly/fault rows dùng cho evaluation hoặc chỉ vào fit theo contamination policy đã ghi trong manifest.
- Identity như service, hostname, namespace và UID nằm ngoài numeric vector; model học stable signal columns theo `(timestamp, entity)`.
- Balance theo dataset/source/entity để dataset lớn không áp đảo corpus.
- Known Prepare/inject/recovery windows trong live data phải bị loại khỏi baseline hoặc được gắn run/verdict rõ ràng.

### T1 — Audit 12 public sources

Tất cả input dưới đây hiện tồn tại trên disk và `models/per/manifest.json` ngày 2026-08-20 ghi smoke training cũ `ok`. Điều đó chỉ chứng minh loader/pipeline cũ từng chạy; mỗi source vẫn phải audit và smoke lại bằng Entity v2 transformer.

| Slug | Input được pin | T1 phải xác nhận |
|---|---|---|
| `aiops-challenge-2020` | `data/public-datasets/AIOps-Challenge-2020-Data` | metric/log schema, label và ground-truth separation |
| `cloud-opsbench` | `data/public-datasets/Cloud-OpsBench-main/benchmark` | entity mapping và normal/fault split |
| `eadro` | `.../TT Dataset/data/TT.2022-04-19T001753D2022-04-19T020534` | metrics/logs; traces không bị ingest nhầm |
| `gaia` | `.../Companion_Data/metric_detection.zip` | deterministic archive reader và labels |
| `lo2v2` | `data/public-datasets/LO2v2/LO2v2-metrics` | signal mapping và entity labels |
| `loghub` | `data/public-datasets/Loghub/preprocessed` | log-derived signals; raw text/labels không thành ID feature |
| `multidimension` | `.../MultiDimension-Localization-master/part1` | dimensions, timestamp và target mapping |
| `nezha` | `data/public-datasets/Nezha-main/rca_data` | modality và ground-truth separation |
| `open5gs` | `data/public-datasets/Open5GS` | component/entity mapping |
| `petshop` | `data/public-datasets/petshop-root-cause-analysis-main` | service mapping và fault labels |
| `rcaeval` | `data/public-datasets/RCAEval-v2~/data/re3tt_ts-route-service_f2_1` | compact timeseries schema và labels |
| `traintickettrace` | `.../monitoring-prometheus` | Prometheus bundle, service labels và cadence |

T1 tạo `models/entity_v2/training_manifest.json`. Mỗi source nhận một trạng thái `trainable`, `partial`, `unsupported` hoặc `missing`, kèm file hashes, adapter version, rows trước/sau quality filters, normal/anomaly counts, entity/signal coverage, exclusions và error reason. T1 không tạo promoted model. Không dùng auto-discovery mặc định `max_exports=5` cho corpus 12 nguồn.

### T2 — Freeze Entity Feature Contract v2

- Version schema và mapper cho CPU, memory, disk, network, latency, errors, request rate, saturation, availability, log volume và log error rate. Chỉ thêm signal khi coverage matrix và executable chaos use case chứng minh cần thiết.
- Khóa aggregation/window/cadence, units, ordering, normalization và missingness indicators.
- Tách `EntityIdentity`/provenance khỏi numeric vector; cấm raw service/host/UID/category token thành feature columns.
- Mọi public/live adapter phải trả cùng ordered schema hoặc fail rõ; không union arbitrary columns rồi `fillna(0)` để che semantic mismatch.
- Serialize `feature_layout=entity_keyed`, `feature_semantics_version=2`, transformer config/hash và ordered feature names.

### T3 — Persist live 168h corpus

- Collect lại read-only 168 giờ bằng đủ 142 Guided Custom queries trên đúng Connect/profile đã pin; kết quả in-memory hiện tại không được dùng trực tiếp để train.
- Lưu immutable snapshot mới với requested/observed bounds, timezone, query IDs/hashes, selected signals, redacted source endpoints, Connect ID, source/cluster fingerprint, G1 policy/envelopes, per-query status, schema/transformer versions, exclusions và content hashes.
- Join experiment audit/run records để đánh dấu hoặc loại mọi Prepare/inject/recovery window. Khoảng không chứng minh healthy không được vào baseline fit.
- Chia train/validation/test theo thời gian để tránh future leakage; không random split live series.

### T4 — Train và đánh giá candidate

- Dùng explicit training manifest, source-balanced sampling, deterministic seed và resource budgets; ghi row caps, software versions, elapsed time và peak memory.
- Train mới `models/entity_v2/unified_entity_v2.joblib`; không overwrite hoặc warm-start legacy artifacts.
- So sánh `dynamic_fit`, canonical-v1 reference và Entity v2. Legacy model phải bị reject nếu feature semantics/layout không khớp.
- Dùng dataset-level holdouts để đo generalization và live 7-day time holdout để đo local false positives/stability.
- Metrics bắt buộc: false-positive rate trên healthy baseline, recall/precision trên labeled public faults và known inject windows, cluster stability, calibration, entity/target attribution, `_system` leakage, feature missingness và inference latency/memory.
- Nếu coverage matrix thiếu fault/runtime/signal family, ghi gap trước; chỉ đề xuất thêm public dataset sau review này.

### T5 — Promotion, rollback và model card

- Artifact mới phải chứa model, scaler, clusterer, ordered features, layout, semantics version, transformer hash, training-manifest hash, quality-policy compatibility và library versions.
- Model card ghi corpus, exclusions, metrics theo dataset, known limits, intended runtimes và rollback path.
- Promotion gate yêu cầu Entity v2 đạt thresholds đã chốt, không target `_system`, không tăng compile-invalid candidates và pass shadow run trên live holdout.
- Đăng ký model mới là selectable trước; chỉ đổi default sau operator approval và G7 acceptance.
- Rollback dưới 60 giây qua model registry/config về model trước hoặc `dynamic_fit`; không xóa artifact hay audit trail.

## Giao diện và tương thích

- Giữ `AdvisorReport.generated_experiments` cho **runnable scenario**; bổ sung eligibility, compile status/reasons và liên kết incident-scenario vào dữ liệu Triage. Không hiển thị `REAL/CHRONIC` nếu `scenario_ids` rỗng. Pending API không trả candidate `REQUIRES_SETUP`; Prepare nằm ở environment/candidate preparation surface và dẫn tới explicit re-analysis/recompile.
- Thêm cấu hình binding nguồn telemetry với Connect profile và bằng chứng target đã resolve vào dữ liệu scenario được lưu. Report cũ phải qua resolver và preflight chung khi xếp hàng; không mặc nhiên kế thừa trạng thái `ready`.
- Đổi phiên bản semantics của feature/model khi thay cách gắn identity hoặc xử lý mẫu thiếu. Model cũ chỉ làm reference/rollback khi layout tương thích; Entity v2 phải train fresh từ raw corpus, không refit/merge estimator hoặc âm thầm trộn hai schema.
- Cập nhật `docs/archify/chaosgen-ops.workflow.json` và `docs/pipeline-framework.md`: đổi edge `REAL candidates` thành `eligible anomalies`, thêm Runnable Compiler, Arm Preflight, Rollback/Recovery và edge Evaluate -> operator sign-off -> Catalog. Chỉ regenerate HTML/visual-check sau khi implementation phản ánh đúng diagram.

## Test và điều kiện hoàn thành

Test invariant: mọi `REAL/CHRONIC` có scenario runnable; mọi generated scenario có incident `REAL/CHRONIC`; compile failure không lọt Pending. Test ranh giới G3/G4: Describe/LLM chỉ tạo declarative hypothesis; selector, UID, action, RBAC proof, executable threshold và `ChaosExperiment` chỉ do compiler tạo; concrete runtime fields do LLM gửi vào phải bị ignore/reject. Test chronicity: qualified recurring anomaly windows tạo/preserve chronicity; `INCONCLUSIVE*` attempts không tăng, reset hoặc xóa recurrence; nhiều telemetry-gap attempts tạo observability-quality finding riêng; rerun không tự động và phải qua HITL. Test các trường hợp: không có anomaly; `_system`; loadgenerator; collector; control plane; hai cluster có cùng namespace/workload/labels nhưng fingerprint khác; metric mất nhãn nhưng có/không có binding; raw log chạm giới hạn; query lỗi hoặc thưa mẫu; Guided query không có dữ liệu 24h; thiếu CRD/RBAC; target/owner biến mất; unsupported hoặc simulated adapter; catalog/chat placeholder.

Test Prepare trigger: Prepare success phải post-probe và recompile đúng một lần cho idempotency/completion key; duplicate completion event không chạy compiler lần hai. Prepare failure giữ requirement/reason cụ thể; process restart sau install nhưng trước probe phải phục hồi qua read-only Reconcile rồi recompile mà không reinstall; fingerprint/ownership mismatch không được ready; status polling không được tự Arm; recompile phải tạo revision mới và giữ audit cũ. Test post-Prepare compile fail: cùng requirement chưa verified -> `SETUP_VERIFICATION_FAILED` và disable repeat; requirement cũ verified nhưng RBAC/gap mới có preparer -> `REQUIRES_SETUP` mới với action khác; gap cần operator sửa -> `OPERATOR_ACTION_REQUIRED`; không có adapter -> `UNSUPPORTED_CAPABILITY`/`UNSUPPORTED_FAULT`; không trường hợp nào được vòng lặp lại cùng Prepare.

Test runtime matrix: baseline unsteady; inject không tác động; inject thật và SLI giữ vững; SLI breach + rollback pass; SLI breach + rollback fail; hypothesis pass + cleanup fail; recovery timeout. Inject telemetry gaps độc lập với fault ở before/during/after, stale samples, Prom/Loki query timeout, truncated logs và collector outage; evidence ref tồn tại nhưng quality thấp phải trả `INCONCLUSIVE_TELEMETRY_GAP`, vẫn cleanup và không phát causal remediation. Test alternate independent evidence cho observability failure. Test quality-policy resolution với Kubernetes, Docker và Host presets, per-Connect cadence, operator override hợp lệ, override dưới global floor bị reject, policy version drift làm scenario stale và LLM threshold override bị reject. Với mọi remediation, test bắt buộc xác nhận evidence refs và quality-envelope refs tồn tại, SLI/target/dependency khớp run evidence, before/during/after delta đủ coverage và cả signal/data-quality confidence vượt threshold; output chung chung, citation giả hoặc quality fail phải bị reject/`NEEDS_MORE_EVIDENCE`. API, Web và GUI phải thống nhất về counts, statuses, blocked reasons, Pending và outcome presentation.

Test model/corpus: cả 12 source phải có manifest classification và deterministic transform result; archive/large-tree inputs không được scan vô hạn; ground truth/config/trace dump không được ingest nhầm; mọi matrix có đúng ordered Entity v2 schema; identity string không lọt vào numeric vector; missing value không bị đổi thành healthy zero. Test serialization round-trip giữ nguyên layout/semantics/transformer hashes. Test source-balanced sampling, dataset holdout, live time holdout, `_system` leakage bằng 0 và legacy incompatibility phải fail closed. Shadow evaluation phải ghi requested model, effective model và fallback reason; không được trình bày `dynamic_fit` như model đã chọn.

Hoàn thành khi một lần phân tích không có eligible anomaly trả **0 scenario và không có REAL/CHRONIC**; eligible candidate không compile được có failure status chính xác; mọi `REAL/CHRONIC` có ít nhất một runnable scenario; mọi item mới vào Pending Arm được tại thời điểm xếp hàng. Nếu điều kiện đổi trước Arm, hệ thống chặn an toàn và báo đúng nguyên nhân. Mọi PASS chứng minh fault đã xảy ra và hệ thống resilient; mọi FAIL kích hoạt rollback/recovery và đưa ra evidence cùng remediation cụ thể. Entity v2 phải có reproducible public/live manifests, pass promotion thresholds và được shadow-verified trước khi đổi default. Nghiệm thu live chứng minh ít nhất một đường Kubernetes và một đường Docker inject thật, đo thật, rollback thật và được đánh giá đúng. Archify và pipeline framework phải phản ánh đúng closed loop đã triển khai.

## Definition of Done (DoD)

DoD là điều kiện pass/fail, không phải mô tả hướng làm. Một implementation slice, test mock hoặc incidental integration fix không tự làm gate hoàn tất. Mỗi mục DONE phải có evidence artifact/hash, test output và blocked-reason list rỗng cho đúng phạm vi. Thay đổi ngưỡng sau khi đã xem kết quả T4 phải tạo plan revision mới và được operator duyệt; không hạ ngưỡng trong cùng evaluation run để hợp thức hóa candidate.

### DoD tầng 1 — Hệ thống G1–G7

| Gate | DONE khi | Evidence bắt buộc |
|---|---|---|
| **G1** | Mọi required query có source/query hash, requested/observed bounds, cadence, coverage, contiguous gap, freshness, errors/timeouts, truncation, labels và source/Connect binding. Policy resolver versioned cho Kubernetes/Docker/Host; before/during/after causal evaluation fail-closed nếu bất kỳ required envelope nào không đạt. | Policy/envelope serialization round-trip; tests cho missing samples, timeout, truncation, clock skew, binding mismatch và policy drift; API/Web/GUI hiển thị cùng reason. |
| **G2** | Live resolver chứng minh namespace, kind, name, selector, owner chain, workload UID/resourceVersion, Pod UID/readiness và cluster fingerprint. `_system`, ambiguous target, direct Pod không được policy cho phép, terminating/unready Pod và broken owner chain đều không targetable. Snapshot drift làm scenario stale. | Inventory snapshots trước/sau; recreate-workload test; hai cluster cùng namespace/name/labels nhưng fingerprint khác; không suy target từ text/metric-name/LLM. |
| **G3** | Gatekeeper chỉ phát `NOISE`, `TRANSIENT`, `ELIGIBLE`; không tạo `REAL/CHRONIC`. Chronicity chỉ dùng quality-qualified, overlap-deduplicated pre-experiment windows. `INCONCLUSIVE*` chỉ tăng attempt counter và không thay recurrence/verdict. Describe/Catalog chỉ tạo declarative hypothesis. | Boundary/adversarial tests; replay idempotency; model-lineage swap không cộng cluster counter cũ; telemetry-gap attempts tạo observability finding riêng. |
| **G4** | Compiler là authority duy nhất tạo `ChaosExperiment`; mọi entry point đi qua cùng compiler. Không còn default namespace/target/selector/fault fallback. Compile success mới finalize `REAL/CHRONIC` và vào Pending; mọi failure có status/action cụ thể. Prepare/Reconcile completion idempotent và không tự Arm. | Compile contract matrix; duplicate completion test; restart `needs_recovery` test; fingerprint/ownership mismatch; post-Prepare failure phân loại đúng; compile revision/audit history bất biến. |
| **G5** | HITL hiển thị đủ provenance, target revision, fault parameters, blast radius, steady state, abort và rollback. Arm revalidate Connect/fingerprint/UID/selector/RBAC/capability/policy under run claim. Baseline unsteady abort trước mutation; stale preflight loại Pending; inject success phải có executor/effect proof. | Baseline-unsteady, stale-target, RBAC loss, capability drift, no-effect injection và successful-effect tests; Dead Man's Switch armed trước mutation. |
| **G6** | Runtime phân biệt đầy đủ `ABORTED_BASELINE_UNSTEADY`, `INCONCLUSIVE`, `INCONCLUSIVE_TELEMETRY_GAP`, `PASS_RESILIENT`, `FAIL_RECOVERED`, `FAIL_RECOVERY_FAILED`, `PASS_HYPOTHESIS_CLEANUP_FAILED`. Cleanup/recovery luôn chạy theo adapter contract. Remediation thiếu evidence/quality bị reject. | Runtime outcome matrix; before/during/after envelopes; rollback pass/fail và recovery deadline; remediation refs trỏ đúng SLI/target/dependency/delta; no generic causal claim. |
| **G7** | Mọi environment được tuyên bố supported có dedicated lab acceptance. Kubernetes và Docker chứng minh inject thật, effect thật, evaluate thật, cleanup/rollback thật; profile/fingerprint drift bị từ chối. API/Web/GUI và Archify/docs khớp implementation. | K8s + Docker acceptance bundles; two-cluster-same-name result; immutable run/audit artifacts; docs diff và parity tests. |

**DONE toàn hệ thống** = G1–G7 đều pass theo evidence trên, không còn generated scenario không Arm được tại thời điểm tạo, và ít nhất một end-to-end live acceptance cho mỗi environment được công bố supported. Environment chưa có executor thật phải được ghi `unsupported`, không được dùng simulated success thay acceptance.

### DoD tầng 2 — Entity v2 T1–T5

#### Entry gate trước T4

1. **T1 public corpus**
   - Cả 12 nguồn có immutable manifest classification `trainable`, `partial`, `unsupported` hoặc `missing`, file/content hashes, adapter version, exclusion reason và row counts trước/sau filter.
   - Tối thiểu **6/12 nguồn đạt `trainable`** để chạy T4 candidate đầu tiên; tối thiểu **2 nguồn trainable được giữ nguyên làm whole-source holdout**, không tham gia fit/tuning.
   - Tập trainable phải phủ đủ sáu family: traffic/request rate, errors, latency, resource saturation, availability/restart/replica và log-derived volume/error. Số lượng nguồn không được thay thế coverage family.
   - Mỗi nguồn lỗi được tối đa hai adapter/audit cycles trong v2.0 trước khi phải quyết định `unsupported` kèm lý do, trừ khi nguồn đó là cách duy nhất để lấp required coverage family.

2. **T2 feature contract**
   - Mọi trainable adapter tạo đúng ordered Entity Feature Contract v2, cùng units/window/cadence/missingness semantics và deterministic transform hash.
   - Identity/provenance string không nằm trong numeric vector; missing value không bị đổi thành healthy zero; arbitrary columns không được union/fill để che mismatch.
   - Serialization round-trip giữ `feature_layout=entity_keyed`, `feature_semantics_version=2`, ordered features, transformer config/hash và quality-policy compatibility.

3. **T3 live baseline**
   - T4 có live data chỉ khi có ít nhất **một cửa sổ liên tục 48 giờ được accepted**, với audit coverage/watermark đầy đủ, source/cluster fingerprint cố định, health attestation đạt và không overlap Prepare/inject/recovery sau khi mở rộng feature lookback + settling horizon.
   - “Không thấy audit event” không phải chứng nhận healthy. Missing retention, open recovery, thiếu watermark hoặc thiếu health evidence phải quarantine.
   - Default promotion cần tối thiểu **168 giờ accepted baseline tổng cộng** trên cùng pinned Connect/profile và có ít nhất một đoạn liên tục 48 giờ. Segment được cắt quanh mutation/gap phải giữ raw-sample disjointness khi split.
   - Recollection được time-box tối đa **hai lần hoặc 14 ngày lịch**, điều kiện nào đến trước. Nếu vẫn không có 48 giờ accepted, có thể chạy T4 public-only để tạo **offline candidate** với `live_baseline_verified=false`; candidate đó không được claim local FPR, không được shadow-promote hoặc activate default.

4. **Freeze benchmark trước fit**
   - Trước khi chạy T4, lưu evaluation manifest và benchmark `dynamic_fit`/compatible legacy reference trên đúng frozen holdouts.
   - Freeze seed, source balancing, row caps, contamination policy, split/episode policy, dependency horizon và resource budget. Test set không được dùng để chọn threshold/hyperparameter.

#### Exit gate sau T4 và trước T5 activation

| Metric/invariant | Ngưỡng DONE |
|---|---|
| Healthy false-positive rate | `<= 5%` và không cao hơn `dynamic_fit` trên cùng qualified holdout. Nếu `dynamic_fit > 5%`, Entity v2 phải giảm tương đối ít nhất 20%. |
| Labeled fault recall | `>= 80%` tổng và `>= 60%` cho từng required signal/fault family có support. |
| Labeled fault precision | `>= 70%`; không được tăng recall bằng cách đánh dấu gần như mọi window là anomaly. |
| `_system` leakage | `0` tuyệt đối trong target/scenario candidates. `_system` vẫn có thể là evidence bucket nhưng không targetable. |
| Identity/provenance attribution | `100%` labeled rows giữ đúng dataset/entity/source lineage qua transform và evaluation join. |
| Compile-invalid rate | Không cao hơn `dynamic_fit`; mọi invalid candidate có explicit compiler status, không lọt Pending. |
| Stability/reproducibility | Cùng artifact/manifest/seed tạo cùng content hashes và equivalent predictions; replay không tăng recurrence. |
| Runtime cost | Ghi p95 inference latency, peak memory và row throughput; candidate không vượt 2 lần `dynamic_fit` trên cùng hardware/batch nếu chưa có operator exception được ghi trong model card. |
| Missingness/coverage | Báo theo source/family/entity; không required family nào bị loại âm thầm hoặc chỉ còn missing-mask mà không có measured signal. |

5. **T5 candidate registration và activation**
   - Artifact chứa estimator/scaler/clusterer, ordered features, layout/semantics, transformer/training-manifest/policy hashes, library versions và model card.
   - Candidate chỉ được đăng ký selectable khi exit metrics đạt. Shadow evaluation phải chạy trên frozen live holdout và ít nhất ba read-only Analyze runs, ghi requested/effective model/fallback reason; silent fallback, `_system` target hoặc stale lineage đều fail.
   - Default activation chỉ sau G7 acceptance, operator sign-off và `live_baseline_verified=true`. Rollback về revision trước hoặc `dynamic_fit` phải được rehearsal dưới 60 giây mà không xóa artifact/audit history.

**DONE T1–T5** = entry gate đạt trước fit; exit metrics đạt sau fit; candidate pass shadow; G7 và operator sign-off hoàn tất trước default activation. Một training run tạo artifact nhưng không đạt ngưỡng là evidence hợp lệ của candidate bị reject, không phải lý do hạ DoD.

### Trạng thái DoD tại 2026-09-27

| Checkpoint | Trạng thái hiện tại | Kết luận |
|---|---|---|
| T1 trainable sources | `0/12`; cả 12 mới `partial` | **FAIL entry gate**; cần tối thiểu 6 trainable và đủ coverage family. |
| T2 adapters | Core transformer contract có tests; per-source v2 adapters chưa certified | **PARTIAL**. |
| T3 accepted live baseline | `0h accepted`; snapshot 168h đang quarantine vì audit coverage/health/recovery chưa chứng minh | **FAIL entry gate**; absence of event không đủ để tự chuyển healthy. |
| T4 authorization/readiness | Chưa đạt T1/T3 entry gate; chưa có frozen benchmark manifest | **BLOCKED BY DoD**; không fit/train trong trạng thái này. |
| Toxiproxy saved-endpoint probe | Full-suite integration fix; không chứng minh executor hoặc Docker acceptance | **OUTSIDE G1–G4/T1–T3 acceptance evidence**. |

## Checklist triển khai nguyên tử

Execution authorization 2026-09-26: user duyệt triển khai các bước trước T4, giữ checklist và dừng để trao đổi trước khi train. Implementation slice của G1–G4 và T1–T3 đã được đánh dấu riêng theo evidence; final gate acceptance vẫn mở khi chưa đủ live/integration evidence. T4/T5 training/promotion và live mutation không nằm trong lượt triển khai này.

## Implementation checkpoint — 2026-09-26

Các mục dưới đây ghi nhận **implementation slice đã chạy và evidence đã lưu**; chúng không tự chuyển final acceptance của gate thành complete. T4/T5 cố ý dừng trước fit/train theo authorization ở trên.

- [x] **G1 implementation slice:** provenance/query status, versioned Kubernetes/Docker/Host quality policy, source binding verification và immutable quality envelope đã nối vào collector/settings/API/Web. Causal evidence vẫn fail-closed khi source binding hoặc required-query quality chưa được chứng minh.
- [x] **G2 implementation slice:** read-only Kubernetes inventory resolve Service/workload/pod owner chain, UID/resourceVersion, readiness và cluster fingerprint; `_system`, direct Pod và target mơ hồ bị chặn. Compiler không còn fallback target mặc định.
- [x] **T1 bounded audit:** manifest `scratch/entity-v2-pretrain/public-audit-034db5aacab7b6cd7cd4aa35d1bfbfcc5434a40e5bc5bdcde3e938389c86a54b.json` ghi nhận đủ 12 input folders. Tất cả vẫn `partial`/chưa `v2_transform_verified`; bounded audit chưa đủ để coi source trainable.
- [x] **T2 contract slice:** `EntityCorpusTransformer` và ordered Entity v2 feature/missingness contract đã freeze ở mức code và unit tests; per-source adapter smoke certification còn mở.
- [x] **T3 snapshot/audit:** snapshot read-only 168h mới nhất đã persist tại `scratch/entity-v2-pretrain-refresh/live-raw-c10e2f19aa6d443ab2e659b2d3f1666b707fe782384e35b8786ac0102f20d367.json` cùng manifest `live-manifest-2bfd934dcd14e8cd8ba41db5215bb280971bc6d5b23ff275b5335b54140b9380.json` (142 queries, 166 series, 1,395,249 samples). Audit join tại `scratch/entity-v2-pretrain-refresh/live-audit-12733956148b08e01cd79c0a4669d4d0661a8e1ab60c9c9a515ff89500ecd2a8.json` vẫn phát hiện inject/recovery records và đánh `split_status=blocked_no_certified_baseline`; snapshot không được đưa vào baseline fit.
- [x] **G3–G4 implementation slice:** Gatekeeper chỉ phát `NOISE/TRANSIENT/ELIGIBLE`; Describe chỉ nhận declarative hypothesis; compiler materialize target snapshot hoặc trả failure/setup status; Prepare/Reconcile idempotency tests đã có. Final runtime acceptance còn phụ thuộc G5–G7.
- [ ] **T4–T5:** Chưa fit, train, benchmark, shadow-evaluate hoặc promote `unified_entity_v2.joblib`. Đây là điểm dừng có chủ đích để trao đổi với operator.
- [ ] **G5–G7:** Arm/inject/evaluate/recovery và Kubernetes/Docker acceptance chưa chạy trong lượt này; không có live mutation nào được thực hiện.

- [ ] **G1:** Hoàn thiện provenance, policy resolver và quality envelopes.
- [ ] **G2:** Hoàn thiện live identity resolver, ownership và stale snapshot.
- [ ] **T1:** Audit 12 corpus sources và xuất Entity v2 training manifest.
- [ ] **T2:** Freeze schema/transformer Entity v2 và chạy per-source smoke tests.
- [ ] **T3:** Recollect, persist và time-split live 168h corpus.
- [ ] **G3–G4:** Khóa eligibility/hypothesis boundary, compiler và Prepare/Reconcile state machine.
- [ ] **T4–T5:** Train, benchmark, shadow-evaluate và promote/rollback `unified_entity_v2.joblib`.
- [ ] **G5–G6:** Hoàn thiện Arm, inject truth, evaluate, rollback/recovery và remediation evidence.
- [ ] **G7:** Chạy Kubernetes/Docker acceptance, parity checks và cập nhật Archify/docs.
