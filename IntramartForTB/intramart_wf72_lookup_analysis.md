# Phân tích Read-Only Giao diện Tra cứu & Xuất dữ liệu Intramart (`TRA CỨU THÔNG TIN ĐƠN (WF 7.2)`)

> **Phạm vi & Nguyên tắc thực hiện:** Tài liệu này là báo cáo phân tích **chỉ đọc (strictly read-only)** dựa trên mã HTML frameset `main.jssps` và bản tóm tắt DevTools (`EDPServlet?action=5003&isSearch=1`) đã được cung cấp. Không có bất kỳ request mạng nào được gửi tới `vdm-intramart`, không có mã thực thi hay công cụ nào được tạo, và tài liệu **không** đề xuất bất kỳ hành vi làm phát sinh lỗi, thay đổi dữ liệu, giả mạo phiên đăng nhập hay vượt quyền kiểm soát truy cập (RBAC/ACL) của máy chủ.

---

## 1. Tóm tắt điều hành (Executive Summary)

### Tại sao kết quả hiện chỉ hiển thị bộ môn `312`?
Dựa trên dữ kiện quan sát được, ngay cả khi hai ô lọc **`Bộ môn phát hành`** và **`Bộ môn xử lý`** đều đang chọn **`Tất cả`**, danh sách kết quả trả về từ `POST http://vdm-intramart/imart/EDPServlet?action=5003&isSearch=1` chỉ hiển thị các mã đơn chứa `-312-` (`NS-PN-312-2409-001`, `NS-NV-312-2409-002`, `NS-CM-312-2409-005`, ...). Có **3 nhóm nguyên nhân kỹ thuật khả dĩ** (cần xác minh bằng dữ liệu DevTools bổ sung):

1. **Phân quyền theo người dùng / bộ môn ở phía máy chủ (Server-side RBAC / Org Scoping — Giả thuyết chính):** Mọi request tới `EDPServlet` đều mang cookie phiên `JSESSIONID` và định danh `im_user_id=bao12953`. Trong các servlet nghiệp vụ tùy biến của Intramart, giá trị `Tất cả` trên giao diện thường có nghĩa là *"tất cả bộ môn nằm trong phạm vi được cấp quyền của tài khoản hiện tại"* (hoặc không lọc thêm ở client), chứ không tự động mở quyền xem toàn bộ bộ môn của công ty. Nếu backend giới hạn tài khoản `bao12953` chỉ thuộc/quản lý bộ môn `312`, máy chủ sẽ luôn ràng buộc điều kiện `dept = 312` (hoặc danh sách đơn liên quan tới `bao12953` / bộ môn `312`) khi truy vấn cơ sở dữ liệu.
2. **Tham số ẩn hoặc giá trị mặc định trong gói `POST` 248 bytes & tương tác của `Bộ môn chủ quản / Loại đơn`:** Gói tin gửi đi có `Content-Length: 248` (`application/x-www-form-urlencoded`). Có khả năng trong `<form>` tồn tại các `<input type="hidden">`, mã bộ môn mặc định được gán sẵn, hoặc việc để **`Bộ môn chủ quản / Loại đơn`** ở trạng thái `---Chọn---` khiến servlet tự rơi về bộ môn mặc định gắn với phiên làm việc (`312`).
3. **Bộ lọc đang kích hoạt (`Trạng thái = Chưa hoàn tất`) & phân trang / sắp xếp (Pagination / Sorting):** Nếu tại thời điểm tra cứu chỉ có bộ môn `312` có đơn ở trạng thái `Chưa hoàn tất`, hoặc kết quả được sắp xếp theo mã đơn / bộ môn và chỉ trang đầu tiên đang hiển thị trong vùng xem, các bộ môn khác có thể nằm ở trạng thái khác (ví dụ `Đã hoàn tất` / `Tất cả`) hoặc nằm ở các trang tiếp theo.

