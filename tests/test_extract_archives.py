import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT))

from modules import extractor, model_converter


class VehicleArchiveTests(unittest.TestCase):
    def test_extract_sources_excludes_special_and_test_ids(self):
        with tempfile.TemporaryDirectory() as temporary:
            csv_path = Path(temporary) / "extract.csv"
            csv_path.write_text(
                "ID,Client\n"
                "A01_Valid,RU\n"
                "A02_Dummy,RU\n"
                "A03_MapsTraining_Player,RU\n"
                "A04_StoryMode,EU\n"
                "A05_NewOnBoarding,EU\n"
                "A06_Prototype_T,RU\n",
                encoding="utf-8",
            )

            result = extractor.read_extract_sources(csv_path)

        self.assertEqual(
            result,
            {"a01_valid": ("A01_Valid", "RU")},
        )

    def test_model_id_reader_excludes_test_ids(self):
        with tempfile.TemporaryDirectory() as temporary:
            csv_path = Path(temporary) / "input.csv"
            csv_path.write_text(
                "model_id\nA01_Valid\nA02_StoryMode\nA03_Training_T\n",
                encoding="utf-8",
            )

            self.assertEqual(
                model_converter.read_model_ids(csv_path),
                ["A01_Valid"],
            )

    def test_extracted_vehicle_is_saved_as_deflated_zip_with_manifest(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "A01_Valid.zip"
            payloads = {"model/normal/hull.model": b"vehicle model"}
            from modules.hashing import sha256_bytes

            hashes = {
                name: sha256_bytes(payload)
                for name, payload in payloads.items()
            }
            metadata = {"model_id": "A01_Valid", "client": "RU"}

            extractor._write_extracted_archive(target, payloads, metadata, hashes)

            self.assertTrue(target.is_file())
            with zipfile.ZipFile(target) as archive:
                self.assertEqual(
                    archive.getinfo("model/normal/hull.model").compress_type,
                    zipfile.ZIP_DEFLATED,
                )
                manifest = json.loads(archive.read("sha.json"))
                self.assertEqual(manifest["metadata"], metadata)
                self.assertEqual(manifest["files"], hashes)
                self.assertEqual(
                    archive.read("model/normal/hull.model"), b"vehicle model"
                )


if __name__ == "__main__":
    unittest.main()
