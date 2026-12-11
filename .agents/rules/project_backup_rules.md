# Project Control-Files Backup Rules

Áp dụng cho `IntramartForTB` và các dự án xử lý/tra cứu dữ liệu ngoại tuyến có kho dữ liệu nguồn gốc nặng tách riêng trên ổ `D:\`.

---

## 1. Phạm Vi Đóng Gói Backup ("Các file điều khiển dữ liệu")

Khi người dùng nhắc **backup** (hoặc định kỳ trước khi nâng cấp tính năng lớn), công cụ backup (`backup_control_files.py` / `run_backup.bat`) đóng gói thành một tệp `.zip` có dấu thời gian trong `<Project>/backup/`:

- **Tên tệp chuẩn:** `<Project>_backup_<YYYYMMDD_HHMMSS>.zip` (ví dụ: `IntramartForTB/backup/IntramartForTB_backup_20261210_110500.zip`).
- **Bao gồm 100% tệp điều khiển & tài liệu vận hành:**
  - Mã nguồn thực thi (`*.py`)
  - Tệp khởi chạy & tiện ích (`.bat`, `.cmd`)
  - Tài liệu & nhật ký (`*.md`, `docs/**`)
  - Bộ kiểm thử tự động (`tests/**`)
  - Cấu hình không chứa thông tin nhạy cảm (`config_local.json` nếu có)
- **Tệp kiểm chứng nội bộ:** Tự động nhúng `backup_manifest.json` ghi thời điểm backup, danh sách thư mục loại trừ, tổng dung lượng và mã băm **SHA-256** từng tệp.

---

## 2. Danh Sách Loại Trừ Bắt Buộc (Strict Exclusions)

**TUYỆT ĐỐI KHÔNG** đưa các thành phần sau vào gói backup mã điều khiển:

1. **Dữ liệu nguồn gốc tra cứu trên ổ `D:\`** (ví dụ `D:\Intramart_TaiLieuChiThiSX\`, `shared_files/`, `catalog_index.sqlite`, `raw_pages/`, `exports_all/`, `01_Bo_2_3_4_Diem/`..`10_PPAP/`).
2. **Dữ liệu xuất/tải thô dung lượng lớn trong workspace:** `output_export/`, `raw_xls/`, `*.sqlite*`, `*.db`, `*.bak`.
3. **Thư mục bộ nhớ đệm, lịch sử VCS & chính thư mục backup:** `__pycache__/`, `.pytest_cache/`, `.git/`, `node_modules/`, `backup/` (tránh lồng zip đệ quy).
4. **Thông tin nhạy cảm / phiên đăng nhập:** `.env`, `*cookie*`, `*secret*`, `*token*`, `*.key`, hoặc bất kỳ chuỗi `JSESSIONID` nào.

---

## 3. Tiêu Chuẩn Kiểm Chứng Sau Mỗi Lần Backup

1. Chạy `ZipFile.testzip()` xác nhận **0 tệp lỗi CRC (`None`)**.
2. Đối chiếu lại danh sách tệp trong `.zip` với `backup_manifest.json` (khớp đủ số lượng, kích thước và SHA-256).
3. Khẳng định không có đường dẫn nào thuộc ổ `D:\`, `output_export/`, `__pycache__/` hoặc `backup/` lọt vào gói nén.
4. Cập nhật `ProjectLog.md` ghi rõ tên tệp `.zip`, số lượng tệp và dung lượng đã đóng gói.
