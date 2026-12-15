# -*- coding: utf-8 -*-
"""Install converted vehicle resources, icons, modules, lists and translations into WoT 0.9.22.

Run AFTER run_legacy_convert.py. The script installs output/vehicles/** into
res_mods/<version>/vehicles/** and output/gui/** into res_mods/<version>/gui/**
(overwriting existing resources), then merges:
  output/_chassis, _turrets, _guns, _engines, _radios, _shells, _fueltanks
      -> res_mods/<version>/scripts/item_defs/vehicles/<nation>/components/*.xml
  output/_lists/<VehicleID>.xml
      -> res_mods/<version>/scripts/item_defs/vehicles/<nation>/list.xml
  output vehicle XML + list/module GNU MO catalogues
      -> res_mods/<version>/scripts/item_defs/vehicles/<nation>/<VehicleID>.xml
         res_mods/<version>/text/lc_messages/<VehicleID>.mo

For chassis/turrets the 0.9.22 component catalogue stores names in <ids> and keeps
full definitions inline in the vehicle XML. Other module types normally have
records in <shared>. Shells are direct children of shells.xml. These structures
are handled separately to match the old client's actual data layout.

The script is idempotent. Existing component/list/config/MO records are
updated in place by their keys.
"""
from __future__ import annotations

import hashlib
import re
import struct
import sys
import zipfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path, PurePosixPath
from typing import Optional

from modules import config
from modules.component_validation import validate_vehicle_component_references
from modules.localization import read_po, read_po_file
from modules.file_operation_log import (
    configure_file_logger,
    install_console_tee,
    install_path_audit,
)

NEW_CLIENT_DIR = config.RU_CLIENT_PATH
OLD_CLIENT_DIR = config.LEGACY_CLIENT_PATH
RES_MODS_VERSION = config.LEGACY_RES_MODS_VERSION
SCRIPT_DIR = config.PROJECT_ROOT
OUTPUT_DIR = config.CONVERTED_DIR
SOURCE_CATALOG_DIR = config.CONVERTED_DIR
OLD_PACKAGES_DIR = config.LEGACY_CLIENT_PATH / "res" / "packages"
CONTOUR_HOOK_NAME = "mod_contour_png_fallback.pyc"

VEHICLE_XML_ROOT = Path("scripts") / "item_defs" / "vehicles"
PLAYER_EMBLEMS_MEMBER = (VEHICLE_XML_ROOT / "common" / "player_emblems.xml").as_posix()
LOCALIZATION_RE = re.compile(r"#([A-Za-z0-9_.-]+):([^\s<>\"']+)")

# Export folder -> old client's catalogue filename.
CATEGORY_FILES = {
    "chassis": "chassis.xml",
    "turrets": "turrets.xml",
    "guns": "guns.xml",
    "engines": "engines.xml",
    "radios": "radios.xml",
    "shells": "shells.xml",
    "fueltanks": "fuelTanks.xml",
    "fueltank": "fuelTanks.xml",
    "fuel_tanks": "fuelTanks.xml",
}

# These old catalogues only register the component name/id. Their full module
# definitions live in the per-vehicle XML itself (e.g. chassis/ and turrets0/).
# IMPORTANT: 0.9.22 still requires an EMPTY <shared/> section in both catalogues.
IDS_ONLY_CATEGORIES = {"chassis", "turrets"}


def _local_name(tag: object) -> str:
    value = str(tag)
    if value.startswith("{") and "}" in value:
        return value.rsplit("}", 1)[1]
    if ":" in value:
        return value.rsplit(":", 1)[1]
    return value


def _norm_path(value: str) -> str:
    return "/".join(part for part in value.replace("\\", "/").split("/") if part).casefold()


def _parse_xml(payload: bytes, description: str) -> ET.Element:
    try:
        return ET.fromstring(payload)
    except ET.ParseError as first_error:
        # BigWorld-packed XML and old dump files can contain undeclared prefixes.
        try:
            from modules import xml_converter  # kept alongside this script in the converter project

            readable, _kind = xml_converter.unpack_xml_with_namespace_recovery(payload)
            return xml_converter.parse_xml_document(readable)
        except Exception as second_error:
            raise ValueError(
                f"cannot parse XML {description}: {first_error}; fallback: {second_error}"
            ) from second_error


def _serialize_xml(root: ET.Element) -> bytes:
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True, short_empty_elements=True)


def _canonical_xml(node: ET.Element) -> bytes:
    clone = ET.fromstring(ET.tostring(node, encoding="utf-8"))
    for item in clone.iter():
        if item.text is not None and not item.text.strip():
            item.text = None
        if item.tail is not None and not item.tail.strip():
            item.tail = None
    return ET.tostring(clone, encoding="utf-8")


def _find_direct(parent: ET.Element, key: str) -> Optional[ET.Element]:
    wanted = key.casefold()
    for child in list(parent):
        if isinstance(child.tag, str) and _local_name(child.tag).casefold() == wanted:
            return child
    return None


def _find_or_create_section(root: ET.Element, name: str) -> ET.Element:
    section = _find_direct(root, name)
    if section is None:
        section = ET.Element(name)
        if name.casefold() == "ids":
            root.insert(0, section)
        else:
            root.append(section)
    return section


def _first_child_text(node: Optional[ET.Element], name: str) -> Optional[str]:
    if node is None:
        return None
    child = _find_direct(node, name)
    if child is None or child.text is None:
        return None
    value = child.text.strip()
    return value or None


def _numeric_id(value: Optional[str]) -> Optional[int]:
    if value is None:
        return None
    try:
        parsed = int(value.strip(), 10)
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def _set_child_text(parent: ET.Element, name: str, value: str) -> None:
    child = _find_direct(parent, name)
    if child is None:
        child = ET.SubElement(parent, name)
    child.text = value


def _replace_by_key(parent: ET.Element, new_node: ET.Element, key: str) -> bool:
    wanted = key.casefold()
    for index, old_node in enumerate(list(parent)):
        if isinstance(old_node.tag, str) and _local_name(old_node.tag).casefold() == wanted:
            parent.remove(old_node)
            parent.insert(index, new_node)
            return True
    parent.append(new_node)
    return False


def _atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".merge_tmp")
    temporary.write_bytes(payload)
    temporary.replace(path)


def _clone(node: ET.Element) -> ET.Element:
    return ET.fromstring(ET.tostring(node, encoding="utf-8"))


# ---------------------------------------------------------------------------
# Old-package reader: only used to preserve the stock catalogue/list contents
# when the corresponding res_mods override does not exist yet.
# ---------------------------------------------------------------------------
class LegacyPackageIndex:
    def __init__(self, packages_dir: Path):
        self.packages_dir = packages_dir
        self._entries: Optional[dict[str, list[tuple[Path, str]]]] = None
        self._component_catalogs: dict[str, Optional[ET.Element]] = {}

    def _build(self) -> None:
        entries: dict[str, list[tuple[Path, str]]] = defaultdict(list)
        packages = sorted(
            (p for p in self.packages_dir.rglob("*.pkg") if p.is_file()),
            key=lambda p: (0 if p.name.casefold() == "scripts.pkg" else 1, p.as_posix().casefold()),
        )
        for package in packages:
            try:
                with zipfile.ZipFile(package, "r") as archive:
                    for info in archive.infolist():
                        if info.is_dir():
                            continue
                        normalized = _norm_path(info.filename)
                        marker = "scripts/item_defs/vehicles/"
                        position = normalized.find(marker)
                        if position < 0 or not normalized.endswith(".xml"):
                            continue
                        relative = normalized[position:]
                        entries[relative].append((package, info.filename))
            except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
                print(f"[WARN] Cannot scan old package {package}: {exc}", file=sys.stderr)
        self._entries = entries

    def read(self, member_path: str) -> Optional[bytes]:
        if self._entries is None:
            self._build()
        assert self._entries is not None
        candidates = self._entries.get(_norm_path(member_path), [])
        for package, inner_name in candidates:
            try:
                with zipfile.ZipFile(package, "r") as archive:
                    return archive.read(inner_name)
            except (OSError, KeyError, zipfile.BadZipFile, RuntimeError) as exc:
                print(f"[WARN] Cannot read {package}::{inner_name}: {exc}", file=sys.stderr)
        return None

    def component_record(self, nation: str, category: str,
                         component_key: str) -> Optional[ET.Element]:
        """Read an exact same-name component from the selected 0.9.22 client.

        The old client's shared records contain the authoritative legacy fields.
        Reusing the record by exact nation/category/key preserves those values
        instead of trying to reconstruct them from an incomplete generic schema.
        """
        normalized = category.lstrip("_").casefold()
        if normalized in IDS_ONLY_CATEGORIES:
            return None
        filename = CATEGORY_FILES.get(normalized)
        if not filename:
            return None

        member = (VEHICLE_XML_ROOT / nation / "components" / filename).as_posix()
        cache_key = _norm_path(member)
        if cache_key not in self._component_catalogs:
            payload = self.read(member)
            self._component_catalogs[cache_key] = (
                _parse_xml(payload, f"stock:{member}") if payload is not None else None
            )

        root = self._component_catalogs[cache_key]
        if root is None:
            return None
        section = root if normalized == "shells" else _find_direct(root, "shared")
        if section is None:
            return None
        record = _find_direct(section, component_key)
        return _clone(record) if record is not None else None


def _base_xml_for_target(destination: Path, package_index: LegacyPackageIndex,
                         package_relative_path: str) -> Optional[ET.Element]:
    if destination.exists():
        return _parse_xml(destination.read_bytes(), str(destination))
    raw = package_index.read(package_relative_path)
    if raw is not None:
        print(f"  [BASE] restored original file from old packages: {package_relative_path}")
        return _parse_xml(raw, package_relative_path)
    print(
        f"[ERROR] base XML not found in res_mods or old packages: {package_relative_path}; skipped",
        file=sys.stderr,
    )
    return None


# ---------------------------------------------------------------------------
def _active_vehicle_names(res_mods_version: Path) -> set[str]:
    """Return qualified and unqualified names registered in national lists."""
    vehicle_root = Path(res_mods_version) / VEHICLE_XML_ROOT
    list_paths = sorted(
        vehicle_root.glob("*/list.xml"),
        key=lambda path: path.as_posix().casefold(),
    )
    if not list_paths:
        raise ValueError(
            f"No national vehicle list.xml files found under {vehicle_root}"
        )

    active_names: set[str] = set()
    for list_path in list_paths:
        nation = list_path.parent.name.strip()
        if not nation or nation.casefold() == "common":
            continue
        root = _parse_xml(list_path.read_bytes(), str(list_path))
        for entry in list(root):
            if not isinstance(entry.tag, str):
                continue
            vehicle_name = _local_name(entry.tag).strip()
            if vehicle_name:
                active_names.add(f"{nation}:{vehicle_name}".casefold())
                # Nation customization.xml stores vehicle names without a
                # nation prefix; common customization.xml uses qualified names.
                active_names.add(vehicle_name.casefold())

    if not any(":" in name for name in active_names):
        raise ValueError(
            f"National vehicle lists contain no vehicle entries under {vehicle_root}"
        )
    return active_names


