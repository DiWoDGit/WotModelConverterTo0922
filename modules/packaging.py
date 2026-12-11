from __future__ import annotations

import json
import shutil
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from modules import config
from modules import model_converter as models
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


def _copy_zip_member(archive: zipfile.ZipFile, member: str, destination: Path) -> None:
    relative = PurePosixPath(member)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError(f"Unsafe path inside converted archive: {member}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with archive.open(member, "r") as source, destination.open("wb") as target:
        shutil.copyfileobj(source, target, length=1024 * 1024)


def _assemble_converted_archive(
    archive_path: Path, staging: Path, model_id: str
) -> bool:
    with zipfile.ZipFile(archive_path, "r") as archive:
        try:
            manifest = json.loads(archive.read(config.CONVERTED_SHA_NAME).decode("utf-8"))
        except (KeyError, UnicodeDecodeError, json.JSONDecodeError):
            print(f"[SKIP] {model_id}: converted archive manifest missing or invalid")
            return False
        if not manifest.get("sha256"):
            print(f"[SKIP] {model_id}: converted archive sha256 missing")
            return False

        metadata = manifest.get("metadata", {})
        nation = str(metadata.get("nation") or "common")
        names = set(archive.namelist())

        for member in names:
            if member.startswith("model/") and not member.endswith("/"):
                destination = staging.joinpath(*PurePosixPath(member).parts[1:])
                _copy_zip_member(archive, member, destination)

        vehicle_member = "vehicle.xml"
        if vehicle_member in names:
            destination = (
                staging / "scripts" / "item_defs" / "vehicles" / nation
                / f"{model_id}.xml"
            )
            _copy_zip_member(archive, vehicle_member, destination)

        if "list.xml" in names:
            _copy_zip_member(
                archive, "list.xml", staging / "_lists" / f"{model_id}.xml"
            )

        for member in names:
            parts = PurePosixPath(member).parts
            if len(parts) == 2 and parts[0] == "components" and member.endswith(".xml"):
                category = PurePosixPath(parts[1]).stem.casefold()
                _copy_zip_member(
                    archive, member, staging / f"_{category}" / f"{model_id}.xml"
                )

        if "text.mo" in names:
            _copy_zip_member(
                archive, "text.mo",
                staging / "text" / "lc_messages" / f"{model_id}.mo",
            )
    return True


def _assemble_converted(converted_dir: Path, staging: Path, model_ids: list[str]) -> int:
    assembled = 0
    for model_id in model_ids:
        archive_path = converted_dir / f"{model_id}.zip"
        if archive_path.is_file():
            try:
                if _assemble_converted_archive(archive_path, staging, model_id):
                    assembled += 1
            except (OSError, zipfile.BadZipFile, RuntimeError, ValueError) as exc:
                print(f"[SKIP] {model_id}: cannot read converted archive: {exc}")
            continue

        # Backwards compatibility for older output folders.
        tank_dir = converted_dir / model_id
        if not tank_dir.is_dir():
            print(f"[SKIP] {model_id}: converted data archive/folder missing")
            continue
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

def _clear_directory(path: Path) -> None:
    """Remove the entire target res_mods version directory for a clean install."""
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)


def _selected_techtree_files() -> dict[str, Path]:
    """Collect all original tree files, then overlay modified files by filename."""
    original_dir = config.ORIGINAL_TECHTREE_DIR
    modified_dir = config.MODIFIED_TECHTREE_DIR
    if not original_dir.is_dir():
        raise FileNotFoundError(f"Original tech-tree directory not found: {original_dir}")

    selected: dict[str, Path] = {}
    for source_dir in (original_dir, modified_dir):
        if not source_dir.is_dir():
            continue
        for path in sorted(source_dir.iterdir(), key=lambda item: item.name.casefold()):
            if path.is_file():
                selected[path.name.casefold()] = path

    if not selected:
        raise ValueError("No tech-tree files found in original/modified directories")
    return selected


def _install_techtree(res_mods_version: Path, tree_files: dict[str, Path]) -> int:
    destination = res_mods_version / "gui" / "flash" / "techtree"
    destination.mkdir(parents=True, exist_ok=True)
    for source in tree_files.values():
        shutil.copy2(source, destination / source.name)
    return len(tree_files)


def install_hook_files(res_mods_version: Path | None = None) -> int:
    """Install the complete hook payload into its matching res_mods paths."""
    destination = Path(res_mods_version or config.LEGACY_RES_MODS_VERSION)
    hook_root = config.PROJECT_ROOT / "hook"
    if not hook_root.is_dir():
        raise FileNotFoundError(f"Hook directory not found: {hook_root}")

    vehicle_override = hook_root / "scripts" / "common" / "items" / "vehicles.pyc"
    if not vehicle_override.is_file():
        raise FileNotFoundError(
            f"Compiled vehicle override not found: {vehicle_override}"
        )

    installed = _install_techtree(destination, _selected_techtree_files())
    techtree_destination = destination / "gui" / "flash" / "techtree"

    for source in sorted(config.TECHTREE_ROOT.iterdir(), key=lambda item: item.name.casefold()):
        if source.name.casefold() in {"original", "modified"}:
            continue
        target = techtree_destination / source.name
        if source.is_dir():
            installed += _copy_tree(source, target)
        elif source.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            installed += 1

    for folder in ("gui", "scripts"):
        source = hook_root / folder
        if source.is_dir():
            installed += _copy_tree(source, destination / folder)

    mods_destination = destination / "scripts" / "client" / "gui" / "mods"
    for source in sorted(hook_root.glob("mod_*"), key=lambda item: item.name.casefold()):
        if source.is_file() and source.suffix.casefold() in {".py", ".pyc"}:
            mods_destination.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, mods_destination / source.name)
            installed += 1

    return installed


def pack_all(
    converted_dir: Path | None = None,
    res_mods_version: Path | None = None,
    old_packages_dir: Path | None = None,
    input_csv: Path | None = None,
) -> int:
    converted_dir = Path(converted_dir or config.CONVERTED_DIR)
    res_mods_version = Path(res_mods_version or config.LEGACY_RES_MODS_VERSION)
    old_packages_dir = Path(old_packages_dir or (config.LEGACY_CLIENT_PATH / "res" / "packages"))
    input_csv = Path(input_csv or config.INPUT_CSV)
    model_ids = models.read_model_ids(input_csv)
    if not model_ids:
        raise ValueError(f"No valid vehicle IDs in {input_csv}")

    if not converted_dir.is_dir():
        raise FileNotFoundError(f"Converted directory not found: {converted_dir}")
    if not old_packages_dir.is_dir():
        raise FileNotFoundError(f"Legacy packages directory not found: {old_packages_dir}")
    tree_files = _selected_techtree_files()

    with tempfile.TemporaryDirectory(prefix="wot_pack_") as temporary:
        staging = Path(temporary) / "legacy_layout"
        staging.mkdir(parents=True, exist_ok=True)
        count = _assemble_converted(converted_dir, staging, model_ids)
        if not count:
            raise ValueError("No converted vehicles were found to pack")

        _clear_directory(res_mods_version)
        hook_count = install_hook_files(res_mods_version)
        print(f"[HOOK] installed={hook_count}; modified XML files override original by filename")
        return pack_engine.run(
            output_dir=staging,
            res_mods_version=res_mods_version,
            old_packages_dir=old_packages_dir,
            source_catalog_dir=converted_dir,
        )
