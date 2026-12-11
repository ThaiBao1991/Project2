# ProjectLog — SendEmailToCustomer (`MonthlyDataApp`)

## 1. Tổng Quan Dự Án
Ứng dụng Desktop Windows (`Tkinter` / `ttk` giao diện Modern Clean `Segoe UI`, đa luồng không treo UI) phục vụ hai quy trình nghiệp vụ chính:
1. **Gửi Email Khách Hàng (`ult/SendEmail/`)**:
   - Quản lý danh mục mã hàng (`DATASETC/data.csv`) & cấu hình người nhận (`DATASETC/Email/email.csv`, `email.json`), hỗ trợ **Đồng bộ 1-Click trực tiếp từ File Excel Tổng 2 Sheet (`main` & `mail gửi KH`)**, **Hộp thoại nạp Excel/CSV trực quan có xem trước dòng/cột**, và **Xuất 6 loại File Excel Mẫu định dạng sẵn (`.xlsx`)**.
   - Xử lý dữ liệu `MAP-ERP` & `KJS` (hỗ trợ chạy chỉ với 1 trong 2 nguồn) theo chu kỳ **Tháng (`MONTH`)**, **Tuần (`WEEK` & `GROUP SESSION`)**, **Ngày / Order (`DAY` & `ORDER`)**; tự động tách nơi nhận ghép (`SPO & CANON THAI`, `SPO & CANON VN`), bỏ qua dòng `'thùng carton'`, giữ nguyên bản gốc với dòng ghi `'ko nén file'` (`BROTHER`), nén giảm dung lượng PDF bằng **`PyMuPDF` (`pymupdf`)**, đóng gói ZIP tách riêng theo kỳ (`DATASETC/ZipFile/{PERIOD}/`, luôn giữ thư mục con `{SS (Part Number)}/`, đánh số sạch `_01`, `_02`...), và tự động lưu Nháp (`Drafts` mặc định) / mở xem trước / gửi qua **Microsoft Outlook COM (`win32com.client`)**.
2. **Báo Cáo Monthly Data (`ult/FileMontlyData/`)**:
   - Đối chiếu dữ liệu `KJS` theo tháng với danh mục `DATASETC/dataMontlydata/dataMontly.csv`, luôn sao chép bản sạch từ thư mục gốc và chỉnh sửa đồng loạt **cả `.xls` lẫn `.xlsx`** trên **1 tiến trình `Excel.Application` COM ẩn dùng chung** (giữ nguyên 100% công thức, định dạng và biểu đồ cho `CANON`, `HP`, `DENSO`), nén ZIP động theo thư mục khách hàng và hỏi xác nhận an toàn trước khi hoàn trả file về Server gốc.

---

## 2. Lịch Sử Cập Nhật

### [2026-12-09 — Đợt 3] Chọn nhiều dòng trực quan (`☑`), Xuất nhanh theo dòng chọn, Sửa hàng loạt, Tự sao lưu khi xóa & Khôi phục sao lưu, Upsert Monthly Data & Xử lý dứt điểm 2 lỗi logic ngầm (0 PowerShell)
- **Bộ điều khiển bảng tích chọn dùng chung & hộp thoại tiện ích (`ult/common/ui_utils.py`, `ult/common/__init__.py`)**:
  - Xây dựng `CheckboxTreeviewController` trang bị cột tích **`☑` / `☐`** đầu bảng trên toàn bộ **5 màn hình bảng** (`Danh mục Data`, `Danh mục Email KH`, `Danh mục Monthly Data`, `Gửi Email`, `Gửi Monthly Data`): tích nhiều dòng không cần giữ `Ctrl`, `Shift+Click` tích theo dải, nhấp tiêu đề cột `#1` hoặc nút `☑ Chọn đang lọc` / `☐ Bỏ chọn`, phím `Space`, `Ctrl+A`, `Delete` (tự bỏ qua khi con trỏ đang ở ô nhập `Entry`/`Text`/`Combobox`), bảo toàn các dòng đã tích qua nhiều lần lọc / tìm kiếm `Ctrl+F`, chặn nhấp đúp nhầm trên cột `#1`, gắn Menu chuột phải (`<Button-3>`) hiển thị trực tiếp số lượng dòng chọn, và bộ đếm `☑ Đã tích: X dòng | Đang hiển thị Y / Z dòng`.
  - Bổ sung `open_bulk_edit_dialog` (**`⚡ Sửa hàng loạt`** các cột được tích chọn, nhấp ô nhập tự bật cột, hỗ trợ cả gán giá trị mới lẫn xóa trắng có chủ đích), `ask_execution_scope_dialog` (hỏi nhanh chạy riêng `X` dòng tích chọn hay toàn bộ bảng) và `export_table_status_dialog` (**`📤 Xuất trạng thái`** theo 4 phạm vi: *Đang chọn / Đang lọc / Lỗi-Thiếu / Toàn bộ* ra `.xlsx` tô màu trạng thái hoặc `.csv` UTF-8-BOM).
