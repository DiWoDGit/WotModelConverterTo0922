#!/usr/bin/env python3
from __future__ import annotations

import os
import unittest
from unittest import mock

from modules import bsp2_opencl, collision_builder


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


class BSP2AccelerationTests(unittest.TestCase):

    def test_bsp_tree_reuses_precomputed_triangle_planes(self):
        triangles = [
            ((0.0, 0.0, float(index)),
             (1.0, 0.0, float(index)),
             (0.0, 1.0, float(index)))
            for index in range(12)
        ]
        planes = [(0.0, 0.0, 1.0, float(index)) for index in range(12)]
        with mock.patch.object(
            collision_builder, "_triangle_plane",
            side_effect=AssertionError("triangle plane should come from cache"),
        ), mock.patch.object(
            bsp2_opencl, "create_classifier",
            return_value=_OpenCLTestDouble(triangles),
        ):
            tree = collision_builder._bsp2_tree(
                triangles, triangle_planes=planes
            )
        self.assertTrue(tree)

    def test_single_candidate_kernel_keeps_split_classifications_on_device(self):
        kernel = bsp2_opencl._KERNEL_SOURCE
        self.assertIn("__global uchar *classifications", kernel)
        self.assertIn("candidate_index * index_count + item", kernel)
        self.assertIn("__local uint partial", kernel)
        self.assertIn("barrier(CLK_LOCAL_MEM_FENCE)", kernel)
        self.assertNotIn("atomic_inc", kernel)
        self.assertNotIn("split_selected_plane", kernel)

    def test_bsp2_tree_routes_candidate_and_final_split_to_opencl_backend(self):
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

        backend = _OpenCLTestDouble(triangles)
        backend.classify = mock.Mock(wraps=backend.classify)
        backend.split = mock.Mock(wraps=backend.split)
        with mock.patch.object(
            bsp2_opencl, "create_classifier", return_value=backend
        ):
            tree = collision_builder._bsp2_tree(triangles)

        self.assertGreater(backend.classify.call_count, 0)
        self.assertGreater(backend.split.call_count, 0)
        self.assertNotEqual(
            collision_builder._SENTINEL, tree[0]["front"]
        )
        self.assertNotEqual(
            collision_builder._SENTINEL, tree[0]["back"]
        )
        self.assertGreater(
            len(set(tree[0]["triangles"])), 0
        )

    def test_missing_opencl_gpu_fails_instead_of_using_cpu(self):
        triangles = [
            ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0))
            for _ in range(12)
        ]
        with mock.patch.object(
            bsp2_opencl, "_get_runtime",
            side_effect=RuntimeError("no compatible OpenCL GPU"),
        ):
            with self.assertRaisesRegex(RuntimeError, "no compatible OpenCL GPU"):
                bsp2_opencl.create_classifier(triangles)

    def test_cpu_backend_setting_is_rejected(self):
        triangles = [
            ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0))
            for _ in range(12)
        ]
        with mock.patch.dict(os.environ, {"WOT_BSP2_BACKEND": "cpu"}):
            with self.assertRaisesRegex(RuntimeError, "CPU backend/fallback is disabled"):
                bsp2_opencl.create_classifier(triangles)

    def test_opencl_backend_is_not_required_for_leaf_without_classification(self):
        triangles = [
            ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0))
        ]
        with mock.patch.object(
            bsp2_opencl, "create_classifier",
            side_effect=AssertionError("leaf requires no plane classification"),
        ):
            tree = collision_builder._bsp2_tree(triangles)
        self.assertEqual(1, len(tree))
        self.assertEqual(
            [0], tree[0]["triangles"]
        )


if __name__ == "__main__":
    unittest.main()
