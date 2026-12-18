---
name: enterprise_intramart_automation
description: Automating and archiving enterprise web systems (Intramart, IIS/Java Servlet legacy portals, complex ERP) across browser extensions and Python offline pipelines: deep nested frames/iframes, IIS 8.5 HTTP/1.0 chunked fixes, 1-shot CDP session capture without Allow-popup spam, canonical single-copy document vaults (URL + SHA-256 dedup), moved-PDF resilience, smart incremental lifecycle sync, JSP phantom-link & ASCII sort traps, and zero-PowerShell EDR-safe in-process vault repair.
---

# Enterprise Intramart & Multi-Iframe Automation Guide

Hướng dẫn kiến trúc và kỹ thuật tự động hóa trình duyệt dành riêng cho các hệ thống doanh nghiệp (Enterprise Intranet, Intramart, ERP, Hệ thống trình ký) có cấu trúc bảo mật khắt khe và phân tầng phức tạp.

---

## 1. Thách Thức Kỹ Thuật Đặc Thù Của Hệ Thống ERP / Intramart

1. **Phân Tầng Đa Cấp Iframe Lồng Nhau (Nested Iframes)**:
   Nội dung nghiệp vụ không nằm ở `top window` mà nằm sâu trong 2-4 cấp `iframe` lồng nhau:
   `window` $\rightarrow$ `iframe#menu_frame` $\rightarrow$ `iframe#main_frame` $\rightarrow$ `iframe#content_frame`.
2. **Chính Sách Bảo Mật Khắt Khe (CSP - Content Security Policy)**:
   Chặn toàn bộ `eval()`, chặn chèn script inline (`<script>`), chặn giao tiếp cross-origin qua `postMessage` nếu không cùng domain.
3. **SPA / AJAX Re-rendering & Mất Tham Chiếu DOM (Stale Element Reference)**:
   Sau mỗi thao tác click duyệt, bảng dữ liệu bị reload toàn phần hoặc thay thế bằng DOM mới mà không đổi URL trang.
4. **Sự Kiện Chuột Phức Tạp (Synthetic Mouse Events)**:
   Hệ thống dùng các thư viện UI cũ (jQuery UI, YUI) hoặc hiện đại (React/Angular) lắng nghe chuỗi sự kiện `pointerdown` $\rightarrow$ `mousedown` $\rightarrow$ `mouseup` $\rightarrow$ `click`. Gọi đơn thuần `element.click()` thường không kích hoạt được logic nghiệp vụ.

---

## 2. Giải Pháp Duyệt Đa Tầng Iframe An Toàn

Trong Chrome/Edge Extension Manifest V3:

### Cấu hình `manifest.json`:
Bắt buộc bật `all_frames: true` và `match_about_blank: true` để Content Script tự động inject vào mọi frame:
```json
{
  "content_scripts": [
    {
      "matches": ["*://*.your-enterprise-domain.com/*"],
      "js": ["content_script.js"],
      "all_frames": true,
      "match_about_blank": true,
      "run_at": "document_idle"
    }
  ]
}
```

### Hàm Tìm Kiếm Xuyên Thấu Frame (Deep Frame Traversal):
Nếu Content Script chạy ở Top Window và cần tìm phần tử trong iframe cùng origin:
```javascript
function findInAllFrames(selector, currentDoc = document) {
  // Tìm ở document hiện tại
  const found = currentDoc.querySelector(selector);
  if (found) return found;

  // Đệ quy quét qua các frame con
  const iframes = currentDoc.querySelectorAll('iframe, frame');
  for (const iframe of iframes) {
    try {
      const frameDoc = iframe.contentDocument || iframe.contentWindow?.document;
      if (frameDoc) {
        const subFound = findInAllFrames(selector, frameDoc);
        if (subFound) return subFound;
      }
    } catch (e) {
      // Bỏ qua cross-origin iframe bị trình duyệt chặn
    }
  }
  return null;
}
```

---

## 3. Chuỗi Sự Kiện Giả Lập Chuẩn Xác (Full Synthetic Event Dispatch)

Không dùng `element.click()` đơn thuần. Hãy kích hoạt đầy đủ chuỗi sự kiện người dùng:

```javascript
function simulateUserClick(element) {
  if (!element) return false;
  
  element.scrollIntoView({ behavior: 'smooth', block: 'center' });
  
  const mouseEventInit = {
    bubbles: true,
    cancelable: true,
    view: window,
    buttons: 1
  };
  
  element.dispatchEvent(new PointerEvent('pointerdown', mouseEventInit));
  element.dispatchEvent(new MouseEvent('mousedown', mouseEventInit));
  element.dispatchEvent(new PointerEvent('pointerup', mouseEventInit));
  element.dispatchEvent(new MouseEvent('mouseup', mouseEventInit));
  element.dispatchEvent(new MouseEvent('click', mouseEventInit));
  
  return true;
}
```

---

## 4. Vòng Lặp Duyệt Hàng Loạt Tự Động (Continuous Batch Loop)

Để tự động duyệt danh sách công việc mà không làm crash trình duyệt:

1. **Tìm Nút Chọn Tất Cả (Select All Checkbox)** $\rightarrow$ Kích hoạt `simulateUserClick`.
2. **Kiểm tra trạng thái (State Validation)**: Đợi ít nhất 300ms để kiểm tra các checkbox con đã được check thật sự chưa.
3. **Click Nút Thực Hiện / Duyệt Nhanh (Process Continuously)**:
   - Ghi nhận số lượng bản ghi đang xử lý.
   - Thiết lập `MutationObserver` hoặc polling `setInterval` (mỗi 500ms) theo dõi sự xuất hiện của modal xác nhận hoặc thông báo kết thúc.
4. **Xác nhận Modal Popup Tự Động**: Bắt các dialog confirm bằng `[aria-modal="true"]` hoặc class modal đặc thù của Intramart, click nút "Đồng ý / OK".
5. **Giới hạn số vòng lặp tối đa (Max Iterations Guard)**: Luôn đặt cờ an toàn `max_rounds = 50` tránh rơi vào vòng lặp vô tận (Infinite Loop) khi server trả về lỗi.


---

## 5. Thu Thập Dữ Liệu Python Từ Máy Chủ Intramart / IIS 8.5 (HTTP/1.0 & Proxy Bypass)

1. **Khắc phục lỗi `InvalidChunkLength` trên IIS 8.5 + Java Servlet cũ (`EDPServlet` / `DOCServlet`)**:
   - Các servlet Java cũ đứng sau IIS 8.5 thường phát sinh chunked frame thừa `b'\r\n'` khiến `urllib3` / `requests` trên `HTTP/1.1` văng lỗi `InvalidChunkLength`.
   - Giải pháp chuẩn: Ép `http.client` dùng `HTTP/1.0` và **bắt buộc tắt proxy môi trường (`session.trust_env = False`)** để tránh biến môi trường `HTTP_PROXY` nội bộ định tuyến nhầm IP mạng LAN (`192.168.x.x`) gây lỗi `400 / ProxyError`:
   ```python
   import http.client
   import requests

   http.client.HTTPConnection._http_vsn = 10
   http.client.HTTPConnection._http_vsn_str = "HTTP/1.0"

   session = requests.Session()
   session.trust_env = False  # Bắt buộc để đi thẳng mạng LAN nội bộ
   ```
2. **Lấy phiên `JSESSIONID` qua `edge://inspect/#remote-debugging` không gây spam hộp thoại `Allow`**:
   - Trên Edge/Chrome hiện đại (136+), mỗi kết nối CDP WebSocket mới tới `DevToolsActivePort` (`ws://127.0.0.1:9222/devtools/browser/<uuid>`) đều bật 1 hộp thoại hỏi `Allow` trên màn hình người dùng.
   - **Quy tắc bắt buộc**: Chỉ mở **đúng 1 kết nối CDP duy nhất**, đọc `Network.getCookies` vào bộ nhớ/biến môi trường tạm (tuyệt đối không lưu cứng vào source code), đóng CDP vĩnh viễn và thực hiện 100% request tiếp theo qua `HTTP/1.0` `requests.Session`.
3. **Vượt qua trang phân trang JSP lỗi 0-byte**:
   - Khi một trang phân trang cụ thể trên Intramart bị lỗi render trả về `0 bytes`, dùng tìm kiếm thu hẹp theo tiền tố mã (`prefix filtering`, ví dụ `edtDirectiveCode`) để lấy đủ bản ghi mà không bị kẹt ở số trang hỏng.

---

## 6. Kiến Trúc Kho Lưu Trữ Offline Đơn Bản (`Canonical Single-Copy Vault`) & Khử Trùng 2 Tầng