def _filter_vehicle_name_sections(
    root: ET.Element, active_vehicle_names: set[str]
) -> tuple[list[tuple[str, str]], list[str]]:
    """Remove unavailable vehicle references without making allow groups unrestricted."""
    removed: list[tuple[str, str]] = []
    removed_groups: list[str] = []

    def filter_node(node: ET.Element, parents: tuple[str, ...]) -> None:
        for child in list(node):
            if not isinstance(child.tag, str):
                continue

            name = _local_name(child.tag)
            folded_name = name.casefold()
            path = (*parents, name)

            if folded_name in {"allow", "deny"}:
                original_names = (child.text or "").split()
                kept = []
                for vehicle_name in original_names:
                    if vehicle_name.casefold() in active_vehicle_names:
                        kept.append(vehicle_name)
                    else:
                        removed.append(("/".join(path), vehicle_name))
                if folded_name == "deny" and original_names and not kept:
                    # An empty deny section is equivalent to no deny section.
                    node.remove(child)
                else:
                    child.text = " ".join(kept) or None
                continue

            allow_nodes = [
                candidate for candidate in list(child)
                if isinstance(candidate.tag, str)
                and _local_name(candidate.tag).casefold() == "allow"
            ]
            had_allow_restriction = any(
                (candidate.text or "").split() for candidate in allow_nodes
            )

            filter_node(child, path)

            if had_allow_restriction and not any(
                (candidate.text or "").split() for candidate in allow_nodes
            ):
                # An empty allow list means "unrestricted" in the client.
                # Remove the owning inscription/camouflage/emblem group instead
                # of accidentally making it available to every vehicle.
                node.remove(child)
                removed_groups.append("/".join(path))

    filter_node(root, ())
    return removed, removed_groups


def _install_vehicle_customizations(
    res_mods_version: Path, package_index: LegacyPackageIndex
) -> tuple[list[str], list[tuple[str, str]], list[str]]:
    """Install legacy customization XML with vehicle references limited to the roster."""
    active_vehicle_names = _active_vehicle_names(res_mods_version)
    vehicle_root = Path(res_mods_version) / VEHICLE_XML_ROOT
    nations = sorted(
        {
            path.parent.name.strip()
            for path in vehicle_root.glob("*/list.xml")
            if path.parent.name.strip()
            and path.parent.name.casefold() != "common"
        },
        key=str.casefold,
    )
    members = [
        (VEHICLE_XML_ROOT / "common" / "customization.xml").as_posix(),
        *(
            (VEHICLE_XML_ROOT / nation / "customization.xml").as_posix()
            for nation in nations
        ),
    ]

    installed: list[str] = []
    removed: list[tuple[str, str]] = []
    removed_groups: list[str] = []
    for member in members:
        payload = package_index.read(member)
        if payload is None:
            # Nations absent from the selected legacy client have no matching
            # customization source and are not loaded by that client.
            if member.endswith("/common/customization.xml"):
                raise FileNotFoundError(
                    f"Legacy client package does not contain {member}"
                )
            continue

        root = _parse_xml(payload, member)
        file_removed, file_removed_groups = _filter_vehicle_name_sections(
            root, active_vehicle_names
        )
        destination = Path(res_mods_version) / Path(*PurePosixPath(member).parts)
        _atomic_write(destination, _serialize_xml(root))
        installed.append(member)
        removed.extend(
            (f"{member}:{section_path}", vehicle_name)
            for section_path, vehicle_name in file_removed
        )
        removed_groups.extend(
            f"{member}:{group}" for group in file_removed_groups
        )

    return installed, removed, removed_groups


def _install_player_emblems(
    res_mods_version: Path, package_index: LegacyPackageIndex
) -> tuple[list[tuple[str, str]], list[str]]:
    """Install the legacy emblem catalogue with references limited to installed vehicles.

    The source is re-read from the selected 0.9.22 client packages on every run.
    This keeps the original emblem groups and assets while preventing an allow/deny
    restriction from referring to a vehicle absent from the generated national lists.
    """
    payload = package_index.read(PLAYER_EMBLEMS_MEMBER)
    if payload is None:
        raise FileNotFoundError(
            f"Legacy client package does not contain {PLAYER_EMBLEMS_MEMBER}"
        )

    root = _parse_xml(payload, PLAYER_EMBLEMS_MEMBER)
    active_vehicle_names = _active_vehicle_names(res_mods_version)
    removed, removed_groups = _filter_vehicle_name_sections(root, active_vehicle_names)
    destination = Path(res_mods_version) / PLAYER_EMBLEMS_MEMBER
    _atomic_write(destination, _serialize_xml(root))
    return removed, removed_groups


# GNU gettext MO helpers. These preserve all existing singular messages.
# ---------------------------------------------------------------------------
def _read_mo(payload: bytes) -> dict[str, str]:
    if len(payload) < 28:
        raise ValueError("GNU MO file is shorter than its 7-word header")
    magic_le = struct.unpack_from("<I", payload, 0)[0]
    if magic_le == 0x950412DE:
        endian = "<"
    elif magic_le == 0xDE120495:
        endian = ">"
    else:
        raise ValueError("invalid GNU MO magic")
    _magic, revision, count, original_offset, translation_offset, _hash_size, _hash_offset = struct.unpack_from(
        endian + "7I", payload, 0
    )
    if revision >> 16 not in (0, 1):
        raise ValueError(f"unsupported GNU MO revision: {revision}")
    if count > 2_000_000:
        raise ValueError("unreasonable GNU MO message count")
    if original_offset + count * 8 > len(payload) or translation_offset + count * 8 > len(payload):
        raise ValueError("GNU MO tables extend beyond file")

    def read_string(table_offset: int, index: int) -> bytes:
        length, offset = struct.unpack_from(endian + "2I", payload, table_offset + index * 8)
        if offset + length > len(payload):
            raise ValueError("GNU MO string extends beyond file")
        return payload[offset:offset + length]

    messages: dict[str, str] = {}
    for i in range(count):
        original = read_string(original_offset, i)
        translated = read_string(translation_offset, i)
        original = original.split(b"\0", 1)[0]
        translated = translated.split(b"\0", 1)[0]
        if not original:
            continue
        messages[original.decode("utf-8", errors="replace")] = translated.decode("utf-8", errors="replace")
    return messages


def _write_mo(messages: dict[str, str]) -> bytes:
    header = (
        "Content-Type: text/plain; charset=UTF-8\n"
        "Content-Transfer-Encoding: 8bit\n"
        "Plural-Forms: nplurals=2; plural=(n != 1);\n"
    )
    pairs = [("", header)] + sorted(
        ((str(k), str(v)) for k, v in messages.items() if k),
        key=lambda item: item[0].encode("utf-8"),
    )
    count = len(pairs)
    originals = [k.encode("utf-8") for k, _ in pairs]
    translations = [v.encode("utf-8") for _, v in pairs]
    header_size = 7 * 4
    original_table = header_size
    translation_table = original_table + count * 8
    string_data = translation_table + count * 8
    original_desc = bytearray()
    translation_desc = bytearray()
    original_blob = bytearray()
    translation_blob = bytearray()
    for value in originals:
        original_desc += struct.pack("<2I", len(value), string_data + len(original_blob))
        original_blob += value + b"\0"
    translation_start = string_data + len(original_blob)
    for value in translations:
        translation_desc += struct.pack("<2I", len(value), translation_start + len(translation_blob))
        translation_blob += value + b"\0"
    header_bytes = struct.pack("<7I", 0x950412DE, 0, count, original_table, translation_table, 0, 0)
    return bytes(header_bytes + original_desc + translation_desc + original_blob + translation_blob)


class SourceMOIndex:
    """Lazy translation reader for per-vehicle PO files stored in folders or ZIPs."""

    def __init__(self, extracted_root: Path):
        self.extracted_root = Path(extracted_root)
        self._catalogs: dict[tuple[str, str], dict[str, str]] = {}
        self._paths: dict[str, Path] = {}
        self._archives: dict[str, Path] = {}
        if self.extracted_root.is_dir():
            for tank_dir in self.extracted_root.iterdir():
                if tank_dir.is_dir():
                    po_path = tank_dir / "text.po"
                    if po_path.is_file():
                        self._paths[tank_dir.name.casefold()] = po_path
                elif tank_dir.is_file() and tank_dir.suffix.casefold() == ".zip":
                    self._archives[tank_dir.stem.casefold()] = tank_dir

    def get(self, domain: str, vehicle_id: Optional[str] = None) -> Optional[dict[str, str]]:
        if not vehicle_id:
            return None
        vehicle_key = vehicle_id.casefold()
        path = self._paths.get(vehicle_key)
        archive_path = self._archives.get(vehicle_key)
        if path is None and archive_path is None:
            return None
        cache_key = (vehicle_key, domain.casefold())
        if cache_key not in self._catalogs:
            try:
                if path is not None:
                    entries = read_po_file(path)
                else:
                    with zipfile.ZipFile(archive_path, "r") as archive:
                        entries = read_po(archive.read("text.po"))
                self._catalogs[cache_key] = {
                    msgid: msgstr
                    for (context, msgid), msgstr in entries.items()
                    if context.casefold() == domain.casefold()
                }
            except Exception as exc:
                source = path if path is not None else archive_path
                print(f"[PO WARN] cannot read {source}: {type(exc).__name__}: {exc}", file=sys.stderr)
                self._catalogs[cache_key] = {}
        return self._catalogs[cache_key]

    def path_for(self, domain: str, vehicle_id: Optional[str] = None) -> Optional[Path]:
        if not vehicle_id:
            return None
        key = vehicle_id.casefold()
        return self._paths.get(key) or self._archives.get(key)


# ---------------------------------------------------------------------------
# XML merge helpers
# ---------------------------------------------------------------------------
def _extract_component_nodes(fragment_root: ET.Element) -> list[ET.Element]:
    shared = _find_direct(fragment_root, "shared")
    if shared is not None:
        return [child for child in list(shared) if isinstance(child.tag, str)]
    ids = _find_direct(fragment_root, "ids")
    if ids is not None:
        return [child for child in list(fragment_root)
                if child is not ids and _local_name(child.tag).casefold() != "xmlref"]
    return [child for child in list(fragment_root)
            if isinstance(child.tag, str)
            and _local_name(child.tag).casefold() not in {"xmlref", "ids", "shared"}]


