> Snapshot/protocol cũ: yêu cầu ký, custody, amendment và freeze trong tài liệu này đã được user bỏ khỏi demo15/10. Dùng [plan hiện hành](demo-working-plan.md); giữ tài liệu này để tra cứu implementation/test lịch sử, không làm checklist bắt buộc cho demo.

# Review sau 5b — 14/10/2026, đề xuất chưa triển khai

Phạm vi: đọc source và metadata package cục bộ, lập đề xuất và mẫu lineage.
Không mạng/lab/live/holdout, không chạy reader, scheduler, model/LLM hoặc test mới;
không tải dependency, push, restart hay inject. Freeze giữ nguyên; amendment và
H1–H5 chưa ký. Source HEAD trước review là `c8be1c3f0f5f7ee1cbae7ca94decff82eeb22c15`.
Hồ sơ 5b trước được giữ nguyên: report SHA256
`df955759bd72dff03bd7900aba0fdb7c3fd48ed90cad09945ec649bc0e70ad66`, index SHA256
`a95d9e7fad815377f9ffe9a23130c2fa310623ec7f4a3d55edf9aefe50e11611`.

## 1. Attestation: chưa xác minh sau hạn dự kiến

Ngày theo client là 2026-10-14, đã qua hạn **dự kiến** 2026-10-13 23:06:02 +07
trong tài liệu cũ. Chưa nhận diff đã áp dụng hoặc output task thật. Phản hồi qua
hộp thoại là hướng dẫn kiểm tra, không phải xác nhận owner đã chạy các lệnh đó.
Trạng thái hiện tại là UNKNOWN; không ghi đã gia hạn, đã dừng hoặc coverage liên tục.

Owner tự cung cấp thời điểm kiểm tra có offset, identity TaskPath/TaskName chính
xác, LastRunTime/LastTaskResult/NextRunTime/NumberOfMissedRuns và các trường trigger
đã lọc. Nếu có nhiều task cùng tên, chọn đúng TaskPath; không mặc định task đầu tiên.
Không gửi XML đầy đủ, tài khoản, action arguments, token hoặc raw logs. Các lệnh
owner gửi chưa được Codex chạy hoặc kiểm trên scheduler thật.

LastRunTime gần và NextRunTime tương lai chỉ cho thấy snapshot scheduler; không
chứng minh các observation đều hợp lệ. NextRunTime trống không tự xác định task
đã dừng, nguyên nhân dừng hoặc timestamp gap. LastTaskResult=0 không tự chứng nhận
attestation chain, nguồn hoặc health. Cần phân biệt task execution và accepted coverage.

Source `chaosgen/evaluation/baseline_attestation.py` dựng interval từ **hai observation
kề nhau**, kiểm content hash/previous_hash, source/boundary, audit watermark,
health/inventory và mutation evidence; default max interval là 300 giây. Đây là
default source hiện tại, không phải xác minh policy phiên thật. Một lần task chạy
lại không tự tạo cả đoạn accepted coverage. Nếu có gap được chứng minh, giữ nguyên
gap; nối coverage tương lai từ các observation thực đạt điều kiện. Không backfill.

Chưa có dữ liệu để tính ngày A1 hợp lệ hay độ dài coverage còn lại. Owner cần cung
cấp summary đã duyệt gồm accepted interval trước/sau, bounds của phần chưa được
chứng minh, policy/chain/source fingerprints và reference hashes. Không đọc raw
journal hoặc holdout để tự suy ra. Không tự bỏ mọi interval cũ, cũng không nối một
đoạn liên tục qua gap. Điều kiện continuous/total của A1 phải lấy từ hợp đồng cuối.

