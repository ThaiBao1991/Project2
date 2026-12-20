"""Offline black-box acceptance & regression tests for Intramart Part 1 (M1..M4).

100% offline unittest.TestCase suite using tempfile.TemporaryDirectory().
Never touches D:\\Intramart_TaiLieuChiThiSX, repo-root config_local.json,
127.0.0.1:9222, or live http://vdm-intramart / http://192.168.40.23 endpoints.
"""

from __future__ import annotations

import contextlib
import csv
import hashlib
import http.client
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import patch

import openpyxl

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import intramart_common as common
import offline_lookup_app as lookup_app
import part1_bo234_crawler as crawler_mod
import part1_bo234_exporter as exporter


# ---------------------------------------------------------------------------
# Offline Test Fixtures & Fake HTTP Transport
# ---------------------------------------------------------------------------


class _FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        content: bytes = b"",
        text: Optional[str] = None,
        headers: Optional[Dict[str, str]] = None,
        history: Optional[List[Any]] = None,
    ) -> None:
        self.status_code = status_code
        self.content = content
        self._text = text
        self.headers = headers or {}
        self.history = history or []
        self.closed = False

    @property
    def text(self) -> str:
        if self._text is not None:
            return self._text
        return self.content.decode("utf-8", errors="replace")

    def iter_content(self, chunk_size: int = 65536):
        if not self.content:
            return
        for idx in range(0, len(self.content), chunk_size):
            yield self.content[idx : idx + chunk_size]

    def close(self) -> None:
        self.closed = True


class _FakeSession:
    """Strictly offline HTTP session stub recording every request without network I/O."""

    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.calls: List[Tuple[str, str, Dict[str, Any]]] = []
        self.headers: Dict[str, str] = {}

    def post(self, url: str, **kwargs: Any) -> _FakeResponse:
        self.calls.append(("POST", url, kwargs))
        return self._handler("POST", url, kwargs)

    def get(self, url: str, **kwargs: Any) -> _FakeResponse:
        self.calls.append(("GET", url, kwargs))
        return self._handler("GET", url, kwargs)

    def head(self, url: str, **kwargs: Any) -> _FakeResponse:
        self.calls.append(("HEAD", url, kwargs))
        return self._handler("HEAD", url, kwargs)