def _node_richness(node: ET.Element) -> tuple[int, int]:
    nonempty = 0
    descendants = 0
    for item in node.iter():
        if item is node:
            continue
        descendants += 1
        if (item.text or "").strip() or item.attrib:
            nonempty += 1
    return nonempty, descendants


def _overlay_inline_module_definition(base_node: ET.Element,
                                      inline_node: ET.Element) -> ET.Element:
    """Overlay per-vehicle inline values onto the complete shared module.

    New vehicle XML often stores only overrides under a module reference, e.g.
    ``<_100mm_D_46T>shared<maxAmmo>...</maxAmmo>...</_100mm_D_46T>``.
    Such a node is intentionally richer in some branches, but it is NOT a full
    component definition: fields like tags, price, weight, shots and recoil are
    still defined in the nation's components/guns.xml.  Replacing the complete
    catalogue record with the inline override drops those required fields.

    Start from the complete catalogue definition and recursively overlay only
    the values explicitly present inline.  The reference marker text ``shared``
    is metadata and must never replace the base record content.  Existing IDs
    remain sourced from the component catalogue and are assigned by the merge
    stage later if needed.
    """
    result = _clone(base_node)

    def overlay(target: ET.Element, override: ET.Element, *, is_root: bool = False) -> None:
        for attr_name, attr_value in override.attrib.items():
            target.set(attr_name, attr_value)

        override_text = (override.text or "").strip()
        if override_text and not (is_root and override_text.casefold() == "shared"):
            # ElementTree's whitespace-only indentation is not a value override.
            if not list(override):
                target.text = override.text

        matched_counts: dict[str, int] = defaultdict(int)
        for override_child in list(override):
            tag_key = _local_name(override_child.tag).casefold()
            matches = [
                child for child in list(target)
                if _local_name(child.tag).casefold() == tag_key
            ]
            occurrence = matched_counts[tag_key]
            matched_counts[tag_key] += 1
            if occurrence < len(matches):
                target_child = matches[occurrence]
                overlay(target_child, override_child)
            else:
                target.append(_clone(override_child))

    overlay(result, inline_node, is_root=True)
    return result


def _config_module_nodes(config_root: ET.Element) -> list[tuple[str, ET.Element]]:
    """Extract inline module definitions from the already-converted vehicle XML."""
    result: list[tuple[str, ET.Element]] = []
    for section_name, category in (("chassis", "chassis"), ("engines", "engines"),
                                  ("radios", "radios"), ("fuelTanks", "fueltanks")):
        section = _find_direct(config_root, section_name)
        if section is None and category == "fueltanks":
            section = _find_direct(config_root, "fuelTanks")
        if section is None:
            continue
        for node in list(section):
            # Skip plain shared references; their definitions come from module fragments.
            if not list(node) and (node.text or "").strip().casefold() == "shared":
                continue
            if list(node):
                result.append((category, node))

    for section_name in ("turrets0", "turrets1", "turrets2", "turrets3"):
        section = _find_direct(config_root, section_name)
        if section is None:
            continue
        for turret in list(section):
            result.append(("turrets", turret))
            guns = _find_direct(turret, "guns")
            if guns is not None:
                for gun in list(guns):
                    result.append(("guns", gun))
    return result


def _replace_domain_and_collect(node: ET.Element, owner_vehicle: str,
                                source_mos: SourceMOIndex,
                                translations_by_vehicle: dict[str, dict[str, str]],
                                warnings: list[str]) -> int:
    """Rewrite #domain:msgid to #VehicleID:msgid and collect source translations.

    A reference is rewritten only when its msgid exists and has a non-empty
    translation in the source domain catalogue. Unknown references are left as
    they were, with a warning instead of producing a broken empty .mo entry.
    """
    owner_key = owner_vehicle.casefold()
    collected = 0

    def transform(value: str) -> str:
        nonlocal collected

        def sub(match: re.Match[str]) -> str:
            nonlocal collected
            domain, msgid = match.group(1), match.group(2)
            # Repeated runs see already-rewritten #VehicleID:key references.
            # Their translations are already present in output/VehicleID.mo, so
            # leave them intact instead of trying to find VehicleID.mo in the
            # source client's global domain directory.
            if domain.casefold() == owner_vehicle.casefold():
                return match.group(0)
            catalog = source_mos.get(domain, owner_vehicle)
            if catalog is None:
                warnings.append(f"{owner_vehicle}: no source .mo catalog for domain '{domain}' (key '{msgid}')")
                return match.group(0)
            translated = catalog.get(msgid)
            if not translated:
                warnings.append(f"{owner_vehicle}: translation missing for {domain}:{msgid}")
                return match.group(0)
            translations_by_vehicle.setdefault(owner_key, {})[msgid] = translated
            collected += 1
            return f"#{owner_vehicle}:{msgid}"

        return LOCALIZATION_RE.sub(sub, value)

    for current in node.iter():
        if current.text:
            current.text = transform(current.text)
        if current.tail:
            current.tail = transform(current.tail)
        for attr_name, attr_value in list(current.attrib.items()):
            current.attrib[attr_name] = transform(attr_value)
    return collected


def _component_catalog_destination(nation: str, category: str) -> Optional[Path]:
    filename = CATEGORY_FILES.get(category.lstrip("_").casefold())
    if filename is None:
        return None
    return RES_MODS_VERSION / VEHICLE_XML_ROOT / nation / "components" / filename



def _ensure_component_catalog_structure(target_root: ET.Element, category: str,
                                        package_index: LegacyPackageIndex,
                                        package_relative_path: str) -> list[str]:
    """Repair the legacy root layout and restore missing stock catalogue rows.

    An existing res_mods file shadows the package version as a whole. A
    previous partial installer run can therefore leave a structurally valid
    XML document that has lost required root sections or vanilla entries.
    Reconcile the required sections against the original 0.9.22 catalogue:
      * chassis/turrets: <ids> and an intentionally empty <shared/>
      * engines/guns/radios/fuelTanks: <ids> plus populated <shared>
      * shells: root-direct shell records plus <icons>
    Existing rows win by key; missing stock rows are restored without
    replacing IDs or user overrides.
    """
    normalized = category.casefold()
    required = ("icons",) if normalized == "shells" else ("ids", "shared")
    stock_root = None
    stock_payload = package_index.read(package_relative_path)
    if stock_payload is not None:
        stock_root = _parse_xml(stock_payload, f"stock:{package_relative_path}")

    repaired: list[str] = []
    for name in required:
        stock_section = _find_direct(stock_root, name) if stock_root is not None else None
        target_section = _find_direct(target_root, name)
        if target_section is None:
            target_section = _clone(stock_section) if stock_section is not None else ET.Element(name)
            if name in {"ids", "icons"}:
                target_root.insert(0, target_section)
            elif name == "shared":
                ids_section = _find_direct(target_root, "ids")
                if ids_section is not None:
                    target_root.insert(list(target_root).index(ids_section) + 1, target_section)
                else:
                    target_root.append(target_section)
            else:
                target_root.append(target_section)
            repaired.append(f"<{name}>")
            continue

        # Restore missing stock keys inside an existing section. For chassis
        # and turrets the stock <shared/> is empty by design, so this is a no-op.
        restored_rows = 0
        if stock_section is not None:
            for stock_row in list(stock_section):
                if _find_direct(target_section, _local_name(stock_row.tag)) is None:
                    target_section.append(_clone(stock_row))
                    restored_rows += 1
        if restored_rows:
            repaired.append(f"<{name}> +{restored_rows} stock rows")

    # shells.xml stores its shell definitions directly below <root>, not under
    # ids/shared. Restore missing stock shell entries too, while retaining any
    # existing override with the same shell key.
    if normalized == "shells" and stock_root is not None:
        restored_shells = 0
        for stock_shell in list(stock_root):
            if _local_name(stock_shell.tag).casefold() == "icons":
                continue
            if _find_direct(target_root, _local_name(stock_shell.tag)) is None:
                target_root.append(_clone(stock_shell))
                restored_shells += 1
        if restored_shells:
            repaired.append(f"root +{restored_shells} stock shells")
    return repaired


def _validate_component_catalog_structure(root: ET.Element, category: str) -> list[str]:
    """Validate the old client's root layout for each component catalogue."""
    normalized = category.casefold()
    if normalized == "shells":
        errors = []
        if _find_direct(root, "icons") is None:
            errors.append("missing top-level <icons>")
        if _find_direct(root, "ids") is not None or _find_direct(root, "shared") is not None:
            errors.append("shells.xml must contain root-direct shell records, not <ids>/<shared>")
        return errors

    errors = []
    ids_section = _find_direct(root, "ids")
    shared_section = _find_direct(root, "shared")
    if ids_section is None:
        errors.append("missing top-level <ids>")
    if shared_section is None:
        errors.append("missing top-level <shared>")
    if normalized in IDS_ONLY_CATEGORIES and shared_section is not None and len(shared_section):
        errors.append("ID-only catalogue must keep <shared/> empty")
    if normalized not in IDS_ONLY_CATEGORIES and shared_section is not None and not len(shared_section):
        errors.append("shared component catalogue has empty <shared>")
    return errors

def _merge_id_shared_catalog(target_root: ET.Element, source_nodes: list[ET.Element],
                             *, store_shared: bool) -> tuple[int, int, int, dict[str, int]]:
    """Merge catalogues using <ids> + <shared> (old 0.9.22 layout)."""
    ids_section = _find_or_create_section(target_root, "ids")
    # Every old 0.9.22 ids/shared component catalogue requires BOTH top-level
    # sections. Chassis/turrets are special only in that <shared/> must remain
    # empty: their complete definitions live inline in the vehicle XML. Do not
    # remove it. The game calls getChildren(root, "shared") even for these
    # two ID-only catalogues and aborts vehicle loading if the section is absent.
    shared_section = _find_or_create_section(target_root, "shared")

    used_ids: set[int] = set()
    for entry in list(ids_section):
        if isinstance(entry.tag, str):
            parsed = _numeric_id(entry.text)
            if parsed is not None:
                used_ids.add(parsed)
    next_id = max(used_ids, default=-1) + 1

    added = updated = unchanged = 0
    assignments: dict[str, int] = {}
    for original in source_nodes:
        key = _local_name(original.tag)
        if not key or key.casefold() in {"ids", "shared", "xmlref"}:
            continue
        incoming = _clone(original)
        old_id_entry = _find_direct(ids_section, key)
        old_definition = _find_direct(shared_section, key) if shared_section is not None else None
        old_id_text = old_id_entry.text.strip() if old_id_entry is not None and old_id_entry.text else None
        assigned_id = _numeric_id(old_id_text)
        if assigned_id is None and old_definition is not None:
            assigned_id = _numeric_id(_first_child_text(old_definition, "id"))
        incoming_id = _numeric_id(_first_child_text(incoming, "id"))
        was_present = old_id_entry is not None or old_definition is not None

        if assigned_id is None:
            if incoming_id is not None and incoming_id not in used_ids:
                assigned_id = incoming_id
            else:
                while next_id in used_ids:
                    next_id += 1
                assigned_id = next_id
                next_id += 1
        used_ids.add(assigned_id)
        assignments[key.casefold()] = assigned_id

        if old_id_entry is None:
            old_id_entry = ET.SubElement(ids_section, key)
        old_id_entry.text = str(assigned_id)

        definition_changed = False
        if store_shared and shared_section is not None:
            # In legacy 0.9.22 the <shared>/<MODULE> record has no <id> child;
            # its numeric ID is stored only in <ids>/<MODULE>.
            incoming_id_node = _find_direct(incoming, "id")
            if incoming_id_node is not None:
                incoming.remove(incoming_id_node)
            definition_changed = old_definition is None or _canonical_xml(old_definition) != _canonical_xml(incoming)
            if definition_changed:
                _replace_by_key(shared_section, incoming, key)

        if not was_present:
            added += 1
        elif definition_changed or _numeric_id(old_id_text) != assigned_id:
            updated += 1
        else:
            unchanged += 1

    return added, updated, unchanged, assignments


