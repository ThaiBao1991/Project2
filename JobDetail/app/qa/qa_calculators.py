# -*- coding: utf-8 -*-
"""
qa_calculators.py - Bộ 4 Công Cụ Tính Nhanh Thực Chiến QA Hệ Thống & Lab Dây Cáp CADIVI.
Bao gồm:
  1. Quy đổi Điện trở Ruột dẫn R20 (IEC 60228) cho Đồng / Nhôm.
  2. Quy tắc Quyết định Phù hợp (Decision Rule & Guardbanding theo JCGM 106 / ISO/IEC 17025).
  3. Tỷ lệ Lỗi / PPM Gộp Nhiều Ca (Chống bẫy Trung bình cộng & tách DATA_ERROR).
  4. Kiểm trùng COPQ & Tra nhanh Cỡ mẫu AQL (ISO 2859-1 mức I/II/III).
"""

from __future__ import annotations

import customtkinter as ctk


# Hệ số nhiệt độ điện trở tại 20°C theo IEC 60228
ALPHA_20 = {
    "Cu": 0.00393,
    "Al": 0.00403,
}

# Bảng tra mã chữ cỡ mẫu ISO 2859-1 (Kiểm tra thường I / II / III)
_AQL_LOT_BANDS = [
    (2, 8, ("A", "A", "B")),
    (9, 15, ("A", "B", "C")),
    (16, 25, ("B", "C", "D")),
    (26, 50, ("C", "D", "E")),
    (51, 90, ("C", "E", "F")),
    (91, 150, ("D", "F", "G")),
    (151, 280, ("E", "G", "H")),
    (281, 500, ("F", "H", "J")),
    (501, 1200, ("G", "J", "K")),
    (1201, 3200, ("H", "K", "L")),
    (3201, 10000, ("J", "L", "M")),
    (10001, 35000, ("K", "M", "N")),
    (35001, 150000, ("L", "N", "P")),
    (150001, 500000, ("M", "P", "Q")),
    (500001, 10**9, ("N", "Q", "R")),
]

_CODE_TO_SAMPLE_N = {
    "A": 2, "B": 3, "C": 5, "D": 8, "E": 13, "F": 20, "G": 32, "H": 50,
    "J": 80, "K": 125, "L": 200, "M": 315, "N": 500, "P": 800, "Q": 1250, "R": 2000,
}

# Kiểm tra thường (Normal Inspection), single sampling plan (Ac, Re) theo ISO 2859-1 cho các AQL phổ biến
# Các ô có mũi tên chuyển cỡ mẫu đã được quy về cỡ mẫu hiệu lực hoặc giữ chuẩn ISO 2859-1 (Ac, Re)
_AQL_AC_RE = {
    "0.4":  {"A": (0, 1), "B": (0, 1), "C": (0, 1), "D": (0, 1), "E": (0, 1), "F": (0, 1), "G": (0, 1), "H": (0, 1), "J": (1, 2), "K": (1, 2), "L": (2, 3), "M": (3, 4), "N": (5, 6), "P": (7, 8), "Q": (10, 11), "R": (14, 15)},
    "0.65": {"A": (0, 1), "B": (0, 1), "C": (0, 1), "D": (0, 1), "E": (0, 1), "F": (0, 1), "G": (0, 1), "H": (1, 2), "J": (1, 2), "K": (2, 3), "L": (3, 4), "M": (5, 6), "N": (7, 8), "P": (10, 11), "Q": (14, 15), "R": (21, 22)},
    "1.0":  {"A": (0, 1), "B": (0, 1), "C": (0, 1), "D": (0, 1), "E": (0, 1), "F": (0, 1), "G": (1, 2), "H": (1, 2), "J": (2, 3), "K": (3, 4), "L": (5, 6), "M": (7, 8), "N": (10, 11), "P": (14, 15), "Q": (21, 22), "R": (21, 22)},
    "1.5":  {"A": (0, 1), "B": (0, 1), "C": (0, 1), "D": (0, 1), "E": (0, 1), "F": (1, 2), "G": (1, 2), "H": (2, 3), "J": (3, 4), "K": (5, 6), "L": (7, 8), "M": (10, 11), "N": (14, 15), "P": (21, 22), "Q": (21, 22), "R": (21, 22)},
    "2.5":  {"A": (0, 1), "B": (0, 1), "C": (0, 1), "D": (0, 1), "E": (1, 2), "F": (1, 2), "G": (2, 3), "H": (3, 4), "J": (5, 6), "K": (7, 8), "L": (10, 11), "M": (14, 15), "N": (21, 22), "P": (21, 22), "Q": (21, 22), "R": (21, 22)},
    "4.0":  {"A": (0, 1), "B": (0, 1), "C": (0, 1), "D": (1, 2), "E": (1, 2), "F": (2, 3), "G": (3, 4), "H": (5, 6), "J": (7, 8), "K": (10, 11), "L": (14, 15), "M": (21, 22), "N": (21, 22), "P": (21, 22), "Q": (21, 22), "R": (21, 22)},
}


