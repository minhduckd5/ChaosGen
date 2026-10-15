> Snapshot/protocol cũ: yêu cầu ký, custody, amendment và freeze trong tài liệu này đã được user bỏ khỏi demo15/10. Dùng [plan hiện hành](demo-working-plan.md); giữ tài liệu này để tra cứu implementation/test lịch sử, không làm checklist bắt buộc cho demo.

# VM stdlib / bridge v2 — offline handoff, 2026-10-14

Owner trực tiếp duyệt phần (a) theo proposal commit 48b20bc, SHA256
2548abea960c5a9e37f63edb02173bbb0b78f4f2ef3886b261df139e6afc0f6e.
Đây là duyệt viết code và fixture; không phải quyền chạy SSH, Docker, đọc VM hoặc A1.
Phần (b) chờ hợp đồng cuối; (c) chờ xác nhận candidate đóng băng. Viewer hoãn.
Freeze, amendment và H1–H5 giữ nguyên trạng thái chưa ký.

## Artifact và trust boundary

- `scripts/read_lab_vm_metadata_stdlib.py`: reader tự chứa, chỉ import stdlib;
  CLI chỉ tạo handoff, không dispatch SSH/Docker. Remote bootstrap và worker dùng
  Linux/POSIX Python 3.10–3.14, `-I -S -B`; không import project/site-packages.
- `chaosgen/ingestion/lab_domain_vm_bridge.py`: đọc source/constant literals trên
  workstation, không thực thi script VM; kiểm source pins và schema v2.
- `lab_domain_operator_import.py`: v1 vẫn có đường riêng; v2 chỉ metadata admission.
  Không bỏ guard của contract/capture/demo và không cấp quyền chấm điểm.

VM artifact `lab-domain-vm-operator-projection/2` ghi `source_code` gồm SHA256 của
script bytes, bootstrap, worker loader; `delivery=ssh_stdin`, Python flags/version,
run/phase/challenge/support/approval, projection và deadline. Nó KHÔNG khai đã kiểm
hash toàn project trên VM. Map `reader_code_sha256` trong admission là code trên
workstation; `vm_reader` tách source VM và design-reference hash.
Policy mới `lab-domain-operator-import-policy/2` dùng các trường v1 cộng `vm_reader`
từ `expected_reader()`; không dùng v2 VM với v1 policy hoặc đổi reader giữa BEFORE/AFTER.

Provenance vẫn `operator_supplied_projection`: hash/source/runtime evidence do
operator cung cấp, không xác thực độc lập danh tính nguồn hoặc script đã thực chạy.
Design reference là proposal đã duyệt, KHÔNG phải hợp đồng A1 đã ký.
Source authentication, effective loaded configuration, certification, capture và
scoring đều giữ false. Config hash là bytes trên disk/mount, không chứng minh process
đã load chúng. Before/after binary/config hashes không chống được adversary thay file
rồi phục hồi giữa hai quan sát. Interpreter/OS/SSH/Docker daemon do operator quản lý.

## Input, projection, framing

Spec giữ host `10.50.1.220`, named container, Docker binary SHA256, exact POSIX
configuration references. Docker argv chỉ inspect container/image trên Unix socket;
không Config.Env, POST, exec, shell hoặc tool mutation.
Reader kiểm bind mount read-only, container/image/mount identity trước/sau,
RepoDigests không mơ hồ, hai config reads và binary pins trước/sau.
Mỗi response/config tối đa 1MiB; năm reads tối đa 5MiB. Binary tối đa 128MiB/lần.
Local regular-file reader dùng directory fds/O_NOFOLLOW ở mọi thành phần đường dẫn,
từ chối symlink/FIFO và thay đổi file trong read. Không giữ raw config/inspect/stderr.

Frame gồm header length, schema, source/packet lengths và SHA256; header tối đa 1024
bytes, source 256KiB, packet 16KiB. Chỉ exec sau khi mọi pin đúng và thấy EOF; partial,
trailing input, duplicated keys, nonfinite JSON hoặc sai pin bị từ chối.
Source giữ trong memory; sealed worker nhận GO/source/payload qua pipe riêng, không
phụ thuộc remote file hay `__file__`. Khả năng này không có nghĩa VM không ghi gì:
SSH/auth/Docker/OS logs vẫn có thể ghi; chạy reader phải khai lineage theo quyền riêng.

## Deadline và phần chưa có bằng chứng Linux

