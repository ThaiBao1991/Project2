"""Offline black-box tests for the redesigned website-style OfflineLookupApp & Reader.

100% offline unittest.TestCase suite using tempfile.TemporaryDirectory().
Never touches D:\\Intramart_TaiLieuChiThiSX, repo-root config_local.json,
127.0.0.1:9222, or live network endpoints.
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import intramart_common as common
import offline_lookup_app as lookup_app
import part1_bo234_exporter as p1_exporter


class TestOfflineReaderRedesignFilters(unittest.TestCase):
    def _seed_sample_catalog(self, root: Path) -> None:
        p1_exporter.upsert_records(
            root,
            [
                {
                    "record_uid": "p1_full_01",
                    "item_code": "MTR-ALPHA(2)",
                    "manage_no": "RTR-A99",
                    "doc_no": "STD-A01",
                    "title": "MTR-ALPHA(2) - Motor DC - NIDEC",
                    "department": "Line 1 Đúc",
                    "status": "Có",
                    "extra": {
                        "product_type": "DC-MOTOR",
                        "pkg_pallet": "PLT-ALPHA",
                        "pkg_carton": "CTN-ALPHA",
                        "set_type": "Bộ chính",
                        "customer": "NIDEC VIỆT NAM",
                        "line": "Line 1 Đúc",
                        "khsx": "Có",
                        "specs": {
                            "Comi": "CM-12",
                            "Dây đồng": "0.45mm",
                            "Đường kính": "30mm",
                            "Số vòng dây": "150",
                            "D_V": "12V",
                            "Sơ đồ kết dây": "WD-12",
                            "Mã số rotor": "RTR-A99",
                        },
                        "categories": [
                            {
                                "category": "1. Lai lịch",
                                "items": [
                                    {
                                        "doc_label": "LL-01",
                                        "title": "Lai lịch Đ01",
                                        "source_url": "http://192.168.40.23/TLCTSX/ll01.pdf",
                                        "original_filename": "ll01.pdf",
                                    }
                                ],
                            },
                            {
                                "category": "2. Quy cách sản phẩm",
                                "items": [
                                    {
                                        "doc_label": "QCSP-888",
                                        "title": "Quy cách đặc biệt",
                                        "source_url": "http://192.168.40.23/TLCTSX/qc888.pdf",
                                        "original_filename": "qc888.pdf",
                                    }
                                ],
                            },
                            {
                                "category": "3. TCCĐ có mã vạch (PLOT)",
                                "items": [
                                    {
                                        "doc_label": "PLOT-11",
                                        "title": "Plot bar",
                                        "source_url": "",
                                    }
                                ],
                            },
                            {
                                "category": "6. Tiêu chuẩn chất lượng",
                                "items": [
                                    {
                                        "doc_label": "TCCL-66",
                                        "title": "Chất lượng ISO",
                                        "source_url": "http://192.168.40.23/TLCTSX/tccl66.xlsx",
                                        "original_filename": "tccl66.xlsx",
                                    }
                                ],
                            },
                            {
                                "category": "10. Bản vẽ linh kiện",
                                "items": [
                                    {
                                        "doc_label": "BVLK-10",
                                        "title": "Bản vẽ trục rotor",
                                        "source_url": "http://192.168.40.23/TLCTSX/bvlk10.pdf",
                                        "original_filename": "bvlk10.pdf",
                                    }
                                ],
                            },
                            {
                                "category": "13. Bản chỉ thị thay đổi CP-Line",
                                "items": [
                                    {
                                        "doc_label": "CPCHG-13",
                                        "title": "Thay đổi line Đúc",
                                        "source_url": "http://192.168.40.23/TLCTSX/cpchg13.pdf",
                                        "original_filename": "cpchg13.pdf",
                                    }
                                ],
                            },
                        ],
                    },
                    "attachments": [
                        {
                            "original_filename": "ll01.pdf",
                            "source_url": "http://192.168.40.23/TLCTSX/ll01.pdf",
                            "content_bytes": b"%PDF-1.4 LL01",
                        },
                        {
                            "original_filename": "qc888.pdf",
                            "source_url": "http://192.168.40.23/TLCTSX/qc888.pdf",
                            "content_bytes": b"%PDF-1.4 QC888",
                        },
                        {
                            "original_filename": "tccl66.xlsx",
                            "source_url": "http://192.168.40.23/TLCTSX/tccl66.xlsx",
                            "content_bytes": b"PK\x03\x04TCCL66",
                        },
                        {
                            "original_filename": "bvlk10.pdf",
                            "source_url": "http://192.168.40.23/TLCTSX/bvlk10.pdf",
                            "download_status": "failed",
                            "http_status": 404,
                            "error_message": "Not Found",
                        },
                        {
                            "original_filename": "cpchg13.pdf",
                            "source_url": "http://192.168.40.23/TLCTSX/cpchg13.pdf",
                            "content_bytes": b"%PDF-1.4 CPCHG13",
                        },
                        {
                            "original_filename": "orphan_extra.txt",
                            "source_url": "http://192.168.40.23/TLCTSX/orphan_extra.txt",
                            "content_bytes": b"ORPHAN_TEXT",
                        },
                    ],
                },
                {
                    "record_uid": "p1_copy3_02",
                    "item_code": "MTR-BETA(3)",
                    "manage_no": "RTR-B55",
                    "doc_no": "STD-B02",
                    "title": "MTR-BETA(3) - Motor AC - PANASONIC",
                    "department": "Line 2 Hàn",
                    "status": "Không",
                    "extra": {
                        "product_type": "AC-MOTOR",
                        "set_type": "Bộ phụ",
                        "customer": "PANASONIC",
                        "khsx": "Không",
                        "specs": {"Comi": "CM-99", "Dây đồng": "0.80mm"},
                    },
                    "attachments": [
                        {
                            "original_filename": "beta_only_fail.pdf",
                            "source_url": "http://192.168.40.23/TLCTSX/beta_fail.pdf",
                            "download_status": "failed",
                            "http_status": 500,
                            "error_message": "HTTP 500",
                        }
                    ],
                },
                {
                    "record_uid": "p1_docmatch_03",
                    "item_code": "OTHER-CODE",
                    "doc_no": "MTR-GAMMA",
                    "title": "Record matching BOM via doc_no",
                    "department": "Line 3",
                    "status": "Có",
                    "attachments": [],
                },
            ],
            subsystem_code="part1_bo234",
        )

        p1_exporter.upsert_bom_items(
            root,
            [
                {
                    "model": "MOD-A",
                    "mtr_code": "MTR-ALPHA",
                    "part_no": "PN-COMP-900",
                    "mtr_desc": "Motor Alpha",
                    "comp_code": "COMP-SHAFT-1",
                    "comp_name": "Trục thép đặc biệt",
                    "customer_code": "C1",
                    "customer_name": "NIDEC",
                    "pm_level": "1",
                },
                {
                    "model": "MOD-B",
                    "mtr_code": "MTR-BETA",
                    "part_no": "PN-COMP-901",
                    "mtr_desc": "Motor Beta",
                    "comp_code": "COMP-MAGNET-2",
                    "comp_name": "Nam châm ferrite",
                    "customer_code": "C2",
                    "customer_name": "PANASONIC",
                    "pm_level": "1",
                },
                {
                    "model": "MOD-G",
                    "mtr_code": "MTR-GAMMA",
                    "part_no": "PN-COMP-902",
                    "mtr_desc": "Motor Gamma",
                    "comp_code": "COMP-GAMMA-3",
                    "comp_name": "Cuộn đồng Gamma",
                    "customer_code": "C3",
                    "customer_name": "SONY",
                    "pm_level": "1",
                },
            ],
        )

        # Parts 2..10 records for tailored filter tests
        p1_exporter.upsert_records(
            root,
            [
                {
                    "record_uid": "p3_rec_01",
                    "item_code": "COMP-SHAFT-1",
                    "manage_no": "MGR-301",
                    "doc_no": "DWG-301-VN",
                    "title": "Bản vẽ trục ĐẶC BIỆT",
                    "department": "Phòng Thiết Kế",
                    "status": "Đang hiệu lực",
                    "extra": {
                        "columns": {
                            "Chủng loại": "TRỤC MOTOR",
                            "Khách hàng": "NIDEC CORP",
                        }
                    },
                    "attachments": [
                        {
                            "original_filename": "dwg301.dwg",
                            "source_url": "http://192.168.40.23/TLCTSX/dwg301.dwg",
                            "content_bytes": b"DWG_DATA",
                        }
                    ],
                },
            ],
            subsystem_code="part3_banve",
        )
        p1_exporter.upsert_records(
            root,
            [
                {
                    "record_uid": "p10_rec_01",
                    "item_code": "MTR-ALPHA",
                    "doc_no": "PPAP-550",
                    "title": "Hồ sơ PPAP Level 3",
                    "department": "Phòng QA",
                    "status": "Đã duyệt",
                    "extra": {
                        "product_type": "DC-MOTOR",
                        "customer": "NIDEC CORP",
                        "detail_doc_ids": ["DOCID-9988"],
                    },
                    "attachments": [],
                }
            ],
            subsystem_code="part10_ppap",
        )

    def test_search_records_bom_part_part1_filters_part2to10_filters_and_file_filters(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._seed_sample_catalog(root)
            reader = lookup_app.OfflineCatalogReader(root)

            # 1. bom_part cross-query: (2), (3), and doc_no matches
            hits_alpha_comp = reader.search_records(
                subsystem_code="part1_bo234",
                filters={"bom_part": "COMP-SHAFT-1"},
            )
            self.assertEqual([r["record_uid"] for r in hits_alpha_comp], ["p1_full_01"])

            hits_beta_partno = reader.search_records(
                subsystem_code="part1_bo234",
                filters={"bom_part": "PN-COMP-901"},
            )
            self.assertEqual([r["record_uid"] for r in hits_beta_partno], ["p1_copy3_02"])

            hits_gamma_name = reader.search_records(
                subsystem_code="part1_bo234",
                filters={"bom_part": "cuon dong gamma"},
            )
            self.assertEqual([r["record_uid"] for r in hits_gamma_name], ["p1_docmatch_03"])

            hits_none = reader.search_records(
                subsystem_code="part1_bo234",
                filters={"bom_part": "DOES-NOT-EXIST"},
            )
            self.assertEqual(hits_none, [])

            # 2. Part 1 TRA CỨU CHI TIẾT multi-field AND filtering + folded Vietnamese + extra_json categories/specs
            hits_multi = reader.search_records(
                subsystem_code="part1_bo234",
                filters={
                    "item_code": "mtr-alpha",
                    "product_standard": "qcsp-888",
                    "quality_standard": "tccl-66",
                    "part_drawing": "bvlk-10",
                    "cp_line_change": "cpchg-13",
                    "package_drawing": "plt-alpha",
                    "carton_drawing": "ctn-alpha",
                    "plot": "plot-11",
                    "set_type": "bo chinh",
                    "line": "line 1 duc",
                    "khsx": "Có",
                    "rotor": "rtr-a99",
                    "product_type": "dc-motor",
                    "customer": "nidec viet nam",
                    "comi": "cm-12",
                    "copper_wire": "0.45mm",
                    "diameter": "30mm",
                    "turns": "150",
                    "d_v": "12v",
                    "wiring_diagram": "wd-12",
                    "bom_part": "truc thep dac biet",
                },
            )
            self.assertEqual([r["record_uid"] for r in hits_multi], ["p1_full_01"])

            # AND semantics: changing 1 field mismatches
            self.assertEqual(
                reader.search_records(
                    subsystem_code="part1_bo234",
                    filters={"item_code": "mtr-alpha", "comi": "WRONG-COMI"},
                ),
                [],
            )

            # khsx filter 'Không' matches p1_copy3_02
            hits_khsx_no = reader.search_records(
                subsystem_code="part1_bo234",
                filters={"khsx": "Không"},
            )
            self.assertEqual([r["record_uid"] for r in hits_khsx_no], ["p1_copy3_02"])

            # 3. Parts 2..10 filters (doc_no, title, product_type, customer, department, status, related_code)
            hits_p3 = reader.search_records(
                subsystem_code="part3_banve",
                filters={
                    "doc_no": "dwg-301-vn",
                    "title": "truc dac biet",
                    "product_type": "truc motor",
                    "customer": "nidec corp",
                    "department": "phong thiet ke",
                    "status": "dang hieu luc",
                    "related_code": "comp-shaft-1",
                },
            )
            self.assertEqual([r["record_uid"] for r in hits_p3], ["p3_rec_01"])

            hits_p10_related = reader.search_records(
                subsystem_code="part10_ppap",
                filters={"related_code": "DOCID-9988"},
            )
            self.assertEqual([r["record_uid"] for r in hits_p10_related], ["p10_rec_01"])

            # 4. get_file_extensions + SQL EXISTS file_ext & file_status filters
            exts_p1 = reader.get_file_extensions("part1_bo234")
            self.assertEqual(exts_p1, [".pdf", ".txt", ".xlsx"])
            exts_all = reader.get_file_extensions("ALL")
            self.assertEqual(exts_all, [".dwg", ".pdf", ".txt", ".xlsx"])

            hits_xlsx = reader.search_records(subsystem_code="part1_bo234", file_ext="xlsx")
            self.assertEqual([r["record_uid"] for r in hits_xlsx], ["p1_full_01"])

            hits_ok = reader.search_records(subsystem_code="part1_bo234", file_status="Đã tải OK")
            self.assertEqual([r["record_uid"] for r in hits_ok], ["p1_full_01"])

            hits_failed = reader.search_records(subsystem_code="part1_bo234", file_status="Chưa tải / Lỗi")
            self.assertEqual(
                {r["record_uid"] for r in hits_failed},
                {"p1_full_01", "p1_copy3_02"},
            )

            # Combined file_ext + file_status on same attachment row (EXISTS)
            hits_xlsx_failed = reader.search_records(
                subsystem_code="part1_bo234", file_ext=".xlsx", file_status="Chưa tải / Lỗi"
            )
            self.assertEqual(hits_xlsx_failed, [])

    def test_get_part1_structured_detail_7_specs_14_categories_and_cross_links(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._seed_sample_catalog(root)
            reader = lookup_app.OfflineCatalogReader(root)

            self.assertIsNone(reader.get_part1_structured_detail("does_not_exist"))

            sdet = reader.get_part1_structured_detail("p1_full_01")
            assert sdet is not None

            # 7 ordered specs
            self.assertEqual(list(sdet["specs"].keys()), list(lookup_app.PART1_SPEC_ORDER))
            self.assertEqual(sdet["specs"]["Comi"], "CM-12")
            self.assertEqual(sdet["specs"]["Dây đồng"], "0.45mm")
            self.assertEqual(sdet["specs"]["Đường kính"], "30mm")
            self.assertEqual(sdet["specs"]["Số vòng dây"], "150")
            self.assertEqual(sdet["specs"]["D_V"], "12V")
            self.assertEqual(sdet["specs"]["Sơ đồ kết dây"], "WD-12")
            self.assertEqual(sdet["specs"]["Mã số rotor"], "RTR-A99")

            # 14 ordered categories_14 slots
            cats = sdet["categories_14"]
            self.assertEqual(len(cats), 14)
            self.assertEqual([c["index"] for c in cats], list(range(1, 15)))
            self.assertEqual([c["name"] for c in cats], list(lookup_app.PART1_14_CATEGORIES))

            # Slot 1 (Lai lịch): ll01.pdf + orphan_extra.txt fallback
            slot1_titles = [it["title"] for it in cats[0]["items"]]
            self.assertIn("Lai lịch Đ01", slot1_titles)
            self.assertIn("orphan_extra.txt", slot1_titles)
            ll_item = [it for it in cats[0]["items"] if it["doc_label"] == "LL-01"][0]
            self.assertTrue(ll_item["file_exists"])
            self.assertTrue(Path(ll_item["abs_path"]).is_file())
            self.assertEqual(ll_item["download_status"], "ok")

            # Slot 2 (Quy cách sản phẩm): qc888.pdf
            self.assertEqual(len(cats[1]["items"]), 1)
            self.assertEqual(cats[1]["items"][0]["doc_label"], "QCSP-888")
            self.assertTrue(cats[1]["items"][0]["file_exists"])

            # Slot 3 (TCCĐ PLOT): text_only item without source_url
            self.assertEqual(len(cats[2]["items"]), 1)
            self.assertEqual(cats[2]["items"][0]["download_status"], "text_only")
            self.assertFalse(cats[2]["items"][0]["file_exists"])

            # Slot 6 (Tiêu chuẩn chất lượng): tccl66.xlsx
            self.assertEqual(cats[5]["items"][0]["file_ext"], ".xlsx")
            self.assertTrue(cats[5]["items"][0]["file_exists"])

            # Slot 10 (Bản vẽ linh kiện): failed download
            self.assertEqual(cats[9]["items"][0]["download_status"], "failed")
            self.assertFalse(cats[9]["items"][0]["file_exists"])

            # Slot 13 (Bản chỉ thị thay đổi CP-Line): cpchg13.pdf
            self.assertEqual(cats[12]["items"][0]["doc_label"], "CPCHG-13")
            self.assertTrue(cats[12]["items"][0]["file_exists"])

            # Attachments & cross_links present
            self.assertEqual(len(sdet["attachments"]), 6)
            self.assertIn("related_records", sdet["cross_links"])
            self.assertIn("bom_matches", sdet["cross_links"])
            self.assertEqual(len(sdet["cross_links"]["bom_matches"]), 1)
            self.assertEqual(sdet["cross_links"]["bom_matches"][0]["mtr_code"], "MTR-ALPHA")

    def test_url_folder_fallback_and_smart_cross_links(self) -> None:
        # 1. Direct URL-folder fallback helper checks (percent-encoded UTF-8 & ASCII paths)
        self.assertEqual(
            lookup_app._infer_part1_category_slot_from_url(
                "http://192.168.40.23/TLCTSX/Quy%20C%C3%A1ch%20S%E1%BA%A3n%20Ph%E1%BA%A9m/qc.pdf"
            ),
            1,
        )
        self.assertEqual(
            lookup_app._infer_part1_category_slot_from_url(
                "http://192.168.40.23/TLCTSX/CP-Line/cpl_01.xlsx"
            ),
            3,
        )
        self.assertEqual(
            lookup_app._infer_part1_category_slot_from_url(
                "http://192.168.40.23/TLCTSX/Ti%C3%AAu%20chu%E1%BA%A9n%20ch%E1%BA%A5t%20l%C6%B0%E1%BB%A3ng/tccl.pdf"
            ),
            5,
        )
        self.assertEqual(
            lookup_app._infer_part1_category_slot_from_url(
                "http://192.168.40.23/TLCTSX/Dong%20Goi%20Pallet/plt.pdf"
            ),
            10,
        )
        self.assertEqual(
            lookup_app._infer_part1_category_slot_from_url(
                "http://192.168.40.23/TLCTSX/B%E1%BA%A3n%20ch%E1%BB%89%20th%E1%BB%8B%20thay%20%C4%91%E1%BB%95i%20CP-Line/chg.pdf"
            ),
            12,
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Record with empty category="" and an orphan attachment relying on URL-folder fallback
            p1_exporter.upsert_records(
                root,
                [
                    {
                        "record_uid": "p1_75186d_1",
                        "item_code": "75186D-1",
                        "manage_no": "RTR-75186",
                        "doc_no": "B234-75186D",
                        "title": "75186D-1 - DC-75 - NIDEC",
                        "department": "Line Đúc 75",
                        "status": "Có",
                        "extra": {
                            "product_type": "DC-75",
                            "categories": [
                                {
                                    "category": "",
                                    "items": [
                                        {
                                            "doc_label": "QC-75",
                                            "title": "qc_75.pdf",
                                            "source_url": "http://192.168.40.23/TLCTSX/Quy%20C%C3%A1ch%20S%E1%BA%A3n%20Ph%E1%BA%A9m/qc_75.pdf",
                                            "original_filename": "qc_75.pdf",
                                        }
                                    ],
                                }
                            ],
                        },
                        "attachments": [
                            {
                                "original_filename": "qc_75.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/Quy%20C%C3%A1ch%20S%E1%BA%A3n%20Ph%E1%BA%A9m/qc_75.pdf",
                                "content_bytes": b"%PDF-1.4 QC75",
                            },
                            {
                                "original_filename": "tccl_75.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/Ti%C3%AAu%20chu%E1%BA%A9n%20ch%E1%BA%A5t%20l%C6%B0%E1%BB%A3ng/tccl_75.pdf",
                                "content_bytes": b"%PDF-1.4 TCCL75",
                            },
                        ],
                    },
                    {
                        "record_uid": "p1_75186d_2",
                        "item_code": "75186D-2",
                        "doc_no": "B234-75186D-2",
                        "title": "75186D-2 - Variant",
                        "department": "Line Đúc 75",
                        "status": "Có",
                    },
                ],
                subsystem_code="part1_bo234",
            )
            p1_exporter.upsert_records(
                root,
                [
                    {
                        "record_uid": "p2_75186d_cp",
                        "item_code": "CP-75186D-01",
                        "doc_no": "CP-75186D-01",
                        "title": "Chỉ thị CP-Line cho dòng 75186D",
                        "department": "KT",
                        "status": "Hiệu lực",
                    }
                ],
                subsystem_code="part2_cpline",
            )
            p1_exporter.upsert_records(
                root,
                [
                    {
                        "record_uid": "p3_jfaaa_a",
                        "item_code": "10-JFAAA-A",
                        "doc_no": "10-JFAAA-A",
                        "title": "Bản vẽ linh kiện 10-JFAAA-A",
                        "department": "Thiết kế",
                        "status": "Đang hiệu lực",
                        "attachments": [
                            {
                                "original_filename": "10-JFAAA-A.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/BanVe/10-JFAAA-A.pdf",
                                "content_bytes": b"%PDF-1.4 JFAAA",
                            }
                        ],
                    }
                ],
                subsystem_code="part3_banve",
            )
            p1_exporter.upsert_bom_items(
                root,
                [
                    {
                        "model": "MOD-75",
                        "mtr_code": "75186D-1",
                        "part_no": "10-JFAAA-A11",
                        "mtr_desc": "Motor 75186D",
                        "comp_code": "10-JFAAA-A11",
                        "comp_name": "Chổi than JFAAA",
                        "customer_code": "C75",
                        "customer_name": "NIDEC",
                        "pm_level": "1",
                    }
                ],
            )
            p1_exporter.upsert_equipment_items(
                root,
                [
                    {
                        "equip_id": "EQ-75",
                        "process_code": "DC-75",
                        "process_name": "Công đoạn DC-75",
                        "device_name": "Máy ép 75",
                        "device_code": "DEV-75",
                        "quantity": "1",
                    }
                ],
            )

            reader = lookup_app.OfflineCatalogReader(root)

            # Verify URL-folder fallback placed qc_75.pdf in slot 2 (index 1) and tccl_75.pdf in slot 6 (index 5)
            sdet = reader.get_part1_structured_detail("p1_75186d_1")
            assert sdet is not None
            cats = sdet["categories_14"]
            self.assertEqual(len(cats[0]["items"]), 0)
            self.assertEqual([it["title"] for it in cats[1]["items"]], ["qc_75.pdf"])
            self.assertEqual([it["title"] for it in cats[5]["items"]], ["tccl_75.pdf"])

            # Verify bidirectional smart links: 10-JFAAA-A11 <-> 10-JFAAA-A + BOM motors + core code 75186D
            p3_hits = reader.find_part3_drawing_for_component("10-JFAAA-A11")
            self.assertEqual([h["record_uid"] for h in p3_hits], ["p3_jfaaa_a"])

            motor_hits = reader.find_bom_motors_for_component("10-JFAAA-A")
            self.assertEqual([h["record_uid"] for h in motor_hits], ["p1_75186d_1"])

            smart_p1 = reader.get_smart_links_for_record("p1_75186d_1")
            all_uids = {lk["target_record_uid"]: lk["match_reason"] for lk in smart_p1["all_links"]}
            self.assertIn("p3_jfaaa_a", all_uids)
            self.assertIn("p1_75186d_2", all_uids)
            self.assertIn("p2_75186d_cp", all_uids)
            self.assertTrue(any("75186D" in reason for reason in all_uids.values()))
            self.assertEqual(len(smart_p1["groups"]["bom"]), 1)
            self.assertEqual(smart_p1["groups"]["bom"][0]["part3_record_uid"], "p3_jfaaa_a")
            self.assertEqual(len(smart_p1["groups"]["equipment"]), 1)

            smart_p3 = reader.get_smart_links_for_record("p3_jfaaa_a")
            self.assertIn("p1_75186d_1", [lk["target_record_uid"] for lk in smart_p3["groups"]["part1"]])

    def test_canonical_vault_shared_files_records_stats_and_legacy_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p1_exporter.upsert_records(
                root,
                [
                    {
                        "record_uid": "p1_s1",
                        "item_code": "MTR-SH-01",
                        "doc_no": "DOC-SH-01",
                        "title": "Motor Shared 01",
                        "department": "Line 1",
                        "status": "Có",
                        "extra": {
                            "categories": [
                                {
                                    "category": "2. Quy cách sản phẩm",
                                    "items": [
                                        {
                                            "doc_label": "QC-SH",
                                            "title": "shared_spec.pdf",
                                            "source_url": "http://192.168.40.23/TLCTSX/shared_spec.pdf",
                                            "original_filename": "shared_spec.pdf",
                                        }
                                    ],
                                }
                            ]
                        },
                        "attachments": [
                            {
                                "att_uid": "att_p1_s1",
                                "original_filename": "shared_spec.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/shared_spec.pdf",
                                "content_bytes": b"A" * 100,
                            }
                        ],
                    },
                    {
                        "record_uid": "p1_s2",
                        "item_code": "MTR-SH-02",
                        "doc_no": "DOC-SH-02",
                        "title": "Motor Shared 02",
                        "department": "Line 2",
                        "status": "Có",
                        "attachments": [
                            {
                                "att_uid": "att_p1_s2",
                                "original_filename": "shared_spec.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/shared_spec.pdf",
                                "content_bytes": b"A" * 100,
                            }
                        ],
                    },
                ],
                subsystem_code="part1_bo234",
            )
            p1_exporter.upsert_records(
                root,
                [
                    {
                        "record_uid": "p3_s1",
                        "item_code": "DWG-SH-03",
                        "doc_no": "DWG-SH-03",
                        "title": "Bản vẽ dùng chung",
                        "department": "TK",
                        "status": "Đang hiệu lực",
                        "attachments": [
                            {
                                "att_uid": "att_p3_s1",
                                "original_filename": "shared_spec.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/shared_spec.pdf",
                                "content_bytes": b"A" * 100,
                            }
                        ],
                    }
                ],
                subsystem_code="part3_banve",
            )

            # 1a. Migrated DB with empty canonical_files vault -> saved_bytes == 0
            legacy_reader = lookup_app.OfflineCatalogReader(root)
            migrated_empty_stats = legacy_reader.get_canonical_vault_stats()
            self.assertEqual(migrated_empty_stats["canonical_files_count"], 0)
            self.assertEqual(migrated_empty_stats["physical_vault_bytes"], 0)
            self.assertEqual(migrated_empty_stats["saved_bytes"], 0)

            # 1b. True legacy DB fallback (without canonical_files table or attachments.canonical_uid column)
            legacy_only = root / "legacy_only"
            legacy_db = common.get_catalog_db_path(legacy_only)
            legacy_db.parent.mkdir(parents=True, exist_ok=True)
            lconn = sqlite3.connect(str(legacy_db))
            try:
                with lconn:
                    lconn.executescript(
                        """
                        CREATE TABLE subsystems (id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT, folder_name TEXT, enabled INTEGER DEFAULT 1);
                        CREATE TABLE catalog_records (record_uid TEXT PRIMARY KEY, subsystem_code TEXT, item_code TEXT, manage_no TEXT, doc_no TEXT, title TEXT, spec_summary TEXT, department TEXT, status TEXT, issue_date TEXT, extra_json TEXT, search_text_folded TEXT, raw_page_relpath TEXT, updated_at TEXT);
                        CREATE TABLE attachments (att_uid TEXT PRIMARY KEY, subsystem_code TEXT, record_uid TEXT, original_filename TEXT, file_ext TEXT, local_relpath TEXT, file_size INTEGER, sha256 TEXT, source_url TEXT, download_status TEXT);
                        CREATE TABLE cross_links (link_id INTEGER PRIMARY KEY, subsystem_code TEXT, record_uid TEXT, link_type TEXT, link_key_norm TEXT, link_key_raw TEXT, target_hint TEXT);
                        INSERT INTO subsystems VALUES (1, 'part1_bo234', '1. Bộ 2.3.4 điểm', '01_Bo_2_3_4_Diem', 1);
                        INSERT INTO catalog_records (record_uid, subsystem_code, item_code, doc_no, title) VALUES ('leg_1', 'part1_bo234', 'LEG-1', 'LEG-1', 'Legacy 1');
                        INSERT INTO attachments (att_uid, subsystem_code, record_uid, original_filename, file_ext, local_relpath, file_size, sha256, source_url, download_status)
                        VALUES ('att_leg_1', 'part1_bo234', 'leg_1', 'leg.pdf', '.pdf', '01_Bo_2_3_4_Diem/files/leg.pdf', 50, 'sh1', '', 'ok');
                        """
                    )
            finally:
                lconn.close()
            true_legacy_reader = lookup_app.OfflineCatalogReader(legacy_only)
            self.assertEqual(
                true_legacy_reader.get_canonical_vault_stats(),
                {
                    "canonical_files_count": 0,
                    "attachments_ok": 0,
                    "total_logical_bytes": 0,
                    "physical_vault_bytes": 0,
                    "saved_bytes": 0,
                },
            )
            legacy_atts = true_legacy_reader.get_record_attachments("leg_1")
            self.assertEqual(len(legacy_atts), 1)
            self.assertEqual(legacy_atts[0]["canonical_uid"], "")
            self.assertEqual(legacy_atts[0]["shared_count"], 1)

            # 2. Upgrade DB with canonical_files + attachments.canonical_uid + shared_files/ vault file
            shared_rel = "shared_files/ab/ab123456_shared_spec.pdf"
            shared_abs = root / shared_rel
            shared_abs.parent.mkdir(parents=True, exist_ok=True)
            shared_abs.write_bytes(b"A" * 100)

            self.assertEqual(legacy_reader.resolve_safe_path(shared_rel), shared_abs.resolve())
            self.assertIsNone(legacy_reader.resolve_safe_path(f"../{shared_rel}"))

            db_path = common.get_catalog_db_path(root)
            conn = sqlite3.connect(str(db_path))
            try:
                with conn:
                    conn.executescript(
                        """
                        CREATE TABLE IF NOT EXISTS canonical_files (
                            canonical_uid TEXT PRIMARY KEY,
                            canonical_relpath TEXT NOT NULL,
                            sha256 TEXT,
                            size_bytes INTEGER,
                            etag TEXT,
                            last_modified TEXT,
                            primary_url TEXT,
                            mime_or_ext TEXT,
                            updated_at TEXT NOT NULL
                        );
                        """
                    )
                    att_cols = {
                        r[1] for r in conn.execute("PRAGMA table_info(attachments)").fetchall()
                    }
                    if "canonical_uid" not in att_cols:
                        conn.execute("ALTER TABLE attachments ADD COLUMN canonical_uid TEXT DEFAULT ''")
                    conn.execute(
                        "CREATE INDEX IF NOT EXISTS idx_attachments_canonical_uid ON attachments(canonical_uid)"
                    )
                    conn.execute(
                        """
                        INSERT INTO canonical_files (
                            canonical_uid, canonical_relpath, sha256, size_bytes, etag,
                            last_modified, primary_url, mime_or_ext, updated_at
                        ) VALUES (?, ?, ?, ?, '', '', '', '.pdf', '2026-12-07T00:00:00Z')
                        """,
                        ("canon_ab123", shared_rel, "sha_ab123", 100),
                    )
                    conn.execute(
                        """
                        UPDATE attachments
                        SET canonical_uid = ?, local_relpath = ?, file_size = 100, download_status = 'ok'
                        WHERE att_uid IN ('att_p1_s1', 'att_p1_s2', 'att_p3_s1')
                        """,
                        ("canon_ab123", shared_rel),
                    )
                    # Add an excluded subsystem reference that MUST NOT be counted
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO subsystems (id, code, name, folder_name, enabled)
                        VALUES (99, 'tra_cuu_bien_ban_giao_duc', 'Tra cứu biên bản giáo dục', '99_Excluded', 1)
                        """
                    )
                    conn.execute(
                        """
                        INSERT INTO catalog_records (
                            record_uid, subsystem_code, item_code, doc_no, title, updated_at
                        ) VALUES ('excl_1', 'tra_cuu_bien_ban_giao_duc', 'EX-1', 'EX-1', 'Excluded', '2026-12-07T00:00:00Z')
                        """
                    )
                    conn.execute(
                        """
                        INSERT INTO attachments (
                            att_uid, subsystem_code, record_uid, original_filename, file_ext,
                            local_relpath, file_size, sha256, source_url, download_status, canonical_uid
                        ) VALUES (
                            'att_excl_1', 'tra_cuu_bien_ban_giao_duc', 'excl_1', 'shared_spec.pdf', '.pdf',
                            ?, 100, 'sha_ab123', '', 'ok', 'canon_ab123'
                        )
                        """,
                        (shared_rel,),
                    )
            finally:
                conn.close()

            reader = lookup_app.OfflineCatalogReader(root)
            atts = reader.get_record_attachments("p1_s1")
            self.assertEqual(len(atts), 1)
            self.assertEqual(atts[0]["canonical_uid"], "canon_ab123")
            self.assertEqual(atts[0]["shared_count"], 3)
            self.assertTrue(atts[0]["file_exists"])
            self.assertEqual(Path(atts[0]["abs_path"]).resolve(), shared_abs.resolve())

            structured = reader.get_part1_structured_detail("p1_s1")
            self.assertIsNotNone(structured)
            slot2_items = structured["categories_14"][1]["items"]
            self.assertEqual(len(slot2_items), 1)
            self.assertEqual(slot2_items[0]["canonical_uid"], "canon_ab123")
            self.assertEqual(slot2_items[0]["shared_count"], 3)

            shared_info = reader.get_attachment_shared_records(att_uid="att_p1_s1")
            self.assertEqual(shared_info["canonical_relpath"], shared_rel)
            self.assertEqual(shared_info["shared_count"], 3)
            shared_uids = [r["record_uid"] for r in shared_info["records"]]
            self.assertEqual(shared_uids, ["p1_s1", "p1_s2", "p3_s1"])
            self.assertNotIn("excl_1", shared_uids)

            vstats = reader.get_canonical_vault_stats()
            self.assertEqual(vstats["canonical_files_count"], 1)
            self.assertEqual(vstats["attachments_ok"], 3)
            self.assertEqual(vstats["total_logical_bytes"], 300)
            self.assertEqual(vstats["physical_vault_bytes"], 100)
            self.assertEqual(vstats["saved_bytes"], 200)

            recon = reader.get_reconciliation_summary()
            self.assertEqual(recon["canonical_vault"], vstats)

    def test_moved_pdf_resilience_alt_dir_lifecycle_filters_and_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            alt_dir = root / "alt_pdf_backup"
            alt_dir.mkdir(parents=True, exist_ok=True)

            p1_exporter.upsert_records(
                data_dir,
                [
                    {
                        "record_uid": "p1_active_1",
                        "item_code": "MTR-MOV-01",
                        "manage_no": "RTR-MOV-01",
                        "doc_no": "DOC-MOV-01",
                        "title": "Motor Active 01",
                        "department": "Line 1",
                        "status": "Có",
                        "khsx_status": "Có",
                        "doc_status": "Đang sử dụng",
                        "is_active": 1,
                        "extra": {
                            "product_type": "DC-MOV",
                            "categories": [
                                {
                                    "category": "2. Quy cách sản phẩm",
                                    "items": [
                                        {
                                            "doc_label": "QC-MOV",
                                            "title": "moved_qc.pdf",
                                            "source_url": "http://192.168.40.23/TLCTSX/moved_qc.pdf",
                                            "original_filename": "moved_qc.pdf",
                                        },
                                        {
                                            "doc_label": "QC-KEEP",
                                            "title": "kept_qc.pdf",
                                            "source_url": "http://192.168.40.23/TLCTSX/kept_qc.pdf",
                                            "original_filename": "kept_qc.pdf",
                                        },
                                    ],
                                }
                            ],
                        },
                        "attachments": [
                            {
                                "att_uid": "att_moved_1",
                                "original_filename": "moved_qc.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/moved_qc.pdf",
                                "content_bytes": b"%PDF-1.4 MOVED_PAYLOAD",
                            },
                            {
                                "att_uid": "att_kept_1",
                                "original_filename": "kept_qc.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/kept_qc.pdf",
                                "content_bytes": b"%PDF-1.4 KEPT_PAYLOAD",
                            },
                        ],
                    },
                    {
                        "record_uid": "p1_inactive_2",
                        "item_code": "MTR-MOV-02",
                        "doc_no": "DOC-MOV-02",
                        "title": "Motor Inactive 02",
                        "department": "Line 2",
                        "status": "Không",
                        "khsx_status": "Không",
                        "doc_status": "Không còn sử dụng",
                        "is_active": 0,
                    },
                ],
                subsystem_code="part1_bo234",
            )
            p1_exporter.upsert_records(
                data_dir,
                [
                    {
                        "record_uid": "p3_cancelled_1",
                        "item_code": "10-MOV-A",
                        "doc_no": "10-MOV-A",
                        "title": "Bản vẽ đã hủy",
                        "department": "TK",
                        "status": "Đã hủy",
                        "doc_status": "Đã hủy",
                        "is_active": 0,
                        "extra": {"product_type": "DC-MOV"},
                    }
                ],
                subsystem_code="part3_banve",
            )
            p1_exporter.upsert_bom_items(
                data_dir,
                [{"model": "MOD-MOV", "mtr_code": "MTR-MOV-01", "comp_code": "10-MOV-A11", "comp_name": "Stator"}],
                subsystem_code="part1_bo234",
            )
            p1_exporter.upsert_equipment_items(
                data_dir,
                [{"process_code": "DC-MOV", "process_name": "Lắp ráp", "device_name": "Máy MOV", "device_code": "EQ-M"}],
                subsystem_code="part1_bo234",
            )

            # Deduplicate into shared_files/ canonical vault, then move the first PDF out into alt_dir/
            p1_exporter.migrate_to_canonical_vault(data_dir)
            reader = lookup_app.OfflineCatalogReader(data_dir)
            atts_before = {a["att_uid"]: a for a in reader.get_record_attachments("p1_active_1")}
            moved_rel = atts_before["att_moved_1"]["local_relpath"]
            moved_cuid = atts_before["att_moved_1"]["canonical_uid"]
            self.assertTrue(moved_rel.startswith("shared_files/"))
            self.assertTrue(bool(moved_cuid))
            kept_rel = atts_before["att_kept_1"]["local_relpath"]
            moved_abs_orig = Path(atts_before["att_moved_1"]["abs_path"])
            self.assertTrue(moved_abs_orig.is_file())
            alt_target = alt_dir / "moved_qc.pdf"
            alt_target.write_bytes(moved_abs_orig.read_bytes())
            moved_abs_orig.unlink()

            # 1. Without alt_files_dir: metadata, BOM, smart_links all succeed intact, ever_downloaded=True, file_exists=False
            atts_after = {a["att_uid"]: a for a in reader.get_record_attachments("p1_active_1")}
            self.assertTrue(atts_after["att_moved_1"]["ever_downloaded"])
            self.assertFalse(atts_after["att_moved_1"]["file_exists"])
            self.assertTrue(atts_after["att_kept_1"]["ever_downloaded"])
            self.assertTrue(atts_after["att_kept_1"]["file_exists"])

            struct = reader.get_part1_structured_detail("p1_active_1")
            self.assertIsNotNone(struct)
            slot2 = {it["title"]: it for it in struct["categories_14"][1]["items"]}
            self.assertTrue(slot2["moved_qc.pdf"]["ever_downloaded"])
            self.assertFalse(slot2["moved_qc.pdf"]["file_exists"])
            self.assertTrue(slot2["kept_qc.pdf"]["file_exists"])
            self.assertEqual(len(struct["cross_links"]["bom_matches"]), 1)
            self.assertEqual(len(struct["cross_links"]["equipment_matches"]), 1)
            self.assertTrue(len(struct["smart_links"]["all_links"]) >= 1)

            # 2. Ledger reports on_disk_now=False for moved PDF and True for kept PDF
            ledger = reader.get_downloaded_files_ledger()
            by_rel = {r["relative_path"]: r for r in ledger}
            self.assertFalse(by_rel[moved_rel]["on_disk_now"])
            self.assertTrue(by_rel[kept_rel]["on_disk_now"])
            self.assertEqual(by_rel[moved_rel]["canonical_uid"], moved_cuid)

            # 3. alt_files_dir safely resolves moved PDF without allowing traversal
            reader.set_alt_files_dir(alt_dir)
            resolved_alt = reader.resolve_safe_path(moved_rel)
            self.assertEqual(resolved_alt, alt_target.resolve())
            self.assertIsNone(reader.resolve_safe_path("../alt_pdf_backup/moved_qc.pdf"))
            atts_alt = {a["att_uid"]: a for a in reader.get_record_attachments("p1_active_1")}
            self.assertTrue(atts_alt["att_moved_1"]["file_exists"])
            self.assertEqual(Path(atts_alt["att_moved_1"]["abs_path"]).resolve(), alt_target.resolve())

            # 4. Lifecycle & KHSX filters
            active_rows = reader.search_records(subsystem_code="part1_bo234", usage_status="Đang sử dụng")
            self.assertEqual([r["record_uid"] for r in active_rows], ["p1_active_1"])
            inactive_rows = reader.search_records(subsystem_code="part1_bo234", usage_status="Không còn sử dụng")
            self.assertEqual([r["record_uid"] for r in inactive_rows], ["p1_inactive_2"])
            khsx_yes = reader.search_records(subsystem_code="part1_bo234", khsx_status="Có")
            self.assertEqual([r["record_uid"] for r in khsx_yes], ["p1_active_1"])
            khsx_no = reader.search_records(subsystem_code="part1_bo234", khsx_status="Không")
            self.assertEqual([r["record_uid"] for r in khsx_no], ["p1_inactive_2"])
            cancelled_all = reader.search_records(subsystem_code="ALL", usage_status="Đã hủy")
            self.assertEqual([r["record_uid"] for r in cancelled_all], ["p3_cancelled_1"])

            # 5. build_update_crawler_args selective / new_only / force_all modes
            args_new = lookup_app.build_update_crawler_args(
                incremental=True, storage_dir=data_dir, target_scope="part1", update_file_mode="new_only"
            )
            self.assertIn("--update-file-mode", args_new)
            self.assertIn("new_only", args_new)
            self.assertNotIn("--force-redownload-all", args_new)

            uid_json = root / "uids.json"
            args_sel = lookup_app.build_update_crawler_args(
                incremental=True,
                storage_dir=data_dir,
                target_scope="all",
                update_file_mode="selective",
                redownload_uids_file=uid_json,
            )
            self.assertIn("--update-file-mode", args_sel)
            self.assertIn("selective", args_sel)
            self.assertIn("--redownload-uids-file", args_sel)
            self.assertIn(str(uid_json), args_sel)
            self.assertNotIn("--force-redownload-all", args_sel)

            args_force = lookup_app.build_update_crawler_args(
                incremental=False, storage_dir=data_dir, target_scope="part1", update_file_mode="force_all"
            )
            self.assertIn("--update-file-mode", args_force)
            self.assertIn("force_all", args_force)
            self.assertIn("--force-redownload-all", args_force)


