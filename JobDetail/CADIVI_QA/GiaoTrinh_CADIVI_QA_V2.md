# Giáo trình QA hệ thống CADIVI Miền Trung | V3

Giáo trình độc lập theo JD Nhân viên Nghiệp vụ Chất lượng. Các mã cuộn, giới hạn, số liệu và phân công trong bài là mô phỏng; không phải quy trình nội bộ CADIVI. Xác nhận tiêu chuẩn, thẩm quyền và phạm vi trước khi áp dụng thật.

Mỗi bài 35–45 phút. Học theo 7 học phần (28 bài), kết hợp làm các nhiệm vụ trong [workbook](BaiTap_CADIVI_QA_V2.xlsx), [hồ sơ mẫu](HoSoMau_QA_V2.md) và [Cheat Sheet 10p](CheatSheet_Truoc_Phong_PV_CADIVI_QA.md).

## QA01-1 | Vai trò QA trong xưởng cáp

Tài liệu và hệ thống ISO · 35 phút · Bài trước: Không

**Cách làm.** Vẽ ranh giới việc sản xuất, QC, phòng thử, QA và người duyệt xuất. Mỗi bên có vai khác: sản xuất chịu trách nhiệm quá trình; QC ghi và báo kết quả; QA điều phối kiểm soát; quyền giữ hoặc nhả lô theo quy định nhà máy. Không gán quyền cho chức danh chỉ từ JD.

**Bài tập.** Ca B có một số đo vượt giới hạn và kho đang chờ. Viết 4 việc trong 15 phút đầu, kèm người nhận từng thông tin.

**Đáp án / tiêu chí.** Lưu giá trị gốc và mã mẫu; báo người có quyền đưa lô vào HOLD; thông báo sản xuất, kho và trưởng QA; khoanh vùng bằng truy xuất, không tự ký giấy xuất. Đầu ra: log thời điểm, người quyết định và nơi cách ly.

## QA01-2 | Chọn bản ISO và đọc yêu cầu

Tài liệu và hệ thống ISO · 35 phút · Bài trước: QA01-1

**Cách làm.** ISO công bố ISO 9001:2026 thay bản 2015 trên trang tiêu chuẩn. Nhà máy có thể ở giai đoạn chuyển đổi; JD không nêu bản áp dụng. Học theo chủ đề quản lý tài liệu, kiểm soát đầu ra không phù hợp, đánh giá nội bộ, khắc phục và kiểm hiệu lực. Nếu nhắc các số 7.5/8.7/9.2/10.2, ghi rõ đang đối chiếu cấu trúc 2015; không suy diễn số điều của 2026.

**Bài tập.** Lập dòng kiểm tài liệu cho ISO 9001, tiêu chuẩn sản phẩm và hướng dẫn thử. Bạn hỏi ai và cần bằng chứng gì để dùng đúng bản?

**Đáp án / tiêu chí.** Hỏi quản lý QMS/đầu mối tiêu chuẩn, yêu cầu phạm vi chứng nhận, bản kiểm soát có hiệu lực và danh mục tài liệu ngoài. Ghi phiên bản, người sở hữu, ngày kiểm, ngày hiệu lực. Không học thuộc điều khoản từ bản trên mạng.

## QA01-3 | Viết WI và quản lý hồ sơ

Tài liệu và hệ thống ISO · 35 phút · Bài trước: QA01-2

**Cách làm.** Quy trình chỉ ra trách nhiệm và luồng; WI mô tả thao tác; biểu mẫu trắng để ghi; hồ sơ là bằng chứng đã thực hiện. Nguyên tắc: biểu mẫu/tiêu chí được duyệt trước khi dùng, hồ sơ gốc không ghi đè, chỉnh sửa có vết, quyền truy cập và thời hạn lưu có người chịu trách nhiệm.

**Bài tập.** Soạn WI đo đường kính dây giả lập cho hai ca. Mẫu biểu phải trả lời được ai đo, dụng cụ nào, phiên bản nào và lô nào.

**Đáp án / tiêu chí.** WI có mục đích/phạm vi, trách nhiệm, phương tiện, mẫu, cách ghi số gốc, giới hạn theo bản vẽ kiểm soát, bước HOLD/báo. Form có thiết bị, hạn hiệu chuẩn, lot/reel, vị trí đo, đơn vị, kết quả, người kiểm/duyệt. Đừng điền giới hạn từ tin tuyển dụng.

## QA01-4 | Thay đổi tài liệu tại điểm dùng

Tài liệu và hệ thống ISO · 45 phút · Bài trước: QA01-3

**Cách làm.** Thay đổi khác với in một bản mới: phải đánh giá ảnh hưởng, thử bản nháp, duyệt, quy định từ lô nào, đào tạo, thu hồi bản lỗi thời và kiểm tra hiện trường. Không tự cập nhật hồ sơ đã phát hành.

**Bài tập.** WI R02 áp dụng từ lô L2603 nhưng trạm B vẫn treo R01, và lô L2603 đã kiểm. Viết kế hoạch ngăn lỗi lọt và xác minh ảnh hưởng.

**Đáp án / tiêu chí.** Ngăn dùng R01, giữ lô nghi ngờ theo thẩm quyền, rà đâu đã dùng sai bản, so sự khác biệt R01/R02 và làm lại các kiểm bắt buộc nếu được phê duyệt. Lưu lịch sử thay đổi; kiểm lại ca B và bản điện tử sau phát hành.

## QA02-1 | Đọc cấu trúc dây/cáp

Dây cáp, đặc tính và phép thử · 35 phút · Bài trước: QA01-4

**Cách làm.** Tách ruột dẫn, lớp cách điện, cấu tạo lõi, lấp đầy/bọc vỏ và nhãn. Đường kính ngoài không phải tiết diện danh định; một giới hạn không thể dùng chung cho các dòng CV/CXV hoặc mọi cấp điện áp. Catalogue công khai cho biết họ sản phẩm, không chứng minh dây chuyền hoặc giới hạn nội bộ ở Hòa Cầm.