def _merge_component_catalog(target_root: ET.Element, source_nodes: list[ET.Element]) -> tuple[int, int, int]:
    """Backward-compatible helper for focused tests/integrations."""
    added, updated, unchanged, _assignments = _merge_id_shared_catalog(
        target_root, source_nodes, store_shared=True
    )
    return added, updated, unchanged


def _merge_shell_catalog(target_root: ET.Element, source_nodes: list[ET.Element]) -> tuple[int, int, int, dict[str, int]]:
    """Merge shells.xml, whose legacy schema stores shell definitions at root."""
    existing_ids: dict[str, int] = {}
    used_ids: set[int] = set()
    for child in list(target_root):
        if not isinstance(child.tag, str) or child.tag.casefold() == "icons":
            continue
        value = _numeric_id(_first_child_text(child, "id"))
        if value is not None:
            existing_ids[child.tag.casefold()] = value
            used_ids.add(value)
    next_id = max(used_ids, default=-1) + 1

    added = updated = unchanged = 0
    assignments: dict[str, int] = {}
    for original in source_nodes:
        key = _local_name(original.tag)
        if not key or key.casefold() in {"icons", "xmlref", "ids", "shared"}:
            continue
        incoming = _clone(original)
        old = _find_direct(target_root, key)
        old_id = _numeric_id(_first_child_text(old, "id")) if old is not None else None
        incoming_id = _numeric_id(_first_child_text(incoming, "id"))
        if old_id is not None:
            assigned_id = old_id
        elif incoming_id is not None and incoming_id not in used_ids:
            assigned_id = incoming_id
        else:
            while next_id in used_ids:
                next_id += 1
            assigned_id = next_id
            next_id += 1
        used_ids.add(assigned_id)
        assignments[key.casefold()] = assigned_id
        _set_child_text(incoming, "id", str(assigned_id))
        changed = old is None or _canonical_xml(old) != _canonical_xml(incoming)
        if changed:
            _replace_by_key(target_root, incoming, key)
        if old is None:
            added += 1
        elif changed:
            updated += 1
        else:
            unchanged += 1
    return added, updated, unchanged, assignments


def _merge_list_entry(target_root: ET.Element, incoming: ET.Element) -> tuple[str, Optional[int]]:
    key = _local_name(incoming.tag)
    existing = _find_direct(target_root, key)
    used_ids: set[int] = set()
    max_id = -1
    for entry in list(target_root):
        if not isinstance(entry.tag, str):
            continue
        value = _numeric_id(_first_child_text(entry, "id"))
        if value is not None:
            used_ids.add(value)
            max_id = max(max_id, value)
    was_present = existing is not None
    old_id = _numeric_id(_first_child_text(existing, "id")) if existing is not None else None
    requested_id = _numeric_id(_first_child_text(incoming, "id"))
    reserved_ids = used_ids - ({old_id} if old_id is not None else set())
    if requested_id is not None:
        if requested_id in reserved_ids:
            owner = next(
                (
                    _local_name(entry.tag)
                    for entry in list(target_root)
                    if isinstance(entry.tag, str)
                    and _numeric_id(_first_child_text(entry, "id")) == requested_id
                    and _local_name(entry.tag).casefold() != key.casefold()
                ),
                "another vehicle",
            )
            raise ValueError(
                f"Internal vehicle ID {requested_id} for {key} is already used by {owner}"
            )
        assigned_id = requested_id
    elif old_id is not None:
        assigned_id = old_id
    else:
        assigned_id = max_id + 1
        while assigned_id in used_ids:
            assigned_id += 1
    _set_child_text(incoming, "id", str(assigned_id))
    changed = existing is None or _canonical_xml(existing) != _canonical_xml(incoming)
    if changed:
        _replace_by_key(target_root, incoming, key)
    return ("added" if not was_present else "updated" if changed else "unchanged"), assigned_id


def _vehicle_nation_map(output_dir: Path) -> dict[str, str]:
    config_root = output_dir / "scripts" / "item_defs" / "vehicles"
    result: dict[str, str] = {}
    ambiguous: set[str] = set()
    if not config_root.is_dir():
        raise FileNotFoundError(f"converted vehicle XML directory not found: {config_root}")
    for nation_dir in config_root.iterdir():
        if not nation_dir.is_dir() or nation_dir.name.casefold() == "components":
            continue
        for config_path in nation_dir.glob("*.xml"):
            key = config_path.stem.casefold()
            existing = result.get(key)
            if existing and existing.casefold() != nation_dir.name.casefold():
                ambiguous.add(key)
            else:
                result[key] = nation_dir.name
    for key in ambiguous:
        result.pop(key, None)
        print(f"[ERROR] ambiguous nation for vehicle ID {key}; exports skipped", file=sys.stderr)
    return result


def _component_fragment_records(output_dir: Path, nation_by_vehicle: dict[str, str]):
    """Read component fragments and determine a stable owning vehicle per key."""
    records = []
    owners: dict[tuple[str, str, str], str] = {}
    for category_dir in sorted(output_dir.glob("_*"), key=lambda p: p.name.casefold()):
        if not category_dir.is_dir() or category_dir.name.casefold() == "_lists":
            continue
        category = category_dir.name.lstrip("_").casefold()
        if category == "suspensions":
            print(f"[NO LEGACY ANALOG] {category_dir.name}: old 0.9.22 has no separate suspensions.xml; skipped")
            continue
        if category not in CATEGORY_FILES:
            print(f"[WARN] unsupported module export folder: {category_dir.name}")
            continue
        for fragment_path in sorted(category_dir.glob("*.xml"), key=lambda p: p.name.casefold()):
            vehicle_id = fragment_path.stem
            nation = nation_by_vehicle.get(vehicle_id.casefold())
            if not nation:
                print(f"[ERROR] cannot determine nation for module fragment {fragment_path}", file=sys.stderr)
                continue
            try:
                root = _parse_xml(fragment_path.read_bytes(), str(fragment_path))
                nodes = _extract_component_nodes(root)
            except Exception as exc:
                print(f"[ERROR] cannot parse module fragment {fragment_path}: {exc}", file=sys.stderr)
                continue
            for node in nodes:
                key = _local_name(node.tag)
                owner_key = (nation.casefold(), category, key.casefold())
                previous = owners.get(owner_key)
                if previous is None or vehicle_id.casefold() < previous.casefold():
                    owners[owner_key] = vehicle_id
                records.append({
                    "nation": nation,
                    "category": category,
                    "vehicle_id": vehicle_id,
                    "path": fragment_path,
                    "node": node,
                    "key": key,
                })
    return records, owners


def _enrich_chassis_turret_records(records: list[dict], output_dir: Path,
                                    nation_by_vehicle: dict[str, str]) -> dict[str, ET.Element]:
    """Read inline chassis/turret/gun definitions from converted vehicle XML.

    In 0.9.22 chassis/turrets are registered in components/{chassis,turrets}.xml
    <ids>, while their actual field definitions (including userString) stay in
    the vehicle config XML. This map supplies those inline nodes for MO handling
    and fixes numeric IDs after catalogue collision resolution.
    """
    configs: dict[str, ET.Element] = {}
    for vehicle_key, nation in nation_by_vehicle.items():
        config_path = output_dir / "scripts" / "item_defs" / "vehicles" / nation / f"{vehicle_key}.xml"
        # Preserve actual filename case if a case-insensitive lookup is needed.
        if not config_path.exists():
            nation_dir = config_path.parent
            candidate = next((p for p in nation_dir.glob("*.xml") if p.stem.casefold() == vehicle_key), None)
            if candidate is None:
                continue
            config_path = candidate
        try:
            configs[vehicle_key] = _parse_xml(config_path.read_bytes(), str(config_path))
        except Exception as exc:
            print(f"[ERROR] cannot parse converted vehicle XML {config_path}: {exc}", file=sys.stderr)
    return configs


def _restore_missing_gun_local_children(current: ET.Element,
                                          legacy: ET.Element) -> bool:
    """Fill missing descendants without overwriting fields from the new client."""
    restored = False
    for legacy_child in list(legacy):
        current_child = _find_direct(current, legacy_child.tag)
        if current_child is None:
            current.append(_clone(legacy_child))
            restored = True
            continue

        for name, value in legacy_child.attrib.items():
            if name not in current_child.attrib:
                current_child.set(name, value)
                restored = True

        if (current_child.text is None or not current_child.text.strip()) and legacy_child.text:
            current_child.text = legacy_child.text
            restored = True

        if len(legacy_child):
            restored = (
                _restore_missing_gun_local_children(current_child, legacy_child)
                or restored
            )
    return restored


