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
    source_patterns: tuple[str, ...] = ()


# Generic legacy destinations observed in the bundled 0.9.22 compatibility
# fixture. These paths describe output layout; they are not source data.
LEGACY_CUSTOMIZATION_LIBRARY: dict[str, CatalogueSpec] = {
    "camouflages": CatalogueSpec(
        "camouflages", "camouflage", ("camouflages/camouflages.xml",),
        "requires-transform",
        "Modern tilingSettings and camouflage records need legacy field conversion.",
        source_patterns=("camouflages/list.xml", "camouflages/*.xml", "camouflages/*/*.xml"),
    ),
    "decals": CatalogueSpec(
        "decals", "decal",
        (
            "decals/list.xml",
            "decals/legacy_emblems_shared.xml",
            "decals/legacy_inscriptions_shared.xml",
            "decals/special_emblems.xml",
            "decals/special_inscriptions.xml",
            "decals/legacy_emblems_cn.xml",
            "decals/legacy_emblems_noncn.xml",
            "decals/legacy_emblems_noncn_nonna.xml",
            "decals/legacy_emblems_shared.xml",
            "decals/legacy_inscriptions_cn.xml",
            "decals/legacy_inscriptions_noncn.xml",
            "decals/legacy_inscriptions_shared.xml",
            "decals/special_emblems_CN.xml",
            "decals/special_inscriptions_CN.xml",
        ),
        "requires-transform",
        "Modern decal groups must be separated into legacy emblem and inscription families.",
        source_patterns=("decals/list.xml", "decals/*.xml", "decals/*/*.xml"),
    ),
    "modifications": CatalogueSpec(
        "modifications", "modification",
        ("modifications/list.xml", "modifications/modifications.xml"),
        "requires-transform",
        "Compare effect names and values against the legacy modification vocabulary.",
        source_patterns=("modifications/list.xml", "modifications/modifications/*.xml"),
    ),
    "paints": CatalogueSpec(
        "paints", "paint",
        (
            "paints/list.xml", "paints/base_paints.xml",
            "paints/custom_paints.xml", "paints/china.xml", "paints/czech.xml",
            "paints/france.xml", "paints/germany.xml", "paints/japan.xml",
            "paints/sweden.xml", "paints/uk.xml", "paints/usa.xml", "paints/ussr.xml",
        ),
        "requires-transform",
        "Modern paint IDs, grouping and textures require legacy compatibility checks.",
        source_patterns=(
            "paints/list.xml", "paints/*.xml", "paints/base_paints/*.xml",
            "paints/custom_paints/*.xml", "paints/custom_paints_nonCN/*.xml",
        ),
    ),
    "pricegroups": CatalogueSpec(
        "priceGroups", "priceGroup",
        (
            "priceGroups/list.xml", "priceGroups/camouflages.xml",
            "priceGroups/inscriptions.xml", "priceGroups/legacy.xml",
            "priceGroups/modifications.xml", "priceGroups/paints.xml",
            "priceGroups/styles.xml",
        ),
        "requires-transform",
        "Modern price groups are split across category and region files; each source group needs an explicit legacy mapping.",
        source_patterns=("priceGroups/list.xml", "priceGroups/*.xml"),
    ),
    "styles": CatalogueSpec(
        "styles", "style",
        (
            "styles/list.xml", "styles/special.xml", "styles/special_ru.xml",
            "styles/rented_styles.xml", "styles/{nation}.xml",
        ),
        "requires-transform",
        "Style outfits reference paint, camouflage and decal IDs and need dependency resolution.",
        source_patterns=("styles/list.xml", "styles/*.xml", "styles/*/*.xml"),
    ),
}

