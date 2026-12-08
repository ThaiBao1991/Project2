# ProjectLog — SendEmailToCustomer (`MonthlyDataApp`)

## 1. Tổng Quan Dự Án
Ứng dụng Desktop Windows (`Tkinter` / `ttk`) phục vụ hai quy trình nghiệp vụ chính:
1. **Gửi Email Khách Hàng (`ult/SendEmail/`)**: Xử lý dữ liệu `MAP-ERP` & `KJS` theo chu kỳ **Tháng (`MONTH`)**, **Tuần (`WEEK`)**, **Ngày (`DAY`)**; lọc & gom Lot (`DD` / `TB`), nén giảm dung lượng PDF/ảnh (`PyPDF2`, `Pillow`), đóng gói ZIP chia theo dung lượng tối đa (`Max MB`), và tự động gửi / soạn nháp email qua **Microsoft Outlook COM (`win32com.client`)**.
2. **Gửi Monthly Data (`ult/FileMontlyData/`)**: Đối chiếu dữ liệu `KJS` theo tháng với danh mục `dataMontly.csv`, tự động sao chép & chỉnh sửa báo cáo Excel `.xlsx` (`openpyxl`) và `.xls` (`xlwings` cho `CANON`, `HP`, `DENSO`), nén ZIP theo khách hàng và hoàn trả file về thư mục nguồn.

---

## 2. Lịch Sử Cập Nhật

### [2026-12-08] Tái cấu trúc giảm code lặp, chuẩn hóa thư viện, nâng cấp UX/UI & khắc phục triệt để lỗi phím tắt khi xuất `.exe`

#### A. Kiến trúc nền tảng dùng chung mới (`ult/common/`)
- **`ult/common/paths.py`**:
  - Chuẩn hóa phân giải đường dẫn chạy thực tế cả ở chế độ mã nguồn (dev) lẫn đóng gói PyInstaller (`is_frozen()`, `get_app_dir()`, `get_bundle_dir()`, `get_datasetc_dir()`, `get_asset_path()`).
  - Loại bỏ hoàn toàn sự phụ thuộc vào `os.getcwd()` / `Path.cwd()` — đảm bảo `DATASETC/` luôn nằm cạnh file `.exe` dù khởi chạy từ Shortcut, Taskbar hay thư mục khác.
  - `ensure_runtime_assets()` tự động khởi tạo/sao chép dữ liệu mẫu `DATASETC/` và icon từ `_MEIPASS` ra thư mục cạnh `.exe` ở lần chạy đầu tiên.
  - `setup_logging()` ghi log xoay vòng UTF-8 (`DATASETC/logs/app.log`) và chuyển hướng an toàn `sys.stdout` / `sys.stderr` sang `os.devnull` khi chạy chế độ `console=False` (`--noconsole`), ngăn lỗi crash ngầm `AttributeError: 'NoneType' object has no attribute 'write'`.
- **`ult/common/io_utils.py`**:
  - Tương thích ngược kiểu dữ liệu tới Python 3.8+ (`from __future__ import annotations`).
  - Gom toàn bộ logic đọc CSV/TXT đa bảng mã (`read_csv_with_fallback`, `read_txt_with_fallback`), chuẩn hóa chu kỳ (`standardize_period`), và đọc/ghi JSON chuẩn UTF-8 (`load_json_safe`, `save_json_safe`).
- **`ult/common/ui_utils.py`**:
  - Gom toàn bộ giao diện & tiện ích UI lặp lại: `apply_app_theme` (`clam`, zebra rows, bảng màu đồng nhất), `center_window`, `make_modal` (chống deadlock khi cửa sổ cha bị `withdraw()`), `bind_dialog_keys` (`<Return>` / `<Escape>`), `apply_column_filters`, `populate_treeview(..., use_df_index_iid=True)`, `open_filter_dialog`, `open_excel_converter_dialog`, `open_dynamic_form_dialog`, và `register_global_shortcuts`.

#### B. Loại bỏ code lặp & tinh chỉnh thư viện
- **`ult/SendEmail/Guidle/data.py`**:
  - Gom 3 nhánh sao chép & nén PDF lặp lại (`MAP+DD`, `MAP+TB`, `KJS+TB`) thành `_copy_and_compress_lots` và `_cleanup_temp_folders`.
  - Gom các hàm thao tác Outlook COM thành `_dispatch_outlook_mail`.
  - Chuẩn hóa đường dẫn file trạng thái qua `get_status_csv_path()` (kèm tự động di chuyển file cũ viết hoa), bảo vệ `get_zip_dir()` trên thư mục chỉ đọc, bảo vệ `PyPDF2` `/Filter` & `/ColorSpace`, ép kiểu chuỗi `dtype=str, keep_default_na=False` tránh mất số `0` ở đầu mã hàng/Lot, và dùng `root.after` + `threading.Lock` an toàn trên luồng chính trong `send_zip_emails()`.
