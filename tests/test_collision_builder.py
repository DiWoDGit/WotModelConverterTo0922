#!/usr/bin/env python3
from __future__ import annotations

import unittest

import collision_builder
import model_converter


class _FakeGraph:
    @staticmethod
    def ref(entry, field):
        value = entry.get(field, {})
        return value.get("item_ref", 0) if isinstance(value, dict) else 0


class CollisionBuilderTests(unittest.TestCase):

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
        self.assertAlmostEqual(1.0, result[1], places=5)
        self.assertAlmostEqual(0.0, result[2], places=5)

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
