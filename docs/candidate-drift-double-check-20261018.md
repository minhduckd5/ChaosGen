# Double-check recommendation / productcatalog — 18/10/2026

**Không thấy bằng chứng restart sau train hoặc đổi CPU/RAM limit. Tuy nhiên,
phân phối memory đã khác train rõ ràng và tỷ lệ cảnh báo cao được tái hiện.**
Chưa xác định nguyên nhân vật lý của thay đổi memory; không gọi đó là một sự cố
hay tự coi toàn bộ capture là dữ liệu khỏe. Không fit lại hoặc đổi threshold.

## Phạm vi và nguồn

- Cùng candidate manifest SHA256
  `527b58b50c1d6e603f061c19434b8b7c4e443c87a0ee42a91cddf6d682882c4c`,
  cả ba binary/scaler/threshold vẫn khớp hash; runtime numerical pin giữ nguyên.
- Đọc riêng `train-features.parquet`, hash
  `a7f505f28c2e8d6b2f8c2ab6f82766c4a39a2f74565946bbf8df0b1def937df9`.
  Xác nhận mọi hàng đều có split=train. Không đọc/hash file holdout/test.
- Các hàng train của hai entity thực tế thuộc **35 segments, từ30/09 07:51:36
  đến03/10 20:25:36 (+07)**, mỗi entity1961 hàng. Không phải toàn bộ khoảng
  baseline29/09–06/10 đều là các hàng dùng để fit.
- Tái tính feature/inference từ capture phiên1 đã lưu, **12/10 12:11 đến16/10
  16:27 (+07)**,6016 hàng/entity. Số đếm khớp báo cáo16/10.
- Đọc Prometheus `10.50.1.220:9090`:4 query_range metadata, step60s trong đúng
  cửa sổ trên, cộng1 instant query lúc06/10 12:00 (+07) để đối chiếu limit và
  deployment generation. Cả5 requests thành công, không retry/redirect/proxy.
  Không đọc Loki/raw log, credentials hay cấu hình ứng dụng; không thay đổi lab.

## Restart và limit

| Kiểm tra | recommendationservice | productcatalogservice |
| --- | --- | --- |
| Pod tạo lúc (+07) | 12/09 12:22:16 | 12/09 12:21:43 |
| Container bắt đầu lúc (+07) | 20/09 18:07:25 | 20/09 18:07:47 |
| Restart counter trong12–16/10 | 1, không tăng | 1, không tăng |
| Deployment generation06/10 và12–16/10 | 2 | 2 |
| CPU limit06/10 và toàn capture | 0,2 core | 0,2 core |
| RAM limit06/10 và toàn capture | 450 MiB | 128 MiB |

Mỗi series metadata có6017 điểm, đầy đủ grid60s gồm cả endpoint cuối; UID khớp
pod trong capture. Limit trong capture có6022 điểm gồm support, mỗi resource
chỉ1 giá trị. Không thấy pod thay thế, container mới bắt đầu hay tăng restart
counter trong khoảng đang đánh giá. Container start time có trước train.

Kết quả không ủng hộ giả thuyết restart/đổi limit sau06/10. Không dùng deployment
generation để chứng minh mọi cấu hình ứng dụng/ConfigMap hoặc runtime setting
đều bất biến; các nội dung đó không được đọc trong lượt này. Đây là lịch sử
telemetry của12–16/10, không phải kiểm sức khỏe hiện tại ngày18/10.

## Đối chứng model và phân phối feature

| Entity | Cảnh báo trên train | Cảnh báo12–16/10 | Median memory__mean train → mới |
| --- | ---: | ---: | ---: |
| recommendationservice | 0/1961 =0% | 5244/6016 =87,1676% | 43,8724 →39,2155 MiB (−10,61%) |
| productcatalogservice | 36/1961 =1,8358% | 3320/6016 =55,1862% | 21,2708 →16,4619 MiB (−22,61%) |

Train là đối chứng in-sample, không phải đánh giá tổng quát hóa. Không có UNKNOWN
ở hai entity trong hai tập so sánh; threshold/scaler/model đều giữ nguyên.

- Median memory__mean lệch **−4,6569** và **−4,8089** đơn vị frozen scaler tương
  ứng recommendation/productcatalog. Đây là robust-scaled deviation, không phải
  z-score. 73,87%/100% giá trị mới nằm ngoài min–max train của feature này.
- Median saturation__mean giảm từ9,7494%→8,7146% và16,6178%→12,8609%.
  Ở100% raw slots hợp lệ của cả hai entity, memory/limit chi phối công thức
  `max(cpu/cpu_limit, memory/memory_limit)`. Vì vậy memory và saturation là
  các nhóm feature có tương quan mạnh, không phải hai bằng chứng độc lập.
