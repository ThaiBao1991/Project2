"""Xác thực quản trị (Admin) cho khu vực Cấu hình.

- Mật khẩu chỉ được lưu dưới dạng băm PBKDF2-HMAC-SHA256 (salt ngẫu nhiên + 200.000 vòng lặp).
- Mật khẩu do người dùng đặt lưu trong ``DATASETC/config/admin.json``.
- Nếu chưa có file ``admin.json`` thì so với hash mặc định nhúng sẵn (mã nguồn KHÔNG chứa mật khẩu dạng chữ).
- Chống dò mật khẩu: sai 5 lần liên tiếp -> khóa 60 giây.
"""
from __future__ import annotations

import datetime
import hashlib
import hmac
import os
from pathlib import Path
import time

from ult.common.io_utils import load_json_safe, save_json_safe
from ult.common.paths import get_datasetc_dir, get_logger

logger = get_logger(__name__)

PBKDF2_ALGO = "pbkdf2_sha256"
PBKDF2_ITERATIONS = 200_000
MIN_PASSWORD_LENGTH = 4
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_SECONDS = 60

# Hash mặc định của mật khẩu Admin hiện hành (chỉ lưu salt + hash, không lưu mật khẩu gốc)
DEFAULT_SALT_HEX = "eb7c68218df38b965677f85fbc391d15"
DEFAULT_HASH_HEX = "0939036a43bc6839b02fb8dc8732db579e09293b297558e4296fc30e7d443712"

# Đồng hồ đơn điệu (có thể thay thế khi kiểm thử)
_clock = time.monotonic
_failed_attempts = 0
_locked_until = 0.0


def get_admin_file_path() -> Path:
    return get_datasetc_dir("config", "admin.json")


def hash_password(password: str, salt: bytes, iterations: int = PBKDF2_ITERATIONS) -> str:
    return hashlib.pbkdf2_hmac("sha256", str(password).encode("utf-8"), salt, int(iterations)).hex()


def _load_stored_record(path: str | Path | None = None) -> dict:
    p = Path(path) if path else get_admin_file_path()
    rec = load_json_safe(p, default={}) if p.is_file() else {}
    salt_hex = str(rec.get("salt", "") or "")
    hash_hex = str(rec.get("hash", "") or "")
    try:
        iterations = int(rec.get("iterations", PBKDF2_ITERATIONS))
    except (TypeError, ValueError):
        iterations = PBKDF2_ITERATIONS
    if salt_hex and hash_hex:
        try:
            bytes.fromhex(salt_hex)
            bytes.fromhex(hash_hex)
            return {"salt": salt_hex, "hash": hash_hex, "iterations": iterations, "source": "file"}
        except ValueError:
            logger.warning("admin.json bị hỏng định dạng, dùng mật khẩu mặc định.")
    return {
        "salt": DEFAULT_SALT_HEX,
        "hash": DEFAULT_HASH_HEX,
        "iterations": PBKDF2_ITERATIONS,
        "source": "default",
    }


def _matches(password: str, rec: dict) -> bool:
    candidate = hash_password(password, bytes.fromhex(rec["salt"]), rec["iterations"])
    return hmac.compare_digest(candidate, rec["hash"])


def lockout_remaining() -> int:
    """Số giây còn bị khóa (0 nếu không bị khóa)."""
    remaining = _locked_until - _clock()
    return int(remaining + 0.999) if remaining > 0 else 0


def failed_attempts() -> int:
    return _failed_attempts


def reset_lockout() -> None:
    global _failed_attempts, _locked_until
    _failed_attempts = 0
    _locked_until = 0.0


def check_admin_password(password: str, path: str | Path | None = None) -> tuple[bool, str]:
    """Kiểm tra mật khẩu Admin có áp dụng chống dò. Trả về (đúng/sai, thông điệp cho người dùng)."""
    global _failed_attempts, _locked_until

    remaining = lockout_remaining()
    if remaining > 0:
        return False, f"Đã nhập sai quá {MAX_FAILED_ATTEMPTS} lần. Vui lòng thử lại sau {remaining} giây."

    rec = _load_stored_record(path)
    if password and _matches(password, rec):
        reset_lockout()
        return True, "OK"

    _failed_attempts += 1
    if _failed_attempts >= MAX_FAILED_ATTEMPTS:
        _locked_until = _clock() + LOCKOUT_SECONDS
        _failed_attempts = 0
        logger.warning("Admin password: %d lần sai liên tiếp -> khóa %ds", MAX_FAILED_ATTEMPTS, LOCKOUT_SECONDS)
        return False, (
            f"Mật khẩu không chính xác! Đã sai {MAX_FAILED_ATTEMPTS} lần liên tiếp, "
            f"chức năng bị khóa {LOCKOUT_SECONDS} giây."
        )
    left = MAX_FAILED_ATTEMPTS - _failed_attempts
    return False, f"Mật khẩu không chính xác! (Còn {left} lần thử trước khi bị khóa {LOCKOUT_SECONDS} giây)"


def verify_admin_password(password: str, path: str | Path | None = None) -> bool:
    ok, _ = check_admin_password(password, path=path)
    return ok


def set_admin_password(old_password: str, new_password: str, path: str | Path | None = None) -> tuple[bool, str]:
    """Đổi mật khẩu Admin (yêu cầu mật khẩu cũ đúng). Lưu salt + hash vào admin.json."""
    new_pw = str(new_password or "")
    if len(new_pw) < MIN_PASSWORD_LENGTH:
        return False, f"Mật khẩu mới phải có ít nhất {MIN_PASSWORD_LENGTH} ký tự."
    if new_pw != new_pw.strip():
        return False, "Mật khẩu mới không được bắt đầu / kết thúc bằng khoảng trắng."

    ok, msg = check_admin_password(old_password, path=path)
    if not ok:
        return False, msg

    salt = os.urandom(16)
    record = {
        "algo": PBKDF2_ALGO,
        "iterations": PBKDF2_ITERATIONS,
        "salt": salt.hex(),
        "hash": hash_password(new_pw, salt, PBKDF2_ITERATIONS),
        "updated_at": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    target = Path(path) if path else get_admin_file_path()
    try:
        save_json_safe(target, record, indent=2)
    except OSError as exc:
        logger.exception("Không thể lưu admin.json: %s", exc)
        return False, f"Không thể lưu mật khẩu mới: {exc}"
    return True, "Đã đổi mật khẩu Admin thành công."
