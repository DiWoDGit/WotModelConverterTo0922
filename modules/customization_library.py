"""Data-driven map of new customization catalogues to the 0.9.22 layout.

The registry contains category/file metadata only. It deliberately contains no
vehicle IDs, customization IDs, asset payloads or per-item replacement values.
"""

from __future__ import annotations

from dataclasses import dataclass


CUSTOMIZATION_SOURCE_ROOT = "scripts/item_defs/customization"
VEHICLE_SOURCE_ROOT = "scripts/item_defs/vehicles"


@dataclass(frozen=True)
class CatalogueSpec:
    source_category: str
    record_tag: str
    legacy_targets: tuple[str, ...]
    status: str
    note: str


# Generic legacy destinations observed in the bundled 0.9.22 compatibility
# fixture. These paths describe output layout; they are not source data.
LEGACY_CUSTOMIZATION_LIBRARY: dict[str, CatalogueSpec] = {
    "camouflages": CatalogueSpec(
        "camouflages", "camouflage", ("camouflages/camouflages.xml",),
        "requires-transform",
        "Modern tilingSettings and camouflage records need legacy field conversion.",
    ),
    "decals": CatalogueSpec(
        "decals", "decal",
        (
            "decals/list.xml",
            "decals/legacy_emblems_shared.xml",
            "decals/legacy_inscriptions_shared.xml",
            "decals/special_emblems.xml",
            "decals/special_inscriptions.xml",
        ),
        "requires-transform",
        "Modern decal groups must be separated into legacy emblem and inscription families.",
    ),
    "modifications": CatalogueSpec(
        "modifications", "modification",
        ("modifications/list.xml", "modifications/modifications.xml"),
        "requires-transform",
        "Compare effect names and values against the legacy modification vocabulary.",
    ),
    "paints": CatalogueSpec(
        "paints", "paint",
        (
            "paints/list.xml", "paints/base_paints.xml",
            "paints/custom_paints.xml", "paints/{nation}.xml",
        ),
        "requires-transform",
        "Modern paint IDs, grouping and textures require legacy compatibility checks.",
    ),
    "pricegroups": CatalogueSpec(
        "priceGroups", "priceGroup", ("priceGroups/list.xml",),
        "requires-transform",
        "Only legacy price-group fields may be emitted; unsupported price metadata is dropped.",
    ),
    "styles": CatalogueSpec(
        "styles", "style",
        (
            "styles/list.xml", "styles/special.xml", "styles/special_ru.xml",
            "styles/rented_styles.xml", "styles/{nation}.xml",
        ),
        "requires-transform",
        "Style outfits reference paint, camouflage and decal IDs and need dependency resolution.",
    ),
}

# No corresponding category directory/file is present in the bundled 0.9.22
# customization fixture. Index these categories for diagnostics, never install
# their modern XML into a legacy client.
NO_LEGACY_CUSTOMIZATION_COUNTERPART: dict[str, str] = {
    "attachments": "No matching legacy customization catalogue was found.",
    "fonts": "No matching legacy customization catalogue was found.",
    "insignias": "No matching legacy customization catalogue was found.",
    "personal_numbers": "No matching legacy customization catalogue was found.",
    "progression": "No matching legacy customization catalogue was found.",
    "projection_decals": "No matching legacy customization catalogue was found.",
    "sequences": "No matching legacy customization catalogue was found.",
}

VEHICLE_CATALOGUE_TARGETS = {
    "nation_customization": "scripts/item_defs/vehicles/{nation}/customization.xml",
    "player_emblems": "scripts/item_defs/vehicles/common/player_emblems.xml",
}


def get_catalogue_spec(category: str) -> CatalogueSpec | None:
    """Return the generic legacy target description for a source category."""
    return LEGACY_CUSTOMIZATION_LIBRARY.get(category.casefold())


def is_known_unsupported_category(category: str) -> bool:
    """Whether a modern category has no confirmed 0.9.22 counterpart."""
    return category.casefold() in NO_LEGACY_CUSTOMIZATION_COUNTERPART