Khi tải hàng chục nghìn bản vẽ/tài liệu đính kèm (`.pdf`, `.xlsb`, `.xlsm`, `.xlsx`) dùng chung giữa nhiều mã hàng và nhiều phân hệ:

1. **Không rải bản sao hoặc hardlink vào hàng vạn thư mục mã hàng**:
   - Hardlink NTFS bị bung thành file thật khi nén ZIP hoặc copy sang ổ khác/USB, làm phình dung lượng gấp 3–5 lần.
   - Thay vào đó, lưu **mỗi tệp vật lý duy nhất 1 lần** tại `shared_files/<Nhom_Tai_Lieu>/<Ten_File_Chuan>` kèm bảng `canonical_files` trong SQLite.
2. **Khử trùng lặp 2 tầng + Xử lý xung đột chữ hoa/thường NTFS**:
   - **Tầng 1 (URL chuẩn hóa)**: Trùng URL gốc $\rightarrow$ ánh xạ thẳng `canonical_uid` (`0` request mạng, `0` file mới).
   - **Tầng 2 (`(size_bytes, SHA-256)`)**: Khác URL nhưng trùng 100% nội dung nhị phân $\rightarrow$ gộp chung về 1 file vật lý duy nhất trong `shared_files/`.
   - Kiểm tra phân biệt chữ hoa/thường trên Windows NTFS (`case-collision`) để không ghi đè nhầm 2 file khác nội dung chỉ khác hoa/thường.
3. **Tối ưu hiệu năng Resume & Truy vấn SQLite**:
   - Luôn đánh index `(part_key, status)` và `(source_url)` trên bảng `attachments`; khi `--mode resume`, sắp xếp `ORDER BY status='pending' DESC` để xử lý ngay nhóm `pending`, bỏ `HEAD` thừa trước `GET` cho tệp mới, và chỉ flush checkpoint JSON dạng nén (`separators=(',', ':')`) mỗi `250–500` mục.

---

## 7. Chịu Lỗi Khi Di Chuyển PDF & Cập Nhật Vòng Đời Thông Minh (`Moved-PDF Resilience & Smart Lifecycle Sync`)

1. **Tách bạch `ever_downloaded` (lịch sử đã tải) và `on_disk_now` (hiện diện vật lý)**:
   - Nếu người dùng di chuyển thư mục PDF nặng sang ổ lưu trữ rời để giải phóng dung lượng máy, ứng dụng tra cứu vẫn hiển thị **100% metadata, thông số kỹ thuật, BOM, thiết bị và liên kết chéo** từ SQLite (chỉ gắn nhãn `[Đã tải (đã di chuyển tệp)]` hoặc cho trỏ thư mục phụ `alt_files_dir`, không bao giờ crash).
2. **3 chế độ Cập nhật chủ động kèm Sổ cái `downloaded_files_ledger.csv`**:
   - **`new_only` (Mặc định)**: Chỉ thêm mã mới & tải tệp chưa từng có (`ever_downloaded = 0` — không tự tải lại các PDF cũ đã được người dùng di chuyển đi), đồng thời **đồng bộ tình trạng hiệu lực của mã cũ** (`Có KHSX` $\leftrightarrow$ `Không KHSX`, `Đang sử dụng` $\rightarrow$ `Đã hủy / Không còn sử dụng`) khớp với website.
   - **`selective`**: Hiển thị bảng sổ cái tệp đã tải / đã di chuyển để người dùng tích chọn tải lại đúng những tệp cần thiết.
   - **`force_all`**: Tải lại toàn bộ (mỗi `canonical_uid` vẫn chỉ tải đúng 1 lần vào `shared_files/`).

---

## 8. Bẫy Dữ Liệu Thực Tế Trên Intramart JSP / OpenPyXL / Thứ Tự ASCII & Chuẩn Hóa Offline Không Cần PowerShell

1. **Lọc liên kết ảo do lỗi ghép chuỗi JSP (`null*`, placeholder `-` `REV .pdf`, thẻ `<a>   </a>` rỗng)**:
   - Các trang JSP cũ trên Intramart khi thiếu biến đường dẫn thường render `<a href="null10-ABAAA-A REV .pdf">-</a>` (`http://vdm-intramart/imart/null...` $\rightarrow$ `404`), hoặc gắn link placeholder chờ công nhận `<a href=".../CHO CONG NHAN/10-ABAAA-A REV .pdf">-</a>`, hoặc thẻ `<a>   </a>` chỉ chứa khoảng trắng trỏ về thư mục gốc.
   - **Quy tắc parser bắt buộc**: Loại bỏ ngay từ đầu mọi `href` bắt đầu bằng `null`, kết thúc bằng `/imart/null*`, `/.pdf`, `/imart/1`, các link có `label in ("", "-")` trỏ tới `* REV .pdf` rỗng (chưa có số revision đứng sau `REV`), và thẻ `<a>` không có text/icon hiển thị thực.
