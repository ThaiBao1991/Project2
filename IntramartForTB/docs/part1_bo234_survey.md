# Khảo sát Kỹ thuật & Thiết kế Pipeline Phần 1 — Bộ 2.3.4 điểm (`DOCServlet?action=5040`)

> **Trạng thái khảo sát:** Đã hoàn tất khảo sát trình duyệt ở chế độ **chỉ đọc (read-only)** cho tài khoản `bao12953` tại `http://vdm-intramart/imart/DOCServlet?action=5040`. Tài liệu này tổng hợp các phát hiện đã kiểm chứng để làm cơ sở thiết kế `part1_bo234_crawler.py`, `part1_bo234_exporter.py` và `offline_lookup_app.py` với yêu cầu không lưu cứng bất kỳ `JSESSIONID`, cookie hay mật khẩu nào trong mã nguồn hoặc cấu hình.

---

## 1. Kiểm tra Dung lượng Ổ đĩa (`C:\` vs `D:\`) & Vị trí Lưu trữ Mặc định

| Ổ đĩa | Tổng dung lượng | Dung lượng trống (đo thực tế) | Đánh giá sử dụng |
| :--- | :--- | :--- | :--- |
| `C:\` | ~138.62 GB | **~7.06 GB** | **Không phù hợp** làm thư mục lưu dữ liệu tải về (dễ đầy ổ hệ thống). |
| `D:\` | ~98.78 GB | **~80.69 GB** | **Phù hợp** làm `storage_dir` và `read_dir` mặc định: `D:\Intramart_TaiLieuChiThiSX`. |

- **Ước lượng dung lượng nền trước khi quét (`preflight`):**
  - Với **2,686 bản ghi** (ước lượng cơ sở `512 KB / bản ghi`, hệ số an toàn `1.25`): `~1,719,040,000 bytes` (**~1.60 GiB**), cộng thêm ngưỡng an toàn tối thiểu `min_free_gb = 2.0 GB`.
  - Khi chạy `--mode scan-pages`, crawler thu thập tập URL duy nhất và gửi tuần tự các request `HEAD` tới máy chủ tệp (`192.168.40.23`) để đọc `Content-Length` thực tế, tính `estimated_bytes` chính xác trước khi tải hàng loạt.
- **Tách biệt mã nguồn và dữ liệu:**
  - Workspace `IntramartForTB` chỉ chứa mã nguồn, tài liệu khảo sát, test và `config_local.json` (không chứa bí mật).
  - Toàn bộ SQLite (`catalog_index.sqlite`), HTML gốc (`raw_pages/`), tệp đính kèm (`files/`), báo cáo (`exports/`) và checkpoint (`logs/crawl_state.json`) lưu tại `storage_dir` (`D:\Intramart_TaiLieuChiThiSX` mặc định), dùng đường dẫn tương đối (`local_relpath`, `raw_page_relpath`) để có thể sao chép hoặc di chuyển sang `read_dir` khác.

---

## 2. Phạm vi Hệ thống (`Tài liệu chỉ thị sản xuất`) & Quy tắc Loại trừ

### 2.1. Danh mục 10 phân hệ (`SUBSYSTEMS` trong `intramart_common.py`)

Chỉ **Phần 1 (`part1_bo234`)** được kích hoạt và crawl trong đợt này; các Phần 2..10 được đăng ký trước ID, mã thư mục và chỉ mục `cross_links` để liên kết chéo về sau:

| ID | Mã phân hệ (`code`) | Tên hiển thị | Thư mục lưu trữ | Trạng thái |
| :---: | :--- | :--- | :--- | :--- |
| 1 | `part1_bo234` | `Bộ 2.3.4 điểm` | `01_Bo_2_3_4_Diem` | **Enabled** |
| 2 | `part2_cpline` | `Bản chỉ thị thay đổi CP-Line` | `02_Ban_Chi_Thi_Thay_Doi_CP_Line` | Disabled (Reserved) |
| 3 | `part3_banve` | `Bản vẽ linh kiện` | `03_Ban_Ve_Linh_Kien` | Disabled (Reserved) |
| 4 | `part4_ngoaile` | `Chỉ thị ngoại lệ-thao tác đặc biệt` | `04_Chi_Thi_Ngoai_Le_Thao_Tac_Dac_Biet` | Disabled (Reserved) |
| 5 | `part5_dieukien` | `Biểu điều kiện sản xuất` | `05_Bieu_Dieu_Kien_San_Xuat` | Disabled (Reserved) |
| 6 | `part6_fvdm_fmab` | `FVDM - FMAB - Hình mẫu` | `06_FVDM_FMAB_Hinh_Mau` | Disabled (Reserved) |
| 7 | `part7_chidaothaotac` | `Quản lý Bản Chỉ Đạo Thao Tác` | `07_Quan_Ly_Ban_Chi_Dao_Thao_Tac` | Disabled (Reserved) |
| 8 | `part8_thuyetminhkt` | `Bản Thuyết Minh Kiểm Tra` | `08_Ban_Thuyet_Minh_Kiem_Tra` | Disabled (Reserved) |
| 9 | `part9_cpfmea` | `CP - FMEA` | `09_CP_FMEA` | Disabled (Reserved) |
| 10 | `part10_ppap` | `PPAP` | `10_PPAP` | Disabled (Reserved) |

### 2.2. Ngoại lệ Bắt buộc (Hard Exclusion)

- **`Tra cứu biên bản giáo dục`** bị **cấm tuyệt đối**: không đăng ký vào `SUBSYSTEMS`, không crawl, không import vào SQLite và không hiển thị trong ứng dụng tra cứu.
- Hàm `is_excluded_subsystem()` trong `intramart_common.py` chuẩn hóa chuỗi bằng `fold_vietnamese_text()` (chuyển `đ`/`Đ` -> `d`/`D` trước khi tách dấu NFD) để chặn mọi biến thể có dấu, không dấu, hoa/thường hoặc dấu gạch.

---

## 3. Điều hướng Portal & Các Endpoint Đã Kiểm Chứng (`DOCServlet`)

Toàn bộ giao diện `DANH SÁCH BỘ TIÊU CHUẨN SẢN XUẤT 2.3.4 ĐIỂM` chạy qua servlet `DOCServlet` trên `http://vdm-intramart/imart/`:

