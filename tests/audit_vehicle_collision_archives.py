#!/usr/bin/env python3
"""Compare source Havok collision inputs with stock 0.9.22 collision assets."""
from __future__ import annotations

import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import model_converter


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
    parts = PurePosixPath(path).parts
    for part in reversed(parts):
        if part.casefold() in {"collision", "collision_client"}:
            return part.casefold()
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
    for branch in ("collision", "collision_client"):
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
        key = (vehicle_id.casefold(), member_path.stem.casefold())
        converted[key] = {
            "source": member,
            "triangles": chain["bsp2"]["triangles"],
            "vertices": chain["vertices"],
            "materials": chain["materials"],
            "model_root": canonical_root.as_posix(),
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
            geometry_size_tolerance_bytes=32,
            allow_legacy_material_root=True,
        )
        key = (rel_model.parts[branch_index - 1].casefold(), rel_model.stem.casefold())
        checked[key] = {
            "source": model_member,
            "triangles": summary["bsp2"]["triangles"],
            "vertices": summary["vertices"],
            "materials": summary["materials"],
            "model_root": canonical_root.as_posix(),
        }
        geometry_note = ""
        if not summary["geometry_size_matches"]:
            geometry_note = (
                f", stock_geometry_size_delta={summary['geometry_size_delta']} bytes"
            )
        print(
            f"OLD_COLLISION_CLIENT_OK {model_member}: "
            f"triangles={summary['bsp2']['triangles']}, "
            f"vertices={summary['vertices']}, "
            f"materials={len(summary['materials'])}, "
            f"material_root={summary['bsp2_material_root']}{geometry_note}"
        )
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

    shared = sorted(set(converted) & set(old_checked))
    if not shared:
        raise RuntimeError("new.7z and old.7z have no matching vehicle/component pairs")
    for vehicle_id, component in shared:
        new_record = converted[(vehicle_id, component)]
        old_record = old_checked[(vehicle_id, component)]
        print(
            f"NEW_OLD_MATCH {vehicle_id}/{component}: "
            f"new_triangles={new_record['triangles']}, "
            f"old_triangles={old_record['triangles']}, "
            f"new_materials={len(new_record['materials'])}, "
            f"old_materials={len(old_record['materials'])}"
        )
    print(
        f"ARCHIVE_AUDIT_OK new_havok_converted={len(converted)} "
        f"old_collision_chains_validated={len(old_checked)} "
        f"matched_vehicle_components={len(shared)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