Gia hạn hiện nay, nếu chưa làm, là quyết định vận hành mới cho tương lai. Owner giữ
XML trước/sau riêng và gửi diff đúng Duration/EndBoundary. `P24D` chỉ tương ứng đích
23/10 23:06:02 +07 khi StartBoundary thật còn 29/09 23:06:02 +07. Chưa có quyền ghi
scheduler cho Codex; không Run, bật/tắt hay register lại để kiểm chứng. Nếu task không
tiếp tục tự nhiên thì diff hai trường chưa đủ: dừng và review nguyên nhân/phạm vi
vận hành riêng, không sửa thêm trường ngầm. Không mặc định 23/10 đủ cho lịch A1 mới.

## 2. Runtime VM hiện tại: không phải stdlib-only

Chuỗi import thực trong source:
`read_lab_vm_metadata.py` → package `chaosgen.ingestion.__init__` → `analysis.py`
→ package `chaosgen.ml.__init__` và `anomaly_detector.py`; CLI cũng dùng bundle,
VM projector và reader runtime. Bundle import `requests` tại module scope.

Phân tích AST tĩnh thấy 42 module project trong eager import closure, bỏ qua
function-local imports và TYPE_CHECKING, xét conservative các nhánh module scope.
Không import/chạy project để tìm dependencies. Bảy import root ngoài stdlib:

| Import / distribution | Lower bound trong requirements project | Vì sao có trong closure |
| --- | --- | --- |
| `requests` / requests | >=2.25.0 | Bundle và HTTP clients |
| `yaml` / PyYAML | >=6.0 | Settings, pack loader, canonical features |
| `pydantic` / pydantic | >=2.0.0 | Schemas và settings |
| `numpy` / numpy | >=1.24.0 | ML modules được import eagerly |
| `pandas` / pandas | >=2.0.0 | ML và export loader |
| `joblib` / joblib | >=1.3.0 | Anomaly detector |
| `sklearn` / scikit-learn | >=1.3.0 | Detector/scaler/cluster imports |

Lower bounds không phải lockfile, không chứng minh mọi tổ hợp version tương thích.
Metadata distribution trên workstation hiện tại cho base dependency closure 20
distribution, gồm SciPy, threadpoolctl, python-dateutil/six, các dependency của
requests/pydantic và tzdata theo marker Windows. Đây không phải inventory VM.
Project khai Python >=3.10; các bản NumPy/Pandas/scikit-learn/SciPy hiện có trên máy
trạm yêu cầu >=3.11. Không copy site-packages Windows lên Linux. Chưa biết package
nào thiếu trên `.220`, nên không đưa lệnh cài đặt hoặc khẳng định phải cài toàn bộ.
JSON analysis cùng lượt này lưu dependency edges và metadata không có secret.

Copy nguyên vài file project vẫn gặp parent package imports; bỏ riêng ML chưa đủ
vì bundle còn requests. Worker hiện kiểm map toàn package `chaosgen` trước import
và runtime dùng cùng map. Tập module tùy ý cũng không khớp inventory/hash cũ.

### Phương án đề xuất

Một script tự chứa `scripts/read_lab_vm_metadata_stdlib.py`, chỉ stdlib, chạy local
trên VM bằng Python **đã có** (mục tiêu >=3.10, chưa kiểm VM) và Docker CLI **đã có**
được pin SHA256. Script có parent/worker mode cố định, cùng file hash, input schema
đóng, GO handshake, deadline monotonic, byte caps và cleanup/reap của owned process
group. Không import `chaosgen`, ML, requests, PyYAML, pydantic, site-packages hay `.pth`;
không SSH manager. Chưa tạo script hoặc chạy nó trong lượt review này.

Giữ fixed Unix socket, named container/image inspect format, mount identity,
BEFORE/AFTER identity checks, hai lần hash config có nofollow/regular-file checks,
không output env/raw config/stderr. Giữ `effective_loaded_config_verified=false`.
Đòi bind mount read-only như reader cũ; nếu metadata thật khác thì báo blocker,
không sửa compose hoặc hạ kiểm tra. Docker socket thường có quyền rộng; GET/inspect
allowlist của script không biến socket thành một principal chỉ-đọc.