def _make_xlsx_bytes(rows: List[List[Any]]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def _build_realistic_search_html(
    current_page: int = 1,
    total_pages: int = 1,
    expected_count: int = 2,
    include_legacy_popup: bool = False,
) -> str:
    legacy_cell = (
        '<a href="UploadServlet?action=5041&amp;id=99">Legacy</a>'
        if include_legacy_popup
        else '<button type="button">Xem thêm</button>'
    )
    return f"""<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><title>DOCServlet</title></head>
<body>
<form name="formVM" id="formVM">
  <input type="hidden" name="edtPageNumber" id="edtPageNumber" value="{current_page}" />
  <span id="spanTotalPage">{total_pages}</span>
  <span id="spanTotalRow">{expected_count}</span>
  <div>Trang {current_page}/{total_pages} ({expected_count} dòng)</div>
  <table id="tblList">
    <tr name="list_item">
      <td>
        <table>
          <tr>
            <td>1</td>
            <td><span class="toggle-text"><font>MTR-234-Đ01</font></span></td>
            <td>Motor DC</td>
            <td>PLT-01</td>
            <td>CTN-02</td>
            <td>Bộ 2.3.4</td>
            <td>Phòng Kỹ Thuật Điện</td>
            <td>Có</td>
            <td>Khách Hàng Nhật Bản</td>
            <td>{legacy_cell}</td>
          </tr>
        </table>
      </td>
    </tr>
    <tr name="item" class="item-row">
      <td>
        <div class="info-container">
          <div class="info-item"><span>Comi:</span><span>C-12</span></div>
          <div class="info-item"><span>Dây đồng:</span><span>0.45mm</span></div>
          <div class="info-item"><span>Đường kính:</span><span>32mm</span></div>
          <div class="info-item"><span>Số vòng dây:</span><span>180</span></div>
          <div class="info-item"><span>D_V:</span><span>12V</span></div>
          <div class="info-item"><span>Sơ đồ kết dây:</span><span>WD-901</span></div>
          <div class="info-item"><span>Mã số rotor:</span><span>RTR-7788</span></div>
        </div>
        <table class="tblItem">
          <tr><th colspan="2">1. Lai lịch</th></tr>
          <tr>
            <td>Lai lịch Đ01</td>
            <td>
              <a href="http://192.168.40.23/TLCTSX/Bo234/Lịch sử tài liệu Đ01.pdf"
                 title="Lịch sử tài liệu Đ01.pdf">LL-234-001</a>
            </td>
          </tr>
        </table>
        <table class="tblItem">
          <tr><th colspan="2">10. Bản vẽ linh kiện</th></tr>
          <tr>
            <td>Bản vẽ chính</td>
            <td>
              <a href="http://192.168.40.23/TLCTSX/BanVe/部品図面 仕様書.pdf"
                 title="部品図面 仕様書.pdf">DWG-5566</a>
            </td>
          </tr>
        </table>
        <table class="tblItem">
          <tr><th colspan="2">13. Bản chỉ thị thay đổi CP-Line</th></tr>
          <tr>
            <td>Chỉ thị CP-Line</td>
            <td>
              <a href="http://192.168.40.23/TLCTSX/CPLine/CP_LINE_8899.xlsx"
                 title="CP_LINE_8899.xlsx">CP-LINE-8899</a>
            </td>
          </tr>
        </table>
      </td>
    </tr>
    <tr name="list_item">
      <td>
        <table>
          <tr>
            <td>2</td>
            <td><span class="toggle-text"><font>MTR-234-Đ02</font></span></td>
            <td>Motor AC</td>
            <td>PLT-03</td>
            <td>CTN-04</td>
            <td>Bộ 2.3.4</td>
            <td>Bộ phận Kiểm tra</td>
            <td>Không</td>
            <td>Khách Hàng VN</td>
            <td><button type="button">Xem thêm</button></td>
          </tr>
        </table>
      </td>
    </tr>
    <tr name="item" class="item-row">
      <td>
        <div class="info-container">
          <div class="info-item"><span>Mã số rotor:</span><span>RTR-7789</span></div>
        </div>
        <table class="tblItem">
          <tr><th colspan="2">4. CP Line</th></tr>
          <tr>
            <td>Bản dùng chung</td>
            <td>
              <a href="http://192.168.40.23/TLCTSX/Shared/Shared Spec File.pdf"
                 title="Shared Spec File.pdf">CPL-SHARED-01</a>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</form>
</body>
</html>"""


# ---------------------------------------------------------------------------
# Milestone M1 Tests — intramart_common.py
# ---------------------------------------------------------------------------


class TestM1Common(unittest.TestCase):
    def test_subsystems_registry_and_hard_exclusion(self) -> None:
        all_subs = common.list_subsystems(include_disabled=True)
        enabled_subs = common.list_subsystems(include_disabled=False)

        self.assertEqual(len(all_subs), 10)
        self.assertEqual([s.id for s in all_subs], list(range(1, 11)))
        self.assertEqual([s.code for s in enabled_subs], [s.code for s in all_subs])
        p2_10 = common.list_part2_to_10_subsystems()
        self.assertEqual([s.id for s in p2_10], list(range(2, 11)))
        for sub in all_subs:
            self.assertTrue(sub.enabled)
            self.assertTrue(common.get_subsystem(sub.code).enabled)
            self.assertFalse(common.is_excluded_subsystem(sub.name))
            self.assertFalse(common.is_excluded_subsystem(sub.code))

        # Hard exclusion: accented, unaccented, đ/Đ, dashed/underscored
        excluded_variants = (
            "Tra cứu biên bản giáo dục",
            "TRA CỨU BIÊN BẢN GIÁO DỤC",
            "tra cuu bien ban giao duc",
            "Biên bản giáo dục ĐẶC BIỆT",
            "tra_cuu_bien_ban_giao_duc",
            "tra-cuu-bien-ban-giao-duc",
        )
        for text in excluded_variants:
            self.assertTrue(common.is_excluded_subsystem(text), msg=text)
            with self.assertRaises(ValueError):
                common.get_subsystem(text)

        with self.assertRaises(ValueError):
            common.get_subsystem("non_existent_subsystem")

    def test_fold_vietnamese_text(self) -> None:
        self.assertEqual(
            common.fold_vietnamese_text("  ĐÂY là   Bộ 2.3.4 điểm — Đặc Biệt đĐ  "),
            "day la bo 2.3.4 diem — dac biet dd",
        )
        self.assertEqual(common.fold_vietnamese_text(""), "")

    def test_config_defaults_roundtrip_and_strict_whitelisting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config_local.json"
            # Missing file -> defaults
            default_cfg = common.load_config(cfg_path)
            self.assertEqual(default_cfg.storage_dir, str(common.DEFAULT_DATA_DIR))
            self.assertEqual(default_cfg.read_dir, str(common.DEFAULT_DATA_DIR))
            self.assertEqual(default_cfg.crawl_delay_sec, 1.5)
            self.assertEqual(default_cfg.last_search_query, "")

            # Round-trip save/load
            custom_cfg = common.AppConfig(
                storage_dir=str(Path(tmp) / "store"),
                read_dir=str(Path(tmp) / "read"),
                crawl_delay_sec=2.5,
                last_search_query="Động cơ 部品",
                updated_at="2026-12-07T00:00:00Z",
            )
            common.save_config(custom_cfg, cfg_path)
            loaded = common.load_config(cfg_path)
            self.assertEqual(loaded, custom_cfg)

            # Inject secrets and unknown keys into raw JSON -> load & save must strip them
            raw_dirty = {
                "storage_dir": str(Path(tmp) / "store2"),
                "read_dir": str(Path(tmp) / "read2"),
                "crawl_delay_sec": "not-a-number",
                "last_search_query": "MTR-01",
                "updated_at": "2026-12-07T01:00:00Z",
                "jsessionid": "SECRET_JSESS",
                "cookie": "JSESSIONID=SECRET",
                "password": "hunter2",
                "extra_unknown": 123,
            }
            cfg_path.write_text(json.dumps(raw_dirty, ensure_ascii=False), encoding="utf-8")
            cleaned_cfg = common.load_config(cfg_path)
            self.assertEqual(cleaned_cfg.crawl_delay_sec, 1.5)  # fallback on invalid float
            self.assertFalse(hasattr(cleaned_cfg, "jsessionid"))
            self.assertFalse(hasattr(cleaned_cfg, "cookie"))
            self.assertFalse(hasattr(cleaned_cfg, "password"))

            common.save_config(cleaned_cfg, cfg_path)
            saved_raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(set(saved_raw.keys()), set(common.APP_CONFIG_FIELDS))

    def test_windows_filename_and_path_sanitizer(self) -> None:
        # Vietnamese/Japanese NFC + illegal chars
        nfd_vn = "Ta\u0300i lie\u0323̂u: ĐA\u0306C BIE\u0323T? 部品*仕様<1>.pdf"
        san = common.sanitize_filename(nfd_vn)
        self.assertNotIn(":", san)
        self.assertNotIn("?", san)
        self.assertNotIn("*", san)
        self.assertNotIn("<", san)
        self.assertIn("部品", san)
        self.assertTrue(san.endswith(".pdf"))

        # Windows reserved names pre-truncation
        self.assertTrue(common.sanitize_filename("CON").startswith("_"))
        self.assertTrue(common.sanitize_filename("con.tar.gz").startswith("_"))
        self.assertTrue(common.sanitize_filename("NUL.txt").startswith("_"))
        self.assertTrue(common.sanitize_filename("COM1.pdf").startswith("_"))
        self.assertTrue(common.sanitize_filename("LPT9").startswith("_"))

        # Post-truncation safety & collision resistance
        long_a = "NUL" + ("A" * 120) + ".pdf"
        long_b = "NUL" + ("B" * 120) + ".pdf"
        out_a = common.sanitize_filename(long_a, max_len=30)
        out_b = common.sanitize_filename(long_b, max_len=30)
        self.assertLessEqual(len(out_a), 30)
        self.assertLessEqual(len(out_b), 30)
        self.assertNotEqual(out_a, out_b)
        self.assertTrue(out_a.endswith(".pdf"))
        self.assertNotIn(
            Path(out_a).stem.split(".")[0].upper(), common.WINDOWS_RESERVED_NAMES
        )

        # Even if truncated stem becomes exact reserved name (e.g. "NUL.verylongextensionbeyond16" or custom)
        out_nul = common.sanitize_filename("NUL.ext12345678901234567890", max_len=12)
        self.assertLessEqual(len(out_nul), 12)
        self.assertNotIn(
            Path(out_nul).stem.split(".")[0].upper(), common.WINDOWS_RESERVED_NAMES
        )

        # Deterministic record folder name
        f1 = common.safe_record_folder_name("uid-123", item_code="CON/A:B")
        f2 = common.safe_record_folder_name("uid-123", item_code="CON/A:B")
        self.assertEqual(f1, f2)
        self.assertTrue(len(f1) <= 64)

        # ensure_safe_target_path: MAX_PATH shortening, narrow budget ValueError, traversal guard
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            rel_dir = Path("01_Bo_2_3_4_Diem") / "files" / "rec_1"
            p = common.ensure_safe_target_path(
                base,
                rel_dir,
                "tài_liệu_" + ("x" * 100) + ".pdf",
                max_total_len=len(str(base / rel_dir)) + 30,
            )
            self.assertLessEqual(len(str(p)), len(str(base / rel_dir)) + 30)
            self.assertTrue(p.name.endswith(".pdf"))

            # Budget < 10 -> ValueError
            with self.assertRaises(ValueError):
                common.ensure_safe_target_path(
                    base,
                    rel_dir,
                    "file.pdf",
                    max_total_len=len(str(base / rel_dir)) + 5,
                )

            # Traversal -> ValueError
            with self.assertRaises(ValueError):
                common.ensure_safe_target_path(base, Path("..") / "outside", "file.pdf")
            with self.assertRaises(ValueError):
                common.ensure_safe_target_path(base, Path(tmp).resolve(), "file.pdf")

    def test_normalize_link_key_and_extract_cross_link_tokens(self) -> None:
        self.assertEqual(common.normalize_link_key("  ｃｐ＿ｌｉｎｅ — １２３／Ａ  "), "CP-LINE-123/A")
        self.assertEqual(common.normalize_link_key("  --__  "), "")

        rec = {
            "item_code": "MTR_001",
            "manage_no": "RTR—99",
            "doc_no": "DOC 234",
            "title": "Bản vẽ DWG-102 và CP-LINE 5500",
            "spec_summary": "Tham chiếu FMEA-771 và PPAP_88",
            "cross_links": [
                {"link_type": "custom", "link_key_raw": "FVDM-220", "target_hint": "part6_fvdm_fmab"},
                "MTR-001",
            ],
            "extra": {"note": "Xem thêm FMAB-330"},
        }
        tokens = common.extract_cross_link_tokens(rec)
        norms = {(lt, nk): hint for lt, nk, _raw, hint in tokens}
        self.assertIn(("item_code", "MTR-001"), norms)
        self.assertIn(("manage_no", "RTR-99"), norms)
        self.assertIn(("doc_no", "DOC-234"), norms)
        self.assertEqual(norms[("custom", "FVDM-220")], "part6_fvdm_fmab")
        all_norm_keys = {nk for _lt, nk, _raw, _hint in tokens}
        self.assertTrue({"DWG-102", "CP-LINE-5500", "FMEA-771", "PPAP-88", "FMAB-330"}.issubset(all_norm_keys))
        # Deduplicated (link_type, link_key_norm)
        pairs = [(lt, nk) for lt, nk, _raw, _hint in tokens]
        self.assertEqual(len(pairs), len(set(pairs)))

    def test_disk_space_and_estimator(self) -> None:
        self.assertEqual(common.estimate_download_bytes(0), 0)
        self.assertEqual(common.estimate_download_bytes(-5), 0)
        self.assertEqual(
            common.estimate_download_bytes(10, avg_bytes_per_record=1000, safety_factor=1.25),
            12500,
        )

        with tempfile.TemporaryDirectory() as tmp:
            # Existing and yet-to-be-created nested subfolder
            nested = Path(tmp) / "not_created_yet" / "sub"
            info = common.check_disk_space(nested, min_free_gb=0.0, estimated_bytes=1024)
            self.assertGreater(info.total_bytes, 0)
            self.assertGreater(info.free_bytes, 0)
            self.assertTrue(info.sufficient)

            huge_info = common.check_disk_space(nested, min_free_gb=0.0, estimated_bytes=10**18)
            self.assertFalse(huge_info.sufficient)

            multi = common.report_system_disk_space(nested, estimated_bytes=1024, min_free_gb=0.0)
            self.assertIn(info.drive_root, multi)
            if Path("C:\\").exists():
                self.assertIn("C:\\", multi)

            # Non-existent drive root raises OSError
            for letter in "ZYXWVUTSRQPONMLKJIHGFED":
                candidate = Path(f"{letter}:\\nonexistent\\path")
                if not Path(f"{letter}:\\").exists():
                    with self.assertRaises(OSError):
                        common.check_disk_space(candidate)
                    break

    def test_http10_session_and_expiry_detection(self) -> None:
        orig_vsn = http.client.HTTPConnection._http_vsn
        orig_str = http.client.HTTPConnection._http_vsn_str
        try:
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("INTRAMART_COOKIE", None)
                os.environ.pop("INTRAMART_JSESSIONID", None)
                with self.assertRaises(ValueError):
                    common.build_intramart_session()

                sess = common.build_intramart_session(
                    jsessionid="DUMMY_TEST_SESSION", user_id="tester1", enable_http10=True
                )
                self.assertEqual(http.client.HTTPConnection._http_vsn, 10)
                self.assertEqual(http.client.HTTPConnection._http_vsn_str, "HTTP/1.0")
                self.assertIn("JSESSIONID=DUMMY_TEST_SESSION", sess.headers["Cookie"])
                self.assertIn("im_user_id=tester1", sess.headers["Cookie"])
                sess.close()
        finally:
            http.client.HTTPConnection._http_vsn = orig_vsn
            http.client.HTTPConnection._http_vsn_str = orig_str

        self.assertTrue(common.is_session_expired_response(401, ""))
        self.assertTrue(common.is_session_expired_response(403, ""))
        self.assertTrue(
            common.is_session_expired_response(
                302, "", headers={"Location": "/imart/default.portal"}
            )
        )
        self.assertFalse(
            common.is_session_expired_response(
                302, "", headers={"Location": "/imart/DOCServlet?action=5040"}
            )
        )
        self.assertTrue(
            common.is_session_expired_response(200, "<html>Please login - session timeout</html>")
        )
        self.assertFalse(
            common.is_session_expired_response(
                200,
                '<table id="tblList"><tr name="list_item">login text</tr></table>',
                expected_markers=("tblList", "list_item"),
            )
        )

    def test_canonical_vault_group_from_url_and_subsystem(self) -> None:
        self.assertEqual(common.SHARED_FILES_DIRNAME, "shared_files")
        self.assertEqual(common.VAULT_GROUP_FALLBACK, "TaiLieuKhac")

        cases = [
            ("http://192.168.40.23/TLCTSX/LINH%20KIEN/A1.pdf", "part1_bo234", "", "BanVeLinhKien"),
            ("http://192.168.40.23/TLCTSX/B%E1%BA%A3n%20v%E1%BA%BD%20linh%20ki%E1%BB%87n/X.pdf", "", "", "BanVeLinhKien"),
            ("http://192.168.40.23/TLCTSX/Misc/P-12345.pdf", "", "", "BanVeLinhKien"),
            ("http://192.168.40.23/TLCTSX/%E9%83%A8%E5%93%81%E5%9B%B3/BV01.pdf", "", "", "BanVeLinhKien"),
            ("http://192.168.40.23/TLCTSX/MTR%20HOAN%20THANH/MTR-01.pdf", "", "", "BanVeMTR"),
            ("http://192.168.40.23/TLCTSX/NGOAI%20QUAN/NQ-01.pdf", "", "", "BanVeNgoaiQuan"),
            ("http://192.168.40.23/TLCTSX/PALLET/PLT-01.pdf", "", "", "BanVeDongGoi"),
            ("http://192.168.40.23/TLCTSX/CARTON/CTN-01.pdf", "", "", "BanVeDongGoi"),
            ("http://192.168.40.23/TLCTSX/THAY%20DOI%20CP/CP_99.pdf", "", "", "ThayDoiCPLine"),
            ("http://192.168.40.23/TLCTSX/CP%20LINE/CP_01.pdf", "", "", "CPLine"),
            ("http://192.168.40.23/TLCTSX/QUY%20CACH%20SAN%20PHAM/QC.pdf", "", "", "QuyCach"),
            ("http://192.168.40.23/TLCTSX/LAI%20LICH/LL.pdf", "", "", "LaiLich"),
            ("http://192.168.40.23/TLCTSX/TIEU%20CHUAN%20CHAT%20LUONG/TC.pdf", "", "", "TieuChuanCL"),
            ("http://192.168.40.23/TLCTSX/PHIEU%20KIEM%20TRA/PKT.pdf", "", "", "PhieuKiemTra"),
            ("http://192.168.40.23/TLCTSX/PLOT/PL.pdf", "", "", "PLOT"),
            ("http://192.168.40.23/TLCTSX/03.B%E1%BA%A2N%20CH%E1%BB%88%20TH%E1%BB%8A%20NGO%E1%BA%A0I%20L%E1%BB%86/NL.pdf", "", "", "NgoaiLe"),
            ("http://192.168.40.23/TLCTSX/04.BAN%20CHI%20THI%20THAO%20TAC%20DAC%20BIET/DB.pdf", "", "", "ThaoTacDacBiet"),
            ("http://192.168.40.23/TLCTSX/22.BIEU%20DIEU%20KIEN%20SAN%20XUAT/DK.pdf", "", "", "DieuKienSX"),
            ("http://192.168.40.23/TLCTSX/14.BAN%20TIEU%20CHUAN%20PBCD/FM.pdf", "", "", "FVDM_FMAB"),
            ("http://vdm-wts07/docs/sample.pdf", "", "", "FVDM_FMAB"),
            ("http://vdm-intramart/imart/UploadServlet?id=7", "part7_chidaothaotac", "", "ChiDaoThaoTac"),
            ("http://vdm-intramart/imart/UploadServlet?id=8", "part8_thuyetminhkt", "", "ThuyetMinhKT"),
            ("http://vdm-intramart/imart/UploadServlet?id=9", "part9_cpfmea", "", "CPFMEA"),
            ("http://vdm-intramart/imart/UploadServlet?id=10", "part10_ppap", "", "PPAP"),
            ("http://vdm-intramart/imart/UploadServlet?id=0", "", "", "TaiLieuKhac"),
        ]
        for url, sub_code, hint, expected in cases:
            self.assertEqual(
                common.canonical_vault_group_from_url_and_subsystem(url, sub_code, hint),
                expected,
                msg=f"Failed for url={url!r}, sub={sub_code!r}",
            )

        with self.assertRaises(ValueError):
            common.canonical_vault_group_from_url_and_subsystem(
                "http://vdm-intramart/imart/x.pdf",
                subsystem_code="Tra cứu biên bản giáo dục",
            )

    def test_build_canonical_vault_relpath_collision_unicode_and_safety(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "vault_root"
            root.mkdir(parents=True, exist_ok=True)

            # Unicode/Japanese URL path & filename
            rel1 = common.build_canonical_vault_relpath(
                storage_root=root,
                source_url="http://192.168.40.23/TLCTSX/MTR%20HOAN%20THANH/%E9%83%A8%E5%93%81%E4%BB%95%E6%A7%98.pdf",
                original_filename="部品仕様_ĐẶC BIỆT.pdf",
                subsystem_code="part1_bo234",
                sha256="11111111111111111111111111111111",
            )
            self.assertTrue(rel1.startswith("shared_files/BanVeMTR/"))
            self.assertTrue(rel1.endswith(".pdf"))
            self.assertIn("部品仕様", rel1)

            # Collision disambiguation when existing_relpaths already contains rel1
            existing = {rel1}
            rel2 = common.build_canonical_vault_relpath(
                storage_root=root,
                source_url="http://192.168.40.23/TLCTSX/MTR%20HOAN%20THANH/other.pdf",
                original_filename="部品仕様_ĐẶC BIỆT.pdf",
                subsystem_code="part1_bo234",
                sha256="22222222222222222222222222222222",
                existing_relpaths=existing,
            )
            self.assertNotEqual(rel2, rel1)
            self.assertTrue(rel2.startswith("shared_files/BanVeMTR/"))
            self.assertTrue(rel2.endswith(".pdf"))
            self.assertRegex(rel2, r"_[0-9a-f]{8}\.pdf$")

            # Deterministic on identical inputs
            rel2_again = common.build_canonical_vault_relpath(
                storage_root=root,
                source_url="http://192.168.40.23/TLCTSX/MTR%20HOAN%20THANH/other.pdf",
                original_filename="部品仕様_ĐẶC BIỆT.pdf",
                subsystem_code="part1_bo234",
                sha256="22222222222222222222222222222222",
                existing_relpaths=existing,
            )
            self.assertEqual(rel2, rel2_again)

            # Path-traversal attempt in filename & Windows reserved name
            rel_trav = common.build_canonical_vault_relpath(
                storage_root=root,
                source_url="http://192.168.40.23/TLCTSX/PLOT/CON.pdf",
                original_filename="../../CON.pdf",
            )
            self.assertTrue(rel_trav.startswith("shared_files/PLOT/"))
            self.assertNotIn("..", rel_trav)
            self.assertTrue((root / rel_trav).resolve().is_relative_to(root.resolve()))
            self.assertNotIn(
                Path(rel_trav).stem.split(".")[0].upper(),
                common.WINDOWS_RESERVED_NAMES,
            )

            # Windows NTFS case-insensitive collision disambiguation
            used_ntfs: set[str] = set()
            rel_case_a = common.build_canonical_vault_relpath(
                storage_root=root,
                source_url="http://192.168.40.23/TLCTSX/LINH%20KIEN/File.xlsx",
                original_filename="File.xlsx",
                sha256="a" * 64,
                existing_relpaths=used_ntfs,
            )
            used_ntfs.add(rel_case_a)
            rel_case_b = common.build_canonical_vault_relpath(
                storage_root=root,
                source_url="http://192.168.40.23/TLCTSX/LINH%20KIEN/file.XLSX",
                original_filename="file.XLSX",
                sha256="b" * 64,
                existing_relpaths=used_ntfs,
            )
            self.assertNotEqual(rel_case_a.lower(), rel_case_b.lower())
            self.assertRegex(rel_case_b, r"_[0-9a-f]{8}\.XLSX$")


# ---------------------------------------------------------------------------
# Milestone M2 Tests — part1_bo234_exporter.py
# ---------------------------------------------------------------------------


class TestM2Exporter(unittest.TestCase):
    def test_workspace_schema_indexes_and_delete_journal_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = exporter.ensure_part1_workspace(tmp)
            for key in ("root", "subsystem_root", "raw_pages", "files", "exports", "logs"):
                self.assertTrue(ws[key].is_dir(), msg=f"Missing {key}")

            db_path = exporter.init_catalog_db(tmp)
            self.assertTrue(db_path.is_file())

            with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
                jm = conn.execute("PRAGMA journal_mode;").fetchone()[0]
                self.assertEqual(str(jm).upper(), "DELETE")

                objs = {
                    r[0]: r[1]
                    for r in conn.execute(
                        "SELECT name, type FROM sqlite_master WHERE type IN ('table', 'view', 'index')"
                    ).fetchall()
                }
                for tbl in ("subsystems", "catalog_records", "attachments", "cross_links", "crawl_runs"):
                    self.assertEqual(objs.get(tbl), "table")
                self.assertEqual(objs.get("part1_records"), "view")
                for idx_name in (
                    "idx_catalog_subsystem",
                    "idx_catalog_item_code",
                    "idx_catalog_manage_no",
                    "idx_catalog_doc_no",
                    "idx_catalog_dept_status",
                    "idx_att_record_uid",
                    "idx_att_status",
                    "idx_cross_links_norm",
                    "idx_cross_links_record",
                ):
                    self.assertEqual(objs.get(idx_name), "index")

                sub_count = conn.execute("SELECT COUNT(*) FROM subsystems").fetchone()[0]
                self.assertEqual(sub_count, 10)

            # No leftover -wal or -shm sidecars
            self.assertFalse((Path(tmp) / "catalog_index.sqlite-wal").exists())
            self.assertFalse((Path(tmp) / "catalog_index.sqlite-shm").exists())

    def test_idempotent_import_disambiguation_and_exports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "storage"
            src_asset_dir = Path(tmp) / "src_assets"
            src_asset_dir.mkdir(parents=True, exist_ok=True)
            bin_pdf = src_asset_dir / "source_doc.pdf"
            bin_payload = b"%PDF-1.4\n\x00\xffBINARY_JP_VN_DATA\n"
            bin_pdf.write_bytes(bin_payload)

            txt_file = src_asset_dir / "huong_dan_text.txt"
            txt_bytes = "Nội dung hướng dẫn ĐẶC BIỆT 日本語テスト".encode("utf-8")
            txt_file.write_bytes(txt_bytes)
            long_summary = "SPEC-" + ("X" * 33000)

            records = [
                {
                    "item_code": "MTR-Đ01",
                    "manage_no": "RTR-9001",
                    "doc_no": "DOC-234-01",
                    "title": "Bộ tiêu chuẩn ĐỘNG CƠ 部品仕様",
                    "spec_summary": long_summary,
                    "department": "Phòng Kỹ Thuật Điện",
                    "status": "Có",
                    "issue_date": "2026-12-01",
                    "source_url": "http://vdm-intramart/imart/DOCServlet?action=5040",
                    "raw_page_content": "<html><body><h1>Động cơ Nhật Bản 部品</h1></body></html>",
                    "extra": {"note": "Tham chiếu CP-LINE-777"},
                    "attachments": [
                        {
                            "original_filename": "tai_lieu_chung.pdf",
                            "source_url": "http://192.168.40.23/TLCTSX/a.pdf",
                            "source_file_path": str(bin_pdf),
                        },
                        {
                            # Same sanitized filename -> must disambiguate deterministically
                            "original_filename": "tai_lieu_chung.pdf",
                            "source_url": "http://192.168.40.23/TLCTSX/b.pdf",
                            "content_bytes": txt_bytes,
                        },
                        {
                            "original_filename": "missing_remote.pdf",
                            "source_url": "http://192.168.40.23/TLCTSX/missing.pdf",
                            "download_status": "failed",
                            "http_status": 404,
                            "error_message": "HTTP 404 Not Found",
                        },
                    ],
                }
            ]

            stats1 = exporter.upsert_part1_records(root, records)
            self.assertEqual(stats1.records_upserted, 1)
            self.assertEqual(stats1.attachments_upserted, 3)
            self.assertEqual(stats1.files_written, 2)
            self.assertEqual(stats1.files_failed, 1)

            # Re-import exact same records (idempotency check via both upsert & JSON manifest)
            stats_re = exporter.upsert_part1_records(root, records)
            self.assertEqual(stats_re.records_upserted, 1)

            manifest_records = [
                {
                    **records[0],
                    "attachments": [
                        records[0]["attachments"][0],
                        {
                            "original_filename": "tai_lieu_chung.pdf",
                            "source_url": "http://192.168.40.23/TLCTSX/b.pdf",
                            "source_file_path": str(txt_file),
                        },
                        records[0]["attachments"][2],
                    ],
                }
            ]
            manifest_path = Path(tmp) / "manifest.json"
            manifest_path.write_text(
                json.dumps({"subsystem_code": "part1_bo234", "records": manifest_records}, ensure_ascii=False),
                encoding="utf-8",
            )
            stats2 = exporter.import_manifest_json(root, manifest_path)
            self.assertEqual(stats2.records_upserted, 1)

            db_path = common.get_catalog_db_path(root)
            with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
                conn.row_factory = sqlite3.Row
                rec_cnt = conn.execute("SELECT COUNT(*) FROM part1_records").fetchone()[0]
                att_rows = conn.execute("SELECT * FROM attachments ORDER BY source_url").fetchall()
                cl_cnt = conn.execute("SELECT COUNT(*) FROM cross_links").fetchone()[0]
                cl_distinct = conn.execute(
                    "SELECT COUNT(*) FROM (SELECT DISTINCT subsystem_code, record_uid, link_type, link_key_norm FROM cross_links)"
                ).fetchone()[0]

                self.assertEqual(rec_cnt, 1)
                self.assertEqual(len(att_rows), 3)
                self.assertEqual(cl_cnt, cl_distinct)

                ok_atts = [r for r in att_rows if r["download_status"] == "ok"]
                self.assertEqual(len(ok_atts), 2)
                self.assertNotEqual(ok_atts[0]["local_relpath"], ok_atts[1]["local_relpath"])

                # Deterministic make_attachment_uid check
                rec_uid = att_rows[0]["record_uid"]
                self.assertEqual(
                    exporter.make_attachment_uid(rec_uid, "http://192.168.40.23/TLCTSX/a.pdf", "tai_lieu_chung.pdf", 0),
                    exporter.make_attachment_uid(rec_uid, "http://192.168.40.23/TLCTSX/a.pdf", "tai_lieu_chung.pdf", 0),
                )

                # Verify file_size & sha256 accuracy
                for att in ok_atts:
                    p = root / att["local_relpath"]
                    self.assertTrue(p.is_file())
                    data = p.read_bytes()
                    self.assertEqual(att["file_size"], len(data))
                    self.assertEqual(att["sha256"], hashlib.sha256(data).hexdigest())

            # Zero lingering .part files anywhere
            leftover_parts = list(root.rglob("*.part"))
            self.assertEqual(leftover_parts, [])

            # Export with 0 crawl_runs -> SUMMARY + ERROR_ITEM still emitted
            res = exporter.export_part1_outputs(root)
            self.assertEqual(res.record_count, 1)
            self.assertEqual(res.attachment_count, 3)

            # Validate summary CSV (utf-8-sig)
            raw_csv = res.csv_path.read_bytes()
            self.assertTrue(raw_csv.startswith(b"\xef\xbb\xbf"))
            with res.csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
                csv_rows = list(csv.DictReader(fh))
            self.assertEqual(len(csv_rows), 1)
            self.assertEqual(csv_rows[0]["attachment_count"], "3")
            self.assertEqual(csv_rows[0]["attachment_ok_count"], "2")
            self.assertEqual(csv_rows[0]["attachment_failed_count"], "1")
            self.assertIn("; ", csv_rows[0]["all_local_relpaths"])
            self.assertIn("; ", csv_rows[0]["all_abs_paths"])
            self.assertIn("CP-LINE-777", csv_rows[0]["cross_link_keys"])

            # Validate reconciliation_report.csv (16 columns, SUMMARY + ERROR_ITEM)
            with res.reconciliation_csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
                recon_reader = csv.DictReader(fh)
                self.assertEqual(tuple(recon_reader.fieldnames or ()), exporter.RECONCILIATION_COLUMNS)
                self.assertEqual(len(exporter.RECONCILIATION_COLUMNS), 16)
                recon_rows = list(recon_reader)
            self.assertEqual(recon_rows[0]["row_kind"], "SUMMARY")
            self.assertEqual(recon_rows[0]["downloaded_files"], "2")
            self.assertEqual(recon_rows[0]["failed_files"], "1")
            err_rows = [r for r in recon_rows if r["row_kind"] == "ERROR_ITEM"]
            self.assertEqual(len(err_rows), 1)
            self.assertEqual(err_rows[0]["http_status"], "404")

            # Also verify RUN row appears when crawl_runs is populated
            exporter.upsert_part1_records(
                root,
                [],
                run_meta={
                    "run_id": "run_test_001",
                    "expected_count": 10,
                    "estimated_bytes": 5000,
                    "fetched_records": 1,
                    "downloaded_files": 2,
                    "failed_files": 1,
                    "status": "completed_with_errors",
                },
            )
            res2 = exporter.export_part1_outputs(root)
            with res2.reconciliation_csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
                kinds = [r["row_kind"] for r in csv.DictReader(fh)]
            self.assertIn("SUMMARY", kinds)
            self.assertIn("RUN", kinds)
            self.assertIn("ERROR_ITEM", kinds)

            # Validate 4-sheet XLSX, native cell.hyperlink, and 32,000-char cell truncation
            wb = openpyxl.load_workbook(str(res2.xlsx_path))
            try:
                self.assertEqual(wb.sheetnames, ["Records", "Attachments", "Reconciliation", "CrossLinks"])

                ws_rec = wb["Records"]
                headers_rec = [ws_rec.cell(row=1, column=c).value for c in range(1, ws_rec.max_column + 1)]
                spec_col = headers_rec.index("spec_summary") + 1
                prim_col = headers_rec.index("primary_local_relpath") + 1
                raw_col = headers_rec.index("raw_page_relpath") + 1

                spec_val = str(ws_rec.cell(row=2, column=spec_col).value)
                self.assertLessEqual(len(spec_val), exporter.MAX_EXCEL_CELL_CHARS)
                self.assertTrue(spec_val.endswith("...[truncated]"))

                prim_cell = ws_rec.cell(row=2, column=prim_col)
                self.assertFalse(str(prim_cell.value).startswith("=HYPERLINK"))
                self.assertIsNotNone(prim_cell.hyperlink)
                self.assertTrue(str(prim_cell.hyperlink.target).startswith(".."))
                resolved_from_export = (res2.xlsx_path.parent / prim_cell.hyperlink.target).resolve()
                self.assertTrue(resolved_from_export.is_file())

                raw_cell = ws_rec.cell(row=2, column=raw_col)
                self.assertIsNotNone(raw_cell.hyperlink)
                self.assertTrue((res2.xlsx_path.parent / raw_cell.hyperlink.target).resolve().is_file())

                ws_att = wb["Attachments"]
                headers_att = [ws_att.cell(row=1, column=c).value for c in range(1, ws_att.max_column + 1)]
                att_rel_col = headers_att.index("local_relpath") + 1
                found_hl = False
                for r_idx in range(2, ws_att.max_row + 1):
                    c = ws_att.cell(row=r_idx, column=att_rel_col)
                    if c.value:
                        self.assertIsNotNone(c.hyperlink)
                        self.assertTrue(str(c.hyperlink.target).startswith(".."))
                        found_hl = True
                self.assertTrue(found_hl)
            finally:
                wb.close()

    def test_exporter_cli_init_and_export_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            buf1 = io.StringIO()
            with contextlib.redirect_stdout(buf1):
                rc = exporter.main(["--storage-dir", tmp, "--init-only"])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(buf1.getvalue())["action"], "init_only")
            self.assertTrue(common.get_catalog_db_path(tmp).is_file())

            buf2 = io.StringIO()
            with contextlib.redirect_stdout(buf2):
                rc2 = exporter.main(["--storage-dir", tmp, "--export-only"])
            self.assertEqual(rc2, 0)
            out2 = json.loads(buf2.getvalue())
            self.assertIn("export", out2)
            exports_dir = Path(tmp) / "01_Bo_2_3_4_Diem" / "exports"
            self.assertTrue((exports_dir / "part1_bo234_summary.csv").is_file())
            self.assertTrue((exports_dir / "part1_bo234_summary.xlsx").is_file())
            self.assertTrue((exports_dir / "reconciliation_report.csv").is_file())

    def test_alter_table_migration_bom_equipment_upsert_and_exports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "legacy_storage"
            root.mkdir(parents=True, exist_ok=True)
            db_path = common.get_catalog_db_path(root)

            # Create a legacy pre-BOM/Equipment SQLite DB lacking remote_etag, remote_last_modified, bom_items, equipment_items
            with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
                with conn:
                    conn.executescript(
                        """
                        CREATE TABLE subsystems (
                            id INTEGER PRIMARY KEY,
                            code TEXT UNIQUE NOT NULL,
                            name TEXT NOT NULL,
                            folder_name TEXT NOT NULL,
                            enabled INTEGER NOT NULL DEFAULT 0
                        );
                        INSERT INTO subsystems (id, code, name, folder_name, enabled)
                        VALUES (1, 'part1_bo234', 'Bộ 2.3.4 điểm', '01_Bo_2_3_4_Diem', 1);

                        CREATE TABLE catalog_records (
                            record_uid TEXT PRIMARY KEY,
                            subsystem_code TEXT NOT NULL,
                            source_url TEXT,
                            item_code TEXT,
                            manage_no TEXT,
                            doc_no TEXT,
                            title TEXT,
                            spec_summary TEXT,
                            department TEXT,
                            status TEXT,
                            issue_date TEXT,
                            extra_json TEXT,
                            search_text_folded TEXT,
                            raw_page_relpath TEXT,
                            updated_at TEXT NOT NULL
                        );
                        INSERT INTO catalog_records (
                            record_uid, subsystem_code, item_code, title, updated_at
                        ) VALUES ('legacy_rec_1', 'part1_bo234', 'LEG-01', 'Legacy Record', '2026-12-01T00:00:00Z');

                        CREATE TABLE attachments (
                            att_uid TEXT PRIMARY KEY,
                            subsystem_code TEXT NOT NULL,
                            record_uid TEXT NOT NULL,
                            original_filename TEXT,
                            local_relpath TEXT,
                            file_ext TEXT,
                            file_size INTEGER,
                            sha256 TEXT,
                            source_url TEXT,
                            download_status TEXT NOT NULL,
                            http_status INTEGER,
                            error_message TEXT,
                            downloaded_at TEXT
                        );
                        INSERT INTO attachments (
                            att_uid, subsystem_code, record_uid, original_filename, download_status
                        ) VALUES ('legacy_att_1', 'part1_bo234', 'legacy_rec_1', 'old.pdf', 'ok');

                        CREATE TABLE cross_links (
                            link_id INTEGER PRIMARY KEY AUTOINCREMENT,
                            subsystem_code TEXT NOT NULL,
                            record_uid TEXT NOT NULL,
                            link_type TEXT NOT NULL,
                            link_key_norm TEXT NOT NULL,
                            link_key_raw TEXT,
                            target_hint TEXT
                        );
                        CREATE TABLE crawl_runs (
                            run_id TEXT PRIMARY KEY,
                            subsystem_code TEXT NOT NULL,
                            started_at TEXT NOT NULL,
                            finished_at TEXT,
                            expected_count INTEGER,
                            estimated_bytes INTEGER DEFAULT 0,
                            fetched_records INTEGER DEFAULT 0,
                            downloaded_files INTEGER DEFAULT 0,
                            failed_files INTEGER DEFAULT 0,
                            status TEXT NOT NULL,
                            notes TEXT
                        );
                        """
                    )

            # Run migration via init_catalog_db
            migrated_path = exporter.init_catalog_db(root)
            self.assertEqual(migrated_path, db_path)

            with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
                conn.row_factory = sqlite3.Row
                att_cols = {
                    r["name"] for r in conn.execute("PRAGMA table_info(attachments)").fetchall()
                }
                self.assertIn("remote_etag", att_cols)
                self.assertIn("remote_last_modified", att_cols)

                tables = {
                    r["name"]
                    for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
                }
                self.assertIn("bom_items", tables)
                self.assertIn("equipment_items", tables)
                # Legacy row preserved
                self.assertEqual(
                    conn.execute("SELECT item_code FROM catalog_records WHERE record_uid='legacy_rec_1'").fetchone()[0],
                    "LEG-01",
                )

            # Verify remote_etag / remote_last_modified persistence via upsert_part1_records
            exporter.upsert_part1_records(
                root,
                [
                    {
                        "record_uid": "etag_rec_1",
                        "item_code": "MTR-ETAG-01",
                        "attachments": [
                            {
                                "original_filename": "etag_doc.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/etag_doc.pdf",
                                "content_bytes": b"%PDF-1.4 ETAG_V1",
                                "remote_etag": '"v1-abc"',
                                "remote_last_modified": "Mon, 01 Dec 2026 00:00:00 GMT",
                            }
                        ],
                    }
                ],
            )
            with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
                conn.row_factory = sqlite3.Row
                att_row = conn.execute(
                    "SELECT remote_etag, remote_last_modified FROM attachments WHERE record_uid='etag_rec_1'"
                ).fetchone()
                self.assertEqual(att_row["remote_etag"], '"v1-abc"')
                self.assertEqual(att_row["remote_last_modified"], "Mon, 01 Dec 2026 00:00:00 GMT")

            # Verify upsert_bom_items & upsert_equipment_items idempotency
            bom_items = [
                {
                    "model": "MDL-100",
                    "mtr_code": "MTR-ETAG-01",
                    "part_no": "PN-01",
                    "mtr_desc": "Động cơ DC 部品A",
                    "comp_code": "COMP-01",
                    "comp_name": "Cuộn dây đồng",
                    "customer_code": "CUST-01",
                    "customer_name": "ACME CO.,LTD.",
                    "pm_level": "1",
                },
                {
                    "model": "MDL-100",
                    "mtr_code": "MTR-ETAG-01",
                    "part_no": "PN-02",
                    "mtr_desc": "Động cơ DC 部品A",
                    "comp_code": "COMP-02",
                    "comp_name": "Trục rotor",
                    "customer_code": "CUST-01",
                    "customer_name": "ACME CO.,LTD.",
                    "pm_level": "2",
                },
            ]
            equip_items = [
                {
                    "equip_id": "EQ-101",
                    "process_code": "PROC-01",
                    "process_name": "Quấn dây ĐẶC BIỆT",
                    "device_name": "Máy quấn tự động",
                    "device_code": "DEV-WND-01",
                    "note": "Kiểm tra lực căng",
                    "quantity": "2",
                }
            ]
            self.assertEqual(exporter.upsert_bom_items(root, bom_items), 2)
            self.assertEqual(exporter.upsert_bom_items(root, bom_items), 2)
            self.assertEqual(exporter.upsert_equipment_items(root, equip_items), 1)
            self.assertEqual(exporter.upsert_equipment_items(root, equip_items), 1)

            with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM bom_items").fetchone()[0], 2)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM equipment_items").fetchone()[0], 1)

            # Export BOM/Equipment CSV/XLSX (write_only=True) and reconciliation rows
            exp_res = exporter.export_part1_outputs(root)
            self.assertEqual(exp_res.bom_count, 2)
            self.assertEqual(exp_res.equipment_count, 1)
            self.assertIsNotNone(exp_res.bom_csv_path)
            self.assertIsNotNone(exp_res.bom_xlsx_path)
            self.assertIsNotNone(exp_res.equipment_csv_path)
            self.assertIsNotNone(exp_res.equipment_xlsx_path)
            assert exp_res.bom_csv_path and exp_res.bom_xlsx_path
            assert exp_res.equipment_csv_path and exp_res.equipment_xlsx_path

            self.assertTrue(exp_res.bom_csv_path.read_bytes().startswith(b"\xef\xbb\xbf"))
            self.assertTrue(exp_res.equipment_csv_path.read_bytes().startswith(b"\xef\xbb\xbf"))

            with exp_res.bom_csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
                bom_csv_rows = list(csv.DictReader(fh))
            self.assertEqual(len(bom_csv_rows), 2)
            self.assertEqual(bom_csv_rows[0]["customer_name"], "ACME CO.,LTD.")

            with exp_res.equipment_csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
                eq_csv_rows = list(csv.DictReader(fh))
            self.assertEqual(len(eq_csv_rows), 1)
            self.assertEqual(eq_csv_rows[0]["equip_id"], "EQ-101")

            wb_bom = openpyxl.load_workbook(str(exp_res.bom_xlsx_path), read_only=True)
            try:
                self.assertEqual(wb_bom.sheetnames, ["BOM"])
                rows_bom = list(wb_bom["BOM"].iter_rows(values_only=True))
                self.assertEqual(len(rows_bom), 3)  # header + 2 items
            finally:
                wb_bom.close()

            wb_eq = openpyxl.load_workbook(str(exp_res.equipment_xlsx_path), read_only=True)
            try:
                self.assertEqual(wb_eq.sheetnames, ["Equipment"])
                rows_eq = list(wb_eq["Equipment"].iter_rows(values_only=True))
                self.assertEqual(len(rows_eq), 2)  # header + 1 item
            finally:
                wb_eq.close()

            with exp_res.reconciliation_csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
                recon_by_kind = {r["row_kind"]: r for r in csv.DictReader(fh)}
            self.assertIn("BOM_SUMMARY", recon_by_kind)
            self.assertEqual(recon_by_kind["BOM_SUMMARY"]["fetched_records"], "2")
            self.assertIn("EQUIPMENT_SUMMARY", recon_by_kind)
            self.assertEqual(recon_by_kind["EQUIPMENT_SUMMARY"]["fetched_records"], "1")

    def test_canonical_vault_migration_and_dedup(self) -> None:
        import parts_all_exporter as p_exporter

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "vault_storage"
            root.mkdir(parents=True, exist_ok=True)
            db_path = common.get_catalog_db_path(root)

            # 1. Create a legacy DB lacking canonical_uid and canonical_files
            with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
                with conn:
                    conn.executescript(
                        """
                        CREATE TABLE subsystems (
                            id INTEGER PRIMARY KEY,
                            code TEXT UNIQUE NOT NULL,
                            name TEXT NOT NULL,
                            folder_name TEXT NOT NULL,
                            enabled INTEGER NOT NULL DEFAULT 0
                        );
                        CREATE TABLE catalog_records (
                            record_uid TEXT PRIMARY KEY,
                            subsystem_code TEXT NOT NULL,
                            source_url TEXT,
                            item_code TEXT,
                            manage_no TEXT,
                            doc_no TEXT,
                            title TEXT,
                            spec_summary TEXT,
                            department TEXT,
                            status TEXT,
                            issue_date TEXT,
                            extra_json TEXT,
                            search_text_folded TEXT,
                            raw_page_relpath TEXT,
                            updated_at TEXT NOT NULL
                        );
                        CREATE TABLE attachments (
                            att_uid TEXT PRIMARY KEY,
                            subsystem_code TEXT NOT NULL,
                            record_uid TEXT NOT NULL,
                            original_filename TEXT,
                            local_relpath TEXT,
                            file_ext TEXT,
                            file_size INTEGER,
                            sha256 TEXT,
                            source_url TEXT,
                            remote_etag TEXT DEFAULT '',
                            remote_last_modified TEXT DEFAULT '',
                            download_status TEXT NOT NULL,
                            http_status INTEGER,
                            error_message TEXT,
                            downloaded_at TEXT
                        );
                        """
                    )

            exporter.init_catalog_db(root)
            with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
                conn.row_factory = sqlite3.Row
                att_cols = {
                    r["name"] for r in conn.execute("PRAGMA table_info(attachments)").fetchall()
                }
                self.assertIn("canonical_uid", att_cols)
                tbls = {
                    r["name"]
                    for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                }
                self.assertIn("canonical_files", tbls)
                idxs = {
                    r["name"]
                    for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
                }
                self.assertIn("idx_attachments_canonical_uid", idxs)

            # 2. Populate duplicate content across same URL, different URL, and different subsystems + NTFS hardlink
            shared_bytes = b"%PDF-1.4\nCANONICAL_SHARED_PAYLOAD_" + (b"A" * 2048)
            unique_bytes = b"%PDF-1.4\nUNIQUE_DRAWING_PAYLOAD_" + (b"B" * 512)

            exporter.upsert_part1_records(
                root,
                [
                    {
                        "record_uid": "p1_v1",
                        "item_code": "MTR-V1",
                        "title": "Record 1",
                        "attachments": [
                            {
                                "original_filename": "shared_mtr.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/MTR%20HOAN%20THANH/shared_mtr.pdf",
                                "content_bytes": shared_bytes,
                                "remote_etag": '"e1"',
                            },
                            {
                                "original_filename": "unique_plot.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/PLOT/unique_plot.pdf",
                                "content_bytes": unique_bytes,
                            },
                        ],
                    },
                    {
                        "record_uid": "p1_v2",
                        "item_code": "MTR-V2",
                        "title": "Record 2 same URL",
                        "attachments": [
                            {
                                "original_filename": "shared_mtr.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/MTR%20HOAN%20THANH/shared_mtr.pdf",
                                "content_bytes": shared_bytes,
                            }
                        ],
                    },
                ],
            )
            exporter.upsert_records(
                root,
                [
                    {
                        "record_uid": "p3_v1",
                        "item_code": "MTR-V1",
                        "doc_no": "DWG-V1",
                        "title": "Part 3 different URL same bytes",
                        "attachments": [
                            {
                                "original_filename": "renamed_copy.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/LINH%20KIEN/renamed_copy.pdf",
                                "content_bytes": shared_bytes,
                            }
                        ],
                    }
                ],
                subsystem_code="part3_banve",
            )

            # Also create an NTFS hardlink copy on a 4th record to verify hardlink safety
            p1_first_file = next((root / "01_Bo_2_3_4_Diem" / "files").rglob("shared_mtr.pdf"))
            hl_rel = "03_Ban_Ve_Linh_Kien/files/hardlink_rec/shared_hl.pdf"
            hl_abs = root / hl_rel
            hl_abs.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(p1_first_file, hl_abs)
            except OSError:
                shutil.copy2(p1_first_file, hl_abs)
            exporter.upsert_records(
                root,
                [
                    {
                        "record_uid": "p3_hl",
                        "item_code": "MTR-HL",
                        "attachments": [
                            {
                                "original_filename": "shared_hl.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/LINH%20KIEN/shared_hl.pdf",
                                "local_relpath": hl_rel,
                            }
                        ],
                    }
                ],
                subsystem_code="part3_banve",
            )

            # Dry run leaves DB and files untouched
            dry_res = exporter.migrate_to_canonical_vault(root, dry_run=True)
            self.assertTrue(dry_res["dry_run"])
            self.assertEqual(dry_res["attachments_ok"], 5)
            self.assertEqual(dry_res["unique_physical_files_after"], 2)
            self.assertGreaterEqual(dry_res["urls_deduped"], 1)
            self.assertGreaterEqual(dry_res["sha256_deduped"], 2)
            self.assertTrue(p1_first_file.is_file())
            with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM canonical_files").fetchone()[0], 0)

            # Real migration
            mig_res = exporter.migrate_to_canonical_vault(root, dry_run=False)
            self.assertFalse(mig_res["dry_run"])
            self.assertEqual(mig_res["attachments_ok"], 5)
            self.assertEqual(mig_res["missing_source_files"], 0)
            self.assertEqual(mig_res["missing_on_disk_after"], 0)
            self.assertEqual(mig_res["unique_physical_files_after"], 2)
            self.assertEqual(mig_res["canonical_files_count"], 2)
            self.assertGreater(mig_res["saved_logical_bytes"], 0)
            self.assertGreater(mig_res["saved_physical_bytes"], 0)
            self.assertGreaterEqual(mig_res["removed_redundant_files"], 4)

            # Old redundant files & empty dirs under <part>/files should be gone
            self.assertFalse(p1_first_file.exists())
            self.assertFalse(hl_abs.exists())
            self.assertEqual(list((root / "01_Bo_2_3_4_Diem" / "files").rglob("*")), [])
            self.assertEqual(list((root / "03_Ban_Ve_Linh_Kien" / "files").rglob("*")), [])

            # Verify canonical_files & attachments in DB
            with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
                conn.row_factory = sqlite3.Row
                crows = conn.execute("SELECT * FROM canonical_files").fetchall()
                self.assertEqual(len(crows), 2)
                for crow in crows:
                    self.assertTrue(crow["canonical_relpath"].startswith("shared_files/"))
                    self.assertTrue((root / crow["canonical_relpath"]).is_file())

                arows = conn.execute("SELECT * FROM attachments WHERE download_status = 'ok'").fetchall()
                self.assertEqual(len(arows), 5)
                for arow in arows:
                    self.assertTrue(arow["canonical_uid"])
                    self.assertTrue(arow["local_relpath"].startswith("shared_files/"))
                    self.assertTrue((root / arow["local_relpath"]).is_file())

            # Idempotent re-run via CLI
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = exporter.main(["--storage-dir", str(root), "--migrate-canonical-vault"])
            self.assertEqual(rc, 0)
            cli_out = json.loads(buf.getvalue())
            self.assertEqual(cli_out["migration"]["removed_redundant_files"], 0)
            self.assertEqual(cli_out["migration"]["missing_on_disk_after"], 0)

            # Re-exports remain valid and include canonical_uid, shared_ref_count & VAULT_SUMMARY
            p1_exp = exporter.export_part1_outputs(root)
            self.assertEqual(p1_exp.canonical_files_count, 2)
            self.assertGreater(p1_exp.saved_bytes, 0)
            with p1_exp.reconciliation_csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
                r_kinds = {r["row_kind"]: r for r in csv.DictReader(fh)}
            self.assertIn("VAULT_SUMMARY", r_kinds)
            self.assertIn("canonical_files_count=2", r_kinds["VAULT_SUMMARY"]["error_message"])

            wb_p1 = openpyxl.load_workbook(str(p1_exp.xlsx_path))
            try:
                ws_att = wb_p1["Attachments"]
                h_att = [ws_att.cell(1, c).value for c in range(1, ws_att.max_column + 1)]
                self.assertIn("canonical_uid", h_att)
                self.assertIn("shared_ref_count", h_att)
                rel_col = h_att.index("local_relpath") + 1
                hl_cell = ws_att.cell(2, rel_col)
                self.assertIsNotNone(hl_cell.hyperlink)
                self.assertTrue((p1_exp.xlsx_path.parent / hl_cell.hyperlink.target).resolve().is_file())
            finally:
                wb_p1.close()

            all_exp = p_exporter.export_all_parts_outputs(root)
            self.assertEqual(all_exp["canonical_files_count"], 2)
            self.assertGreater(all_exp["saved_bytes"], 0)
            with Path(all_exp["reconciliation_csv_path"]).open("r", encoding="utf-8-sig", newline="") as fh:
                all_r = {r["row_kind"]: r for r in csv.DictReader(fh)}
            self.assertIn("VAULT_SUMMARY", all_r)

    def test_lifecycle_migrations_mark_inactive_and_downloaded_files_ledger(self) -> None:
        import parts_all_exporter as p_exporter

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "step2_storage"
            root.mkdir(parents=True, exist_ok=True)
            db_path = common.get_catalog_db_path(root)

            # 1. Create legacy DB missing ever_downloaded, last_seen_at, is_active, khsx_status, doc_status
            with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
                with conn:
                    conn.executescript(
                        """
                        CREATE TABLE subsystems (
                            id INTEGER PRIMARY KEY,
                            code TEXT UNIQUE NOT NULL,
                            name TEXT NOT NULL,
                            folder_name TEXT NOT NULL,
                            enabled INTEGER NOT NULL DEFAULT 0
                        );
                        CREATE TABLE catalog_records (
                            record_uid TEXT PRIMARY KEY,
                            subsystem_code TEXT NOT NULL,
                            source_url TEXT,
                            item_code TEXT,
                            manage_no TEXT,
                            doc_no TEXT,
                            title TEXT,
                            spec_summary TEXT,
                            department TEXT,
                            status TEXT,
                            issue_date TEXT,
                            extra_json TEXT,
                            search_text_folded TEXT,
                            raw_page_relpath TEXT,
                            updated_at TEXT NOT NULL
                        );
                        INSERT INTO catalog_records (
                            record_uid, subsystem_code, item_code, status, extra_json, updated_at
                        ) VALUES
                            ('leg_act', 'part1_bo234', 'MTR-1', 'Có', '{"scope":"active"}', '2026-12-01T00:00:00Z'),
                            ('leg_can', 'part3_banve', 'DWG-1', 'Đã hủy', '{"scope":"cancelled"}', '2026-12-01T00:00:00Z');

                        CREATE TABLE attachments (
                            att_uid TEXT PRIMARY KEY,
                            subsystem_code TEXT NOT NULL,
                            record_uid TEXT NOT NULL,
                            original_filename TEXT,
                            local_relpath TEXT,
                            file_ext TEXT,
                            file_size INTEGER,
                            sha256 TEXT,
                            source_url TEXT,
                            remote_etag TEXT DEFAULT '',
                            remote_last_modified TEXT DEFAULT '',
                            canonical_uid TEXT NOT NULL DEFAULT '',
                            download_status TEXT NOT NULL,
                            http_status INTEGER,
                            error_message TEXT,
                            downloaded_at TEXT
                        );
                        INSERT INTO attachments (
                            att_uid, subsystem_code, record_uid, original_filename,
                            local_relpath, canonical_uid, download_status
                        ) VALUES
                            ('att_ok', 'part1_bo234', 'leg_act', 'ok.pdf', 'shared_files/Bo234Diem/ok.pdf', 'c_leg_1', 'ok'),
                            ('att_fail', 'part1_bo234', 'leg_act', 'fail.pdf', '', '', 'failed');

                        CREATE TABLE canonical_files (
                            canonical_uid TEXT PRIMARY KEY,
                            canonical_relpath TEXT NOT NULL UNIQUE,
                            sha256 TEXT NOT NULL DEFAULT '',
                            size_bytes INTEGER NOT NULL DEFAULT 0,
                            etag TEXT NOT NULL DEFAULT '',
                            last_modified TEXT NOT NULL DEFAULT '',
                            primary_url TEXT NOT NULL DEFAULT '',
                            mime_or_ext TEXT NOT NULL DEFAULT '',
                            updated_at TEXT NOT NULL DEFAULT ''
                        );
                        INSERT INTO canonical_files (
                            canonical_uid, canonical_relpath, sha256, size_bytes, updated_at
                        ) VALUES ('c_leg_1', 'shared_files/Bo234Diem/ok.pdf', 'abcd', 10, '2026-12-02T00:00:00Z');
                        """
                    )

            # Run init_catalog_db migration & backfill
            exporter.init_catalog_db(root)
            with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
                conn.row_factory = sqlite3.Row
                rec_cols = {r["name"] for r in conn.execute("PRAGMA table_info(catalog_records)").fetchall()}
                att_cols = {r["name"] for r in conn.execute("PRAGMA table_info(attachments)").fetchall()}
                cf_cols = {r["name"] for r in conn.execute("PRAGMA table_info(canonical_files)").fetchall()}
                self.assertTrue({"is_active", "khsx_status", "doc_status"}.issubset(rec_cols))
                self.assertIn("ever_downloaded", att_cols)
                self.assertTrue({"ever_downloaded", "last_seen_at"}.issubset(cf_cols))

                r_act = conn.execute("SELECT is_active, khsx_status, doc_status FROM catalog_records WHERE record_uid='leg_act'").fetchone()
                r_can = conn.execute("SELECT is_active, khsx_status, doc_status FROM catalog_records WHERE record_uid='leg_can'").fetchone()
                self.assertEqual((r_act["is_active"], r_act["khsx_status"], r_act["doc_status"]), (1, "Có", "Đang sử dụng"))
                self.assertEqual((r_can["is_active"], r_can["doc_status"]), (0, "Đã hủy"))

                self.assertEqual(conn.execute("SELECT ever_downloaded FROM attachments WHERE att_uid='att_ok'").fetchone()[0], 1)
                self.assertEqual(conn.execute("SELECT ever_downloaded FROM attachments WHERE att_uid='att_fail'").fetchone()[0], 0)
                cf_row = conn.execute("SELECT ever_downloaded, last_seen_at FROM canonical_files WHERE canonical_uid='c_leg_1'").fetchone()
                self.assertEqual(cf_row["ever_downloaded"], 1)
                self.assertEqual(cf_row["last_seen_at"], "2026-12-02T00:00:00Z")

            # 2. Upsert records + preserve ever_downloaded across re-scan + mark_missing_records_inactive
            exporter.upsert_part1_records(
                root,
                [
                    {
                        "record_uid": "p1_active_1",
                        "item_code": "MTR-A1",
                        "status": "Có",
                        "extra": {"scope": "active"},
                        "attachments": [
                            {
                                "att_uid": "att_shared_1",
                                "original_filename": "=formula_name.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/PLOT/formula.pdf",
                                "content_bytes": b"%PDF-1.4\nFORMULA_PAYLOAD",
                            }
                        ],
                    },
                    {
                        "record_uid": "p1_gone_1",
                        "item_code": "MTR-G1",
                        "status": "Không",
                        "extra": {"scope": "active"},
                    },
                ],
            )
            # Re-upsert p1_active_1 with pending attachment -> ever_downloaded remains 1
            exporter.upsert_part1_records(
                root,
                [
                    {
                        "record_uid": "p1_active_1",
                        "item_code": "MTR-A1",
                        "status": "Có",
                        "extra": {"scope": "active"},
                        "attachments": [
                            {
                                "att_uid": "att_shared_1",
                                "original_filename": "=formula_name.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/PLOT/formula.pdf",
                                "download_status": "pending",
                            }
                        ],
                    }
                ],
            )
            with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
                self.assertEqual(
                    conn.execute("SELECT ever_downloaded FROM attachments WHERE att_uid='att_shared_1'").fetchone()[0],
                    1,
                )

            # Mark missing records inactive (keep p1_active_1, inactivate leg_act and p1_gone_1)
            inactivated = exporter.mark_missing_records_inactive(
                root, "part1_bo234", seen_record_uids=["p1_active_1"], scope_filter="active"
            )
            self.assertEqual(inactivated, 2)
            with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
                conn.row_factory = sqlite3.Row
                gone_row = conn.execute("SELECT is_active, doc_status FROM catalog_records WHERE record_uid='p1_gone_1'").fetchone()
                act_row = conn.execute("SELECT is_active, doc_status FROM catalog_records WHERE record_uid='p1_active_1'").fetchone()
                self.assertEqual(gone_row["is_active"], 0)
                self.assertEqual(gone_row["doc_status"], "Không còn sử dụng")
                self.assertEqual(act_row["is_active"], 1)

            # 3. Migrate to canonical vault and verify downloaded-files ledger (including moved-off-disk detection)
            (root / "shared_files" / "Bo234Diem").mkdir(parents=True, exist_ok=True)
            ok_bytes = b"0123456789"
            (root / "shared_files" / "Bo234Diem" / "ok.pdf").write_bytes(ok_bytes)
            ok_real_sha = hashlib.sha256(ok_bytes).hexdigest()
            ok_real_cuid = exporter.make_canonical_uid(ok_real_sha, len(ok_bytes))
            with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
                with conn:
                    conn.execute("UPDATE attachments SET canonical_uid = ? WHERE att_uid = 'att_ok'", (ok_real_cuid,))
                    conn.execute("UPDATE canonical_files SET canonical_uid = ?, sha256 = ? WHERE canonical_uid = 'c_leg_1'", (ok_real_cuid, ok_real_sha))
            mig = exporter.migrate_to_canonical_vault(root)
            self.assertEqual(mig["missing_on_disk_after"], 0)

            ledger_before = exporter.get_downloaded_files_ledger(root)
            self.assertGreaterEqual(len(ledger_before), 2)
            self.assertTrue(all(item["ever_downloaded"] == 1 for item in ledger_before))
            self.assertTrue(all(item["on_disk_now"] is True for item in ledger_before))

            # Move/delete one canonical file off disk -> on_disk_now must become False while ever_downloaded == 1
            formula_entry = next(item for item in ledger_before if "formula_name.pdf" in item["file_name"])
            (root / formula_entry["relative_path"]).unlink()

            all_exp = p_exporter.export_all_parts_outputs(root)
            ledger_csv = Path(all_exp["downloaded_files_ledger_csv_path"])
            self.assertTrue(ledger_csv.is_file())
            self.assertTrue(ledger_csv.read_bytes().startswith(b"\xef\xbb\xbf"))

            with ledger_csv.open("r", encoding="utf-8-sig", newline="") as fh:
                csv_rows = list(csv.DictReader(fh))
            by_cuid = {r["canonical_uid"]: r for r in csv_rows}
            self.assertIn(formula_entry["canonical_uid"], by_cuid)
            f_row = by_cuid[formula_entry["canonical_uid"]]
            self.assertEqual(f_row["on_disk_now"], "False")
            self.assertEqual(f_row["ever_downloaded"], "1")
            self.assertEqual(f_row["linked_records_count"], "1")
            self.assertTrue(f_row["file_name"].startswith("'="))


