# ProjectLog — IntramartForTB

## 2026-12-04 — Tự động xuất dữ liệu WF 7.2 toàn bộ phòng ban (`EDPServlet?action=5004`)

### Đã hoàn thành
- Xây dựng script `export_all_depts.py` hỗ trợ 3 chế độ:
  - `--mode inspect`: Gọi `POST http://vdm-intramart/imart/EDPServlet?action=5003&isSearch=1` để trích xuất danh sách `<select>` (`cboMainDept`, `cboStatus`, `cboDeptCode`, `cboExeDeptCode`) và mảng JS `arrayChild` ánh xạ toàn bộ `(cboMainDept, cboFormCode)`.
  - `--mode export`: Tự động gọi `POST http://vdm-intramart/imart/EDPServlet?action=5004` cho toàn bộ 41 cặp `(cboMainDept, cboFormCode)` với `cboStatus=-1` (Tất cả), lưu đủ 41 file `.xls` gốc vào `output_export/raw_xls/`.
  - `--mode merge`: Đọc lại toàn bộ `output_export/raw_xls/`, xử lý header 2 dòng (`Ngày dự tính` / `Ngày đáp ứng` + `Từ ngày` / `Đến ngày`), gộp ra CSV UTF-8-SIG và Excel `.xlsx`.
- Xử lý lỗi `InvalidChunkLength` từ IIS 8.5 bằng cách chuyển giao thức `http.client` sang `HTTP/1.0`.
- Không lưu cứng `JSESSIONID` trong mã nguồn (nhận qua biến môi trường `INTRAMART_JSESSIONID` / `INTRAMART_COOKIE` hoặc CLI flag).

### Kết quả kiểm chứng thực tế
- **41/41 cặp `(cboMainDept, cboFormCode)`** trả về `HTTP 200` (định dạng `ole_xls` chuẩn, 18 cột đồng nhất).
- **Tổng số dòng dữ liệu thực:** **72,554 dòng** (0 dòng sub-header bị lọt), trải rộng trên **10 Bộ môn chủ quản có loại đơn** và **30 Bộ môn phát hành (`Bộ môn PH`)**.
- **2 cặp có 0 dòng dữ liệu:** `11300 / ACCVOU` (Chứng từ thanh toán) và `21200 / DCSRE` (Đơn yêu cầu khai báo hải quan).
- **File kết quả:**
  - `output_export/all_departments_merged.xlsx` (7.64 MB, 72,554 dòng dữ liệu + 1 dòng tiêu đề).
  - `output_export/all_departments_merged.csv` (17.88 MB, UTF-8-SIG, 72,554 dòng dữ liệu).
  - `output_export/export_summary.csv` (thống kê chi tiết từng cặp phòng ban – loại đơn).
  - `output_export/raw_xls/` (41 file `.xls` gốc từ server).

### Lưu ý vận hành
- Khi cần chạy lại lần sau, lấy `JSESSIONID` mới từ trình duyệt và chạy:
  ```powershell
  $env:INTRAMART_JSESSIONID="<JSESSIONID_MOI>"
  $env:INTRAMART_USER_ID="bao12953"
  python export_all_depts.py --mode export --status -1 --delay 0.3 --output-dir output_export
  ```

---

## 2026-12-08 — Hệ thống Vault & Tra Cứu Offline Tài Liệu Chỉ Thị Sản Xuất (Phần 1..10 + BOM + Thiết bị)

