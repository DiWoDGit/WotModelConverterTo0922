#!/usr/bin/env python3
"""Compare source Havok collision inputs with stock 0.9.22 collision assets."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import zipfile
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules import model_converter
from modules import xml_converter
from collision_geometry_analysis import (
    compare_collision_geometry, format_geometry_comparison,
    load_collision_geometry,
)


REQUIRED_LEGACY = (".model", ".visual_processed", ".primitives_processed")


def list_members(tool: str, archive: str) -> list[str]:
    result = subprocess.run(
        [tool, "l", "-slt", archive],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    members = []
    for line in result.stdout.splitlines():
        if not line.startswith("Path = "):
            continue
        path = line[7:].replace("\\", "/").strip("/")
        if path and path != archive and not path.endswith("/"):
            members.append(path)
    return members


def collision_branch(path: str) -> str | None:
    """Only client collision is a supported resource branch in this project."""
    parts = PurePosixPath(path).parts
    if any(part.casefold() == "collision_client" for part in parts):
        return "collision_client"
    return None


def module_key(path: str) -> tuple[str, str] | None:
    relative = PurePosixPath(path)
    branch = collision_branch(path)
    if branch is None:
        return None
    return (relative.parent.as_posix().casefold(), relative.stem.casefold())


def summarize(label: str, members: list[str]) -> dict:
    by_branch: dict[str, Counter] = defaultdict(Counter)
    modules: dict[str, dict[tuple[str, str], set[str]]] = defaultdict(
        lambda: defaultdict(set)
    )
    for member in members:
        branch = collision_branch(member)
        if branch is None:
            continue
        suffix = PurePosixPath(member).suffix.casefold()
        by_branch[branch][suffix] += 1
        key = module_key(member)
        if key is not None:
            modules[branch][key].add(suffix)

    print(f"ARCHIVE {label}")
    for branch in ("collision_client",):
        counts = by_branch.get(branch, Counter())
        groups = modules.get(branch, {})
        complete = sum(
            set(REQUIRED_LEGACY).issubset(suffixes)
            for suffixes in groups.values()
        )
        incomplete = [
            (key, sorted(set(REQUIRED_LEGACY) - suffixes))
            for key, suffixes in sorted(groups.items())
            if ".model" in suffixes and not set(REQUIRED_LEGACY).issubset(suffixes)
        ]
        print(
            f"  {branch}: files={sum(counts.values())}, "
            f"havok={counts['.havok']}, model={counts['.model']}, "
            f"visual={counts['.visual_processed']}, "
            f"primitives={counts['.primitives_processed']}, "
            f"complete_legacy_modules={complete}, "
            f"incomplete_model_modules={len(incomplete)}"
        )
        for key, missing in incomplete[:10]:
            print(f"    INCOMPLETE {key}: missing {', '.join(missing)}")
    return {"by_branch": by_branch, "modules": modules}


def extract(tool: str, archive: str, member: str) -> bytes:
    return subprocess.run(
        [tool, "x", "-so", archive, member],
        check=True,
        capture_output=True,
    ).stdout


def convert_new_havok(
    tool: str, archive: str, members: list[str], temp_root: Path
) -> dict[tuple[str, str], dict]:
    parser = model_converter.load_havok_parser()
    sources = sorted(
        path for path in members
        if collision_branch(path) == "collision_client"
        and PurePosixPath(path).suffix.casefold() == ".havok"
    )
    if not sources:
        raise RuntimeError("new.7z contains no collision_client .havok source")

    converted = {}
    for member in sources:
        member_path = PurePosixPath(member)
        branch_index = next(
            i for i, part in enumerate(member_path.parts)
            if part.casefold() == "collision_client"
        )
        vehicle_id = member_path.parts[branch_index - 1]
        rel_havok = PurePosixPath(*member_path.parts[branch_index:])
        canonical_root = PurePosixPath("vehicles/chinese", vehicle_id)
        payload = extract(tool, archive, member)
        reports = []
        output_roots = []
        for pass_name in ("first", "repeat"):
            output_vehicle = temp_root / pass_name / vehicle_id
            result = model_converter.generate_collision_resources(
                payload,
                member,
                rel_havok,
                output_vehicle,
                canonical_root,
                parser,
            )
            if len(result.get("generated", [])) != 3:
                raise RuntimeError(
                    f"{member}: converter did not generate model/visual/primitives"
                )
            chain = result.get("collision_model_validation", {})
            if not chain.get("bsp2", {}).get("triangles"):
                raise RuntimeError(f"{member}: converted BSP2 collision tree is empty")
            reports.append(result)
            output_roots.append(output_vehicle)

        def output_files(root):
            return {
                path.relative_to(root).as_posix(): path.read_bytes()
                for path in root.rglob("*")
                if path.is_file()
            }

        if output_files(output_roots[0]) != output_files(output_roots[1]):
            raise RuntimeError(
                f"{member}: identical Havok input produced different output bytes"
            )

        chain = reports[0]["collision_model_validation"]
        visual_relative = rel_havok.with_suffix(".visual_processed")
        primitive_relative = rel_havok.with_suffix(".primitives_processed")
        geometry = load_collision_geometry(
            output_roots[0].joinpath(*primitive_relative.parts).read_bytes(),
            output_roots[0].joinpath(*visual_relative.parts).read_bytes(),
            member,
        )
        key = (vehicle_id.casefold(), member_path.stem.casefold())
        converted[key] = {
            "source": member,
            "triangles": chain["bsp2"]["triangles"],
            "vertices": chain["vertices"],
            "materials": chain["materials"],
            "model_root": canonical_root.as_posix(),
            "geometry": geometry,
        }
        print(
            f"NEW_CONVERTED_OK {member}: "
            f"triangles={chain['bsp2']['triangles']}, "
            f"vertices={chain['vertices']}, "
            f"materials={len(chain['materials'])}, "
            f"files={len(reports[0]['generated'])}, "
            f"deterministic=byte-identical"
        )
    return converted


def validate_old_collision_client(
    tool: str, archive: str, members: list[str], temp_root: Path
) -> dict[tuple[str, str], dict]:
    models = sorted(
        path for path in members
        if collision_branch(path) == "collision_client"
        and PurePosixPath(path).suffix.casefold() == ".model"
    )
    if not models:
        raise RuntimeError("old.7z contains no collision_client .model files")

    member_set = {value.casefold() for value in members}
    checked = {}
    for model_member in models:
        rel_model = PurePosixPath(model_member)
        base = rel_model.with_suffix("")
        visual_member = base.with_suffix(".visual_processed").as_posix()
        primitive_member = base.with_suffix(".primitives_processed").as_posix()
        if visual_member.casefold() not in member_set:
            raise RuntimeError(f"old collision model has no visual: {model_member}")
        if primitive_member.casefold() not in member_set:
            raise RuntimeError(f"old collision model has no primitives: {model_member}")

        model_payload = extract(tool, archive, model_member)
        model_root = model_converter.validate_model_payload(model_payload)
        visual_link = (model_root.findtext("nodelessVisual") or "").strip().replace("\\", "/")
        if not visual_link:
            raise RuntimeError(f"{model_member}: nodelessVisual is missing")
        visual_parts = PurePosixPath(visual_link).parts
        branch_index = next(
            i for i, part in enumerate(rel_model.parts)
            if part.casefold() == "collision_client"
        )
        rel_parts = base.parts[branch_index:]
        if len(visual_parts) <= len(rel_parts):
            raise RuntimeError(f"{model_member}: invalid nodelessVisual {visual_link}")
        prefix = visual_parts[:-len(rel_parts)]
        if not prefix:
            raise RuntimeError(f"{model_member}: cannot infer canonical vehicle root")
        canonical_root = PurePosixPath(*prefix)

        vehicle_parts = rel_model.parts[:branch_index]
        physical_root = temp_root.joinpath(*vehicle_parts)
        for member in (model_member, visual_member, primitive_member):
            destination = temp_root.joinpath(*PurePosixPath(member).parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(extract(tool, archive, member))
        summary = model_converter.validate_collision_model_resource_chain(
            physical_root.joinpath(*rel_model.parts[branch_index:]).read_bytes(),
            physical_root,
            canonical_root,
            allow_legacy_material_root=True,
            validate_geometry_size=False,
            validate_visual_bsp2_bounds_match=False,
            validate_bsp2_index_triangle_count=False,
        )
        stored_visual = physical_root.joinpath(
            *PurePosixPath(visual_member).parts[branch_index:]
        )
        stored_primitive = physical_root.joinpath(
            *PurePosixPath(primitive_member).parts[branch_index:]
        )
        geometry = load_collision_geometry(
            stored_primitive.read_bytes(),
            stored_visual.read_bytes(),
            model_member,
        )
        key = (rel_model.parts[branch_index - 1].casefold(), rel_model.stem.casefold())
        checked[key] = {
            "source": model_member,
            "triangles": summary["bsp2"]["triangles"],
            "vertices": summary["vertices"],
            "materials": summary["materials"],
            "model_root": canonical_root.as_posix(),
            "geometry": geometry,
        }
        geometry_note = ""
        if not summary["geometry_size_matches"]:
            geometry_note += (
                f", stock_geometry_size_delta={summary['geometry_size_delta']} bytes"
            )
        if not summary["bounds_match"]:
            geometry_note += (
                f", visual_bsp2_bounds_delta={summary['bounds_delta']}"
            )
        if not summary["triangle_count_matches"]:
            geometry_note += (
                f", bsp2_index_triangles={summary['bsp2']['triangles']}"
                f"/{summary['index_triangles']}"
            )
        print(
            f"OLD_COLLISION_CLIENT_OK {model_member}: "
            f"triangles={summary['bsp2']['triangles']}, "
            f"vertices={summary['vertices']}, "
            f"materials={len(summary['materials'])}, "
            f"material_root={summary['bsp2_material_root']}{geometry_note}"
        )
    return checked




def audit_new_vehicle_hit_tester_refs(
    converted: dict[tuple[str, str], dict], temp_root: Path
) -> int:
    """Run the converter's XML + hitTester cleanup/validation on real new Havok IDs."""
    repository_root = Path(__file__).resolve().parents[1]
    vehicles_root = (
        repository_root / "tests" / "fixtures" / "xml_demo" / "new" / "scripts.pkg" /
        "scripts" / "item_defs" / "vehicles"
    )
    package_root = repository_root / "tests" / "fixtures" / "xml_demo" / "new" / "scripts.pkg"
    component_package = temp_root / "component-catalogs.zip"
    with zipfile.ZipFile(component_package, "w", zipfile.ZIP_DEFLATED) as archive:
        for component_file in vehicles_root.rglob("*.xml"):
            if component_file.parent.name != "components":
                continue
            relative = component_file.relative_to(package_root)
            archive.write(component_file, relative.as_posix())

    weight_index = xml_converter.build_component_weight_index([component_package])
    schema = xml_converter.load_embedded_legacy_schema()
    vehicle_ids = {}
    for (vehicle_id_key, _component), record in converted.items():
        parts = PurePosixPath(record["source"]).parts
        branch_index = next(
            i for i, part in enumerate(parts)
            if part.casefold() == "collision_client"
        )
        vehicle_ids.setdefault(vehicle_id_key, parts[branch_index - 1])
    checked = 0

    for vehicle_id_key, vehicle_id in sorted(vehicle_ids.items()):
        config_file = vehicles_root / "china" / (vehicle_id + ".xml")
        if not config_file.is_file():
            raise RuntimeError(
                f"new.7z collision inputs have no matching vehicle XML: {vehicle_id_key}"
            )
        payload, _representation = (
            xml_converter.unpack_xml_with_namespace_recovery(config_file.read_bytes())
        )
        source_path = (
            "scripts.pkg/scripts/item_defs/vehicles/china/"
            + vehicle_id + ".xml"
        )
        transformed = xml_converter.transform_vehicle_xml(
            payload, schema, source_path,
            component_weight_index=weight_index,
        )
        validation = xml_converter.validate_legacy_xml(
            transformed.xml_bytes, schema, source_path
        )
        if not validation.get("valid"):
            raise RuntimeError(
                f"{vehicle_id_key}: converted vehicle XML is invalid: {validation}"
            )

        canonical_root = PurePosixPath("vehicles/chinese", vehicle_id)
        output_vehicle = temp_root / "first" / vehicle_id
        config_path = (
            temp_root / "configs" / vehicle_id / "scripts" /
            "item_defs" / "vehicles" / "china" / (vehicle_id + ".xml")
        )
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_bytes(transformed.xml_bytes)

        vehicle_resources = {}
        for (resource_vehicle, component), record in converted.items():
            if resource_vehicle != vehicle_id_key:
                continue
            source_parts = PurePosixPath(record["source"]).parts
            branch_index = next(
                i for i, part in enumerate(source_parts)
                if part.casefold() == "collision_client"
            )
            source_relative = PurePosixPath(*source_parts[branch_index:])
            vehicle_resources[source_relative.as_posix()] = (
                source_relative, b"", record["source"]
            )
        if len(vehicle_resources) != 4:
            raise RuntimeError(
                f"{vehicle_id_key}: expected 4 same-vehicle Havok sources, "
                f"found {len(vehicle_resources)}"
            )

        source_root = ET.fromstring(transformed.xml_bytes)
        source_hit_testers = [
            node for node in source_root.iter()
            if str(node.tag).rsplit("}", 1)[-1].casefold() == "hittester"
        ]
        if len(source_hit_testers) != 4:
            raise RuntimeError(
                f"{vehicle_id_key}: expected 4 hitTester blocks before source check, "
                f"found {len(source_hit_testers)}"
            )

        report = {"warnings": []}
        removed = model_converter.remove_hit_testers_without_source_collision(
            config_path,
            {"resources": vehicle_resources},
            canonical_root,
            report,
        )
        if removed:
            raise RuntimeError(
                f"{vehicle_id_key}: converter removed hitTester references even "
                f"though the matching Havok components exist: {removed}"
            )

        final_root = ET.fromstring(config_path.read_bytes())
        final_hit_testers = [
            node for node in final_root.iter()
            if str(node.tag).rsplit("}", 1)[-1].casefold() == "hittester"
        ]
        if len(final_hit_testers) != len(source_hit_testers):
            raise RuntimeError(
                f"{vehicle_id_key}: hitTester count changed after collision cleanup "
                f"({len(source_hit_testers)} -> {len(final_hit_testers)})"
            )

        records, errors = model_converter.validate_collision_model_client_references(
            config_path.read_bytes(),
            output_vehicle,
            canonical_root,
            require_local=True,
        )
        if errors or len(records) != len(final_hit_testers):
            raise RuntimeError(
                f"{vehicle_id_key}: converted hitTester client chain is incomplete; "
                f"records={len(records)}, hit_testers={len(final_hit_testers)}, "
                f"errors={errors}"
            )
        print(
            f"VEHICLE_HIT_TESTER_OK {vehicle_id_key}: "
            f"hit_testers={len(final_hit_testers)}, "
            f"client_chains={len(records)}, removed=0"
        )
        checked += 1
    return checked