### Có thể tra cứu hoặc xuất Excel (`Xuất Excel`) các bộ môn khác một cách hợp lệ không?
- **Trường hợp A — Tài khoản ĐƯỢC CẤP QUYỀN xem nhiều bộ môn:** Nếu kết quả bị thu hẹp chỉ do bộ lọc mặc định (`Trạng thái = Chưa hoàn tất`, `Bộ môn chủ quản / Loại đơn = ---Chọn---`) hoặc do phân trang, người dùng có thể kiểm tra danh sách `<option>` thực tế trong các dropdown bên trong frame `IM_MAIN`, điều chỉnh bộ lọc hợp lệ trên giao diện (ví dụ đổi `Trạng thái`, chọn cụ thể `Bộ môn chủ quản / Loại đơn`, hoặc chuyển trang), sau đó bấm **`Tìm kiếm`** hoặc **`Xuất Excel`** bình thường.
- **Trường hợp B — Máy chủ GIỚI HẠN QUYỀN theo tài khoản `bao12953`:** Nếu backend ACL chỉ cấp quyền cho tài khoản `bao12953` đối với bộ môn `312`, cả **`Tìm kiếm`** lẫn **`Xuất Excel`** đều bị ràng buộc bởi cùng chính sách phân quyền trên `EDPServlet`. Khi đó, **không thể và không được phép** lấy dữ liệu bộ môn khác từ phía client; con đường hợp lệ duy nhất là gửi yêu cầu cấp bổ sung quyền xem/tra cứu liên bộ môn tới quản trị viên hệ thống Intramart.

### Giới hạn bằng chứng hiện tại (Evidence Boundaries)
- Công cụ `chrome_devtools` MCP **không khả dụng / chưa kết nối** trong môi trường phân tích này.
- Dữ liệu hiện có chỉ gồm: (1) mã HTML khung ngoài `main.jssps`, và (2) bản tóm tắt Headers + Preview của một request `POST EDPServlet?action=5003&isSearch=1`.
- **Chưa có** phần `Form Data / Payload` chi tiết (248 bytes), **chưa có** HTML/JavaScript bên trong frame `IM_MAIN` (nơi chứa biểu mẫu WF 7.2, các thẻ `<select>`/`<option>`, `<input type="hidden">`, và hàm xử lý nút `Tìm kiếm` / `Xuất Excel`), và **chưa có** bản ghi request mạng của nút `Xuất Excel`. Do đó, mọi kết luận về nội dung payload, danh sách `<option>` và endpoint xuất Excel đều được gắn nhãn rõ ràng là **`[HYPOTHESIS - NEEDS DEVTOOLS CHECK]`**.

---

## 2. Kiểm kê bằng chứng: Dữ kiện quan sát trực tiếp vs. Giả thuyết (Evidence Inventory)

Mọi nhận định kỹ thuật dưới đây được tách bạch nghiêm ngặt thành hai nhóm:
- **`[OBSERVED FACT]`**: Quan sát trực tiếp từ mã HTML `main.jssps` và bản tóm tắt DevTools được cung cấp.
- **`[HYPOTHESIS - NEEDS DEVTOOLS CHECK]`**: Suy luận kỹ thuật hợp lý dựa trên kiến trúc Intramart / servlet Java nhưng cần kiểm tra trực tiếp trong DevTools để xác nhận.

### 2.1. Lớp khung ngoài `main.jssps` (`User main screen`)

