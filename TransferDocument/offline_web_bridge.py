# -*- coding: utf-8 -*-
"""
Module: offline_web_bridge.py
Cầu nối chế độ Offline / Web AI (không cần Gemini API Key):
1. ExportCollector: gom toàn bộ chuỗi chưa có trong cache/glossary khi quét tài liệu ở mode="export".
2. export_offline_job(...): xuất manifest.json + các file batch_XX_prompt.txt (sẵn sàng copy/paste vào Gemini Web / ChatGPT / Copilot).
3. import_translations_to_cache(...): đọc kết quả JSON (từ file .json hoặc dán trực tiếp từ clipboard),
   tự gỡ markdown code fences, hỗ trợ cả key số ('0','1',...) đối chiếu manifest lẫn dict trực tiếp ('原文': 'Bản dịch'),
   và ghi an toàn UTF-8 vào TranslationCache tách đúng cặp (source_lang -> target_lang).
"""

import json
import os
import re
import time
from typing import Callable, Dict, List, Optional, Tuple

from language_config import get_lang_meta
from translator_engine import TranslationCache, _strip_json_fences, normalize_source_text

DEFAULT_OFFLINE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "offline_jobs")


def build_web_ai_prompt(
    items: Dict[str, str],
    source_lang: str,
    target_lang: str,
    glossary_hints: Optional[Dict[str, str]] = None,
) -> str:
    """Tạo prompt chuẩn để copy/paste thẳng vào Gemini Web / ChatGPT / Copilot trả về JSON sạch."""
    src_desc = {
        "auto": "tự động nhận diện (Nhật / Việt / Anh / Trung / Hàn)",
        "vi": "tiếng Việt",
        "ja": "tiếng Nhật",
        "en": "tiếng Anh",
        "zh": "tiếng Trung",
        "ko": "tiếng Hàn",
    }.get((source_lang or "auto").lower(), source_lang)
    tgt_name = get_lang_meta(target_lang)["name"]

    glossary_block = ""
    if glossary_hints:
        joined = "\n".join(items.values())
        matched = [(k, v) for k, v in glossary_hints.items() if k in joined]
        if matched:
            lines = [f"- {k} => {v}" for k, v in matched[:40]]
            glossary_block = "\nThuật ngữ kỹ thuật ưu tiên dùng nhất quán:\n" + "\n".join(lines) + "\n"

    payload = json.dumps(items, ensure_ascii=False, indent=2)
    return (
        f"Bạn là chuyên gia biên dịch tài liệu kỹ thuật công nghiệp (QA/QC, cơ khí, điện/motor, tiêu chuẩn kiểm tra) "
        f"từ {src_desc} sang {tgt_name} chuẩn xác, tự nhiên, súc tích để vừa khung ô Excel/Word/PDF.\n"
        f"Quy tắc BẮT BUỘC:\n"
        f"1. Trả về DUY NHẤT một JSON object hợp lệ giữ nguyên 100% các key số ('0', '1', ...), KHÔNG thêm lời giải thích ngoài JSON.\n"
        f"2. Giữ nguyên tuyệt đối mã tài liệu/model/mã linh kiện (vd: ZH-26-12-002, SF123SH-45678A, RS446, FC280SB73287E), "
        f"tên tham số tiếng Anh trên giao diện thiết bị (vd: No max, Test Voltage, Is Test mode), "
        f"đơn vị đo, ký hiệu (○, △, ×, ±, μm, mm, ℃, Φ), đường dẫn file/URL, và số thứ tự đầu mục.\n"
        f"3. Nếu chuỗi có xuống dòng \\n thì giữ nguyên cấu trúc xuống dòng tương ứng.\n"
        f"4. Dịch hoàn toàn sang {tgt_name}, KHÔNG để sót từ ngôn ngữ gốc (trừ mã kỹ thuật / tên riêng / tên tham số tiếng Anh của máy).\n"
        f"{glossary_block}\n"
        f"Dữ liệu JSON cần dịch:\n{payload}\n"
    )


class ExportCollector:
    """Thu thập toàn bộ chuỗi duy nhất chưa có trong cache/glossary/date khi chạy mode='export'."""

    def __init__(self, source_lang: str = "auto", target_lang: str = "vi"):
        self.source_lang = (source_lang or "auto").lower()
        self.target_lang = (target_lang or "vi").lower()
        self._seen = set()
        self.items: List[str] = []
        self.source_files: List[str] = []
        self.total_unique_seen = 0
        self.cached_hits = 0

    def reset(self, source_lang: Optional[str] = None, target_lang: Optional[str] = None):
        if source_lang is not None:
            self.source_lang = (source_lang or "auto").lower()
        if target_lang is not None:
            self.target_lang = (target_lang or "vi").lower()
        self._seen.clear()
        self.items.clear()
        self.source_files.clear()
        self.total_unique_seen = 0
        self.cached_hits = 0

    def record_file(self, path: str):
        base = os.path.basename(path)
        if base not in self.source_files:
            self.source_files.append(base)

    def add_pending(self, norm_text: str):
        if norm_text and norm_text not in self._seen:
            self._seen.add(norm_text)
            self.items.append(norm_text)


