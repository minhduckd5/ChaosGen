# Candidate / Advisor: sửa evidence và chạy lại phiên 1

Đã chạy lại Analyze qua route ASGI thật trong phiên cô lập, rồi gọi 9router
`openclaw-full` thật. Dùng nguyên capture aggregate phiên 1: **12/10 12:11 đến
16/10 16:27 (+07), 100h16m**, step60s, không chồng holdout. Không query lab mới,
không refit/đổi ngưỡng, không chạy phiên2, không stage/fault hay sửa scheduler.

## Analyze và frontend

- Manifest SHA256 `527b58b50c1d6e603f061c19434b8b7c4e443c87a0ee42a91cddf6d682882c4c`;
  hash cả ba model giống lần trước, `model_effective` đúng manifest,
  `model_fallback_reason=null`. Runtime NumPy2.3.2/pandas2.3.1 giữ nguyên.
- 2.789.685 numeric samples, 66.176 feature rows, **66.102 scoreable / 74 UNKNOWN**;
  coverage99,8882%, so với90,8003% trước sửa. Có7 nhóm hiển thị theo entity,
  không phải số cluster KMeans.
- Frontend: từ6.016 UNKNOWN xuống **2 UNKNOWN**, chấm được6.014 hàng;1.079 hàng
  vượt ngưỡng,4.935 hàng dưới ngưỡng. Các entity khác giữ nguyên số đếm.

Eligibility HTTP mới chỉ dùng cho adapter demo candidate, tên policy
`demo_counter_bucket_consistency`. Tái dùng nguyên arithmetic: count delta khớp
bucket+Inf theo từng identity, bucket đơn điệu, clock nguồn khớp count/bucket,
có cặp mẫu liền kề trên grid, counter không reset, quantile có đủ support.
Identity tập count/clock/bucket phải khớp; rolling support qua gap vẫn bị mask.
6.020 raw HTTP slots đủ điều kiện trong support đã capture. Hai feature rows
frontend vẫn thiếu required input và được giữ UNKNOWN.

Đây là kiểm nhất quán các aggregate đang có, **không loại trừ mất dữ liệu đồng
thời ở cả count và bucket**, không xác thực nguồn. `complete_http_slots=0`
vẫn phản ánh thiếu chứng cứ pipeline độc lập; `http_eligible_slots` là trường
riêng. Nhánh strict mặc định không đổi và vẫn deny thiếu pipeline evidence.
`telemetry_quality.passed` ở adapter này chỉ là coverage>=80%; `causal_passed=false`,
`source_binding_verified=false`. Không suy ra CLEAN hay chấp nhận certification.

## Tỷ lệ cảnh báo theo entity

Mẫu số là ANOMALOUS+BELOW_THRESHOLD; UNKNOWN được loại khỏi mẫu số. Không có hàng
chấm được thì tỷ lệ là null, không phải0. Đây chưa phải tỷ lệ dương tính giả.

| Entity | Vượt ngưỡng | Chấm được | UNKNOWN | Tỷ lệ cảnh báo |
| --- | ---: | ---: | ---: | ---: |
| adservice | 0 | 6016 | 0 | 0% |
| cartservice | 0 | 6016 | 0 | 0% |
| checkoutservice | 0 | 5992 | 24 | 0% |
| currencyservice | 1645 | 6016 | 0 | 27,3438% |
| emailservice | 75 | 5992 | 24 | 1,2517% |
| frontend | 1079 | 6014 | 2 | 17,9415% |
| paymentservice | 1993 | 5992 | 24 | 33,2610% |
| productcatalogservice | 3320 | 6016 | 0 | 55,1862% |
| recommendationservice | 5244 | 6016 | 0 | 87,1676% |
| redis-cart | 0 | 6016 | 0 | 0% |
| shippingservice | 1 | 6016 | 0 | 0,0166% |

Recommendation và productcatalog có tỷ lệ cao, cần đối chiếu một khoảng lab
được biết là bình thường trước khi kết luận false positive/drift. Không điều
chỉnh threshold để giảm các con số này. Tại hàng có score cao nhất, nhiều entity
có memory thấp hơn baseline median; đó cũng có thể là statistical novelty,
không mặc nhiên là exhaustion hay sự cố. Các giá trị đại diện không giải thích
toàn bộ các hàng cảnh báo.

## Advisor: evidence và kết quả kiểm claim

Model scores/counts/threshold/span chuyển sang `evidence.model`, không còn nằm
trong `error_pattern` (trường này null). Thêm sampling counts/rate và tối đa3
feature đo thật tại hàng có score cao nhất, xếp theo độ lệch robust scaler.
Mỗi feature có tên, giá trị, đơn vị, timestamp, baseline median/denominator và
độ lệch đã scale. Không gọi đó là z-score hoặc attribution của IsolationForest.

