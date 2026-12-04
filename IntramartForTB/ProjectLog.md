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