| Mục đích | Phương thức & Endpoint | Ghi chú kỹ thuật |
| :--- | :--- | :--- |
| Trang khởi tạo | `GET http://vdm-intramart/imart/DOCServlet?action=5040` | Mở form `<form name="formVM" id="formVM">` |
| Tìm kiếm & Phân trang | `POST http://vdm-intramart/imart/DOCServlet?action=5040&isSearch=1` | `application/x-www-form-urlencoded`, 27 trường `formVM`, tương thích `HTTP/1.0` cho IIS 8.5 |
| Xuất Excel chính thức | `POST http://vdm-intramart/imart/DOCServlet?action=5050` | Trả về `B234_SearchList.xlsx` (`PK\x03\x04`, ~547 KB) để đối soát `expected_count` |
| Tải lại / Làm mới form | `GET/POST http://vdm-intramart/imart/DOCServlet?action=5040&isSearch=null` | Reset trạng thái tìm kiếm |
| Tra cứu BOM (Menu / Tìm kiếm) | `GET ...DOCServlet?action=17` / `POST ...DOCServlet?action=5245&isSearch=1` | `edtPartNumber=""`, `cboSrSetType="1"` trả về toàn bộ **73,195 dòng BOM** trong 1 phản hồi (`let raw = [...]` + `#list_table`) |
| Danh sách Thiết bị (Menu / Tìm kiếm) | `GET ...DOCServlet?action=26` / `POST ...DOCServlet?action=5246&isSearch=1` | Lọc rỗng, `edtPageNumber=1..712` trả về **712 trang / 14,231 dòng** (`20` dòng/trang) |
| Popup cũ (không dùng trong `#tblList`) | `UploadServlet?action=5041` | Không xuất hiện trên các trang đã khảo sát; crawler ghi cảnh báo nếu gặp |

---

## 4. Cấu trúc 27 Trường `formVM` & Phát hiện Tính Đầy đủ Dữ liệu

### 4.1. Danh sách đầy đủ 27 trường `<form name="formVM" id="formVM">`

