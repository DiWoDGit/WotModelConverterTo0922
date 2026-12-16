from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path, PurePosixPath

from modules import config
from modules import model_converter as models
from modules import pack_engine
from modules.hashing import read_json


def _copy_tree(
    source: Path, destination: Path, suffixes: set[str] | None = None
) -> int:
    count = 0
    if not source.is_dir():
        return count
    for path in sorted(source.rglob("*"), key=lambda item: item.as_posix().casefold()):
        if not path.is_file():
            continue
        if suffixes is not None and path.suffix.casefold() not in suffixes:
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


def _technical_identity(archive: zipfile.ZipFile, model_id: str) -> str:
    """Read an optional editor override without changing the source archive name."""
    try:
        editor = json.loads(archive.read("editor.json").decode("utf-8"))
    except (KeyError, UnicodeDecodeError, json.JSONDecodeError):
        editor = {}
    if not isinstance(editor, dict):
        editor = {}
    requested = str(editor.get("technicalId") or model_id).strip()
    technical_id = models.canonical_vehicle_id(requested)
    if technical_id is None:
        raise ValueError(f"{model_id}: invalid technical ID override {requested!r}")
    return technical_id


def _renamed_resource_path(member: str, resource_root: str, technical_id: str) -> str:
    parts = list(PurePosixPath(member).parts)
    root_parts = list(PurePosixPath(resource_root).parts)
    if root_parts and len(parts) >= len(root_parts) + 1 and parts[0].casefold() == "model":
        actual = parts[1:1 + len(root_parts)]
        if [part.casefold() for part in actual] == [part.casefold() for part in root_parts]:
            actual[-1] = technical_id
            parts[1:1 + len(root_parts)] = actual
    return PurePosixPath(*parts).as_posix()


def _rewrite_resource_references(payload: bytes, resource_root: str, technical_id: str) -> bytes:
    root = str(resource_root or "").strip().replace("\\", "/").strip("/")
    if not root or not technical_id:
        return payload
    parts = list(PurePosixPath(root).parts)
    if not parts:
        return payload
    parts[-1] = technical_id
    replacement = "/".join(parts)
    for separator in ("/", "\\"):
        old_bytes = str(resource_root).replace("/", separator).replace("\\", separator).strip(separator).encode("utf-8")
        new_bytes = replacement.replace("/", separator).encode("utf-8")
        if old_bytes:
            payload = re.sub(re.escape(old_bytes), lambda _match: new_bytes, payload, flags=re.IGNORECASE)
    return payload