| Hạng mục | Phân loại | Nội dung chi tiết |
| :--- | :--- | :--- |
| Tiêu đề & Host | `[OBSERVED FACT]` | Tài liệu gốc `main.jssps` có `<title>User main screen</title>`, nạp favicon tại `http://vdm-intramart/imart/favicon.ico`. |
| Cấu trúc `<frameset>` nhiều tầng | `[OBSERVED FACT]` | `main.jssps` dựng bố cục portal bằng các `<frameset>` và `<FRAME>` lồng nhau:<br>- Hàng trên (`94px`): `IM_TOP` (`id="header"`, `scrolling="No"`, `noresize`).<br>- Hàng dưới chia 3 cột (`cols="202,*,30"`, `id="menuFrame"`):<br>&nbsp;&nbsp;• Cột trái (`202px`, `rows="23,*"`): `IM_MENU_TOP` ở trên; bên dưới chia 2 cột (`cols="20,*"`) gồm `IM_MENU_LEFT` và `IM_MENU`.<br>&nbsp;&nbsp;• Cột giữa (`*`, `rows="0,*"`, `id="topBarFrame"`): `IM_MYMENU_TOP` (chiều cao `0`) và **`IM_MAIN`** (`src="http://vdm-intramart/imart/dt"`, `scrolling="auto"`, `frameborder="no"`).<br>&nbsp;&nbsp;• Cột phải (`30px`): `IM_MAIN_RIGHT` (`noresize`, `scrolling="No"`). |
| Quy ước URL của Intramart | `[OBSERVED FACT]` | Các URL `.jssps` sử dụng ký hiệu mã hóa đường dẫn đặc trưng của Intramart: `(2f)` đại diện cho dấu `/` và `(5f)` đại diện cho dấu `_` (ví dụ `system(2f)security(2f)user(2f)600(2f)standard(5f)menu(5f)frame.jssps`), kèm các tham số định tuyến/trạng thái như `im_mark=...` và `im_from=system(2f)security(2f)user(2f)600(2f)main`. |
| Phạm vi chức năng của `main.jssps` | `[OBSERVED FACT]` | `main.jssps` **chỉ là lớp vỏ khung giao diện (portal shell/frameset)**. Bên trong mã nguồn `main.jssps` hoàn toàn **không** có bất kỳ trường tìm kiếm HR nào, **không** có URL `EDPServlet`, và **không** có mã JavaScript xử lý `Tìm kiếm` hay `Xuất Excel`. |
| Vai trò điều hướng tới `EDPServlet` | `[HYPOTHESIS - NEEDS DEVTOOLS CHECK]` | Vì `IM_MAIN` khởi tạo với `src="http://vdm-intramart/imart/dt"`, trang tra cứu WF 7.2 (`EDPServlet?action=5003&isSearch=1`) nhiều khả năng được mở bên trong frame `IM_MAIN` (hoặc một iframe con bên trong `/imart/dt`) khi người dùng chọn mục menu từ `IM_MENU` hoặc từ cổng `/imart/dt`. Cần kiểm tra cây DOM của `IM_MAIN` trong tab `Elements` để xác nhận chính xác frame nào đang chứa form WF 7.2. |

### 2.2. Lớp nghiệp vụ `IM_MAIN` (`/imart/dt`) và `EDPServlet?action=5003&isSearch=1`

| Hạng mục | Phân loại | Nội dung chi tiết |
| :--- | :--- | :--- |
| Endpoint & HTTP Method | `[OBSERVED FACT]` | Request tra cứu được ghi nhận là:<br>`POST http://vdm-intramart/imart/EDPServlet?action=5003&isSearch=1`<br>Mã trạng thái trả về: **`200 OK`**, máy chủ đích **`192.168.40.58:80`**. |
| Định dạng & kích thước Payload | `[OBSERVED FACT]` | `Content-Type: application/x-www-form-urlencoded`<br>`Content-Length: 248` (tức toàn bộ dữ liệu biểu mẫu gửi lên có tổng độ dài đúng 248 bytes sau khi URL-encode). |
| Ngữ cảnh phiên & định danh người dùng trong Cookies | `[OBSERVED FACT]` | Các cookie được gửi kèm request gồm:<br>- `im_user_id=bao12953`<br>- `jp.co.intra_mart.session.cookie=|user|pc|en|UTF-8|default|bao12953|blue|/imart/default.portal|`<br>- `JSESSIONID=abcv1GZrxEOcL422V5-iA` |
| Cảnh báo bảo mật về `JSESSIONID` | `[OBSERVED FACT]` | `JSESSIONID` là khóa xác thực phiên đang hoạt động của tài khoản `bao12953` trên máy chủ ứng dụng Java/Intramart. Giá trị này cần được coi là thông tin nhạy cảm: **không** chia sẻ công khai, **không** sao chép ra công cụ bên ngoài trình duyệt của chính người dùng, và **không** dùng để dựng lại request ngoài phiên trình duyệt bình thường. |
| Cấu trúc giao diện Preview ("TRA CỨU THÔNG TIN ĐƠN (WF 7.2)") | `[OBSERVED FACT]` | Trang phản hồi hiển thị tiêu đề **`TRA CỨU THÔNG TIN ĐƠN (WF 7.2)`** với 10 trường lọc:<br>1. `Bộ môn chủ quản / Loại đơn`: đang chọn `---Chọn---`<br>2. `Trạng thái`: đang chọn `Chưa hoàn tất`<br>3. `Người phát hành`<br>4. `Bộ môn phát hành`: đang chọn `Tất cả`<br>5. `Ngày PH`<br>6. `Tiêu đề`<br>7. `Application No.`<br>8. `Số quản lý`<br>9. `Đảm trách`<br>10. `Bộ môn xử lý`: đang chọn `Tất cả`<br>Cùng 3 nút thao tác: **`Tìm kiếm`**, **`Xuất Excel`**, **`Làm mới`**. |
| Dữ liệu kết quả quan sát được | `[OBSERVED FACT]` | Danh sách kết quả hiển thị các mã đơn như `NS-PN-312-2409-001`, `NS-NV-312-2409-002`, `NS-CM-312-2409-005`, v.v. Tất cả các mã được liệt kê đều chứa phân đoạn `-312-`. |
| Nội dung 248 bytes Form Data & mã nguồn `IM_MAIN` | `[HYPOTHESIS - NEEDS DEVTOOLS CHECK]` | Tên tham số (`name=...`), giá trị thực tế của các `<option>` (ví dụ `Tất cả` mang giá trị `""`, `"ALL"`, `"0"`, hay một mã bộ môn?), có `<input type="hidden">` nào đang mang `312` hay không, và `Xuất Excel` gọi endpoint nào — tất cả **chưa quan sát trực tiếp được** do chưa có capture tab `Payload` và mã nguồn HTML/JS của `IM_MAIN`. |