def calc_r20_conductor(r_measured: float, temp_c: float, length_m: float, material: str = "Cu") -> dict:
    """Quy đổi điện trở ruột dẫn đo ở nhiệt độ T (°C) và chiều dài L (m) về R20 (Ω/km) theo IEC 60228."""
    mat = str(material or "Cu").strip()
    if mat not in ALPHA_20:
        raise ValueError("Vật liệu chỉ hỗ trợ 'Cu' (Đồng) hoặc 'Al' (Nhôm).")
    if r_measured <= 0:
        raise ValueError("Điện trở đo được phải > 0 Ω.")
    if length_m <= 0:
        raise ValueError("Chiều dài mẫu đo phải > 0 m.")
    if not (-20.0 <= temp_c <= 80.0):
        raise ValueError("Nhiệt độ mẫu phải nằm trong khoảng -20°C đến 80°C.")

    alpha = ALPHA_20[mat]
    r_per_km = r_measured * (1000.0 / length_m)
    factor = 1.0 + alpha * (temp_c - 20.0)
    if factor <= 0:
        raise ValueError("Hệ số quy đổi nhiệt độ không hợp lệ.")
    r20 = r_per_km / factor
    diff_pct = ((r_per_km - r20) / r20) * 100.0 if r20 else 0.0
    warnings = []
    if abs(temp_c - 20.0) > 5.0:
        warnings.append(f"Nhiệt độ mẫu ({temp_c:.1f}°C) chênh > 5°C so với 20°C — cần kiểm tra thời gian ổn nhiệt mẫu (QAF-01).")
    if length_m < 1.0:
        warnings.append("Chiều dài mẫu < 1m dễ tăng sai số tiếp xúc kẹp cầu đo Kelvin.")
    return {
        "material": mat,
        "alpha20": alpha,
        "r_measured_ohm": r_measured,
        "temp_c": temp_c,
        "length_m": length_m,
        "r_per_km_raw": round(r_per_km, 6),
        "r20_ohm_per_km": round(r20, 6),
        "temp_factor": round(factor, 6),
        "temp_drift_pct": round(diff_pct, 2),
        "warnings": warnings,
    }