- **`ult/FileMontlyData/Guidle/GuiMontlyData.py` & `File/file_data_montlydata.py`**:
  - Gom 3 quy trình chỉnh sửa `.xls` (`CANON`, `HP`, `DENSO`) thành bảng cấu hình `CUSTOMER_XLS_RULES` + `_edit_xls_for_customer` + `_iter_ws_objects`, bọc `try...finally` giải phóng sạch tiến trình Excel COM (`wb.close()`, `app.quit()`).
  - Bổ sung đầy đủ các tệp `__init__.py` còn thiếu trong `ult/FileMontlyData/` để PyInstaller nhận diện trọn vẹn package.
- Gỡ bỏ các import dư thừa không sử dụng (`tkcalendar`, `calendar`, `re` thừa, `import os` trùng), thay toàn bộ `print(...)` bằng `logging`.

#### C. Cải tiến UX/UI (giữ nguyên bố cục giao diện chính)
- Xóa lỗi nhấp nháy tiêu đề cửa sổ khi di chuyển/thay đổi kích thước (`main.py`), bổ sung `minsize(960, 560)`.
- Neo chính xác vị trí popup menu (`Gửi dữ liệu`, `Delete Data`) ngay dưới nút bấm thay vì lệch góc.
- Bổ sung đầy đủ thanh cuộn dọc + ngang cho tất cả bảng `Treeview` (`Email`, `Data`, `Chi tiết Lot`, `Monthly Data`, `Data Montly`), hiển thị trạng thái `[Lọc: ...]` trực tiếp trên tiêu đề cột đang lọc, và cho phép nhấp đúp mở nhanh thư mục/file.
- Đồng bộ đóng cửa sổ / nút `Quay lại` / phím `Esc` luôn khôi phục cửa sổ chính (`deiconify` + `focus_set`).

#### D. Khắc phục triệt để lỗi phím tắt khi xuất `.exe` & tuân thủ không dùng CMD/Terminal
- Giữ nguyên toàn bộ danh sách phím tắt/sự kiện hiện có (`<Shift-Alt-S>`, `<<ComboboxSelected>>`, `<Double-1>`, `<Configure>`, `<Button-1>`) và bổ sung `<Return>`/`<Escape>` cho hộp thoại.
- Chuyển đăng ký `<Shift-Alt-S>` sang `root.bind_all` cho các biến thể hoa/thường & thứ tự modifier (`<Shift-Alt-S>`, `<Shift-Alt-s>`, `<Alt-Shift-S>`, `<Alt-Shift-s>`), kết hợp bắt `<Shift-Alt-KeyPress>`, `<Alt-Shift-KeyPress>` (ưu tiên cao hơn `<Alt-KeyPress>` của `menu.tcl` trên Windows để thanh menu không nuốt phím khi bật CapsLock hoặc bộ gõ tiếng Việt UniKey/EVKey) và `<KeyPress>` theo mã phím vật lý (`keycode == 83` / `keysym == 's'`, kiểm tra bitmask Windows Alt `0x20000`), chống kích hoạt kép bằng `event.serial` và khóa singleton `_active_password_window`.
- Cập nhật `main.spec`: `console=False` (không hiện cửa sổ CMD/terminal khi chạy `.exe`), kiểm tra an toàn `datas`, và khai báo đầy đủ `hiddenimports` (`win32com`, `win32timezone`, `pythoncom`, `pywintypes`, `openpyxl`, `xlwings`, `PyPDF2`, `PIL`, `ult.common.*`).

---

## 3. Trạng Thái Kiểm Chứng & Hạn Chế Đã Biết
- **Đã kiểm chứng tĩnh 100% (0 lệnh CMD/Terminal)** trên toàn bộ 23 tệp mã nguồn & cấu hình: cấu trúc cú pháp, hợp đồng import liên module, luồng xử lý phím tắt `.exe`, chống rò rỉ tiến trình COM, và xác nhận không có bất kỳ lệnh gọi `subprocess`/`os.system`/`cmd`/console nào.
- **Cần người dùng kiểm tra thực tế trên máy đích**:
  1. Đóng gói lại `.exe` với `main.spec` và mở trực tiếp `MonthlyDataApp.exe` để xác nhận `<Shift-Alt-S>` hoạt động trên mọi màn hình (kể cả khi bật CapsLock / UniKey tiếng Việt).
  2. Kiểm tra luồng gửi/soạn nháp Outlook thực tế và chỉnh sửa file `.xls`/`.xlsx` với Microsoft Excel trên máy nghiệp vụ.