### Đã hoàn thành (Modules & Tests)
- **Core & Config:** `intramart_common.py` (HTTP/1.0 compat cho IIS 8.5, quản lý `config_local.json` an toàn không lưu secret/cookie, chuẩn hóa đường dẫn Windows/Unicode, `fold_vietnamese_text`, `normalize_link_key`, registry 10 phân hệ `part1_bo234`..`part10_ppap` với bộ lọc loại trừ nghiêm ngặt `Tra cứu biên bản giáo dục`).
- **Exporters & Canonical Vault:** `part1_bo234_exporter.py`, `parts_all_exporter.py` (SQLite `catalog_index.sqlite` chế độ `journal_mode = DELETE`, hỗ trợ `bom_items`, `equipment_items`, `canonical_files`, `attachments.canonical_uid`, `ever_downloaded`, `is_active`, `khsx_status`, `doc_status`, `migrate_to_canonical_vault`, `mark_missing_records_inactive`, `get_downloaded_files_ledger`, xuất CSV/XLSX `write_only=True`, reconciliation và `exports_all/downloaded_files_ledger.csv`).
- **Sequential Crawlers & Khảo sát:** `part1_bo234_crawler.py`, `parts_all_crawler.py`, `docs/part1_bo234_survey.md`, `docs/parts2_to_10_survey.md` (thu thập tuần tự, checkpoint/resume an toàn khi hết phiên, mở rộng thư mục IIS `max_dir_depth=2`, cập nhật thông minh `--update-file-mode new_only|selective|force_all`).
- **Ứng dụng Tra cứu Offline:** `offline_lookup_app.py`, `run_offline_lookup.bat` (giao diện web-style với panel `TRA CỨU CHI TIẾT` thu gọn mặc định, `tk.PanedWindow`, lưới 14 nhóm tài liệu có thanh cuộn, tích hợp BOM & Thiết bị trong Phần 1, liên kết chéo 2 chiều + lịch sử Back/Forward, truy vấn SQL chỉ mục `< 0.8s`, hỗ trợ `alt_files_dir` khi file bị di chuyển và chọn lọc tải lại có tương tác).
- **Bộ kiểm thử Offline (`unittest`):** `tests/test_part1_pipeline.py`, `tests/test_parts2_to_10.py`, `tests/test_offline_ui_redesign.py`.

### Kết quả kiểm chứng thực tế trên `D:\Intramart_TaiLieuChiThiSX`
- **Tổng dữ liệu đã thu thập (10/10 phân hệ, loại trừ `Tra cứu biên bản giáo dục`):**
  - `29,957` hồ sơ (`catalog_records`), `69,980` dòng BOM (`bom_items`), `14,232` thiết bị (`equipment_items`), `137,841` liên kết chéo (`cross_links`).
  - **Phần 7 (`part7_chidaothaotac`):** thu hồi `2,582 / 2,709` bản ghi (`active = 1,353/1,354` + `cancelled = 1,229/1,355`) bằng tìm kiếm thích ứng theo tiền tố `edtDirectiveCode` vượt qua các trang JSP lỗi 0-byte từ server.
  - **Phần 4 / 5 / 6:** tự động gộp trùng `1 / 11 / 89` bản ghi trùng lặp hoàn toàn trên Intramart (chỉ khác số `STT`).
- **Canonical Single-Copy Vault (`shared_files/`):**
  - Chống trùng lặp 2 tầng theo URL + `(SHA-256, size_bytes)` và xử lý phân biệt chữ hoa/thường NTFS: gom `82,290` tham chiếu `'ok'` về `35,432` tệp vật lý duy nhất (`35.44 GB` dung lượng thực tế so với `100.84 GB` logic, tiết kiệm `65.41 GB`).
  - Toàn vẹn đĩa: `0` tệp thiếu trên đĩa, `0` tệp `.part` tồn đọng, `0` thư mục `*/files/` dư thừa.
- **Sổ cái & Vòng đời tài liệu:**
  - `exports_all/downloaded_files_ledger.csv` ghi nhận `35,432` dòng với `ever_downloaded`, `on_disk_now`, `linked_records_count`; hỗ trợ `doc_status` (`Đang sử dụng`, `Đã hủy`, `Không còn sử dụng`) và chế độ cập nhật `new_only` / `selective` / `force_all`.

---

