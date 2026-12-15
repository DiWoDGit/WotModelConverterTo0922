from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import Mapping
from xml.etree import ElementTree as ET


_SHARED_CATEGORIES = {"engines", "guns", "radios", "fueltanks"}
_ID_ONLY_CATEGORIES = {"chassis", "turrets"}
_METADATA_FIELDS = {"id", "userstring", "tags"}
_SHELL_CONTAINERS = {"shells", "shelllist", "ammo", "ammunition", "shots"}
_COMPONENT_CONTAINER_CATEGORIES = {
    "engines": "engines",
    "guns": "guns",
    "radios": "radios",
    "fueltanks": "fueltanks",
    "suspensions": "suspensions",
    "shells": "shells",
    "shelllist": "shells",
    "ammo": "shells",
    "ammunition": "shells",
    "shots": "shells",
}


def _local_name(tag: object) -> str:
    value = str(tag)
    if value.startswith("{") and "}" in value:
        value = value.rsplit("}", 1)[1]
    return value.rsplit(":", 1)[-1].casefold()


def _parse_xml(payload: bytes | ET.Element, description: str) -> ET.Element:
    if isinstance(payload, ET.Element):
        return payload
    try:
        return ET.fromstring(payload)
    except ET.ParseError as first_error:
        # Legacy client component catalogues may be stored as BigWorld Packed XML.
        # Use the same decoder as the pack engine before treating the payload as invalid.
        try:
            from modules import xml_converter

            readable, _representation = xml_converter.unpack_xml_with_namespace_recovery(payload)
            return xml_converter.parse_xml_document(readable)
        except Exception as fallback_error:
            raise ValueError(
                f"{description}: invalid XML: {first_error}; unpack fallback: {fallback_error}"
            ) from fallback_error


def _catalog_sources(components: Path | Mapping[str, bytes]) -> dict[str, ET.Element]:
    catalogs: dict[str, ET.Element] = {}
    if isinstance(components, Mapping):
        entries = components.items()
    else:
        directory = Path(components)
        entries = (
            (path.name, path.read_bytes())
            for path in directory.glob("*.xml")
            if path.is_file()
        ) if directory.is_dir() else ()

    for name, payload in entries:
        category = PurePosixPath(str(name)).stem.casefold()
        aliases = {
            "fuel_tanks": "fueltanks",
            "fueltank": "fueltanks",
            "fueltanks": "fueltanks",
        }
        category = aliases.get(category, category)
        if category not in _SHARED_CATEGORIES | _ID_ONLY_CATEGORIES | {"shells"}:
            continue
        catalogs[category] = _parse_xml(payload, f"components/{name}")
    return catalogs


def _find_child(parent: ET.Element | None, name: str) -> ET.Element | None:
    if parent is None:
        return None
    return next(
        (child for child in list(parent) if _local_name(child.tag) == name.casefold()),
        None,
    )


def _find_record(parent: ET.Element, module_name: str) -> ET.Element | None:
    wanted = module_name.casefold()
    return next(
        (child for child in list(parent) if _local_name(child.tag) == wanted),
        None,
    )


def _has_definition_fields(node: ET.Element) -> bool:
    return any(_local_name(child.tag) not in _METADATA_FIELDS for child in list(node))


def _require_shared_definition(
    catalogs: dict[str, ET.Element],
    category: str,
    module_name: str,
    location: str,
) -> ET.Element:
    catalog = catalogs.get(category)
    catalog_name = f"components/{category}.xml"
    if catalog is None:
        raise ValueError(
            f"{location}: {category}:{module_name} is marked shared, "
            f"but {catalog_name} is missing"
        )

    if category == "shells":
        record = _find_record(catalog, module_name)
    else:
        shared = _find_child(catalog, "shared")
        record = _find_record(shared, module_name) if shared is not None else None

    if record is None:
        container = "root" if category == "shells" else "<shared>"
        raise ValueError(
            f"{location}: {category}:{module_name} is marked shared, "
            f"but {catalog_name}/{container}/{module_name} is missing"
        )
    if not _has_definition_fields(record):
        raise ValueError(
            f"{location}: {category}:{module_name} is marked shared, "
            f"but its record in {catalog_name} has no full definition"
        )
    return record