def _assemble_converted_archive(
    archive_path: Path, staging: Path, model_id: str,
    check_sha: bool = True, xml_only: bool = False,
) -> bool:
    with zipfile.ZipFile(archive_path, "r") as archive:
        try:
            manifest = json.loads(archive.read(config.CONVERTED_SHA_NAME).decode("utf-8"))
        except (KeyError, UnicodeDecodeError, json.JSONDecodeError):
            manifest = {}
        if not isinstance(manifest, dict):
            manifest = {}
        if check_sha and not manifest.get("sha256"):
            print(f"[SKIP] {model_id}: converted archive sha256 missing")
            return False

        editor = {}
        try:
            editor = json.loads(archive.read("editor.json").decode("utf-8"))
        except (KeyError, UnicodeDecodeError, json.JSONDecodeError):
            pass
        if not isinstance(editor, dict):
            editor = {}
        metadata = manifest.get("metadata", {})
        if not isinstance(metadata, dict):
            metadata = {}
        nation = str(metadata.get("nation") or editor.get("nation") or "common").casefold()
        technical_id = _technical_identity(archive, model_id)
        resource_root = str(metadata.get("resource_root") or "")
        names = set(archive.namelist())

        for member in names:
            if member.startswith("model/") and not member.endswith("/"):
                if xml_only and PurePosixPath(member).suffix.casefold() != ".xml":
                    continue
                destination_name = _renamed_resource_path(member, resource_root, technical_id)
                destination = staging.joinpath(*PurePosixPath(destination_name).parts[1:])
                payload = archive.read(member)
                if PurePosixPath(member).suffix.casefold() in {".xml", ".visual", ".visual_processed", ".model"}:
                    payload = _rewrite_resource_references(payload, resource_root, technical_id)
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(payload)

        vehicle_member = next(
            (name for name in names if PurePosixPath(name).name.casefold() == "vehicle.xml"),
            None,
        )
        if vehicle_member:
            destination = staging / "scripts" / "item_defs" / "vehicles" / nation / f"{technical_id}.xml"
            payload = _rewrite_resource_references(archive.read(vehicle_member), resource_root, technical_id)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(payload)

        list_member = next(
            (name for name in names if PurePosixPath(name).name.casefold() == "list.xml"),
            None,
        )
        if not list_member:
            list_member = next(
                (
                    name for name in names
                    if PurePosixPath(name).parent.name.casefold() == "_lists"
                    and PurePosixPath(name).stem.casefold() == model_id.casefold()
                ),
                None,
            )
        if list_member:
            payload = _rewrite_resource_references(archive.read(list_member), resource_root, technical_id)
            destination = staging / "_lists" / f"{technical_id}.xml"
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(payload)

        special_xml_members = {vehicle_member, list_member}
        for member in names:
            parts = PurePosixPath(member).parts
            if len(parts) == 2 and parts[0].casefold() == "components" and member.casefold().endswith(".xml"):
                special_xml_members.add(member)
                category = PurePosixPath(parts[1]).stem.casefold()
                payload = _rewrite_resource_references(archive.read(member), resource_root, technical_id)
                destination = staging / f"_{category}" / f"{technical_id}.xml"
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(payload)

        # Vehicle archives can contain XML outside model/, vehicle.xml,
        # list.xml and components/. Preserve every other XML member at its
        # resource-relative path instead of silently dropping it.
        for member in sorted(names, key=str.casefold):
            member_path = PurePosixPath(member)
            if member_path.suffix.casefold() != ".xml" or member in special_xml_members:
                continue
            parts = member_path.parts
            if not parts or parts[0].casefold() == "model":
                continue  # model/* XML was staged above with the model prefix removed
            if member_path.is_absolute() or ".." in parts:
                raise ValueError(f"Unsafe XML path inside converted archive: {member}")
            destination = staging.joinpath(*parts)
            payload = _rewrite_resource_references(
                archive.read(member), resource_root, technical_id
            )
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(payload)

        if not xml_only:
            mo_directory = staging / "text" / "lc_messages"
            mo_directory.mkdir(parents=True, exist_ok=True)
            for member in sorted(names, key=str.casefold):
                member_path = PurePosixPath(member)
                parts = {part.casefold() for part in member_path.parts}
                if member_path.suffix.casefold() != ".mo" or "text" not in parts or "lc_messages" not in parts:
                    continue
                filename = member_path.name
                if member_path.stem.casefold() == model_id.casefold():
                    filename = f"{technical_id}.mo"
                (mo_directory / filename).write_bytes(archive.read(member))

            legacy_mo_member = next(
                (name for name in names if PurePosixPath(name).name.casefold() == "text.mo"),
                None,
            )
            legacy_mo_destination = mo_directory / f"{technical_id}.mo"
            if legacy_mo_member and not legacy_mo_destination.is_file():
                _copy_zip_member(archive, legacy_mo_member, legacy_mo_destination)
    return True


