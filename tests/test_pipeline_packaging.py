import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT))

from modules import packaging
from modules import config
from modules.pack_engine import SourceMOIndex


class ConvertedPackagingTests(unittest.TestCase):
    def _write_vehicle(self, converted_root: Path, model_id: str) -> None:
        vehicle_dir = converted_root / model_id
        (vehicle_dir / "components").mkdir(parents=True)
        (vehicle_dir / "model" / "vehicles").mkdir(parents=True)
        (vehicle_dir / "sha.json").write_text(
            json.dumps({"sha256": "converted-tree-sha", "metadata": {"nation": "ussr"}}),
            encoding="utf-8",
        )
        (vehicle_dir / "vehicle.xml").write_text("<vehicle />", encoding="utf-8")
        (vehicle_dir / "list.xml").write_text("<vehicle />", encoding="utf-8")
        (vehicle_dir / "components" / "guns.xml").write_text("<root />", encoding="utf-8")
        (vehicle_dir / "model" / "vehicles" / f"{model_id}.model").write_bytes(b"model")
        (vehicle_dir / "text.mo").write_bytes(b"compiled-mo")
        (vehicle_dir / "text.po").write_text(
            'msgctxt "vehicle"\n'
            'msgid "Vehicle name"\n'
            'msgstr "Edited vehicle name"\n',
            encoding="utf-8",
        )

    def test_packs_only_input_ids_and_reads_po_from_converted(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            converted = root / "Output" / "Converted"
            self._write_vehicle(converted, "R155_Object_277")
            self._write_vehicle(converted, "R144_K_91")

            input_csv = root / "input.csv"
            input_csv.write_text(
                "model_id\nR155_Object_277\n",
                encoding="utf-8",
            )
            res_mods = root / "legacy" / "res_mods" / "0.9.22.0.1"
            old_packages = root / "legacy" / "res" / "packages"
            res_mods.mkdir(parents=True)
            old_packages.mkdir(parents=True)

            captured = {}

            def fake_pack_engine(**kwargs):
                staging = kwargs["output_dir"]
                captured["files"] = {
                    path.relative_to(staging).as_posix()
                    for path in staging.rglob("*")
                    if path.is_file()
                }
                captured["source_catalog_dir"] = kwargs["source_catalog_dir"]
                return 0

            with patch.object(config, "INPUT_CSV", input_csv), patch.object(
                packaging.pack_engine, "run", side_effect=fake_pack_engine
            ):
                result = packaging.pack_all(
                    converted_dir=converted,
                    res_mods_version=res_mods,
                    old_packages_dir=old_packages,
                )

            self.assertEqual(result, 0)
            self.assertEqual(captured["source_catalog_dir"], converted)
            self.assertIn(
                "scripts/item_defs/vehicles/ussr/R155_Object_277.xml",
                captured["files"],
            )
            self.assertIn("text/lc_messages/R155_Object_277.mo", captured["files"])
            self.assertNotIn(
                "scripts/item_defs/vehicles/ussr/R144_K_91.xml",
                captured["files"],
            )
            translations = SourceMOIndex(captured["source_catalog_dir"]).get(
                "vehicle", "R155_Object_277"
            )
            self.assertEqual(translations.get("Vehicle name"), "Edited vehicle name")


if __name__ == "__main__":
    unittest.main()
