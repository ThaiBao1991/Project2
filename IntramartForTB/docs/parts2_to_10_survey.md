# Khảo sát Kỹ thuật & Thiết kế Pipeline Phần 2–10 (`parts_all_crawler.py`)

> **Phạm vi:** Mở rộng toàn diện cho 9 phân hệ còn lại dưới mục `Tài liệu chỉ thị sản xuất` (`part2_cpline` .. `part10_ppap`), dùng chung cơ sở dữ liệu `catalog_index.sqlite`, bộ khử trùng lặp tệp toàn cục (`os.link` NTFS hardlink) và giao diện tra cứu offline. **`Tra cứu biên bản giáo dục` vẫn bị loại trừ tuyệt đối.** Không lưu cứng cookie, `JSESSIONID` hay mật khẩu.

---

## 1. Tổng hợp Thông số Đã Kiểm Chứng cho Phần 2–10 (`http://vdm-intramart/imart/`)

| Phần | Mã phân hệ (`code`) | Thư mục lưu trữ | Endpoint Tìm kiếm & Phạm vi (`scope`) | Endpoint Excel | Bộ lọc bắt buộc (lấy đủ dữ liệu) | Số trang / Dòng quan sát | Cấu trúc Bảng HTML & Popup chi tiết |
| :---: | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **2** | `part2_cpline` | `02_Ban_Chi_Thi_Thay_Doi_CP_Line` | `DOCServlet?action=5312&isSearch=1` | `action=5314` | `cboDocStatus=""`, `cboStandardizationStatus=""` | **3 trang / 27 dòng** | `table.gridtable1` (14 cột) |
| **3** | `part3_banve` | `03_Ban_Ve_Linh_Kien` | Scope `active`: `action=5302&isSearch=1` (`isSearch="1"`)<br>Scope `cancelled`: `action=5304&isSearch=2` | `action=5305` | `cboDrawingTypeId=""` | **328 / 3,277** + **670 / 6,699** = **998 trang / 9,976 dòng** | `#list_table` (12 cột) |
| **4** | `part4_ngoaile` | `04_Chi_Thi_Ngoai_Le_Thao_Tac_Dac_Biet` | `DOCServlet?action=5200&isSearch=1` | `action=5206` | `cboPlaceOfDirective=""`, `cboDocType=""`, `cboDirectiveType=""`, `cboDocStatus=""`, `cboStandardizationStatus=""`, `cboPeriodWarning=""` | **137 trang / 2,724 dòng** | `#list_table` (18 cột) |
| **5** | `part5_dieukien` | `05_Bieu_Dieu_Kien_San_Xuat` | `DOCServlet?action=5220&isSearch=1` | `action=5223` | `cboStatus=""` | **113 trang / 2,254 dòng** | `#list_table` (11 cột) |
| **6** | `part6_fvdm_fmab` | `06_FVDM_FMAB_Hinh_Mau` | `DOCServlet?action=5240&isSearch=1` | `action=5243` | `cboDocType=""`, `cboStatus=""` | **345 trang / 6,892 dòng** | `#list_table`, **header gộp 2 dòng** (`rowspan`/`colspan`), 11 cột dữ liệu |
| **7** | `part7_chidaothaotac` | `07_Quan_Ly_Ban_Chi_Dao_Thao_Tac` | Scope `active`: `action=5320&isSearch=1` (`cboDocStatus="1"`)<br>Scope `cancelled`: `action=5320&isSearch=1` (`cboDocStatus="2"`) | `action=5325` | `cboDocStatus` (`"1"` hoặc `"2"`, không có ALL), `cboStandardizeStatus="0"` | **136 / 1,354** + **136 / 1,355** = **272 trang / 2,709 dòng** | `#list_table` (20 cột) |
| **8** | `part8_thuyetminhkt` | `08_Ban_Thuyet_Minh_Kiem_Tra` | `DOCServlet?action=5330&isSearch=1` | `action=5333` | `cboDocType=""`, `cboDocStatus=""`, `cboStandardizeStatus="0"` | **177 trang / 1,767 dòng** | `#list_table`, **header gộp 2 dòng** (`rowspan`/`colspan`), 19 cột dữ liệu |
| **9** | `part9_cpfmea` | `09_CP_FMEA` | `DOCServlet?action=5501&isSearch=1` | `action=5504` | `cboDocType="-1"`, `cboStatus=""` | **59 trang / 587 dòng** | `#tblList` cặp `<tr name="list_item">` + `<tr name="item" class="item-row">` + `viewDetail(docId)` -> `DOCServlet?action=140&docId=<id>&mode=view` |
| **10** | `part10_ppap` | `10_PPAP` | `DOCServlet?action=5401&isSearch=1` | `action=5404` | `cboRequestVersion=""`, `cboRecognitionFileStatus=""`, `cboStatus=""`, `cboLanguageList=""` | **57 trang / 563 dòng** | `#list_table` (11 cột) + `viewDetail(docId)` -> `DOCServlet?action=150&docId=<id>&mode=view` |

- **Tổng cộng Phần 2–10:** ~2,106 trang / **27,497 bản ghi** (khi cộng với Phần 1 `2,686` bản ghi -> ~**30,183 bản ghi** toàn hệ thống `Tài liệu chỉ thị sản xuất`).
- **Xử lý Excel `expected_count`:** Tương tự Phần 1, nếu file Excel từ endpoint `action=5314` / `5305` / ... chỉ có dòng tiêu đề (`0` dòng dữ liệu), crawler bỏ qua giá trị `0` để giữ nguyên `expected_count` từ bộ đếm `(N dòng)` trên trang kết quả HTML.

---

