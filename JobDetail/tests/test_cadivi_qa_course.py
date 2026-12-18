"""Offline assertions for the independent QA training asset bundle (V3)."""
from collections import Counter
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.paths import CADIVI_QA_DIR, setup_sys_path
setup_sys_path()

from cadivi_qa_view import course, is_qa_course


class CADIVIQACourseTest(unittest.TestCase):
    def test_only_explicit_course_routes_qa(self):
        self.assertFalse(is_qa_course(None))
        self.assertFalse(is_qa_course({"title": "QA", "analysis": {}}))
        self.assertFalse(is_qa_course({"analysis": {"course_id": "oe"}}))
        self.assertTrue(is_qa_course({"analysis": {"course_id": "cadivi_qa"}}))

    def test_28_lessons_have_non_circular_prerequisites_and_answers(self):
        data = course()
        self.assertEqual(data["version"], 3)
        self.assertEqual(len(data["lessons"]), 28)
        self.assertEqual(sorted(Counter(x["module"] for x in data["lessons"]).values()), [4] * 7)
        seen = {"Không"}
        for x in data["lessons"]:
            self.assertNotIn(x["id"], seen)
            self.assertIn(x["prereq"], seen)
            self.assertGreater(len(x["theory"]), 100)
            self.assertGreater(len(x["exercise"]), 60)
            self.assertGreater(len(x["answer"]), 90)
            seen.add(x["id"])
        self.assertEqual(len(data["flow"]), 6)
        self.assertTrue(any("ISO 9001:2026" in x["name"] for x in data["resources"]))
        cases = data.get("failure_cases", [])
        self.assertGreaterEqual(len(cases), 10)
        for c in cases:
            for field in ("id", "stage", "title", "risk", "action"):
                self.assertTrue(c.get(field), f"Missing {field} in QA failure case {c}")

        qa06_4 = next(x for x in data["lessons"] if x["id"] == "QA06-4")
        self.assertIn("ISO/IEC 17025", qa06_4["theory"])
        self.assertIn("hiệu chuẩn", qa06_4["theory"])
        self.assertIn("Fujikura", qa06_4["theory"])
        self.assertIn("3 ngày", qa06_4["theory"])

    def test_qa_analysis_v3_and_cheat_sheet_synced(self):
        analysis = json.loads((CADIVI_QA_DIR / "CADIVI_QA_Analysis_V2.json").read_text(encoding="utf-8"))
        self.assertEqual(analysis.get("course_version"), 3)
        qs = analysis.get("interview_prep", [])
        self.assertGreaterEqual(len(qs), 54)
        self.assertEqual(len({q["id"] for q in qs}), len(qs))
        self.assertEqual(len({q["question"] for q in qs}), len(qs))

        q12 = next(q for q in qs if q["id"] == "q_12")
        for kw in ("ISO/IEC 17025", "hiệu chuẩn", "Fujikura", "3 ngày"):
            self.assertIn(kw, q12["key_points"])

        cs_path = CADIVI_QA_DIR / "CheatSheet_Truoc_Phong_PV_CADIVI_QA.md"
        self.assertTrue(cs_path.is_file())
        cs_text = cs_path.read_text(encoding="utf-8")
        self.assertNotIn("$", cs_text)
        self.assertNotIn("[[", cs_text)
        self.assertIn("ISO/IEC 17025", cs_text)


if __name__ == "__main__":
    unittest.main()
