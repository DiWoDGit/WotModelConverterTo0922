from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from modules import conversion


class ParallelConversionTests(unittest.TestCase):
    def test_engine_closes_conversion_log_and_restores_console_after_exception(self):
        with tempfile.TemporaryDirectory() as temporary:
            log_path = Path(temporary) / "conversion.log"
            output_dir = Path(temporary) / "converted"
            original_stdout = sys.stdout
            original_stderr = sys.stderr
            logger = logging.getLogger("wot-convert")

            with self.assertRaisesRegex(ValueError, "only package files"):
                conversion.conversion_engine.main(
                    model_ids=["A01_TestTank"],
                    output_dir=output_dir,
                    package_files=None,
                    log_path=log_path,
                    audit_output=False,
                )

            self.assertEqual(logger.handlers, [])
            self.assertIs(sys.stdout, original_stdout)
            self.assertIs(sys.stderr, original_stderr)
            self.assertIn("CONVERT_START", log_path.read_text(encoding="utf-8"))
            log_path.unlink()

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

    def test_matching_sha_manifest_skips_existing_converted_archive(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            extracted = root / "Extracted"
            converted = root / "Converted"
            source = extracted / "A01_Tank"
            source.mkdir(parents=True)
            converted.mkdir()
            (source / "sha.json").write_text("{}", encoding="utf-8")
            output_archive = converted / "A01_Tank.zip"
            output_archive.write_bytes(b"existing converted data")
            metadata = {"nation": "usa"}

            with (
                patch(
                    "modules.conversion.read_json",
                    return_value={"files": {"vehicle.xml": "source-hash"}, "metadata": metadata},
                ),
                patch(
                    "modules.conversion._digest_from_hashes",
                    return_value="matching-source-digest",
                ),
                patch(
                    "modules.conversion._read_zip_manifest",
                    return_value={
                        "sha256": "matching-source-digest",
                        "metadata": metadata,
                    },
                ),
                patch(
                    "modules.conversion.shutil.copytree",
                    side_effect=AssertionError("unchanged source folders must not be copied"),
                ) as copytree,
                patch(
                    "modules.conversion._materialize_shared_textures",
                    side_effect=AssertionError("unchanged source folders need no texture staging"),
                ) as materialize,
                patch.object(conversion.conversion_engine, "main") as engine_main,
            ):
                result = conversion._convert_one_vehicle(
                    str(extracted), str(converted), "A01_Tank", False
                )

            engine_main.assert_not_called()
            copytree.assert_not_called()
            materialize.assert_not_called()
            self.assertEqual(result["status"], "unchanged")
            self.assertEqual(output_archive.read_bytes(), b"existing converted data")


    def test_explicit_model_ids_skip_the_full_input_csv_selection(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            extracted = root / "Extracted"
            converted = root / "Converted"
            extracted.mkdir()
            input_csv = root / "input.csv"  # Deliberately absent.
            requested = ["A01_Tank", "A01_Tank.xml", "B02_Tank"]

            def unchanged(_extracted, _converted, model_id, _force):
                return {"model_id": model_id, "status": "unchanged"}

            with patch(
                "modules.conversion._convert_one_vehicle",
                side_effect=unchanged,
            ) as worker:
                summary = conversion.convert_all(
                    extracted_dir=extracted,
                    converted_dir=converted,
                    input_csv=input_csv,
                    workers=1,
                    model_ids=requested,
                )

            self.assertEqual(summary["requested"], 2)
            self.assertEqual(summary["unchanged"], 2)
            self.assertEqual(
                [call.args[2] for call in worker.call_args_list],
                ["A01_Tank", "B02_Tank"],
            )

    def test_failed_conversion_keeps_previous_archive_and_does_not_publish_partial_xml(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            extracted = root / "Extracted"
            source = extracted / "R11_MS-1"
            source.mkdir(parents=True)
            (source / "vehicle.xml").write_text("<root />", encoding="utf-8")
            (source / "list.xml").write_text("<root />", encoding="utf-8")
            (source / "sha.json").write_text(
                json.dumps({
                    "files": {"vehicle.xml": "source-hash"},
                    "metadata": {"nation": "ussr"},
                }),
                encoding="utf-8",
            )
            converted = root / "Converted"
            converted.mkdir()
            previous_archive = converted / "R11_MS-1.zip"
            previous_archive.write_bytes(b"previous-good-archive")

            def failed_engine(**kwargs):
                output_dir = kwargs["output_dir"]
                vehicle = (
                    output_dir / "scripts" / "item_defs" / "vehicles" / "ussr"
                    / "R11_MS-1.xml"
                )
                vehicle.parent.mkdir(parents=True)
                vehicle.write_text(
                    "<root><turrets0><T-18_mod>shared</T-18_mod></turrets0></root>",
                    encoding="utf-8",
                )
                kwargs["report_path"].write_text(
                    json.dumps({
                        "vehicles": [{
                            "model_id": "R11_MS-1",
                            "status": "failed",
                            "errors": [{
                                "resource": "component_catalogue",
                                "error": "unresolved shared turrets reference",
                            }],
                        }]
                    }),
                    encoding="utf-8",
                )
                return 1

            with patch.object(conversion.conversion_engine, "main", side_effect=failed_engine):
                result = conversion._convert_one_vehicle(
                    str(extracted), str(converted), "R11_MS-1", True
                )

            self.assertEqual(result["status"], "partial")
            self.assertEqual(previous_archive.read_bytes(), b"previous-good-archive")
            self.assertTrue((converted / "_reports" / "R11_MS-1.json").is_file())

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
            preserved_output = marker.read_text(encoding="utf-8")

        self.assertEqual(summary["requested"], 2)
        self.assertEqual(summary["converted"], 0)
        self.assertEqual(summary["missing"], ["A01_Missing_A", "B02_Missing_B"])
        self.assertEqual(summary["failed"], [])
        self.assertEqual(preserved_output, "do not delete")


if __name__ == "__main__":
    unittest.main()
