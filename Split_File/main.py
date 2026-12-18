import importlib
import importlib.metadata
import json
import math
import os
import shutil
import site
import subprocess
import sys
import threading
import tkinter as tk
import zipfile
from tkinter import filedialog, messagebox
from typing import Optional

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

# Khai báo thư viện bên ngoài cần tự động kiểm tra/cài đặt khi khởi chạy
REQUIRED_PACKAGES = {
    "customtkinter": "customtkinter>=5.2.0",
}

PACKAGE_CONFLICTS = {
    "Crypto": ["crypto", "pycrypto"],
}

FALLBACK_PACKAGES = {
    "Crypto.Cipher": ("Cryptodome.Cipher", "pycryptodomex>=3.19.0"),
}

EXIT_MISSING_LIB_DIALOG = 2


def _pip_base_name(pip_spec):
    for sep in ("==", ">=", "<=", "~=", "!=", ">", "<", "["):
        if sep in pip_spec:
            pip_spec = pip_spec.split(sep, 1)[0]
    return pip_spec.strip()


def _quote_pip_spec(spec):
    if any(ch in spec for ch in '<>=!~ []"'):
        return f'"{spec}"'
    return spec


def _can_import_requirement(module_name):
    try:
        importlib.import_module(module_name)
        return True
    except ImportError:
        fallback = FALLBACK_PACKAGES.get(module_name)
        if fallback:
            try:
                importlib.import_module(fallback[0])
                return True
            except ImportError:
                return False
        return False


def _refresh_import_paths(in_venv):
    if not in_venv:
        try:
            user_site = site.getusersitepackages()
            if user_site and os.path.isdir(user_site) and user_site not in sys.path:
                sys.path.append(user_site)
        except Exception:
            pass
    importlib.invalidate_caches()


def _collect_site_dirs():
    dirs = []
    try:
        user_site = site.getusersitepackages()
        if user_site:
            dirs.append(user_site)
    except Exception:
        pass
    try:
        dirs.extend(site.getsitepackages())
    except Exception:
        pass
    for p in sys.path:
        if p and os.path.basename(p).lower() == "site-packages":
            dirs.append(p)
    seen = set()
    result = []
    for d in dirs:
        norm = os.path.normcase(os.path.abspath(d))
        if norm not in seen and os.path.isdir(d):
            seen.add(norm)
            result.append(d)
    return result


def _heal_windows_package_conflict(module_name, pip_spec):
    if sys.platform != "win32":
        return False

    top_pkg = module_name.split(".")[0]
    conflict_pkgs = list(PACKAGE_CONFLICTS.get(top_pkg, []))
    target_base = _pip_base_name(pip_spec)

    found_conflicts = []
    for pkg in conflict_pkgs:
        try:
            importlib.metadata.distribution(pkg)
            found_conflicts.append(pkg)
        except importlib.metadata.PackageNotFoundError:
            pass

    wrong_case_dirs = []
    for sp in _collect_site_dirs():
        try:
            for entry in os.listdir(sp):
                full_path = os.path.join(sp, entry)
                if os.path.isdir(full_path) and entry.lower() == top_pkg.lower() and entry != top_pkg:
                    wrong_case_dirs.append(full_path)
        except OSError:
            pass

    if not found_conflicts and not wrong_case_dirs:
        return False

    print(
        f"[*] Phát hiện xung đột gói/chữ hoa-thường cho '{top_pkg}' "
        f"(conflicts={found_conflicts}, dirs={wrong_case_dirs}). Đang tự động sửa..."
    )

    to_uninstall = []
    for pkg in found_conflicts + [target_base]:
        if pkg not in to_uninstall:
            try:
                importlib.metadata.distribution(pkg)
                to_uninstall.append(pkg)
            except importlib.metadata.PackageNotFoundError:
                pass

    if to_uninstall:
        subprocess.run(
            [sys.executable, "-m", "pip", "uninstall", "-y", *to_uninstall],
            check=False,
        )

    for bad_dir in wrong_case_dirs:
        if os.path.exists(bad_dir):
            shutil.rmtree(bad_dir, ignore_errors=True)

    importlib.invalidate_caches()
    return True


def _show_manual_install_dialog(missing_packages, error_detail=""):
    in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    user_flag = "" if in_venv else "--user "
    quoted_pkgs = " ".join(_quote_pip_spec(p) for p in missing_packages)
    cmd = f"python -m pip install {user_flag}{quoted_pkgs}"
    try:
        root = tk.Tk()
        root.withdraw()
        err_win = tk.Toplevel(root)
        err_win.title("Lỗi Thiếu Thư Viện")
        err_win.geometry("640x360")

        def close_dialog():
            try:
                root.quit()
            except Exception:
                pass
            try:
                root.destroy()
            except Exception:
                pass

        err_win.protocol("WM_DELETE_WINDOW", close_dialog)

        tk.Label(
            err_win,
            text="Ứng dụng thiếu thư viện cần thiết và không thể tự cài đặt.",
            fg="red",
            font=("Arial", 11, "bold"),
        ).pack(pady=(12, 4))

        if error_detail:
            tk.Label(
                err_win,
                text=f"Chi tiết: {str(error_detail)[:220]}",
                fg="#555555",
                font=("Arial", 9),
                wraplength=600,
                justify="left",
            ).pack(pady=(0, 6))

        tk.Label(
            err_win,
            text="Vui lòng copy lệnh dưới đây (đã bọc ngoặc kép chuẩn) và dán vào Terminal/CMD:",
            font=("Arial", 10),
        ).pack(pady=4)

        txt = tk.Text(err_win, height=4, width=72, font=("Consolas", 10))
        txt.pack(pady=8, padx=12)
        txt.insert(tk.END, cmd)
        txt.config(state="disabled")

        btn_frame = tk.Frame(err_win)
        btn_frame.pack(pady=10)

        copy_status = tk.Label(err_win, text="", fg="green", font=("Arial", 9))
        copy_status.pack()

        def copy_cmd():
            err_win.clipboard_clear()
            err_win.clipboard_append(cmd)
            err_win.update()
            copy_status.config(text="Đã sao chép lệnh vào clipboard!")

        tk.Button(btn_frame, text="Sao chép lệnh", command=copy_cmd, width=15).pack(side=tk.LEFT, padx=8)
        tk.Button(btn_frame, text="Thoát ứng dụng", command=close_dialog, width=15).pack(side=tk.LEFT, padx=8)

        root.mainloop()
    except tk.TclError:
        print(f"[!] Không thể tự cài đặt thư viện ({error_detail}). Chạy thủ công: {cmd}", file=sys.stderr)