---

## 3. Phân tích nguyên nhân gốc rễ: Vì sao chỉ thấy bộ môn `312` & Cơ chế đối với các bộ môn khác

### 3.1. Phân tách ranh giới: Giao diện (`IM_MAIN`) vs. Máy chủ (`EDPServlet`)

- **`[OBSERVED FACT]`** `main.jssps` chỉ dựng khung trang, đặt `IM_MAIN` trỏ tới `/imart/dt`. Toàn bộ màn hình `"TRA CỨU THÔNG TIN ĐƠN (WF 7.2)"` và request `POST EDPServlet?action=5003&isSearch=1` vận hành bên trong vùng nội dung chính (`IM_MAIN` hoặc frame con của nó).
- **`[OBSERVED FACT]`** Với `Content-Type: application/x-www-form-urlencoded`, trình duyệt gửi dữ liệu biểu mẫu qua `POST` tới servlet `EDPServlet` kèm tham số query `action=5003&isSearch=1` và toàn bộ cookie phiên (`JSESSIONID`, `im_user_id=bao12953`, `jp.co.intra_mart.session.cookie`).
- **`[HYPOTHESIS - NEEDS DEVTOOLS CHECK]`** `EDPServlet` nhiều khả năng là một custom Java HttpServlet (thuộc module EDP/WF 7.2 nội bộ) xử lý nhiều nghiệp vụ thông qua tham số `action=...` (trong đó `action=5003` là màn hình/truy vấn tra cứu đơn WF 7.2 và `isSearch=1` đánh dấu lượt bấm **`Tìm kiếm`** thay vì chỉ mở form trống ban đầu).

### 3.2. Ba nhóm nguyên nhân khiến kết quả chỉ có bộ môn `312`

#### Nguyên nhân 1 (Khả năng cao nhất): Giới hạn phân quyền theo User / Bộ môn phía máy chủ (Server-side RBAC / Org Scoping)
- **`[OBSERVED FACT]`** Mọi request tới `EDPServlet` đều mang định danh phiên `JSESSIONID` và `im_user_id=bao12953`.
- **`[HYPOTHESIS - NEEDS DEVTOOLS CHECK]`** Trong hệ thống Intramart doanh nghiệp, việc hiển thị tùy chọn **`Tất cả`** ở **`Bộ môn phát hành`** và **`Bộ môn xử lý`** thường chỉ mang ý nghĩa **không áp thêm bộ lọc phụ ở tầng giao diện** (ví dụ gửi giá trị rỗng `""` hoặc `"ALL"`). Ở tầng máy chủ, `EDPServlet` lấy thông tin người dùng từ `JSESSIONID` / session Intramart của `bao12953`, tra cứu vai trò (role) và cơ cấu tổ chức (department/organization scope), rồi tự động chèn điều kiện lọc phía SQL/ACL (ví dụ: chỉ trả về các đơn thuộc bộ môn `312`, hoặc các đơn mà `bao12953` là người phát hành / người xử lý / người được phân quyền theo dõi tại bộ môn `312`).
- **Hệ quả:** Dù người dùng chọn `Tất cả` trên UI, `Tất cả` thực chất là *"tất cả trong phạm vi bộ môn được phép xem (`312`)"*.