Cần schema VM phiên bản riêng, dự kiến `lab-domain-vm-operator-projection/2`, ghi
**hash script thực đã chạy** và spec/binding hashes. Không chép map hash toàn repo
vào artifact rồi khai đã kiểm repo trên VM. Bridge trong importer nhận schema mới
dưới policy/code pin cuối đã review; v1 cũ vẫn là đường riêng. Không tự thay tên
provenance, không đổi metadata-only thành capture/scoring authority.

Kiểm dự kiến sau quyền triển khai: parity fixture với projector cũ, secret canary,
tamper/hash/schema/identity/mount/config drift, stdout/stderr flood, hang và unread
stdin, combined byte budget, nguồn chỉ stdlib và dependency isolation với `-I -S`.
POSIX stop/reap phải được đo trong môi trường Linux synthetic cách ly phù hợp trước
promotion; test Windows không chứng minh Linux containment. Process group không
ngăn descendant cố ý thoát group; không giả nhận cgroup sandbox hay bounded cleanup Z.

Stdlib-only tránh cài ML/dependency project lên nguồn telemetry, nhưng chuyển/copy
script vào VM và chạy helper vẫn cần quyền delivery/execution riêng. Ghi vị trí,
hash và thời điểm, tránh config/source directories; đánh giá drift theo fingerprint
đã đăng ký. Không tự tuyên bố mọi copy đều là source drift hoặc chắc chắn không drift.
Nếu Python/Docker phù hợp chưa có, dừng; installation cần quyết định riêng và lineage.

### So sánh lựa chọn

| Phương án | Trade-off | Trạng thái |
| --- | --- | --- |
| Giữ VM reader hiện tại | Tái dùng code đã test; eager ML/HTTP dependency và full package pin | VM compatibility chưa kiểm, không cài theo quyền hiện tại |
| Copy vài module không refactor | Parent imports và hash inventory vẫn vướng | Không giải quyết yêu cầu stdlib-only |
| Script tự chứa + bridge VM v2 | Không cài project dependencies; cần parity/containment/schema tests và owner code pin | Đề xuất ưu tiên, chưa duyệt/triển khai |

Ước lượng reader stdlib + bridge + kiểm offline đầy đủ: **6–10 giờ kỹ sư**, không gồm
thời gian owner, chuyển file/permission, môi trường Linux hoặc nghiệm thu trên VM.
Đây là estimate theo work breakdown, không phải thời gian đo hoặc hạn cam kết.

## 3. Đường găng để mở A1

Viết mã chưa kết thúc ở metadata. `lab_domain_contract.validate_profile` hiện từ
chối context ngoài fixture; `lab_domain_demo.admit` từ chối scorer ngoài synthetic.
`AggregateHTTPTransport` có source GET numeric aggregates thật, nhưng có transport
không đồng nghĩa typed source và consumer đã admission. Không xóa guard để nối nhanh.

