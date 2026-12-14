from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET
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
                vehicle_config = (kwargs["output_dir"] / "scripts" / "item_defs" / "vehicles" / "france" / "F01_Convertible.xml")
                vehicle_config.parent.mkdir(parents=True, exist_ok=True)
                vehicle_config.write_text("<vehicle />", encoding="utf-8")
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



    def test_engine_resource_errors_keep_partial_vehicle_archive(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            extracted = root / "Extracted"
            converted = root / "Converted"
            extracted.mkdir()
            converted.mkdir()
            self._write_extracted_archive(
                extracted / "F01_Convertible.zip",
                {"nation": "france"},
                {"model/normal/lod0/Hull.model": b"synthetic model"},
            )

            engine_error = {
                "resource": "collision_client/Hull.havok",
                "error": "ValueError: collision source is not supported",
            }

            def fake_engine_main(**kwargs):
                engine_output = kwargs["output_dir"]
                vehicle_config = (
                    engine_output / "scripts" / "item_defs" / "vehicles"
                    / "france" / "F01_Convertible.xml"
                )
                vehicle_config.parent.mkdir(parents=True, exist_ok=True)
                vehicle_config.write_text("<vehicle />", encoding="utf-8")
                report = {
                    "summary": {"failed": 1},
                    "vehicles": [{
                        "model_id": "F01_Convertible",
                        "status": "failed",
                        "errors": [engine_error],
                        "omitted": [],
                        "warnings": [],
                        "converted": [{
                            "resource": "normal/lod0/Hull.model",
                            "kind": "repacked_legacy_bigworld_model",
                        }],
                    }],
                }
                kwargs["report_path"].write_text(
                    json.dumps(report), encoding="utf-8"
                )
                return 1

            with patch.object(
                conversion.conversion_engine, "main", side_effect=fake_engine_main
            ):
                result = conversion._convert_one_vehicle(
                    str(extracted), str(converted), "F01_Convertible", True
                )

            self.assertEqual(result["status"], "partial")
            self.assertEqual(result["error_count"], 1)
            archive_path = converted / "F01_Convertible.zip"
            self.assertTrue(archive_path.is_file())
            with zipfile.ZipFile(archive_path) as archive:
                self.assertEqual(ET.fromstring(archive.read("vehicle.xml")).tag, "vehicle")
            saved_report = json.loads(
                (converted / "_reports" / "F01_Convertible.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(saved_report["errors"], [engine_error])


    def test_missing_shared_texture_is_restored_from_exact_source_client_package(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            client_root = root / "client"
            package_root = client_root / "res" / "packages"
            package_root.mkdir(parents=True)
            package_path = package_root / "shared.pkg"

            relative = "model/vehicles/american/crash_inside/crash_inside_AM.dds"
            package_member = "vehicles/american/crash_inside/crash_inside_AM.dds"
            payload = b"exact shared DDS payload"
            digest = hashlib.sha256(payload).hexdigest()
            with zipfile.ZipFile(package_path, "w") as archive:
                archive.writestr(package_member, payload)

            extracted = root / "Extracted"
            source = root / "source"
            extracted.mkdir()
            source.mkdir()
            conversion._shared_texture_source_index.cache_clear()
            try:
                with patch.object(conversion.config, "RU_CLIENT_PATH", client_root):
                    conversion._materialize_shared_textures(
                        extracted, source, {relative: digest}, "RU"
                    )
            finally:
                conversion._shared_texture_source_index.cache_clear()

            self.assertEqual((source / relative).read_bytes(), payload)

    def test_stale_shared_archive_texture_is_recovered_by_manifest_sha256(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            client_root = root / "client"
            package_root = client_root / "res" / "packages"
            package_root.mkdir(parents=True)
            package_path = package_root / "shared.pkg"

            relative = "model/vehicles/american/crash_inside/crash_inside_AM.dds"
            package_member = "vehicles/american/crash_inside/crash_inside_AM.dds"
            payload = b"current exact shared DDS payload"
            digest = hashlib.sha256(payload).hexdigest()
            with zipfile.ZipFile(package_path, "w") as archive:
                archive.writestr(package_member, payload)

            extracted = root / "Extracted"
            source = root / "source"
            extracted.mkdir()
            source.mkdir()
            with zipfile.ZipFile(extracted / "_shared.zip", "w") as archive:
                archive.writestr(relative, b"stale shared texture")

            conversion._shared_texture_source_index.cache_clear()
            try:
                with patch.object(conversion.config, "RU_CLIENT_PATH", client_root):
                    conversion._materialize_shared_textures(
                        extracted, source, {relative: digest}, "RU"
                    )
            finally:
                conversion._shared_texture_source_index.cache_clear()

            self.assertEqual((source / relative).read_bytes(), payload)

    def test_shared_texture_source_package_must_match_manifest_sha256(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            client_root = root / "client"
            package_root = client_root / "res" / "packages"
            package_root.mkdir(parents=True)
            package_path = package_root / "shared.pkg"

            relative = "model/vehicles/american/crash_inside/crash_inside_AM.dds"
            package_member = "vehicles/american/crash_inside/crash_inside_AM.dds"
            with zipfile.ZipFile(package_path, "w") as archive:
                archive.writestr(package_member, b"wrong source texture")

            extracted = root / "Extracted"
            source = root / "source"
            extracted.mkdir()
            source.mkdir()
            expected_hash = hashlib.sha256(b"expected texture").hexdigest()

            conversion._shared_texture_source_index.cache_clear()
            try:
                with patch.object(conversion.config, "RU_CLIENT_PATH", client_root):
                    with self.assertRaisesRegex(FileNotFoundError, "SHA-256"):
                        conversion._materialize_shared_textures(
                            extracted, source, {relative: expected_hash}, "RU"
                        )
            finally:
                conversion._shared_texture_source_index.cache_clear()
            self.assertFalse((source / relative).exists())


if __name__ == "__main__":
    unittest.main()
