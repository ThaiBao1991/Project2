# ProjectLog — Split_File

## 2026-12-11 — Nâng cấp toàn diện: Streaming file lớn (30GB+), Nén & Chia Thư mục, Giao diện CustomTkinter

### Thay đổi đã thực hiện
- **`core.py` (Tạo mới)**:
  - **Streaming 4 MB (`split_file`)**: Thay thế hoàn toàn `f.read()` (gây lỗi tràn RAM với file ~28.27 GB như `D:\Intramart_TaiLieuChiThiSX.zip`). Hỗ trợ chia theo dung lượng (hỗ trợ số thực MB/GB) và theo số phần (chia đều số byte không tạo file 0 byte), tự động chỉnh độ rộng hậu tố `.part_001`..`.part_XXXX`, kiểm tra dung lượng trống ổ đĩa (`check_disk_space`), hỗ trợ hủy ngang (`cancel_event` + dọn sạch file dở dang), và tạo checksum `.sha256` trong cùng 1 lượt đọc.
  - **Nén & Chia Thư mục thành file nhỏ**:
    - Chế độ 1 (`pack_folder_independent_zips` — mặc định): Đóng gói thành nhiều file `.zip` độc lập (`allowZip64=True`, giữ cả thư mục rỗng); nếu gặp file đơn quá khổ không nén vừa ngưỡng sẽ tự động cắt riêng thành `.part_xxx` theo đúng đường dẫn tương đối.
    - Chế độ 2 (`pack_folder_single_zip_split`): Dùng `_ChunkedSplitStream` non-seekable nén gộp 1 lượt thẳng ra `.zip.part_001..N` mà không tốn gấp đôi dung lượng ổ đĩa.
    - Hỗ trợ quét thư mục trước (`scan_folder`, loại trừ thư mục xuất nếu nằm bên trong thư mục nguồn), 3 mức nén (`Deflate`, `Store`, `Level 9`), và xuất `.sha256`.
  - **Kiểm tra & Nối File (`inspect_merge_target`, `merge_parts`)**:
    - Kiểm tra đủ thứ tự `1..N`, cảnh báo ngay nếu thiếu phần hoặc trùng số phần.
    - Mặc định **giữ lại** các file `.part_xxx` sau khi nối (chỉ xóa khi `delete_parts=True` và sau khi kiểm tra SHA-256 khớp).
    - Hỗ trợ đường dẫn dài trên Windows (`win_long_path`).
- **`main.py` (Nâng cấp UI CustomTkinter)**:
  - Giữ nguyên khung `python_auto_install` (khai báo `customtkinter>=5.2.0`), thoát sạch `WM_DELETE_WINDOW` + `sys.exit(0)`.
  - Giao diện 1 cửa sổ chia 3 Tab (`Cắt File`, `Nén & Chia Thư mục`, `Nối File`), có chuyển Dark/Light/System, preset dung lượng nhanh, chọn thư mục xuất, thanh tiến trình real-time (% / tốc độ MB/s / ETA), nút Hủy, khung log `CTkTextbox` không cuộn lồng, và lưu cấu hình `settings.json`.
- **`SplitFile.py`**: Rút gọn thành wrapper gọi `main()` từ `main.py` để tránh trùng lặp code.
- **`requirements.txt`**: Bổ sung `customtkinter>=5.2.0`.

### Kết quả kiểm thử đã chạy
- `python -m py_compile core.py main.py SplitFile.py` + `import core, main, SplitFile`: **Pass**.
- Bộ test tự động cho `core.py` (dọn sạch thư mục tạm sau khi chạy):
  - Test cắt theo dung lượng thập phân + SHA-256 + nối + mặc định giữ `.part` + phát hiện thiếu part (gap detection): **Pass**.
  - Test cắt theo số phần + phát hiện sai SHA-256 (không xóa `.part`) + xóa `.part` khi bật tùy chọn + edge case file rỗng / `count > size`: **Pass**.
  - Test streaming file 120 MB (`tracemalloc`): mức RAM đỉnh chỉ **8.02 MB** (< 20 MB, không phình theo dung lượng file): **Pass**.
  - Test hủy giữa chừng (`cancel_event`): dừng tức thì và dọn sạch 100% file tạm/dở dang: **Pass**.
  - Test Nén Thư mục Chế độ 1 (5 file `.zip` độc lập + 1 file quá khổ nén được + 1 file quá khổ không nén được tự cắt `.part_xxx` + thư mục rỗng + tên tiếng Việt UTF-8): giải nén + nối lại khớp 100%: **Pass**.
  - Test Nén Thư mục Chế độ 2 (1-pass stream `.zip.part_xxx` → nối lại → xác minh SHA-256 → giải nén): khớp 100% cây thư mục & nội dung: **Pass**.
- Test GUI `SplitFileApp` (dựng giao diện, chuyển qua 3 tab, đóng cửa sổ) và chạy thật `cmd.exe /c Run_Split_File.bat` + gửi `WM_CLOSE`: `ClosedSignal=True, ExitedCleanly=True, ExitCode=0`: **Pass**.
- *Lưu ý chưa tự chạy*: Chưa chạy trực tiếp trên file 28.27 GB `D:\Intramart_TaiLieuChiThiSX.zip` để tránh chiếm thêm ~28 GB ổ `D:` ngoài ý muốn; user có thể thử trực tiếp trên giao diện.

