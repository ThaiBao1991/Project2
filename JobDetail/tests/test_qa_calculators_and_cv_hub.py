# -*- coding: utf-8 -*-
"""Tests for QA Calculators, upgraded QAView UX/UI, and Unified CV Studio Hub."""

import contextlib
import gc
import json
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.paths import CV_DIR, CV_HUB_PATH, DB_PATH, setup_sys_path
setup_sys_path()

import JobDetailApp
import qa_calculators


class TestQACalculators(unittest.TestCase):
    def test_r20_cu_and_al_with_warnings(self):
        res_cu = qa_calculators.calc_r20_conductor(0.00195, 32.0, 1.0, "Cu")
        self.assertAlmostEqual(res_cu["r20_ohm_per_km"], 1.95 / (1 + 0.00393 * 12.0), places=5)
        self.assertTrue(any("5°C" in w for w in res_cu["warnings"]))

        res_al = qa_calculators.calc_r20_conductor(0.00300, 20.0, 1.0, "Al")
        self.assertAlmostEqual(res_al["r20_ohm_per_km"], 3.0, places=6)
        self.assertEqual(res_al["warnings"], [])

        with self.assertRaises(ValueError):
            qa_calculators.calc_r20_conductor(0, 20.0, 1.0, "Cu")
        with self.assertRaises(ValueError):
            qa_calculators.calc_r20_conductor(0.01, 20.0, 1.0, "Fe")

    def test_decision_rule_guardbanding(self):
        indet = qa_calculators.eval_decision_rule(10.044, 9.95, 10.05, 0.01, "guardband")
        self.assertIn("INDETERMINATE", indet["status"])
        passed = qa_calculators.eval_decision_rule(10.00, 9.95, 10.05, 0.01, "guardband")
        self.assertEqual(passed["status"], "PASS")
        failed = qa_calculators.eval_decision_rule(10.06, 9.95, 10.05, 0.01, "guardband")
        self.assertIn("FAIL", failed["status"])
        with self.assertRaises(ValueError):
            qa_calculators.eval_decision_rule(10.0, 10.05, 9.95, 0.01, "guardband")

    def test_ppm_multi_shift_and_copq_dedup_and_aql(self):
        ppm = qa_calculators.calc_qa_defect_rates([
            {"shift": "Ca A", "defects": 3, "valid_checked": 300, "data_errors": 1},
            {"shift": "Ca B", "defects": 2, "valid_checked": 20, "data_errors": 2},
        ])
        self.assertAlmostEqual(ppm["pooled_rate_pct"], 5 / 320 * 100.0, places=4)
        self.assertEqual(ppm["total_data_errors"], 3)
        self.assertNotAlmostEqual(ppm["pooled_rate_pct"], ppm["naive_avg_pct"], places=2)

        copq = qa_calculators.calc_copq_dedup([
            {"event_id": "E01", "cost_type": "Scrap", "amount": 300},
            {"event_id": "E02", "cost_type": "Rework", "amount": 150},
            {"event_id": "E02", "cost_type": "Rework", "amount": 150},
        ])
        self.assertEqual(copq["valid_total"], 450.0)
        self.assertEqual(copq["excluded_dup_total"], 150.0)
        self.assertEqual(copq["duplicate_count"], 1)

        aql = qa_calculators.lookup_aql_sample(3500, "II", "1.0")
        self.assertEqual(aql["code_letter"], "L")
        self.assertEqual(aql["sample_size_n"], 200)
        self.assertEqual((aql["ac"], aql["re"]), (5, 6))