#### Nguyên nhân 2: Tham số ẩn / Giá trị mặc định trong payload 248 bytes & trường `Bộ môn chủ quản / Loại đơn`
- **`[OBSERVED FACT]`** Gói `POST` gửi đi dài đúng **`248` bytes** với các trường trên form đang để trống nhiều ô (`Người phát hành`, `Ngày PH`, `Tiêu đề`, `Application No.`, `Số quản lý`, `Đảm trách`), **`Bộ môn chủ quản / Loại đơn`** ở trạng thái **`---Chọn---`**, **`Trạng thái`** ở **`Chưa hoàn tất`**, và hai ô bộ môn ở **`Tất cả`**.
- **`[HYPOTHESIS - NEEDS DEVTOOLS CHECK]`** Một payload `x-www-form-urlencoded` dài 248 bytes cho 10 trường trên form là khá khớp với việc gửi ~10–14 cặp `key=value` ngắn (bao gồm một vài trường không hiển thị trên UI). Có hai khả năng cần kiểm tra trực tiếp trong Form Data:
  1. Có `<input type="hidden">` (hoặc tham số JS gắn thêm khi submit) cố định mã bộ môn `312` hoặc tham số phạm vi mặc định của user.
  2. Giá trị `Tất cả` trong `<select>` thực chất chỉ gồm một tùy chọn hạn chế hoặc servlet quy ước khi `Bộ môn chủ quản / Loại đơn` = `---Chọn---` (chưa chọn loại đơn / bộ môn chủ quản cụ thể) thì mặc định lọc theo bộ môn gốc của nhân viên đăng nhập (`312`).

#### Nguyên nhân 3: Tác động của bộ lọc `Trạng thái = Chưa hoàn tất`, Phân trang (Pagination) & Sắp xếp (Sorting)
- **`[OBSERVED FACT]`** Trường **`Trạng thái`** đang được đặt là **`Chưa hoàn tất`**, không phải `Tất cả`. Các mã đơn quan sát thấy trong Preview đều là `NS-*-312-2409-...`.
- **`[HYPOTHESIS - NEEDS DEVTOOLS CHECK]`** Ngay cả khi tài khoản `bao12953` có quyền xem nhiều bộ môn hơn `312`, vẫn có thể xảy ra các tình huống sau:
  - Ở thời điểm chụp màn hình, các bộ môn khác không có đơn nào đang ở trạng thái **`Chưa hoàn tất`** (trong khi có đơn ở trạng thái đã duyệt / đã hoàn tất / hủy).
  - Kết quả trả về được **sắp xếp** theo mã bộ môn hoặc mã đơn và **phân trang** (ví dụ 20 hoặc 50 dòng/trang), khiến toàn bộ trang 1 hiện thị toàn mã `-312-`, còn các bộ môn có mã lớn hơn nằm ở trang 2 trở đi hoặc phía dưới vùng cuộn của bảng kết quả.

### 3.3. Quan hệ giữa Tra cứu (`Tìm kiếm`) và Xuất file (`Xuất Excel`) — Bộ lọc Client vs. Phân quyền Server

| Khía cạnh | Cơ chế phía Client (Trình duyệt / `IM_MAIN`) | Cơ chế phía Server (`EDPServlet`) |
| :--- | :--- | :--- |
| **Tra cứu (`Tìm kiếm`)** | `[OBSERVED FACT]` Gửi `POST EDPServlet?action=5003&isSearch=1` với body `application/x-www-form-urlencoded` (248 bytes).<br>`[HYPOTHESIS - NEEDS DEVTOOLS CHECK]` Gom giá trị các `<select>` / `<input>` trong `<form>` (cả hiện và ẩn) để render bảng HTML kết quả. | `[HYPOTHESIS - NEEDS DEVTOOLS CHECK]` Xác thực phiên qua `JSESSIONID` (`bao12953`), kiểm tra quyền hạn/phạm vi bộ môn trên server, kết hợp điều kiện lọc từ payload để truy vấn DB và trả về HTML danh sách đơn. |
| **Xuất file (`Xuất Excel`)** | `[HYPOTHESIS - NEEDS DEVTOOLS CHECK]` Nút `Xuất Excel` thường gọi một hàm JS đặt lại tham số/action trên `<form>` (ví dụ đổi `action=...` sang mã action export của `EDPServlet`, hoặc thêm cờ export như `&isExport=1`) rồi submit `POST`/`GET` với đúng các bộ lọc đang chọn trên UI. | `[HYPOTHESIS - NEEDS DEVTOOLS CHECK]` Máy chủ áp dụng **cùng logic phân quyền & truy vấn** như khi `Tìm kiếm`, chỉ khác định dạng phản hồi (`Content-Type: application/vnd.ms-excel` hoặc `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`, kèm `Content-Disposition: attachment`). |

