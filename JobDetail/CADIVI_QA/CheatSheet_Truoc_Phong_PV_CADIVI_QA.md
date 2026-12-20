# Cheat Sheet 10 Phút Trước Phòng Phỏng Vấn — Nhân Viên Nghiệp Vụ Chất Lượng (QA) CADIVI

Tài liệu ôn nhanh trước giờ phỏng vấn, đối chiếu chuẩn với [HoSo_ChuyenMon_Goc.md](../docs/profile/HoSo_ChuyenMon_Goc.md) (14/12/2026). Không đưa số liệu nội bộ chưa được phép công bố hoặc kinh nghiệm giả lập thành việc đã làm.

---

## 1. Kịch Bản Tự Giới Thiệu 90 Giây (Chuẩn Hồ Sơ 14/12/2026)

1. **Nền tảng & Chức danh hiện tại (20s):**
   "Em là Phan Thanh Thái Bảo, Kỹ sư Cơ khí Chế tạo máy ĐH Bách khoa Đà Nẵng (2009–2014). Từ 2022 đến nay em công tác tại Mabuchi Motor Việt Nam (Kỹ thuật viên 2022–06/2025; Tổ trưởng tổ kiểm tra từ 07/2025 đến hiện tại), kiêm giám tra viên nội bộ và quản lý công việc của tổ hiệu chuẩn/cân chỉnh thiết bị đo và đào tạo."
2. **Giá trị & Số liệu đã chứng minh (40s):**
   - **Hệ thống & Chuẩn hóa:** Hoàn thành chứng nhận đào tạo **ISO/IEC 17025 (2026)**; đối ứng các đợt giám tra khách hàng trong phạm vi phụ trách; dùng 5 Why khi có điểm chỉ ra; soạn phương án/hướng dẫn kiểm tra (WI) và chuẩn hóa biên bản chất lượng.
   - **Dữ liệu & Đo kiểm:** Viết công cụ (Python/VBA/Excel/Access) tự động đưa dữ liệu OGP vào biểu mẫu (**~2 giờ → 15 phút/ngày**) và tổng hợp/gửi dữ liệu khách hàng định kỳ (**3 ngày → 2 giờ/tháng**); đo Canon INEX (**60 → 30 giây/hạng mục**) và cải tiến đồ gá (**1 → 16 mẫu/lượt gá**, tăng sức chứa lượt gá).
   - **Truy xuất & Công đoạn dây dẫn (Fujikura 06/2019–07/2021):** Thống kê sản lượng và tỷ lệ lỗi công đoạn Auto bằng Excel/VBA; triển khai quét mã vạch ở RE7 thay nhật ký viết tay để truy xuất người thao tác, mã hàng và thời gian.
3. **Động cơ chuyển sang QA CADIVI (30s):**
   "Em muốn tập trung sâu hơn vào công tác **QA hệ thống**: kiểm soát tài liệu QMS, chuẩn hóa thử nghiệm/hiệu chuẩn, theo dõi audit/CAPA và phân tích xu hướng lỗi/COPQ tại nhà máy dây cáp điện quy mô lớn như CADIVI Miền Trung."

---

## 2. Bản Đồ Phân Quyền & 3 Lỗi Chặn Tuyệt Đối

| Tình huống | QA đề xuất / thực hiện | Người phê duyệt (không tự vượt quyền) |
| --- | --- | --- |
| Số đo vượt dung sai (OOT) | Bảo toàn raw, khoanh lô truy xuất, mở NCR, đề nghị HOLD | Người có thẩm quyền ký HOLD / Disposition / Release |
| Nhả lô (Release) / Nhượng bộ (Concession) | Đối chiếu đủ phép thử, tổng hợp bằng chứng | Cấp được phân quyền duyệt xuất (và khách hàng nếu yêu cầu) |
| Đổi vật tư / khuôn / WI (Change Control) | Đánh giá ảnh hưởng, chạy FAI, rà bản lỗi thời đa ca | Chủ quy trình / Quản lý QA / Kỹ thuật phê duyệt bản mới |
| Thiết bị quá hạn / rơi hỏng | Dán nhãn cách ly ngay, lập danh sách Retroactive Assessment | Trưởng QA / phụ trách hiệu chuẩn chốt phạm vi đo lại |

**3 Lỗi Chặn Không Được Mắc:**
1. **Không tự nhả lô (Release)** khi phép thử bắt buộc chưa xong hoặc chỉ dựa vào 1 mẫu đo lại.
2. **Không xóa / ghi đè dữ liệu gốc** (tách riêng `DATA_ERROR` khỏi `OOT`/`PASS`).
3. **Không kết luận nguyên nhân khi chưa có bằng chứng kiểm chứng** (tách rõ *Nguyên nhân phát sinh* vs *Nguyên nhân lọt*).

---

## 3. Bảng Tra Nhanh Thuật Ngữ & Công Thức Cốt Lõi

