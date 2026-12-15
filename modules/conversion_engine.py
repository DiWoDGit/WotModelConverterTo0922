# -*- coding: utf-8 -*-
"""Entry point for the three-module new -> legacy vehicle converter."""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path
from time import perf_counter

from modules import config
from modules import model_converter as models
from modules import xml_converter as xml
from modules.file_operation_log import (
    close_file_logger,
    configure_file_logger,
    install_console_tee,
    install_path_audit,
)

SCRIPT_DIR = config.PROJECT_ROOT
INPUT_CSV = config.INPUT_CSV
OUTPUT_DIR = config.CONVERTED_DIR


def main(
    model_ids: list[str] | None = None,
    output_dir: Path | None = None,
    package_files: list[Path] | None = None,
    extracted_res_root: Path | None = None,
    report_path: Path | None = None,
    log_path: Path | None = None,
    audit_output: bool = True,
    xml_only: bool = False,
) -> int:
    active_output_dir = Path(output_dir) if output_dir is not None else OUTPUT_DIR
    active_model_ids = list(model_ids) if model_ids is not None else None
    active_log_path = Path(log_path) if log_path is not None else config.LOG_DIR / "convert.log"
    logger = configure_file_logger(active_log_path, "wot-convert")
    run_started = perf_counter()
    phase_timings = {}
    restore_console = install_console_tee(logger)
    restore_audit = install_path_audit(logger, [active_output_dir]) if audit_output else (lambda: None)
    try:
        logger.info("CONVERT_START script_dir=%s", SCRIPT_DIR)
        logger.info("CONVERT_PATHS source=Extracted output=%s", active_output_dir)

        if package_files is None:
            raise ValueError(
                "Conversion engine accepts only package files materialized from "
                "Output/Extracted; call modules.conversion.convert_all()."
            )
        packages = sorted(
            (Path(path) for path in package_files if Path(path).is_file()),
            key=lambda path: path.as_posix().casefold(),
        )
        if not packages:
            raise SystemExit("В Extracted не найдены подготовленные архивы ресурсов.")

        if active_model_ids is None:
            if not INPUT_CSV.is_file():
                raise SystemExit(
                    f"Не найден обязательный файл input.csv рядом с convert.py:\n{INPUT_CSV}"
                )
            active_model_ids = models.read_model_ids(INPUT_CSV)
        model_ids = active_model_ids
        if not model_ids:
            raise SystemExit("Список model_id пуст.")

        logger.info("INPUT_MODELS count=%d ids=%s", len(model_ids), ",".join(model_ids))
        logger.info("SOURCE_PACKAGE_COUNT count=%d", len(packages))
        for package in packages:
            try:
                logger.info("EXTRACTED_SOURCE_PACKAGE path=%s bytes=%d",
                            package.name, package.stat().st_size)
            except OSError:
                logger.exception("EXTRACTED_SOURCE_PACKAGE_STAT_FAILED path=%s", package)

        print("Источник данных: Output/Extracted")
        print(f"Подготовлено архивов из Extracted: {len(packages)}")
        print(f"Моделей в input.csv: {len(model_ids)}")

        # Static generic 0.9.22 schema is bundled in xml_converter.py.
        # No same-ID vehicle/module lookups are performed.
        phase_started = perf_counter()
        legacy_schema = xml.load_embedded_legacy_schema()
        phase_timings["legacy_schema_seconds"] = perf_counter() - phase_started
        print("Legacy XML schema: embedded 0.9.22 rules (no old vehicle/module lookup)")

        phase_started = perf_counter()
        selected = {vehicle_id.casefold() for vehicle_id in model_ids}
        groups = models.load_groups_from_package_files(packages, selected)
        logger.info("DISCOVERY_GROUPS count=%d", len(groups))
        for group in groups.values():
            resources = group.get("resources", {})
            logger.info("DISCOVERED_VEHICLE model=%s resources=%d sources=%s",
                        group.get("model_id"), len(resources), ",".join(sorted(set(group.get("sources", [])))))
            if audit_output:
                for rel, payload, source_name in resources.values():
                    logger.debug("SOURCE_RESOURCE model=%s resource=%s archive=%s bytes=%d sha256=%s",
                                 group.get("model_id"), rel.as_posix(), source_name, len(payload),
                                 hashlib.sha256(payload).hexdigest())
        xml.attach_vehicle_config_xml(groups, packages, model_ids)
        xml.attach_vehicle_list_entries(groups, packages, model_ids)
        phase_timings["resource_discovery_seconds"] = perf_counter() - phase_started

        phase_started = perf_counter()
        # Module weights are read from the current client's component XML catalogs;
        # no per-vehicle capacities or machine-ID tables are embedded in the code.
        component_weight_index = xml.build_component_weight_index(packages)
        component_definition_index = xml.build_component_definition_index(packages)
        for group in groups.values():
            group["component_weight_index"] = component_weight_index
            group["component_definition_index"] = component_definition_index
        by_nation_weights = component_weight_index.get("__by_nation__", {})
        if by_nation_weights:
            indexed_component_count = sum(
                len(items)
                for nation_data in by_nation_weights.values()
                for items in nation_data.values()
            )
            indexed_nation_count = len(by_nation_weights)
        else:
            indexed_component_count = sum(len(items) for items in component_weight_index.values())
            indexed_nation_count = 0
        print(
            f"Весовые характеристики компонентов: {indexed_component_count} записей "
            f"({indexed_nation_count} наций)"
        )
        print(
            "Каталоги определений компонентов: "
            f"{component_definition_index.get('__catalog_count__', 0)}; "
            f"индексировано записей: {component_definition_index.get('__definition_count__', 0)}"
        )
        if not groups:
            raise SystemExit(
                "В Extracted не найдены деревья ресурсов или XML-описания "
                "машин из input.csv."
            )

        havok_parser = None
        if not xml_only:
            havok_parser = models.load_havok_parser()
            print("Havok parser: встроен в model_converter.py")
        else:
            print("XML-only: model/Havok conversion is disabled")

        # Clean output for the current input.csv. Lists are always written by
        # xml_converter to output/_lists/<VehicleID>.xml.
        if active_output_dir.exists():
            existing_files = [path for path in active_output_dir.rglob("*") if path.is_file()]
            logger.info("OUTPUT_CLEAN_BEGIN directory=%s files=%d", active_output_dir, len(existing_files))
            shutil.rmtree(active_output_dir)
        active_output_dir.mkdir(parents=True, exist_ok=True)
        logger.info("OUTPUT_READY directory=%s", active_output_dir)

        reports = []
        external_resource_index = (
            {} if xml_only else models.build_external_resource_index(packages)
        )
        logger.info(
            "EXTERNAL_RESOURCE_PACKAGE_COUNT count=%d",
            len(packages) if not xml_only else 0,
        )
        localization_catalog_index = xml.build_localization_catalog_index(
            packages, groups, extracted_res_root=extracted_res_root,
        )
        print(f"Каталогов локализации найдено: {len(localization_catalog_index)}")
        localization_cache: dict[str, dict[str, str]] = {}
        written_localization_domains: set[str] = set()
        vehicle_icon_index = (
            {} if xml_only else models.build_vehicle_icon_index(packages, model_ids)
        )
        phase_timings["catalog_indexes_seconds"] = perf_counter() - phase_started
        written_external_dependencies: set[str] = set()

        found_ids = {
            group["model_id"].casefold()
            for group in groups.values()
            if group.get("resources")
        }
        config_only_ids = sorted(
            group["model_id"] for group in groups.values() if group.get("config_only")
        )
        missing = [vehicle_id for vehicle_id in model_ids if vehicle_id.casefold() not in found_ids]

        vehicle_groups = sorted(
            groups.values(), key=lambda item: item["model_id"].casefold()
        )
        vehicle_loop_started = perf_counter()
        if xml_only:
            from tqdm import tqdm

            vehicle_groups = tqdm(
                vehicle_groups,
                total=len(vehicle_groups),
                desc="[5/8] XML-конвертация машин",
                unit="машина",
                dynamic_ncols=True,
            )
        for index, group in enumerate(vehicle_groups, 1):
            if xml_only:
                vehicle_groups.set_postfix_str(group["model_id"], refresh=False)
            logger.info("VEHICLE_START index=%d total=%d model=%s resources=%d",
                        index, len(groups), group["model_id"], len(group.get("resources", {})))
            print(
                f"[{index}/{len(groups)}] {group['model_id']}: "
                f"{len(group.get('resources', {}))} new-source resources"
            )
            try:
                try:
                    component_fragments = xml.write_vehicle_component_fragments(
                        group, component_definition_index, active_output_dir, legacy_schema
                    )
                except Exception as component_exc:
                    component_fragments = []
                    group.setdefault("component_resolution_errors", []).append(
                        f"{group['model_id']}: component conversion failed: "
                        f"{type(component_exc).__name__}: {component_exc}"
                    )
                    print(
                        f"  [COMPONENT ERROR] {group['model_id']}: "
                        f"{type(component_exc).__name__}: {component_exc}",
                        file=sys.stderr,
                    )
                if xml_only:
                    report = {
                        "model_id": group["model_id"],
                        "status": "complete",
                        "output_files": 0,
                        "output_directory": str(active_output_dir),
                        "errors": [],
                        "warnings": [],
                        "omitted": [],
                        "config_xml_files": [],
                        "component_xml_fragments": [],
                        "source_track_files": [],
                        "converted_track_files": [],
                        "dds_conversions": [],
                        "havok_conversions": [],
                        "external_dependencies": [],
                        "vehicle_icons": [],
                    }
                    xml.write_vehicle_config_xml(
                        group, active_output_dir, report, legacy_schema
                    )
                    xml.write_vehicle_list_and_localization(
                        group, active_output_dir, report, legacy_schema,
                        localization_catalog_index, localization_cache,
                        written_localization_domains,
                    )
                    if not report["config_xml_files"]:
                        report["errors"].append({
                            "resource": "vehicle.xml",
                            "error": "XML-only conversion did not produce vehicle.xml",
                        })
                    report["output_files"] = sum(
                        1 for path in active_output_dir.rglob("*") if path.is_file()
                    )
                    if report["errors"]:
                        report["status"] = "failed"
                else:
                    report = models.write_vehicle(
                        group,
                        active_output_dir,
                        havok_parser,
                        legacy_schema,
                        resource_index=external_resource_index,
                        written_external_dependencies=written_external_dependencies,
                        localization_index=localization_catalog_index,
                        localization_cache=localization_cache,
                        written_localization_domains=written_localization_domains,
                        vehicle_icon_index=vehicle_icon_index,
                    )
                report["component_xml_fragments"] = component_fragments
                component_errors = list(group.get("component_resolution_errors", []))
                component_errors.extend(
                    f"{fragment.get('resource')}: {error}"
                    for fragment in component_fragments
                    for error in fragment.get("errors", [])
                )
                if component_errors:
                    report.setdefault("errors", []).extend({
                        "resource": "component_catalogue",
                        "error": detail,
                    } for detail in component_errors)
                    report["status"] = "failed"
                reports.append(report)
                if audit_output:
                    logger.info("VEHICLE_REPORT model=%s status=%s report=%s",
                                group["model_id"], report.get("status"),
                                json.dumps(report, ensure_ascii=False, sort_keys=True))
                print(
                    f"  [{report['status'].upper()}] {report['output_files']} files "
                    f"-> {report['output_directory']}"
                )
                # Keep the detailed failure cause visible in the console. Previously
                # write_vehicle() recorded resource-level errors in the JSON report,
                # but this entry point printed only the final FAILED status.
                for error in report.get("errors", []):
                    resource = error.get("resource") or error.get("source") or "vehicle"
                    detail = error.get("error") or error.get("reason") or json.dumps(
                        error, ensure_ascii=False
                    )
                    print(f"  [RESOURCE ERROR] {resource}: {detail}", file=sys.stderr)
                for warning in report.get("warnings", []):
                    detail = warning.get("warning") or json.dumps(warning, ensure_ascii=False)
                    print(f"  [WARNING] {detail}")
                # Show Havok-related omissions too: these do not always make the
                # vehicle status FAILED, but explain missing collision resources.
                for omitted in report.get("omitted", []):
                    resource = omitted.get("resource", "resource")
                    reason = omitted.get("reason", "omitted")
                    if "havok" in resource.casefold() or "collision" in resource.casefold():
                        print(f"  [OMITTED] {resource}: {reason}")
                for config_record in report.get("config_xml_files", []):
                    print(
                        f"  [CONFIG XML] {config_record['resource']} "
                        f"({config_record['representation']})"
                    )
                if report.get("list_xml_entry"):
                    print(f"  [LIST XML] {report['list_xml_entry']['resource']}")
                    recovered = report["list_xml_entry"].get("recovered_unbound_prefixes", [])
                    if recovered:
                        print(
                            "  [LIST XML] восстановлены незадекларированные namespace: "
                            + ", ".join(recovered)
                        )
                if report.get("vehicle_mo_catalog"):
                    mo = report["vehicle_mo_catalog"]
                    print(
                        f"  [MO] {mo['resource']} "
                        f"({mo['translated_messages']}/{mo['messages_written']} translations)"
                    )
                if report.get("vehicle_icons"):
                    kinds = sorted({item["kind"] for item in report["vehicle_icons"]})
                    print(f"  [ICONS] {len(report['vehicle_icons'])} files ({', '.join(kinds)})")
                for item in report.get("havok_conversions", []):
                    print(
                        f"  [HAVOK] {item['havok_source']}: "
                        f"{item['compressed_mesh_triangles']} triangles -> BSP2 v2"
                    )
            except Exception as exc:
                logger.exception("VEHICLE_FAILED model=%s", group.get("model_id"))
                reports.append({
                    "model_id": group["model_id"],
                    "status": "failed",
                    "error": f"{type(exc).__name__}: {exc}",
                })
                print(f"  [ERROR] {group['model_id']}: {exc}", file=sys.stderr)

        phase_timings["vehicle_loop_seconds"] = perf_counter() - vehicle_loop_started
        phase_timings["engine_total_seconds"] = perf_counter() - run_started
        summary = {
            "performance_seconds": dict(phase_timings),
            "data_source": "Extracted",
            "source_archives": len(packages),
            "input_csv": str(INPUT_CSV),
            "output_dir": str(active_output_dir),
            "requested_models": len(model_ids),
            "found_models": len(found_ids),
            "config_only_models": config_only_ids,
            "missing_models": missing,
            "complete": sum(item.get("status") == "complete" for item in reports),
            "partial": sum(item.get("status") == "partial" for item in reports),
            "failed": sum(item.get("status") == "failed" for item in reports),
            "havok_files_converted": sum(len(item.get("havok_conversions", [])) for item in reports),
            "track_files_found": sum(len(item.get("source_track_files", [])) for item in reports),
            "track_files_converted": sum(len(item.get("converted_track_files", [])) for item in reports),
            "dds_files_recompressed": sum(len(item.get("dds_conversions", [])) for item in reports),
            "vehicle_config_xml_files_written": sum(len(item.get("config_xml_files", [])) for item in reports),
            "vehicle_list_xml_entries_written": sum(1 for item in reports if item.get("list_xml_entry")),
            "component_xml_fragment_files_written": sum(
                len(item.get("component_xml_fragments", [])) for item in reports
            ),
            "component_definitions_exported": sum(
                fragment.get("component_count", 0)
                for item in reports for fragment in item.get("component_xml_fragments", [])
            ),
            "legacy_xml_removed_elements": sum(
                sum(record.get("legacy_transform_stats", {}).get("removed_tags", {}).values())
                for report in reports for record in report.get("config_xml_files", [])
            ) + sum(
                sum(report.get("list_xml_entry", {}).get("legacy_transform_stats", {}).get("removed_tags", {}).values())
                for report in reports if report.get("list_xml_entry")
            ),
            "legacy_xml_tag_value_aliases": sum(
                sum(record.get("legacy_transform_stats", {}).get("tag_value_aliases", {}).values())
                for report in reports for record in report.get("config_xml_files", [])
            ) + sum(
                sum(report.get("list_xml_entry", {}).get("legacy_transform_stats", {}).get("tag_value_aliases", {}).values())
                for report in reports if report.get("list_xml_entry")
            ),
            "legacy_xml_removed_tag_values": sum(
                sum(record.get("legacy_transform_stats", {}).get("removed_tag_values", {}).values())
                for report in reports for record in report.get("config_xml_files", [])
            ) + sum(
                sum(report.get("list_xml_entry", {}).get("legacy_transform_stats", {}).get("removed_tag_values", {}).values())
                for report in reports if report.get("list_xml_entry")
            ),
            "per_vehicle_mo_catalogs_written": sum(1 for item in reports if item.get("vehicle_mo_catalog")),
            "vehicle_icons_extracted": sum(len(item.get("vehicle_icons", [])) for item in reports),
            "vehicle_icons_missing": [item.get("model_id") for item in reports if not item.get("vehicle_icons")],
            "vehicles_without_track_files": [item.get("model_id") for item in reports if not item.get("source_track_files")],
            "external_dependencies_copied": sum(
                1 for report in reports for item in report.get("external_dependencies", [])
                if item.get("status") in {"copied", "converted-to-legacy-dds"}
            ),
            "external_dependencies_missing": sum(
                1 for report in reports for item in report.get("external_dependencies", [])
                if item.get("status") == "not-found-in-new-packages"
            ),
            "static_mesh_triangles_written": sum(
                int(item.get("compressed_mesh_triangles", 0))
                for report in reports for item in report.get("havok_conversions", [])
            ),
            "no_fallback": True,
            "legacy_binary_formats": {
                "bigworld_datasection_magic": f"0x{models.BIGWORLD_PACKED_MAGIC:08X}",
                "primitives_magic": f"0x{models.LEGACY_PRIMITIVES_MAGIC:08X}",
                "bsp2_signature": "BSP\\x02",
                "bsp2_version_header": [16, 40, 40],
                "collision_vertex_layout": "BPVTxyznuvtb / set3/xyznuvtbpc / stride 32",
                "collision_index_layout": "list / uint16",
            },
        }

        # convert.log is the complete conversion report; keep output/ for game
        # resources and merge inputs only.
        report_payload = {"summary": summary, "vehicles": reports}
        if report_path is not None:
            report_destination = Path(report_path)
            report_destination.parent.mkdir(parents=True, exist_ok=True)
            report_destination.write_text(
                json.dumps(report_payload, ensure_ascii=False, indent=2, sort_keys=True),
                encoding="utf-8",
            )
        if audit_output:
            logger.info("CONVERSION_REPORT %s",
                        json.dumps(report_payload, ensure_ascii=False, sort_keys=True))
        if audit_output:
            for output_path in sorted((path for path in active_output_dir.rglob("*") if path.is_file()),
                                      key=lambda path: path.as_posix().casefold()):
                try:
                    payload = output_path.read_bytes()
                    logger.info("OUTPUT_FILE path=%s bytes=%d sha256=%s",
                                output_path.relative_to(active_output_dir).as_posix(), len(payload),
                                hashlib.sha256(payload).hexdigest())
                except OSError:
                    logger.exception("OUTPUT_FILE_READ_FAILED path=%s", output_path)

        print("\nИтог:")
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        result = 1 if summary["failed"] else 0
        logger.info("CONVERT_END exit_code=%d complete=%d partial=%d failed=%d output_files=%d",
                    result, summary["complete"], summary["partial"], summary["failed"],
                    sum(1 for path in active_output_dir.rglob("*") if path.is_file()))
        return result
    finally:
        try:
            restore_audit()
        finally:
            try:
                restore_console()
            finally:
                close_file_logger(logger)



