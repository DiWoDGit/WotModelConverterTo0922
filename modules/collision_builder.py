# -*- coding: utf-8 -*-
"""Fresh Havok -> BigWorld 0.9.22 collision builder.

The builder treats every reachable shape instance as a separate placement,
decodes every compressed-mesh data reference, composes nested transforms, and
writes a simple, conservative BSP2 tree. It deliberately does not choose
alternate Physics Physics Data geometry as a proxy for Collision Physics Data.
"""
from __future__ import annotations

import math
import struct
from pathlib import PurePosixPath
from typing import Any
from time import perf_counter

from modules import model_converter as legacy
from modules import bsp2_opencl


_SENTINEL = 0xFFFFFFFF
_IDENTITY = (
    1.0, 0.0, 0.0, 0.0,
    0.0, 1.0, 0.0, 0.0,
    0.0, 0.0, 1.0, 0.0,
)


def _finite_vector(values):
    return len(values) >= 3 and all(math.isfinite(float(value)) for value in values[:3])


def _find_named(value: Any, names: set[str]):
    if isinstance(value, dict):
        for key, child in value.items():
            if str(key).casefold() in names:
                return child
        for child in value.values():
            found = _find_named(child, names)
            if found is not None:
                return found
    elif isinstance(value, (list, tuple)):
        for child in value:
            found = _find_named(child, names)
            if found is not None:
                return found
    return None


def _raw_floats(value: Any):
    if not isinstance(value, dict) or not value.get("raw_hex"):
        return None
    try:
        raw = bytes.fromhex(value["raw_hex"])
    except (TypeError, ValueError):
        return None
    for fmt in ("<3f", "<4f", "<9f", "<12f", "<16f"):
        size = struct.calcsize(fmt)
        if len(raw) == size:
            result = struct.unpack(fmt, raw)
            if all(math.isfinite(x) for x in result):
                return result
    return None


def _vec3(value: Any):
    raw = _raw_floats(value)
    if raw is not None and len(raw) >= 3:
        return tuple(float(x) for x in raw[:3])
    if isinstance(value, dict):
        if all(key in value for key in ("x", "y", "z")):
            result = (value["x"], value["y"], value["z"])
            if _finite_vector(result):
                return tuple(float(x) for x in result)
    if isinstance(value, (list, tuple)) and _finite_vector(value):
        return tuple(float(x) for x in value[:3])
    return None


def _quaternion(value: Any):
    raw = _raw_floats(value)
    if raw is not None and len(raw) == 4:
        values = tuple(float(x) for x in raw)
    elif isinstance(value, dict) and all(key in value for key in ("x", "y", "z", "w")):
        values = tuple(float(value[key]) for key in ("x", "y", "z", "w"))
    elif isinstance(value, (list, tuple)) and len(value) == 4:
        values = tuple(float(x) for x in value)
    else:
        return None
    if not all(math.isfinite(x) for x in values):
        return None
    length = math.sqrt(sum(x * x for x in values))
    if length <= 1.0e-12:
        return None
    return tuple(x / length for x in values)


def _matrix_from_rotation(value: Any):
    raw = _raw_floats(value)
    if raw is not None and len(raw) == 9:
        return tuple(float(x) for x in raw)
    if isinstance(value, dict):
        columns = []
        for names in (
            {"col0", "column0", "m_col0", "xaxis", "axisx"},
            {"col1", "column1", "m_col1", "yaxis", "axisy"},
            {"col2", "column2", "m_col2", "zaxis", "axisz"},
        ):
            column = _find_named(value, names)
            vector = _vec3(column)
            if vector is None:
                break
            columns.append(vector)
        if len(columns) == 3:
            return (
                columns[0][0], columns[1][0], columns[2][0],
                columns[0][1], columns[1][1], columns[2][1],
                columns[0][2], columns[1][2], columns[2][2],
            )
    return None


def _matrix_from_fields(fields: Any):
    """Decode structured Havok transforms and reject ambiguous raw matrices."""
    if isinstance(fields, dict):
        matrix_value = (
            fields if "raw_hex" in fields else
            _find_named(fields, {"transform", "matrix", "m_transform"})
        )
        raw = _raw_floats(matrix_value)
        if raw is not None and len(raw) in (12, 16):
            raise ValueError(
                "Unsupported raw Havok transform matrix layout; refusing an ambiguous row/column interpretation"
            )
        if (isinstance(matrix_value, dict) and
                matrix_value.get("undecoded")):
            raise ValueError(
                "Unsupported undecoded Havok transform payload"
            )

    translation_value = _find_named(fields, {"translation", "position", "m_translation"})
    rotation_value = _find_named(fields, {"rotation", "orientation", "m_rotation"})
    scale_value = _find_named(fields, {"scale", "m_scale"})

    translation = _vec3(translation_value) or (0.0, 0.0, 0.0)
    scale = _vec3(scale_value) or (1.0, 1.0, 1.0)

    quaternion = _quaternion(rotation_value)
    rotation = _matrix_from_rotation(rotation_value)
    if quaternion is not None:
        x, y, z, w = quaternion
        rotation = (
            1.0 - 2.0 * (y * y + z * z), 2.0 * (x * y - z * w), 2.0 * (x * z + y * w),
            2.0 * (x * y + z * w), 1.0 - 2.0 * (x * x + z * z), 2.0 * (y * z - x * w),
            2.0 * (x * z - y * w), 2.0 * (y * z + x * w), 1.0 - 2.0 * (x * x + y * y),
        )
    if rotation is None:
        rotation = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)

    return (
        rotation[0] * scale[0], rotation[1] * scale[1], rotation[2] * scale[2], translation[0],
        rotation[3] * scale[0], rotation[4] * scale[1], rotation[5] * scale[2], translation[1],
        rotation[6] * scale[0], rotation[7] * scale[1], rotation[8] * scale[2], translation[2],
    )


def _compose(left, right):
    result = []
    for row in range(3):
        base = row * 4
        for col in range(3):
            result.append(
                left[base] * right[col]
                + left[base + 1] * right[4 + col]
                + left[base + 2] * right[8 + col]
            )
        result.append(
            left[base] * right[3]
            + left[base + 1] * right[7]
            + left[base + 2] * right[11]
            + left[base + 3]
        )
    return tuple(result)


def _transform_point(matrix, point):
    x, y, z = (float(point[i]) for i in range(3))
    return (
        matrix[0] * x + matrix[1] * y + matrix[2] * z + matrix[3],
        matrix[4] * x + matrix[5] * y + matrix[6] * z + matrix[7],
        matrix[8] * x + matrix[9] * y + matrix[10] * z + matrix[11],
    )