- **Mở rộng `ult/common/catalog_sync.py` & đồng bộ cả 3 cửa sổ Danh mục (`file_data.py`, `email.py`, `file_data_montlydata.py`)**:
  - Đưa **`Danh mục Monthly Data`** (`dataMontly.csv`, khóa `Mã hàng + Khách hàng`, sheet `FILE GOC`) lên cùng chuẩn **`🔄 Nạp cập nhật (Upsert)`** có xem trước 4 tab (`Cập nhật / Thêm mới / Không đổi / Lỗi`) và tự sao lưu vào `DATASETC/backup/`.
  - Nâng cấp **`📤 Xuất để sửa (.xlsx / .csv)`** trên cả 3 danh mục thêm lựa chọn **`🎯 Chỉ xuất các dòng đang chọn (X dòng)`** (cùng lệnh xuất thẳng từ Menu chuột phải).
  - Mọi thao tác **Xóa dòng chọn / Xóa toàn bộ / Sửa hàng loạt** trên 3 danh mục đều **tự động sao lưu vào `DATASETC/backup/`** trước khi ghi (khôi phục lại DataFrame cũ nếu file đang bị khóa mở trong Excel), kèm nút mới **`↩ Khôi phục sao lưu`** cho phép xem trước nội dung từng bản cũ và khôi phục 1-click (tự đồng bộ lại `email.json` với danh mục Email).
  - Bổ sung **`📋 Nhân bản`**, **`⚡ Sửa hàng loạt`** (giúp điền nhanh quy tắc cho 864 dòng trống trong `data.csv`) và **`find_duplicate_key_index`** chặn trùng khóa chính khi Thêm / Nhân bản / Sửa tay.
- **Nâng cấp & sửa dứt điểm lỗi logic ngầm trên `Gửi Email` (`state.py`, `data.py`, `gui.py`) và `Gửi Monthly Data` (`GuiMontlyData.py`)**:
  - Hỗ trợ chạy **Chỉ các dòng đang chọn** hoặc **Toàn bộ**, **`📤 Xuất trạng thái`**, **`Reset Status` theo dòng chọn / toàn bộ**, và **`🗑 Bỏ dòng chọn khỏi phiên chạy` (`Delete`)** (chỉ bỏ khỏi bảng phiên hiện tại, không xóa danh mục gốc) trên cả 2 màn hình thực thi (`Gửi Email` bước 1–2–3 và `Gửi Monthly Data` bước 1–2–3–4).
  - **Sửa lỗi logic 1 (`Reset Status` & Nén ZIP ở `Gửi Email`)**: khi Reset hoặc bỏ dòng khỏi phiên, tự động xóa cả bản ghi lịch sử trong `json_data_{KỲ}.json` lẫn các file PDF bản sao tương ứng trong `data_temp_path` (kiểm tra khóa đường dẫn chặt chẽ `norm_fl.startswith(temp_root + os.sep)` và không trùng `data_origin_path`, không xóa file còn thuộc dòng khác); đồng thời sửa `_collect_period_allowed_files` luôn trả tập `fset` tường minh (kể cả `set()` rỗng) để bước Nén ZIP không bao giờ gom nhầm PDF mồ côi.
  - **Sửa lỗi logic 2 (`🔄 Update Danh Mục` ở cả `Gửi Email` & `Gửi Monthly Data`)**: gộp không phá hủy theo khóa tự nhiên (`SS + Mã hàng + MSKH + Nơi nhận` ở `Gửi Email`; `Mã hàng + Khách hàng` ở `Gửi Monthly Data`) để **giữ nguyên 100% `Status` & `Link` của các mã đã chạy xong**, chỉ thêm mã mới và gỡ mã đã xóa khỏi danh mục.
  - Sửa `open_file_from_tree` ở `GuiMontlyData.py` đọc động cột `"Link"` thay vì chỉ số cứng `values[3]`.
