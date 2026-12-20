from __future__ import annotations

import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import backup_control_files as bcf


class TestBackupControlFiles(unittest.TestCase):
    def test_backup_includes_control_files_and_excludes_data_cache_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "IntramartForTB"
            proj.mkdir(parents=True)
            (proj / "docs").mkdir()
            (proj / "tests").mkdir()
            (proj / "output_export").mkdir()
            (proj / "__pycache__").mkdir()
            (proj / "backup").mkdir()

            (proj / "offline_lookup_app.py").write_text("print('app')\n", encoding="utf-8")
            (proj / "run_offline_lookup.bat").write_text("@echo off\n", encoding="utf-8")
            (proj / "ProjectLog.md").write_text("# Log\n", encoding="utf-8")
            (proj / "docs" / "survey.md").write_text("# Survey\n", encoding="utf-8")
            (proj / "tests" / "test_sample.py").write_text("assert True\n", encoding="utf-8")
            (proj / "config_local.json").write_text('{"read_dir": "D:/Intramart_TaiLieuChiThiSX"}', encoding="utf-8")

            # Must be excluded
            (proj / "output_export" / "big.xlsx").write_bytes(b"XLSXDATA")
            (proj / "__pycache__" / "offline_lookup_app.cpython-310.pyc").write_bytes(b"PYC")
            (proj / "backup" / "old_backup.zip").write_bytes(b"OLDZIP")
            (proj / ".env").write_text("JSESSIONID=SECRET", encoding="utf-8")
            (proj / "cookies.json").write_text('{"JSESSIONID": "SECRET"}', encoding="utf-8")
            (proj / "catalog_index.sqlite").write_bytes(b"SQLITE")
            (proj / "catalog_index.sqlite.bak").write_bytes(b"BAK")

            res = bcf.create_control_backup(project_dir=proj, label="test_snap")
            self.assertTrue(res.verified)
            self.assertTrue(res.zip_path.is_file())
            self.assertEqual(res.zip_path.parent, (proj / "backup").resolve())
            self.assertIn("_test_snap.zip", res.zip_path.name)
            self.assertEqual(res.file_count, 6)

            v = bcf.verify_backup_zip(res.zip_path)
            self.assertTrue(v["crc_ok"])
            self.assertTrue(v["manifest_sha256_ok"])

            with zipfile.ZipFile(res.zip_path, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("IntramartForTB/offline_lookup_app.py", names)
                self.assertIn("IntramartForTB/run_offline_lookup.bat", names)
                self.assertIn("IntramartForTB/docs/survey.md", names)
                self.assertIn("IntramartForTB/tests/test_sample.py", names)
                self.assertIn("IntramartForTB/backup_manifest.json", names)
                for forbidden in (
                    "output_export",
                    "__pycache__",
                    "old_backup.zip",
                    ".env",
                    "cookies.json",
                    "catalog_index.sqlite",
                ):
                    self.assertFalse(any(forbidden in n for n in names), f"Unexpected entry containing {forbidden}: {names}")
                manifest = json.loads(zf.read("IntramartForTB/backup_manifest.json").decode("utf-8"))
                self.assertEqual(manifest["file_count"], 6)


if __name__ == "__main__":
    unittest.main()