def _shape_data_refs(shape_row: dict, graph) -> list[int]:
    entries = shape_row.get("entries")
    if not isinstance(entries, list):
        first = shape_row.get("first_entry")
        entries = [first] if isinstance(first, dict) else []
    result = []
    seen = set()
    for entry in entries:
        data_ref = graph.ref(entry, "data")
        if data_ref and data_ref not in seen:
            seen.add(data_ref)
            result.append(data_ref)
    return result


def _read_reflected_uint_member(graph, item: dict, record_offset: int, name: str) -> int:
    """Read an integer member using the Havok TYPE reflection table."""
    type_info = graph.types[item["type_index"]]
    members = [
        member for member in graph._all_members(type_info)
        if member["name"].casefold() == name.casefold()
    ]
    if len(members) != 1:
        raise ValueError(
            "Havok %s reflection has %d members named %s"
            % (item["type"], len(members), name)
        )
    member = members[0]
    value = graph._decode(record_offset + member["offset"], member["type_index"])
    if type(value) is not int or value < 0:
        raise ValueError(
            "Havok %s.%s is not a non-negative integer" % (item["type"], name)
        )
    return value


def _read_array(graph, item_index: int, code: str, expected_types=()):
    # Havok uses ITEM reference 0 for optional empty arrays (for example
    # meshes that contain only shared or only page-local vertices).
    if item_index == 0:
        return []
    item = graph.item(item_index)
    actual_type = item["type"]
    if expected_types and item["count"] and actual_type not in expected_types:
        raise ValueError(
            "Havok ITEM %d: expected %s, got %s"
            % (item_index, "/".join(expected_types), actual_type)
        )
    element_size = struct.calcsize("<" + code)
    byte_count = item["count"] * element_size
    start = graph.data.start + item["offset"]
    end = start + byte_count
    if item["count"] < 0 or start < graph.data.start or end > graph.data.end:
        raise ValueError("Havok ITEM %d array exceeds DATA" % item_index)
    if not item["count"]:
        return []
    numpy_dtypes = {"H": "<u2", "I": "<u4", "Q": "<u8"}
    dtype = numpy_dtypes.get(code)
    if dtype is not None:
        try:
            import numpy as np
            return np.frombuffer(
                graph.buf, dtype=dtype, count=item["count"], offset=start
            )
        except ImportError:
            pass
    return [
        value[0]
        for value in struct.iter_unpack(
            "<" + code, memoryview(graph.buf)[start:end]
        )
    ]


def _decode_compressed_mesh_data(graph, data_item_index: int) -> dict:
    """Decode one hknpCompressedMeshShapeData record into world-local triangles."""
    item = graph.item(data_item_index)
    if item["type"] != "hknpCompressedMeshShapeData" or item["count"] != 1:
        raise ValueError("ITEM %d is not one compressed-mesh shape-data record" % data_item_index)
    shape_offset = graph.data.start + item["offset"]
    if shape_offset < graph.data.start or shape_offset + 0xD0 > graph.data.end:
        raise ValueError("Compressed-mesh shape-data record is truncated")

    refs = {
        offset: struct.unpack_from("<I", graph.buf, shape_offset + offset)[0]
        for offset in (0x40, 0x44, 0x48, 0x4C, 0x50, 0x54)
    }
    section_id = refs[0x40]
    primitive_id = refs[0x44]
    shared_index_id = refs[0x48]
    packed_vertex_id = refs[0x4C]
    shared_vertex_id = refs[0x50]
    run_id = refs[0x54]

    sections = graph.item(section_id)
    primitives = graph.item(primitive_id)
    empty_item = {"type": "<void>", "offset": 0, "count": 0, "stride": None}
    shared_index_item = graph.item(shared_index_id) if shared_index_id else empty_item
    packed_vertex_item = graph.item(packed_vertex_id) if packed_vertex_id else empty_item
    shared_vertex_item = graph.item(shared_vertex_id) if shared_vertex_id else empty_item
    runs = graph.item(run_id)

    if sections["type"] != "hkcdStaticMeshTree::Section":
        raise ValueError("Compressed mesh section reference has an invalid type")
    if primitives["type"] != "hkcdStaticMeshTree::Primitive":
        raise ValueError("Compressed mesh primitive reference has an invalid type")
    if runs["type"] != "hkcdDefaultStaticMeshTree::PrimitiveDataRun":
        raise ValueError("Compressed mesh PrimitiveDataRun reference has an invalid type")
    if sections["count"] * 0x60 > graph.data.end - (graph.data.start + sections["offset"]):
        raise ValueError("Compressed mesh section array exceeds DATA")
    if primitives["count"] * 4 > graph.data.end - (graph.data.start + primitives["offset"]):
        raise ValueError("Compressed mesh primitive array exceeds DATA")
    if runs["count"] * 16 > graph.data.end - (graph.data.start + runs["offset"]):
        raise ValueError("Compressed mesh data-run array exceeds DATA")

    shared_indices = _read_array(graph, shared_index_id, "H", ("hkUint16",))
    packed_vertices = _read_array(graph, packed_vertex_id, "I", ("unsigned int", "hkUint32"))
    shared_vertices = _read_array(graph, shared_vertex_id, "Q", ("unsigned long long", "hkUint64"))
    primitive_start = graph.data.start + primitives["offset"]
    primitive_end = primitive_start + primitives["count"] * 4
    primitive_records = list(struct.iter_unpack(
        "<4B", memoryview(graph.buf)[primitive_start:primitive_end]
    ))

    domain_min = struct.unpack_from("<3f", graph.buf, shape_offset + 0x10)
    domain_max = struct.unpack_from("<3f", graph.buf, shape_offset + 0x20)
    if not all(math.isfinite(x) for x in (*domain_min, *domain_max)):
        raise ValueError("Compressed mesh domain bounds are not finite")
    domain_span = tuple(domain_max[i] - domain_min[i] for i in range(3))

    section_start = graph.data.start + sections["offset"]
    output_vertices = []
    vertex_ids = {}
    triangle_vertex_indices = []
    primitive_record_count = 0
    custom_primitive_count = 0
    dead_primitive_count = 0

    def store_vertex(point):
        key = tuple(0.0 if float(value) == 0.0 else float(value) for value in point)
        existing = vertex_ids.get(key)
        if existing is not None:
            return existing
        index = len(output_vertices)
        output_vertices.append(key)
        vertex_ids[key] = index
        return index

    for section_index in range(sections["count"]):
        section_offset = section_start + section_index * 0x60
        codec = struct.unpack_from("<6f", graph.buf, section_offset + 0x30)
        first_packed, first_shared, first_primitive, first_run = struct.unpack_from(
            "<4I", graph.buf, section_offset + 0x48
        )
        packed_count, primitive_count = struct.unpack_from("<BB", graph.buf, section_offset + 0x58)
        if packed_count and not all(math.isfinite(value) for value in codec):
            raise ValueError("Compressed-mesh section has invalid quantization codec")
        page = _read_reflected_uint_member(graph, sections, section_offset, "page")
        next_shared = (
            struct.unpack_from("<I", graph.buf, section_start + (section_index + 1) * 0x60 + 0x4C)[0]
            if section_index + 1 < sections["count"] else shared_index_item["count"]
        )
        shared_count = next_shared - first_shared
        if shared_count < 0:
            raise ValueError("Compressed-mesh shared-index range is decreasing")
        if first_packed + packed_count > len(packed_vertices):
            raise ValueError("Compressed-mesh packed-vertex range exceeds its array")
        if first_shared + shared_count > len(shared_indices):
            raise ValueError("Compressed-mesh shared-index range exceeds its array")
        if first_primitive + primitive_count > len(primitive_records):
            raise ValueError("Compressed-mesh primitive range exceeds its array")
        if first_run > runs["count"]:
            raise ValueError("Compressed-mesh run index exceeds its array")

        decoded_local_vertices = [None] * (packed_count + shared_count)

        def decode_vertex(local_index):
            if local_index < 0 or local_index >= packed_count + shared_count:
                raise ValueError("Compressed-mesh local vertex index is out of range")
            cached = decoded_local_vertices[local_index]
            if cached is not None:
                return cached
            if local_index < packed_count:
                code = int(packed_vertices[first_packed + local_index])
                point = (
                    codec[0] + (code & 0x7FF) * codec[3],
                    codec[1] + ((code >> 11) & 0x7FF) * codec[4],
                    codec[2] + ((code >> 22) & 0x3FF) * codec[5],
                )
            else:
                local_shared = local_index - packed_count
                shared_ref = int(shared_indices[first_shared + local_shared])
                global_ref = page * 65536 + shared_ref
                if global_ref >= len(shared_vertices):
                    raise ValueError("Compressed-mesh shared vertex index is out of range")
                code = int(shared_vertices[global_ref])
                point = (
                    domain_min[0] + (code & 0x1FFFFF) / 2097151.0 * domain_span[0],
                    domain_min[1] + ((code >> 21) & 0x1FFFFF) / 2097151.0 * domain_span[1],
                    domain_min[2] + ((code >> 42) & 0x3FFFFF) / 4194303.0 * domain_span[2],
                )
            if not all(math.isfinite(value) for value in point):
                raise ValueError("Compressed-mesh vertex decoded to a non-finite value")
            decoded = tuple(float(value) for value in point)
            decoded_local_vertices[local_index] = decoded
            return decoded

        for primitive_index in range(first_primitive, first_primitive + primitive_count):
            record = primitive_records[primitive_index]
            primitive_record_count += 1
            if record == (0xDE, 0xAD, 0xDE, 0xAD):
                dead_primitive_count += 1
                continue
            # This encoding distinguishes custom records from triangles/quads.
            if record[1] == record[3]:
                custom_primitive_count += 1
                continue
            a, b, c = (store_vertex(decode_vertex(index)) for index in record[:3])
            triangle_vertex_indices.append((a, b, c))
            if record[2] != record[3]:
                d = store_vertex(decode_vertex(record[3]))
                triangle_vertex_indices.append((a, c, d))

    if custom_primitive_count:
        raise ValueError(
            "Compressed mesh contains %d unsupported custom primitive record(s)"
            % custom_primitive_count
        )
    return {
        "vertices": output_vertices,
        "triangle_vertex_indices": triangle_vertex_indices,
        "sections": sections["count"],
        "primitive_records": primitive_record_count,
        "custom_primitives": custom_primitive_count,
        "dead_primitives": dead_primitive_count,
    }