def _split_batches(items: List[str], max_items: int = 35, max_chars: int = 3200) -> List[List[str]]:
    batches: List[List[str]] = []
    cur: List[str] = []
    cur_chars = 0
    for s in items:
        slen = len(s)
        if cur and (len(cur) >= max_items or cur_chars + slen > max_chars):
            batches.append(cur)
            cur = []
            cur_chars = 0
        cur.append(s)
        cur_chars += slen
    if cur:
        batches.append(cur)
    return batches


def export_offline_job(
    collector: ExportCollector,
    glossary_hints: Optional[Dict[str, str]] = None,
    jobs_root: str = DEFAULT_OFFLINE_DIR,
    batch_max_items: int = 35,
    batch_max_chars: int = 3200,
    job_name: Optional[str] = None,
) -> Dict:
    """
    Xuất thư mục offline job chứa:
      - manifest.json (ánh xạ batch + key số -> chuỗi gốc)
      - batches/batch_01_prompt.txt, ... (dán thẳng vào Gemini Web)
      - pending_all.json (toàn bộ chuỗi gốc đánh số 0..N-1)
      - README_HuongDan.txt
    """
    ts = job_name or time.strftime("%Y%m%d_%H%M%S")
    job_dir = os.path.join(jobs_root, f"job_{ts}_{collector.source_lang}_to_{collector.target_lang}")
    batches_dir = os.path.join(job_dir, "batches")
    os.makedirs(batches_dir, exist_ok=True)

    raw_batches = _split_batches(collector.items, max_items=batch_max_items, max_chars=batch_max_chars)
    manifest_batches = []
    prompt_files = []

    global_map = {str(i): s for i, s in enumerate(collector.items)}
    with open(os.path.join(job_dir, "pending_all.json"), "w", encoding="utf-8") as f:
        json.dump(global_map, f, ensure_ascii=False, indent=2)

    for b_idx, batch_items in enumerate(raw_batches, start=1):
        items_dict = {str(i): s for i, s in enumerate(batch_items)}
        prompt_text = build_web_ai_prompt(
            items_dict,
            source_lang=collector.source_lang,
            target_lang=collector.target_lang,
            glossary_hints=glossary_hints,
        )
        p_name = f"batch_{b_idx:02d}_prompt.txt"
        p_path = os.path.join(batches_dir, p_name)
        with open(p_path, "w", encoding="utf-8") as f:
            f.write(prompt_text)
        prompt_files.append(p_path)
        manifest_batches.append({
            "batch": b_idx,
            "prompt_file": f"batches/{p_name}",
            "count": len(batch_items),
            "items": items_dict,
        })

    manifest = {
        "version": 1,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source_lang": collector.source_lang,
        "target_lang": collector.target_lang,
        "source_files": collector.source_files,
        "total_pending": len(collector.items),
        "batch_count": len(manifest_batches),
        "global_items": global_map,
        "batches": manifest_batches,
    }
    manifest_path = os.path.join(job_dir, "manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    readme = (
        "HƯỚNG DẪN DỊCH OFFLINE / WEB AI (KHÔNG CẦN API)\n"
        "================================================\n\n"
        f"Ngôn ngữ: {collector.source_lang.upper()} -> {collector.target_lang.upper()}\n"
        f"Số file nguồn: {len(collector.source_files)}\n"
        f"Số cụm chưa có trong Cache/Glossary: {len(collector.items)}\n"
        f"Số lô (batch): {len(manifest_batches)}\n\n"
        "Bước 1: Mở từng file trong thư mục batches/ (vd: batch_01_prompt.txt),\n"
        "        copy TOÀN BỘ nội dung và dán vào Gemini Web / ChatGPT / Copilot.\n"
        "Bước 2: Copy JSON kết quả AI trả về (giữ nguyên key số '0', '1', ...),\n"
        "        mở TransferDocument -> bấm nút '2. Nhập JSON (File / Dán)',\n"
        "        chọn file manifest.json này và chọn số batch tương ứng (hoặc dán file JSON toàn bộ),\n"
        "        rồi bấm Lưu vào Cache.\n"
        "Bước 3: Sau khi nhập đủ các batch, bấm '3. Build Từ Cache' trên TransferDocument\n"
        "        để xuất file Word/Excel/PowerPoint/PDF giữ nguyên 100% định dạng & font đích.\n"
    )
    with open(os.path.join(job_dir, "README_HuongDan.txt"), "w", encoding="utf-8") as f:
        f.write(readme)

    return {
        "job_dir": job_dir,
        "manifest_path": manifest_path,
        "pending_all_path": os.path.join(job_dir, "pending_all.json"),
        "prompt_files": prompt_files,
        "total_pending": len(collector.items),
        "batch_count": len(manifest_batches),
    }


def _parse_json_object(raw_text: str) -> Dict[str, str]:
    cleaned = _strip_json_fences(raw_text)
    if not cleaned:
        raise ValueError("Nội dung JSON trống.")
    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict):
        raise ValueError("Dữ liệu JSON phải là object dạng {\"key\": \"value\"}.")
    return parsed