**Bài tập.** Dùng catalogue công khai chọn một dây dân dụng và một cáp hạ thế. Lập bảng mã, cấu tạo, điện áp danh định, tài liệu viện dẫn, dòng còn trống.

**Đáp án / tiêu chí.** Đầu ra ghi nguồn/bản/ngày xem và phân biệt 3 nhóm thông tin: có trong catalogue, phải tra tiêu chuẩn, phải hỏi nhà máy. Không tự điền quy cách mà catalogue không nêu.

## QA02-2 | Chuyển yêu cầu thành kế hoạch kiểm

Dây cáp, đặc tính và phép thử · 35 phút · Bài trước: QA02-1

**Cách làm.** CTQ là đặc tính quan trọng với yêu cầu sản phẩm. Lập mỗi dòng theo công đoạn, lỗi, đặc tính, tài liệu/bản, phương pháp, dụng cụ, tần suất, hồ sơ và phản ứng. Thiết kế/xử lý thay đổi cần người có thẩm quyền; yêu cầu khách hàng và sản phẩm phải được đối chiếu.

**Bài tập.** Lập 5 dòng kiểm soát từ vật tư đến xuất cho reel D24-A217. Kèm một đặc tính điện, một đặc tính kích thước và một đặc tính truy xuất.

**Đáp án / tiêu chí.** Ví dụ: chứng từ vật tư, kích thước/mức bề mặt trung gian, kiểm phù hợp thông số điện theo phương pháp duyệt, dấu/nhãn, đối chiếu kết quả cuối và phê duyệt xuất. Không dùng tần suất giả định làm yêu cầu thật.

## QA02-3 | Điện trở, cách điện và chịu điện áp

Dây cáp, đặc tính và phép thử · 35 phút · Bài trước: QA02-2

**Cách làm.** IEC 60228 mô tả các yêu cầu đối với ruột dẫn, có các giá trị điện trở trong phạm vi tiêu chuẩn. Điện trở ruột dẫn, điện trở cách điện và phép thử chịu điện áp phục vụ các mục đích khác nhau. Kết quả phụ thuộc điều kiện/phương pháp được phê duyệt. Phép thử điện chỉ giao nhân sự đủ thẩm quyền và điều kiện an toàn; bài học chỉ đọc hồ sơ.

**Bài tập.** Báo cáo có kết quả điện trở tăng trên một ca. Chọn 5 trường đầu tiên cần lấy, không thao tác thiết bị.

**Đáp án / tiêu chí.** Mã hàng và lớp ruột dẫn; giới hạn/bản tiêu chuẩn; thiết bị và hiệu lực xác nhận; chiều dài mẫu/điều kiện nhiệt độ theo phương pháp; kết quả gốc, mã lô và người thử. Nếu phương pháp không rõ, phân loại chưa đủ dữ liệu, không hiệu chỉnh tùy ý.

## QA02-4 | Truy xuất từ lô vật tư đến cuộn giao

Dây cáp, đặc tính và phép thử · 45 phút · Bài trước: QA02-3

**Cách làm.** Mã cuộn, lệnh, cuộn nguyên liệu, máy, thời điểm, ca, hồ sơ kiểm và phiếu giao là chuỗi liên kết. Xem cả hàng chia/cuộn lại, hàng dở dang và đã xuất. Nếu thiếu mã, mở rộng HOLD theo phạm vi rủi ro chứ không suy lô duy nhất.

**Bài tập.** R-033 và R-034 cùng từ lô bán thành phẩm V17; R-035 dùng V18 nhưng chung máy sau đổi mã. Khi khách báo R-033 có lỗi, lập phạm vi tạm giữ.

**Đáp án / tiêu chí.** Kiểm giữ R-034 trước theo quan hệ vật tư; xem thời điểm đổi mã, vệ sinh/thiết lập máy và bằng chứng của R-035 trước quyết định. Nếu R-033 đã xuất, xác định đơn/khách/số lượng bị ảnh hưởng. Lưu giả định, ai duyệt thu hẹp phạm vi.

## QA03-1 | Hiệu chuẩn và xác nhận khả năng đo

Đo lường và dữ liệu chất lượng · 35 phút · Bài trước: QA02-4

**Cách làm.** Hiệu chuẩn cho biết quan hệ với chuẩn và độ không đảm bảo; nhãn còn hạn không chứng tỏ phương pháp đo phù hợp mọi dung sai. Kiểm độ phân giải, tình trạng, mục đích sử dụng, đối chiếu trước ca và nền lặp lại. Nếu thiết bị quá hạn hoặc nghi sai, đánh giá ảnh hưởng từ lần xác nhận tốt cuối.

**Bài tập.** Thiết bị hết hạn hôm qua, 12 cuộn đã kiểm sáng nay. Lập quyết định dữ liệu và lô.

**Đáp án / tiêu chí.** Không xóa hồ sơ. Cô lập kết quả/thiết bị, kiểm từ lần đo tin cậy, hỏi người duyệt về đo đối chứng bằng thiết bị phù hợp, cập nhật quyết định từng cuộn. Không gọi việc lau và đo lại là hiệu chuẩn.

## QA03-2 | MSA và quy tắc gần giới hạn

Đo lường và dữ liệu chất lượng · 35 phút · Bài trước: QA03-1

**Cách làm.** Độ lặp lại đánh giá biến động cùng thiết bị/người; độ tái lập xem chênh lệch giữa người/điều kiện. Ví dụ 10 mẫu × 3 người × 2 lần chỉ là thiết kế luyện, chọn mẫu theo phạm vi thực tế và đảo thứ tự. Khi gần giới hạn, phân biệt giá trị đọc và kết luận theo quy tắc quyết định; không cộng trừ độ không đảm bảo tùy ý.

**Bài tập.** Hai người đo cùng một điểm lần lượt 10,04 và 10,06 mm, giới hạn giả 10,05. Bạn giải thích vì sao không lấy trung bình quyết định ngay.