def _material_flag_map(inventory):
    result = {}
    for module in inventory.get("modules", []):
        if module.get("resource_type") != "HKBodyFlagsData":
            continue
        for flag in module.get("body_flags", []):
            name = str(flag.get("name") or "").strip()
            if name:
                result[name.casefold()] = flag
    return result


def _resolve_body_material(body, flags_by_name, material_index):
    body_name = str(body.get("name") or "").strip()
    candidates = [body_name]
    if body_name.casefold().startswith("s_"):
        candidates.append(body_name[2:])
    flag = next(
        (flags_by_name.get(name.casefold()) for name in candidates if flags_by_name.get(name.casefold())),
        None,
    )
    material_name = str((flag or {}).get("name") or (candidates[-1] if candidates else "")).strip()
    lookup = (
        material_index
        if isinstance(material_index, dict)
        else {name.casefold(): index for index, name in enumerate(material_index)}
    )
    target = material_name.casefold()
    if target not in lookup and target.startswith("gun_") and "gun" in lookup:
        target = "gun"
    if target not in lookup:
        raise ValueError(
            "Havok body %r does not map to any collision material: %r"
            % (body_name, material_name)
        )
    return lookup[target], material_name


def _named_values(value, target_name):
    """Yield every nested field value whose name matches a Havok member."""
    target = target_name.casefold()
    if isinstance(value, dict):
        for name, child in value.items():
            if str(name).casefold() == target:
                yield child
            else:
                for nested in _named_values(child, target_name):
                    yield nested
    elif isinstance(value, (list, tuple)):
        for child in value:
            for nested in _named_values(child, target_name):
                yield nested


def _item_references(value):
    """Yield ITEM references nested below a reflected Havok field."""
    if isinstance(value, dict):
        if "item_ref" in value:
            try:
                yield int(value.get("item_ref") or 0)
            except (TypeError, ValueError, OverflowError):
                raise ValueError("Havok shape contains a malformed ITEM reference")
        else:
            for child in value.values():
                for nested in _item_references(child):
                    yield nested
    elif isinstance(value, (list, tuple)):
        for child in value:
            for nested in _item_references(child):
                yield nested