Mean/std/p95 giữ đơn vị signal; roc là hiệu giữa hai bin60s, không chia thêm60.
Các thống kê dùng6 bins, tối thiểu3 quan sát. `latency` gốc là histogram p95
từng interval; `latency__p95` là p95 trên các giá trị bin đó, không phải p95
gộp toàn bộ request của cả phiên. Severity0,5 chỉ là nhãn hiển thị.

Prompt mới cấm suy đoán metric/error/latency/cause/incident duration và cho phép
abstain. Provider chọn `observation_ids` từ input, trả đúng target và có thể
chọn một fault **chỉ như phép thử tương lai**. Schema cấm prose tự do; checker
chặn ID lạ, target sai, ID trùng hoặc vừa báo thiếu dữ liệu vừa chọn fault.
Quan sát hiển thị được lấy lại từ input đã kiểm, không dùng số liệu LLM tự viết.
Mỗi lần review trả audit, giữ raw provider selection và kết quả check.

9router gọi một lần mỗi summary, không probe/retry/fallback. Cả7 output hợp
schema; **21 evidence selections hợp lệ,0 violation/unsupported selection**.
Email/payment/shipping abstain; currency/frontend/recommendation đề xuất
network_latency; productcatalog đề xuất resource_exhaustion. Các lựa chọn fault
này chưa được chứng minh phù hợp và không được compile/stage/execute. Ví dụ
memory thấp hơn baseline không chứng minh exhaustion, và network throughput
không tự chứng minh latency; checker không xác nhận quan hệ nhân quả này.

So với baseline: trước sửa có4/6 rationale thêm quan sát error/latency không có
input; sau sửa không có factual selection sai trong7 output. **Đã đổi cả input
và output contract**, thêm frontend và bỏ historical prose tự do, nên không coi
đây là phép đo provider tự nhiên hết hallucination hay một A/B đồng nhất.
Đây là kết quả end-to-end của cách cung cấp/giới hạn/check chứng cứ mới.

## Phạm vi bằng chứng và bước còn lại

Chưa kiểm server đang triển khai hay UI/browser; không suy ra danh tính model
backend sau alias9router. Capture và ownership metadata là snapshot lần thu
trước, không xác nhận trạng thái Kubernetes hiện tại. API replay audit giữ108
file-open attempts bị chặn, cùng số lượng/category như lần trước; harness cũ
chỉ ghi category, không ghi đường dẫn nên chưa xác định từng attempt. Có0 query
attempt mới; các truy cập bị chặn không làm candidate fallback.

Owner chỉ cần chỉ ra một khoảng lab chắc chắn bình thường nếu muốn đánh giá
false positive. Trước A1 vẫn cần đúng target, baseline hiện tại khỏe, duration/
resource cap, stop độc lập và cleanup; không dùng grounding pass để mở fault.

Input/output, hash, counts trước/sau và audit từng service được giữ trong
[receipt aggregate](evidence/candidate-evidence-retest-20261016.json).
Capture76MB không commit; artifacts cục bộ:
`scratch/candidate-evidence-retest-20261016/`. Kết quả cũ được giữ nguyên trong
`scratch/candidate-sequence-20261016-r3/` và
[báo cáo hai phiên cũ](candidate-two-session-results-20261016.md).

## Verification code

Code commit `808ba20`. Full synthetic gate mới: **1978 passed,5 skipped,0 failed/
errors**, whole-package coverage **74,8037%**, `full_gate_passed=true`. Receipt:
`scratch/repo-synthetic-urv51jkm/verification.json`, log:
`scratch/evidence-full-gate-20261016.txt`. Runtime Windows, synthetic guard,
không phải OS sandbox hay bằng chứng lab/Linux/browser. Receipt aggregate ở
trên giữ hash receipt gate và hash source đã đối chiếu với pins của gate.

43 focused tests trên runtime numerical pin đã qua trước lượt full; subset
exit1 vì whole-package coverage13,57% dưới70%, không phải assertion failure.
Hai test bổ sung nhánh prospective/deny nằm trong full gate1978. Test mới dùng
fixture tự dựng; không dùng capture thật trong synthetic suite. Không thêm
dependency, không đổi fixture guard, threshold hay strict scoring semantics.

Rollback code: revert commit `808ba20` trên branch này rồi chạy lại gate; capture
và model cũ không bị sửa. Không có tài nguyên lab cần cleanup từ lượt này.