def _restore_vehicle_gun_resources(config_root: ET.Element,
                                   legacy_root: ET.Element) -> int:
    """Restore missing vehicle-specific gun data from the matching legacy turret.

    Gun-local configuration in 0.9.22 contains more than model and collision
    paths: it can also carry armor, ammunition, reload and aiming parameters,
    unlocks, emblem slots and camouflage. New clients can rename a gun while
    leaving it in the same turret slot. Prefer exact names, then use the same
    slot only when both turret definitions have the same number of guns and
    the legacy gun has not already been matched to another current slot.
    Existing current-client values are never overwritten.
    """
    restored_guns = 0

    for section_name in ("turrets0", "turrets1", "turrets2", "turrets3"):
        current_section = _find_direct(config_root, section_name)
        legacy_section = _find_direct(legacy_root, section_name)
        if current_section is None or legacy_section is None:
            continue

        for turret in list(current_section):
            legacy_turret = _find_direct(legacy_section, turret.tag)
            if legacy_turret is None:
                continue

            current_guns_section = _find_direct(turret, "guns")
            legacy_guns_section = _find_direct(legacy_turret, "guns")
            if current_guns_section is None or legacy_guns_section is None:
                continue

            current_guns = list(current_guns_section)
            legacy_guns = list(legacy_guns_section)
            exact_matches: dict[int, ET.Element] = {}
            used_legacy_guns: set[int] = set()

            for gun in current_guns:
                exact = _find_direct(legacy_guns_section, gun.tag)
                if exact is not None:
                    exact_matches[id(gun)] = exact
                    used_legacy_guns.add(id(exact))

            positional_match_is_safe = len(current_guns) == len(legacy_guns)
            for index, gun in enumerate(current_guns):
                legacy_gun = exact_matches.get(id(gun))
                if legacy_gun is None and positional_match_is_safe:
                    candidate = legacy_guns[index]
                    if id(candidate) not in used_legacy_guns:
                        legacy_gun = candidate
                        used_legacy_guns.add(id(candidate))
                if legacy_gun is None:
                    continue

                if _restore_missing_gun_local_children(gun, legacy_gun):
                    restored_guns += 1

            # Older clients may keep a gun referenced by an unlock in the
            # turret's local gun list even when the newer vehicle XML omits
            # that entry. 0.9.22 validates <unlocks><gun> against this local
            # list, not just against the shared guns catalogue. Restore only
            # explicitly referenced guns that also exist in the same legacy
            # turret; never guess across turrets or vehicles.
            unlock_targets: set[str] = set()
            for gun in current_guns:
                unlocks = _find_direct(gun, "unlocks")
                if unlocks is None:
                    continue
                for unlock in list(unlocks):
                    if unlock.tag.casefold() == "gun":
                        target_name = (unlock.text or "").strip()
                        if target_name:
                            unlock_targets.add(target_name)
            for target_name in sorted(unlock_targets, key=str.casefold):
                if _find_direct(current_guns_section, target_name) is not None:
                    continue
                legacy_target = _find_direct(legacy_guns_section, target_name)
                if legacy_target is None:
                    continue
                current_guns_section.append(_clone(legacy_target))
                restored_guns += 1

    return restored_guns

def _inline_module_nodes(config_root: ET.Element) -> list[tuple[str, ET.Element]]:
    result: list[tuple[str, ET.Element]] = []
    for section_name, category in (("chassis", "chassis"), ("engines", "engines"),
                                  ("radios", "radios"), ("fuelTanks", "fueltanks")):
        section = _find_direct(config_root, section_name)
        if section is None and category == "fueltanks":
            section = _find_direct(config_root, "fuelTanks")
        if section is None:
            continue
        for node in list(section):
            if list(node):
                result.append((category, node))

    for section_name in ("turrets0", "turrets1", "turrets2", "turrets3"):
        section = _find_direct(config_root, section_name)
        if section is None:
            continue
        for turret in list(section):
            result.append(("turrets", turret))
            guns = _find_direct(turret, "guns")
            if guns is not None:
                for gun in list(guns):
                    result.append(("guns", gun))
    return result


def _copy_config_with_module_refs(vehicle_id: str, nation: str, config_root: ET.Element,
                                  owners: dict[tuple[str, str, str], str],
                                  assignments: dict[tuple[str, str, str], int],
                                  source_mos: SourceMOIndex,
                                  translations_by_vehicle: dict[str, dict[str, str]],
                                  warnings: list[str]) -> bytes:
    for category, node in _inline_module_nodes(config_root):
        key = _local_name(node.tag)
        owner = owners.get((nation.casefold(), category, key.casefold()), vehicle_id)
        # Rehome the localization keys to the per-vehicle MO catalog.
        _replace_domain_and_collect(node, owner, source_mos, translations_by_vehicle, warnings)
        assigned = assignments.get((nation.casefold(), category, key.casefold()))
        if assigned is not None and _find_direct(node, "id") is not None:
            _set_child_text(node, "id", str(assigned))
    return _serialize_xml(config_root)


def _vehicle_display_names(output_dir: Path) -> dict[str, str]:
    root = output_dir / "scripts" / "item_defs" / "vehicles"
    result: dict[str, str] = {}
    if root.is_dir():
        for nation_dir in root.iterdir():
            if nation_dir.is_dir():
                for config in nation_dir.glob("*.xml"):
                    result.setdefault(config.stem.casefold(), config.stem)
    return result




def _copy_vehicle_resources(output_dir: Path, res_mods_version: Path,
                            logger=None, xml_only: bool = False) -> tuple[int, int, int]:
    """Copy output/vehicles into res_mods, logging every create/replace/skip."""
    source_root = output_dir / "vehicles"
    if not source_root.is_dir():
        if logger:
            logger.warning("RESOURCE_COPY_SOURCE_MISSING path=%s", source_root)
        return 0, 0, 0

    created = replaced = unchanged = 0
    target_root = res_mods_version / "vehicles"
    for source_path in sorted(
        (
            path for path in source_root.rglob("*")
            if path.is_file() and (
                not xml_only or path.suffix.casefold() == ".xml"
            )
        ),
        key=lambda path: path.relative_to(source_root).as_posix().casefold(),
    ):
        target_path = target_root / source_path.relative_to(source_root)
        payload = source_path.read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
        if target_path.is_file():
            existing = target_path.read_bytes()
            if existing == payload:
                unchanged += 1
                status = "unchanged"
            else:
                _atomic_write(target_path, payload)
                replaced += 1
                status = "replaced"
        else:
            _atomic_write(target_path, payload)
            created += 1
            status = "created"
        if logger:
            logger.info("RESOURCE_COPY status=%s source=%s target=%s bytes=%d sha256=%s",
                        status, source_path, target_path, len(payload), digest)
    if logger:
        logger.info("RESOURCE_COPY_SUMMARY created=%d replaced=%d unchanged=%d",
                    created, replaced, unchanged)
    return created, replaced, unchanged


def _ensure_contour_hook(res_mods_version: Path, hook_source: Optional[Path] = None,
                         logger=None) -> str:
    """Copy the Python 2.7 contour hook once, without replacing an installed copy."""
    source_path = Path(hook_source) if hook_source is not None else (
        SCRIPT_DIR / "hook" / CONTOUR_HOOK_NAME
    )
    target_path = (
        res_mods_version / "scripts" / "client" / "gui" / "mods" /
        CONTOUR_HOOK_NAME
    )

    if target_path.is_file():
        status = "already-present"
    elif not source_path.is_file():
        status = "source-missing"
    else:
        _atomic_write(target_path, source_path.read_bytes())
        status = "copied"

    if logger:
        log_method = logger.warning if status == "source-missing" else logger.info
        log_method(
            "CONTOUR_HOOK status=%s source=%s target=%s",
            status, source_path, target_path,
        )
    return status


def _copy_gui_resources(output_dir: Path, res_mods_version: Path,
                        logger=None, xml_only: bool = False) -> tuple[int, int, int]:
    """Install GUI PNGs in full mode or every GUI XML in XML-only mode."""
    source_root = output_dir / "gui"
    if not source_root.is_dir():
        if logger:
            logger.warning("GUI_RESOURCE_COPY_SOURCE_MISSING path=%s", source_root)
        return 0, 0, 0

    created = replaced = unchanged = 0
    target_root = res_mods_version / "gui"
    resource_suffix = ".xml" if xml_only else ".png"
    for source_path in sorted(
        (
            path for path in source_root.rglob("*")
            if path.is_file() and path.suffix.casefold() == resource_suffix
        ),
        key=lambda path: path.relative_to(source_root).as_posix().casefold(),
    ):
        target_path = target_root / source_path.relative_to(source_root)
        payload = source_path.read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
        if target_path.is_file():
            existing = target_path.read_bytes()
            if existing == payload:
                unchanged += 1
                status = "unchanged"
            else:
                _atomic_write(target_path, payload)
                replaced += 1
                status = "replaced"
        else:
            _atomic_write(target_path, payload)
            created += 1
            status = "created"
        if logger:
            logger.info(
                "GUI_RESOURCE_COPY status=%s source=%s target=%s bytes=%d sha256=%s",
                status, source_path, target_path, len(payload), digest,
            )

    # The contour hook is a Python payload, so it must never be installed by
    # XML-only packaging.
    if not xml_only:
        contour_source_root = source_root / "maps" / "icons" / "vehicle" / "contour"
        contour_pngs = (
            path for path in contour_source_root.rglob("*")
            if path.is_file() and path.suffix.casefold() == ".png"
        ) if contour_source_root.is_dir() else ()
        if next(contour_pngs, None) is not None:
            hook_status = _ensure_contour_hook(res_mods_version, logger=logger)
            if hook_status == "source-missing":
                print(
                    "[WARN] contour hook source is missing: "
                    + str(SCRIPT_DIR / "hook" / CONTOUR_HOOK_NAME),
                    file=sys.stderr,
                )
            elif hook_status == "copied":
                print("[HOOK] contour fallback installed")
            elif hook_status == "already-present":
                print("[HOOK] contour fallback already installed")

    if logger:
        logger.info(
            "GUI_RESOURCE_COPY_SUMMARY created=%d replaced=%d unchanged=%d",
            created, replaced, unchanged,
        )
    return created, replaced, unchanged


def _copy_remaining_xml_resources(
    output_dir: Path, res_mods_version: Path, logger=None
) -> tuple[int, int, int]:
    """Copy staged XML outside the vehicle, GUI and merge-managed XML trees."""
    if not output_dir.is_dir():
        return 0, 0, 0

    internal_roots = {
        "_lists", "_chassis", "_turrets", "_guns", "_engines",
        "_radios", "_fueltanks", "_shells",
    }
    created = replaced = unchanged = 0
    for source_path in sorted(
        (
            path for path in output_dir.rglob("*")
            if path.is_file() and path.suffix.casefold() == ".xml"
        ),
        key=lambda path: path.relative_to(output_dir).as_posix().casefold(),
    ):
        relative = source_path.relative_to(output_dir)
        parts = relative.parts
        folded = tuple(part.casefold() for part in parts)
        if not parts:
            continue
        if folded[0] in {"vehicles", "gui"} or folded[0] in internal_roots:
            continue
        # Direct per-nation vehicle configs are normalized and installed by
        # the merge below. Nested XML beside them is still a normal resource.
        if folded[:3] == ("scripts", "item_defs", "vehicles") and len(parts) == 5:
            continue

        target_path = res_mods_version.joinpath(*parts)
        payload = source_path.read_bytes()
        if target_path.is_file():
            if target_path.read_bytes() == payload:
                unchanged += 1
                status = "unchanged"
            else:
                _atomic_write(target_path, payload)
                replaced += 1
                status = "replaced"
        else:
            _atomic_write(target_path, payload)
            created += 1
            status = "created"
        if logger:
            logger.info(
                "XML_RESOURCE_COPY status=%s source=%s target=%s bytes=%d",
                status, source_path, target_path, len(payload),
            )

    if logger:
        logger.info(
            "XML_RESOURCE_COPY_SUMMARY created=%d replaced=%d unchanged=%d",
            created, replaced, unchanged,
        )
    return created, replaced, unchanged


