# Hai phiên Analyze candidate và Advisor thật — 16/10/2026

**Đã hoàn tất hai phiên theo thứ tự.** Analyze dùng đúng bộ model đã train,
không refit/fallback. 9router `openclaw-full` trả12 hypotheses hợp lệ schema,
nhưng mỗi phiên có ít nhất4/6 rationale khẳng định quan sát error/latency không
có trong summaries đầu vào. Chưa thể dùng các rationale đó làm chẩn đoán.
Không stage, arm, inject fault hoặc sửa scheduler/lab.

## Allowlist và nguồn đã kiểm

Allowlist cũ dùng chung cho response Prometheus/Loki; nó **không chọn query Loki**.
Đã quan sát mỗi role một query10 phút, tổng14 roles, và lưu numeric responses tại
`scratch/label-probe-20261016/`. Resource có `fleet`, KSM có thêm `ksm_source`,
HTTP có các thuộc tính OTel; Loki aggregate chỉ có `app`. Không lấy raw log lines.

Code hiện dùng policy riêng từng role:

- Resource giữ namespace/pod/container khi có, node/runtime `id`, interface/cpu/
  metric identity; bổ sung pod UID từ metadata đã đọc. Không bỏ runtime `id`.
- CPU/memory loại container rỗng và `POD`. Network thực tế là series cấp pod,
  không có container; giữ family này theo transform đã train, không cộng thêm
  named-container/POD network. Runtime network trùng pod/interface/timestamp bị
  chặn để không đếm đôi.
- Bỏ các metadata đã xem xét như fleet/image/name/job khỏi resource, fleet/
  ksm_source khỏi KSM; hai series va chạm sau projection sẽ dừng dù giá trị bằng
  nhau. Registry cũng kiểm các chunk nối nhau; không sum/merge để che va chạm.
- HTTP giữ đầy đủ counter/bucket identity; Loki giữ app-only. Các query Loki
  và phép tính transform/threshold không thay đổi. Không tự thêm label lạ.

Replay offline toàn bộ14 response thật đã lưu qua projection: không va chạm,
không đổi giá trị mẫu. Fixture kiểm thêm collisions, label lạ/thiếu, UID,
CPU/POD/network và raw/non-numeric capture rejection.

## Model và runtime

Candidate manifest SHA256:
`527b58b50c1d6e603f061c19434b8b7c4e443c87a0ee42a91cddf6d682882c4c`.
Đường dẫn: `H:/Project/AIO-Chaos-Tool/scratch/lab-domain-fit-A-20261008/`.
Cả hai output ghi đúng manifest path ở `model_effective`, fallback null,
`refit=false`; model hashes trong `candidate_details` khớp manifest. Ba binary
được verify/load; frontend không có hàng đủ điều kiện để score.

Lượt r2 thu xong nguồn nhưng dừng trước deserialize vì `.venv` hiện có NumPy2.4.3,
pandas3.0.1. Không nới version check. Đã chuẩn bị runtime riêng tại
`scratch/candidate-runtime-20261016/site-packages`, chỉ cài hai phiên bản đã pin:
NumPy2.3.2 và pandas2.3.1. Python3.12.5, scikit-learn1.8.0, SciPy1.17.1 và
PyArrow25.0.0 đều khớp manifest. `.venv`, requirements, model và thresholds gốc
không bị đổi. Lượt r3 replay capture phiên1 đã lưu, không kéo lại lab; sau khi
Analyze và Advisor1 hợp lệ mới thu/chấm phiên2.

## Kết quả Analyze

Mọi thời gian dưới đây là **+07**. End được ghim khi lập lượt mới; giữ chung end
để hai phiên so được phạm vi. Step60s, tối đa6h/chunk, không query retries.

| | Phiên1: sau holdout | Phiên2: 168h |
| --- | --- | --- |
| Window chấm | 12/10 12:11–16/10 16:27 | 09/10 16:27–16/10 16:27 |
| Độ dài | 100h16m | 168h |
| Source query chunks | 238, rồi replay offline | 406 |
| Numeric samples thu | 2.789.685 | 4.672.307 |
| Feature rows88 cột | 66.176 | 110.880 |
| Rows chấm được | 60.088 | 100.660 |
| Rows UNKNOWN | 6.088 | 10.220 |
| Coverage chấm được | 90,8003% | 90,7828% |
| Cụm hiển thị có cảnh báo | 6 | 6 |
| Holdout overlap | false | true, ngoại lệ riêng phiên2 |
| Model fallback / refit | không / không | không / không |

Các cụm hiển thị gom model indications theo entity, không phải số incident
được chứng minh hoặc số context cluster KMeans. Không so tổng alarm như một
thước đo model accuracy giữa hai window dài khác nhau.

