import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules import conversion, extractor
from modules.hashing import sha256_bytes


class LocalizationReferenceTests(unittest.TestCase):
    def test_trailing_commas_do_not_become_part_of_localization_ids(self):
        references = extractor._referenced_localization(
            [b"<root><name>## #R144_K_91:R144_K_91,</name></root>"]
        )
        self.assertEqual(references, {("R144_K_91", "R144_K_91")})

        translations = extractor._read_source_catalogs(
            references,
            {},
            {"r144_k_91": {"R144_K_91": "Object 277"}},
        )
        self.assertEqual(
            translations[("R144_K_91", "R144_K_91")],
            "Object 277",
        )


class SharedTextureTests(unittest.TestCase):
    def _write_vehicle(self, directory: Path, model_id: str, texture: bytes) -> Path:
        payloads = {
            "model/textures/common.dds": texture,
            f"model/normal/{model_id}.model": model_id.encode("utf-8"),
        }
        hashes = {name: sha256_bytes(value) for name, value in payloads.items()}
        target = directory / f"{model_id}.zip"
        extractor._write_extracted_archive(
            target,
            payloads,
            {"model_id": model_id, "client": "RU"},
            hashes,
        )
        return target

    def test_duplicate_textures_move_to_shared_archive_and_are_indexed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = self._write_vehicle(root, "A01_First", b"identical DDS bytes")
            second = self._write_vehicle(root, "A02_Second", b"identical DDS bytes")

            report = extractor.rebuild_shared_textures(root)

            shared_path = root / extractor.SHARED_TEXTURES_ARCHIVE
            index_path = root / extractor.SHARED_TEXTURES_INDEX
            self.assertTrue(shared_path.is_file())
            self.assertTrue(index_path.is_file())
            self.assertEqual(report["shared"], 1)

            with zipfile.ZipFile(shared_path, "r") as shared:
                self.assertEqual(
                    shared.read("model/textures/common.dds"),
                    b"identical DDS bytes",
                )

            for vehicle_path in (first, second):
                with zipfile.ZipFile(vehicle_path, "r") as archive:
                    self.assertNotIn("model/textures/common.dds", archive.namelist())
                    manifest = json.loads(archive.read("sha.json"))
                    self.assertEqual(
                        manifest["shared_textures"]["model/textures/common.dds"],
                        sha256_bytes(b"identical DDS bytes"),
                    )

            index = json.loads(index_path.read_text(encoding="utf-8"))
            texture = next(
                item for item in index["textures"]
                if item["path"] == "model/textures/common.dds"
            )
            self.assertTrue(texture["shared"])
            self.assertEqual(
                texture["vehicles"],
                ["A01_First", "A02_Second"],
            )

    def test_legacy_shared_artifacts_are_migrated_to_expected_names(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self._write_vehicle(root, "A01_First", b"identical DDS bytes")
            self._write_vehicle(root, "A02_Second", b"identical DDS bytes")
            extractor.rebuild_shared_textures(root)

            (root / extractor.SHARED_TEXTURES_ARCHIVE).rename(
                root / extractor.LEGACY_SHARED_TEXTURES_ARCHIVE
            )
            (root / extractor.SHARED_TEXTURES_INDEX).rename(
                root / extractor.LEGACY_SHARED_TEXTURES_INDEX
            )

            extractor.rebuild_shared_textures(root)

            self.assertTrue((root / "_shared.zip").is_file())
            self.assertTrue((root / "_sha.json").is_file())
            self.assertFalse((root / "_shared.dds.zip").exists())
            self.assertFalse((root / "_sha.dss.json").exists())
            with zipfile.ZipFile(root / "_shared.zip", "r") as shared:
                self.assertEqual(
                    shared.read("model/textures/common.dds"),
                    b"identical DDS bytes",
                )

    def test_shared_texture_returns_to_remaining_vehicle_after_deletion(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = self._write_vehicle(root, "A01_First", b"identical DDS bytes")
            second = self._write_vehicle(root, "A02_Second", b"identical DDS bytes")
            extractor.rebuild_shared_textures(root)

            second.unlink()
            report = extractor.rebuild_shared_textures(root)

            self.assertEqual(report["shared"], 0)
            with zipfile.ZipFile(first, "r") as archive:
                self.assertEqual(
                    archive.read("model/textures/common.dds"),
                    b"identical DDS bytes",
                )
                manifest = json.loads(archive.read("sha.json"))
                self.assertEqual(manifest.get("shared_textures", {}), {})

            with zipfile.ZipFile(root / extractor.SHARED_TEXTURES_ARCHIVE, "r") as shared:
                self.assertEqual(shared.namelist(), [])


    def test_incremental_builder_promotes_texture_without_full_rebuild(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = self._write_vehicle(root, "A01_First", b"identical DDS bytes")
            extractor.rebuild_shared_textures(root)

            builder = extractor.IncrementalSharedTextureBuilder(root)
            second_payloads = {
                "model/textures/common.dds": b"identical DDS bytes",
                "model/normal/A02_Second.model": b"A02_Second",
            }
            second_hashes = {
                name: sha256_bytes(payload)
                for name, payload in second_payloads.items()
            }

            with mock.patch.object(
                extractor,
                "rebuild_shared_textures",
                side_effect=AssertionError("incremental run must not rebuild all archives"),
            ):
                builder.stage_vehicle(
                    "A02_Second",
                    second_payloads,
                    {"model_id": "A02_Second", "client": "RU"},
                    second_hashes,
                )
                report = builder.finalize()

            self.assertTrue(report["incremental"])
            self.assertEqual(report["shared"], 1)
            self.assertEqual(report["rewritten"], 2)

            for vehicle_path in (first, root / "A02_Second.zip"):
                with zipfile.ZipFile(vehicle_path, "r") as archive:
                    self.assertNotIn(
                        "model/textures/common.dds", archive.namelist()
                    )
                    manifest = json.loads(archive.read("sha.json"))
                    self.assertEqual(
                        manifest["shared_textures"]["model/textures/common.dds"],
                        sha256_bytes(b"identical DDS bytes"),
                    )

            with zipfile.ZipFile(root / "_shared.zip", "r") as shared:
                self.assertEqual(
                    shared.read("model/textures/common.dds"),
                    b"identical DDS bytes",
                )

    def test_incremental_builder_demotes_texture_and_restores_remaining_owner(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = self._write_vehicle(root, "A01_First", b"old shared bytes")
            second = self._write_vehicle(root, "A02_Second", b"old shared bytes")
            extractor.rebuild_shared_textures(root)

            builder = extractor.IncrementalSharedTextureBuilder(root)
            updated_payloads = {
                "model/textures/common.dds": b"new texture bytes",
                "model/normal/A01_First.model": b"A01_First",
            }
            updated_hashes = {
                name: sha256_bytes(payload)
                for name, payload in updated_payloads.items()
            }
            builder.stage_vehicle(
                "A01_First",
                updated_payloads,
                {"model_id": "A01_First", "client": "RU"},
                updated_hashes,
            )
            report = builder.finalize()

            self.assertEqual(report["shared"], 0)
            with zipfile.ZipFile(first, "r") as archive:
                self.assertEqual(
                    archive.read("model/textures/common.dds"),
                    b"new texture bytes",
                )
                manifest = json.loads(archive.read("sha.json"))
                self.assertEqual(manifest.get("shared_textures", {}), {})

            with zipfile.ZipFile(second, "r") as archive:
                self.assertEqual(
                    archive.read("model/textures/common.dds"),
                    b"old shared bytes",
                )
                manifest = json.loads(archive.read("sha.json"))
                self.assertEqual(manifest.get("shared_textures", {}), {})

            with zipfile.ZipFile(root / "_shared.zip", "r") as shared:
                self.assertEqual(shared.namelist(), [])

    def test_incremental_builder_recovers_missing_index_once(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self._write_vehicle(root, "A01_First", b"single DDS bytes")

            with mock.patch.object(
                extractor,
                "rebuild_shared_textures",
                wraps=extractor.rebuild_shared_textures,
            ) as rebuild:
                builder = extractor.IncrementalSharedTextureBuilder(root)
                self.assertTrue(builder.recovered_index)
                report = builder.finalize()

            self.assertEqual(rebuild.call_count, 1)
            self.assertFalse(report["shared"])


class SharedModuleTests(unittest.TestCase):
    def test_shared_non_turret_modules_are_promoted_and_turrets_stay_inline(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "vehicle.xml").write_text(
                """<root>
                  <chassis><Chassis_A><id>11</id></Chassis_A></chassis>
                  <engines><Engine_A><power>300</power></Engine_A></engines>
                  <turrets0><Turret_A><id>12</id><guns>
                    <Gun_A><id>13</id><shells><Shell_A /></shells></Gun_A>
                  </guns></Turret_A></turrets0>
                </root>""",
                encoding="utf-8",
            )

            conversion._promote_shared_modules(root)

            vehicle = ET.parse(root / "vehicle.xml").getroot()
            self.assertEqual(vehicle.findtext("chassis/Chassis_A/id"), "11")
            self.assertEqual(vehicle.findtext("engines/Engine_A"), "shared")
            turret = vehicle.find("turrets0/Turret_A")
            self.assertIsNotNone(turret)
            self.assertEqual(turret.findtext("id"), "12")
            self.assertEqual(turret.findtext("guns/Gun_A"), "shared")

            for category, module_id in (
                ("engines", "Engine_A"),
                ("guns", "Gun_A"),
            ):
                component = ET.parse(root / "components" / f"{category}.xml").getroot()
                self.assertIsNotNone(component.find(f"shared/{module_id}"))
            shared_gun = ET.parse(root / "components" / "guns.xml").getroot().find(
                "shared/Gun_A"
            )
            self.assertEqual(shared_gun.findtext("id"), "13")
            self.assertIsNotNone(shared_gun.find("shells/Shell_A"))

            self.assertFalse((root / "components" / "turrets.xml").exists())
            self.assertFalse((root / "components" / "chassis.xml").exists())


if __name__ == "__main__":
    unittest.main()