| Thứ tự / việc | Loại | Điều kiện và phần mã còn lại | Estimate mã offline |
| --- | --- | --- | --- |
| 0. Xác minh attestation/power claim | Operator + quyết định | Trạng thái, source/coverage evidence; xử lý future continuity khi cần | 0h trong lượt này; chờ evidence, không đoán ngày A1 |
| 1. Reader VM stdlib + bridge | Mã + owner nghiệm thu | Hai schema/version pins riêng, parity/negative tests; chưa copy/chạy VM | 6–10h |
| 2. Typed operator-source admission nối capture | Mã + hợp đồng/chữ ký | Map importer proof/receipts sang source contract thật; config resolution/includes/env evidence, approval expiry, BEFORE/AFTER; giữ NAR-01..07/08a, claim và strict certification | 8–14h |
| 3. Scorer DEMO-ONLY thật, frozen bindings | Mã + owner model/threshold approval | Loader/feature/scaler/model/hash binding, single score claim, quality verdict trước score, audit local+D; không fit/training/LLM tự động, không tự promote Dynamic Fit hoặc model | 8–14h |
| 4. Khép catalogue và source clock/fingerprint | Operator + review, có thể cần mã | Digest/series tên đúng phiên bản, type/temporality/native HTTP, boundaries; không dùng `_total` giả định, không biến absent thành zero | 2–4h binder/negative cases nếu cần; phụ thuộc metadata chưa có |
| 5. Review Chaos Mesh phiên bản/timer/helper | Operator evidence + review | Exact installed version/revision, CR→container→PID/group→cgroup và timer ownership, independent stop/runbook Z; không suy timeout từ duration/chart | 0h code đã xác định; 2–4h review sau đủ source/metadata, code mới phải scope lại |
| 6. Chốt hash cuối và ký | Chữ ký/owner | DEMO-ONLY, gói 4 Z + recommendationservice `.211`, H1–H5, code/model/query/threshold, operator checklist | Không gộp thời gian ký vào giờ mã |
| 7. Freeze release có tên và smoke tương lai | Owner + vận hành | Source-bound window mới, attestation validity, criteria/checklist; mốc ngày không tự mở quyền | Không có quyền chạy trong lượt này |
| 8. Đăng ký A1 rồi thực thi | Owner/operator | Healthy baseline, trực phiên, API stop + đường độc lập, abort/collateral/recovery; giữ tối đa một rerun đủ điều kiện trước nhìn score | Không có quyền inject/capture thật trong lượt này |
| 9. Viewer bất biến cho demo với thầy | Mã sau A1 + owner review | Chỉ đọc audited score/threshold đã lưu; hash verify, nhãn phát lại, không chấm lại/LLM/inject | 4–8h; có thể viết bằng fixture sau duyệt, không chặn capture A1 |

Các nhánh 1–3 có thể chuẩn bị offline trước metadata cuối, nhưng không chốt contract,
catalogue/model registration bằng dữ liệu fixture. Thu A1 không chờ viewer; việc
chấm sau capture vẫn cần **quality verdict trước mọi score** và code quality route
đủ trước phiên để không đánh đổi cả A1 vào một consumer chưa chứng minh. H4/trình diễn
cuối cần Advisor/browser và viewer, dù viewer không chặn fault/capture.

Tổng phần mã rõ ở bảng, gồm VM/typed-source/scorer và catalogue nếu cần: **24–42h**;
viewer thêm **4–8h**, thành **28–50h**. Đây là estimate mới cho phần còn lại, không
được cộng vào 18–29h 5b như thời gian đã đo, cũng không bảo đảm lịch. Loại trừ source
acquisition khi source đúng Chaos Mesh version chưa có, quyền/lab/owner, evidence
cleanup/coverage, training/model certification, Linux setup và nghiệm thu thật.
Chưa có ngày smoke/A1 mới; không gia hạn mặc định theo lịch B2/B3 cũ.

## 4. Lineage và operator items chưa có evidence

Mẫu post-event riêng tại `lab-domain-power-claim-20261014-draft.json`. Nó ghi câu
“không ảnh hưởng” được chuyển qua pasted context là owner claim chưa kiểm chứng;
thời điểm/phạm vi máy, restart, gap và continuity đều unknown. Đây chưa phải append
vào lineage chính thức; không sửa baseline history hoặc report cũ. Chỉ owner có thể
cung cấp các trường còn thiếu và chấp nhận reference/hash của record cuối.

Browser acceptance của Advisor và git bundle ra D: vẫn chờ owner. Bundle cần nhánh
`codex/lab-domain-full-synthetic`; scratch evidence/index copy riêng. Không Codex
browser workaround, backup, scheduler hay lab operation từ review này.

Blast radius của lượt này chỉ là tài liệu/hash cục bộ. Giả thuyết đề xuất: script
stdlib mới không kéo code ML hoặc raw secrets và từ chối dữ liệu thiếu; chưa test
giả thuyết đó, chưa claim VM readiness. Rollback proposal là bỏ/revert commit tài
liệu dưới review, không đụng checkout gốc, scheduler, VM hay lineage đã chốt. Không
có đo live hoặc bảo đảm fast rollback <60s cho fault Z.
