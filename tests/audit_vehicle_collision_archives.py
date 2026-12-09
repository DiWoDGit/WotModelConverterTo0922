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


def inspect_new_havok(tool: str, archive: str, members: list[str]) -> int:
    parser = model_converter.load_havok_parser()
    sources = [
        path for path in members
        if collision_branch(path) == "collision_client"
        and PurePosixPath(path).suffix.casefold() == ".havok"
    ]
    if not sources:
        raise RuntimeError("new.7z contains no collision_client .havok source")

    inspected = 0
    for member in sources:
        payload = extract(tool, archive, member)
        graph = parser.extract_collision_shape_data_items(payload)
        modules = graph.get("modules", [])
        body_flags = [
            row for module in modules
            if str(module.get("resource_type", "")).casefold() == "hkbodyflagsdata"
            for row in module.get("body_flags", [])
        ]
        shape_items = graph.get("collision_shape_data_items", [])
        pieces, metadata = parser.extract_compressed_mesh_pieces(
            payload,
            selected_data_items=set(shape_items) if shape_items else None,
        )
        errors = metadata.get("compressed_mesh_errors", [])
        if errors:
            raise RuntimeError(f"{member}: compressed-mesh errors: {errors[:5]}")
        if not modules or not pieces or not body_flags:
            raise RuntimeError(
                f"{member}: incomplete Havok collision input "
                f"(modules={len(modules)}, shapes={len(shape_items)}, "
                f"pieces={len(pieces)}, body_flags={len(body_flags)})"
            )
        print(
            f"NEW_HAVOK_OK {member}: modules={len(modules)}, "
            f"shape_items={len(shape_items)}, pieces={len(pieces)}, "
            f"materials={len(body_flags)}, "
            f"triangles={metadata.get('compressed_mesh_triangles', 0)}"
        )
        inspected += 1
    return inspected


def validate_old_collision_client(
    tool: str, archive: str, members: list[str], temp_root: Path
) -> int:
    models = sorted(
        path for path in members
        if collision_branch(path) == "collision_client"
        and PurePosixPath(path).suffix.casefold() == ".model"
    )
    if not models:
        raise RuntimeError("old.7z contains no collision_client .model files")

    checked = 0
    for model_member in models:
        rel_model = PurePosixPath(model_member)
        base = rel_model.with_suffix("")
        visual_member = base.with_suffix(".visual_processed").as_posix()
        primitive_member = base.with_suffix(".primitives_processed").as_posix()
        member_set = {value.casefold() for value in members}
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
        rel_parts = base.parts
        if len(visual_parts) <= len(rel_parts):
            raise RuntimeError(f"{model_member}: invalid nodelessVisual {visual_link}")
        prefix = visual_parts[:-len(rel_parts)]
        if not prefix:
            raise RuntimeError(f"{model_member}: cannot infer canonical vehicle root")
        canonical_root = PurePosixPath(*prefix)

        # The archive's physical folder can be old/<ID> while the DataSection
        # refers to vehicles/<nation>/<ID>; validate against both namespaces.
        branch_index = next(
            i for i, part in enumerate(rel_model.parts)
            if part.casefold() == "collision_client"
        )
        vehicle_parts = rel_model.parts[:branch_index]
        vehicle_root = PurePosixPath(*vehicle_parts)
        physical_root = temp_root.joinpath(*vehicle_parts)
        for member in (model_member, visual_member, primitive_member):
            destination = temp_root.joinpath(*PurePosixPath(member).parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(extract(tool, archive, member))
        summary = model_converter.validate_collision_model_resource_chain(
            physical_root.joinpath(*rel_model.parts[branch_index:]).read_bytes(),
            physical_root,
            canonical_root,
        )
        print(
            f"OLD_COLLISION_CLIENT_OK {model_member}: "
            f"triangles={summary['bsp2']['triangles']}, "
            f"vertices={summary['vertices']}, materials={len(summary['materials'])}"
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
    new_summary = summarize("new.7z", new_members)
    old_summary = summarize("old.7z", old_members)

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
    new_inspected = inspect_new_havok(tool, new_archive, new_members)
    with tempfile.TemporaryDirectory() as temp_dir:
        old_checked = validate_old_collision_client(
            tool, old_archive, old_members, Path(temp_dir)
        )
    print(
        f"ARCHIVE_AUDIT_OK new_havok_parsed={new_inspected} "
        f"old_collision_chains_validated={old_checked}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