def _assemble_converted(
    converted_dir: Path, staging: Path, model_ids: list[str],
    check_sha: bool = True, xml_only: bool = False,
) -> int:
    assembled = 0
    for model_id in model_ids:
        archive_path = converted_dir / f"{model_id}.zip"
        if archive_path.is_file():
            try:
                if _assemble_converted_archive(
                    archive_path, staging, model_id,
                    check_sha=check_sha, xml_only=xml_only,
                ):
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
        if check_sha and not manifest.get("sha256"):
            print(f"[SKIP] {model_id}: converted sha.json missing")
            continue
        metadata = manifest.get("metadata", {}) if isinstance(manifest, dict) else {}
        nation = str(metadata.get("nation") or "common")

        _copy_tree(
            tank_dir / "model", staging,
            suffixes={".xml"} if xml_only else None,
        )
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

        # Legacy directory-style Converted archives may also contain XML
        # beside model/, vehicle.xml, list.xml and components/.
        for extra_xml in sorted(tank_dir.rglob("*"), key=lambda item: item.as_posix().casefold()):
            if not extra_xml.is_file() or extra_xml.suffix.casefold() != ".xml":
                continue
            relative = extra_xml.relative_to(tank_dir)
            parts = relative.parts
            if not parts or parts[0].casefold() == "model":
                continue
            if relative == Path("vehicle.xml") or relative == Path("list.xml"):
                continue
            if len(parts) == 2 and parts[0].casefold() == "components":
                continue
            target = staging.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(extra_xml, target)

        mo_file = tank_dir / "text.mo"
        if not xml_only and mo_file.is_file():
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


def install_hook_files(res_mods_version: Path | None = None, xml_only: bool = False) -> int:
    """Install hook payload; XML-only mode leaves all non-XML files untouched."""
    destination = Path(res_mods_version or config.LEGACY_RES_MODS_VERSION)
    hook_root = config.PROJECT_ROOT / "hook"
    if not hook_root.is_dir():
        raise FileNotFoundError(f"Hook directory not found: {hook_root}")

    xml_suffixes = {".xml"} if xml_only else None
    tree_files = _selected_techtree_files()
    if xml_only:
        tree_files = {
            name: path for name, path in tree_files.items()
            if path.suffix.casefold() == ".xml"
        }
    installed = _install_techtree(destination, tree_files)
    techtree_destination = destination / "gui" / "flash" / "techtree"

    for source in sorted(config.TECHTREE_ROOT.iterdir(), key=lambda item: item.name.casefold()):
        if source.name.casefold() in {"original", "modified"}:
            continue
        target = techtree_destination / source.name
        if source.is_dir():
            installed += _copy_tree(source, target, suffixes=xml_suffixes)
        elif source.is_file() and (
            xml_suffixes is None or source.suffix.casefold() in xml_suffixes
        ):
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            installed += 1

    for folder in ("gui", "scripts"):
        source = hook_root / folder
        if source.is_dir():
            installed += _copy_tree(source, destination / folder, suffixes=xml_suffixes)

    if not xml_only:
        mods_destination = destination / "scripts" / "client" / "gui" / "mods"
        for source in sorted(hook_root.glob("mod_*"), key=lambda item: item.name.casefold()):
            if source.is_file() and source.suffix.casefold() in {".py", ".pyc"}:
                mods_destination.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, mods_destination / source.name)
                installed += 1

    return installed


def _validate_technical_ids(converted_dir: Path, model_ids: list[str]) -> None:
    seen: dict[str, str] = {}
    for model_id in model_ids:
        archive_path = converted_dir / f"{model_id}.zip"
        if not archive_path.is_file():
            continue
        with zipfile.ZipFile(archive_path, "r") as archive:
            technical_id = _technical_identity(archive, model_id)
        key = technical_id.casefold()
        previous = seen.get(key)
        if previous is not None and previous.casefold() != model_id.casefold():
            raise ValueError(
                f"Technical ID {technical_id!r} is assigned to both "
                f"{previous!r} and {model_id!r}"
            )
        seen[key] = model_id