## 2026-12-08 — Điều tra & Khắc phục Toàn diện Lỗi `null` Phần 3, Bản Vẽ Ngoại Quan Phần 1 & Chuẩn Hóa Phần 1..10 + BOM + Thiết Bị (Phase A — 100% Offline)

### 1. Kết quả điều tra nguyên nhân gốc rễ (Root Causes)
- **`03. Bản vẽ linh kiện` (`part3_banve`) mở `null` nhiều (`RC-1A..1D`):**
  - Kho vật lý `shared_files/BanVeLinhKien/` thực tế đã tải đủ **`3,274 / 3,277` (`99.91%`)** bản vẽ `Đang sử dụng` (`0` tệp thiếu trên đĩa).
  - **RC-1A (JSP server bug):** Trang `action=5304` (`Đã hủy`) trên Intramart ghép biến Java `null` thành `<a href="null<Code> REV .pdf">-</a>` trên `6,698 / 6,699` dòng `Đã hủy` (`HTTP 404`).
  - **RC-1B (Parser lấy link placeholder `-`):** Trang `action=5303` (`Đang sử dụng`) có cột 2 `<a href="...CHO CONG NHAN/<Code> REV .pdf">-</a>` (`3,266+` link chờ công nhận rỗng `404`) bị lưu cùng bản vẽ chính thức `<Code>.pdf`.
  - **RC-1C (Thứ tự hiển thị & nhảy liên kết chéo / BOM):** `search_records` sắp theo `updated_at DESC` làm `6,699` dòng `Đã hủy` đè lên đầu danh sách (vượt `LIMIT 5000`); đồng thời `_find_part3_drawings_conn` chưa ưu tiên `(file_exists DESC, is_active DESC)` nên `70.89%` mã có nhiều revision và `626 / 1,226` mã linh kiện BOM trỏ nhầm vào bản `Đã hủy` (`null`).
  - **RC-1D (Bẫy thứ tự ASCII `0x20 < 0x2E`):** `ORDER BY original_filename ASC` xếp dấu cách `' '` trong `"<Code> REV .pdf"` (`404`) đứng trước dấu chấm `'.'` trong `"<Code>.pdf"` (`200 OK`) trên `3,266` dòng `Đang sử dụng`, khiến `attachments[0]` mở nhầm dòng `404`.
- **`01. Bộ 2.3.4 điểm` (`part1_bo234`) thiếu `Bản vẽ ngoại quan` ở một số motor (`RC-2A..2C`):**
  - `824 / 824` tệp `Bản vẽ ngoại quan` tải thành công đều hiện diện 100% trên đĩa (`0` lỗi sót parser).
  - **RC-2A:** `2 điểm` (`313` mã) và `3 điểm` (`1,024` mã) là cụm chi tiết bán thành phẩm nên trên Intramart không có mục 8 (bản vẽ của chúng nằm ở mục 10 `Bản vẽ linh kiện`).
  - **RC-2B:** `4 điểm` + **`Có KHSX` (`341` mã) đạt `341 / 341` (`100%`)**; toàn bộ `514` mã trống mục 8 đều thuộc nhóm **`4 điểm` + `Không KHSX`** (trên HTML gốc Intramart `<table class="tblItem"></table>` hoàn toàn rỗng).
  - **RC-2C:** `11` mã `4 điểm` + `Không KHSX` có link trên Intramart nhưng máy chủ `192.168.40.23` trả `HTTP 404`; trong đó **`10 / 11` mã dùng chung đúng mã bản vẽ `K-...` đã tải sẵn ở motor anh em** (ví dụ `K-0005167`, `K-0006044`, `K-0011229`).