def check_and_install_packages():
    missing_items = [
        (mod, pip_spec)
        for mod, pip_spec in REQUIRED_PACKAGES.items()
        if not _can_import_requirement(mod)
    ]

    if not missing_items:
        return

    in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    pip_base_cmd = [sys.executable, "-m", "pip", "install"]
    if not in_venv:
        pip_base_cmd.append("--user")

    missing_specs = [pip_spec for _, pip_spec in missing_items]
    print(f"[*] Đang tự động cài đặt thư viện còn thiếu: {', '.join(missing_specs)}")

    try:
        for mod, pip_spec in missing_items:
            _heal_windows_package_conflict(mod, pip_spec)

        subprocess.check_call(pip_base_cmd + missing_specs)
        _refresh_import_paths(in_venv)

        still_missing = []
        for mod, pip_spec in missing_items:
            if _can_import_requirement(mod):
                continue
            fallback = FALLBACK_PACKAGES.get(mod)
            if fallback:
                fb_mod, fb_pip = fallback
                print(f"[*] '{mod}' vẫn chưa import được, thử gói dự phòng: {fb_pip}")
                try:
                    subprocess.check_call(pip_base_cmd + [fb_pip])
                    _refresh_import_paths(in_venv)
                    importlib.import_module(fb_mod)
                    continue
                except Exception:
                    pass
            still_missing.append(pip_spec)

        if still_missing:
            raise ImportError(f"Đã chạy pip nhưng vẫn không thể import: {', '.join(still_missing)}")

        print("[*] Cài đặt thư viện thành công!")
    except Exception as exc:
        _show_manual_install_dialog(missing_specs, exc)
        sys.exit(EXIT_MISSING_LIB_DIALOG)


check_and_install_packages()

import customtkinter as ctk  # noqa: E402

import core  # noqa: E402

APP_DIR = os.path.dirname(os.path.abspath(__file__))
SETTINGS_PATH = os.path.join(APP_DIR, "settings.json")

SIZE_PRESETS = [
    ("25 MB", "25", "MB"),
    ("100 MB", "100", "MB"),
    ("500 MB", "500", "MB"),
    ("1 GB", "1", "GB"),
    ("2 GB", "2", "GB"),
    ("4 GB", "4", "GB"),
]

COMPRESSION_OPTIONS = {
    "Cân bằng (Deflate)": (zipfile.ZIP_DEFLATED, 6),
    "Không nén - Siêu nhanh (Store)": (zipfile.ZIP_STORED, None),
    "Nén tối đa (Level 9)": (zipfile.ZIP_DEFLATED, 9),
}


def _load_settings() -> dict:
    if not os.path.isfile(SETTINGS_PATH):
        return {}
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_settings(data: dict) -> None:
    try:
        with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _parse_size_to_bytes(value_text: str, unit: str) -> int:
    cleaned = value_text.strip().replace(",", ".")
    if not cleaned:
        raise ValueError("Vui lòng nhập dung lượng mỗi phần.")
    val = float(cleaned)
    if math.isnan(val) or math.isinf(val) or val <= 0:
        raise ValueError("Dung lượng phải là số dương lớn hơn 0.")
    multiplier = 1024 * 1024 if unit == "MB" else 1024 * 1024 * 1024
    return int(round(val * multiplier))