def main() -> int:
    if len(sys.argv) != 4:
        raise SystemExit(
            "usage: audit_vehicle_collision_archives.py ARCHIVER NEW.7z OLD.7z"
        )
    tool, new_archive, old_archive = sys.argv[1:4]
    new_members = list_members(tool, new_archive)
    old_members = list_members(tool, old_archive)
    summarize("new.7z", new_members)
    summarize("old.7z", old_members)

    new_havok = sum(
        1 for path in new_members
        if collision_branch(path) == "collision_client"
        and PurePosixPath(path).suffix.casefold() == ".havok"
    )
    old_models = sum(
        1 for path in old_members
        if collision_branch(path) == "collision_client"
        and PurePosixPath(path).suffix.casefold() == ".model"
    )
    if not new_havok or not old_models:
        raise RuntimeError(
            f"collision source/target archive is incomplete: "
            f"new Havok={new_havok}, old client models={old_models}"
        )

    print(f"NEW collision_client Havok files: {new_havok}")
    print(f"OLD collision_client model files: {old_models}")
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_root = Path(temp_dir)
        converted = convert_new_havok(
            tool, new_archive, new_members, temp_root
        )
        old_checked = validate_old_collision_client(
            tool, old_archive, old_members, temp_root
        )
        hit_testers_checked = audit_new_vehicle_hit_tester_refs(
            converted, temp_root
        )

    shared = sorted(set(converted) & set(old_checked))
    if not shared:
        raise RuntimeError("new.7z and old.7z have no matching vehicle/component pairs")
    for vehicle_id, component in shared:
        new_record = converted[(vehicle_id, component)]
        old_record = old_checked[(vehicle_id, component)]
        new_materials = set(new_record["materials"])
        old_materials = set(old_record["materials"])
        print(
            f"NEW_OLD_MATCH {vehicle_id}/{component}: "
            f"new_triangles={new_record['triangles']}, "
            f"old_triangles={old_record['triangles']}, "
            f"new_materials={sorted(new_materials)}, "
            f"old_materials={sorted(old_materials)}, "
            f"new_only={sorted(new_materials - old_materials)}, "
            f"old_only={sorted(old_materials - new_materials)}"
        )
        comparison = compare_collision_geometry(
            old_record["geometry"], new_record["geometry"]
        )
        print(
            f"GEOMETRY_COMPARE {vehicle_id}/{component}: "
            f"{format_geometry_comparison(old_record['geometry'], new_record['geometry'], comparison)}"
        )
        print(
            f"MATERIAL_KIND_MAP {vehicle_id}/{component}: "
            f"old={comparison['old_material_kind_mapping']} "
            f"new={comparison['new_material_kind_mapping']} "
            f"mismatches={comparison['material_kind_mapping_mismatches']}"
        )
    print(
        f"ARCHIVE_AUDIT_OK new_havok_converted={len(converted)} "
        f"old_collision_chains_validated={len(old_checked)} "
        f"matched_vehicle_components={len(shared)} "
        f"new_vehicle_hit_testers={hit_testers_checked}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
