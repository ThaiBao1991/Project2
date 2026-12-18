"""Offline black-box acceptance & regression tests for Parts 2..10 multi-subsystem extension.

100% offline unittest.TestCase suite using tempfile.TemporaryDirectory().
Never touches D:\\Intramart_TaiLieuChiThiSX, repo-root config_local.json,
127.0.0.1:9222, or live http://vdm-intramart / http://192.168.40.23 endpoints.
"""

from __future__ import annotations

import contextlib
import csv
import hashlib
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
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
import part1_bo234_crawler as p1_crawler
import part1_bo234_exporter as p1_exporter
import parts_all_crawler as p_crawler
import parts_all_exporter as p_exporter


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
        url: Optional[str] = None,
    ) -> None:
        self.status_code = status_code
        self.content = content
        self._text = text
        self.headers = headers or {}
        self.history = history or []
        self.url = url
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
    """Offline HTTP session stub supporting `.request(method, url, **kwargs)` & verb shortcuts."""

    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.calls: List[Tuple[str, str, Dict[str, Any]]] = []
        self.headers: Dict[str, str] = {}

    def request(self, method: str, url: str, **kwargs: Any) -> _FakeResponse:
        m_up = method.upper()
        self.calls.append((m_up, url, kwargs))
        return self._handler(m_up, url, kwargs)

    def post(self, url: str, **kwargs: Any) -> _FakeResponse:
        return self.request("POST", url, **kwargs)

    def get(self, url: str, **kwargs: Any) -> _FakeResponse:
        return self.request("GET", url, **kwargs)

    def head(self, url: str, **kwargs: Any) -> _FakeResponse:
        return self.request("HEAD", url, **kwargs)


