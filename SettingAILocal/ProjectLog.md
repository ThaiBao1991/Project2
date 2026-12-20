# Nhật Ký Dự Án (ProjectLog) — SettingAILocal (Project 2)

Tài liệu nhật ký theo dõi kiến trúc, kho kỹ năng, quy tắc dùng chung và lịch sử đồng bộ giữa Project 1 và Project 2.

---

## 2026-11-05 — Khởi Tạo Hub Dự Án 2 & Thiết Lập Đồng Bộ 2 Chiều Project 1 $\Leftrightarrow$ Project 2

### 1. Bối Cảnh & Mục Tiêu
- Người dùng chỉ thị: Thiết lập kho lưu trữ kỹ năng (skills) và quy tắc (rules) từ Project 1 (`.../Project1`) sang Project 2 (`.../Project2/SettingAILocal`).
- Bổ sung điều luật và cơ chế kỹ thuật để mọi skill/rule mới trong Project 1 sẽ tự động đồng bộ sang Project 2, và ngược lại mọi skill/rule mới trong tương lai tại Project 2 sẽ tự động đồng bộ ngược về Project 1 và đẩy lên Toàn Cục (`~/.gemini/config/`).

### 2. Các Thành Phần Đã Triển Khai
1. **Kho Lưu Trữ Hub 2**:
   - Sao chép và chuẩn hóa đầy đủ 25 Skills và 10 Rules sang `Project2/SettingAILocal/`.
   - Tạo thư mục runtime `.agents/` chuẩn hóa cho Project 2 để Antigravity IDE tự động kích hoạt.
2. **Cơ Chế Đồng Bộ 2 Chiều (`sync_skills_rules.py`)**:
   - Nâng cấp thuật toán đồng bộ 2 chiều (`sync_directory_bidirectional`) giữa Hub 1 (Project 1) và Hub 2 (Project 2).
   - Cơ chế so sánh thời gian sửa đổi (`mtime`), phiên bản mới hơn sẽ tự động cập nhật phiên bản cũ hơn.
   - Tự động đẩy ra Global (`~/.gemini/config`) và các Workspace runtime `.agents`.
   - Hỗ trợ các cờ lệnh: `--sync-all` (`--push-all`), `--check`, `--harvest`.
3. **Bộ Quy Chuẩn & Luật Đồng Bộ Mới**:
   - Bổ sung **Điều 2: Luật Đồng Bộ 2 Chiều Bắt Buộc (Cross-Project Bidirectional Sync Rule)** vào `skill_rule_sync_protocol.md` và `workflow_rules.md`.
   - Cập nhật Gate 2 Checklist mục 8 trong `workflow_rules.md`: Agent bắt buộc tự động chạy `python sync_skills_rules.py --sync-all` trước khi kết thúc task.
   - Cập nhật quy tắc toàn cục `~/.gemini/config/AGENTS.md`.
4. **Giao Diện Quản Trị Desktop**:
   - Triển khai `SkillRuleApp.py` và `Run_SkillRuleHub.bat` tại `SettingAILocal` để tra cứu Markdown và kích hoạt đồng bộ 1 chạm.



---

## 2026-12-05 — Xử Lý Conflict Git & Hợp Nhất Vào `SharedAIHub` V3.1 Dùng Chung Với Project 1

- Sao lưu bản cũ vào `SharedAIHub/backups/pre_v3_1/` và thay thế dứt điểm file `sync_skills_rules.py` bị lỗi 6 khối Git merge conflict bằng wrapper gọi `SharedAIHub/tools/hub_doctor.py`.
- Cập nhật `Project2/.agents/skills.json`, `plugins.json`, `Project2/AGENTS.md` và `SkillRuleApp.py` (tương thích Python 3.14 Tcl 9.0); bảo toàn `office_pdf_document_translator` vào Core Active và chuyển `job_detail_analysis_rules.md` về đúng `JobDetail/.agents/rules/`.
- Đăng ký gói Python dùng chung `mywork_shared` (`SmartAIRouter`, `MediaWaterfall`, `GPUMutex`, `ctk_kit`) cho cả Python 3.14 và Python 3.11.