**Đáp án / tiêu chí.** Xác minh cùng vị trí lực đo/đồ gá/nhiệt độ và tình trạng thiết bị; kiểm phép đo độc lập và quy tắc quyết định được duyệt; ghi cả kết quả. Lấy trung bình không loại sai lệch có hệ thống. Nếu chưa đủ chứng cứ, giữ trạng thái chờ.

## QA03-3 | Dọn dữ liệu gốc và báo ngoại lệ

Đo lường và dữ liệu chất lượng · 35 phút · Bài trước: QA03-2

**Cách làm.** Lưu raw tách sheet. Khóa định danh mẫu–hạng mục–lần đo, chuẩn đơn vị và dấu thập phân, đánh dấu bản sao, thiếu/lỗi kiểu số; giữ giá trị ban đầu. Không thay trống bằng 0 hoặc tự chọn kết quả tốt nhất khi đo lại.

**Bài tập.** Dùng bảng QA: nhập 10,06 dạng dấu phẩy, 10.05, trống, abc, và bản sao A02. Gán kết quả theo quy tắc lớp học 9,95–10,05.

**Đáp án / tiêu chí.** 10,06 OOT nếu đã chuẩn hóa hợp lệ; 10.05 PASS; trống/abc DATA_ERROR; A02 trùng đưa vào nhóm nghi trùng, xác nhận lần đo hợp lệ. Biên bao gồm hai đầu trong bài, khác quy tắc thật nếu có điều kiện bổ sung.

## QA03-4 | Xu hướng, Pareto và đường kiểm soát

Đo lường và dữ liệu chất lượng · 45 phút · Bài trước: QA03-3

**Cách làm.** Tỷ lệ theo đơn vị hợp lệ, lỗi sự kiện và số sản phẩm lỗi có mẫu số khác nhau; cùng cuộn có thể có nhiều lỗi. Ranh giới kiểm soát thống kê không phải dung sai sản phẩm. Không tính Cpk khi dữ liệu chưa ổn định hoặc hệ thống đo chưa phù hợp. Khi nhóm nhỏ, ưu tiên hiển thị cả tử số/mẫu số.

**Bài tập.** Ca A có 3 OOT/300, ca B 2 OOT/20. Lỗi A 3 ở đường kính, B 2 ở nhãn. Nhóm nào ưu tiên và vẽ gì?

**Đáp án / tiêu chí.** A 1%, B 10%; không kết luận ca B kém từ mẫu 20, nhưng cần kiểm lại rủi ro và cỡ mẫu. Pareto theo số sự kiện để thấy nhóm lỗi; dùng bảng tỷ lệ ca kèm n; không lấy (1%+10%)/2, gộp là 5/320=1,5625%.

## QA04-1 | Xử lý NCR và quản lý hàng HOLD

NCR, nguyên nhân và COPQ · 35 phút · Bài trước: QA03-4

**Cách làm.** NCR là hồ sơ không phù hợp: yêu cầu, kết quả, lô/phạm vi, bằng chứng, kiểm soát và quyết định xử lý. Tách containment tức thời khỏi correction cho lô hiện tại và corrective action để không lặp. Kết quả kiểm lại không tự nhả lô; nhượng bộ phải có quyền duyệt và yêu cầu khách hàng nếu áp dụng.

**Bài tập.** Viết NCR có một kết quả 10,06 (giới hạn 10,05, chỉ là giả lập), một ô thiếu và kho muốn giao.

**Đáp án / tiêu chí.** Tạo 2 trạng thái: OOT và dữ liệu chưa hợp lệ; khoanh sản phẩm, báo người có quyền HOLD, thu mã máy/ca/thiết bị, lấy hồ sơ theo phiên bản, yêu cầu quyết định xử lý lô có ghi nhận.

## QA04-2 | Phân tích nguyên nhân phát sinh và nguyên nhân lọt

NCR, nguyên nhân và COPQ · 35 phút · Bài trước: QA04-1

**Cách làm.** 5 Why và biểu đồ nhân quả là cấu trúc đặt câu hỏi, không chứng minh nguyên nhân. Xây giả thuyết, điều kiện so sánh, cách kiểm và dữ liệu đối chứng. Phải hỏi tại sao phát sinh và vì sao cơ chế phát hiện/kiểm soát không chặn được.

**Bài tập.** Sau đổi mã, nhãn nhầm đơn hàng. Lấy 2 giả thuyết về phát sinh và 2 về lọt, đề xuất mỗi giả thuyết một bằng chứng.

**Đáp án / tiêu chí.** Phát sinh: profile in cũ còn, hoặc định danh lệnh sai; xem log đổi mã và dữ liệu đơn hàng. Lọt: checklist QC thiếu đối chiếu nhãn, hoặc đối chiếu sai nguồn; xem WI và hồ sơ ca độc lập. Không đổ lỗi thao tác viên khi chưa hiểu điều kiện làm việc.

## QA04-3 | Viết CAPA và kiểm hiệu lực

NCR, nguyên nhân và COPQ · 35 phút · Bài trước: QA04-2

**Cách làm.** CAPA trong giáo trình là cách quản lý hành động khắc phục/phòng tái diễn và rủi ro, không phải nói ISO buộc tên biểu mẫu. Chốt chủ việc, thời hạn, tiêu chí và bằng chứng đóng. Việc cập nhật WI hoặc đào tạo xong chỉ là xác nhận triển khai; cần nhìn số lô/kỳ sau thay đổi.

**Bài tập.** Lập tiêu chí đóng cho lỗi nhãn tái diễn. Thử với 3 lần đổi mã, có một lần thiếu log.

**Đáp án / tiêu chí.** Ví dụ giả: 3 lần đổi mã liên tiếp đúng đối chiếu, đủ các hồ sơ và không nhãn sai theo mẫu kiểm đã phê duyệt. Thiếu log thì chưa đủ chứng cứ; giữ mở và bổ sung kiểm độc lập sau thay đổi, không đóng vì đã họp.

## QA04-4 | COPQ và ưu tiên theo chi phí