def _make_xlsx_bytes(rows: List[List[Any]]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 1. Registry, Part Resolution, Delay Clamping & Multi-Scope Payloads
# ---------------------------------------------------------------------------


class TestParts2To10RegistryAndPayloads(unittest.TestCase):
    def test_all_10_subsystems_enabled_and_resolve_parts(self) -> None:
        subs = common.list_subsystems(include_disabled=False)
        self.assertEqual(len(subs), 10)
        self.assertEqual([s.id for s in subs], list(range(1, 11)))
        self.assertEqual(
            [s.code for s in common.list_part2_to_10_subsystems()],
            [
                "part2_cpline",
                "part3_banve",
                "part4_ngoaile",
                "part5_dieukien",
                "part6_fvdm_fmab",
                "part7_chidaothaotac",
                "part8_thuyetminhkt",
                "part9_cpfmea",
                "part10_ppap",
            ],
        )

        self.assertEqual(
            p_crawler.PartsAllCrawler.resolve_parts("all"),
            [s.code for s in common.list_part2_to_10_subsystems()],
        )
        self.assertEqual(p_crawler.PartsAllCrawler.resolve_parts("2"), ["part2_cpline"])
        self.assertEqual(p_crawler.PartsAllCrawler.resolve_parts("10"), ["part10_ppap"])
        self.assertEqual(
            p_crawler.PartsAllCrawler.resolve_parts("part3_banve,9"),
            ["part3_banve", "part9_cpfmea"],
        )

        for excluded in ("Tra cứu biên bản giáo dục", "bien ban giao duc", ""):
            with self.assertRaises(ValueError):
                p_crawler.PartsAllCrawler.resolve_parts(excluded)

        # CLI exclusion check without touching any workspace
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = p_crawler.main(["--part", "Tra cứu biên bản giáo dục", "--mode", "check"])
        self.assertEqual(rc, p_crawler.EXIT_ERROR)

    def test_delay_clamping_and_multi_scope_payloads(self) -> None:
        self.assertEqual(p_crawler.MIN_DELAY_SECONDS, 0.2)
        with tempfile.TemporaryDirectory() as tmp:
            crawler = p_crawler.PartsAllCrawler(
                storage_dir=tmp, delay=0.01, allow_zero_delay_for_test=False
            )
            self.assertEqual(crawler.delay, 0.2)
            self.assertEqual(crawler.max_workers, 1)

        # Part 3 dual scopes: 5302 active & 5304 cancelled
        u3_act, p3_act = p_crawler.build_subsystem_search_payload("part3_banve", scope="active", page_number=2)
        self.assertIn("action=5302", u3_act)
        self.assertEqual(p3_act["cboDrawingTypeId"], "")
        self.assertEqual(p3_act["isSearch"], "1")
        self.assertEqual(p3_act["edtPageNumber"], "2")

        u3_can, p3_can = p_crawler.build_subsystem_search_payload("part3_banve", scope="cancelled", page_number=1)
        self.assertIn("action=5304", u3_can)
        self.assertEqual(p3_can["cboDrawingTypeId"], "")

        # Part 7 dual scopes: 5320 cboDocStatus 1 & 2
        u7_act, p7_act = p_crawler.build_subsystem_search_payload("part7_chidaothaotac", scope="active", page_number=1)
        u7_can, p7_can = p_crawler.build_subsystem_search_payload("part7_chidaothaotac", scope="cancelled", page_number=1)
        self.assertIn("action=5320", u7_act)
        self.assertIn("action=5320", u7_can)
        self.assertEqual(p7_act["cboDocStatus"], "1")
        self.assertEqual(p7_can["cboDocStatus"], "2")
        self.assertEqual(p7_act["cboStandardizeStatus"], "0")


# ---------------------------------------------------------------------------
# 2. Parsers for All 9 Subsystems (Parts 2..10) & Detail Popups
# ---------------------------------------------------------------------------


class TestParts2To10Parsers(unittest.TestCase):
    def test_parsers_for_all_9_subsystems_and_popups(self) -> None:
        # Part 2: table.gridtable1, 14 cols
        html_p2 = """<!DOCTYPE html><html><body>
        <span id="spanTotalPage">3</span><span id="spanTotalRow">27</span>
        <table class="gridtable1">
          <tr>
            <th>STT</th><th>Số chỉ thị</th><th>Mã hàng</th><th>Số quản lý</th>
            <th>Tên chỉ thị</th><th>Bộ môn</th><th>Trạng thái</th><th>Ngày phát hành</th>
            <th>C8</th><th>C9</th><th>C10</th><th>C11</th><th>C12</th><th>File</th>
          </tr>
          <tr>
            <td>1</td><td>CP-CHG-001</td><td>MTR-100</td><td>QL-CP-01</td>
            <td>Thay đổi line Đ01</td><td>Phòng KT</td><td>Đang hiệu lực</td><td>2026-11-01</td>
            <td>a</td><td>b</td><td>c</td><td>d</td><td>e</td>
            <td><a href="http://192.168.40.23/TLCTSX/CPLine/cp01.pdf" title="cp01.pdf">Xem</a></td>
          </tr>
        </table></body></html>"""
        p2 = p_crawler.parse_subsystem_search_page("part2_cpline", html_p2)
        self.assertEqual(p2["total_pages"], 3)
        self.assertEqual(p2["expected_count"], 27)
        self.assertEqual(len(p2["records"]), 1)
        self.assertEqual(p2["records"][0]["doc_no"], "CP-CHG-001")
        self.assertEqual(p2["records"][0]["item_code"], "MTR-100")
        self.assertEqual(p2["records"][0]["attachments"][0]["original_filename"], "cp01.pdf")

        # Part 3: #list_table, 12 cols, active & cancelled scopes
        html_p3 = """<!DOCTYPE html><html><body>
        <span id="spanTotalPage">2</span>
        <table id="list_table">
          <tr>
            <th>STT</th><th>Mã bản vẽ</th><th>Mã linh kiện</th><th>Tên bản vẽ</th>
            <th>Bộ phận</th><th>Ngày</th><th>C6</th><th>C7</th><th>C8</th><th>C9</th><th>C10</th><th>File</th>
          </tr>
          <tr>
            <td>1</td><td>DWG-301</td><td>COMP-301</td><td>Bản vẽ trục 部品</td>
            <td>Thiết kế</td><td>2026-10-10</td><td>1</td><td>2</td><td>3</td><td>4</td><td>5</td>
            <td><a href="http://192.168.40.23/TLCTSX/BanVe/dwg301.pdf" title="dwg301.pdf">DWG-301</a></td>
          </tr>
        </table></body></html>"""
        p3_act = p_crawler.parse_subsystem_search_page("part3_banve", html_p3, scope="active")
        p3_can = p_crawler.parse_subsystem_search_page("part3_banve", html_p3, scope="cancelled")
        self.assertEqual(p3_act["records"][0]["status"], "Đang hiệu lực")
        self.assertEqual(p3_can["records"][0]["status"], "Đã hủy")
        self.assertNotEqual(p3_act["records"][0]["record_uid"], p3_can["records"][0]["record_uid"])

        # Part 4: #list_table, 18 cols
        html_p4 = """<!DOCTYPE html><html><body><table id="list_table">
          <tr><th>STT</th><th>Mã chỉ thị</th><th>Tên chỉ thị</th><th>Nơi phát hành</th><th>Trạng thái</th>""" + "".join(
            f"<th>C{i}</th>" for i in range(5, 18)
        ) + """</tr>
          <tr><td>1</td><td>NL-401</td><td>Ngoại lệ ép</td><td>Sản xuất</td><td>Có hiệu lực</td>""" + "".join(
            f"<td>V{i}</td>" for i in range(5, 17)
        ) + """<td><a href="http://192.168.40.23/TLCTSX/NL/nl401.pdf">nl401.pdf</a></td></tr>
        </table></body></html>"""
        p4 = p_crawler.parse_subsystem_search_page("part4_ngoaile", html_p4)
        self.assertEqual(p4["records"][0]["doc_no"], "NL-401")
        self.assertEqual(len(p4["records"][0]["attachments"]), 1)

        # Part 5: #list_table, 11 cols
        html_p5 = """<!DOCTYPE html><html><body><table id="list_table">
          <tr><th>STT</th><th>Mã tài liệu</th><th>Mã sản phẩm</th><th>Tên biểu</th><th>Bộ môn</th><th>Trạng thái</th><th>C6</th><th>C7</th><th>C8</th><th>C9</th><th>File</th></tr>
          <tr><td>1</td><td>DK-501</td><td>MTR-501</td><td>Điều kiện nung</td><td>Kỹ thuật</td><td>Áp dụng</td><td>a</td><td>b</td><td>c</td><td>d</td><td><a href="http://192.168.40.23/TLCTSX/DK/dk501.xlsx">dk501.xlsx</a></td></tr>
        </table></body></html>"""
        p5 = p_crawler.parse_subsystem_search_page("part5_dieukien", html_p5)
        self.assertEqual(p5["records"][0]["doc_no"], "DK-501")
        self.assertEqual(p5["records"][0]["item_code"], "MTR-501")

        # Part 6: #list_table, 2-row merged header, 11 data cols
        html_p6 = """<!DOCTYPE html><html><body><table id="list_table">
          <thead>
            <tr>
              <th rowspan="2">STT</th>
              <th rowspan="2">Mã tài liệu</th>
              <th colspan="2">Thông tin sản phẩm</th>
              <th rowspan="2">Bộ môn</th>
              <th rowspan="2">Trạng thái</th>
              <th colspan="4">Chi tiết</th>
              <th rowspan="2">File</th>
            </tr>
            <tr>
              <th>Mã hàng</th><th>Tên</th>
              <th>C6</th><th>C7</th><th>C8</th><th>C9</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>1</td><td>FVDM-601</td><td>MTR-601</td><td>Hình mẫu A</td>
              <td>QC</td><td>OK</td><td>x1</td><td>x2</td><td>x3</td><td>x4</td>
              <td><a href="http://192.168.40.23/TLCTSX/FVDM/fvdm601.pdf">fvdm601.pdf</a></td>
            </tr>
          </tbody>
        </table></body></html>"""
        p6 = p_crawler.parse_subsystem_search_page("part6_fvdm_fmab", html_p6)
        self.assertEqual(p6["records"][0]["doc_no"], "FVDM-601")
        self.assertEqual(p6["records"][0]["item_code"], "MTR-601")
        self.assertEqual(p6["records"][0]["title"], "Hình mẫu A")
        self.assertIn("Thông tin sản phẩm - Mã hàng", p6["records"][0]["extra"]["columns"])

        # Part 7: #list_table, 20 cols, active & cancelled scopes
        html_p7 = """<!DOCTYPE html><html><body><table id="list_table">
          <tr><th>STT</th><th>Mã chỉ đạo</th><th>Tên chỉ đạo</th><th>Bộ phận</th>""" + "".join(
            f"<th>C{i}</th>" for i in range(4, 20)
        ) + """</tr>
          <tr><td>1</td><td>CDTT-701</td><td>Thao tác quấn</td><td>Lắp ráp</td>""" + "".join(
            f"<td>V{i}</td>" for i in range(4, 19)
        ) + """<td><a href="http://192.168.40.23/TLCTSX/CDTT/cd701.pdf">cd701.pdf</a></td></tr>
        </table></body></html>"""
        p7_act = p_crawler.parse_subsystem_search_page("part7_chidaothaotac", html_p7, scope="active")
        p7_can = p_crawler.parse_subsystem_search_page("part7_chidaothaotac", html_p7, scope="cancelled")
        self.assertEqual(p7_act["records"][0]["status"], "Đang hiệu lực")
        self.assertEqual(p7_can["records"][0]["status"], "Đã hủy")

        # Part 8: #list_table, 2-row merged header, 19 data cols
        html_p8 = """<!DOCTYPE html><html><body><table id="list_table">
          <thead>
            <tr>
              <th rowspan="2">STT</th>
              <th rowspan="2">Mã tài liệu</th>
              <th colspan="2">Kiểm tra</th>
              <th rowspan="2">Bộ môn</th>
              <th rowspan="2">Trạng thái</th>
              <th colspan="12">Thông số</th>
              <th rowspan="2">Tài liệu</th>
            </tr>
            <tr>
              <th>Mã hàng</th><th>Nội dung</th>""" + "".join(f"<th>P{i}</th>" for i in range(1, 13)) + """
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>1</td><td>TMKT-801</td><td>MTR-801</td><td>Thuyết minh đo</td>
              <td>QA</td><td>Hiệu lực</td>""" + "".join(f"<td>{i}</td>" for i in range(1, 13)) + """
              <td><a href="http://192.168.40.23/TLCTSX/TMKT/tm801.pdf">tm801.pdf</a></td>
            </tr>
          </tbody>
        </table></body></html>"""
        p8 = p_crawler.parse_subsystem_search_page("part8_thuyetminhkt", html_p8)
        self.assertEqual(p8["records"][0]["doc_no"], "TMKT-801")
        self.assertEqual(p8["records"][0]["item_code"], "MTR-801")
        self.assertIn("Kiểm tra - Nội dung", p8["records"][0]["extra"]["columns"])

        # Part 9: #tblList paired rows + viewDetail(docId)
        html_p9 = """<!DOCTYPE html><html><body>
        <span id="spanTotalPage">1</span>
        <table id="tblList">
          <tr name="list_item"><td><table><tr>
            <td>1</td><td><span class="toggle-text"><font>MTR-901</font></span></td>
            <td>Motor FMEA</td><td>P1</td><td>C1</td><td>FMEA</td><td>Phòng QA</td><td>Có</td><td>Cust9</td>
            <td><button type="button" onclick="viewDetail('DOC9001')">Chi tiết</button></td>
          </tr></table></td></tr>
          <tr name="item" class="item-row"><td>
            <table class="tblItem"><tr><th colspan="2">CP - FMEA</th></tr>
              <tr><td>FMEA-901</td><td><a href="http://192.168.40.23/TLCTSX/FMEA/fmea901.xlsx" title="fmea901.xlsx">FMEA-901</a></td></tr>
            </table>
          </td></tr>
        </table></body></html>"""
        p9 = p_crawler.parse_subsystem_search_page("part9_cpfmea", html_p9)
        self.assertEqual(len(p9["records"]), 1)
        self.assertEqual(p9["records"][0]["item_code"], "MTR-901")
        self.assertEqual(p9["records"][0]["detail_doc_ids"], ["DOC9001"])

        popup_p9 = """<!DOCTYPE html><html><body><table>
          <tr><th>Mã FMEA</th><td>FMEA-901-REV2</td></tr>
          <tr><th>Tài liệu</th><td><a href="http://192.168.40.23/TLCTSX/FMEA/popup_901.pdf" title="popup_901.pdf">Download</a></td></tr>
        </table></body></html>"""
        parsed_popup9 = p_crawler.parse_detail_popup_html("part9_cpfmea", popup_p9)
        self.assertEqual(parsed_popup9["extra_fields"]["Mã FMEA"], "FMEA-901-REV2")
        self.assertEqual(parsed_popup9["attachments"][0]["original_filename"], "popup_901.pdf")

        # Part 10: #list_table 11 cols + viewDetail(docId)
        html_p10 = """<!DOCTYPE html><html><body><table id="list_table">
          <tr>
            <th>STT</th><th>Mã PPAP</th><th>Mã hàng</th><th>Tên PPAP</th>
            <th>Bộ môn</th><th>Trạng thái</th><th>C6</th><th>C7</th><th>C8</th><th>C9</th><th>Chi tiết</th>
          </tr>
          <tr>
            <td>1</td><td>PPAP-101</td><td>MTR-101</td><td>Hồ sơ PPAP A</td>
            <td>QA</td><td>Đã duyệt</td><td>1</td><td>2</td><td>3</td><td>4</td>
            <td><a href="javascript:void(0)" onclick="viewDetail('PPAP77')">Xem</a></td>
          </tr>
        </table></body></html>"""
        p10 = p_crawler.parse_subsystem_search_page("part10_ppap", html_p10)
        self.assertEqual(p10["records"][0]["doc_no"], "PPAP-101")
        self.assertEqual(p10["records"][0]["detail_doc_ids"], ["PPAP77"])

        popup_p10 = """<!DOCTYPE html><html><body><table>
          <tr><th>Phiên bản</th><td>Level 3</td></tr>
          <tr><th>Thư mục</th><td><a href="javascript:void(0)" onclick="window.open('https://192.168.40.23/TLCTSX/PPAP/Folder101')" title="Folder101">Mở</a></td></tr>
        </table></body></html>"""
        parsed_popup10 = p_crawler.parse_detail_popup_html("part10_ppap", popup_p10)
        self.assertEqual(parsed_popup10["extra_fields"]["Phiên bản"], "Level 3")
        self.assertEqual(
            parsed_popup10["attachments"][0]["source_url"],
            "https://192.168.40.23/TLCTSX/PPAP/Folder101",
        )


# ---------------------------------------------------------------------------
# 3. IIS Directory Listing Expansion & Cross-Part Global url_cache
# ---------------------------------------------------------------------------


class TestIISDirectoryAndGlobalDeduplication(unittest.TestCase):
    def test_iis_directory_detection_parsing_and_max_depth_2(self) -> None:
        dir_url = "https://192.168.40.23/TLCTSX/PPAP/Pkg1/"
        dir_html = """<html><head><title>192.168.40.23 - /TLCTSX/PPAP/Pkg1/</title></head>
        <body><H1>192.168.40.23 - /TLCTSX/PPAP/Pkg1/</H1><hr><pre>
        <A HREF="/TLCTSX/PPAP/">[To Parent Directory]</A><br>
        <A HREF="../">../</A><br>
        <A HREF="?C=N;O=D">Name</A>
        <A HREF="?C=M;O=A">Modified</A>
        <A HREF="/TLCTSX/PPAP/Pkg1/Sub1/">Sub1/</A><br>
        <A HREF="/TLCTSX/PPAP/Pkg1/root_leaf.pdf">root_leaf.pdf</A><br>
        </pre><hr></body></html>"""

        self.assertTrue(p_crawler.is_iis_directory_listing("text/html; charset=utf-8", dir_html))
        self.assertFalse(p_crawler.is_iis_directory_listing("application/pdf", dir_html))
        self.assertFalse(
            p_crawler.is_iis_directory_listing(
                "text/html",
                "<html><body><form action='j_security_check'>[To Parent Directory]</form></body></html>",
            )
        )

        links = p_crawler.parse_iis_directory_links(dir_url, dir_html)
        self.assertEqual(
            links,
            [
                "https://192.168.40.23/TLCTSX/PPAP/Pkg1/Sub1/",
                "https://192.168.40.23/TLCTSX/PPAP/Pkg1/root_leaf.pdf",
            ],
        )

        # End-to-end mocked Part 10 crawl with IIS directory expansion (depth 0 -> depth 1, stops at depth 2)
        xlsx_p10 = _make_xlsx_bytes([["STT", "Code"], [1, "PPAP-DIR"]])
        search_p10 = """<!DOCTYPE html><html><body><span id="spanTotalPage">1</span>
        <table id="list_table">
          <tr><th>STT</th><th>Mã PPAP</th><th>Mã hàng</th><th>Tên PPAP</th><th>C4</th><th>C5</th><th>C6</th><th>C7</th><th>C8</th><th>C9</th><th>File</th></tr>
          <tr><td>1</td><td>PPAP-DIR</td><td>MTR-D1</td><td>Gói PPAP</td><td>QA</td><td>OK</td><td>a</td><td>b</td><td>c</td><td>d</td>
          <td><a href="https://192.168.40.23/TLCTSX/PPAP/Pkg1" title="Pkg1">[EN]</a></td></tr>
        </table></body></html>"""

        sub1_html = """<html><head><title>192.168.40.23 - /TLCTSX/PPAP/Pkg1/Sub1/</title></head>
        <body><pre>
        <A HREF="/TLCTSX/PPAP/Pkg1/">[To Parent Directory]</A>
        <A HREF="/TLCTSX/PPAP/Pkg1/Sub1/nested_leaf.xlsx">nested_leaf.xlsx</A>
        <A HREF="/TLCTSX/PPAP/Pkg1/Sub1/TooDeep/">TooDeep/</A>
        </pre></body></html>"""

        toodeep_html = """<html><head><title>192.168.40.23 - /TLCTSX/PPAP/Pkg1/Sub1/TooDeep/</title></head>
        <body><pre>
        <A HREF="/TLCTSX/PPAP/Pkg1/Sub1/">[To Parent Directory]</A>
        <A HREF="/TLCTSX/PPAP/Pkg1/Sub1/TooDeep/ignored_depth2.pdf">ignored_depth2.pdf</A>
        </pre></body></html>"""

        def _handler(method: str, url: str, kwargs: Dict[str, Any]) -> _FakeResponse:
            if method == "POST" and "action=5404" in url:
                return _FakeResponse(200, content=xlsx_p10)
            if method == "POST" and "action=5401" in url:
                return _FakeResponse(200, text=search_p10, headers={"Content-Type": "text/html"})
            if method == "GET" and url.rstrip("/") == "https://192.168.40.23/TLCTSX/PPAP/Pkg1":
                return _FakeResponse(200, text=dir_html, headers={"Content-Type": "text/html"}, url=dir_url)
            if method == "GET" and url == "https://192.168.40.23/TLCTSX/PPAP/Pkg1/Sub1/":
                return _FakeResponse(200, text=sub1_html, headers={"Content-Type": "text/html"}, url=url)
            if method == "GET" and url == "https://192.168.40.23/TLCTSX/PPAP/Pkg1/Sub1/TooDeep/":
                return _FakeResponse(200, text=toodeep_html, headers={"Content-Type": "text/html"}, url=url)
            if method == "GET" and url.endswith("root_leaf.pdf"):
                return _FakeResponse(200, content=b"%PDF-1.4 ROOT", headers={"Content-Type": "application/pdf"})
            if method == "GET" and url.endswith("nested_leaf.xlsx"):
                return _FakeResponse(200, content=b"PK\x03\x04NESTED", headers={"Content-Type": "application/octet-stream"})
            return _FakeResponse(404)

        with tempfile.TemporaryDirectory() as tmp:
            sess = _FakeSession(_handler)
            crawler = p_crawler.PartsAllCrawler(
                storage_dir=tmp,
                delay=0.0,
                session=sess,  # type: ignore[arg-type]
                file_session=sess,  # type: ignore[arg-type]
                min_free_gb=0.0,
                allow_zero_delay_for_test=True,
            )
            res = crawler.run(part="10", mode="crawl", skip_detail_popups=True)
            self.assertEqual(res["exit_code"], p_crawler.EXIT_OK)

            # Verify verify=False on all 192.168.40.23 requests
            ip_calls = [kw for _m, u, kw in sess.calls if "192.168.40.23" in u]
            self.assertTrue(len(ip_calls) >= 4)
            for kw in ip_calls:
                self.assertIs(kw.get("verify"), False)

            # Verify placeholder directory row was replaced by leaf files only (depth <= 1 expanded, depth 2 skipped)
            reader = lookup_app.OfflineCatalogReader(tmp)
            recs = reader.search_records(subsystem_code="part10_ppap")
            self.assertEqual(len(recs), 1)
            atts = reader.get_record_attachments(recs[0]["record_uid"])
            names = sorted(a["original_filename"] for a in atts)
            self.assertEqual(names, ["nested_leaf.xlsx", "root_leaf.pdf"])
            for a in atts:
                self.assertTrue(a["file_exists"])

    def test_cross_part_global_url_cache_dedup_and_copy_fallback(self) -> None:
        shared_url = "http://192.168.40.23/TLCTSX/Shared/Global Std.pdf"
        shared_bytes = b"%PDF-1.4 GLOBAL_SHARED_BYTES_999"

        xlsx_p3 = _make_xlsx_bytes([["STT", "Code"], [1, "DWG-S1"]])
        html_p3 = f"""<!DOCTYPE html><html><body><span id="spanTotalPage">1</span>
        <table id="list_table">
          <tr><th>STT</th><th>Mã bản vẽ</th><th>Mã linh kiện</th><th>Tên bản vẽ</th><th>C4</th><th>C5</th><th>C6</th><th>C7</th><th>C8</th><th>C9</th><th>C10</th><th>File</th></tr>
          <tr><td>1</td><td>DWG-S1</td><td>MTR-S1</td><td>Bản vẽ dùng chung</td><td>KT</td><td>2026</td><td>1</td><td>2</td><td>3</td><td>4</td><td>5</td>
          <td><a href="{shared_url}" title="Global Std.pdf">DWG-S1</a></td></tr>
        </table></body></html>"""

        xlsx_p9 = _make_xlsx_bytes([["STT", "Code"], [1, "FMEA-S1"]])
        html_p9 = f"""<!DOCTYPE html><html><body><span id="spanTotalPage">1</span>
        <table id="tblList">
          <tr name="list_item"><td><table><tr>
            <td>1</td><td><span class="toggle-text"><font>MTR-S1</font></span></td>
            <td>Motor</td><td>P1</td><td>C1</td><td>FMEA</td><td>QA</td><td>Có</td><td>KH</td><td></td>
          </tr></table></td></tr>
          <tr name="item" class="item-row"><td>
            <table class="tblItem"><tr><th colspan="2">CP - FMEA</th></tr>
              <tr><td>Doc</td><td><a href="{shared_url}" title="Global Std.pdf">FMEA-S1</a></td></tr>
            </table>
          </td></tr>
        </table></body></html>"""

        def _handler(method: str, url: str, kwargs: Dict[str, Any]) -> _FakeResponse:
            if method == "POST" and ("action=5305" in url or "action=5504" in url):
                return _FakeResponse(200, content=xlsx_p3 if "5305" in url else xlsx_p9)
            if method == "POST" and "action=5302" in url:
                return _FakeResponse(200, text=html_p3, headers={"Content-Type": "text/html"})
            if method == "POST" and "action=5304" in url:
                return _FakeResponse(200, text="<table id='list_table'></table>", headers={"Content-Type": "text/html"})
            if method == "POST" and "action=5501" in url:
                return _FakeResponse(200, text=html_p9, headers={"Content-Type": "text/html"})
            if method == "GET":
                raise AssertionError(f"Unexpected HTTP GET for cached URL: {url}")
            return _FakeResponse(404)

        with tempfile.TemporaryDirectory() as tmp:
            # Seed Part 1 with shared_url already downloaded
            p1_exporter.upsert_part1_records(
                tmp,
                [
                    {
                        "record_uid": "p1_seed_1",
                        "item_code": "MTR-S1",
                        "title": "Part 1 Seed",
                        "attachments": [
                            {
                                "original_filename": "Global Std.pdf",
                                "source_url": p_crawler.encode_attachment_url(shared_url),
                                "content_bytes": shared_bytes,
                                "remote_etag": '"g1"',
                            }
                        ],
                    }
                ],
            )

            sess = _FakeSession(_handler)
            crawler = p_crawler.PartsAllCrawler(
                storage_dir=tmp,
                delay=0.0,
                session=sess,  # type: ignore[arg-type]
                file_session=sess,  # type: ignore[arg-type]
                min_free_gb=0.0,
                allow_zero_delay_for_test=True,
            )
            res = crawler.run(part="3,9", mode="crawl", skip_detail_popups=True)
            self.assertEqual(res["exit_code"], p_crawler.EXIT_OK)
            self.assertEqual([c for c in sess.calls if c[0] == "GET"], [])

            reader = lookup_app.OfflineCatalogReader(tmp)
            p1_recs = reader.search_records(subsystem_code="part1_bo234")
            self.assertEqual(len(p1_recs), 1)
            p1_atts = reader.get_record_attachments(p1_recs[0]["record_uid"])
            self.assertEqual(len(p1_atts), 1)
            seed_relpath = p1_atts[0]["local_relpath"]
            for scode, folder_prefix in (("part3_banve", "03_Ban_Ve_Linh_Kien"), ("part9_cpfmea", "09_CP_FMEA")):
                recs = reader.search_records(subsystem_code=scode)
                self.assertEqual(len(recs), 1)
                atts = reader.get_record_attachments(recs[0]["record_uid"])
                self.assertEqual(len(atts), 1)
                self.assertTrue(atts[0]["file_exists"])
                self.assertEqual(atts[0]["local_relpath"], seed_relpath)
                self.assertEqual(Path(atts[0]["abs_path"]).read_bytes(), shared_bytes)
                self.assertFalse((Path(tmp) / folder_prefix / "files").exists() and any((Path(tmp) / folder_prefix / "files").rglob("*.pdf")))

        # Second check: canonical URL sharing needs zero os.link/copy2 syscalls across parts
        with tempfile.TemporaryDirectory() as tmp2:
            p1_exporter.upsert_part1_records(
                tmp2,
                [
                    {
                        "record_uid": "p1_seed_2",
                        "item_code": "MTR-S1",
                        "attachments": [
                            {
                                "original_filename": "Global Std.pdf",
                                "source_url": p_crawler.encode_attachment_url(shared_url),
                                "content_bytes": shared_bytes,
                            }
                        ],
                    }
                ],
            )
            sess2 = _FakeSession(_handler)
            crawler2 = p_crawler.PartsAllCrawler(
                storage_dir=tmp2,
                delay=0.0,
                session=sess2,  # type: ignore[arg-type]
                file_session=sess2,  # type: ignore[arg-type]
                min_free_gb=0.0,
                allow_zero_delay_for_test=True,
            )
            with patch("part1_bo234_crawler.os.link", side_effect=AssertionError("should not hardlink")) as _:
                res2 = crawler2.run(part="3", mode="crawl", skip_detail_popups=True)
            self.assertEqual(res2["exit_code"], p_crawler.EXIT_OK)
            self.assertEqual([c for c in sess2.calls if c[0] == "GET"], [])
            reader2 = lookup_app.OfflineCatalogReader(tmp2)
            p3_recs2 = reader2.search_records(subsystem_code="part3_banve")
            self.assertEqual(len(p3_recs2), 1)
            p3_atts2 = reader2.get_record_attachments(p3_recs2[0]["record_uid"])
            self.assertEqual(len(p3_atts2), 1)
            self.assertTrue(p3_atts2[0]["file_exists"])
            self.assertEqual(Path(p3_atts2[0]["abs_path"]).read_bytes(), shared_bytes)


# ---------------------------------------------------------------------------
# 4. parts_all_exporter, OfflineCatalogReader Multi-Part & PartsAllCrawler Lifecycle
# ---------------------------------------------------------------------------


class TestPartsAllExporterReaderAndLifecycle(unittest.TestCase):
    def test_parts_all_exporter_reader_multifilter_cross_links_and_args(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p1_exporter.upsert_records(
                tmp,
                [
                    {
                        "record_uid": "p1_u1",
                        "item_code": "MTR-X10",
                        "doc_no": "B234-10",
                        "title": "Bộ 2.3.4 Động cơ X10",
                        "department": "Phòng KT",
                        "status": "Có",
                        "extra": {"ref": "DWG-X10"},
                        "attachments": [
                            {
                                "original_filename": "b234_x10.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/b234_x10.pdf",
                                "content_bytes": b"%PDF-1.4 P1",
                            }
                        ],
                    }
                ],
                subsystem_code="part1_bo234",
            )
            p1_exporter.upsert_records(
                tmp,
                [
                    {
                        "record_uid": "p3_u1",
                        "item_code": "MTR-X10",
                        "doc_no": "DWG-X10",
                        "title": "Bản vẽ linh kiện 部品 X10",
                        "department": "Thiết kế",
                        "status": "Đang hiệu lực",
                        "attachments": [
                            {
                                "original_filename": "dwg_x10.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/dwg_x10.pdf",
                                "content_bytes": b"%PDF-1.4 P3",
                            }
                        ],
                    }
                ],
                subsystem_code="part3_banve",
            )
            p1_exporter.upsert_records(
                tmp,
                [
                    {
                        "record_uid": "p9_u1",
                        "item_code": "MTR-X10",
                        "doc_no": "FMEA-X10",
                        "title": "CP-FMEA cho X10",
                        "department": "QA",
                        "status": "Có",
                        "attachments": [
                            {
                                "original_filename": "err9.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/err9.pdf",
                                "download_status": "failed",
                                "http_status": 500,
                                "error_message": "HTTP 500",
                            }
                        ],
                    }
                ],
                subsystem_code="part9_cpfmea",
            )

            # Per-subsystem export
            sub_exp = p_exporter.export_subsystem_outputs(tmp, "part3_banve")
            self.assertTrue(Path(sub_exp["csv_path"]).is_file())
            self.assertTrue(Path(sub_exp["xlsx_path"]).is_file())
            self.assertTrue(Path(sub_exp["reconciliation_csv_path"]).is_file())
            self.assertEqual(Path(sub_exp["csv_path"]).name, "part3_banve_summary.csv")
            self.assertEqual(Path(sub_exp["reconciliation_csv_path"]).name, "part3_banve_reconciliation.csv")

            wb_sub = openpyxl.load_workbook(sub_exp["xlsx_path"])
            try:
                self.assertEqual(wb_sub.sheetnames, ["Records", "Attachments", "Reconciliation", "CrossLinks"])
            finally:
                wb_sub.close()

            # Unified all-parts export via CLI
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = p_exporter.main(["--storage-dir", tmp, "--part", "all", "--export-only"])
            self.assertEqual(rc, 0)
            all_dir = Path(tmp) / "exports_all"
            all_csv = all_dir / "all_parts_summary.csv"
            all_xlsx = all_dir / "all_parts_summary.xlsx"
            all_recon = all_dir / "all_parts_reconciliation.csv"
            self.assertTrue(all_csv.is_file())
            self.assertTrue(all_xlsx.is_file())
            self.assertTrue(all_recon.is_file())

            with all_csv.open("r", encoding="utf-8-sig", newline="") as fh:
                all_rows = list(csv.DictReader(fh))
            self.assertEqual(len(all_rows), 3)
            self.assertEqual(
                {r["subsystem_code"] for r in all_rows},
                {"part1_bo234", "part3_banve", "part9_cpfmea"},
            )

            with all_recon.open("r", encoding="utf-8-sig", newline="") as fh:
                recon_rows = list(csv.DictReader(fh))
            summary_subs = [r["subsystem_code"] for r in recon_rows if r["row_kind"] == "SUMMARY"]
            self.assertEqual(len(summary_subs), 10)
            self.assertTrue(any(r["row_kind"] == "ALL_PARTS_TOTAL" for r in recon_rows))
            self.assertTrue(any(r["row_kind"] == "ERROR_ITEM" and r["subsystem_code"] == "part9_cpfmea" for r in recon_rows))

            wb_all = openpyxl.load_workbook(str(all_xlsx), read_only=True)
            try:
                self.assertEqual(wb_all.sheetnames, ["Summary", "Records", "CrossLinks"])
                summary_vals = list(wb_all["Summary"].iter_rows(values_only=True))
                # header + 10 subsystems + ALL_PARTS_TOTAL
                self.assertEqual(len(summary_vals), 12)
            finally:
                wb_all.close()

            # OfflineCatalogReader multi-subsystem search, filter options, cross-links, and reconciliation
            reader = lookup_app.OfflineCatalogReader(tmp)
            all_hits = reader.search_records(query="mtr-x10", subsystem_code="ALL")
            self.assertEqual(len(all_hits), 3)
            self.assertTrue(all(h.get("subsystem_name") for h in all_hits))

            p3_hits = reader.search_records(query="部品", subsystem_code="part3_banve")
            self.assertEqual([h["record_uid"] for h in p3_hits], ["p3_u1"])

            opts_all = reader.get_filter_options("")
            self.assertTrue({"Phòng KT", "Thiết kế", "QA"}.issubset(set(opts_all["departments"])))
            opts_p3 = reader.get_filter_options("part3_banve")
            self.assertEqual(opts_p3["departments"], ["Thiết kế"])

            cross = reader.get_cross_links("p1_u1")
            rel_subs = {r["record_uid"]: r["subsystem_code"] for r in cross["related_records"]}
            self.assertEqual(rel_subs.get("p3_u1"), "part3_banve")
            self.assertEqual(rel_subs.get("p9_u1"), "part9_cpfmea")

            recon_summary = reader.get_reconciliation_summary()
            self.assertEqual(len(recon_summary["subsystem_summary"]), 10)
            by_code = {s["code"]: s for s in recon_summary["subsystem_summary"]}
            self.assertEqual(by_code["part1_bo234"]["record_count"], 1)
            self.assertEqual(by_code["part3_banve"]["record_count"], 1)
            self.assertEqual(by_code["part9_cpfmea"]["attachment_failed_count"], 1)

            # build_update_crawler_args for target_scope="all" vs "part1"
            args_all_inc = lookup_app.build_update_crawler_args(
                incremental=True, storage_dir=tmp, delay=0.2, target_scope="all"
            )
            self.assertEqual(args_all_inc[:4], ["--part", "all", "--mode", "update"])
            self.assertNotIn("--force-redownload-all", args_all_inc)

            args_all_force = lookup_app.build_update_crawler_args(
                incremental=False, storage_dir=tmp, delay=0.2, target_scope="all"
            )
            self.assertIn("--force-redownload-all", args_all_force)

            args_p1 = lookup_app.build_update_crawler_args(
                incremental=True, storage_dir=tmp, delay=1.5, target_scope="part1"
            )
            self.assertEqual(args_p1[:2], ["--mode", "update"])

            with self.assertRaises(ValueError):
                lookup_app.build_update_crawler_args(target_scope="Tra cứu biên bản giáo dục")

    def test_parts_all_crawler_pause_resume_incremental_and_offline_modes(self) -> None:
        xlsx_p2 = _make_xlsx_bytes([["STT", "Code"], [1, "CP-1"]])
        file_url = "http://192.168.40.23/TLCTSX/CPLine/cp_inc.pdf"
        html_p2 = f"""<!DOCTYPE html><html><body><span id="spanTotalPage">1</span>
        <table class="gridtable1">
          <tr><th>STT</th><th>Số chỉ thị</th><th>Mã hàng</th><th>Tên</th><th>Bộ môn</th><th>Trạng thái</th><th>C6</th><th>C7</th><th>C8</th><th>C9</th><th>C10</th><th>C11</th><th>C12</th><th>File</th></tr>
          <tr><td>1</td><td>CP-1</td><td>MTR-CP</td><td>Chỉ thị CP</td><td>KT</td><td>OK</td><td>1</td><td>2</td><td>3</td><td>4</td><td>5</td><td>6</td><td>7</td>
          <td><a href="{file_url}" title="cp_inc.pdf">CP-1</a></td></tr>
        </table></body></html>"""

        state_ctrl = {
            "expire_search": True,
            "bytes": b"%PDF-1.4 CP_V1",
            "etag": '"cp-v1"',
        }

        def _handler(method: str, url: str, kwargs: Dict[str, Any]) -> _FakeResponse:
            if method == "POST" and "action=5314" in url:
                return _FakeResponse(200, content=xlsx_p2)
            if method == "POST" and "action=5312" in url:
                if state_ctrl["expire_search"]:
                    return _FakeResponse(401, text="Unauthorized")
                return _FakeResponse(200, text=html_p2, headers={"Content-Type": "text/html"})
            if method == "HEAD" and "cp_inc.pdf" in url:
                return _FakeResponse(
                    200,
                    headers={
                        "Content-Length": str(len(state_ctrl["bytes"])),
                        "ETag": state_ctrl["etag"],
                        "Last-Modified": "Mon, 01 Dec 2026 00:00:00 GMT",
                    },
                )
            if method == "GET" and "cp_inc.pdf" in url:
                return _FakeResponse(
                    200,
                    content=state_ctrl["bytes"],
                    headers={
                        "Content-Type": "application/pdf",
                        "ETag": state_ctrl["etag"],
                        "Last-Modified": "Mon, 01 Dec 2026 00:00:00 GMT",
                    },
                )
            return _FakeResponse(404)

        with tempfile.TemporaryDirectory() as tmp:
            # 1. Offline --mode check & --mode reconcile without JSESSIONID/cookie
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("INTRAMART_COOKIE", None)
                os.environ.pop("INTRAMART_JSESSIONID", None)

                buf_chk = io.StringIO()
                with contextlib.redirect_stdout(buf_chk):
                    rc_chk = p_crawler.main(
                        ["--part", "2", "--mode", "check", "--storage-dir", tmp, "--min-free-gb", "0"]
                    )
                self.assertEqual(rc_chk, p_crawler.EXIT_OK)
                self.assertEqual(json.loads(buf_chk.getvalue())["mode"], "check")

                buf_rec = io.StringIO()
                with contextlib.redirect_stdout(buf_rec):
                    rc_rec = p_crawler.main(
                        ["--part", "2", "--mode", "reconcile", "--storage-dir", tmp]
                    )
                self.assertEqual(rc_rec, p_crawler.EXIT_OK)
                self.assertTrue((Path(tmp) / "exports_all" / "all_parts_summary.csv").is_file())

            # 2. Session expiry -> crawl_state_part2_cpline.json paused_session_expired (exit 3) -> resume
            sess = _FakeSession(_handler)
            crawler = p_crawler.PartsAllCrawler(
                storage_dir=tmp,
                delay=0.0,
                session=sess,  # type: ignore[arg-type]
                file_session=sess,  # type: ignore[arg-type]
                min_free_gb=0.0,
                incremental=True,
                allow_zero_delay_for_test=True,
            )
            r_pause = crawler.run(part="2", mode="crawl", run_id="p2_run")
            self.assertEqual(r_pause["exit_code"], p_crawler.EXIT_SESSION_EXPIRED)
            self.assertEqual(r_pause["status"], "paused_session_expired")

            state_file = Path(tmp) / "02_Ban_Chi_Thi_Thay_Doi_CP_Line" / "logs" / "crawl_state_part2_cpline.json"
            self.assertTrue(state_file.is_file())
            st_paused = p_crawler.load_crawl_state(state_file)
            assert st_paused is not None
            self.assertEqual(st_paused.status, "paused_session_expired")

            state_ctrl["expire_search"] = False
            r_resume = crawler.run(part="2", mode="resume")
            self.assertEqual(r_resume["exit_code"], p_crawler.EXIT_OK)
            self.assertEqual(r_resume["per_part"]["part2_cpline"]["run_downloaded"], 1)

            # 3. Incremental HEAD update unchanged -> 0 GETs
            sess.calls.clear()
            r_inc_same = crawler.run(part="2", mode="update", incremental=True, update_file_mode="check_changed")
            self.assertEqual(r_inc_same["exit_code"], p_crawler.EXIT_OK)
            self.assertEqual([c for c in sess.calls if c[0] == "GET"], [])
            self.assertEqual(r_inc_same["per_part"]["part2_cpline"]["skipped_unchanged"], 1)

            # 4. ETag + size change -> re-downloads new bytes
            state_ctrl["bytes"] = b"%PDF-1.4 CP_V2_UPDATED"
            state_ctrl["etag"] = '"cp-v2"'
            sess.calls.clear()
            r_inc_chg = crawler.run(part="2", mode="update", incremental=True, update_file_mode="check_changed")
            self.assertEqual(r_inc_chg["exit_code"], p_crawler.EXIT_OK)
            self.assertEqual(len([c for c in sess.calls if c[0] == "GET"]), 1)
            self.assertEqual(r_inc_chg["per_part"]["part2_cpline"]["run_downloaded"], 1)

            # 5. --force-redownload-all (incremental=False) ignores cache & ok status
            sess.calls.clear()
            with patch.dict(os.environ, {"INTRAMART_JSESSIONID": "DUMMY"}, clear=False):
                with patch.object(p_crawler, "build_intramart_session", return_value=sess):
                    buf_force = io.StringIO()
                    with contextlib.redirect_stdout(buf_force):
                        rc_force = p_crawler.main(
                            [
                                "--part",
                                "2",
                                "--mode",
                                "update",
                                "--storage-dir",
                                tmp,
                                "--force-redownload-all",
                                "--min-free-gb",
                                "0",
                            ]
                        )
            self.assertEqual(rc_force, p_crawler.EXIT_OK)
            force_out = json.loads(buf_force.getvalue())
            self.assertFalse(force_out["incremental"])
            self.assertEqual(force_out["per_part"]["part2_cpline"]["run_downloaded"], 1)
            self.assertEqual(force_out["per_part"]["part2_cpline"]["skipped_unchanged"], 0)
            self.assertEqual(len([c for c in sess.calls if c[0] == "GET"]), 1)


class TestParts2To10AdversarialRegressions(unittest.TestCase):
    def test_iis_directory_skips_percent_encoded_dot_segments(self) -> None:
        base_url = "https://192.168.40.23/TLCTSX/PPAP/Pkg1/"
        html = """<html><head><title>192.168.40.23 - /TLCTSX/PPAP/Pkg1/</title></head>
        <body><pre>
        <A HREF="%2e%2e/">parent_encoded</A>
        <A HREF="%2E%2E/%2e%2e/">grandparent_encoded</A>
        <A HREF="/TLCTSX/PPAP/Pkg1/Sub/%2e%2e/">self_via_dotdot</A>
        <A HREF="/TLCTSX/PPAP/Pkg1/valid.pdf">valid.pdf</A>
        </pre></body></html>"""
        links = p_crawler.parse_iis_directory_links(base_url, html)
        self.assertEqual(links, ["https://192.168.40.23/TLCTSX/PPAP/Pkg1/valid.pdf"])

    def test_iis_directory_child_http_404_persisted_as_failed_and_retried_on_resume(self) -> None:
        xlsx_p10 = _make_xlsx_bytes([["STT", "Code"], [1, "PPAP-DIR-ERR"]])
        search_p10 = """<!DOCTYPE html><html><body><span id="spanTotalPage">1</span>
        <table id="list_table">
          <tr><th>STT</th><th>Mã PPAP</th><th>Mã hàng</th><th>Tên</th><th>C4</th><th>C5</th><th>C6</th><th>C7</th><th>C8</th><th>C9</th><th>File</th></tr>
          <tr><td>1</td><td>PPAP-DIR-ERR</td><td>M1</td><td>Dir With 404</td><td>QA</td><td>OK</td><td>a</td><td>b</td><td>c</td><td>d</td>
          <td><a href="https://192.168.40.23/TLCTSX/PPAP/PkgErr" title="PkgErr">[EN]</a></td></tr>
        </table></body></html>"""

        dir_html = """<html><head><title>192.168.40.23 - /TLCTSX/PPAP/PkgErr/</title></head>
        <body><pre>
        <A HREF="/TLCTSX/PPAP/">[To Parent Directory]</A>
        <A HREF="/TLCTSX/PPAP/PkgErr/ok.pdf">ok.pdf</A>
        <A HREF="/TLCTSX/PPAP/PkgErr/bad_404.pdf">bad_404.pdf</A>
        </pre></body></html>"""

        fix_flag = {"fixed": False}

        def _handler(method: str, url: str, kwargs: Dict[str, Any]) -> _FakeResponse:
            if method == "POST" and "action=5404" in url:
                return _FakeResponse(200, content=xlsx_p10)
            if method == "POST" and "action=5401" in url:
                return _FakeResponse(200, text=search_p10, headers={"Content-Type": "text/html"})
            if method == "GET" and url.rstrip("/") == "https://192.168.40.23/TLCTSX/PPAP/PkgErr":
                return _FakeResponse(
                    200,
                    text=dir_html,
                    headers={"Content-Type": "text/html"},
                    url="https://192.168.40.23/TLCTSX/PPAP/PkgErr/",
                )
            if method == "GET" and url.endswith("ok.pdf"):
                return _FakeResponse(200, content=b"%PDF-1.4 OK", headers={"Content-Type": "application/pdf"})
            if method == "GET" and url.endswith("bad_404.pdf"):
                if fix_flag["fixed"]:
                    return _FakeResponse(200, content=b"%PDF-1.4 FIXED", headers={"Content-Type": "application/pdf"})
                return _FakeResponse(404, text="Not Found")
            return _FakeResponse(404)

        with tempfile.TemporaryDirectory() as tmp:
            sess = _FakeSession(_handler)
            crawler = p_crawler.PartsAllCrawler(
                storage_dir=tmp,
                delay=0.0,
                session=sess,  # type: ignore[arg-type]
                file_session=sess,  # type: ignore[arg-type]
                min_free_gb=0.0,
                allow_zero_delay_for_test=True,
                skip_detail_popups=True,
            )
            r1 = crawler.run(part="10", mode="crawl")
            p10_r1 = r1["per_part"]["part10_ppap"]
            self.assertEqual(p10_r1["downloaded_files"], 1)
            self.assertEqual(p10_r1["failed_files"], 1)
            self.assertEqual(p10_r1["status"], "completed_with_errors")

            recon_csv = Path(p10_r1["export"]["reconciliation_csv_path"])
            with recon_csv.open("r", encoding="utf-8-sig", newline="") as fh:
                recon_rows = list(csv.DictReader(fh))
            err_items = [r for r in recon_rows if r["row_kind"] == "ERROR_ITEM"]
            self.assertEqual(len(err_items), 1)
            self.assertEqual(err_items[0]["original_filename"], "bad_404.pdf")
            self.assertEqual(err_items[0]["http_status"], "404")

            # Now fix bad_404.pdf and resume -> should retry bad_404.pdf and succeed
            fix_flag["fixed"] = True
            r2 = crawler.run(part="10", mode="resume")
            p10_r2 = r2["per_part"]["part10_ppap"]
            self.assertEqual(p10_r2["downloaded_files"], 2)
            self.assertEqual(p10_r2["failed_files"], 0)
            self.assertEqual(p10_r2["status"], "completed")

    def test_skip_scan_and_skip_vdm_attachments_downloads_fileserver_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p1_exporter.upsert_records(
                tmp,
                [
                    {
                        "record_uid": "p7_partial_1",
                        "item_code": "CD-701",
                        "doc_no": "CD-701",
                        "title": "Chi dao thao tac 701",
                        "attachments": [
                            {
                                "original_filename": "fileserver_ok.pdf",
                                "source_url": "http://192.168.40.23/TLCTSX/CDTT/fileserver_ok.pdf",
                            },
                            {
                                "original_filename": "vdm_deferred.pdf",
                                "source_url": "http://vdm-intramart/imart/DOCServlet?action=99&id=1",
                            },
                        ],
                    }
                ],
                subsystem_code="part7_chidaothaotac",
            )
            ws = p_exporter.ensure_subsystem_workspace(tmp, "part7_chidaothaotac")
            st_partial = p_crawler.CrawlState(
                run_id="p7_partial",
                subsystem_code="part7_chidaothaotac",
                status="paused_session_expired",
                current_page=119,
                total_pages=136,
                completed_scopes=[],
            )
            p_crawler.save_crawl_state(
                st_partial, ws["logs"] / "crawl_state_part7_chidaothaotac.json"
            )

            def _file_handler(method: str, url: str, kwargs: Dict[str, Any]) -> _FakeResponse:
                if "vdm-intramart" in url:
                    raise AssertionError(f"Unexpected vdm-intramart call: {method} {url}")
                if method == "GET" and "fileserver_ok.pdf" in url:
                    return _FakeResponse(
                        200,
                        content=b"%PDF-1.4 FILESERVER_ONLY",
                        headers={"Content-Type": "application/pdf"},
                    )
                return _FakeResponse(404)

            file_sess = _FakeSession(_file_handler)
            crawler = p_crawler.PartsAllCrawler(
                storage_dir=tmp,
                delay=0.0,
                session=None,
                file_session=file_sess,  # type: ignore[arg-type]
                min_free_gb=0.0,
                allow_zero_delay_for_test=True,
            )
            res = crawler.run(
                part="7",
                mode="resume",
                skip_scan=True,
                skip_vdm_attachments=True,
            )
            self.assertEqual(res["exit_code"], p_crawler.EXIT_OK)
            p7_res = res["per_part"]["part7_chidaothaotac"]
            self.assertEqual(p7_res["run_downloaded"], 1)
            self.assertEqual(p7_res["downloaded_files"], 1)
            self.assertEqual(p7_res["pending_files"], 1)
            self.assertEqual(p7_res["failed_files"], 0)
            self.assertEqual(p7_res["status"], "partial_scan")
            self.assertEqual([u for _m, u, _kw in file_sess.calls if "vdm-intramart" in u], [])

            # Verify vdm-intramart attachment stayed 'pending' and current_page=119 preserved
            st_after = p_crawler.load_crawl_state(
                ws["logs"] / "crawl_state_part7_chidaothaotac.json"
            )
            assert st_after is not None
            self.assertEqual(st_after.current_page, 119)
            self.assertNotIn("all_pages", st_after.completed_scopes)

            reader = lookup_app.OfflineCatalogReader(tmp)
            atts = {
                a["original_filename"]: a
                for a in reader.get_record_attachments("p7_partial_1")
            }
            self.assertEqual(atts["fileserver_ok.pdf"]["download_status"], "ok")
            self.assertTrue(atts["fileserver_ok.pdf"]["file_exists"])
            self.assertEqual(atts["vdm_deferred.pdf"]["download_status"], "pending")

            # Also verify CLI flags --skip-scan --skip-vdm-attachments work without JSESSIONID/cookie
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("INTRAMART_COOKIE", None)
                os.environ.pop("INTRAMART_JSESSIONID", None)
                with patch.object(p_crawler.PartsAllCrawler, "_get_file_session", return_value=file_sess):
                    buf = io.StringIO()
                    with contextlib.redirect_stdout(buf):
                        rc_cli = p_crawler.main(
                            [
                                "--part",
                                "7",
                                "--mode",
                                "resume",
                                "--storage-dir",
                                tmp,
                                "--min-free-gb",
                                "0",
                                "--skip-scan",
                                "--skip-vdm-attachments",
                            ]
                        )
            self.assertEqual(rc_cli, p_crawler.EXIT_OK)

    def test_sessions_disable_trust_env_against_proxy_env_vars(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(
                os.environ,
                {
                    "HTTP_PROXY": "http://127.0.0.1:52740",
                    "HTTPS_PROXY": "http://127.0.0.1:52740",
                    "http_proxy": "http://127.0.0.1:52740",
                    "https_proxy": "http://127.0.0.1:52740",
                },
                clear=False,
            ):
                im_sess = common.build_intramart_session(
                    jsessionid="DUMMY_TRUST_ENV_TEST", user_id="bao12953"
                )
                p1 = p1_crawler.Part1Crawler(storage_dir=tmp, min_free_gb=0.0)
                p1_file_sess = p1._get_file_session()
                pa = p_crawler.PartsAllCrawler(storage_dir=tmp, min_free_gb=0.0)
                pa_file_sess = pa._get_file_session()

                for sess, target_url in (
                    (im_sess, "http://vdm-intramart/imart/DOCServlet?action=5040"),
                    (p1_file_sess, "http://192.168.40.23/TLCTSX/a.pdf"),
                    (pa_file_sess, "https://192.168.40.23/TLCTSX/b.pdf"),
                ):
                    self.assertFalse(sess.trust_env)
                    env_settings = sess.merge_environment_settings(
                        target_url, {}, None, None, None
                    )
                    self.assertFalse(env_settings.get("proxies"))

    def test_canonical_vault_single_copy_tier1_tier2_sha256_and_update(self) -> None:
        shared_url = "http://192.168.40.23/TLCTSX/Drawing/VaultSpec.pdf"
        dup_url = "http://192.168.40.23/TLCTSX/CP_FMEA/VaultSpecMirror.pdf"

        state = {
            "shared_bytes": b"%PDF-1.4 CANONICAL_V1_BODY",
            "shared_etag": '"v1"',
            "shared_lm": "Mon, 01 Dec 2026 00:00:00 GMT",
            "dup_bytes": b"%PDF-1.4 CANONICAL_V1_BODY",
        }

        xlsx_p3 = _make_xlsx_bytes([["STT", "Code"], [1, "BV-V1"]])
        html_p3 = f"""<!DOCTYPE html><html><body><span id="spanTotalPage">1</span>
        <table id="list_table">
          <tr><th>STT</th><th>Mã bản vẽ</th><th>Mã linh kiện</th><th>Tên bản vẽ</th><th>C4</th><th>C5</th><th>C6</th><th>C7</th><th>C8</th><th>C9</th><th>C10</th><th>File</th></tr>
          <tr><td>1</td><td>BV-V1</td><td>MTR-V1</td><td>Bản vẽ Vault</td><td>KT</td><td>2026</td><td>1</td><td>2</td><td>3</td><td>4</td><td>5</td>
          <td><a href="{shared_url}" title="VaultSpec.pdf">BV-V1</a></td></tr>
        </table></body></html>"""

        xlsx_p9 = _make_xlsx_bytes([["STT", "Code"], [1, "FMEA-V1"]])
        html_p9 = f"""<!DOCTYPE html><html><body><span id="spanTotalPage">1</span>
        <table id="tblList">
          <tr name="list_item"><td><table><tr>
            <td>1</td><td><span class="toggle-text"><font>MTR-V1</font></span></td>
            <td>Motor</td><td>P1</td><td>C1</td><td>FMEA</td><td>QA</td><td>Có</td><td>KH</td><td></td>
          </tr></table></td></tr>
          <tr name="item" class="item-row"><td>
            <table class="tblItem"><tr><th colspan="2">CP - FMEA</th></tr>
              <tr><td>Doc</td><td><a href="{shared_url}" title="VaultSpec.pdf">FMEA-V1</a></td></tr>
              <tr><td>Mirror</td><td><a href="{dup_url}" title="VaultSpecMirror.pdf">FMEA-V1M</a></td></tr>
            </table>
          </td></tr>
        </table></body></html>"""

        def _handler(method: str, url: str, kwargs: Dict[str, Any]) -> _FakeResponse:
            if method == "POST" and ("action=5305" in url or "action=5504" in url):
                return _FakeResponse(200, content=xlsx_p3 if "5305" in url else xlsx_p9)
            if method == "POST" and "action=5302" in url:
                return _FakeResponse(200, text=html_p3, headers={"Content-Type": "text/html"})
            if method == "POST" and "action=5304" in url:
                return _FakeResponse(200, text="<table id='list_table'></table>", headers={"Content-Type": "text/html"})
            if method == "POST" and "action=5501" in url:
                return _FakeResponse(200, text=html_p9, headers={"Content-Type": "text/html"})
            if method == "HEAD":
                if "VaultSpec.pdf" in url:
                    return _FakeResponse(
                        200,
                        headers={
                            "Content-Length": str(len(state["shared_bytes"])),
                            "ETag": state["shared_etag"],
                            "Last-Modified": state["shared_lm"],
                        },
                    )
                if "VaultSpecMirror.pdf" in url:
                    return _FakeResponse(
                        200,
                        headers={
                            "Content-Length": str(len(state["dup_bytes"])),
                            "ETag": '"dup-v1"',
                            "Last-Modified": "Mon, 01 Dec 2026 00:00:00 GMT",
                        },
                    )
            if method == "GET":
                if "VaultSpec.pdf" in url:
                    return _FakeResponse(
                        200,
                        content=state["shared_bytes"],
                        headers={
                            "Content-Type": "application/pdf",
                            "ETag": state["shared_etag"],
                            "Last-Modified": state["shared_lm"],
                        },
                    )
                if "VaultSpecMirror.pdf" in url:
                    return _FakeResponse(
                        200,
                        content=state["dup_bytes"],
                        headers={
                            "Content-Type": "application/pdf",
                            "ETag": '"dup-v1"',
                            "Last-Modified": "Mon, 01 Dec 2026 00:00:00 GMT",
                        },
                    )
            return _FakeResponse(404)

        with tempfile.TemporaryDirectory() as tmp:
            sess = _FakeSession(_handler)
            crawler = p_crawler.PartsAllCrawler(
                storage_dir=tmp,
                delay=0.0,
                session=sess,  # type: ignore[arg-type]
                file_session=sess,  # type: ignore[arg-type]
                min_free_gb=0.0,
                allow_zero_delay_for_test=True,
            )
            res = crawler.run(part="3,9", mode="crawl", skip_detail_popups=True)
            self.assertEqual(res["exit_code"], p_crawler.EXIT_OK)

            get_urls = [u for m, u, _ in sess.calls if m == "GET"]
            self.assertEqual(len([u for u in get_urls if "VaultSpec.pdf" in u]), 1)
            self.assertEqual(len([u for u in get_urls if "VaultSpecMirror.pdf" in u]), 1)

            # Exactly 1 physical file in shared_files/ (Tier 1 + Tier 2 dedup), 0 files in per-part files/
            vault_files = [
                p for p in (Path(tmp) / common.SHARED_FILES_DIRNAME).rglob("*")
                if p.is_file() and "_tmp" not in p.parts
            ]
            self.assertEqual(len(vault_files), 1)
            self.assertEqual(vault_files[0].read_bytes(), state["shared_bytes"])
            for legacy_dir in ("03_Ban_Ve_Linh_Kien/files", "09_CP_FMEA/files"):
                lp = Path(tmp) / legacy_dir
                self.assertFalse(lp.exists() and any(p.is_file() for p in lp.rglob("*")))

            db_path = Path(tmp) / "catalog_index.sqlite"
            with contextlib.closing(sqlite3.connect(db_path)) as conn:
                rows = conn.execute(
                    "SELECT subsystem_code, source_url, local_relpath, canonical_uid, download_status FROM attachments ORDER BY att_uid"
                ).fetchall()
                canon_rows = conn.execute(
                    "SELECT canonical_uid, canonical_relpath, sha256 FROM canonical_files"
                ).fetchall()
            self.assertEqual(len(rows), 3)
            self.assertEqual(len(canon_rows), 1)
            for _sc, _u, relp, cuid, st in rows:
                self.assertEqual(st, "ok")
                self.assertTrue(relp.startswith(f"{common.SHARED_FILES_DIRNAME}/"))
                self.assertEqual(relp, canon_rows[0][1])
                self.assertEqual(cuid, canon_rows[0][0])

            # Now mutate shared_url on server and run incremental update
            state["shared_bytes"] = b"%PDF-1.4 CANONICAL_V2_UPDATED_BYTES"
            state["shared_etag"] = '"v2"'
            sess.calls.clear()

            res_upd = crawler.run(part="3,9", mode="update", incremental=True, update_file_mode="check_changed", skip_detail_popups=True)
            self.assertEqual(res_upd["exit_code"], p_crawler.EXIT_OK)
            get_upd = [u for m, u, _ in sess.calls if m == "GET"]
            self.assertEqual(len([u for u in get_upd if "VaultSpec.pdf" in u]), 1)
            self.assertEqual(len([u for u in get_upd if "VaultSpecMirror.pdf" in u]), 0)

            reader = lookup_app.OfflineCatalogReader(tmp)
            for scode in ("part3_banve", "part9_cpfmea"):
                recs = reader.search_records(subsystem_code=scode)
                self.assertEqual(len(recs), 1)
                atts = reader.get_record_attachments(recs[0]["record_uid"])
                for a in atts:
                    if "VaultSpec.pdf" in a["source_url"]:
                        self.assertEqual(Path(a["abs_path"]).read_bytes(), state["shared_bytes"])
                        self.assertEqual(a["remote_etag"], '"v2"')

    def test_ntfs_case_collision_different_bytes_preserved_as_two_files(self) -> None:
        url_lower = "http://192.168.40.23/TLCTSX/Checksheet/Checksheet.pdf"
        url_upper = "http://192.168.40.23/TLCTSX/Checksheet/CHECKSHEET.pdf"
        bytes_lower = b"%PDF-1.4 CHECKSHEET_LOWER_BODY"
        bytes_upper = b"%PDF-1.4 CHECKSHEET_UPPER_DIFFERENT_BODY"

        xlsx_p3 = _make_xlsx_bytes([["STT", "Code"], [1, "BV-CASE1"], [2, "BV-CASE2"]])
        html_p3 = f"""<!DOCTYPE html><html><body><span id="spanTotalPage">1</span>
        <table id="list_table">
          <tr><th>STT</th><th>Mã bản vẽ</th><th>Mã linh kiện</th><th>Tên bản vẽ</th><th>C4</th><th>C5</th><th>C6</th><th>C7</th><th>C8</th><th>C9</th><th>C10</th><th>File</th></tr>
          <tr><td>1</td><td>BV-CASE1</td><td>MTR-C1</td><td>Checksheet Lower</td><td>KT</td><td>2026</td><td>1</td><td>2</td><td>3</td><td>4</td><td>5</td>
          <td><a href="{url_lower}" title="Checksheet.pdf">BV-CASE1</a></td></tr>
          <tr><td>2</td><td>BV-CASE2</td><td>MTR-C2</td><td>Checksheet Upper</td><td>KT</td><td>2026</td><td>1</td><td>2</td><td>3</td><td>4</td><td>5</td>
          <td><a href="{url_upper}" title="CHECKSHEET.pdf">BV-CASE2</a></td></tr>
        </table></body></html>"""

        def _handler(method: str, url: str, kwargs: Dict[str, Any]) -> _FakeResponse:
            if method == "POST" and "action=5305" in url:
                return _FakeResponse(200, content=xlsx_p3)
            if method == "POST" and "action=5302" in url:
                return _FakeResponse(200, text=html_p3, headers={"Content-Type": "text/html"})
            if method == "POST" and "action=5304" in url:
                return _FakeResponse(200, text="<table id='list_table'></table>", headers={"Content-Type": "text/html"})
            if method == "GET":
                if url.endswith("/Checksheet.pdf"):
                    return _FakeResponse(
                        200,
                        content=bytes_lower,
                        headers={"Content-Type": "application/pdf", "ETag": '"lower-v1"'},
                    )
                if url.endswith("/CHECKSHEET.pdf"):
                    return _FakeResponse(
                        200,
                        content=bytes_upper,
                        headers={"Content-Type": "application/pdf", "ETag": '"upper-v1"'},
                    )
            return _FakeResponse(404)

        with tempfile.TemporaryDirectory() as tmp:
            sess = _FakeSession(_handler)
            crawler = p_crawler.PartsAllCrawler(
                storage_dir=tmp,
                delay=0.0,
                session=sess,  # type: ignore[arg-type]
                file_session=sess,  # type: ignore[arg-type]
                min_free_gb=0.0,
                allow_zero_delay_for_test=True,
            )
            res = crawler.run(part="3", mode="crawl", skip_detail_popups=True)
            self.assertEqual(res["exit_code"], p_crawler.EXIT_OK)

            vault_files = sorted(
                [
                    p for p in (Path(tmp) / common.SHARED_FILES_DIRNAME).rglob("*")
                    if p.is_file() and "_tmp" not in p.parts
                ],
                key=lambda p: p.name.lower(),
            )
            self.assertEqual(len(vault_files), 2)
            self.assertEqual(
                {p.read_bytes() for p in vault_files},
                {bytes_lower, bytes_upper},
            )

            reader = lookup_app.OfflineCatalogReader(tmp)
            recs_c1 = reader.search_records(subsystem_code="part3_banve", query="MTR-C1")
            recs_c2 = reader.search_records(subsystem_code="part3_banve", query="MTR-C2")
            self.assertEqual(len(recs_c1), 1)
            self.assertEqual(len(recs_c2), 1)
            att_c1 = reader.get_record_attachments(recs_c1[0]["record_uid"])[0]
            att_c2 = reader.get_record_attachments(recs_c2[0]["record_uid"])[0]
            self.assertNotEqual(att_c1["local_relpath"].lower(), att_c2["local_relpath"].lower())
            self.assertEqual(Path(att_c1["abs_path"]).read_bytes(), bytes_lower)
            self.assertEqual(Path(att_c2["abs_path"]).read_bytes(), bytes_upper)

            # Also verify _commit_tmp_to_canonical_vault protects unindexed on-disk case collision
            tmp_dir = p1_crawler._shared_tmp_dir(Path(tmp))
            part_file = tmp_dir / "manual_case_guard.part"
            extra_bytes = b"%PDF-1.4 THIRD_UNINDEXED_COLLISION"
            part_file.write_bytes(extra_bytes)
            empty_used: set[str] = set()
            _cuid3, rel3 = p1_crawler._commit_tmp_to_canonical_vault(
                Path(tmp) / "catalog_index.sqlite",
                Path(tmp).resolve(),
                part_file,
                source_url="http://192.168.40.23/TLCTSX/Checksheet/CheckSheet.pdf",
                original_filename="CheckSheet.pdf",
                subsystem_code="part3_banve",
                category_hint="Checksheet",
                sha256_hex=hashlib.sha256(extra_bytes).hexdigest(),
                size_bytes=len(extra_bytes),
                etag='"third"',
                last_modified="",
                sha_size_to_canon={},
                used_relpaths=empty_used,
            )
            self.assertNotEqual(rel3.lower(), att_c1["local_relpath"].lower())
            self.assertEqual(Path(att_c1["abs_path"]).read_bytes(), bytes_lower)
            self.assertEqual((Path(tmp) / rel3).read_bytes(), extra_bytes)

    def test_smart_update_new_only_selective_active_to_cancelled_moved_pdfs_and_cli(self) -> None:
        u_stay = "http://192.168.40.23/TLCTSX/Drawing/stay.pdf"
        u_cancel = "http://192.168.40.23/TLCTSX/Drawing/tocancel.pdf"
        u_gone = "http://192.168.40.23/TLCTSX/Drawing/gone.pdf"
        u_new = "http://192.168.40.23/TLCTSX/Drawing/brandnew.pdf"

        def _p3_html(rows: List[Tuple[str, str, str, str]]) -> str:
            if not rows:
                return "<!DOCTYPE html><html><body><span id='spanTotalPage'>1</span><table id='list_table'></table></body></html>"
            trs = "".join(
                f"<tr><td>{i}</td><td>{code}</td><td>{mtr}</td><td>{title}</td><td>KT</td><td>2026</td><td>1</td><td>2</td><td>3</td><td>4</td><td>5</td><td><a href='{u}' title='{Path(u).name}'>{code}</a></td></tr>"
                for i, (code, mtr, title, u) in enumerate(rows, start=1)
            )
            return f"""<!DOCTYPE html><html><body><span id="spanTotalPage">1</span>
            <table id="list_table">
              <tr><th>STT</th><th>Mã bản vẽ</th><th>Mã linh kiện</th><th>Tên bản vẽ</th><th>C4</th><th>C5</th><th>C6</th><th>C7</th><th>C8</th><th>C9</th><th>C10</th><th>File</th></tr>
              {trs}
            </table></body></html>"""

        state = {
            "phase": "v1",
            "stay_bytes": b"%PDF-1.4 STAY_V1",
            "cancel_bytes": b"%PDF-1.4 CANCEL_V1",
            "gone_bytes": b"%PDF-1.4 GONE_V1",
            "new_bytes": b"%PDF-1.4 BRANDNEW_V1",
        }
        xlsx_p3 = _make_xlsx_bytes([["STT", "Code"], [1, "BV-STAY"], [2, "BV-TOCANCEL"], [3, "BV-GONE"]])
        active_v1 = _p3_html(
            [
                ("BV-STAY", "MTR-STAY", "Stay Drawing", u_stay),
                ("BV-TOCANCEL", "MTR-CXL", "Move Cancel", u_cancel),
                ("BV-GONE", "MTR-GONE", "Gone Drawing", u_gone),
            ]
        )
        cancelled_v1 = _p3_html([])
        active_v2 = _p3_html(
            [
                ("BV-STAY", "MTR-STAY", "Stay Drawing", u_stay),
                ("BV-NEW", "MTR-NEW", "New Drawing", u_new),
            ]
        )
        cancelled_v2 = _p3_html([("BV-TOCANCEL", "MTR-CXL", "Move Cancel", u_cancel)])

        def _handler(method: str, url: str, kwargs: Dict[str, Any]) -> _FakeResponse:
            if method == "POST" and "action=5305" in url:
                return _FakeResponse(200, content=xlsx_p3)
            if method == "POST" and "action=5302" in url:
                txt = active_v1 if state["phase"] == "v1" else active_v2
                return _FakeResponse(200, text=txt, headers={"Content-Type": "text/html"})
            if method == "POST" and "action=5304" in url:
                txt = cancelled_v1 if state["phase"] == "v1" else cancelled_v2
                return _FakeResponse(200, text=txt, headers={"Content-Type": "text/html"})
            if method == "GET":
                for suf, key, etag in (
                    ("stay.pdf", "stay_bytes", '"st1"'),
                    ("tocancel.pdf", "cancel_bytes", '"cx1"'),
                    ("gone.pdf", "gone_bytes", '"gn1"'),
                    ("brandnew.pdf", "new_bytes", '"nw1"'),
                ):
                    if url.endswith("/" + suf):
                        return _FakeResponse(
                            200,
                            content=state[key],
                            headers={"Content-Type": "application/pdf", "ETag": etag},
                        )
            return _FakeResponse(404)

        with tempfile.TemporaryDirectory() as tmp:
            sess = _FakeSession(_handler)
            crawler = p_crawler.PartsAllCrawler(
                storage_dir=tmp,
                delay=0.0,
                session=sess,  # type: ignore[arg-type]
                file_session=sess,  # type: ignore[arg-type]
                min_free_gb=0.0,
                allow_zero_delay_for_test=True,
            )

            # 1. Initial crawl downloads all 3 Part 3 files
            r1 = crawler.run(part="3", mode="crawl", skip_detail_popups=True)
            self.assertEqual(r1["exit_code"], p_crawler.EXIT_OK)

            db_path = Path(tmp) / "catalog_index.sqlite"
            with contextlib.closing(sqlite3.connect(db_path)) as conn:
                conn.row_factory = sqlite3.Row
                stay_att = conn.execute(
                    "SELECT canonical_uid, local_relpath, ever_downloaded FROM attachments WHERE original_filename = 'stay.pdf'"
                ).fetchone()
                cxl_att = conn.execute(
                    "SELECT canonical_uid, local_relpath, ever_downloaded FROM attachments WHERE original_filename = 'tocancel.pdf'"
                ).fetchone()
                gone_rec = conn.execute(
                    "SELECT record_uid FROM catalog_records WHERE item_code = 'MTR-GONE'"
                ).fetchone()
            assert stay_att and cxl_att and gone_rec
            stay_cuid = stay_att["canonical_uid"]

            # Move stay.pdf and tocancel.pdf away from shared_files/
            (Path(tmp) / stay_att["local_relpath"]).unlink()
            (Path(tmp) / cxl_att["local_relpath"]).unlink()

            # 2. Server moves BV-TOCANCEL -> cancelled, removes BV-GONE, adds BV-NEW
            state["phase"] = "v2"
            state["stay_bytes"] = b"%PDF-1.4 STAY_V2_RESELECTED"
            sess.calls.clear()

            r2 = crawler.run(part="3", mode="update", skip_detail_popups=True)
            self.assertEqual(r2["exit_code"], p_crawler.EXIT_OK)
            self.assertEqual(r2["update_file_mode"], "new_only")
            self.assertEqual([u for m, u, _ in sess.calls if m == "HEAD"], [])
            self.assertEqual([u for m, u, _ in sess.calls if m == "GET"], [u_new])
            self.assertEqual(r2["per_part"]["part3_banve"]["run_downloaded"], 1)

            with contextlib.closing(sqlite3.connect(db_path)) as conn:
                conn.row_factory = sqlite3.Row
                g_row = conn.execute(
                    "SELECT is_active, doc_status FROM catalog_records WHERE record_uid = ?",
                    (gone_rec["record_uid"],),
                ).fetchone()
                self.assertEqual(int(g_row["is_active"]), 0)
                self.assertEqual(g_row["doc_status"], "Không còn sử dụng")

                cxl_rows = conn.execute(
                    "SELECT is_active, doc_status FROM catalog_records WHERE item_code = 'MTR-CXL'"
                ).fetchall()
                self.assertTrue(any(int(r["is_active"]) == 0 and r["doc_status"] == "Đã hủy" for r in cxl_rows))

                stay_rows = conn.execute(
                    "SELECT download_status, ever_downloaded FROM attachments WHERE original_filename = 'stay.pdf'"
                ).fetchall()
                for sr in stay_rows:
                    self.assertNotEqual(sr["download_status"], "failed")
                    self.assertEqual(int(sr["ever_downloaded"]), 1)

            # 3. Selective CLI re-downloads ONLY stay_cuid
            sess.calls.clear()
            with patch.dict(os.environ, {"INTRAMART_JSESSIONID": "DUMMY"}, clear=False):
                with patch.object(p_crawler, "build_intramart_session", return_value=sess):
                    buf_sel = io.StringIO()
                    with contextlib.redirect_stdout(buf_sel):
                        rc_sel = p_crawler.main(
                            [
                                "--part",
                                "3",
                                "--mode",
                                "update",
                                "--storage-dir",
                                tmp,
                                "--update-file-mode",
                                "selective",
                                "--redownload-uids",
                                stay_cuid,
                                "--skip-detail-popups",
                                "--min-free-gb",
                                "0",
                            ]
                        )
            self.assertEqual(rc_sel, p_crawler.EXIT_OK)
            sel_out = json.loads(buf_sel.getvalue())
            self.assertEqual(sel_out["update_file_mode"], "selective")
            self.assertEqual([u for m, u, _ in sess.calls if m == "GET"], [u_stay])

            # 4. --force-redownload-all forces force_all + incremental=False
            sess.calls.clear()
            with patch.dict(os.environ, {"INTRAMART_JSESSIONID": "DUMMY"}, clear=False):
                with patch.object(p_crawler, "build_intramart_session", return_value=sess):
                    buf_all = io.StringIO()
                    with contextlib.redirect_stdout(buf_all):
                        rc_all = p_crawler.main(
                            [
                                "--part",
                                "3",
                                "--mode",
                                "update",
                                "--storage-dir",
                                tmp,
                                "--force-redownload-all",
                                "--skip-detail-popups",
                                "--min-free-gb",
                                "0",
                            ]
                        )
            self.assertEqual(rc_all, p_crawler.EXIT_OK)
            all_out = json.loads(buf_all.getvalue())
            self.assertEqual(all_out["update_file_mode"], "force_all")
            self.assertFalse(all_out["incremental"])
            self.assertEqual({u for m, u, _ in sess.calls if m == "GET"}, {u_stay, u_cancel, u_new})

    def test_iis_directory_session_expiry_preserves_placeholder_for_resume(self) -> None:
        dir_url = "http://192.168.40.23/TLCTSX/PPAP/dir_pkg/"
        xlsx_p10 = _make_xlsx_bytes([["STT", "Code"], [1, "PPAP-DIR"]])
        html_p10 = f"""<!DOCTYPE html><html><body><span id="spanTotalPage">1</span>
        <table id="list_table">
          <tr><th>STT</th><th>Mã PPAP</th><th>Mã linh kiện</th><th>Tên tài liệu</th><th>C4</th><th>C5</th><th>C6</th><th>C7</th><th>C8</th><th>C9</th><th>C10</th><th>File</th></tr>
          <tr><td>1</td><td>PPAP-DIR</td><td>MTR-PPAP</td><td>PPAP Dir Pack</td><td>QA</td><td>2026</td><td>1</td><td>2</td><td>3</td><td>4</td><td>5</td>
          <td><a href="{dir_url}" title="dir_pkg">PPAP-DIR</a></td></tr>
        </table></body></html>"""
        iis_dir_html = """<html><head><title>192.168.40.23 - /TLCTSX/PPAP/dir_pkg/</title></head>
        <body><H1>192.168.40.23 - /TLCTSX/PPAP/dir_pkg/</H1><hr><pre>
        12/01/2026 09:00 AM          512 <A HREF="leaf1.pdf">leaf1.pdf</A>
        </pre><hr></body></html>"""

        state = {"expire_leaf": True}

        def _handler(method: str, url: str, kwargs: Dict[str, Any]) -> _FakeResponse:
            if method == "POST" and "action=5404" in url:
                return _FakeResponse(200, content=xlsx_p10)
            if method == "POST" and "action=5401" in url:
                return _FakeResponse(200, text=html_p10, headers={"Content-Type": "text/html"})
            if method == "GET" and url.rstrip("/") == dir_url.rstrip("/"):
                return _FakeResponse(200, text=iis_dir_html, headers={"Content-Type": "text/html"})
            if method == "GET" and url.endswith("/leaf1.pdf"):
                if state["expire_leaf"]:
                    return _FakeResponse(401, text="Session expired")
                return _FakeResponse(
                    200,
                    content=b"%PDF-1.4 PPAP_LEAF1",
                    headers={"Content-Type": "application/pdf", "ETag": '"leaf1"'},
                )
            return _FakeResponse(404)

        with tempfile.TemporaryDirectory() as tmp:
            sess = _FakeSession(_handler)
            crawler = p_crawler.PartsAllCrawler(
                storage_dir=tmp,
                delay=0.0,
                session=sess,  # type: ignore[arg-type]
                file_session=sess,  # type: ignore[arg-type]
                min_free_gb=0.0,
                allow_zero_delay_for_test=True,
            )

            # 1. Aborted directory expansion (401 -> EXIT_SESSION_EXPIRED) MUST preserve directory placeholder
            r1 = crawler.run(part="10", mode="crawl", skip_detail_popups=True)
            self.assertEqual(r1["exit_code"], p_crawler.EXIT_SESSION_EXPIRED)

            db_path = Path(tmp) / "catalog_index.sqlite"
            with contextlib.closing(sqlite3.connect(db_path)) as conn:
                conn.row_factory = sqlite3.Row
                rows1 = conn.execute(
                    "SELECT source_url, download_status FROM attachments WHERE subsystem_code = 'part10_ppap'"
                ).fetchall()
            self.assertEqual(len(rows1), 1)
            self.assertEqual(rows1[0]["source_url"].rstrip("/"), dir_url.rstrip("/"))
            self.assertEqual(rows1[0]["download_status"], "pending")

            # 2. Restore auth & resume -> cleanly expands leaf1.pdf and removes directory placeholder
            state["expire_leaf"] = False
            r2 = crawler.run(part="10", mode="resume", skip_detail_popups=True)
            self.assertEqual(r2["exit_code"], p_crawler.EXIT_OK)

            reader = lookup_app.OfflineCatalogReader(tmp)
            recs = reader.search_records(subsystem_code="part10_ppap")
            self.assertEqual(len(recs), 1)
            atts = reader.get_record_attachments(recs[0]["record_uid"])
            self.assertEqual([a["original_filename"] for a in atts], ["leaf1.pdf"])
            self.assertEqual(Path(atts[0]["abs_path"]).read_bytes(), b"%PDF-1.4 PPAP_LEAF1")

    def test_parsers_filter_null_rev_invisible_and_offline_vault_repair_end_to_end(self) -> None:
        import vault_repair_and_audit as repair_mod

        # 1. Part 3 parser filters `null*` & blank `-` `REV .pdf` while keeping real PDF & real REV 01
        html_p3 = """<!DOCTYPE html><html><body><table id="list_table">
          <tr><th>STT</th><th>Code bản vẽ</th><th>Tên LK</th><th>Code bản vẽ chung</th><th>Đang cập nhật REV</th></tr>
          <tr>
            <td>1</td>
            <td><a href="https://192.168.40.23/TLCTSX/BanVe/00-006.pdf">00-006</a></td>
            <td>Washer</td>
            <td>76634A, 76692A</td>
            <td><a href="https://192.168.40.23/TLCTSX/CHO%20CONG%20NHAN/00-006 REV .pdf">-</a></td>
          </tr>
          <tr>
            <td>2</td>
            <td><span>98-F77+</span></td>
            <td>Cancelled Part</td>
            <td>-</td>
            <td><a href="null98-F77+ REV .pdf">-</a></td>
          </tr>
        </table></body></html>"""
        parsed_p3 = p_crawler.parse_subsystem_search_page("part3_banve", html_p3, scope="active")
        self.assertEqual(len(parsed_p3["records"]), 2)
        self.assertEqual(len(parsed_p3["records"][0]["attachments"]), 1)
        self.assertIn("00-006.pdf", parsed_p3["records"][0]["attachments"][0]["source_url"])
        self.assertEqual(parsed_p3["records"][1]["attachments"], [])

        # 2. Part 5 invisible `<a>   </a>` filtered, Part 6 HTML-commented status restored, Part 7 empty notice skipped
        html_p5 = """<!DOCTYPE html><html><body><table id="list_table">
          <tr><th>STT</th><th>Xem bản Việt</th><th>REV mới</th><th>Tình trạng</th></tr>
          <tr>
            <td>1</td>
            <td><a href="http://192.168.40.23/TLCTSX/DKSX/P-001-00.pdf">P-001-00</a></td>
            <td><a href="http://192.168.40.23/TLCTSX/CTNL/P-001-00.pdf">   </a></td>
            <td>Không sử dụng</td>
          </tr>
        </table></body></html>"""
        parsed_p5 = p_crawler.parse_subsystem_search_page("part5_dieukien", html_p5)
        self.assertEqual(len(parsed_p5["records"][0]["attachments"]), 1)

        html_p6 = """<!DOCTYPE html><html><body><table id="list_table">
          <tr><th>STT</th><th>Mã số tiêu chuẩn</th><th>Ngôn ngữ</th><th>REV</th><th>Tên tiêu chuẩn</th></tr>
          <tr class="list_data_line">
            <td>9</td>
            <td><a href="http://192.168.40.23/TLCTSX/14.BAN%20TIEU%20CHUAN%20PBCD/F-MAB-00-007.pdf" title="Xem PDF">F-MAB-00-007</a></td>
            <td>-</td><td>K</td><td>Tiêu chuẩn bao tay</td>
            <!-- <td> Tình trạng <span style="color:red">Đã hủy</span> </td> -->
          </tr>
        </table></body></html>"""
        parsed_p6 = p_crawler.parse_subsystem_search_page("part6_fvdm_fmab", html_p6)
        self.assertEqual(parsed_p6["records"][0]["status"], "Đã hủy")

        html_p7 = """<!DOCTYPE html><html><body><table id="list_table">
          <tr><th>STT</th><th>Xem bản Việt</th><th>Tên bản CDTT</th></tr>
          <tr><td colspan="3">Không tìm thấy dữ liệu</td></tr>
          <tr><td>1</td><td><a href="http://192.168.40.23/TLCTSX/CDTT/0000A001.pdf">0000A001</a></td><td>Phụ lục</td></tr>
        </table></body></html>"""
        parsed_p7 = p_crawler.parse_subsystem_search_page("part7_chidaothaotac", html_p7, scope="active")
        self.assertEqual(len(parsed_p7["records"]), 1)
        self.assertEqual(parsed_p7["records"][0]["status"], "Đang hiệu lực")

        # 3. Part 9 exact 10-column mapping + mirror dedup, and Part 10 `<td><b>` mapping
        html_p9 = """<!DOCTYPE html><html><body>
        <select name="cboStatus"><option selected value="1">Đang sử dụng</option></select>
        <table id="tblList">
          <tr><th>STT</th><th>Mã số Motor</th><th>CP Code</th><th>FMEA Code</th><th>History</th><th>Tên khách hàng</th><th>Flow Chart</th><th>D-FMEA</th><th>KHSX</th><th>Chi tiết</th></tr>
          <tr name="list_item"><td><table><tr>
            <td>1</td><td><a onclick="viewDetail('578')">RS360SH-71030B</a></td>
            <td>CP-RS360SH-01</td><td>PF-RS360SH-01</td>
            <td><a href="https://192.168.40.23/TLCTSX/24.CONTROL%20PLAN/History 71030B.xlsx">History 71030B</a></td>
            <td>TOKAI RIKI</td><td>FL-71030</td><td>FM-RS360SH-02</td><td>Có</td><td>Xem thêm</td>
          </tr></table></td></tr>
          <tr class="item-row" name="item"><td><table class="tblItem">
            <tr><td>02-229XA</td><td><a href="http://192.168.40.23/vdm-wts07/A%20TAI%20LIEU%20CHI%20THI%20SAN%20XUAT/24.CONTROL%20PLAN/History 71030B.xlsx">[Xem]</a></td></tr>
          </table></td></tr>
        </table></body></html>"""
        parsed_p9 = p_crawler.parse_subsystem_search_page("part9_cpfmea", html_p9)
        self.assertEqual(len(parsed_p9["records"]), 1)
        r9 = parsed_p9["records"][0]
        self.assertEqual(r9["item_code"], "RS360SH-71030B")
        self.assertEqual(r9["manage_no"], "CP-RS360SH-01")
        self.assertEqual(r9["doc_no"], "PF-RS360SH-01")
        self.assertEqual(r9["department"], "")
        self.assertEqual(r9["status"], "Đang sử dụng")
        self.assertEqual(r9["khsx_status"], "Có")
        self.assertEqual(len(r9["attachments"]), 1)

        html_p10_real = """<!DOCTYPE html><html><body><table id="list_table">
          <tr>
            <td><b>STT</b></td><td><b>Chi tiết</b></td><td><b>Mã số S/S</b></td><td><b>Chủng loại</b></td>
            <td><b>Mã số yêu cầu soạn thảo từ VNM hoặc DGM</b></td><td><b>Mã số yêu cầu soạn thảo ban đầu</b></td>
            <td><b>Tên khách hàng</b></td><td><b>Nội dung yêu cầu</b></td><td><b>Phiên bản yêu cầu</b></td>
            <td><b>Kỳ hạn soạn thảo</b></td><td><b>Ngày gửi file hoàn tất</b></td>
          </tr>
          <tr>
            <td>173</td><td><a href="javascript:void(0);" onclick="viewDetail('173')"><img src="icon.png" title="Xem"/></a></td>
            <td><a href="https://192.168.40.23/TLCTSX/1.%20THEO%20YEU%20CAU%20PPAP/RS385PV-46957A" title="Xem thư mục">RS385PV-46957A</a></td>
            <td>RS385PV</td><td>PPAP-19-011</td><td>-</td><td>SEIKO EPSON</td><td>QC</td><td>Thông thường</td><td>-</td><td>2019-01-24</td>
          </tr>
        </table></body></html>"""
        parsed_p10 = p_crawler.parse_subsystem_search_page("part10_ppap", html_p10_real)
        r10 = parsed_p10["records"][0]
        self.assertEqual(r10["item_code"], "RS385PV-46957A")
        self.assertEqual(r10["doc_no"], "PPAP-19-011")
        self.assertNotEqual(r10["title"], "Xem thư mục")
        self.assertEqual(r10["extra"]["product_type"], "RS385PV")
        self.assertEqual(r10["extra"]["customer"], "SEIKO EPSON")

        # 4. End-to-end offline vault repair on synthetic un-repaired SQLite DB
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "vault"
            p1_exporter.upsert_records(
                vault,
                [
                    {
                        "record_uid": "p3_act_1",
                        "doc_no": "00-006",
                        "title": "Washer",
                        "spec_summary": "DwgNo: 017932",
                        "status": "Đang hiệu lực",
                        "extra": {"columns": {"Code bản vẽ chung": "76634A,76692A"}},
                        "attachments": [
                            {
                                "original_filename": "00-006.pdf",
                                "source_url": "https://192.168.40.23/TLCTSX/BanVe/00-006.pdf",
                                "content_bytes": b"%PDF-1.4 REAL_00_006",
                            },
                            {
                                "original_filename": "00-006 REV .pdf",
                                "source_url": "https://192.168.40.23/TLCTSX/CHO%20CONG%20NHAN/00-006%20REV%20.pdf",
                                "download_status": "failed",
                                "http_status": 404,
                            },
                        ],
                    },
                    {
                        "record_uid": "p3_cxl_1",
                        "doc_no": "00-006",
                        "title": "Washer Old",
                        "status": "Đã hủy",
                        "attachments": [
                            {
                                "original_filename": "null00-006 REV .pdf",
                                "source_url": "http://vdm-intramart/imart/null00-006%20REV%20.pdf",
                                "download_status": "failed",
                                "http_status": 404,
                            }
                        ],
                    },
                ],
                subsystem_code="part3_banve",
            )
            p1_exporter.upsert_records(
                vault,
                [
                    {
                        "record_uid": "p7_fake_1",
                        "doc_no": "",
                        "title": "part7_chidaothaotac_active",
                        "status": "Đang hiệu lực",
                    },
                    {
                        "record_uid": "p7_real_1",
                        "doc_no": "0000A001",
                        "title": "Phụ lục CDTT",
                        "status": "-",
                        "extra": {"scope": "active"},
                    },
                ],
                subsystem_code="part7_chidaothaotac",
            )
            p1_exporter.upsert_records(
                vault,
                [
                    {
                        "record_uid": "p9_legacy_1",
                        "item_code": "FC120SE-76813A",
                        "doc_no": "11-BREAA",
                        "title": "FC120SE-76813A - CP0803 Rev.01 - Có",
                        "spec_summary": "Loại SP: CP0803 Rev.01 | Bộ: MAGNA AUTECA | Pallet: PF0803 Rev.01 | Carton: History 76813A | Khách hàng: Có",
                        "department": "FC120SE-76813 FL",
                        "status": "FM-FC120SE-01",
                    }
                ],
                subsystem_code="part9_cpfmea",
            )
            p1_exporter.upsert_records(
                vault,
                [
                    {
                        "record_uid": "p10_legacy_1",
                        "title": "Xem thư mục",
                        "spec_summary": "col_2: RS385PV-47102A | col_3: RS385PV | col_4: PPAP-19-010 | col_5: - | col_6: SEIKO EPSON | col_7: QC | col_8: Thông thường | col_9: - | col_10: 2019-01-24",
                    }
                ],
                subsystem_code="part10_ppap",
            )
            p1_exporter.migrate_to_canonical_vault(vault)

            # Force legacy pre-fix state in SQLite (`is_active=1` on Không sử dụng, noise equipment row)
            db_path = vault / "catalog_index.sqlite"
            with contextlib.closing(sqlite3.connect(db_path)) as conn:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO catalog_records (
                            record_uid, subsystem_code, doc_no, title, status, is_active, doc_status, updated_at
                        ) VALUES ('p5_ksd_1', 'part5_dieukien', 'P-001-00-358', 'ĐKSX cũ', 'Không sử dụng', 1, 'Không sử dụng', '2026-12-07T00:00:00Z')
                        """
                    )
                    conn.execute(
                        """
                        INSERT INTO equipment_items (
                            equip_uid, subsystem_code, equip_id, process_code, process_code_norm,
                            process_name, device_name, device_code, device_code_norm, note, quantity,
                            search_text_folded, updated_at
                        ) VALUES ('eq_hdr', 'part1_bo234', 'STT', 'Mã công đoạn', 'M-CNG-ON', 'Tên', 'TB', 'Mã thiết bị', 'M', '', '', '', '2026-12-07T00:00:00Z')
                        """
                    )
                    conn.execute(
                        """
                        INSERT INTO equipment_items (
                            equip_uid, subsystem_code, equip_id, process_code, process_code_norm,
                            process_name, device_name, device_code, device_code_norm, note, quantity,
                            search_text_folded, updated_at
                        ) VALUES ('eq_real', 'part1_bo234', '1', 'RS385', 'RS385', 'Quấn', 'Máy', 'DV1', 'DV1', 'OK', '2, resultNum=14231', 'rs385', '2026-12-07T00:00:00Z')
                        """
                    )

            diag_before = repair_mod.needs_offline_vault_repair(vault)
            self.assertTrue(diag_before["needs_repair"])
            self.assertEqual(diag_before["null_attachments"], 1)
            self.assertEqual(diag_before["empty_rev_attachments"], 2)

            rep = repair_mod.repair_offline_vault(storage_dir=vault, export_reports=False)
            self.assertTrue(rep["verification"]["all_checks_passed"])
            self.assertEqual(rep["after"]["null_attachments"], 0)
            self.assertEqual(rep["after"]["empty_rev_attachments"], 0)
            self.assertEqual(rep["after"]["canonical_files"], rep["before"]["canonical_files"])
            self.assertEqual(rep["after"]["part7_fake_rows"], 0)
            self.assertEqual(rep["after"]["part5_wrong_active_rows"], 0)
            self.assertEqual(rep["after"]["equipment_items"], 1)
            self.assertEqual(rep["after"]["equipment_noise_rows"], 0)

            diag_after = repair_mod.needs_offline_vault_repair(vault)
            self.assertFalse(diag_after["needs_repair"])

            reader2 = lookup_app.OfflineCatalogReader(vault)
            p9_fixed = reader2.get_record_detail("p9_legacy_1")
            assert p9_fixed is not None
            self.assertEqual(p9_fixed["manage_no"], "CP0803 Rev.01")
            self.assertEqual(p9_fixed["doc_no"], "PF0803 Rev.01")
            self.assertEqual(p9_fixed["department"], "")
            self.assertEqual(p9_fixed["status"], "Đang sử dụng")

            p10_fixed = reader2.get_record_detail("p10_legacy_1")
            assert p10_fixed is not None
            self.assertEqual(p10_fixed["item_code"], "RS385PV-47102A")
            self.assertEqual(p10_fixed["doc_no"], "PPAP-19-010")
            self.assertIn("SEIKO EPSON", p10_fixed["title"])


if __name__ == "__main__":
    unittest.main()