- **Trạng thái kiểm chứng (Gate 2 — 0 PowerShell)**: Đã rà soát tĩnh 100% cú pháp, chuỗi import/`__all__`, khóa an toàn đường dẫn và các edge case (bảng rỗng, `0` dòng có `Status` sau Reset tránh `UnboundLocalError`, `Ctrl+A`/`Delete` khi con trỏ ở ô tìm kiếm, dòng `MSKH` rỗng hợp lệ, file CSV bị khóa bởi Excel) trên toàn bộ 9 tệp mã nguồn sửa đổi với **`0` lần gọi terminal / `powershell.exe`** (an toàn tuyệt đối với Trend Micro EDR). Người dùng chạy `Run_App.bat` để kiểm thử giao diện trực tiếp và nhấp đúp `Build_EXE.bat` trong Windows Explorer (`cmd.exe` thuần) để cập nhật `dist\MonthlyDataApp\MonthlyDataApp.exe`.

### [2026-12-09 — Bản vá hiển thị DPI & Xuất CSV/XLSX] Sửa dứt điểm mất thanh nút trên màn hình Laptop / DPI 125%–150% (0 PowerShell, an toàn Trend Micro)
- **Nguyên nhân**: Trên màn hình Laptop / Windows phóng DPI 125%–150%, `table_card` (`Treeview(height=18..20)`) được `pack(expand=True)` trước thanh nút đáy và `center_window()` gọi đè sau `state("zoomed")`, đẩy toàn bộ thanh nút bấm cùng thanh cuộn ngang tụt xuống dưới thanh Taskbar; đồng thời 10 nút xếp trên 1 hàng ngang (~1.470px) vượt chiều ngang màn hình nhỏ.
- **Đã khắc phục trên toàn bộ 7 tệp giao diện** (`ui_utils.py`, `catalog_sync.py`, `file_data.py`, `email.py`, `file_data_montlydata.py`, `gui.py`, `GuiMontlyData.py`, `excel_studio.py`):
  - Tách cụm nút **`Xuất / Nhập dữ liệu`** (`📤 Xuất để sửa (.xlsx / .csv)`, `🔄 Nạp cập nhật (Upsert)`, `📂 Nạp Excel/CSV Trực Quan`, `⚡ Đồng bộ 1-Click Excel Tổng`, `📥 Xuất Excel Mẫu`) lên **thanh công cụ ngay phía trên bảng** (dưới tiêu đề) ở cả `Danh mục Data`, `Danh mục Email KH` và `Danh mục Monthly Data`.
  - Hỗ trợ xuất ra **cả định dạng `.csv` (`data.csv` chuẩn UTF-8-BOM mở trực tiếp bằng Excel) lẫn `.xlsx`** trong `export_catalog_for_editing()` (`export_catalog_csv` + `export_catalog_xlsx`).
  - Neo toàn bộ thanh nút thao tác đáy bằng `pack(side=tk.BOTTOM, fill="x", before=table_card)` và giảm chiều cao tối thiểu `Treeview(height=10)` để bảng tự co giãn linh hoạt mà không bao giờ che mất nút bấm hay thanh cuộn ngang.
  - Sửa `center_window()` không dịch tọa độ cửa sổ đang `zoomed` và tự giới hạn kích thước hộp thoại nằm gọn trong vùng làm việc (trừ Taskbar).
- **Trạng thái kiểm chứng**: Đã rà soát tĩnh 100% từng dòng trên cả 7 tệp bằng thao tác file trực tiếp (**0 lần gọi terminal / `powershell.exe`** để tránh cảnh báo Behavior Monitoring của Trend Micro). Chạy `Run_App.bat` có hiệu lực ngay lập tức; để cập nhật bản `dist\MonthlyDataApp\MonthlyDataApp.exe`, người dùng nhấp đúp trực tiếp `Build_EXE.bat` trong Windows Explorer (chạy `cmd.exe` thuần của Windows, không qua PowerShell).

### [2026-12-09] Đợt 2: Sửa nhanh danh mục (Xuất Excel ↔ Upsert có xem trước), Quyền Admin, Bộ chạy luồng lọc nguồn & Trình thiết kế luồng kéo thả

