# -*- coding: utf-8 -*-
"""Build a clean USSR conversion and, on Windows, restore/merge the 0.9.22 baseline.

Collision resources follow the normal converter pipeline:
run_legacy_convert -> model_converter -> collision_builder.

Normal operation reads resources directly from --new-client/res/packages and
writes converted resources to the neighbouring output/ directory. The explicit
fixture mode is reserved for CI and never performs a game installation.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
import zipfile
from collections import Counter
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from modules import config
from modules import model_converter
from modules import xml_converter
from modules import conversion_engine as run_legacy_convert

XML_SOURCE_ROOT = ROOT / "tests" / "fixtures" / "xml_demo" / "new" / "scripts.pkg"
MODEL_ARCHIVES_DIR = ROOT / "tests" / "fixtures" / "model_examples" / "all_ussr_actual_new"
INPUT_CSV = ROOT / "Input.csv"
OUTPUT_DIR = ROOT / "Output" / "Converted"
CONVERSION_REPORT_PATH = config.LOG_DIR / "clean-install-conversion.json"
DEFAULT_REPORT_PATH = config.LOG_DIR / "ussr-conversion-report.log"

OLD_CLIENT_DIR = config.LEGACY_CLIENT_PATH
RES_MODS_VERSION = config.LEGACY_RES_MODS_VERSION
VEHICLE_XML_REL = PurePosixPath("scripts", "item_defs", "vehicles", "ussr")


def _local_name(tag: object) -> str:
    value = str(tag)
    return value.rsplit("}", 1)[-1].rsplit(":", 1)[-1]


def _parse_readable_xml(payload: bytes, description: str) -> ET.Element:
    try:
        readable, _representation = xml_converter.unpack_xml_with_namespace_recovery(payload)
        return ET.fromstring(readable)
    except Exception as exc:
        raise ValueError(f"{description}: не удалось распаковать/прочитать XML: {exc}") from exc


def _model_archive_index(model_archive_dir: Path) -> dict[str, Path]:
    """Index model archives by their vehicle ID without opening unrelated ZIPs."""
    result = {}
    for path in model_archive_dir.glob("*.zip"):
        if not path.is_file():
            continue
        model_id = model_converter.canonical_vehicle_id(path.stem)
        if model_id is not None:
            result.setdefault(model_id.casefold(), path)
    return result


def discover_requested_models(
    input_csv_path: Path,
    packages_dir: Path,
) -> tuple[list[str], list[str]]:
    """Read the input.csv allowlist and check it against the selected package directory."""
    requested_ids = model_converter.read_model_ids(input_csv_path)
    if not requested_ids:
        raise ValueError(f"В {input_csv_path} нет ни одной корректной машины для конвертации.")
    if not packages_dir.is_dir():
        raise FileNotFoundError(f"Не найдена папка игровых пакетов: {packages_dir}")

    groups = model_converter.load_groups_from_packages(
        packages_dir,
        {model_id.casefold() for model_id in requested_ids},
    )
    available = {
        group["model_id"].casefold()
        for group in groups.values()
        if group.get("resources")
    }
    missing = [
        model_id for model_id in requested_ids
        if model_id.casefold() not in available
    ]
    return requested_ids, missing



def requested_models_without_archives(model_ids: list[str], model_archive_dir: Path) -> list[str]:
    available = _model_archive_index(model_archive_dir)
    return [
        model_id for model_id in model_ids
        if model_id.casefold() not in available
    ]


def make_source_scripts_package(work_dir: Path, source_root: Path = XML_SOURCE_ROOT) -> Path:
    """Pack the supplied unpacked scripts.pkg tree for the normal converter pipeline."""
    if not source_root.is_dir():
        raise FileNotFoundError(f"Не найдена папка исходных XML: {source_root}")
    work_dir.mkdir(parents=True, exist_ok=True)
    destination = work_dir / "scripts.pkg"
    count = 0
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(source_root.rglob("*"), key=lambda item: item.as_posix().casefold()):
            if path.is_file():
                archive.write(path, path.relative_to(source_root).as_posix())
                count += 1
    if not count:
        raise ValueError(f"В папке исходных XML пусто: {source_root}")
    return destination


def build_source_package_list(work_dir: Path, model_ids: list[str]) -> list[Path]:
    """Pass only model ZIPs explicitly named in input.csv to the converter."""
    scripts_package = make_source_scripts_package(work_dir, XML_SOURCE_ROOT)
    available = _model_archive_index(MODEL_ARCHIVES_DIR)
    model_packages = [
        available[model_id.casefold()]
        for model_id in model_ids
        if model_id.casefold() in available
    ]
    if not model_packages:
        raise FileNotFoundError(
            "Не найдены ZIP для машин из input.csv: "
            + ", ".join(model_ids)
        )
    return [*model_packages, scripts_package]


def _clear_output_directory(output_dir: Path) -> None:
    """Remove stale conversion output before every clean conversion."""
    if output_dir.is_symlink() or output_dir.is_file():
        output_dir.unlink()
    elif output_dir.exists():
        shutil.rmtree(output_dir)


def _run_conversion(
    packages_dir: Path,
    model_ids: list[str],
    extracted_res_root: Path,
    package_files: list[Path] | None = None,
    external_packages: list[Path] | None = None,
) -> tuple[int, dict]:
    """Run conversion into the stable, script-adjacent output directory."""
    _clear_output_directory(OUTPUT_DIR)
    CONVERSION_REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONVERSION_REPORT_PATH.unlink(missing_ok=True)

    kwargs = {
        "packages_dir": packages_dir,
        "model_ids": model_ids,
        "output_dir": OUTPUT_DIR,
        "extracted_res_root": extracted_res_root,
        "report_path": CONVERSION_REPORT_PATH,
    }
    if package_files is not None:
        kwargs["package_files"] = package_files
    if external_packages:
        kwargs["external_packages"] = external_packages

    previous_new_client = run_legacy_convert.NEW_CLIENT_DIR
    run_legacy_convert.NEW_CLIENT_DIR = extracted_res_root.parent
    try:
        result = run_legacy_convert.main(**kwargs)
    finally:
        run_legacy_convert.NEW_CLIENT_DIR = previous_new_client

    conversion_report = (
        json.loads(CONVERSION_REPORT_PATH.read_text(encoding="utf-8"))
        if CONVERSION_REPORT_PATH.is_file()
        else {"summary": {}, "vehicles": []}
    )
    return result, conversion_report


def convert_from_installed_packages(
    new_client_dir: Path,
    model_ids: list[str],
) -> tuple[int, dict]:
    """Convert from the real client's res/packages directory, never model ZIP examples."""
    packages_dir = new_client_dir / "res" / "packages"
    if not packages_dir.is_dir():
        raise FileNotFoundError(f"Не найдена папка пакетов нового клиента: {packages_dir}")
    return _run_conversion(
        packages_dir=packages_dir,
        model_ids=model_ids,
        extracted_res_root=new_client_dir / "res",
    )