1. `cboLanguage`: `"en"` (Tiếng Việt), `"en1"` (English), `"ja"` (日本語)
2. `edtSrSetCode`
3. `edtSrProductStandardCode`
4. `edtSrQualityStandardCode`
5. `edtSrInspectionStandardCode`
6. `edtSrCoverDrawingCode`
7. `edtSrMotorDrawingCode`
8. `edtSrPartDrawing`
9. `edtSrPackageDrawingCode`
10. `edtSrPilotProcessStandard`
11. `edtSrOperationExceptionCode`
12. `cboSrSetType`: `""` (Tất cả), `"2"`, `"3"`, `"4"`
13. `edtSrLine`
14. `edtSrProcessExceptionCode`
15. `edtSrCPLineCode`
16. **`cboSrIsNoExcutePlan`**: `""` (`--` ALL), `"0"` (`Có` — **mặc định của UI**), `"1"` (`Không`)
17. `edtRTRCode`
18. `edtProductType`
19. `edtCustomer`
20. `edtPartNumber`
21. `edtComi`
22. `edtCopperWire`
23. `edtDiameter`
24. `edtNumberOfTurns`
25. `edtD_V`
26. `edtWiringDiagram`
27. `edtPageNumber`: `"1"` .. `spanTotalPage`

### 4.2. Phát hiện Quan trọng về Tính Đầy đủ (`cboSrIsNoExcutePlan`)

- Khi giữ nguyên giá trị mặc định trên giao diện trình duyệt (`cboSrIsNoExcutePlan="0"`, tức `Có` KHSX), kết quả chỉ trả về **93 trang**.
- Khi chuyển `cboSrIsNoExcutePlan=""` (`--`, tức **TẤT CẢ** gồm cả `Có` và `Không` KHSX), kết quả trả về toàn bộ **269 trang / 2,686 dòng** (`10` dòng/trang từ trang `1..268`, và `6` dòng ở trang `269`).
- **Quy tắc bắt buộc trong `build_search_payload()`:** Luôn đặt mặc định `cboSrIsNoExcutePlan=""` để không bỏ sót ~1,756 bản ghi không có kế hoạch sản xuất (`Không`).
- **Đối soát chéo với `action=5050`:** Trong `--mode scan-pages`, crawler tải `B234_SearchList.xlsx` từ `DOCServlet?action=5050`, đếm số dòng bằng `openpyxl` và lưu vào `crawl_runs.expected_count` và `reconciliation_report.csv`.

---

## 5. Cấu trúc HTML `#tblList` & 14 Nhóm Tài liệu Đính kèm

Điểm thuận lợi lớn của `DOCServlet?action=5040` là **toàn bộ dữ liệu tóm tắt và liên kết tài liệu chi tiết đã được nhúng sẵn (inline) ngay trong HTML kết quả tìm kiếm**, không cần gửi thêm request chi tiết cho từng dòng:

1. **Thông tin phân trang:**
   - `#spanTotalPage` chứa tổng số trang (`269`).
   - Bộ đếm dòng trên pager hiển thị dạng `(2686 dòng)`.
   - `edtPageNumber` giữ số trang hiện tại.
2. **Dòng tóm tắt (`<tr name="list_item">`):**
   - Bên trong chứa `<table>` gồm **10 `<td>`**:
     - `td[0]`: STT
     - `td[1]`: Mã hàng / Code (`.toggle-text font`) -> `item_code`
     - `td[2]`: Loại sản phẩm -> `product_type`
     - `td[3]`: Đóng gói Pallet -> `pkg_pallet`
     - `td[4]`: Đóng gói Carton -> `pkg_carton`
     - `td[5]`: Loại bộ -> `set_type`
     - `td[6]`: Bộ môn -> `department`
     - `td[7]`: Trạng thái KHSX (`Có` / `Không`) -> `status`
     - `td[8]`: Khách hàng -> `customer`
     - `td[9]`: Nút `Xem thêm` (mở rộng hàng chi tiết kế tiếp; kiểm tra phòng ngừa `UploadServlet?action=5041`)
