import csv
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
import sys
sys.path.insert(0, str(REPOSITORY_ROOT))

from modules import config, conversion, extractor


class ExtractSelectionTests(unittest.TestCase):
    def test_discovery_keeps_real_machines_and_filters_clone_models(self):
        with tempfile.TemporaryDirectory() as temporary:
            package = Path(temporary) / "vehicles.pkg"

            entries = [
                ("A01_Base", "lightTank"),
                ("A01_Clone", "lightTank"),
                ("A01_ReferenceClone", "lightTank"),
                ("A01_Hull", "mediumTank"),
                ("A02_Artilleriebunker", "artilleryBunker"),
                ("A03_MissingConfig", "heavyTank"),
            ]
            configs = {
                "A01_Base": "vehicles/american/A01_Base/normal/lod0/Hull.model",
                "A01_Clone": "vehicles/american/A01_Clone/normal/lod0/Hull.model",
                "A01_ReferenceClone": "vehicles/american/A01_Base/normal/lod0/Hull.model",
                "A01_Hull": "vehicles/american/A01_Hull/normal/lod0/Hull.model",
                "A02_Artilleriebunker": "vehicles/american/A02_Artilleriebunker/normal/lod0/Hull.model",
            }
            list_xml = "<root>" + "".join(
                f"<{model_id}><id>{index}</id><level>5</level>"
                f"<tags>{tags}</tags></{model_id}>"
                for index, (model_id, tags) in enumerate(entries, 1)
            ) + "</root>"

            with zipfile.ZipFile(package, "w") as archive:
                archive.writestr(
                    "scripts/item_defs/vehicles/usa/list.xml",
                    list_xml,
                )
                for model_id, reference in configs.items():
                    archive.writestr(
                        f"scripts/item_defs/vehicles/usa/{model_id}.xml",
                        "<root><hull><models><undamaged>"
                        f"{reference}"
                        "</undamaged></models></hull></root>",
                    )
                archive.writestr(
                    "vehicles/american/A01_Base/normal/lod0/Hull.model",
                    b"shared hull model",
                )
                archive.writestr(
                    "vehicles/american/A01_Clone/normal/lod0/Hull.model",
                    b"shared hull model",
                )
                archive.writestr(
                    "vehicles/american/A01_Hull/normal/lod0/Hull.model",
                    b"different hull model",
                )
                archive.writestr(
                    "vehicles/american/A02_Artilleriebunker/normal/lod0/Hull.model",
                    b"bunker model",
                )
                archive.writestr(
                    "vehicles/american/G00_Artilleriebunker/normal/lod0/Hull.model",
                    b"unlisted map object",
                )

            discovered = extractor._discover_ids([package])

            self.assertEqual(
                discovered,
                {
                    "a01_base": "A01_Base",
                    "a01_hull": "A01_Hull",
                },
            )

    def test_extract_csv_generator_deduplicates_using_priority(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "extract.csv"
            paths = {"RU": root / "RU", "EU": root / "EU"}

            def discover(packages):
                if packages == [Path("ru.pkg")]:
                    return {
                        "r144_k_91": "R144_K_91",
                        "r155_object_277": "R155_Object_277",
                        "a01_storymode": "A01_StoryMode",
                        "a02_onboarding": "A02_NewOnBoarding",
                        "a03_test": "A03_Test_T",
                    }
                return {
                    "r155_object_277": "R155_Object_277",
                    "gb01_medium_mark_i": "GB01_Medium_Mark_I",
                    "gb02_dummy": "GB02_Dummy",
                }

            with patch.object(extractor, "_packages", side_effect=lambda client: (
                [Path("ru.pkg")] if client == paths["RU"] else [Path("eu.pkg")]
            )), patch.object(extractor, "_discover_ids", side_effect=discover):
                summary = extractor.generate_extract_csv(
                    output_csv=output,
                    client_paths=paths,
                    priority="RU",
                )

            with output.open("r", encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.reader(stream))

            self.assertEqual(summary["generated"], 3)
            self.assertEqual(summary["excluded"], 4)
            self.assertEqual(rows[0], ["ID", "Client"])
            self.assertEqual(
                {row[0]: row[1] for row in rows[1:]},
                {
                    "R144_K_91": "RU",
                    "R155_Object_277": "RU",
                    "GB01_Medium_Mark_I": "EU",
                },
            )

    def test_extract_uses_client_column_from_extract_csv(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            extract_csv = root / "extract.csv"
            extract_csv.write_text(
                "ID,Client\nR144_K_91,RU\nGB01_Medium_Mark_I,EU\n",
                encoding="utf-8",
            )
            paths = {"RU": root / "RU", "EU": root / "EU"}
            expected_packages = {
                "RU": [Path("ru.pkg")],
                "EU": [Path("eu.pkg")],
            }

            def packages(client):
                return expected_packages["RU"] if client == paths["RU"] else expected_packages["EU"]

            def index_groups(_packages, selected_ids):
                return {
                    model_id: {
                        "model_id": model_id,
                        "resources": {},
                        "resource_refs": {},
                        "config_resources": {"config": (Path("vehicle.xml"), b"<root/>", "fixture")},
                        "sources": [],
                    }
                    for model_id in selected_ids
                }

            with (
                patch.object(extractor, "_packages", side_effect=packages),
                patch.object(extractor.models, "index_group_resources_from_package_files", side_effect=index_groups) as index_groups_mock,
                patch.object(extractor.models, "load_group_resources"),
                patch.object(extractor, "_extract_group", return_value=({}, {"model_id": "test"})),
                patch.object(extractor.xml, "attach_vehicle_config_xml"),
                patch.object(extractor.xml, "attach_vehicle_list_entries"),
                patch.object(extractor.xml, "build_component_definition_index", return_value={}),
                patch.object(extractor.models, "build_vehicle_icon_index", return_value={}),
                patch.object(extractor.models, "build_external_resource_index", return_value={}),
                patch.object(extractor, "_build_source_mo_index", return_value={}),
            ):
                summary = extractor.extract_all(
                    extracted_dir=root / "Output" / "Extracted",
                    client_paths=paths,
                    priority="RU",
                    input_csv=extract_csv,
                )

            self.assertEqual(summary["requested"], 2)
            self.assertEqual(summary["found"], 2)
            load_calls = [call.args[1] for call in index_groups_mock.call_args_list]
            self.assertEqual(
                load_calls,
                [
                    {"r144_k_91"},
                    {"gb01_medium_mark_i"},
                ],
            )

    def test_shorter_name_wins_before_hull_comparison(self):
        candidates = [
            {
                "model_id": "R155_Object_277_3Dst",
                "text_id_group": "r155",
                "reference_key": "vehicles/russian/r155_variant/normal/lod0/hull.model",
            },
            {
                "model_id": "R155_Object_277",
                "text_id_group": "r155",
                "reference_key": "vehicles/russian/r155_base/normal/lod0/hull.model",
            },
        ]
        fingerprints = {
            candidates[0]["reference_key"]: "different-longer-hull",
            candidates[1]["reference_key"]: "shorter-hull",
        }

        selected, excluded = extractor._select_text_id_candidates(
            candidates, fingerprints
        )

        self.assertEqual(selected, {"r155_object_277": "R155_Object_277"})
        self.assertEqual(len(excluded), 1)
        self.assertIn("longer name than shortest ID R155_Object_277", excluded[0][1])

    def test_only_shortest_length_ties_require_hull_comparison(self):
        candidates = [
            {
                "model_id": "A01_A",
                "text_id_group": "a01",
                "reference_key": "vehicles/usa/a01_a/normal/lod0/hull.model",
            },
            {
                "model_id": "A01_B",
                "text_id_group": "a01",
                "reference_key": "vehicles/usa/a01_b/normal/lod0/hull.model",
            },
            {
                "model_id": "A01_Long",
                "text_id_group": "a01",
                "reference_key": "vehicles/usa/a01_long/normal/lod0/hull.model",
            },
        ]

        shortest, tied_shortest, excluded = extractor._shortest_name_candidates(
            candidates
        )

        self.assertEqual(
            {item["model_id"] for item in shortest},
            {"A01_A", "A01_B"},
        )
        self.assertEqual(
            {item["model_id"] for item in tied_shortest},
            {"A01_A", "A01_B"},
        )
        self.assertEqual(len(excluded), 1)
        self.assertEqual(excluded[0][0], "A01_Long")

    def test_equal_length_names_with_same_hull_are_deduplicated(self):
        candidates = [
            {
                "model_id": "A01_Alpha",
                "text_id_group": "a01",
                "reference_key": "vehicles/usa/a01_alpha/normal/lod0/hull.model",
            },
            {
                "model_id": "A01_Bravo",
                "text_id_group": "a01",
                "reference_key": "vehicles/usa/a01_bravo/normal/lod0/hull.model",
            },
        ]
        fingerprints = {
            candidates[0]["reference_key"]: "same-hull",
            candidates[1]["reference_key"]: "same-hull",
        }

        selected, excluded = extractor._select_text_id_candidates(
            candidates, fingerprints
        )

        self.assertEqual(selected, {"a01_alpha": "A01_Alpha"})
        self.assertEqual(len(excluded), 1)
        self.assertIn("same-length ID A01_Alpha", excluded[0][1])

    def test_equal_length_text_vehicle_ids_keep_different_hulls(self):
        candidates = [
            {
                "model_id": "A01_Alpha",
                "text_id_group": "a01",
                "reference_key": "vehicles/usa/a01_alpha/normal/lod0/hull.model",
            },
            {
                "model_id": "A01_Bravo",
                "text_id_group": "a01",
                "reference_key": "vehicles/usa/a01_bravo/normal/lod0/hull.model",
            },
        ]
        fingerprints = {
            candidates[0]["reference_key"]: "alpha-hull",
            candidates[1]["reference_key"]: "bravo-hull",
        }

        selected, excluded = extractor._select_text_id_candidates(
            candidates, fingerprints
        )

        self.assertEqual(
            selected,
            {
                "a01_alpha": "A01_Alpha",
                "a01_bravo": "A01_Bravo",
            },
        )
        self.assertEqual(excluded, [])

    def test_identical_hulls_in_different_text_id_groups_are_not_merged(self):
        candidates = [
            {
                "model_id": "A01_Alpha",
                "text_id_group": "a01",
                "reference_key": "vehicles/usa/a01_alpha/normal/lod0/hull.model",
            },
            {
                "model_id": "A02_Bravo",
                "text_id_group": "a02",
                "reference_key": "vehicles/usa/a02_bravo/normal/lod0/hull.model",
            },
        ]
        fingerprints = {
            candidates[0]["reference_key"]: "same-bytes",
            candidates[1]["reference_key"]: "same-bytes",
        }

        selected, excluded = extractor._select_text_id_candidates(
            candidates, fingerprints
        )

        self.assertEqual(len(selected), 2)
        self.assertEqual(excluded, [])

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
                    Path("scripts/item_defs/vehicles/ussr/R155_Object_277.xml"),
                    payload,
                    "fixture",
                )
            }
        }
        with patch.object(
            extractor.xml,
            "_component_refs_from_vehicle_config",
            return_value={},
        ):
            self.assertEqual(extractor._component_nodes(group, {}), {})

    def test_convert_uses_input_csv_and_preserves_existing_converted(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            input_csv = root / "input.csv"
            input_csv.write_text("model_id\nR155_Object_277\n", encoding="utf-8")
            extracted = root / "Output" / "Extracted"
            converted = root / "Output" / "Converted"
            extracted.mkdir(parents=True)
            converted.mkdir(parents=True)
            (extracted / "original.keep").write_text("original", encoding="utf-8")
            (converted / "stale.converted").write_text("stale", encoding="utf-8")

            with patch.object(
                conversion.conversion_engine.models,
                "read_model_ids",
                return_value=["R155_Object_277"],
            ) as read_ids:
                summary = conversion.convert_all(
                    extracted_dir=extracted,
                    converted_dir=converted,
                    input_csv=input_csv,
                )

            read_ids.assert_called_once_with(input_csv)
            self.assertEqual(summary["requested"], 1)
            self.assertEqual(summary["missing"], ["R155_Object_277"])
            self.assertTrue((extracted / "original.keep").is_file())
            self.assertEqual(
                (converted / "stale.converted").read_text(encoding="utf-8"),
                "stale",
            )
            self.assertEqual(
                [path.name for path in converted.iterdir()],
                ["stale.converted"],
            )


if __name__ == "__main__":
    unittest.main()