class TestOfflineLookupAppWidgets(unittest.TestCase):
    def test_sidebar_embedded_bom_equip_14_listboxes_and_incremental_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "temp_config.json"
            common.save_config(
                common.AppConfig(storage_dir=str(root / "data"), read_dir=str(root / "data")),
                cfg_path,
            )

            try:
                app = lookup_app.OfflineLookupApp(config_path=cfg_path)
            except tk.TclError as exc:
                self.skipTest(f"Tk display unavailable in this environment: {exc}")
                return

            try:
                app.after(150, app.quit)
                app.mainloop()
                app.update_idletasks()

                # 1. Sidebar has all 10 subsystems + ALL + RECON, and excludes 'Tra cứu biên bản giáo dục'
                expected_nav_keys = [f"{s.code}" for s in common.list_subsystems(include_disabled=True)] + [
                    "ALL",
                    "RECON",
                ]
                self.assertEqual(list(app._nav_buttons.keys()), expected_nav_keys)
                self.assertEqual(len(app._nav_buttons), 12)
                for btn in app._nav_buttons.values():
                    self.assertFalse(common.is_excluded_subsystem(btn.cget("text")))

                # 2. Inside 01. Bộ 2.3.4 điểm, segmented switcher embeds BOM & Equipment
                seg_values = list(app._p1_subview_labels.keys())
                self.assertEqual(len(seg_values), 3)
                self.assertTrue(any("BOM" in lbl for lbl in seg_values))
                self.assertTrue(any("thiết bị" in lbl.lower() for lbl in seg_values))

                # Switch cleanly between main -> bom -> equip -> main
                app._on_p1_subview_switched(seg_values[1])
                self.assertEqual(app._p1_subview_mode, "bom")
                app._on_p1_subview_switched(seg_values[2])
                self.assertEqual(app._p1_subview_mode, "equip")
                app._on_p1_subview_switched(seg_values[0])
                self.assertEqual(app._p1_subview_mode, "main")

                # 3. Exactly 14 tk.Listbox widgets in Part 1 3-column grid
                self.assertEqual(len(app._cat_listboxes), 14)
                for lb in app._cat_listboxes:
                    self.assertIsInstance(lb, tk.Listbox)

                # 4. Incremental update checkbox defaults to True
                self.assertTrue(app.incremental_var.get())
            finally:
                app._on_close()

    def test_layout_geometry_collapse_empty_paned_ratio_and_history_navigation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            cfg_path = root / "temp_ui_geom_config.json"
            common.save_config(
                common.AppConfig(storage_dir=str(data_dir), read_dir=str(data_dir)),
                cfg_path,
            )

            p1_exporter.upsert_records(
                data_dir,
                [
                    {
                        "record_uid": "ui_p1_01",
                        "item_code": "MTR-UI-01",
                        "manage_no": "RTR-UI-01",
                        "doc_no": "STD-UI-01",
                        "title": "MTR-UI-01 - DC - NIDEC",
                        "department": "Line 1",
                        "status": "Có",
                        "extra": {
                            "product_type": "DC-UI",
                            "categories": [
                                {
                                    "category": "1. Lai lịch",
                                    "items": [
                                        {
                                            "doc_label": "LL-UI-1",
                                            "title": "ll_ui_1.pdf",
                                            "source_url": "http://192.168.40.23/TLCTSX/ll_ui_1.pdf",
                                            "original_filename": "ll_ui_1.pdf",
                                        },
                                        {
                                            "doc_label": "LL-UI-2",
                                            "title": "ll_ui_2.pdf",
                                            "source_url": "http://192.168.40.23/TLCTSX/ll_ui_2.pdf",
                                            "original_filename": "ll_ui_2.pdf",
                                        },
                                    ],
                                },
                                {
                                    "category": "2. Quy cách sản phẩm",
                                    "items": [
                                        {
                                            "doc_label": "QC-UI-1",
                                            "title": "qc_ui_1.pdf",
                                            "source_url": "http://192.168.40.23/TLCTSX/qc_ui_1.pdf",
                                            "original_filename": "qc_ui_1.pdf",
                                        }
                                    ],
                                },
                            ],
                        },
                        "attachments": [
                            {
                                "original_filename": "ll_ui_1.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/ll_ui_1.pdf",
                                "content_bytes": b"%PDF-1.4 LL1",
                            },
                            {
                                "original_filename": "ll_ui_2.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/ll_ui_2.pdf",
                                "content_bytes": b"%PDF-1.4 LL2",
                            },
                            {
                                "original_filename": "qc_ui_1.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/qc_ui_1.pdf",
                                "content_bytes": b"%PDF-1.4 QC1",
                            },
                        ],
                    }
                ],
                subsystem_code="part1_bo234",
            )
            p1_exporter.upsert_records(
                data_dir,
                [
                    {
                        "record_uid": "ui_p3_01",
                        "item_code": "COMP-UI-01",
                        "doc_no": "DWG-UI-01",
                        "title": "Bản vẽ UI 01",
                        "department": "TK",
                        "status": "Đang hiệu lực",
                    }
                ],
                subsystem_code="part3_banve",
            )

            try:
                app = lookup_app.OfflineLookupApp(config_path=cfg_path)
            except tk.TclError as exc:
                self.skipTest(f"Tk display unavailable in this environment: {exc}")
                return

            try:
                def _wait_ready(start_ts: float) -> None:
                    if (
                        (app._current_records and app._current_p1_structured is not None)
                        or (time.monotonic() - start_ts) >= 5.0
                    ):
                        app.quit()
                    else:
                        app.after(30, lambda: _wait_ready(start_ts))

                app.after(30, lambda: _wait_ready(time.monotonic()))
                app.mainloop()

                self.assertTrue(bool(app._current_records))
                self.assertIsNotNone(app._current_p1_structured)

                app._set_p1_paned_ratio(0.42)
                app.update_idletasks()
                app.update()

                # 1. TRA CỨU CHI TIẾT starts collapsed
                self.assertFalse(app._p1_adv_visible)
                self.assertFalse(bool(app.p1_adv_frame.winfo_ismapped()))

                # 2. Results ttk.Treeview has readable height (>= 120 px)
                tree_h = app.records_tree.winfo_height()
                self.assertGreaterEqual(tree_h, 120)

                # 3. Non-empty category tk.Listbox cards inside cat_canvas have readable height >= 50 px
                #    while empty (0) category cards collapse when collapse_empty_var is True
                self.assertTrue(app.collapse_empty_var.get())
                for non_empty_idx in (0, 1):
                    self.assertTrue(bool(app._cat_listbox_frames[non_empty_idx].winfo_ismapped()))
                    self.assertGreaterEqual(app._cat_listboxes[non_empty_idx].winfo_height(), 50)
                for empty_idx in (2, 3, 4, 13):
                    self.assertFalse(bool(app._cat_listbox_frames[empty_idx].winfo_ismapped()))

                # Unchecking collapse_empty_var expands empty category boxes
                app.collapse_empty_var.set(False)
                app._refresh_14_grid_layout()
                app.update_idletasks()
                app.update()
                self.assertTrue(bool(app._cat_listbox_frames[2].winfo_ismapped()))

                # 4. Layout preset ratios resize PanedWindow top vs bottom panes cleanly
                app._set_p1_paned_ratio(0.68)  # Bảng rộng
                app.update_idletasks()
                app.update()
                h_wide = app.records_tree.winfo_height()

                app._set_p1_paned_ratio(0.25)  # Phóng to Chi tiết
                app.update_idletasks()
                app.update()
                h_detail = app.records_tree.winfo_height()
                self.assertGreater(h_wide, h_detail)

                # 5. Browser-style navigation history Back / Forward
                self.assertEqual(app._active_nav_key, "part1_bo234")
                self.assertEqual(str(app.nav_back_btn.cget("state")), "disabled")
                self.assertEqual(str(app.nav_fwd_btn.cget("state")), "disabled")

                app._select_nav("part3_banve")
                app.update_idletasks()
                self.assertEqual(app._active_nav_key, "part3_banve")
                self.assertEqual(str(app.nav_back_btn.cget("state")), "normal")

                app._select_nav("RECON")
                app.update_idletasks()
                self.assertEqual(app._active_nav_key, "RECON")

                app._navigate_back()
                app.update_idletasks()
                self.assertEqual(app._active_nav_key, "part3_banve")
                self.assertEqual(str(app.nav_fwd_btn.cget("state")), "normal")

                app._navigate_back()
                app.update_idletasks()
                self.assertEqual(app._active_nav_key, "part1_bo234")
                self.assertEqual(str(app.nav_back_btn.cget("state")), "disabled")

                app._navigate_forward()
                app.update_idletasks()
                self.assertEqual(app._active_nav_key, "part3_banve")

                # Drain any background search threads spawned by navigation before closing
                app.after(150, app.quit)
                app.mainloop()
            finally:
                app._on_close()

    def test_canonical_vault_badges_dialog_jump_and_recon_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            cfg_path = root / "temp_config.json"
            common.save_config(
                common.AppConfig(storage_dir=str(data_dir), read_dir=str(data_dir)),
                cfg_path,
            )

            shared_rel = "shared_files/cd/cd999_shared_ui.pdf"
            shared_abs = data_dir / shared_rel
            shared_abs.parent.mkdir(parents=True, exist_ok=True)
            shared_abs.write_bytes(b"B" * 2048)

            p1_exporter.upsert_records(
                data_dir,
                [
                    {
                        "record_uid": "ui_canon_p1_a",
                        "item_code": "MTR-CANON-A",
                        "doc_no": "DOC-CANON-A",
                        "title": "Motor Canon A",
                        "department": "Line 1",
                        "status": "Có",
                        "extra": {
                            "categories": [
                                {
                                    "category": "2. Quy cách sản phẩm",
                                    "items": [
                                        {
                                            "doc_label": "QC-CANON",
                                            "title": "shared_ui.pdf",
                                            "source_url": "http://192.168.40.23/TLCTSX/shared_ui.pdf",
                                            "original_filename": "shared_ui.pdf",
                                        }
                                    ],
                                }
                            ]
                        },
                        "attachments": [
                            {
                                "att_uid": "att_canon_p1_a",
                                "original_filename": "shared_ui.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/shared_ui.pdf",
                                "content_bytes": b"B" * 2048,
                            }
                        ],
                    },
                    {
                        "record_uid": "ui_canon_p1_b",
                        "item_code": "MTR-CANON-B",
                        "doc_no": "DOC-CANON-B",
                        "title": "Motor Canon B",
                        "department": "Line 2",
                        "status": "Có",
                        "attachments": [
                            {
                                "att_uid": "att_canon_p1_b",
                                "original_filename": "shared_ui.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/shared_ui.pdf",
                                "content_bytes": b"B" * 2048,
                            }
                        ],
                    },
                ],
                subsystem_code="part1_bo234",
            )
            p1_exporter.upsert_records(
                data_dir,
                [
                    {
                        "record_uid": "ui_canon_p3_a",
                        "item_code": "DWG-CANON-3",
                        "doc_no": "DWG-CANON-3",
                        "title": "Bản vẽ Canon 3",
                        "department": "TK",
                        "status": "Đang hiệu lực",
                        "attachments": [
                            {
                                "att_uid": "att_canon_p3_a",
                                "original_filename": "shared_ui.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/shared_ui.pdf",
                                "content_bytes": b"B" * 2048,
                            }
                        ],
                    }
                ],
                subsystem_code="part3_banve",
            )

            db_path = common.get_catalog_db_path(data_dir)
            conn = sqlite3.connect(str(db_path))
            try:
                with conn:
                    conn.executescript(
                        """
                        CREATE TABLE IF NOT EXISTS canonical_files (
                            canonical_uid TEXT PRIMARY KEY,
                            canonical_relpath TEXT NOT NULL,
                            sha256 TEXT,
                            size_bytes INTEGER,
                            etag TEXT,
                            last_modified TEXT,
                            primary_url TEXT,
                            mime_or_ext TEXT,
                            updated_at TEXT NOT NULL
                        );
                        """
                    )
                    att_cols = {
                        r[1] for r in conn.execute("PRAGMA table_info(attachments)").fetchall()
                    }
                    if "canonical_uid" not in att_cols:
                        conn.execute("ALTER TABLE attachments ADD COLUMN canonical_uid TEXT DEFAULT ''")
                    conn.execute(
                        "CREATE INDEX IF NOT EXISTS idx_attachments_canonical_uid ON attachments(canonical_uid)"
                    )
                    conn.execute(
                        """
                        INSERT INTO canonical_files (
                            canonical_uid, canonical_relpath, sha256, size_bytes, etag,
                            last_modified, primary_url, mime_or_ext, updated_at
                        ) VALUES (?, ?, 'sha_cd999', 2048, '', '', '', '.pdf', '2026-12-07T00:00:00Z')
                        """,
                        ("canon_cd999", shared_rel),
                    )
                    conn.execute(
                        """
                        UPDATE attachments
                        SET canonical_uid = ?, local_relpath = ?, file_size = 2048, download_status = 'ok'
                        WHERE att_uid IN ('att_canon_p1_a', 'att_canon_p1_b', 'att_canon_p3_a')
                        """,
                        ("canon_cd999", shared_rel),
                    )
            finally:
                conn.close()

            try:
                app = lookup_app.OfflineLookupApp(config_path=cfg_path)
            except tk.TclError as exc:
                self.skipTest(f"Tk display unavailable in this environment: {exc}")
                return

            try:
                def _wait_ready(start_ts: float) -> None:
                    if (
                        (app._current_records and app._current_p1_structured is not None)
                        or (time.monotonic() - start_ts) >= 5.0
                    ):
                        app.quit()
                    else:
                        app.after(30, lambda: _wait_ready(start_ts))

                app.after(30, lambda: _wait_ready(time.monotonic()))
                app.mainloop()

                self.assertTrue(bool(app._current_records))
                app.records_tree.selection_set("ui_canon_p1_a")
                app._load_record_context("ui_canon_p1_a")
                app.update_idletasks()

                # 1. Verify [Dùng chung: 3 mã] badge in Part 1 Listbox & Attachments Treeview
                slot2_lines = list(app._cat_listboxes[1].get(0, "end"))
                self.assertTrue(any("[Dùng chung: 3 mã]" in ln for ln in slot2_lines))
                att_vals = app.attachments_tree.item("att_canon_p1_a", "values")
                self.assertIn("[Dùng chung: 3 mã]", str(att_vals[0]))
                self.assertIn("dùng chung", app.grid_shared_btn.cget("text").lower())
                self.assertIn("dùng chung", app.att_shared_btn.cget("text").lower())
                self.assertIn("dùng chung", app.all_att_shared_btn.cget("text").lower())

                # 2. Verify RECON summary displays Canonical Vault stats
                app._select_nav("RECON")
                app.update_idletasks()
                recon_txt = str(app.recon_summary_label.cget("text"))
                self.assertIn("shared_files/", recon_txt)
                self.assertIn("1 tệp vật lý", recon_txt)
                self.assertIn("Tiết kiệm:", recon_txt)

                # 3. Verify jump to shared record updates subsystem + history
                app._select_nav("part1_bo234", target_record_uid="ui_canon_p1_a")
                app.after(120, app.quit)
                app.mainloop()
                app._jump_to_shared_record("part3_banve", "ui_canon_p3_a")
                app.after(120, app.quit)
                app.mainloop()
                self.assertEqual(app._active_nav_key, "part3_banve")
                app._navigate_back()
                app.after(120, app.quit)
                app.mainloop()
                self.assertEqual(app._active_nav_key, "part1_bo234")
            finally:
                app._on_close()

    def test_moved_pdf_badges_lifecycle_ui_ledger_dialog_and_selective_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            alt_dir = root / "alt_backup"
            alt_dir.mkdir(parents=True, exist_ok=True)
            cfg_path = root / "temp_config.json"
            common.save_config(
                common.AppConfig(storage_dir=str(data_dir), read_dir=str(data_dir)),
                cfg_path,
            )

            p1_exporter.upsert_records(
                data_dir,
                [
                    {
                        "record_uid": "ui_mov_p1_act",
                        "item_code": "MTR-UIMOV-1",
                        "doc_no": "DOC-UIMOV-1",
                        "title": "Active Moved Motor",
                        "department": "Line 1",
                        "status": "Có",
                        "khsx_status": "Có",
                        "doc_status": "Đang sử dụng",
                        "is_active": 1,
                        "extra": {
                            "categories": [
                                {
                                    "category": "2. Quy cách sản phẩm",
                                    "items": [
                                        {
                                            "doc_label": "QC-M",
                                            "title": "ui_moved.pdf",
                                            "source_url": "http://192.168.40.23/TLCTSX/ui_moved.pdf",
                                            "original_filename": "ui_moved.pdf",
                                        },
                                        {
                                            "doc_label": "QC-K",
                                            "title": "ui_kept.pdf",
                                            "source_url": "http://192.168.40.23/TLCTSX/ui_kept.pdf",
                                            "original_filename": "ui_kept.pdf",
                                        },
                                    ],
                                }
                            ]
                        },
                        "attachments": [
                            {
                                "att_uid": "att_ui_mov",
                                "original_filename": "ui_moved.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/ui_moved.pdf",
                                "content_bytes": b"%PDF-1.4 UI_MOVED",
                            },
                            {
                                "att_uid": "att_ui_kept",
                                "original_filename": "ui_kept.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/ui_kept.pdf",
                                "content_bytes": b"%PDF-1.4 UI_KEPT",
                            },
                        ],
                    },
                    {
                        "record_uid": "ui_mov_p1_inact",
                        "item_code": "MTR-UIMOV-2",
                        "doc_no": "DOC-UIMOV-2",
                        "title": "Inactive Motor",
                        "department": "Line 2",
                        "status": "Không",
                        "khsx_status": "Không",
                        "doc_status": "Không còn sử dụng",
                        "is_active": 0,
                    },
                ],
                subsystem_code="part1_bo234",
            )

            # Deduplicate into shared_files/ canonical vault, then move ui_moved.pdf out into alt_dir
            p1_exporter.migrate_to_canonical_vault(data_dir)
            pre_reader = lookup_app.OfflineCatalogReader(data_dir)
            pre_atts = {a["att_uid"]: a for a in pre_reader.get_record_attachments("ui_mov_p1_act")}
            moved_cuid = pre_atts["att_ui_mov"]["canonical_uid"]
            self.assertTrue(bool(moved_cuid))
            orig_moved_path = Path(pre_atts["att_ui_mov"]["abs_path"])
            (alt_dir / "ui_moved.pdf").write_bytes(orig_moved_path.read_bytes())
            orig_moved_path.unlink()

            try:
                app = lookup_app.OfflineLookupApp(config_path=cfg_path)
            except tk.TclError as exc:
                self.skipTest(f"Tk display unavailable in this environment: {exc}")
                return

            try:
                def _wait_ready(start_ts: float) -> None:
                    if (
                        (app._current_records and app._current_p1_structured is not None)
                        or (time.monotonic() - start_ts) >= 5.0
                    ):
                        app.quit()
                    else:
                        app.after(30, lambda: _wait_ready(start_ts))

                app.after(30, lambda: _wait_ready(time.monotonic()))
                app.mainloop()

                self.assertEqual(app._selected_update_file_mode(), "new_only")
                self.assertTrue(app.incremental_var.get())

                app.records_tree.selection_set("ui_mov_p1_act")
                app._load_record_context("ui_mov_p1_act")
                app.update_idletasks()

                # 1. Moved PDF vs On-disk PDF badges + lifecycle badge
                slot2_lines = list(app._cat_listboxes[1].get(0, "end"))
                self.assertTrue(any("[📦 Đã tải (đã di chuyển tệp)]" in ln and "ui_moved.pdf" in ln for ln in slot2_lines))
                self.assertTrue(any("[✔ Sẵn sàng mở]" in ln and "ui_kept.pdf" in ln for ln in slot2_lines))
                mov_vals = app.attachments_tree.item("att_ui_mov", "values")
                self.assertIn("[📦 Đã tải (đã di chuyển tệp)]", str(mov_vals[0]))
                self.assertIn("di chuyển", str(mov_vals[4]))
                self.assertEqual(app.p1_doc_status_badge.cget("text"), "Đang sử dụng")

                # 2. Lifecycle filter in UI
                app.p1_usage_status_var.set("Không còn sử dụng")
                app._run_search_now()
                app.after(150, app.quit)
                app.mainloop()
                self.assertEqual(list(app.records_tree.get_children()), ["ui_mov_p1_inact"])

                app.p1_usage_status_var.set("Tình trạng: Tất cả")
                app._run_search_now()
                app.after(150, app.quit)
                app.mainloop()
                self.assertEqual(len(app.records_tree.get_children()), 2)

                # 3. Interactive Downloaded-Files Ledger dialog + Select all moved -> Selective mode
                app._open_downloaded_files_ledger_dialog()
                dlg = app._active_ledger_dlg
                self.assertIsNotNone(dlg)
                dlg.ledger_disk_var.set("Đã di chuyển (thiếu trên đĩa)")
                dlg.refresh_view()
                self.assertEqual(list(dlg.ledger_tree.get_children()), [moved_cuid])
                dlg.select_all_moved()
                dlg.apply_and_close()
                self.assertEqual(app._selected_redownload_uids, {moved_cuid})
                self.assertEqual(app._selected_update_file_mode(), "selective")

                # 4. Setting alt_files_dir resolves moved PDF immediately on reload
                app._set_alt_files_dir(alt_dir)
                app.reload_catalog_async()
                app.after(200, app.quit)
                app.mainloop()
                app.records_tree.selection_set("ui_mov_p1_act")
                app._load_record_context("ui_mov_p1_act")
                app.update_idletasks()
                slot2_alt = list(app._cat_listboxes[1].get(0, "end"))
                self.assertTrue(any("[✔ Sẵn sàng mở]" in ln and "ui_moved.pdf" in ln for ln in slot2_alt))
            finally:
                app._on_close()

    def test_part3_active_ok_priority_hyphenless_bom_appearance_fallback_and_equip_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1. Seed Part 3 with cancelled `null` revision uploaded AFTER active `ok` revision + `REV .pdf` 404
            p1_exporter.upsert_records(
                root,
                [
                    {
                        "record_uid": "p3_98bzu_active",
                        "doc_no": "98-BZU",
                        "item_code": "98-BZU",
                        "title": "Washer Active",
                        "status": "Đang hiệu lực",
                        "updated_at": "2026-12-07T06:26:58Z",
                        "attachments": [
                            {
                                "original_filename": "98-BZU REV .pdf",
                                "source_url": "https://192.168.40.23/TLCTSX/CHO%20CONG%20NHAN/98-BZU%20REV%20.pdf",
                                "download_status": "failed",
                                "http_status": 404,
                            },
                            {
                                "original_filename": "98-BZU.pdf",
                                "source_url": "https://192.168.40.23/TLCTSX/BanVeLinhKien/98-BZU.pdf",
                                "content_bytes": b"%PDF-1.4 ACTIVE_98BZU",
                            },
                        ],
                    },
                    {
                        "record_uid": "p3_98bzu_cancelled",
                        "doc_no": "98-BZU",
                        "item_code": "98-BZU",
                        "title": "Washer Cancelled",
                        "status": "Đã hủy",
                        "updated_at": "2026-12-07T06:27:19Z",
                        "attachments": [
                            {
                                "original_filename": "null98-BZU REV .pdf",
                                "source_url": "http://vdm-intramart/imart/null98-BZU%20REV%20.pdf",
                                "download_status": "failed",
                                "http_status": 404,
                            }
                        ],
                    },
                ],
                subsystem_code="part3_banve",
            )

            # 2. Seed Part 1 motors: one `Có KHSX` motor owning `K-025267.pdf` in BanVeNgoaiQuan,
            #    one `4 điểm` `Không KHSX` motor whose `K-025267` link returned 404, and one `2 điểm` sub-assembly
            p1_exporter.upsert_records(
                root,
                [
                    {
                        "record_uid": "p1_mtr_owner",
                        "item_code": "FC140RE70782N",
                        "doc_no": "FC140RE-70782N",
                        "title": "FC140RE70782N",
                        "status": "Có",
                        "extra": {
                            "product_type": "FC140RE",
                            "set_type": "4 điểm",
                            "khsx": "Có",
                            "columns": {"Ghi chú khách hàng": "Note mentioning Line 99"},
                            "categories": [
                                {
                                    "category": "8. Bản vẽ ngoại quan",
                                    "items": [
                                        {
                                            "doc_label": "70782N K-025267",
                                            "title": "70782N K-025267.pdf",
                                            "source_url": "http://192.168.40.23/TLCTSX/Ngoai%20Quan/70782N%20K-025267.pdf",
                                            "original_filename": "70782N K-025267.pdf",
                                        }
                                    ],
                                }
                            ],
                        },
                        "attachments": [
                            {
                                "original_filename": "70782N K-025267.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/Ngoai%20Quan/70782N%20K-025267.pdf",
                                "content_bytes": b"%PDF-1.4 K025267_REAL",
                            }
                        ],
                    },
                    {
                        "record_uid": "p1_mtr_404_nq",
                        "item_code": "FC140RE70767K",
                        "doc_no": "FC140RE-70767K",
                        "title": "FC140RE70767K",
                        "department": "L31",
                        "status": "Không",
                        "extra": {
                            "product_type": "FC140RE",
                            "set_type": "4 điểm",
                            "khsx": "Không",
                            "categories": [
                                {
                                    "category": "8. Bản vẽ ngoại quan",
                                    "items": [
                                        {
                                            "doc_label": "70767K K-025267",
                                            "title": "70767K K-025267.pdf",
                                            "source_url": "http://192.168.40.23/TLCTSX/Ngoai%20Quan/70767K%20K-025267.pdf",
                                            "original_filename": "70767K K-025267.pdf",
                                        }
                                    ],
                                }
                            ],
                        },
                        "attachments": [
                            {
                                "original_filename": "70767K K-025267.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/Ngoai%20Quan/70767K%20K-025267.pdf",
                                "download_status": "failed",
                                "http_status": 404,
                            }
                        ],
                    },
                    {
                        "record_uid": "p1_2diem_sub",
                        "item_code": "10JFAAAA11",
                        "title": "Rotor 2 điểm",
                        "status": "Có",
                        "extra": {"set_type": "2 điểm"},
                    },
                ],
                subsystem_code="part1_bo234",
            )
            p1_exporter.upsert_bom_items(
                root,
                [
                    {
                        "model": "FC140RE",
                        "mtr_code": "FC140RE70767K",
                        "part_no": "98BZU",
                        "comp_code": "98BZU",
                        "comp_name": "Washer",
                        "customer_code": "C1",
                        "customer_name": "MAGNA",
                        "pm_level": "1",
                    }
                ],
            )
            p1_exporter.upsert_equipment_items(
                root,
                [
                    {
                        "equip_id": "1",
                        "process_code": "FC140",
                        "process_name": "Lắp ráp họ FC140",
                        "device_name": "Máy cân bằng",
                        "device_code": "EQ-FC140-01",
                        "quantity": "2",
                    }
                ],
            )
            p1_exporter.migrate_to_canonical_vault(root)

            reader = lookup_app.OfflineCatalogReader(root)

            # A. Active Part 3 row ranks above Cancelled row despite older `updated_at`
            p3_list = reader.search_records(subsystem_code="part3_banve")
            self.assertEqual([r["record_uid"] for r in p3_list], ["p3_98bzu_active", "p3_98bzu_cancelled"])

            # B. Pagination (`limit=1, offset=0` -> `last_search_has_more=True`; `offset=1` -> second row)
            page1 = reader.search_records(subsystem_code="part3_banve", limit=1, offset=0)
            self.assertEqual([r["record_uid"] for r in page1], ["p3_98bzu_active"])
            self.assertTrue(reader.last_search_has_more)
            page2 = reader.search_records(subsystem_code="part3_banve", limit=1, offset=1)
            self.assertEqual([r["record_uid"] for r in page2], ["p3_98bzu_cancelled"])

            # C. `get_record_attachments` sorts `98-BZU.pdf` (`ok`) BEFORE `98-BZU REV .pdf` (`404`) (RC-1D)
            atts = reader.get_record_attachments("p3_98bzu_active")
            self.assertEqual(atts[0]["original_filename"], "98-BZU.pdf")
            self.assertTrue(atts[0]["file_exists"])

            # D. Hyphenless BOM `98BZU` resolves to `p3_98bzu_active` (`file_exists=True`) instead of cancelled `null` (RC-1C)
            hits_98 = reader.find_part3_drawing_for_component("98BZU")
            self.assertGreaterEqual(len(hits_98), 1)
            self.assertEqual(hits_98[0]["record_uid"], "p3_98bzu_active")
            self.assertTrue(hits_98[0]["file_exists"])

            # E. Motor `FC140RE70767K` gets sibling `K-025267` appearance drawing fallback + `FC140` family equipment + BOM Part 3 OK
            sdet = reader.get_part1_structured_detail("p1_mtr_404_nq")
            assert sdet is not None
            slot8_items = sdet["categories_14"][7]["items"]
            fb_items = [it for it in slot8_items if it.get("is_fallback_hint")]
            self.assertEqual(len(fb_items), 1)
            self.assertTrue(fb_items[0]["file_exists"])
            self.assertIn("K-025267", fb_items[0]["fallback_badge"])
            self.assertEqual(len(sdet["cross_links"]["equipment_matches"]), 1)
            self.assertEqual(sdet["cross_links"]["equipment_matches"][0]["process_code"], "FC140")
            self.assertTrue(sdet["cross_links"]["bom_matches"][0]["part3_file_exists"])

            # F. `2 điểm` record carries card note explaining why appearance drawing is N/A
            sdet_2d = reader.get_part1_structured_detail("p1_2diem_sub")
            assert sdet_2d is not None
            self.assertIn("2/3 điểm", sdet_2d["categories_14"][7]["note"])

            # G. `department` filter does NOT bleed into non-department customer note columns
            dept_bleed = reader.search_records(
                subsystem_code="part1_bo234", filters={"department": "Line 99"}
            )
            self.assertEqual(dept_bleed, [])


if __name__ == "__main__":
    unittest.main()