# Generic element paths in the bundled 0.9.22 customization fixture. The
# schema stores names/structure only: no IDs, names, prices, textures or records.
LEGACY_CUSTOMIZATION_PATHS: dict[str, frozenset[str]] = {
    "camouflages": frozenset({
        "root", "root/itemGroup", "root/itemGroup/camouflage",
        "root/itemGroup/camouflage/description", "root/itemGroup/camouflage/id",
        "root/itemGroup/camouflage/palettes", "root/itemGroup/camouflage/palettes/palette",
        "root/itemGroup/camouflage/palettes/palette/c0",
        "root/itemGroup/camouflage/palettes/palette/c1",
        "root/itemGroup/camouflage/palettes/palette/c2",
        "root/itemGroup/camouflage/palettes/palette/c3",
        "root/itemGroup/camouflage/scales", "root/itemGroup/camouflage/texture",
        "root/itemGroup/camouflage/tiling", "root/itemGroup/camouflage/tiling/*",
        "root/itemGroup/camouflage/userString", "root/itemGroup/historical",
        "root/itemGroup/invisibilityFactor", "root/itemGroup/priceGroup",
        "root/itemGroup/season", "root/itemGroup/userString",
        "root/itemGroup/vehicleFilter", "root/itemGroup/vehicleFilter/exclude",
        "root/itemGroup/vehicleFilter/exclude/vehicles",
        "root/itemGroup/vehicleFilter/include",
        "root/itemGroup/vehicleFilter/include/levels",
        "root/itemGroup/vehicleFilter/include/nations",
        "root/itemGroup/vehicleFilter/include/tags",
        "root/itemGroup/vehicleFilter/include/vehicles",
    }),
    "decals": frozenset({
        "root", "root/itemGroup", "root/itemGroup/decal",
        "root/itemGroup/decal/id", "root/itemGroup/decal/mirror",
        "root/itemGroup/decal/name", "root/itemGroup/decal/texture",
        "root/itemGroup/decal/userString", "root/itemGroup/decal/vehicleFilter",
        "root/itemGroup/decal/vehicleFilter/include",
        "root/itemGroup/decal/vehicleFilter/include/nations",
        "root/itemGroup/decal/vehicleFilter/include/vehicles",
        "root/itemGroup/historical", "root/itemGroup/name",
        "root/itemGroup/priceGroup", "root/itemGroup/tags",
        "root/itemGroup/type", "root/itemGroup/userString",
        "root/itemGroup/vehicleFilter", "root/itemGroup/vehicleFilter/include",
        "root/itemGroup/vehicleFilter/include/levels",
        "root/itemGroup/vehicleFilter/include/nations",
    }),
    "modifications": frozenset({
        "root", "root/itemGroup", "root/itemGroup/modification",
        "root/itemGroup/modification/description",
        "root/itemGroup/modification/effects",
        "root/itemGroup/modification/effects/effect",
        "root/itemGroup/modification/effects/effect/type",
        "root/itemGroup/modification/effects/effect/value",
        "root/itemGroup/modification/historical",
        "root/itemGroup/modification/id", "root/itemGroup/modification/season",
        "root/itemGroup/modification/texture", "root/itemGroup/modification/userString",
        "root/itemGroup/priceGroup", "root/itemGroup/vehicleFilter",
        "root/itemGroup/vehicleFilter/exclude",
        "root/itemGroup/vehicleFilter/exclude/vehicles",
        "root/itemGroup/vehicleFilter/include",
        "root/itemGroup/vehicleFilter/include/levels",
        "root/itemGroup/vehicleFilter/include/tags",
    }),
    "paints": frozenset({
        "root", "root/itemGroup", "root/itemGroup/name",
        "root/itemGroup/paint", "root/itemGroup/paint/color",
        "root/itemGroup/paint/gloss", "root/itemGroup/paint/historical",
        "root/itemGroup/paint/id", "root/itemGroup/paint/metallic",
        "root/itemGroup/paint/season", "root/itemGroup/paint/texture",
        "root/itemGroup/paint/userString", "root/itemGroup/priceGroup",
        "root/itemGroup/usages", "root/itemGroup/usages/item",
        "root/itemGroup/usages/item/componentType",
        "root/itemGroup/usages/item/cost", "root/itemGroup/userString",
        "root/itemGroup/vehicleFilter",
        "root/itemGroup/vehicleFilter/exclude",
        "root/itemGroup/vehicleFilter/exclude/nations",
        "root/itemGroup/vehicleFilter/exclude/vehicles",
        "root/itemGroup/vehicleFilter/include",
        "root/itemGroup/vehicleFilter/include/levels",
        "root/itemGroup/vehicleFilter/include/nations",
        "root/itemGroup/vehicleFilter/include/tags",
        "root/itemGroup/vehicleFilter/include/vehicles",
    }),
    "pricegroups": frozenset({
        "root", "root/priceGroup", "root/priceGroup/id",
        "root/priceGroup/name", "root/priceGroup/notInShop",
        "root/priceGroup/price", "root/priceGroup/price/gold",
        "root/priceGroup/tags",
    }),
    "styles": frozenset({
        "root", "root/itemGroup", "root/itemGroup/priceGroup",
        "root/itemGroup/style", "root/itemGroup/style/historical",
        "root/itemGroup/style/id", "root/itemGroup/style/isRent",
        "root/itemGroup/style/outfits", "root/itemGroup/style/outfits/outfit",
        "root/itemGroup/style/outfits/outfit/camouflages",
        "root/itemGroup/style/outfits/outfit/camouflages/item",
        "root/itemGroup/style/outfits/outfit/camouflages/item/appliedTo",
        "root/itemGroup/style/outfits/outfit/camouflages/item/id",
        "root/itemGroup/style/outfits/outfit/camouflages/item/palette",
        "root/itemGroup/style/outfits/outfit/camouflages/item/patternSize",
        "root/itemGroup/style/outfits/outfit/decals",
        "root/itemGroup/style/outfits/outfit/decals/item",
        "root/itemGroup/style/outfits/outfit/decals/item/appliedTo",
        "root/itemGroup/style/outfits/outfit/decals/item/id",
        "root/itemGroup/style/outfits/outfit/modifications",
        "root/itemGroup/style/outfits/outfit/modifications/item",
        "root/itemGroup/style/outfits/outfit/paints",
        "root/itemGroup/style/outfits/outfit/paints/item",
        "root/itemGroup/style/outfits/outfit/paints/item/appliedTo",
        "root/itemGroup/style/outfits/outfit/paints/item/id",
        "root/itemGroup/style/outfits/outfit/season",
        "root/itemGroup/style/rentCount", "root/itemGroup/style/season",
        "root/itemGroup/style/tags", "root/itemGroup/style/texture",
        "root/itemGroup/style/userString", "root/itemGroup/vehicleFilter",
        "root/itemGroup/vehicleFilter/exclude",
        "root/itemGroup/vehicleFilter/exclude/vehicles",
        "root/itemGroup/vehicleFilter/include",
        "root/itemGroup/vehicleFilter/include/levels",
        "root/itemGroup/vehicleFilter/include/nations",
        "root/itemGroup/vehicleFilter/include/tags",
        "root/itemGroup/vehicleFilter/include/vehicles",
    }),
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
    "common_customization": "scripts/item_defs/vehicles/common/customization.xml",
    "player_emblems": "scripts/item_defs/vehicles/common/player_emblems.xml",
}


def get_catalogue_spec(category: str) -> CatalogueSpec | None:
    """Return the generic legacy target description for a source category."""
    return LEGACY_CUSTOMIZATION_LIBRARY.get(category.casefold())


def is_known_unsupported_category(category: str) -> bool:
    """Whether a modern category has no confirmed 0.9.22 counterpart."""
    return category.casefold() in NO_LEGACY_CUSTOMIZATION_COUNTERPART