#### A. Danh mục Data / Email KH — `ult/common/catalog_sync.py` [MỚI]
- Nút mới trong `file_data.py` / `email.py`: **`📤 Xuất Excel để sửa`** (hỏi Toàn bộ / Chỉ dòng đang lọc; `.xlsx` cột khóa tô xám + ghi chú, Text `@`, đóng băng tiêu đề, AutoFilter, tự giãn cột, sheet `Hướng dẫn`) và **`🔄 Nạp cập nhật từ Excel`** (đúng tên cột → xem trước ngay; khác → Hộp thoại nạp trực quan rồi xem trước).
- Upsert theo khóa: Data = `SS + Mã hàng + MSKH` (bắt buộc có `SS`, `Mã hàng`; `MSKH` được phép trống vì danh mục thật có dòng hợp lệ `RS446VA75723A` MSKH trống), Email = `Tên KH + CategoryEmail`. Trùng khóa → cập nhật ô thay đổi; khóa mới → thêm cuối; **không bao giờ tự xóa**; cột không có trong file → giữ giá trị cũ. Lỗi: thiếu khóa, trùng khóa trong file (dòng xuất hiện sau bị báo lỗi).
- Màn hình xem trước 4 tab `Cập nhật / Thêm mới / Không đổi / Lỗi`, cột `Các ô thay đổi (cũ → mới)`, ô đổi đánh dấu `✎`, tick/bỏ chọn từng dòng (nhấp cột `Chọn` hoặc Space).
- Sao lưu tự động `DATASETC/backup/{data|email}_{YYYYmmdd_HHMMSS}.csv` (giữ 10 bản); Email tái tạo `email.json` sau khi ghi.
- `Nạp Excel/CSV Trực Quan` chế độ Gộp → upsert qua xem trước (sửa lỗi sinh dòng trùng L1); chế độ Thay thế → vẫn thay thế nhưng có sao lưu.
- `excel_studio.py`: Đồng bộ 1-Click Excel Tổng đi qua cùng cơ chế xem trước (Bước 1 Data → Bước 2 Email) + sao lưu; `sync_from_master_excel_file(save=True)` chuyển sang upsert-all (không ghi đè mù, sửa L2); hộp thoại nạp trực quan gắn `attrs["mapped_columns"]`.

#### B. Quyền Admin — `ult/common/admin_auth.py` [MỚI]
- Bỏ nút `⚙ Cấu hình` trang chủ, bỏ dòng gợi ý phím tắt (chỉ còn `Tìm kiếm nhanh trên mọi bảng: Ctrl+F`), bỏ menu `File → Cấu hình (Config)...`.
- Phím tắt DUY NHẤT `Ctrl+Shift+S` (+ dự phòng mã phím vật lý 83 khi CapsLock/UniKey); bỏ `F12`, `Shift+Alt+S`; chặn `Ctrl+Alt+Shift+S` (AltGr).
- Mật khẩu: PBKDF2-HMAC-SHA256 (salt + 200.000 vòng), code chỉ chứa hash mặc định; đổi mật khẩu lưu `DATASETC/config/admin.json`; sai 5 lần → khóa 60 giây. Quên mật khẩu: xóa `admin.json` để về mặc định.
- Trang Cấu hình thêm `🧩 Thiết kế luồng xử lý` và `🔑 Đổi mật khẩu Admin`.

#### C. Bộ chạy luồng — `ult/common/pipeline.py` [MỚI]
- 4 luồng `send_MONTH`, `send_WEEK`, `send_DAY`, `monthly` lưu `DATASETC/config/pipelines.json` (thiếu → mặc định trong code, không nhúng vào `.exe`).
- Làn: `Nguồn → Ánh xạ cột (khớp mờ ≥0.9, không map nhầm 'Customer No' thành 'End Customer No') → Chuẩn hóa (strip + VIẾT HOA khóa 2 phía) → [Lọc ngày / Loại trừ / Chỉ giữ]`; ops `equals, contains, not_empty, empty, startswith, len_le, len_gt`; đọc ngày `dd/mm/yyyy`, `yyyy/mm/dd hh:mm:ss`, ISO, `dd.mm.yyyy`, số serial Excel.
- Mặc định tái tạo đúng hành vi cũ: Lọc ngày TẮT (ERP `Actual Ship Date`, KJS `PROD_DATE`), Loại trừ `Return Reason Code` không rỗng TẮT; Monthly `Chỉ giữ PRODUCTION_ORDER_NO độ dài > 6` BẬT.
- `data.py`: `prepare_source_work_file` kiểm tra cột qua Ánh xạ cột (sửa L6); worker dùng `filter_send_sources` (sửa L3/L4/L5), nhận `date_from/date_to`; thêm `compute_send_source_preview`. `GuiMontlyData.py`: tách `match_monthly_kjs()` chạy luồng `monthly`.

#### D. Trình thiết kế luồng — `ult/common/flow_designer.py` [MỚI]
- Canvas các làn + hàng `Sau khi ghép` (Ghép danh mục → Copy/Nén PDF → Chia ZIP → Outlook; Monthly: Copy file gốc → Sửa Excel → Chia ZIP); bảng khối kéo thả có vạch xanh vị trí thả; kéo đổi thứ tự trong vùng cho phép; 🔒 khối cố định; khối TẮT xám nét đứt; nhấp đúp cấu hình; chuột phải Bật/Tắt/Nhân bản/Xóa; Delete; Ctrl+Z; Sao chép từ luồng; ▶ Chạy thử (data_work_*.csv, hiện số dòng vào→ra trên mũi tên + 20 dòng mẫu bị loại, không copy/gửi); 💾 Lưu bị chặn khi `validate_pipeline` báo lỗi; ↺ Khôi phục mặc định.