- **Kiểm toán toàn bộ các dữ liệu còn lại (`Phần 2..10`, `BOM`, `Thiết bị`, `shared_files/`):**
  - **`shared_files/`:** `35,432` bản ghi `canonical_files` = `35,432` tệp vật lý trên đĩa (`35.44 GB`, `0` thiếu/hỏng).
  - **`BOM`:** File `01_Bo_2_3_4_Diem/raw_pages/bom_all.html` trên đĩa có đủ **`73,195` dòng**, nhưng khóa `bom_uid` cũ quá hẹp làm ghi đè `3,215` dòng cùng cặp `(motor, linh kiện)` khác dòng mô tả/khách hàng (còn `69,980` dòng trong DB).
  - **`Thiết bị`:** `14,232` dòng gồm `14,231` dòng thật + `1` dòng tiêu đề `<td>` lặp lại và đuôi `, resultNum=14231`.
  - **`Phần 2`, `Phần 4`, `Phần 8`:** Dữ liệu & tệp hoạt động nguyên vẹn (`Phần 4` chỉ có vài link rác `/imart/1`, `BC OK`, `/.pdf` + `1` tệp có dấu `?` trong tên `...T44?48&T52&53.pdf`).
  - **`Phần 5`:** `207` dòng `status='Không sử dụng'` bị đánh `is_active=1` + ~`2,200+` thẻ `<a>   </a>` rỗng sinh link `404` tới thư mục gốc.
  - **`Phần 6`:** Cột `Tình trạng` (`Đang sử dụng` / `Đã hủy`) trên HTML bị bọc trong comment `<!-- ... -->` khiến `status=""`.
  - **`Phần 7`:** Lọt `2` dòng thông báo rỗng `"Không tìm thấy"` vào DB và `status='-'`.
  - **`Phần 9`:** Tái sử dụng nhầm parser Phần 1 gây lệch cột + lưu trùng `2x` link mirror (`vdm-wts07` và `TLCTSX`).
  - **`Phần 10`:** DB lưu bản parse cũ `col_2..col_10` khiến `item_code=""` và `title="Xem thư mục"`.