Bootstrap bắt timer 10s TRƯỚC input, kiểm monotonic deadline cả partial framing và
stdout backpressure; HUP/TERM đi qua cleanup. Supervisor tạo worker trong session/
process group riêng, giới hạn stdout 1MiB và stderr 64KiB, kill/reap và kiểm group vắng.
Worker có timer riêng theo deadline CÒN LẠI, ngay trước GO/framing; parent/SSH biến mất
không phải cơ chế cleanup duy nhất. Loader từ chối nếu không là group/session leader.
WNOWAIT giữ PID trước group kill, tránh dispatch kill sau khi PID worker đã được reap.

Cleanup có riêng tối đa 1s wait và 1s group-check; success end-to-end vượt 10s bị từ
chối. Không tuyên bố hard bound cho kernel uninterruptible I/O, processes thoát session/
process group, external Docker daemon hoặc remote environment chưa kiểm. Local SSH
timeout không chứng minh remote cleanup. Windows fixture kiểm logic POSIX bằng fake
process/fds/timer; không phải thực nghiệm Linux containment. Linux isolated measurement
và xác minh prerequisites là cổng còn thiếu trước promotion/runtime approval.

Bootstrap failure chỉ phát marker cố định, best-effort nonblocking stderr; không in
exception/input/config. Owner phải giữ local failed claim và evidence của lần transport
thất bại, kể cả khi mất kết nối không lấy được document; không lấy success cũ thay thế.
Importer giữ mirrored claim/failure, không tự retry hoặc ghi đè phase đã tiêu thụ.

## Handoff cho owner — CHƯA CHẠY

CLI chuẩn bị cần explicit spec/binding files và byte hashes, operator approval reference,
source SHA256, Python path và thư mục output mới. Nó tạo `stdin.frame`, `handoff.json`
bằng exclusive create; partial output không được dùng lại. Spec canonical SHA trong VM
document khác raw-file hash nếu owner dùng JSON không canonical; importer pin canonical
document, nên owner phải giữ/phân biệt hai loại hash.

Owner review hash script/bootstrap/loader và handoff trước khi xin quyền chạy thật.
`handoff.json` chứa argv SSH cố định, strict host key, no PTY/agent/forwarding/local
command/proxy/multiplex reuse; remote argument được POSIX-quote từ constants/pins,
không lấy shell command từ spec. Credentials/known-hosts/account chỉ owner nắm.
Owner phải truyền frame bằng byte stream và đóng stdin. KHÔNG pipe Get-Content hoặc
text redirection làm biến đổi bytes. Không có transport được chạy trong lần làm này.
SSH key/host identity, Python version/capabilities, Docker CLI/socket permission,
binary hash, mount/config refs và local filesystem vẫn chưa xác minh.

Sau quyền riêng, owner giữ stdout nguyên bytes, kiểm exit/result/hash, giữ failure,
công bố hash output rồi chuyển file cho metadata importer. Chỉ JSON canonical v2 hợp
lệ, support/freshness và pins đúng mới được nhập; root local + backup vẫn khóa/claim/
mirrored write như v1. Không tự mở runtime từ ngày lịch hoặc từ handoff đã chuẩn bị.

## Verification, blast radius và rollback

Giả thuyết: sai scope/pin/identity/config, partial/flood/hang/disconnect hoặc cleanup
không được chứng minh làm đọc/admission thất bại; không biến metadata thành capture.
Fixture kiểm JSON/frame canaries, fixed argv, sealed loaders, POSIX control flow,
remaining timer, publication failure, v1 compatibility, v2 negative cases, ancestry,
byte/time limits và immutable mirrors. Receipt/index riêng ghi cả failure và retest.

Blast radius thực hiện: source trong worktree offline và generated synthetic evidence.
Không network/dependency acquisition, SSH, Docker, VM/lab/live/holdout, scheduler,
push, LLM, restart hoặc inject. Full suite/coverage không được hạ để làm xanh.
Rollback source: owner review/revert commits; giữ receipt/failed claims, không xóa
bằng chứng để thử lại. Không có deployment cần restart/rollback. Không suy rollback
fault hoặc cleanup Z <60s từ timer reader; manual stop Z của A1 là việc riêng của owner.

Attestation vẫn UNKNOWN vì chưa nhận metadata/diff task thật; không tự kết luận gap
hay continuity từ hạn cũ. Coverage A1 đã chọn hướng trong phiên gồm toàn bộ query
support đến hết recovery, nhưng hợp đồng/numeric policy chưa ký. Candidate/model/
scaler/features/threshold chưa được xác nhận. Browser Advisor và Git bundle/evidence
backup D: vẫn chờ owner. Không có quyền tự ký hoặc điền dữ liệu còn thiếu.