def _validate_compressed_shape_features(shape, graph):
    """Reject compressed-shape features whose collision geometry is not decoded."""
    for entry in shape.get("entries") or ():
        if not isinstance(entry, dict):
            continue
        for value in _named_values(entry, "numConvexShapes"):
            try:
                count = int(value or 0)
            except (TypeError, ValueError, OverflowError):
                raise ValueError("Compressed mesh has an invalid numConvexShapes value")
            if count:
                raise ValueError(
                    "Compressed mesh contains unsupported convex-shape entries"
                )
        for value in _named_values(entry, "externShapes"):
            references = list(_item_references(value))
            if references:
                # A zero ITEM reference is the normal empty hkRelArray form.
                # Only a non-zero reference with elements is unsupported.
                for reference in references:
                    if not reference:
                        continue
                    item = graph.item(reference)
                    if item.get("count", 0):
                        raise ValueError(
                            "Compressed mesh contains unsupported externShapes data"
                        )
            elif value not in (None, 0, False, [], {}):
                shape_item = graph.item(shape.get("item"))
                shape_type_info = graph.types[shape_item["type_index"]]
                extern_member = [
                    member for member in graph._all_members(shape_type_info)
                    if member["name"].casefold() == "externshapes"
                ]
                member_details = []
                for member in extern_member:
                    member_type = graph.types[member["type_index"]]
                    member_details.append({
                        "offset": member["offset"],
                        "type_index": member["type_index"],
                        "type": member_type.get("name"),
                        "size": member_type.get("resolved_size"),
                        "format": member_type.get("resolved_format"),
                        "subtype": member_type.get("subtype"),
                        "members": graph._all_members(member_type),
                    })
                raise ValueError(
                    "Compressed mesh contains an undecoded externShapes value: "
                    "shape_type=%s value=%r reflected=%r"
                    % (shape_item.get("type"), value, member_details)
                )


def _body_triangles(graph, body, compressed_cache, convex_by_vertices):
    body_pose = _matrix_from_fields(body.get("pose_fields") or {})
    output = []
    for shape in body.get("shape_graph", []):
        shape_type = shape.get("type")
        world = body_pose
        for instance in shape.get("instance_path", []):
            world = _compose(world, _matrix_from_fields(instance))

        if shape_type == "hknpCompressedMeshShape":
            _validate_compressed_shape_features(shape, graph)
            for data_id in _shape_data_refs(shape, graph):
                if data_id not in compressed_cache:
                    compressed_cache[data_id] = _decode_compressed_mesh_data(graph, data_id)
                mesh = compressed_cache[data_id]
                transformed_vertices = tuple(
                    _transform_point(world, point) for point in mesh["vertices"]
                )
                output.extend(
                    tuple(transformed_vertices[index] for index in face)
                    for face in mesh["triangle_vertex_indices"]
                )
        elif shape_type in ("hknpConvexShape", "hknpTriangleShape"):
            entries = shape.get("entries") or [shape.get("first_entry", {})]
            if not entries:
                raise ValueError(
                    "Havok %s has no convex-shape entries" % shape_type
                )
            for entry in entries:
                if not isinstance(entry, dict):
                    raise ValueError(
                        "Havok %s contains a malformed convex-shape entry" % shape_type
                    )
                for radius in _named_values(entry, "convexRadius"):
                    try:
                        radius = float(radius or 0.0)
                    except (TypeError, ValueError, OverflowError):
                        raise ValueError("Havok convexRadius is not numeric")
                    if not math.isfinite(radius) or radius > 1e-6:
                        raise ValueError(
                            "Havok convexRadius is non-zero and is not represented by the extracted hull"
                        )
                hull = entry.get("hull", {})
                vertices_id = graph.ref(hull, "vertices")
                piece = convex_by_vertices.get(vertices_id)
                if piece is None:
                    raise ValueError(
                        "Havok %s references convex vertices that were not decoded"
                        % shape_type
                    )
                transformed_vertices = tuple(
                    _transform_point(world, point) for point in piece.vertices
                )
                output.extend(
                    tuple(transformed_vertices[index] for index in face)
                    for face in piece.triangles
                )
        elif shape_type == "hknpCompoundShape":
            # Compound nodes only describe instance transforms; their child
            # shapes are already expanded into shape_graph by the Havok reader.
            continue
        else:
            raise ValueError(
                "Unsupported Havok collision shape type %r; refusing partial mesh conversion"
                % shape_type
            )
    return output


def _triangle_plane(triangle):
    p0, p1, p2 = triangle
    a = (p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
    b = (p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2])
    normal = legacy.cross(a, b)
    length = math.sqrt(sum(value * value for value in normal))
    if length <= 1.0e-12 or not math.isfinite(length):
        return None
    normal = tuple(value / length for value in normal)
    return normal + (sum(normal[i] * p0[i] for i in range(3)),)