def _vehicle_root_for(output_dir: Path, model_id: str) -> tuple[Path, PurePosixPath]:
    vehicles_dir = output_dir / "vehicles"
    candidates = sorted(
        (path for path in vehicles_dir.glob(f"*/{model_id}") if path.is_dir()),
        key=lambda path: path.as_posix().casefold(),
    )
    if len(candidates) != 1:
        raise FileNotFoundError(
            f"{model_id}: ожидалась одна папка vehicles/<nation>/<ID>, найдено {len(candidates)}"
        )
    relative = candidates[0].relative_to(output_dir)
    return candidates[0], PurePosixPath("vehicles", *relative.parts[1:])


def audit_collision_outputs(output_dir: Path, model_ids: list[str]) -> tuple[int, list[str]]:
    """Validate own collision chains and explicit links to other selected vehicles."""
    errors = []
    vehicle_roots = {}
    allowed_roots = {}

    for model_id in model_ids:
        try:
            vehicle_root, canonical_root = _vehicle_root_for(output_dir, model_id)
            vehicle_roots[model_id] = (vehicle_root, canonical_root)
            allowed_roots[canonical_root.as_posix().casefold()] = (vehicle_root, canonical_root)
        except Exception as exc:
            errors.append(f"{model_id}: {type(exc).__name__}: {exc}")

    checked = 0
    visited_roots = set()
    for model_id in model_ids:
        if model_id not in vehicle_roots:
            continue
        config_path = output_dir / VEHICLE_XML_REL.as_posix() / f"{model_id}.xml"
        if not config_path.is_file():
            errors.append(f"{model_id}: converted vehicle XML is missing: {config_path}")
            continue

        vehicle_root, canonical_root = vehicle_roots[model_id]
        references, reference_errors = model_converter.validate_collision_model_client_references(
            config_path.read_bytes(),
            vehicle_root,
            canonical_root,
            require_local=True,
            allowed_vehicle_roots=allowed_roots,
        )
        errors.extend(f"{model_id}: {detail}" for detail in reference_errors)
        if not references or not any(record.get("status") == "ok" for record in references):
            errors.append(f"{model_id}: no valid collisionModelClient reference resolves to a selected vehicle output")

    for model_id, (vehicle_root, canonical_root) in vehicle_roots.items():
        root_key = canonical_root.as_posix().casefold()
        if root_key in visited_roots:
            continue
        visited_roots.add(root_key)
        collision_model_paths = sorted(
            (
                path for path in vehicle_root.rglob("*.model")
                if "collision_client" in {part.casefold() for part in path.parts}
            ),
            key=lambda path: path.as_posix().casefold(),
        )
        for model_path in collision_model_paths:
            relative_model = model_path.relative_to(vehicle_root)
            try:
                model_converter.validate_collision_model_resource_chain(
                    model_path.read_bytes(), vehicle_root, canonical_root
                )
                checked += 1
            except Exception as exc:
                errors.append(
                    f"{model_id}/{relative_model.as_posix()}: "
                    f"{type(exc).__name__}: {exc}"
                )

    if checked == 0:
        errors.append("No generated collision_client .model files were structurally validated")
    return checked, errors


