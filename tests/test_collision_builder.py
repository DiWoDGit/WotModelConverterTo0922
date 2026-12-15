#!/usr/bin/env python3
from __future__ import annotations

import random
import struct
import unittest

from modules import collision_builder
from modules import model_converter
from unittest import mock


class _OpenCLTestDouble:
    """Test-only stand-in for OpenCL kernel output; never used by conversion."""

    def __init__(self, triangles):
        self.triangles = triangles
        self.last_planes = []

    @staticmethod
    def _classification(triangle, plane, tolerance):
        has_front = False
        has_back = False
        for point in triangle:
            distance = sum(plane[axis] * point[axis] for axis in range(3)) - plane[3]
            has_front = has_front or distance > tolerance
            has_back = has_back or distance < -tolerance
        if has_front and has_back:
            return 3
        if has_front:
            return 0
        if has_back:
            return 1
        return 2

    def classify(self, indices, planes, tolerance):
        self.last_planes = list(planes)
        result = []
        for plane in planes:
            counts = [0, 0, 0, 0]
            for triangle_index in indices:
                classification = self._classification(
                    self.triangles[triangle_index], plane, tolerance
                )
                if classification == 0:
                    counts[0] += 1
                elif classification == 1:
                    counts[1] += 1
                elif classification == 2:
                    counts[2] += 1
                else:
                    counts[0] += 1
                    counts[1] += 1
                    counts[3] += 1
            result.append(tuple(counts))
        return result

    def split(self, indices, candidate_index):
        plane = self.last_planes[candidate_index]
        tolerance = collision_builder.legacy.BSP2_PLANE_TOLERANCE
        front = []
        back = []
        on = []
        for triangle_index in indices:
            classification = self._classification(
                self.triangles[triangle_index], plane, tolerance
            )
            if classification == 0:
                front.append(triangle_index)
            elif classification == 1:
                back.append(triangle_index)
            elif classification == 2:
                on.append(triangle_index)
            else:
                front.append(triangle_index)
                back.append(triangle_index)
        return front, back, on


class _FakeGraph:
    @staticmethod
    def ref(entry, field):
        value = entry.get(field, {})
        return value.get("item_ref", 0) if isinstance(value, dict) else 0


