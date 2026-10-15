> Snapshot/protocol cũ: yêu cầu ký, custody, amendment và freeze trong tài liệu này đã được user bỏ khỏi demo15/10. Dùng [plan hiện hành](demo-working-plan.md); giữ tài liệu này để tra cứu implementation/test lịch sử, không làm checklist bắt buộc cho demo.

# Gói 5b operator-run: handoff source offline

Ngày 2026-10-12, Asia/Saigon. Chủ dự án đã duyệt triển khai offline theo proposal
SHA256 `b6377ffe3cb3e0c3ba8e7fa71041c6583cb5f47804557ce1e48dafdadae26b95`.
Nguồn và test nằm trên `codex/lab-domain-full-synthetic`; chưa push. Tài liệu này
không phải chữ ký amendment, quyền đọc thật, freeze release hoặc quyền chạy A1.
Các bản proposal/report đã được review trước đây được giữ nguyên.

## Phạm vi đã viết

| Artifact | Trách nhiệm |
| --- | --- |
| `lab_domain_read_policy.py`, `read_lab_domain_metadata.py` | Named Kubernetes GET; Prometheus/Loki GET chính xác; chiếu metadata phía operator |
| `lab_domain_vm_reader.py`, `read_lab_vm_metadata.py` | Docker inspect cục bộ với format cố định, socket Unix cố định; hash file cấu hình; không SSH |
| `lab_domain_reader_runtime.py`, `lab_domain_reader_worker.py` | Worker riêng, chỉ chạy sau handshake GO; hash package trước import; không retry; giữ receipt đã chiếu khi fail |
| `lab_domain_reader_deadline.py` | Deadline monotonic, output cap; Windows Job Object kill-on-close và kiểm active process bằng 0; POSIX process group |
| `lab_domain_operator_import.py`, `import_lab_domain_operator_metadata.py` | Import file chỉ định kèm hash, admission metadata riêng, BEFORE/AFTER, hai mirror bất biến và claim không tái sử dụng |

Mode `plan` và `fixture` không đọc hệ thật. Mode `operator` phải có cờ
`--operator-read-authorized`, reference `--operator-approval`, hash code và output
mới. Cờ này chỉ ghi ý định của người vận hành; bản thân nó không cấp quyền.
Runner synthetic từ chối mode operator và transport thật trước dispatch.

## Ranh giới nguồn và quyền

Metadata result dùng `operator_supplied_projection`. Semantic review riêng dùng
`operator_supplied_review`. Admission dùng scope `metadata_only`; không giả nhận
chữ ký, danh tính actor, effective loaded config, certification, capture hoặc score.
Hash giữ toàn vẹn từ khi operator công bố, không chứng minh origin hoặc lịch sử.
JSON chứa reference approval không thay thế việc chủ dự án khai hash trực tiếp.

Các cổng fixture/certification cũ vẫn giữ nguyên. Typed live contract và consumer
scoring hiện còn từ chối đường ngoài fixture. Importer mới chưa nối vào capture
hay scorer đó; admission metadata không mở A1. Cần review hợp đồng/amendment cuối,
catalogue, đường source/consumer tương ứng và quyền riêng trước promotion.
Viewer vẫn hoãn; chưa có A1 thật để phát lại. H1–H5 và các amendment chưa ký.

## Operator chuẩn bị, chưa chạy trong lượt này

1. Review commit, file hashes, read inventory, namespace, resource name, source
   proof và semantic review. Giữ code cố định trong cả BEFORE/AFTER. Canonical JSON
   plan là JSON UTF-8 compact, key sort, không newline; importer kiểm cùng bytes.
   Không lấy plan/resource UID từ fixture làm dữ liệu thật.
2. Kiểm runtime trên workstation và VM. Python và các thư viện đã có phải phù hợp
   project; ingestion package hiện import các thành phần ML và HTTP của project.
   Worker dùng `-I -S`, chỉ thêm các thư mục `site-packages` operator chỉ định;
   không chạy `.pth`. Chưa xác minh runtime/thư viện trên VM. Không tải dependency
   từ phạm vi duyệt này. Hash package không ghim interpreter hoặc thư viện ngoài
   project; operator phải ghi identity/runtime tương ứng trước vận hành.
3. Chạy preview source sau review để lấy `code_sha256` và `code_binding_sha256`.
   `--code-sha256` dùng digest canonical của map code. Map bao gồm package Python
   `chaosgen` và các script reader. Hash code không chống được actor cục bộ có
   quyền sửa source/tool giữa các bước; đây là môi trường operator kiểm soát.
4. Kubernetes dùng đường tuyệt đối và SHA256 binary `kubectl`; kubeconfig JSON
   chỉ một cluster/context/user, HTTPS server chính xác, CA và token/certificate
   nhúng. Không exec/auth-provider, file key, proxy hoặc insecure TLS. Operator tự
   chuẩn bị bằng tài khoản riêng; không gửi kubeconfig, key hoặc token cho Codex.
5. VM reader chạy cục bộ trên `.220`, không qua SSH client do Codex giữ. Binary
   Docker và config path phải đã review/pin. Reader yêu cầu đúng bind mount read-only;
   nếu deployment thật khác thì dừng, không tự đổi mount/compose. Cấu hình nhạy cảm
   chỉ được xử lý trong tiến trình operator, không chuyển nội dung cho AI.