### 3.4. Khả năng tra cứu / xuất dữ liệu các bộ môn khác một cách hợp lệ

1. **Khi nào CÓ THỂ tra cứu / xuất bộ môn khác trực tiếp trên giao diện hiện tại?**
   - `[HYPOTHESIS - NEEDS DEVTOOLS CHECK]` Nếu kiểm tra HTML của `IM_MAIN` cho thấy dropdown **`Bộ môn phát hành`**, **`Bộ môn xử lý`**, hoặc **`Bộ môn chủ quản / Loại đơn`** có liệt kê sẵn các mã bộ môn khác ngoài `312` trong các thẻ `<option>`, HOẶC khi đổi **`Trạng thái`** (ví dụ từ `Chưa hoàn tất` sang trạng thái bao quát hơn) / chuyển sang trang tiếp theo xuất hiện bộ môn khác: khi đó tài khoản `bao12953` **đã có sẵn quyền** và chỉ đang bị thu hẹp bởi bộ lọc hiện tại hoặc phân trang. Người dùng chỉ cần chọn bộ lọc hợp lệ ngay trên UI rồi bấm **`Tìm kiếm`** hoặc **`Xuất Excel`**.
2. **Khi nào KHÔNG THỂ từ giao diện này (và hướng xử lý đúng quy trình)?**
   - `[HYPOTHESIS - NEEDS DEVTOOLS CHECK]` Nếu danh sách `<option>` chỉ chứa `312` (ngoài `Tất cả`), hoặc ngay cả khi chọn `Tất cả` ở mọi bộ lọc (kể cả `Trạng thái`) và kiểm tra hết tổng số dòng/trang mà máy chủ vẫn chỉ trả về dữ liệu bộ môn `312`: điều này chứng tỏ **phân quyền phía server (RBAC/ACL)** đang giới hạn tài khoản `bao12953` trong phạm vi bộ môn `312`.
   - Trong trường hợp đó, **`Xuất Excel` cũng sẽ chỉ xuất đúng phạm vi dữ liệu được phân quyền (`312`)**, vì cả hai luồng đều kiểm tra quyền trên `EDPServlet` dựa vào phiên `JSESSIONID` của `bao12953`. Cách duy nhất hợp lệ để tra cứu hoặc xuất dữ liệu bộ môn khác là đề nghị bộ phận quản trị Intramart / nhân sự cấp quyền xem liên bộ môn cho tài khoản `bao12953`.

---

## 4. Checklist kiểm tra DevTools bổ sung (Chỉ đọc & An toàn tuyệt đối)

Các bước dưới đây được thiết kế **100% chỉ đọc (read-only)**: chỉ quan sát những gì trình duyệt đã nhận hoặc thực hiện đúng thao tác đọc dữ liệu sẵn có trên UI, không chỉnh sửa DOM/request, không gây lỗi hệ thống và không làm biến đổi dữ liệu trên `vdm-intramart`.

### 4.1. Kiểm tra Payload & Response của `POST EDPServlet?action=5003&isSearch=1`

Mục tiêu: Giải mã toàn bộ **248 bytes** Form Data và kiểm tra xem phản hồi HTML có thông tin phân trang / tổng số bản ghi / input ẩn nào không.