def _normal_member_name(value: str) -> str:
    parts = [part for part in value.replace("\\", "/").split("/") if part not in ("", ".")]
    if parts and parts[0].casefold() == "res":
        parts = parts[1:]
    return "/".join(parts)


def read_original_ussr_baseline(scripts_pkg: Path) -> tuple[bytes, dict[str, bytes]]:
    """Read the actual original scripts.pkg list.xml and every USSR component XML."""
    if not scripts_pkg.is_file():
        raise FileNotFoundError(f"Не найден оригинальный scripts.pkg: {scripts_pkg}")
    expected_list = "scripts/item_defs/vehicles/ussr/list.xml"
    expected_components = "scripts/item_defs/vehicles/ussr/components/"
    raw_list = None
    raw_components: dict[str, bytes] = {}
    with zipfile.ZipFile(scripts_pkg, "r") as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            member = _normal_member_name(info.filename)
            if member.casefold() == expected_list:
                raw_list = archive.read(info)
            elif member.casefold().startswith(expected_components) and "/" not in member[len(expected_components):]:
                name = PurePosixPath(member).name
                if PurePosixPath(name).suffix.casefold() == ".xml":
                    raw_components[name] = archive.read(info)
    if raw_list is None:
        raise FileNotFoundError(f"В {scripts_pkg} нет {expected_list}")
    if not raw_components:
        raise FileNotFoundError(f"В {scripts_pkg} нет XML в {expected_components}")

    readable_list = xml_converter.unpack_xml_with_namespace_recovery(raw_list)[0]
    ET.fromstring(readable_list)
    readable_components = {}
    for name, payload in raw_components.items():
        readable = xml_converter.unpack_xml_with_namespace_recovery(payload)[0]
        ET.fromstring(readable)
        readable_components[name] = readable
    return readable_list, readable_components