class TestQAViewAndCVHub(unittest.TestCase):
    def test_cv_studio_hub_files_and_integrity(self):
        self.assertTrue(CV_HUB_PATH.is_file(), "Thiếu cv/CV_Studio_Hub.html")
        lib_path = CV_DIR / "CV_Library_Default.json"
        self.assertTrue(lib_path.is_file(), "Thiếu cv/CV_Library_Default.json")

        lib = json.loads(lib_path.read_text(encoding="utf-8"))
        self.assertEqual(lib["documentKind"], "cv-studio-hub-v6")
        self.assertIn("QA-QC", lib["categories"])
        self.assertIn("OE / Cải tiến", lib["categories"])
        self.assertGreaterEqual(len(lib["profiles"]), 3)
        self.assertTrue(lib["sharedIdentity"]["avatar"].startswith("data:image/"))
        for prof in lib["profiles"]:
            # Avatar không bị nhân bản vào từng profile để tránh phình file & tràn quota
            self.assertEqual(prof["state"]["profile"]["avatar"], "")

        html = CV_HUB_PATH.read_text(encoding="utf-8")
        self.assertIn("CVStudioHubDB", html)
        self.assertIn("autoFitOnePage", html)
        self.assertIn("hubCategoryFilter", html)
        for bad in ("7 ngày", "theo CV gốc", "đ cải tiến"):
            self.assertNotIn(bad, html)

    def test_qa_view_ux_and_qa_calculator_headless(self):
        tmp_db = Path(tempfile.mktemp(suffix=".db"))
        shutil.copy2(DB_PATH, tmp_db)
        try:
            app = JobDetailApp.JobDetailApp(db_path=str(tmp_db))
            app.withdraw()
            app.update()

            # Chọn Job #4 (CADIVI QA)
            app._display_job_detail(4)
            app.update()
            self.assertIn("Công Cụ QA", app.btn_calc.cget("text"))

            # Mở tab Giáo Trình QA & kiểm tra lọc học phần + tìm kiếm + nút Trước/Tiếp
            app.tabview.set("🎓 Giáo Trình A–Z")
            app._render_current_tab()
            app.update()
            qa_view = app._cadivi_qa_view
            self.assertEqual(qa_view.lesson_box.size(), 28)
            qa_view.cb_qa_module.set("Hiệu chuẩn ISO/IEC 17025, IQC/AQL & Thực chiến hiện trường")
            qa_view._refresh_lesson_list()
            self.assertEqual(qa_view.lesson_box.size(), 4)
            qa_view._next_lesson()
            self.assertEqual(qa_view.idx, 25)
            qa_view._jump_to_interview()
            self.assertEqual(app.tabview.get(), "❓ Phỏng Vấn")

            # Mở tab Dòng Chảy QA 2 chế độ & lưu tiến độ qa_flow vào SQLite
            app.tabview.set("🏭 Dòng Chảy CADIVI")
            app._render_current_tab()
            app.update()
            qa_view._switch_flow_mode(qa_view._flow_modes[1])
            self.assertGreaterEqual(qa_view.case_box.size(), 10)
            qa_view._flip_case_done()
            with contextlib.closing(sqlite3.connect(str(tmp_db))) as conn:
                prog = json.loads(conn.execute("SELECT progress_json FROM jobs WHERE id=4").fetchone()[0])
                self.assertTrue(prog.get("qa_flow", {}).get("QAF-01"))

            # Mở tab Tài liệu QA 3 nhóm
            app.tabview.set("📚 Tài Liệu")
            app._render_current_tab()
            app.update()
            self.assertIn("resources", qa_view.frames)

            # Mở hộp thoại Công Cụ QA
            dlg = app._open_calculators()
            self.assertIsNotNone(dlg)
            dlg.update()
            self.assertIn("R20 chuẩn hóa", dlg.out_r20.get("1.0", "end"))
            dlg.destroy()

            # Chuyển về Job #1 (OE) để kiểm tra nút Công Cụ OE quay lại đúng
            app._display_job_detail(1)
            app.update()
            self.assertIn("Công Cụ OE", app.btn_calc.cget("text"))
            app.destroy()
        finally:
            gc.collect()
            if tmp_db.exists():
                try:
                    tmp_db.unlink()
                except PermissionError:
                    pass


if __name__ == "__main__":
    unittest.main()