### 2. Các hạng mục đã triển khai
- **[NEW] `vault_repair_and_audit.py`:** Công cụ kiểm toán & chuẩn hóa DB `100% Offline` (lazy-import HTML parser để không kéo module mạng vào lúc khởi động UI; tự động backup `catalog_index.sqlite.pre_repair.bak`; bảo toàn tuyệt đối `35,432` tệp `shared_files/` và `100%` `record_uid`; dọn sạch toàn bộ attachment ảo `null*` / `REV .pdf` rỗng / `<a>   </a>` / mirror trùng Phần 9; khôi phục chuẩn cột Phần 5, 6, 7, 9, 10 & `cross_links`; nạp đủ `73,195` dòng BOM từ `bom_all.html` + làm sạch `14,231` dòng Thiết bị; tái xuất CSV/XLSX và tự chạy `self_verify_vault_and_compile()` xuất `exports_all/repair_audit_report.md`).
- **[MODIFY] `part1_bo234_crawler.py` & `parts_all_crawler.py`:** Chặn triệt để link `null*`, placeholder `-` `REV .pdf`, `/.pdf`, `/imart/1`, thẻ `<a>` rỗng từ nguồn crawl; mã hóa dấu `?` thành `%3F` cho đường dẫn tệp tĩnh trên `192.168.40.23` / `TLCTSX`; sửa parser 10 cột chuẩn `#tblList` cho Phần 9, đọc comment HTML `Tình trạng` Phần 6, chặn dòng `"Không tìm thấy"` Phần 7, ánh xạ chuẩn cột Phần 10, làm sạch `, resultNum=...` Thiết bị và thêm `ws.reset_dimensions()` cho `count_excel_export_rows`.
- **[MODIFY] `part1_bo234_exporter.py` & `parts_all_exporter.py`:** Bổ sung `"khong su dung"` vào `_INACTIVE_STATUS_MARKERS`, lọc token nhiễu `cross_links` + tách mã motor từ `Code bản vẽ chung`, mở rộng `bom_uid` chống ghi đè `73,195` dòng BOM, sửa công thức `missing_on_disk` trong `ERROR_ITEM`, loại `/imart/null` khỏi `source_url` xuất Excel và giới hạn an toàn độ dài cell `_cap_excel_cell`.
- **[MODIFY] `offline_lookup_app.py`:**
  - Ưu tiên `is_active DESC` + mặc định lọc `"Đang sử dụng"` khi vào `03. Bản vẽ linh kiện` (tự mở `"Tình trạng: Tất cả"` khi nhảy đích danh `target_record_uid`), kèm phân trang `◀ Trang trước` / `Trang sau ▶` cho kết quả `> 5,000` dòng.
  - Sửa `ORDER BY` tệp đính kèm ưu tiên tệp `'ok'` có thực trên đĩa và bản vẽ chính `<Code>.pdf` trước `REV` / `CHO CONG NHAN`.
  - Sửa bộ giải mã BOM $\rightarrow$ Phần 3 hỗ trợ mã viết liền không gạch nối (`98BZU` $\rightarrow$ `98-BZU`, `10JFAAAA11` $\rightarrow$ `10-JFAAA-A`), ưu tiên `(file_exists DESC, is_active DESC)` và fallback sang Nhóm 10 (`Bản vẽ linh kiện`) của Phần 1.
  - Bổ sung gợi ý thông minh không sửa dữ liệu gốc cho motor thiếu `8. Bản vẽ ngoại quan`: `[🔗 Cùng mã K-... từ <motor anh em>]`, `[🔗 Bản vẽ chung từ Phần 3]`, `[🔗 Tham khảo mã cùng seri <motor>]`, và ghi chú rõ cho `Bộ 2/3 điểm — xem nhóm 10`; bổ sung fallback tiền tố họ motor cho Thiết bị (`RS385PH` $\rightarrow$ `RS385`).
  - Tích hợp banner phát hiện tự động + nút **`🛠 Sửa ngay (100% Offline)`** / **`🛠 Chuẩn hóa DB`** chạy trực tiếp trong tiến trình Python GUI (**0 lệnh PowerShell/CMD**, tương thích tuyệt đối với Trend Micro doanh nghiệp).
- **[MODIFY] Bộ kiểm thử `unittest`:** Mở rộng `tests/test_part1_pipeline.py`, `tests/test_parts2_to_10.py`, `tests/test_offline_ui_redesign.py` bao phủ toàn bộ các lỗi và cơ chế khôi phục trên.

### 3. Kết quả thực thi & kiểm chứng thực tế trên `D:\Intramart_TaiLieuChiThiSX` (qua `.bat`)
- **Sao lưu & Toàn vẹn kho tệp:** Đã tạo bản sao lưu `D:\Intramart_TaiLieuChiThiSX\catalog_index.sqlite.pre_repair.bak`; bảo toàn tuyệt đối **`35,432` tệp gốc trong `shared_files/` (`0` tệp thiếu/hỏng)**.
- **Số liệu chuẩn hóa thực tế (`needs_repair: false`):**
  - **Phần 3 (`part3_banve`):** Xóa `6,698` link `null*` (`6,698 -> 0`) và `3,240` link placeholder `REV .pdf` rỗng (`9,839 -> 0`); truy vấn top `20/20` dòng `Đang sử dụng` mở PDF thật trong `0.21s`.
  - **Phần 1 (`part1_bo234`):** Khôi phục gợi ý mở PDF offline cho **`11 / 11` (`100%`)** mã motor `4 điểm` từng bị `HTTP 404` `Bản vẽ ngoại quan` trên server (ví dụ `FC140RE70767K` $\rightarrow$ `[🔗 Cùng mã K-025070 từ FC140RE70767N]`).
  - **BOM & Thiết bị:** Nạp đủ **`73,195` dòng BOM** (`69,980 -> 73,195`, kiểm chứng mã viết liền `98BZU` $\rightarrow$ `98-BZU`, `10JFAAAA11` $\rightarrow$ `10-JFAAA-A`) và làm sạch **`14,231` dòng Thiết bị** (`13,520 -> 0` dòng nhiễu `resultNum=`).
  - **Phần 5, 6, 7, 9, 10 & `cross_links`:** Chuẩn hóa vòng đời `2,243` dòng Phần 5 (`207 -> 0` dòng `Không sử dụng` bị gắn active + xóa `152` link ẩn), khôi phục đủ **`6,803` dòng `Tình trạng` Phần 6** từ HTML comment, xóa `2` dòng giả Phần 7 (`29,957 -> 29,955` hồ sơ), chuẩn hóa đủ `587` dòng Phần 9 (`-8,803` link mirror trùng) & `563` dòng Phần 10, nâng `cross_links` sạch lên **`166,141`** (`-15,246` token nhiễu, `+56,495` liên kết motor từ `Code bản vẽ chung`).
