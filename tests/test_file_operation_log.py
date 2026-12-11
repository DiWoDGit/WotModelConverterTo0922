import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.file_operation_log import configure_file_logger, install_path_audit


class PathAuditTests(unittest.TestCase):
    def test_create_and_overwrite_are_logged_with_hashes(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            output = root / "output"
            logs = root / "errors" / "convert.log"
            output.mkdir()
            logger = configure_file_logger(logs, "test-file-audit")

            restore = install_path_audit(logger, [output])
            try:
                target = output / "vehicles" / "test" / "Hull.model"
                target.parent.mkdir(parents=True)
                target.write_bytes(b"first")
                target.write_bytes(b"second")
                target.replace(target.with_name("Hull-renamed.model"))
            finally:
                restore()
                for handler in list(logger.handlers):
                    handler.flush()
                    handler.close()
                    logger.removeHandler(handler)

            content = logs.read_text(encoding="utf-8")
            self.assertIn("FILE_WRITE action=create", content)
            self.assertIn("FILE_WRITE action=overwrite", content)
            self.assertIn("FILE_REPLACE action=create", content)
            self.assertIn("sha256=", content)


if __name__ == "__main__":
    unittest.main()
