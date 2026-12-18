# Quy Tắc An Toàn Terminal / CMD Trên Máy Có Antivirus / EDR (Trend Micro, Apex One...)

Áp dụng khi làm việc trên máy tính Windows có cài đặt phần mềm bảo vệ doanh nghiệp (như Trend Micro, Apex One, CrowdStrike, SentinelOne, Symantec...) nhằm tránh bị cơ chế Behavior Monitoring / Anti-Malware chặn nhầm hoặc báo cảnh báo giả như virus.

---

## 1. Nhận Diện Môi Trường Antivirus / EDR Nhẹ Nhàng

- Chỉ kiểm tra nhẹ nhàng bằng lệnh kiểm tra thư mục đơn giản, không xâm lấn:
  ```powershell
  Test-Path "C:\Program Files\Trend Micro"; Test-Path "C:\Program Files (x86)\Trend Micro"
  ```
- **Tuyệt đối KHÔNG** chạy `wmic`, `sc query`, `tasklist` để dò tiến trình/dịch vụ bảo mật hoặc đọc Registry cấu hình Antivirus.
- Khi phát hiện có cài Trend Micro / EDR (hoặc đang làm việc trên máy công ty) → **bắt buộc** kích hoạt chế độ **EDR-Safe Simple Commands** cho toàn bộ các bước sau.

---

## 2. Nguyên Tắc Viết Lệnh Terminal / CMD / PowerShell Ngắn, Phẳng, Đơn Giản

- Chỉ chạy **lệnh đơn, ngắn gọn, rõ ràng, một mục đích**, ví dụ:
  - `Get-ChildItem`, `Test-Path`, `git status`, `git diff`
  - `python -m py_compile app.py`
  - `python -X utf8 test_script.py`
- **Ưu tiên dùng các tool sẵn có** (`read_file`, `edit_file`, `write_file`) để đọc, sửa và tạo file thay vì viết lệnh shell đọc/ghi hàng loạt qua terminal.

---

## 3. Các Hành Vi BỊ CẤM Vì Dễ Kích Hoạt Cảnh Báo Giả (Behavior Monitoring / LOLBin)

1. **Cấm lồng nhiều tầng shell / tiến trình**:
   - Không chạy `cmd /c "powershell -c \"python -c ...\""`.
   - Không để script Python gọi lồng `cmd.exe /c` hay `powershell.exe` để thực thi chuỗi lệnh dài.
2. **Cấm bơm script dài inline qua terminal**:
   - Không dùng `python -c "<nhiều dòng>"` hay pipe heredoc `@'...'@ | python -`.
   - Không dùng `powershell -EncodedCommand`, chuỗi Base64 thực thi, `Invoke-Expression` (`IEX`), `DownloadString`.
3. **Cấm gọi Win32 API nhạy cảm trong script test tự động**:
   - Không dùng `ctypes.windll.user32` (`EnumWindows`, `PostMessageW`, `SendMessage`, `OpenProcess`, hook cửa sổ/tiến trình) để tự động điều khiển/đóng cửa sổ của tiến trình khác.
4. **Cấm chạy script/launcher từ thư mục tạm hệ thống**:
   - Không điều hướng làm việc vào `C:\Windows\Temp` hoặc `%TEMP%` để gọi `cmd.exe /c ...` chạy file `.bat` / `.exe`.

---

## 4. Cách Thay Thế An Toàn Khi Cần Chạy Logic Hoặc Kiểm Thử

- **Tách ra file `.py` tường minh**: Khi cần chạy kiểm thử nhiều bước, dùng `write_file` tạo một file `.py` sạch ngay trong thư mục dự án (hoặc thư mục scratch), chạy bằng một lệnh ngắn duy nhất `python -X utf8 ten_file_test.py`, rồi xóa file tạm sau khi hoàn tất.
- **Xử lý in-process bằng Python chuẩn**: Thao tác file/thư mục/JSON/CRLF trực tiếp bằng thư viện chuẩn Python (`os`, `pathlib`, `json`, `shutil`) thay vì gọi ra `powershell` hay `cmd`.
- **Với ứng dụng Desktop GUI hoặc file `.bat`**: Agent tự kiểm chứng phần tĩnh & logic (`python -m py_compile`, unit test lõi thuần Python, kiểm tra định dạng CRLF/ASCII của `.bat`). Thao tác mở/đóng cửa sổ GUI thực tế qua `.bat` phải báo rõ để người dùng tự click kiểm tra trực tiếp trên máy.

---

## 5. Nguyên Tắc Minh Bạch Khi Bị Chặn

- Nếu một lệnh hợp lệ bị Trend Micro / EDR hoặc chính sách hệ thống chặn, **dừng ngay**, báo cáo trung thực lỗi bị chặn cho người dùng — tuyệt đối không tìm cách vòng tránh, mã hóa che giấu lệnh hay thay đổi cơ chế bảo vệ.
