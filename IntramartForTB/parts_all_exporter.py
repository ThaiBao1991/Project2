"""Multi-subsystem workspace manager and CSV/XLSX/Reconciliation exporter for Parts 1..10.

Zero network calls. Imports only intramart_common (M1), part1_bo234_exporter (M2),
Python stdlib, and openpyxl.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import json
import os
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union

import openpyxl
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font, PatternFill

from intramart_common import (
    DEFAULT_DATA_DIR,
    configure_utf8_stdio,
    get_catalog_db_path,
    get_subsystem,
    get_subsystem_dir,
    is_excluded_subsystem,
    list_subsystems,
    load_config,
)
from part1_bo234_exporter import (
    ATTACHMENTS_EXPORT_COLUMNS,
    CROSS_LINKS_EXPORT_COLUMNS,
    MAX_EXCEL_CELL_CHARS,
    RECONCILIATION_COLUMNS,
    RECORDS_EXPORT_COLUMNS,
    _cap_excel_cell,
    _compute_vault_summary_for_atts,
    _connect_db,
    _opt_str,
    _rel_from_exports,
    _resolve_under_root,
    _sanitize_export_text,
    _save_workbook_atomic,
    _write_csv_atomic,
    atomic_write_text,
    export_downloaded_files_ledger,
    init_catalog_db,
    upsert_records,
)

# ---------------------------------------------------------------------------
# Constants & Dataclasses
# ---------------------------------------------------------------------------

ALL_PARTS_RECORDS_COLUMNS: Tuple[str, ...] = (
    "record_uid",
    "subsystem_code",
    "subsystem_name",
    "item_code",
    "manage_no",
    "doc_no",
    "title",
    "spec_summary",
    "department",
    "status",
    "issue_date",
    "source_url",
    "raw_page_relpath",
    "attachment_count",
    "attachment_ok_count",
    "attachment_failed_count",
    "primary_local_relpath",
    "primary_abs_path",
    "all_local_relpaths",
    "all_abs_paths",
    "cross_link_keys",
    "updated_at",
)

ALL_PARTS_SUMMARY_SHEET_COLUMNS: Tuple[str, ...] = (
    "subsystem_id",
    "subsystem_code",
    "subsystem_name",
    "folder_name",
    "enabled",
    "record_count",
    "attachment_count",
    "attachment_ok_count",
    "attachment_failed_count",
    "missing_on_disk_count",
    "cross_link_count",
    "bom_count",
    "equipment_count",
)

ALL_PARTS_CROSS_LINKS_COLUMNS: Tuple[str, ...] = (
    "link_id",
    "subsystem_code",
    "subsystem_name",
    "record_uid",
    "item_code",
    "manage_no",
    "doc_no",
    "link_type",
    "link_key_norm",
    "link_key_raw",
    "target_hint",
)


@dataclass
class AllPartsExportResult:
    csv_path: Path
    xlsx_path: Path
    reconciliation_csv_path: Path
    record_count: int
    attachment_count: int
    cross_link_count: int


# ---------------------------------------------------------------------------
# Workspace & Part Resolution
# ---------------------------------------------------------------------------


def resolve_part_codes(part_arg: str = "all") -> List[str]:
    """Resolve CLI/API --part argument ('2'..'10', 'part2_cpline'..'part10_ppap', 'all') to subsystem codes."""
    raw = _opt_str(part_arg)
    if not raw or is_excluded_subsystem(raw):
        raise ValueError(f"Subsystem argument is empty or strictly excluded: {part_arg!r}")

    lowered = raw.lower()
    if lowered == "all":
        return [s.code for s in list_subsystems(include_disabled=True) if s.id >= 2]

    tokens = [t.strip() for t in raw.split(",") if t.strip()]
    if not tokens:
        raise ValueError(f"No valid subsystem specified in {part_arg!r}")

    all_subs = list_subsystems(include_disabled=True)
    by_id = {s.id: s.code for s in all_subs}
    resolved: List[str] = []
    for tok in tokens:
        if is_excluded_subsystem(tok):
            raise ValueError(f"Subsystem is strictly excluded: {tok!r}")
        if tok.isdigit():
            pid = int(tok)
            if pid not in by_id:
                raise ValueError(f"Unknown subsystem id: {pid}")
            code = by_id[pid]
        else:
            code = get_subsystem(tok).code
        if code not in resolved:
            resolved.append(code)
    return resolved


def ensure_subsystem_workspace(
    storage_dir: Union[str, Path], subsystem_code: str
) -> Dict[str, Path]:
    """Create <storage_dir>/<folder_name>/{raw_pages,files,exports,logs}, exports_all, and SQLite DB."""
    sub = get_subsystem(subsystem_code)
    root = Path(storage_dir)
    subsystem_root = get_subsystem_dir(root, sub.code)
    raw_pages = subsystem_root / "raw_pages"
    files_dir = subsystem_root / "files"
    exports_dir = subsystem_root / "exports"
    logs_dir = subsystem_root / "logs"
    exports_all_dir = root / "exports_all"

    for directory in (
        root,
        subsystem_root,
        raw_pages,
        files_dir,
        exports_dir,
        logs_dir,
        exports_all_dir,
    ):
        directory.mkdir(parents=True, exist_ok=True)

    db_path = init_catalog_db(root)
    return {
        "root": root,
        "subsystem_root": subsystem_root,
        "raw_pages": raw_pages,
        "files": files_dir,
        "exports": exports_dir,
        "logs": logs_dir,
        "exports_all": exports_all_dir,
        "db_path": db_path,
    }


# ---------------------------------------------------------------------------
# Write-Only Styled Workbook Helpers
# ---------------------------------------------------------------------------


def _make_header_cells(ws: Any, headers: Sequence[str]) -> List[WriteOnlyCell]:
    header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")
    cells: List[WriteOnlyCell] = []
    for h in headers:
        cell = WriteOnlyCell(ws, value=_cap_excel_cell(h))
        cell.fill = header_fill
        cell.font = header_font
        cells.append(cell)
    return cells


def _append_write_only_row(
    ws: Any,
    row_vals: Sequence[Any],
    hyperlink_map: Optional[Dict[int, str]],
    hyperlink_font: Font,
) -> None:
    if not hyperlink_map:
        ws.append([_cap_excel_cell(v) for v in row_vals])
        return

    row_cells: List[Any] = []
    for col_idx, raw_val in enumerate(row_vals):
        capped = _cap_excel_cell(raw_val)
        rel_target = hyperlink_map.get(col_idx)
        if rel_target:
            cell = WriteOnlyCell(ws, value=capped)
            cell.hyperlink = rel_target
            cell.font = hyperlink_font
            row_cells.append(cell)
        else:
            row_cells.append(capped)
    ws.append(row_cells)


# ---------------------------------------------------------------------------
# Per-Subsystem Exporter
# ---------------------------------------------------------------------------


def export_subsystem_outputs(
    storage_dir: Union[str, Path], subsystem_code: str
) -> Dict[str, Any]:
    """Export <subsystem_code>_summary.csv, <subsystem_code>_summary.xlsx, and <subsystem_code>_reconciliation.csv."""
    sub = get_subsystem(subsystem_code)
    ws_paths = ensure_subsystem_workspace(storage_dir, sub.code)
    storage_root = ws_paths["root"].resolve()
    exports_dir = ws_paths["exports"].resolve()
    db_path = ws_paths["db_path"]

    with contextlib.closing(_connect_db(db_path)) as conn:
        record_rows = conn.execute(
            """
            SELECT * FROM catalog_records
            WHERE subsystem_code = ?
            ORDER BY item_code, manage_no, doc_no, record_uid
            """,
            (sub.code,),
        ).fetchall()

        attachment_rows = conn.execute(
            """
            SELECT a.*, r.item_code, r.manage_no, r.doc_no, r.title
            FROM attachments a
            JOIN catalog_records r ON r.record_uid = a.record_uid
            WHERE a.subsystem_code = ?
            ORDER BY a.record_uid, a.att_uid
            """,
            (sub.code,),
        ).fetchall()

        cross_link_rows = conn.execute(
            """
            SELECT c.link_id, c.subsystem_code, c.record_uid,
                   r.item_code, r.manage_no, r.doc_no,
                   c.link_type, c.link_key_norm, c.link_key_raw, c.target_hint
            FROM cross_links c
            JOIN catalog_records r ON r.record_uid = c.record_uid
            WHERE c.subsystem_code = ?
            ORDER BY c.record_uid, c.link_type, c.link_key_norm
            """,
            (sub.code,),
        ).fetchall()

        crawl_run_rows = conn.execute(
            """
            SELECT * FROM crawl_runs
            WHERE subsystem_code = ?
            ORDER BY started_at, run_id
            """,
            (sub.code,),
        ).fetchall()

        shared_ref_rows = conn.execute(
            """
            SELECT canonical_uid, COUNT(*) AS cnt
            FROM attachments
            WHERE canonical_uid != ''
            GROUP BY canonical_uid
            """
        ).fetchall()
        shared_ref_counts = {r["canonical_uid"]: int(r["cnt"]) for r in shared_ref_rows}
        canonical_files_total = int(
            conn.execute("SELECT COUNT(*) FROM canonical_files").fetchone()[0]
        )

    atts_by_record: Dict[str, List[Dict[str, Any]]] = {}
    enriched_atts: List[Dict[str, Any]] = []
    for row in attachment_rows:
        local_rel = _opt_str(row["local_relpath"])
        resolved_abs = _resolve_under_root(storage_root, local_rel)
        file_exists = bool(resolved_abs is not None and resolved_abs.is_file())
        abs_str = str(resolved_abs) if resolved_abs is not None else ""
        rel_export = _rel_from_exports(resolved_abs, exports_dir) if resolved_abs is not None else ""
        cuid = _opt_str(row["canonical_uid"]) if "canonical_uid" in row.keys() else ""
        ref_cnt = shared_ref_counts.get(cuid, 1 if file_exists else 0) if cuid else (1 if file_exists else 0)
        src_url_clean = _opt_str(row["source_url"])
        if "/imart/null" in src_url_clean.lower() or src_url_clean.lower().startswith("null"):
            src_url_clean = ""
        item = {
            "att_uid": row["att_uid"],
            "subsystem_code": row["subsystem_code"],
            "record_uid": row["record_uid"],
            "item_code": _opt_str(row["item_code"]),
            "manage_no": _opt_str(row["manage_no"]),
            "doc_no": _opt_str(row["doc_no"]),
            "title": _opt_str(row["title"]),
            "original_filename": _opt_str(row["original_filename"]),
            "local_relpath": local_rel,
            "abs_path": abs_str,
            "resolved_abs": resolved_abs,
            "rel_from_exports": rel_export,
            "file_exists": file_exists,
            "file_ext": _opt_str(row["file_ext"]),
            "file_size": row["file_size"],
            "sha256": _opt_str(row["sha256"]),
            "source_url": src_url_clean,
            "download_status": _opt_str(row["download_status"]),
            "http_status": row["http_status"],
            "error_message": _opt_str(row["error_message"]),
            "downloaded_at": _opt_str(row["downloaded_at"]),
            "canonical_uid": cuid,
            "shared_ref_count": ref_cnt,
        }
        enriched_atts.append(item)
        atts_by_record.setdefault(row["record_uid"], []).append(item)

    links_by_record: Dict[str, List[str]] = {}
    for cl in cross_link_rows:
        norm = _opt_str(cl["link_key_norm"])
        if norm:
            bucket = links_by_record.setdefault(cl["record_uid"], [])
            if norm not in bucket:
                bucket.append(norm)

    records_data_rows: List[List[Any]] = []
    record_hyperlinks: List[Dict[int, str]] = []
    for rec in record_rows:
        rec_uid = rec["record_uid"]
        rec_atts = atts_by_record.get(rec_uid, [])
        att_count = len(rec_atts)
        att_ok_count = sum(
            1 for a in rec_atts if a["download_status"] == "ok" and a["file_exists"]
        )
        att_failed_count = att_count - att_ok_count

        primary_att: Optional[Dict[str, Any]] = None
        for a in rec_atts:
            if a["download_status"] == "ok" and a["local_relpath"]:
                primary_att = a
                break
        if primary_att is None:
            for a in rec_atts:
                if a["local_relpath"]:
                    primary_att = a
                    break

        primary_rel = primary_att["local_relpath"] if primary_att else ""
        primary_abs = primary_att["abs_path"] if primary_att else ""
        primary_export_rel = primary_att["rel_from_exports"] if primary_att else ""

        all_local_rels = _cap_excel_cell("; ".join(a["local_relpath"] for a in rec_atts if a["local_relpath"]))
        all_abs = _cap_excel_cell("; ".join(a["abs_path"] for a in rec_atts if a["abs_path"]))
        cross_link_keys = _cap_excel_cell("; ".join(links_by_record.get(rec_uid, [])))

        raw_rel = _opt_str(rec["raw_page_relpath"])
        raw_abs = _resolve_under_root(storage_root, raw_rel)
        raw_export_rel = _rel_from_exports(raw_abs, exports_dir) if raw_abs is not None else ""

        records_data_rows.append(
            [
                rec_uid,
                _opt_str(rec["subsystem_code"]),
                _opt_str(rec["item_code"]),
                _opt_str(rec["manage_no"]),
                _opt_str(rec["doc_no"]),
                _opt_str(rec["title"]),
                _opt_str(rec["spec_summary"]),
                _opt_str(rec["department"]),
                _opt_str(rec["status"]),
                _opt_str(rec["issue_date"]),
                _opt_str(rec["source_url"]),
                raw_rel,
                att_count,
                att_ok_count,
                att_failed_count,
                primary_rel,
                primary_abs,
                all_local_rels,
                all_abs,
                cross_link_keys,
                _opt_str(rec["updated_at"]),
            ]
        )
        hl_map: Dict[int, str] = {}
        if primary_export_rel:
            hl_map[15] = primary_export_rel
        if raw_export_rel:
            hl_map[11] = raw_export_rel
        record_hyperlinks.append(hl_map)

    att_data_rows: List[List[Any]] = []
    att_hyperlinks: List[Dict[int, str]] = []
    for a in enriched_atts:
        att_data_rows.append(
            [
                a["att_uid"],
                a["record_uid"],
                a["item_code"],
                a["manage_no"],
                a["doc_no"],
                a["title"],
                a["original_filename"],
                a["local_relpath"],
                a["abs_path"],
                a["file_ext"],
                a["file_size"] if a["file_size"] is not None else "",
                a["sha256"],
                a["source_url"],
                a["download_status"],
                a["http_status"] if a["http_status"] is not None else "",
                a["error_message"],
                a["downloaded_at"],
                a["canonical_uid"],
                a["shared_ref_count"],
            ]
        )
        hl_map = {}
        if a["rel_from_exports"]:
            hl_map[7] = a["rel_from_exports"]
        att_hyperlinks.append(hl_map)

    downloaded_ok_total = sum(
        1 for a in enriched_atts if a["download_status"] == "ok" and a["file_exists"]
    )
    failed_total = sum(1 for a in enriched_atts if a["download_status"] != "ok")
    missing_on_disk_total = sum(
        1 for a in enriched_atts if a["download_status"] == "ok" and not a["file_exists"]
    )

    latest_run = crawl_run_rows[-1] if crawl_run_rows else None
    summary_expected = (
        latest_run["expected_count"]
        if latest_run is not None and latest_run["expected_count"] is not None
        else ""
    )
    summary_est_bytes = (
        latest_run["estimated_bytes"]
        if latest_run is not None and latest_run["estimated_bytes"] is not None
        else 0
    )
    summary_status = (
        "ok" if (failed_total == 0 and missing_on_disk_total == 0) else "attention_needed"
    )

    vault_summary = _compute_vault_summary_for_atts(
        storage_root, enriched_atts, canonical_files_count=canonical_files_total
    )

    recon_rows: List[List[Any]] = [
        [
            "SUMMARY",
            "",
            sub.code,
            summary_status,
            summary_expected,
            summary_est_bytes,
            len(record_rows),
            downloaded_ok_total,
            failed_total,
            missing_on_disk_total,
            "",
            "",
            "",
            "",
            "",
            "",
        ],
        [
            "VAULT_SUMMARY",
            "",
            sub.code,
            "ok" if missing_on_disk_total == 0 else "attention_needed",
            "",
            vault_summary["physical_vault_bytes"],
            vault_summary["canonical_files_count"],
            downloaded_ok_total,
            "",
            missing_on_disk_total,
            "",
            "",
            "",
            "",
            "",
            (
                f"canonical_files_count={vault_summary['canonical_files_count']}; "
                f"logical_attachment_bytes={vault_summary['logical_attachment_bytes']}; "
                f"physical_vault_bytes={vault_summary['physical_vault_bytes']}; "
                f"saved_bytes={vault_summary['saved_bytes']}"
            ),
        ],
    ]

    for run_row in crawl_run_rows:
        recon_rows.append(
            [
                "RUN",
                _opt_str(run_row["run_id"]),
                _opt_str(run_row["subsystem_code"]),
                _opt_str(run_row["status"]),
                run_row["expected_count"] if run_row["expected_count"] is not None else "",
                run_row["estimated_bytes"] if run_row["estimated_bytes"] is not None else 0,
                run_row["fetched_records"] if run_row["fetched_records"] is not None else 0,
                run_row["downloaded_files"] if run_row["downloaded_files"] is not None else 0,
                run_row["failed_files"] if run_row["failed_files"] is not None else 0,
                "",
                "",
                "",
                "",
                "",
                "",
                _opt_str(run_row["notes"]),
            ]
        )

    for a in enriched_atts:
        if a["download_status"] != "ok" or not a["file_exists"]:
            err_status = (
                "missing_on_disk"
                if (a["download_status"] == "ok" and not a["file_exists"])
                else a["download_status"]
            )
            err_msg = a["error_message"] or (
                "File missing on disk"
                if (a["download_status"] == "ok" and not a["file_exists"])
                else ""
            )
            recon_rows.append(
                [
                    "ERROR_ITEM",
                    "",
                    a["subsystem_code"],
                    err_status,
                    "",
                    "",
                    "",
                    "",
                    "",
                    1 if (a["download_status"] == "ok" and not a["file_exists"]) else 0,
                    a["record_uid"],
                    a["att_uid"],
                    a["original_filename"],
                    a["local_relpath"],
                    a["http_status"] if a["http_status"] is not None else "",
                    err_msg,
                ]
            )

    cross_link_data_rows: List[List[Any]] = [
        [
            cl["link_id"],
            _opt_str(cl["subsystem_code"]),
            _opt_str(cl["record_uid"]),
            _opt_str(cl["item_code"]),
            _opt_str(cl["manage_no"]),
            _opt_str(cl["doc_no"]),
            _opt_str(cl["link_type"]),
            _opt_str(cl["link_key_norm"]),
            _opt_str(cl["link_key_raw"]),
            _opt_str(cl["target_hint"]),
        ]
        for cl in cross_link_rows
    ]

    summary_csv_path = exports_dir / f"{sub.code}_summary.csv"
    summary_xlsx_path = exports_dir / f"{sub.code}_summary.xlsx"
    recon_csv_path = exports_dir / f"{sub.code}_reconciliation.csv"

    _write_csv_atomic(summary_csv_path, RECORDS_EXPORT_COLUMNS, records_data_rows)
    _write_csv_atomic(recon_csv_path, RECONCILIATION_COLUMNS, recon_rows)

    wb = openpyxl.Workbook(write_only=True)
    try:
        hyperlink_font = Font(color="0563C1", underline="single")

        def _populate_write_only_sheet(
            title: str,
            headers: Sequence[str],
            rows: Sequence[Sequence[Any]],
            hyperlinks: Optional[Sequence[Dict[int, str]]] = None,
        ) -> None:
            ws = wb.create_sheet(title=title)
            ws.freeze_panes = "A2"
            ws.append(_make_header_cells(ws, headers))
            for r_idx, row_vals in enumerate(rows):
                hl_map = hyperlinks[r_idx] if hyperlinks and r_idx < len(hyperlinks) else None
                _append_write_only_row(ws, row_vals, hl_map, hyperlink_font)

        _populate_write_only_sheet(
            "Records", RECORDS_EXPORT_COLUMNS, records_data_rows, record_hyperlinks
        )
        _populate_write_only_sheet(
            "Attachments", ATTACHMENTS_EXPORT_COLUMNS, att_data_rows, att_hyperlinks
        )
        _populate_write_only_sheet("Reconciliation", RECONCILIATION_COLUMNS, recon_rows)
        _populate_write_only_sheet(
            "CrossLinks", CROSS_LINKS_EXPORT_COLUMNS, cross_link_data_rows
        )

        _save_workbook_atomic(wb, summary_xlsx_path)
    finally:
        wb.close()

    return {
        "subsystem_code": sub.code,
        "subsystem_name": sub.name,
        "csv_path": str(summary_csv_path),
        "xlsx_path": str(summary_xlsx_path),
        "reconciliation_csv_path": str(recon_csv_path),
        "record_count": len(record_rows),
        "attachment_count": len(enriched_atts),
        "cross_link_count": len(cross_link_rows),
        "canonical_files_count": vault_summary["canonical_files_count"],
        "logical_attachment_bytes": vault_summary["logical_attachment_bytes"],
        "physical_vault_bytes": vault_summary["physical_vault_bytes"],
        "saved_bytes": vault_summary["saved_bytes"],
    }


# ---------------------------------------------------------------------------
# Unified All-Parts Exporter (Parts 1..10)
# ---------------------------------------------------------------------------


def export_all_parts_outputs(storage_dir: Union[str, Path]) -> Dict[str, Any]:
    """Export unified all_parts_summary.csv, all_parts_summary.xlsx, and all_parts_reconciliation.csv."""
    root = Path(storage_dir)
    root.mkdir(parents=True, exist_ok=True)
    exports_all_dir = (root / "exports_all").resolve()
    exports_all_dir.mkdir(parents=True, exist_ok=True)
    db_path = init_catalog_db(root)
    storage_root = root.resolve()

    all_subs = list_subsystems(include_disabled=True)
    sub_by_code = {s.code: s for s in all_subs}

    with contextlib.closing(_connect_db(db_path)) as conn:
        record_rows = conn.execute(
            """
            SELECT r.*, s.id AS subsystem_id, s.name AS subsystem_name
            FROM catalog_records r
            JOIN subsystems s ON s.code = r.subsystem_code
            ORDER BY s.id, r.item_code, r.manage_no, r.doc_no, r.record_uid
            """
        ).fetchall()

        attachment_rows = conn.execute(
            """
            SELECT att_uid, subsystem_code, record_uid, original_filename, local_relpath,
                   download_status, http_status, error_message
            FROM attachments
            ORDER BY subsystem_code, record_uid, att_uid
            """
        ).fetchall()

        cross_link_rows = conn.execute(
            """
            SELECT c.link_id, c.subsystem_code, s.name AS subsystem_name, c.record_uid,
                   r.item_code, r.manage_no, r.doc_no,
                   c.link_type, c.link_key_norm, c.link_key_raw, c.target_hint
            FROM cross_links c
            JOIN catalog_records r ON r.record_uid = c.record_uid
            JOIN subsystems s ON s.code = c.subsystem_code
            ORDER BY s.id, c.record_uid, c.link_type, c.link_key_norm
            """
        ).fetchall()

        crawl_run_rows = conn.execute(
            """
            SELECT r.*, s.id AS subsystem_id
            FROM crawl_runs r
            JOIN subsystems s ON s.code = r.subsystem_code
            ORDER BY s.id, r.started_at, r.run_id
            """
        ).fetchall()

        bom_counts_raw = conn.execute(
            "SELECT subsystem_code, COUNT(*) AS cnt FROM bom_items GROUP BY subsystem_code"
        ).fetchall()
        equip_counts_raw = conn.execute(
            "SELECT subsystem_code, COUNT(*) AS cnt FROM equipment_items GROUP BY subsystem_code"
        ).fetchall()
        canonical_files_total = int(
            conn.execute("SELECT COUNT(*) FROM canonical_files").fetchone()[0]
        )

    bom_counts_by_sub = {r["subsystem_code"]: int(r["cnt"]) for r in bom_counts_raw}
    equip_counts_by_sub = {r["subsystem_code"]: int(r["cnt"]) for r in equip_counts_raw}

    # Precompute per-subsystem & per-record attachment info
    atts_by_record: Dict[str, List[Dict[str, Any]]] = {}
    atts_by_sub: Dict[str, List[Dict[str, Any]]] = {s.code: [] for s in all_subs}
    all_enriched_atts: List[Dict[str, Any]] = []
    for row in attachment_rows:
        scode = row["subsystem_code"]
        local_rel = _opt_str(row["local_relpath"])
        resolved_abs = _resolve_under_root(storage_root, local_rel)
        file_exists = bool(resolved_abs is not None and resolved_abs.is_file())
        abs_str = str(resolved_abs) if resolved_abs is not None else ""
        rel_export = (
            _rel_from_exports(resolved_abs, exports_all_dir) if resolved_abs is not None else ""
        )
        item = {
            "att_uid": row["att_uid"],
            "subsystem_code": scode,
            "record_uid": row["record_uid"],
            "original_filename": _opt_str(row["original_filename"]),
            "local_relpath": local_rel,
            "abs_path": abs_str,
            "resolved_abs": resolved_abs,
            "rel_from_exports": rel_export,
            "file_exists": file_exists,
            "download_status": _opt_str(row["download_status"]),
            "http_status": row["http_status"],
            "error_message": _opt_str(row["error_message"]),
        }
        all_enriched_atts.append(item)
        atts_by_record.setdefault(row["record_uid"], []).append(item)
        if scode in atts_by_sub:
            atts_by_sub[scode].append(item)

    links_by_record: Dict[str, List[str]] = {}
    cross_count_by_sub: Dict[str, int] = {s.code: 0 for s in all_subs}
    for cl in cross_link_rows:
        scode = cl["subsystem_code"]
        if scode in cross_count_by_sub:
            cross_count_by_sub[scode] += 1
        norm = _opt_str(cl["link_key_norm"])
        if norm:
            bucket = links_by_record.setdefault(cl["record_uid"], [])
            if norm not in bucket:
                bucket.append(norm)

    record_count_by_sub: Dict[str, int] = {s.code: 0 for s in all_subs}
    for rec in record_rows:
        scode = rec["subsystem_code"]
        if scode in record_count_by_sub:
            record_count_by_sub[scode] += 1

    runs_by_sub: Dict[str, List[sqlite3.Row]] = {s.code: [] for s in all_subs}
    for rr in crawl_run_rows:
        scode = rr["subsystem_code"]
        if scode in runs_by_sub:
            runs_by_sub[scode].append(rr)

    # Build per-subsystem summary table & all_parts_reconciliation rows
    per_sub_summary: List[Dict[str, Any]] = []
    summary_sheet_rows: List[List[Any]] = []
    recon_rows: List[List[Any]] = []

    total_records = 0
    total_atts = 0
    total_att_ok = 0
    total_att_failed = 0
    total_missing = 0
    total_cross_links = 0
    total_bom = 0
    total_equip = 0
    total_est_bytes = 0

    for sub in all_subs:
        sub_atts = atts_by_sub.get(sub.code, [])
        rec_cnt = record_count_by_sub.get(sub.code, 0)
        att_cnt = len(sub_atts)
        ok_cnt = sum(1 for a in sub_atts if a["download_status"] == "ok" and a["file_exists"])
        failed_cnt = sum(1 for a in sub_atts if a["download_status"] != "ok")
        missing_cnt = sum(
            1 for a in sub_atts if a["download_status"] == "ok" and not a["file_exists"]
        )
        cl_cnt = cross_count_by_sub.get(sub.code, 0)
        bom_cnt = bom_counts_by_sub.get(sub.code, 0)
        equip_cnt = equip_counts_by_sub.get(sub.code, 0)

        sub_runs = runs_by_sub.get(sub.code, [])
        latest_run = sub_runs[-1] if sub_runs else None
        expected_cnt = (
            latest_run["expected_count"]
            if latest_run is not None and latest_run["expected_count"] is not None
            else ""
        )
        est_bytes = (
            int(latest_run["estimated_bytes"])
            if latest_run is not None and latest_run["estimated_bytes"] is not None
            else 0
        )
        sub_status = "ok" if (failed_cnt == 0 and missing_cnt == 0) else "attention_needed"

        total_records += rec_cnt
        total_atts += att_cnt
        total_att_ok += ok_cnt
        total_att_failed += failed_cnt
        total_missing += missing_cnt
        total_cross_links += cl_cnt
        total_bom += bom_cnt
        total_equip += equip_cnt
        total_est_bytes += est_bytes

        per_sub_summary.append(
            {
                "subsystem_id": sub.id,
                "subsystem_code": sub.code,
                "subsystem_name": sub.name,
                "folder_name": sub.folder_name,
                "enabled": sub.enabled,
                "record_count": rec_cnt,
                "attachment_count": att_cnt,
                "attachment_ok_count": ok_cnt,
                "attachment_failed_count": failed_cnt,
                "missing_on_disk_count": missing_cnt,
                "cross_link_count": cl_cnt,
                "bom_count": bom_cnt,
                "equipment_count": equip_cnt,
            }
        )
        summary_sheet_rows.append(
            [
                sub.id,
                sub.code,
                sub.name,
                sub.folder_name,
                1 if sub.enabled else 0,
                rec_cnt,
                att_cnt,
                ok_cnt,
                failed_cnt,
                missing_cnt,
                cl_cnt,
                bom_cnt,
                equip_cnt,
            ]
        )
        recon_rows.append(
            [
                "SUMMARY",
                "",
                sub.code,
                sub_status,
                expected_cnt,
                est_bytes,
                rec_cnt,
                ok_cnt,
                failed_cnt,
                missing_cnt,
                "",
                "",
                "",
                "",
                "",
                "",
            ]
        )

    summary_sheet_rows.append(
        [
            "",
            "ALL_PARTS_TOTAL",
            "Tổng hợp Parts 1–10",
            "",
            "",
            total_records,
            total_atts,
            total_att_ok,
            total_att_failed,
            total_missing,
            total_cross_links,
            total_bom,
            total_equip,
        ]
    )

    all_vault_summary = _compute_vault_summary_for_atts(
        storage_root, all_enriched_atts, canonical_files_count=canonical_files_total
    )

    all_status = "ok" if (total_att_failed == 0 and total_missing == 0) else "attention_needed"
    recon_rows.append(
        [
            "ALL_PARTS_TOTAL",
            "",
            "all",
            all_status,
            "",
            total_est_bytes,
            total_records,
            total_att_ok,
            total_att_failed,
            total_missing,
            "",
            "",
            "",
            "",
            "",
            "",
        ]
    )
    recon_rows.append(
        [
            "VAULT_SUMMARY",
            "",
            "all",
            "ok" if total_missing == 0 else "attention_needed",
            "",
            all_vault_summary["physical_vault_bytes"],
            all_vault_summary["canonical_files_count"],
            total_att_ok,
            "",
            total_missing,
            "",
            "",
            "",
            "",
            "",
            (
                f"canonical_files_count={all_vault_summary['canonical_files_count']}; "
                f"logical_attachment_bytes={all_vault_summary['logical_attachment_bytes']}; "
                f"physical_vault_bytes={all_vault_summary['physical_vault_bytes']}; "
                f"saved_bytes={all_vault_summary['saved_bytes']}"
            ),
        ]
    )

    for run_row in crawl_run_rows:
        recon_rows.append(
            [
                "RUN",
                _opt_str(run_row["run_id"]),
                _opt_str(run_row["subsystem_code"]),
                _opt_str(run_row["status"]),
                run_row["expected_count"] if run_row["expected_count"] is not None else "",
                run_row["estimated_bytes"] if run_row["estimated_bytes"] is not None else 0,
                run_row["fetched_records"] if run_row["fetched_records"] is not None else 0,
                run_row["downloaded_files"] if run_row["downloaded_files"] is not None else 0,
                run_row["failed_files"] if run_row["failed_files"] is not None else 0,
                "",
                "",
                "",
                "",
                "",
                "",
                _opt_str(run_row["notes"]),
            ]
        )

    for sub in all_subs:
        for a in atts_by_sub.get(sub.code, []):
            if a["download_status"] != "ok" or not a["file_exists"]:
                err_status = (
                    "missing_on_disk"
                    if (a["download_status"] == "ok" and not a["file_exists"])
                    else a["download_status"]
                )
                err_msg = a["error_message"] or (
                    "File missing on disk"
                    if (a["download_status"] == "ok" and not a["file_exists"])
                    else ""
                )
                recon_rows.append(
                    [
                        "ERROR_ITEM",
                        "",
                        a["subsystem_code"],
                        err_status,
                        "",
                        "",
                        "",
                        "",
                        "",
                        1 if (a["download_status"] == "ok" and not a["file_exists"]) else 0,
                        a["record_uid"],
                        a["att_uid"],
                        a["original_filename"],
                        a["local_relpath"],
                        a["http_status"] if a["http_status"] is not None else "",
                        err_msg,
                    ]
                )

    all_csv_path = exports_all_dir / "all_parts_summary.csv"
    all_xlsx_path = exports_all_dir / "all_parts_summary.xlsx"
    all_recon_path = exports_all_dir / "all_parts_reconciliation.csv"

    _write_csv_atomic(all_recon_path, RECONCILIATION_COLUMNS, recon_rows)

    # Stream all_parts_summary.csv and all_parts_summary.xlsx (write_only=True) together
    csv_part = Path(f"{all_csv_path}.part")
    xlsx_part = Path(f"{all_xlsx_path}.part")
    wb = openpyxl.Workbook(write_only=True)
    try:
        hyperlink_font = Font(color="0563C1", underline="single")

        ws_summary = wb.create_sheet(title="Summary")
        ws_summary.freeze_panes = "A2"
        ws_summary.append(_make_header_cells(ws_summary, ALL_PARTS_SUMMARY_SHEET_COLUMNS))
        for s_row in summary_sheet_rows:
            ws_summary.append([_cap_excel_cell(v) for v in s_row])

        ws_records = wb.create_sheet(title="Records")
        ws_records.freeze_panes = "A2"
        ws_records.append(_make_header_cells(ws_records, ALL_PARTS_RECORDS_COLUMNS))

        with csv_part.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow([_sanitize_export_text(h) for h in ALL_PARTS_RECORDS_COLUMNS])

            for rec in record_rows:
                rec_uid = rec["record_uid"]
                scode = _opt_str(rec["subsystem_code"])
                sname = _opt_str(rec["subsystem_name"]) or (
                    sub_by_code[scode].name if scode in sub_by_code else ""
                )
                rec_atts = atts_by_record.get(rec_uid, [])
                att_count = len(rec_atts)
                att_ok_count = sum(
                    1 for a in rec_atts if a["download_status"] == "ok" and a["file_exists"]
                )
                att_failed_count = att_count - att_ok_count

                primary_att: Optional[Dict[str, Any]] = None
                for a in rec_atts:
                    if a["download_status"] == "ok" and a["local_relpath"]:
                        primary_att = a
                        break
                if primary_att is None:
                    for a in rec_atts:
                        if a["local_relpath"]:
                            primary_att = a
                            break

                primary_rel = primary_att["local_relpath"] if primary_att else ""
                primary_abs = primary_att["abs_path"] if primary_att else ""
                primary_export_rel = primary_att["rel_from_exports"] if primary_att else ""

                all_local_rels = _cap_excel_cell(
                    "; ".join(a["local_relpath"] for a in rec_atts if a["local_relpath"])
                )
                all_abs = _cap_excel_cell(
                    "; ".join(a["abs_path"] for a in rec_atts if a["abs_path"])
                )
                cross_link_keys = _cap_excel_cell("; ".join(links_by_record.get(rec_uid, [])))

                raw_rel = _opt_str(rec["raw_page_relpath"])
                raw_abs = _resolve_under_root(storage_root, raw_rel)
                raw_export_rel = (
                    _rel_from_exports(raw_abs, exports_all_dir) if raw_abs is not None else ""
                )

                row_vals = [
                    rec_uid,
                    scode,
                    sname,
                    _opt_str(rec["item_code"]),
                    _opt_str(rec["manage_no"]),
                    _opt_str(rec["doc_no"]),
                    _opt_str(rec["title"]),
                    _opt_str(rec["spec_summary"]),
                    _opt_str(rec["department"]),
                    _opt_str(rec["status"]),
                    _opt_str(rec["issue_date"]),
                    _opt_str(rec["source_url"]),
                    raw_rel,
                    att_count,
                    att_ok_count,
                    att_failed_count,
                    primary_rel,
                    primary_abs,
                    all_local_rels,
                    all_abs,
                    cross_link_keys,
                    _opt_str(rec["updated_at"]),
                ]
                writer.writerow(
                    [
                        ""
                        if v is None
                        else (
                            v
                            if isinstance(v, (int, float)) and not isinstance(v, bool)
                            else _sanitize_export_text(v)
                        )
                        for v in row_vals
                    ]
                )
                hl_map: Dict[int, str] = {}
                if primary_export_rel:
                    hl_map[16] = primary_export_rel  # primary_local_relpath
                if raw_export_rel:
                    hl_map[12] = raw_export_rel  # raw_page_relpath
                _append_write_only_row(ws_records, row_vals, hl_map or None, hyperlink_font)

            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass

        ws_cross = wb.create_sheet(title="CrossLinks")
        ws_cross.freeze_panes = "A2"
        ws_cross.append(_make_header_cells(ws_cross, ALL_PARTS_CROSS_LINKS_COLUMNS))
        for cl in cross_link_rows:
            ws_cross.append(
                [
                    _cap_excel_cell(cl["link_id"]),
                    _cap_excel_cell(_opt_str(cl["subsystem_code"])),
                    _cap_excel_cell(_opt_str(cl["subsystem_name"])),
                    _cap_excel_cell(_opt_str(cl["record_uid"])),
                    _cap_excel_cell(_opt_str(cl["item_code"])),
                    _cap_excel_cell(_opt_str(cl["manage_no"])),
                    _cap_excel_cell(_opt_str(cl["doc_no"])),
                    _cap_excel_cell(_opt_str(cl["link_type"])),
                    _cap_excel_cell(_opt_str(cl["link_key_norm"])),
                    _cap_excel_cell(_opt_str(cl["link_key_raw"])),
                    _cap_excel_cell(_opt_str(cl["target_hint"])),
                ]
            )

        wb.save(str(xlsx_part))
        os.replace(csv_part, all_csv_path)
        os.replace(xlsx_part, all_xlsx_path)
    except Exception:
        for p in (csv_part, xlsx_part):
            if p.exists():
                try:
                    p.unlink()
                except OSError:
                    pass
        raise
    finally:
        wb.close()

    ledger_csv_path = export_downloaded_files_ledger(
        root, out_csv_path=exports_all_dir / "downloaded_files_ledger.csv"
    )

    return {
        "csv_path": str(all_csv_path),
        "xlsx_path": str(all_xlsx_path),
        "reconciliation_csv_path": str(all_recon_path),
        "downloaded_files_ledger_csv_path": str(ledger_csv_path),
        "record_count": total_records,
        "attachment_count": total_atts,
        "cross_link_count": total_cross_links,
        "per_subsystem": per_sub_summary,
        "canonical_files_count": all_vault_summary["canonical_files_count"],
        "logical_attachment_bytes": all_vault_summary["logical_attachment_bytes"],
        "physical_vault_bytes": all_vault_summary["physical_vault_bytes"],
        "saved_bytes": all_vault_summary["saved_bytes"],
    }


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------


def main(argv: Optional[Sequence[str]] = None) -> int:
    configure_utf8_stdio()
    cfg = load_config()

    parser = argparse.ArgumentParser(
        description="Intramart Parts 2..10 & All-Parts offline catalog exporter"
    )
    parser.add_argument(
        "--storage-dir",
        default=cfg.storage_dir or str(DEFAULT_DATA_DIR),
        help=f"Target storage directory (default from config: {cfg.storage_dir})",
    )
    parser.add_argument(
        "--part",
        default="all",
        help="Target part: 2..10, part2_cpline..part10_ppap, or all (default: all)",
    )
    parser.add_argument(
        "--init-only",
        action="store_true",
        help="Initialize subsystem workspace folders, exports_all/, and SQLite schema only",
    )
    parser.add_argument(
        "--export-only",
        action="store_true",
        help="Export CSV, XLSX, and reconciliation reports from existing SQLite catalog",
    )

    args = parser.parse_args(list(argv) if argv is not None else None)
    storage_dir = Path(args.storage_dir)
    part_codes = resolve_part_codes(args.part)

    initialized: List[str] = []
    for code in part_codes:
        ensure_subsystem_workspace(storage_dir, code)
        initialized.append(code)

    if args.init_only:
        print(
            json.dumps(
                {
                    "action": "init_only",
                    "storage_dir": str(storage_dir),
                    "db_path": str(get_catalog_db_path(storage_dir)),
                    "subsystems": initialized,
                },
                ensure_ascii=False,
            )
        )
        return 0

    subsystem_exports: List[Dict[str, Any]] = []
    for code in part_codes:
        subsystem_exports.append(export_subsystem_outputs(storage_dir, code))

    all_parts_export: Optional[Dict[str, Any]] = None
    if _opt_str(args.part).lower() == "all":
        all_parts_export = export_all_parts_outputs(storage_dir)

    output: Dict[str, Any] = {
        "storage_dir": str(storage_dir),
        "db_path": str(get_catalog_db_path(storage_dir)),
        "subsystem_exports": subsystem_exports,
    }
    if all_parts_export is not None:
        output["all_parts_export"] = all_parts_export

    print(json.dumps(output, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