def _bsp2_tree(triangles, leaf_size=10, triangle_planes=None):
    """Build a BigWorld-compatible BSP; crossing triangles enter both children.

    Candidate classification and selected-plane splitting require an FP64
    OpenCL GPU/accelerator. There is no CPU classifier or CPU fallback.
    Havok decoding, candidate-plane construction, BSP recursion, serialization,
    and validation remain on the CPU.
    """
    if not triangles:
        raise ValueError("Cannot build BSP2 for an empty collision mesh")
    tolerance = legacy.BSP2_PLANE_TOLERANCE
    if triangle_planes is None:
        triangle_planes = [_triangle_plane(triangle) for triangle in triangles]
    elif len(triangle_planes) != len(triangles):
        raise ValueError("BSP2 triangle-plane cache does not match triangle count")
    dummy_plane = (1.0, 0.0, 0.0, 0.0)
    nodes = []
    if len(triangles) > leaf_size:
        accelerator = bsp2_opencl.create_classifier(
            triangles, leaf_size=leaf_size
        )
    else:
        bsp2_opencl.mark_no_partition()
        accelerator = None

    def build(indices, depth):
        node_index = len(nodes)
        node = {
            "front": _SENTINEL,
            "back": _SENTINEL,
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

        candidate_planes = [
            triangle_planes[candidate]
            for candidate in candidates
            if triangle_planes[candidate] is not None
        ]

        device_counts = (
            accelerator.classify(indices, candidate_planes, tolerance)
            if candidate_planes else []
        )

        best_plane = None
        best_plane_index = None
        best_score = None
        for plane_index, plane in enumerate(candidate_planes):
            counts = device_counts[plane_index]
            front_count, back_count, on_count, crossing_count = counts

            if not front_count or not back_count or not on_count:
                continue
            if front_count >= len(indices) or back_count >= len(indices):
                continue
            child_reference_count = front_count + back_count
            if child_reference_count > len(indices) * 1.5:
                continue
            score = (
                crossing_count,
                abs(front_count - back_count),
                max(front_count, back_count),
                child_reference_count,
            )
            if best_score is None or score < best_score:
                best_plane = plane
                best_plane_index = plane_index
                best_score = score

        if best_plane is None:
            node["triangles"] = list(indices)
            return node_index

        front, back, on = accelerator.split(
            indices, best_plane_index
        )
        node["plane"] = best_plane
        node["triangles"] = on
        node["front"] = build(front, depth + 1)
        node["back"] = build(back, depth + 1)
        return node_index

    build(list(range(len(triangles))), 0)
    return nodes

def write_bsp2_v2(triangles, bounds, triangle_material_indices, triangle_planes=None):
    """Serialize BSP2 v2 with direct triangles and shared references."""
    if not triangles:
        raise ValueError("Cannot write an empty BSP2 collision mesh")
    if len(triangles) != len(triangle_material_indices):
        raise ValueError("BSP2 material-index count does not match triangle count")
    if any(not 0 <= int(value) <= 0xFFFF for value in triangle_material_indices):
        raise ValueError("BSP2 material index is outside uint16 range")

    nodes = _bsp2_tree(triangles, triangle_planes=triangle_planes)
    for node_index, node in enumerate(nodes):
        if node["front"] == _SENTINEL and node["back"] == _SENTINEL:
            continue
        plane = node["plane"]
        for source_index in node["triangles"]:
            distances = [
                sum(plane[axis] * point[axis] for axis in range(3)) - plane[3]
                for point in triangles[source_index]
            ]
            max_distance = max(abs(value) for value in distances)
            if max_distance > legacy.BSP2_PLANE_TOLERANCE + 1e-6:
                raise ValueError(
                    "BSP2 builder node %d contains source triangle %d "
                    "which is %.6g m from its plane"
                    % (node_index, source_index, max_distance)
                )
    order = []
    remap = {}
    serialized_nodes = []
    shared_triangle_order = []

    for node in nodes:
        direct = []
        shared = []
        for source_index in node["triangles"]:
            target_index = remap.get(source_index)
            if target_index is None:
                target_index = len(order)
                remap[source_index] = target_index
                order.append(source_index)
                direct.append(target_index)
            else:
                shared.append(target_index)

        if direct and direct != list(range(direct[0], direct[0] + len(direct))):
            raise ValueError("BSP2 node direct triangles are not contiguous")
        direct_offset = direct[0] if direct else _SENTINEL
        shared_offset = len(shared_triangle_order) if shared else _SENTINEL
        shared_triangle_order.extend(shared)
        serialized_nodes.append({
            "front": node["front"],
            "back": node["back"],
            "plane": node["plane"],
            "direct_offset": direct_offset,
            "direct_count": len(direct),
            "shared_offset": shared_offset,
            "shared_count": len(shared),
        })

    if len(order) != len(triangles) or len(remap) != len(triangles):
        raise ValueError("BSP2 tree did not assign every source triangle")
    if len(shared_triangle_order) > 0xFFFFFFFF:
        raise ValueError("BSP2 shared-triangle table exceeds uint32 count")

    low, high = bounds
    body = bytearray(struct.pack(
        "<7I",
        legacy.BSP2_MAGIC, 16, 40, 40,
        len(triangles), len(nodes), len(shared_triangle_order),
    ))
    body.extend(struct.pack("<8f", *(tuple(low) + tuple(high) + (0.0, 0.0))))
    for source_index in order:
        flat = tuple(float(value) for point in triangles[source_index] for value in point)
        if not all(math.isfinite(value) for value in flat):
            raise ValueError("BSP2 contains non-finite triangle coordinates")
        body.extend(struct.pack(
            "<9fHH", *flat, int(triangle_material_indices[source_index]), 0
        ))

    if shared_triangle_order:
        body.extend(struct.pack(
            "<" + "I" * len(shared_triangle_order), *shared_triangle_order
        ))
    for node in serialized_nodes:
        body.extend(struct.pack(
            "<II4fIIII",
            node["front"], node["back"],
            *node["plane"],
            node["direct_offset"], node["direct_count"],
            node["shared_offset"], node["shared_count"],
        ))

    result = bytes(body)
    try:
        stats = legacy.validate_bsp2_v2(
            result, strict_partition_planes=True
        )
    except ValueError as error:
        diagnostics = []
        for node_index, node in enumerate(serialized_nodes):
            if node["front"] == _SENTINEL and node["back"] == _SENTINEL:
                continue
            targets = list(range(
                node["direct_offset"],
                node["direct_offset"] + node["direct_count"],
            )) if node["direct_offset"] != _SENTINEL else []
            if node["shared_offset"] != _SENTINEL:
                targets.extend(shared_triangle_order[
                    node["shared_offset"]:
                    node["shared_offset"] + node["shared_count"]
                ])
            plane = node["plane"]
            for target_index in targets:
                source_index = order[target_index]
                distances = [
                    sum(plane[axis] * point[axis] for axis in range(3)) - plane[3]
                    for point in triangles[source_index]
                ]
                max_distance = max(abs(value) for value in distances)
                if max_distance > legacy.BSP2_PLANE_TOLERANCE + 1e-4:
                    diagnostics.append({
                        "node": node_index,
                        "target": target_index,
                        "source": source_index,
                        "distance": max_distance,
                        "plane": plane,
                        "points": triangles[source_index],
                    })
                    if len(diagnostics) >= 8:
                        break
            if len(diagnostics) >= 8:
                break
        raise ValueError(
            "%s; in-memory invalid references=%r" % (error, diagnostics)
        ) from error
    if stats["shared_triangle_pointers"] != len(shared_triangle_order):
        raise AssertionError("BSP2 shared-triangle table size changed during validation")
    return result


def _write_vertex_section(triangles):
    """Write stock 0.9.22 BPVTxyznuvtb vertices, three records per face."""
    if not triangles:
        raise ValueError("Collision mesh has no triangles")
    count = len(triangles) * 3
    if count > 65535:
        raise ValueError("Collision visual exceeds the legacy uint16 vertex limit")
    header = bytearray(136)
    fmt = b"BPVTxyznuvtb"
    subtype = b"set3/xyznuvtbpc"
    header[:len(fmt)] = fmt
    header[68:68 + len(subtype)] = subtype
    struct.pack_into("<I", header, 132, count)
    output = bytearray(header)

    for p0, p1, p2 in triangles:
        edge_a = tuple(p1[i] - p0[i] for i in range(3))
        edge_b = tuple(p2[i] - p0[i] for i in range(3))
        normal = legacy.unit(legacy.cross(edge_a, edge_b))
        axis = (1.0, 0.0, 0.0) if abs(normal[0]) < 0.85 else (0.0, 1.0, 0.0)
        tangent = legacy.unit(legacy.cross(axis, normal), fallback=(0.0, 1.0, 0.0))
        bitangent = legacy.unit(legacy.cross(normal, tangent), fallback=(1.0, 0.0, 0.0))
        for point in (p0, p1, p2):
            output.extend(struct.pack("<3f", *point))
            output.extend(legacy.pack_set3(normal))
            output.extend(struct.pack("<2f", 0.0, 0.0))
            output.extend(legacy.pack_set3(tangent))
            output.extend(legacy.pack_set3(bitangent))
    return bytes(output), count



def _group_visual_triangles_by_material(triangles, triangle_material_indices):
    """Order visual faces by material so each primitive group has one vertex range."""
    if len(triangles) != len(triangle_material_indices):
        raise ValueError("Collision material count does not match the triangle list")
    order = sorted(
        range(len(triangles)),
        key=lambda index: (triangle_material_indices[index], index),
    )
    return (
        [triangles[index] for index in order],
        [triangle_material_indices[index] for index in order],
    )


def _write_index_section(vertex_count, triangle_material_indices, material_count):
    if vertex_count != len(triangle_material_indices) * 3:
        raise ValueError("Collision index count does not match the triangle list")
    if vertex_count > 65535:
        raise ValueError("Collision visual exceeds the legacy uint16 vertex limit")
    if any(not 0 <= int(value) < material_count for value in triangle_material_indices):
        raise ValueError("Collision index group references an unknown material")
    indices = []
    groups = bytearray()
    for material_index in range(material_count):
        triangle_positions = [
            index for index, value in enumerate(triangle_material_indices)
            if value == material_index
        ]
        if triangle_positions and triangle_positions != list(range(
            triangle_positions[0], triangle_positions[0] + len(triangle_positions)
        )):
            raise ValueError(
                "Collision vertices must be grouped contiguously by material"
            )
        start = len(indices)
        if triangle_positions:
            start_vertex = triangle_positions[0] * 3
            vertex_span = len(triangle_positions) * 3
            for triangle_index in triangle_positions:
                base = triangle_index * 3
                indices.extend((base, base + 1, base + 2))
        else:
            start_vertex = 0
            vertex_span = 0
        groups.extend(struct.pack(
            "<4I", start, len(triangle_positions), start_vertex, vertex_span
        ))
    header = bytearray(72)
    header[:4] = b"list"
    struct.pack_into("<II", header, 64, len(indices), material_count)
    if indices:
        header.extend(struct.pack("<" + "H" * len(indices), *indices))
    header.extend(groups)
    return bytes(header), len(indices)



def _build_fixture_resources(havok_payload, source_name, rel_havok,
                             output_vehicle, canonical_root, havok_parser):
    """Test adapter for explicitly injected parser fixtures; production never uses it."""
    convex_pieces, convex_metadata = havok_parser.extract_convex_pieces(havok_payload)
    inventory = havok_parser.extract_collision_shape_data_items(havok_payload)
    raw_names = getattr(havok_parser, "material_names", None)
    if raw_names is None:
        raw_names = convex_metadata.get("legacy_material_names") or []
    material_names = legacy.normalize_collision_material_names(raw_names) if raw_names else []
    if not material_names:
        raise ValueError("%s: Havok material-name table is empty" % source_name)

    selected = set(inventory.get("collision_shape_data_items", []))
    compressed_pieces, metadata = havok_parser.extract_compressed_mesh_pieces(
        havok_payload, selected_data_items=selected
    )
    if metadata.get("compressed_mesh_errors"):
        raise ValueError("Fixture collision mesh decode was partial: %r" % metadata["compressed_mesh_errors"])

    flags_by_name = _material_flag_map(inventory)
    material_indices = {name.casefold(): index for index, name in enumerate(material_names)}
    compressed_by_item = {piece.source_item: piece for piece in compressed_pieces}
    convex_by_item = {piece.source_item: piece for piece in convex_pieces}
    triangles = []
    triangle_material_indices = []
    body_sources = []
    graph = _FakeFixtureGraph()

    for module in inventory.get("modules", []):
        if str(module.get("resource_name", "")).casefold() != "collision physics data":
            continue
        if module.get("resource_type") != "hknpPhysicsSystemData":
            continue
        for system in module.get("systems", []):
            for body in system.get("bodies", []):
                body_triangles = []
                body_pose = _matrix_from_fields(body.get("pose_fields") or {})
                for shape in body.get("shape_graph", []):
                    world = body_pose
                    for instance in shape.get("instance_path", []):
                        world = _compose(world, _matrix_from_fields(instance))
                    if shape.get("type") == "hknpCompressedMeshShape":
                        for data_id in _shape_data_refs(shape, graph):
                            piece = compressed_by_item.get(data_id)
                            if piece is None:
                                continue
                            for face in piece.triangles:
                                points = tuple(piece.vertices[index] for index in face)
                                body_triangles.append(tuple(_transform_point(world, point) for point in points))
                    elif shape.get("type") in ("hknpConvexShape", "hknpTriangleShape"):
                        entries = shape.get("entries") or [shape.get("first_entry", {})]
                        for entry in entries:
                            hull = entry.get("hull", {}) if isinstance(entry, dict) else {}
                            vertices_id = graph.ref(hull, "vertices")
                            piece = convex_by_item.get(vertices_id)
                            if piece is None:
                                continue
                            for face in piece.triangles:
                                points = tuple(piece.vertices[index] for index in face)
                                body_triangles.append(tuple(_transform_point(world, point) for point in points))
                if not body_triangles:
                    continue
                material_index, material_name = _resolve_body_material(
                    body, flags_by_name, material_indices
                )
                triangles.extend(body_triangles)
                triangle_material_indices.extend([material_index] * len(body_triangles))
                body_sources.append({
                    "body": body.get("name"),
                    "material": material_name,
                    "triangles": len(body_triangles),
                })

    if not triangles:
        raise ValueError("%s: no collision triangles were decoded from fixture" % source_name)
    material_properties = legacy.extract_collision_material_properties(inventory, material_names)
    return _write_collision_outputs(
        triangles, triangle_material_indices, material_names, material_properties,
        source_name, rel_havok, output_vehicle, canonical_root,
        body_sources=body_sources, builder_name="collision_builder.py/test-fixture",
        extra_report={
            "fixture": True,
            "compressed_mesh_data_items": len(compressed_by_item),
            "compressed_mesh_objects": len(compressed_by_item),
            "compressed_mesh_triangles": len(triangles),
            "decoded_compressed_mesh_triangles": sum(len(piece.triangles) for piece in compressed_pieces),
            "material_mapping_warning": "",
            "material_flags_source": "HKBodyFlagsData.collisionFlags/normalMatKind",
        },
    )


class _FakeFixtureGraph:
    @staticmethod
    def ref(entry, field):
        value = entry.get(field, {}) if isinstance(entry, dict) else {}
        return value.get("item_ref", 0) if isinstance(value, dict) else 0


def _write_collision_outputs(triangles, triangle_material_indices, material_names,
                             material_properties, source_name, rel_havok,
                             output_vehicle, canonical_root, body_sources=None,
                             builder_name="collision_builder.py/v1", extra_report=None):
    build_started = perf_counter()
    phase_timings = {}
    phase_started = build_started
    if not triangles:
        raise ValueError("%s: collision mesh has no triangles" % source_name)
    valid_triangles = []
    valid_triangle_planes = []
    valid_material_indices = []
    degenerate = 0
    for triangle, material_index in zip(triangles, triangle_material_indices):
        plane = _triangle_plane(triangle)
        if plane is None:
            degenerate += 1
            continue
        valid_triangles.append(triangle)
        valid_triangle_planes.append(plane)
        valid_material_indices.append(material_index)
    triangles = valid_triangles
    triangle_planes = valid_triangle_planes
    triangle_material_indices = valid_material_indices
    if not triangles:
        raise ValueError("%s: all decoded collision faces are degenerate" % source_name)

    bounds = legacy.calculate_bounds(
        point for triangle in triangles for point in triangle
    )
    visual_triangles, visual_material_indices = _group_visual_triangles_by_material(
        triangles, triangle_material_indices
    )
    vertices_payload, vertex_count = _write_vertex_section(visual_triangles)
    indices_payload, index_count = _write_index_section(
        vertex_count, visual_material_indices, len(material_names)
    )
    phase_timings["collision_geometry_prepare_seconds"] = perf_counter() - phase_started
    phase_started = perf_counter()
    bsp_payload = write_bsp2_v2(
        triangles, bounds, triangle_material_indices,
        triangle_planes=triangle_planes,
    )
    phase_timings["bsp2_build_seconds"] = perf_counter() - phase_started
    phase_started = perf_counter()
    material_payload = legacy.make_bsp2_materials(material_names)
    visual_payload = legacy.make_collision_visual(
        bounds, vertex_count, index_count, material_names, material_properties,
        bounds_type=1 if rel_havok.stem.casefold().startswith("turret") else 3,
    )
    visual_root = legacy.decode_datasection(visual_payload, preserve_types=True)
    primitive_sections = legacy.add_visual_primitive_blob_aliases(
        visual_root,
        [
            legacy.PrimitiveSection("indices", indices_payload),
            legacy.PrimitiveSection("vertices", vertices_payload),
            legacy.PrimitiveSection("bsp2", bsp_payload),
            legacy.PrimitiveSection("bsp2_materials", material_payload),
        ],
    )
    primitive_payload = legacy.write_primitive_file(primitive_sections)
    model_rel = rel_havok.with_suffix(".model")
    visual_rel = rel_havok.with_suffix(".visual_processed")
    primitive_rel = rel_havok.with_suffix(".primitives_processed")
    stem = rel_havok.with_suffix("")
    resources = {
        model_rel: legacy.make_collision_model(bounds, canonical_root, stem, material_names),
        visual_rel: visual_payload,
        primitive_rel: primitive_payload,
    }
    for relative_path, payload in resources.items():
        destination = output_vehicle.joinpath(*relative_path.parts)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(payload)
    model_validation = legacy.validate_collision_model_resource_chain(
        resources[model_rel], output_vehicle, canonical_root
    )
    stats = legacy.validate_bsp2_v2(bsp_payload, strict_partition_planes=True)
    report = {
        "builder": builder_name,
        "havok_source": rel_havok.as_posix(),
        "generated": [path.as_posix() for path in resources],
        "triangles": len(triangles),
        "compressed_mesh_triangles": len(triangles),
        "degenerate_triangles_removed": degenerate,
        "bounds_min": bounds[0],
        "bounds_max": bounds[1],
        "bsp2_v2": stats,
        "bsp2_acceleration": bsp2_opencl.get_backend_info(),
        "collision_model_validation": model_validation,
        "material_ids": material_names,
        "material_properties": material_properties,
        "material_mapping_warning": "",
        "triangle_material_assignment": "Fixture body name mapped to HKBodyFlagsData",
        "selected_body_sources": body_sources or [],
        "body_material_assignments": body_sources or [],
        "material_flags_source": "HKBodyFlagsData.collisionFlags/normalMatKind",
        "bsp_strategy": "BigWorld-compatible BSP2; source triangles are serialized once and cross-plane triangles are shared into both child branches; internal-node triangles stay within 1 cm of their partition plane",
        "phase_timings": phase_timings,
        "total_seconds": perf_counter() - build_started,
    }
    report.update(extra_report or {})
    return report

def build_collision_resources(havok_payload: bytes, source_name: str,
                              rel_havok: PurePosixPath, output_vehicle,
                              canonical_root: PurePosixPath, havok_parser=None) -> dict:
    build_started = perf_counter()
    phase_timings = {}
    if havok_parser is not None and b"TAG0" not in havok_payload[:16]:
        return _build_fixture_resources(
            havok_payload, source_name, rel_havok, output_vehicle,
            canonical_root, havok_parser,
        )
    phase_started = perf_counter()
    graph = legacy.HavokTag0Graph(havok_payload)
    inventory = graph.collision_inventory()
    phase_timings["havok_graph_inventory_seconds"] = perf_counter() - phase_started
    collision_modules = [
        module for module in inventory.get("modules", [])
        if str(module.get("resource_name", "")).casefold() == "collision physics data"
        and module.get("resource_type") == "hknpPhysicsSystemData"
    ]
    if not collision_modules:
        raise ValueError("%s: Havok contains no Collision Physics Data resource" % source_name)

    graph_items = [
        legacy.Item(item["type_index"], item["offset"], item["count"])
        for item in graph.items
    ]
    type_names = [info["name"] for info in graph.types]
    material_names = legacy.normalize_collision_material_names(
        legacy.extract_material_names(havok_payload, graph.data, graph_items, type_names)
    )
    material_properties = legacy.extract_collision_material_properties(
        inventory, material_names
    )
    flags_by_name = _material_flag_map(inventory)
    material_indices = {name.casefold(): index for index, name in enumerate(material_names)}

    phase_started = perf_counter()
    convex_pieces, convex_metadata = legacy.extract_convex_pieces(havok_payload)
    convex_by_vertices = {piece.source_item: piece for piece in convex_pieces}
    phase_timings["havok_metadata_decode_seconds"] = perf_counter() - phase_started
    compressed_cache = {}
    triangles = []
    triangle_material_indices = []
    body_sources = []
    body_count = 0
    shape_instance_count = 0

    phase_started = perf_counter()
    for module in collision_modules:
        for system in module.get("systems", []):
            for body in system.get("bodies", []):
                body_count += 1
                body_triangles = _body_triangles(
                    graph, body, compressed_cache, convex_by_vertices
                )
                if not body_triangles:
                    continue
                material_index, material_name = _resolve_body_material(
                    body, flags_by_name, material_indices
                )
                triangles.extend(body_triangles)
                triangle_material_indices.extend([material_index] * len(body_triangles))
                shape_instance_count += len(body.get("shape_graph", []))
                body_sources.append({
                    "body": body.get("name"),
                    "material": material_name,
                    "triangles": len(body_triangles),
                })

    phase_timings["collision_geometry_decode_seconds"] = perf_counter() - phase_started
    if not triangles:
        raise ValueError("%s: no collision triangles were decoded from Collision Physics Data" % source_name)

    phase_started = perf_counter()
    # Reject degenerate faces rather than serializing unusable collision records.
    valid_triangles = []
    valid_material_indices = []
    degenerate = 0
    for triangle, material_index in zip(triangles, triangle_material_indices):
        if _triangle_plane(triangle) is None:
            degenerate += 1
            continue
        valid_triangles.append(triangle)
        valid_material_indices.append(material_index)
    triangles = valid_triangles
    triangle_material_indices = valid_material_indices
    if not triangles:
        raise ValueError("%s: all decoded collision faces are degenerate" % source_name)

    bounds = legacy.calculate_bounds(
        point for triangle in triangles for point in triangle
    )
    visual_triangles, visual_material_indices = _group_visual_triangles_by_material(
        triangles, triangle_material_indices
    )
    vertices_payload, vertex_count = _write_vertex_section(visual_triangles)
    indices_payload, index_count = _write_index_section(
        vertex_count, visual_material_indices, len(material_names)
    )
    bsp_payload = write_bsp2_v2(triangles, bounds, triangle_material_indices)
    material_payload = legacy.make_bsp2_materials(material_names)
    visual_payload = legacy.make_collision_visual(
        bounds,
        vertex_count,
        index_count,
        material_names,
        material_properties,
        bounds_type=1 if rel_havok.stem.casefold().startswith("turret") else 3,
    )

    visual_root = legacy.decode_datasection(visual_payload, preserve_types=True)
    primitive_sections = legacy.add_visual_primitive_blob_aliases(
        visual_root,
        [
            legacy.PrimitiveSection("indices", indices_payload),
            legacy.PrimitiveSection("vertices", vertices_payload),
            legacy.PrimitiveSection("bsp2", bsp_payload),
            legacy.PrimitiveSection("bsp2_materials", material_payload),
        ],
    )
    primitive_payload = legacy.write_primitive_file(primitive_sections)

    model_rel = rel_havok.with_suffix(".model")
    visual_rel = rel_havok.with_suffix(".visual_processed")
    primitive_rel = rel_havok.with_suffix(".primitives_processed")
    stem = rel_havok.with_suffix("")
    resources = {
        model_rel: legacy.make_collision_model(bounds, canonical_root, stem, material_names),
        visual_rel: visual_payload,
        primitive_rel: primitive_payload,
    }
    for relative_path, payload in resources.items():
        destination = output_vehicle.joinpath(*relative_path.parts)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(payload)

    model_validation = legacy.validate_collision_model_resource_chain(
        resources[model_rel], output_vehicle, canonical_root
    )
    bsp_stats = legacy.validate_bsp2_v2(bsp_payload, strict_partition_planes=True)
    phase_timings["collision_serialize_validate_seconds"] = perf_counter() - phase_started
    phase_timings["collision_total_seconds"] = perf_counter() - build_started
    return {
        "builder": "collision_builder.py/v1",
        "havok_source": rel_havok.as_posix(),
        "generated": [path.as_posix() for path in resources],
        "collision_body_count": body_count,
        "compressed_mesh_objects": len(compressed_cache),
        "compressed_mesh_sections": sum(value["sections"] for value in compressed_cache.values()),
        "compressed_mesh_primitive_records": sum(value["primitive_records"] for value in compressed_cache.values()),
        "compressed_mesh_triangles": len(triangles),
        "decoded_compressed_mesh_triangles": sum(len(value["triangle_vertex_indices"]) for value in compressed_cache.values()),
        "compressed_mesh_decode_errors": [],
        "compressed_mesh_custom_primitives_not_emitted": sum(value["custom_primitives"] for value in compressed_cache.values()),
        "compressed_mesh_dead_primitives_not_emitted": sum(value["dead_primitives"] for value in compressed_cache.values()),
        "decoded_compressed_mesh_data_items": len(compressed_cache),
        "decoded_convex_hull_pieces": len(convex_pieces),
        "shape_instances_seen": shape_instance_count,
        "triangles": len(triangles),
        "degenerate_triangles_removed": degenerate,
        "bounds_min": bounds[0],
        "bounds_max": bounds[1],
        "bsp2_v2": bsp_stats,
        "bsp2_acceleration": bsp2_opencl.get_backend_info(),
        "timings_seconds": phase_timings,
        "collision_model_validation": model_validation,
        "material_ids": material_names,
        "material_properties": material_properties,
        "material_flags_source": "HKBodyFlagsData.collisionFlags/normalMatKind",
        "triangle_material_assignment": "Collision Physics Data body name mapped to HKBodyFlagsData; no Physics Physics Data substitute",
        "material_mapping_warning": "",
        "selected_body_sources": body_sources,
        "body_material_assignments": body_sources,
        "legacy_vertex_layout": "BPVTxyznuvtb / set3/xyznuvtbpc / stride 32",
        "legacy_index_layout": "list / uint16",
        "note": "Collision geometry is decoded from Collision Physics Data; every compressed mesh part and nested shape transform is applied.",
        "convex_decode_metadata": {
            "convex_signature_runs": convex_metadata.get("convex_signature_runs", 0),
            "convex_pieces_decoded": convex_metadata.get("convex_pieces_decoded", 0),
        },
        "bsp_strategy": "BigWorld-compatible BSP2; source triangles are serialized once and cross-plane triangles are shared into both child branches; internal-node triangles stay within 1 cm of their partition plane",
    }
