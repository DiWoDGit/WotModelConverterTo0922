from __future__ import annotations

import shutil
import tempfile
from pathlib import Path, PurePosixPath

import config
from modules import pack_engine
from modules.hashing import read_json


def _copy_tree(source: Path, destination: Path) -> int:
    count = 0
    if not source.is_dir():
        return count
    for path in sorted(source.rglob("*"), key=lambda item: item.as_posix().casefold()):
        if not path.is_file():
            continue
        target = destination / path.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        count += 1
    return count


def _assemble_converted(converted_dir: Path, staging: Path) -> int:
    assembled = 0
    for tank_dir in sorted(
        (path for path in converted_dir.iterdir() if path.is_dir()),
        key=lambda item: item.name.casefold(),
    ):
        model_id = tank_dir.name
        manifest = read_json(tank_dir / config.CONVERTED_SHA_NAME)
        if not manifest.get("sha256"):
            print(f"[SKIP] {model_id}: converted sha.json missing")
            continue
        metadata = manifest.get("metadata", {})
        nation = str(metadata.get("nation") or "common")

        _copy_tree(tank_dir / "model", staging)
        vehicle = tank_dir / "vehicle.xml"
        if vehicle.is_file():
            target = staging / "scripts" / "item_defs" / "vehicles" / nation / f"{model_id}.xml"
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(vehicle, target)

        list_xml = tank_dir / "list.xml"
        if list_xml.is_file():
            target = staging / "_lists" / f"{model_id}.xml"
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(list_xml, target)

        components = tank_dir / "components"
        if components.is_dir():
            for component in components.glob("*.xml"):
                category = component.stem.casefold()
                target = staging / f"_{category}" / f"{model_id}.xml"
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(component, target)

        mo_file = tank_dir / "text.mo"
        if mo_file.is_file():
            target = staging / "text" / "lc_messages" / f"{model_id}.mo"
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(mo_file, target)
        assembled += 1
    return assembled


def pack_all(
    converted_dir: Path | None = None,
    res_mods_version: Path | None = None,
    old_packages_dir: Path | None = None,
    extracted_dir: Path | None = None,
) -> int:
    converted_dir = Path(converted_dir or config.CONVERTED_DIR)
    res_mods_version = Path(res_mods_version or config.LEGACY_RES_MODS_VERSION)
    old_packages_dir = Path(old_packages_dir or (config.LEGACY_CLIENT_PATH / "res" / "packages"))
    extracted_dir = Path(extracted_dir or config.EXTRACTED_DIR)

    if not converted_dir.is_dir():
        raise FileNotFoundError(f"Converted directory not found: {converted_dir}")
    if not res_mods_version.is_dir():
        raise FileNotFoundError(f"Legacy res_mods directory not found: {res_mods_version}")
    if not old_packages_dir.is_dir():
        raise FileNotFoundError(f"Legacy packages directory not found: {old_packages_dir}")

    with tempfile.TemporaryDirectory(prefix="wot_pack_") as temporary:
        staging = Path(temporary) / "legacy_layout"
        staging.mkdir(parents=True, exist_ok=True)
        count = _assemble_converted(converted_dir, staging)
        if not count:
            raise ValueError("No converted vehicles were found to pack")
        return pack_engine.run(
            output_dir=staging,
            res_mods_version=res_mods_version,
            old_packages_dir=old_packages_dir,
            extracted_dir=extracted_dir,
        )
