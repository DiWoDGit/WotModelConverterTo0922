from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import Mapping
from xml.etree import ElementTree as ET


_SHARED_CATEGORIES = {"engines", "guns", "radios", "fueltanks"}
_ID_ONLY_CATEGORIES = {"chassis", "turrets"}
_METADATA_FIELDS = {"id", "userstring", "tags"}
_SHELL_CONTAINERS = {"shells", "shelllist", "ammo", "ammunition", "shots"}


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
    except ET.ParseError as exc:
        raise ValueError(f"{description}: invalid XML: {exc}") from exc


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


def _find_child(parent: ET.Element, name: str) -> ET.Element | None:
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


def _check_shell_references(
    gun: ET.Element,
    catalogs: dict[str, ET.Element],
    location: str,
) -> None:
    for container in gun.iter():
        if _local_name(container.tag) not in _SHELL_CONTAINERS:
            continue
        for shell in list(container):
            if (shell.text or "").strip().casefold() != "shared":
                continue
            _require_shared_definition(
                catalogs, "shells", _local_name(shell.tag),
                f"{location}/{_local_name(container.tag)}/{_local_name(shell.tag)}",
            )


def validate_vehicle_component_references(
    vehicle_xml: bytes | ET.Element,
    components: Path | Mapping[str, bytes],
) -> None:
    """Reject dangling shared module references before saving or installing a vehicle."""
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

    # A turret definition may not contain another node with its own name.
    # This is emitted by newer wrapper layouts but is parsed by 0.9.22 as a
    # nested installable component, producing "the component is not shared".
    for section_name in ("turrets0", "turrets1", "turrets2", "turrets3"):
        section = _find_child(root, section_name)
        if section is None:
            continue
        for turret in list(section):
            nested_turret = _find_child(turret, _local_name(turret.tag))
            if nested_turret is not None:
                raise ValueError(
                    f"{section_name}/{_local_name(turret.tag)}/"
                    f"{_local_name(nested_turret.tag)}: nested self-referential turret "
                    "wrapper must be flattened into one inline 0.9.22 definition"
                )

    # These catalogue types are ID-only in 0.9.22 and must stay inline.
    for section_name, category in (
        ("chassis", "chassis"),
        ("turrets0", "turrets"),
        ("turrets1", "turrets"),
        ("turrets2", "turrets"),
        ("turrets3", "turrets"),
    ):
        section = _find_child(root, section_name)
        if section is None:
            continue
        for module in list(section):
            if (module.text or "").strip().casefold() == "shared":
                raise ValueError(
                    f"{section_name}/{_local_name(module.tag)}: {category} "
                    "must keep its complete definition inline in vehicle.xml; "
                    "'shared' is invalid for the 0.9.22 ID-only catalogue"
                )

    # 0.9.22 has no separate suspensions catalogue; never emit a shared ref.
    suspensions = _find_child(root, "suspensions")
    if suspensions is not None:
        for module in list(suspensions):
            if (module.text or "").strip().casefold() == "shared":
                raise ValueError(
                    f"suspensions/{_local_name(module.tag)}: 0.9.22 has no "
                    "separate suspensions catalogue; shared reference is invalid"
                )

    # Engines, radios and fuel tanks may use the shared component catalogue.
    for section_name, category in (
        ("engines", "engines"),
        ("radios", "radios"),
        ("fueltanks", "fueltanks"),
    ):
        section = _find_child(root, section_name)
        if section is None:
            continue
        for module in list(section):
            if (module.text or "").strip().casefold() == "shared":
                _require_shared_definition(
                    catalogs, category, _local_name(module.tag),
                    f"{section_name}/{_local_name(module.tag)}",
                )

    # Guns are nested under turret definitions, not at the vehicle root.
    for section_name in ("turrets0", "turrets1", "turrets2", "turrets3"):
        section = _find_child(root, section_name)
        if section is None:
            continue
        for turret in list(section):
            guns = _find_child(turret, "guns")
            if guns is None:
                continue
            for gun in list(guns):
                if (gun.text or "").strip().casefold() != "shared":
                    continue
                gun_record = _require_shared_definition(
                    catalogs, "guns", _local_name(gun.tag),
                    f"{section_name}/{_local_name(turret.tag)}/guns/{_local_name(gun.tag)}",
                )
                _check_shell_references(
                    gun_record, catalogs,
                    f"components/guns.xml/shared/{_local_name(gun.tag)}",
                )

    # Also inspect shell references in all exported shared and inline guns.
    guns_catalog = catalogs.get("guns")
    if guns_catalog is not None:
        shared = _find_child(guns_catalog, "shared")
        if shared is not None:
            for gun_record in list(shared):
                _check_shell_references(
                    gun_record, catalogs,
                    f"components/guns.xml/shared/{_local_name(gun_record.tag)}",
                )
    for section_name in ("turrets0", "turrets1", "turrets2", "turrets3"):
        section = _find_child(root, section_name)
        if section is None:
            continue
        for turret in list(section):
            guns = _find_child(turret, "guns")
            if guns is None:
                continue
            for gun in list(guns):
                if (gun.text or "").strip().casefold() == "shared":
                    continue
                _check_shell_references(
                    gun, catalogs,
                    f"{section_name}/{_local_name(turret.tag)}/guns/{_local_name(gun.tag)}",
                )