NCR, nguyên nhân và COPQ · 45 phút · Bài trước: QA04-3

**Cách làm.** COPQ là chi phí chất lượng kém theo quy ước được tài chính/QA duyệt. Tách phế, làm lại, trả hàng và chi phí liên quan, gắn mã sự kiện để tránh trùng. Năng lực giải phóng từ thời gian chưa chắc thành tiền mặt. Các cụm bất thường như chỉ tiêu KSP KH trong JD phải hỏi định nghĩa nội bộ.

**Bài tập.** Một lô phế 300k, lô khác làm lại 150k, hồ sơ nhập thêm dòng 150k trùng. Lần khác giảm 105 phút nhập liệu/ngày. Tính COPQ hợp lệ và diễn giải lợi ích.

**Đáp án / tiêu chí.** COPQ 450k nếu 2 khoản hợp lệ và không trùng; 105 phút/ngày là thời gian đã giải phóng, cần biết khối lượng và chi phí tránh được mới tiền hóa. Dùng dữ liệu giả trong portfolio, không ghi số tiền Mabuchi chưa xác nhận.

## QA05-1 | Lập audit và lấy mẫu bằng chứng

Audit, khách hàng và phối hợp · 35 phút · Bài trước: QA04-4

**Cách làm.** Audit theo mục tiêu, phạm vi, tiêu chí và kế hoạch; lấy mẫu hồ sơ và quan sát tại điểm làm việc. Ghi tiêu chí, chứng cứ, và khoảng cách, không nhầm ý kiến cá nhân là không phù hợp. ISO 19011 là nguồn hướng dẫn audit; dựa vào quy định đơn vị để xác nhận thẩm quyền và tính độc lập.

**Bài tập.** Audit 2 trạm kiểm và 3 lô. Soạn 6 câu hỏi mở, đầu ra mỗi câu phải có bằng chứng.

**Đáp án / tiêu chí.** Hỏi bản WI đang dùng, đường dẫn bản chuẩn, ai duyệt thay đổi, trạng thái thiết bị, quy tắc HOLD và ai quyết định xuất. Đính mã form/lô, revision, ngày, ca hoặc ảnh được phép; tăng cỡ mẫu nếu thấy sai lặp.

## QA05-2 | Viết phát hiện audit và audit theo dõi

Audit, khách hàng và phối hợp · 35 phút · Bài trước: QA05-1

**Cách làm.** Phát hiện tốt liên kết yêu cầu cụ thể, bằng chứng khách quan và phát biểu lệch. Không tự gắn mức major/minor nếu quy tắc phân loại chưa có. Hoạt động theo dõi sau audit phải đóng vòng bằng hồ sơ hành động và hiệu lực.

**Bài tập.** R02 hiệu lực từ 1/12; trạm B ngày 13/12 dùng R01, hai phiếu được ghi. Viết phát hiện và một phép kiểm hiệu lực.

**Đáp án / tiêu chí.** Yêu cầu minh họa: dùng revision hiệu lực tại điểm sử dụng. Chứng cứ: trạm B đang có R01 và hai phiếu ca ngày 13/12. Phát hiện: kiểm soát phát hành/thu hồi chưa bảo đảm tại trạm. Sau sửa, lấy mẫu các ca/lô đã định và đối chiếu revision thực tế.

## QA05-3 | Tiếp nhận khiếu nại và đi hiện trường

Audit, khách hàng và phối hợp · 35 phút · Bài trước: QA05-2

**Cách làm.** Tiếp nhận đủ người liên hệ, mã hàng, cuộn/lô, ngày, mô tả, điều kiện sử dụng, ảnh/mẫu và số lượng. Bảo toàn mẫu/niêm phong theo phương thức được duyệt và bảo mật dữ liệu. Khi cần khảo sát, thống nhất phạm vi và an toàn. Không quy lỗi khách hàng hoặc cam kết bồi thường khi chưa có thẩm quyền.

**Bài tập.** Khách báo nhãn một cuộn sai nhưng chưa gửi ảnh hoặc mã cuộn. Soạn phản hồi lần đầu và danh sách cần xác minh.

**Đáp án / tiêu chí.** Xác nhận tiếp nhận và đầu mối, xin mã cuộn/đơn/ảnh cả nhãn và số lượng kèm điều kiện phát hiện; báo mốc cập nhật theo SLA hoặc mốc dự kiến đã được duyệt. Nội bộ rà lô liên quan, chưa khẳng định nguyên nhân/đổi trả.

## QA05-4 | 8D và giao tiếp với các bộ phận

Audit, khách hàng và phối hợp · 45 phút · Bài trước: QA05-3

**Cách làm.** 8D là khung xử lý vấn đề nếu khách/đơn vị yêu cầu: nhóm, mô tả, khoanh vùng, nguyên nhân và lọt lỗi, chọn/triển khai/kiểm hiệu lực, ngừa tái diễn, đóng và ghi nhận. Phân biệt báo cáo khách hàng với điều tra nội bộ. Phải có người phê duyệt trước khi gửi.

**Bài tập.** Lập ma trận một hành động mỗi nhóm QA, QC, sản xuất, kho, kinh doanh cho case R-033. Viết 3 mốc có bằng chứng.

**Đáp án / tiêu chí.** QA điều phối hồ sơ; QC đối chiếu/kiểm lại theo phê duyệt; sản xuất rà đổi mã; kho khóa xuất đúng phạm vi; kinh doanh phản hồi theo nội dung đã duyệt. Mốc tiếp nhận, containment xác minh, đóng theo hiệu lực; ghi vai người chốt từng mốc.

## QA06-1 | Báo cáo tuần Excel, Word và PowerPoint

Thực hành tổng hợp và phỏng vấn · 35 phút · Bài trước: QA05-4

**Cách làm.** Báo cáo cho quản lý phải cho thấy điều gì đổi, cỡ mẫu, ảnh hưởng, hành động và quyết định cần chốt. Trong Excel dùng Pivot/COUNTIFS theo nhóm; Word ghi bằng chứng và phê duyệt; PowerPoint trình bày 3 trang: xu hướng, sự cố, hành động. Không biến dashboard thành mục tiêu.

