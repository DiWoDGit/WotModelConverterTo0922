# -*- coding: utf-8 -*-
"""Append new-client contour PNGs to the two legacy Scaleform atlases."""
from __future__ import annotations

import struct
import zipfile
import zlib
import xml.etree.ElementTree as ET
from pathlib import Path

_ATLASES = ("vehicleMarkerAtlas", "battleAtlas")
_ATLAS_RESOURCE_ROOT = "gui/flash/atlases/"
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_MAX_ATLAS_SIZE = 4096
_PADDING = 4


def _align(value, multiple=4):
    return ((value + multiple - 1) // multiple) * multiple


def _next_power_of_two(value):
    return 1 << (max(1, value) - 1).bit_length()


def _png_rgba(payload):
    """Decode the common 8-bit RGB, RGBA and indexed PNG formats."""
    if not payload.startswith(_PNG_SIGNATURE):
        raise ValueError("not a PNG file")

    width = height = bit_depth = color_type = None
    palette = b""
    transparency = b""
    compressed = bytearray()
    offset = len(_PNG_SIGNATURE)
    while offset + 12 <= len(payload):
        chunk_length = struct.unpack_from(">I", payload, offset)[0]
        chunk_type = payload[offset + 4:offset + 8]
        start = offset + 8
        end = start + chunk_length
        if end + 4 > len(payload):
            raise ValueError("truncated PNG chunk")
        chunk = payload[start:end]
        if chunk_type == b"IHDR":
            if len(chunk) != 13:
                raise ValueError("invalid PNG IHDR")
            width, height, bit_depth, color_type, compression, filtering, interlace = struct.unpack(
                ">IIBBBBB", chunk
            )
            if not width or not height or bit_depth != 8 or compression or filtering or interlace:
                raise ValueError("unsupported PNG dimensions, bit depth or interlace mode")
        elif chunk_type == b"PLTE":
            palette = chunk
        elif chunk_type == b"tRNS":
            transparency = chunk
        elif chunk_type == b"IDAT":
            compressed.extend(chunk)
        elif chunk_type == b"IEND":
            break
        offset = end + 4

    channels = {2: 3, 3: 1, 6: 4}.get(color_type)
    if width is None or channels is None:
        raise ValueError("unsupported PNG colour type")
    if color_type == 3 and (not palette or len(palette) % 3):
        raise ValueError("invalid indexed PNG palette")

    row_bytes = width * channels
    try:
        raw = zlib.decompress(bytes(compressed))
    except zlib.error as error:
        raise ValueError("invalid PNG image data: %s" % error)
    if len(raw) != height * (row_bytes + 1):
        raise ValueError("unexpected PNG decompressed data length")

    decoded = bytearray(height * row_bytes)
    source_offset = 0
    for y in range(height):
        filter_type = raw[source_offset]
        source_offset += 1
        row_start = y * row_bytes
        previous_start = row_start - row_bytes
        for x in range(row_bytes):
            value = raw[source_offset + x]
            left = decoded[row_start + x - channels] if x >= channels else 0
            above = decoded[previous_start + x] if y else 0
            upper_left = decoded[previous_start + x - channels] if y and x >= channels else 0
            if filter_type == 1:
                value += left
            elif filter_type == 2:
                value += above
            elif filter_type == 3:
                value += (left + above) // 2
            elif filter_type == 4:
                predictor = left + above - upper_left
                pa, pb, pc = abs(predictor - left), abs(predictor - above), abs(predictor - upper_left)
                value += left if pa <= pb and pa <= pc else above if pb <= pc else upper_left
            elif filter_type != 0:
                raise ValueError("unsupported PNG row filter %d" % filter_type)
            decoded[row_start + x] = value & 255
        source_offset += row_bytes

    output = bytearray(width * height * 4)
    for index in range(width * height):
        source = index * channels
        destination = index * 4
        if color_type == 6:
            output[destination:destination + 4] = decoded[source:source + 4]
        elif color_type == 2:
            output[destination:destination + 4] = decoded[source:source + 3] + b"\xff"
        else:
            palette_index = decoded[source]
            palette_offset = palette_index * 3
            if palette_offset + 3 > len(palette):
                raise ValueError("PNG palette index is out of range")
            alpha = transparency[palette_index] if palette_index < len(transparency) else 255
            output[destination:destination + 4] = palette[palette_offset:palette_offset + 3] + bytes((alpha,))
    return width, height, bytes(output)


def _package_index(packages_dir, resource_names):
    wanted = {name.casefold() for name in resource_names}
    found = {}
    packages = sorted(
        (path for path in Path(packages_dir).rglob("*.pkg") if path.is_file()),
        key=lambda path: (0 if path.name.casefold() == "gui.pkg" else 1, path.as_posix().casefold()),
    )
    for package in packages:
        try:
            with zipfile.ZipFile(package, "r") as archive:
                for info in archive.infolist():
                    if info.is_dir():
                        continue
                    name = info.filename.replace("\\", "/").lstrip("/").casefold()
                    if name.startswith("res/"):
                        name = name[4:]
                    if name in wanted and name not in found:
                        found[name] = (package, info.filename)
        except (OSError, zipfile.BadZipFile, RuntimeError):
            continue
    return found


def _read_package_item(index, resource_name):
    key = resource_name.casefold()
    if key not in index:
        raise FileNotFoundError("resource is missing from old client packages: " + resource_name)
    package, member = index[key]
    with zipfile.ZipFile(package, "r") as archive:
        return archive.read(member)


def _atlas_entries(root):
    entries = {}
    for node in root.iter("SubTexture"):
        name_node = node.find("name")
        if name_node is None or not name_node.text:
            continue
        name = name_node.text.strip()
        for field in ("x", "y", "width", "height"):
            field_node = node.find(field)
            if field_node is None or field_node.text is None:
                raise ValueError("atlas item %s has no %s" % (name, field))
            int(field_node.text.strip())
        entries[name.casefold()] = name
    return entries


def _pack_sprites(width, start_y, icons):
    x = 0
    y = _align(start_y)
    row_height = 0
    placements = {}
    for icon in sorted(icons, key=lambda item: (-_align(item["width"]), -_align(item["height"]), item["name"].casefold())):
        sprite_width = _align(icon["width"])
        sprite_height = _align(icon["height"])
        if sprite_width > width:
            raise ValueError("contour PNG is wider than the target atlas: " + icon["name"])
        if x and x + sprite_width > width:
            y = _align(y + row_height + _PADDING)
            x = 0
            row_height = 0
        placements[icon["name"].casefold()] = (x, y)
        x += sprite_width + _PADDING
        row_height = max(row_height, sprite_height)
    return placements, y + row_height


def _dds_dxt5_header(width, height):
    blocks_x = max(1, (width + 3) // 4)
    blocks_y = max(1, (height + 3) // 4)
    linear_size = blocks_x * blocks_y * 16
    flags = 0x1 | 0x2 | 0x4 | 0x1000 | 0x80000
    pixel_format = struct.pack(
        "<8I", 32, 0x4, int.from_bytes(b"DXT5", "little"), 0, 0, 0, 0, 0
    )
    header = bytearray(b"DDS ")
    header.extend(struct.pack("<7I", 124, flags, height, width, linear_size, 0, 1))
    header.extend(b"\0" * 44)
    header.extend(pixel_format)
    header.extend(struct.pack("<5I", 0x1000, 0, 0, 0, 0))
    if len(header) != 128:
        raise ValueError("internal DDS header error")
    return bytes(header)


def _paint_icon_blocks(block_data, blocks_x, icon, x, y):
    from modules.model_converter import _encode_dxt5_alpha_block, _encode_dxt_color_block

    width, height, rgba = icon["width"], icon["height"], icon["rgba"]
    start_block_x, start_block_y = x // 4, y // 4
    for by in range((height + 3) // 4):
        for bx in range((width + 3) // 4):
            pixels = []
            for py in range(4):
                source_y = by * 4 + py
                for px in range(4):
                    source_x = bx * 4 + px
                    edge_x = min(source_x, width - 1)
                    edge_y = min(source_y, height - 1)
                    source = (edge_y * width + edge_x) * 4
                    red, green, blue, alpha = rgba[source:source + 4]
                    if source_x >= width or source_y >= height:
                        alpha = 0
                    pixels.append((red, green, blue, alpha))
            block = _encode_dxt5_alpha_block(pixels) + _encode_dxt_color_block(pixels)
            destination = ((start_block_y + by) * blocks_x + start_block_x + bx) * 16
            block_data[destination:destination + 16] = block


def _build_atlas_dds(source_dds, icons):
    from modules.model_converter import DDSConversionError, _decode_dds_mips, _encode_dds_from_mips, _parse_dds

    info = _parse_dds(source_dds)
    old_width, old_height = info["width"], info["height"]
    width_candidates = [old_width]
    for candidate in (_next_power_of_two(old_width * 2), _MAX_ATLAS_SIZE):
        if candidate not in width_candidates and candidate <= _MAX_ATLAS_SIZE:
            width_candidates.append(candidate)

    selected = None
    for atlas_width in width_candidates:
        if atlas_width < old_width:
            continue
        sprite_positions, required_height = _pack_sprites(atlas_width, old_height, icons)
        atlas_height = _next_power_of_two(required_height)
        if atlas_height <= _MAX_ATLAS_SIZE:
            selected = (atlas_width, atlas_height, sprite_positions)
            break
    if selected is None:
        raise ValueError("new vehicle contours exceed the 4096x4096 atlas limit")

    atlas_width, atlas_height, sprite_positions = selected
    blocks_x = max(1, (atlas_width + 3) // 4)
    blocks_y = max(1, (atlas_height + 3) // 4)
    old_blocks_x = max(1, (old_width + 3) // 4)
    old_blocks_y = max(1, (old_height + 3) // 4)

    if info["format"] == "BC3":
        block_size = 16
        source_offset = info["payload_offset"]
        source_row_size = old_blocks_x * block_size
        source_top_size = old_blocks_y * source_row_size
        if len(source_dds) < source_offset + source_top_size:
            raise DDSConversionError("old atlas DDS has a truncated top mip")
        output = bytearray(b"\0" * (blocks_x * blocks_y * block_size))
        for row in range(old_blocks_y):
            source_start = source_offset + row * source_row_size
            destination_start = row * blocks_x * block_size
            output[destination_start:destination_start + source_row_size] = source_dds[
                source_start:source_start + source_row_size
            ]
        for icon in icons:
            _paint_icon_blocks(
                output, blocks_x, icon, *sprite_positions[icon["name"].casefold()]
            )
        return _dds_dxt5_header(atlas_width, atlas_height) + bytes(output), sprite_positions, atlas_width, atlas_height

    # Rare non-DXT5 source atlases use the existing general decoder/encoder.
    _old_info, old_mips = _decode_dds_mips(source_dds)
    old_rgba = old_mips[0][2]
    canvas = bytearray(atlas_width * atlas_height * 4)
    for row in range(old_height):
        source_start = row * old_width * 4
        destination_start = row * atlas_width * 4
        canvas[destination_start:destination_start + old_width * 4] = old_rgba[
            source_start:source_start + old_width * 4
        ]
    for icon in icons:
        x, y = sprite_positions[icon["name"].casefold()]
        for row in range(icon["height"]):
            source_start = row * icon["width"] * 4
            destination_start = ((y + row) * atlas_width + x) * 4
            canvas[destination_start:destination_start + icon["width"] * 4] = icon["rgba"][
                source_start:source_start + icon["width"] * 4
            ]
    encoded, _format = _encode_dds_from_mips([(atlas_width, atlas_height, bytes(canvas))])
    return encoded, sprite_positions, atlas_width, atlas_height


def _append_xml_items(source_xml, icons, placements):
    root = ET.fromstring(source_xml)
    existing = _atlas_entries(root)
    added = 0
    for icon in icons:
        key = icon["name"].casefold()
        if key in existing:
            continue
        x, y = placements[key]
        item = ET.SubElement(root, "SubTexture")
        for tag, value in (
            ("name", icon["name"]), ("x", x), ("y", y),
            ("width", icon["width"]), ("height", icon["height"]),
        ):
            child = ET.SubElement(item, tag)
            child.text = " %s " % value
        added += 1
    ET.indent(root, space="\t")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True), added


def _atomic_write(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".atlas_tmp")
    temporary.write_bytes(payload)
    temporary.replace(path)


def merge_vehicle_icon_atlases(contour_dir, res_mods_version, old_packages_dir, logger=None):
    """Install missing contour sprites into both 0.9.22 atlases, idempotently."""
    contour_dir = Path(contour_dir)
    if not contour_dir.is_dir():
        return {name: 0 for name in _ATLASES}

    icons = []
    seen = set()
    for png_path in sorted(contour_dir.glob("*.png"), key=lambda path: path.name.casefold()):
        name = png_path.stem.strip()
        if not name or name.casefold() in seen:
            continue
        seen.add(name.casefold())
        try:
            width, height, rgba = _png_rgba(png_path.read_bytes())
            icons.append({"name": name, "width": width, "height": height, "rgba": rgba})
        except Exception as error:
            if logger:
                logger.warning("VEHICLE_ATLAS_PNG_SKIP file=%s error=%s", png_path, error)

    if not icons:
        return {name: 0 for name in _ATLASES}

    resource_names = []
    for atlas_name in _ATLASES:
        for extension in (".xml", ".dds"):
            resource_names.append(_ATLAS_RESOURCE_ROOT + atlas_name + extension)
    package_index = _package_index(old_packages_dir, resource_names)

    target_dir = Path(res_mods_version) / "gui" / "flash" / "atlases"
    results = {}
    for atlas_name in _ATLASES:
        xml_path = target_dir / (atlas_name + ".xml")
        dds_path = target_dir / (atlas_name + ".dds")
        if xml_path.is_file() and dds_path.is_file():
            source_xml = xml_path.read_bytes()
            source_dds = dds_path.read_bytes()
            origin = "res_mods"
        else:
            resource_prefix = _ATLAS_RESOURCE_ROOT + atlas_name
            source_xml = _read_package_item(package_index, resource_prefix + ".xml")
            source_dds = _read_package_item(package_index, resource_prefix + ".dds")
            origin = "old-client package"

        existing = _atlas_entries(ET.fromstring(source_xml))
        missing = [icon for icon in icons if icon["name"].casefold() not in existing]
        if not missing:
            results[atlas_name] = 0
            if logger:
                logger.info("VEHICLE_ATLAS_MERGE atlas=%s added=0 origin=%s", atlas_name, origin)
            continue

        new_dds, placements, width, height = _build_atlas_dds(source_dds, missing)
        new_xml, xml_added = _append_xml_items(source_xml, missing, placements)
        if xml_added != len(missing):
            raise ValueError(
                "%s: atlas XML added %d of %d missing sprites" %
                (atlas_name, xml_added, len(missing))
            )
        _atomic_write(dds_path, new_dds)
        _atomic_write(xml_path, new_xml)
        results[atlas_name] = xml_added
        if logger:
            logger.info(
                "VEHICLE_ATLAS_MERGE atlas=%s added=%d size=%dx%d origin=%s",
                atlas_name, xml_added, width, height, origin,
            )
    return results