def _component_category_for_container(tag: object) -> str | None:
    name = _local_name(tag)
    if name == "chassis":
        return "chassis"
    if name.startswith("turrets") and name[7:].isdigit():
        return "turrets"
    return _COMPONENT_CONTAINER_CATEGORIES.get(name)


def _iter_vehicle_component_entries(root: ET.Element):
    for container in root.iter():
        category = _component_category_for_container(container.tag)
        if category is None:
            continue
        container_name = _local_name(container.tag)
        for module in list(container):
            location = f"{container_name}/{_local_name(module.tag)}"
            yield category, module, location


def _check_shell_references(
    gun: ET.Element,
    catalogs: dict[str, ET.Element],
    location: str,
) -> None:
    for container in gun.iter():
        if _local_name(container.tag) not in _SHELL_CONTAINERS:
            continue
        for shell in list(container):
            shell_name = _local_name(shell.tag)
            nested_shell = _find_record(shell, shell_name)
            shell_location = f"{location}/{_local_name(container.tag)}/{shell_name}"
            if nested_shell is not None:
                raise ValueError(
                    f"{shell_location}/{_local_name(nested_shell.tag)}: nested "
                    "self-named component wrapper was not normalized"
                )
            if (shell.text or "").strip().casefold() != "shared":
                continue
            _require_shared_definition(
                catalogs, "shells", shell_name, shell_location
            )


def validate_vehicle_component_references(
    vehicle_xml: bytes | ET.Element,
    components: Path | Mapping[str, bytes],
) -> None:
    """Reject invalid or dangling component references before saving a vehicle."""
    root = _parse_xml(vehicle_xml, "vehicle.xml")
    catalogs = _catalog_sources(components)

    # Old 0.9.22 shell records are root-direct; chassis/turrets are ID-only.
    for category in _ID_ONLY_CATEGORIES:
        catalog = catalogs.get(category)
        shared = _find_child(catalog, "shared") if catalog is not None else None
        if shared is not None and len(shared):
            raise ValueError(
                f"components/{category}.xml: ID-only catalogue cannot contain "
                "definitions inside <shared>"
            )
    shells_catalog = catalogs.get("shells")
    if shells_catalog is not None and (
        _find_child(shells_catalog, "shared") is not None
        or _find_child(shells_catalog, "ids") is not None
    ):
        raise ValueError(
            "components/shells.xml: 0.9.22 stores shell records directly at the root; "
            "<ids>/<shared> are invalid"
        )

    # Validate all installable component slots discovered in the XML tree.
    # This intentionally does not assume a fixed turret slot count or depth.
    for category, module, location in _iter_vehicle_component_entries(root):
        module_name = _local_name(module.tag)
        nested = _find_record(module, module_name)
        if nested is not None:
            raise ValueError(
                f"{location}/{_local_name(nested.tag)}: nested self-named "
                "component wrapper was not normalized"
            )

        is_shared = (module.text or "").strip().casefold() == "shared"
        if category in _ID_ONLY_CATEGORIES:
            if is_shared:
                raise ValueError(
                    f"{location}: {category} must keep its complete definition inline "
                    "in vehicle.xml; 'shared' is invalid for the 0.9.22 ID-only catalogue"
                )
            continue

        if category == "suspensions":
            if is_shared:
                raise ValueError(
                    f"{location}: 0.9.22 has no separate suspensions catalogue; "
                    "shared reference is invalid"
                )
            continue

        if category in _SHARED_CATEGORIES:
            if is_shared:
                record = _require_shared_definition(
                    catalogs, category, module_name, location
                )
                if category == "guns":
                    _check_shell_references(
                        record, catalogs,
                        f"components/guns.xml/shared/{module_name}",
                    )
            elif category == "guns":
                _check_shell_references(module, catalogs, location)
            continue

        if category == "shells" and is_shared:
            _require_shared_definition(
                catalogs, "shells", module_name, location
            )

    # Also inspect every exported shared gun definition, including records
    # that are not referenced by a particular vehicle in this run.
    guns_catalog = catalogs.get("guns")
    if guns_catalog is not None:
        shared = _find_child(guns_catalog, "shared")
        if shared is not None:
            for gun_record in list(shared):
                _check_shell_references(
                    gun_record, catalogs,
                    f"components/guns.xml/shared/{_local_name(gun_record.tag)}",
                )
