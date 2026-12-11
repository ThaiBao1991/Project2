"""Package all control/automation files into a timestamped ZIP in `backup/`.

Strictly excludes offline source vaults on drive `D:\\` (e.g. `D:\\Intramart_TaiLieuChiThiSX`),
bulk data exports (`output_export/`), cache directories (`__pycache__/`, `.git/`), `backup/` itself,
and any credential/cookie files. Includes `backup_manifest.json` with SHA-256 checksums and
verifies archive integrity immediately after creation.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

EXCLUDED_DIR_NAMES: frozenset[str] = frozenset(
    {
        "__pycache__",
        ".git",
        ".hg",
        ".svn",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".venv",
        "venv",
        "node_modules",
        "backup",
        "output_export",
        "raw_xls",
        "shared_files",
        "raw_pages",
        "files",
        "exports",
        "exports_all",
        "logs",
        "01_bo_2_3_4_diem",
        "02_ban_chi_thi_thay_doi_cp_line",
        "03_ban_ve_linh_kien",
        "04_chi_thi_ngoai_le_thao_tac_dac_biet",
        "05_bieu_dieu_kien_san_xuat",
        "06_fvdm_fmab_hinh_mau",
        "07_quan_ly_ban_chi_dao_thao_tac",
        "08_ban_thuyet_minh_kiem_tra",
        "09_cp_fmea",
        "10_ppap",
    }
)

EXCLUDED_SUFFIXES: frozenset[str] = frozenset(
    {
        ".pyc",
        ".pyo",
        ".pyd",
        ".sqlite",
        ".sqlite3",
        ".db",
        ".bak",
        ".part",
        ".tmp",
        ".zip",
        ".rar",
        ".7z",
        ".pdf",
        ".xls",
        ".xlsx",
        ".xlsb",
        ".xlsm",
        ".csv",
        ".env",
        ".key",
        ".pem",
    }
)

CONTROL_SUFFIXES: frozenset[str] = frozenset(
    {
        ".py",
        ".bat",
        ".cmd",
        ".md",
        ".txt",
        ".json",
        ".yaml",
        ".yml",
        ".toml",
        ".ini",
        ".cfg",
        ".code-workspace",
    }
)

SENSITIVE_NAME_RE = re.compile(
    r"(?:^|[._-])(?:env|secret|secrets|cookie|cookies|jsessionid|token|credential|credentials|password)(?:[._-]|$)",
    re.IGNORECASE,
)
SAFE_LABEL_RE = re.compile(r"[^A-Za-z0-9_-]+")
MAX_CONTROL_FILE_BYTES = 20 * 1024 * 1024


@dataclass(frozen=True)
class BackupEntry:
    rel_path: str
    archive_path: str
    size_bytes: int
    sha256: str


@dataclass(frozen=True)
class BackupResult:
    zip_path: Path
    backup_dir: Path
    project_dir: Path
    file_count: int
    total_bytes: int
    compressed_bytes: int
    verified: bool
    entries: List[BackupEntry]


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _should_include_file(path: Path, rel_parts: Tuple[str, ...]) -> Tuple[bool, str]:
    """Return `(True, '')` if `path` is a safe control/documentation file to back up."""
    for part in rel_parts[:-1]:
        if part.lower() in EXCLUDED_DIR_NAMES:
            return False, f"excluded_dir:{part}"

    name_low = path.name.lower()
    if name_low in (".env", ".gitignore.bak") or name_low.endswith(".part"):
        return False, f"excluded_name:{path.name}"
    if SENSITIVE_NAME_RE.search(name_low):
        return False, f"sensitive_name:{path.name}"

    suffix_low = path.suffix.lower()
    if suffix_low in EXCLUDED_SUFFIXES:
        return False, f"excluded_suffix:{suffix_low}"
    if suffix_low not in CONTROL_SUFFIXES:
        return False, f"non_control_suffix:{suffix_low or '(none)'}"

    try:
        size_b = path.stat().st_size
    except OSError as exc:
        return False, f"stat_error:{exc}"
    if size_b > MAX_CONTROL_FILE_BYTES:
        return False, f"too_large:{size_b}"
    if suffix_low in (".json", ".ini", ".cfg", ".txt") and size_b <= 512 * 1024:
        try:
            txt_low = path.read_text(encoding="utf-8", errors="ignore").lower()
            if '"jsessionid"' in txt_low or '"cookie"' in txt_low:
                return False, f"sensitive_content:{path.name}"
        except OSError:
            pass
    return True, ""


def collect_control_files(
    project_dir: Path,
    backup_dir: Optional[Path] = None,
) -> Tuple[List[Path], List[Dict[str, str]]]:
    """Scan `project_dir` and return `(included_files, excluded_summary)`."""
    root = project_dir.resolve()
    if str(root).upper().startswith("D:\\") and root.name.lower() == "intramart_tailieuchithisx":
        raise ValueError(f"Refusing to back up drive D source vault directly: {root}")

    bdir_resolved = backup_dir.resolve() if backup_dir is not None else (root / "backup").resolve()
    included: List[Path] = []
    excluded: List[Dict[str, str]] = []

    for p in sorted(root.rglob("*")):
        if p.is_symlink() or not p.is_file():
            continue
        p_res = p.resolve()
        try:
            p_res.relative_to(bdir_resolved)
            continue
        except ValueError:
            pass
        try:
            rel_parts = p_res.relative_to(root).parts
        except ValueError:
            continue
        keep, reason = _should_include_file(p_res, rel_parts)
        if keep:
            included.append(p_res)
        elif reason and not reason.startswith("excluded_dir:__pycache__"):
            excluded.append({"rel_path": "/".join(rel_parts), "reason": reason})
    return included, excluded


def _build_unique_zip_path(backup_dir: Path, project_name: str, label: str = "") -> Path:
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    clean_proj = SAFE_LABEL_RE.sub("_", project_name).strip("_") or "Project"
    clean_label = SAFE_LABEL_RE.sub("_", label).strip("_")
    base = f"{clean_proj}_backup_{stamp}" + (f"_{clean_label}" if clean_label else "")
    cand = backup_dir / f"{base}.zip"
    idx = 1
    while cand.exists():
        cand = backup_dir / f"{base}_{idx}.zip"
        idx += 1
    return cand


def verify_backup_zip(zip_path: Path) -> Dict[str, Any]:
    """Verify ZIP CRC integrity and validate every file's SHA-256 against `backup_manifest.json`."""
    zp = Path(zip_path).resolve()
    if not zp.is_file():
        raise FileNotFoundError(f"Backup archive not found: {zp}")

    with zipfile.ZipFile(zp, "r") as zf:
        bad_member = zf.testzip()
        if bad_member is not None:
            raise ValueError(f"Corrupted ZIP member CRC: {bad_member}")

        manifest_names = [n for n in zf.namelist() if n.endswith("/backup_manifest.json") or n == "backup_manifest.json"]
        if not manifest_names:
            raise ValueError("Missing backup_manifest.json inside backup archive")
        manifest = json.loads(zf.read(manifest_names[0]).decode("utf-8"))
        entries = manifest.get("entries") or []
        if not entries:
            raise ValueError("Backup manifest contains 0 entries")

        for item in entries:
            arc_path = str(item["archive_path"])
            arc_low = arc_path.lower()
            if "/output_export/" in arc_low or "/shared_files/" in arc_low or "/raw_pages/" in arc_low or "/backup/" in arc_low:
                raise ValueError(f"Forbidden data/backup path inside archive: {arc_path}")
            if arc_low.endswith(".sqlite") or arc_low.endswith(".bak"):
                raise ValueError(f"Forbidden DB/backup file inside archive: {arc_path}")
            data = zf.read(arc_path)
            digest = hashlib.sha256(data).hexdigest()
            if digest != item["sha256"] or len(data) != int(item["size_bytes"]):
                raise ValueError(f"Manifest checksum/size mismatch for {arc_path}")

    return {
        "zip_path": str(zp),
        "file_count": len(entries),
        "total_bytes": int(manifest.get("total_bytes") or 0),
        "crc_ok": True,
        "manifest_sha256_ok": True,
    }