- Median CPU/network/log-volume thay đổi ít hơn. Recommendation CPU/network
  có phân phối rộng hơn train dù median gần nhau; log_error_rate vẫn0 ở cả hai
  tập được so sánh. Điều này không chứng minh không có mọi loại lỗi ứng dụng.
- Không phải một spike ngắn: tỷ lệ cảnh báo theo ngày recommendation lần lượt
  **91,82%;92,99%;91,18%;83,96%;74,16%** cho12–16/10. Productcatalog tương ứng
  **54,44%;56,32%;54,58%;56,04%;53,70%**. Ngày12/16 chỉ có cửa sổ một phần ngày.

## Kiểm lại pipeline và độ nhạy model

Đối chiếu riêng từng pod/container: chỉ1 runtime memory series, raw memory sau
float32 khớp chính xác capture, không có double counting. Tái tính độc lập
saturation từ CPU/memory và limits: max absolute error=0. Tái tính rolling6 bins
mean/std(ddof0)/p95 và one-step roc của memory từ raw rows: sai số=0 cho cả hai
entity. Các median feature train cũng khớp median đã đóng trong scaler.

Không phát hiện lỗi số học/unit hoặc cộng trùng trong các phép kiểm này. Chúng
không xác thực độc lập cAdvisor/source, không chứng minh toàn bộ pipeline không
có lỗi khác, và không giải thích vì sao working set thực tế thay đổi.

Chạy thêm diagnostic inference: thay **đồng thời nhóm memory và saturation**
trong vector đã scale bằng median train (0), không sửa artifact, không fit:

| Entity | Vector thật | Vector diagnostic thay memory+saturation |
| --- | ---: | ---: |
| recommendationservice | 87,1676% | 0% |
| productcatalogservice | 55,1862% | 0,6150% |

Đây là vector nhân tạo, có thể ngoài manifold dữ liệu thật; không phải FPR mới,
không phải score được chấp nhận để báo demo và không phải thử nghiệm nhân quả.
Thay riêng CPU/network cũng làm tỷ lệ đổi mạnh trong model phi tuyến, nên không
kết luận memory là nguyên nhân duy nhất. Diagnostic chỉ xác nhận độ nhạy model
với những feature đang khác train; không dùng để che cảnh báo thực tế.

## Kết luận cho demo

Nhận định của owner về việc không restart/đổi limit được telemetry đã kiểm ủng
hộ. Nhưng giữ nguyên hạ tầng không bảo đảm memory distribution không đổi.
Model hiện nhận diện sự khác biệt với train, chưa chứng minh sự khác biệt đó là
sự cố. Vì recommendation đã cảnh báo87% trước fault, không dùng riêng kết quả
ANOMALOUS của model làm tiêu chí chứng minh A1 phát hiện fault.

Giữ nguyên candidate làm đối chứng. Chưa có đủ lý do để tự động retrain hoặc
nới threshold. Nếu owner xác nhận một khoảng mới thực sự khỏe, có thể đánh giá
riêng trên khoảng đó rồi quyết định fit lại bằng healthy data gần đây, với
evaluation window tách riêng. Không coi những hàng đang dưới ngưỡng là nhãn
CLEAN để tự chọn dữ liệu train. A1 vẫn cần baseline/target/cap/stop độc lập.

## Artifacts và verification

[Receipt aggregate](evidence/candidate-drift-double-check-20261018.json) chứa
quantiles toàn bộ projected features, score distributions, tỷ lệ từng ngày,
metadata/limits, phép kiểm số học và hash nguồn/harness. Artifacts cục bộ:
`scratch/candidate-drift-check-20261018/`. Không commit bảng train hay raw capture.

Lượt này không sửa runtime code/dependency; không chạy lại full synthetic gate
vì không có code change. Gate trước1978 passed/5 skipped vẫn là bằng chứng code
`808ba20`, không phải gate mới của lần đọc telemetry. Các assertion diagnosis
đã qua, tái hiện chính xác5244 và3320 positive rows. Không gọi Advisor/provider,
không refit, scheduler, fault hoặc runtime mutation; không có lab rollback cần làm.

Audit diagnosis chặn26 lần đọc bytecode cache `.pyc`, Python dùng source `.py`.
Đây không phải truy vết lại108 attempts của ASGI harness cũ, nên không kết luận
toàn bộ108 cũ từ26 lần mới. Browser/server triển khai cũng chưa được kiểm.