3. **Dòng chi tiết đi kèm (`<tr name="item" class="item-row">` ngay sau `<tr name="list_item">`):**
   - **Thông số kỹ thuật (`.info-container` -> `.info-item`):** `Comi`, `Dây đồng`, `Đường kính`, `Số vòng dây`, `D_V`, `Sơ đồ kết dây`, `Mã số rotor` -> tổng hợp vào `spec_summary` và `extra_json`.
   - **14 bảng danh mục tài liệu (`.tblItem`):**
     1. `1. Lai lịch` -> `part1_bo234`
     2. `2. Quy cách sản phẩm` -> `part5_dieukien`
     3. `3. TCCĐ có mã vạch (PLOT)` -> `part5_dieukien`
     4. `4. CP Line` -> `part2_cpline`
     5. `5. Chỉ thị ngoại lệ/Bản CT TTĐBTT` -> `part4_ngoaile`
     6. `6. Tiêu chuẩn chất lượng` -> `part8_thuyetminhkt`
     7. `7. Phiếu kiểm tra` -> `part8_thuyetminhkt`
     8. `8. Bản vẽ ngoại quan` -> `part3_banve`
     9. `9. Bản vẽ MTR hoàn thành` -> `part3_banve`
     10. `10. Bản vẽ linh kiện` -> `part3_banve`
     11. `11. Bản vẽ đóng gói Pallet` -> `part3_banve`
     12. `12. Bản vẽ đóng gói thùng Carton` -> `part3_banve`
     13. `13. Bản chỉ thị thay đổi CP-Line` -> `part2_cpline`
     14. `14. CP Line của code linh kiện liên quan` -> `part2_cpline`
   - Trong mỗi `<tr>` của `.tblItem`: cột 1 là nhãn tài liệu (`doc_label`), cột 2 chứa `<a href="http://192.168.40.23/TLCTSX/..." title="...">`.

---

## 6. Máy chủ Tệp `192.168.40.23/TLCTSX/...`, Mã hóa URL & Khử trùng lặp

- **Tách biệt Session:** Tệp đính kèm được phục vụ từ máy chủ nội bộ riêng `http://192.168.40.23/TLCTSX/...` (không cần cookie Intramart). Crawler dùng `file_session` riêng biệt cho `192.168.40.23` để không rò rỉ `JSESSIONID` sang máy chủ khác.
- **Chuẩn hóa URL (`encode_attachment_url`):** Đường dẫn trong `href` có thể chứa khoảng trắng chưa mã hóa hoặc ký tự tiếng Việt/Nhật Unicode lẫn với chuỗi đã mã hóa `%20`, `%E3%81%82`. Hàm `encode_attachment_url()` tách theo pattern `%[0-9A-Fa-f]{2}` để giữ nguyên các token `%xx` hợp lệ và chỉ percent-encode phần chưa mã hóa (đảm bảo idempotent).
- **Khử trùng lặp URL (`url_cache` + NTFS Hardlink):**
  - Nhiều mã hàng dùng chung bản vẽ linh kiện, CP Line hoặc tiêu chuẩn chất lượng (cùng `source_url`).
  - Crawler duy trì `url_cache` (`source_url -> local_relpath`), chỉ tải HTTP GET **1 lần duy nhất** cho mỗi URL duy nhất (ghi stream qua `.part` + `os.replace`).
  - Các bản ghi dùng chung URL sẽ được ánh xạ vào `01_Bo_2_3_4_Diem\files\<safe_record_key>\` bằng `os.link` (NTFS hardlink — không tốn thêm dung lượng đĩa), tự động fallback sang `shutil.copy2` nếu khác phân vùng/không hỗ trợ hardlink.

---

## 7. An toàn Hệ thống, IIS 8.5, Tuần tự Chậm & Tuân thủ RBAC (`bao12953`)

1. **Tương thích IIS 8.5 (`HTTP/1.0`):** Kế thừa `enable_http10_compat()` (đặt `HTTPConnection._http_vsn = 10` và `_http_vsn_str = "HTTP/1.0"`) để tránh lỗi `InvalidChunkLength` đã từng ghi nhận trên `EDPServlet`.
2. **Crawl tuần tự (`max_workers = 1`):** Tuyệt đối không dùng thread/async song song; ép `delay >= 0.2s` (mặc định `0.2s`, tăng tốc 5x so với mức `1.0s` ban đầu theo yêu cầu người dùng) giữa các HTTP request trong mọi chế độ chạy thật.
3. **Checkpoint & Resume an toàn:** Lưu tiến độ tại `01_Bo_2_3_4_Diem\logs\crawl_state.json` (ghi nguyên tử `.part` + `os.replace`, không chứa cookie/bí mật) và bảng `crawl_runs` trong SQLite.
4. **Cô lập lỗi:**
   - Hết hạn phiên (`401`/`403`/redirect login/`is_session_expired_response`) -> lưu `status="paused_session_expired"` và dừng sạch với mã thoát `3` để người dùng cấp `JSESSIONID` mới và chạy `--mode resume`.
   - Lỗi mạng/HTTP từng tệp (`404`/`500`/`503`/`RequestException`) -> đánh dấu `download_status="failed"` kèm `http_status` & `error_message` trên dòng `attachments` đó và tiếp tục crawl các mục còn lại.
5. **Tuân thủ RBAC (`bao12953`):** Chỉ truy cập đúng servlet nghiệp vụ được phân quyền (`DOCServlet?action=5040`, `5050`, `17`/`5245`, `26`/`5246` và link `TLCTSX/...` hiển thị trên giao diện), không dò quét trái phép và không tự ý thay đổi tham số quyền hạn.

---

## 8. Tra cứu BOM (`action=17` / `5245`) & Danh sách Thiết bị (`action=26` / `5246`)

1. **BOM (`DOCServlet?action=17` / `POST ...?action=5245&isSearch=1`):**
   - Với `edtPartNumber=""` và `cboSrSetType="1"`, máy chủ trả về toàn bộ **73,195 dòng BOM** trong một phản hồi duy nhất, lưu thô tại `raw_pages/bom_all.html`.
   - Dữ liệu nằm trong biến JS `let raw = \`[...]\`;` (hoặc `let raw = [...];`) với các trường `Model`, `Passcode` (`mtr_code`), `PartNo`, `PasscodeDescription`, `CompCode`, `CompCodeDescription`, `CustomerCode`, `CustomerName`, `PmCode`, kèm bảng HTML `#list_table` dự phòng.
   - `parse_bom_page()` sử dụng bộ phân tích neo theo khóa (**key-anchored parser**) nên các ký tự dấu phẩy/chấm phẩy/xuống dòng bên trong tên khách hàng (ví dụ `CO.,LTD.`) được bảo toàn nguyên vẹn.
   - Dữ liệu được upsert theo batch vào bảng `bom_items` và xuất ra `part1_bom_list.csv` / `part1_bom_list.xlsx` (`write_only=True`).
