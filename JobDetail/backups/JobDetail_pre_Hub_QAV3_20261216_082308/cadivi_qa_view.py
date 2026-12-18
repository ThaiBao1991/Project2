"""Offline QMS training tabs for the explicitly tagged CADIVI QA job."""
import json
import os
from functools import lru_cache
from pathlib import Path
import tkinter as tk
from tkinter import messagebox
import webbrowser

import customtkinter as ctk

from app.paths import CADIVI_QA_DIR
from cadivi_qa_glossary import lesson_links

ROOT = CADIVI_QA_DIR
HANDOUTS = {
    "Giáo trình đầy đủ": "GiaoTrinh_CADIVI_QA_V2.md",
    "Bài tập Excel V2": "BaiTap_CADIVI_QA_V2.xlsx",
    "Mẫu hồ sơ và đáp án": "HoSoMau_QA_V2.md",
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


class QAView:
    def __init__(self, app, make_text, theme, *, insert_glossary, bind_glossary):
        self.app, self.make_text, self.theme = app, make_text, theme
        self.insert_glossary = insert_glossary
        self.bind_glossary = bind_glossary
        self.frames = {}
        self.rendered = {}
        self.answers = set()

    def hide(self):
        for f in self.frames.values():
            f.place_forget()

    def show(self, key, job_id, *, lesson_id=None):
        panel = {"factory_flow": self.app.tab_factory_flow, "curriculum": self.app.tab_curriculum,
                 "resources": self.app.tab_resources}[key]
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
            selection = self.lesson_box.curselection()
            idx = selection[0] if selection else 0
            if lesson_id:
                idx = next((n for n,x in enumerate(course()["lessons"]) if x["id"] == lesson_id), idx)
            self._select(idx)

    def _put_header(self, host, title):
        ctk.CTkLabel(host, text=title, font=ctk.CTkFont(size=17, weight="bold"),
                     text_color=self.theme["blue"]).pack(anchor="w", padx=13, pady=(8,4))

    def _flow(self, host):
        self._put_header(host, "Dòng chảy công việc QA hệ thống")
        wrap, text = self.make_text(host)
        wrap.pack(fill="both", expand=True, padx=8, pady=8)
        self.bind_glossary(text, self.app.open_term_popup)
        text.insert("end", "Bấm từ gạch chân để tra nghĩa Anh–Việt.\n\n", "subtext")
        self.insert_glossary(text, course()["intro"] + "\n\n", "subtext")
        for i, row in enumerate(course()["flow"], 1):
            self.insert_glossary(text, f"{i}. {row['title']}\n", "h2")
            self.insert_glossary(text, row["body"] + "\n", "normal")
            self.insert_glossary(text, "Điểm bàn giao: " + row["evidence"] + "\n\n", "bullet")
        cases = course().get("failure_cases", [])
        if cases:
            self.insert_glossary(text, "Các trường hợp thường lỗi ở CADIVI (QA / Lab / Hệ thống)\n", "h1")
            for case in cases:
                self.insert_glossary(text, f"[{case['id']}] {case['title']} ({case['stage']})\n", "h2")
                self.insert_glossary(text, "Nguy cơ lỗi: " + case["risk"] + "\n", "normal")
                self.insert_glossary(text, "Cách kiểm soát QA: " + case["action"] + "\n\n", "bullet")
        text.configure(state="disabled")

    def _resources(self, host):
        self._put_header(host, "Tài liệu QA và biểu mẫu làm bài")
        scroll = ctk.CTkScrollableFrame(host, fg_color=self.theme["crust"])
        scroll.pack(fill="both", expand=True, padx=8, pady=8)
        ctk.CTkButton(scroll, text="Tra từ điển QA Anh–Việt", command=self.app.open_qa_glossary).pack(anchor="w", padx=9, pady=5)
        for label in HANDOUTS:
            ctk.CTkButton(scroll, text=label, command=lambda x=label:open_handout(x,self.app)).pack(
                anchor="w", padx=9, pady=4)
        for src in course()["resources"]:
            row = ctk.CTkFrame(scroll, fg_color=self.theme["surface0"])
            row.pack(fill="x", padx=8, pady=4)
            ctk.CTkButton(row,width=68,text="Mở nguồn",
                          command=lambda url=src["url"]:webbrowser.open(url)).pack(side="right",padx=8,pady=8)
            ctk.CTkLabel(row,text=src["name"],anchor="w",font=ctk.CTkFont(weight="bold")).pack(anchor="w",padx=8,pady=(6,0))
            desc=ctk.CTkLabel(row,text=src["desc"],justify="left",anchor="w",wraplength=435)
            desc.pack(fill="x",padx=8,pady=(0,6))
            row.bind("<Configure>", lambda event, lab=desc:lab.configure(wraplength=max(200,event.width-108)))

    def _curriculum(self, host):
        self._put_header(host, "Giáo trình QA hệ thống • CADIVI Miền Trung")
        rack = ctk.CTkFrame(host,fg_color="transparent")
        rack.pack(fill="both",expand=True,padx=8,pady=8)
        side=ctk.CTkFrame(rack,fg_color=self.theme["crust"],width=260)
        side.pack(side="left",fill="y",padx=(0,8))
        side.pack_propagate(False)
        self.progress=ctk.CTkLabel(side,text="")
        self.progress.pack(fill="x",padx=3,pady=4)
        scrolling=ctk.CTkFrame(side,fg_color="transparent")
        scrolling.pack(fill="both",expand=True)
        sb=ctk.CTkScrollbar(scrolling)
        sb.pack(side="right",fill="y")
        self.lesson_box=tk.Listbox(scrolling,background=self.theme["crust"],foreground=self.theme["text"],
                                   borderwidth=0,highlightthickness=0,selectmode="browse",exportselection=False,
                                   yscrollcommand=sb.set,font=("Segoe UI",10))
        self.lesson_box.pack(fill="both",expand=True,side="left",padx=(4,0))
        sb.configure(command=self.lesson_box.yview)
        self.lesson_box.bind("<<ListboxSelect>>",self._pick)
        detail=ctk.CTkFrame(rack,fg_color="transparent")
        detail.pack(side="left",fill="both",expand=True)
        buttons=ctk.CTkFrame(detail,fg_color="transparent")
        buttons.pack(fill="x",pady=(0,5))
        self.answer_btn=ctk.CTkButton(buttons,text="Hiện đáp án",width=105,command=self._flip_answer)
        self.answer_btn.pack(side="left",padx=4)
        self.done_btn=ctk.CTkButton(buttons,text="Đánh dấu đã học",width=120,command=self._flip_done)
        self.done_btn.pack(side="left",padx=4)
        ctk.CTkButton(buttons,text="Bài tập Excel",width=100,command=lambda:open_handout("Bài tập Excel V2",self.app)).pack(side="right",padx=4)
        wrap,self.curriculum_text=self.make_text(detail)
        self.bind_glossary(self.curriculum_text, self.app.open_term_popup)
        wrap.pack(fill="both",expand=True)

    def _pick(self,_event=None):
        selection=self.lesson_box.curselection()
        if selection:
            self._render_lesson(selection[0])

    def _select(self, idx):
        self._list_done(idx)
        self._render_lesson(idx)

    def _list_done(self, idx):
        lesson_list=course()["lessons"]
        done=self.app._curriculum_done
        self.lesson_box.delete(0,"end")
        for row in lesson_list:
            mark="✓" if done.get(row["id"],False) else "□"
            self.lesson_box.insert("end",f"{mark} {row['id']}  {row['title']}")
        self.lesson_box.selection_set(idx)
        self.lesson_box.see(idx)
        self.progress.configure(text=f"Đã học {sum(bool(done.get(x['id'])) for x in lesson_list)}/{len(lesson_list)} bài • lưu SQLite")

    def _render_lesson(self, idx):
        self.idx=idx
        lesson=course()["lessons"][idx]
        lesson_id=lesson["id"]
        key=(self.app.current_job["id"],lesson_id)
        shown=key in self.answers
        text=self.curriculum_text
        text.configure(state="normal")
        text.delete("1.0","end")
        text.insert("end",f"{lesson['module']} | {lesson['minutes']} phút | Bài trước: {lesson['prereq']}\n","subtext")
        self.insert_glossary(text, f"{lesson_id} · {lesson['title']}\n", "h1")
        text.insert("end", "Tra nghĩa Anh–Việt • bấm từ gạch chân:\n", "subtext")
        self.insert_glossary(text, lesson_links(lesson_id) + "\n\n", "normal")
        for title,value in (("Kiến thức và cách làm",lesson["theory"]),("Bài tập thực hành",lesson["exercise"]),
                             ("Tự đối chiếu",lesson["answer"] if shown else "Tự làm trước rồi bấm Hiện đáp án.")):
            text.insert("end",title+"\n","h2")
            self.insert_glossary(text, value + "\n\n", "normal")
        text.configure(state="disabled")
        text.see("1.0")
        self.done_btn.configure(text="Bỏ đánh dấu" if self.app._curriculum_done.get(lesson_id) else "Đánh dấu đã học")
        self.answer_btn.configure(text="Ẩn đáp án" if shown else "Hiện đáp án")

    def _flip_answer(self):
        lid=course()["lessons"][self.idx]["id"]
        k=self.app.current_job["id"],lid
        if k in self.answers:
            self.answers.remove(k)
        else:
            self.answers.add(k)
        self._render_lesson(self.idx)

    def _flip_done(self):
        job=self.app.current_job
        if not is_qa_course(job):
            return
        lid=course()["lessons"][self.idx]["id"]
        changes=dict(self.app._curriculum_done)
        changes[lid]=not bool(changes.get(lid))
        progress=dict(self.app._current_progress, curriculum=changes)
        self.app.storage.save_progress(job["id"],progress)
        job["progress"]=progress
        self.app._current_progress=progress
        self.app._curriculum_done=changes
        self._select(self.idx)