1. Mở Chrome/Edge DevTools (`F12`), chọn tab **Network**.
2. Tích chọn **Preserve log** (để không mất log nếu frame tải lại hoặc điều hướng).
3. Ở ô Filter của tab Network, gõ `EDPServlet`.
4. Nếu đã có dòng `EDPServlet?action=5003&isSearch=1` từ lần bấm **`Tìm kiếm`** trước đó thì nhấp trực tiếp vào dòng đó; nếu chưa có, bấm **`Tìm kiếm`** một lần trên trang hiện tại (không đổi trường nào) để ghi nhận lại request.
5. Chọn dòng `EDPServlet?action=5003&isSearch=1`, mở tab con **Payload** (hoặc **Form Data**):
   - Nhấp **view parsed** và sao chép toàn bộ danh sách cặp `Tên tham số : Giá trị` (ví dụ: tên biến tương ứng với `Bộ môn chủ quản / Loại đơn`, `Trạng thái`, `Bộ môn phát hành`, `Bộ môn xử lý`, và mọi tham số ẩn đi kèm).
   - Nhấp **view source** và sao chép nguyên văn chuỗi URL-encoded dài 248 ký tự/bytes đó (chú ý kiểm tra xem có mã `312` hoặc tham số trang `page=...` nằm trong chuỗi hay không).
6. Chuyển sang tab con **Response** (và **Preview**) của chính request đó:
   - Tìm xem có hiển thị tổng số kết quả (ví dụ `Total: ...`, `Trang 1 / ...`, nút `Next` / số trang `1 2 3`) hay chỉ có 1 trang duy nhất.
   - Kiểm tra xem trong HTML trả về có `<input type="hidden" ...>` hoặc thông báo giới hạn nào không.

### 4.2. Kiểm tra mã nguồn HTML & JavaScript của frame `IM_MAIN` (Trước khi bấm thêm nút)

Mục tiêu: Xác định cấu trúc `<form>`, danh sách `<option>` hợp lệ mà server cấp xuống cho `bao12953`, các trường ẩn (`hidden`), và hàm JS gắn với **`Tìm kiếm`** / **`Xuất Excel`**.

1. **Định vị đúng frame chứa biểu mẫu WF 7.2 (chỉ đọc):**
   - Cách A (trực quan): Nhấp chuột phải vào vùng trống ngay cạnh tiêu đề **`TRA CỨU THÔNG TIN ĐƠN (WF 7.2)`** bên trong khung chính $\rightarrow$ chọn **Inspect** (hoặc **View frame source** / **Xem nguồn khung**).
   - Cách B (từ tab **Elements**): Mở rộng cây `<frameset>` $\rightarrow$ tìm `<frame name="IM_MAIN" ...>` $\rightarrow$ mở rộng nút `#document` bên trong nó (nếu bên trong `/imart/dt` còn iframe con nữa thì mở tiếp tới `#document` chứa tiêu đề `TRA CỨU THÔNG TIN ĐƠN (WF 7.2)`).
2. **Kiểm tra thẻ `<form>` và các trường ẩn:**
   - Tìm thẻ `<form ...>` bao quanh các ô lọc và ghi lại các thuộc tính: `name`, `id`, `action`, `method`, `target`, `onsubmit`.
   - Kiểm tra toàn bộ thẻ `<input type="hidden" ...>` nằm trong `<form>`: ghi lại `name` và `value` của từng thẻ (để biết có tham số ẩn nào mang mã bộ môn `312`, mã nhân viên, hay cờ phân quyền mặc định không).
3. **Kiểm tra danh sách `<option>` thực tế của các dropdown:**
   - Mở rộng từng thẻ `<select>` tương ứng với:
     - **`Bộ môn chủ quản / Loại đơn`**
     - **`Trạng thái`**
     - **`Bộ môn phát hành`**
     - **`Bộ môn xử lý`**
   - Kiểm tra và ghi lại các thẻ `<option value="...">Nhãn hiển thị</option>`:
     - `Tất cả` đang có `value` là gì (`""`, `"ALL"`, `"0"`, hay giá trị khác)?
     - Có liệt kê thêm các bộ môn khác ngoài `312` trong danh sách `<option>` hay không?
     - `Trạng thái` có những giá trị nào ngoài `Chưa hoàn tất`?
4. **Kiểm tra handler của nút `Tìm kiếm` và `Xuất Excel` (không cần bấm nút):**
   - Inspect trực tiếp phần tử nút **`Tìm kiếm`** và nút **`Xuất Excel`**.
   - Ghi lại thuộc tính `onclick="..."` (nếu có), hoặc mở tab **Event Listeners** (ở khung bên phải tab Elements) $\rightarrow$ mục `click` để tìm tên hàm JS xử lý.
   - Mở file/đoạn `<script>` chứa hàm đó (hoặc nhấp vào link nguồn trong Event Listeners để mở tại tab **Sources**) và sao chép phần định nghĩa hàm của **`Tìm kiếm`** và **`Xuất Excel`** để thấy chính xác URL/tham số mà **`Xuất Excel`** sẽ gọi.

