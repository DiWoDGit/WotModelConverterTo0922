from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from modules import conversion


class ParallelConversionTests(unittest.TestCase):
    def test_worker_count_uses_conservative_default(self):
        with (
            patch.dict(os.environ, {"WOT_CONVERT_WORKERS": ""}),
            patch("modules.conversion.os.cpu_count", return_value=12),
        ):
            self.assertEqual(conversion._conversion_worker_count(None, 1000), 4)

    def test_worker_count_can_be_configured(self):
        with patch.dict(os.environ, {"WOT_CONVERT_WORKERS": "7"}):
            self.assertEqual(conversion._conversion_worker_count(None, 1000), 7)
        self.assertEqual(conversion._conversion_worker_count(2, 1000), 2)
        self.assertEqual(conversion._conversion_worker_count(99, 1000), 16)

    def test_single_vehicle_does_not_start_extra_processes(self):
        self.assertEqual(conversion._conversion_worker_count(None, 1), 1)

    def test_parallel_convert_all_collects_missing_ids(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            extracted = root / "Extracted"
            converted = root / "Converted"
            extracted.mkdir()
            input_csv = root / "input.csv"
            input_csv.write_text(
                "model_id\nA01_Missing_A\nB02_Missing_B\n",
                encoding="utf-8",
            )
            converted.mkdir()
            marker = converted / "keep-existing-output.txt"
            marker.write_text("do not delete", encoding="utf-8")

            summary = conversion.convert_all(
                extracted_dir=extracted,
                converted_dir=converted,
                input_csv=input_csv,
                workers=2,
            )

        self.assertEqual(summary["requested"], 2)
        self.assertEqual(summary["converted"], 0)
        self.assertEqual(summary["missing"], ["A01_Missing_A", "B02_Missing_B"])
        self.assertEqual(summary["failed"], [])
        self.assertEqual(marker.read_text(encoding="utf-8"), "do not delete")


if __name__ == "__main__":
    unittest.main()