6. Chỉ sau quyền đọc riêng và các điều kiện freeze/holdout mới thu metadata thật.
   Mốc 2026-10-12 12:00 +07 không tự mở quyền. Mode operator cần `--output` tuyệt đối
   mới; metadata thêm binary/config pins; VM thêm `--binding` và hash binding.
   Không gọi `/api/v1/status/config`, không POST/reload/restart/inject.
7. Thu BEFORE metadata và VM độc lập, ghi hash output trực tiếp qua kênh của chủ
   dự án. Policy import ghim plan, VM spec, code, run/phase/challenge, timestamps,
   source proof, semantic review, hash hai output và reference owner. Publication
   phải sau receipts, admission trong 120 giây sau publication và trong support
   window. Không dùng field tự khai như bằng chứng mật mã của actor.
8. AFTER cần lần đọc mới và hash BEFORE admission làm ancestor. UID/owner/container,
   resource/epoch, image/config và proof phải ổn định; receipt sao chép hoặc đọc
   trước BEFORE bị từ chối. Tổng tối đa 64 reads và 8 MiB raw cho cả cặp; mỗi raw
   command/HTTP response và mỗi projection tối đa 1 MiB. VM có ba inspect và hai
   config reads mỗi phase. Toàn bộ metadata và VM của một phase phải nằm trong
   support span tối đa 120 giây; worker mỗi read tối đa 10 giây, overshoot cleanup
   allowance 1 giây. Nếu không phối hợp được thì dừng, không nới budget ngầm.
9. Import vào hai root tuyệt đối, khác volume, không lồng nhau. Trên Windows,
   khác drive letter không tự chứng minh hai đĩa vật lý độc lập. Locks được lấy
   theo thứ tự root cố định. Claim/partial mirror/failed phase chặn nhập lại; không
   ghi đè success hoặc xóa claim để thử lại. Operator giữ cả evidence fail và index.

## Failure, kiểm resilience và rollback

Giả thuyết offline: nguồn treo, output flood hoặc worker không đọc stdin phải
không giữ tiến trình đã giao cho supervisor; schema/hash/source drift phải không
được nâng thành quyền capture/scoring. Test chỉ dùng I/O callback tự dựng và
driver child cố định; process tree được đo trên Windows hiện tại. POSIX group
implementation chưa được đo trên Linux/VM; chưa có nghiệm thu binary/transport
thật, độc lập clock hoặc source authenticity. Không suy ra cleanup stress Z từ
các phép đo reader này.

Reader không ghi raw responses, credential contents, config contents, headers
hoặc stderr thô. Fail sau một số read giữ receipts đã chiếu trong
`output.failure.json`, cùng claim; không tạo success output. VM fail trước projection
giữ failure/deadline metadata, không lưu raw inspect/config. Nếu persistence fail,
CLI báo failure hash null; operator không coi đó là evidence đủ và phải dừng.
Importer fail giữ hai failure mirror hoặc partial claim có thể kiểm; không tự retry.

Blast radius đã thực hiện chỉ là source, commit và synthetic files trong worktree.
Reader tương lai chỉ đọc target đã review; tiến trình dừng thuộc worker/job/group
của reader, không gồm collector, Docker daemon hoặc service. Windows Job Object
không phải sandbox; POSIX group không ngăn descendant cố ý thoát group. Khả năng
tool/OS thực tế vẫn cần owner kiểm trước promotion. Không có đo live <60s hoặc
đảm bảo zero outage từ lượt này. Owner dừng reader khi fail, giữ evidence và hủy
A1; rollback source dùng commit trước dưới review, không reset checkout gốc.
Quy trình API stop và đường độc lập cho stress Z trên worker `.211` vẫn do owner
soạn/kiểm, với mục tiêu recommendationservice đã chọn; A1 chưa được thực thi.

## Attestation, browser và lưu trữ còn chờ owner

Chưa nhận diff attestation, chưa query/chỉnh scheduler. Hạn 13/10 23:06:02 +07
vẫn là dự kiến từ tài liệu cũ, chưa xác minh task thật. Owner giữ XML trước/sau
cục bộ và chỉ gửi diff Duration/EndBoundary. End mới dự kiến 23/10 23:06:02 +07;
`P24D` chỉ đúng nếu StartBoundary còn 29/09 23:06:02 +07. Không Run, disable/enable
hoặc register lại; xác minh readback và lần chạy tự nhiên. Cúp điện do owner báo
không đủ để kết luận continuity hoặc một khoảng trống cụ thể; gap nếu có phải
ghi nhận, không được backfill bằng gia hạn.

Owner vẫn kiểm sáu bước browser cho Advisor bản LF đã review, export audit trước
reload, giữ screenshot và hashes; chưa có nghiệm thu browser mới. Git bundle ra
D: cần chứa nhánh full-synthetic; copy riêng scratch evidence/index vì Git bundle
chỉ giữ nội dung commit. Chưa tạo bundle/copy backup từ lượt duyệt code này.

Receipt đầy đủ, skip reasons, source hashes và các run fail trước sửa nằm trong
báo cáo/index 5b của lượt này. Diagnostic target giữ cổng coverage 70% nguyên;
coverage thấp của subset không được gọi là full pass. Chỉ receipt không-target,
không collect-only, không maxfail với `full_gate_passed=true` là cổng đầy đủ.