**Bài tập.** Dùng workbook V2 lập báo cáo 1 trang cho vụ R-033: số lượng/PPM nếu mẫu số là sản phẩm, chi phí hợp lệ, trạng thái CAPA và người duyệt.

**Đáp án / tiêu chí.** Tách dữ liệu mẫu giả, xác minh kỳ/đơn vị, kèm n dữ liệu thiếu; ghi COPQ không trùng; khoanh vấn đề còn mở và việc cần quyết định. Dùng sheet README, KPI, CAPA; báo 3 số chứ không nhồi toàn bộ tab.

## QA06-2 | Kiểm soát thay đổi và nhà cung cấp

Thực hành tổng hợp và phỏng vấn · 35 phút · Bài trước: QA06-1

**Cách làm.** Thay vật tư, nhà cung cấp hoặc thông số phải so yêu cầu kỹ thuật, xác nhận đầu vào, phê duyệt thử và kiểm ảnh hưởng tới chất lượng/khách hàng. QA ghi dấu mốc lô đầu, theo dõi riêng, cập nhật bản kiểm soát khi đã có quyền. Mẫu đạt không tự đồng nghĩa thay thế hoàn toàn.

**Bài tập.** Nhà cung cấp đổi mã hạt nhựa, có CoA nhưng chưa biết thông báo thay đổi. Nêu thứ tự xử lý.

**Đáp án / tiêu chí.** Nhận diện và tách lô, so mã/spec/kế hoạch kiểm hiện hành, hỏi người duyệt thay đổi và điều kiện khách, lập thử có phạm vi và tiêu chí theo nhà máy. Chưa đủ điều kiện thì chưa phát hành. CoA là một bằng chứng, không thay mọi phép kiểm.

## QA06-3 | Bài tổng hợp từ phát hiện đến đóng

Thực hành tổng hợp và phỏng vấn · 35 phút · Bài trước: QA06-2

**Cách làm.** Thực hành ở vai QA mới: từ dữ liệu bất thường, giao việc, hồ sơ, phản hồi khách đến audit hiệu lực. Đánh giá theo 20 điểm truy xuất, 20 dữ liệu, 20 nguyên nhân, 20 hiệu lực, 20 giao tiếp; không cho điểm cho việc liệt kê thuật ngữ.

**Bài tập.** Trong 60 phút: từ case R-033 lập NCR, kế hoạch HOLD, 5 Why với bằng chứng, update khách, CAPA và bằng chứng đóng. Ai phê duyệt nhả lô?

**Đáp án / tiêu chí.** Đạt tối thiểu 80/100 theo rubric, và không có 3 lỗi chặn: tự nhả lô, xóa số liệu gốc, khẳng định nguyên nhân khi chưa kiểm. Lô chỉ nhả theo quy trình và người duyệt; nếu thiếu quyết định, giữ trạng thái mở.

## QA06-4 | Phỏng vấn và kế hoạch 30–60–90

Thực hành tổng hợp và phỏng vấn · 45 phút · Bài trước: QA06-3

**Cách làm.** Câu chuyện tốt: bối cảnh, việc mình sở hữu, cách xác minh, kết quả và điều muốn bổ sung. Bám sát hồ sơ đã xác nhận: vai trò giám tra viên nội bộ và đối ứng giám tra khách hàng, quản lý tổ hiệu chuẩn/cân chỉnh thiết bị đo và đào tạo tại Mabuchi, chứng nhận đào tạo ISO/IEC 17025 (2026), kinh nghiệm thống kê lỗi Auto (Excel/VBA) và quét mã vạch truy xuất RE7 tại Fujikura. Dùng INEX cho chuẩn hóa đo (60→30 giây/hạng mục, 1→16 mẫu/lượt gá là hai số riêng); OGP (120→15 phút/ngày) và tổng hợp báo cáo khách hàng định kỳ (3 ngày→2 giờ/tháng) cho độ tin cậy dữ liệu; trung thực phần chưa trực tiếp sở hữu như đóng CAPA hay khiếu nại sản phẩm cáp đầu-cuối.

**Bài tập.** Trả lời 90 giây vì sao chuyển từ Tổ trưởng kiểm tra sang Nhân viên Nghiệp vụ Chất lượng; rồi nêu 3 câu hỏi cho HR và một kế hoạch 30–60–90 ngày.

**Đáp án / tiêu chí.** Nêu cầu nối tự nhiên giữa nền tảng giám tra nội bộ, quản lý hiệu chuẩn thiết bị đo, chứng nhận ISO/IEC 17025 (2026), chuẩn hóa hồ sơ/dữ liệu (3 ngày→2 giờ/tháng, 120→15 phút/ngày) và truy xuất mã vạch RE7 với mục tiêu phát triển chuyên sâu về hệ thống QMS. Hỏi phân bổ audit/khiếu nại/xưởng, ai giữ/nhả lô, lương cố định/BHXH/lịch thứ Bảy và OT. 30 ngày quan sát dữ liệu và WI; 60 ngày xử lý nhóm việc có hướng dẫn; 90 ngày theo dõi một hành động có chứng cứ.

## QA07-1 | Đọc Giấy chứng nhận Hiệu chuẩn ISO/IEC 17025 & Xử lý OOT thiết bị đo

Hiệu chuẩn ISO/IEC 17025, IQC/AQL & Thực chiến hiện trường · 40 phút · Bài trước: QA06-4

**Cách làm.** Theo ISO/IEC 17025, hiệu chuẩn khác với chỉnh sửa thiết bị (Adjustment): Giấy chứng nhận hiệu chuẩn (Calibration Certificate) phải thể hiện liên kết chuẩn đo lường (Metrological Traceability), điều kiện môi trường, sai số ở các điểm đo và độ không đảm bảo đo mở rộng U. Không chỉ nhìn tem còn hạn; giữa hai kỳ hiệu chuẩn cần thực hiện kiểm tra giữa kỳ (Intermediate Check) bằng dưỡng chuẩn để phát hiện trôi sai số sớm. Khi thiết bị rơi hỏng hoặc mất xác nhận khả năng đo, phải cô lập ngay và thực hiện Đánh giá ảnh hưởng hồi tố (Retroactive Assessment) đối với toàn bộ lô đã đo kể từ lần kiểm xác nhận đạt gần nhất.

