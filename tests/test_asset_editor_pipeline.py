from __future__ import annotations

import importlib.util
import json
import io
from contextlib import redirect_stdout
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from modules import conversion, packaging
from modules.localization import read_po, write_po


SERVER_PATH = ROOT / "ASSET EDITOR" / "server.py"
SPEC = importlib.util.spec_from_file_location("wot_asset_editor_server", SERVER_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("Cannot load Wot Asset Editor server module")
asset_server = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = asset_server
SPEC.loader.exec_module(asset_server)


class AssetEditorArchiveTests(unittest.TestCase):
    def test_editor_archives_are_written_without_compression(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "vehicle.zip"
            asset_server._write_stored_zip(
                target,
                {
                    "vehicle.xml": b"<vehicle/>",
                    "model/normal/hull.model": b"model-data",
                },
            )
            with zipfile.ZipFile(target) as archive:
                self.assertEqual(
                    archive.getinfo("vehicle.xml").compress_type,
                    zipfile.ZIP_STORED,
                )
                self.assertEqual(
                    archive.getinfo("model/normal/hull.model").compress_type,
                    zipfile.ZIP_STORED,
                )

    def test_technical_id_override_changes_resource_path_only(self):
        with tempfile.TemporaryDirectory() as temporary:
            archive_path = Path(temporary) / "vehicle.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr(
                    "editor.json",
                    json.dumps({"technicalId": "G10_PzIII_AusfJ"}),
                )
            with zipfile.ZipFile(archive_path) as archive:
                technical_id = packaging._technical_identity(
                    archive, "R155_Object_277"
                )

        self.assertEqual(technical_id, "G10_PzIII_AusfJ")
        self.assertEqual(
            packaging._renamed_resource_path(
                "model/vehicles/russian/R155_Object_277/normal/Hull.model",
                "vehicles/russian/R155_Object_277",
                technical_id,
            ),
            "model/vehicles/russian/G10_PzIII_AusfJ/normal/Hull.model",
        )

    def test_empty_resource_root_does_not_corrupt_model_path(self):
        path = "model/vehicles/russian/R155_Object_277/normal/Hull.model"
        self.assertEqual(
            packaging._renamed_resource_path(path, "", "G10_PzIII_AusfJ"),
            path,
        )

    def test_resource_reference_rewrite_handles_windows_paths_literally(self):
        payload = b"model\\vehicles\\usa\\Tank_A\\normal\\hull.model"

        rewritten = packaging._rewrite_resource_references(
            payload,
            "vehicles/usa/Tank_A",
            "Alpha",
        )

        self.assertEqual(
            rewritten,
            b"model\\vehicles\\usa\\Alpha\\normal\\hull.model",
        )

    def test_invalid_technical_id_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            archive_path = Path(temporary) / "vehicle.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr(
                    "editor.json",
                    json.dumps({"technicalId": "../outside"}),
                )
            with zipfile.ZipFile(archive_path) as archive:
                with self.assertRaises(ValueError):
                    packaging._technical_identity(archive, "R155_Object_277")

    def test_empty_component_definitions_fall_back_to_vehicle_references(self):
        vehicle = asset_server.ET.fromstring(
            """<root><turrets0><Turret_A><guns>
                <Gun_A>shared</Gun_A>
            </guns></Turret_A></turrets0></root>"""
        )
        components = {
            "components/turrets.xml": b"""<root><shared><Turret_A /></shared></root>""",
            "components/guns.xml": b"""<root><shared><Gun_A /></shared></root>""",
        }
        selections = asset_server._vehicle_module_selections(vehicle, components)
        self.assertEqual(selections, {"turrets": "Turret_A", "guns": "Gun_A"})

    def test_shared_module_selection_reads_nested_turret_gun_and_shell_ids(self):
        vehicle = asset_server.ET.fromstring(
            """<root><turrets0><Turret_A>shared</Turret_A></turrets0></root>"""
        )
        components = {
            "components/turrets.xml": b"""<root><shared><Turret_A><guns>
                <Gun_A>shared</Gun_A>
            </guns></Turret_A></shared></root>""",
            "components/guns.xml": b"""<root><shared><Gun_A><shells>
                <Shell_A>shared</Shell_A>
            </shells></Gun_A></shared></root>""",
        }
        selections = asset_server._vehicle_module_selections(vehicle, components)
        self.assertEqual(
            selections,
            {"turrets": "Turret_A", "guns": "Gun_A", "shells": "Shell_A"},
        )

    def test_shared_gun_and_shell_references_update_inside_parent_modules(self):
        files = {
            "components/turrets.xml": b"""<root><shared><Turret_A><guns>
                <Gun_A>shared</Gun_A>
            </guns></Turret_A></shared></root>""",
            "components/guns.xml": b"""<root><shared><Gun_A><shells>
                <Shell_A>shared</Shell_A>
            </shells></Gun_A></shared></root>""",
        }
        asset_server._replace_nested_shared_reference(
            files, "turrets", "Turret_A", "guns", "Gun_A", "Gun_B"
        )
        asset_server._replace_nested_shared_reference(
            files, "guns", "Gun_A", "shells", "Shell_A", "Shell_B"
        )
        turret_root = asset_server.ET.fromstring(files["components/turrets.xml"])
        gun_root = asset_server.ET.fromstring(files["components/guns.xml"])
        self.assertEqual(turret_root.findtext("shared/Turret_A/guns/Gun_B"), "shared")
        self.assertEqual(gun_root.findtext("shared/Gun_A/shells/Shell_B"), "shared")
        self.assertIsNone(turret_root.find("shared/Turret_A/guns/Gun_A"))
        self.assertIsNone(gun_root.find("shared/Gun_A/shells/Shell_A"))

    def test_job_log_writer_flushes_each_complete_line(self):
        written = []
        with patch.object(asset_server, "_append_log", side_effect=written.append):
            writer = asset_server._JobLogWriter()
            writer.write("first line\nsecond")
            writer.write(" line\n")
            writer.flush()
        self.assertEqual(written, ["first line", "second line"])

    def test_full_res_mods_replacement_removes_old_tree_after_success(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            converted = root / "Output" / "Converted"
            converted.mkdir(parents=True)
            old_packages = root / "res" / "packages"
            old_packages.mkdir(parents=True)
            input_csv = root / "input.csv"
            input_csv.write_text(
                "model_id\nR155_Object_277\n", encoding="utf-8"
            )
            res_mods_root = root / "res_mods"
            res_mods_version = res_mods_root / "0.9.22.0.1"
            res_mods_version.mkdir(parents=True)
            (res_mods_root / "old-mod.txt").write_text("old", encoding="utf-8")

            def install_hooks(destination):
                destination.mkdir(parents=True, exist_ok=True)
                (destination / "hook.py").write_text("hook", encoding="utf-8")
                return 1

            def write_pack(**kwargs):
                version = kwargs["res_mods_version"]
                version.mkdir(parents=True, exist_ok=True)
                (version / "packed.xml").write_text("new", encoding="utf-8")
                return 0

            with (
                patch.object(packaging, "_selected_techtree_files", return_value=[]),
                patch.object(packaging, "_assemble_converted", return_value=1),
                patch.object(packaging, "install_hook_files", side_effect=install_hooks),
                patch.object(packaging.pack_engine, "run", side_effect=write_pack),
            ):
                result = packaging.pack_all(
                    converted_dir=converted,
                    res_mods_version=res_mods_version,
                    old_packages_dir=old_packages,
                    input_csv=input_csv,
                    clean_res_mods_root=True,
                )

            self.assertEqual(result, 0)
            self.assertFalse((res_mods_root / "old-mod.txt").exists())
            self.assertEqual(
                (res_mods_version / "hook.py").read_text(encoding="utf-8"),
                "hook",
            )
            self.assertEqual(
                (res_mods_version / "packed.xml").read_text(encoding="utf-8"),
                "new",
            )

    def test_full_res_mods_replacement_preserves_old_tree_on_pack_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            converted = root / "Output" / "Converted"
            converted.mkdir(parents=True)
            old_packages = root / "res" / "packages"
            old_packages.mkdir(parents=True)
            input_csv = root / "input.csv"
            input_csv.write_text(
                "model_id\nR155_Object_277\n", encoding="utf-8"
            )
            res_mods_root = root / "res_mods"
            res_mods_version = res_mods_root / "0.9.22.0.1"
            res_mods_version.mkdir(parents=True)
            marker = res_mods_root / "preserve-me.txt"
            marker.write_text("original", encoding="utf-8")

            def install_hooks(destination):
                destination.mkdir(parents=True, exist_ok=True)
                return 0

            def fail_pack(**_kwargs):
                raise RuntimeError("fixture failure")

            with (
                patch.object(packaging, "_selected_techtree_files", return_value=[]),
                patch.object(packaging, "_assemble_converted", return_value=1),
                patch.object(packaging, "install_hook_files", side_effect=install_hooks),
                patch.object(packaging.pack_engine, "run", side_effect=fail_pack),
            ):
                with self.assertRaisesRegex(RuntimeError, "fixture failure"):
                    packaging.pack_all(
                        converted_dir=converted,
                        res_mods_version=res_mods_version,
                        old_packages_dir=old_packages,
                        input_csv=input_csv,
                        clean_res_mods_root=True,
                    )

            self.assertEqual(marker.read_text(encoding="utf-8"), "original")
            self.assertTrue(res_mods_version.is_dir())


class AssetEditorFeatureTests(unittest.TestCase):
    def test_extract_group_does_not_export_vehicle_icons_without_lazy_preview_request(self):
        group = {
            "model_id": "R45_IS-7",
            "raw_root": "vehicles/ussr/R45_IS-7",
            "config_resources": {},
            "list_entry": None,
            "resources": {},
        }
        with patch.object(asset_server.extractor, "_component_nodes", return_value={}), patch.object(
            asset_server.extractor, "_raw_external_resources", return_value={}
        ), patch.object(
            asset_server.extractor, "_referenced_localization", return_value=set()
        ), patch.object(asset_server.extractor.models, "write_vehicle_icons") as write_icons:
            files, _metadata = asset_server.extractor._extract_group(
                group, "RU", Path("."), [], {}, {}, {}, {}, {}, Path(".")
            )
        self.assertFalse(any(Path(name).suffix.casefold() == ".png" for name in files))
        write_icons.assert_not_called()

    def test_source_preview_loads_one_icon_from_client_package_on_demand(self):
        model_id = "R45_IS-7"
        member = "res/gui/maps/icons/vehicle/germany-R45_IS-7.png"
        with tempfile.TemporaryDirectory() as temporary:
            package = Path(temporary) / "icons.pkg"
            with zipfile.ZipFile(package, "w") as archive:
                archive.writestr(member, b"single selected preview")
            source_map = {model_id.casefold(): (model_id, "RU")}
            with patch.object(asset_server.extractor, "read_extract_sources", return_value=source_map), patch.object(
                asset_server.extractor, "_packages", return_value=[package]
            ):
                asset_server._clear_source_icon_cache()
                payload, selected_member = asset_server._source_icon_payload(model_id)
        self.assertEqual(payload, b"single selected preview")
        self.assertEqual(selected_member, member)

    def test_asset_editor_javascript_does_not_reference_undefined_triple_dollar(self):
        source = (asset_server.ASSET_DIR / "app.js").read_text(encoding="utf-8")
        self.assertNotIn("$$$(", source)
        self.assertIn("const $$ = (selector, root = document)", source)

    def test_asset_editor_uses_query_all_for_dom_collections(self):
        source = (asset_server.ASSET_DIR / "app.js").read_text(encoding="utf-8")
        self.assertNotRegex(source, r'(?<!\$)\$\([^;]*\)\.forEach\(')
        self.assertIn('$$(".tab").forEach(', source)
        self.assertIn('$$(".view").forEach(', source)
        self.assertIn('const rows = $$("#validated-registry-body tr[data-registry-id]");', source)
        self.assertIn('$$("[data-registry-field]", row).forEach(', source)
        self.assertIn('$$("[data-module-path]").forEach(', source)

    def test_missing_extract_csv_does_not_fall_back_to_input_csv_ids(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            extract_csv = root / "extract.csv"
            input_csv = root / "input.csv"
            input_csv.write_text("model_id\nR45_IS-7\n", encoding="utf-8")
            with patch.object(asset_server.config, "EXTRACT_CSV", extract_csv), patch.object(
                asset_server.config, "INPUT_CSV", input_csv
            ):
                self.assertEqual(asset_server._id_rows(), [])

    def test_run_extract_reuses_existing_extract_csv_without_scanning_clients(self):
        with tempfile.TemporaryDirectory() as temporary:
            extract_csv = Path(temporary) / "extract.csv"
            extract_csv.write_text("ID,Client\nR45_IS-7,RU\n", encoding="utf-8")
            with patch.object(asset_server.config, "EXTRACT_CSV", extract_csv), patch.object(
                asset_server.extractor, "generate_extract_csv"
            ) as generate, patch.object(
                asset_server.extractor, "extract_all", return_value={"extracted": 1}
            ) as extract:
                result = asset_server._run_extract()
        generate.assert_not_called()
        extract.assert_called_once_with()
        self.assertIsNone(result["ids"])
        self.assertEqual(result["extraction"], {"extracted": 1})

    def test_run_extract_generates_extract_csv_only_when_missing(self):
        with tempfile.TemporaryDirectory() as temporary:
            extract_csv = Path(temporary) / "extract.csv"
            with patch.object(asset_server.config, "EXTRACT_CSV", extract_csv), patch.object(
                asset_server.extractor, "generate_extract_csv", return_value={"generated": 1}
            ) as generate, patch.object(
                asset_server.extractor, "extract_all", return_value={"extracted": 1}
            ) as extract:
                result = asset_server._run_extract()
        generate.assert_called_once_with()
        extract.assert_called_once_with()
        self.assertEqual(result["ids"], {"generated": 1})
        self.assertEqual(result["extraction"], {"extracted": 1})
    def test_per_vehicle_list_and_localized_fields_are_loaded(self):
        list_root = asset_server.ET.fromstring(
            """<root><Target>
                <userString>#Target:name</userString>
                <shortUserString>#Target:short</shortUserString>
                <description>#Target:description</description>
                <level>3</level>
            </Target></root>"""
        )
        translations = {
            ("Target", "name"): "Target name",
            ("Target", "short"): "Target short",
            ("Target", "description"): "Target description",
        }
        editor = asset_server._default_editor(
            "Target", {"metadata": {"nation": "ussr"}},
            list_root, None, translations,
        )
        self.assertEqual(editor["name"], "Target name")
        self.assertEqual(editor["shortName"], "Target short")
        self.assertEqual(editor["description"], "Target description")
        self.assertEqual(editor["tier"], 3)
        self.assertEqual(
            asset_server._list_member(
                {"vehicle.xml", "_lists/Target.xml", "text.po"}, "Target"
            ),
            "_lists/Target.xml",
        )

    def test_editor_updates_per_vehicle_list_and_currency_marker(self):
        files = {
            "_lists/Target.xml": b"""<root>
              <Other><price>100</price></Other>
              <Target>
                <userString>#Target:name</userString>
                <shortUserString>#Target:short</shortUserString>
                <description>#Target:description</description>
                <price>3000</price><level>2</level>
              </Target>
            </root>""",
            "vehicle.xml": b"<root><level>2</level></root>",
            "text.po": asset_server.write_po({
                ("Target", "name"): "Old name",
                ("Target", "short"): "Old short",
                ("Target", "description"): "Old description",
            }),
        }
        editor = {
            "name": "New name", "shortName": "New short",
            "description": "New description", "tier": 3,
            "purchaseCurrency": "crystal",
            "prices": {"credits": 12000, "gold": 3000, "crystal": 2000},
            "purchasePrice": 2000, "researchExperience": 120,
            "role": "heavyTank",
        }
        asset_server._apply_editor_to_files(files, editor, "Target")
        root = asset_server._xml_root(files["_lists/Target.xml"])
        target = root.find("Target")
        price = target.find("price")
        self.assertEqual(price.text, "2000")
        self.assertIsNotNone(price.find("crystal"))
        self.assertIsNone(price.find("gold"))
        self.assertEqual(target.findtext("level"), "3")
        self.assertEqual(root.findtext("Other/price"), "100")
        self.assertEqual(
            asset_server.read_po(files["text.po"])[("Target", "description")],
            "New description",
        )

    def test_hull_tab_includes_vehicle_parameters_and_preserves_module_tabs(self):
        vehicle_root = asset_server.ET.fromstring(
            """<root><maxSpeed>60</maxSpeed><armor><front>50</front></armor>
              <chassis><Chassis_A><rotationSpeed>30</rotationSpeed></Chassis_A></chassis>
            </root>"""
        )
        docs = asset_server._inline_vehicle_documents(vehicle_root, {})
        values = {x["name"]: x["value"] for x in docs["hull"][0]["fields"]}
        self.assertEqual(values["maxSpeed"], "60")
        self.assertEqual(values["front"], "50")
        self.assertNotIn("rotationSpeed", values)
        self.assertIn("chassis", docs)

    def test_tier_prices_match_the_configured_schedule(self):
        expected = {
            1: (0, 2000, 1000, 0), 2: (3000, 2500, 1500, 500),
            3: (12000, 3000, 2000, 3000), 4: (60000, 3500, 2500, 11000),
            5: (300000, 4500, 3000, 18000), 6: (560000, 6000, 4500, 29000),
            7: (1050000, 8000, 6000, 44000), 8: (2100000, 11000, 8000, 65000),
            9: (3050000, 17500, 12000, 77000), 10: (6100000, 25000, 15000, 90000),
        }
        for tier, values in expected.items():
            prices = asset_server._prices_for_tier(tier)
            self.assertEqual(
                (prices["credits"], prices["gold"], prices["crystal"], prices["experience"]),
                values,
            )
        editor = {"tier": 8, "prices": {"credits": 1}, "purchaseCurrency": "crystal"}
        asset_server._normalise_editor_economy(editor)
        self.assertEqual(editor["prices"], {
            "credits": 1, "gold": 11000, "crystal": 8000, "experience": 65000
        })
        self.assertEqual(editor["purchasePrice"], 8000)

    def test_id_grid_saves_exactly_256_unique_ids_per_nation(self):
        with tempfile.TemporaryDirectory() as temporary:
            with patch.object(asset_server, "ID_GRID_DIR", Path(temporary)):
                slots = [None] * 256
                slots[0] = "A01_Tank"
                slots[255] = "A02_Tank"
                saved = asset_server._save_id_grid("usa", slots)
                self.assertEqual(saved["assigned"], 2)
                self.assertEqual(asset_server._read_id_grid("usa"), slots)
                self.assertEqual(asset_server._read_id_grid("germany"), [None] * 256)
                duplicate = list(slots)
                duplicate[1] = "A01_Tank"
                with self.assertRaisesRegex(ValueError, "повторно"):
                    asset_server._save_id_grid("usa", duplicate)
                with self.assertRaisesRegex(ValueError, "256"):
                    asset_server._save_id_grid("usa", slots[:255])

    def test_bulk_tree_assignment_uses_row_column_order_and_preserves_existing_ids(self):
        with tempfile.TemporaryDirectory() as temporary:
            slots = [None] * 256
            slots[5] = "A02_Tank"
            nodes = {
                "late": {"technicalId": "A04_Tank", "gridRow": 2, "gridColumn": 2},
                "row2_first": {"technicalId": "A03_Tank", "gridRow": 2, "gridColumn": 1},
                "row1_third": {"technicalId": "A02_Tank", "gridRow": 1, "gridColumn": 3},
                "row1_second": {"technicalId": "A01_Tank", "gridRow": 1, "gridColumn": 2},
                "not_ready": {"technicalId": "A99_Tank", "gridRow": 1, "gridColumn": 1},
            }
            with (
                patch.object(asset_server, "ID_GRID_DIR", Path(temporary)),
                patch.object(
                    asset_server.model_converter,
                    "canonical_vehicle_id",
                    side_effect=lambda value: value,
                ),
            ):
                asset_server._save_id_grid("usa", slots)
                result = asset_server._auto_assign_tree_to_id_grid(
                    "usa", nodes, ["A01_Tank", "A02_Tank", "A03_Tank", "A04_Tank"]
                )
                saved_slots = asset_server._read_id_grid("usa")

            self.assertEqual(result["assigned"], 3)
            self.assertEqual(len(result["reordered"]), 1)
            self.assertEqual(result["alreadyInOrder"], 0)
            self.assertEqual(result["notAssigned"], [])
            self.assertEqual(saved_slots[0:4], [
                "A01_Tank", "A02_Tank", "A03_Tank", "A04_Tank"
            ])

    def test_bulk_tree_assignment_reports_full_id_table(self):
        with tempfile.TemporaryDirectory() as temporary:
            slots = [f"Existing_{index:03d}" for index in range(256)]
            with (
                patch.object(asset_server, "ID_GRID_DIR", Path(temporary)),
                patch.object(
                    asset_server.model_converter,
                    "canonical_vehicle_id",
                    side_effect=lambda value: value,
                ),
            ):
                asset_server._save_id_grid("usa", slots)
                result = asset_server._auto_assign_tree_to_id_grid(
                    "usa",
                    {"new": {"technicalId": "A01_Tank", "gridRow": 1, "gridColumn": 1}},
                    ["A01_Tank"],
                )

            self.assertEqual(result["assigned"], 0)
            self.assertEqual(result["notAssigned"], ["A01_Tank"])
            self.assertEqual(result["tableAssigned"], 256)

    def test_prepare_tree_restores_stock_nodes_and_adds_converted_nodes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            original = root / "original"
            modified = root / "modified"
            converted = root / "Converted"
            original.mkdir()
            modified.mkdir()
            converted.mkdir()
            (original / "usa-tree.xml").write_text(
                "<root><nodes><Stock><row>1</row><column>1</column></Stock></nodes></root>",
                encoding="utf-8",
            )
            (modified / "usa-tree.xml").write_text(
                "<root><nodes><Existing><row>4</row><column>2</column></Existing></nodes></root>",
                encoding="utf-8",
            )
            (converted / "CustomTank.zip").write_bytes(b"fixture")
            archives = {
                "extracted_by_tech": {}, "extracted_by_archive": {},
                "converted_by_tech": {}, "converted_by_archive": {
                    "customtank": {
                        "id": "CustomTank", "technicalId": "CustomTank",
                        "name": "Custom Tank", "nation": "usa",
                        "tier": 3, "gridRow": 3, "gridColumn": 5,
                    },
                },
                "vehicle_res_by_tech": {}, "vehicle_res_by_archive": {},
            }
            with (
                patch.object(asset_server, "NATIONS", [("usa", "USA")]),
                patch.object(asset_server.config, "CONVERTED_DIR", converted),
                patch.object(asset_server.config, "ORIGINAL_TECHTREE_DIR", original),
                patch.object(asset_server.config, "MODIFIED_TECHTREE_DIR", modified),
                patch.object(asset_server, "_tree_data", return_value=[]),
                patch.object(asset_server, "_nation_archives", return_value=archives),
            ):
                result = asset_server._build_techtrees(include_all_converted=True)
            tree_root = asset_server.ET.fromstring((modified / "usa-tree.xml").read_bytes())
            nodes = tree_root.find("nodes")
            names = {node.tag for node in list(nodes)}
            self.assertEqual(result["vehicles"], 1)
            self.assertEqual(names, {"Existing", "Stock", "CustomTank"})
            custom = nodes.find("CustomTank")
            self.assertEqual(custom.findtext("row"), "3")
            self.assertEqual(custom.findtext("column"), "5")

    def test_pack_prepare_preview_invalidates_when_vehicle_res_changes(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            prepared = output / "Prepared"
            vehicle_res = output / "VehicleRes"
            converted = output / "Converted"
            prepared.mkdir()
            vehicle_res.mkdir()
            converted.mkdir()
            (converted / "Tank.zip").write_bytes(b"converted")
            (vehicle_res / "Tank.zip").write_bytes(b"editable")
            inventory = [
                {"name": "Tank.zip", "size": (converted / "Tank.zip").stat().st_size,
                 "mtimeNs": (converted / "Tank.zip").stat().st_mtime_ns}
            ]
            vehicle_inventory = [
                {"name": "Tank.zip", "size": (vehicle_res / "Tank.zip").stat().st_size,
                 "mtimeNs": (vehicle_res / "Tank.zip").stat().st_mtime_ns}
            ]
            (prepared / "manifest.json").write_text(json.dumps({
                "nations": [{"entries": 1}],
                "sourceArchives": inventory,
                "vehicleResArchives": vehicle_inventory,
            }), encoding="utf-8")
            with (
                patch.object(asset_server, "PREPARED_DIR", prepared),
                patch.object(asset_server, "VALIDATED_DIR", vehicle_res),
                patch.object(asset_server.config, "CONVERTED_DIR", converted),
            ):
                self.assertFalse(asset_server._pack_prepare_preview()["stale"])
                (vehicle_res / "Tank.zip").write_bytes(b"changed vehicle-res")
                self.assertTrue(asset_server._pack_prepare_preview()["stale"])

    def test_prepared_nation_list_prioritizes_id_grid_over_legacy_id(self):
        with tempfile.TemporaryDirectory() as temporary:
            incoming = asset_server.ET.fromstring(
                "<A01_T1_Cunningham><id>0</id></A01_T1_Cunningham>"
            )
            with patch.object(asset_server, "PREPARED_DIR", Path(temporary)):
                target = asset_server._prepared_list_path("usa")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(
                    asset_server.pack_engine._serialize_xml(
                        asset_server.ET.fromstring(
                            "<root><A21_T14><id>0</id></A21_T14></root>"
                        )
                    )
                )
                result = asset_server._merge_prepared_nation_list(
                    "usa", [incoming]
                )
                prepared = asset_server._xml_root(target.read_bytes())
            by_name = {node.tag: node for node in list(prepared)}
            self.assertEqual(by_name["A01_T1_Cunningham"].findtext("id"), "0")
            self.assertEqual(by_name["A21_T14"].findtext("id"), "1")
            self.assertEqual(result["reassignedIds"], 1)

    def test_prepared_nation_list_appends_new_vehicles_on_repeat(self):
        with tempfile.TemporaryDirectory() as temporary:
            with patch.object(asset_server, "PREPARED_DIR", Path(temporary)):
                first = asset_server.ET.fromstring("<Tank_A><id>1</id></Tank_A>")
                second = asset_server.ET.fromstring("<Tank_B><id>2</id></Tank_B>")
                asset_server._merge_prepared_nation_list("usa", [first])
                result = asset_server._merge_prepared_nation_list("usa", [second])
                prepared = asset_server._xml_root(
                    asset_server._prepared_list_path("usa").read_bytes()
                )
            self.assertEqual(result["added"], 1)
            self.assertEqual([node.tag for node in list(prepared)], ["Tank_A", "Tank_B"])

    def test_converted_archive_can_be_assembled_without_sha_validation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive_path = root / "A01_Tank.zip"
            staging = root / "staging"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("editor.json", json.dumps({
                    "technicalId": "A01_Tank", "nation": "usa"
                }))
                archive.writestr("vehicle.xml", "<vehicle/>")
                archive.writestr("list.xml", "<A01_Tank><id>1</id></A01_Tank>")
                archive.writestr("components/guns.xml", "<root/>")
            assembled = packaging._assemble_converted_archive(
                archive_path, staging, "A01_Tank", check_sha=False
            )
            self.assertTrue(assembled)
            self.assertTrue(
                (staging / "scripts" / "item_defs" / "vehicles" / "usa" / "A01_Tank.xml").is_file()
            )
            self.assertTrue((staging / "_lists" / "A01_Tank.xml").is_file())

    def test_assigned_internal_ids_are_written_to_list_fragments(self):
        with tempfile.TemporaryDirectory() as temporary:
            staging = Path(temporary)
            lists = staging / "_lists"
            lists.mkdir()
            fragment = lists / "A01_Tank.xml"
            fragment.write_text(
                '<root><A01_Tank><id>91</id></A01_Tank></root>',
                encoding="utf-8",
            )
            count = packaging._assign_internal_ids(staging, {"a01_tank": 7})
            self.assertEqual(count, 1)
            root = asset_server.ET.fromstring(fragment.read_bytes())
            self.assertEqual(root.findtext("A01_Tank/id"), "7")

    def test_assigned_internal_id_requires_a_matching_list_fragment(self):
        with tempfile.TemporaryDirectory() as temporary:
            staging = Path(temporary)
            (staging / "_lists").mkdir()
            with self.assertRaisesRegex(ValueError, "Не найдены list.xml"):
                packaging._assign_internal_ids(staging, {"missing_tank": 7})

    def test_nation_tree_parser_preserves_coordinates_and_parent_links(self):
        with tempfile.TemporaryDirectory() as temporary:
            tree_dir = Path(temporary)
            (tree_dir / "usa-tree.xml").write_text(
                "<root><nodes>"
                "<Root><row>1</row><column>1</column><lines><Child /></lines></Root>"
                "<Child><row>2</row><column>3</column></Child>"
                "</nodes></root>",
                encoding="utf-8",
            )
            with (
                patch.object(asset_server.config, "ORIGINAL_TECHTREE_DIR", tree_dir),
                patch.object(asset_server.config, "MODIFIED_TECHTREE_DIR", tree_dir / "modified"),
            ):
                rows = asset_server._tree_xml_nodes("usa")
            self.assertEqual(rows["root"]["gridRow"], 1)
            self.assertEqual(rows["root"]["treeChildren"], ["Child"])
            self.assertEqual(rows["child"]["gridColumn"], 3)
            self.assertEqual(rows["child"]["treeParents"], ["Root"])

    def test_module_unlock_edges_do_not_become_raw_xml_tree_edges(self):
        with tempfile.TemporaryDirectory() as temporary:
            tree_dir = Path(temporary)
            (tree_dir / "usa-tree.xml").write_text(
                "<root><nodes>"
                "<Root><row>1</row><column>1</column></Root>"
                "<Child><row>2</row><column>2</column></Child>"
                "</nodes></root>",
                encoding="utf-8",
            )
            archives = {
                "extracted_by_tech": {}, "extracted_by_archive": {},
                "converted_by_tech": {}, "converted_by_archive": {},
                "vehicle_res_by_tech": {
                    "root": {
                        "id": "RootArchive", "technicalId": "Root",
                        "name": "Root", "nation": "usa",
                        "moduleUnlocks": {"guns": {"Gun_A": "Child"}},
                    },
                },
                "vehicle_res_by_archive": {},
            }
            with (
                patch.object(asset_server.config, "ORIGINAL_TECHTREE_DIR", tree_dir),
                patch.object(asset_server.config, "MODIFIED_TECHTREE_DIR", tree_dir / "modified"),
                patch.object(asset_server, "_nation_archives", return_value=archives),
                patch.object(asset_server, "_read_id_grid", return_value=[None] * 256),
            ):
                rows = asset_server._tree_data("usa")
            by_id = {row["technicalId"]: row for row in rows}
            self.assertEqual(by_id["Root"]["treeChildren"], ["Child"])
            self.assertEqual(by_id["Root"]["treeChildrenXml"], [])
            self.assertEqual(by_id["Child"]["treeParents"], ["Root"])
            self.assertEqual(by_id["Child"]["treeParentsXml"], [])


    def test_legacy_list_merge_honours_internal_id_and_rejects_duplicate(self):
        target = asset_server.ET.fromstring(
            "<root><Existing><id>5</id></Existing></root>"
        )
        incoming = asset_server.ET.fromstring(
            "<NewTank><id>7</id></NewTank>"
        )
        status, assigned = asset_server.pack_engine._merge_list_entry(target, incoming)
        self.assertEqual((status, assigned), ("added", 7))
        duplicate = asset_server.ET.fromstring(
            "<OtherTank><id>5</id></OtherTank>"
        )
        with self.assertRaisesRegex(ValueError, "already used"):
            asset_server.pack_engine._merge_list_entry(target, duplicate)

    def test_model_preview_finds_unprocessed_visual_pair(self):
        self.assertEqual(
            asset_server._model_visual_primitive_pairs({
                "vehicles/ussr/Tank/normal/hull.visual",
                "vehicles/ussr/Tank/normal/hull.primitives",
            }),
            [("vehicles/ussr/Tank/normal/hull.visual",
              "vehicles/ussr/Tank/normal/hull.primitives")],
        )

    def test_asset_log_can_be_cleared_and_appended(self):
        with tempfile.TemporaryDirectory() as temporary:
            log_path = Path(temporary) / "asset_editor.log"
            with patch.object(asset_server, "LOG_FILE", log_path):
                log_path.write_text("stale", encoding="utf-8")
                asset_server._clear_asset_log()
                self.assertEqual(log_path.read_text(encoding="utf-8"), "")
                asset_server._append_log("model load failed")
                self.assertIn("model load failed", log_path.read_text(encoding="utf-8"))


    def test_conversion_remaps_list_localization_to_vehicle_domain(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            (source / "list.xml").write_text(
                "<root><Target><description>#usa_vehicles:description</description></Target></root>",
                encoding="utf-8",
            )
            (source / "text.po").write_bytes(write_po({
                ("usa_vehicles", "description"): "Translated vehicle description",
            }))

            engine_output = root / "engine"
            lists = engine_output / "_lists"
            lists.mkdir(parents=True)
            (lists / "Target.xml").write_text(
                "<root><Target><description>#Target:description</description></Target></root>",
                encoding="utf-8",
            )
            destination = root / "reshaped" / "Target"
            destination.parent.mkdir(parents=True)

            conversion._reshape_output(
                engine_output, destination, "Target", {"nation": "usa"},
                source, "source-digest",
            )

            entries = read_po((destination / "text.po").read_bytes())
            self.assertEqual(
                entries[("Target", "description")],
                "Translated vehicle description",
            )
            self.assertEqual(
                entries[("usa_vehicles", "description")],
                "Translated vehicle description",
            )

    def test_old_converted_vehicle_can_recover_description_from_extracted(self):
        with tempfile.TemporaryDirectory() as temporary:
            extracted = Path(temporary)
            archive_path = extracted / "Target.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr(
                    "list.xml",
                    "<root><Target><description>#usa_vehicles:description</description></Target></root>",
                )
                archive.writestr(
                    "text.po",
                    write_po({("usa_vehicles", "description"): "Original description"}),
                )
                archive.writestr("sha.json", json.dumps({"metadata": {"nation": "usa"}}))
            with patch.object(asset_server.config, "EXTRACTED_DIR", extracted):
                defaults = asset_server._source_display_defaults("Target")
        self.assertEqual(defaults["description"], "Original description")

    def test_vehicle_res_copy_creates_editable_archive_from_converted(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            converted = root / "Converted"
            vehicle_res = root / "VehicleRes"
            converted.mkdir()
            with zipfile.ZipFile(converted / "Target.zip", "w") as archive:
                archive.writestr("sha.json", json.dumps({"metadata": {"nation": "usa"}}))
                archive.writestr(
                    "list.xml",
                    "<root><Target><userString>#Target:name</userString>"
                    "<description>#Target:description</description><level>3</level></Target></root>",
                )
                archive.writestr(
                    "text.po",
                    write_po({
                        ("Target", "name"): "Target name",
                        ("Target", "description"): "Target description",
                    }),
                )
                archive.writestr("vehicle.xml", "<root/>")
            with (
                patch.object(asset_server.config, "CONVERTED_DIR", converted),
                patch.object(asset_server, "VALIDATED_DIR", vehicle_res),
                patch.object(asset_server, "_migrate_legacy_validated_archives"),
            ):
                result = asset_server._copy_vehicle_res("Target")
            self.assertTrue((vehicle_res / "Target.zip").is_file())
            with zipfile.ZipFile(vehicle_res / "Target.zip") as archive:
                editor = json.loads(archive.read("editor.json").decode("utf-8"))
            self.assertEqual(editor["description"], "Target description")
            self.assertEqual(result["path"], str(vehicle_res / "Target.zip"))

    def test_id_table_can_select_converted_and_vehicle_res_archives(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            converted = root / "Converted"
            vehicle_res = root / "VehicleRes"
            converted.mkdir()
            vehicle_res.mkdir()
            for archive_path in (
                converted / "ModifiedTank.zip",
                converted / "BaseTank.zip",
                vehicle_res / "ModifiedTank.zip",
            ):
                with zipfile.ZipFile(archive_path, "w") as archive:
                    archive.writestr("placeholder", b"x")
            slots = [None] * 256
            slots[5] = "ModifiedTank"
            slots[6] = "BaseTank"

            def vehicle_data(stage, model_id, include_collision=False):
                return {
                    "editor": {"nation": "usa", "technicalId": model_id, "name": model_id},
                    "metadata": {"nation": "usa"},
                }

            with (
                patch.object(asset_server, "NATIONS", [("usa", "США")]),
                patch.object(asset_server, "_read_id_grid", return_value=slots),
                patch.object(asset_server, "_read_vehicle_data", side_effect=vehicle_data),
                patch.object(asset_server, "VALIDATED_DIR", vehicle_res),
                patch.object(asset_server.config, "CONVERTED_DIR", converted),
                patch.object(asset_server, "_migrate_legacy_validated_archives"),
            ):
                records = asset_server._assigned_pack_records()

            stages = {row["archiveId"]: row["stage"] for row in records}
            self.assertEqual(stages, {
                "ModifiedTank": "vehicle-res",
                "BaseTank": "converted",
            })

    def test_tree_data_keeps_stock_nodes_without_any_archive(self):
        with tempfile.TemporaryDirectory() as temporary:
            tree_dir = Path(temporary)
            (tree_dir / "usa-tree.xml").write_text(
                "<root><nodes><Root><row>1</row><column>1</column>"
                "<lines><Child /></lines></Root><Child><row>2</row><column>2</column>"
                "</Child></nodes></root>",
                encoding="utf-8",
            )
            empty_stage = ({}, {})
            archives = {
                "extracted_by_tech": {}, "extracted_by_archive": {},
                "converted_by_tech": {}, "converted_by_archive": {},
                "vehicle_res_by_tech": {}, "vehicle_res_by_archive": {},
            }
            with (
                patch.object(asset_server.config, "ORIGINAL_TECHTREE_DIR", tree_dir),
                patch.object(asset_server.config, "MODIFIED_TECHTREE_DIR", tree_dir / "modified"),
                patch.object(asset_server, "_nation_archives", return_value=archives),
                patch.object(asset_server, "_read_id_grid", return_value=[None] * 256),
            ):
                rows = asset_server._tree_data("usa")
            by_id = {row["technicalId"]: row for row in rows}
            self.assertEqual(set(by_id), {"Root", "Child"})
            self.assertEqual(by_id["Root"]["treeChildren"], ["Child"])
            self.assertFalse(by_id["Child"]["validated"])
            self.assertEqual(by_id["Child"]["status"], "missing")

    def test_tree_archive_index_filters_by_selected_nation(self):
        with tempfile.TemporaryDirectory() as temporary:
            extracted = Path(temporary)
            for name, nation in (("A01_Tank", "usa"), ("G01_Tank", "germany")):
                with zipfile.ZipFile(extracted / f"{name}.zip", "w") as archive:
                    archive.writestr(
                        "sha.json",
                        json.dumps({"metadata": {"nation": nation}}),
                    )
                    archive.writestr(
                        "editor.json",
                        json.dumps({
                            "nation": nation, "technicalId": name,
                            "name": name, "description": "Description",
                        }),
                    )
            with patch.object(asset_server.config, "EXTRACTED_DIR", extracted):
                by_tech, by_archive = asset_server._stage_index("extracted", "usa")
        self.assertEqual(set(by_tech), {"a01_tank"})
        self.assertEqual(set(by_archive), {"a01_tank"})


    def test_tree_data_excludes_archive_ids_missing_from_nation_xml(self):
        stock = {
            "technicalId": "Root", "gridRow": 1, "gridColumn": 1,
            "treeChildren": [], "treeParents": [],
        }
        archives = {
            "extracted_by_tech": {}, "extracted_by_archive": {},
            "converted_by_tech": {}, "converted_by_archive": {
                "CustomTank": {"id": "CustomTank", "technicalId": "CustomTank", "nation": "usa"},
            },
            "vehicle_res_by_tech": {}, "vehicle_res_by_archive": {},
        }
        with (
            patch.object(asset_server, "_tree_xml_nodes", return_value={"root": stock}),
            patch.object(asset_server, "_nation_archives", return_value=archives),
            patch.object(asset_server, "_read_id_grid", return_value=[None] * 256),
        ):
            rows = asset_server._tree_data("usa")
        self.assertEqual([row["technicalId"] for row in rows], ["Root"])

    def test_module_fields_have_russian_labels_and_stable_xml_paths(self):
        root = asset_server.ET.fromstring(
            "<Gun><reloadTime>8.5</reloadTime><clipCapacity>6</clipCapacity></Gun>"
        )
        fields = asset_server._flatten_fields(root)
        by_name = {field["name"]: field for field in fields}
        self.assertEqual(by_name["reloadTime"]["label"], "Время перезарядки")
        self.assertIn("reloadTime[0]", by_name["reloadTime"]["xmlPath"])
        self.assertEqual(by_name["clipCapacity"]["label"], "Размер барабана")
        self.assertTrue(by_name["clipCapacity"]["description"])

    def test_named_xml_paths_can_create_and_clear_optional_module_fields(self):
        root = asset_server.ET.fromstring("<Gun><reloadTime>8.5</reloadTime></Gun>")
        self.assertTrue(asset_server._set_named_xml_path(root, "clipCapacity[0]", "6"))
        self.assertEqual(root.findtext("clipCapacity"), "6")
        self.assertTrue(asset_server._set_named_xml_path(root, "clipCapacity[0]", ""))
        self.assertIsNone(root.find("clipCapacity"))

    def test_module_relationships_read_guns_and_shells(self):
        turret = asset_server.ET.fromstring(
            "<Turret_A><guns><Gun_A>shared</Gun_A><Gun_B>shared</Gun_B></guns></Turret_A>"
        )
        gun = asset_server.ET.fromstring(
            "<Gun_A><shells><Shell_AP>shared</Shell_AP><Shell_HE>shared</Shell_HE></shells></Gun_A>"
        )
        self.assertEqual(
            asset_server._module_child_links(turret, "turrets"),
            {"guns": ["Gun_A", "Gun_B"]},
        )
        self.assertEqual(
            asset_server._module_child_links(gun, "guns"),
            {"shells": ["Shell_AP", "Shell_HE"]},
        )

    def test_model_preview_prefers_lod1_when_it_is_available(self):
        names = {
            "vehicles/ussr/Tank/normal/lod0/hull.visual",
            "vehicles/ussr/Tank/normal/lod0/hull.primitives",
            "vehicles/ussr/Tank/normal/lod1/hull.visual",
            "vehicles/ussr/Tank/normal/lod1/hull.primitives",
        }
        self.assertEqual(
            asset_server._model_visual_primitive_pairs(names),
            [(
                "vehicles/ussr/Tank/normal/lod1/hull.visual",
                "vehicles/ussr/Tank/normal/lod1/hull.primitives",
            )],
        )

    def test_module_parameter_override_creates_optional_clip_field(self):
        files = {
            "components/guns.xml": b"""<root><ids><Gun_A>37</Gun_A></ids><shared>
                <Gun_A><reloadTime>8.5</reloadTime></Gun_A>
            </shared></root>""",
        }
        asset_server._write_component_overrides(files, {
            "moduleValues": {
                "guns": {"component-xml:Gun_A:clipCapacity[0]": "6"}
            }
        })
        root = asset_server.ET.fromstring(files["components/guns.xml"])
        self.assertEqual(root.findtext("shared/Gun_A/clipCapacity"), "6")

    def test_module_links_write_guns_into_turrets_and_shells_into_guns(self):
        files = {
            "components/turrets.xml": b"""<root><shared>
                <Turret_A><weight>10</weight></Turret_A>
            </shared></root>""",
            "components/guns.xml": b"""<root><shared>
                <Gun_A><reloadTime>8</reloadTime></Gun_A>
                <Gun_B><reloadTime>9</reloadTime></Gun_B>
            </shared></root>""",
            "components/shells.xml": b"""<root><Shell_AP><damage>240</damage></Shell_AP>
                <Shell_HE><damage>320</damage></Shell_HE></root>""",
        }
        asset_server._apply_module_links(files, {
            "moduleLinks": {
                "turrets": {"Turret_A": {"guns": ["Gun_A", "Gun_B"]}},
                "guns": {"Gun_A": {"shells": ["Shell_AP", "Shell_HE"]}},
            }
        })
        turret_root = asset_server.ET.fromstring(files["components/turrets.xml"])
        gun_root = asset_server.ET.fromstring(files["components/guns.xml"])
        turret_node = next(
            node for node in turret_root.iter()
            if asset_server._module_id(node).casefold() == "turret_a"
        )
        guns_node = next(
            child for child in list(turret_node)
            if asset_server._local_name(child.tag) == "guns"
        )
        self.assertEqual(
            [asset_server._module_id(child) for child in list(guns_node)],
            ["Gun_A", "Gun_B"],
        )
        self.assertEqual(guns_node[0].text, "shared")
        gun_node = next(
            node for node in gun_root.iter()
            if asset_server._module_id(node).casefold() == "gun_a"
        )
        shells_node = next(
            child for child in list(gun_node)
            if asset_server._local_name(child.tag) == "shells"
        )
        self.assertEqual(shells_node[-1].text, "shared")

    def test_module_copy_and_delete_updates_catalogue_ids(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            archive_path = directory / "Tank.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("components/guns.xml", """<root><ids><Gun_A>37</Gun_A></ids><shared>
                    <Gun_A><reloadTime>8</reloadTime></Gun_A>
                    </shared></root>""")
                archive.writestr(
                    "components/turrets.xml",
                    """<root><shared><Turret_A><guns>
                    <Gun_B>shared</Gun_B></guns></Turret_A></shared></root>""",
                )
                archive.writestr("vehicle.xml", "<root/>")
                archive.writestr("editor.json", json.dumps({
                    "moduleSelection": {"guns": "Gun_A"},
                    "moduleLinks": {"turrets": {"Turret_A": {"guns": ["Gun_A", "Gun_B"]}}},
                }))
                archive.writestr("sha.json", "{}")
            with patch.object(asset_server, "VALIDATED_DIR", directory):
                added = asset_server._edit_module_record("Tank", "guns", "Gun_A", "add", "Gun_B")
                with zipfile.ZipFile(archive_path) as archive:
                    copied = asset_server.ET.fromstring(archive.read("components/guns.xml"))
                    editor = json.loads(archive.read("editor.json"))
                self.assertEqual(copied.findtext("ids/Gun_B"), "38")
                self.assertEqual(copied.findtext("shared/Gun_B/reloadTime"), "8")
                self.assertEqual(editor["moduleSelection"]["guns"], "Gun_B")
                self.assertEqual(added["moduleId"], "Gun_B")
                asset_server._edit_module_record("Tank", "guns", "Gun_B", "delete")
                with zipfile.ZipFile(archive_path) as archive:
                    deleted = asset_server.ET.fromstring(archive.read("components/guns.xml"))
                    turret_deleted = asset_server.ET.fromstring(archive.read("components/turrets.xml"))
                    editor_deleted = json.loads(archive.read("editor.json"))
                self.assertIsNone(deleted.find("ids/Gun_B"))
                self.assertIsNone(deleted.find("shared/Gun_B"))
                self.assertIsNone(turret_deleted.find("shared/Turret_A/guns/Gun_B"))
                self.assertEqual(editor_deleted["moduleLinks"]["turrets"]["Turret_A"]["guns"], ["Gun_A"])
                asset_server._edit_module_record("Tank", "guns", "Gun_A", "delete")
                with zipfile.ZipFile(archive_path) as archive:
                    final_catalogue = asset_server.ET.fromstring(archive.read("components/guns.xml"))
                self.assertIsNone(final_catalogue.find("ids/Gun_A"))
                self.assertIsNone(final_catalogue.find("shared/Gun_A"))

    def test_add_tree_to_id_grid_replaces_old_assignments_with_whole_tree(self):
        with tempfile.TemporaryDirectory() as temporary:
            rows = [
                {
                    "id": "TreeB", "archiveId": "TreeB", "technicalId": "TreeB",
                    "converted": True, "gridRow": 2, "gridColumn": 1,
                },
                {
                    "id": "TreeA", "archiveId": "TreeA", "technicalId": "TreeA",
                    "converted": True, "gridRow": 1, "gridColumn": 2,
                },
            ]
            slots = [None] * 256
            slots[0] = "OldManualVehicle"
            with (
                patch.object(asset_server, "NATIONS", [("usa", "USA")]),
                patch.object(asset_server, "ID_GRID_DIR", Path(temporary)),
                patch.object(asset_server, "_read_id_grid", return_value=slots),
                patch.object(asset_server, "_tree_data", return_value=rows),
            ):
                result = asset_server._add_tree_to_id_grid("usa")
                saved = json.loads(
                    (Path(temporary) / "usa.json").read_text(encoding="utf-8")
                )["slots"]

            self.assertEqual(saved[0], "TreeA")
            self.assertEqual(saved[1], "TreeB")
            self.assertEqual(sum(value is not None for value in saved), 2)
            self.assertEqual(result["addedCount"], 2)
            self.assertTrue(result["replacedPreviousAssignments"])

    def test_add_tree_to_id_grid_does_not_write_partial_tree(self):
        with tempfile.TemporaryDirectory() as temporary:
            slots = [None] * 256
            rows = [
                {
                    "id": "TreeA", "archiveId": "TreeA", "technicalId": "TreeA",
                    "converted": True, "gridRow": 1, "gridColumn": 1,
                },
                {
                    "id": "MissingTank", "archiveId": "", "technicalId": "MissingTank",
                    "converted": False, "gridRow": 2, "gridColumn": 1,
                },
            ]
            id_path = Path(temporary) / "usa.json"
            original = {"nation": "usa", "slots": slots}
            id_path.write_text(json.dumps(original), encoding="utf-8")
            with (
                patch.object(asset_server, "NATIONS", [("usa", "USA")]),
                patch.object(asset_server, "ID_GRID_DIR", Path(temporary)),
                patch.object(asset_server, "_read_id_grid", return_value=slots),
                patch.object(asset_server, "_tree_data", return_value=rows),
            ):
                with self.assertRaisesRegex(ValueError, "MissingTank"):
                    asset_server._add_tree_to_id_grid("usa")
            self.assertEqual(json.loads(id_path.read_text(encoding="utf-8")), original)

    def test_prepare_pack_writes_only_id_grid_entries_to_nation_list(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            converted = root / "Converted"
            converted.mkdir()
            selected_archive = converted / "SelectedTank.zip"
            unassigned_archive = converted / "UnassignedTank.zip"
            list_payload = (
                "<root><SelectedTank><id>91</id></SelectedTank></root>"
            )
            for archive_path in (selected_archive, unassigned_archive):
                with zipfile.ZipFile(archive_path, "w") as archive:
                    archive.writestr("list.xml", list_payload)

            prepared_dir = root / "Prepared"
            stale_list = (
                prepared_dir / "scripts" / "item_defs" / "vehicles" / "usa" / "list.xml"
            )
            stale_list.parent.mkdir(parents=True, exist_ok=True)
            stale_list.write_text(
                "<root><StaleVehicle><id>55</id></StaleVehicle></root>",
                encoding="utf-8",
            )
            record = {
                "nation": "usa", "internalId": 3,
                "archiveId": "SelectedTank", "technicalId": "SelectedTank",
                "stage": "converted", "source": selected_archive, "error": "",
            }
            with (
                patch.object(asset_server, "NATIONS", [("usa", "USA")]),
                patch.object(asset_server, "PREPARED_DIR", prepared_dir),
                patch.object(asset_server.config, "CONVERTED_DIR", converted),
                patch.object(asset_server, "VALIDATED_DIR", root / "VehicleRes"),
                patch.object(asset_server, "_assigned_pack_records", return_value=[record]),
            ):
                result = asset_server._run_prepare_pack()
                prepared = asset_server._xml_root(stale_list.read_bytes())

            self.assertEqual(result["selectedArchives"], 1)
            self.assertEqual(result["preparedArchives"], 1)
            self.assertEqual(
                [(node.tag, node.findtext("id")) for node in list(prepared)],
                [("SelectedTank", "3")],
            )

    def test_run_pack_uses_only_assigned_id_grid_archives(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            selected_archive = root / "SelectedTank.zip"
            with zipfile.ZipFile(selected_archive, "w") as archive:
                archive.writestr(
                    "list.xml",
                    "<root><SelectedTank><id>91</id></SelectedTank></root>",
                )
            record = {
                "nation": "usa", "internalId": 7,
                "archiveId": "SelectedTank", "technicalId": "SelectedTank",
                "stage": "converted", "source": selected_archive, "error": "",
            }
            captured = {}

            def fake_pack(**kwargs):
                captured["archive_names"] = sorted(
                    path.name for path in kwargs["converted_dir"].glob("*.zip")
                )
                captured["internal_ids"] = kwargs["internal_ids"]
                captured["prepared_lists"] = sorted(
                    path.relative_to(kwargs["prepared_lists_dir"]).as_posix()
                    for path in kwargs["prepared_lists_dir"].rglob("list.xml")
                )
                return {"packed": True}

            prepared_dir = root / "Prepared"
            with (
                patch.object(asset_server, "_assigned_pack_records", return_value=[record]),
                patch.object(asset_server, "PREPARED_DIR", prepared_dir),
                patch.object(asset_server, "VALIDATED_DIR", root / "VehicleRes"),
                patch.object(asset_server.config, "CONVERTED_DIR", root / "Converted"),
                patch.object(asset_server.config, "LEGACY_CLIENT_PATH", root / "legacy"),
                patch.object(asset_server.config, "LEGACY_RES_MODS_VERSION", root / "res_mods" / "0.9.22.0.1"),
                patch.object(asset_server.config, "OUTPUT_DIR", root / "Output"),
                patch.object(asset_server.packaging, "pack_all", side_effect=fake_pack),
            ):
                result = asset_server._run_pack()

            self.assertEqual(captured["archive_names"], ["SelectedTank.zip"])
            self.assertEqual(captured["internal_ids"], {"selectedtank": 7})
            self.assertEqual(captured["prepared_lists"], ["usa/list.xml"])
            self.assertEqual(result["selectedArchives"], 1)
            self.assertEqual(result["preparedLists"], 1)
            self.assertFalse((root / "Output" / "PackInput").exists())

    def test_id_grid_pool_keeps_converted_archives_outside_the_nation_tree(self):
        archive = {
            "id": "CustomTank", "technicalId": "CustomTank",
            "name": "Custom Tank", "nation": "usa", "tier": 5,
            "gridRow": 5, "gridColumn": 2, "stage": "converted",
        }
        archives = {
            "converted_by_archive": {"customtank": archive},
            "vehicle_res_by_archive": {},
        }
        with (
            patch.object(asset_server, "_read_id_grid", return_value=[None] * 256),
            patch.object(asset_server, "_nation_archives", return_value=archives),
        ):
            result = asset_server._id_grid_data("usa")
        self.assertEqual([row["id"] for row in result["vehicles"]], ["CustomTank"])
        self.assertEqual(result["vehicles"][0]["sourceStage"], "converted")


    def test_model_preview_keeps_lod0_parts_without_lod1_equivalents(self):
        names = {
            "vehicles/usa/Tank/normal/lod0/hull.visual",
            "vehicles/usa/Tank/normal/lod0/hull.primitives",
            "vehicles/usa/Tank/normal/lod1/hull.visual",
            "vehicles/usa/Tank/normal/lod1/hull.primitives",
            "vehicles/usa/Tank/normal/lod0/turret.visual",
            "vehicles/usa/Tank/normal/lod0/turret.primitives",
        }
        pairs = asset_server._model_visual_primitive_pairs(names)
        self.assertEqual(len(pairs), 2)
        self.assertTrue(any("lod1/hull.visual" in visual for visual, _primitive in pairs))
        self.assertTrue(any("lod0/turret.visual" in visual for visual, _primitive in pairs))


    def test_tree_source_prefers_modified_and_falls_back_to_original(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            original = root / "original"
            modified = root / "modified"
            original.mkdir()
            original_file = original / "usa-tree.xml"
            original_file.write_text(
                "<root><nodes><Root><row>1</row><column>1</column>"
                "<lines><Child /></lines></Root><Child><row>2</row><column>2</column>"
                "</Child></nodes></root>",
                encoding="utf-8",
            )
            original_bytes = original_file.read_bytes()
            with (
                patch.object(asset_server.config, "ORIGINAL_TECHTREE_DIR", original),
                patch.object(asset_server.config, "MODIFIED_TECHTREE_DIR", modified),
            ):
                self.assertEqual(asset_server._tech_tree_source_path("usa"), original_file)
                before = asset_server._tree_xml_nodes("usa")
                self.assertEqual(before["root"]["treeChildrenXml"], ["Child"])
                result = asset_server._save_tech_tree("usa", [
                    {"technicalId": "Root", "gridRow": 3, "gridColumn": 4,
                     "treeChildren": ["Child"]},
                    {"technicalId": "Child", "gridRow": 5, "gridColumn": 6,
                     "treeChildren": []},
                ])
                modified_file = modified / "usa-tree.xml"
                self.assertTrue(modified_file.is_file())
                self.assertEqual(result["source"], "modified")
                self.assertEqual(asset_server._tech_tree_source_path("usa"), modified_file)
                self.assertEqual(original_file.read_bytes(), original_bytes)
                after = asset_server._tree_xml_nodes("usa")
                self.assertEqual(after["root"]["gridRow"], 3)
                self.assertEqual(after["root"]["gridColumn"], 4)
                self.assertEqual(after["root"]["treeChildrenXml"], ["Child"])
                self.assertEqual(after["child"]["gridRow"], 5)
                asset_server._save_tech_tree("usa", [
                    {"technicalId": "Root", "gridRow": 7, "gridColumn": 8,
                     "treeChildren": []},
                    {"technicalId": "Child", "gridRow": 5, "gridColumn": 6,
                     "treeChildren": []},
                ])
                self.assertEqual(original_file.read_bytes(), original_bytes)
                self.assertEqual(asset_server._tree_xml_nodes("usa")["root"]["gridRow"], 7)

    def test_missing_tree_returns_empty_without_undefined_reference(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with (
                patch.object(asset_server.config, "ORIGINAL_TECHTREE_DIR", root / "original"),
                patch.object(asset_server.config, "MODIFIED_TECHTREE_DIR", root / "modified"),
            ):
                self.assertEqual(asset_server._tree_xml_nodes("usa"), {})


    def test_tree_data_adds_assigned_ids_missing_from_stock_xml(self):
        stock_nodes = {
            "stocktank": {
                "technicalId": "StockTank",
                "gridRow": 1,
                "gridColumn": 1,
                "treeChildren": [],
                "treeParents": [],
                "treeChildrenXml": [],
                "treeParentsXml": [],
            }
        }
        empty_archives = {
            "extracted_by_tech": {},
            "extracted_by_archive": {},
            "converted_by_tech": {},
            "converted_by_archive": {},
            "vehicle_res_by_tech": {},
            "vehicle_res_by_archive": {},
        }
        with (
            patch.object(asset_server, "_tree_xml_nodes", return_value=stock_nodes),
            patch.object(asset_server, "_nation_archives", return_value=empty_archives),
            patch.object(asset_server, "_read_id_grid", return_value=["AssignedArchive"] + [None] * 255),
        ):
            rows = asset_server._tree_data("usa")

        by_id = {row["technicalId"]: row for row in rows}
        self.assertEqual(set(by_id), {"StockTank", "AssignedArchive"})
        self.assertFalse(by_id["StockTank"]["hasIdSlot"])
        self.assertTrue(by_id["AssignedArchive"]["hasIdSlot"])
        self.assertFalse(by_id["AssignedArchive"]["converted"])

    def test_tech_tree_ui_filters_to_assigned_vehicles_and_uses_point_modes(self):
        app_js = (asset_server.ASSET_DIR / "app.js").read_text(encoding="utf-8")
        index_html = (asset_server.ASSET_DIR / "index.html").read_text(encoding="utf-8")

        self.assertIn("state.techRows.filter(row => row.hasIdSlot)", app_js)
        self.assertIn('data-tech-port="in"', app_js)
        self.assertIn('data-tech-port="out"', app_js)
        self.assertIn('id="tech-mode-toggle"', index_html)
        self.assertNotIn("Связи дерева", index_html)
        self.assertIn("state.techMode = state.techMode === \"add\" ? \"delete\" : \"add\"", app_js)



    def test_asset_editor_console_is_shared_and_has_a_fixed_size(self):
        app_js = (asset_server.ASSET_DIR / "app.js").read_text(encoding="utf-8")
        index_html = (asset_server.ASSET_DIR / "index.html").read_text(encoding="utf-8")
        app_css = (asset_server.ASSET_DIR / "app.css").read_text(encoding="utf-8")

        self.assertEqual(index_html.count('id="job-log"'), 1)
        self.assertEqual(index_html.count('id="packing-destination"'), 1)
        console_position = index_html.index('class="panel app-console"')
        packing_view_position = index_html.index('id="view-packing"')
        self.assertGreater(console_position, packing_view_position)
        self.assertIn(".app-console {", app_css)
        self.assertIn("height: 190px;", app_css)
        self.assertIn("position: sticky;", app_css)
        self.assertIn("function setText(selector, value)", app_js)
        self.assertIn("if (!element) return null;", app_js)
        self.assertIn('setText("#packing-destination"', app_js)

    def test_pack_logs_assignments_input_archives_and_final_destination(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive_path = root / "SelectedTank.zip"
            archive_path.write_bytes(b"selected archive")
            output_dir = root / "Output"
            record = {
                "nation": "usa", "internalId": 7,
                "archiveId": "SelectedTank", "technicalId": "SelectedTank",
                "stage": "converted", "source": archive_path, "error": "",
            }
            output = io.StringIO()

            with (
                patch.object(asset_server, "_assigned_pack_records", return_value=[record]),
                patch.object(asset_server, "_run_prepare_pack", return_value={
                    "preparedArchives": 1, "nations": []
                }),
                patch.object(asset_server.packaging, "pack_all", return_value=0),
                patch.object(asset_server.config, "OUTPUT_DIR", output_dir),
                patch.object(asset_server.config, "LEGACY_CLIENT_PATH", root / "legacy"),
                patch.object(
                    asset_server.config, "LEGACY_RES_MODS_VERSION",
                    root / "legacy" / "res_mods" / "0.9.22.0.1",
                ),
                patch.object(asset_server, "VALIDATED_DIR", root / "VehicleRes"),
                redirect_stdout(output),
            ):
                result = asset_server._run_pack()

            log = output.getvalue()
            self.assertIn("[PACK][START]", log)
            self.assertIn("[PACK][ASSIGNMENT] usa · ID=7", log)
            self.assertIn("[PACK][INPUT][1/1]", log)
            self.assertIn("[PACK][ENGINE][DONE]", log)
            self.assertIn("[PACK][DESTINATION]", log)
            self.assertEqual(result["selectedArchives"], 1)
            self.assertEqual(result["preparedLists"], 1)
            self.assertFalse((output_dir / "PackInput").exists())



if __name__ == "__main__":
    unittest.main()
