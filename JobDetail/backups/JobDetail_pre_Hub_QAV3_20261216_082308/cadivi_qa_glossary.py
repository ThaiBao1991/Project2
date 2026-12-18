"""Song ngữ QA sản xuất; chỉ ghi ví dụ minh họa, không gán cho CADIVI."""
CATEGORY = "QA hệ thống & Kiểm tra dây cáp"

_ROWS = [
    ('QA', 'Quality Assurance', 'Đảm bảo chất lượng', 'QA01-1', ['đảm bảo chất lượng'], 'Xây dựng và duy trì cách làm để yêu cầu chất lượng được đáp ứng nhất quán.', 'Rà WI, cách đào tạo và hồ sơ khi các ca dùng phương pháp đo khác nhau.'),
    ('QC', 'Quality Control', 'Kiểm soát chất lượng', 'QA01-1', ['kiểm soát chất lượng'], 'Kiểm tra hoặc thử nghiệm để biết sản phẩm hay quá trình có đáp ứng yêu cầu.', 'Đo hạng mục quy định và ghi kết quả theo từng cuộn.'),
    ('QMS', 'Quality Management System', 'Hệ thống quản lý chất lượng', 'QA01-2', ['hệ thống quản lý chất lượng', 'hệ thống chất lượng'], 'Tập hợp quá trình, trách nhiệm và tài liệu để quản lý chất lượng.', 'Nối yêu cầu khách hàng, phương pháp kiểm, hồ sơ và xử lý bất thường.'),
    ('Document Control', 'Document Control', 'Kiểm soát tài liệu', 'QA01-4', ['kiểm soát tài liệu', 'quản lý phiên bản tài liệu'], 'Quản lý soạn, duyệt, ban hành, sửa đổi và thu hồi bản lỗi thời.', 'Sau khi đổi WI V17 lên V18, kiểm thực địa để chắc ca đêm đã dùng đúng bản.'),
    ('Documented Information', 'Documented Information', 'Thông tin dạng văn bản', 'QA01-2', ['thông tin dạng văn bản'], 'Thông tin cần kiểm soát, gồm cả tài liệu hướng dẫn và thông tin lưu làm bằng chứng.', 'WI chỉ cách đo; biên bản đo đã điền lưu kết quả thực tế.'),
    ('WI', 'Work Instruction', 'Hướng dẫn công việc', 'QA01-3', ['hướng dẫn kiểm tra', 'bản thuyết minh kiểm tra', 'hướng dẫn thao tác'], 'Mô tả thao tác cụ thể đủ để hai người thực hiện theo cùng phương pháp.', 'Ghi vị trí đo, cách gá, dụng cụ, đơn vị và cách xử lý khi bất thường.'),
    ('Quality Record', 'Quality Record', 'Hồ sơ, biên bản chất lượng', 'QA01-3', ['hồ sơ chất lượng', 'biên bản chất lượng', 'hồ sơ kiểm tra'], 'Bằng chứng đã thực hiện và ghi nhận kết quả; khác biểu mẫu chưa điền.', 'Biên bản liên kết mã mẫu, cuộn, giờ, thiết bị và kết quả gốc.'),
    ('Revision', 'Revision', 'Phiên bản sửa đổi', 'QA01-4', ['mã phiên bản', 'phiên bản sửa đổi', 'bản sửa đổi'], 'Chỉ báo giúp nhận diện phiên bản và thời điểm áp dụng.', 'V18 đã duyệt không đồng nghĩa V17 đã rút khỏi điểm sử dụng.'),
    ('Change Control', 'Change Control', 'Kiểm soát thay đổi', 'QA06-2', ['kiểm soát thay đổi'], 'Đánh giá ảnh hưởng, phê duyệt và xác nhận thay đổi trước khi áp dụng theo quy trình.', 'Đổi nhựa cách điện: rà yêu cầu khách, kế hoạch kiểm và lô đầu.'),
    ('Inspection Plan', 'Inspection Plan', 'Kế hoạch kiểm tra', 'QA02-2', ['kế hoạch kiểm tra', 'phương án kiểm tra', 'kế hoạch kiểm'], 'Xác định hạng mục, phương pháp, tần suất, lấy mẫu, tiêu chí và hành động khi không đạt.', 'Có hạng mục đo đường kính thì phải biết vị trí đo, đơn vị và điều kiện chấp nhận.'),
    ('Sampling Plan', 'Sampling Plan', 'Kế hoạch lấy mẫu', 'QA02-2', ['kế hoạch lấy mẫu', 'tần suất lấy mẫu'], 'Quy định cách chọn và số lượng mẫu theo yêu cầu được duyệt; không mặc định lô nào cũng cùng một cỡ mẫu.', 'Xác định kiểm đầu ca, theo lô hay theo thay đổi tùy kế hoạch của sản phẩm.'),
    ('Acceptance Criteria', 'Acceptance Criteria', 'Tiêu chí chấp nhận', 'QA02-2', ['tiêu chí chấp nhận', 'tiêu chí đạt', 'tiêu chí nghiệm thu'], 'Điều kiện dùng để quyết định đạt hoặc không đạt theo yêu cầu và phiên bản áp dụng.', 'Ghi cả giá trị, đơn vị, điều kiện thử và nguồn tiêu chí.'),
    ('Traceability', 'Traceability', 'Truy xuất nguồn gốc sản phẩm', 'QA02-4', ['truy xuất nguồn gốc', 'truy xuất lô', 'truy xuất cuộn'], 'Nối vật tư, lệnh sản xuất, công đoạn, kết quả kiểm và thành phẩm qua mã nhận diện.', 'Từ cuộn R-033 tìm ngược lô nhựa và tìm xuôi các cuộn cùng điều kiện.'),
    ('Lot Number', 'Lot Number', 'Mã lô sản xuất', 'QA02-4', ['mã lô', 'mã cuộn'], 'Mã nhận diện phục vụ truy xuất; mã lô và mã từng cuộn có thể là hai tầng khác nhau.', 'Lô L2603 chứa nhiều cuộn, từng cuộn vẫn cần mã riêng để khoanh vùng.'),
    ('Conductor Resistance', 'Conductor Resistance', 'Điện trở ruột dẫn', 'QA02-3', ['điện trở ruột dẫn', 'điện trở dây dẫn'], 'Đại lượng khác với điện trở cách điện; so sánh đúng đơn vị, chiều dài và nhiệt độ quy chiếu theo phương pháp.', 'Chưa đối chiếu điều kiện thì chưa so trực tiếp hai kết quả đo.'),
    ('Insulation Resistance', 'Insulation Resistance', 'Điện trở cách điện', 'QA02-3', ['điện trở cách điện'], 'Đặc tính liên quan mức cản dòng rò của hệ cách điện theo phương pháp thử.', 'Đọc đúng điều kiện thử và đơn vị; không thay bằng chỉ số điện trở ruột dẫn.'),
    ('Hi-Pot', 'Dielectric Withstand Test / Hi-Pot', 'Thử chịu điện áp', 'QA02-3', ['hipot', 'hi pot', 'thử chịu điện áp', 'chịu điện áp', 'withstand voltage'], 'Kiểm tra khả năng chịu điện áp theo tiêu chuẩn và phương pháp áp dụng.', 'Phân biệt phép thử chịu điện áp với phép đo điện trở cách điện; thao tác theo quy trình an toàn được duyệt.'),
    ('Insulation Thickness', 'Insulation Thickness', 'Chiều dày cách điện', 'QA02-1', ['chiều dày cách điện', 'độ dày cách điện'], 'Chiều dày lớp cách điện; tiêu chí có thể tách vị trí nhỏ nhất và giá trị trung bình.', 'Tách độ dày trung bình với điểm mỏng nhất khi đọc phiếu kiểm.'),
    ('Calibration', 'Calibration', 'Hiệu chuẩn', 'QA03-1', ['hiệu chuẩn'], 'Thiết lập quan hệ giữa chỉ thị và giá trị chuẩn, gắn với độ không đảm bảo đo; không đồng nghĩa chỉnh máy.', 'Xem chứng chỉ, phạm vi và kết quả hiệu chuẩn trước khi ra quyết định dùng dụng cụ.'),
    ('Verification', 'Verification of Measuring Equipment', 'Xác nhận thiết bị đáp ứng yêu cầu sử dụng', 'QA03-1', ['xác nhận thiết bị đo', 'xác nhận khả năng đo', 'kiểm tra xác nhận thiết bị'], 'Kiểm bằng chứng rằng thiết bị đáp ứng yêu cầu đo cụ thể; có thể dùng kết quả hiệu chuẩn cùng các điều kiện khác.', 'Chứng chỉ còn hiệu lực nhưng dải hoặc sai số vẫn có thể không phù hợp hạng mục.'),
    ('Measurement Uncertainty', 'Measurement Uncertainty', 'Độ không đảm bảo đo', 'QA03-2', ['độ không đảm bảo đo'], 'Tham số đặc trưng cho độ phân tán của các giá trị có thể quy cho đại lượng đo, theo mô hình đã sử dụng.', 'Kết quả sát giới hạn cần áp dụng quy tắc quyết định, không tự trừ độ không đảm bảo.'),
    ('Decision Rule', 'Conformity Decision Rule', 'Quy tắc quyết định sự phù hợp', 'QA03-2', ['quy tắc quyết định', 'quy tắc gần giới hạn', 'quy tắc chấp nhận'], 'Quy định cách xét độ không đảm bảo đo khi kết luận phù hợp theo yêu cầu áp dụng.', 'Nếu chưa rõ quy tắc cho kết quả sát giới hạn, hỏi người có thẩm quyền thay vì tự làm tròn để đạt.'),
    ('Specification Limit', 'Specification Limit', 'Giới hạn kỹ thuật', 'QA03-4', ['giới hạn kỹ thuật', 'LSL', 'USL', 'giới hạn quy cách'], 'LSL là giới hạn kỹ thuật dưới; USL là giới hạn kỹ thuật trên. Chúng đến từ yêu cầu sản phẩm, không phải giới hạn kiểm soát thống kê.', 'Xu hướng ổn định vẫn có thể tạo sản phẩm không đạt nếu quá trình lệch tâm.'),
    ('Control Chart', 'Control Chart', 'Biểu đồ kiểm soát', 'QA03-4', ['biểu đồ kiểm soát', 'đường kiểm soát', 'UCL', 'LCL'], 'Dùng dữ liệu theo thời gian để tìm tín hiệu quá trình; UCL/LCL không phải dung sai sản phẩm.', 'Điểm vượt UCL báo cần điều tra quá trình, không tự kết luận cuộn không đạt.'),
    ('Data Error', 'Data Error', 'Lỗi dữ liệu', 'QA03-3', ['DATA_ERROR', 'lỗi dữ liệu', 'dữ liệu thiếu'], 'Ô trống, sai đơn vị, sai kiểu hoặc thiếu nhận diện là vấn đề dữ liệu, chưa phải kết luận phẩm chất sản phẩm.', 'Bản ghi rỗng đưa vào danh sách cần xác minh; không tính là FAIL hay PASS.'),
    ('OOT', 'Out of Tolerance', 'Ngoài dung sai', 'QA03-3', ['ngoài dung sai', 'vượt dung sai'], 'Trong workbook QA này, chỉ phép đo hợp lệ nằm ngoài tiêu chí. Khi nói về thiết bị, OOT có thể là chuẩn/thiết bị ngoài dung sai; phải phân biệt ngữ cảnh.', 'Một dòng đo hợp lệ quá giới hạn khác với dòng thiếu giá trị.'),
    ('Nonconformity', 'Nonconformity', 'Sự không phù hợp', 'QA04-1', ['sự không phù hợp', 'điểm không phù hợp', 'non-conformity'], 'Yêu cầu xác định được không được đáp ứng; cần chỉ rõ yêu cầu và bằng chứng.', 'Chỉ ra bản WI đang dùng, bản đã duyệt và bằng chứng điểm đo chưa đúng phương pháp.'),
    ('NCR', 'Nonconformity Report', 'Phiếu không phù hợp', 'QA04-1', ['phiếu không phù hợp', 'biên bản không phù hợp', 'nonconformance report'], 'Hồ sơ ghi nhận việc không phù hợp, phạm vi, cách ly và phân công xử lý.', 'Mở phiếu cho cuộn nghi lỗi, liên kết kết quả gốc và người có quyền xử lý.'),
    ('HOLD', 'Quality Hold', 'Tạm giữ hàng', 'QA04-1', ['hàng giữ', 'giữ lô', 'tạm giữ lô', 'tạm giữ hàng'], 'Trạng thái tạm khóa nhận diện/quyền sử dụng hoặc giao hàng trong khi xác minh; chưa phải phán quyết hủy.', 'Đánh dấu các cuộn liên quan và rà tồn kho, sản xuất dở dang, hàng đã giao.'),
    ('Containment', 'Containment', 'Khoanh vùng và ngăn lọt tạm thời', 'QA04-1', ['khoanh vùng', 'chặn lọt', 'ngăn lọt tạm thời'], 'Hành động trước mắt để lỗi đã phát hiện không tiếp tục lan hoặc tới khách trong lúc tìm nguyên nhân.', 'Giữ các cuộn nghi ảnh hưởng và kiểm tra hàng đã rời xưởng theo quy trình.'),
    ('Disposition', 'Nonconforming Product Disposition', 'Quyết định xử lý hàng không phù hợp', 'QA04-1', ['quyết định xử lý hàng', 'phán định xử lý'], 'Quyết định theo thẩm quyền về làm lại, loại bỏ hoặc xử lý khác được cho phép.', 'Người phát hiện lập hồ sơ; chỉ người được phân quyền quyết định hướng xử lý.'),
    ('Release', 'Product Release', 'Cho phép xuất hàng hoặc chuyển công đoạn', 'QA04-1', ['cho phép xuất hàng', 'nhả lô', 'giải phóng lô'], 'Xác nhận đã đáp ứng tiêu chí và có phê duyệt phù hợp trước khi hàng được sử dụng/giao.', 'Không tự bỏ trạng thái HOLD khi mới có kết quả một mẫu đo lại.'),
    ('RCA', 'Root Cause Analysis', 'Phân tích nguyên nhân gốc', 'QA04-2', ['phân tích nguyên nhân gốc', 'nguyên nhân gốc'], 'Dùng dữ liệu để kiểm tra giả thuyết nguyên nhân, không chỉ ghi một nhận định có vẻ hợp lý.', 'So sánh phiên bản tài liệu, ca, khuôn và mẫu để loại trừ giả thuyết.'),
    ('Occurrence Cause', 'Occurrence Cause', 'Nguyên nhân phát sinh', 'QA04-2', ['nguyên nhân phát sinh'], 'Yếu tố khiến lỗi được tạo ra.', 'Thông số ổn định trở lại sau bảo trì chưa đủ; cần bằng chứng liên hệ thông số với chiều dày.'),
    ('Escape Cause', 'Escape Cause', 'Nguyên nhân lọt lỗi', 'QA04-2', ['nguyên nhân lọt', 'nguyên nhân lọt lỗi', 'nguyên nhân không phát hiện'], 'Yếu tố khiến hệ thống kiểm soát không phát hiện được lỗi đã phát sinh.', 'Có thể lỗi xuất hiện ở vị trí ngoài các điểm kiểm theo WI khi đó.'),
    ('Correction', 'Correction', 'Sửa lỗi đã phát hiện', 'QA04-3', ['sửa lỗi đã phát hiện', 'sửa lỗi tức thời'], 'Xử lý vấn đề đang tồn tại, khác hành động loại nguyên nhân để tránh tái diễn.', 'Thay bản WI cũ ngay; sau đó sửa cơ chế phát hành để không lặp.'),
    ('Corrective Action', 'Corrective Action', 'Hành động khắc phục', 'QA04-3', ['hành động khắc phục', 'biện pháp khắc phục'], 'Hành động xử lý nguyên nhân để ngăn sự không phù hợp đã xảy ra tái diễn.', 'Kiểm soát bản trên điểm dùng, rồi kiểm riêng hiệu lực qua nhiều ca.'),
    ('CAPA', 'Corrective and Preventive Action', 'Hành động khắc phục và phòng ngừa', 'QA04-3', ['hành động khắc phục và phòng ngừa'], 'Tên gọi quản lý hành động sau vấn đề/rủi ro. Tách sửa lỗi, xử lý nguyên nhân và kiểm hiệu lực; không mặc định mọi hệ thống có biểu mẫu riêng.', 'Một hồ sơ có người chịu trách nhiệm, thời hạn, bằng chứng thực hiện và cách kiểm tái diễn.'),
    ('Effectiveness Check', 'Effectiveness Check', 'Kiểm tra hiệu lực', 'QA04-3', ['kiểm hiệu lực', 'kiểm tra hiệu lực', 'đánh giá hiệu lực'], 'Xác định hành động có tạo kết quả mong muốn theo tiêu chí, mẫu và thời gian đã định.', 'Sau cập nhật WI, kiểm độc lập một số điểm dùng qua nhiều ca theo kế hoạch và xem lỗi có tái diễn.'),
    ('COPQ', 'Cost of Poor Quality', 'Chi phí do chất lượng kém', 'QA04-4', ['chi phí chất lượng kém', 'chi phí do chất lượng kém'], 'Chi phí do lỗi trong/ngoài, ví dụ phế, làm lại và xử lý khiếu nại; nhất quán phạm vi, tránh cộng trùng.', 'Mẫu Excel tính riêng từng dòng chi phí, loại một bản ghi chi trùng.'),
    ('Audit', 'Audit', 'Đánh giá hệ thống / giám tra', 'QA05-1', ['đánh giá hệ thống', 'giám tra'], 'Đánh giá có hệ thống dựa trên bằng chứng so với tiêu chí; không phải chỉ kiểm riêng một sản phẩm.', 'Chọn mẫu hồ sơ nhiều ca để đối chiếu quy trình đang áp dụng.'),
    ('Internal Audit', 'Internal Audit', 'Đánh giá nội bộ / giám tra nội bộ', 'QA05-1', ['đánh giá nội bộ', 'giám tra nội bộ'], 'Đánh giá do tổ chức thực hiện cho hệ thống của mình, theo phạm vi và tiêu chí xác định.', 'Nêu vai trò thực tế, hồ sơ mẫu đã xem và phát hiện theo tiêu chí.'),
    ('Customer Audit', 'Customer Audit', 'Giám tra của khách hàng', 'QA05-1', ['giám tra khách hàng', 'đối ứng giám tra khách hàng', 'đánh giá của khách hàng'], 'Khách hàng đánh giá nhà cung cấp theo phạm vi thống nhất; đối ứng khác chủ trì đánh giá.', 'Chuẩn bị hồ sơ kiểm tra và giải trình phương pháp đo trong phần mình phụ trách.'),
    ('Objective Evidence', 'Objective Evidence', 'Bằng chứng khách quan', 'QA05-2', ['bằng chứng khách quan', 'bằng chứng audit'], 'Thông tin kiểm chứng được như hồ sơ, quan sát hoặc dữ liệu đối chiếu.', 'Ghi mã tài liệu, bản, thời điểm và quan sát; không ghi phỏng đoán thành bằng chứng.'),
    ('Audit Finding', 'Audit Finding', 'Phát hiện đánh giá', 'QA05-2', ['phát hiện audit', 'phát hiện giám tra', 'phát hiện đánh giá'], 'Kết quả đối chiếu bằng chứng với tiêu chí; không phải mọi phát hiện đều là không phù hợp.', 'Tách yêu cầu, bằng chứng và khoảng cách trong phát hiện không phù hợp.'),
    ('Follow-up Audit', 'Follow-up Audit', 'Đánh giá theo dõi', 'QA05-2', ['audit theo dõi', 'giám tra theo dõi', 'đánh giá theo dõi'], 'Xác minh xử lý hoặc hiệu lực theo phạm vi đã định sau đánh giá.', 'Kiểm hồ sơ cập nhật và bản đang dùng thực tế, không chỉ xác nhận đã nhận email.'),
    ('Customer Complaint', 'Customer Complaint', 'Khiếu nại khách hàng', 'QA05-3', ['khiếu nại khách hàng', 'phản ánh khách hàng'], 'Phản ánh cần được xác minh, quản lý phạm vi, người phụ trách và hạn cập nhật.', 'Ghi mã cuộn, triệu chứng, mẫu/bằng chứng và mốc phản hồi; chưa kết luận nguyên nhân.'),
    ('SLA', 'Service-Level Agreement', 'Cam kết mức dịch vụ / thời hạn phản hồi', 'QA05-3', ['cam kết thời hạn phản hồi', 'thời hạn phản hồi'], 'Cam kết phù hợp điều khoản hoặc quy trình, có thể gồm thời gian xác nhận và mốc cập nhật.', 'Không mặc định hạn phản hồi là 24 giờ nếu yêu cầu chưa quy định.'),
    ('KSP KH', 'Chỉ tiêu ghi trong JD, chưa rõ nghĩa nội bộ', 'Chưa xác nhận cách gọi đầy đủ hoặc công thức', 'QA04-4', [], 'Giữ nguyên cụm từ trong JD. Chưa có căn cứ để diễn giải chữ viết tắt hay quy về một KPI cụ thể.', 'Hỏi nhà tuyển dụng: tên đầy đủ, tử số/mẫu số, phạm vi chi phí và chu kỳ báo cáo là gì?'),
    ('IPQC', 'In-Process Quality Control', 'Kiểm soát chất lượng trong công đoạn', 'QA02-2', ['kiểm tra trong công đoạn'], 'Kiểm tại công đoạn sản xuất theo kế hoạch, để phát hiện bất thường trước khi sang bước kế tiếp.', 'Kiểm hạng mục tại đùn cách điện; nếu bất thường thì xử lý theo phương án đã duyệt.'),
    ('OQC', 'Outgoing Quality Control', 'Kiểm soát chất lượng đầu ra', 'QA02-2', ['kiểm tra đầu ra'], 'Kiểm đầu ra trước giao hàng theo kế hoạch; quyền quyết định release tùy phân quyền.', 'Đối chiếu nhãn, mã cuộn và kết quả thử trước khi đề nghị cho phép xuất.'),
    ('PASS', 'Pass', 'Đạt tiêu chí kiểm tra', 'QA03-3', [], 'Kết quả kiểm hợp lệ và đạt tiêu chí áp dụng; không đồng nghĩa toàn bộ lô được release.', 'Một dòng PASS trong Excel không tự xóa trạng thái HOLD của các cuộn cùng lô.'),
]

