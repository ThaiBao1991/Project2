---
name: office_pdf_document_translator
description: >
  Kiến trúc và bộ quy chuẩn thực chiến để dịch tài liệu Office (.doc/.docx/.xls/.xlsx/.ppt/.pptx)
  và PDF đa ngôn ngữ 2 chiều (VI <-> JA <-> EN <-> ZH <-> KO) giữ nguyên 100% cấu trúc, bảng biểu,
  ô gộp (mergeCells), công thức, màu sắc, highlight, con dấu, hình ảnh và đúng Font đích không lỗi ô vuông.
---

# Skill: Lossless Multi-Language Office & PDF Document Translator

## 1. Nguyên tắc kiến trúc cốt lõi (Áp dụng cho mọi định dạng)

1. **Không tái tạo file từ đầu — luôn chỉnh sửa trực tiếp trên cấu trúc gốc**:
   - **Word / Excel / PowerPoint**: thao tác trực tiếp ở tầng **OOXML (`zipfile` + `lxml.etree`)** để bảo toàn 100% `media/*`, `drawings/*`, `rels`, `mergeCells`, `fills`, `borders`, `formulas`, `pageSetup` (ví dụ tỷ lệ in `80%`).
   - **Định dạng cũ (`.doc`, `.xls`, `.ppt`)**: chuyển tạm sang `.docx`/`.xlsx`/`.pptx` bằng MS Office COM (`win32com.client.DispatchEx`, `pythoncom.CoInitialize()`) -> dịch OOXML -> dọn file tạm.
   - **PDF**: dùng PyMuPDF (`pymupdf`) thao tác theo kiến trúc **Spatial Cell-Aware + Highlight-Aware + Obstacle-Aware**.
2. **Đa ngôn ngữ Nguồn ↔ Đích & ánh xạ Font Windows chuẩn**:
   - `vi` / `en`: mặc định `Arial` (`arial.ttf`), locale `vi-VN` / `en-US`, `space_delimited=True`.
   - `ja`: mặc định `Yu Gothic` (`YuGothR.ttc`, `YuGothB.ttc`), locale `ja-JP`, `space_delimited=False`.
   - `zh`: mặc định `Microsoft YaHei` (`msyh.ttc`), locale `zh-CN`, `space_delimited=False`.
   - `ko`: mặc định `Malgun Gothic` (`malgun.ttf`), locale `ko-KR`, `space_delimited=True`.
   - Tự đặt hậu tố file đích (`_VI`, `_JA`, `_EN`, `_ZH`, `_KO`) và tự đổi sang `_v2`, `_v3` nếu file đích đang bị khóa (`PermissionError`).
3. **Chuẩn hóa chuỗi & Bảo vệ dữ liệu phi-dịch (Bắt buộc trước khi lọc / tra Cache / gọi AI)**:
   - **Chuẩn hóa Unicode NFD → NFC (`unicodedata.normalize("NFC", text)`)**: tài liệu tiếng Việt thực tế hay lẫn Unicode tổ hợp (`Bề rộng`, `Đồng hồ`).
   - **Gỡ khoảng trắng thừa giữa chữ CJK** (`\u3000` và ASCII space trong tiêu đề giãn chữ như `検  査  標  準  書` -> `検査標準書`).
   - **Tuyệt đối KHÔNG dịch**: URL/email, **đường dẫn mạng UNC & Windows (`\\server\share\...`, `C:\...`)**, mã tài liệu (`ZZ-A1-06-1`, `TBKT-013-RS446-00`), mã phiên bản (`000-0 g`), đơn vị đo, ký hiệu (`○`, `△`, `×`, `±`, `μm`, `φ`), và nhãn tiếng Anh dòng 2 trong khung ký điện tử song ngữ (`Manager`, `G.Leader`, `Creator`, `President`, `Fact.Manager`...).
   - **Chuẩn hóa ngày metadata gọn (`DD/MM/YYYY`)** cho chuỗi ngày đơn lẻ (`1994年 6月 20日` -> `20/06/1994`).
   - **Bảo toàn `\n` và khoảng trắng đầu/cuối run** khi ánh xạ chuỗi đã dịch trở lại XML.
   - **Glossary 2 chiều + Cache tách cặp `source->target`**: tự đảo chiều Glossary Nhật↔Việt khi dịch `vi -> ja`, tra không phân biệt hoa/thường (`CÔNG ĐOẠN` -> `工程`).

---

## 2. Bộ quy chuẩn chuyên biệt theo từng định dạng

### A. Word (`.docx` / `.doc`)
- Quét đủ `document.xml`, `header*.xml`, `footer*.xml`, `footnotes.xml`, `endnotes.xml`, kể cả bảng lồng nhau và TextBox (`w:txbxContent`, `v:textbox`).
- **Gộp câu bị ngắt dòng thủ công** (nhất là tài liệu Nhật hay bấm Enter + 1 `<w:p/>` trống ở giữa câu) trước khi dịch.
- **Xử lý run hỗn hợp**: không bỏ sót `<w:r>` chứa kèm `<w:lastRenderedPageBreak/>`, `<w:tab/>`, `<w:br/>`.
- **Giữ màu & chống dính chữ**: gộp `<w:r>` theo chữ ký định dạng thị giác (không đưa `rFonts` vào chữ ký); sau dịch tự chèn dấu cách tại ranh giới 2 run khác màu (khi ngôn ngữ đích có dấu cách) và chuẩn hóa dấu câu full-width Nhật (`。` -> `.`, `、` -> `,`).
- **Ép font đích triệt để**: gỡ `asciiTheme / hAnsiTheme / eastAsiaTheme / cstheme`, ép cả 4 thuộc tính `ascii / hAnsi / eastAsia / cs` trong từng run, `styles.xml`, `numbering.xml`, `theme1.xml`; gỡ thẻ kéo dãn ngang (`<w:w>`, `<w:fitText>`, `<w:spacing>` giãn quá rộng).
- **Chống cắt/gãy chữ ô bảng hẹp**: đổi `w:trHeight hRule="exact"` -> `atLeast`, bật `normAutofit` cho Shape/TextBox, thu gọn `tcMar=20 dxa` cho ô hẹp (`< 850 dxa`), mượn nhẹ độ rộng từ cột rộng đồng bộ trên cả `tblGrid` và `tcW` (giữ nguyên 100% tổng rộng bảng & merge).