**Bài tập.** Nhận Giấy chứng nhận hiệu chuẩn panme 0–25mm còn hạn 6 tháng, nhưng ở điểm đo 10mm có sai lệch +0.015mm và U = 0.008mm trong khi dung sai vỏ cáp là ±0.03mm. Bạn kiểm tra gì và xử lý thế nào nếu giữa ca panme bị rơi?

**Đáp án / tiêu chí.** Kiểm tỷ số năng lực đo (|sai số| + U = 0.023mm chiếm ~77% bán dung sai 0.03mm — rủi ro phán định sai cao tại vùng sát ngưỡng, cần báo cấp có thẩm quyền xem xét phương pháp đo hoặc Guardbanding). Nếu panme bị rơi giữa ca: dán nhãn cách ly/HOLD ngay thiết bị, kiểm tra lại bằng thiết bị dự phòng đã xác nhận, và lập danh sách toàn bộ cuộn đã đo từ lần Intermediate Check đạt gần nhất để thực hiện Retroactive Assessment theo phê duyệt.

## QA07-2 | Kiểm soát đầu vào (IQC), CoA & Lấy mẫu AQL theo ISO 2859-1

Hiệu chuẩn ISO/IEC 17025, IQC/AQL & Thực chiến hiện trường · 40 phút · Bài trước: QA07-1

**Cách làm.** Kiểm soát chất lượng đầu vào (Incoming Inspection / IQC) bảo vệ dây chuyền khỏi phế phẩm hàng loạt ngay từ hạt nhựa PVC/XLPE/LSZH và đồng rod. CoA (Certificate of Analysis) từ nhà cung cấp là chứng từ bắt buộc để đối chiếu mã lô, ngày sản xuất và các chỉ tiêu hóa-lý, nhưng CoA không thay thế các phép kiểm xác nhận tại nhà máy theo kế hoạch kiểm. Khi áp dụng kế hoạch lấy mẫu chấp nhận AQL theo ISO 2859-1 (cần tra theo cỡ lô, bậc kiểm tra I/II/III và mức AQL được phê duyệt như 0.65 hoặc 1.0), lô không đạt hoặc chưa đủ chứng từ phải đưa ngay vào khu vực cách ly (Quarantine) có nhận diện rõ ràng.

**Bài tập.** Lô 3,500 bao hạt nhựa PVC về kho kèm CoA ghi đủ chỉ tiêu, nhưng 2 bao có dấu hiệu ẩm rách và mã lô trên bao lệch 1 ký tự so với CoA. Nêu thứ tự 4 bước xử lý của QA.

**Đáp án / tiêu chí.** 1. Không nhập tự do vào sản xuất; tách riêng lô hàng vào khu vực cách ly (Quarantine) và gắn nhãn HOLD chờ xác minh. 2. Chụp ảnh bao bì rách ẩm, nhãn bao và CoA để lập hồ sơ bất thường đầu vào, liên hệ thu mua/nhà cung cấp đối chiếu chứng từ gốc. 3. Áp dụng kế hoạch kiểm xác nhận đầu vào (kiểm độ ẩm/ngoại quan hạt nhựa và đối chiếu mã lô) theo mức lấy mẫu đã duyệt. 4. Chỉ cho phép sử dụng hoặc trả hàng khi có quyết định Disposition của người có thẩm quyền.

## QA07-3 | Liên kết PFMEA – Control Plan, FAI & Nhượng bộ (Concession)

Hiệu chuẩn ISO/IEC 17025, IQC/AQL & Thực chiến hiện trường · 40 phút · Bài trước: QA07-2

**Cách làm.** Trong hệ thống QA bài bản, PFMEA phân tích rủi ro từng công đoạn (như sai tỷ lệ nén đùn, đứt băng Mica, in sai nhãn), từ đó xác định đặc tính CTQ và phương pháp ngăn ngừa/phát hiện đưa thẳng vào Control Plan và WI tại trạm. Khi chạy mã hàng mới, đổi khuôn/nhựa hoặc sau sửa chữa lớn máy đùn, bắt buộc thực hiện Kiểm tra mẫu đầu tiên (FAI - First Article Inspection) trước khi cho sản xuất hàng loạt. Nếu phát sinh sai lệch nhẹ không ảnh hưởng an toàn/chức năng, không được tự ý bỏ qua mà phải lập hồ sơ xin Nhượng bộ (Concession) có chữ ký phê duyệt của người có thẩm quyền (và khách hàng nếu hợp đồng quy định).

**Bài tập.** Sau khi đổi nhà cung cấp băng chống cháy Mica, dây chuyền định chạy luôn 20km cáp chống cháy. Tại sao QA yêu cầu dừng ở bước FAI và khi có lệch nhẹ ngoại quan vỏ ngoài thì cần thủ tục gì?

**Đáp án / tiêu chí.** Đổi nhà cung cấp vật tư là thay đổi 4M (Material) đòi hỏi Change Control và FAI trên mẫu đầu để xác nhận khả năng bọc/quấn không rách băng và đạt thử nghiệm trước khi chạy 20km hàng loạt (tránh tạo phế lớn). Nếu mẫu có lệch nhẹ ngoại quan ngoài quy cách, QA không tự nhả lô; phải mở NCR, đề xuất xin Nhượng bộ (Concession) nêu rõ phạm vi số cuộn/mét, bằng chứng thử nghiệm đạt an toàn điện-cơ và xin phê duyệt bằng văn bản trước khi xuất.

## QA07-4 | Xử lý áp lực nhả lô, Chuyển vai Tổ trưởng QC → QA & Tiếng Anh QA