#### E. Màn hình Gửi dữ liệu (`gui.py`, `state.py`)
- Ô `Từ ngày – Đến ngày` (dd/mm/yyyy, kiểm tra hợp lệ) tự điền theo kỳ (Tháng: cả tháng chọn; Tuần: T2–CN tuần trước; Ngày: hôm qua) + nút `Kỳ này` / `Kỳ trước` + huy hiệu `Lọc ngày: ĐANG TẮT / BẬT – cột ...`.
- `1. Xác nhận & Copy PDF` → hộp thoại **Xem trước lọc nguồn** (vào/ra/bị loại từng khối ERP & KJS, số dòng & Lot khớp danh mục) → `Tiếp tục` / `Hủy`.

#### F. Đóng gói
- `main.spec` thêm hiddenimports `catalog_sync`, `admin_auth`, `pipeline`, `flow_designer`; không nhúng `admin.json` / `pipelines.json`.

#### Kết quả kiểm chứng thực tế (Gate 2 — 2026-12-09)
- `py_compile` 27/27 file `.py`; import sạch 18/18 module.
- Hồi quy lọc nguồn (data_work thật ERP 7.189 / KJS 19.213 dòng) so với logic cũ dựng lại: MONTH ERP 1.482=1.482, KJS 637=637, bộ (nguồn,SS,MSKH,Lot) 577=577; WEEK 253/85, 107=107; DAY 294/96, 96=96 — **trùng 100%**, chuẩn hóa hoa/thường không làm thêm/mất dòng nào trên dữ liệu hiện tại.
- Lọc ngày ERP 01–15/08/2025: 7.189→4.495 = pandas; cả tháng 8 + Loại trừ Return: 7.189→7.188 = pandas; KJS 04–10/08/2025: 4.528 = pandas; 6 phép so sánh khớp pandas.
- Upsert trên bản sao: sửa 3 / thêm 2 / 1 thiếu khóa / 1 trùng khóa → **3 / 2 / 1.277 / 2 lỗi**; áp dụng → 1.284 dòng, 0 khóa trùng, có file sao lưu; xuất rồi nạp lại không sửa → 0/0 (1.282 không đổi), giữ số 0 đầu (`00123`, `012345`, `0007`); Email 1/1/40/0 → 42 dòng, `email.json` = build(csv); giữ 10 bản sao lưu.
- Admin: không còn chữ `Cấu hình` trên trang chủ/menu; `Ctrl+Shift+S`, `Ctrl+Shift+s`, keycode 83+Ctrl+Shift (kể cả CapsLock, keysym IME khác) kích hoạt đúng 1 lần; `F12`, `Shift+Alt+S`, AltGr, `Ctrl+S`, `s`+NumLock = 0; mật khẩu đúng/sai, đổi mật khẩu (admin.json không chứa chữ thường), khóa sau 5 lần sai và mở lại sau 60s; grep `bao1991` trong source = 0.
- Trình thiết kế: mở 4 luồng 0 lỗi; thêm/di chuyển/bật-tắt/nhân bản/xóa/hoàn tác bằng hàm và bằng sự kiện chuột/phím mô phỏng; luồng sai bị chặn lưu; lưu → đọc lại JSON bằng nhau; Chạy thử hiện số dòng trên mũi tên (ERP 7.189→4.495, khớp danh mục 895; KJS khớp 637; Monthly 19.213→2.311).
- Monthly: luồng mặc định = logic cũ (31/52 mã có dữ liệu, 136 dòng Lot, trạng thái & JSON giống hệt).
- `Build_EXE.bat --nopause` (chạy qua CMD thuần) thành công: `dist\MonthlyDataApp\MonthlyDataApp.exe` (`9,390,938 bytes`, build lúc `09/12/2026 10:19:19`, PE Subsystem `2 = WINDOWS_GUI`, whitelist đúng 6 file `DATASETC`).
- **Kiểm thử khởi chạy độc lập `MonthlyDataApp.exe` PASS**: Chép sang thư mục tạm độc lập và chạy thực tế 4 giây (`alive=True`), tự động seed `DATASETC/` cạnh `.exe` và `DATASETC/logs/app.log` sạch 0 lỗi (`0 bytes`). Không có lệnh hay lời gọi PowerShell nào trong mã nguồn và các file `.bat`.
- **Phần cần User kiểm tra trực tiếp trên máy nghiệp vụ**: Thao tác kéo thả chuột thật trên Trình thiết kế luồng, bấm `Ctrl+Shift+S` khi bật UniKey thật, và kiểm tra kết nối Outlook / UNC Server thật.

