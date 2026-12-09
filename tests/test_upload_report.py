import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import upload_report


class UploadReportTests(unittest.TestCase):
    def test_clean_errors_retains_log_files_and_removes_other_files(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "errors"
            (root / "nested").mkdir(parents=True)
            (root / "convert.log").write_text("convert", encoding="utf-8")
            (root / "nested" / "merge.log").write_text("merge", encoding="utf-8")
            (root / "old.txt").write_text("old report", encoding="utf-8")
            (root / "nested" / "old.json").write_text("{}", encoding="utf-8")

            previous = upload_report.ERRORS_DIR
            upload_report.ERRORS_DIR = root
            try:
                upload_report.clean_errors_directory()
            finally:
                upload_report.ERRORS_DIR = previous

            self.assertEqual((root / "convert.log").read_text(encoding="utf-8"), "convert")
            self.assertEqual((root / "nested" / "merge.log").read_text(encoding="utf-8"), "merge")
            self.assertFalse((root / "old.txt").exists())
            self.assertFalse((root / "nested" / "old.json").exists())

    def test_rename_log_files_to_txt_recursively(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "nested").mkdir()
            (root / "visible-client.log").write_text("client", encoding="utf-8")
            (root / "nested" / "merge.LOG").write_text("merge", encoding="utf-8")
            (root / "keep.txt").write_text("report", encoding="utf-8")

            renamed = upload_report.rename_log_files_to_txt(root)

            self.assertEqual(renamed, 2)
            self.assertEqual((root / "visible-client.txt").read_text(encoding="utf-8"), "client")
            self.assertEqual((root / "nested" / "merge.txt").read_text(encoding="utf-8"), "merge")
            self.assertTrue((root / "keep.txt").is_file())
            self.assertFalse((root / "visible-client.log").exists())
            self.assertFalse((root / "nested" / "merge.LOG").exists())

    def test_rename_log_files_to_txt_silently_overwrites_existing_txt(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "merge.log"
            target = root / "merge.txt"
            source.write_text("new log", encoding="utf-8")
            target.write_text("old report", encoding="utf-8")

            renamed = upload_report.rename_log_files_to_txt(root)

            self.assertEqual(renamed, 1)
            self.assertFalse(source.exists())
            self.assertEqual(target.read_text(encoding="utf-8"), "new log")

    def test_extract_zip_extracts_nested_archives_and_overwrites_conflicts(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            archive_path = root / "report.zip"
            errors = root / "errors"
            errors.mkdir()
            (errors / "same.txt").write_text("old local file", encoding="utf-8")

            nested_bytes = b"nested archive bytes"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("same.txt", "zip replacement")
                archive.writestr("nested/archive.zip", nested_bytes)
                archive.writestr("logs/visible-client.log", "client log")
                archive.writestr("same.txt", "last duplicate wins")

            previous = upload_report.ERRORS_DIR
            upload_report.ERRORS_DIR = errors
            try:
                upload_report.extract_zip(archive_path)
            finally:
                upload_report.ERRORS_DIR = previous

            self.assertEqual((errors / "same.txt").read_text(encoding="utf-8"), "last duplicate wins")
            self.assertEqual((errors / "nested" / "archive.zip").read_bytes(), nested_bytes)
            self.assertEqual((errors / "logs" / "visible-client.log").read_text(encoding="utf-8"), "client log")

    def test_extract_zip_keeps_logs_until_recursive_rename_step(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            archive_path = root / "client-report.zip"
            errors = root / "errors"
            errors.mkdir()
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("logs/visible-client.log", "client log")
                archive.writestr("logs/hidden-worker.LOG", "worker log")
                archive.writestr("environment.txt", "environment")
                archive.writestr("nested/archive.zip", b"nested zip")

            previous = upload_report.ERRORS_DIR
            upload_report.ERRORS_DIR = errors
            try:
                upload_report.extract_zip(archive_path)
                self.assertEqual(
                    (errors / "logs" / "visible-client.log").read_text(encoding="utf-8"),
                    "client log",
                )
                renamed = upload_report.rename_log_files_to_txt(errors)
            finally:
                upload_report.ERRORS_DIR = previous

            self.assertEqual(renamed, 2)
            self.assertEqual((errors / "logs" / "visible-client.txt").read_text(encoding="utf-8"), "client log")
            self.assertEqual((errors / "logs" / "hidden-worker.txt").read_text(encoding="utf-8"), "worker log")
            self.assertFalse((errors / "logs" / "visible-client.log").exists())
            self.assertTrue((errors / "environment.txt").is_file())
            self.assertEqual((errors / "nested" / "archive.zip").read_bytes(), b"nested zip")


if __name__ == "__main__":
    unittest.main()