def create_control_backup(
    project_dir: Optional[Path] = None,
    backup_dir: Optional[Path] = None,
    label: str = "",
) -> BackupResult:
    """Create and verify a timestamped ZIP backup of all control files in `project_dir`."""
    root = (Path(project_dir) if project_dir is not None else Path(__file__).resolve().parent).resolve()
    bdir = (Path(backup_dir) if backup_dir is not None else (root / "backup")).resolve()
    bdir.mkdir(parents=True, exist_ok=True)

    included_files, excluded_summary = collect_control_files(root, backup_dir=bdir)
    if not included_files:
        raise RuntimeError(f"No control files found to back up under {root}")

    prefix = root.name or "IntramartForTB"
    entries: List[BackupEntry] = []
    for fpath in included_files:
        rel_posix = fpath.relative_to(root).as_posix()
        size_b = fpath.stat().st_size
        entries.append(
            BackupEntry(
                rel_path=rel_posix,
                archive_path=f"{prefix}/{rel_posix}",
                size_bytes=size_b,
                sha256=_sha256_file(fpath),
            )
        )

    total_bytes = sum(e.size_bytes for e in entries)
    manifest: Dict[str, Any] = {
        "created_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "project_name": prefix,
        "project_dir": str(root),
        "excluded_policy": {
            "excluded_drive_vaults": [r"D:\Intramart_TaiLieuChiThiSX"],
            "excluded_dir_names": sorted(EXCLUDED_DIR_NAMES),
            "excluded_suffixes": sorted(EXCLUDED_SUFFIXES),
        },
        "file_count": len(entries),
        "total_bytes": total_bytes,
        "excluded_non_control_count": len(excluded_summary),
        "entries": [asdict(e) for e in entries],
    }

    target_zip = _build_unique_zip_path(bdir, prefix, label=label)
    tmp_zip = target_zip.with_name(f"{target_zip.name}.{os.getpid()}.part")
    try:
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for fpath, entry in zip(included_files, entries):
                zf.write(fpath, arcname=entry.archive_path)
            zf.writestr(
                f"{prefix}/backup_manifest.json",
                json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"),
            )
        os.replace(tmp_zip, target_zip)
    except Exception:
        if tmp_zip.exists():
            try:
                tmp_zip.unlink()
            except OSError:
                pass
        raise

    verify_backup_zip(target_zip)
    compressed_bytes = target_zip.stat().st_size
    return BackupResult(
        zip_path=target_zip,
        backup_dir=bdir,
        project_dir=root,
        file_count=len(entries),
        total_bytes=total_bytes,
        compressed_bytes=compressed_bytes,
        verified=True,
        entries=entries,
    )