def _direct_entry_names(root: ET.Element) -> set[str]:
    return {
        _local_name(child.tag).casefold()
        for child in list(root)
        if isinstance(child.tag, str)
    }


def _catalogue_key_names(root: ET.Element) -> set[str]:
    result = set()
    for section_name in ("ids", "shared"):
        section = root.find(section_name)
        if section is not None:
            result.update(
                f"{section_name}/{_local_name(child.tag).casefold()}"
                for child in list(section)
                if isinstance(child.tag, str)
            )
    for child in list(root):
        if isinstance(child.tag, str) and _local_name(child.tag).casefold() not in {"ids", "shared"}:
            result.add("root/" + _local_name(child.tag).casefold())
    return result


def _duplicate_list_ids(root: ET.Element) -> list[str]:
    values = []
    for entry in list(root):
        if not isinstance(entry.tag, str):
            continue
        identifier = (entry.findtext("id") or "").strip()
        if identifier:
            values.append(identifier)
    return sorted((value for value, count in Counter(values).items() if count > 1), key=str.casefold)


def _tree_digest(root: Path) -> str:
    digest = hashlib.sha256()
    if not root.exists():
        return digest.hexdigest()
    for path in sorted((p for p in root.rglob("*") if p.is_file()), key=lambda p: p.as_posix().casefold()):
        digest.update(path.relative_to(root).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def validate_merged_component_keys(output_dir: Path, target_components: Path) -> list[str]:
    errors = []
    ids_only = {"chassis", "turrets"}
    from modules.pack_engine import CATEGORY_FILES
    for category_dir in sorted(output_dir.glob("_*"), key=lambda p: p.name.casefold()):
        if not category_dir.is_dir() or category_dir.name.casefold() == "_lists":
            continue
        category = category_dir.name[1:].casefold()
        if category not in CATEGORY_FILES:
            continue
        destination = target_components / CATEGORY_FILES[category]
        if not destination.is_file():
            errors.append(f"{category}: installed component catalogue is missing: {destination.name}")
            continue
        try:
            target_root = ET.fromstring(destination.read_bytes())
        except ET.ParseError as exc:
            errors.append(f"{destination.name}: cannot parse installed catalogue: {exc}")
            continue
        if category in ids_only:
            parent = target_root.find("ids")
        elif category == "shells":
            parent = target_root
        else:
            parent = target_root.find("shared")
        if parent is None:
            errors.append(f"{destination.name}: required key section is missing")
            continue
        for fragment in sorted(category_dir.glob("*.xml"), key=lambda p: p.name.casefold()):
            try:
                fragment_root = ET.fromstring(fragment.read_bytes())
            except ET.ParseError as exc:
                errors.append(f"{fragment.name}: component fragment cannot be parsed: {exc}")
                continue
            for node in list(fragment_root):
                if isinstance(node.tag, str) and parent.find(node.tag) is None:
                    errors.append(f"{destination.name}: converted component key {node.tag} was not installed")
    return errors


def install_clean_ussr_baseline(
    output_dir: Path,
    selected_ids: list[str],
    old_client_dir: Path,
    res_mods_version: Path,
) -> dict:
    """Replace only vehicle assets and USSR list/components, then run normal merge."""
    scripts_pkg = old_client_dir / "res" / "packages" / "scripts.pkg"
    old_packages_dir = old_client_dir / "res" / "packages"
    baseline_list, baseline_components = read_original_ussr_baseline(scripts_pkg)

    version_root = res_mods_version
    target_vehicles = version_root / "vehicles"
    target_ussr = version_root / "scripts" / "item_defs" / "vehicles" / "ussr"
    target_components = target_ussr / "components"
    target_list = target_ussr / "list.xml"
    techtree_dir = version_root / "gui" / "flash" / "techtree"
    before_techtree = _tree_digest(techtree_dir)

    if not old_packages_dir.is_dir():
        raise FileNotFoundError(f"Не найдена папка оригинальных пакетов: {old_packages_dir}")
    version_root.mkdir(parents=True, exist_ok=True)
    target_ussr.mkdir(parents=True, exist_ok=True)

    # These are the only paths the clean phase removes. The neighbouring
    # gui/flash/techtree directory and other nations are not touched.
    if target_vehicles.exists():
        shutil.rmtree(target_vehicles)
    if target_components.exists():
        shutil.rmtree(target_components)
    target_components.mkdir(parents=True, exist_ok=True)
    if target_list.exists():
        target_list.unlink()

    target_list.write_bytes(baseline_list)
    for name, payload in baseline_components.items():
        (target_components / name).write_bytes(payload)

    from modules import pack_engine as merge_files
    previous_settings = {
        "OLD_CLIENT_DIR": merge_files.OLD_CLIENT_DIR,
        "OLD_PACKAGES_DIR": merge_files.OLD_PACKAGES_DIR,
        "RES_MODS_VERSION": merge_files.RES_MODS_VERSION,
        "OUTPUT_DIR": merge_files.OUTPUT_DIR,
    }
    try:
        merge_files.OLD_CLIENT_DIR = old_client_dir
        merge_files.OLD_PACKAGES_DIR = old_packages_dir
        merge_files.RES_MODS_VERSION = version_root
        merge_files.OUTPUT_DIR = output_dir
        merge_result = merge_files.run()
    finally:
        for setting, value in previous_settings.items():
            setattr(merge_files, setting, value)
    if merge_result != 0:
        raise RuntimeError(f"merge_files.run() завершился с кодом {merge_result}")

    if _tree_digest(techtree_dir) != before_techtree:
        raise RuntimeError("В процессе clean install изменились файлы gui/flash/techtree")

    installed_root = ET.fromstring(target_list.read_bytes())
    original_root = ET.fromstring(baseline_list)
    missing_original_entries = sorted(_direct_entry_names(original_root) - _direct_entry_names(installed_root))
    if missing_original_entries:
        raise RuntimeError("После merge потеряны оригинальные записи list.xml: " + ", ".join(missing_original_entries))
    duplicate_ids = _duplicate_list_ids(installed_root)
    if duplicate_ids:
        raise RuntimeError("В установленном USSR list.xml повторяются numeric id: " + ", ".join(duplicate_ids))
    missing_new_entries = sorted(
        (model_id for model_id in selected_ids if model_id.casefold() not in _direct_entry_names(installed_root)),
        key=str.casefold,
    )
    if missing_new_entries:
        raise RuntimeError("Новые машины не попали в USSR list.xml: " + ", ".join(missing_new_entries))

    component_errors = []
    for name, original_payload in baseline_components.items():
        destination = target_components / name
        if not destination.is_file():
            component_errors.append(f"потерян оригинальный каталог компонентов {name}")
            continue
        original_root = ET.fromstring(original_payload)
        installed_root = ET.fromstring(destination.read_bytes())
        missing_keys = sorted(_catalogue_key_names(original_root) - _catalogue_key_names(installed_root))
        if missing_keys:
            component_errors.append(f"{name}: потеряны оригинальные ключи {', '.join(missing_keys)}")
    component_errors.extend(validate_merged_component_keys(output_dir, target_components))
    if component_errors:
        raise RuntimeError("Ошибка проверки компонентов: " + "; ".join(component_errors))

    collision_count, collision_errors = audit_collision_outputs(version_root, selected_ids)
    if collision_errors:
        raise RuntimeError("После установки найдены ошибки collision: " + "; ".join(collision_errors))
    installed_collision_resources = []
    collision_extensions = {".model", ".visual_processed", ".primitives_processed"}
    for model_id in selected_ids:
        candidates = sorted(
            (path for path in target_vehicles.glob(f"*/{model_id}") if path.is_dir()),
            key=lambda path: path.as_posix().casefold(),
        )
        for vehicle_root in candidates:
            for path in vehicle_root.rglob("*"):
                if (
                    path.is_file()
                    and path.suffix.casefold() in collision_extensions
                    and "collision_client" in {part.casefold() for part in path.parts}
                ):
                    installed_collision_resources.append(
                        path.relative_to(version_root).as_posix()
                    )

    installed_collision_resources.sort(key=str.casefold)
    return {
        "cleaned_vehicle_dir": str(target_vehicles),
        "restored_list": str(target_list),
        "restored_component_catalogues": sorted(baseline_components),
        "installed_list_entries": len(_direct_entry_names(installed_root)),
        "installed_collision_models_validated": collision_count,
        "installed_collision_resources": installed_collision_resources,
        "tech_tree_unchanged": True,
    }


def record_external_dependency_warning(report: dict, missing_external: int) -> None:
    if missing_external <= 0:
        return
    report.setdefault("warnings", []).append(
        f"Не найдены внешние DDS/track ресурсы: {missing_external}; "
        "проверь путь --new-client и наличие соответствующих .pkg. "
        "Отсутствие этих дополнительных ресурсов не отменяет установку "
        "проверенных vehicle/collision ресурсов."
    )


def write_report(report_path: Path, report: dict) -> None:
    """Write JSON reports for CI and readable .log reports for normal local runs."""
    report_path.parent.mkdir(parents=True, exist_ok=True)
    json_report = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    if report_path.suffix.casefold() != ".log":
        report_path.write_text(json_report, encoding="utf-8")
        return

    installation = report.get("installation", {})
    lines = [
        "USSR clean-install report",
        f"Source packages: {report.get('source_packages_dir', '<unknown>')}",
        f"Selected vehicles ({report.get('selected_vehicles', 0)}): {', '.join(report.get('selected_model_ids', []))}",
        f"Converted vehicles: {report.get('converted_vehicles', 0)}",
        f"Failed vehicles: {report.get('failed_vehicles', 0)}",
        f"Collision models validated: {report.get('collision_models_validated', 0)}",
        f"Installation: {installation.get('status', 'unknown')}",
    ]
    if installation.get("reason"):
        lines.append(f"Installation reason: {installation['reason']}")
    for resource in installation.get("installed_collision_resources", []):
        lines.append(f"INSTALLED_COLLISION_RESOURCE {resource}")
    for warning in report.get("warnings", []):
        lines.append(f"WARNING: {warning}")
    for error in report.get("errors", []):
        lines.append(f"ERROR: {error}")
    lines.extend(["", "Full report (JSON):", json_report])
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validate-only", action="store_true", help="конвертировать и проверить исходники, не изменяя клиент")
    parser.add_argument("--fixture-source", action="store_true", help="только для CI: использовать ZIP/XML-примеры из репозитория вместо клиента")
    parser.add_argument("--old-client", type=Path, default=OLD_CLIENT_DIR, help="путь к оригинальному клиенту 0.9.22")
    parser.add_argument("--new-client", type=Path, default=run_legacy_convert.NEW_CLIENT_DIR, help="путь к новому клиенту")
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT_PATH, help="куда записать отчёт (по умолчанию errors/ussr-conversion-report.log)")
    args = parser.parse_args()

    if args.fixture_source and not args.validate_only:
        raise SystemExit("--fixture-source разрешён только вместе с --validate-only")

    source_packages_dir = (
        MODEL_ARCHIVES_DIR if args.fixture_source
        else args.new_client / "res" / "packages"
    )
    if not source_packages_dir.is_dir():
        raise SystemExit(f"Не найдена папка исходных пакетов: {source_packages_dir}")
    if args.fixture_source and not XML_SOURCE_ROOT.is_dir():
        raise SystemExit(f"Не найдены тестовые XML: {XML_SOURCE_ROOT}")

    selected_ids, missing_requested = discover_requested_models(
        INPUT_CSV,
        source_packages_dir,
    )

    report = {
        "source_packages_dir": str(source_packages_dir),
        "source_xml": str(XML_SOURCE_ROOT) if args.fixture_source else None,
        "selected_vehicles": len(selected_ids),
        "selected_model_ids": selected_ids,
        "missing_requested_models": missing_requested,
        "source_packages_indexed": 0,
        "converted_vehicles": 0,
        "failed_vehicles": 0,
        "collision_models_validated": 0,
        "warnings": [],
        "errors": [],
    }
    if missing_requested:
        report["warnings"].append(
            "Для машин из input.csv не найдены исходные ресурсы в выбранных пакетах: "
            + ", ".join(missing_requested)
        )
        if not args.validate_only:
            report["errors"].append(
                "Установка запрещена: отсутствуют ресурсы для машин "
                + ", ".join(missing_requested)
            )

    if args.fixture_source:
        with tempfile.TemporaryDirectory(prefix="wot-ussr-clean-fixture-") as temp_name:
            packages = build_source_package_list(Path(temp_name), selected_ids)
            new_packages_dir = args.new_client / "res" / "packages"
            external_packages = sorted(
                (
                    path for path in new_packages_dir.rglob("*.pkg")
                    if path.is_file()
                ),
                key=lambda path: path.as_posix().casefold(),
            ) if new_packages_dir.is_dir() else []
            convert_result, conversion_report = _run_conversion(
                packages_dir=MODEL_ARCHIVES_DIR,
                model_ids=selected_ids,
                extracted_res_root=XML_SOURCE_ROOT.parent,
                package_files=packages,
                external_packages=external_packages,
            )
    else:
        convert_result, conversion_report = convert_from_installed_packages(
            args.new_client,
            selected_ids,
        )
    failed_ids = [
        item.get("model_id", "<unknown>")
        for item in conversion_report.get("vehicles", [])
        if item.get("status") == "failed"
    ]
    report["converted_vehicles"] = sum(
        item.get("status") in {"complete", "partial"}
        for item in conversion_report.get("vehicles", [])
    )
    report["failed_vehicles"] = len(failed_ids)
    if convert_result != 0:
        report["errors"].append(f"run_legacy_convert.main завершился с кодом {convert_result}")
    if failed_ids:
        report["errors"].append("Не конвертированы машины: " + ", ".join(failed_ids))
    if report["converted_vehicles"] != len(selected_ids):
        report["errors"].append(
            f"Ожидалось {len(selected_ids)} машин, сконвертировано {report['converted_vehicles']}"
        )
    output_dir = OUTPUT_DIR
    collision_count, collision_errors = audit_collision_outputs(output_dir, selected_ids)
    report["collision_models_validated"] = collision_count
    report["errors"].extend(collision_errors)
    if collision_count == 0:
        report["errors"].append("Не найдено ни одной проверенной collision-модели")
    report["conversion_summary"] = conversion_report.get("summary", {})
    report["source_packages_indexed"] = sum(
        1 for path in source_packages_dir.rglob("*")
        if path.is_file() and path.suffix.casefold() in {".pkg", ".zip"}
    )
    missing_external = int(
        report["conversion_summary"].get("external_dependencies_missing", 0)
    )
    record_external_dependency_warning(report, missing_external)

    if args.validate_only:
        report["installation"] = {
            "status": "not_run",
            "reason": "--validate-only checks conversion output but does not modify res_mods",
        }
    elif report["errors"]:
        report["installation"] = {
            "status": "skipped",
            "reason": "conversion or collision validation reported errors",
        }
    else:
        try:
            install_result = install_clean_ussr_baseline(
                output_dir,
                selected_ids,
                old_client_dir=args.old_client,
                res_mods_version=args.old_client / "res_mods" / "0.9.22.0.1",
            )
            report["installation"] = {"status": "installed", **install_result}
        except Exception as exc:
            detail = f"{type(exc).__name__}: {exc}"
            report["errors"].append("Установка в res_mods не завершена: " + detail)
            report["installation"] = {"status": "failed", "error": detail}

    if args.report is not None:
        write_report(args.report, report)
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 1 if report["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
