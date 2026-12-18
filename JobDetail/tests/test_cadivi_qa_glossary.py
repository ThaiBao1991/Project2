"""Regression tests for offline CADIVI QA term coverage and contextual links (V3)."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.paths import setup_sys_path
setup_sys_path()

import term_glossary as glossary
from cadivi_qa_glossary import CATEGORY, LESSON_TERMS, build_glossary, lesson_links
from cadivi_qa_view import course


class QAGlossaryTests(unittest.TestCase):
    def test_covers_every_lesson_and_every_declared_link(self):
        self.assertEqual(set(LESSON_TERMS), {row["id"] for row in course()["lessons"]})
        self.assertEqual(len(LESSON_TERMS), 28)
        for lesson_id, keys in LESSON_TERMS.items():
            with self.subTest(lesson=lesson_id):
                self.assertGreaterEqual(len(keys), 3)
                self.assertEqual(len(keys), len(set(keys)), f"Duplicate term in LESSON_TERMS[{lesson_id}]")
                links = [k for _, k in glossary.parse_rich_segments(lesson_links(lesson_id)) if k]
                self.assertEqual(links, list(keys))

    def test_definitions_search_and_data_controls(self):
        qa = build_glossary()
        self.assertGreaterEqual(len(qa), 64)
        self.assertEqual(len(glossary.search_terms("", CATEGORY)), len(qa))
        for key, value in qa.items():
            with self.subTest(term=key):
                self.assertEqual(glossary.get_term(key)["category"], CATEGORY)
                self.assertIn(value["lesson_id"], LESSON_TERMS)
                self.assertTrue(value["definition"])
        self.assertEqual(glossary.get_term("giám tra nội bộ")["term"], "Internal Audit")
        self.assertEqual(glossary.get_term("giữ lô")["term"], "HOLD")
        self.assertEqual(glossary.get_term("5 Why")["term"], "5 Whys")
        self.assertIn("Chưa có căn cứ", glossary.get_term("KSP KH")["definition"])
        self.assertNotEqual(glossary.get_term("điện trở cách điện")["term"], glossary.get_term("điện trở ruột dẫn")["term"])
        self.assertNotEqual(glossary.get_term("hiệu chuẩn")["term"], glossary.get_term("xác nhận thiết bị đo")["term"])

        for new_key in (
            "Incoming Inspection", "AQL", "CoA", "ISO/IEC 17025",
            "Calibration Certificate", "Intermediate Check",
            "Metrological Traceability", "Guardbanding",
            "Retroactive Assessment", "FAI", "Concession", "Quarantine",
        ):
            self.assertEqual(glossary.get_term(new_key)["term"], new_key)

    def test_regex_prefers_precise_phrase_and_respects_boundaries(self):
        text = "SLA, NCR-04, giám tra nội bộ, audit theo dõi, QMS, qax, phòng qa, WI, WIP, KSP KH, AQL, CoA, FAI"
        keys = [key for _, _, _, key in glossary.find_term_spans(text)]
        self.assertEqual(keys, ["SLA", "NCR", "Internal Audit", "Follow-up Audit", "QMS", "WI", "WIP", "KSP KH", "AQL", "CoA", "FAI"])


if __name__ == "__main__":
    unittest.main()
