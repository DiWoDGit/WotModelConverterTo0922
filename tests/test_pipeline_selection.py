import tempfile
import unittest
from pathlib import Path, PurePosixPath
from unittest.mock import patch

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
import sys
sys.path.insert(0, str(REPOSITORY_ROOT))

from modules import config, conversion, extractor


class InputCsvPipelineTests(unittest.TestCase):
    def test_input_csv_is_in_project_root_and_lowercase(self):
        self.assertEqual(config.INPUT_CSV, config.PROJECT_ROOT / "input.csv")

    def test_extract_only_loads_ids_listed_in_input_csv(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            input_csv = root / "input.csv"
            input_csv.write_text(
                "model_id\nR144_K_91\nR155_Object_277\n",
                encoding="utf-8",
            )
            fake_package = root / "client.pkg"
            discovered = {
                "r144_k_91": "R144_K_91",
                "r155_object_277": "R155_Object_277",
                "a01_t1_cunningham": "A01_T1_Cunningham",
            }

            with (
                patch.object(extractor, "_packages", return_value=[fake_package]),
                patch.object(extractor, "_discover_ids", return_value=discovered),
                patch.object(extractor.models, "load_groups_from_package_files", return_value={}) as load_groups,
                patch.object(extractor.xml, "attach_vehicle_config_xml"),
                patch.object(extractor.xml, "attach_vehicle_list_entries"),
                patch.object(extractor.xml, "build_component_definition_index", return_value={}),
                patch.object(extractor.models, "build_vehicle_icon_index", return_value={}),
                patch.object(extractor.models, "build_external_resource_index", return_value={}),
                patch.object(extractor, "_build_source_mo_index", return_value={}),
            ):
                summary = extractor.extract_all(
                    extracted_dir=root / "Output" / "Extracted",
                    client_paths={"RU": root / "RU", "EU": root / "EU"},
                    priority="RU",
                    input_csv=input_csv,
                )

            self.assertEqual(summary["requested"], 2)
            self.assertEqual(summary["found"], 2)
            self.assertEqual(summary["missing"], [])
            load_groups.assert_called_once()
            self.assertEqual(
                load_groups.call_args.args[1],
                {"r144_k_91", "r155_object_277"},
            )

    def test_component_parser_recovers_unbound_prefixes(self):
        payload = (
            b'<?xml version="1.0" encoding="utf-8"?>\n'
            b'<vehicle>\n'
            b'  <broken:chassis />\n'
            b'</vehicle>'
        )
        group = {
            "config_resources": {
                "config": (
                    PurePosixPath("scripts/item_defs/vehicles/ussr/R155_Object_277.xml"),
                    payload,
                    "fixture",
                )
            }
        }

        with (
            patch.object(extractor.xml, "unpack_xml_with_namespace_recovery",
                         return_value=(payload, "plain-xml-prefix-recovery")),
            patch.object(extractor.xml, "_component_refs_from_vehicle_config", return_value={}),
        ):
            self.assertEqual(extractor._component_nodes(group, {}), {})

    def test_convert_uses_project_root_input_csv_by_default(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            input_csv = root / "input.csv"
            input_csv.write_text("model_id\nR155_Object_277\n", encoding="utf-8")

            with patch.object(conversion.config, "INPUT_CSV", input_csv), patch.object(
                conversion.conversion_engine.models,
                "read_model_ids",
                return_value=["R155_Object_277"],
            ) as read_ids:
                summary = conversion.convert_all(
                    extracted_dir=root / "Output" / "Extracted",
                    converted_dir=root / "Output" / "Converted",
                )

            read_ids.assert_called_once_with(input_csv)
            self.assertEqual(summary["requested"], 1)
            self.assertEqual(summary["missing"], ["R155_Object_277"])


if __name__ == "__main__":
    unittest.main()