def _open_in_explorer(folder_path: str) -> None:
    if not folder_path or not os.path.isdir(folder_path):
        messagebox.showwarning("Thông báo", "Thư mục không tồn tại hoặc chưa được chọn.")
        return
    try:
        if sys.platform == "win32":
            os.startfile(folder_path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", folder_path])
        else:
            subprocess.Popen(["xdg-open", folder_path])
    except Exception as exc:
        messagebox.showerror("Lỗi", f"Không thể mở thư mục: {exc}")


class SplitFileApp(ctk.CTk):
    """Giao diện hiện đại cho Split File, Nén & Chia Thư mục và Nối File."""

    TAB_SPLIT = "Cắt File"
    TAB_FOLDER = "Nén & Chia Thư mục"
    TAB_MERGE = "Nối File"

    def __init__(self):
        super().__init__()
        self.settings = _load_settings()

        appearance = self.settings.get("appearance_mode", "Dark")
        if appearance not in ("Dark", "Light", "System"):
            appearance = "Dark"
        ctk.set_appearance_mode(appearance)
        ctk.set_default_color_theme("blue")

        self.title("Split File & Archive Studio — Xử lý File Lớn & Thư Mục")
        self.minsize(880, 700)
        saved_geom = self.settings.get("window_geometry", "960x760")
        self.geometry(saved_geom)

        self._is_running = False
        self._cancel_event: Optional[threading.Event] = None
        self._worker_thread: Optional[threading.Thread] = None
        self._scan_cancel_event: Optional[threading.Event] = None
        self._folder_scan: Optional[core.FolderScanResult] = None
        self._merge_inspection: Optional[core.MergeInspection] = None
        self._last_output_dir: str = ""

        self._init_vars()
        self._build_ui()
        self._bind_events()
        self._refresh_action_button_label()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _init_vars(self) -> None:
        # Tab 1: Cắt File
        self.split_file_var = tk.StringVar()
        self.split_output_var = tk.StringVar(value=self.settings.get("last_split_output", ""))
        self.split_mode_var = tk.StringVar(value="Theo dung lượng")
        self.split_size_var = tk.StringVar(value=self.settings.get("split_size_value", "500"))
        self.split_unit_var = tk.StringVar(value=self.settings.get("split_size_unit", "MB"))
        self.split_count_var = tk.StringVar(value="5")
        self.split_sha_var = tk.BooleanVar(value=self.settings.get("split_sha256", True))

        # Tab 2: Nén & Chia Thư mục
        self.folder_src_var = tk.StringVar()
        self.folder_output_var = tk.StringVar(value=self.settings.get("last_folder_output", ""))
        self.folder_mode_var = tk.StringVar(
            value=self.settings.get("folder_mode", "independent_zips")
        )
        self.folder_size_var = tk.StringVar(value=self.settings.get("folder_size_value", "100"))
        self.folder_unit_var = tk.StringVar(value=self.settings.get("folder_size_unit", "MB"))
        self.folder_comp_var = tk.StringVar(
            value=self.settings.get("folder_compression", "Cân bằng (Deflate)")
        )
        self.folder_sha_var = tk.BooleanVar(value=self.settings.get("folder_sha256", True))

        # Tab 3: Nối File
        self.merge_file_var = tk.StringVar()
        self.merge_output_var = tk.StringVar(value=self.settings.get("last_merge_output", ""))
        self.merge_verify_sha_var = tk.BooleanVar(value=self.settings.get("verify_sha256", True))
        self.merge_delete_parts_var = tk.BooleanVar(
            value=self.settings.get("delete_parts_after_merge", False)
        )

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=3)
        self.grid_rowconfigure(2, weight=2)

        # --- HEADER ---
        header = ctk.CTkFrame(self, corner_radius=10)
        header.grid(row=0, column=0, padx=14, pady=(12, 6), sticky="ew")
        header.grid_columnconfigure(0, weight=1)

        title_box = ctk.CTkFrame(header, fg_color="transparent")
        title_box.grid(row=0, column=0, padx=14, pady=10, sticky="w")
        ctk.CTkLabel(
            title_box,
            text="Split File & Archive Studio",
            font=ctk.CTkFont(size=20, weight="bold"),
        ).pack(anchor="w")
        ctk.CTkLabel(
            title_box,
            text="Streaming tốc độ cao cho file lớn (30GB+), nén chia thư mục thành các file nhỏ & nối file an toàn",
            font=ctk.CTkFont(size=12),
            text_color=("gray35", "gray70"),
        ).pack(anchor="w")

        theme_box = ctk.CTkFrame(header, fg_color="transparent")
        theme_box.grid(row=0, column=1, padx=14, pady=10, sticky="e")
        ctk.CTkLabel(theme_box, text="Giao diện:", font=ctk.CTkFont(size=12)).pack(
            side="left", padx=(0, 6)
        )
        self.theme_menu = ctk.CTkOptionMenu(
            theme_box,
            values=["Dark", "Light", "System"],
            width=100,
            command=self._on_theme_change,
        )
        self.theme_menu.set(self.settings.get("appearance_mode", "Dark"))
        self.theme_menu.pack(side="left")

        # --- TABS ---
        self.tabview = ctk.CTkTabview(self, command=self._refresh_action_button_label)
        self.tabview.grid(row=1, column=0, padx=14, pady=4, sticky="nsew")

        tab_split = self.tabview.add(self.TAB_SPLIT)
        tab_folder = self.tabview.add(self.TAB_FOLDER)
        tab_merge = self.tabview.add(self.TAB_MERGE)

        self._build_split_tab(tab_split)
        self._build_folder_tab(tab_folder)
        self._build_merge_tab(tab_merge)

        # --- PROGRESS & LOG PANEL ---
        bottom = ctk.CTkFrame(self, corner_radius=10)
        bottom.grid(row=2, column=0, padx=14, pady=(6, 12), sticky="nsew")
        bottom.grid_columnconfigure(0, weight=1)
        bottom.grid_rowconfigure(2, weight=1)

        # Action row
        action_bar = ctk.CTkFrame(bottom, fg_color="transparent")
        action_bar.grid(row=0, column=0, padx=12, pady=(10, 6), sticky="ew")
        action_bar.grid_columnconfigure(0, weight=1)

        self.start_btn = ctk.CTkButton(
            action_bar,
            text="Bắt đầu Cắt File",
            height=38,
            font=ctk.CTkFont(size=14, weight="bold"),
            command=self._on_start_clicked,
        )
        self.start_btn.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self.cancel_btn = ctk.CTkButton(
            action_bar,
            text="Hủy bỏ",
            width=110,
            height=38,
            fg_color=("#c0392b", "#922b21"),
            hover_color=("#a93226", "#7b241c"),
            state="disabled",
            command=self._on_cancel_clicked,
        )
        self.cancel_btn.grid(row=0, column=1, padx=(0, 8))

        self.open_out_btn = ctk.CTkButton(
            action_bar,
            text="Mở thư mục xuất",
            width=140,
            height=38,
            fg_color=("gray75", "gray28"),
            text_color=("gray10", "gray95"),
            hover_color=("gray65", "gray38"),
            command=self._on_open_output_clicked,
        )
        self.open_out_btn.grid(row=0, column=2)

        # Progress bar + metrics
        prog_frame = ctk.CTkFrame(bottom, fg_color="transparent")
        prog_frame.grid(row=1, column=0, padx=12, pady=(2, 6), sticky="ew")
        prog_frame.grid_columnconfigure(0, weight=1)

        self.status_label = ctk.CTkLabel(
            prog_frame,
            text="Sẵn sàng.",
            font=ctk.CTkFont(size=12, weight="bold"),
            anchor="w",
        )
        self.status_label.grid(row=0, column=0, sticky="w")

        self.metrics_label = ctk.CTkLabel(
            prog_frame,
            text="0.0%  |  0 B / 0 B  |  Tốc độ: --  |  Còn lại: --",
            font=ctk.CTkFont(size=12),
            text_color=("gray30", "gray75"),
            anchor="e",
        )
        self.metrics_label.grid(row=0, column=1, sticky="e")

        self.progress_bar = ctk.CTkProgressBar(prog_frame, height=14)
        self.progress_bar.grid(row=1, column=0, columnspan=2, pady=(6, 0), sticky="ew")
        self.progress_bar.set(0)

        # Log area (CTkTextbox placed directly in frame - no nested ScrollableFrame)
        log_header = ctk.CTkFrame(bottom, fg_color="transparent")
        log_header.grid(row=2, column=0, padx=12, pady=(2, 10), sticky="nsew")
        log_header.grid_columnconfigure(0, weight=1)
        log_header.grid_rowconfigure(1, weight=1)

        ctk.CTkLabel(
            log_header,
            text="Nhật ký hoạt động",
            font=ctk.CTkFont(size=12, weight="bold"),
            anchor="w",
        ).grid(row=0, column=0, sticky="w", pady=(0, 4))

        ctk.CTkButton(
            log_header,
            text="Xóa log",
            width=74,
            height=24,
            font=ctk.CTkFont(size=11),
            fg_color=("gray75", "gray28"),
            text_color=("gray10", "gray95"),
            hover_color=("gray65", "gray38"),
            command=self._clear_log,
        ).grid(row=0, column=1, sticky="e", pady=(0, 4))

        self.log_box = ctk.CTkTextbox(
            log_header,
            font=ctk.CTkFont(family="Consolas", size=12),
            wrap="word",
            activate_scrollbars=True,
        )
        self.log_box.grid(row=1, column=0, columnspan=2, sticky="nsew")
        self.log_box.configure(state="disabled")

    def _build_split_tab(self, parent: ctk.CTkFrame) -> None:
        parent.grid_columnconfigure(1, weight=1)

        # Row 0: File nguồn
        ctk.CTkLabel(parent, text="File nguồn:", font=ctk.CTkFont(size=13, weight="bold")).grid(
            row=0, column=0, padx=(10, 8), pady=(10, 6), sticky="w"
        )
        ctk.CTkEntry(
            parent, textvariable=self.split_file_var, placeholder_text="Chọn file bất kỳ (hỗ trợ 30GB+)..."
        ).grid(row=0, column=1, padx=4, pady=(10, 6), sticky="ew")
        ctk.CTkButton(parent, text="Chọn File...", width=120, command=self._browse_split_file).grid(
            row=0, column=2, padx=(6, 10), pady=(10, 6)
        )

        # Row 1: Info banner
        self.split_info_label = ctk.CTkLabel(
            parent,
            text="Chưa chọn file nguồn.",
            font=ctk.CTkFont(size=12),
            text_color=("gray35", "gray72"),
            anchor="w",
        )
        self.split_info_label.grid(row=1, column=0, columnspan=3, padx=10, pady=(0, 8), sticky="ew")

        # Row 2: Mode selector
        ctk.CTkLabel(parent, text="Kiểu cắt:", font=ctk.CTkFont(size=13, weight="bold")).grid(
            row=2, column=0, padx=(10, 8), pady=6, sticky="w"
        )
        mode_seg = ctk.CTkSegmentedButton(
            parent,
            values=["Theo dung lượng", "Theo số phần"],
            variable=self.split_mode_var,
            command=lambda _: self._on_split_mode_changed(),
        )
        mode_seg.grid(row=2, column=1, columnspan=2, padx=4, pady=6, sticky="w")

        # Row 3: Size / Count input container
        self.split_param_frame = ctk.CTkFrame(parent, fg_color="transparent")
        self.split_param_frame.grid(row=3, column=0, columnspan=3, padx=10, pady=4, sticky="ew")
        self.split_param_frame.grid_columnconfigure(1, weight=1)

        # Size sub-frame
        self.split_size_sub = ctk.CTkFrame(self.split_param_frame, fg_color="transparent")
        self.split_size_sub.grid(row=0, column=0, columnspan=3, sticky="ew")
        ctk.CTkLabel(
            self.split_size_sub, text="Dung lượng mỗi phần:", font=ctk.CTkFont(size=13)
        ).pack(side="left", padx=(0, 8))
        ctk.CTkEntry(self.split_size_sub, textvariable=self.split_size_var, width=100).pack(
            side="left", padx=(0, 6)
        )
        ctk.CTkOptionMenu(
            self.split_size_sub,
            values=["MB", "GB"],
            variable=self.split_unit_var,
            width=75,
            command=lambda _: self._update_split_preview(),
        ).pack(side="left", padx=(0, 12))

        for label, val, unit in SIZE_PRESETS:
            ctk.CTkButton(
                self.split_size_sub,
                text=label,
                width=58,
                height=28,
                font=ctk.CTkFont(size=11),
                fg_color=("gray80", "gray26"),
                text_color=("gray10", "gray95"),
                hover_color=("gray70", "gray36"),
                command=lambda v=val, u=unit: self._apply_split_preset(v, u),
            ).pack(side="left", padx=2)

        # Count sub-frame
        self.split_count_sub = ctk.CTkFrame(self.split_param_frame, fg_color="transparent")
        ctk.CTkLabel(
            self.split_count_sub, text="Số phần muốn chia:", font=ctk.CTkFont(size=13)
        ).pack(side="left", padx=(0, 8))
        ctk.CTkEntry(self.split_count_sub, textvariable=self.split_count_var, width=100).pack(
            side="left", padx=(0, 10)
        )
        ctk.CTkLabel(
            self.split_count_sub,
            text="(Chia đều tổng dung lượng file thành N phần)",
            font=ctk.CTkFont(size=12),
            text_color=("gray35", "gray70"),
        ).pack(side="left")

        # Row 4: Thư mục xuất
        ctk.CTkLabel(parent, text="Thư mục xuất:", font=ctk.CTkFont(size=13, weight="bold")).grid(
            row=4, column=0, padx=(10, 8), pady=6, sticky="w"
        )
        ctk.CTkEntry(
            parent,
            textvariable=self.split_output_var,
            placeholder_text="Mặc định: cùng thư mục với file nguồn",
        ).grid(row=4, column=1, padx=4, pady=6, sticky="ew")
        out_btns = ctk.CTkFrame(parent, fg_color="transparent")
        out_btns.grid(row=4, column=2, padx=(6, 10), pady=6)
        ctk.CTkButton(
            out_btns, text="Chọn...", width=80, command=lambda: self._browse_output_dir(self.split_output_var)
        ).pack(side="left", padx=(0, 4))
        ctk.CTkButton(
            out_btns,
            text="Cạnh file",
            width=76,
            fg_color=("gray75", "gray28"),
            text_color=("gray10", "gray95"),
            hover_color=("gray65", "gray38"),
            command=self._reset_split_output_dir,
        ).pack(side="left")

        # Row 5: Options
        ctk.CTkCheckBox(
            parent,
            text="Tạo file kiểm tra toàn vẹn (.sha256) đi kèm để đối chiếu khi nối file",
            variable=self.split_sha_var,
        ).grid(row=5, column=0, columnspan=3, padx=10, pady=(8, 6), sticky="w")

    def _build_folder_tab(self, parent: ctk.CTkFrame) -> None:
        parent.grid_columnconfigure(1, weight=1)

        # Row 0: Folder nguồn
        ctk.CTkLabel(parent, text="Thư mục nguồn:", font=ctk.CTkFont(size=13, weight="bold")).grid(
            row=0, column=0, padx=(10, 8), pady=(10, 6), sticky="w"
        )
        ctk.CTkEntry(
            parent,
            textvariable=self.folder_src_var,
            placeholder_text="Chọn thư mục cần nén thành các file nhỏ...",
        ).grid(row=0, column=1, padx=4, pady=(10, 6), sticky="ew")
        ctk.CTkButton(
            parent, text="Chọn Thư mục...", width=120, command=self._browse_source_folder
        ).grid(row=0, column=2, padx=(6, 10), pady=(10, 6))

        # Row 1: Scan info
        self.folder_info_label = ctk.CTkLabel(
            parent,
            text="Chưa chọn thư mục nguồn.",
            font=ctk.CTkFont(size=12),
            text_color=("gray35", "gray72"),
            anchor="w",
        )
        self.folder_info_label.grid(row=1, column=0, columnspan=3, padx=10, pady=(0, 8), sticky="ew")

        # Row 2: Mode radio
        mode_box = ctk.CTkFrame(parent, corner_radius=8)
        mode_box.grid(row=2, column=0, columnspan=3, padx=10, pady=4, sticky="ew")
        mode_box.grid_columnconfigure(0, weight=1)

        ctk.CTkRadioButton(
            mode_box,
            text="Nhiều file .zip độc lập (Mỗi file tự giải nén riêng; file đơn quá khổ tự cắt .part_xxx)",
            variable=self.folder_mode_var,
            value="independent_zips",
        ).grid(row=0, column=0, padx=10, pady=(8, 4), sticky="w")
        ctk.CTkRadioButton(
            mode_box,
            text="Nén gộp 1 file .zip rồi cắt .part_xxx (1 lượt, không tốn ổ phụ; cần Nối File trước khi giải nén)",
            variable=self.folder_mode_var,
            value="single_zip_split",
        ).grid(row=1, column=0, padx=10, pady=(2, 8), sticky="w")

        # Row 3: Size + Compression
        param_row = ctk.CTkFrame(parent, fg_color="transparent")
        param_row.grid(row=3, column=0, columnspan=3, padx=10, pady=6, sticky="ew")

        ctk.CTkLabel(param_row, text="Dung lượng tối đa/file:", font=ctk.CTkFont(size=13)).pack(
            side="left", padx=(0, 6)
        )
        ctk.CTkEntry(param_row, textvariable=self.folder_size_var, width=85).pack(
            side="left", padx=(0, 6)
        )
        ctk.CTkOptionMenu(
            param_row, values=["MB", "GB"], variable=self.folder_unit_var, width=72
        ).pack(side="left", padx=(0, 10))

        for label, val, unit in SIZE_PRESETS[:5]:
            ctk.CTkButton(
                param_row,
                text=label,
                width=54,
                height=26,
                font=ctk.CTkFont(size=11),
                fg_color=("gray80", "gray26"),
                text_color=("gray10", "gray95"),
                hover_color=("gray70", "gray36"),
                command=lambda v=val, u=unit: self._apply_folder_preset(v, u),
            ).pack(side="left", padx=2)

        ctk.CTkLabel(param_row, text="  Mức nén:", font=ctk.CTkFont(size=13)).pack(
            side="left", padx=(10, 6)
        )
        ctk.CTkOptionMenu(
            param_row,
            values=list(COMPRESSION_OPTIONS.keys()),
            variable=self.folder_comp_var,
            width=195,
        ).pack(side="left")

        # Row 4: Output dir
        ctk.CTkLabel(parent, text="Thư mục xuất:", font=ctk.CTkFont(size=13, weight="bold")).grid(
            row=4, column=0, padx=(10, 8), pady=6, sticky="w"
        )
        ctk.CTkEntry(
            parent,
            textvariable=self.folder_output_var,
            placeholder_text="Mặc định: tạo thư mục <TenThuMuc>_packed cùng cấp",
        ).grid(row=4, column=1, padx=4, pady=6, sticky="ew")
        folder_out_btns = ctk.CTkFrame(parent, fg_color="transparent")
        folder_out_btns.grid(row=4, column=2, padx=(6, 10), pady=6)
        ctk.CTkButton(
            folder_out_btns,
            text="Chọn...",
            width=80,
            command=lambda: self._browse_output_dir(self.folder_output_var),
        ).pack(side="left", padx=(0, 4))
        ctk.CTkButton(
            folder_out_btns,
            text="Mặc định",
            width=76,
            fg_color=("gray75", "gray28"),
            text_color=("gray10", "gray95"),
            hover_color=("gray65", "gray38"),
            command=lambda: self.folder_output_var.set(""),
        ).pack(side="left")

        # Row 5: SHA-256 checkbox
        ctk.CTkCheckBox(
            parent,
            text="Tạo file kiểm tra toàn vẹn (.sha256) cho kết quả nén",
            variable=self.folder_sha_var,
        ).grid(row=5, column=0, columnspan=3, padx=10, pady=(4, 6), sticky="w")

    def _build_merge_tab(self, parent: ctk.CTkFrame) -> None:
        parent.grid_columnconfigure(1, weight=1)

        # Row 0: Select any part
        ctk.CTkLabel(parent, text="Chọn file .part:", font=ctk.CTkFont(size=13, weight="bold")).grid(
            row=0, column=0, padx=(10, 8), pady=(10, 6), sticky="w"
        )
        ctk.CTkEntry(
            parent,
            textvariable=self.merge_file_var,
            placeholder_text="Chọn 1 file .part_001 bất kỳ trong bộ cần nối...",
        ).grid(row=0, column=1, padx=4, pady=(10, 6), sticky="ew")
        ctk.CTkButton(parent, text="Chọn File...", width=120, command=self._browse_merge_file).grid(
            row=0, column=2, padx=(6, 10), pady=(10, 6)
        )

        # Row 1: Inspection details card
        inspect_card = ctk.CTkFrame(parent, corner_radius=8)
        inspect_card.grid(row=1, column=0, columnspan=3, padx=10, pady=6, sticky="ew")
        inspect_card.grid_columnconfigure(0, weight=1)

        self.merge_info_label = ctk.CTkLabel(
            inspect_card,
            text="Chưa chọn file .part_xxx. Hệ thống sẽ tự kiểm tra đủ phần (1..N) và file .sha256 đi kèm.",
            font=ctk.CTkFont(size=12),
            justify="left",
            anchor="w",
        )
        self.merge_info_label.grid(row=0, column=0, padx=12, pady=10, sticky="w")

        # Row 2: Output dir
        ctk.CTkLabel(parent, text="Thư mục xuất:", font=ctk.CTkFont(size=13, weight="bold")).grid(
            row=2, column=0, padx=(10, 8), pady=6, sticky="w"
        )
        ctk.CTkEntry(
            parent,
            textvariable=self.merge_output_var,
            placeholder_text="Mặc định: cùng thư mục với các file .part",
        ).grid(row=2, column=1, padx=4, pady=6, sticky="ew")
        out_btns = ctk.CTkFrame(parent, fg_color="transparent")
        out_btns.grid(row=2, column=2, padx=(6, 10), pady=6)
        ctk.CTkButton(
            out_btns, text="Chọn...", width=80, command=lambda: self._browse_output_dir(self.merge_output_var)
        ).pack(side="left", padx=(0, 4))
        ctk.CTkButton(
            out_btns,
            text="Cạnh .part",
            width=76,
            fg_color=("gray75", "gray28"),
            text_color=("gray10", "gray95"),
            hover_color=("gray65", "gray38"),
            command=self._reset_merge_output_dir,
        ).pack(side="left")

        # Row 3-4: Options
        ctk.CTkCheckBox(
            parent,
            text="Kiểm tra toàn vẹn SHA-256 sau khi nối (nếu có file .sha256 đi kèm)",
            variable=self.merge_verify_sha_var,
        ).grid(row=3, column=0, columnspan=3, padx=10, pady=(8, 4), sticky="w")

        ctk.CTkCheckBox(
            parent,
            text="Xóa các file .part_xxx sau khi nối (và kiểm tra SHA-256) thành công",
            variable=self.merge_delete_parts_var,
        ).grid(row=4, column=0, columnspan=3, padx=10, pady=(4, 8), sticky="w")

    def _bind_events(self) -> None:
        self.split_size_var.trace_add("write", lambda *_: self._update_split_preview())
        self.split_count_var.trace_add("write", lambda *_: self._update_split_preview())
        self.split_file_var.trace_add("write", lambda *_: self._update_split_preview())
        self.split_output_var.trace_add("write", lambda *_: self._update_split_preview())

    def _on_theme_change(self, choice: str) -> None:
        ctk.set_appearance_mode(choice)
        self._persist_settings()

    def _on_split_mode_changed(self) -> None:
        if self.split_mode_var.get() == "Theo dung lượng":
            self.split_count_sub.grid_forget()
            self.split_size_sub.grid(row=0, column=0, columnspan=3, sticky="ew")
        else:
            self.split_size_sub.grid_forget()
            self.split_count_sub.grid(row=0, column=0, columnspan=3, sticky="ew")
        self._update_split_preview()

    def _apply_split_preset(self, val: str, unit: str) -> None:
        self.split_mode_var.set("Theo dung lượng")
        self._on_split_mode_changed()
        self.split_size_var.set(val)
        self.split_unit_var.set(unit)
        self._update_split_preview()

    def _apply_folder_preset(self, val: str, unit: str) -> None:
        self.folder_size_var.set(val)
        self.folder_unit_var.set(unit)

    def _refresh_action_button_label(self) -> None:
        if self._is_running:
            return
        tab = self.tabview.get()
        if tab == self.TAB_SPLIT:
            self.start_btn.configure(text="Bắt đầu Cắt File")
        elif tab == self.TAB_FOLDER:
            self.start_btn.configure(text="Bắt đầu Nén & Chia Thư mục")
        else:
            self.start_btn.configure(text="Bắt đầu Nối File")

    def _browse_split_file(self) -> None:
        path = filedialog.askopenfilename(
            title="Chọn file cần cắt",
            filetypes=[("Tất cả tệp tin", "*.*"), ("Tệp nén", "*.zip *.7z *.rar *.tar *.gz")],
        )
        if not path:
            return
        self.split_file_var.set(path)
        self._update_split_preview()

    def _reset_split_output_dir(self) -> None:
        self.split_output_var.set("")
        self._update_split_preview()

    def _browse_source_folder(self) -> None:
        folder = filedialog.askdirectory(title="Chọn thư mục cần nén và chia nhỏ")
        if not folder:
            return
        self.folder_src_var.set(folder)
        self._start_folder_scan(folder)

    def _start_folder_scan(self, folder: str) -> None:
        if self._scan_cancel_event is not None:
            self._scan_cancel_event.set()
        cancel_ev = threading.Event()
        self._scan_cancel_event = cancel_ev
        self._folder_scan = None
        self.folder_info_label.configure(
            text="Đang quét dung lượng thư mục...", text_color=("gray35", "gray72")
        )

        def _worker() -> None:
            try:
                res = core.scan_folder(
                    folder,
                    cancel_event=cancel_ev,
                    progress_cb=lambda p: self.after(
                        0, lambda msg=p.message: self.folder_info_label.configure(text=msg)
                    ),
                )
                if cancel_ev.is_set():
                    return

                def _done() -> None:
                    self._folder_scan = res
                    info_text = (
                        f"Tổng: {res.file_count:,} file, {len(res.empty_dirs)} thư mục rỗng  |  "
                        f"Dung lượng gốc: {core.format_bytes(res.total_bytes)}"
                    )
                    self.folder_info_label.configure(
                        text=info_text, text_color=("#1e8449", "#58d68d")
                    )

                self.after(0, _done)
            except core.OperationCancelled:
                pass
            except Exception as exc:
                self.after(
                    0,
                    lambda e=exc: self.folder_info_label.configure(
                        text=f"Lỗi quét thư mục: {e}", text_color=("#c0392b", "#ec7063")
                    ),
                )

        threading.Thread(target=_worker, daemon=True).start()

    def _browse_merge_file(self) -> None:
        path = filedialog.askopenfilename(
            title="Chọn 1 file .part_xxx bất kỳ trong bộ cần nối",
            filetypes=[("Tệp phần cắt (.part_*)", "*.part_*"), ("Tất cả tệp tin", "*.*")],
        )
        if not path:
            return
        self.merge_file_var.set(path)
        self._inspect_merge_path(path)

    def _reset_merge_output_dir(self) -> None:
        self.merge_output_var.set("")

    def _browse_output_dir(self, target_var: tk.StringVar) -> None:
        initial = target_var.get().strip() or None
        folder = filedialog.askdirectory(title="Chọn thư mục xuất kết quả", initialdir=initial)
        if folder:
            target_var.set(folder)

    def _update_split_preview(self) -> None:
        src = self.split_file_var.get().strip()
        if not src or not os.path.isfile(core.win_long_path(src)):
            self.split_info_label.configure(
                text="Chưa chọn file nguồn hợp lệ.", text_color=("gray35", "gray72")
            )
            return

        try:
            fsize = os.path.getsize(core.win_long_path(src))
        except OSError:
            return

        out_dir = self.split_output_var.get().strip() or os.path.dirname(src)
        try:
            free_str = core.format_bytes(core.get_free_disk_bytes(out_dir))
        except Exception:
            free_str = "?"

        est_text = ""
        if self.split_mode_var.get() == "Theo dung lượng":
            try:
                part_bytes = _parse_size_to_bytes(self.split_size_var.get(), self.split_unit_var.get())
                parts = max(1, math.ceil(fsize / part_bytes)) if fsize > 0 else 0
                est_text = f"Dự kiến: {parts:,} phần"
            except Exception:
                est_text = "Dung lượng nhập chưa hợp lệ"
        else:
            try:
                cnt = int(self.split_count_var.get().strip())
                if cnt > 0:
                    each = fsize / cnt
                    est_text = f"Dự kiến: {cnt:,} phần (~{core.format_bytes(each)}/phần)"
                else:
                    est_text = "Số phần phải > 0"
            except Exception:
                est_text = "Số phần chưa hợp lệ"

        self.split_info_label.configure(
            text=f"Kích thước: {core.format_bytes(fsize)} ({fsize:,} B)  |  {est_text}  |  Ổ đích còn trống: {free_str}",
            text_color=("#1f618d", "#5dade2"),
        )

    def _inspect_merge_path(self, path: str) -> None:
        try:
            insp = core.inspect_merge_target(path)
            self._merge_inspection = insp
        except Exception as exc:
            self._merge_inspection = None
            self.merge_info_label.configure(
                text=f"Lỗi phân tích file: {exc}", text_color=("#c0392b", "#ec7063")
            )
            return

        if not insp.part_files:
            self.merge_info_label.configure(
                text="Không tìm thấy file .part_xxx nào khớp trong thư mục.",
                text_color=("#c0392b", "#ec7063"),
            )
            return

        sha_txt = (
            f"Có file kiểm tra: {os.path.basename(insp.sha256_path)}"
            if insp.sha256_path
            else "Không có file .sha256 đi kèm"
        )
        first_n, last_n = insp.part_numbers[0], insp.part_numbers[-1]
        summary = (
            f"File đích: {insp.base_name}\n"
            f"Tìm thấy: {len(insp.part_files)} phần ({first_n} → {last_n})  |  "
            f"Tổng dung lượng: {core.format_bytes(insp.total_bytes)}  |  {sha_txt}"
        )

        if insp.missing_numbers:
            miss = ", ".join(str(n) for n in insp.missing_numbers[:10])
            self.merge_info_label.configure(
                text=summary + f"\n[CẢNH BÁO] Thiếu các phần: {miss} — không thể nối an toàn!",
                text_color=("#c0392b", "#ec7063"),
            )
        elif insp.duplicate_numbers:
            dup = ", ".join(str(n) for n in insp.duplicate_numbers)
            self.merge_info_label.configure(
                text=summary + f"\n[CẢNH BÁO] Trùng số thứ tự phần: {dup}!",
                text_color=("#c0392b", "#ec7063"),
            )
        else:
            self.merge_info_label.configure(
                text=summary + "\nTrạng thái: Đủ phần liên tục, sẵn sàng nối.",
                text_color=("#1e8449", "#58d68d"),
            )

    def _append_log(self, msg: str) -> None:
        self.log_box.configure(state="normal")
        self.log_box.insert("end", f"{msg}\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _clear_log(self) -> None:
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

    def _set_running_state(self, running: bool) -> None:
        self._is_running = running
        if running:
            self.start_btn.configure(state="disabled")
            self.cancel_btn.configure(state="normal")
        else:
            self.start_btn.configure(state="normal")
            self.cancel_btn.configure(state="disabled")
            self._refresh_action_button_label()

    def _on_progress_ui(self, info: core.ProgressInfo) -> None:
        self.progress_bar.set(info.fraction)
        pct = info.fraction * 100.0
        speed_str = f"{core.format_bytes(info.speed_bps)}/s" if info.speed_bps > 0 else "--"
        eta_str = core.format_duration(info.eta_seconds)
        self.status_label.configure(text=info.message or "Đang xử lý...")
        self.metrics_label.configure(
            text=(
                f"{pct:.1f}%  |  {core.format_bytes(info.processed_bytes)} / "
                f"{core.format_bytes(info.total_bytes)}  |  Tốc độ: {speed_str}  |  Còn lại: {eta_str}"
            )
        )

    def _on_start_clicked(self) -> None:
        if self._is_running:
            return

        tab = self.tabview.get()
        if tab == self.TAB_SPLIT:
            self._run_split_task()
        elif tab == self.TAB_FOLDER:
            self._run_folder_task()
        else:
            self._run_merge_task()

    def _launch_worker(self, target_fn, out_dir_for_open: str) -> None:
        self._cancel_event = threading.Event()
        self._last_output_dir = out_dir_for_open
        self._persist_settings()
        self._set_running_state(True)
        self.progress_bar.set(0)
        self.status_label.configure(text="Đang chuẩn bị...")

        def _wrapped() -> None:
            try:
                summary_msg = target_fn(self._cancel_event)

                def _ok() -> None:
                    self._set_running_state(False)
                    self.progress_bar.set(1.0)
                    self.status_label.configure(text="Hoàn tất!")
                    messagebox.showinfo("Thành công", summary_msg)

                self.after(0, _ok)
            except core.OperationCancelled:
                def _cancelled() -> None:
                    self._set_running_state(False)
                    self.progress_bar.set(0)
                    self.status_label.configure(text="Đã hủy tác vụ và dọn sạch file dở dang.")
                    self._append_log("[HỦY] Tác vụ đã bị hủy bởi người dùng.")

                self.after(0, _cancelled)
            except Exception as exc:
                def _err(e=exc) -> None:
                    self._set_running_state(False)
                    self.status_label.configure(text="Có lỗi xảy ra.")
                    self._append_log(f"[LỖI] {e}")
                    messagebox.showerror("Lỗi", str(e))

                self.after(0, _err)

        self._worker_thread = threading.Thread(target=_wrapped, daemon=True)
        self._worker_thread.start()

    def _run_split_task(self) -> None:
        src = self.split_file_var.get().strip()
        if not src or not os.path.isfile(core.win_long_path(src)):
            messagebox.showerror("Lỗi", "Vui lòng chọn file nguồn hợp lệ.")
            return

        out_dir = self.split_output_var.get().strip() or os.path.dirname(src)
        create_sha = self.split_sha_var.get()

        if self.split_mode_var.get() == "Theo dung lượng":
            try:
                part_bytes = _parse_size_to_bytes(self.split_size_var.get(), self.split_unit_var.get())
            except ValueError as exc:
                messagebox.showerror("Lỗi nhập liệu", str(exc))
                return
            mode = "size"
            part_count = None
        else:
            try:
                part_count = int(self.split_count_var.get().strip())
                if part_count <= 0:
                    raise ValueError
            except ValueError:
                messagebox.showerror("Lỗi nhập liệu", "Số phần phải là số nguyên dương.")
                return
            mode = "count"
            part_bytes = None

        def _job(cancel_ev: threading.Event) -> str:
            res = core.split_file(
                file_path=src,
                output_dir=out_dir,
                mode=mode,
                part_size_bytes=part_bytes,
                part_count=part_count,
                create_sha256=create_sha,
                cancel_event=cancel_ev,
                progress_cb=lambda p: self.after(0, lambda info=p: self._on_progress_ui(info)),
                log_cb=lambda m: self.after(0, lambda msg=m: self._append_log(msg)),
            )
            return (
                f"Đã cắt thành công {len(res.part_paths)} phần!\n"
                f"Dung lượng gốc: {core.format_bytes(res.total_bytes)}\n"
                f"Thư mục xuất: {res.output_dir}"
            )

        self._launch_worker(_job, out_dir)

    def _run_folder_task(self) -> None:
        src_folder = self.folder_src_var.get().strip()
        if not src_folder or not os.path.isdir(core.win_long_path(src_folder)):
            messagebox.showerror("Lỗi", "Vui lòng chọn thư mục nguồn hợp lệ.")
            return

        try:
            max_bytes = _parse_size_to_bytes(self.folder_size_var.get(), self.folder_unit_var.get())
        except ValueError as exc:
            messagebox.showerror("Lỗi nhập liệu", str(exc))
            return

        folder_name = os.path.basename(os.path.normpath(src_folder)) or "archive"
        parent_dir = os.path.dirname(os.path.normpath(src_folder))
        default_out = os.path.join(parent_dir, f"{folder_name}_packed") if parent_dir else src_folder
        out_dir = self.folder_output_var.get().strip() or default_out

        mode = self.folder_mode_var.get()
        comp_type, comp_level = COMPRESSION_OPTIONS[self.folder_comp_var.get()]
        create_sha = self.folder_sha_var.get()
        cached_scan = (
            self._folder_scan
            if self._folder_scan and os.path.abspath(self._folder_scan.folder_path) == os.path.abspath(src_folder)
            else None
        )

        def _job(cancel_ev: threading.Event) -> str:
            prog_cb = lambda p: self.after(0, lambda info=p: self._on_progress_ui(info))
            log_cb = lambda m: self.after(0, lambda msg=m: self._append_log(msg))

            if mode == "independent_zips":
                res = core.pack_folder_independent_zips(
                    folder_path=src_folder,
                    output_dir=out_dir,
                    max_part_bytes=max_bytes,
                    compression=comp_type,
                    compresslevel=comp_level,
                    create_sha256=create_sha,
                    scan_result=cached_scan,
                    cancel_event=cancel_ev,
                    progress_cb=prog_cb,
                    log_cb=log_cb,
                )
                extra = (
                    f"\nFile quá khổ được tự động cắt .part: {len(res.oversized_split_files)}"
                    if res.oversized_split_files
                    else ""
                )
                return (
                    f"Hoàn tất nén thư mục thành {len(res.archive_paths)} file .zip độc lập!{extra}\n"
                    f"Tổng dung lượng xuất: {core.format_bytes(res.total_output_bytes)}\n"
                    f"Thư mục xuất: {res.output_dir}"
                )
            else:
                res = core.pack_folder_single_zip_split(
                    folder_path=src_folder,
                    output_dir=out_dir,
                    max_part_bytes=max_bytes,
                    compression=comp_type,
                    compresslevel=comp_level,
                    create_sha256=create_sha,
                    scan_result=cached_scan,
                    cancel_event=cancel_ev,
                    progress_cb=prog_cb,
                    log_cb=log_cb,
                )
                return (
                    f"Hoàn tất nén gộp & cắt thành {len(res.archive_paths)} phần .zip.part_xxx!\n"
                    f"Tổng dung lượng xuất: {core.format_bytes(res.total_output_bytes)}\n"
                    f"Thư mục xuất: {res.output_dir}"
                )

        self._launch_worker(_job, out_dir)

    def _run_merge_task(self) -> None:
        selected = self.merge_file_var.get().strip()
        if not selected:
            messagebox.showerror("Lỗi", "Vui lòng chọn 1 file .part_xxx để nối.")
            return

        # Re-inspect ngay trước khi chạy để đảm bảo trạng thái mới nhất trên ổ đĩa
        self._inspect_merge_path(selected)
        insp = self._merge_inspection
        if insp is None or not insp.part_files:
            messagebox.showerror("Lỗi", "Không tìm thấy các file .part_xxx hợp lệ.")
            return
        if not insp.is_valid:
            messagebox.showerror("Thiếu hoặc trùng phần", self.merge_info_label.cget("text"))
            return

        out_dir = self.merge_output_var.get().strip() or insp.source_dir
        verify_sha = self.merge_verify_sha_var.get()
        delete_parts = self.merge_delete_parts_var.get()

        def _job(cancel_ev: threading.Event) -> str:
            res = core.merge_parts(
                inspection=insp,
                output_dir=out_dir,
                verify_sha256=verify_sha,
                delete_parts=delete_parts,
                cancel_event=cancel_ev,
                progress_cb=lambda p: self.after(0, lambda info=p: self._on_progress_ui(info)),
                log_cb=lambda m: self.after(0, lambda msg=m: self._append_log(msg)),
            )
            self.after(0, lambda: self._inspect_merge_path(selected))
            sha_note = (
                "\nSHA-256: Đã xác minh KHỚP 100%."
                if res.sha256_verified is True
                else f"\nSHA-256 thực tế: {res.actual_sha256[:20]}..."
            )
            del_note = f"\nĐã xóa {res.parts_deleted} file .part." if res.parts_deleted else ""
            return (
                f"Đã nối thành công {res.parts_merged} phần thành:\n{res.output_path}\n"
                f"Kích thước: {core.format_bytes(res.total_bytes)}{sha_note}{del_note}"
            )

        self._launch_worker(_job, out_dir)

    def _on_cancel_clicked(self) -> None:
        if self._is_running and self._cancel_event is not None:
            self._cancel_event.set()
            self.cancel_btn.configure(state="disabled")
            self.status_label.configure(text="Đang hủy tác vụ và dọn file dở dang...")

    def _on_open_output_clicked(self) -> None:
        if self._last_output_dir and os.path.isdir(self._last_output_dir):
            _open_in_explorer(self._last_output_dir)
            return
        tab = self.tabview.get()
        if tab == self.TAB_SPLIT:
            target = self.split_output_var.get().strip() or os.path.dirname(
                self.split_file_var.get().strip()
            )
        elif tab == self.TAB_FOLDER:
            target = self.folder_output_var.get().strip()
            if not target:
                src_f = self.folder_src_var.get().strip()
                if src_f:
                    fname = os.path.basename(os.path.normpath(src_f)) or "archive"
                    parent_d = os.path.dirname(os.path.normpath(src_f))
                    target = os.path.join(parent_d, f"{fname}_packed") if parent_d else src_f
        else:
            target = self.merge_output_var.get().strip() or os.path.dirname(
                self.merge_file_var.get().strip()
            )
        _open_in_explorer(target)

    def _persist_settings(self) -> None:
        try:
            geom = self.geometry()
        except Exception:
            geom = "960x760"
        data = {
            "appearance_mode": self.theme_menu.get(),
            "window_geometry": geom,
            "last_split_output": self.split_output_var.get().strip(),
            "last_folder_output": self.folder_output_var.get().strip(),
            "last_merge_output": self.merge_output_var.get().strip(),
            "split_size_value": self.split_size_var.get().strip(),
            "split_size_unit": self.split_unit_var.get(),
            "split_sha256": self.split_sha_var.get(),
            "folder_mode": self.folder_mode_var.get(),
            "folder_size_value": self.folder_size_var.get().strip(),
            "folder_size_unit": self.folder_unit_var.get(),
            "folder_compression": self.folder_comp_var.get(),
            "folder_sha256": self.folder_sha_var.get(),
            "verify_sha256": self.merge_verify_sha_var.get(),
            "delete_parts_after_merge": self.merge_delete_parts_var.get(),
        }
        _save_settings(data)

    def _on_close(self) -> None:
        if self._is_running:
            if not messagebox.askyesno(
                "Đang xử lý",
                "Đang có tác vụ chạy nền. Bạn có chắc muốn hủy và thoát ứng dụng?",
            ):
                return
            if self._cancel_event is not None:
                self._cancel_event.set()
        if self._scan_cancel_event is not None:
            self._scan_cancel_event.set()
        self._persist_settings()
        try:
            self.quit()
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass


def main():
    app = SplitFileApp()
    try:
        app.mainloop()
    except KeyboardInterrupt:
        app._on_close()
    finally:
        try:
            if app.winfo_exists():
                app.destroy()
        except Exception:
            pass
    sys.exit(0)


if __name__ == "__main__":
    main()
