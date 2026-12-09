# -*- coding: utf-8 -*-
"""Merge converted vehicles, then point their collision model descriptors at stock 0.9.22 collisions.

Run after run_legacy_convert.py:
    python merge_collision_probe.py [--seed 12345] [--dry-run] [--skip-merge]

Only collision_client/*.model descriptors are replaced. Their visual and BSP2
resources remain the original, already-installed stock resources referenced by
the donor DataSection. The next normal conversion + merge restores generated
collision descriptors.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Optional

import merge_files
import model_converter


BRANCH = "collision_client"
STOCK_COLLISION_BRANCHES = {BRANCH, "collision"}
MODEL_SUFFIX = ".model"


@dataclass(frozen=True)
class PackageResource:
    package: Path
    member: str


@dataclass(frozen=True)
class StockCollisionModel:
    relative_path: str
    resource: PackageResource
    payload: bytes


@dataclass
class StockDonor:
    nation: str
    vehicle_id: str
    models: dict[str, StockCollisionModel] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.nation}/{self.vehicle_id}"


@dataclass
class TargetVehicle:
    nation: str
    vehicle_id: str
    root: Path
    model_names: set[str]


@dataclass
class Replacement:
    target: TargetVehicle
    donor: StockDonor
    selected_names: list[str]
    files: list[tuple[str, bytes]]
    matched_names: list[str]


def _clean_parts(value: str) -> tuple[str, ...]:
    parts = tuple(p for p in value.replace("\\", "/").split("/") if p not in ("", "."))
    if parts and parts[0].casefold() == "res":
        parts = parts[1:]
    return parts


def _resource_key(value: str) -> str:
    return "/".join(_clean_parts(value)).casefold()


def _list_packages(packages_dir: Path) -> list[Path]:
    if not packages_dir.is_dir():
        raise FileNotFoundError(f"Old-client packages directory not found: {packages_dir}")
    packages = sorted(
        (p for p in packages_dir.rglob("*.pkg") if p.is_file()),
        key=lambda p: (0 if p.name.casefold() == "scripts.pkg" else 1, p.as_posix().casefold()),
    )
    if not packages:
        raise FileNotFoundError(f"No .pkg archives found in {packages_dir}")
    return packages


def _vehicle_collision_path(parts: tuple[str, ...]) -> Optional[tuple[str, str, str]]:
    low = tuple(p.casefold() for p in parts)
    indexes = [i for i, part in enumerate(low) if part == "vehicles"]
    if not indexes:
        return None
    index = indexes[-1]
    if len(parts) < index + 5 or low[index + 3] not in STOCK_COLLISION_BRANCHES:
        return None
    nation, vehicle_id = parts[index + 1], parts[index + 2]
    if model_converter.canonical_vehicle_id(vehicle_id) is None:
        return None
    relative = PurePosixPath(*parts[index + 4:]).as_posix()
    if not relative.casefold().endswith(MODEL_SUFFIX):
        return None
    return nation, vehicle_id, relative


def _model_visual_link(payload: bytes) -> Optional[str]:
    root = model_converter.decode_datasection(payload)
    for name in ("nodelessVisual", "nodefullVisual"):
        value = (root.findtext(name) or "").strip().replace("\\", "/")
        if value:
            return value
    return None


def _visual_and_primitive_keys(link: str) -> list[tuple[str, str]]:
    """Return possible paired visual/primitive resources for both legacy and processed clients."""
    value = link.strip().replace("\\", "/")
    path = PurePosixPath(value)
    suffix = path.suffix.casefold()
    if suffix in (".visual_processed", ".visual"):
        stem = value[:-len(suffix)]
    elif suffix:
        raise ValueError(f"Unsupported visual link suffix: {suffix}")
    else:
        stem = value
    return [
        (_resource_key(stem + ".visual_processed"), _resource_key(stem + ".primitives_processed")),
        (_resource_key(stem + ".visual"), _resource_key(stem + ".primitives")),
        (_resource_key(stem + ".visual"), _resource_key(stem + ".primitives_processed")),
    ]


def index_stock_collision_models(packages_dir: Path) -> list[StockDonor]:
    """Find stock collision model descriptors whose linked visual and BSP2 exist in game packages."""
    packages = _list_packages(packages_dir)
    resources: dict[str, PackageResource] = {}
    pending: dict[str, dict[str, tuple[str, PackageResource]]] = {}

    for package in packages:
        try:
            with zipfile.ZipFile(package, "r") as archive:
                for info in archive.infolist():
                    if info.is_dir():
                        continue
                    parts = _clean_parts(info.filename)
                    if not parts:
                        continue
                    key = "/".join(parts).casefold()
                    resources.setdefault(key, PackageResource(package, info.filename))
                    parsed = _vehicle_collision_path(parts)
                    if parsed is None:
                        continue
                    nation, vehicle_id, relative = parsed
                    donor_key = f"{nation}/{vehicle_id}".casefold()
                    pending.setdefault(donor_key, {}).setdefault(
                        relative.casefold(), (relative, PackageResource(package, info.filename))
                    )
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            print(f"[WARN] Cannot scan stock package {package}: {exc}", file=sys.stderr)

    donors: dict[str, StockDonor] = {}
    for donor_key, models in pending.items():
        first_relative, _resource = next(iter(models.values()))
        parts = _clean_parts(first_relative)
        # The vehicle identity is taken from the package path in pending's key.
        nation, vehicle_id = donor_key.split("/", 1)
        donor = StockDonor(nation=nation, vehicle_id=vehicle_id)
        for relative_key, (relative, resource) in models.items():
            try:
                with zipfile.ZipFile(resource.package, "r") as archive:
                    payload = archive.read(resource.member)
                link = _model_visual_link(payload)
                if not link:
                    continue
                resource_pairs = _visual_and_primitive_keys(link)
                if not any(visual_key in resources and primitive_key in resources
                           for visual_key, primitive_key in resource_pairs):
                    continue
                donor.models[relative_key] = StockCollisionModel(relative, resource, payload)
            except (OSError, KeyError, ValueError, zipfile.BadZipFile, RuntimeError) as exc:
                print(
                    f"[WARN] Ignore invalid stock donor model {donor_key}/{relative}: {exc}",
                    file=sys.stderr,
                )
        if donor.models:
            donors[donor_key] = donor

    return sorted(donors.values(), key=lambda item: item.key.casefold())


def discover_target_vehicles(output_dir: Path) -> list[TargetVehicle]:
    """Every converted vehicles/<nation>/<id> directory is a selected custom target."""
    root = output_dir / "vehicles"
    if not root.is_dir():
        raise FileNotFoundError(f"Converted vehicle resources not found: {root}")

    targets: list[TargetVehicle] = []
    for nation_dir in sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.name.casefold()):
        for vehicle_dir in sorted((p for p in nation_dir.iterdir() if p.is_dir()), key=lambda p: p.name.casefold()):
            if model_converter.canonical_vehicle_id(vehicle_dir.name) is None:
                continue
            collision_dir = vehicle_dir / BRANCH
            model_names = {
                path.relative_to(collision_dir).as_posix().casefold()
                for path in collision_dir.rglob("*.model")
            } if collision_dir.is_dir() else set()
            targets.append(TargetVehicle(nation_dir.name, vehicle_dir.name, vehicle_dir, model_names))
    return targets


def build_collision_replacements(
    targets: list[TargetVehicle],
    donors: list[StockDonor],
    *,
    seed: Optional[int] = None,
) -> list[Replacement]:
    if not donors:
        raise ValueError("No valid stock collision_client donor models found in old-client packages")

    rng = random.Random(seed)
    replacements: list[Replacement] = []
    for target in targets:
        candidates = [
            donor for donor in donors
            if donor.vehicle_id.casefold() != target.vehicle_id.casefold()
        ]
        if not candidates:
            candidates = list(donors)

        ranked = []
        for donor in candidates:
            overlap = target.model_names & set(donor.models)
            ranked.append((len(overlap), donor))
        best_score = max(score for score, _donor in ranked)
        best = [donor for score, donor in ranked if score == best_score]
        donor = rng.choice(best)

        if target.model_names:
            selected = sorted(target.model_names & set(donor.models))
        else:
            # A custom model without generated collision descriptors gets a
            # complete donor set, making the client attempt to load collision.
            selected = sorted(donor.models)

        if not selected:
            # No filename matched. Add the donor's descriptors so the test is
            # still observable in the client and record this as an unpaired set.
            selected = sorted(donor.models)

        matched = sorted(target.model_names & set(donor.models))
        files = [(donor.models[name].relative_path, donor.models[name].payload) for name in selected]
        replacements.append(Replacement(target, donor, selected, files, matched))
    return replacements


def apply_collision_replacements(
    replacements: list[Replacement],
    *,
    output_dir: Path,
    res_mods_version: Path,
    dry_run: bool = False,
) -> dict:
    report = {"vehicles": [], "files_written": 0, "errors": []}
    for replacement in replacements:
        vehicle_record = {
            "target": f"{replacement.target.nation}/{replacement.target.vehicle_id}",
            "donor": replacement.donor.key,
            "matched_model_names": replacement.matched_names,
            "model_names_installed": replacement.selected_names,
            "used_all_donor_models": not bool(replacement.matched_names),
        }
        output_collision = replacement.target.root / BRANCH
        installed_collision = (
            res_mods_version / "vehicles" / replacement.target.nation
            / replacement.target.vehicle_id / BRANCH
        )
        try:
            for relative_name, payload in replacement.files:
                relative = PurePosixPath(relative_name)
                if relative.is_absolute() or ".." in relative.parts:
                    raise ValueError(f"Unsafe donor model path: {relative_name}")
                output_path = output_collision.joinpath(*relative.parts)
                installed_path = installed_collision.joinpath(*relative.parts)
                if not dry_run:
                    merge_files._atomic_write(output_path, payload)
                    merge_files._atomic_write(installed_path, payload)
                report["files_written"] += 1
            report["vehicles"].append(vehicle_record)
            print(
                f"[COLLISION PROBE] {vehicle_record['target']} <- {vehicle_record['donor']}: "
                f"{len(replacement.files)} model descriptor(s)"
            )
        except (OSError, ValueError) as exc:
            vehicle_record["error"] = f"{type(exc).__name__}: {exc}"
            report["errors"].append(vehicle_record)
            print(f"[ERROR] {vehicle_record['target']}: {exc}", file=sys.stderr)

    report["files_written"] = 0 if dry_run else report["files_written"]
    report["dry_run"] = dry_run
    return report


def run(*, seed: Optional[int] = None, dry_run: bool = False, skip_merge: bool = False) -> int:
    if not skip_merge and not dry_run:
        print("[MERGE] Running the regular resource/component merge first")
        merge_result = merge_files.run()
        if merge_result != 0:
            print(f"[FATAL] Regular merge failed with exit code {merge_result}; collision probe skipped", file=sys.stderr)
            return merge_result
    elif dry_run and not skip_merge:
        print("[DRY RUN] Skipping regular merge; only previewing collision donor selection")

    output_dir = merge_files.OUTPUT_DIR
    res_mods_version = merge_files.RES_MODS_VERSION
    if not output_dir.is_dir():
        print(f"[FATAL] Converted output not found: {output_dir}", file=sys.stderr)
        return 2
    if not res_mods_version.is_dir():
        print(f"[FATAL] res_mods version folder not found: {res_mods_version}", file=sys.stderr)
        return 2

    targets = discover_target_vehicles(output_dir)
    if not targets:
        print("[FATAL] No converted custom vehicle folders found in output/vehicles", file=sys.stderr)
        return 2

    print(f"[INFO] Custom vehicle targets: {len(targets)}")
    donors = index_stock_collision_models(merge_files.OLD_PACKAGES_DIR)
    print(f"[INFO] Valid stock donors: {len(donors)}")
    replacements = build_collision_replacements(targets, donors, seed=seed)
    report = apply_collision_replacements(
        replacements,
        output_dir=output_dir,
        res_mods_version=res_mods_version,
        dry_run=dry_run,
    )
    report.update({
        "seed": seed,
        "stock_donors_available": len(donors),
        "custom_vehicles_found": len(targets),
        "regular_merge_was_run": not skip_merge,
        "warning": (
            "Test-only: collision_client model descriptors point to stock vehicle collision visuals/BSP2. "
            "Run run_legacy_convert.py and merge_files.py again to restore generated collision descriptors."
        ),
    })
    report_path = output_dir / "collision_probe_report.json"
    if not dry_run:
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if report["errors"] else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Install stock collision descriptors for a client-side load test")
    parser.add_argument("--seed", type=int, default=None, help="Reproducible random seed for donor selection")
    parser.add_argument("--dry-run", action="store_true", help="Select donors and report without writing files")
    parser.add_argument("--skip-merge", action="store_true", help="Do not run merge_files.py before the probe")
    args = parser.parse_args()
    return run(seed=args.seed, dry_run=args.dry_run, skip_merge=args.skip_merge)


if __name__ == "__main__":
    raise SystemExit(main())
