import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import xml_converter


class VehicleHitTesterXmlTests(unittest.TestCase):
    def test_new_vehicle_xml_preserves_every_legacy_hit_tester_reference(self):
        repository_root = Path(__file__).resolve().parents[1]
        source_path = (
            "scripts.pkg/scripts/item_defs/vehicles/ussr/R155_Object_277.xml"
        )
        source_file = (
            repository_root / "xml_demo" / "new" / source_path
        )
        source_payload = source_file.read_bytes()
        readable_payload, _representation = (
            xml_converter.unpack_xml_with_namespace_recovery(source_payload)
        )
        source_root = ET.fromstring(readable_payload)

        schema = xml_converter.load_embedded_legacy_schema()
        component_root = (
            repository_root / "xml_demo" / "new" /
            "scripts.pkg" / "scripts" / "item_defs" / "vehicles"
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            package = Path(temp_dir) / "components.zip"
            with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as archive:
                for component_file in component_root.rglob("*.xml"):
                    if component_file.parent.name != "components":
                        continue
                    relative = component_file.relative_to(
                        repository_root / "xml_demo" / "new" / "scripts.pkg"
                    )
                    archive.write(component_file, relative.as_posix())
            weight_index = xml_converter.build_component_weight_index([package])
        transformed = xml_converter.transform_vehicle_xml(
            readable_payload, schema, source_path,
            component_weight_index=weight_index,
        )
        validation = xml_converter.validate_legacy_xml(
            transformed.xml_bytes, schema, source_path
        )
        self.assertTrue(validation.get("valid"), validation)

        output_root = ET.fromstring(transformed.xml_bytes)

        def hit_tester_refs(root):
            refs = []
            parents = {
                child: parent
                for parent in root.iter()
                for child in list(parent)
            }
            for hit_tester in root.iter("hitTester"):
                parent = parents.get(hit_tester)
                component_path = []
                while parent is not None and parent is not root:
                    component_path.append(parent.tag)
                    parent = parents.get(parent)
                component_path.reverse()
                refs.append((
                    tuple(component_path),
                    (hit_tester.findtext("collisionModelServer") or "").strip(),
                    (hit_tester.findtext("collisionModelClient") or "").strip(),
                ))
            return sorted(refs)

        source_refs = hit_tester_refs(source_root)
        output_refs = hit_tester_refs(output_root)
        self.assertEqual(len(source_refs), 4, source_refs)
        self.assertEqual(output_refs, source_refs)
        self.assertTrue(all(server and client for _path, server, client in output_refs))


if __name__ == "__main__":
    unittest.main()