def _merge_vehicle_mos(output_dir: Path, res_mods_version: Path,
                       translations_by_vehicle: dict[str, dict[str, str]],
                       display_names: Optional[dict[str, str]] = None) -> tuple[int, int]:
    output_mo_dir = output_dir / "text" / "lc_messages"
    target_mo_dir = res_mods_version / "text" / "lc_messages"
    target_mo_dir.mkdir(parents=True, exist_ok=True)
    vehicles = set(translations_by_vehicle)
    if output_mo_dir.is_dir():
        vehicles.update(p.stem.casefold() for p in output_mo_dir.glob("*.mo"))
    added_total = updated_files = 0

    for vehicle_key in sorted(vehicles):
        # Recover display case from the corresponding output MO or nation map
        output_path = next((p for p in output_mo_dir.glob("*.mo") if p.stem.casefold() == vehicle_key), None) if output_mo_dir.is_dir() else None
        vehicle_id = output_path.stem if output_path else (display_names or {}).get(vehicle_key, vehicle_key)
        target_path = target_mo_dir / f"{vehicle_id}.mo"
        messages: dict[str, str] = {}
        if target_path.exists():
            try:
                messages.update(_read_mo(target_path.read_bytes()))
            except Exception as exc:
                raise ValueError(f"cannot read existing target MO {target_path}: {exc}") from exc
        if output_path and output_path.exists():
            try:
                messages.update(_read_mo(output_path.read_bytes()))
            except Exception as exc:
                raise ValueError(f"cannot read output MO {output_path}: {exc}") from exc
        module_messages = translations_by_vehicle.get(vehicle_key, {})
        before = len(messages)
        messages.update(module_messages)
        added_total += max(0, len(messages) - before)
        payload = _write_mo(messages)

        # Keep the generated output MO in sync as well as installing it in res_mods.
        if output_path:
            output_path.write_bytes(payload)
        _atomic_write(target_path, payload)
        updated_files += 1
        print(
            f"[MO] {vehicle_id}.mo: {len(module_messages)} module translations; "
            f"total keys={len(messages)}; target={target_path}"
        )
    return added_total, updated_files


def _validate_installed_collision_resources(output_dir: Path,
                                               res_mods_version: Path,
                                               logger=None) -> tuple[int, list[str]]:
    """Verify installed collision models with the same chain used by #1513 ModelHitTester."""
    from modules.model_converter import validate_collision_model_resource_chain

    source_root = output_dir / "vehicles"
    if not source_root.is_dir():
        return 0, ["converted vehicles directory is missing"]

    checked = 0
    errors = []
    collision_models = sorted(
        (path for path in source_root.rglob("*.model")
         if "collision_client" in {part.casefold() for part in path.parts}),
        key=lambda path: path.as_posix().casefold(),
    )
    if logger:
        logger.info("COLLISION_INSTALL_CHECK_BEGIN models=%d source=%s target=%s",
                    len(collision_models), source_root, res_mods_version)

    for source_model in collision_models:
        relative_model = source_model.relative_to(source_root)
        resource_name = PurePosixPath("vehicles", *relative_model.parts).as_posix()
        if len(relative_model.parts) < 3:
            errors.append(resource_name + ": collision model path has no nation/vehicle root")
            continue
        canonical_root = PurePosixPath("vehicles", *relative_model.parts[:2])
        vehicle_root = res_mods_version.joinpath(*canonical_root.parts)
        target_model = res_mods_version.joinpath(*PurePosixPath(resource_name).parts)
        try:
            if not target_model.is_file():
                raise FileNotFoundError("installed .model is missing: " + str(target_model))
            source_payload = source_model.read_bytes()
            model_payload = target_model.read_bytes()
            if model_payload != source_payload:
                raise ValueError("installed .model differs from output resource")
            summary = validate_collision_model_resource_chain(
                model_payload, vehicle_root, canonical_root
            )
            checked += 1
            if logger:
                logger.info(
                    "COLLISION_INSTALL_OK model=%s visual=%s primitive=%s "
                    "vertices=%d indices=%d materials=%d bsp2=%s",
                    resource_name, summary["visual"], summary["primitives"],
                    summary["vertices"], summary["indices"],
                    len(summary["materials"]), summary["bsp2"],
                )
        except Exception as exc:
            detail = "%s: %s: %s" % (resource_name, type(exc).__name__, exc)
            errors.append(detail)
            if logger:
                logger.exception("COLLISION_INSTALL_FAILED %s", detail)

    if logger:
        logger.info("COLLISION_INSTALL_CHECK_END checked=%d failed=%d", checked, len(errors))
    return checked, errors


def _validate_installed_collision_references(
    output_dir: Path,
    res_mods_version: Path,
    old_packages_dir: Path,
    logger=None,
) -> tuple[int, list[str]]:
    """Validate every converted vehicle's collisionModelClient reference as the client will resolve it.

    Resource lookup follows BigWorld's overlay order: res_mods first, then the
    original 0.9.22 package archives. All three resources are staged together
    before validating the model -> visual -> primitives -> BSP2 chain.
    """
    import tempfile

    from modules.model_converter import (
        decode_datasection,
        resource_link_relative,
        validate_collision_model_resource_chain,
    )

    config_root = output_dir / "scripts" / "item_defs" / "vehicles"
    if not config_root.is_dir():
        return 0, []

    package_entries = None

    def build_package_index():
        nonlocal package_entries
        if package_entries is not None:
            return
        entries: dict[str, list[tuple[Path, str]]] = defaultdict(list)
        packages = sorted(
            (path for path in old_packages_dir.rglob("*.pkg") if path.is_file()),
            key=lambda path: (
                0 if path.name.casefold() == "scripts.pkg" else 1,
                path.as_posix().casefold(),
            ),
        )
        for package in packages:
            try:
                with zipfile.ZipFile(package, "r") as archive:
                    for info in archive.infolist():
                        if info.is_dir():
                            continue
                        name = _norm_path(info.filename)
                        if name.startswith("res/"):
                            name = name[4:]
                        if name.startswith("vehicles/"):
                            entries[name].append((package, info.filename))
            except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
                if logger:
                    logger.warning("COLLISION_PACKAGE_INDEX_SKIP package=%s error=%s", package, exc)
        package_entries = entries

    def read_resource(resource_name: str):
        path = res_mods_version.joinpath(*PurePosixPath(resource_name).parts)
        if path.is_file():
            return path.read_bytes(), "res_mods"
        build_package_index()
        for package, member in package_entries.get(_norm_path(resource_name), []):
            try:
                with zipfile.ZipFile(package, "r") as archive:
                    return archive.read(member), package.name
            except (OSError, KeyError, zipfile.BadZipFile, RuntimeError) as exc:
                if logger:
                    logger.warning(
                        "COLLISION_PACKAGE_READ_SKIP package=%s member=%s error=%s",
                        package, member, exc,
                    )
        raise FileNotFoundError("resource is absent from res_mods and 0.9.22 packages: " + resource_name)

    checked = 0
    errors = []
    checked_models = set()
    for config_path in sorted(config_root.glob("*/*.xml"), key=lambda path: path.as_posix().casefold()):
        if config_path.name.casefold() == "list.xml":
            continue
        try:
            root = _parse_xml(config_path.read_bytes(), str(config_path))
        except Exception as exc:
            detail = f"{config_path.relative_to(output_dir).as_posix()}: cannot inspect collision references: {type(exc).__name__}: {exc}"
            errors.append(detail)
            if logger:
                logger.exception("COLLISION_REFERENCE_CONFIG_FAILED %s", detail)
            continue

        references = [
            (node.text or "").strip()
            for node in root.iter()
            if isinstance(node.tag, str)
            and _local_name(node.tag).casefold() == "collisionmodelclient"
        ]
        for reference in references:
            if not reference:
                detail = f"{config_path.name}: hitTester/collisionModelClient is empty"
                errors.append(detail)
                continue

            normalized = reference.replace("\\", "/").strip()
            if normalized.casefold().startswith("res/"):
                normalized = normalized[4:]
            parts = tuple(part for part in normalized.split("/") if part not in ("", "."))
            if not parts or any(part == ".." for part in parts):
                detail = f"{config_path.name}: unsafe collisionModelClient path: {reference}"
                errors.append(detail)
                continue
            if parts[0].casefold() != "vehicles" or len(parts) < 5:
                if logger:
                    logger.info(
                        "COLLISION_REFERENCE_EXTERNAL config=%s resource=%s status=not-a-vehicle-resource",
                        config_path.name, reference,
                    )
                continue
            if PurePosixPath(parts[-1]).suffix.casefold() != ".model":
                detail = f"{config_path.name}: collisionModelClient must reference a .model file: {reference}"
                errors.append(detail)
                continue

            resource_name = PurePosixPath(*parts).as_posix()
            resource_key = resource_name.casefold()
            if resource_key in checked_models:
                continue
            checked_models.add(resource_key)

            canonical_root = PurePosixPath(*parts[:3])
            try:
                model_payload, model_origin = read_resource(resource_name)
                model_root = decode_datasection(model_payload)
                visual_link = (model_root.findtext("nodelessVisual") or "").strip().replace("\\", "/")
                if visual_link.casefold().startswith("res/"):
                    visual_link = visual_link[4:]
                visual_relative = resource_link_relative(visual_link, canonical_root)
                if visual_relative is None or PurePosixPath(visual_link).suffix:
                    raise ValueError(
                        "collision model nodelessVisual does not resolve inside "
                        f"{canonical_root.as_posix()}: {visual_link!r}"
                    )

                visual_name = (canonical_root / visual_relative.with_suffix(".visual_processed")).as_posix()
                primitive_name = (canonical_root / visual_relative.with_suffix(".primitives_processed")).as_posix()
                visual_payload, visual_origin = read_resource(visual_name)
                primitive_payload, primitive_origin = read_resource(primitive_name)

                with tempfile.TemporaryDirectory(prefix="wot_collision_check_") as temp_name:
                    vehicle_root = Path(temp_name).joinpath(*canonical_root.parts)
                    visual_path = vehicle_root.joinpath(*visual_relative.with_suffix(".visual_processed").parts)
                    primitive_path = vehicle_root.joinpath(*visual_relative.with_suffix(".primitives_processed").parts)
                    visual_path.parent.mkdir(parents=True, exist_ok=True)
                    primitive_path.parent.mkdir(parents=True, exist_ok=True)
                    visual_path.write_bytes(visual_payload)
                    primitive_path.write_bytes(primitive_payload)
                    summary = validate_collision_model_resource_chain(
                        model_payload, vehicle_root, canonical_root
                    )

                checked += 1
                if logger:
                    logger.info(
                        "COLLISION_REFERENCE_OK config=%s model=%s origins=%s/%s/%s "
                        "triangles=%d nodes=%d shared=%d",
                        config_path.name, resource_name, model_origin, visual_origin,
                        primitive_origin, summary["bsp2"]["triangles"],
                        summary["bsp2"]["nodes"], summary["bsp2"]["shared_triangle_pointers"],
                    )
            except Exception as exc:
                detail = f"{resource_name}: {type(exc).__name__}: {exc}"
                errors.append(detail)
                if logger:
                    logger.exception("COLLISION_REFERENCE_FAILED config=%s %s", config_path.name, detail)

    if logger:
        logger.info("COLLISION_REFERENCE_CHECK_END checked=%d failed=%d", checked, len(errors))
    return checked, errors