## 2. Cơ chế Máy chủ Tệp `192.168.40.23` (`HTTP`/`HTTPS` & IIS Directory Listing)

1. **Hỗ trợ cả `http://` và `https://192.168.40.23/...` (chứng chỉ nội bộ self-signed):**
   - Trong các phân hệ 2..10 xuất hiện đường dẫn `https://192.168.40.23/...` dùng chứng chỉ tự ký nội bộ.
   - `parts_all_crawler.py` chỉ truyền `verify=False` và chặn cục bộ `InsecureRequestWarning` cho host `192.168.40.23` thông qua `file_session` tách biệt (không gửi cookie Intramart sang `192.168.40.23`, không tắt xác thực TLS toàn cục).
2. **Mở rộng Thư mục IIS Directory Listing (`MAX_DIR_DEPTH = 2`):**
   - Một số liên kết dạng thư mục (như `[JP]`, `[EN]`, `YCXN-...`, thư mục `PPAP`) trả về `text/html` liệt kê danh sách tệp của IIS (`[To Parent Directory]`, `<pre>...`).
   - `is_iis_directory_listing(content_type, body_text)` nhận diện trang thư mục IIS (loại trừ trang đăng nhập Intramart).
   - `parse_iis_directory_links(base_url, html_text)` trích xuất liên kết tệp/thư mục con và **loại bỏ tuyệt đối**:
     - Liên kết thư mục cha (`[To Parent Directory]`, `../`, hoặc đường dẫn cấp trên của `base_url`).
     - Liên kết sắp xếp cột của IIS (`?C=N;O=D`, `?C=M;O=A`, `?C=S;O=A`, `?C=D;O=A` hoặc bắt đầu bằng `?`).
   - Crawler mở rộng đệ quy tuần tự tối đa `MAX_DIR_DEPTH = 2`, tải từng tệp lá vào `<storage_dir>\<folder_name>\files\<safe_record_key>\` và xóa bản ghi placeholder thư mục khỏi bảng `attachments` sau khi mở rộng xong để tránh cảnh báo `missing_on_disk` giả.

---

## 3. Khử trùng lặp Toàn cục (`url_cache` Liên Phân hệ), Tốc độ X5 & Cập nhật Gia tăng

- **Global Cross-Part `url_cache`:**
  - Trước khi tải tệp cho bất kỳ phân hệ nào từ Phần 2..10, `_seed_global_url_cache()` nạp toàn bộ `(source_url, local_relpath, remote_etag, remote_last_modified)` có `download_status='ok'` và tồn tại trên đĩa từ **tất cả các phân hệ (bao gồm Phần 1)**.
  - Mọi `source_url` đã có ở Phần 1 hoặc phân hệ trước đó được liên kết cứng ngay bằng NTFS `os.link` (fallback `shutil.copy2`) vào thư mục của phân hệ đích — **0 HTTP GET dư thừa, 0 tốn thêm dung lượng đĩa**.
- **Chế độ tuần tự X5 (`delay = 0.2s`, `max_workers = 1`):**
  - Toàn bộ request tới `vdm-intramart` và `192.168.40.23` chạy hoàn toàn tuần tự qua `_throttle()` với độ trễ tối thiểu `0.2s` (được phép cấu hình cao hơn qua `--delay`).
- **Incremental Update (`incremental=True` mặc định vs `--force-redownload-all`):**
  - Khi `incremental=True`: làm mới metadata & xuất khẩu (`<subsystem_code>_summary.*`, `<subsystem_code>_reconciliation.csv`, `exports_all/all_parts_*`); với tệp đã `ok` trên đĩa, gửi tuần tự 1 `HEAD` cho mỗi URL duy nhất, bỏ qua nếu `ETag`/`Last-Modified`/`Content-Length` không đổi hoặc máy chủ trả `405`/`501`, và chỉ tải lại nếu có thay đổi hoặc mất tệp.
  - Khi `--force-redownload-all` (`incremental=False`): bỏ qua `url_cache` và trạng thái `ok` cũ để quét và tải lại toàn bộ tệp từ đầu.
- **Checkpoint riêng từng phân hệ & Cô lập lỗi:**
  - Lưu trạng thái riêng tại `<storage_dir>\<folder_name>\logs\crawl_state_<subsystem_code>.json` (ghi nguyên tử `.part` + `os.replace`, không chứa cookie/bí mật).
  - Nếu hết hạn phiên (`401`/`403`/redirect login/`is_session_expired_response`) ở bất kỳ trang/popup/tệp nào: lưu `status="paused_session_expired"` và dừng sạch với mã thoát `3` để tiếp tục bằng `--mode resume`.

---

## 4. Chiến lược Liên kết chéo (`cross_links`) giữa Các Phần 1..10

- Hàm `extract_cross_link_tokens()` trong `intramart_common.py` chuẩn hóa mọi mã (`item_code`, `manage_no`, `doc_no`, token trong `title`/`spec_summary`/`extra`) qua `normalize_link_key()` (NFKC, viết hoa, chuẩn hóa gạch nối Unicode, gộp khoảng trắng/gạch dưới) và gán `target_hint` (`part2_cpline`..`part10_ppap`).
- Khi `upsert_records()` nạp dữ liệu cho các Phần 2..10 vào `catalog_index.sqlite`, bảng `cross_links` tự động nối kết 2 chiều với Phần 1 (`Bộ 2.3.4 điểm`) và giữa các Phần 2..10 với nhau thông qua chỉ mục `idx_cross_links_norm`, phục vụ tra cứu tức thì trong `offline_lookup_app.py` và xuất báo cáo hợp nhất `exports_all/all_parts_summary.xlsx`.