LESSON_TERMS = {
    'QA01-1': ('QA', 'QC', 'QMS'),
    'QA01-2': ('ISO 9001', 'QMS', 'Documented Information'),
    'QA01-3': ('WI', 'SOP', 'Quality Record', 'Documented Information'),
    'QA01-4': ('Document Control', 'Revision', 'Change Control'),
    'QA02-1': ('IEC 60228', 'Insulation Thickness', 'PVC', 'XLPE'),
    'QA02-2': ('CTQ', 'Inspection Plan', 'Sampling Plan', 'Acceptance Criteria', 'Control Plan', 'IPQC', 'OQC'),
    'QA02-3': ('Conductor Resistance', 'Insulation Resistance', 'Hi-Pot', 'Spark Tester'),
    'QA02-4': ('Traceability', 'Lot Number', 'Quality Record'),
    'QA03-1': ('Calibration', 'Verification', 'Measurement Uncertainty'),
    'QA03-2': ('MSA', 'Gage R&R', 'Measurement Uncertainty', 'Decision Rule', 'Specification Limit'),
    'QA03-3': ('OOT', 'Data Error', 'Specification Limit', 'PASS'),
    'QA03-4': ('SPC', 'Pareto', 'DPMO', 'Control Chart', 'Specification Limit'),
    'QA04-1': ('Nonconformity', 'NCR', 'HOLD', 'Disposition', 'Release', 'Containment'),
    'QA04-2': ('5 Whys', 'RCA', 'Occurrence Cause', 'Escape Cause'),
    'QA04-3': ('CAPA', 'Correction', 'Corrective Action', 'Effectiveness Check'),
    'QA04-4': ('COPQ', 'Scrap', 'Scrap', 'KSP KH'),
    'QA05-1': ('Audit', 'Internal Audit', 'Customer Audit', 'Objective Evidence'),
    'QA05-2': ('Audit Finding', 'Follow-up Audit', 'Nonconformity', 'Effectiveness Check'),
    'QA05-3': ('Customer Complaint', 'Traceability', 'Containment', 'SLA'),
    'QA05-4': ('8D', 'Containment', 'RCA', 'CAPA', 'Effectiveness Check'),
    'QA06-1': ('KPI', 'DPMO', 'COPQ', 'Pareto', 'Data Error'),
    'QA06-2': ('Change Control', 'Revision', 'Inspection Plan', 'ASTM B49'),
    'QA06-3': ('NCR', 'HOLD', 'Traceability', 'CAPA', 'Effectiveness Check'),
    'QA06-4': ('QMS', 'Internal Audit', 'COPQ', 'Inspection Plan'),
}


def build_glossary():
    result = {}
    for key, english, vi, lesson, aliases, definition, example in _ROWS:
        # Keep ambiguous short labels and general English verbs case-sensitive.
        case_sensitive = [key] if key in {"QA", "QC", "WI", "PASS", "HOLD", "Release", "Correction", "Verification", "Revision"} else []
        result[key] = {
            "term": key, "full_name": f"{english} — {vi}", "short_desc": vi,
            "definition": definition, "category": CATEGORY, "aliases": aliases,
            "case_sensitive": case_sensitive,
            "cadivi_application": "Dùng cùng yêu cầu, hồ sơ và phân quyền được xác nhận của công việc; không giả định đây là quy định nội bộ CADIVI.",
            "cadivi_example": example, "lesson_id": lesson,
            "related": [name for name in LESSON_TERMS[lesson] if name != key][:5],
        }
    return result


def lesson_links(lesson_id):
    """Explicit mappings guarantee links even when a synonym is not written in the lesson."""
    return " · ".join(f"[[{term}]]" for term in LESSON_TERMS.get(lesson_id, ()))