def load_manifest(manifest_path: str) -> Dict:
    with open(manifest_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or "source_lang" not in data or "target_lang" not in data:
        raise ValueError("File manifest.json không hợp lệ.")
    return data


def import_translations_to_cache(
    raw_json_text: str,
    cache: TranslationCache,
    manifest_path: Optional[str] = None,
    batch_number: Optional[int] = None,
    source_lang: Optional[str] = None,
    target_lang: Optional[str] = None,
    log_fn: Optional[Callable[[str], None]] = None,
) -> Dict:
    """
    Nhập kết quả JSON từ Web AI vào TranslationCache.
    Hỗ trợ 2 chế độ:
      1. Có manifest_path: đối chiếu key số ('0','1',...) với batch cụ thể (nếu batch_number != None)
         hoặc với global_items (pending_all.json).
      2. Không có manifest_path (hoặc key không phải số): coi là dict trực tiếp {'chuỗi gốc': 'bản dịch'}.
    """
    log = log_fn or (lambda m: None)
    parsed = _parse_json_object(raw_json_text)

    manifest = load_manifest(manifest_path) if manifest_path else None
    eff_src = (source_lang or (manifest.get("source_lang") if manifest else "auto") or "auto").lower()
    eff_tgt = (target_lang or (manifest.get("target_lang") if manifest else "vi") or "vi").lower()

    expected_map: Optional[Dict[str, str]] = None
    if manifest:
        if batch_number is not None:
            for b in manifest.get("batches", []):
                if int(b.get("batch", -1)) == int(batch_number):
                    expected_map = b.get("items", {})
                    break
            if expected_map is None:
                raise ValueError(f"Không tìm thấy batch #{batch_number} trong manifest.json.")
        else:
            expected_map = manifest.get("global_items", {})

    # Kiểm tra xem JSON đầu vào có dùng key số hay dùng chuỗi gốc trực tiếp
    all_digit_keys = bool(parsed) and all(isinstance(k, str) and k.strip().isdigit() for k in parsed.keys())

    saved = 0
    skipped_empty = 0
    unmatched_keys: List[str] = []
    missing_keys: List[str] = []

    if all_digit_keys and expected_map is not None:
        # Nếu user chọn batch_number=None nhưng số key chỉ khớp 1 batch duy nhất -> tự cảnh báo rõ
        for k, orig_norm in expected_map.items():
            val = parsed.get(str(k))
            if isinstance(val, str) and val.strip():
                cache.set(eff_src, eff_tgt, normalize_source_text(orig_norm), val.strip())
                saved += 1
            elif str(k) in parsed:
                skipped_empty += 1
            else:
                missing_keys.append(str(k))
        for k in parsed.keys():
            if str(k) not in expected_map:
                unmatched_keys.append(str(k))
    else:
        if all_digit_keys and expected_map is None:
            raise ValueError(
                "JSON dùng key số ('0','1',...) nên cần chọn file manifest.json tương ứng để đối chiếu đúng chuỗi gốc."
            )
        for k, v in parsed.items():
            if not isinstance(k, str) or not isinstance(v, str):
                continue
            norm_k = normalize_source_text(k)
            val = v.strip()
            if not norm_k:
                continue
            if not val:
                skipped_empty += 1
                continue
            cache.set(eff_src, eff_tgt, norm_k, val)
            saved += 1

    cache.save()
    msg = (
        f"✅ Đã nhập {saved} bản dịch ({eff_src.upper()} → {eff_tgt.upper()}) vào cache"
        + (f", bỏ qua {skipped_empty} rỗng" if skipped_empty else "")
        + (f", thiếu {len(missing_keys)} key" if missing_keys else "")
        + (f", dư {len(unmatched_keys)} key lạ" if unmatched_keys else "")
        + "."
    )
    log(msg)
    return {
        "saved": saved,
        "skipped_empty": skipped_empty,
        "missing_keys": missing_keys,
        "unmatched_keys": unmatched_keys,
        "source_lang": eff_src,
        "target_lang": eff_tgt,
    }


def import_json_file_to_cache(
    json_path: str,
    cache: TranslationCache,
    manifest_path: Optional[str] = None,
    batch_number: Optional[int] = None,
    source_lang: Optional[str] = None,
    target_lang: Optional[str] = None,
    log_fn: Optional[Callable[[str], None]] = None,
) -> Dict:
    """Đọc file JSON/TXT chứa kết quả dịch từ đĩa rồi nhập vào cache."""
    with open(json_path, "r", encoding="utf-8-sig") as f:
        raw = f.read()
    # Nếu chưa truyền batch_number nhưng tên file có 'batch_02' -> tự suy luận
    if batch_number is None and manifest_path:
        m = re.search(r"batch[_-]?0*(\d+)", os.path.basename(json_path), re.I)
        if m:
            batch_number = int(m.group(1))
    return import_translations_to_cache(
        raw,
        cache=cache,
        manifest_path=manifest_path,
        batch_number=batch_number,
        source_lang=source_lang,
        target_lang=target_lang,
        log_fn=log_fn,
    )
