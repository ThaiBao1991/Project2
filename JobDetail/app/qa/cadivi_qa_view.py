"""Offline QMS training tabs for the explicitly tagged CADIVI QA job (V3)."""
import json
import os
from functools import lru_cache
import tkinter as tk
from tkinter import messagebox
import webbrowser

import customtkinter as ctk

from app.paths import CADIVI_QA_DIR, CV_HUB_PATH
from cadivi_qa_glossary import lesson_links

ROOT = CADIVI_QA_DIR
HANDOUTS = {
    "Giáo trình đầy đủ": "GiaoTrinh_CADIVI_QA_V2.md",
    "Bài tập Excel V2": "BaiTap_CADIVI_QA_V2.xlsx",
    "Mẫu hồ sơ và đáp án": "HoSoMau_QA_V2.md",
    "Cheat Sheet 10p trước PV QA": "CheatSheet_Truoc_Phong_PV_CADIVI_QA.md",
    "CV QA PDF": "CV_CADIVI_QA_A4.pdf",
    "Từ điển QA Anh–Việt (file)": "TuDien_QA_CADIVI.md",
    "Tự đánh giá trước phỏng vấn": "TuVan_SanSang_QA_CADIVI.md",
}


def is_qa_course(job):
    return bool(job and job.get("analysis", {}).get("course_id") == "cadivi_qa")


@lru_cache(maxsize=1)
def course():
    with (ROOT / "GiaoTrinh_CADIVI_QA_V2.json").open(encoding="utf-8") as f:
        return json.load(f)


def open_handout(label, parent):
    path = ROOT / HANDOUTS[label]
    if not path.is_file():
        messagebox.showwarning("Tài liệu QA", f"Không tìm thấy {path.name}", parent=parent)
        return
    try:
        if os.name == "nt":
            os.startfile(path)
        else:
            webbrowser.open(path.as_uri())
    except OSError as exc:
        messagebox.showwarning("Tài liệu QA", str(exc), parent=parent)


def open_cv_hub(parent):
    if not CV_HUB_PATH.is_file():
        messagebox.showwarning("CV Studio Hub", f"Không tìm thấy {CV_HUB_PATH}", parent=parent)
        return
    try:
        if os.name == "nt":
            os.startfile(CV_HUB_PATH)
        else:
            webbrowser.open(CV_HUB_PATH.as_uri())
    except OSError as exc:
        messagebox.showwarning("CV Studio Hub", str(exc), parent=parent)