- **Biên dịch & Kiểm thử tự động:** `python -m py_compile` đạt `100%` trên cả 7 module; `run_offline_lookup.bat` tích hợp `--auto-if-needed` (`< 50ms`); bộ kiểm thử `unittest` đạt **`65 / 65` bài test PASS (`OK` trong `85.35s`)**.

---

## 2026-12-10 — Cập nhật & Đồng bộ Rule Toàn Cục + Công cụ Đóng gói Backup Tệp Điều Khiển

### Đã hoàn thành
- **Cập nhật & đồng bộ Rules (`GravityCode/SKILL_RULE/rules/` -> toàn hệ thống):**
  - Sửa `workflow_rules.md`: Bổ sung quy tắc **Zero-PowerShell / EDR-Safe Execution** trên máy trạm doanh nghiệp (hạn chế gọi trực tiếp `powershell.exe`) và quy tắc **Backup theo yêu cầu**.
  - Tạo mới `project_backup_rules.md`: Chuẩn hóa danh sách tệp điều khiển được backup (`*.py`, `*.bat`, `*.md`, `docs/`, `tests/`, config không chứa secret) và danh sách loại trừ tuyệt đối (dữ liệu nguồn gốc trên `D:\Intramart_TaiLieuChiThiSX`, `output_export/`, `__pycache__/`, `backup/`, `*.sqlite*`, `*.bak`, cookie/secret).
  - Chạy `sync_skills_rules.py --push-all`: Đồng bộ đồng nhất **30 Skills | 12 Rules** giữa `GravityCode/SKILL_RULE`, `Project 2/SettingAILocal`, `~/.gemini/config` (Global) và tất cả thư mục `.agents/`.
- **Công cụ Backup tái sử dụng trong `IntramartForTB/`:**
  - **[NEW] `backup_control_files.py` & `run_backup.bat`**: Tự động gom các tệp điều khiển, ghi kèm `backup_manifest.json` (SHA-256 từng tệp), đóng gói `.zip` vào `IntramartForTB/backup/` và tự kiểm tra `ZipFile.testzip()` + khớp SHA-256 từng tệp.
  - **[NEW] `tests/test_backup_control_files.py`**: Kiểm thử tự động xác nhận đóng gói đúng tệp điều khiển và loại trừ hoàn toàn `output_export/`, `__pycache__/`, `backup/`, `.env`, `cookies.json`, `*.sqlite*`, `*.bak`.

### Kết quả kiểm chứng thực tế
- `python -m py_compile backup_control_files.py`: `PASS`.
- `python -m unittest tests.test_backup_control_files`: **`1 / 1` test PASS (`0.214s`)**.
- Đóng gói thực tế qua `run_backup.bat`: **`backup/IntramartForTB_backup_20261210_110218.zip`** gồm **19 tệp điều khiển** (`1,508,270 bytes` $\rightarrow$ `307,653 bytes` nén, `verified: true`, `0` dữ liệu nguồn từ ổ `D:\` hay `output_export/`).