def _build_cli() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Đóng gói backup toàn bộ tệp điều khiển dữ liệu (trừ kho dữ liệu gốc ổ D:\\)."
    )
    parser.add_argument(
        "--project-dir",
        default=None,
        help="Thư mục mã nguồn dự án (mặc định là thư mục chứa script này).",
    )
    parser.add_argument(
        "--backup-dir",
        default=None,
        help="Thư mục lưu gói backup (mặc định: <project-dir>/backup).",
    )
    parser.add_argument(
        "--label",
        default="",
        help="Nhãn tùy chọn gắn vào tên tệp backup (ví dụ: before_line_upgrade).",
    )
    parser.add_argument(
        "--verify-only",
        default="",
        help="Chỉ kiểm tra toàn vẹn một tệp .zip backup đã tạo.",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _build_cli().parse_args(argv)
    if args.verify_only:
        res = verify_backup_zip(Path(args.verify_only))
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    result = create_control_backup(
        project_dir=Path(args.project_dir) if args.project_dir else None,
        backup_dir=Path(args.backup_dir) if args.backup_dir else None,
        label=args.label,
    )
    summary = {
        "zip_path": str(result.zip_path),
        "file_count": result.file_count,
        "total_bytes": result.total_bytes,
        "compressed_bytes": result.compressed_bytes,
        "verified": result.verified,
        "files": [e.rel_path for e in result.entries],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