class CollisionBuilderTests(unittest.TestCase):

    def setUp(self):
        patcher = mock.patch(
            "modules.collision_builder.bsp2_opencl.create_classifier",
            side_effect=lambda triangles, leaf_size=10: _OpenCLTestDouble(triangles),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_nested_transform_chain_is_composed(self):
        body = collision_builder._matrix_from_fields({
            "position": {"x": 10.0, "y": 0.0, "z": 0.0},
            "orientation": {"x": 0.0, "y": 0.0, "z": 0.7071067811865476,
                            "w": 0.7071067811865476},
        })
        parent = collision_builder._matrix_from_fields({
            "transform": {
                "translation": {"x": 1.0, "y": 0.0, "z": 0.0},
            },
        })
        child = collision_builder._matrix_from_fields({
            "transform": {
                "translation": {"x": 0.0, "y": 2.0, "z": 0.0},
            },
        })
        world = collision_builder._compose(
            collision_builder._compose(body, parent), child
        )
        result = collision_builder._transform_point(world, (1.0, 0.0, 0.0))
        self.assertAlmostEqual(8.0, result[0], places=5)
        self.assertAlmostEqual(2.0, result[1], places=5)
        self.assertAlmostEqual(0.0, result[2], places=5)

    def test_page_member_is_read_with_its_reflected_byte_offset(self):
        class FakeGraph:
            types = [{"members": [
                {"name": "page", "offset": 0x5B, "type_index": 1}
            ]}]

            def __init__(self):
                self.buf = bytearray(0x60)
                self.buf[0x5B] = 3
                self.buf[0x5C] = 7
                self.buf[0x5D] = 9

            @staticmethod
            def _all_members(type_info):
                return type_info["members"]

            def _decode(self, offset, _type_index):
                return self.buf[offset]

        graph = FakeGraph()
        item = {"type_index": 0, "type": "hkcdStaticMeshTree::Section"}
        self.assertEqual(
            collision_builder._read_reflected_uint_member(graph, item, 0, "page"),
            3,
        )

    def test_empty_extern_shapes_item_reference_is_allowed(self):
        class FakeGraph:
            @staticmethod
            def item(reference):
                return {"count": 1 if reference == 41 else 0}

        graph = FakeGraph()
        empty_shape = {
            "entries": [{"externShapes": {"item_ref": 0}}],
        }
        collision_builder._validate_compressed_shape_features(
            empty_shape, graph
        )

        nonempty_shape = {
            "entries": [{"externShapes": {"item_ref": 41}}],
        }
        with self.assertRaisesRegex(ValueError, "unsupported externShapes data"):
            collision_builder._validate_compressed_shape_features(
                nonempty_shape, graph
            )

    def test_shape_data_references_include_every_entry(self):
        shape = {
            "entries": [
                {"data": {"item_ref": 41}},
                {"data": {"item_ref": 42}},
                {"data": {"item_ref": 41}},
            ],
        }
        self.assertEqual(
            [41, 42],
            collision_builder._shape_data_refs(shape, _FakeGraph()),
        )

    def test_compressed_mesh_vertices_are_transformed_once_per_shape(self):
        vertices = [
            (0.0, 0.0, 0.0),
            (1.0, 0.0, 0.0),
            (0.0, 1.0, 0.0),
            (1.0, 1.0, 0.0),
        ]
        decoded = {
            "vertices": vertices,
            "triangle_vertex_indices": [(0, 1, 2), (1, 3, 2)],
            "sections": 1,
            "primitive_records": 2,
            "custom_primitives": 0,
            "dead_primitives": 0,
        }
        body = {
            "pose_fields": {},
            "shape_graph": [{
                "type": "hknpCompressedMeshShape",
                "entries": [{"data": {"item_ref": 41}}],
                "instance_path": [],
            }],
        }
        transform = mock.Mock(side_effect=collision_builder._transform_point)
        with mock.patch.object(
            collision_builder, "_decode_compressed_mesh_data",
            return_value=decoded,
        ), mock.patch.object(
            collision_builder, "_transform_point", side_effect=transform
        ):
            triangles = collision_builder._body_triangles(
                _FakeGraph(), body, {}, {}
            )
        self.assertEqual(4, transform.call_count)
        self.assertEqual(2, len(triangles))
        self.assertEqual(
            ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)),
            triangles[0],
        )
        self.assertEqual(
            ((1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0)),
            triangles[1],
        )

    def test_index_groups_store_contiguous_material_vertex_ranges(self):
        payload, index_count = collision_builder._write_index_section(
            vertex_count=9,
            triangle_material_indices=[0, 0, 1],
            material_count=2,
        )
        self.assertEqual(index_count, 9)
        self.assertEqual(
            struct.unpack_from("<9H", payload, 72),
            (0, 1, 2, 3, 4, 5, 6, 7, 8),
        )
        group_table = 72 + index_count * 2
        groups = [
            struct.unpack_from("<4I", payload, group_table + index * 16)
            for index in range(2)
        ]
        self.assertEqual(groups, [(0, 2, 0, 6), (6, 1, 6, 3)])
        with self.assertRaisesRegex(ValueError, "grouped contiguously"):
            collision_builder._write_index_section(9, [0, 1, 0], 2)

    def test_visual_geometry_is_grouped_by_material_before_index_section(self):
        triangles = [
            ((0.0, 0.0, float(z)), (1.0, 0.0, float(z)), (0.0, 1.0, float(z)))
            for z in range(4)
        ]
        visual_triangles, visual_materials = (
            collision_builder._group_visual_triangles_by_material(
                triangles, [1, 0, 1, 0]
            )
        )
        self.assertEqual([1, 3, 0, 2], [int(triangle[0][2]) for triangle in visual_triangles])
        self.assertEqual([0, 0, 1, 1], visual_materials)

        payload, index_count = collision_builder._write_index_section(
            vertex_count=12,
            triangle_material_indices=visual_materials,
            material_count=2,
        )
        self.assertEqual(12, index_count)
        group_table = 72 + index_count * 2
        groups = [
            struct.unpack_from("<4I", payload, group_table + index * 16)
            for index in range(2)
        ]
        self.assertEqual(groups, [(0, 2, 0, 6), (6, 2, 6, 6)])

    def test_bsp_tree_shares_crossing_triangles_between_both_children(self):
        triangles = []
        for z in (-11, -9, -7, -5, -3, -1, 1, 3, 5, 7, 9, 11):
            triangles.append((
                (-1.0, -1.0, float(z)),
                (1.0, -1.0, float(z)),
                (-1.0, 1.0, float(z)),
            ))
        triangles.extend([
            ((0.0, -1.0, 12.0), (0.0, 1.0, 12.0), (0.0, 0.0, -12.0)),
            ((0.5, -1.0, 12.0), (0.5, 1.0, 12.0), (0.5, 0.0, -12.0)),
        ])
        tree = collision_builder._bsp2_tree(triangles)
        root = tree[0]
        self.assertNotEqual(root["front"], collision_builder._SENTINEL)
        self.assertNotEqual(root["back"], collision_builder._SENTINEL)
        self.assertAlmostEqual(root["plane"][2], 1.0, places=5)
        for triangle_index in root["triangles"]:
            distances = [
                sum(root["plane"][axis] * point[axis]
                    for axis in range(3)) - root["plane"][3]
                for point in triangles[triangle_index]
            ]
            self.assertLessEqual(
                max(abs(value) for value in distances),
                model_converter.BSP2_PLANE_TOLERANCE,
            )

        def subtree_triangles(node_index):
            node = tree[node_index]
            result = set(node["triangles"])
            for child in (node["front"], node["back"]):
                if child != collision_builder._SENTINEL:
                    result.update(subtree_triangles(child))
            return result

        for crossing_index in (len(triangles) - 2, len(triangles) - 1):
            self.assertIn(crossing_index, subtree_triangles(root["front"]))
            self.assertIn(crossing_index, subtree_triangles(root["back"]))

        payload = collision_builder.write_bsp2_v2(
            triangles,
            ((-1.0, -1.0, -12.0), (1.0, 1.0, 12.0)),
            [0] * len(triangles),
        )
        stats = model_converter.validate_bsp2_v2(
            payload, strict_partition_planes=True
        )
        self.assertGreater(stats["shared_triangle_pointers"], 0)

        def line_triangle_fraction(start, stop, triangle):
            direction = tuple(stop[i] - start[i] for i in range(3))
            edge1 = tuple(triangle[1][i] - triangle[0][i] for i in range(3))
            edge2 = tuple(triangle[2][i] - triangle[0][i] for i in range(3))
            p_vector = (
                direction[1] * edge2[2] - direction[2] * edge2[1],
                direction[2] * edge2[0] - direction[0] * edge2[2],
                direction[0] * edge2[1] - direction[1] * edge2[0],
            )
            determinant = sum(edge1[i] * p_vector[i] for i in range(3))
            if abs(determinant) < 1e-9:
                return None
            inverse = 1.0 / determinant
            t_vector = tuple(start[i] - triangle[0][i] for i in range(3))
            u = sum(t_vector[i] * p_vector[i] for i in range(3)) * inverse
            q_vector = (
                t_vector[1] * edge1[2] - t_vector[2] * edge1[1],
                t_vector[2] * edge1[0] - t_vector[0] * edge1[2],
                t_vector[0] * edge1[1] - t_vector[1] * edge1[0],
            )
            v = sum(direction[i] * q_vector[i] for i in range(3)) * inverse
            fraction = sum(edge2[i] * q_vector[i] for i in range(3)) * inverse
            if u < -1e-9 or v < -1e-9 or u + v > 1.0 + 1e-9:
                return None
            if fraction < 0.0 or fraction > 1.0:
                return None
            return fraction

        triangle_count, node_count, shared_count = struct.unpack_from("<III", payload, 16)
        triangle_offset = 60
        shared_offset = triangle_offset + triangle_count * 40
        shared = struct.unpack_from(
            "<" + "I" * shared_count, payload, shared_offset
        ) if shared_count else ()
        node_offset = shared_offset + shared_count * 4
        serialized_triangles = []
        for index in range(triangle_count):
            values = struct.unpack_from("<9f", payload, triangle_offset + index * 40)
            serialized_triangles.append((
                tuple(values[0:3]), tuple(values[3:6]), tuple(values[6:9])
            ))
        nodes = [
            struct.unpack_from("<II4fIIII", payload, node_offset + index * 40)
            for index in range(node_count)
        ]

        def visited_triangles(start, stop):
            tolerance = model_converter.BSP2_PLANE_TOLERANCE
            found = set()

            def add_node_triangles(node):
                direct_offset, direct_count, shared_start, shared_count = node[6:10]
                if direct_offset != 0xFFFFFFFF:
                    found.update(range(direct_offset, direct_offset + direct_count))
                if shared_start != 0xFFFFFFFF:
                    found.update(shared[shared_start:shared_start + shared_count])

            def walk(node_index):
                node = nodes[node_index]
                front, back = node[:2]
                if front == 0xFFFFFFFF and back == 0xFFFFFFFF:
                    add_node_triangles(node)
                    return
                plane = node[2:6]
                start_distance = sum(plane[i] * start[i] for i in range(3)) - plane[3]
                end_distance = sum(plane[i] * stop[i] for i in range(3)) - plane[3]
                if start_distance > tolerance and end_distance > tolerance:
                    walk(front)
                elif start_distance < -tolerance and end_distance < -tolerance:
                    walk(back)
                else:
                    add_node_triangles(node)
                    if front != 0xFFFFFFFF:
                        walk(front)
                    if back != 0xFFFFFFFF:
                        walk(back)

            walk(0)
            hits = [
                (fraction, index)
                for index, triangle in enumerate(serialized_triangles)
                if index in found
                for fraction in [line_triangle_fraction(start, stop, triangle)]
                if fraction is not None
            ]
            return sorted(hits)

        rng = random.Random(922)
        segments = [
            ((-1.0, 0.0, z), (1.0, 0.0, z))
            for z in (0.5, 0.98, 0.995, 1.02, -5.0, 5.0)
        ]
        for _ in range(64):
            z = rng.uniform(-11.5, 11.5)
            half_width = (z + 12.0) / 24.0
            y = rng.uniform(-half_width, half_width)
            segments.append(((-1.0, y, z), (1.0, y, z)))
        for _ in range(64):
            x = rng.uniform(-0.95, 0.3)
            y_max = min(0.95, -x - 0.01)
            y = rng.uniform(-0.95, y_max)
            segments.append(((x, y, 14.0), (x, y, -14.0)))

        for ray_index, (start, stop) in enumerate(segments):
            all_hits = sorted(
                (fraction, index)
                for index, triangle in enumerate(triangles)
                for fraction in [line_triangle_fraction(start, stop, triangle)]
                if fraction is not None
            )
            self.assertTrue(all_hits, msg="reference ray %d missed all triangles" % ray_index)
            visited_hits = visited_triangles(start, stop)
            self.assertTrue(visited_hits, msg="BSP traversal ray %d missed all triangles" % ray_index)
            self.assertAlmostEqual(
                visited_hits[0][0],
                all_hits[0][0],
                places=5,
                msg="BSP traversal ray %d did not return the nearest hit" % ray_index,
            )

    def test_raw_transform_matrix_is_rejected_when_layout_is_ambiguous(self):
        raw = struct.pack("<12f", *[float(i) for i in range(12)]).hex()
        with self.assertRaisesRegex(ValueError, "ambiguous row/column"):
            collision_builder._matrix_from_fields({"raw_hex": raw, "undecoded": True})

    def test_new_bsp2_tree_stores_each_triangle_once(self):
        triangles = []
        material_indices = []
        for index in range(25):
            z = float(index)
            triangles.append(((0.0, 0.0, z), (1.0, 0.0, z), (0.0, 1.0, z)))
            material_indices.append(index % 3)
        bounds = ((0.0, 0.0, 0.0), (1.0, 1.0, 24.0))
        payload = collision_builder.write_bsp2_v2(
            triangles, bounds, material_indices
        )
        stats = model_converter.validate_bsp2_v2(payload)
        self.assertEqual(25, stats["triangles"])
        self.assertEqual(0, stats["shared_triangle_pointers"])
        self.assertGreater(stats["nodes"], 1)

    def test_single_triangle_is_a_valid_leaf(self):
        triangles = [
            ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0))
        ]
        payload = collision_builder.write_bsp2_v2(
            triangles, ((0.0, 0.0, 0.0), (1.0, 1.0, 0.0)), [0]
        )
        stats = model_converter.validate_bsp2_v2(payload)
        self.assertEqual(1, stats["triangles"])
        self.assertEqual(1, stats["nodes"])


if __name__ == "__main__":
    unittest.main()