| Chủ đề | Điểm cốt lõi cần bật ra trong 10 giây |
| --- | --- |
| **ISO 9001:2026 vs 2015** | ISO đã công bố bản 2026; hỏi nhà máy đang dùng bản nào. Nếu nhắc 7.5 (Tài liệu), 8.7 (Đầu ra KPH), 9.2 (Audit), 10.2 (Khắc phục) thì ghi rõ đối chiếu cấu trúc 2015. |
| **ISO/IEC 17025 (2026)** | Kiểm Calibration Certificate: sai số + **U** (độ không đảm bảo đo) + **Metrological Traceability**, không chỉ nhìn tem còn hạn; làm **Intermediate Check** giữa kỳ. |
| **IEC 60228 R20** | Quy đổi điện trở đo ở nhiệt độ T về 20°C: `R20 = R_km / (1 + α20 × (T − 20))` với `α20 Cu = 0.00393/°C`, `Al = 0.00403/°C`. |
| **Decision Rule & Guardband** | Kết quả sát giới hạn không tự làm tròn; áp dụng quy tắc quyết định hoặc vùng bảo vệ `[LSL + U, USL − U]`. |
| **IQC / CoA / AQL** | CoA là cần nhưng không thay IQC & FAI; lấy mẫu AQL theo ISO 2859-1 (mức & cỡ mẫu đã duyệt); lô nghi ngờ đưa vào **Quarantine**. |
| **COPQ & PPM đa ca** | Không cộng trùng Rework + Scrap; không lấy trung bình cộng `%` các ca (`Gộp = Σlỗi / Σmẫu_hợp_lệ`). |
| **8D & CAPA** | Containment → Occurrence + Escape RCA → Corrective Action → **Effectiveness Check** qua số lô/kỳ thống nhất (xong đào tạo chưa đủ để đóng). |

---

## 4. 5 Câu Hỏi Ngược Sắc Sảo Dành Cho HR / Trưởng Phòng QA

1. "Tỷ trọng công việc thực tế của vị trí này giữa **kiểm soát tài liệu QMS/ISO**, **thống kê dữ liệu lỗi/COPQ**, **audit nội bộ** và **đi hiện trường/khiếu nại** được phân bổ khoảng bao nhiêu %?"
2. "Nhà máy CADIVI Miền Trung hiện áp dụng **ISO 9001 bản nào** và phòng thử nghiệm có vận hành theo **ISO/IEC 17025** không?"
3. "Quy định phân quyền **HOLD / Release lô** và xử lý chỉ tiêu **KSP KH** tại xưởng hiện đang phối hợp giữa QA–QC–Sản xuất như thế nào?"
4. "Trong mức lương dự kiến 13–15 triệu, phần **lương cứng đóng BHXH**, phụ cấp, thưởng năm và **lịch làm việc thứ Bảy / OT** cụ thể ra sao?"
5. "Trong 30–60 ngày đầu, kỳ vọng lớn nhất của anh/chị đối với người mới ở vị trí này là đầu ra nào?"

---

## 5. 2 Mẫu Email Cảm Ơn Sau Phỏng Vấn

### Mẫu A — Tiếng Việt (Gửi trong 24 giờ sau buổi phỏng vấn)
> **Tiêu đề:** Cảm ơn buổi phỏng vấn vị trí Nhân viên Nghiệp vụ Chất lượng — Phan Thanh Thái Bảo
>
> Kính gửi Anh/Chị [Tên người phỏng vấn / Bộ phận Tuyển dụng CADIVI Miền Trung],
>
> Em chân thành cảm ơn Anh/Chị đã dành thời gian trao đổi cùng em về vị trí Nhân viên Nghiệp vụ Chất lượng tại Nhà máy CADIVI Miền Trung hôm nay.
>
> Qua buổi trao đổi, em rất ấn tượng với yêu cầu chuẩn hóa hệ thống tài liệu QMS, kiểm soát dữ liệu chất lượng và phối hợp liên phòng ban tại nhà máy. Với nền tảng giám tra nội bộ, quản lý tổ hiệu chuẩn thiết bị đo, chứng nhận đào tạo ISO/IEC 17025 (2026) cùng kinh nghiệm tự động hóa báo cáo dữ liệu (Excel/VBA, Python), em tin mình có thể nhanh chóng hòa nhập và đóng góp thiết thực cho nhóm QA.
>
> Rất mong có cơ hội đồng hành cùng Quý công ty. Chúc Anh/Chị nhiều sức khỏe và công việc thuận lợi.
>
> Trân trọng,
> Phan Thanh Thái Bảo | 0903 219 205 | thaibao1991dn@gmail.com

### Mẫu B — Song ngữ ngắn (Nếu hội đồng phỏng vấn có yêu cầu tiếng Anh)
> **Subject:** Thank You — Quality Assurance Staff Interview | Phan Thanh Thai Bao
>
> Dear [Name / CADIVI Central Hiring Team],
>
> Thank you for taking the time to speak with me today about the Quality Assurance Staff role at CADIVI Central Factory. I enjoyed learning more about your QMS documentation, testing control, and quality data initiatives, and I look forward to the opportunity to contribute my internal audit, calibration supervision, ISO/IEC 17025 training, and data automation background to your team.
>
> Best regards,
> Phan Thanh Thai Bao | +84 903 219 205 | thaibao1991dn@gmail.com