### B. Excel (`.xlsx` / `.xls`)
- **Xóa thẻ Furigana Nhật (`<rPh>`, `<phoneticPr>`)** trong `sharedStrings.xml` và `inlineStr` trước khi dịch.
- **Bảo toàn Rich-Text theo nhóm màu (`<si><r>`)** và **tôn trọng `<a:br/>` trong `xl/drawings/drawing*.xml`** (giữ nguyên khung ký điện tử 2 dòng song ngữ như `部長\nManager`).
- **Ép font đích & xóa `<charset>` / `<scheme>`** trong `styles.xml` và `theme1.xml` (tránh Shift-JIS `charset="128"` gây ô vuông). Đổi `textRotation="255"` -> `"90"` khi dịch sang ngôn ngữ không phải CJK.
- **Bảo vệ kết cấu Form**:
  - **Không tự ép `wrapText="1"`** lên ô tiêu đề không viền (`borderId="0"`).
  - **Không bao giờ đổi chiều cao Hàng 1 (`r == "1"`)** (quy chuẩn form ký điện tử Intra-Mart).
  - **Không nới chiều cao hàng khi bản dịch ngắn hơn/bằng bản gốc** (như chiều `VI -> JA`).
  - Chỉ tính nới chiều cao cho hàng tiêu đề xoay dọc (`textRotation="90"`) hoặc ô `wrapText` có viền không nằm trong merge dọc (kiểm tra theo tọa độ từng ô cụ thể thay vì cả hàng) khi văn bản thực sự dài ra.

### C. PowerPoint (`.pptx` / `.ppt`)
- Quét đủ `slides/slide*.xml`, `notesSlides/notesSlide*.xml`, `diagrams/data*.xml` (SmartArt), `charts/chart*.xml` (Chart), bảng và nhóm hình.
- Gộp `<a:r>` theo định dạng trong `<a:p>`, ngắt tại `<a:br/>` / `<a:fld>`, chèn dấu cách ranh giới màu khi cần, ép `target_font` trên `a:latin / a:ea / a:cs / defRPr / endParaRPr / theme*.xml`, bật `normAutofit`.

### D. PDF (`.pdf` — PyMuPDF Spatial + Highlight + Obstacle Engine)
- **Tuyệt đối không dùng `block` thô của `get_text("dict")`** (hay gộp nhầm nhiều cột bảng & nhiều mục xa nhau).
- **Trích xuất từ mức ký tự (`rawdict`)** + đọc toàn bộ đường kẻ ngang/dọc từ `page.get_drawings()`:
  - Loại khoảng trắng thừa làm phình `bbox`, tách cột theo khoảng hở ngang và đường kẻ dọc bảng.
  - Tự gộp tiêu đề giãn chữ CJK (`点  検  ・  処  置  方  法`) thành 1 khối căn giữa.
  - Không gộp bảng key-value song song không viền (`制定 | 1994`, `改訂 | 2022`, `計測 | 000-0 g`).
- **Xóa phẫu thuật 2 Pass + Tô lại Highlight CSS**:
  - Pass 1: Xóa hình chữ nhật highlight cũ của các cụm đã dịch bằng `add_redact_annot(hr, fill=False)` + `PDF_REDACT_LINE_ART_REMOVE_IF_COVERED` (giữ nguyên đường kẻ bảng và highlight trên mã không dịch như `000-0 g`).
  - Pass 2: Xóa lớp chữ gốc bằng `add_redact_annot(seg_rect, fill=False)` + `PDF_REDACT_IMAGE_NONE` + `PDF_REDACT_LINE_ART_NONE` (**tuyệt đối không dùng `fill=(1,1,1)`** kẻo tô đè mất đường kẻ/highlight/nền).
  - Pass 3: Nhúng font hệ thống Windows qua `@font-face` + `insert_htmlbox(..., scale_low=0.0)` (tự co vừa khít ô nhỏ), tô lại highlight CSS `<span style="background-color:#ffff00;">` khớp chữ mới, và dừng khung trước vật cản (`page.annots()` con dấu đỏ & `page.get_images()`).

---

## 3. Checklist kiểm định bắt buộc sau khi dịch
1. Mở kiểm chứng bằng MS Office COM (`Word`/`Excel`/`PowerPoint`) hoặc `pymupdf.open()` (không lỗi corrupted XML/PDF).
2. So sánh trước/sau: số `sheets`, số `mergeCells`, số `formulas`, số `media/images`, chiều cao Hàng 1 Excel, và đường dẫn UNC/URL phải khớp **100%**.
3. Kiểm tra XML xác nhận **100% đúng `target_font`**, 0 `<rPh>` Furigana thừa, 0 chuỗi ngôn ngữ gốc bị sót (ngoại trừ mã kỹ thuật/UNC).
4. Xuất PDF -> PNG bằng PyMuPDF (`dpi=140–150`) và **tự soi trực quan bằng mắt** các trang tiêu biểu trước khi bàn giao.
