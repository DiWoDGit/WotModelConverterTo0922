# -*- coding: utf-8 -*-
"""Validate conversion from Extracted and install the generated USSR res_mods output.

The new-client package archives are read only by the extraction stage. The
converter consumes only Output/Extracted. The old-client path is used only as
the destination for res_mods/0.9.22.0.1; no old packages are read.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from modules import config
from modules import conversion as run_conversion
from modules import extractor as run_extractor
from modules import model_converter

XML_SOURCE_ROOT = ROOT / "tests" / "fixtures" / "xml_demo" / "new" / "scripts.pkg"
MODEL_ARCHIVES_DIR = ROOT / "tests" / "fixtures" / "model_examples" / "all_ussr_actual_new"
INPUT_CSV = config.INPUT_CSV
EXTRACTED_DIR = config.EXTRACTED_DIR
OUTPUT_DIR = config.CONVERTED_DIR
CONVERSION_REPORT_PATH = config.LOG_DIR / "clean-install-conversion.json"
DEFAULT_REPORT_PATH = config.LOG_DIR / "ussr-conversion-report.log"

# This directory is an installation target only, never a conversion input.
INSTALL_CLIENT_DIR = config.LEGACY_CLIENT_PATH
OLD_CLIENT_DIR = INSTALL_CLIENT_DIR
DEFAULT_NEW_CLIENT_DIR = config.RU_CLIENT_PATH


def _local_name(tag: object) -> str:
    value = str(tag)
    return value.rsplit("}", 1)[-1].rsplit(":", 1)[-1]


def _model_archive_index(model_archive_dir: Path) -> dict[str, Path]:
    """Index fixture model archives by their vehicle ID."""
    result = {}
    if not model_archive_dir.is_dir():
        return result
    for path in model_archive_dir.glob("*.zip"):
        if not path.is_file():
            continue
        model_id = model_converter.canonical_vehicle_id(path.stem)
        if model_id is not None:
            result.setdefault(model_id.casefold(), path)
    return result


def discover_requested_models(
    input_csv_path: Path,
    source_packages_dir: Path,
) -> tuple[list[str], list[str]]:
    """Read the explicit ID allowlist; source availability is checked by Extractor."""
    requested_ids = model_converter.read_model_ids(input_csv_path)
    if not requested_ids:
        raise ValueError(f"No valid vehicle IDs in {input_csv_path}")
    if not source_packages_dir.is_dir():
        raise FileNotFoundError(f"Source package directory not found: {source_packages_dir}")
    return requested_ids, []


def make_source_scripts_package(
    work_dir: Path,
    source_root: Path = XML_SOURCE_ROOT,
) -> Path:
    """Create the scripts source archive used by the fixture extraction pipeline."""
    if not source_root.is_dir():
        raise FileNotFoundError(f"Fixture XML source folder is missing: {source_root}")
    work_dir.mkdir(parents=True, exist_ok=True)
    destination = work_dir / "scripts.pkg"
    count = 0
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(source_root.rglob("*"), key=lambda item: item.as_posix().casefold()):
            if path.is_file():
                archive.write(path, path.relative_to(source_root).as_posix())
                count += 1
    if not count:
        raise ValueError(f"Fixture XML source folder is empty: {source_root}")
    return destination


def build_source_package_list(work_dir: Path, model_ids: list[str]) -> list[Path]:
    """Return only the selected new-format vehicle archives plus fixture XML."""
    scripts_package = make_source_scripts_package(work_dir, XML_SOURCE_ROOT)
    available = _model_archive_index(MODEL_ARCHIVES_DIR)
    model_packages = [
        available[model_id.casefold()]
        for model_id in model_ids
        if model_id.casefold() in available
    ]
    if len(model_packages) != len(model_ids):
        missing = [
            model_id for model_id in model_ids
            if model_id.casefold() not in available
        ]
        raise FileNotFoundError(
            "Fixture model archives are missing: " + ", ".join(missing)
        )
    return [*model_packages, scripts_package]


def _clear_output_directory(output_dir: Path) -> None:
    if output_dir.is_symlink() or output_dir.is_file():
        output_dir.unlink()
    elif output_dir.exists():
        shutil.rmtree(output_dir)


def _write_pipeline_inputs(work_dir: Path, model_ids: list[str]) -> tuple[Path, Path]:
    """Write transient extraction and conversion allowlists for this run."""
    extraction_csv = work_dir / "extract.csv"
    conversion_csv = work_dir / "input.csv"
    with extraction_csv.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("ID", "Client"))
        writer.writerows((model_id, "RU") for model_id in model_ids)
    with conversion_csv.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("ID",))
        writer.writerows((model_id,) for model_id in model_ids)
    return extraction_csv, conversion_csv


def convert_from_extracted(
    new_client_dir: Path,
    model_ids: list[str],
    extracted_dir: Path | None = None,
    converted_dir: Path | None = None,
) -> tuple[int, dict]:
    """Extract the new client first, then convert strictly from Extracted."""
    new_client_dir = Path(new_client_dir)
    packages_dir = new_client_dir / "res" / "packages"
    if not packages_dir.is_dir():
        raise FileNotFoundError(f"New-client packages directory not found: {packages_dir}")

    extracted_dir = Path(extracted_dir or EXTRACTED_DIR)
    converted_dir = Path(converted_dir or OUTPUT_DIR)
    _clear_output_directory(extracted_dir)
    _clear_output_directory(converted_dir)
    extracted_dir.mkdir(parents=True, exist_ok=True)
    converted_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="wot-extracted-source-") as work_name:
        extraction_csv, conversion_csv = _write_pipeline_inputs(
            Path(work_name), model_ids
        )

        extraction_summary = run_extractor.extract_all(
            extracted_dir=extracted_dir,
            client_paths={"RU": new_client_dir},
            priority="RU",
            input_csv=extraction_csv,
        )

        conversion_summary = run_conversion.convert_all(
            extracted_dir=extracted_dir,
            converted_dir=converted_dir,
            input_csv=conversion_csv,
            clean_output=True,
            force=True,
            workers=1,
        )

    partial_ids = {
        str(item.get("model_id", "")).casefold()
        for item in conversion_summary.get("partial", [])
    }
    vehicles = []
    for model_id in model_ids:
        archive_path = converted_dir / f"{model_id}.zip"
        if archive_path.is_file():
            status = "partial" if model_id.casefold() in partial_ids else "complete"
        else:
            status = "failed"
        vehicles.append({"model_id": model_id, "status": status})

    missing_ids = sorted({
        str(value) for value in extraction_summary.get("missing", [])
    }, key=str.casefold)
    extraction_errors = extraction_summary.get("errors", [])
    conversion_errors = conversion_summary.get("failed", [])
    failed = [item["model_id"] for item in vehicles if item["status"] == "failed"]
    result_code = 1 if missing_ids or extraction_errors or conversion_errors or failed else 0
    report = {
        "summary": {
            **conversion_summary,
            "extraction": extraction_summary,
            "missing_extracted_sources": missing_ids,
            "extraction_errors": extraction_errors,
        },
        "vehicles": vehicles,
    }
    CONVERSION_REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONVERSION_REPORT_PATH.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return result_code, report


def _vehicle_root_for(output_dir: Path, model_id: str) -> tuple[Path, PurePosixPath]:
    vehicles_dir = output_dir / "vehicles"
    candidates = sorted(
        (path for path in vehicles_dir.glob(f"*/{model_id}") if path.is_dir()),
        key=lambda path: path.as_posix().casefold(),
    )
    if len(candidates) != 1:
        raise FileNotFoundError(
            f"{model_id}: expected one vehicles/<nation>/<ID> folder, found {len(candidates)}"
        )
    relative = candidates[0].relative_to(output_dir)
    return candidates[0], PurePosixPath("vehicles", *relative.parts[1:])


def _vehicle_config_path(output_dir: Path, model_id: str) -> Path:
    root = output_dir / "scripts" / "item_defs" / "vehicles"
    matches = sorted(
        root.glob(f"*/{model_id}.xml"),
        key=lambda path: path.as_posix().casefold(),
    )
    if len(matches) != 1:
        raise FileNotFoundError(
            f"{model_id}: expected one Extracted-derived vehicle config, found {len(matches)}"
        )
    return matches[0]


def audit_collision_outputs(
    output_dir: Path, model_ids: list[str]
) -> tuple[int, list[str]]:
    """Validate only the collision resources generated for selected Extracted vehicles."""
    errors = []
    vehicle_roots = {}
    allowed_roots = {}

    for model_id in model_ids:
        try:
            vehicle_root, canonical_root = _vehicle_root_for(output_dir, model_id)
            vehicle_roots[model_id] = (vehicle_root, canonical_root)
            allowed_roots[canonical_root.as_posix().casefold()] = (
                vehicle_root, canonical_root
            )
        except Exception as exc:
            errors.append(f"{model_id}: {type(exc).__name__}: {exc}")

    checked = 0
    for model_id, (vehicle_root, canonical_root) in vehicle_roots.items():
        try:
            config_path = _vehicle_config_path(output_dir, model_id)
            references, reference_errors = model_converter.validate_collision_model_client_references(
                config_path.read_bytes(),
                vehicle_root,
                canonical_root,
                require_local=True,
                allowed_vehicle_roots=allowed_roots,
            )
            errors.extend(f"{model_id}: {detail}" for detail in reference_errors)
            if not any(record.get("status") == "ok" for record in references):
                errors.append(
                    f"{model_id}: no valid collisionModelClient reference resolves "
                    "to the selected Extracted-derived output"
                )
        except Exception as exc:
            errors.append(f"{model_id}: {type(exc).__name__}: {exc}")

        collision_models = sorted(
            (
                path for path in vehicle_root.rglob("*.model")
                if "collision_client" in {part.casefold() for part in path.parts}
            ),
            key=lambda path: path.as_posix().casefold(),
        )
        for model_path in collision_models:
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


def _direct_entry_names(root: ET.Element) -> set[str]:
    return {
        _local_name(child.tag).casefold()
        for child in list(root)
        if isinstance(child.tag, str)
    }


def _duplicate_list_ids(root: ET.Element) -> list[str]:
    values = []
    for entry in list(root):
        if not isinstance(entry.tag, str):
            continue
        identifier = (entry.findtext("id") or "").strip()
        if identifier:
            values.append(identifier)
    return sorted(
        (value for value in set(values) if values.count(value) > 1),
        key=str.casefold,
    )


def _tree_digest(root: Path) -> str:
    digest = hashlib.sha256()
    if not root.exists():
        return digest.hexdigest()
    for path in sorted(
        (item for item in root.rglob("*") if item.is_file()),
        key=lambda item: item.as_posix().casefold(),
    ):
        digest.update(path.relative_to(root).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def validate_merged_component_keys(
    output_dir: Path, target_components: Path
) -> list[str]:
    errors = []
    ids_only = {"chassis", "turrets"}
    from modules.pack_engine import CATEGORY_FILES

    for category_dir in sorted(output_dir.glob("_*"), key=lambda path: path.name.casefold()):
        if not category_dir.is_dir() or category_dir.name.casefold() == "_lists":
            continue
        category = category_dir.name[1:].casefold()
        if category not in CATEGORY_FILES:
            continue
        destination = target_components / CATEGORY_FILES[category]
        if not destination.is_file():
            errors.append(
                f"{category}: installed Extracted-derived catalogue is missing: {destination.name}"
            )
            continue
        try:
            target_root = ET.fromstring(destination.read_bytes())
        except ET.ParseError as exc:
            errors.append(f"{destination.name}: cannot parse installed catalogue: {exc}")
            continue

        parent = (
            target_root.find("ids") if category in ids_only
            else target_root if category == "shells"
            else target_root.find("shared")
        )
        if parent is None:
            errors.append(f"{destination.name}: required legacy section is missing")
            continue
        for fragment in sorted(category_dir.glob("*.xml"), key=lambda path: path.name.casefold()):
            try:
                fragment_root = ET.fromstring(fragment.read_bytes())
            except ET.ParseError as exc:
                errors.append(f"{fragment.name}: component fragment cannot be parsed: {exc}")
                continue
            for node in list(fragment_root):
                if isinstance(node.tag, str) and parent.find(node.tag) is None:
                    errors.append(
                        f"{destination.name}: converted component key {node.tag} was not installed"
                    )
    return errors


def install_clean_ussr_output(
    output_dir: Path,
    selected_ids: list[str],
    extracted_dir: Path,
    res_mods_version: Path,
) -> dict:
    """Install a clean Extracted-derived output without reading old client packages."""
    output_dir = Path(output_dir)
    extracted_dir = Path(extracted_dir)
    version_root = Path(res_mods_version)
    target_vehicles = version_root / "vehicles"
    target_ussr = version_root / "scripts" / "item_defs" / "vehicles" / "ussr"
    target_components = target_ussr / "components"
    target_list = target_ussr / "list.xml"
    techtree_dir = version_root / "gui" / "flash" / "techtree"
    before_techtree = _tree_digest(techtree_dir)

    if not extracted_dir.is_dir():
        raise FileNotFoundError(f"Extracted source folder not found: {extracted_dir}")
    version_root.mkdir(parents=True, exist_ok=True)
    target_ussr.mkdir(parents=True, exist_ok=True)

    if target_vehicles.exists():
        shutil.rmtree(target_vehicles)
    if target_components.exists():
        shutil.rmtree(target_components)
    target_components.mkdir(parents=True, exist_ok=True)
    target_list.unlink(missing_ok=True)
    for model_id in selected_ids:
        (target_ussr / f"{model_id}.xml").unlink(missing_ok=True)

    from modules import pack_engine

    result = pack_engine.run(
        output_dir=output_dir,
        res_mods_version=version_root,
        extracted_dir=extracted_dir,
        xml_only=False,
    )
    if result != 0:
        raise RuntimeError(f"pack_engine.run() finished with exit code {result}")

    if _tree_digest(techtree_dir) != before_techtree:
        raise RuntimeError("Clean install changed gui/flash/techtree files")

    if not target_list.is_file():
        raise FileNotFoundError(f"Generated USSR list.xml is missing: {target_list}")
    installed_root = ET.fromstring(target_list.read_bytes())
    installed_names = _direct_entry_names(installed_root)
    expected_names = {model_id.casefold() for model_id in selected_ids}
    if installed_names != expected_names:
        missing = sorted(expected_names - installed_names)
        unexpected = sorted(installed_names - expected_names)
        raise RuntimeError(
            f"Generated list.xml does not match the selected IDs; "
            f"missing={missing}, unexpected={unexpected}"
        )
    duplicate_ids = _duplicate_list_ids(installed_root)
    if duplicate_ids:
        raise RuntimeError(
            "Generated list.xml has duplicate numeric IDs: " + ", ".join(duplicate_ids)
        )

    component_errors = validate_merged_component_keys(output_dir, target_components)
    if component_errors:
        raise RuntimeError("Extracted-derived component merge failed: " + "; ".join(component_errors))

    collision_count, collision_errors = audit_collision_outputs(version_root, selected_ids)
    if collision_errors:
        raise RuntimeError("Installed Extracted-derived collision resources failed: " + "; ".join(collision_errors))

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
        "installed_list": str(target_list),
        "installed_component_catalogues": sorted(
            path.name for path in target_components.glob("*.xml")
        ),
        "installed_list_entries": len(installed_names),
        "installed_collision_models_validated": collision_count,
        "installed_collision_resources": installed_collision_resources,
        "tech_tree_unchanged": True,
    }


def record_external_dependency_warning(report: dict, missing_external: int) -> None:
    if missing_external <= 0:
        return
    report.setdefault("warnings", []).append(
        f"Найдено внешних зависимостей без локальной копии: {missing_external}; "
        "это предупреждение не отменяет установку."
    )


def write_report(report_path: Path, report: dict) -> None:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# USSR Extracted conversion report", ""]
    lines.append(f"- Selected vehicles: {report.get('selected_vehicles', 0)}")
    lines.append(f"- Converted vehicles: {report.get('converted_vehicles', 0)}")
    lines.append(f"- Failed vehicles: {report.get('failed_vehicles', 0)}")
    lines.append(f"- Collision models validated: {report.get('collision_models_validated', 0)}")
    lines.append(f"- Installation: {report.get('installation', {}).get('status', 'not_run')}")
    lines.append("")
    for resource in report.get("installation", {}).get("installed_collision_resources", []):
        lines.append(f"- INSTALLED_COLLISION_RESOURCE {resource}")
    for warning in report.get("warnings", []):
        lines.append(f"- WARNING: {warning}")
    for error in report.get("errors", []):
        lines.append(f"- ERROR: {error}")
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--validate-only", action="store_true",
        help="extract and convert source data without installing it",
    )
    parser.add_argument(
        "--fixture-source", action="store_true",
        help="CI only: populate Extracted from the repository's new-format fixtures",
    )
    parser.add_argument(
        "--install-client", "--old-client", dest="install_client",
        type=Path, default=INSTALL_CLIENT_DIR,
        help="installation target containing res_mods/0.9.22.0.1; never read as a source",
    )
    parser.add_argument(
        "--new-client", type=Path, default=DEFAULT_NEW_CLIENT_DIR,
        help="new client whose packages are used only by the extraction stage",
    )
    parser.add_argument(
        "--report", type=Path, default=DEFAULT_REPORT_PATH,
        help="where to write the conversion report",
    )
    args = parser.parse_args()

    if args.fixture_source and not args.validate_only:
        raise SystemExit("--fixture-source is allowed only with --validate-only")

    source_packages_dir = (
        MODEL_ARCHIVES_DIR if args.fixture_source
        else args.new_client / "res" / "packages"
    )
    if not source_packages_dir.is_dir():
        raise SystemExit(f"Source packages directory not found: {source_packages_dir}")
    selected_ids, missing_requested = discover_requested_models(INPUT_CSV, source_packages_dir)

    report = {
        "source_packages_dir": str(source_packages_dir),
        "source_data_flow": "new-client packages -> Extracted -> Converted -> res_mods",
        "old_client_role": "installation destination and embedded compatibility knowledge only",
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

    if args.fixture_source:
        with tempfile.TemporaryDirectory(prefix="wot-extracted-fixture-client-") as temporary:
            fixture_client = Path(temporary) / "Client"
            fixture_packages = fixture_client / "res" / "packages"
            fixture_packages.mkdir(parents=True)
            for package in build_source_package_list(Path(temporary) / "fixture-work", selected_ids):
                shutil.copy2(package, fixture_packages / package.name)
            convert_result, conversion_report = convert_from_extracted(
                fixture_client,
                selected_ids,
                extracted_dir=EXTRACTED_DIR,
                converted_dir=OUTPUT_DIR,
            )
    else:
        convert_result, conversion_report = convert_from_extracted(
            args.new_client,
            selected_ids,
            extracted_dir=EXTRACTED_DIR,
            converted_dir=OUTPUT_DIR,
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
    report["missing_requested_models"] = (
        conversion_report.get("summary", {}).get("missing_extracted_sources", [])
    )
    report["conversion_summary"] = conversion_report.get("summary", {})
    if convert_result != 0:
        report["errors"].append("Extracted extraction or conversion finished with errors")
    if failed_ids:
        report["errors"].append("Vehicles were not converted: " + ", ".join(failed_ids))
    if report["converted_vehicles"] != len(selected_ids):
        report["errors"].append(
            f"Expected {len(selected_ids)} converted vehicles, "
            f"got {report['converted_vehicles']}"
        )

    collision_count, collision_errors = audit_collision_outputs(OUTPUT_DIR, selected_ids)
    report["collision_models_validated"] = collision_count
    report["errors"].extend(collision_errors)
    if collision_count == 0:
        report["errors"].append("No collision models were structurally validated")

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
            "reason": "--validate-only checks Extracted-derived output without changing res_mods",
        }
    elif report["errors"]:
        report["installation"] = {
            "status": "skipped",
            "reason": "extraction, conversion or collision validation reported errors",
        }
    else:
        try:
            install_result = install_clean_ussr_output(
                OUTPUT_DIR,
                selected_ids,
                extracted_dir=EXTRACTED_DIR,
                res_mods_version=args.install_client / "res_mods" / "0.9.22.0.1",
            )
            report["installation"] = {"status": "installed", **install_result}
        except Exception as exc:
            detail = f"{type(exc).__name__}: {exc}"
            report["errors"].append("Installation was not completed: " + detail)
            report["installation"] = {"status": "failed", "error": detail}

    if args.report is not None:
        write_report(args.report, report)
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 1 if report["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