class QAView:
    def __init__(self, app, make_text, theme, *, insert_glossary, bind_glossary):
        self.app, self.make_text, self.theme = app, make_text, theme
        self.insert_glossary = insert_glossary
        self.bind_glossary = bind_glossary
        self.frames = {}
        self.rendered = {}
        self.answers = set()
        self.idx = 0
        self.case_idx = 0
        self._filtered_lessons = []
        self._filtered_cases = []
        self._qa_search_after = None
        self._case_search_after = None

    def hide(self):
        for f in self.frames.values():
            f.place_forget()

    def show(self, key, job_id, *, lesson_id=None):
        panel = {
            "factory_flow": self.app.tab_factory_flow,
            "curriculum": self.app.tab_curriculum,
            "resources": self.app.tab_resources,
        }[key]
        cached = self.frames.get(key)
        marker = (job_id, course()["version"])
        if self.rendered.get(key) != marker:
            if cached:
                cached.destroy()
            cached = ctk.CTkFrame(panel, fg_color=self.theme["surface0"])
            self.frames[key] = cached
            self.rendered[key] = marker
            if key == "curriculum":
                self._curriculum(cached)
            elif key == "factory_flow":
                self._flow(cached)
            else:
                self._resources(cached)
        cached.place(relx=0, rely=0, relwidth=1, relheight=1)
        cached.lift()
        if key == "curriculum":
            lessons = course()["lessons"]
            if lesson_id:
                target_idx = next((n for n, x in enumerate(lessons) if x["id"] == lesson_id), self.idx)
                if hasattr(self, "cb_qa_module"):
                    self.cb_qa_module.set(self._all_modules_label())
                if hasattr(self, "ent_qa_search"):
                    self.ent_qa_search.delete(0, "end")
                self._select(target_idx)
            else:
                self._refresh_lesson_list(preserve_idx=self.idx)
        elif key == "factory_flow":
            self._refresh_case_list(preserve_idx=self.case_idx)

    def _put_header(self, host, title, badge_text=""):
        hdr = ctk.CTkFrame(host, fg_color="transparent")
        hdr.pack(fill="x", padx=12, pady=(8, 4))
        ctk.CTkLabel(
            hdr, text=title, font=ctk.CTkFont(size=16, weight="bold"),
            text_color=self.theme["blue"]
        ).pack(side="left")
        if badge_text:
            ctk.CTkLabel(
                hdr, text=badge_text, font=ctk.CTkFont(size=11, weight="bold"),
                text_color=self.theme["green"]
            ).pack(side="right")
        return hdr

    # =====================================================================
    # TAB DÒNG CHẢY QA (2 CHẾ ĐỘ: 6 CHẶNG QMS | 10 TÌNH HUỐNG LỖI QA/LAB)
    # =====================================================================
    def _flow(self, host):
        data = course()
        n_flow = len(data.get("flow", []))
        n_cases = len(data.get("failure_cases", []))
        hdr = self._put_header(host, "Dòng chảy công việc & Sự cố QA hệ thống")

        self._flow_modes = [f"🗺️ {n_flow} Chặng QMS", f"🚨 {n_cases} Tình Huống Lỗi QA/Lab"]
        self.seg_flow_mode = ctk.CTkSegmentedButton(
            hdr,
            values=self._flow_modes,
            command=self._switch_flow_mode,
            fg_color=self.theme["crust"],
            selected_color=self.theme["blue"],
            selected_hover_color=self.theme["cyan"],
            text_color=self.theme["text"],
            font=ctk.CTkFont(size=12, weight="bold"),
        )
        self.seg_flow_mode.set(self._flow_modes[0])
        self.seg_flow_mode.pack(side="right")

        self.flow_body = ctk.CTkFrame(host, fg_color="transparent")
        self.flow_body.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        # Panel 1: 6 Chặng QMS
        self.flow_qms_frame = ctk.CTkFrame(self.flow_body, fg_color="transparent")
        wrap, text = self.make_text(self.flow_qms_frame)
        wrap.pack(fill="both", expand=True)
        self.bind_glossary(text, self.app.open_term_popup)
        text.insert("end", "Bấm từ gạch chân để tra nghĩa Anh–Việt.\n\n", "subtext")
        self.insert_glossary(text, data["intro"] + "\n\n", "subtext")
        for i, row in enumerate(data["flow"], 1):
            self.insert_glossary(text, f"{i}. {row['title']}\n", "h2")
            self.insert_glossary(text, row["body"] + "\n", "normal")
            self.insert_glossary(text, "Điểm bàn giao: " + row["evidence"] + "\n\n", "bullet")
        text.configure(state="disabled")

        # Panel 2: 10 Tình Huống Lỗi QA/Lab + Lưu tiến độ SQLite
        self.flow_cases_frame = ctk.CTkFrame(self.flow_body, fg_color="transparent")
        left = ctk.CTkFrame(self.flow_cases_frame, fg_color=self.theme["crust"], width=285)
        left.pack(side="left", fill="y", padx=(0, 8))
        left.pack_propagate(False)

        self.ent_case_search = ctk.CTkEntry(
            left, placeholder_text="🔍 Tìm tình huống QAF...", height=30,
            fg_color=self.theme["surface0"], border_color=self.theme["surface1"], text_color=self.theme["text"]
        )
        self.ent_case_search.pack(fill="x", padx=6, pady=(6, 4))
        self.ent_case_search.bind("<KeyRelease>", lambda _e: self._debounce_case_search())

        self.lbl_case_progress = ctk.CTkLabel(left, text="", font=ctk.CTkFont(size=11, weight="bold"), text_color=self.theme["green"])
        self.lbl_case_progress.pack(fill="x", padx=6, pady=(0, 4))

        sc = ctk.CTkFrame(left, fg_color="transparent")
        sc.pack(fill="both", expand=True)
        sb = ctk.CTkScrollbar(sc)
        sb.pack(side="right", fill="y")
        self.case_box = tk.Listbox(
            sc, background=self.theme["crust"], foreground=self.theme["text"],
            selectbackground=self.theme["surface1"], selectforeground=self.theme["blue"],
            borderwidth=0, highlightthickness=0, selectmode="browse", exportselection=False,
            yscrollcommand=sb.set, font=("Segoe UI", 10)
        )
        self.case_box.pack(fill="both", expand=True, side="left", padx=(4, 0))
        sb.configure(command=self.case_box.yview)
        self.case_box.bind("<<ListboxSelect>>", self._pick_case)

        right = ctk.CTkFrame(self.flow_cases_frame, fg_color="transparent")
        right.pack(side="left", fill="both", expand=True)
        case_bar = ctk.CTkFrame(right, fg_color="transparent")
        case_bar.pack(fill="x", pady=(0, 5))
        self.case_done_btn = ctk.CTkButton(
            case_bar, text="☐ Đánh dấu đã nắm vững", width=170,
            fg_color=self.theme["green"], text_color=self.theme["crust"],
            font=ctk.CTkFont(weight="bold"), command=self._flip_case_done
        )
        self.case_done_btn.pack(side="left", padx=4)
        ctk.CTkButton(
            case_bar, text="🗺️ Xem lại 6 Chặng QMS", width=165,
            fg_color=self.theme["surface1"], text_color=self.theme["text"],
            command=lambda: self._switch_flow_mode(self._flow_modes[0])
        ).pack(side="right", padx=4)

        wrap_c, self.case_text = self.make_text(right)
        self.bind_glossary(self.case_text, self.app.open_term_popup)
        wrap_c.pack(fill="both", expand=True)

        self._switch_flow_mode(self._flow_modes[0])
        self._refresh_case_list(preserve_idx=0)

    def _switch_flow_mode(self, mode_label):
        if hasattr(self, "seg_flow_mode") and self.seg_flow_mode.get() != mode_label:
            self.seg_flow_mode.set(mode_label)
        if mode_label == self._flow_modes[0]:
            self.flow_cases_frame.pack_forget()
            self.flow_qms_frame.pack(fill="both", expand=True)
        else:
            self.flow_qms_frame.pack_forget()
            self.flow_cases_frame.pack(fill="both", expand=True)
            self._refresh_case_list(preserve_idx=self.case_idx)

    def _debounce_case_search(self):
        if self._case_search_after:
            try:
                self.app.after_cancel(self._case_search_after)
            except Exception:
                pass
        self._case_search_after = self.app.after(120, lambda: self._refresh_case_list(preserve_idx=self.case_idx))

    def _get_qa_flow_done(self):
        prog = getattr(self.app, "_current_progress", {}) or {}
        return dict(prog.get("qa_flow", {}))

    def _refresh_case_list(self, preserve_idx=None):
        if not hasattr(self, "case_box"):
            return
        cases = course().get("failure_cases", [])
        kw = self.ent_case_search.get().strip().lower() if hasattr(self, "ent_case_search") else ""
        done = self._get_qa_flow_done()
        self._filtered_cases = []
        self.case_box.delete(0, "end")
        for g_idx, c in enumerate(cases):
            hay = f"{c['id']} {c['title']} {c['stage']} {c['risk']} {c['action']}".lower()
            if kw and kw not in hay:
                continue
            self._filtered_cases.append((g_idx, c))
            mark = "☑" if done.get(c["id"], False) else "☐"
            self.case_box.insert("end", f"{mark} {c['id']} · {c['title']}")

        mastered = sum(1 for c in cases if done.get(c["id"], False))
        pct = int(round((mastered / len(cases)) * 100)) if cases else 0
        self.lbl_case_progress.configure(text=f"Đã nắm {mastered}/{len(cases)} ca ({pct}%) • SQLite")

        if not self._filtered_cases:
            self.case_text.configure(state="normal")
            self.case_text.delete("1.0", "end")
            self.case_text.insert("end", "Không tìm thấy tình huống QA/Lab phù hợp.", "subtext")
            self.case_text.configure(state="disabled")
            return

        sel_pos = 0
        if preserve_idx is not None:
            for pos, (g_idx, _) in enumerate(self._filtered_cases):
                if g_idx == preserve_idx:
                    sel_pos = pos
                    break
        self.case_box.selection_set(sel_pos)
        self.case_box.see(sel_pos)
        self._render_case(self._filtered_cases[sel_pos][0])

    def _pick_case(self, _event=None):
        sel = self.case_box.curselection()
        if sel and sel[0] < len(self._filtered_cases):
            self._render_case(self._filtered_cases[sel[0]][0])

    def _render_case(self, global_idx):
        cases = course().get("failure_cases", [])
        if not cases or global_idx >= len(cases):
            return
        self.case_idx = global_idx
        c = cases[global_idx]
        done = self._get_qa_flow_done()
        is_done = bool(done.get(c["id"], False))
        tb = self.case_text
        tb.configure(state="normal")
        tb.delete("1.0", "end")
        tb.insert("end", f"Công đoạn: {c['stage']}\n", "subtext")
        self.insert_glossary(tb, f"[{c['id']}] {c['title']}\n\n", "h1")
        tb.insert("end", "⚠️ Nguy cơ lỗi tại xưởng / Lab\n", "h2")
        self.insert_glossary(tb, c["risk"] + "\n\n", "normal")
        tb.insert("end", "🛡️ Cách kiểm soát QA chuẩn\n", "h2")
        self.insert_glossary(tb, c["action"] + "\n", "normal")
        tb.configure(state="disabled")
        tb.see("1.0")
        self.case_done_btn.configure(text="☑ Đã nắm vững (bỏ chọn)" if is_done else "☐ Đánh dấu đã nắm vững")

    def _flip_case_done(self):
        job = self.app.current_job
        if not is_qa_course(job):
            return
        cases = course().get("failure_cases", [])
        if not cases:
            return
        cid = cases[self.case_idx]["id"]
        changes = self._get_qa_flow_done()
        changes[cid] = not bool(changes.get(cid))
        progress = dict(self.app._current_progress, qa_flow=changes)
        self.app.storage.save_progress(job["id"], progress)
        job["progress"] = progress
        self.app._current_progress = progress
        self._refresh_case_list(preserve_idx=self.case_idx)

    # =====================================================================
    # TAB TÀI LIỆU QA (3 NHÓM THẺ TRỰC QUAN 2 CỘT + MỞ CV STUDIO HUB)
    # =====================================================================
    def _resources(self, host):
        self._put_header(host, "Tài liệu QA, Biểu mẫu & CV Studio Hub", "🟢 100% Offline Ready")
        scroll = ctk.CTkScrollableFrame(host, fg_color=self.theme["crust"])
        scroll.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        def _add_grid_section(title, items):
            sec = ctk.CTkFrame(scroll, fg_color=self.theme["surface0"], corner_radius=8)
            sec.pack(fill="x", padx=8, pady=(6, 4))
            ctk.CTkLabel(
                sec, text=title, font=ctk.CTkFont(size=13, weight="bold"),
                text_color=self.theme["yellow"]
            ).pack(anchor="w", padx=12, pady=(8, 4))
            grid = ctk.CTkFrame(sec, fg_color="transparent")
            grid.pack(fill="x", padx=8, pady=(0, 8))
            grid.columnconfigure(0, weight=1)
            grid.columnconfigure(1, weight=1)
            for idx, (label, color, cmd) in enumerate(items):
                r, col = divmod(idx, 2)
                ctk.CTkButton(
                    grid, text=label, height=34, anchor="w",
                    fg_color=color, text_color=self.theme["crust"] if color != self.theme["surface1"] else self.theme["text"],
                    font=ctk.CTkFont(size=12, weight="bold"), command=cmd
                ).grid(row=r, column=col, sticky="ew", padx=4, pady=4)

        _add_grid_section(
            "📚 Học Tập, Thực Hành & Cận Chiến Phỏng Vấn",
            [
                ("📖 Giáo trình đầy đủ (28 bài)", self.theme["blue"], lambda: open_handout("Giáo trình đầy đủ", self.app)),
                ("📊 Bài tập Excel V2 (11 sheets)", self.theme["green"], lambda: open_handout("Bài tập Excel V2", self.app)),
                ("📝 Mẫu hồ sơ & đáp án R-033", self.theme["cyan"], lambda: open_handout("Mẫu hồ sơ và đáp án", self.app)),
                ("🎯 Cheat Sheet 10p trước PV QA", self.theme["peach"], lambda: open_handout("Cheat Sheet 10p trước PV QA", self.app)),
                ("🧭 Tự đánh giá sẵn sàng PV", self.theme["surface1"], lambda: open_handout("Tự đánh giá trước phỏng vấn", self.app)),
            ],
        )

        _add_grid_section(
            "📄 CV Studio Hub & Từ Điển Thuật Ngữ QA",
            [
                ("🚀 Mở CV Studio Hub (Đa hồ sơ)", self.theme["green"], lambda: open_cv_hub(self.app)),
                ("📄 CV QA PDF (1 trang A4)", self.theme["blue"], lambda: open_handout("CV QA PDF", self.app)),
                ("🔎 Tra từ điển QA Anh–Việt (App)", self.theme["cyan"], self.app.open_qa_glossary),
                ("📘 Từ điển QA Anh–Việt (File)", self.theme["surface1"], lambda: open_handout("Từ điển QA Anh–Việt (file)", self.app)),
            ],
        )

        ctk.CTkLabel(
            scroll, text="🌐 Nguồn Tiêu Chuẩn & Tài Liệu Chính Thống Tham Khảo",
            font=ctk.CTkFont(size=13, weight="bold"), text_color=self.theme["blue"]
        ).pack(anchor="w", padx=10, pady=(10, 4))

        for src in course()["resources"]:
            row = ctk.CTkFrame(scroll, fg_color=self.theme["surface0"])
            row.pack(fill="x", padx=8, pady=4)
            ctk.CTkButton(
                row, width=78, text="🌐 Mở nguồn",
                command=lambda url=src["url"]: webbrowser.open(url)
            ).pack(side="right", padx=8, pady=8)
            ctk.CTkLabel(row, text=src["name"], anchor="w", font=ctk.CTkFont(weight="bold")).pack(anchor="w", padx=8, pady=(6, 0))
            desc = ctk.CTkLabel(row, text=src["desc"], justify="left", anchor="w", wraplength=435)
            desc.pack(fill="x", padx=8, pady=(0, 6))
            row.bind("<Configure>", lambda event, lab=desc: lab.configure(wraplength=max(200, event.width - 118)))

    # =====================================================================
    # TAB GIÁO TRÌNH QA (LỌC HỌC PHẦN + TÌM BÀI + TRƯỚC/TIẾP + CÂU HỎI PV)
    # =====================================================================
    def _all_modules_label(self):
        lessons = course()["lessons"]
        mods = []
        for x in lessons:
            if x["module"] not in mods:
                mods.append(x["module"])
        return f"Tất cả {len(mods)} Học phần ({len(lessons)} bài)"

    def _curriculum(self, host):
        lessons = course()["lessons"]
        mods = []
        for x in lessons:
            if x["module"] not in mods:
                mods.append(x["module"])
        self._put_header(host, f"Giáo trình QA hệ thống ({len(lessons)} bài) • CADIVI Miền Trung")

        ctrl = ctk.CTkFrame(host, fg_color=self.theme["crust"], corner_radius=8)
        ctrl.pack(fill="x", padx=8, pady=(0, 6), ipady=3)
        all_lbl = self._all_modules_label()
        self.cb_qa_module = ctk.CTkComboBox(
            ctrl, values=[all_lbl] + mods, width=320, height=30,
            fg_color=self.theme["surface0"], button_color=self.theme["surface1"],
            text_color=self.theme["text"],
            command=lambda _v: self._refresh_lesson_list(preserve_idx=self.idx)
        )
        self.cb_qa_module.set(all_lbl)
        self.cb_qa_module.pack(side="left", padx=(8, 6), pady=4)

        self.ent_qa_search = ctk.CTkEntry(
            ctrl, placeholder_text="🔍 Tìm bài QA (ISO 17025, AQL, COPQ...)...",
            width=250, height=30, fg_color=self.theme["surface0"],
            border_color=self.theme["surface1"], text_color=self.theme["text"]
        )
        self.ent_qa_search.pack(side="left", padx=4, pady=4)
        self.ent_qa_search.bind("<KeyRelease>", lambda _e: self._debounce_qa_search())

        self.progress = ctk.CTkLabel(ctrl, text="", font=ctk.CTkFont(size=12, weight="bold"), text_color=self.theme["green"])
        self.progress.pack(side="right", padx=10)

        rack = ctk.CTkFrame(host, fg_color="transparent")
        rack.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        side = ctk.CTkFrame(rack, fg_color=self.theme["crust"], width=275)
        side.pack(side="left", fill="y", padx=(0, 8))
        side.pack_propagate(False)

        scrolling = ctk.CTkFrame(side, fg_color="transparent")
        scrolling.pack(fill="both", expand=True, pady=(4, 4))
        sb = ctk.CTkScrollbar(scrolling)
        sb.pack(side="right", fill="y")
        self.lesson_box = tk.Listbox(
            scrolling, background=self.theme["crust"], foreground=self.theme["text"],
            selectbackground=self.theme["surface1"], selectforeground=self.theme["blue"],
            borderwidth=0, highlightthickness=0, selectmode="browse", exportselection=False,
            yscrollcommand=sb.set, font=("Segoe UI", 10)
        )
        self.lesson_box.pack(fill="both", expand=True, side="left", padx=(4, 0))
        sb.configure(command=self.lesson_box.yview)
        self.lesson_box.bind("<<ListboxSelect>>", self._pick)

        detail = ctk.CTkFrame(rack, fg_color="transparent")
        detail.pack(side="left", fill="both", expand=True)
        buttons = ctk.CTkFrame(detail, fg_color="transparent")
        buttons.pack(fill="x", pady=(0, 5))

        self.prev_btn = ctk.CTkButton(buttons, text="⬅ Trước", width=76, fg_color=self.theme["surface1"], text_color=self.theme["text"], command=self._prev_lesson)
        self.prev_btn.pack(side="left", padx=3)
        self.next_btn = ctk.CTkButton(buttons, text="Tiếp ➡", width=76, fg_color=self.theme["surface1"], text_color=self.theme["text"], command=self._next_lesson)
        self.next_btn.pack(side="left", padx=3)
        self.answer_btn = ctk.CTkButton(buttons, text="Hiện đáp án", width=102, command=self._flip_answer)
        self.answer_btn.pack(side="left", padx=3)
        self.done_btn = ctk.CTkButton(buttons, text="Đánh dấu đã học", width=124, fg_color=self.theme["green"], text_color=self.theme["crust"], command=self._flip_done)
        self.done_btn.pack(side="left", padx=3)
        ctk.CTkButton(buttons, text="Bài tập Excel", width=104, command=lambda: open_handout("Bài tập Excel V2", self.app)).pack(side="right", padx=3)
        ctk.CTkButton(buttons, text="❓ Luyện câu hỏi", width=118, fg_color=self.theme["mauve"], text_color=self.theme["crust"], command=self._jump_to_interview).pack(side="right", padx=3)

        wrap, self.curriculum_text = self.make_text(detail)
        self.bind_glossary(self.curriculum_text, self.app.open_term_popup)
        wrap.pack(fill="both", expand=True)

    def _debounce_qa_search(self):
        if self._qa_search_after:
            try:
                self.app.after_cancel(self._qa_search_after)
            except Exception:
                pass
        self._qa_search_after = self.app.after(120, lambda: self._refresh_lesson_list(preserve_idx=self.idx))

    def _pick(self, _event=None):
        selection = self.lesson_box.curselection()
        if selection and selection[0] < len(self._filtered_lessons):
            self._render_lesson(self._filtered_lessons[selection[0]][0])

    def _select(self, idx):
        self._refresh_lesson_list(preserve_idx=idx)

    def _refresh_lesson_list(self, preserve_idx=None):
        if not hasattr(self, "lesson_box"):
            return
        lesson_list = course()["lessons"]
        done = self.app._curriculum_done
        mod_filter = self.cb_qa_module.get() if hasattr(self, "cb_qa_module") else self._all_modules_label()
        kw = self.ent_qa_search.get().strip().lower() if hasattr(self, "ent_qa_search") else ""

        self._filtered_lessons = []
        self.lesson_box.delete(0, "end")
        for g_idx, row in enumerate(lesson_list):
            if mod_filter and not mod_filter.startswith("Tất cả") and row["module"] != mod_filter:
                continue
            if kw:
                hay = f"{row['id']} {row['title']} {row['module']} {row['theory']} {row['exercise']}".lower()
                if kw not in hay:
                    continue
            self._filtered_lessons.append((g_idx, row))
            mark = "✓" if done.get(row["id"], False) else "□"
            self.lesson_box.insert("end", f"{mark} {row['id']}  {row['title']}")

        completed = sum(bool(done.get(x["id"])) for x in lesson_list)
        pct = int(round((completed / len(lesson_list)) * 100)) if lesson_list else 0
        self.progress.configure(text=f"Đã học {completed}/{len(lesson_list)} bài ({pct}%) • lưu SQLite")

        if not self._filtered_lessons:
            self.curriculum_text.configure(state="normal")
            self.curriculum_text.delete("1.0", "end")
            self.curriculum_text.insert("end", "Không tìm thấy bài học QA nào khớp bộ lọc.", "subtext")
            self.curriculum_text.configure(state="disabled")
            return

        sel_pos = 0
        if preserve_idx is not None:
            for pos, (g_idx, _) in enumerate(self._filtered_lessons):
                if g_idx == preserve_idx:
                    sel_pos = pos
                    break
        self.lesson_box.selection_set(sel_pos)
        self.lesson_box.see(sel_pos)
        self._render_lesson(self._filtered_lessons[sel_pos][0])

    def _list_done(self, idx):
        self._refresh_lesson_list(preserve_idx=idx)

    def _prev_lesson(self):
        if not self._filtered_lessons:
            return
        pos = next((i for i, (g, _) in enumerate(self._filtered_lessons) if g == self.idx), 0)
        if pos > 0:
            self.lesson_box.selection_clear(0, "end")
            self.lesson_box.selection_set(pos - 1)
            self.lesson_box.see(pos - 1)
            self._render_lesson(self._filtered_lessons[pos - 1][0])

    def _next_lesson(self):
        if not self._filtered_lessons:
            return
        pos = next((i for i, (g, _) in enumerate(self._filtered_lessons) if g == self.idx), 0)
        if pos < len(self._filtered_lessons) - 1:
            self.lesson_box.selection_clear(0, "end")
            self.lesson_box.selection_set(pos + 1)
            self.lesson_box.see(pos + 1)
            self._render_lesson(self._filtered_lessons[pos + 1][0])

    def _jump_to_interview(self):
        lessons = course()["lessons"]
        if not lessons:
            return
        cat = lessons[self.idx].get("category", "")
        if hasattr(self.app, "open_interview_category"):
            self.app.open_interview_category(cat)

    def _render_lesson(self, idx):
        self.idx = idx
        lesson = course()["lessons"][idx]
        lesson_id = lesson["id"]
        key = (self.app.current_job["id"], lesson_id)
        shown = key in self.answers
        text = self.curriculum_text
        text.configure(state="normal")
        text.delete("1.0", "end")
        text.insert("end", f"{lesson['module']} | {lesson['minutes']} phút | Bài trước: {lesson['prereq']}\n", "subtext")
        self.insert_glossary(text, f"{lesson_id} · {lesson['title']}\n", "h1")
        text.insert("end", "Tra nghĩa Anh–Việt • bấm từ gạch chân:\n", "subtext")
        self.insert_glossary(text, lesson_links(lesson_id) + "\n\n", "normal")
        for title, value in (
            ("Kiến thức và cách làm", lesson["theory"]),
            ("Bài tập thực hành", lesson["exercise"]),
            ("Tự đối chiếu", lesson["answer"] if shown else "Tự làm trước rồi bấm Hiện đáp án."),
        ):
            text.insert("end", title + "\n", "h2")
            self.insert_glossary(text, value + "\n\n", "normal")
        text.configure(state="disabled")
        text.see("1.0")
        self.done_btn.configure(text="Bỏ đánh dấu" if self.app._curriculum_done.get(lesson_id) else "Đánh dấu đã học")
        self.answer_btn.configure(text="Ẩn đáp án" if shown else "Hiện đáp án")

    def _flip_answer(self):
        lid = course()["lessons"][self.idx]["id"]
        k = self.app.current_job["id"], lid
        if k in self.answers:
            self.answers.remove(k)
        else:
            self.answers.add(k)
        self._render_lesson(self.idx)

    def _flip_done(self):
        job = self.app.current_job
        if not is_qa_course(job):
            return
        lid = course()["lessons"][self.idx]["id"]
        changes = dict(self.app._curriculum_done)
        changes[lid] = not bool(changes.get(lid))
        progress = dict(self.app._current_progress, curriculum=changes)
        self.app.storage.save_progress(job["id"], progress)
        job["progress"] = progress
        self.app._current_progress = progress
        self.app._curriculum_done = changes
        self._select(self.idx)