---

## 2026-11-23 — Sửa lỗi `merge_files` gán cứng đuôi `.pdf`

### Thay đổi đã thực hiện
- **`main.py` & `SplitFile.py`** (đồng bộ cùng logic):
  - Bỏ việc gán cứng `f"{base_name}.pdf"`; dùng `file_name.rsplit(".part_", 1)[0]` để khôi phục đúng tên và phần mở rộng gốc (tránh `abc.pdf.pdf`, giữ đúng mọi định dạng như `.zip`, `.xlsx`, `.tar.gz`, tên có sẵn `.part_`, tên tiếng Việt UTF-8 hoặc không có đuôi).
  - Lọc chặt chỉ nhận các file có hậu tố số sau `.part_` (`suffix.isdigit()`), tránh crash khi có file rác cùng tiền tố (VD `.part_backup`).
  - Nếu không tìm thấy file phần nào (`not part_files`), báo lỗi và dừng ngay — không ghi đè file rỗng lên file gốc.
  - Ghi file nối theo chunk 1 MB qua file tạm `.merging_tmp` rồi `os.replace` để tránh hỏng file nếu lỗi giữa chừng, sau đó mới xoá các file `.part_xxx`.

### Kết quả kiểm thử đã chạy
- `python -m py_compile` + đối chiếu nội dung `main.py` và `SplitFile.py`: **Pass**.
- Test đầy đủ 7 kịch bản trên cả `main` và `SplitFile` (dọn sạch thư mục tạm sau khi chạy): `abc.pdf`, `archive.tar.gz`, `my.part_v2.zip`, `README`, `Báo cáo tháng 11.xlsx` (kèm file mồi `.part_backup`), trường hợp không có `.part_xxx` (giữ nguyên file gốc), và trường hợp chọn trực tiếp tên file gốc khi đã có `.part_001..003`: **Pass 100%**.

---

## 2026-11-23 — Bổ sung khung auto-install chuẩn, thoát sạch Python/CMD và file `.bat` click-là-chạy

### Thay đổi đã thực hiện
- **`main.py` & `SplitFile.py`** (đồng bộ cùng logic; giữ nguyên file backup `main 10-09-2024.py`):
  - Bổ sung khung `python_auto_install` chuẩn (UTF-8 console an toàn cho cả `python` và `pythonw`, `REQUIRED_PACKAGES = {}` sẵn sàng mở rộng vì app hiện chỉ dùng thư viện chuẩn `tkinter` & `os`, auto-heal xung đột hoa/thường Windows, fallback `pycryptodomex`, hộp thoại lỗi bọc ngoặc kép chuẩn có nút copy + thoát mã `2`).
  - Đưa phần khởi tạo giao diện Tkinter vào `def main():` + `if __name__ == "__main__": main()`.
  - Gắn `WM_DELETE_WINDOW` gọi `root.quit()` + `root.destroy()`, xử lý `KeyboardInterrupt` và kết thúc bằng `sys.exit(0)` để đảm bảo thoát sạch tiến trình Python và cửa sổ CMD khi đóng app.
- **`Run_Split_File.bat`** (chuẩn CRLF):
  - Bật `chcp 65001 >nul`, chuyển thư mục `cd /d "%~dp0"`, tự dò `python` / `py -3` / `py` (bỏ qua stub Microsoft Store), dùng `goto :NO_PYTHON` tránh lỗi ngoặc `)` trong khối `if (...)`.
  - Tự đóng luôn cửa sổ CMD khi app thoát với mã `0` hoặc `2`; chỉ `pause` khi gặp lỗi crash bất thường.
- **`requirements.txt`**: Ghi chú dự án hiện chỉ dùng thư viện chuẩn Python, sẵn sàng điền thêm khi mở rộng.

### Kết quả kiểm thử đã chạy
- `python -m py_compile` cho `main.py` và `SplitFile.py`: **Pass**.
- Import `main` và `SplitFile` (không tự mở cửa sổ GUI khi import): **Pass**.
- Kiểm thử `split_by_count`, `split_by_size` và `merge_files` trên dữ liệu mẫu trong thư mục tạm (dọn sạch sau test): **Pass** — khớp nội dung byte-by-byte và xoá file `.part_*` sau khi nối.
- Mô phỏng thiếu thư viện + offline (`fake-pkg>=1.2.3`): lệnh trên hộp thoại được bọc ngoặc kép chuẩn (`"fake-pkg>=1.2.3"`) và thoát sạch với mã `2`: **Pass**.
- Chạy thật `cmd.exe /c Run_Split_File.bat` → cửa sổ `File Splitter & Merger` mở sau 0.64s → gửi `WM_CLOSE` → cả `python.exe` và `cmd.exe` thoát sạch sau 0.29s (mã `0`, kiểm tra `Win32_Process` không còn `python.exe` chạy ngầm): **Pass**.

### Ghi chú tồn đọng
- Chưa thay đổi logic `merge_files` hiện có (vẫn giữ nguyên `f"{base_name}.pdf"` theo code gốc của dự án).