### [2026-12-08] Nâng cấp toàn diện: Dọn sạch workspace, chuẩn hóa `DATASETC/`, Bộ công cụ Excel trực quan (`excel_studio.py`), sửa toàn bộ lỗi logic `SendEmail` & `Monthly Data`, nâng cấp UX/UI đa luồng & đóng gói `MonthlyDataApp.exe` (`--onedir`)

#### A. Dọn dẹp Workspace & Chuẩn hóa dữ liệu gốc `DATASETC/`
- Xóa toàn bộ file/thư mục rác & bản sao cũ trong workspace: `main6.8.2025/`, 6 file `.zip` cũ, `Data for read/`, `temp.py`, `generate_tree.py`, `directory_treemap.png`, `tree.md`, `tree copy.md`, `ult/FileMontlyData/Guidle/DataMontly.py`, `ult/SendEmail/DATASETC/`, và toàn bộ `__pycache__/`.
- Đưa tài nguyên chuẩn về đúng thư mục dự án (`CollecterData/LogoMabuchiWhite.png` và `DATASETC/`) và chuẩn hóa sạch 100% danh mục:
  - Xóa triệt để mọi chuỗi `"nan"`, ký tự xuống dòng/khoảng trắng thừa đầu/cuối (`\nTHO (KD)` -> `THO (KD)`, `\nHELLA` -> `HELLA`, ` CANON THAI` -> `CANON THAI`...).
  - Đồng bộ bí danh `CANON QUEVO` -> `CANON QUE VO` và mã số khách hàng `ADVICS` `192005` -> `192055`, tự điền `Max MB` còn thiếu từ `DUNG LƯỢNG 1 LẦN GỬI` và tái tạo sạch `email.json`.
  - Bổ sung cấu hình `cc_email`, `outlook_send_mode` (`"save"` mặc định), và nhớ đường dẫn file nguồn lần gần nhất trong `ConfigSendEmail.json` / `ConfigMontlyData.json`.

#### B. Nền tảng dùng chung, Đa luồng & Bộ công cụ Excel Trực Quan (`ult/common/`)
- **`ult/common/paths.py`**: Bổ sung `configure_stdio_utf8()` tự cấu hình UTF-8 khi có console đồng thời bảo vệ `sys.stdout`/`sys.stderr` khi `console=False`; giới hạn `ensure_runtime_assets()` theo danh sách `SEEDED_DATASETC_FILES` chuẩn.
- **`ult/common/io_utils.py`**: Xây dựng bộ hàm chuẩn hóa dữ liệu dùng chung (`clean_text`, `normalize_customer_key`, `split_recipient_customers`, `split_multi_tokens`, `normalize_email_addresses`, `row_matches_period`, `product_token_matches`, `normalize_data_catalog_df`, `normalize_email_catalog_df`, `build_email_json_dict`, `audit_catalog_consistency`, và bộ đọc đa năng `read_tabular_file` giữ nguyên số `0` ở đầu cho `.xlsx/.xlsm/.xls/.xlsb/.csv/.txt`).
- **`ult/common/excel_studio.py` [MỚI]**:
  1. **Xuất 6 loại File Excel Mẫu (`.xlsx`)** (`master_2sheet`, `send_data`, `email_list`, `monthly_data`, `kjs_sample`, `map_erp_sample`) định dạng chuyên nghiệp, định dạng sẵn kiểu Text (`@`) giữ số `0` đầu và kèm sheet `Hướng dẫn`.
  2. **Đồng bộ 1-Click từ File Excel Tổng 2 Sheet** (`sync_from_master_excel_file` / `sync_from_master_excel_dialog`): tự nhận diện sheet `main` & `mail gửi KH` cùng dòng tiêu đề, chuẩn hóa và xuất thẳng `data.csv` + `email.csv` + `email.json` kèm báo cáo đối chiếu danh mục.
  3. **Hộp thoại Nạp Excel/CSV Trực Quan** (`open_visual_excel_importer`): xem trước 25 dòng đầu, chọn Sheet, nhấp đúp chọn dòng tiêu đề bất kỳ, tự động ánh xạ cột mờ và chọn chế độ `Gộp (Merge)` hoặc `Thay thế (Replace)`.