def _remove_path(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


def _replace_directory(source: Path, destination: Path) -> None:
    """Replace a directory on the same volume and restore the old one on failure."""
    backup = destination.with_name(
        f".{destination.name}.backup-{os.getpid()}"
    )
    _remove_path(backup)
    had_destination = destination.exists() or destination.is_symlink()
    if had_destination:
        os.replace(destination, backup)
    try:
        os.replace(source, destination)
    except Exception:
        if had_destination and backup.exists() and not destination.exists():
            os.replace(backup, destination)
        raise
    else:
        _remove_path(backup)


def _assign_internal_ids(staging: Path, internal_ids: dict[str, int]) -> int:
    """Write the selected 0..255 nation-table ID into each staged vehicle list entry."""
    lists_dir = staging / "_lists"
    if not internal_ids:
        return 0
    if not lists_dir.is_dir():
        raise ValueError("No vehicle list fragments were generated for internal ID assignment")
    assigned_keys = set()
    assigned = 0
    for fragment in sorted(lists_dir.glob("*.xml"), key=lambda item: item.name.casefold()):
        key = fragment.stem.casefold()
        numeric_id = internal_ids.get(key)
        if numeric_id is None:
            continue
        assigned_keys.add(key)
        numeric_id = int(numeric_id)
        if not 0 <= numeric_id <= 255:
            raise ValueError(f"{fragment.stem}: internal ID must be between 0 and 255")
        root = ET.fromstring(fragment.read_bytes())
        entries = [child for child in list(root) if isinstance(child.tag, str)]
        if len(entries) != 1:
            raise ValueError(
                f"{fragment.name}: expected one vehicle entry, found {len(entries)}"
            )
        entry = entries[0]
        id_node = next(
            (child for child in list(entry)
             if child.tag.rsplit("}", 1)[-1].casefold() == "id"),
            None,
        )
        if id_node is None:
            id_node = ET.SubElement(entry, "id")
        id_node.text = str(numeric_id)
        ET.indent(root, space="  ")
        fragment.write_bytes(
            ET.tostring(root, encoding="utf-8", xml_declaration=True)
        )
        assigned += 1
    missing = sorted(set(internal_ids) - assigned_keys)
    if missing:
        raise ValueError(
            "Не найдены list.xml для назначенных машин: " + ", ".join(missing)
        )
    return assigned


def _copy_prepared_lists(source_dir: Path | None, destination: Path) -> int:
    if source_dir is None or not source_dir.is_dir():
        return 0
    copied = 0
    for source in sorted(source_dir.glob("*/list.xml"), key=lambda item: item.as_posix().casefold()):
        nation = source.parent.name
        target = destination / "scripts" / "item_defs" / "vehicles" / nation / "list.xml"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        copied += 1
    print(f"[PREPARED LISTS] copied {copied} national list.xml files")
    return copied


def pack_all(
    converted_dir: Path | None = None,
    res_mods_version: Path | None = None,
    extracted_dir: Path | None = None,
    input_csv: Path | None = None,
    clean_res_mods_root: bool = False,
    internal_ids: dict[str, int] | None = None,
    check_sha: bool = True,
    prepared_lists_dir: Path | None = None,
    xml_only: bool = False,
    old_packages_dir: Path | None = None,
) -> int:
    """Pack resources by replacing only the selected res_mods version folder.

    The legacy clean_res_mods_root and old_packages_dir options are retained
    for call compatibility but ignored. The old client is never read, and the
    parent res_mods folder and sibling versions are never cleared.
    """
    converted_dir = Path(converted_dir or config.CONVERTED_DIR)
    res_mods_version = Path(res_mods_version or config.LEGACY_RES_MODS_VERSION)
    extracted_dir = Path(extracted_dir or config.EXTRACTED_DIR)
    input_csv = Path(input_csv or config.INPUT_CSV)
    print("[PACK][ENGINE] Подготовка упаковщика")
    print(f"[PACK][ENGINE][PATH] selected CSV: {input_csv}")
    print(f"[PACK][ENGINE][PATH] converted archives: {converted_dir}")
    print(f"[PACK][ENGINE][PATH] Extracted source: {extracted_dir}")
    print(f"[PACK][ENGINE][PATH] target res_mods: {res_mods_version}")
    print(
        f"[PACK][ENGINE][OPTIONS] mode={'xml-only' if xml_only else 'full'}, "
        f"clean_scope={'none' if xml_only else 'version-directory-only'}, check_sha={check_sha}"
    )
    if clean_res_mods_root:
        print(
            "[PACK][ENGINE][WARN] clean_res_mods_root is deprecated and ignored; "
            "only the selected version directory will be cleared"
        )
    model_ids = models.read_model_ids(input_csv)
    print(f"[PACK][ENGINE][INPUT] найдено ID для упаковки: {len(model_ids)}")
    if not model_ids:
        raise ValueError(f"No valid vehicle IDs in {input_csv}")

    if not converted_dir.is_dir():
        raise FileNotFoundError(f"Converted directory not found: {converted_dir}")
    if not extracted_dir.is_dir():
        raise FileNotFoundError(f"Extracted directory not found: {extracted_dir}")
    tree_files = _selected_techtree_files()
    print(f"[PACK][ENGINE][INPUT] файлов дерева для установки: {len(tree_files)}")
    _validate_technical_ids(converted_dir, model_ids)
    print("[PACK][ENGINE][VALIDATION] technical IDs проверены")

    res_mods_root = res_mods_version.parent
    if res_mods_root.name.casefold() != "res_mods":
        raise ValueError(
            "res_mods_version must be a direct child of the res_mods directory; "
            "the parent directory is never a cleanup target"
        )
    install_root = res_mods_version
    print(f"[PACK][ENGINE][DESTINATION] папка версии: {install_root}")

    pack_work_dir = config.OUTPUT_DIR / "PackWork"
    print(f"[PACK][ENGINE][WORK] очищаю рабочую папку: {pack_work_dir}")
    _clear_directory(pack_work_dir)
    staging = pack_work_dir / "legacy_layout"
    staging.mkdir(parents=True, exist_ok=True)
    try:
        print(f"[PACK][ENGINE][ASSEMBLE] собираю ресурсы из {len(model_ids)} архивов")
        count = _assemble_converted(
            converted_dir, staging, model_ids,
            check_sha=check_sha, xml_only=xml_only,
        )
        print(f"[PACK][ENGINE][ASSEMBLE][DONE] собрано машин: {count}")
        assigned_internal_ids = _assign_internal_ids(staging, internal_ids or {})
        print(
            f"[PACK][ENGINE][IDS] назначено внутренних ID: {assigned_internal_ids}; "
            f"передано ID: {len(internal_ids or {})}"
        )
        if not count:
            raise ValueError("No converted vehicles were found to pack")

        # Full mode replaces the selected version directory. XML-only mode
        # merges XML files in place and preserves installed model binaries.
        if xml_only:
            print(f"[PACK][ENGINE][XML ONLY] сохраняю установленные ресурсы: {install_root}")
            res_mods_version.mkdir(parents=True, exist_ok=True)
        else:
            print(f"[PACK][ENGINE][CLEAN] очищаю только папку версии: {install_root}")
            _clear_directory(install_root)
            res_mods_version.mkdir(parents=True, exist_ok=True)
        print(f"[PACK][ENGINE][HOOKS] установка hook-файлов: {res_mods_version}")
        hook_count = (
            install_hook_files(res_mods_version, xml_only=True)
            if xml_only else install_hook_files(res_mods_version)
        )
        print(f"[PACK][ENGINE][HOOKS][DONE] установлено файлов: {hook_count}")
        prepared_count = _copy_prepared_lists(prepared_lists_dir, res_mods_version)
        print(f"[PACK][ENGINE][LISTS][DONE] установлено национальных list.xml файлов: {prepared_count}")
        print("[PACK][ENGINE][RUN] передаю ресурсы в pack_engine")
        result = pack_engine.run(
            output_dir=staging,
            res_mods_version=res_mods_version,
            extracted_dir=extracted_dir,
            xml_only=xml_only,
        )
        print(f"[PACK][ENGINE][DONE] pack_engine result={result}")
        print(f"[PACK][ENGINE][DESTINATION] готовые файлы: {res_mods_version}")
        return result
    finally:
        print(f"[PACK][ENGINE][CLEAN] удаляю рабочую папку PackWork: {pack_work_dir}")
        _remove_path(pack_work_dir)