def eval_decision_rule(measured: float, lsl: float, usl: float, u_expanded: float, mode: str = "guardband") -> dict:
    """Đánh giá kết quả đo gần giới hạn theo Simple Acceptance và Guardbanding (JCGM 106)."""
    if lsl >= usl:
        raise ValueError("Giới hạn dưới (LSL) phải nhỏ hơn giới hạn trên (USL).")
    if u_expanded < 0:
        raise ValueError("Độ không đảm bảo đo mở rộng U phải >= 0.")
    mode_norm = str(mode or "guardband").strip().lower()
    if mode_norm not in ("simple", "guardband"):
        raise ValueError("Chế độ đánh giá phải là 'simple' hoặc 'guardband'.")

    gb_lsl = lsl + u_expanded
    gb_usl = usl - u_expanded
    simple_pass = (lsl <= measured <= usl)

    if gb_lsl >= gb_usl and mode_norm == "guardband":
        raise ValueError("Vùng bảo vệ quá rộng (2 × U >= USL - LSL): thiết bị không đủ năng lực đo cho dung sai này.")

    if mode_norm == "simple":
        status = "PASS" if simple_pass else "FAIL (OOT)"
        action = "Đạt theo giới hạn danh định (Simple Acceptance)." if simple_pass else "Ngoài giới hạn dung sai — mở NCR, giữ lô HOLD theo quy trình."
    else:
        if gb_lsl <= measured <= gb_usl:
            status = "PASS"
            action = "Nằm an toàn trong vùng bảo vệ [LSL+U, USL-U] — kết luận Đạt với độ tin cậy cao."
        elif lsl <= measured <= usl:
            status = "INDETERMINATE (SÁT NGƯỠNG)"
            action = "Nằm trong vùng bất định sát LSL/USL! Không tự làm tròn; áp dụng quy tắc quyết định được duyệt hoặc chuyển cấp thẩm quyền."
        else:
            status = "FAIL (OOT)"
            action = "Vượt hẳn LSL/USL — giữ kết quả gốc, báo người có quyền HOLD lô và mở NCR."

    margin_lsl = measured - lsl
    margin_usl = usl - measured
    return {
        "measured": measured,
        "lsl": lsl,
        "usl": usl,
        "u_expanded": u_expanded,
        "mode": mode_norm,
        "gb_lsl": round(gb_lsl, 6),
        "gb_usl": round(gb_usl, 6),
        "simple_pass": simple_pass,
        "status": status,
        "nearest_margin": round(min(margin_lsl, margin_usl), 6),
        "action": action,
    }


def calc_qa_defect_rates(shift_rows: list[dict]) -> dict:
    """Tính tỷ lệ lỗi & PPM cho nhiều ca, chống bẫy trung bình cộng và tách riêng DATA_ERROR."""
    if not shift_rows:
        raise ValueError("Cần ít nhất 1 ca có dữ liệu để tính toán.")

    total_defects = 0
    total_valid = 0
    total_data_errors = 0
    per_shift = []

    for row in shift_rows:
        name = str(row.get("shift") or "Ca").strip() or "Ca"
        defects = int(row.get("defects", 0))
        valid = int(row.get("valid_checked", 0))
        d_err = int(row.get("data_errors", 0))
        if defects < 0 or valid < 0 or d_err < 0:
            raise ValueError(f"Số lượng ở '{name}' không được âm.")
        if defects > valid:
            raise ValueError(f"Số lỗi ({defects}) ở '{name}' không thể lớn hơn số mẫu hợp lệ ({valid}).")
        rate_pct = (defects / valid * 100.0) if valid > 0 else 0.0
        ppm = (defects / valid * 1_000_000.0) if valid > 0 else 0.0
        per_shift.append({
            "shift": name,
            "defects": defects,
            "valid_checked": valid,
            "data_errors": d_err,
            "rate_pct": round(rate_pct, 4),
            "ppm": round(ppm, 1),
            "small_sample_warn": 0 < valid < 30,
        })
        total_defects += defects
        total_valid += valid
        total_data_errors += d_err

    if total_valid <= 0:
        raise ValueError("Tổng số mẫu hợp lệ của tất cả các ca phải > 0.")

    pooled_rate_pct = (total_defects / total_valid) * 100.0
    pooled_ppm = (total_defects / total_valid) * 1_000_000.0
    active_rates = [x["rate_pct"] for x in per_shift if x["valid_checked"] > 0]
    naive_avg_pct = sum(active_rates) / len(active_rates) if active_rates else 0.0

    return {
        "per_shift": per_shift,
        "total_defects": total_defects,
        "total_valid": total_valid,
        "total_data_errors": total_data_errors,
        "pooled_rate_pct": round(pooled_rate_pct, 4),
        "pooled_ppm": round(pooled_ppm, 1),
        "naive_avg_pct": round(naive_avg_pct, 4),
    }


