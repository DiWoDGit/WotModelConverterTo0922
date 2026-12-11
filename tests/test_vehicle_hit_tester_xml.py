import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules import xml_converter


class VehicleHitTesterXmlTests(unittest.TestCase):
    def test_new_vehicle_xml_preserves_old_hit_tester_links_for_archive_pairs(self):
        repository_root = Path(__file__).resolve().parents[1]
        new_xml_root = (
            repository_root / "tests" / "fixtures" / "xml_demo" / "new" / "scripts.pkg" /
            "scripts" / "item_defs" / "vehicles" / "china"
        )
        old_xml_root = (
            repository_root / "tests" / "fixtures" / "xml_demo" / "old" / "scripts.pkg" /
            "scripts" / "item_defs" / "vehicles" / "china"
        )
        package_root = (
            repository_root / "tests" / "fixtures" / "xml_demo" / "new" /
            "scripts.pkg" / "scripts" / "item_defs" / "vehicles"
        )
        vehicle_ids = (
            "Ch19_121",
            "Ch22_113",
            "Ch22_113_Beijing_Opera",
            "Ch25_121_mod_1971B",
            "Ch29_Type_62C_prot",
            "Ch41_WZ_111_5A",
        )

        def read_xml(path):
            payload = path.read_bytes()
            readable, _representation = (
                xml_converter.unpack_xml_with_namespace_recovery(payload)
            )
            return readable

        def hit_tester_refs(payload):
            root = ET.fromstring(payload)
            return sorted(
                (
                    (node.findtext("collisionModelServer") or "").strip(),
                    (node.findtext("collisionModelClient") or "").strip(),
                )
                for node in root.iter("hitTester")
            )

        def armor_values(payload):
            root = ET.fromstring(payload)
            values = []

            def visit(node, path=(), inside_armor=False):
                name = str(node.tag).rsplit("}", 1)[-1].rsplit(":", 1)[-1]
                next_path = path + (name,)
                inside = inside_armor or name.casefold() == "armor"
                value = (node.text or "").strip()
                if inside and value:
                    try:
                        numeric = float(value)
                        value = format(numeric, ".9g")
                    except ValueError:
                        pass
                    values.append(("/".join(next_path), value))
                for child in list(node):
                    visit(child, next_path, inside)

            visit(root)
            return values

        schema = xml_converter.load_embedded_legacy_schema()
        with tempfile.TemporaryDirectory() as temp_dir:
            package = Path(temp_dir) / "components.zip"
            with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as archive:
                for component_file in package_root.rglob("*.xml"):
                    if component_file.parent.name != "components":
                        continue
                    relative = component_file.relative_to(
                        repository_root / "tests" / "fixtures" / "xml_demo" / "new" / "scripts.pkg"
                    )
                    archive.write(component_file, relative.as_posix())
            weight_index = xml_converter.build_component_weight_index([package])

        for vehicle_id in vehicle_ids:
            source_path = (
                "scripts.pkg/scripts/item_defs/vehicles/china/"
                + vehicle_id + ".xml"
            )
            source_payload = read_xml(new_xml_root / (vehicle_id + ".xml"))
            legacy_payload = read_xml(old_xml_root / (vehicle_id + ".xml"))
            source_refs = hit_tester_refs(source_payload)
            old_refs = hit_tester_refs(legacy_payload)

            transformed = xml_converter.transform_vehicle_xml(
                source_payload, schema, source_path,
                component_weight_index=weight_index,
            )
            validation = xml_converter.validate_legacy_xml(
                transformed.xml_bytes, schema, source_path
            )
            self.assertTrue(validation.get("valid"), (vehicle_id, validation))

            output_refs = hit_tester_refs(transformed.xml_bytes)
            self.assertEqual(len(source_refs), 4, vehicle_id)
            self.assertEqual(output_refs, source_refs, vehicle_id)
            self.assertEqual(output_refs, old_refs, vehicle_id)
            source_armor = armor_values(source_payload)
            output_armor = armor_values(transformed.xml_bytes)
            output_armor_counts = {}
            for entry in output_armor:
                output_armor_counts[entry] = output_armor_counts.get(entry, 0) + 1
            for entry in source_armor:
                self.assertGreater(
                    output_armor_counts.get(entry, 0), 0,
                    (vehicle_id, entry),
                )
            self.assertTrue(source_armor, vehicle_id)
            self.assertTrue(
                all(server and client for server, client in output_refs),
                vehicle_id,
            )
            self.assertTrue(
                all("/collision/" in server and "/collision_client/" not in server
                    for server, _client in output_refs),
                (vehicle_id, output_refs),
            )
            self.assertTrue(
                all("/collision_client/" in client
                    for _server, client in output_refs),
                (vehicle_id, output_refs),
            )


if __name__ == "__main__":
    unittest.main()
