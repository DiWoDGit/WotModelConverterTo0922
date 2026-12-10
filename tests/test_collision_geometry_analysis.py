#!/usr/bin/env python3
from __future__ import annotations

import unittest

from collision_geometry_analysis import (
    analyze_triangles,
    compare_collision_geometry,
    intersect_segment,
)


def _triangle(points, material_kind=1, material_name="metal"):
    return {
        "points": points,
        "material_index": 0,
        "material_kind": material_kind,
        "material_name": material_name,
    }


class CollisionGeometryAnalysisTests(unittest.TestCase):

    def test_triangle_analysis_counts_winding_and_degenerates(self):
        triangles = [
            _triangle(((0, 0, 0), (1, 0, 0), (0, 1, 0))),
            _triangle(((0, 0, 0), (0, 1, 0), (1, 0, 0))),
            _triangle(((0, 0, 0), (0, 0, 0), (0, 0, 0))),
        ]
        metrics = analyze_triangles(triangles)
        self.assertEqual(3, metrics["triangle_count"])
        self.assertEqual(1, metrics["degenerate_triangles"])
        self.assertEqual(2, metrics["normal_tangent_to_bounds_center"])
        self.assertEqual(0, metrics["boundary_edges"])

    def test_non_manifold_edge_samples_include_adjacent_triangles(self):
        triangles = [
            _triangle(((0, 0, 0), (1, 0, 0), (0, 1, 0)), material_name="outer"),
            _triangle(((1, 0, 0), (0, 0, 0), (1, -1, 0)), material_name="inner"),
            _triangle(((0, 0, 0), (1, 0, 0), (0, 0, 1)), material_name="top"),
        ]
        metrics = analyze_triangles(triangles)
        self.assertEqual(1, metrics["non_manifold_edges"])
        sample = metrics["non_manifold_edge_samples"][0]
        self.assertEqual(
            ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0)),
            sample["vertices"],
        )
        self.assertEqual(3, sample["face_count"])
        self.assertEqual([0, 1, 2], sample["triangle_indices"])
        self.assertEqual(["inner", "outer", "top"], sample["materials"])

    def test_segment_intersection_returns_distance_normal_and_material(self):
        triangle = _triangle(
            ((0, -1, -1), (0, 1, -1), (0, 0, 1)),
            material_kind=23,
            material_name="armor",
        )
        hits = intersect_segment((-2, 0, 0), (2, 0, 0), [triangle])
        self.assertEqual(1, len(hits))
        self.assertAlmostEqual(2.0, hits[0]["distance"])
        self.assertAlmostEqual(1.0, abs(hits[0]["normal"][0]))
        self.assertEqual(23, hits[0]["material_kind"])
        self.assertEqual("armor", hits[0]["material_name"])

    def test_material_kind_mapping_is_compared_for_every_material(self):
        old_triangles = [
            _triangle(((0, 0, 0), (1, 0, 0), (0, 1, 0)))
        ]
        new_triangles = [
            _triangle(((0, 0, 0), (1, 0, 0), (0, 1, 0)))
        ]
        old_geometry = {
            "source": "old",
            "triangles": old_triangles,
            "metrics": analyze_triangles(old_triangles),
            "materials": [{"name": "metal", "material_kind": 3}],
        }
        new_geometry = {
            "source": "new",
            "triangles": new_triangles,
            "metrics": analyze_triangles(new_triangles),
            "materials": [{"name": "metal", "material_kind": 4}],
        }
        result = compare_collision_geometry(old_geometry, new_geometry)
        self.assertEqual(
            [{"material": "metal", "old": 3, "new": 4}],
            result["material_kind_mapping_mismatches"],
        )

    def test_same_rays_compare_old_and_new_geometry(self):
        vertices = (
            (0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0),
            (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1),
        )
        faces = (
            (0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7),
            (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5),
            (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7),
        )
        old_triangles = [
            _triangle(tuple(vertices[index] for index in face))
            for face in faces
        ]
        new_triangles = [
            _triangle(tuple(vertices[index] for index in face))
            for face in faces
        ]
        old_geometry = {
            "source": "old",
            "triangles": old_triangles,
            "metrics": analyze_triangles(old_triangles),
        }
        new_geometry = {
            "source": "new",
            "triangles": new_triangles,
            "metrics": analyze_triangles(new_triangles),
        }
        result = compare_collision_geometry(old_geometry, new_geometry)
        self.assertGreaterEqual(result["ray_count"], 75)
        self.assertGreater(result["old_hit_rays"], 0)
        self.assertGreater(result["new_hit_rays"], 0)
        self.assertEqual(0, result["hit_disagreements"])
        self.assertEqual(0, result["nearest_material_kind_disagreements"])


if __name__ == "__main__":
    unittest.main()