2. **Danh sách Thiết bị (`DOCServlet?action=26` / `POST ...?action=5246&isSearch=1`):**
   - Với bộ lọc rỗng (`edtDeviceCode=""`, `edtDeviceName=""`, `edtProcessCode=""`, `edtProcessName=""`) và `edtPageNumber=1..712`, kết quả gồm **712 trang / 14,231 dòng** (`20` dòng/trang).
   - `parse_equipment_page()` đọc `#spanTotalPage`, pager `(N dòng)`, các thuộc tính `data-*` trên `<a class="btnEdit">` (`data-id`, `data-processcode`, `data-processname`, `data-devicename`, `data-devicecode`, `data-note`, fallback theo cột `<td>`) và trường `Quantity` từ `let raw` nếu có.
   - Tiến độ phân trang thiết bị được lưu vào `CrawlState` (`equip_current_page`, `equip_total_pages`) để hỗ trợ `--mode resume` và xuất ra `part1_equipment_list.csv` / `part1_equipment_list.xlsx`.

---

## 9. Chế độ Cập nhật Gia tăng (`incremental=True`) vs Tải lại Toàn bộ (`--force-redownload-all`)

- **Mặc định (`incremental=True`, dùng trong `--mode update` và `--mode crawl`):**
  - Toàn bộ metadata (`Bộ 2.3.4 điểm`, `bom_items`, `equipment_items`) và báo cáo xuất khẩu được làm mới trong SQLite.
  - Đối với các tệp đính kèm đã có `download_status='ok'` và tồn tại trên đĩa, crawler gửi tuần tự tối đa **1 request `HEAD` cho mỗi URL duy nhất** (`head_cache`) để đối chiếu `Content-Length`, `ETag` và `Last-Modified` với `(file_size, remote_etag, remote_last_modified)` đã lưu:
    - Nếu không thay đổi (hoặc máy chủ trả về `405`/`501` không có tín hiệu thay đổi): **bỏ qua không tải lại (`skipped_unchanged`)**.
    - Nếu `Content-Length`, `ETag` hoặc `Last-Modified` thay đổi (hoặc tệp bị mất trên đĩa): tải lại nguyên tử qua `.part` + `os.replace`, cập nhật `sha256` / `file_size` / `remote_etag` / `remote_last_modified`, và đồng bộ hardlink `os.link` (hoặc `shutil.copy2`) sang mọi bản ghi dùng chung URL đó.
- **Tải lại toàn bộ (`--force-redownload-all` / `incremental=False`):**
  - Bỏ qua `url_cache` và trạng thái `ok` cũ; quét lại toàn bộ và tải mới 100% tệp đính kèm từ đầu.