Hiệu chuẩn ISO/IEC 17025, IQC/AQL & Thực chiến hiện trường · 45 phút · Bài trước: QA07-3

**Cách làm.** Thực tế nhà máy thường xảy ra xung đột khi xe giao hàng chờ nhưng kết quả thử dài giờ (như Hot Set Test / Aging) chưa xong hoặc số đo nằm sát ngưỡng cần xét Guardbanding. Nguyên tắc vàng của QA: bảo toàn dữ liệu gốc, bám đúng quy trình phê duyệt Release/Concession, giữ thái độ hợp tác tìm giải pháp khoanh vùng thay vì đối đầu cảm xúc. Đồng thời, nắm vững từ khóa tiếng Anh QA thông dụng (Containment, RCA, Corrective Action, Calibration Traceability, Guardbanding, Concession, CoA) giúp đọc hiểu tài liệu kỹ thuật/tiêu chuẩn IEC và viết email phản hồi khách hàng chuẩn mực.

**Bài tập.** Trưởng ca sản xuất đề nghị 'cho xuất tạm 5 cuộn cáp trước vì xe đang chờ, lát nữa có kết quả Aging Test thì bù hồ sơ sau'. Bạn phản hồi thế nào bằng cả nguyên tắc QMS và giải pháp phối hợp thực tế?

**Đáp án / tiêu chí.** Từ chối khéo léo nhưng kiên quyết theo nguyên tắc: không Release khi phép thử bắt buộc chưa hoàn tất vì rủi ro khiếu nại và mất hiệu lực QMS (lưu trạng thái HOLD). Giải pháp phối hợp: kiểm tra ngay xem còn cuộn thuộc lô đã hoàn tất đủ phép thử trước đó để ưu tiên xuất thay thế không, đồng thời xin xác nhận mốc giờ hoàn tất thử nghiệm từ Lab để báo kế hoạch/kinh doanh hẹn lại lịch xe; nếu bắt buộc xuất sớm có rủi ro, chuyển đúng cấp có thẩm quyền ký quyết định theo quy trình chứ QA không tự ký nhả.

## Dòng chảy công việc QA hệ thống (6 chặng)

### 1. Xác nhận yêu cầu

Đầu vào: mã hàng, đơn hàng, tiêu chuẩn/bản, tiêu chí khách. Đầu ra: kế hoạch kiểm/CTQ có người duyệt. Nếu chưa rõ bản áp dụng, không tự suy từ catalogue.

**Điểm bàn giao:** QA phối hợp kỹ thuật/QC; tiêu chí có nguồn và revision.

### 2. Vật tư và đầu công đoạn

Ví dụ: xác nhận lô vật tư, chứng từ, thiết bị và hướng dẫn tại trạm, điều kiện kiểm mẫu đầu. Kích thước và kiểm ngoại quan theo phương thức duyệt.

**Điểm bàn giao:** QC ghi hồ sơ hiện hành; nếu thiếu bằng chứng, báo chờ xác nhận.

### 3. Kiểm trong quá trình

Dữ liệu theo cuộn, máy, ca, mã hàng, thiết bị. Ví dụ dây/cáp: ruột dẫn, độ dày/đường kính, bề mặt, nhãn và phép thử liên quan từng họ sản phẩm.

**Điểm bàn giao:** Phân biệt giới hạn sản phẩm và xu hướng quá trình; lưu ngoại lệ và phạm vi.

### 4. Kiểm cuối và quyết định xuất

Đối chiếu lệnh, nhãn, cuộn, kết quả thử bắt buộc và hồ sơ đã duyệt. Lô không phù hợp giữ riêng; không giải phóng theo áp lực lịch giao.

**Điểm bàn giao:** Người có thẩm quyền chốt theo quy định, QA không tự mặc định có quyền.

### 5. Khiếu nại hoặc lỗi phát hiện

Xác nhận thông tin, truy xuất, ngăn lỗi lọt, NCR và chứng cứ. Phân biệt nguyên nhân tạo lỗi và không phát hiện. Thảo luận hành động với tổ liên quan.

**Điểm bàn giao:** Khách nhận phản hồi theo mốc, không tự hứa đổi trả.

### 6. Audit và kiểm hiệu lực

Lấy mẫu có tiêu chí; bám bằng chứng, cập nhật tài liệu sau duyệt và kiểm CAPA qua lô/kỳ. COPQ và xu hướng báo lại cho quản lý.

**Điểm bàn giao:** Chỉ đóng khi đủ bằng chứng; nếu chưa đủ, nêu chủ việc và mốc tiếp theo.

## Tình huống thường lỗi tại CADIVI (QA / Lab / Hệ thống)

### QAF-01 | Sai lệch nhiệt độ quy chiếu khi đo Điện trở ruột dẫn R20 (Phòng thử điện & Lab (IEC 60228))

- **Nguy cơ:** Mẫu vừa ra khỏi máy kéo/đùn còn ấm (32–38°C) hoặc đo buổi trưa nóng nhưng chưa ổn nhiệt đủ thời gian; áp nhầm hệ số nhiệt độ đồng (0.00393/°C) cho lõi nhôm (0.00403/°C).
- **Kiểm soát QA:** Kiểm tra điều kiện ổn nhiệt mẫu theo phương pháp chuẩn, tách rõ nhiệt độ phòng và nhiệt độ mẫu, đối chiếu đúng hệ số vật liệu Cu/Al và ghi nguyên giá trị đo gốc trước quy đổi.

### QAF-02 | Thiên lệch lấy mẫu đầu cuộn (Sampling Bias) bỏ sót lỗi giữa cuộn (Đùn cách điện / Vỏ ngoài (IPQC))

- **Nguy cơ:** Chỉ cắt mẫu đầu cuộn hoặc cuối cuộn; các lỗi thoáng qua giữa cuộn (lệch tâm tức thời, rỗ khí do ẩm, mất chữ in phun hoặc thủng lỗ kim) lọt sang công đoạn sau hoặc ra khách hàng.
- **Kiểm soát QA:** Đối chiếu log Spark Tester / Laser Gauge theo chiều dài cuộn (Meter Mark) để bắt điểm nghi ngờ giữa cuộn; tách kết quả đầu cuộn khỏi kết luận toàn cuộn.

