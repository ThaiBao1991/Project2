"""Lõi xử lý cắt file lớn, nén & chia thư mục, kiểm tra SHA-256 và nối file.

Thiết kế theo cơ chế streaming theo khối (chunk 4 MB) để xử lý an toàn các file
hàng chục GB (như 28+ GB) với mức tiêu thụ RAM cố định tối thiểu, hỗ trợ hủy
ngang (cancel_event), báo cáo tiến trình real-time và kiểm tra dung lượng ổ đĩa.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import shutil
import sys
import threading
import time
import zipfile
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Tuple

CHUNK_SIZE = 4 * 1024 * 1024  # 4 MB buffer cho I/O tốc độ cao, RAM cố định
MIN_ZIP_PART_BYTES = 64 * 1024  # 64 KB tối thiểu cho mỗi file ZIP độc lập

# Phần mở rộng thường đã nén sẵn — bỏ qua bước nén thử nếu file đơn quá khổ
ALREADY_COMPRESSED_EXTS = {
    ".zip", ".7z", ".rar", ".gz", ".bz2", ".xz", ".zst", ".lz4",
    ".mp4", ".mkv", ".avi", ".mov", ".webm", ".mp3", ".aac", ".flac", ".ogg",
    ".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic",
    ".iso", ".dmg", ".cab", ".apk", ".jar", ".whl",
}


class OperationCancelled(Exception):
    """Ngoại lệ khi người dùng chủ động hủy tác vụ."""


class InsufficientSpaceError(OSError):
    """Ngoại lệ khi ổ đĩa đích không đủ dung lượng trống."""


class ChecksumMismatchError(ValueError):
    """Ngoại lệ khi SHA-256 sau khi nối không khớp với file kiểm tra."""


@dataclass
class ProgressInfo:
    phase: str
    processed_bytes: int
    total_bytes: int
    current_item: str = ""
    current_index: int = 0
    total_items: int = 0
    speed_bps: float = 0.0
    eta_seconds: Optional[float] = None
    message: str = ""

    @property
    def fraction(self) -> float:
        if self.total_bytes <= 0:
            return 0.0
        return min(1.0, max(0.0, self.processed_bytes / self.total_bytes))


@dataclass
class FolderScanResult:
    folder_path: str
    files: List[Tuple[str, str, int]]  # (abs_path, rel_path_posix, size_bytes)
    empty_dirs: List[str]  # rel_path_posix
    total_bytes: int

    @property
    def file_count(self) -> int:
        return len(self.files)


@dataclass
class SplitResult:
    source_path: str
    output_dir: str
    part_paths: List[str]
    total_bytes: int
    sha256_hex: Optional[str] = None
    sha256_file: Optional[str] = None


@dataclass
class FolderPackResult:
    folder_path: str
    output_dir: str
    mode: str  # "independent_zips" | "single_zip_split"
    archive_paths: List[str]
    oversized_split_files: List[Tuple[str, List[str]]] = field(default_factory=list)
    total_source_bytes: int = 0
    total_output_bytes: int = 0
    sha256_file: Optional[str] = None


@dataclass
class MergeInspection:
    base_name: str
    source_dir: str
    part_files: List[str]  # đường dẫn đầy đủ, đã sắp xếp theo số part
    part_numbers: List[int]
    missing_numbers: List[int]
    duplicate_numbers: List[int]
    total_bytes: int
    sha256_path: Optional[str] = None
    expected_sha256: Optional[str] = None

    @property
    def is_valid(self) -> bool:
        return bool(self.part_files) and not self.missing_numbers and not self.duplicate_numbers


@dataclass
class MergeResult:
    output_path: str
    total_bytes: int
    parts_merged: int
    parts_deleted: int
    actual_sha256: str
    sha256_verified: Optional[bool] = None  # None = không có/không kiểm tra


ProgressCallback = Optional[Callable[[ProgressInfo], None]]
LogCallback = Optional[Callable[[str], None]]


def win_long_path(path: str) -> str:
    """Chuyển đổi sang extended-length path (\\\\?\\) trên Windows khi đường dẫn dài."""
    abs_path = os.path.abspath(path)
    if sys.platform != "win32":
        return abs_path
    if abs_path.startswith("\\\\?\\"):
        return abs_path
    if len(abs_path) < 240:
        return abs_path
    if abs_path.startswith("\\\\"):
        return "\\\\?\\UNC\\" + abs_path.lstrip("\\")
    return "\\\\?\\" + abs_path


def format_bytes(num_bytes: int | float) -> str:
    """Định dạng byte sang B / KB / MB / GB / TB dễ đọc."""
    value = float(max(0, num_bytes))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(value):,} B"
            return f"{value:.2f} {unit}"
        value /= 1024.0
    return f"{value:.2f} TB"


def format_duration(seconds: Optional[float]) -> str:
    """Định dạng thời gian ước lượng (giây -> 12s / 02m 15s / 1h 05m)."""
    if seconds is None or seconds < 0 or math.isinf(seconds) or math.isnan(seconds):
        return "--"
    sec = int(round(seconds))
    if sec < 60:
        return f"{sec}s"
    minutes, sec = divmod(sec, 60)
    if minutes < 60:
        return f"{minutes:02d}m {sec:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m"


def get_free_disk_bytes(target_dir: str) -> int:
    """Trả về số byte trống của ổ đĩa chứa target_dir (tìm thư mục cha tồn tại gần nhất)."""
    probe = os.path.abspath(target_dir)
    while probe and not os.path.exists(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    return shutil.disk_usage(probe).free


def check_disk_space(output_dir: str, required_bytes: int) -> None:
    """Kiểm tra dung lượng trống tối thiểu trước khi ghi dữ liệu lớn."""
    if required_bytes <= 0:
        return
    free_bytes = get_free_disk_bytes(output_dir)
    if free_bytes < required_bytes:
        raise InsufficientSpaceError(
            f"Không đủ dung lượng trống tại '{output_dir}'. "
            f"Cần: {format_bytes(required_bytes)}, còn trống: {format_bytes(free_bytes)}."
        )


def _check_cancel(cancel_event: Optional[threading.Event]) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise OperationCancelled("Tác vụ đã bị hủy bởi người dùng.")


def _cleanup_files(paths: List[str]) -> None:
    for p in paths:
        try:
            lp = win_long_path(p)
            if os.path.isfile(lp):
                os.remove(lp)
        except OSError:
            pass


class _ProgressReporter:
    """Điều tiết tần suất cập nhật UI để không làm nghẽn main thread Tkinter."""

    def __init__(self, callback: ProgressCallback, total_bytes: int, min_interval: float = 0.08):
        self._callback = callback
        self._total_bytes = max(0, total_bytes)
        self._min_interval = min_interval
        self._start_time = time.monotonic()
        self._last_emit = 0.0
        self._last_item = ""

    def update(
        self,
        phase: str,
        processed_bytes: int,
        current_item: str = "",
        current_index: int = 0,
        total_items: int = 0,
        message: str = "",
        force: bool = False,
    ) -> None:
        if self._callback is None:
            return
        now = time.monotonic()
        item_changed = current_item != self._last_item
        is_done = self._total_bytes > 0 and processed_bytes >= self._total_bytes
        if not (force or item_changed or is_done or (now - self._last_emit >= self._min_interval)):
            return

        elapsed = max(0.001, now - self._start_time)
        speed = processed_bytes / elapsed
        eta: Optional[float] = None
        if speed > 0 and self._total_bytes > processed_bytes:
            eta = (self._total_bytes - processed_bytes) / speed
        elif self._total_bytes > 0 and processed_bytes >= self._total_bytes:
            eta = 0.0

        self._last_emit = now
        self._last_item = current_item
        self._callback(
            ProgressInfo(
                phase=phase,
                processed_bytes=processed_bytes,
                total_bytes=self._total_bytes,
                current_item=current_item,
                current_index=current_index,
                total_items=total_items,
                speed_bps=speed,
                eta_seconds=eta,
                message=message,
            )
        )


def _write_sha256_manifest(sha256_path: str, entries: List[Tuple[str, str]]) -> None:
    """Ghi danh sách '<hex>  <relative_filename>' theo chuẩn sha256sum."""
    os.makedirs(win_long_path(os.path.dirname(sha256_path)), exist_ok=True)
    with open(win_long_path(sha256_path), "w", encoding="utf-8", newline="\n") as f:
        for digest, rel_name in entries:
            f.write(f"{digest}  {rel_name}\n")


def _sha256_file_stream(
    file_path: str,
    cancel_event: Optional[threading.Event] = None,
) -> str:
    hasher = hashlib.sha256()
    with open(win_long_path(file_path), "rb") as f:
        while True:
            _check_cancel(cancel_event)
            chunk = f.read(CHUNK_SIZE)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def split_file(
    file_path: str,
    output_dir: Optional[str] = None,
    mode: str = "size",
    part_size_bytes: Optional[int] = None,
    part_count: Optional[int] = None,
    create_sha256: bool = True,
    cancel_event: Optional[threading.Event] = None,
    progress_cb: ProgressCallback = None,
    log_cb: LogCallback = None,
) -> SplitResult:
    """Cắt file theo kích thước hoặc theo số phần bằng streaming 4 MB."""
    src_abs = os.path.abspath(file_path)
    src_lp = win_long_path(src_abs)
    if not os.path.isfile(src_lp):
        raise FileNotFoundError(f"Không tìm thấy file nguồn: {src_abs}")

    total_size = os.path.getsize(src_lp)
    if total_size <= 0:
        raise ValueError("File nguồn rỗng (0 bytes), không thể cắt.")

    out_dir = os.path.abspath(output_dir or os.path.dirname(src_abs))
    os.makedirs(win_long_path(out_dir), exist_ok=True)

    part_targets: List[int] = []
    if mode == "size":
        if part_size_bytes is None or part_size_bytes <= 0:
            raise ValueError("Dung lượng mỗi phần phải lớn hơn 0.")
        total_parts = math.ceil(total_size / part_size_bytes)
        remaining = total_size
        while remaining > 0:
            take = min(part_size_bytes, remaining)
            part_targets.append(take)
            remaining -= take
    elif mode == "count":
        if part_count is None or part_count <= 0:
            raise ValueError("Số phần phải lớn hơn 0.")
        if part_count > total_size:
            raise ValueError(
                f"Số phần ({part_count}) lớn hơn tổng số byte của file ({total_size:,} bytes)."
            )
        base, rem = divmod(total_size, part_count)
        part_targets = [base + (1 if i < rem else 0) for i in range(part_count)]
    else:
        raise ValueError(f"Chế độ cắt không hợp lệ: {mode}")

    total_parts = len(part_targets)
    check_disk_space(out_dir, total_size + 1024 * 1024)

    base_name = os.path.basename(src_abs)
    pad_width = max(3, len(str(total_parts)))
    created_files: List[str] = []
    reporter = _ProgressReporter(progress_cb, total_size)
    hasher = hashlib.sha256() if create_sha256 else None
    processed = 0

    if log_cb:
        log_cb(
            f"Bắt đầu cắt '{base_name}' ({format_bytes(total_size)}) → {total_parts} phần tại '{out_dir}'"
        )

    try:
        with open(src_lp, "rb") as src_f:
            for idx, target_bytes in enumerate(part_targets, start=1):
                _check_cancel(cancel_event)
                part_name = f"{base_name}.part_{str(idx).zfill(pad_width)}"
                part_path = os.path.join(out_dir, part_name)
                created_files.append(part_path)

                reporter.update(
                    phase="splitting",
                    processed_bytes=processed,
                    current_item=part_name,
                    current_index=idx,
                    total_items=total_parts,
                    message=f"Đang ghi phần {idx}/{total_parts}: {part_name}",
                    force=True,
                )

                written_part = 0
                with open(win_long_path(part_path), "wb") as part_f:
                    while written_part < target_bytes:
                        _check_cancel(cancel_event)
                        to_read = min(CHUNK_SIZE, target_bytes - written_part)
                        chunk = src_f.read(to_read)
                        if not chunk:
                            raise IOError("Đọc file nguồn kết thúc sớm bất ngờ.")
                        part_f.write(chunk)
                        if hasher is not None:
                            hasher.update(chunk)
                        chunk_len = len(chunk)
                        written_part += chunk_len
                        processed += chunk_len
                        reporter.update(
                            phase="splitting",
                            processed_bytes=processed,
                            current_item=part_name,
                            current_index=idx,
                            total_items=total_parts,
                            message=f"Đang ghi phần {idx}/{total_parts}: {part_name}",
                        )

        sha256_hex: Optional[str] = None
        sha256_file: Optional[str] = None
        if hasher is not None:
            sha256_hex = hasher.hexdigest()
            sha256_file = os.path.join(out_dir, f"{base_name}.sha256")
            _write_sha256_manifest(sha256_file, [(sha256_hex, base_name)])
            if log_cb:
                log_cb(f"Đã tạo checksum SHA-256: {os.path.basename(sha256_file)} ({sha256_hex[:16]}...)")

        reporter.update(
            phase="splitting",
            processed_bytes=total_size,
            current_item=base_name,
            current_index=total_parts,
            total_items=total_parts,
            message=f"Hoàn tất cắt {total_parts} phần!",
            force=True,
        )
        if log_cb:
            log_cb(f"Hoàn tất cắt '{base_name}' thành {total_parts} phần.")

        return SplitResult(
            source_path=src_abs,
            output_dir=out_dir,
            part_paths=created_files,
            total_bytes=total_size,
            sha256_hex=sha256_hex,
            sha256_file=sha256_file,
        )
    except Exception:
        _cleanup_files(created_files)
        raise


def scan_folder(
    folder_path: str,
    cancel_event: Optional[threading.Event] = None,
    progress_cb: ProgressCallback = None,
    exclude_dir: Optional[str] = None,
) -> FolderScanResult:
    """Quét thư mục đệ quy để lấy danh sách file, thư mục rỗng và tổng dung lượng."""
    root_abs = os.path.abspath(folder_path)
    if not os.path.isdir(win_long_path(root_abs)):
        raise NotADirectoryError(f"Không tìm thấy thư mục: {root_abs}")

    exclude_norm = os.path.normcase(os.path.abspath(exclude_dir)) if exclude_dir else None
    files: List[Tuple[str, str, int]] = []
    empty_dirs: List[str] = []
    total_bytes = 0

    for dirpath, dirnames, filenames in os.walk(win_long_path(root_abs)):
        _check_cancel(cancel_event)

        # Chuẩn hóa lại đường dẫn hiển thị (bỏ tiền tố \\?\ nếu có)
        clean_dir = dirpath
        if clean_dir.startswith("\\\\?\\UNC\\"):
            clean_dir = "\\\\" + clean_dir[8:]
        elif clean_dir.startswith("\\\\?\\"):
            clean_dir = clean_dir[4:]

        if exclude_norm:
            kept = []
            for d in sorted(dirnames):
                cand_norm = os.path.normcase(os.path.abspath(os.path.join(clean_dir, d)))
                if cand_norm != exclude_norm:
                    kept.append(d)
            dirnames[:] = kept
        else:
            dirnames.sort()
        filenames.sort()

        rel_dir = os.path.relpath(clean_dir, root_abs)
        if not dirnames and not filenames and rel_dir != ".":
            empty_dirs.append(rel_dir.replace("\\", "/") + "/")

        for fname in filenames:
            _check_cancel(cancel_event)
            full_path = os.path.join(clean_dir, fname)
            rel_path = os.path.relpath(full_path, root_abs).replace("\\", "/")
            fsize = os.path.getsize(win_long_path(full_path))
            files.append((full_path, rel_path, fsize))
            total_bytes += fsize

        if progress_cb and len(files) % 200 == 0:
            progress_cb(
                ProgressInfo(
                    phase="scanning",
                    processed_bytes=0,
                    total_bytes=0,
                    current_item=rel_dir,
                    current_index=len(files),
                    total_items=0,
                    message=f"Đang quét: {len(files)} file ({format_bytes(total_bytes)})",
                )
            )

    return FolderScanResult(
        folder_path=root_abs,
        files=files,
        empty_dirs=empty_dirs,
        total_bytes=total_bytes,
    )


def _stream_file_into_zip(
    zf: zipfile.ZipFile,
    abs_path: str,
    arcname: str,
    file_size: int,
    on_bytes: Callable[[int], None],
    cancel_event: Optional[threading.Event] = None,
) -> None:
    """Ghi một file vào ZipFile theo từng chunk 4 MB để hỗ trợ progress và cancel tức thì."""
    st = os.stat(win_long_path(abs_path))
    zinfo = zipfile.ZipInfo(filename=arcname, date_time=time.localtime(st.st_mtime)[:6])
    zinfo.compress_type = zf.compression
    zinfo.external_attr = (st.st_mode & 0xFFFF) << 16
    force_zip64 = file_size >= 0xFFFFFFFF

    with zf.open(zinfo, mode="w", force_zip64=force_zip64) as dest, open(win_long_path(abs_path), "rb") as src:
        while True:
            _check_cancel(cancel_event)
            chunk = src.read(CHUNK_SIZE)
            if not chunk:
                break
            dest.write(chunk)
            on_bytes(len(chunk))


def _try_compress_single_file_under_limit(
    abs_path: str,
    arcname: str,
    file_size: int,
    zip_path: str,
    max_part_bytes: int,
    compression: int,
    compresslevel: Optional[int],
    cancel_event: Optional[threading.Event] = None,
) -> Optional[int]:
    """Thử nén 1 file quá khổ vào zip_path; hủy ngay lập tức nếu dung lượng vượt max_part_bytes.

    Trả về số byte đã đọc nếu nén thành công vừa giới hạn, hoặc None nếu vượt giới hạn.
    """
    ext = os.path.splitext(abs_path)[1].lower()
    if compression == zipfile.ZIP_STORED or ext in ALREADY_COMPRESSED_EXTS:
        return None

    class _AbortOnLimit(Exception):
        pass

    zip_lp = win_long_path(zip_path)
    bytes_read = 0
    # Trừ dư 1 KB cho Central Directory cuối file
    hard_limit = max_part_bytes - max(1024, len(arcname.encode("utf-8")) * 2 + 512)

    try:
        with zipfile.ZipFile(
            zip_lp,
            "w",
            compression=compression,
            compresslevel=compresslevel,
            allowZip64=True,
        ) as zf:
            st = os.stat(win_long_path(abs_path))
            zinfo = zipfile.ZipInfo(filename=arcname, date_time=time.localtime(st.st_mtime)[:6])
            zinfo.compress_type = compression
            zinfo.external_attr = (st.st_mode & 0xFFFF) << 16

            with zf.open(zinfo, mode="w", force_zip64=(file_size >= 0xFFFFFFFF)) as dest, open(
                win_long_path(abs_path), "rb"
            ) as src:
                while True:
                    _check_cancel(cancel_event)
                    chunk = src.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    dest.write(chunk)
                    bytes_read += len(chunk)
                    if zf.fp.tell() > hard_limit:
                        raise _AbortOnLimit()

        actual_size = os.path.getsize(zip_lp)
        if actual_size > max_part_bytes:
            raise _AbortOnLimit()
        return bytes_read
    except _AbortOnLimit:
        _cleanup_files([zip_path])
        return None
    except Exception:
        _cleanup_files([zip_path])
        raise


def pack_folder_independent_zips(
    folder_path: str,
    output_dir: str,
    max_part_bytes: int,
    compression: int = zipfile.ZIP_DEFLATED,
    compresslevel: Optional[int] = 6,
    create_sha256: bool = True,
    scan_result: Optional[FolderScanResult] = None,
    cancel_event: Optional[threading.Event] = None,
    progress_cb: ProgressCallback = None,
    log_cb: LogCallback = None,
) -> FolderPackResult:
    """Nén thư mục thành nhiều file .zip độc lập (<= max_part_bytes).

    Các file đơn quá khổ không thể nén vừa ngưỡng sẽ được tự động cắt thành .part_xxx
    theo đúng đường dẫn tương đối trong output_dir.
    """
    if max_part_bytes < MIN_ZIP_PART_BYTES:
        raise ValueError(
            f"Dung lượng tối thiểu cho mỗi file ZIP độc lập là {format_bytes(MIN_ZIP_PART_BYTES)}."
        )

    out_dir = os.path.abspath(output_dir)
    scan = scan_result or scan_folder(
        folder_path, cancel_event=cancel_event, progress_cb=progress_cb, exclude_dir=out_dir
    )
    if scan_result is not None:
        out_norm = os.path.normcase(out_dir) + os.sep
        filtered_files = [
            item
            for item in scan.files
            if not (os.path.normcase(os.path.abspath(item[0])).startswith(out_norm))
        ]
        if len(filtered_files) != len(scan.files):
            scan = FolderScanResult(
                folder_path=scan.folder_path,
                files=filtered_files,
                empty_dirs=scan.empty_dirs,
                total_bytes=sum(x[2] for x in filtered_files),
            )
    if not scan.files and not scan.empty_dirs:
        raise ValueError("Thư mục nguồn trống, không có file hay thư mục con nào để nén.")

    os.makedirs(win_long_path(out_dir), exist_ok=True)
    check_disk_space(out_dir, scan.total_bytes + 4 * 1024 * 1024)

    folder_name = os.path.basename(os.path.normpath(scan.folder_path)) or "archive"
    created_files: List[str] = []
    archive_paths: List[str] = []
    oversized_splits: List[Tuple[str, List[str]]] = []

    total_bytes = max(1, scan.total_bytes)
    reporter = _ProgressReporter(progress_cb, total_bytes)
    processed_bytes = 0
    total_files = scan.file_count

    part_idx = 0
    current_zf: Optional[zipfile.ZipFile] = None
    current_zip_path: Optional[str] = None
    current_cd_reserve = 256  # End of central directory reserve

    def _open_next_zip() -> None:
        nonlocal part_idx, current_zf, current_zip_path, current_cd_reserve
        part_idx += 1
        zip_name = f"{folder_name}_part{str(part_idx).zfill(3)}.zip"
        current_zip_path = os.path.join(out_dir, zip_name)
        created_files.append(current_zip_path)
        current_zf = zipfile.ZipFile(
            win_long_path(current_zip_path),
            "w",
            compression=compression,
            compresslevel=compresslevel if compression == zipfile.ZIP_DEFLATED else None,
            allowZip64=True,
        )
        current_cd_reserve = 256

    def _close_current_zip() -> None:
        nonlocal current_zf, current_zip_path
        if current_zf is not None:
            current_zf.close()
            if current_zip_path:
                archive_paths.append(current_zip_path)
            current_zf = None
            current_zip_path = None

    if log_cb:
        log_cb(
            f"Bắt đầu nén thư mục '{folder_name}' ({total_files} file, {format_bytes(scan.total_bytes)}) "
            f"theo chế độ Nhiều ZIP độc lập (tối đa {format_bytes(max_part_bytes)}/file)."
        )

    try:
        # Đóng gói các thư mục rỗng vào phần đầu tiên nếu có
        if scan.empty_dirs:
            _open_next_zip()
            assert current_zf is not None
            for empty_rel in scan.empty_dirs:
                _check_cancel(cancel_event)
                zinfo = zipfile.ZipInfo(empty_rel)
                current_zf.writestr(zinfo, b"")
                current_cd_reserve += 128 + len(empty_rel.encode("utf-8"))

        for file_idx, (abs_path, rel_path, fsize) in enumerate(scan.files, start=1):
            _check_cancel(cancel_event)
            entry_cd = 128 + len(rel_path.encode("utf-8")) * 2
            worst_entry_bytes = fsize + max(1024, fsize // 500) + entry_cd + 256

            # Trường hợp 1: Kích thước thô nhỏ hơn ngưỡng -> ghép vào batch ZIP
            if worst_entry_bytes <= max_part_bytes:
                if current_zf is None:
                    _open_next_zip()
                assert current_zf is not None and current_zip_path is not None

                current_pos = current_zf.fp.tell() + current_cd_reserve
                if current_pos + worst_entry_bytes > max_part_bytes and len(current_zf.filelist) > 0:
                    _close_current_zip()
                    _open_next_zip()

                def _on_chunk(n: int, _rel: str = rel_path, _idx: int = file_idx) -> None:
                    nonlocal processed_bytes
                    processed_bytes += n
                    reporter.update(
                        phase="compressing",
                        processed_bytes=processed_bytes,
                        current_item=os.path.basename(current_zip_path or _rel),
                        current_index=_idx,
                        total_items=total_files,
                        message=f"Đang nén ({_idx}/{total_files}): {_rel}",
                    )

                reporter.update(
                    phase="compressing",
                    processed_bytes=processed_bytes,
                    current_item=os.path.basename(current_zip_path),
                    current_index=file_idx,
                    total_items=total_files,
                    message=f"Đang nén ({file_idx}/{total_files}): {rel_path}",
                    force=True,
                )
                _stream_file_into_zip(current_zf, abs_path, rel_path, fsize, _on_chunk, cancel_event)
                current_cd_reserve += entry_cd
                continue

            # Trường hợp 2: File đơn quá lớn so với ngưỡng -> thử nén riêng nhanh, nếu vẫn vượt thì cắt .part_xxx
            # Đóng tạm zip hiện tại chỉ nếu không còn chỗ, hoặc nén riêng ra file zip mới
            if current_zf is not None and len(current_zf.filelist) > 0:
                _close_current_zip()

            probe_idx = part_idx + 1
            probe_zip_name = f"{folder_name}_part{str(probe_idx).zfill(3)}.zip"
            probe_zip_path = os.path.join(out_dir, probe_zip_name)

            reporter.update(
                phase="compressing",
                processed_bytes=processed_bytes,
                current_item=rel_path,
                current_index=file_idx,
                total_items=total_files,
                message=f"Kiểm tra nén file lớn ({file_idx}/{total_files}): {rel_path}",
                force=True,
            )

            compressed_read = _try_compress_single_file_under_limit(
                abs_path=abs_path,
                arcname=rel_path,
                file_size=fsize,
                zip_path=probe_zip_path,
                max_part_bytes=max_part_bytes,
                compression=compression,
                compresslevel=compresslevel if compression == zipfile.ZIP_DEFLATED else None,
                cancel_event=cancel_event,
            )

            if compressed_read is not None:
                part_idx = probe_idx
                created_files.append(probe_zip_path)
                archive_paths.append(probe_zip_path)
                processed_bytes += fsize
                if log_cb:
                    log_cb(
                        f"File lớn '{rel_path}' ({format_bytes(fsize)}) nén vừa → {probe_zip_name} "
                        f"({format_bytes(os.path.getsize(win_long_path(probe_zip_path)))})"
                    )
            else:
                if log_cb:
                    log_cb(
                        f"[!] File '{rel_path}' ({format_bytes(fsize)}) vượt ngưỡng {format_bytes(max_part_bytes)} "
                        f"→ tự động cắt thành các .part_xxx"
                    )
                rel_parent = os.path.dirname(rel_path).replace("/", os.sep)
                split_target_dir = os.path.join(out_dir, rel_parent) if rel_parent else out_dir
                os.makedirs(win_long_path(split_target_dir), exist_ok=True)

                base_processed = processed_bytes

                def _split_prog(pinfo: ProgressInfo, _base: int = base_processed, _idx: int = file_idx, _rel: str = rel_path) -> None:
                    reporter.update(
                        phase="splitting",
                        processed_bytes=_base + pinfo.processed_bytes,
                        current_item=pinfo.current_item,
                        current_index=_idx,
                        total_items=total_files,
                        message=f"Cắt file quá khổ ({_idx}/{total_files}): {_rel} ({pinfo.current_item})",
                    )

                sres = split_file(
                    file_path=abs_path,
                    output_dir=split_target_dir,
                    mode="size",
                    part_size_bytes=max_part_bytes,
                    create_sha256=create_sha256,
                    cancel_event=cancel_event,
                    progress_cb=_split_prog,
                    log_cb=None,
                )
                created_files.extend(sres.part_paths)
                if sres.sha256_file:
                    created_files.append(sres.sha256_file)
                oversized_splits.append((rel_path, sres.part_paths))
                processed_bytes += fsize

        _close_current_zip()

        # Đánh lại padding nếu > 999 file zip (hiếm nhưng đảm bảo sạch)
        if len(archive_paths) > 999:
            pad_w = len(str(len(archive_paths)))
            renamed_archives = []
            for idx_z, old_p in enumerate(archive_paths, start=1):
                new_p = os.path.join(out_dir, f"{folder_name}_part{str(idx_z).zfill(pad_w)}.zip")
                if old_p != new_p:
                    os.replace(win_long_path(old_p), win_long_path(new_p))
                renamed_archives.append(new_p)
            archive_paths = renamed_archives

        sha256_file: Optional[str] = None
        if create_sha256 and archive_paths:
            sha_entries: List[Tuple[str, str]] = []
            for zpath in archive_paths:
                _check_cancel(cancel_event)
                digest = _sha256_file_stream(zpath, cancel_event)
                sha_entries.append((digest, os.path.basename(zpath)))
            sha256_file = os.path.join(out_dir, f"{folder_name}_zips.sha256")
            _write_sha256_manifest(sha256_file, sha_entries)
            if log_cb:
                log_cb(f"Đã tạo danh sách kiểm tra SHA-256: {os.path.basename(sha256_file)}")

        total_out = sum(os.path.getsize(win_long_path(p)) for p in archive_paths)
        for _, sparts in oversized_splits:
            total_out += sum(os.path.getsize(win_long_path(p)) for p in sparts)

        reporter.update(
            phase="compressing",
            processed_bytes=total_bytes,
            current_item=folder_name,
            current_index=total_files,
            total_items=total_files,
            message=f"Hoàn tất! Tạo {len(archive_paths)} file .zip"
            + (f" và cắt {len(oversized_splits)} file quá khổ." if oversized_splits else "."),
            force=True,
        )
        if log_cb:
            log_cb(
                f"Hoàn tất nén thư mục '{folder_name}': {len(archive_paths)} file ZIP"
                + (f", {len(oversized_splits)} file quá khổ được cắt .part" if oversized_splits else "")
                + f" (Tổng xuất: {format_bytes(total_out)})."
            )

        return FolderPackResult(
            folder_path=scan.folder_path,
            output_dir=out_dir,
            mode="independent_zips",
            archive_paths=archive_paths,
            oversized_split_files=oversized_splits,
            total_source_bytes=scan.total_bytes,
            total_output_bytes=total_out,
            sha256_file=sha256_file,
        )
    except Exception:
        if current_zf is not None:
            try:
                current_zf.close()
            except Exception:
                pass
        _cleanup_files(created_files)
        raise


class _ChunkedSplitStream:
    """File-like stream non-seekable cắt thẳng dữ liệu ZIP vào các file .part_xxx trong 1 lượt."""

    def __init__(self, base_output_path: str, max_part_bytes: int, calc_sha256: bool = True):
        self._base_output_path = base_output_path
        self._max_part_bytes = max_part_bytes
        self._part_idx = 0
        self._part_written = 0
        self._total_written = 0
        self._current_file = None
        self._closed = False
        self.part_paths: List[str] = []
        self._hasher = hashlib.sha256() if calc_sha256 else None

    def seekable(self) -> bool:
        return False

    def writable(self) -> bool:
        return True

    def readable(self) -> bool:
        return False

    def tell(self) -> int:
        return self._total_written

    def _open_next_part(self) -> None:
        if self._current_file is not None:
            self._current_file.close()
            self._current_file = None
        self._part_idx += 1
        part_path = f"{self._base_output_path}.part_{self._part_idx:05d}"
        self._current_file = open(win_long_path(part_path), "wb")
        self.part_paths.append(part_path)
        self._part_written = 0

    def write(self, data: bytes | bytearray | memoryview) -> int:
        if self._closed:
            raise ValueError("I/O operation on closed stream.")
        mv = memoryview(data)
        total_len = len(mv)
        if total_len == 0:
            return 0
        if self._hasher is not None:
            self._hasher.update(mv)

        offset = 0
        while offset < total_len:
            if self._current_file is None or self._part_written >= self._max_part_bytes:
                self._open_next_part()
            assert self._current_file is not None
            room = self._max_part_bytes - self._part_written
            take = min(room, total_len - offset)
            self._current_file.write(mv[offset : offset + take])
            self._part_written += take
            self._total_written += take
            offset += take
        return total_len

    def flush(self) -> None:
        if self._current_file is not None:
            self._current_file.flush()

    def close(self) -> None:
        if not self._closed:
            if self._current_file is not None:
                self._current_file.close()
                self._current_file = None
            self._closed = True

    def hexdigest(self) -> Optional[str]:
        return self._hasher.hexdigest() if self._hasher is not None else None


def pack_folder_single_zip_split(
    folder_path: str,
    output_dir: str,
    max_part_bytes: int,
    compression: int = zipfile.ZIP_DEFLATED,
    compresslevel: Optional[int] = 6,
    create_sha256: bool = True,
    scan_result: Optional[FolderScanResult] = None,
    cancel_event: Optional[threading.Event] = None,
    progress_cb: ProgressCallback = None,
    log_cb: LogCallback = None,
) -> FolderPackResult:
    """Nén toàn bộ thư mục thành 1 luồng ZIP duy nhất và cắt trực tiếp ra .zip.part_xxx (1 pass)."""
    if max_part_bytes <= 0:
        raise ValueError("Dung lượng mỗi phần phải lớn hơn 0.")

    out_dir = os.path.abspath(output_dir)
    scan = scan_result or scan_folder(
        folder_path, cancel_event=cancel_event, progress_cb=progress_cb, exclude_dir=out_dir
    )
    if scan_result is not None:
        out_norm = os.path.normcase(out_dir) + os.sep
        filtered_files = [
            item
            for item in scan.files
            if not (os.path.normcase(os.path.abspath(item[0])).startswith(out_norm))
        ]
        if len(filtered_files) != len(scan.files):
            scan = FolderScanResult(
                folder_path=scan.folder_path,
                files=filtered_files,
                empty_dirs=scan.empty_dirs,
                total_bytes=sum(x[2] for x in filtered_files),
            )
    if not scan.files and not scan.empty_dirs:
        raise ValueError("Thư mục nguồn trống, không có file hay thư mục con nào để nén.")

    os.makedirs(win_long_path(out_dir), exist_ok=True)
    check_disk_space(out_dir, scan.total_bytes + 4 * 1024 * 1024)

    folder_name = os.path.basename(os.path.normpath(scan.folder_path)) or "archive"
    zip_base_name = f"{folder_name}.zip"
    zip_base_path = os.path.join(out_dir, zip_base_name)

    total_bytes = max(1, scan.total_bytes)
    reporter = _ProgressReporter(progress_cb, total_bytes)
    processed_bytes = 0
    total_files = scan.file_count

    stream = _ChunkedSplitStream(zip_base_path, max_part_bytes, calc_sha256=create_sha256)

    if log_cb:
        log_cb(
            f"Bắt đầu nén gộp '{folder_name}' ({total_files} file, {format_bytes(scan.total_bytes)}) "
            f"→ {zip_base_name}.part_xxx (tối đa {format_bytes(max_part_bytes)}/phần)."
        )

    try:
        with zipfile.ZipFile(
            stream,
            "w",
            compression=compression,
            compresslevel=compresslevel if compression == zipfile.ZIP_DEFLATED else None,
            allowZip64=True,
        ) as zf:
            for empty_rel in scan.empty_dirs:
                _check_cancel(cancel_event)
                zf.writestr(zipfile.ZipInfo(empty_rel), b"")

            for file_idx, (abs_path, rel_path, fsize) in enumerate(scan.files, start=1):
                _check_cancel(cancel_event)

                def _on_chunk(n: int, _rel: str = rel_path, _idx: int = file_idx) -> None:
                    nonlocal processed_bytes
                    processed_bytes += n
                    reporter.update(
                        phase="compressing",
                        processed_bytes=processed_bytes,
                        current_item=_rel,
                        current_index=_idx,
                        total_items=total_files,
                        message=f"Đang nén ({_idx}/{total_files}): {_rel}",
                    )

                reporter.update(
                    phase="compressing",
                    processed_bytes=processed_bytes,
                    current_item=rel_path,
                    current_index=file_idx,
                    total_items=total_files,
                    message=f"Đang nén ({file_idx}/{total_files}): {rel_path}",
                    force=True,
                )
                _stream_file_into_zip(zf, abs_path, rel_path, fsize, _on_chunk, cancel_event)

        stream.close()

        # Chuẩn hóa độ rộng hậu tố .part_001 (hoặc .part_0001 nếu >= 1000 phần)
        total_parts = len(stream.part_paths)
        pad_w = max(3, len(str(total_parts)))
        final_parts: List[str] = []
        for idx, old_p in enumerate(stream.part_paths, start=1):
            new_p = f"{zip_base_path}.part_{str(idx).zfill(pad_w)}"
            if old_p != new_p:
                os.replace(win_long_path(old_p), win_long_path(new_p))
            final_parts.append(new_p)

        sha256_file: Optional[str] = None
        sha_hex = stream.hexdigest()
        if create_sha256 and sha_hex:
            sha256_file = os.path.join(out_dir, f"{zip_base_name}.sha256")
            _write_sha256_manifest(sha256_file, [(sha_hex, zip_base_name)])
            if log_cb:
                log_cb(f"Đã tạo checksum SHA-256: {os.path.basename(sha256_file)} ({sha_hex[:16]}...)")

        total_out = stream.tell()
        reporter.update(
            phase="compressing",
            processed_bytes=total_bytes,
            current_item=zip_base_name,
            current_index=total_files,
            total_items=total_files,
            message=f"Hoàn tất! Đã tạo {total_parts} phần ({format_bytes(total_out)}).",
            force=True,
        )
        if log_cb:
            log_cb(f"Hoàn tất nén gộp '{zip_base_name}': {total_parts} phần (tổng {format_bytes(total_out)}).")

        return FolderPackResult(
            folder_path=scan.folder_path,
            output_dir=out_dir,
            mode="single_zip_split",
            archive_paths=final_parts,
            total_source_bytes=scan.total_bytes,
            total_output_bytes=total_out,
            sha256_file=sha256_file,
        )
    except Exception:
        stream.close()
        _cleanup_files(stream.part_paths)
        raise


def _read_expected_sha256(sha256_path: str, target_filename: str) -> Optional[str]:
    """Đọc hash SHA-256 kỳ vọng từ file .sha256."""
    if not os.path.isfile(win_long_path(sha256_path)):
        return None
    try:
        with open(win_long_path(sha256_path), "r", encoding="utf-8") as f:
            lines = [ln.strip() for ln in f if ln.strip() and not ln.strip().startswith("#")]
        for ln in lines:
            m = re.match(r"^([0-9a-fA-F]{64})\s+[*]?(.+)$", ln)
            if not m:
                continue
            digest, fname = m.group(1).lower(), m.group(2).strip()
            if os.path.basename(fname) == target_filename or len(lines) == 1:
                return digest
    except OSError:
        return None
    return None


def inspect_merge_target(file_path: str) -> MergeInspection:
    """Quét thư mục chứa file được chọn để phát hiện các phần .part_xxx, thiếu phần và file .sha256."""
    abs_path = os.path.abspath(file_path)
    file_dir = os.path.dirname(abs_path)
    file_name = os.path.basename(abs_path)

    def _find_parts(prefix_base: str) -> List[Tuple[int, str]]:
        prefix = prefix_base + ".part_"
        found: List[Tuple[int, str]] = []
        for name in os.listdir(win_long_path(file_dir)):
            if name.startswith(prefix):
                suffix = name[len(prefix) :]
                if suffix.isdigit():
                    found.append((int(suffix), name))
        return found

    if ".part_" in file_name:
        base_name = file_name.rsplit(".part_", 1)[0]
        raw_parts = _find_parts(base_name)
    else:
        base_name = file_name
        raw_parts = _find_parts(base_name)
        if not raw_parts:
            stem, _ = os.path.splitext(file_name)
            if stem and stem != base_name:
                cand = _find_parts(stem)
                if cand:
                    base_name = stem
                    raw_parts = cand

    if not raw_parts:
        return MergeInspection(
            base_name=base_name,
            source_dir=file_dir,
            part_files=[],
            part_numbers=[],
            missing_numbers=[],
            duplicate_numbers=[],
            total_bytes=0,
        )

    raw_parts.sort(key=lambda x: (x[0], x[1]))
    seen_nums = set()
    duplicate_nums = set()
    for num, _ in raw_parts:
        if num in seen_nums:
            duplicate_nums.add(num)
        seen_nums.add(num)

    max_num = max(seen_nums)
    expected_range = range(1, max_num + 1)
    missing_nums = sorted(set(expected_range) - seen_nums)

    part_paths = [os.path.join(file_dir, name) for _, name in raw_parts]
    part_nums = [num for num, _ in raw_parts]
    total_bytes = sum(os.path.getsize(win_long_path(p)) for p in part_paths)

    sha_candidate = os.path.join(file_dir, f"{base_name}.sha256")
    expected_sha = _read_expected_sha256(sha_candidate, base_name)
    sha256_path = sha_candidate if expected_sha else None

    return MergeInspection(
        base_name=base_name,
        source_dir=file_dir,
        part_files=part_paths,
        part_numbers=part_nums,
        missing_numbers=missing_nums,
        duplicate_numbers=sorted(duplicate_nums),
        total_bytes=total_bytes,
        sha256_path=sha256_path,
        expected_sha256=expected_sha,
    )


def merge_parts(
    inspection: MergeInspection,
    output_dir: Optional[str] = None,
    verify_sha256: bool = True,
    delete_parts: bool = False,
    cancel_event: Optional[threading.Event] = None,
    progress_cb: ProgressCallback = None,
    log_cb: LogCallback = None,
) -> MergeResult:
    """Nối các file .part_xxx thành file gốc qua file tạm, tùy chọn kiểm SHA-256 và xóa part."""
    if not inspection.part_files:
        raise FileNotFoundError("Không tìm thấy file .part_xxx nào để nối.")
    if inspection.missing_numbers:
        missing_str = ", ".join(str(n) for n in inspection.missing_numbers[:15])
        if len(inspection.missing_numbers) > 15:
            missing_str += f", ... (+{len(inspection.missing_numbers) - 15})"
        raise ValueError(f"Thiếu các phần số: {missing_str}. Không thể nối để tránh hỏng file.")
    if inspection.duplicate_numbers:
        dup_str = ", ".join(str(n) for n in inspection.duplicate_numbers)
        raise ValueError(f"Phát hiện số phần bị trùng (ví dụ .part_01 và .part_001): {dup_str}.")

    out_dir = os.path.abspath(output_dir or inspection.source_dir)
    os.makedirs(win_long_path(out_dir), exist_ok=True)
    check_disk_space(out_dir, inspection.total_bytes + 1024 * 1024)

    merged_path = os.path.join(out_dir, inspection.base_name)
    temp_path = merged_path + ".merging_tmp"
    temp_lp = win_long_path(temp_path)

    total_parts = len(inspection.part_files)
    total_bytes = max(1, inspection.total_bytes)
    reporter = _ProgressReporter(progress_cb, total_bytes)
    hasher = hashlib.sha256()
    processed = 0

    if log_cb:
        log_cb(
            f"Bắt đầu nối {total_parts} phần ({format_bytes(inspection.total_bytes)}) → '{merged_path}'"
        )

    try:
        with open(temp_lp, "wb") as merged_f:
            for idx, part_path in enumerate(inspection.part_files, start=1):
                _check_cancel(cancel_event)
                part_name = os.path.basename(part_path)
                reporter.update(
                    phase="merging",
                    processed_bytes=processed,
                    current_item=part_name,
                    current_index=idx,
                    total_items=total_parts,
                    message=f"Đang nối phần {idx}/{total_parts}: {part_name}",
                    force=True,
                )
                with open(win_long_path(part_path), "rb") as part_f:
                    while True:
                        _check_cancel(cancel_event)
                        chunk = part_f.read(CHUNK_SIZE)
                        if not chunk:
                            break
                        merged_f.write(chunk)
                        hasher.update(chunk)
                        processed += len(chunk)
                        reporter.update(
                            phase="merging",
                            processed_bytes=processed,
                            current_item=part_name,
                            current_index=idx,
                            total_items=total_parts,
                            message=f"Đang nối phần {idx}/{total_parts}: {part_name}",
                        )

        actual_sha256 = hasher.hexdigest()
        sha_verified: Optional[bool] = None

        if verify_sha256 and inspection.expected_sha256:
            if actual_sha256.lower() != inspection.expected_sha256.lower():
                raise ChecksumMismatchError(
                    f"Sai mã kiểm tra SHA-256! Mong đợi: {inspection.expected_sha256}, "
                    f"Thực tế: {actual_sha256}. Các file .part gốc vẫn được giữ nguyên."
                )
            sha_verified = True
            if log_cb:
                log_cb(f"Kiểm tra SHA-256 KHỚP 100% ({actual_sha256[:16]}...).")

        os.replace(temp_lp, win_long_path(merged_path))

        deleted_count = 0
        if delete_parts:
            for part_path in inspection.part_files:
                try:
                    os.remove(win_long_path(part_path))
                    deleted_count += 1
                except OSError as exc:
                    if log_cb:
                        log_cb(f"[!] Không thể xóa '{os.path.basename(part_path)}': {exc}")
            if log_cb:
                log_cb(f"Đã xóa {deleted_count}/{total_parts} file .part.")

        reporter.update(
            phase="merging",
            processed_bytes=total_bytes,
            current_item=inspection.base_name,
            current_index=total_parts,
            total_items=total_parts,
            message=f"Nối thành công: {inspection.base_name}",
            force=True,
        )
        if log_cb:
            log_cb(f"Hoàn tất nối file: '{merged_path}' ({format_bytes(processed)}).")

        return MergeResult(
            output_path=merged_path,
            total_bytes=processed,
            parts_merged=total_parts,
            parts_deleted=deleted_count,
            actual_sha256=actual_sha256,
            sha256_verified=sha_verified,
        )
    except Exception:
        _cleanup_files([temp_path])
        raise
