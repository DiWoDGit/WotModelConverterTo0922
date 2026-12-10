import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import run_legacy_convert


class RunLegacyConvertCliTests(unittest.TestCase):
    def test_explicit_model_ids_can_be_passed_repeatedly(self):
        args = run_legacy_convert._parse_args([
            "--model-id", "Ch22_113_Beijing_Opera",
            "--model-id", "R144_K_91",
        ])

        self.assertEqual(
            args.model_ids,
            ["Ch22_113_Beijing_Opera", "R144_K_91"],
        )

    def test_input_csv_remains_the_default_selection(self):
        args = run_legacy_convert._parse_args([])

        self.assertIsNone(args.model_ids)


if __name__ == "__main__":
    unittest.main()