Metadata hiện hành khớp toàn bộ Deployment UID đã train; `owner_gap_slots=0`.
UNKNOWN gồm frontend toàn bộ6.016/10.080 rows vì chưa có independent HTTP
pipeline completeness; checkoutservice/emailservice/paymentservice lần lượt
24/24/24 rows ở phiên1 và46/48/46 rows ở phiên2 thiếu required input. Không có
scoring fallback cho các hàng này. Productcatalogservice/redis-cart chấm bằng
group resource_health không yêu cầu log; điều đó không chứng minh log có đủ
dữ liệu. BELOW_THRESHOLD không đồng nghĩa CLEAN.

Coverage pass chỉ là điều kiện scoreability của nhánh demo; output vẫn có
`source_binding_verified=false`, `causal_passed=false`. Không coi đó là nguồn
authenticated/certified, causal proof hay quyền A1. Đây là API ASGI in-process
cô lập với numeric capture thật, chưa kiểm server đang triển khai/browser UI.

Phiên2 đã đọc telemetry trong phần holdout trùng window, không đọc test/holdout
partition files. Không còn dùng phần dữ liệu đã xem/chấm này như unseen holdout
cho đánh giá sau đó. Model weights/thresholds vẫn giữ nguyên, không train lại.
Protected ranges và guard của strict/certification routes không bị gỡ.

## Advisor và kiểm claim

Mỗi phiên gửi đúng6 aggregate summaries cho **LLMAdvisor thật → 9router**, model
alias requested `openclaw-full`. Client không models.list probe hay retry/fallback,
raw metrics/logs/UID export hoặc scenario compilation/staging. Các output là
hypotheses, không phải fault đã xảy ra. Key nhập ẩn vào process và không ghi vào
repo/config/output artifacts. Không kết luận backend model vật lý từ tên alias.

| Loại claim | Kết quả |
| --- | --- |
| Service target | 6/6 khớp mỗi phiên |
| Model-score crossing threshold | Có căn cứ khi được nhắc; input có range và threshold |
| Error/latency observations | Ít nhất4/6 rationale mỗi phiên không có căn cứ trong input |
| Timeout, dependency, exception, resource cause | Chỉ là giả thuyết chưa được chứng minh |
| SLI names, p99/5xx, SLO threshold trong expected effects | Đề xuất/giả định; không phải metric hay SLO đã xác minh |
| Confidence0.65–0.75 | Tự đánh giá của provider, không phải xác suất đã calibrate |
| Time span | Input là span của sampled indications, không chứng minh sự cố liên tục |

Ví dụ rõ: phiên1 email/payment nói “Elevated error patterns”, recommendation
nói “elevated latency patterns”, shipping nói “Anomalous error pattern detected”.
Phiên2 currency/email/productcatalog/shipping cũng thêm quan sát error không có
trong input. Input chỉ có model scores/counts/timestamp span, top_features rỗng.

Emailservice và shippingservice có input summary giống hệt giữa hai phiên.
Emailservice đổi đề xuất từ service_failure sang network_latency. Biến thiên
đề xuất tự nó không chứng minh hallucination; các mệnh đề quan sát thiếu bằng
chứng ở trên là căn cứ rõ hơn.

Adapter trong hai phiên lịch sử này đặt model indications trong trường `error_pattern`, có thể gây
hiểu nhầm cho provider. Đây là confound về format cần sửa tiếp, chưa chứng minh
là nguyên nhân duy nhất. Giữ nguyên input/prompt trong cả hai phiên để không
âm thầm thay phép thử. Bước code tiếp theo là tách model evidence khỏi log/error
pattern và bổ sung per-feature evidence đúng units; không tự suy ra cause từ
anomaly score hoặc severity label.

Đã thực hiện bước sửa này và replay riêng phiên1; kết quả mới tại
[evidence/HTTP retest](candidate-evidence-retest-20261016.md). Giữ nguyên audit
và số liệu hai phiên dưới đây để đối chiếu, không ghi đè bằng contract mới.

Đối chiếu từng mệnh đề và từng field nằm trong
[claim audit](evidence/candidate-advisor-claims-20261016.json).

## Verification và artifacts

Full synthetic gate bản sửa nhãn: **1960 passed,5 skipped,0 failures/errors**,
whole-package coverage **74,7477%**, `full_gate_passed=true`:
`scratch/repo-synthetic-xl6c1obq/verification.json`. Code commit `d8a6396`.
Gate này chạy trên Windows trong project test environment, không thay runtime
proof ở hai phiên trên. Thêm61 focused tests trên runtime NumPy2.3.2/pandas2.3.1
đạt0 failures/errors; subset exit1 chỉ do whole-package coverage11,74% dưới70%,
không gọi đây là full gate khác. Log `scratch/candidate-pinned-runtime-tests.txt`.
Numeric captures, original responses, model hashes,
API results, provider inputs/outputs và audit local nằm tại:
`scratch/candidate-sequence-20261016-r3/`. Các lỗi/lượt trước được giữ riêng,
không ghi đè. Raw numeric captures không commit.