- **`ult/common/ui_utils.py`**: Giao diện Modern Clean `Segoe UI`, tô màu dòng theo ngữ nghĩa `Status`, thanh tìm kiếm tức thời `Ctrl+F` (`attach_quick_search_bar`) kèm bộ đếm dòng, hộp thoại tiến trình đa luồng COM-safe có nút `Hủy tác vụ` (`run_background_task`), form nhập liệu hỗ trợ ô nhiều dòng (`tk.Text`), và phím tắt mở Config toàn cục (`Shift+Alt+S`, `Ctrl+Shift+S`, `F12`).

#### C. Sửa toàn bộ lỗi logic `SendEmail` (`ult/SendEmail/`)
- **Nén PDF bằng `PyMuPDF` (`pymupdf`)**: kết hợp `subset_fonts()`, `rewrite_images(dpi_threshold=150, dpi_target=110, quality=65)` và `tobytes(garbage=4, deflate=True, clean=True)`; tự giữ bản gốc nếu ghi chú có `'ko nén file'` (`BROTHER`) hoặc bản nén không nhỏ hơn bản gốc.
- **Chuẩn hóa lọc kỳ & nguồn dữ liệu**: `MONTH` lọc `MONTH`; `WEEK` lọc `WEEK` & `GROUP SESSION` (tương thích cả `MAP (THEO TUẦN)`); `DAY` lọc `DAY` & `ORDER` (loại bỏ dòng `'thùng carton'` / `Nguồn == '-'`); tách nơi nhận ghép (`SPO & CANON THAI`, `SPO & CANON VN`); hỗ trợ cả `KJS + DD` lẫn `KJS + TB`; cho phép chạy khi chỉ chọn 1 nguồn (`MAP-ERP` hoặc `KJS`) và giữ nguyên thứ tự dòng của người dùng.
- **Đóng gói ZIP & Outlook thống nhất**: tách thư mục `DATASETC/ZipFile/{PERIOD}/` và `zipfile_{PERIOD}.json`; lọc chính xác PDF theo cả `(MÃ HÀNG, Mã số KH)` (ngăn trộn chéo nhóm khách hàng như `THO (KD)` Cat 1 vs Cat 4); luôn bảo toàn thư mục con `{SS (Part Number)}/` trong mọi gói ZIP; đánh số liên tục `_01.zip, _02.zip...`; hợp nhất `send_selected_data()` và `send_all_data()` hỗ trợ 3 chế độ Outlook (`Lưu vào Nháp` mặc định / `Mở xem trước` / `Gửi ngay`) và `CC` từ Config.
- **Bảo vệ an toàn dữ liệu danh mục**: `email.py` & `file_data.py` chỉ ghi đĩa khi có chỉnh sửa thực sự (`is_dirty`) và đọc ban đầu thành công (`load_ok`), gộp trùng theo khóa đầy đủ 5 cột không làm mất mã đa kỳ/đa khách hàng.

#### D. Sửa toàn bộ lỗi logic `Monthly Data` (`ult/FileMontlyData/`)
- Sửa lỗi `SyntaxError: name 'df' is used prior to nonlocal declaration` và kẹt nút `Delete Data` trong `file_data_montlydata.py`.
- Loại bỏ phụ thuộc `xlwings` và nhánh `openpyxl(..., data_only=True)` làm mất công thức; hợp nhất xử lý cả `.xls` và `.xlsx` qua **1 tiến trình `Excel.Application` COM ẩn dùng chung** (`edit_monthly_workbook_with_com`):
  - Xóa khối Lot trống bên trái trước rồi mới quét và xóa dòng lỗi bảng tổng hợp bên phải (xử lý dứt điểm cả `#DIV/0!` lẫn `#REF!`, không nhận nhầm `#####` do cột hẹp).
  - Chuẩn hóa tọa độ thực tế: `HP` kiểm tra `C14:E14`, tự dò cột sau nhãn `QTY:` (`K31`), xóa dòng lỗi bảng tổng hợp `U..BZ` (bảo toàn bảng `7. SPECIFICATION` `R25:S29`), ghi `ORDER No:` qua `.MergeArea.Cells(1, 1)` (`U3` & `P3`); `CANON` xóa `P..AX` bảo toàn tuyệt đối bảng phụ `AY26:BA38` (không sinh `#REF!` ở `K28:L37`); chỉ dịch chuyển các `Shapes` nằm ở nửa bảng tổng hợp bên phải (duyệt `ws.Shapes` 1 lần duy nhất, giữ nguyên `Line 13`/`Line 24` bên trái).
  - Luôn chép đè bản sạch từ `origin_path` trước khi sửa, quét động mọi thư mục khách hàng khi nén ZIP, và hỏi xác nhận rõ ràng trước khi hoàn trả file ghi đè về Server gốc.

