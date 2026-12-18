# Bộ hồ sơ thực hành QA | R-033

Dữ liệu, giới hạn và chức danh dưới đây là giả lập. Dùng để tự luyện theo JD, không gửi như hồ sơ thật hay áp dụng vào sản xuất.

## Bộ mẫu trắng

### WI-01: Hướng dẫn kiểm tra

- Mã, phiên bản, ngày hiệu lực, phạm vi mã hàng/lô, người soạn, kiểm tra và duyệt.
- Đặc tính và tài liệu có hiệu lực; dụng cụ/phương pháp đã duyệt; điều kiện, mẫu, đơn vị và quy tắc ra quyết định.
- Cách ghi raw vào FR-01. Khi sai giới hạn, thiếu dữ liệu hoặc nghi thiết bị: bảo toàn kết quả, báo và đề nghị HOLD theo quy trình; không tự nhả.
- Thay đổi so với bản trước, khu vực cần thu hồi, người cần được hướng dẫn, hồ sơ lưu.

### FR-01: Phiếu ghi phép đo

| Mã hàng | Cuộn | Lô vật tư | Mẫu / lượt | Thiết bị và hiệu lực | Điều kiện / vị trí | Giá trị gốc | Đơn vị | Bản spec | Kết luận / người duyệt |
|---|---|---|---|---|---|---|---|---|---|
| | | | | | | | | | |

### NCR và CAPA

| Trường | Điền mẫu |
|---|---|
| Yêu cầu và bằng chứng thực tế | ... |
| Cuộn, sản xuất, kho, hàng đã giao, phạm vi tạm giữ | ... |
| Xử trí lô và người duyệt | ... |
| Giả thuyết phát sinh / lọt lỗi và điều kiện kiểm chứng | ... |
| Correction / corrective action / chủ việc / hạn | ... |
| Tiêu chí/nhiều lô kiểm hiệu lực, hồ sơ, người chốt | ... |

### Biên bản audit

Phạm vi → tiêu chí bản nào → lấy mẫu hồ sơ nào → bằng chứng gì → phát hiện → người xử lý → ngày và bằng chứng kiểm lại. Ghi rõ cơ hội cải tiến khác với không phù hợp; không tự gắn major/minor.

### Biên bản tiếp nhận

Mã cuộn/đơn/lô, ảnh/nhãn, số lượng, điều kiện phát hiện, lời xác nhận tiếp nhận, mốc phản hồi, hiện trạng mẫu, mức độ rủi ro và đầu mối. Không ghi “do khách” hoặc “lỗi máy” khi chưa có kiểm chứng.

## Bài liên hoàn có đáp án

**8:00** Kho đang chờ xuất R-034; nhận báo R-033 nhãn khác đơn. Cùng V17, chung L2 trước đổi mã. R-035 ở sau mốc đổi, V18; khác vật tư không đủ để gạt khỏi phạm vi. Hai nhóm lỗi phải đánh giá riêng: sai nhãn khách báo và OOT đường kính quan sát trong file. Không gộp nguyên nhân khi chưa có chứng cứ.

**8:15** Lưu ảnh/mẫu và hồ sơ gốc, xin người có quyền ghi HOLD đối với các cuộn nghi ngờ. Nếu có hàng giao, liệt kê khách/đơn/cuộn. Kiểm log đổi mã và xác nhận số cuộn nào chưa có dữ liệu. Đầu mối được ủy quyền thông báo mốc cập nhật cho khách.

**10:00** Đối chiếu log lệnh, mẫu nhãn, các lần QC xác nhận và bản WI hiện hành. Nếu phát hiện R01 ở trạm B trong khi R02 đã hiệu lực, viết phát hiện với mã tài liệu và hai phiếu cụ thể; xem khác biệt R01/R02 có ảnh hưởng quyết định hay không. Không mặc định sai phiên bản là nguyên nhân duy nhất.

**Khi khoanh vùng đủ** Xử trí lô do người được ủy quyền duyệt, kèm kiểm tra lại hoặc nhượng bộ khi có cơ chế hợp lệ. Mở hai nhánh CAPA: ngăn tạo sai nhãn và bắt lỗi trước xuất. Với dữ liệu OOT, theo dõi máy/lô/thiết bị và giữ nhóm chưa đủ dữ kiện riêng.

**Khi đóng** Ví dụ giả định: ba lần đổi mã liên tiếp có bản nhãn đúng, đủ đối chiếu và không phát sinh lỗi trong mẫu đã thống nhất; ký duyệt về hiệu lực. Thiếu một log thì chưa đạt, dù đã xong đào tạo. Báo cáo khách chỉ dùng thông tin được phê duyệt.

## Mẫu báo cáo 3 slide

1. **Tình hình**: 49 dòng ghi, 1 trùng; 45 hợp lệ, 5 OOT (11,11%), 3 lỗi dữ liệu. Hai ca 1/23 và 4/22. Khác mẫu/máy nên chưa suy nguyên nhân theo ca.
2. **Ảnh hưởng và dữ kiện**: R-033 khiếu nại; R-034 cùng V17; R-035 chờ kiểm mốc đổi. COPQ giả hợp lệ 450.000, không cộng dòng trùng.
3. **Quyết định cần chốt**: phạm vi HOLD, người ký quyết định lô, lịch kiểm đối chứng, phân công điều tra hai nhánh và mốc phản hồi cho khách.

## Rubric

20 điểm mỗi phần: truy xuất, dữ liệu, nguyên nhân, hiệu lực, giao tiếp. Tự chấm sau khi đã lập hồ sơ. Ba lỗi chặn: tự nhả lô, xóa dữ liệu gốc, hoặc tuyên bố nguyên nhân khi chưa kiểm chứng. Mục tiêu luyện: từ 80/100 và không có lỗi chặn.