### 4.3. Ghi nhận Network Request của nút `Xuất Excel` (Thao tác xuất file chỉ đọc)

Mục tiêu: Xác nhận endpoint, phương thức, payload và header phản hồi thực tế khi thực hiện **`Xuất Excel`**.

1. Giữ nguyên tab **Network** mở với **Preserve log** đang bật và bộ lọc trống (hoặc lọc theo `vdm-intramart` / `EDPServlet` — lưu ý xóa bộ lọc `EDPServlet` tạm thời nếu muốn chắc chắn không bỏ sót trường hợp nút `Xuất Excel` gọi một servlet/JSP khác tên).
2. Thực hiện **01 lần bấm duy nhất** vào nút **`Xuất Excel`** trên giao diện (đây là thao tác đọc/tải báo cáo thông thường của người dùng).
3. Ghi nhận mục request mới xuất hiện (hoặc mở tab **Doc** / **Fetch/XHR** / **All** nếu trình duyệt tải file trực tiếp qua form submit):
   - **Request URL** và toàn bộ query string (ví dụ `EDPServlet?action=...`).
   - **Request Method** (`GET` hay `POST`).
   - **Status Code** (ví dụ `200 OK`).
   - **Payload / Form Data** (nếu là `POST`) hoặc **Query String Parameters** (nếu là `GET`).
   - **Response Headers**: đặc biệt là `Content-Type` và `Content-Disposition` (tên file tải về).
4. Kiểm tra nhanh danh sách bộ môn có trong file Excel tải về (chỉ đọc) để đối chiếu xem phạm vi dữ liệu xuất ra có trùng khớp hoàn toàn với kết quả trên màn hình **`Tìm kiếm`** hay không.

### 4.4. Nguyên tắc an toàn & Tuân thủ bắt buộc (Safety & Compliance Guardrails)

Khi thực hiện các bước DevTools trên, **TUYỆT ĐỐI KHÔNG** thực hiện các hành động sau:

- **KHÔNG** chỉnh sửa giá trị `<input type="hidden">`, thuộc tính `<option value="...">`, hay DOM của form trước khi bấm **`Tìm kiếm`** hoặc **`Xuất Excel`**.
- **KHÔNG** chỉnh sửa cookie (`im_user_id`, `jp.co.intra_mart.session.cookie`, `JSESSIONID`) trong tab Application hoặc qua Console.
- **KHÔNG** dùng `fetch`, `XMLHttpRequest`, cURL, PowerShell hay chức năng *Edit and Resend* để thử thăm dò các giá trị `action=...` tùy ý hoặc gửi lại `POST` đã sửa đổi tham số.
- **KHÔNG** thực hiện thao tác trên các nút/liên kết tạo đơn, phê duyệt, chuyển bước, hủy đơn hay lưu thay đổi dữ liệu trong quá trình kiểm tra tra cứu.
- **KHÔNG** dán hoặc gửi công khai chuỗi `JSESSIONID` thô lên các kênh không an toàn (khi cần gửi mẫu header để phân tích tiếp, hãy che phần giữa của `JSESSIONID`).

---

## 5. Danh mục thông tin nên cung cấp cho bước đối chiếu tiếp theo

Nếu cần tiếp tục xác minh sau khi tự kiểm tra theo Checklist ở Mục 4, chỉ cần cung cấp lại **4 thông tin chỉ đọc** sau (đã che `JSESSIONID`):

1. Toàn bộ mục **Form Data** (`view parsed` và `view source` 248 bytes) của `POST EDPServlet?action=5003&isSearch=1`.
2. Đoạn HTML của `<form>` bên trong `IM_MAIN` (gồm các `<input type="hidden">`, danh sách `<option>` của 4 dropdown chính, và thông tin phân trang nếu có).
3. Đoạn mã JS / `onclick` của nút **`Tìm kiếm`** và **`Xuất Excel`**.
4. Request URL, Method, Payload và Response Headers (`Content-Type`, `Content-Disposition`) ghi nhận được khi bấm **`Xuất Excel`** 1 lần.