#### E. Khởi chạy `.bat` & Đóng gói `.exe` (`--onedir`)
- `main.py`: tích hợp tự kiểm tra/cài đặt thư viện khi chạy từ mã nguồn (tự bỏ qua khi `frozen`), bổ sung menu tường minh `File -> Cấu hình (Config)... (Ctrl+Shift+S)`, `Đồng bộ 1-Click từ Excel Tổng...`, `Xuất File Excel Mẫu...`, và thoát sạch tiến trình.
- Tạo `Run_App.bat` & `Build_EXE.bat` (chuẩn CRLF), cập nhật `main.spec` whitelist chính xác 7 file cấu hình/danh mục gốc (không nhúng dữ liệu tạm/ZIP) và đóng gói thành công `dist\MonthlyDataApp\MonthlyDataApp.exe`.

---

## 3. Kết Quả Kiểm Chứng Thực Tế (Gate 2 Verification — Cập nhật 2026-12-09)
- **Biên dịch, CRLF & Import**: 23/23 file `.py` pass `py_compile`; 15/15 module import sạch 0 lỗi; `Run_App.bat` và `Build_EXE.bat` chuẩn CRLF (`0` dòng LF lẻ).
- **Chuẩn hóa danh mục & Đồng bộ 1-Click**: `DATASETC/data.csv` (1.282 dòng), `email.csv` (41 dòng), `email.json` (41 mục), `dataMontly.csv` (52 dòng) — **0 giá trị `"nan"`**, đã chuẩn hóa `CANON QUE VO` và `ADVICS` (`192055`); chạy kiểm thử dry-run `sync_from_master_excel_file` trên `LIST QUAN LY BO 4 DIEM GETDATA.xlsx` nhận diện chính xác `main` (header dòng 2 -> 1.282 dòng) & `mail gửi KH` (header dòng 1 -> 41 dòng).
- **Xuất 6 mẫu Excel & Nạp trực quan**: Sinh đủ 6 file `.xlsx` (`master_2sheet`, `send_data`, `email_list`, `monthly_data`, `kjs_sample`, `map_erp_sample`) và đọc ngược hợp lệ qua `read_tabular_file`.
- **Nén PDF `PyMuPDF` & Logic `SendEmail`**: Kiểm thử `compress_pdf` trên PDF thật (`507,254 B -> 421,779 B`, giảm 16.9%, giữ đủ 3 trang); xác nhận lọc kỳ `WEEK`/`GROUP SESSION`, `DAY`/`ORDER` (bỏ dòng `'thùng carton'`), tách nơi nhận ghép `SPO & CANON THAI`, bỏ nén PDF khi có `'ko nén file'` (`BROTHER`), và chuẩn hóa `Subject:` có khoảng trắng đầu dòng.
- **Excel COM trên bản sao thật `CANON.xls`, `HP.xls`, `DENSO.xls`**: Cả 3 đều trả `ok=True`; `CANON` giữ nguyên bảng phụ (`K28.Text='0.686'`, 0 `#REF!`, `P1='ORDER No: PO-CANON-01'`, `T7=12345.0`); `HP` ghi đúng `ORDER No` vùng merge (`U3='ORDER No: PO-HP-01'`), cột QTY (`X13=8888.0`), giữ nguyên bảng Spec (`R25='Ec'`); đóng sạch `EXCEL.EXE`.
- **Phím tắt & Đóng gói `.exe` mới nhất (`09/12/2026 07:38:46`)**: Kiểm thử sống trên cửa sổ Tkinter xác nhận `<F12>`, `<Control-Shift-S>`, `<Shift-Alt-S>`, `<Shift-Alt-s>`, mã phím Win32 `keycode=83 + state=0x20009` kích hoạt đúng 1 lần và chữ `S` thường + NumLock (`state=0x0008`) không kích hoạt nhầm; chạy `Build_EXE.bat --nopause` đóng gói thành công `dist\MonthlyDataApp\MonthlyDataApp.exe` (`9,322,465 bytes`, PE Subsystem `2 = WINDOWS_GUI`, whitelist đúng 6 file `DATASETC`, không nhúng ZIP tạm), chạy kiểm thử độc lập ở thư mục tạm tự seed `DATASETC/` với `app.log` sạch 0 lỗi; đã dọn sạch `build/` và `__pycache__/`.
- **Phần cần User kiểm tra trực tiếp trên máy nghiệp vụ**:
  1. Kiểm tra thư mục `Drafts` trong Microsoft Outlook trên máy nghiệp vụ khi bấm `Gửi dữ liệu` với tài khoản Outlook thật.
  2. Kiểm tra kết nối mạng LAN tới đường dẫn UNC (`//192.168.40.5/...` và `\\vdm-wts08\...`) khi chạy trên máy trạm công ty.