def calc_copq_dedup(records: list[dict]) -> dict:
    """Tính COPQ hợp lệ có kiểm trùng theo (event_id, cost_type) để tránh cộng trùng Rework/Scrap."""
    if not records:
        raise ValueError("Danh sách chi phí COPQ đang trống.")

    seen = set()
    by_type = {"Scrap": 0.0, "Rework": 0.0, "Complaint": 0.0, "Other": 0.0}
    valid_total = 0.0
    excluded_dup_total = 0.0
    duplicates = []

    for idx, rec in enumerate(records, 1):
        eid = str(rec.get("event_id") or "").strip().upper()
        ctype = str(rec.get("cost_type") or "Other").strip()
        if ctype not in by_type:
            ctype = "Other"
        amt = float(rec.get("amount", 0.0))
        if amt < 0:
            raise ValueError(f"Dòng #{idx} ({eid or 'N/A'}) có số tiền âm.")
        if not eid:
            raise ValueError(f"Dòng #{idx} thiếu mã sự kiện / mã lô để truy xuất trùng lặp.")

        sig = (eid, ctype)
        if sig in seen:
            excluded_dup_total += amt
            duplicates.append({"line": idx, "event_id": eid, "cost_type": ctype, "amount": amt})
            continue
        seen.add(sig)
        by_type[ctype] += amt
        valid_total += amt

    return {
        "valid_total": round(valid_total, 2),
        "excluded_dup_total": round(excluded_dup_total, 2),
        "duplicate_count": len(duplicates),
        "duplicates": duplicates,
        "by_type": {k: round(v, 2) for k, v in by_type.items()},
    }


def lookup_aql_sample(lot_size: int, inspection_level: str = "II", aql: str = "1.0") -> dict:
    """Tra nhanh mã chữ cỡ mẫu, cỡ mẫu n và cặp (Ac, Re) theo ISO 2859-1 (Kiểm tra thường)."""
    if lot_size < 2:
        raise ValueError("Cỡ lô theo bảng ISO 2859-1 phải >= 2 đơn vị (lô 1 đơn vị kiểm 100%).")
    lvl_map = {"I": 0, "II": 1, "III": 2}
    lvl = str(inspection_level or "II").strip().upper()
    if lvl not in lvl_map:
        raise ValueError("Bậc kiểm tra chỉ hỗ trợ I, II hoặc III.")
    aql_key = str(aql or "1.0").strip()
    if aql_key not in _AQL_AC_RE:
        raise ValueError(f"Mức AQL '{aql_key}' chưa có trong bảng tra nhanh ({', '.join(_AQL_AC_RE)}).")

    code = "A"
    for lo, hi, codes in _AQL_LOT_BANDS:
        if lo <= lot_size <= hi:
            code = codes[lvl_map[lvl]]
            break
    n = _CODE_TO_SAMPLE_N[code]
    effective_n = min(n, lot_size)
    ac, re_val = _AQL_AC_RE[aql_key][code]
    return {
        "lot_size": lot_size,
        "inspection_level": lvl,
        "aql": aql_key,
        "code_letter": code,
        "sample_size_n": effective_n,
        "table_sample_n": n,
        "ac": ac,
        "re": re_val,
        "note": "Bảng tra nhanh cho Kiểm tra thường (Normal Inspection). Luôn đối chiếu kế hoạch lấy mẫu nội bộ được phê duyệt.",
    }


