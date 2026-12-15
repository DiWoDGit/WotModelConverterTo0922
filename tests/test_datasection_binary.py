import base64
import struct
import unittest
import xml.etree.ElementTree as ET
from pathlib import PurePosixPath

from modules.model_converter import (
    BIGWORLD_PACKED_MAGIC,
    _leaf_bytes,
    _leaf_type,
    decode_datasection,
    encode_datasection,
    make_collision_model,
    make_collision_visual,
    repack_legacy_model_payload,
    _repack_legacy_model_payload_with_root,
    visual_geometry_refs,
)


class BigWorldDataSectionBinaryTests(unittest.TestCase):
    def test_boolean_false_uses_empty_binary_leaf_and_true_uses_one_byte(self):
        root = ET.Element("root")
        false_leaf = ET.SubElement(root, "falseValue")
        false_leaf.text = "false"
        false_leaf.set("_bw_type", "4")
        true_leaf = ET.SubElement(root, "trueValue")
        true_leaf.text = "true"
        true_leaf.set("_bw_type", "4")

        self.assertEqual(_leaf_bytes(false_leaf), (4, b""))
        self.assertEqual(_leaf_bytes(true_leaf), (4, b"\x01"))

        decoded = decode_datasection(encode_datasection(root), preserve_types=True)
        self.assertEqual(_leaf_bytes(decoded.find("falseValue")), (4, b""))
        self.assertEqual(_leaf_bytes(decoded.find("trueValue")), (4, b"\x01"))

    def test_packed_writer_preserves_nested_values_and_bigworld_leaf_types(self):
        root = ET.Element("root")
        render_set = ET.SubElement(root, "renderSet")
        world_space = ET.SubElement(render_set, "treatAsWorldSpaceObject")
        world_space.text = "0"
        world_space.set("_bw_type", "4")

        geometry = ET.SubElement(render_set, "geometry")
        vertices = ET.SubElement(geometry, "vertices")
        vertices.text = "vertices"
        vertices.set("_bw_type", "5")
        ET.SubElement(geometry, "primitive").text = "indices"

        payload = encode_datasection(root)

        self.assertEqual(struct.unpack_from("<I", payload, 0)[0], BIGWORLD_PACKED_MAGIC)
        self.assertEqual(payload[4], 0)

        parsed = decode_datasection(payload, preserve_types=True)
        parsed_vertices = parsed.find("renderSet/geometry/vertices")
        parsed_world_space = parsed.find("renderSet/treatAsWorldSpaceObject")

        self.assertEqual(_leaf_type(parsed_vertices), 5)
        self.assertEqual(
            _leaf_bytes(parsed_vertices)[1], base64.b64decode("vertices")
        )
        self.assertEqual(_leaf_type(parsed_world_space), 4)
        self.assertEqual(visual_geometry_refs(parsed), {"vertices", "indices"})

    def test_repack_helper_returns_the_validated_packed_tree(self):
        root = ET.Element("root")
        ET.SubElement(root, "nodelessVisual").text = (
            "vehicles/russian/Test/collision_client/Hull"
        )
        source = ET.tostring(root, encoding="utf-8")

        packed, normalized = _repack_legacy_model_payload_with_root(source)

        self.assertEqual(packed, repack_legacy_model_payload(source))
        self.assertEqual(
            "vehicles/russian/Test/collision_client/Hull",
            normalized.findtext("nodelessVisual"),
        )
        self.assertEqual(
            normalized.findtext("nodelessVisual"),
            decode_datasection(packed, preserve_types=True).findtext("nodelessVisual"),
        )

    def test_xml_model_is_repacked_as_a_legacy_bigworld_datasection(self):
        root = ET.Element("root")
        ET.SubElement(root, "nodefullVisual").text = (
            "vehicles/russian/Test/normal/lod0/Chassis"
        )
        source = ET.tostring(root, encoding="utf-8")

        packed = repack_legacy_model_payload(source)

        self.assertEqual(struct.unpack_from("<I", packed, 0)[0], BIGWORLD_PACKED_MAGIC)
        decoded = decode_datasection(packed, preserve_types=True)
        self.assertEqual(
            decoded.findtext("nodefullVisual"),
            "vehicles/russian/Test/normal/lod0/Chassis",
        )
        self.assertNotEqual(packed, source)


    def test_nested_sections_advance_parent_child_offsets(self):
        visual_link = "vehicles/russian/Test/collision_client/Hull"
        payload = make_collision_model(
            ((-1.0, -2.0, -3.0), (1.0, 2.0, 3.0)),
            canonical_root=PurePosixPath("vehicles/russian/Test"),
            rel_stem=PurePosixPath("collision_client/Hull"),
            material_names=["metal"],
        )

        # Parse only the root section header independently of the project reader.
        string_table_end = payload.index(b"\0\0", 5) + 2
        child_count, _own_descriptor = struct.unpack_from("<HI", payload, string_table_end)
        child_descriptors = [
            struct.unpack_from("<HI", payload, string_table_end + 6 + index * 6)[1]
            for index in range(child_count)
        ]
        offsets = [descriptor & 0x0FFFFFFF for descriptor in child_descriptors]

        visibility_box = decode_datasection(payload).find("visibilityBox")
        min_bytes = (visibility_box.findtext("min") or "").encode("utf-8")
        max_bytes = (visibility_box.findtext("max") or "").encode("utf-8")
        nested_section_size = 6 + 2 * 6 + len(min_bytes) + len(max_bytes)

        self.assertEqual(child_count, 3)
        self.assertEqual(offsets[0], 0)
        self.assertEqual(offsets[1], nested_section_size)
        self.assertEqual(offsets[2], nested_section_size + len(visual_link.encode("utf-8")))

    def test_collision_visual_emits_stock_0922_binary_reference_types(self):
        payload = make_collision_visual(
            bounds=((-1.0, -2.0, -3.0), (1.0, 2.0, 3.0)),
            vertex_count=3,
            index_count=3,
            material_ids=["armor_hull"],
            material_properties={"armor_hull": {"collisionFlags": 1, "materialKind": 2}},
        )
        parsed = decode_datasection(payload, preserve_types=True)
        vertices = parsed.find("renderSet/geometry/vertices")
        world_space = parsed.find("renderSet/treatAsWorldSpaceObject")
        double_sided = parsed.find(".//Bool")

        self.assertEqual(_leaf_type(vertices), 5)
        self.assertEqual(vertices.text, "vertices")
        self.assertEqual(_leaf_bytes(vertices)[1], base64.b64decode("vertices"))
        self.assertEqual(
            visual_geometry_refs(parsed, allow_opaque=True),
            {"vertices", "indices"},
        )
        self.assertEqual(_leaf_type(world_space), 4)
        self.assertIsNotNone(double_sided)
        self.assertEqual(_leaf_type(double_sided), 4)


if __name__ == "__main__":
    unittest.main()