2. **Bẫy sắp xếp ASCII `' '` (`0x20`) < `'.'` (`0x2E`) và Ưu tiên Revision Đang Sử Dụng**:
   - Nếu sắp xếp đính kèm bằng `ORDER BY original_filename ASC`, chuỗi `"10-ABAAA-A REV .pdf"` (dấu cách `0x20`, lỗi `404`) sẽ luôn xếp **trước** `"10-ABAAA-A.pdf"` (dấu chấm `0x2E`, tệp chính `200 OK`), khiến `attachments[0]` mở nhầm tệp lỗi.
   - **Quy tắc truy vấn UI**: Luôn sắp xếp đính kèm theo `CASE WHEN download_status = 'ok' AND local_relpath != '' THEN 0 ELSE 1 END ASC`, ưu tiên tệp chính không chứa `REV ` / `CHO CONG NHAN`, và khi tra cứu / nhảy liên kết chéo từ BOM sang Bản vẽ linh kiện phải sắp xếp `(file_exists DESC, is_active DESC)` kèm chuẩn hóa mã BOM viết liền không gạch nối (`98BZU` $\rightarrow$ `98-BZU`, `10JFAAAA11` $\rightarrow$ `10-JFAAA-A`).
3. **Các bẫy ký tự & HTML đặc thù khác trên Intramart / IIS**:
   - **Dấu `?` nằm trong tên tệp tĩnh trên File Server (`192.168.x.x` / `/TLCTSX/`)**: Mã hóa dấu `?` trong phần tên tệp tĩnh thành `%3F` **trước** khi gọi `urllib.parse.urlsplit()`, nếu không phần mở rộng `.pdf` sau dấu `?` sẽ bị cắt nhầm thành query string gây `HTTP 404`.
   - **Cột `Tình trạng` bị bọc trong HTML comment (`<!-- ... Đang sử dụng / Đã hủy ... -->`)**: Khi `td.get_text(strip=True)` rỗng bất thường ở bảng có cột ẩn, kiểm tra thêm `bs4.Comment` bên trong `<tr>` để khôi phục đúng trạng thái vòng đời, đồng thời loại bỏ dòng thông báo rỗng `"Không tìm thấy dữ liệu"` và đuôi JS `, resultNum=\d+`.
   - **Đếm dòng `.xlsx` xuất từ Java Servlet bằng `openpyxl` (`read_only=True`)**: Nhiều servlet xuất `.xlsx` ghi cứng header `<dimension ref="A1"/>` khiến `openpyxl` đọc `read_only=True` dừng ở 1 ô (`0` dòng dữ liệu). Bắt buộc gọi `ws.reset_dimensions()` trước `ws.iter_rows(values_only=True)`.
   - **Khóa chính `bom_uid` cho bảng BOM đa dòng**: Không chỉ băm `(motor_code, comp_code, stt)` — phải đưa thêm `(mtr_desc, comp_name, customer_name)` và chỉ số thứ tự trùng lặp xác định (`dup#<n>`) để không ghi đè mất hàng nghìn dòng BOM hợp lệ có cùng cặp `(motor, linh kiện)` cho nhiều khách hàng/cấu hình.
4. **Chuẩn hóa DB & Tự kiểm chứng `py_compile` In-Process trên máy doanh nghiệp có EDR chặn `powershell.exe`**:
   - Trên máy trạm doanh nghiệp cài Trend Micro / CrowdStrike Behavior Monitoring chặn tiến trình con `powershell.exe` / `cmd.exe`, tích hợp trực tiếp module chuẩn hóa SQLite (`sqlite3.Connection.backup()` + sửa in-place bảo toàn `record_uid` và `shared_files/` + `py_compile.compile(..., doraise=True)`) ngay trong giao diện Python Desktop (`Tkinter`/`CustomTkinter`) với nút 1-click chạy nền `threading.Thread` thuần Python (`0` subprocess shell).
