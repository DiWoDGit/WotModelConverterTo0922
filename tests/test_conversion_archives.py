from __future__ import annotations

import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from modules import conversion


class ConversionArchiveRegressionTests(unittest.TestCase):
    def _write_extracted_archive(
        self, path: Path, metadata: dict, model_resources: dict[str, bytes] | None = None
    ) -> None:
        model_resources = model_resources or {}
        hashes = {name: "source-hash" for name in model_resources}
        if not hashes:
            hashes = {"vehicle.xml": "source-hash"}
        manifest = {"files": hashes, "metadata": metadata}
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("sha.json", json.dumps(manifest))
            for name, payload in model_resources.items():
                archive.writestr(name, payload)

    def test_synthetic_package_roots_flat_model_branches_by_metadata_nation(self):
        cases = (
            ("F01_TestTank", "france"),
            ("Un01_TestTank", "czech"),
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for model_id, nation in cases:
                source = root / model_id
                resource = source / "model" / "normal" / "lod0" / "Hull.model"
                resource.parent.mkdir(parents=True)
                resource.write_bytes(b"synthetic model")
                package = root / f"{model_id}.zip"

                conversion._write_synthetic_package(
                    source, package, model_id, {"nation": nation}
                )

                expected = (
                    f"vehicles/{nation}/{model_id}/normal/lod0/Hull.model"
                )
                with zipfile.ZipFile(package) as archive:
                    self.assertIn(expected, archive.namelist())

                groups = conversion.conversion_engine.models.index_group_resources_from_package_files(
                    [package], {model_id.casefold()}
                )
                self.assertEqual(len(groups), 1)
                group = next(iter(groups.values()))
                self.assertIn("normal/lod0/hull.model", group["resource_refs"])

    def test_vehicle_without_model_does_not_abort_later_conversions(self):
        no_model_message = (
            "В pkg нового клиента не найдены деревья ресурсов или XML-описания "
            "машин из input.csv."
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            extracted = root / "Extracted"
            converted = root / "Converted"
            extracted.mkdir()
            converted.mkdir()
            self._write_extracted_archive(
                extracted / "A01_NoModel.zip", {"nation": "usa"}
            )
            self._write_extracted_archive(
                extracted / "F01_Convertible.zip",
                {"nation": "france"},
                {"model/normal/lod0/Hull.model": b"synthetic model"},
            )
            input_csv = root / "input.csv"
            input_csv.write_text(
                "model_id\nA01_NoModel\nF01_Convertible\n",
                encoding="utf-8",
            )

            def fake_engine_main(**kwargs):
                model_id = kwargs["model_ids"][0]
                if model_id == "A01_NoModel":
                    raise SystemExit(no_model_message)
                with zipfile.ZipFile(kwargs["package_files"][0]) as archive:
                    self.assertIn(
                        "vehicles/france/F01_Convertible/normal/lod0/Hull.model",
                        archive.namelist(),
                    )
                kwargs["output_dir"].mkdir(parents=True, exist_ok=True)
                return 0

            with patch.object(
                conversion.conversion_engine, "main", side_effect=fake_engine_main
            ):
                summary = conversion.convert_all(
                    extracted_dir=extracted,
                    converted_dir=converted,
                    input_csv=input_csv,
                    workers=1,
                    force=True,
                )

            self.assertEqual(summary["requested"], 2)
            self.assertEqual(summary["converted"], 1)
            self.assertEqual(summary["no_model"], [{
                "model_id": "A01_NoModel",
                "reason": no_model_message,
            }])
            self.assertEqual(summary["failed"], [])
            self.assertTrue((converted / "F01_Convertible.zip").is_file())


if __name__ == "__main__":
    unittest.main()