# ---------------------------------------------------------------------------
# Milestone M3 Tests — offline_lookup_app.py (OfflineCatalogReader)
# ---------------------------------------------------------------------------


class TestM3OfflineLookup(unittest.TestCase):
    def test_missing_read_dir_and_missing_db_graceful(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_dir = Path(tmp) / "does_not_exist"
            reader = lookup_app.OfflineCatalogReader(missing_dir)
            st = reader.status()
            self.assertFalse(st["ready"])
            self.assertFalse(st["dir_exists"])
            self.assertFalse(st["db_exists"])
            self.assertEqual(reader.search_records("anything"), [])
            self.assertEqual(reader.get_filter_options(), {"departments": [], "statuses": []})
            self.assertIsNone(reader.get_record_detail("uid"))
            self.assertEqual(reader.get_record_attachments("uid"), [])
            self.assertEqual(reader.search_bom("anything"), [])
            self.assertEqual(reader.search_equipment("anything"), [])
            self.assertEqual(
                reader.get_cross_links("uid"),
                {
                    "record_links": [],
                    "related_records": [],
                    "bom_matches": [],
                    "equipment_matches": [],
                    "related_bom": [],
                    "related_equipment": [],
                },
            )

            # Existing empty folder without SQLite
            empty_dir = Path(tmp) / "empty_dir"
            empty_dir.mkdir(parents=True, exist_ok=True)
            reader2 = lookup_app.OfflineCatalogReader(empty_dir)
            st2 = reader2.status()
            self.assertTrue(st2["dir_exists"])
            self.assertFalse(st2["db_exists"])
            self.assertFalse(st2["ready"])

    def test_search_portability_traversal_cross_part_join_and_export(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src_storage = Path(tmp) / "src_storage"
            moved_read_dir = Path(tmp) / "moved_read_dir"

            exporter.upsert_part1_records(
                src_storage,
                [
                    {
                        "record_uid": "p1_rec_01",
                        "item_code": "MTR-ĐẶC-01",
                        "manage_no": "RTR-1001",
                        "doc_no": "DOC-VN-01",
                        "title": "Quy trình kiểm tra Động cơ 部品検査仕様書",
                        "spec_summary": "Dây đồng 0.5mm",
                        "department": "Phòng Kỹ Thuật Điện",
                        "status": "Có",
                        "extra": {"customer": "Công ty Nhật Bản", "ref": "CP-LINE-4455"},
                        "raw_page_content": "<html><body>Trang gốc ĐẶC BIỆT</body></html>",
                        "attachments": [
                            {
                                "original_filename": "huong_dan_đ01.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/hd01.pdf",
                                "content_bytes": b"%PDF-1.4 TEST_DATA",
                            }
                        ],
                    },
                    {
                        "record_uid": "p1_rec_02",
                        "item_code": "MTR-STD-02",
                        "manage_no": "RTR-2002",
                        "doc_no": "DOC-EN-02",
                        "title": "Standard Motor Assembly",
                        "department": "Phòng Sản Xuất",
                        "status": "Không",
                        "attachments": [],
                    },
                ],
            )

            # Insert synthetic Part 2 record sharing link_key_norm under PRAGMA foreign_keys = ON
            exporter.upsert_records(
                src_storage,
                [
                    {
                        "record_uid": "p2_rec_01",
                        "item_code": "CP-LINE-4455",
                        "manage_no": "MTR-ĐẶC-01",
                        "doc_no": "CP-CHG-99",
                        "title": "Bản chỉ thị thay đổi CP-Line cho MTR-ĐẶC-01",
                        "department": "Phòng Kỹ Thuật Điện",
                        "status": "Có",
                    }
                ],
                subsystem_code="part2_cpline",
            )

            # Copy entire storage_dir to a different read_dir & remove original -> path portability
            shutil.copytree(src_storage, moved_read_dir)
            shutil.rmtree(src_storage)

            reader = lookup_app.OfflineCatalogReader(moved_read_dir)
            st = reader.status()
            self.assertTrue(st["ready"])
            self.assertEqual(st["record_count"], 3)

            opts = reader.get_filter_options("part1_bo234")
            self.assertIn("Phòng Kỹ Thuật Điện", opts["departments"])
            self.assertIn("Có", opts["statuses"])

            # Instant search across fields including unaccented & đ/Đ Vietnamese & Japanese
            for q in (
                "mtr-dac-01",        # item_code unaccented + đ->d
                "rtr-1001",          # manage_no
                "doc-vn-01",         # doc_no
                "dong co",           # title unaccented + đ->d
                "部品検査",           # Japanese in title
                "ky thuat dien",     # department unaccented
                "cong ty nhat ban",  # extra_json unaccented
                "cp-line-4455",      # cross_links link_key_norm
            ):
                hits = reader.search_records(query=q, subsystem_code="part1_bo234")
                self.assertEqual(
                    [h["record_uid"] for h in hits],
                    ["p1_rec_01"],
                    msg=f"Query failed: {q!r}",
                )

            # Verify moved paths resolve cleanly under moved_read_dir
            detail = reader.get_record_detail("p1_rec_01")
            self.assertIsNotNone(detail)
            assert detail is not None
            self.assertTrue(detail["raw_page_exists"])
            self.assertTrue(
                Path(detail["raw_page_abs_path"]).resolve().is_relative_to(moved_read_dir.resolve())
            )

            atts = reader.get_record_attachments("p1_rec_01")
            self.assertEqual(len(atts), 1)
            self.assertTrue(atts[0]["file_exists"])
            self.assertTrue(
                Path(atts[0]["abs_path"]).resolve().is_relative_to(moved_read_dir.resolve())
            )

            # Cross-part join verification (part1_bo234 <-> part2_cpline)
            cross = reader.get_cross_links("p1_rec_01")
            related_uids = {r["record_uid"]: r["subsystem_code"] for r in cross["related_records"]}
            self.assertEqual(related_uids.get("p2_rec_01"), "part2_cpline")

            # Traversal rejection on both local_relpath and raw_page_relpath
            self.assertIsNone(reader.resolve_safe_path("../outside.txt"))
            self.assertIsNone(reader.resolve_safe_path("..\\..\\Windows\\win.ini"))
            self.assertIsNone(reader.resolve_safe_path("C:\\temp\\evil.pdf"))
            self.assertIsNone(reader.resolve_safe_path("/etc/passwd"))

            db_path = common.get_catalog_db_path(moved_read_dir)
            with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
                with conn:
                    conn.execute(
                        "UPDATE catalog_records SET raw_page_relpath = ? WHERE record_uid = ?",
                        ("../escape.html", "p1_rec_01"),
                    )
                    conn.execute(
                        "UPDATE attachments SET local_relpath = ? WHERE record_uid = ?",
                        ("../../escape.pdf", "p1_rec_01"),
                    )

            bad_detail = reader.get_record_detail("p1_rec_01")
            assert bad_detail is not None
            self.assertEqual(bad_detail["raw_page_abs_path"], "")
            self.assertFalse(bad_detail["raw_page_exists"])

            bad_atts = reader.get_record_attachments("p1_rec_01")
            self.assertEqual(bad_atts[0]["abs_path"], "")
            self.assertFalse(bad_atts[0]["file_exists"])

            # Filtered CSV & XLSX export (with >32,000 char cell)
            filtered = reader.search_records(query="Standard", subsystem_code="part1_bo234")
            self.assertEqual(len(filtered), 1)
            filtered[0]["title"] = "T" * 33000

            out_csv = Path(tmp) / "filtered.csv"
            out_xlsx = Path(tmp) / "filtered.xlsx"
            reader.export_filtered_records(filtered, out_csv)
            reader.export_filtered_records(filtered, out_xlsx)

            self.assertTrue(out_csv.read_bytes().startswith(b"\xef\xbb\xbf"))
            wb = openpyxl.load_workbook(str(out_xlsx))
            try:
                ws = wb["FilteredRecords"]
                headers = [ws.cell(row=1, column=c).value for c in range(1, ws.max_column + 1)]
                title_col = headers.index("title") + 1
                title_val = str(ws.cell(row=2, column=title_col).value)
                self.assertLessEqual(len(title_val), lookup_app.MAX_EXCEL_CELL_CHARS)
                self.assertTrue(title_val.endswith("...[truncated]"))
            finally:
                wb.close()

    def test_bom_equipment_search_enrichment_legacy_db_and_update_args(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "store"
            exporter.upsert_part1_records(
                root,
                [
                    {
                        "record_uid": "rec_mtr_copy2",
                        "item_code": "MTR-777(2)",
                        "manage_no": "RTR-77",
                        "doc_no": "DOC-77",
                        "title": "Bộ 2.3.4 cho Motor 777",
                        "extra": {"product_type": "PROC-09"},
                    }
                ],
            )
            exporter.upsert_bom_items(
                root,
                [
                    {
                        "model": "MOD-777",
                        "mtr_code": "MTR-777",
                        "part_no": "P-777",
                        "mtr_desc": "Động cơ 部品777",
                        "comp_code": "CMP-01",
                        "comp_name": "Nam châm ĐẶC BIỆT",
                        "customer_code": "C01",
                        "customer_name": "NIDEC CO.,LTD.",
                        "pm_level": "1",
                    }
                ],
            )
            exporter.upsert_equipment_items(
                root,
                [
                    {
                        "equip_id": "EQ-909",
                        "process_code": "PROC-09",
                        "process_name": "Công đoạn Đóng nắp 組立",
                        "device_name": "Máy ép thủy lực",
                        "device_code": "DEV-HYD-09",
                        "note": "Áp lực chuẩn",
                        "quantity": "3",
                    }
                ],
            )

            reader = lookup_app.OfflineCatalogReader(root)
            st = reader.status()
            self.assertTrue(st["ready"])
            self.assertEqual(st["bom_count"], 1)
            self.assertEqual(st["equipment_count"], 1)

            # search_bom & search_equipment with Vietnamese unaccented, đ/Đ, and Japanese
            self.assertEqual(len(reader.search_bom("nam cham dac biet")), 1)
            self.assertEqual(len(reader.search_bom("部品777")), 1)
            self.assertEqual(len(reader.search_bom("cmp-01")), 1)
            self.assertEqual(len(reader.search_equipment("cong doan dong nap")), 1)
            self.assertEqual(len(reader.search_equipment("組立")), 1)
            self.assertEqual(len(reader.search_equipment("dev-hyd-09")), 1)

            # Enrichment via get_record_detail & get_cross_links (stripping (2) suffix & matching product_type)
            detail = reader.get_record_detail("rec_mtr_copy2")
            assert detail is not None
            self.assertEqual(len(detail["matching_bom"]), 1)
            self.assertEqual(detail["matching_bom"][0]["mtr_code"], "MTR-777")
            self.assertEqual(len(detail["matching_equipment"]), 1)
            self.assertEqual(detail["matching_equipment"][0]["process_code"], "PROC-09")

            cross = reader.get_cross_links("rec_mtr_copy2")
            self.assertEqual(len(cross["bom_matches"]), 1)
            self.assertEqual(len(cross["equipment_matches"]), 1)
            self.assertEqual(cross["related_bom"], cross["bom_matches"])
            self.assertEqual(cross["related_equipment"], cross["equipment_matches"])

            # Legacy DB without bom_items / equipment_items tables -> graceful ready=True
            legacy_dir = Path(tmp) / "legacy_no_bom_eq"
            legacy_dir.mkdir(parents=True, exist_ok=True)
            with contextlib.closing(sqlite3.connect(str(common.get_catalog_db_path(legacy_dir)))) as conn:
                with conn:
                    conn.executescript(
                        """
                        CREATE TABLE subsystems (id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT, folder_name TEXT, enabled INTEGER);
                        INSERT INTO subsystems VALUES (1, 'part1_bo234', 'Bộ 2.3.4 điểm', '01_Bo_2_3_4_Diem', 1);
                        CREATE TABLE catalog_records (
                            record_uid TEXT PRIMARY KEY, subsystem_code TEXT, source_url TEXT, item_code TEXT,
                            manage_no TEXT, doc_no TEXT, title TEXT, spec_summary TEXT, department TEXT,
                            status TEXT, issue_date TEXT, extra_json TEXT, search_text_folded TEXT,
                            raw_page_relpath TEXT, updated_at TEXT NOT NULL
                        );
                        INSERT INTO catalog_records (record_uid, subsystem_code, item_code, title, updated_at)
                        VALUES ('leg_1', 'part1_bo234', 'LEG-1', 'Legacy Item', '2026-12-01T00:00:00Z');
                        CREATE TABLE attachments (att_uid TEXT PRIMARY KEY, subsystem_code TEXT, record_uid TEXT, original_filename TEXT, local_relpath TEXT, file_ext TEXT, file_size INTEGER, sha256 TEXT, source_url TEXT, download_status TEXT NOT NULL, http_status INTEGER, error_message TEXT, downloaded_at TEXT);
                        CREATE TABLE cross_links (link_id INTEGER PRIMARY KEY AUTOINCREMENT, subsystem_code TEXT, record_uid TEXT, link_type TEXT, link_key_norm TEXT, link_key_raw TEXT, target_hint TEXT);
                        """
                    )
            leg_reader = lookup_app.OfflineCatalogReader(legacy_dir)
            leg_st = leg_reader.status()
            self.assertTrue(leg_st["ready"])
            self.assertEqual(leg_st["bom_count"], 0)
            self.assertEqual(leg_st["equipment_count"], 0)
            self.assertEqual(leg_reader.search_bom("anything"), [])
            self.assertEqual(leg_reader.search_equipment("anything"), [])
            leg_det = leg_reader.get_record_detail("leg_1")
            assert leg_det is not None
            self.assertEqual(leg_det["matching_bom"], [])
            self.assertEqual(leg_det["matching_equipment"], [])
            leg_cross = leg_reader.get_cross_links("leg_1")
            self.assertEqual(leg_cross["bom_matches"], [])
            self.assertEqual(leg_cross["equipment_matches"], [])

            # build_update_crawler_args mapping
            inc_args = lookup_app.build_update_crawler_args(incremental=True, storage_dir=root, delay=1.5)
            self.assertIn("--mode", inc_args)
            self.assertIn("update", inc_args)
            self.assertNotIn("--force-redownload-all", inc_args)

            full_args = lookup_app.build_update_crawler_args(incremental=False, storage_dir=root, delay=1.5)
            self.assertIn("--mode", full_args)
            self.assertIn("update", full_args)
            self.assertIn("--force-redownload-all", full_args)

            # Verify OfflineLookupApp default incremental checkbox state = True (skip gracefully if headless)
            cfg_path = Path(tmp) / "temp_ui_config.json"
            common.save_config(
                common.AppConfig(storage_dir=str(legacy_dir), read_dir=str(legacy_dir)),
                cfg_path,
            )
            try:
                app = lookup_app.OfflineLookupApp(config_path=cfg_path)
            except tk.TclError:
                pass
            else:
                try:
                    app.update_idletasks()
                    self.assertTrue(app.incremental_var.get())
                finally:
                    app._on_close()


# ---------------------------------------------------------------------------
# Milestone M4 Tests — part1_bo234_crawler.py
# ---------------------------------------------------------------------------


class TestM4Crawler(unittest.TestCase):
    def test_offline_modes_check_and_reconcile_without_credentials(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # Ensure no env credentials are needed for check/reconcile
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("INTRAMART_COOKIE", None)
                os.environ.pop("INTRAMART_JSESSIONID", None)

                buf_check = io.StringIO()
                with contextlib.redirect_stdout(buf_check):
                    rc_check = crawler_mod.main(
                        ["--mode", "check", "--storage-dir", tmp, "--min-free-gb", "0"]
                    )
                self.assertEqual(rc_check, crawler_mod.EXIT_OK)
                check_json = json.loads(buf_check.getvalue())
                self.assertEqual(check_json["mode"], "check")
                self.assertIn("drives", check_json)
                self.assertGreater(check_json["estimated_bytes"], 0)
                self.assertTrue(common.get_catalog_db_path(tmp).is_file())

                exporter.upsert_part1_records(
                    tmp,
                    [
                        {
                            "item_code": "CHK-01",
                            "title": "Kiểm tra ngoại tuyến",
                            "attachments": [
                                {
                                    "original_filename": "ok.txt",
                                    "source_url": "http://192.168.40.23/TLCTSX/ok.txt",
                                    "content_bytes": b"hello",
                                }
                            ],
                        }
                    ],
                )

                buf_rec = io.StringIO()
                with contextlib.redirect_stdout(buf_rec):
                    rc_rec = crawler_mod.main(["--mode", "reconcile", "--storage-dir", tmp])
                self.assertEqual(rc_rec, crawler_mod.EXIT_OK)
                rec_json = json.loads(buf_rec.getvalue())
                self.assertEqual(rec_json["mode"], "reconcile")
                self.assertEqual(rec_json["fetched_records"], 1)
                self.assertEqual(rec_json["downloaded_files"], 1)
                exports_dir = Path(tmp) / "01_Bo_2_3_4_Diem" / "exports"
                self.assertTrue((exports_dir / "part1_bo234_summary.csv").is_file())
                self.assertTrue((exports_dir / "part1_bo234_summary.xlsx").is_file())
                self.assertTrue((exports_dir / "reconciliation_report.csv").is_file())

                # Verify insufficient disk check returns EXIT_DISK_INSUFFICIENT (2)
                low_usage = os.stat_result if False else shutil._ntuple_diskusage(10**10, 10**10 - 1024, 1024)
                with patch("intramart_common.shutil.disk_usage", return_value=low_usage):
                    buf_low = io.StringIO()
                    with contextlib.redirect_stdout(buf_low):
                        rc_low = crawler_mod.main(
                            ["--mode", "check", "--storage-dir", tmp, "--min-free-gb", "2.0"]
                        )
                    self.assertEqual(rc_low, crawler_mod.EXIT_DISK_INSUFFICIENT)
                    self.assertEqual(json.loads(buf_low.getvalue())["status"], "insufficient_disk")

    def test_build_search_payload_and_encode_attachment_url(self) -> None:
        payload = crawler_mod.build_search_payload(page_number=3, cbo_language="en")
        self.assertEqual(len(payload), 27)
        self.assertEqual(tuple(payload.keys()), crawler_mod.FORM_VM_FIELDS)
        self.assertEqual(payload["cboSrIsNoExcutePlan"], "")
        self.assertEqual(payload["edtPageNumber"], "3")
        self.assertEqual(payload["cboLanguage"], "en")

        with self.assertRaises(ValueError):
            crawler_mod.build_search_payload(page_number=0)
        with self.assertRaises(ValueError):
            crawler_mod.build_search_payload(unknown_field="x")

        # Percent-encoding without double-encoding %xx
        raw_url = "http://192.168.40.23/TLCTSX/BanVe/Lịch sử file%20%E3%81%82.pdf"
        encoded = crawler_mod.encode_attachment_url(raw_url)
        self.assertIn("%20", encoded)
        self.assertIn("%E3%81%82", encoded)
        self.assertNotIn("%2520", encoded)
        self.assertNotIn("%25E3", encoded)
        self.assertNotIn(" ", encoded)
        self.assertEqual(crawler_mod.encode_attachment_url(encoded), encoded)

    def test_parse_search_page_realistic_fixture(self) -> None:
        html = _build_realistic_search_html(
            current_page=2, total_pages=5, expected_count=42, include_legacy_popup=True
        )
        with self.assertLogs(crawler_mod.logger, level="WARNING") as logs:
            parsed = crawler_mod.parse_search_page(html)

        self.assertTrue(any("UploadServlet?action=5041" in msg for msg in logs.output))
        self.assertEqual(parsed["current_page"], 2)
        self.assertEqual(parsed["total_pages"], 5)
        self.assertEqual(parsed["expected_count"], 42)
        self.assertEqual(len(parsed["records"]), 2)

        r1, r2 = parsed["records"]
        self.assertEqual(r1["item_code"], "MTR-234-Đ01")
        self.assertEqual(r1["manage_no"], "RTR-7788")
        self.assertEqual(r1["department"], "Phòng Kỹ Thuật Điện")
        self.assertEqual(r1["status"], "Có")
        self.assertIn("Comi: C-12", r1["spec_summary"])
        self.assertIn("Dây đồng: 0.45mm", r1["spec_summary"])
        self.assertEqual(len(r1["attachments"]), 3)
        self.assertEqual(
            [a["target_hint"] for a in r1["attachments"]],
            ["part1_bo234", "part3_banve", "part2_cpline"],
        )
        # Ensure attachment URLs are safely encoded
        for att in r1["attachments"]:
            self.assertNotIn(" ", att["source_url"])
            self.assertTrue(att["source_url"].startswith("http://192.168.40.23/TLCTSX/"))

        self.assertEqual(r2["item_code"], "MTR-234-Đ02")
        self.assertEqual(len(r2["attachments"]), 1)

    def test_delay_clamping_and_crawl_state_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            crawler = crawler_mod.Part1Crawler(
                storage_dir=tmp, delay=0.1, allow_zero_delay_for_test=False
            )
            self.assertEqual(crawler.delay, crawler_mod.MIN_DELAY_SECONDS)
            self.assertEqual(crawler.max_workers, 1)

            state_path = Path(tmp) / "crawl_state.json"
            state = crawler_mod.CrawlState(
                run_id="run_rt_1",
                started_at="2026-12-07T00:00:00Z",
                status="paused_session_expired",
                expected_count=10,
                estimated_bytes=20480,
                current_page=1,
                total_pages=2,
                completed_scopes=["scan_pages"],
                completed_record_uids=["u1"],
                pending_items=[{"att_uid": "a1", "source_url": "http://192.168.40.23/TLCTSX/x.pdf"}],
                url_cache={"http://192.168.40.23/TLCTSX/x.pdf": "01_Bo_2_3_4_Diem/files/r1/x.pdf"},
                last_error="Session expired",
            )
            crawler_mod.save_crawl_state(state, state_path)
            raw_json = json.loads(state_path.read_text(encoding="utf-8"))
            for secret_key in ("cookie", "jsessionid", "password"):
                self.assertNotIn(secret_key, raw_json)

            # Inject top-level & nested secret keys -> load_crawl_state must strip them
            raw_json["jsessionid"] = "SECRET_TOP"
            raw_json["pending_items"][0]["cookie"] = "SECRET_NESTED"
            state_path.write_text(json.dumps(raw_json, ensure_ascii=False), encoding="utf-8")

            loaded = crawler_mod.load_crawl_state(state_path)
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertEqual(loaded.run_id, "run_rt_1")
            self.assertEqual(loaded.status, "paused_session_expired")
            self.assertEqual(loaded.expected_count, 10)
            self.assertEqual(loaded.url_cache, state.url_cache)
            self.assertNotIn("cookie", loaded.pending_items[0])

    def test_scan_pages_url_dedup_hardlink_and_copy_fallback(self) -> None:
        xlsx_bytes = _make_xlsx_bytes(
            [["STT", "Mã Bộ", "Loại SP"], [1, "MTR-A", "DC"], [2, "MTR-B", "AC"]]
        )
        shared_url = "http://192.168.40.23/TLCTSX/Shared/Common Spec.pdf"
        html_shared = f"""<!DOCTYPE html><html><body>
        <span id="spanTotalPage">1</span>
        <table id="tblList">
          <tr name="list_item"><td><table><tr>
            <td>1</td><td><span class="toggle-text"><font>MTR-A</font></span></td>
            <td>DC</td><td>P1</td><td>C1</td><td>Bộ</td><td>KT</td><td>Có</td><td>KH1</td><td></td>
          </tr></table></td></tr>
          <tr name="item" class="item-row"><td>
            <table class="tblItem"><tr><th colspan="2">1. Lai lịch</th></tr>
              <tr><td>Doc A</td><td><a href="{shared_url}" title="Common Spec.pdf">DOC-A</a></td></tr>
            </table>
          </td></tr>
          <tr name="list_item"><td><table><tr>
            <td>2</td><td><span class="toggle-text"><font>MTR-B</font></span></td>
            <td>AC</td><td>P2</td><td>C2</td><td>Bộ</td><td>KT</td><td>Có</td><td>KH2</td><td></td>
          </tr></table></td></tr>
          <tr name="item" class="item-row"><td>
            <table class="tblItem"><tr><th colspan="2">1. Lai lịch</th></tr>
              <tr><td>Doc B</td><td><a href="{shared_url}" title="Common Spec.pdf">DOC-B</a></td></tr>
            </table>
          </td></tr>
        </table></body></html>"""

        shared_payload = b"%PDF-1.4\nSHARED_CONTENT_12345"

        def _handler(method: str, url: str, kwargs: Dict[str, Any]) -> _FakeResponse:
            if method == "POST" and "action=5050" in url:
                return _FakeResponse(
                    200,
                    content=xlsx_bytes,
                    headers={"Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"},
                )
            if method == "POST" and "action=5040" in url:
                return _FakeResponse(200, text=html_shared, headers={"Content-Type": "text/html"})
            if method == "HEAD":
                return _FakeResponse(200, headers={"Content-Length": "4096"})
            if method == "GET":
                return _FakeResponse(200, content=shared_payload, headers={"Content-Type": "application/pdf"})
            return _FakeResponse(404)

        with tempfile.TemporaryDirectory() as tmp:
            fake_sess = _FakeSession(_handler)
            crawler = crawler_mod.Part1Crawler(
                storage_dir=tmp,
                delay=0.0,
                session=fake_sess,  # type: ignore[arg-type]
                file_session=fake_sess,  # type: ignore[arg-type]
                min_free_gb=0.0,
                allow_zero_delay_for_test=True,
            )

            # 1. Mocked scan-pages populates expected_count & estimated_bytes
            scan_res = crawler.run(mode="scan-pages", run_id="scan_test_1")
            self.assertEqual(scan_res["exit_code"], crawler_mod.EXIT_OK)
            self.assertEqual(scan_res["expected_count"], 2)
            self.assertGreater(scan_res["estimated_bytes"], 0)

            ws = exporter.ensure_part1_workspace(tmp)
            st_loaded = crawler_mod.load_crawl_state(ws["logs"] / "crawl_state.json")
            assert st_loaded is not None
            self.assertEqual(st_loaded.expected_count, 2)
            self.assertGreater(st_loaded.estimated_bytes, 0)

            with contextlib.closing(sqlite3.connect(str(ws["db_path"]))) as conn:
                conn.row_factory = sqlite3.Row
                run_row = conn.execute(
                    "SELECT * FROM crawl_runs WHERE run_id = ?", ("scan_test_1",)
                ).fetchone()
                self.assertIsNotNone(run_row)
                self.assertEqual(run_row["expected_count"], 2)
                self.assertGreater(run_row["estimated_bytes"], 0)

            # 2. Resume downloads shared URL only ONCE (1 GET for 2 records)
            fake_sess.calls.clear()
            dl_res = crawler.run(mode="resume", run_id="crawl_test_1")
            self.assertEqual(dl_res["exit_code"], crawler_mod.EXIT_OK)
            get_calls = [c for c in fake_sess.calls if c[0] == "GET"]
            self.assertEqual(len(get_calls), 1)
            self.assertEqual(dl_res["downloaded_files"], 2)

            reader = lookup_app.OfflineCatalogReader(tmp)
            recs = reader.search_records()
            self.assertEqual(len(recs), 2)
            for rec in recs:
                atts = reader.get_record_attachments(rec["record_uid"])
                self.assertEqual(len(atts), 1)
                self.assertTrue(atts[0]["file_exists"])
                self.assertEqual(Path(atts[0]["abs_path"]).read_bytes(), shared_payload)

        # 3. Verify shutil.copy2 fallback when os.link raises OSError
        with tempfile.TemporaryDirectory() as tmp2:
            fake_sess2 = _FakeSession(_handler)
            crawler2 = crawler_mod.Part1Crawler(
                storage_dir=tmp2,
                delay=0.0,
                session=fake_sess2,  # type: ignore[arg-type]
                file_session=fake_sess2,  # type: ignore[arg-type]
                min_free_gb=0.0,
                allow_zero_delay_for_test=True,
            )
            with patch.object(crawler_mod.os, "link", side_effect=OSError("cross-device link")):
                res_copy = crawler2.run(mode="crawl", run_id="crawl_copy_fallback")
            self.assertEqual(res_copy["exit_code"], crawler_mod.EXIT_OK)
            self.assertEqual(res_copy["downloaded_files"], 2)
            self.assertEqual(len([c for c in fake_sess2.calls if c[0] == "GET"]), 1)

    def test_session_expiry_pause_resume_and_per_item_error_isolation(self) -> None:
        xlsx_bytes = _make_xlsx_bytes([["STT", "Code"], [1, "ITEM-1"]])
        html_two_atts = """<!DOCTYPE html><html><body>
        <span id="spanTotalPage">1</span>
        <table id="tblList">
          <tr name="list_item"><td><table><tr>
            <td>1</td><td><span class="toggle-text"><font>ITEM-1</font></span></td>
            <td>DC</td><td>P1</td><td>C1</td><td>Bộ</td><td>KT</td><td>Có</td><td>KH</td><td></td>
          </tr></table></td></tr>
          <tr name="item" class="item-row"><td>
            <table class="tblItem"><tr><th colspan="2">1. Lai lịch</th></tr>
              <tr><td>A1</td><td><a href="http://192.168.40.23/TLCTSX/f1_404.pdf" title="f1_404.pdf">D1</a></td></tr>
              <tr><td>A2</td><td><a href="http://192.168.40.23/TLCTSX/f2_500.pdf" title="f2_500.pdf">D2</a></td></tr>
              <tr><td>A3</td><td><a href="http://192.168.40.23/TLCTSX/f3_ok.pdf" title="f3_ok.pdf">D3</a></td></tr>
            </table>
          </td></tr>
        </table></body></html>"""

        phase = {"expired": True}

        def _handler(method: str, url: str, kwargs: Dict[str, Any]) -> _FakeResponse:
            if method == "POST" and "action=5050" in url:
                return _FakeResponse(200, content=xlsx_bytes)
            if method == "POST" and "action=5040" in url:
                return _FakeResponse(200, text=html_two_atts, headers={"Content-Type": "text/html"})
            if method == "HEAD":
                return _FakeResponse(200, headers={"Content-Length": "1024"})
            if method == "GET":
                if "f1_404.pdf" in url:
                    return _FakeResponse(404, text="Not Found")
                if "f2_500.pdf" in url:
                    if phase["expired"]:
                        return _FakeResponse(401, text="Unauthorized")
                    return _FakeResponse(500, text="Server Error")
                if "f3_ok.pdf" in url:
                    return _FakeResponse(200, content=b"%PDF-1.4\nOK_CONTENT", headers={"Content-Type": "application/pdf"})
            return _FakeResponse(404)

        with tempfile.TemporaryDirectory() as tmp:
            fake_sess = _FakeSession(_handler)
            crawler = crawler_mod.Part1Crawler(
                storage_dir=tmp,
                delay=0.0,
                session=fake_sess,  # type: ignore[arg-type]
                file_session=fake_sess,  # type: ignore[arg-type]
                min_free_gb=0.0,
                allow_zero_delay_for_test=True,
            )

            # Run 1: hits 404 on f1 (continues), then 401 on f2 -> pauses cleanly with exit_code=3
            res1 = crawler.run(mode="crawl", run_id="run_pause_test")
            self.assertEqual(res1["exit_code"], crawler_mod.EXIT_SESSION_EXPIRED)
            self.assertEqual(res1["status"], "paused_session_expired")

            ws = exporter.ensure_part1_workspace(tmp)
            st1 = crawler_mod.load_crawl_state(ws["logs"] / "crawl_state.json")
            assert st1 is not None
            self.assertEqual(st1.status, "paused_session_expired")

            # Run 2: refresh session, resume -> retries f1 (404) & f2 (500), succeeds on f3
            phase["expired"] = False
            res2 = crawler.run(mode="resume")
            self.assertEqual(res2["exit_code"], crawler_mod.EXIT_OK)
            self.assertEqual(res2["status"], "completed_with_errors")
            self.assertEqual(res2["downloaded_files"], 1)
            self.assertEqual(res2["failed_files"], 2)

            # Verify per-item error isolation in SQLite & reconciliation_report.csv
            with contextlib.closing(sqlite3.connect(str(ws["db_path"]))) as conn:
                conn.row_factory = sqlite3.Row
                statuses = {
                    r["original_filename"]: (r["download_status"], r["http_status"])
                    for r in conn.execute("SELECT original_filename, download_status, http_status FROM attachments").fetchall()
                }
                self.assertEqual(statuses["f1_404.pdf"], ("failed", 404))
                self.assertEqual(statuses["f2_500.pdf"], ("failed", 500))
                self.assertEqual(statuses["f3_ok.pdf"], ("ok", 200))

            recon_csv = Path(res2["exports"]["reconciliation_csv_path"])
            with recon_csv.open("r", encoding="utf-8-sig", newline="") as fh:
                recon_rows = list(csv.DictReader(fh))
            err_items = {r["original_filename"]: r["http_status"] for r in recon_rows if r["row_kind"] == "ERROR_ITEM"}
            self.assertEqual(err_items, {"f1_404.pdf": "404", "f2_500.pdf": "500"})

    def test_attachment_host_routing_html_not_misclassified_and_response_closed(self) -> None:
        xlsx_bytes = _make_xlsx_bytes([["STT", "Code"], [1, "ITEM-HOST"]])
        html_page = """<!DOCTYPE html><html><body>
        <span id="spanTotalPage">1</span>
        <table id="tblList">
          <tr name="list_item"><td><table><tr>
            <td>1</td><td><span class="toggle-text"><font>ITEM-HOST</font></span></td>
            <td>DC</td><td>P1</td><td>C1</td><td>Bộ</td><td>KT</td><td>Có</td><td>KH</td><td></td>
          </tr></table></td></tr>
          <tr name="item" class="item-row"><td>
            <table class="tblItem"><tr><th colspan="2">1. Lai lịch</th></tr>
              <tr><td>Manual HTML</td><td><a href="http://192.168.40.23/TLCTSX/manual.html" title="manual.html">MAN-1</a></td></tr>
              <tr><td>Non-200</td><td><a href="http://192.168.40.23/TLCTSX/missing_404.pdf" title="missing_404.pdf">MISS-1</a></td></tr>
              <tr><td>Intramart Link</td><td><a href="http://vdm-intramart/imart/UploadServlet?action=5041&amp;id=7" title="im_doc.pdf">IM-1</a></td></tr>
            </table>
          </td></tr>
        </table></body></html>"""

        html_att_bytes = b"<html><body><h1>Manual</h1><p>Please login locally on device UI.</p></body></html>"
        opened_responses: List[Tuple[str, _FakeResponse]] = []

        def _main_handler(method: str, url: str, kwargs: Dict[str, Any]) -> _FakeResponse:
            if method == "POST" and "action=5050" in url:
                return _FakeResponse(200, content=xlsx_bytes)
            if method == "POST" and "action=5040" in url:
                return _FakeResponse(200, text=html_page, headers={"Content-Type": "text/html"})
            if method == "GET" and "vdm-intramart" in url:
                r = _FakeResponse(
                    200,
                    text="<html><body><form action='j_security_check'>Please login</form></body></html>",
                    headers={"Content-Type": "text/html"},
                )
                opened_responses.append(("main", r))
                return r
            return _FakeResponse(404)

        def _file_handler(method: str, url: str, kwargs: Dict[str, Any]) -> _FakeResponse:
            if method == "HEAD":
                return _FakeResponse(200, headers={"Content-Length": "512"})
            if method == "GET":
                if "manual.html" in url:
                    r = _FakeResponse(
                        200,
                        content=html_att_bytes,
                        headers={"Content-Type": "text/html; charset=utf-8"},
                    )
                    opened_responses.append(("file_manual", r))
                    return r
                if "missing_404.pdf" in url:
                    r = _FakeResponse(404, text="Not Found")
                    opened_responses.append(("file_404", r))
                    return r
            return _FakeResponse(404)

        with tempfile.TemporaryDirectory() as tmp:
            main_sess = _FakeSession(_main_handler)
            file_sess = _FakeSession(_file_handler)
            crawler = crawler_mod.Part1Crawler(
                storage_dir=tmp,
                delay=0.0,
                session=main_sess,  # type: ignore[arg-type]
                file_session=file_sess,  # type: ignore[arg-type]
                min_free_gb=0.0,
                allow_zero_delay_for_test=True,
            )

            # Crawl hits: manual.html (200 text/html with "login" on 192.168.40.23 -> OK via file_sess),
            # missing_404.pdf (404 early continue -> closed), and vdm-intramart link (routed via main_sess -> paused_session_expired & closed)
            res = crawler.run(mode="crawl", run_id="run_host_routing")
            self.assertEqual(res["exit_code"], crawler_mod.EXIT_SESSION_EXPIRED)
            self.assertEqual(res["status"], "paused_session_expired")
            self.assertEqual(res["downloaded_files"], 1)

            main_get_urls = [u for m, u, _ in main_sess.calls if m == "GET"]
            file_get_urls = [u for m, u, _ in file_sess.calls if m == "GET"]
            self.assertTrue(any("vdm-intramart" in u for u in main_get_urls))
            self.assertFalse(any("192.168.40.23" in u for u in main_get_urls))
            self.assertTrue(any("manual.html" in u for u in file_get_urls))
            self.assertFalse(any("vdm-intramart" in u for u in file_get_urls))

            # All streamed responses (including early-exit 404 and paused login HTML) must be closed
            self.assertEqual(len(opened_responses), 3)
            for label, resp_obj in opened_responses:
                self.assertTrue(resp_obj.closed, msg=f"Response not closed for {label}")

            # Verify manual.html was saved cleanly on disk despite containing "login"
            reader = lookup_app.OfflineCatalogReader(tmp)
            recs = reader.search_records()
            self.assertEqual(len(recs), 1)
            atts = reader.get_record_attachments(recs[0]["record_uid"])
            by_name = {a["original_filename"]: a for a in atts}
            self.assertEqual(by_name["manual.html"]["download_status"], "ok")
            self.assertTrue(by_name["manual.html"]["file_exists"])
            self.assertEqual(Path(by_name["manual.html"]["abs_path"]).read_bytes(), html_att_bytes)

    def test_parse_search_page_distinct_uids_for_shared_item_product_customer(self) -> None:
        html_dup_keys = """<!DOCTYPE html><html><body>
        <span id="spanTotalPage">1</span>
        <table id="tblList">
          <tr name="list_item"><td><table><tr>
            <td>1</td>
            <td><span class="toggle-text"><font>SHARED-ITEM-01</font></span></td>
            <td>Motor DC</td>
            <td>PLT-A</td>
            <td>CTN-A</td>
            <td>Bộ A</td>
            <td>Phòng KT 1</td>
            <td>Có</td>
            <td>Customer X</td>
            <td></td>
          </tr></table></td></tr>
          <tr name="item" class="item-row"><td>
            <div class="info-container"></div>
          </td></tr>
          <tr name="list_item"><td><table><tr>
            <td>2</td>
            <td><span class="toggle-text"><font>SHARED-ITEM-01</font></span></td>
            <td>Motor DC</td>
            <td>PLT-B</td>
            <td>CTN-B</td>
            <td>Bộ B</td>
            <td>Phòng KT 2</td>
            <td>Không</td>
            <td>Customer X</td>
            <td></td>
          </tr></table></td></tr>
          <tr name="item" class="item-row"><td>
            <div class="info-container"></div>
          </td></tr>
        </table></body></html>"""

        parsed = crawler_mod.parse_search_page(html_dup_keys)
        self.assertEqual(len(parsed["records"]), 2)
        r1, r2 = parsed["records"]
        self.assertEqual(r1["manage_no"], "")
        self.assertEqual(r1["doc_no"], "")
        self.assertEqual(r2["manage_no"], "")
        self.assertEqual(r2["doc_no"], "")
        self.assertEqual(r1["title"], r2["title"])
        self.assertNotEqual(r1["record_uid"], r2["record_uid"])

        with tempfile.TemporaryDirectory() as tmp:
            stats = exporter.upsert_part1_records(tmp, parsed["records"])
            self.assertEqual(stats.records_upserted, 2)
            reader = lookup_app.OfflineCatalogReader(tmp)
            stored = reader.search_records()
            self.assertEqual(len(stored), 2)
            self.assertEqual({r["department"] for r in stored}, {"Phòng KT 1", "Phòng KT 2"})
            self.assertEqual({r["status"] for r in stored}, {"Có", "Không"})

    def test_parse_bom_page_js_raw_and_html_table_fallback(self) -> None:
        # 1. JS `let raw = [...]` with commas inside CO.,LTD., semicolons, newlines, unquoted JS keys
        bom_js_html = """<!DOCTYPE html><html><body>
        <script>
        let raw = [
          {
            Model: "MDL-X1",
            Passcode: "MTR-001",
            PartNo: "PN-001",
            PasscodeDescription: "Motor A; DC 12V\\nLine2",
            CompCode: "COMP-A",
            CompCodeDescription: "Rotor, Shaft",
            CustomerCode: "CUST-1",
            CustomerName: "ABC PRECISION CO.,LTD.",
            PmCode: "1"
          },
          {
            Model: "MDL-X2",
            Passcode: "MTR-002",
            PartNo: "PN-002",
            PasscodeDescription: "Motor B",
            CompCode: "COMP-B",
            CompCodeDescription: "Stator",
            CustomerCode: "CUST-2",
            CustomerName: "XYZ CORP., CO.,LTD.",
            PmCode: "2"
          }
        ];
        </script>
        </body></html>"""
        parsed_js = crawler_mod.parse_bom_page(bom_js_html)
        self.assertEqual(len(parsed_js), 2)
        self.assertEqual(parsed_js[0]["model"], "MDL-X1")
        self.assertEqual(parsed_js[0]["mtr_code"], "MTR-001")
        self.assertEqual(parsed_js[0]["customer_name"], "ABC PRECISION CO.,LTD.")
        self.assertIn("Motor A; DC 12V", parsed_js[0]["mtr_desc"])
        self.assertEqual(parsed_js[1]["customer_name"], "XYZ CORP., CO.,LTD.")

        # 2. Fallback to #list_table when `let raw` is missing
        bom_tbl_html = """<!DOCTYPE html><html><body>
        <table id="list_table">
          <tr>
            <th>STT</th><th>Model</th><th>Passcode</th><th>PartNo</th>
            <th>PasscodeDescription</th><th>CompCode</th><th>CompCodeDescription</th>
            <th>CustomerCode</th><th>CustomerName</th><th>PmCode</th>
          </tr>
          <tr>
            <td>1</td><td>MDL-TBL</td><td>MTR-TBL</td><td>PN-TBL</td>
            <td>Mô tả TBL</td><td>CMP-TBL</td><td>Linh kiện TBL</td>
            <td>C-TBL</td><td>KHÁCH HÀNG CO.,LTD.</td><td>3</td>
          </tr>
        </table></body></html>"""
        parsed_tbl = crawler_mod.parse_bom_page(bom_tbl_html)
        self.assertEqual(len(parsed_tbl), 1)
        self.assertEqual(parsed_tbl[0]["model"], "MDL-TBL")
        self.assertEqual(parsed_tbl[0]["mtr_code"], "MTR-TBL")
        self.assertEqual(parsed_tbl[0]["comp_code"], "CMP-TBL")
        self.assertEqual(parsed_tbl[0]["customer_name"], "KHÁCH HÀNG CO.,LTD.")

    def test_parse_equipment_page_btnedit_and_td_fallback(self) -> None:
        equip_html = """<!DOCTYPE html><html><body>
        <input type="hidden" name="edtPageNumber" value="2" />
        <span id="spanTotalPage">5</span>
        <span id="spanTotalRow">99</span>
        <table id="list_table">
          <tr>
            <th>STT</th><th>ProcessCode</th><th>ProcessName</th>
            <th>DeviceName</th><th>DeviceCode</th><th>Note</th><th>Action</th>
          </tr>
          <tr>
            <td>21</td><td>PROC-A</td><td>Cắt dây</td><td>Máy cắt 1</td><td>DEV-01</td><td>Note A</td>
            <td>
              <a class="btnEdit"
                 data-id="1001"
                 data-processcode="PROC-A"
                 data-processname="Cắt dây"
                 data-devicename="Máy cắt 1"
                 data-devicecode="DEV-01"
                 data-note="Note A"
                 data-quantity="4">Edit</a>
            </td>
          </tr>
          <tr>
            <td>22</td><td>PROC-B</td><td>Hàn chì</td><td>Máy hàn 2</td><td>DEV-02</td><td>Note B</td>
            <td><span>NoBtn</span></td>
          </tr>
        </table>
        </body></html>"""
        parsed = crawler_mod.parse_equipment_page(equip_html)
        self.assertEqual(parsed["current_page"], 2)
        self.assertEqual(parsed["total_pages"], 5)
        self.assertEqual(parsed["expected_count"], 99)
        self.assertEqual(len(parsed["items"]), 2)

        it1, it2 = parsed["items"]
        self.assertEqual(it1["equip_id"], "1001")
        self.assertEqual(it1["process_code"], "PROC-A")
        self.assertEqual(it1["device_code"], "DEV-01")
        self.assertEqual(it1["quantity"], "4")

        # Row 2 falls back cleanly to <td> cell text
        self.assertEqual(it2["process_code"], "PROC-B")
        self.assertEqual(it2["process_name"], "Hàn chì")
        self.assertEqual(it2["device_name"], "Máy hàn 2")
        self.assertEqual(it2["device_code"], "DEV-02")
        self.assertEqual(it2["note"], "Note B")

    def test_crawl_with_bom_paginated_equipment_and_resume(self) -> None:
        xlsx_bytes = _make_xlsx_bytes([["STT", "Code"], [1, "MTR-FULL-01"]])
        part1_html = """<!DOCTYPE html><html><body>
        <span id="spanTotalPage">1</span>
        <table id="tblList">
          <tr name="list_item"><td><table><tr>
            <td>1</td><td><span class="toggle-text"><font>MTR-FULL-01</font></span></td>
            <td>PROC-EQ</td><td>P1</td><td>C1</td><td>Bộ</td><td>KT</td><td>Có</td><td>KH</td><td></td>
          </tr></table></td></tr>
          <tr name="item" class="item-row"><td>
            <table class="tblItem"><tr><th colspan="2">1. Lai lịch</th></tr>
              <tr><td>Doc</td><td><a href="http://192.168.40.23/TLCTSX/full1.pdf" title="full1.pdf">DOC-F1</a></td></tr>
            </table>
          </td></tr>
        </table></body></html>"""

        bom_html = """<!DOCTYPE html><html><body><script>
        let raw = [{"Model":"MDL-F1","Passcode":"MTR-FULL-01","PartNo":"PN-1","PasscodeDescription":"Motor Full","CompCode":"CMP-F1","CompCodeDescription":"Coil","CustomerCode":"C1","CustomerName":"NIDEC CO.,LTD.","PmCode":"1"}];
        </script></body></html>"""

        equip_p1 = """<!DOCTYPE html><html><body>
        <input type="hidden" name="edtPageNumber" value="1" />
        <span id="spanTotalPage">2</span><span id="spanTotalRow">2</span>
        <table id="list_table"><tr>
          <td>1</td><td>PROC-EQ</td><td>Lắp ráp</td><td>Máy A</td><td>DEV-A</td><td>Ghi chú A</td>
          <td><a class="btnEdit" data-id="E1" data-processcode="PROC-EQ" data-processname="Lắp ráp" data-devicename="Máy A" data-devicecode="DEV-A" data-note="Ghi chú A" data-quantity="1">Edit</a></td>
        </tr></table></body></html>"""

        equip_p2 = """<!DOCTYPE html><html><body>
        <input type="hidden" name="edtPageNumber" value="2" />
        <span id="spanTotalPage">2</span><span id="spanTotalRow">2</span>
        <table id="list_table"><tr>
          <td>2</td><td>PROC-EQ</td><td>Kiểm tra</td><td>Máy B</td><td>DEV-B</td><td>Ghi chú B</td>
          <td><a class="btnEdit" data-id="E2" data-processcode="PROC-EQ" data-processname="Kiểm tra" data-devicename="Máy B" data-devicecode="DEV-B" data-note="Ghi chú B" data-quantity="2">Edit</a></td>
        </tr></table></body></html>"""

        state_ctrl = {"expire_equip_p2": True}

        def _handler(method: str, url: str, kwargs: Dict[str, Any]) -> _FakeResponse:
            if method == "POST" and "action=5050" in url:
                return _FakeResponse(200, content=xlsx_bytes)
            if method == "POST" and "action=5040" in url:
                return _FakeResponse(200, text=part1_html, headers={"Content-Type": "text/html"})
            if method == "POST" and "action=5245" in url:
                return _FakeResponse(200, text=bom_html, headers={"Content-Type": "text/html"})
            if method == "POST" and "action=5246" in url:
                pg = int((kwargs.get("data") or {}).get("edtPageNumber", "1"))
                if pg == 2 and state_ctrl["expire_equip_p2"]:
                    return _FakeResponse(401, text="Unauthorized")
                return _FakeResponse(
                    200,
                    text=equip_p1 if pg == 1 else equip_p2,
                    headers={"Content-Type": "text/html"},
                )
            if method == "HEAD":
                return _FakeResponse(200, headers={"Content-Length": "100"})
            if method == "GET" and "full1.pdf" in url:
                return _FakeResponse(
                    200,
                    content=b"%PDF-1.4 FULL",
                    headers={"Content-Type": "application/pdf", "ETag": '"f1"'},
                )
            return _FakeResponse(404)

        with tempfile.TemporaryDirectory() as tmp:
            fake_sess = _FakeSession(_handler)
            crawler = crawler_mod.Part1Crawler(
                storage_dir=tmp,
                delay=0.0,
                session=fake_sess,  # type: ignore[arg-type]
                file_session=fake_sess,  # type: ignore[arg-type]
                min_free_gb=0.0,
                allow_zero_delay_for_test=True,
            )

            # Run 1: completes Part 1 + BOM + Equipment page 1, pauses on Equipment page 2 (401)
            r1 = crawler.run(mode="crawl", run_id="run_bom_eq_1")
            self.assertEqual(r1["exit_code"], crawler_mod.EXIT_SESSION_EXPIRED)
            self.assertEqual(r1["status"], "paused_session_expired")

            ws = exporter.ensure_part1_workspace(tmp)
            st1 = crawler_mod.load_crawl_state(ws["logs"] / "crawl_state.json")
            assert st1 is not None
            self.assertTrue(st1.bom_completed)
            self.assertEqual(st1.equip_current_page, 1)
            self.assertEqual(st1.equip_total_pages, 2)

            # Run 2: resume continues directly from equip_current_page + 1 (page 2) without re-posting BOM or equip page 1
            fake_sess.calls.clear()
            state_ctrl["expire_equip_p2"] = False
            r2 = crawler.run(mode="resume")
            self.assertEqual(r2["exit_code"], crawler_mod.EXIT_OK)
            self.assertEqual(r2["status"], "completed")
            self.assertEqual(r2["bom_count"], 1)
            self.assertEqual(r2["equipment_count"], 2)

            post_urls = [(u, (kw.get("data") or {}).get("edtPageNumber")) for m, u, kw in fake_sess.calls if m == "POST"]
            self.assertFalse(any("action=5245" in u for u, _ in post_urls))
            equip_posts = [(u, pg) for u, pg in post_urls if "action=5246" in u]
            self.assertEqual(len(equip_posts), 1)
            self.assertEqual(equip_posts[0][1], "2")

    def test_incremental_update_head_skip_change_replication_405_and_force_redownload(self) -> None:
        xlsx_bytes = _make_xlsx_bytes([["STT", "Code"], [1, "INC-1"], [2, "INC-2"]])
        shared_url = "http://192.168.40.23/TLCTSX/shared_inc.pdf"
        solo_url = "http://192.168.40.23/TLCTSX/solo_405.pdf"
        html_page = f"""<!DOCTYPE html><html><body>
        <span id="spanTotalPage">1</span>
        <table id="tblList">
          <tr name="list_item"><td><table><tr>
            <td>1</td><td><span class="toggle-text"><font>INC-1</font></span></td>
            <td>DC</td><td>P1</td><td>C1</td><td>Bộ</td><td>KT</td><td>Có</td><td>KH</td><td></td>
          </tr></table></td></tr>
          <tr name="item" class="item-row"><td>
            <table class="tblItem"><tr><th colspan="2">1. Lai lịch</th></tr>
              <tr><td>S1</td><td><a href="{shared_url}" title="shared_inc.pdf">S1</a></td></tr>
              <tr><td>Solo</td><td><a href="{solo_url}" title="solo_405.pdf">SOLO</a></td></tr>
            </table>
          </td></tr>
          <tr name="list_item"><td><table><tr>
            <td>2</td><td><span class="toggle-text"><font>INC-2</font></span></td>
            <td>AC</td><td>P2</td><td>C2</td><td>Bộ</td><td>KT</td><td>Có</td><td>KH</td><td></td>
          </tr></table></td></tr>
          <tr name="item" class="item-row"><td>
            <table class="tblItem"><tr><th colspan="2">1. Lai lịch</th></tr>
              <tr><td>S2</td><td><a href="{shared_url}" title="shared_inc.pdf">S2</a></td></tr>
            </table>
          </td></tr>
        </table></body></html>"""

        server_state = {
            "shared_bytes": b"%PDF-1.4 SHARED_V1",
            "shared_etag": '"etag-v1"',
            "shared_lm": "Mon, 01 Dec 2026 00:00:00 GMT",
            "head_405_solo": False,
        }

        def _handler(method: str, url: str, kwargs: Dict[str, Any]) -> _FakeResponse:
            if method == "POST" and "action=5050" in url:
                return _FakeResponse(200, content=xlsx_bytes)
            if method == "POST" and "action=5040" in url:
                return _FakeResponse(200, text=html_page, headers={"Content-Type": "text/html"})
            if method == "HEAD":
                if "shared_inc.pdf" in url:
                    return _FakeResponse(
                        200,
                        headers={
                            "Content-Length": str(len(server_state["shared_bytes"])),
                            "ETag": server_state["shared_etag"],
                            "Last-Modified": server_state["shared_lm"],
                        },
                    )
                if "solo_405.pdf" in url:
                    if server_state["head_405_solo"]:
                        return _FakeResponse(405, text="Method Not Allowed")
                    return _FakeResponse(
                        200,
                        headers={
                            "Content-Length": str(len(b"%PDF-1.4 SOLO")),
                            "ETag": '"solo-v1"',
                            "Last-Modified": "Mon, 01 Dec 2026 00:00:00 GMT",
                        },
                    )
            if method == "GET":
                if "shared_inc.pdf" in url:
                    return _FakeResponse(
                        200,
                        content=server_state["shared_bytes"],
                        headers={
                            "Content-Type": "application/pdf",
                            "ETag": server_state["shared_etag"],
                            "Last-Modified": server_state["shared_lm"],
                        },
                    )
                if "solo_405.pdf" in url:
                    return _FakeResponse(
                        200,
                        content=b"%PDF-1.4 SOLO",
                        headers={
                            "Content-Type": "application/pdf",
                            "ETag": '"solo-v1"',
                            "Last-Modified": "Mon, 01 Dec 2026 00:00:00 GMT",
                        },
                    )
            return _FakeResponse(404)

        with tempfile.TemporaryDirectory() as tmp:
            fake_sess = _FakeSession(_handler)
            crawler = crawler_mod.Part1Crawler(
                storage_dir=tmp,
                delay=0.0,
                session=fake_sess,  # type: ignore[arg-type]
                file_session=fake_sess,  # type: ignore[arg-type]
                min_free_gb=0.0,
                incremental=True,
                allow_zero_delay_for_test=True,
            )

            # 1. Initial crawl downloads 2 unique URLs (shared replicated to 2nd record)
            r_init = crawler.run(mode="crawl", skip_bom=True, skip_equip=True, run_id="inc_init")
            self.assertEqual(r_init["exit_code"], crawler_mod.EXIT_OK)
            self.assertEqual(r_init["downloaded_files"], 3)

            # 2. Incremental HEAD update with unchanged ETag/Last-Modified/Content-Length -> 0 GETs!
            fake_sess.calls.clear()
            r_unchanged = crawler.run(
                mode="update", skip_bom=True, skip_equip=True, incremental=True, update_file_mode="check_changed", run_id="inc_unchanged"
            )
            self.assertEqual(r_unchanged["exit_code"], crawler_mod.EXIT_OK)
            self.assertEqual([c for c in fake_sess.calls if c[0] == "GET"], [])
            self.assertEqual(r_unchanged["run_downloaded"], 0)
            self.assertEqual(r_unchanged["skipped_unchanged"], 3)

            # 3. Change ETag + Content-Length on shared_url, and return HEAD 405 on solo_url
            # -> shared_url gets 1 cached HEAD + 1 GET and hardlink/copy replicates to 2nd record; solo_405 is safely skipped
            server_state["shared_bytes"] = b"%PDF-1.4 SHARED_V2_UPDATED_CONTENT"
            server_state["shared_etag"] = '"etag-v2"'
            server_state["head_405_solo"] = True
            fake_sess.calls.clear()

            r_changed = crawler.run(
                mode="update", skip_bom=True, skip_equip=True, incremental=True, update_file_mode="check_changed", run_id="inc_changed"
            )
            self.assertEqual(r_changed["exit_code"], crawler_mod.EXIT_OK)
            head_shared = [u for m, u, _ in fake_sess.calls if m == "HEAD" and "shared_inc.pdf" in u]
            get_calls = [u for m, u, _ in fake_sess.calls if m == "GET"]
            # 1 HEAD during scan_pages + 1 cached HEAD during _download_pending_attachments (or cached) — shared_inc gets 1 GET only!
            self.assertEqual(len([u for u in get_calls if "shared_inc.pdf" in u]), 1)
            self.assertEqual(len([u for u in get_calls if "solo_405.pdf" in u]), 0)
            self.assertEqual(r_changed["run_downloaded"], 2)
            self.assertEqual(r_changed["skipped_unchanged"], 1)
            self.assertLessEqual(len(head_shared), 2)

            # Both records now have updated V2 bytes on disk and updated remote_etag in SQLite
            reader = lookup_app.OfflineCatalogReader(tmp)
            for rec in reader.search_records():
                atts = reader.get_record_attachments(rec["record_uid"])
                for a in atts:
                    if a["original_filename"] == "shared_inc.pdf":
                        self.assertEqual(Path(a["abs_path"]).read_bytes(), server_state["shared_bytes"])
                        self.assertEqual(a["remote_etag"], '"etag-v2"')

            # 4. Full re-download (--force-redownload-all / incremental=False) ignores url_cache & ok status
            fake_sess.calls.clear()
            with patch.dict(os.environ, {"INTRAMART_JSESSIONID": "TEST_DUMMY"}, clear=False):
                with patch.object(crawler_mod, "build_intramart_session", return_value=fake_sess):
                    buf_force = io.StringIO()
                    with contextlib.redirect_stdout(buf_force):
                        rc_force = crawler_mod.main(
                            [
                                "--mode",
                                "update",
                                "--storage-dir",
                                tmp,
                                "--skip-bom",
                                "--skip-equip",
                                "--force-redownload-all",
                                "--min-free-gb",
                                "0",
                            ]
                        )
            self.assertEqual(rc_force, crawler_mod.EXIT_OK)
            force_out = json.loads(buf_force.getvalue())
            self.assertFalse(force_out["incremental"])
            self.assertEqual(force_out["run_downloaded"], 3)
            self.assertEqual(force_out["skipped_unchanged"], 0)
            force_gets = [u for m, u, _ in fake_sess.calls if m == "GET"]
            self.assertEqual(len([u for u in force_gets if "shared_inc.pdf" in u]), 1)
            self.assertEqual(len([u for u in force_gets if "solo_405.pdf" in u]), 1)


class TestAdversarialRegressions(unittest.TestCase):
    def test_fullwidth_japanese_alnum_without_hyphen_searchable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exporter.upsert_part1_records(
                tmp,
                [
                    {
                        "record_uid": "fw_no_hyphen_1",
                        "item_code": "A-1",
                        "title": "ＴＥＳＴ　１２３",
                        "spec_summary": "型番：ＸＹＺ０２",
                    }
                ],
            )
            reader = lookup_app.OfflineCatalogReader(tmp)
            self.assertEqual(
                [r["record_uid"] for r in reader.search_records("test 123")],
                ["fw_no_hyphen_1"],
            )
            self.assertEqual(
                [r["record_uid"] for r in reader.search_records("xyz02")],
                ["fw_no_hyphen_1"],
            )

    def test_export_handles_ascii_control_characters_in_csv_and_xlsx(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rec = {
                "record_uid": "ctrl_rec_1",
                "item_code": "CTRL-01",
                "title": "Bad\x0bChar\x00Title",
                "spec_summary": "Spec\x07Bell",
                "attachments": [],
            }
            exporter.upsert_part1_records(tmp, [rec])
            res = exporter.export_part1_outputs(tmp)
            self.assertTrue(res.csv_path.is_file())
            self.assertTrue(res.xlsx_path.is_file())

            reader = lookup_app.OfflineCatalogReader(tmp)
            filtered = reader.search_records("CTRL-01")
            out_csv = Path(tmp) / "filtered_ctrl.csv"
            out_xlsx = Path(tmp) / "filtered_ctrl.xlsx"
            reader.export_filtered_records(filtered, out_csv)
            reader.export_filtered_records(filtered, out_xlsx)
            self.assertTrue(out_csv.is_file())
            self.assertTrue(out_xlsx.is_file())

    def test_corrupt_or_empty_crawl_state_does_not_crash_check_and_resume(self) -> None:
        xlsx_bytes = _make_xlsx_bytes([["STT", "Code"], [1, "ITEM-1"]])
        html_ok = """<!DOCTYPE html><html><body><span id="spanTotalPage">1</span>
        <table id="tblList"><tr name="list_item"><td><table><tr>
        <td>1</td><td><span class="toggle-text"><font>ITEM-1</font></span></td>
        </tr></table></td></tr><tr name="item" class="item-row"><td></td></tr></table>
        </body></html>"""

        def _handler(method: str, url: str, kwargs: Dict[str, Any]) -> _FakeResponse:
            if "action=5050" in url:
                return _FakeResponse(200, content=xlsx_bytes)
            if "action=5040" in url:
                return _FakeResponse(200, text=html_ok, headers={"Content-Type": "text/html"})
            return _FakeResponse(404)

        with tempfile.TemporaryDirectory() as tmp:
            ws = exporter.ensure_part1_workspace(tmp)
            state_path = ws["logs"] / "crawl_state.json"
            for payload in ("", "{broken_json", "[]"):
                state_path.write_text(payload, encoding="utf-8")
                crawler_chk = crawler_mod.Part1Crawler(storage_dir=tmp, min_free_gb=0.0)
                res_chk = crawler_chk.run(mode="check")
                self.assertEqual(res_chk["exit_code"], crawler_mod.EXIT_OK)

                fake_sess = _FakeSession(_handler)
                crawler_res = crawler_mod.Part1Crawler(
                    storage_dir=tmp,
                    delay=0.0,
                    session=fake_sess,  # type: ignore[arg-type]
                    file_session=fake_sess,  # type: ignore[arg-type]
                    min_free_gb=0.0,
                    allow_zero_delay_for_test=True,
                )
                res_resume = crawler_res.run(mode="resume")
                self.assertEqual(res_resume["exit_code"], crawler_mod.EXIT_OK)
                self.assertEqual(res_resume["fetched_records"], 1)

    def test_partial_scan_pages_with_max_pages_resumes_remaining_pages(self) -> None:
        xlsx_bytes = _make_xlsx_bytes([["STT", "Code"], [1, "P1-A"], [2, "P2-B"]])
        page1 = """<!DOCTYPE html><html><body>
        <input type="hidden" name="edtPageNumber" value="1" />
        <span id="spanTotalPage">2</span><span id="spanTotalRow">2</span>
        <table id="tblList">
          <tr name="list_item"><td><table><tr>
            <td>1</td><td><span class="toggle-text"><font>P1-A</font></span></td>
          </tr></table></td></tr>
          <tr name="item" class="item-row"><td></td></tr>
        </table></body></html>"""
        page2 = """<!DOCTYPE html><html><body>
        <input type="hidden" name="edtPageNumber" value="2" />
        <span id="spanTotalPage">2</span><span id="spanTotalRow">2</span>
        <table id="tblList">
          <tr name="list_item"><td><table><tr>
            <td>2</td><td><span class="toggle-text"><font>P2-B</font></span></td>
          </tr></table></td></tr>
          <tr name="item" class="item-row"><td></td></tr>
        </table></body></html>"""

        def _handler(method: str, url: str, kwargs: Dict[str, Any]) -> _FakeResponse:
            if "action=5050" in url:
                return _FakeResponse(200, content=xlsx_bytes)
            if "action=5040" in url:
                pg = int((kwargs.get("data") or {}).get("edtPageNumber", "1"))
                return _FakeResponse(
                    200,
                    text=page1 if pg == 1 else page2,
                    headers={"Content-Type": "text/html"},
                )
            return _FakeResponse(404)

        with tempfile.TemporaryDirectory() as tmp:
            fake_sess = _FakeSession(_handler)
            crawler = crawler_mod.Part1Crawler(
                storage_dir=tmp,
                delay=0.0,
                session=fake_sess,  # type: ignore[arg-type]
                file_session=fake_sess,  # type: ignore[arg-type]
                min_free_gb=0.0,
                allow_zero_delay_for_test=True,
            )
            r1 = crawler.run(mode="scan-pages", max_pages=1, run_id="partial_scan_1")
            self.assertEqual(r1["exit_code"], crawler_mod.EXIT_OK)
            self.assertEqual(r1["current_page"], 1)
            self.assertEqual(r1["total_pages"], 2)

            r2 = crawler.run(mode="resume")
            self.assertEqual(r2["exit_code"], crawler_mod.EXIT_OK)
            self.assertEqual(r2["current_page"], 2)
            self.assertEqual(r2["fetched_records"], 2)

    def test_3col_14_categories_and_offline_reparse_preserves_attachments(self) -> None:
        cat_names = [
            "Lai lịch",
            "Quy cách sản phẩm",
            "TCCĐ có mã vạch (PLOT)",
            "CP Line",
            "Chỉ thị ngoại lệ/Bản CT TTĐBTT",
            "Tiêu chuẩn chất lượng",
            "Phiếu kiểm tra",
            "Bản vẽ ngoại quan",
            "Bản vẽ MTR hoàn thành",
            "Bản vẽ linh kiện",
            "Bản vẽ đóng gói Pallet",
            "Bản vẽ đóng gói thùng Carton",
            "Bản chỉ thị thay đổi CP-Line",
            "CP Line của code linh kiện liên quan",
        ]

        # Build exact Intramart 3-column header-tr + tblItem-tr layout
        grid_rows_html = []
        for row_start in range(0, len(cat_names), 3):
            chunk = cat_names[row_start : row_start + 3]
            th_cells = "".join(f"<th>{c}</th>" for c in chunk)
            td_cells = []
            for offset, cname in enumerate(chunk):
                idx = row_start + offset
                if idx == 11:
                    # Text-only entry without anchor and empty 2nd td
                    td_cells.append(
                        '<td><table class="tblItem"><tr><td>CTN-TEXT-ONLY</td><td></td></tr></table></td>'
                    )
                else:
                    td_cells.append(
                        f'<td><table class="tblItem"><tr>'
                        f'<td>DOC-{idx+1:02d}</td>'
                        f'<td><a href="http://192.168.40.23/TLCTSX/Cat{idx+1}/f{idx+1}.pdf" title="f{idx+1}.pdf">[Xem]</a></td>'
                        f'</tr></table></td>'
                    )
            grid_rows_html.append(f"<tr>{th_cells}</tr><tr>{''.join(td_cells)}</tr>")

        html_3col = f"""<!DOCTYPE html><html><body>
        <input type="hidden" name="edtPageNumber" value="268" />
        <span id="spanTotalPage">269</span><span id="spanTotalRow">2686</span>
        <table id="tblList">
          <tr name="list_item"><td><table><tr>
            <td>1</td><td><span class="toggle-text"><font>RZ54AXA-TEST</font></span></td>
            <td>DC</td><td>P1</td><td>C1</td><td>Bộ</td><td>KT</td><td>Có</td><td>CUST</td><td></td>
          </tr></table></td></tr>
          <tr name="item" class="item-row"><td>
            <div class="info-container"><div class="info-item"><span>Mã số rotor:</span><span>RTR-3COL</span></div></div>
            <table>{''.join(grid_rows_html)}</table>
          </td></tr>
        </table></body></html>"""

        parsed = crawler_mod.parse_search_page(html_3col)
        self.assertEqual(len(parsed["records"]), 1)
        rec = parsed["records"][0]
        cats = rec["extra"]["categories"]
        self.assertEqual([c["category"] for c in cats], cat_names)
        self.assertEqual(cats[11]["items"][0]["title"], "CTN-TEXT-ONLY")
        hints_by_cat = {c["category"]: c["target_hint"] for c in cats}
        self.assertEqual(hints_by_cat["Lai lịch"], "part1_bo234")
        self.assertEqual(hints_by_cat["Quy cách sản phẩm"], "part5_dieukien")
        self.assertEqual(hints_by_cat["Bản vẽ linh kiện"], "part3_banve")
        self.assertEqual(hints_by_cat["Chỉ thị ngoại lệ/Bản CT TTĐBTT"], "part4_ngoaile")
        self.assertEqual(hints_by_cat["Bản chỉ thị thay đổi CP-Line"], "part2_cpline")
        self.assertEqual(hints_by_cat["CP Line"], "part9_cpfmea")

        # Now seed an old DB record with collapsed/empty categories + downloaded attachment + BOM/Equip,
        # write raw_pages/page_0268.html, and run offline --mode reparse
        with tempfile.TemporaryDirectory() as tmp:
            ws = exporter.ensure_part1_workspace(tmp)
            raw_page_file = ws["raw_pages"] / "page_0268.html"
            raw_page_file.write_text(html_3col, encoding="utf-8")

            legacy_rec = dict(rec)
            legacy_rec["doc_no"] = "f1"
            legacy_rec["extra"] = {
                "stt": "1",
                "page_number": 268,
                "product_type": "DC",
                "pkg_pallet": "P1",
                "pkg_carton": "C1",
                "set_type": "Bộ",
                "customer": "CUST",
                "specs": {"Mã số rotor": "RTR-3COL"},
                "categories": [{"category": "", "target_hint": "", "items": []}],
            }
            legacy_rec["attachments"] = [
                {
                    "original_filename": "f1.pdf",
                    "source_url": "http://192.168.40.23/TLCTSX/Cat1/f1.pdf",
                    "content_bytes": b"%PDF-1.4 PRESERVED_BYTES",
                }
            ]
            exporter.upsert_part1_records(tmp, [legacy_rec])
            exporter.upsert_bom_items(
                tmp,
                [{"model": "MDL-1", "mtr_code": "RZ54AXA-TEST", "comp_code": "CMP-1"}],
            )
            exporter.upsert_equipment_items(
                tmp,
                [{"equip_id": "EQ-1", "process_code": "PR-1", "device_code": "DV-1"}],
            )

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = crawler_mod.main(["--mode", "reparse", "--storage-dir", tmp])
            self.assertEqual(rc, crawler_mod.EXIT_OK)
            out = json.loads(buf.getvalue())
            self.assertEqual(out["mode"], "reparse")
            self.assertEqual(out["records_updated"], 1)
            self.assertEqual(out["downloaded_files"], 1)

            reader = lookup_app.OfflineCatalogReader(tmp)
            db_recs = reader.search_records(query="RZ54AXA-TEST")
            self.assertEqual(len(db_recs), 1)
            reparsed_extra = json.loads(db_recs[0]["extra_json"])
            self.assertEqual([c["category"] for c in reparsed_extra["categories"]], cat_names)
            # Verify downloaded attachment & BOM/Equip remained untouched
            atts = reader.get_record_attachments(db_recs[0]["record_uid"])
            self.assertEqual(len(atts), 1)
            self.assertEqual(atts[0]["download_status"], "ok")
            self.assertTrue(atts[0]["file_exists"])
            self.assertEqual(Path(atts[0]["abs_path"]).read_bytes(), b"%PDF-1.4 PRESERVED_BYTES")
            self.assertEqual(out["bom_count"], 1)
            self.assertEqual(out["equipment_count"], 1)

    def test_canonical_vault_single_copy_tier1_url_tier2_sha256_and_update(self) -> None:
        u1 = "http://192.168.40.23/TLCTSX/LaiLich/SharedSpec.pdf"
        u2 = "http://192.168.40.23/TLCTSX/OtherDir/MirrorSpec.pdf"
        xlsx_bytes = _make_xlsx_bytes([["STT", "Item"], [1, "MTR-CV1"]])
        html_page = f"""<!DOCTYPE html><html><body><span id="spanTotalPage">1</span>
        <table id="tblList">
          <tr name="list_item"><td><table><tr>
            <td>1</td><td><span class="toggle-text"><font>MTR-CV1</font></span></td>
            <td>AC</td><td>P1</td><td>C1</td><td>Bộ</td><td>KT</td><td>Có</td><td>KH</td><td></td>
          </tr></table></td></tr>
          <tr name="item" class="item-row"><td>
            <table class="tblItem"><tr><th colspan="2">1. Lai lịch</th></tr>
              <tr><td>Doc1</td><td><a href="{u1}" title="SharedSpec.pdf">D1</a></td></tr>
              <tr><td>Mirror</td><td><a href="{u2}" title="MirrorSpec.pdf">D2</a></td></tr>
            </table>
          </td></tr>
          <tr name="list_item"><td><table><tr>
            <td>2</td><td><span class="toggle-text"><font>MTR-CV2</font></span></td>
            <td>AC</td><td>P2</td><td>C2</td><td>Bộ</td><td>KT</td><td>Có</td><td>KH</td><td></td>
          </tr></table></td></tr>
          <tr name="item" class="item-row"><td>
            <table class="tblItem"><tr><th colspan="2">1. Lai lịch</th></tr>
              <tr><td>Doc2</td><td><a href="{u1}" title="SharedSpec.pdf">D3</a></td></tr>
            </table>
          </td></tr>
        </table></body></html>"""

        server_state = {
            "u1_bytes": b"%PDF-1.4 PART1_CANONICAL_V1",
            "u1_etag": '"p1-v1"',
            "u2_bytes": b"%PDF-1.4 PART1_CANONICAL_V1",
            "u2_etag": '"p1-m1"',
        }

        def _handler(method: str, url: str, kwargs: Dict[str, Any]) -> _FakeResponse:
            if method == "POST" and "action=5050" in url:
                return _FakeResponse(200, content=xlsx_bytes)
            if method == "POST" and "action=5040" in url:
                return _FakeResponse(200, text=html_page, headers={"Content-Type": "text/html"})
            if method == "HEAD":
                if "SharedSpec.pdf" in url:
                    return _FakeResponse(
                        200,
                        headers={
                            "Content-Length": str(len(server_state["u1_bytes"])),
                            "ETag": server_state["u1_etag"],
                            "Last-Modified": "Mon, 01 Dec 2026 00:00:00 GMT",
                        },
                    )
                if "MirrorSpec.pdf" in url:
                    return _FakeResponse(
                        200,
                        headers={
                            "Content-Length": str(len(server_state["u2_bytes"])),
                            "ETag": server_state["u2_etag"],
                            "Last-Modified": "Mon, 01 Dec 2026 00:00:00 GMT",
                        },
                    )
            if method == "GET":
                if "SharedSpec.pdf" in url:
                    return _FakeResponse(
                        200,
                        content=server_state["u1_bytes"],
                        headers={
                            "Content-Type": "application/pdf",
                            "ETag": server_state["u1_etag"],
                            "Last-Modified": "Mon, 01 Dec 2026 00:00:00 GMT",
                        },
                    )
                if "MirrorSpec.pdf" in url:
                    return _FakeResponse(
                        200,
                        content=server_state["u2_bytes"],
                        headers={
                            "Content-Type": "application/pdf",
                            "ETag": server_state["u2_etag"],
                            "Last-Modified": "Mon, 01 Dec 2026 00:00:00 GMT",
                        },
                    )
            return _FakeResponse(404)

        with tempfile.TemporaryDirectory() as tmp:
            fake_sess = _FakeSession(_handler)
            crawler = crawler_mod.Part1Crawler(
                storage_dir=tmp,
                delay=0.0,
                session=fake_sess,  # type: ignore[arg-type]
                file_session=fake_sess,  # type: ignore[arg-type]
                min_free_gb=0.0,
                incremental=True,
                allow_zero_delay_for_test=True,
            )

            r_init = crawler.run(mode="crawl", skip_bom=True, skip_equip=True, run_id="cv_init")
            self.assertEqual(r_init["exit_code"], crawler_mod.EXIT_OK)
            get_urls = [u for m, u, _ in fake_sess.calls if m == "GET"]
            self.assertEqual(len([u for u in get_urls if "SharedSpec.pdf" in u]), 1)
            self.assertEqual(len([u for u in get_urls if "MirrorSpec.pdf" in u]), 1)

            vault_files = [
                p for p in (Path(tmp) / common.SHARED_FILES_DIRNAME).rglob("*")
                if p.is_file() and "_tmp" not in p.parts
            ]
            self.assertEqual(len(vault_files), 1)
            self.assertEqual(vault_files[0].read_bytes(), server_state["u1_bytes"])
            legacy_files = Path(tmp) / "01_Bo_2_3_4_Diem" / "files"
            self.assertFalse(legacy_files.exists() and any(p.is_file() for p in legacy_files.rglob("*")))

            db_path = Path(tmp) / "catalog_index.sqlite"
            with contextlib.closing(sqlite3.connect(db_path)) as conn:
                att_rows = conn.execute(
                    "SELECT source_url, local_relpath, canonical_uid, download_status FROM attachments ORDER BY att_uid"
                ).fetchall()
                canon_rows = conn.execute(
                    "SELECT canonical_uid, canonical_relpath FROM canonical_files"
                ).fetchall()
            self.assertEqual(len(att_rows), 3)
            self.assertEqual(len(canon_rows), 1)
            for _u, relp, cuid, st in att_rows:
                self.assertEqual(st, "ok")
                self.assertTrue(relp.startswith(f"{common.SHARED_FILES_DIRNAME}/"))
                self.assertEqual(relp, canon_rows[0][1])
                self.assertEqual(cuid, canon_rows[0][0])

            # Incremental update when u1 changes -> 1 HEAD + 1 GET for u1, updates all linked u1 rows cleanly
            server_state["u1_bytes"] = b"%PDF-1.4 PART1_CANONICAL_V2_DIFF"
            server_state["u1_etag"] = '"p1-v2"'
            fake_sess.calls.clear()

            r_upd = crawler.run(mode="update", skip_bom=True, skip_equip=True, incremental=True, update_file_mode="check_changed", run_id="cv_upd")
            self.assertEqual(r_upd["exit_code"], crawler_mod.EXIT_OK)
            self.assertEqual(len([u for m, u, _ in fake_sess.calls if m == "HEAD" and "SharedSpec.pdf" in u]), 1)
            self.assertEqual(len([u for m, u, _ in fake_sess.calls if m == "GET" and "SharedSpec.pdf" in u]), 1)

            reader = lookup_app.OfflineCatalogReader(tmp)
            for rec in reader.search_records():
                for a in reader.get_record_attachments(rec["record_uid"]):
                    if "SharedSpec.pdf" in a["source_url"]:
                        self.assertEqual(Path(a["abs_path"]).read_bytes(), server_state["u1_bytes"])
                        self.assertEqual(a["remote_etag"], '"p1-v2"')

            # Force redownload all: 1 GET per unique URL, zero legacy per-record files created
            fake_sess.calls.clear()
            r_force = crawler.run(mode="update", skip_bom=True, skip_equip=True, incremental=False, run_id="cv_force")
            self.assertEqual(r_force["exit_code"], crawler_mod.EXIT_OK)
            force_gets = [u for m, u, _ in fake_sess.calls if m == "GET"]
            self.assertEqual(len([u for u in force_gets if "SharedSpec.pdf" in u]), 1)
            self.assertEqual(len([u for u in force_gets if "MirrorSpec.pdf" in u]), 1)
            self.assertFalse(legacy_files.exists() and any(p.is_file() for p in legacy_files.rglob("*")))

    def test_smart_update_new_only_selective_moved_pdfs_khsx_and_inactive_sync(self) -> None:
        u_old1 = "http://192.168.40.23/TLCTSX/LaiLich/old1.pdf"
        u_old2 = "http://192.168.40.23/TLCTSX/LaiLich/old2.pdf"
        u_vanish = "http://192.168.40.23/TLCTSX/LaiLich/vanish.pdf"
        u_new = "http://192.168.40.23/TLCTSX/LaiLich/new_brand.pdf"

        def _make_html(rows: List[Tuple[str, str, str, str]]) -> str:
            body_rows = []
            for stt_i, (code, khsx, fname, url) in enumerate(rows, start=1):
                body_rows.append(
                    f"""
                    <tr name="list_item"><td><table><tr>
                      <td>{stt_i}</td><td><span class="toggle-text"><font>{code}</font></span></td>
                      <td>DC</td><td>P1</td><td>C1</td><td>Bộ</td><td>KT</td><td>{khsx}</td><td>KH</td><td></td>
                    </tr></table></td></tr>
                    <tr name="item" class="item-row"><td>
                      <table class="tblItem"><tr><th colspan="2">1. Lai lịch</th></tr>
                        <tr><td>Doc</td><td><a href="{url}" title="{fname}">{code}</a></td></tr>
                      </table>
                    </td></tr>
                    """
                )
            return f"""<!DOCTYPE html><html><body><span id="spanTotalPage">1</span>
            <table id="tblList">{''.join(body_rows)}</table></body></html>"""

        server_state = {
            "phase": "v1",
            "old1_bytes": b"%PDF-1.4 OLD1_V1",
            "old2_bytes": b"%PDF-1.4 OLD2_V1",
            "vanish_bytes": b"%PDF-1.4 VANISH_V1",
            "new_bytes": b"%PDF-1.4 BRAND_NEW_V1",
        }
        html_v1 = _make_html(
            [
                ("MTR-OLD1", "Có", "old1.pdf", u_old1),
                ("MTR-OLD2", "Có", "old2.pdf", u_old2),
                ("MTR-VANISH", "Có", "vanish.pdf", u_vanish),
            ]
        )
        html_v2 = _make_html(
            [
                ("MTR-OLD1", "Có", "old1.pdf", u_old1),
                ("MTR-OLD2", "Không", "old2.pdf", u_old2),
                ("MTR-NEW", "Có", "new_brand.pdf", u_new),
            ]
        )
        xlsx_v1 = _make_xlsx_bytes([["STT", "Code"], [1, "A"], [2, "B"], [3, "C"]])

        def _handler(method: str, url: str, kwargs: Dict[str, Any]) -> _FakeResponse:
            if method == "POST" and "action=5050" in url:
                return _FakeResponse(200, content=xlsx_v1)
            if method == "POST" and "action=5040" in url:
                html_out = html_v1 if server_state["phase"] == "v1" else html_v2
                return _FakeResponse(200, text=html_out, headers={"Content-Type": "text/html"})
            if method == "GET":
                for suf, key, etag in (
                    ("old1.pdf", "old1_bytes", '"o1"'),
                    ("old2.pdf", "old2_bytes", '"o2"'),
                    ("vanish.pdf", "vanish_bytes", '"vn"'),
                    ("new_brand.pdf", "new_bytes", '"nw"'),
                ):
                    if url.endswith("/" + suf):
                        return _FakeResponse(
                            200,
                            content=server_state[key],
                            headers={"Content-Type": "application/pdf", "ETag": etag},
                        )
            return _FakeResponse(404)

        with tempfile.TemporaryDirectory() as tmp:
            fake_sess = _FakeSession(_handler)
            crawler = crawler_mod.Part1Crawler(
                storage_dir=tmp,
                delay=0.0,
                session=fake_sess,  # type: ignore[arg-type]
                file_session=fake_sess,  # type: ignore[arg-type]
                min_free_gb=0.0,
                allow_zero_delay_for_test=True,
            )

            # 1. Initial crawl downloads 3 files
            r1 = crawler.run(mode="crawl", skip_bom=True, skip_equip=True)
            self.assertEqual(r1["exit_code"], crawler_mod.EXIT_OK)
            self.assertEqual(r1["downloaded_files"], 3)

            db_path = Path(tmp) / "catalog_index.sqlite"
            with contextlib.closing(sqlite3.connect(db_path)) as conn:
                conn.row_factory = sqlite3.Row
                old1_row = conn.execute(
                    "SELECT canonical_uid, local_relpath, ever_downloaded FROM attachments WHERE original_filename = 'old1.pdf'"
                ).fetchone()
                old2_row = conn.execute(
                    "SELECT canonical_uid, local_relpath, ever_downloaded FROM attachments WHERE original_filename = 'old2.pdf'"
                ).fetchone()
                vanish_rec = conn.execute(
                    "SELECT record_uid FROM catalog_records WHERE item_code = 'MTR-VANISH'"
                ).fetchone()
            assert old1_row and old2_row and vanish_rec
            old1_cuid = old1_row["canonical_uid"]
            self.assertEqual(int(old1_row["ever_downloaded"]), 1)

            # 2. Simulate user moving old1.pdf and old2.pdf away from shared_files/
            (Path(tmp) / old1_row["local_relpath"]).unlink()
            (Path(tmp) / old2_row["local_relpath"]).unlink()

            # 3. Default mode='update' (update_file_mode='new_only'):
            # - downloads ONLY brand-new new_brand.pdf
            # - 0 HEAD/GET for moved old1.pdf / old2.pdf / vanished
            # - updates old2 khsx_status -> 'Không' & marks MTR-VANISH is_active=0 ('Không còn sử dụng')
            server_state["phase"] = "v2"
            server_state["old1_bytes"] = b"%PDF-1.4 OLD1_REDOWNLOADED"
            fake_sess.calls.clear()

            r2 = crawler.run(mode="update", skip_bom=True, skip_equip=True)
            self.assertEqual(r2["exit_code"], crawler_mod.EXIT_OK)
            self.assertEqual(r2["update_file_mode"], "new_only")
            head_urls = [u for m, u, _ in fake_sess.calls if m == "HEAD"]
            self.assertFalse(any(x in u for u in head_urls for x in ("old1.pdf", "old2.pdf", "vanish.pdf")))
            get_upd = [u for m, u, _ in fake_sess.calls if m == "GET"]
            self.assertEqual(get_upd, [u_new])
            self.assertEqual(r2["run_downloaded"], 1)

            with contextlib.closing(sqlite3.connect(db_path)) as conn:
                conn.row_factory = sqlite3.Row
                v_row = conn.execute(
                    "SELECT is_active, doc_status FROM catalog_records WHERE record_uid = ?",
                    (vanish_rec["record_uid"],),
                ).fetchone()
                self.assertIsNotNone(v_row)
                self.assertEqual(int(v_row["is_active"]), 0)
                self.assertEqual(v_row["doc_status"], "Không còn sử dụng")

                khsx_rows = conn.execute(
                    "SELECT khsx_status, is_active FROM catalog_records WHERE item_code = 'MTR-OLD2' AND is_active = 1"
                ).fetchall()
                self.assertEqual(len(khsx_rows), 1)
                self.assertEqual(khsx_rows[0]["khsx_status"], "Không")

                att_old1 = conn.execute(
                    "SELECT download_status, ever_downloaded FROM attachments WHERE original_filename = 'old1.pdf'"
                ).fetchone()
                att_old2 = conn.execute(
                    "SELECT download_status, ever_downloaded FROM attachments WHERE original_filename = 'old2.pdf'"
                ).fetchall()
                self.assertNotEqual(att_old1["download_status"], "failed")
                self.assertEqual(int(att_old1["ever_downloaded"]), 1)
                for a2 in att_old2:
                    self.assertNotEqual(a2["download_status"], "failed")
                    self.assertEqual(int(a2["ever_downloaded"]), 1)

            # 4. Selective CLI (--update-file-mode selective --redownload-uids-file ...):
            # Re-downloads ONLY old1_cuid while leaving moved old2 untouched
            uid_file = Path(tmp) / "reselect.json"
            uid_file.write_text(json.dumps([old1_cuid]), encoding="utf-8")
            fake_sess.calls.clear()
            with patch.dict(os.environ, {"INTRAMART_JSESSIONID": "DUMMY"}, clear=False):
                with patch.object(crawler_mod, "build_intramart_session", return_value=fake_sess):
                    buf_sel = io.StringIO()
                    with contextlib.redirect_stdout(buf_sel):
                        rc_sel = crawler_mod.main(
                            [
                                "--mode",
                                "update",
                                "--storage-dir",
                                tmp,
                                "--skip-bom",
                                "--skip-equip",
                                "--update-file-mode",
                                "selective",
                                "--redownload-uids-file",
                                str(uid_file),
                                "--min-free-gb",
                                "0",
                            ]
                        )
            self.assertEqual(rc_sel, crawler_mod.EXIT_OK)
            sel_out = json.loads(buf_sel.getvalue())
            self.assertEqual(sel_out["update_file_mode"], "selective")
            self.assertEqual([u for m, u, _ in fake_sess.calls if m == "GET"], [u_old1])

            with contextlib.closing(sqlite3.connect(db_path)) as conn:
                conn.row_factory = sqlite3.Row
                a1_after = conn.execute(
                    "SELECT local_relpath, download_status FROM attachments WHERE original_filename = 'old1.pdf'"
                ).fetchone()
                self.assertEqual(a1_after["download_status"], "ok")
                self.assertEqual(
                    (Path(tmp) / a1_after["local_relpath"]).read_bytes(),
                    server_state["old1_bytes"],
                )

            # 5. --force-redownload-all enforces force_all + incremental=False
            fake_sess.calls.clear()
            with patch.dict(os.environ, {"INTRAMART_JSESSIONID": "DUMMY"}, clear=False):
                with patch.object(crawler_mod, "build_intramart_session", return_value=fake_sess):
                    buf_all = io.StringIO()
                    with contextlib.redirect_stdout(buf_all):
                        rc_all = crawler_mod.main(
                            [
                                "--mode",
                                "update",
                                "--storage-dir",
                                tmp,
                                "--skip-bom",
                                "--skip-equip",
                                "--force-redownload-all",
                                "--min-free-gb",
                                "0",
                            ]
                        )
            self.assertEqual(rc_all, crawler_mod.EXIT_OK)
            all_out = json.loads(buf_all.getvalue())
            self.assertEqual(all_out["update_file_mode"], "force_all")
            self.assertFalse(all_out["incremental"])
            all_gets = set(u for m, u, _ in fake_sess.calls if m == "GET")
            self.assertEqual(all_gets, {u_old1, u_old2, u_new})

    def test_part1_zero_byte_200_session_expiry_and_empty_scan_guard(self) -> None:
        u_ok = "http://192.168.40.23/TLCTSX/LaiLich/guard_ok.pdf"
        u_vdm = "http://vdm-intramart/imart/DOCServlet?action=5049&fileId=99"
        xlsx_ok = _make_xlsx_bytes([["STT", "Code"], [1, "MTR-GUARD"]])
        html_ok = f"""<!DOCTYPE html><html><body><span id="spanTotalPage">1</span>
        <table id="tblList">
          <tr name="list_item"><td><table><tr>
            <td>1</td><td><span class="toggle-text"><font>MTR-GUARD</font></span></td>
            <td>DC</td><td>P1</td><td>C1</td><td>Bộ</td><td>KT</td><td>Có</td><td>KH</td><td></td>
          </tr></table></td></tr>
          <tr name="item" class="item-row"><td>
            <table class="tblItem"><tr><th colspan="2">1. Lai lịch</th></tr>
              <tr><td>Doc</td><td><a href="{u_ok}" title="guard_ok.pdf">GUARD-1</a></td></tr>
            </table>
          </td></tr>
        </table></body></html>"""
        html_with_vdm = f"""<!DOCTYPE html><html><body><span id="spanTotalPage">1</span>
        <table id="tblList">
          <tr name="list_item"><td><table><tr>
            <td>1</td><td><span class="toggle-text"><font>MTR-VDM</font></span></td>
            <td>DC</td><td>P1</td><td>C1</td><td>Bộ</td><td>KT</td><td>Có</td><td>KH</td><td></td>
          </tr></table></td></tr>
          <tr name="item" class="item-row"><td>
            <table class="tblItem"><tr><th colspan="2">1. Lai lịch</th></tr>
              <tr><td>Doc</td><td><a href="{u_vdm}" title="vdm_zero.pdf">VDM-1</a></td></tr>
            </table>
          </td></tr>
        </table></body></html>"""

        state = {"phase": "ok", "landing_expired": True}

        def _handler(method: str, url: str, kwargs: Dict[str, Any]) -> _FakeResponse:
            if method == "POST" and "action=5050" in url:
                if state["phase"] == "zero_scan":
                    return _FakeResponse(200, content=b"", headers={"Content-Type": "text/html"})
                return _FakeResponse(200, content=xlsx_ok)
            if method == "POST" and "action=5040" in url:
                if state["phase"] == "zero_scan":
                    return _FakeResponse(200, text="", headers={"Content-Type": "text/html"})
                if state["phase"] == "vdm_zero_att":
                    return _FakeResponse(200, text=html_with_vdm, headers={"Content-Type": "text/html"})
                return _FakeResponse(200, text=html_ok, headers={"Content-Type": "text/html"})
            if method == "GET" and "action=5040" in url and "isSearch" not in url:
                if state["landing_expired"]:
                    return _FakeResponse(
                        200,
                        text="<html><title>The login session has timed out.</title></html>",
                        headers={"Content-Type": "text/html"},
                    )
                return _FakeResponse(
                    200,
                    text="<html><body><table id='tblList'></table><input name='edtPageNumber' value='1'/></body></html>",
                    headers={"Content-Type": "text/html"},
                )
            if method == "GET" and "action=5049" in url:
                return _FakeResponse(
                    200,
                    content=b"",
                    headers={"Content-Type": "application/pdf", "Content-Length": "0"},
                )
            if method == "GET" and url.endswith("/guard_ok.pdf"):
                return _FakeResponse(
                    200,
                    content=b"%PDF-1.4 GUARD_OK",
                    headers={"Content-Type": "application/pdf", "ETag": '"g1"'},
                )
            return _FakeResponse(404)

        # (a) 0-byte HTTP 200 on search page -> EXIT_SESSION_EXPIRED (and EXIT_ERROR if landing ok),
        #     preserving is_active=1 on existing records (never calls mark_missing_records_inactive!)
        with tempfile.TemporaryDirectory() as tmp:
            sess = _FakeSession(_handler)
            crawler = crawler_mod.Part1Crawler(
                storage_dir=tmp,
                delay=0.0,
                session=sess,  # type: ignore[arg-type]
                file_session=sess,  # type: ignore[arg-type]
                min_free_gb=0.0,
                allow_zero_delay_for_test=True,
            )
            r_init = crawler.run(mode="crawl", skip_bom=True, skip_equip=True)
            self.assertEqual(r_init["exit_code"], crawler_mod.EXIT_OK)

            state["phase"] = "zero_scan"
            state["landing_expired"] = True
            r_exp = crawler.run(mode="update", skip_bom=True, skip_equip=True)
            self.assertEqual(r_exp["exit_code"], crawler_mod.EXIT_SESSION_EXPIRED)
            self.assertEqual(r_exp["status"], "paused_session_expired")

            db_path = Path(tmp) / "catalog_index.sqlite"
            with contextlib.closing(sqlite3.connect(db_path)) as conn:
                conn.row_factory = sqlite3.Row
                rec_row = conn.execute(
                    "SELECT is_active, doc_status FROM catalog_records WHERE item_code = 'MTR-GUARD'"
                ).fetchone()
            self.assertIsNotNone(rec_row)
            self.assertEqual(int(rec_row["is_active"]), 1)
            self.assertNotEqual(rec_row["doc_status"], "Không còn sử dụng")

            # Also if landing probe returns 200 non-expired while search still returns 0-byte HTTP 200 -> aborts without inactivating!
            state["landing_expired"] = False
            r_err = crawler.run(mode="update", skip_bom=True, skip_equip=True)
            self.assertEqual(r_err["exit_code"], crawler_mod.EXIT_ERROR)
            with contextlib.closing(sqlite3.connect(db_path)) as conn:
                conn.row_factory = sqlite3.Row
                rec_row2 = conn.execute(
                    "SELECT is_active, doc_status FROM catalog_records WHERE item_code = 'MTR-GUARD'"
                ).fetchone()
            self.assertEqual(int(rec_row2["is_active"]), 1)

        # (b) vdm-intramart attachment returning 0-byte HTTP 200 + expired landing -> EXIT_SESSION_EXPIRED, no 0-byte file saved
        with tempfile.TemporaryDirectory() as tmp2:
            state["phase"] = "vdm_zero_att"
            state["landing_expired"] = True
            sess2 = _FakeSession(_handler)
            crawler2 = crawler_mod.Part1Crawler(
                storage_dir=tmp2,
                delay=0.0,
                session=sess2,  # type: ignore[arg-type]
                file_session=sess2,  # type: ignore[arg-type]
                min_free_gb=0.0,
                allow_zero_delay_for_test=True,
            )
            r_vdm = crawler2.run(mode="crawl", skip_bom=True, skip_equip=True)
            self.assertEqual(r_vdm["exit_code"], crawler_mod.EXIT_SESSION_EXPIRED)
            vault_files = [
                p for p in (Path(tmp2) / common.SHARED_FILES_DIRNAME).rglob("*")
                if p.is_file() and "_tmp" not in p.parts
            ]
            self.assertEqual(vault_files, [])
            with contextlib.closing(sqlite3.connect(Path(tmp2) / "catalog_index.sqlite")) as conn:
                ok_cnt = conn.execute(
                    "SELECT COUNT(*) FROM attachments WHERE download_status = 'ok'"
                ).fetchone()[0]
            self.assertEqual(ok_cnt, 0)

    def test_qmark_filename_url_equip_noise_xlsx_a1_dimension_and_bom_collision_free(self) -> None:
        # 1. Static 192.168.40.23 URL with literal '?' inside filename keeps .pdf path
        q_url = "http://192.168.40.23/TLCTSX/CPLine/CP-11-AU5BA-T000923401-VDM-T44?48&T52&53.pdf"
        enc_q = crawler_mod.encode_attachment_url(q_url)
        self.assertIn("%3F48&T52&53.pdf", enc_q)
        self.assertNotIn("?48", enc_q)

        # Servlet query string remains untouched
        srv_url = "http://vdm-intramart/imart/DOCServlet?action=5040&isSearch=1"
        self.assertEqual(crawler_mod.encode_attachment_url(srv_url), srv_url)

        # 2. Equipment parser skips repeated <td> header row and strips `, resultNum=...` (both JS & HTML table)
        eq_html_js = """<!DOCTYPE html><html><body>
        <script>
        let raw = [{Id: "1", ProcessCode: "RS385", DeviceCode: "DV-01", Quantity: 4, Note: "OK"}], resultNum=14231;
        </script></body></html>"""
        eq_parsed = crawler_mod.parse_equipment_page(eq_html_js)
        self.assertEqual(len(eq_parsed["items"]), 1)
        self.assertEqual(eq_parsed["items"][0]["process_code"], "RS385")
        self.assertEqual(eq_parsed["items"][0]["quantity"], "4")
        self.assertEqual(eq_parsed["items"][0]["note"], "OK")

        eq_html_tbl = """<!DOCTYPE html><html><body>
        <table id="list_table">
          <tr><td>STT</td><td>Mã công đoạn</td><td>Tên CĐ</td><td>Tên TB</td><td>Mã thiết bị</td><td>SL</td><td>Ghi chú</td></tr>
          <tr><td>1</td><td>RS385</td><td>Quấn dây</td><td>Máy quấn</td><td>DV-01</td><td>4, resultNum=14231</td><td>OK, resultNum=14231</td></tr>
        </table></body></html>"""
        eq_tbl_parsed = crawler_mod.parse_equipment_page(eq_html_tbl)
        self.assertEqual(len(eq_tbl_parsed["items"]), 1)
        self.assertEqual(eq_tbl_parsed["items"][0]["quantity"], "4")
        self.assertEqual(eq_tbl_parsed["items"][0]["note"], "OK")

        # 3. count_excel_export_rows handles corrupted `<dimension ref="A1"/>` in .xlsx XML
        with tempfile.TemporaryDirectory() as tmp:
            raw_xlsx = Path(tmp) / "dim_a1.xlsx"
            raw_xlsx.write_bytes(
                _make_xlsx_bytes([["STT", "Mã số", "Tên"], [1, "A1", "Row 1"], [2, "A2", "Row 2"], [3, "A3", "Row 3"]])
            )
            import re
            import zipfile

            patched_xlsx = Path(tmp) / "dim_a1_corrupt.xlsx"
            with zipfile.ZipFile(raw_xlsx, "r") as zin, zipfile.ZipFile(patched_xlsx, "w") as zout:
                for info in zin.infolist():
                    data = zin.read(info.filename)
                    if info.filename.startswith("xl/worksheets/sheet"):
                        xml_txt = data.decode("utf-8")
                        xml_txt = re.sub(r'<dimension\s+ref="[^"]+"\s*/>', '<dimension ref="A1"/>', xml_txt)
                        data = xml_txt.encode("utf-8")
                    zout.writestr(info, data)
            self.assertEqual(crawler_mod.count_excel_export_rows(patched_xlsx), 3)

            # 4. Collision-free & idempotent upsert_bom_items + accurate ERROR_ITEM missing_on_disk
            store = Path(tmp) / "vault"
            bom_batch = [
                {
                    "model": "FC140RE",
                    "mtr_code": "70782N",
                    "part_no": "P1",
                    "mtr_desc": "Motor 1",
                    "comp_code": "98BZU",
                    "comp_name": "Washer A",
                    "customer_code": "C1",
                    "customer_name": "MAGNA A",
                    "pm_level": "1",
                },
                {
                    "model": "FC140RE",
                    "mtr_code": "70782N",
                    "part_no": "P1",
                    "mtr_desc": "Motor 1",
                    "comp_code": "98BZU",
                    "comp_name": "Washer B",
                    "customer_code": "C1",
                    "customer_name": "MAGNA B",
                    "pm_level": "1",
                },
                {
                    "model": "FC140RE",
                    "mtr_code": "70782N",
                    "part_no": "P1",
                    "mtr_desc": "Motor 1",
                    "comp_code": "98BZU",
                    "comp_name": "Washer A",
                    "customer_code": "C1",
                    "customer_name": "MAGNA A",
                    "pm_level": "1",
                },
            ]
            self.assertEqual(exporter.upsert_bom_items(store, bom_batch), 3)
            # Re-running same batch stays idempotent at 3 rows
            self.assertEqual(exporter.upsert_bom_items(store, bom_batch), 3)
            with contextlib.closing(sqlite3.connect(store / "catalog_index.sqlite")) as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM bom_items").fetchone()[0], 3)

            exporter.upsert_part1_records(
                store,
                [
                    {
                        "record_uid": "rec_404_check",
                        "item_code": "MTR-404",
                        "title": "404 vs Missing Check",
                        "attachments": [
                            {
                                "original_filename": "server_404.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/server_404.pdf",
                                "download_status": "failed",
                                "http_status": 404,
                                "error_message": "HTTP 404",
                            }
                        ],
                    }
                ],
            )
            out_paths = exporter.export_part1_outputs(store)
            with Path(out_paths.reconciliation_csv_path).open("r", encoding="utf-8-sig", newline="") as fh:
                r_rows = [r for r in csv.DictReader(fh) if r["row_kind"] == "ERROR_ITEM"]
            self.assertEqual(len(r_rows), 1)
            self.assertEqual(r_rows[0]["missing_on_disk"], "0")


if __name__ == "__main__":
    unittest.main()