### QAF-03 | Ca đêm dùng bản WI hoặc tiêu chuẩn cũ đã bị thay thế (Kiểm soát tài liệu tại hiện trường)

- **Nguy cơ:** Bản điện tử trên hệ thống đã lên Revision mới nhưng bảng treo tại máy hoặc file Excel ca sản xuất vẫn lưu bản cũ, khiến dung sai hoặc tần suất đo sai lệch.
- **Kiểm soát QA:** Kiểm tra hiện trường đa ca ngay sau khi phát hành Revision mới, thu hồi bản cứng lỗi thời, đặt trạng thái HOLD cho các cuộn đã kiểm bằng bản cũ để đánh giá lại.

### QAF-04 | Dụng cụ đo hết hạn hiệu chuẩn hoặc rơi hỏng giữa ca (Đo lường & Hiệu chuẩn (ISO/IEC 17025))

- **Nguy cơ:** Tiếp tục ghi nhận kết quả bằng panme, đồng hồ đo điện trở hay máy đo quang học khi thiết bị đã mất xác nhận khả năng đo.
- **Kiểm soát QA:** Ngừng dùng và dán nhãn cách ly thiết bị ngay; truy xuất danh sách toàn bộ lô/cuộn đã đo kể từ lần xác nhận đạt gần nhất để đánh giá rủi ro hồi tố (Retroactive Assessment) và đo lại.

### QAF-05 | Tự làm tròn số đo sát LSL/USL bỏ qua độ không đảm bảo đo (Đánh giá phù hợp sát ngưỡng giới hạn)

- **Nguy cơ:** Số đo nằm ngay mép giới hạn (ví dụ 10.054 với USL 10.05) bị tự ý làm tròn thành PASS mà không áp dụng quy tắc quyết định (Decision Rule / Guardbanding).
- **Kiểm soát QA:** Không tự sửa hoặc làm tròn kết quả gốc; áp dụng đúng Decision Rule đã duyệt theo tiêu chuẩn/hợp đồng hoặc chuyển cấp có thẩm quyền phán định.

### QAF-06 | Thả hàng sớm (Premature Release) trước khi đủ kết quả thử dài giờ (Kho thành phẩm & Phê duyệt xuất (OQC))

- **Nguy cơ:** Do áp lực xe chờ xuất hàng, cuộn cáp XLPE hoặc lô nhựa mới được cho xuất trước khi hoàn tất phép thử Hot Set Test / Aging Oven.
- **Kiểm soát QA:** Khóa trạng thái HOLD hệ thống đối với các phép thử bắt buộc chưa đóng; tách rõ quyền cho phép xuất hàng có điều kiện (chỉ khi có phê duyệt chính thức theo quy định).

### QAF-07 | Đứt chuỗi truy xuất khi chia cuộn (Cut-Length) hoặc ghép nhiều lô bán thành phẩm (Truy xuất nguồn gốc & Chia cuộn)

- **Nguy cơ:** Một rulo thành phẩm cắt chia từ nhiều cuộn mẹ hoặc ghép từ nhiều lô nhựa khác nhau nhưng tem mới chỉ ghi 1 mã lô duy nhất.
- **Kiểm soát QA:** Ghi đủ ánh xạ nhiều-một (Parent Lot -> Child Reels) tại công đoạn cắt/đóng cuộn; khi có khiếu nại một cuộn con, mở rộng HOLD toàn bộ cây phả hệ liên quan.

### QAF-08 | Trộn lẫn lỗi dữ liệu (DATA_ERROR) với tỷ lệ hỏng thật và cộng trùng COPQ (Báo cáo dữ liệu chất lượng & COPQ)

- **Nguy cơ:** Ô trống, nhập sai đơn vị (mm vs cm) bị tính thành OOT/FAIL làm méo Pareto; đồng thời tính trùng chi phí làm lại (Rework) với phế liệu (Scrap) khiến báo cáo COPQ sai lệch.
- **Kiểm soát QA:** Tách riêng cờ DATA_ERROR để xác minh dữ liệu trước khi tính tỷ lệ lỗi; chuẩn hóa bảng kê COPQ không cộng trùng giữa tái chế, sửa lại và hủy bỏ.

### QAF-09 | Chỉ tin CoA nhà cung cấp hạt nhựa/đồng rod mà bỏ kiểm xác nhận đầu vào hoặc mẫu FAI (Kiểm soát đầu vào (IQC) & Nhà cung cấp)

- **Nguy cơ:** Chứng từ CoA đẹp nhưng bao vật tư bị ẩm, lẫn tạp chất hoặc khác lô thực tế; khi đưa thẳng vào máy đùn hoặc kéo sợi sẽ gây rỗ khí, đứt dây hàng loạt.
- **Kiểm soát QA:** Đối chiếu mã lô thực tế với CoA, áp dụng kiểm xác nhận đầu vào theo kế hoạch lấy mẫu đã duyệt, cách ly Quarantine lô nghi ngờ và bắt buộc chạy FAI khi đổi vật tư hoặc nhà cung cấp.

### QAF-10 | Dùng nhầm mức kiểm AQL hoặc gộp kết quả đo lại để làm đẹp báo cáo (Lấy mẫu AQL & Phán định lô)

- **Nguy cơ:** Giảm cỡ mẫu tùy tiện khi bận việc hoặc thay kết quả xấu bằng lần đo lại tốt nhất khiến lô lỗi lọt qua OQC hoặc làm sai lệch xu hướng chất lượng.
- **Kiểm soát QA:** Tuân thủ đúng cỡ mẫu n và ngưỡng Ac/Re theo kế hoạch lấy mẫu/AQL đã duyệt; lưu giữ toàn bộ giá trị đo gốc và chỉ xử lý lô qua NCR/Disposition có phê duyệt.