# =====================================================================
# CỬA SỔ POPUP BỘ CÔNG CỤ TÍNH NHANH QA
# =====================================================================
class QACalculatorDialog(ctk.CTkToplevel):
    """Cửa sổ 4 công cụ tính nhanh thực chiến QA Dây Cáp Điện & ISO/IEC 17025."""

    def __init__(self, parent, theme):
        super().__init__(parent)
        self.theme = theme
        self.title("🧪 Bộ Công Cụ Tính Nhanh Thực Chiến QA — CADIVI")
        self.geometry("860x660")
        self.minsize(720, 560)
        self.configure(fg_color=theme["base"])
        self.transient(parent)
        self.bind("<Escape>", lambda _e: self.destroy())

        self._build_ui()
        self._center_window()

    def _center_window(self):
        self.update_idletasks()
        w, h = self.winfo_width(), self.winfo_height()
        x = (self.winfo_screenwidth() // 2) - (w // 2)
        y = (self.winfo_screenheight() // 2) - (h // 2)
        self.geometry(f"{w}x{h}+{x}+{y}")

    def _make_field(self, parent, row, label, default_val):
        ctk.CTkLabel(parent, text=label, font=ctk.CTkFont(size=12), text_color=self.theme["text"], anchor="w").grid(
            row=row, column=0, sticky="w", padx=(10, 8), pady=5
        )
        ent = ctk.CTkEntry(
            parent, width=200, height=30, fg_color=self.theme["crust"],
            border_color=self.theme["surface1"], text_color=self.theme["text"]
        )
        ent.insert(0, str(default_val))
        ent.grid(row=row, column=1, sticky="ew", padx=(0, 10), pady=5)
        parent.columnconfigure(1, weight=1)
        return ent

    def _make_output_box(self, parent, height=190):
        tb = ctk.CTkTextbox(
            parent, height=height, fg_color=self.theme["crust"],
            text_color=self.theme["text"], font=ctk.CTkFont(family="Consolas", size=12), wrap="word"
        )
        tb.pack(fill="both", expand=True, padx=10, pady=(6, 10))
        return tb

    def _set_output(self, tb, text):
        tb.configure(state="normal")
        tb.delete("1.0", "end")
        tb.insert("1.0", text)
        tb.configure(state="disabled")

    def _build_ui(self):
        t = self.theme
        ctk.CTkLabel(
            self,
            text="🧪 BỘ CÔNG CỤ THỰC HÀNH QA HỆ THỐNG & LAB DÂY CÁP (IEC 60228 • JCGM 106 • PPM • COPQ/AQL)",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=t["cyan"]
        ).pack(anchor="w", padx=16, pady=(12, 6))

        tabs = ctk.CTkTabview(
            self, fg_color=t["surface0"], segmented_button_fg_color=t["crust"],
            segmented_button_selected_color=t["blue"], corner_radius=8
        )
        tabs.pack(fill="both", expand=True, padx=14, pady=(0, 14))

        self._build_r20_tab(tabs.add("⚡ R20 Dây Cáp"))
        self._build_decision_tab(tabs.add("🎯 Decision Rule"))
        self._build_ppm_tab(tabs.add("📊 PPM Đa Ca"))
        self._build_copq_aql_tab(tabs.add("💰 COPQ & AQL"))

    def _build_r20_tab(self, tab):
        frm = ctk.CTkFrame(tab, fg_color=self.theme["mantle"], corner_radius=8)
        frm.pack(fill="x", padx=10, pady=8)
        self.e_r20_r = self._make_field(frm, 0, "Điện trở đo được tại hiện trường R_T (Ω):", "0.00195")
        self.e_r20_t = self._make_field(frm, 1, "Nhiệt độ mẫu lúc đo T (°C):", "32.0")
        self.e_r20_l = self._make_field(frm, 2, "Chiều dài mẫu đo L (m):", "1.0")
        ctk.CTkLabel(frm, text="Vật liệu ruột dẫn (IEC 60228):", font=ctk.CTkFont(size=12), text_color=self.theme["text"]).grid(
            row=3, column=0, sticky="w", padx=(10, 8), pady=5
        )
        self.cb_r20_mat = ctk.CTkComboBox(
            frm, values=["Cu", "Al"], width=200, height=30,
            fg_color=self.theme["crust"], button_color=self.theme["surface1"], text_color=self.theme["text"]
        )
        self.cb_r20_mat.set("Cu")
        self.cb_r20_mat.grid(row=3, column=1, sticky="ew", padx=(0, 10), pady=5)

        ctk.CTkButton(
            tab, text="⚡ Quy Đổi Về R20 (Ω/km)", height=32, font=ctk.CTkFont(weight="bold"),
            fg_color=self.theme["green"], text_color=self.theme["crust"], command=self._run_r20
        ).pack(anchor="w", padx=10, pady=(2, 4))
        self.out_r20 = self._make_output_box(tab)
        self._run_r20()

    def _run_r20(self):
        try:
            r = calc_r20_conductor(
                float(self.e_r20_r.get()), float(self.e_r20_t.get()),
                float(self.e_r20_l.get()), self.cb_r20_mat.get()
            )
            warn_str = "\n".join(f"⚠ {w}" for w in r["warnings"]) if r["warnings"] else "✓ Điều kiện nhiệt độ & chiều dài ổn định."
            txt = (
                f"=== KẾT QUẢ QUY ĐỔI ĐIỆN TRỞ R20 ({r['material']} · α20 = {r['alpha20']}/°C) ===\n"
                f"• R quy theo km (chưa bù nhiệt) : {r['r_per_km_raw']:.6f} Ω/km\n"
                f"• Hệ số nhiệt độ [1 + α(T−20)]  : {r['temp_factor']:.6f}\n"
                f"• R20 chuẩn hóa (tại 20°C)     : {r['r20_ohm_per_km']:.6f} Ω/km\n"
                f"• Độ lệch do nhiệt độ          : {r['temp_drift_pct']:+.2f}%\n\n"
                f"{warn_str}"
            )
        except Exception as exc:
            txt = f"❌ Lỗi nhập liệu: {exc}"
        self._set_output(self.out_r20, txt)

    def _build_decision_tab(self, tab):
        frm = ctk.CTkFrame(tab, fg_color=self.theme["mantle"], corner_radius=8)
        frm.pack(fill="x", padx=10, pady=8)
        self.e_dr_val = self._make_field(frm, 0, "Giá trị đo được (mm):", "10.044")
        self.e_dr_lsl = self._make_field(frm, 1, "Giới hạn dưới LSL (mm):", "9.95")
        self.e_dr_usl = self._make_field(frm, 2, "Giới hạn trên USL (mm):", "10.05")
        self.e_dr_u = self._make_field(frm, 3, "Độ không đảm bảo đo mở rộng U (mm):", "0.01")
        ctk.CTkLabel(frm, text="Quy tắc quyết định:", font=ctk.CTkFont(size=12), text_color=self.theme["text"]).grid(
            row=4, column=0, sticky="w", padx=(10, 8), pady=5
        )
        self.cb_dr_mode = ctk.CTkComboBox(
            frm, values=["guardband", "simple"], width=200, height=30,
            fg_color=self.theme["crust"], button_color=self.theme["surface1"], text_color=self.theme["text"]
        )
        self.cb_dr_mode.set("guardband")
        self.cb_dr_mode.grid(row=4, column=1, sticky="ew", padx=(0, 10), pady=5)

        ctk.CTkButton(
            tab, text="🎯 Kiểm Tra Decision Rule", height=32, font=ctk.CTkFont(weight="bold"),
            fg_color=self.theme["blue"], text_color=self.theme["crust"], command=self._run_decision
        ).pack(anchor="w", padx=10, pady=(2, 4))
        self.out_dr = self._make_output_box(tab)
        self._run_decision()

    def _run_decision(self):
        try:
            r = eval_decision_rule(
                float(self.e_dr_val.get()), float(self.e_dr_lsl.get()),
                float(self.e_dr_usl.get()), float(self.e_dr_u.get()), self.cb_dr_mode.get()
            )
            txt = (
                f"=== KẾT LUẬN PHÙ HỢP ({r['mode'].upper()}) ===\n"
                f"• Trạng thái phán định        : {r['status']}\n"
                f"• Giới hạn danh định          : [{r['lsl']}, {r['usl']}]\n"
                f"• Vùng bảo vệ Guardband (±U)  : [{r['gb_lsl']}, {r['gb_usl']}]\n"
                f"• Khoảng cách tới mép gần nhất: {r['nearest_margin']:.6f}\n\n"
                f"👉 Hành động QA: {r['action']}"
            )
        except Exception as exc:
            txt = f"❌ Lỗi nhập liệu: {exc}"
        self._set_output(self.out_dr, txt)

    def _build_ppm_tab(self, tab):
        frm = ctk.CTkFrame(tab, fg_color=self.theme["mantle"], corner_radius=8)
        frm.pack(fill="x", padx=10, pady=8)
        self.e_ppm_a = self._make_field(frm, 0, "Ca A (Lỗi / Hợp lệ / DATA_ERROR, vd: 3,300,1):", "3,300,1")
        self.e_ppm_b = self._make_field(frm, 1, "Ca B (Lỗi / Hợp lệ / DATA_ERROR, vd: 2,20,2):", "2,20,2")
        self.e_ppm_c = self._make_field(frm, 2, "Ca C (tùy chọn, để trống nếu 2 ca):", "0,0,0")

        ctk.CTkButton(
            tab, text="📊 Tính PPM Gộp Chuẩn", height=32, font=ctk.CTkFont(weight="bold"),
            fg_color=self.theme["yellow"], text_color=self.theme["crust"], command=self._run_ppm
        ).pack(anchor="w", padx=10, pady=(2, 4))
        self.out_ppm = self._make_output_box(tab)
        self._run_ppm()

    def _run_ppm(self):
        try:
            rows = []
            for label, ent in (("Ca A", self.e_ppm_a), ("Ca B", self.e_ppm_b), ("Ca C", self.e_ppm_c)):
                raw = ent.get().strip()
                if not raw:
                    continue
                parts = [int(x.strip()) for x in raw.split(",")]
                if len(parts) != 3:
                    raise ValueError(f"{label} phải nhập đúng 3 số nguyên cách nhau bởi dấu phẩy: lỗi,hợp_lệ,data_error")
                if parts[1] == 0 and parts[0] == 0 and parts[2] == 0:
                    continue
                rows.append({"shift": label, "defects": parts[0], "valid_checked": parts[1], "data_errors": parts[2]})
            r = calc_qa_defect_rates(rows)
            lines = ["=== PHÂN TÍCH TỶ LỆ LỖI ĐA CA (KHÔNG CỘNG TRUNG BÌNH %) ==="]
            for s in r["per_shift"]:
                warn = " ⚠ Cỡ mẫu < 30" if s["small_sample_warn"] else ""
                lines.append(
                    f"• {s['shift']}: {s['defects']}/{s['valid_checked']} = {s['rate_pct']:.2f}% ({s['ppm']:,.0f} PPM) | DATA_ERROR: {s['data_errors']}{warn}"
                )
            lines.extend([
                "",
                f"✅ Tổng gộp chuẩn (Σlỗi / Σhợp lệ): {r['total_defects']}/{r['total_valid']} = {r['pooled_rate_pct']:.4f}% ({r['pooled_ppm']:,.1f} PPM)",
                f"⚠ Bẫy nếu lấy trung bình cộng % các ca: {r['naive_avg_pct']:.4f}% (SAI lệch cỡ mẫu!)",
                f"🔎 Tổng bản ghi DATA_ERROR cần làm sạch riêng: {r['total_data_errors']} dòng (không gộp vào PASS/FAIL).",
            ])
            txt = "\n".join(lines)
        except Exception as exc:
            txt = f"❌ Lỗi nhập liệu: {exc}"
        self._set_output(self.out_ppm, txt)

    def _build_copq_aql_tab(self, tab):
        frm = ctk.CTkFrame(tab, fg_color=self.theme["mantle"], corner_radius=8)
        frm.pack(fill="x", padx=10, pady=8)
        self.e_copq_lines = self._make_field(
            frm, 0, "Dòng COPQ (MaSuKien:Loai:SoTien, vd E01:Scrap:300,E02:Rework:150,E02:Rework:150):",
            "E01:Scrap:300,E02:Rework:150,E02:Rework:150"
        )
        self.e_aql_lot = self._make_field(frm, 1, "Cỡ lô kiểm tra AQL (số cuộn / bao):", "3500")
        ctk.CTkLabel(frm, text="Bậc kiểm / Mức AQL:", font=ctk.CTkFont(size=12), text_color=self.theme["text"]).grid(
            row=2, column=0, sticky="w", padx=(10, 8), pady=5
        )
        sub = ctk.CTkFrame(frm, fg_color="transparent")
        sub.grid(row=2, column=1, sticky="ew", padx=(0, 10), pady=5)
        self.cb_aql_lvl = ctk.CTkComboBox(sub, values=["I", "II", "III"], width=90, height=30, fg_color=self.theme["crust"], button_color=self.theme["surface1"], text_color=self.theme["text"])
        self.cb_aql_lvl.set("II")
        self.cb_aql_lvl.pack(side="left", padx=(0, 8))
        self.cb_aql_val = ctk.CTkComboBox(sub, values=list(_AQL_AC_RE.keys()), width=100, height=30, fg_color=self.theme["crust"], button_color=self.theme["surface1"], text_color=self.theme["text"])
        self.cb_aql_val.set("1.0")
        self.cb_aql_val.pack(side="left")

        ctk.CTkButton(
            tab, text="💰 Tính COPQ & Tra Cỡ Mẫu AQL", height=32, font=ctk.CTkFont(weight="bold"),
            fg_color=self.theme["peach"], text_color=self.theme["crust"], command=self._run_copq_aql
        ).pack(anchor="w", padx=10, pady=(2, 4))
        self.out_copq = self._make_output_box(tab)
        self._run_copq_aql()

    def _run_copq_aql(self):
        try:
            records = []
            for part in self.e_copq_lines.get().split(","):
                p = part.strip()
                if not p:
                    continue
                bits = [x.strip() for x in p.split(":")]
                if len(bits) != 3:
                    raise ValueError("Mỗi mục COPQ phải có dạng MaSuKien:Loai:SoTien")
                records.append({"event_id": bits[0], "cost_type": bits[1], "amount": float(bits[2])})
            c = calc_copq_dedup(records)
            a = lookup_aql_sample(int(float(self.e_aql_lot.get())), self.cb_aql_lvl.get(), self.cb_aql_val.get())
            txt = (
                f"=== KIỂM TRÙNG CHI PHÍ CHẤT LƯỢNG KÉM (COPQ) ===\n"
                f"• Tổng COPQ hợp lệ (đã lọc trùng) : {c['valid_total']:,.2f}\n"
                f"• Chi tiết: Scrap={c['by_type']['Scrap']:,.2f} | Rework={c['by_type']['Rework']:,.2f} | Complaint={c['by_type']['Complaint']:,.2f}\n"
                f"• Đã loại {c['duplicate_count']} dòng trùng : {c['excluded_dup_total']:,.2f}\n\n"
                f"=== TRA NHANH AQL (ISO 2859-1 · BẬC {a['inspection_level']} · AQL {a['aql']}) ===\n"
                f"• Cỡ lô: {a['lot_size']:,} → Mã chữ: {a['code_letter']} → Cỡ mẫu n = {a['sample_size_n']}\n"
                f"• Ngưỡng quyết định: Chấp nhận (Ac) ≤ {a['ac']} | Từ chối (Re) ≥ {a['re']}\n"
                f"ℹ {a['note']}"
            )
        except Exception as exc:
            txt = f"❌ Lỗi nhập liệu: {exc}"
        self._set_output(self.out_copq, txt)
