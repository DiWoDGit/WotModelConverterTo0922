#!/usr/bin/env python3
from __future__ import annotations

import os
import random
import unittest
from unittest import mock

from modules import bsp2_opencl, collision_builder


class BSP2AccelerationTests(unittest.TestCase):

    @staticmethod
    def _reference_tree(triangles, leaf_size=10):
        """Reference implementation of the pre-acceleration BSP scoring path."""
        tolerance = collision_builder.legacy.BSP2_PLANE_TOLERANCE
        dummy_plane = (1.0, 0.0, 0.0, 0.0)
        nodes = []

        def build(indices, depth):
            node_index = len(nodes)
            node = {
                "front": collision_builder._SENTINEL,
                "back": collision_builder._SENTINEL,
                "plane": dummy_plane,
                "triangles": [],
            }
            nodes.append(node)
            if len(indices) <= leaf_size or depth >= 64:
                node["triangles"] = list(indices)
                return node_index

            candidate_count = min(24, len(indices))
            if candidate_count == len(indices):
                candidates = list(indices)
            else:
                candidates = [
                    indices[(sample * (len(indices) - 1)) // (candidate_count - 1)]
                    for sample in range(candidate_count)
                ]

            best_plane = None
            best_groups = None
            best_score = None
            for candidate in candidates:
                plane = collision_builder._triangle_plane(triangles[candidate])
                if plane is None:
                    continue
                front = []
                back = []
                on = []
                crossing = []
                for triangle_index in indices:
                    distances = [
                        sum(plane[axis] * point[axis] for axis in range(3)) - plane[3]
                        for point in triangles[triangle_index]
                    ]
                    has_front = any(value > tolerance for value in distances)
                    has_back = any(value < -tolerance for value in distances)
                    if has_front and has_back:
                        front.append(triangle_index)
                        back.append(triangle_index)
                        crossing.append(triangle_index)
                    elif has_front:
                        front.append(triangle_index)
                    elif has_back:
                        back.append(triangle_index)
                    else:
                        on.append(triangle_index)

                if not front or not back or not on:
                    continue
                if len(front) >= len(indices) or len(back) >= len(indices):
                    continue
                child_reference_count = len(front) + len(back)
                if child_reference_count > len(indices) * 1.5:
                    continue
                score = (
                    len(crossing),
                    abs(len(front) - len(back)),
                    max(len(front), len(back)),
                    child_reference_count,
                )
                if best_score is None or score < best_score:
                    best_plane = plane
                    best_groups = (front, back, on)
                    best_score = score

            if best_plane is None or best_groups is None:
                node["triangles"] = list(indices)
                return node_index

            front, back, on = best_groups
            node["plane"] = best_plane
            node["triangles"] = on
            node["front"] = build(front, depth + 1)
            node["back"] = build(back, depth + 1)
            return node_index

        build(list(range(len(triangles))), 0)
        return nodes

    def test_cpu_optimized_tree_matches_original_bsp_algorithm(self):
        rng = random.Random(922)
        triangles = []
        for _ in range(96):
            center = tuple(rng.uniform(-20.0, 20.0) for _ in range(3))
            vertices = []
            for _vertex in range(3):
                vertices.append(tuple(
                    center[axis] + rng.uniform(-2.0, 2.0)
                    for axis in range(3)
                ))
            triangles.append(tuple(vertices))

        with mock.patch.dict(os.environ, {"WOT_BSP2_BACKEND": "cpu"}):
            actual = collision_builder._bsp2_tree(triangles)
        expected = self._reference_tree(triangles)
        self.assertEqual(expected, actual)

    def test_plane_group_counts_match_crossing_triangle_semantics(self):
        triangles = [
            ((2.0, 0.0, 0.0), (3.0, 0.0, 0.0), (2.0, 1.0, 0.0)),
            ((-2.0, 0.0, 0.0), (-3.0, 0.0, 0.0), (-2.0, 1.0, 0.0)),
            ((0.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
            ((-1.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)),
        ]
        counts = collision_builder._count_bsp2_plane_groups(
            triangles, list(range(4)), (1.0, 0.0, 0.0, 0.0),
            collision_builder.legacy.BSP2_PLANE_TOLERANCE,
        )
        self.assertEqual((2, 2, 1, 1), counts)

        front, back, on = collision_builder._split_bsp2_plane(
            triangles, list(range(4)), (1.0, 0.0, 0.0, 0.0),
            collision_builder.legacy.BSP2_PLANE_TOLERANCE,
        )
        self.assertEqual((2, 2, 1), (len(front), len(back), len(on)))
        self.assertIn(3, front)
        self.assertIn(3, back)

    def test_cpu_backend_can_be_selected_without_importing_opencl(self):
        sample = [
            ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0))
        ]
        with mock.patch.dict(os.environ, {"WOT_BSP2_BACKEND": "cpu"}):
            classifier = bsp2_opencl.create_classifier(sample)
            info = bsp2_opencl.get_backend_info()
        self.assertIsNone(classifier)
        self.assertEqual("cpu", info["backend"])
        self.assertIn("disabled", info["reason"])


if __name__ == "__main__":
    unittest.main()