def run(
    output_dir: Optional[Path] = None,
    res_mods_version: Optional[Path] = None,
    old_packages_dir: Optional[Path] = None,
    source_catalog_dir: Optional[Path] = None,
    xml_only: bool = False,
) -> int:
    global OUTPUT_DIR, RES_MODS_VERSION, OLD_PACKAGES_DIR, SOURCE_CATALOG_DIR
    OUTPUT_DIR = Path(output_dir) if output_dir is not None else OUTPUT_DIR
    RES_MODS_VERSION = Path(res_mods_version) if res_mods_version is not None else RES_MODS_VERSION
    OLD_PACKAGES_DIR = Path(old_packages_dir) if old_packages_dir is not None else OLD_PACKAGES_DIR
    SOURCE_CATALOG_DIR = Path(source_catalog_dir) if source_catalog_dir is not None else SOURCE_CATALOG_DIR
    logger = configure_file_logger(config.LOG_DIR / "pack.log", "wot-merge")
    restore_console = install_console_tee(logger)
    restore_audit = install_path_audit(logger, [OUTPUT_DIR, RES_MODS_VERSION])
    logger.info("MERGE_START script_dir=%s", SCRIPT_DIR)
    logger.info("MERGE_PATHS output=%s res_mods=%s old_client=%s old_packages=%s",
                OUTPUT_DIR, RES_MODS_VERSION, OLD_CLIENT_DIR, OLD_PACKAGES_DIR)

    print(f"Папка output: {OUTPUT_DIR}")
    print(f"Новый клиент: {NEW_CLIENT_DIR}")
    print(f"Старый клиент: {OLD_CLIENT_DIR}")
    print(f"Целевая папка res_mods: {RES_MODS_VERSION}")
    print(f"Источник PO-каталогов: {SOURCE_CATALOG_DIR}")
    print(f"Режим упаковки: {'ТОЛЬКО XML' if xml_only else 'ПОЛНЫЙ'}")

    if not OUTPUT_DIR.is_dir():
        print(f"[FATAL] output folder not found: {OUTPUT_DIR}", file=sys.stderr)
        return 2
    if not RES_MODS_VERSION.is_dir():
        print(f"[FATAL] res_mods version folder not found: {RES_MODS_VERSION}", file=sys.stderr)
        return 2
    if not OLD_PACKAGES_DIR.is_dir():
        print(f"[FATAL] old packages folder not found: {OLD_PACKAGES_DIR}", file=sys.stderr)
        return 2

    try:
        from modules.xml_converter import load_embedded_legacy_schema, transform_component_definition
        component_schema = load_embedded_legacy_schema()
        print("Legacy component schema: embedded filters; exact same-name module records are restored from old client packages")
    except Exception as exc:
        # Production clients always have vehicle/list XML alongside component
        # catalogues. Tiny synthetic fixture packages used by integrators may
        # contain only a few component XMLs; in that case fragments have
        # already been converted by run_legacy_convert.py and can be merged
        # without performing a second schema pass here.
        component_schema = None
        transform_component_definition = None
        print(f"[WARN] component re-validation skipped (legacy vehicle schema unavailable): {type(exc).__name__}: {exc}", file=sys.stderr)

    nation_by_vehicle = _vehicle_nation_map(OUTPUT_DIR)
    print(f"Найдено преобразованных машин: {len(nation_by_vehicle)}")
    package_index = LegacyPackageIndex(OLD_PACKAGES_DIR)
    source_mos = SourceMOIndex(SOURCE_CATALOG_DIR)
    if not source_mos._paths and not source_mos._archives:
        print(f"[WARN] Russian PO source folder/ZIP archives are empty or missing: {SOURCE_CATALOG_DIR}", file=sys.stderr)

    records, owners = _component_fragment_records(OUTPUT_DIR, nation_by_vehicle)
    configs = _enrich_chassis_turret_records(records, OUTPUT_DIR, nation_by_vehicle)
    print(f"Найдено экспортированных модульных записей: {len(records)}; уникальных ключей: {len(owners)}")

    # Each module is assigned to one deterministic owning vehicle. This avoids
    # a shared module being rewritten to different per-vehicle domains on reruns.
    translations_by_vehicle: dict[str, dict[str, str]] = {}
    localization_warnings: list[str] = []
    module_added = module_updated = module_unchanged = list_added = list_updated = 0
    files_created = files_updated = failures = 0
    vehicle_configs_created = vehicle_configs_updated = vehicle_configs_unchanged = 0
    id_assignments: dict[tuple[str, str, str], int] = {}

    # Group owned module nodes by nation/category/catalogue.
    grouped: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for record in records:
        nation = record["nation"]
        category = record["category"]
        key_tuple = (nation.casefold(), category, record["key"].casefold())
        owner = owners.get(key_tuple)
        if owner is None or record["vehicle_id"].casefold() != owner.casefold():
            continue
        node = _clone(record["node"])
        legacy_node = package_index.component_record(nation, category, record["key"])
        has_legacy_node = legacy_node is not None
        if legacy_node is not None:
            # Start with a complete original 0.9.22 module and overlay the
            # already-converted values. Missing new-client fields are preserved.
            node = _overlay_inline_module_definition(legacy_node, node)

        config_root = configs.get(owner.casefold())
        if component_schema is not None and config_root is not None and category in {
            "chassis", "turrets", "guns", "engines", "radios", "fueltanks",
        }:
            inline_by_key = {
                _local_name(inline.tag).casefold(): inline
                for inline_category, inline in _inline_module_nodes(config_root)
                if inline_category == category
            }
            inline = inline_by_key.get(record["key"].casefold())
            if inline is not None:
                # Inline vehicle nodes are usually partial overrides over a
                # shared module, not complete replacements. Merge their values
                # onto the full component-catalogue definition instead of
                # selecting whichever node happens to have more descendants.
                node = _overlay_inline_module_definition(node, inline)
        # Re-run the module-specific legacy transformer after choosing the
        # richest source record. This is essential for inline gun definitions:
        # they may be richer than the component catalogue and otherwise bypass
        # the shared/gun schema filter used by run_legacy_convert.py.
        if category not in IDS_ONLY_CATEGORIES and component_schema is not None and not has_legacy_node:
            try:
                node = transform_component_definition(node, category, nation, component_schema)
            except Exception as exc:
                failures += 1
                print(
                    f"[COMPONENT ERROR] {owner}/{category}/{record['key']}: "
                    f"{type(exc).__name__}: {exc}",
                    file=sys.stderr,
                )
                continue
        # Chassis/turret full definitions are inline in the vehicle XML. Their
        # module catalogues only need the name -> numeric id registration.
        if category not in IDS_ONLY_CATEGORIES and category != "shells":
            _replace_domain_and_collect(node, owner, source_mos, translations_by_vehicle, localization_warnings)
        elif category == "shells":
            _replace_domain_and_collect(node, owner, source_mos, translations_by_vehicle, localization_warnings)
        grouped[(nation, category)].append({**record, "node": node, "owner": owner})

    # Merge each nation's module catalogue, retaining stock definitions and IDs.
    for (nation_key, category), items in sorted(grouped.items()):
        nation = items[0]["nation"]
        destination = _component_catalog_destination(nation, category)
        if destination is None:
            print(f"[WARN] no legacy destination for category '{category}'")
            continue
        member = (VEHICLE_XML_ROOT / nation / "components" / destination.name).as_posix()
        try:
            target_root = _base_xml_for_target(destination, package_index, member)
            if target_root is None:
                failures += 1
                continue
            repaired_sections = _ensure_component_catalog_structure(
                target_root, category, package_index, member
            )
            if repaired_sections:
                print(
                    f"[COMPONENT STRUCTURE] {nation}/components/{destination.name}: "
                    f"restored required sections {', '.join(repaired_sections)}"
                )
            source_nodes = [item["node"] for item in items]
            if category == "shells":
                added, updated, unchanged, assigned = _merge_shell_catalog(target_root, source_nodes)
            else:
                added, updated, unchanged, assigned = _merge_id_shared_catalog(
                    target_root, source_nodes, store_shared=category not in IDS_ONLY_CATEGORIES
                )
            for key, numeric_id in assigned.items():
                id_assignments[(nation.casefold(), category, key)] = numeric_id
            structural_errors = _validate_component_catalog_structure(target_root, category)
            if structural_errors:
                raise ValueError(
                    f"invalid legacy {category} catalogue structure: "
                    + "; ".join(structural_errors)
                )
            if added or updated or repaired_sections:
                had_target = destination.exists()
                _atomic_write(destination, _serialize_xml(target_root))
                if had_target:
                    files_updated += 1
                else:
                    files_created += 1
            module_added += added
            module_updated += updated
            module_unchanged += unchanged
            print(
                f"[COMPONENT] {nation}/components/{destination.name}: "
                f"added={added}, updated={updated}, unchanged={unchanged}"
            )
        except Exception as exc:
            failures += 1
            print(
                f"[ERROR] component {nation}/{destination.name}: {type(exc).__name__}: {exc}",
                file=sys.stderr,
            )

    # Rewrite inline module localization domains and align inline numeric IDs
    # with IDs actually registered in old component catalogues, then install
    # the converted vehicle XML in res_mods.
    config_root_dir = OUTPUT_DIR / "scripts" / "item_defs" / "vehicles"
    for vehicle_key, nation in sorted(nation_by_vehicle.items()):
        source_config = next((p for p in (config_root_dir / nation).glob("*.xml")
                              if p.stem.casefold() == vehicle_key), None)
        if source_config is None:
            continue
        try:
            config_root = _parse_xml(source_config.read_bytes(), str(source_config))
            legacy_member = (VEHICLE_XML_ROOT / nation / source_config.name).as_posix()
            legacy_payload = package_index.read(legacy_member)
            if legacy_payload is not None:
                legacy_root = _parse_xml(legacy_payload, f"stock:{legacy_member}")
                restored_guns = _restore_vehicle_gun_resources(config_root, legacy_root)
                if restored_guns:
                    print(
                        f"[VEHICLE GUN RESOURCES] {source_config.stem}: "
                        f"restored legacy gun-local fields for {restored_guns} gun(s)"
                    )
            payload = _copy_config_with_module_refs(
                source_config.stem, nation, config_root, owners, id_assignments,
                source_mos, translations_by_vehicle, localization_warnings,
            )
            component_catalogs = {}
            installed_component_dir = (
                RES_MODS_VERSION / VEHICLE_XML_ROOT / nation / "components"
            )
            for filename in sorted(set(CATEGORY_FILES.values()), key=str.casefold):
                installed_catalog = installed_component_dir / filename
                member = (
                    VEHICLE_XML_ROOT / nation / "components" / filename
                ).as_posix()
                catalog_payload = (
                    installed_catalog.read_bytes()
                    if installed_catalog.is_file()
                    else package_index.read(member)
                )
                if catalog_payload is not None:
                    component_catalogs[f"components/{filename}"] = catalog_payload
            validate_vehicle_component_references(payload, component_catalogs)
            # Update output copy and target res_mods copy to the same final XML.
            source_config.write_bytes(payload)
            target_config = RES_MODS_VERSION / VEHICLE_XML_ROOT / nation / source_config.name
            if target_config.is_file():
                if target_config.read_bytes() == payload:
                    vehicle_configs_unchanged += 1
                    status = "unchanged"
                else:
                    _atomic_write(target_config, payload)
                    vehicle_configs_updated += 1
                    status = "updated"
            else:
                _atomic_write(target_config, payload)
                vehicle_configs_created += 1
                status = "created"
            print(
                f"[VEHICLE XML] {nation}/{source_config.name}: {status}; "
                "module domains aligned"
            )
        except Exception as exc:
            failures += 1
            print(f"[ERROR] vehicle XML {source_config}: {type(exc).__name__}: {exc}", file=sys.stderr)

    # Merge per-vehicle list fragments into the complete national list.xml.
    lists_dir = OUTPUT_DIR / "_lists"
    if lists_dir.is_dir():
        for fragment_path in sorted(lists_dir.glob("*.xml"), key=lambda p: p.name.casefold()):
            vehicle_id = fragment_path.stem
            nation = nation_by_vehicle.get(vehicle_id.casefold())
            if not nation:
                print(f"[SKIP] list {fragment_path.name}: cannot determine nation", file=sys.stderr)
                failures += 1
                continue
            destination = RES_MODS_VERSION / VEHICLE_XML_ROOT / nation / "list.xml"
            member = (VEHICLE_XML_ROOT / nation / "list.xml").as_posix()
            try:
                fragment_root = _parse_xml(fragment_path.read_bytes(), str(fragment_path))
                source_entries = [child for child in list(fragment_root) if isinstance(child.tag, str)]
                if len(source_entries) != 1:
                    raise ValueError(f"expected exactly one vehicle entry, found {len(source_entries)}")
                target_root = _base_xml_for_target(destination, package_index, member)
                if target_root is None:
                    failures += 1
                    continue
                status, assigned_id = _merge_list_entry(target_root, _clone(source_entries[0]))
                if status != "unchanged":
                    had_target = destination.exists()
                    _atomic_write(destination, _serialize_xml(target_root))
                    if had_target:
                        files_updated += 1
                    else:
                        files_created += 1
                if status == "added":
                    list_added += 1
                elif status == "updated":
                    list_updated += 1
                print(f"[LIST] {nation}/list.xml: {vehicle_id} — {status}, numeric id={assigned_id}")
            except Exception as exc:
                failures += 1
                print(f"[ERROR] list {nation}/list.xml from {fragment_path}: {type(exc).__name__}: {exc}", file=sys.stderr)
    else:
        print(f"[WARN] no per-vehicle list fragments found: {lists_dir}")

    # The legacy client resolves every vehicle name in customization allow/deny
    # lists during startup. Install the stock 0.9.22 files and retain only names
    # present in the final national list.xml roster.
    try:
        customization_files, removed_customization_vehicles, removed_customization_groups = (
            _install_vehicle_customizations(RES_MODS_VERSION, package_index)
        )
        print(
            f"[CUSTOMIZATION] installed {len(customization_files)} legacy files; "
            f"removed {len(removed_customization_vehicles)} unavailable vehicle references "
            f"and {len(removed_customization_groups)} fully restricted groups"
        )
        for section_path, vehicle_name in removed_customization_vehicles:
            print(f"[CUSTOMIZATION] removed {vehicle_name} from {section_path}")
        for group_name in removed_customization_groups:
            print(f"[CUSTOMIZATION] removed {group_name}: no allowed vehicles remain")
    except Exception as exc:
        failures += 1
        print(
            f"[ERROR] vehicle customization catalogues: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )

    # Some shared 0.9.22 catalogues restrict entries to named vehicles.
    # The client resolves every name during startup, so remove restrictions for
    # vehicles that are not present in the final national list.xml files.
    try:
        removed_emblem_vehicles, removed_emblem_groups = _install_player_emblems(
            RES_MODS_VERSION, package_index
        )
        print(
            f"[PLAYER EMBLEMS] installed legacy catalogue; "
            f"removed {len(removed_emblem_vehicles)} unavailable vehicle references "
            f"and {len(removed_emblem_groups)} fully restricted groups"
        )
        for section_path, vehicle_name in removed_emblem_vehicles:
            print(
                f"[PLAYER EMBLEMS] removed {vehicle_name} from {section_path}"
            )
        for group_name in removed_emblem_groups:
            print(
                f"[PLAYER EMBLEMS] removed {group_name}: no allowed vehicles remain"
            )
    except Exception as exc:
        failures += 1
        print(
            f"[ERROR] player emblem catalogue: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )

    # Install all converted vehicle assets before reporting the merge result.
    try:
        resource_created, resource_replaced, resource_unchanged = _copy_vehicle_resources(
            OUTPUT_DIR, RES_MODS_VERSION, logger=logger, xml_only=xml_only
        )
        print(
            f"[RESOURCES] vehicles: created={resource_created}; "
            f"replaced={resource_replaced}; unchanged={resource_unchanged}"
        )
        gui_created, gui_replaced, gui_unchanged = _copy_gui_resources(
            OUTPUT_DIR, RES_MODS_VERSION, logger=logger, xml_only=xml_only
        )
        print(
            f"[RESOURCES] gui: created={gui_created}; "
            f"replaced={gui_replaced}; unchanged={gui_unchanged}"
        )
        xml_created, xml_replaced, xml_unchanged = _copy_remaining_xml_resources(
            OUTPUT_DIR, RES_MODS_VERSION, logger=logger
        )
        print(
            f"[RESOURCES] other XML: created={xml_created}; "
            f"replaced={xml_replaced}; unchanged={xml_unchanged}"
        )

        if xml_only:
            collision_checked, collision_errors = 0, []
            reference_checked, reference_errors = 0, []
            print(
                "[COLLISION VALIDATION] пропуск обеих проверок в XML-only: "
                "бинарные collision-ресурсы не устанавливаются"
            )
        else:
            collision_checked, collision_errors = _validate_installed_collision_resources(
                OUTPUT_DIR, RES_MODS_VERSION, logger=logger
            )
            reference_checked, reference_errors = _validate_installed_collision_references(
                OUTPUT_DIR, RES_MODS_VERSION, OLD_PACKAGES_DIR, logger=logger
            )
        if collision_errors:
            failures += len(collision_errors)
            for detail in collision_errors:
                print(f"[COLLISION INSTALL ERROR] {detail}", file=sys.stderr)
        logger.info("MERGED_COLLISION_VALIDATION checked=%d failed=%d",
                    collision_checked, len(collision_errors))
        if reference_errors:
            failures += len(reference_errors)
            for detail in reference_errors:
                print(f"[COLLISION REFERENCE ERROR] {detail}", file=sys.stderr)
        logger.info(
            "MERGED_COLLISION_REFERENCE_VALIDATION checked=%d failed=%d",
            reference_checked, len(reference_errors),
        )
    except Exception as exc:
        failures += 1
        print(f"[ERROR] vehicle resource copy: {type(exc).__name__}: {exc}", file=sys.stderr)

    # Install merged per-vehicle MO files only in full mode. XML-only mode
    # leaves existing localization binaries intact.
    if xml_only:
        added_mo = mo_files = 0
        print("[MO] пропуск бинарных каталогов локализации в режиме XML-only")
    else:
        try:
            added_mo, mo_files = _merge_vehicle_mos(
                OUTPUT_DIR, RES_MODS_VERSION, translations_by_vehicle,
                display_names=_vehicle_display_names(OUTPUT_DIR),
            )
        except Exception as exc:
            failures += 1
            added_mo, mo_files = 0, 0
            print(f"[ERROR] MO merge: {type(exc).__name__}: {exc}", file=sys.stderr)

    for warning in sorted(set(localization_warnings), key=str.casefold):
        print(f"[MO WARN] {warning}", file=sys.stderr)

    print("\nИтог merge:")
    print(f"  Файлов каталогов компонентов/списков создано: {files_created}")
    print(f"  Файлов каталогов компонентов/списков обновлено: {files_updated}")
    print(
        f"  vehicle.xml: создано={vehicle_configs_created}; "
        f"обновлено={vehicle_configs_updated}; без изменений={vehicle_configs_unchanged}"
    )
    print(f"  Определений компонентов добавлено: {module_added}")
    print(f"  Определений компонентов обновлено: {module_updated}")
    print(f"  Определений без изменений: {module_unchanged}")
    print(f"  Записей в list.xml добавлено: {list_added}")
    print(f"  Записей в list.xml обновлено: {list_updated}")
    print(f"  Файлов MO обновлено: {mo_files}; новых переводов модулей: {added_mo}")
    print(f"  Предупреждений локализации: {len(set(localization_warnings))}")
    print(f"  Ошибок/пропусков: {failures}")
    result = 1 if failures else 0
    logger.info("MERGE_END exit_code=%d files_created=%d files_updated=%d failures=%d",
                result, files_created, files_updated, failures)
    restore_audit()
    restore_console()
    return result



