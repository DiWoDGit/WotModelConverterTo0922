import base64
import struct
import unittest
import xml.etree.ElementTree as ET

from model_converter import (
    BIGWORLD_PACKED_MAGIC,
    _leaf_bytes,
    _leaf_type,
    decode_datasection,
    encode_datasection,
    make_collision_visual,
    visual_geometry_refs,
)


class BigWorldDataSectionBinaryTests(unittest.TestCase):
    def test_packed_writer_preserves_nested_values_and_bigworld_leaf_types(self):
        root = ET.Element("root")
        render_set = ET.SubElement(root, "renderSet")
        world_space = ET.SubElement(render_set, "treatAsWorldSpaceObject")
        world_space.text = "0"
        world_space.set("_bw_type", "4")

        geometry = ET.SubElement(render_set, "geometry")
        vertices = ET.SubElement(geometry, "vertices")
        vertices.text = base64.b64encode(b"vertices").decode("ascii")
        vertices.set("_bw_type", "5")
        ET.SubElement(geometry, "primitive").text = "indices"

        payload = encode_datasection(root)

        self.assertEqual(struct.unpack_from("<I", payload, 0)[0], BIGWORLD_PACKED_MAGIC)
        self.assertEqual(payload[4], 0)

        parsed = decode_datasection(payload, preserve_types=True)
        parsed_vertices = parsed.find("renderSet/geometry/vertices")
        parsed_world_space = parsed.find("renderSet/treatAsWorldSpaceObject")

        self.assertEqual(_leaf_type(parsed_vertices), 5)
        self.assertEqual(_leaf_bytes(parsed_vertices)[1], b"vertices")
        self.assertEqual(_leaf_type(parsed_world_space), 4)
        self.assertEqual(visual_geometry_refs(parsed), {"vertices", "indices"})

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
        self.assertEqual(_leaf_bytes(vertices)[1], b"vertices")
        self.assertEqual(_leaf_type(world_space), 4)
        self.assertIsNotNone(double_sided)
        self.assertEqual(_leaf_type(double_sided), 4)
        self.assertEqual(visual_geometry_refs(parsed), {"vertices", "indices"})


if __name__ == "__main__":
    unittest.main()
