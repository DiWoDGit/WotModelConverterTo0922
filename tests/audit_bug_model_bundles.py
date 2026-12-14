from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

import sys

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from modules.conversion import _convert_one_vehicle


def _safe_target(root: Path, relative: str) -> Path:
    pure = PurePosixPath(relative.replace("\\", "/"))
    if pure.is_absolute() or ".." in pure.parts:
        raise ValueError(f"unsafe archive member path: {relative!r}")
    target = root.joinpath(*pure.parts)
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _read_matching(
    source_index: dict[str, list[tuple[Path, str]]],
    key: str,
    expected_hash: str | None,
) -> tuple[bytes | None, str | None]:
    for archive_path, member in source_index.get(key.casefold(), []):
        try:
            with zipfile.ZipFile(archive_path, "r") as archive:
                payload = archive.read(member)
        except (OSError, KeyError, RuntimeError, zipfile.BadZipFile):
            continue
        actual = _sha256(payload)
        if expected_hash is None or actual.casefold() == expected_hash.casefold():
            return payload, None
    if source_index.get(key.casefold()):
        return None, "present in bundles, but no copy matches the manifest SHA-256"
    return None, "not present in any bundle"


def _build_indexes(bundle_dir: Path):
    per_vehicle: dict[str, dict[str, list[tuple[Path, str]]]] = {}
    global_paths: dict[str, list[tuple[Path, str]]] = {}
    shared_archives: list[tuple[Path, str]] = []
    bundle_paths = sorted(bundle_dir.glob("bundle_*.zip"), key=lambda p: p.name.casefold())

    if not bundle_paths:
        raise FileNotFoundError(f"no bundle_*.zip archives in {bundle_dir}")

    for bundle_path in bundle_paths:
        with zipfile.ZipFile(bundle_path, "r") as archive:
            for info in archive.infolist():
                if info.is_dir():
                    continue
                parts = PurePosixPath(info.filename.replace("\\", "/")).parts
                if len(parts) == 1 and parts[0].casefold() in {
                    "_shared.zip", "_shared.dds.zip"
                }:
                    shared_archives.append((bundle_path, info.filename))
                    continue
                if len(parts) < 2:
                    continue

                vehicle_id = parts[0]
                relative = PurePosixPath(*parts[1:]).as_posix()
                vehicle_key = vehicle_id.casefold()
                relative_key = relative.casefold()
                per_vehicle.setdefault(vehicle_key, {}).setdefault(
                    relative_key, []
                ).append((bundle_path, info.filename))
                global_paths.setdefault(relative_key, []).append(
                    (bundle_path, info.filename)
                )

    return bundle_paths, per_vehicle, global_paths, shared_archives


def _read_manifest(
    vehicle_key: str,
    per_vehicle: dict[str, dict[str, list[tuple[Path, str]]]],
) -> tuple[str, dict, bytes] | None:
    sources = per_vehicle.get(vehicle_key, {}).get("sha.json", [])
    for archive_path, member in sources:
        try:
            with zipfile.ZipFile(archive_path, "r") as archive:
                payload = archive.read(member)
            manifest = json.loads(payload.decode("utf-8"))
        except (OSError, KeyError, UnicodeDecodeError, json.JSONDecodeError,
                RuntimeError, zipfile.BadZipFile):
            continue
        if isinstance(manifest, dict) and isinstance(manifest.get("files"), dict):
            model_id = str(manifest.get("metadata", {}).get("model_id") or vehicle_key)
            return model_id, manifest, payload
    return None


def _candidate_score(item: tuple[str, dict, bytes]):
    model_id, manifest, _payload = item
    files = manifest.get("files", {})
    suffixes = {PurePosixPath(str(name)).suffix.casefold() for name in files}
    return (
        -int(bool(manifest.get("shared_textures"))),
        -int(".havok" in suffixes),
        -int(".model" in suffixes),
        -len(files),
        model_id.casefold(),
    )


def audit(bundle_dir: Path, limit: int, report_path: Path) -> dict:
    bundle_paths, per_vehicle, global_paths, shared_archives = _build_indexes(bundle_dir)

    manifests = []
    for vehicle_key in sorted(per_vehicle):
        record = _read_manifest(vehicle_key, per_vehicle)
        if record is None:
            continue
        model_id, manifest, payload = record
        files = manifest.get("files", {})
        suffixes = {PurePosixPath(str(name)).suffix.casefold() for name in files}
        if files and suffixes.intersection({
            ".model", ".visual_processed", ".primitives_processed", ".havok", ".track"
        }):
            manifests.append((model_id, manifest, payload))

    selected = sorted(manifests, key=_candidate_score)[:max(1, limit)]
    result = {
        "bundle_count": len(bundle_paths),
        "bundle_bytes": sum(path.stat().st_size for path in bundle_paths),
        "models_with_manifests": len(manifests),
        "shared_archives_found": len(shared_archives),
        "selected_model_ids": [item[0] for item in selected],
        "vehicles": [],
    }

    with tempfile.TemporaryDirectory(prefix="wot_bug_bundle_audit_") as temp_name:
        temporary = Path(temp_name)
        extracted_dir = temporary / "Extracted"
        converted_dir = temporary / "Converted"
        extracted_dir.mkdir(parents=True, exist_ok=True)
        converted_dir.mkdir(parents=True, exist_ok=True)

        shared_path = extracted_dir / "_shared.zip"
        shared_members: set[str] = set()
        if shared_archives:
            archive_path, member = shared_archives[0]
            with zipfile.ZipFile(archive_path, "r") as outer:
                shared_path.write_bytes(outer.read(member))
            try:
                with zipfile.ZipFile(shared_path, "r") as shared:
                    shared_members = {
                        info.filename.casefold()
                        for info in shared.infolist()
                        if not info.is_dir()
                    }
            except zipfile.BadZipFile:
                shared_path.unlink(missing_ok=True)
                shared_members = set()

        for model_id, manifest, manifest_payload in selected:
            model_result = {
                "model_id": model_id,
                "manifest_files": len(manifest.get("files", {})),
                "shared_texture_refs": len(manifest.get("shared_textures", {})),
                "missing_files": [],
                "missing_shared_textures": [],
            }
            source = extracted_dir / model_id
            source.mkdir(parents=True, exist_ok=True)

            for relative, expected_hash in sorted(
                manifest.get("files", {}).items(),
                key=lambda item: str(item[0]).casefold(),
            ):
                relative = str(relative)
                payload, error = _read_matching(
                    per_vehicle.get(model_id.casefold(), {}),
                    relative,
                    str(expected_hash),
                )
                if payload is None:
                    model_result["missing_files"].append({
                        "path": relative, "reason": error,
                    })
                    continue
                _safe_target(source, relative).write_bytes(payload)

            recovered_shared: dict[str, bytes] = {}
            available_shared: dict[str, str] = {}
            for relative, expected_hash in sorted(
                manifest.get("shared_textures", {}).items(),
                key=lambda item: str(item[0]).casefold(),
            ):
                relative = str(relative)
                expected_hash = str(expected_hash)
                found = False

                if shared_path.is_file() and relative.casefold() in shared_members:
                    try:
                        with zipfile.ZipFile(shared_path, "r") as shared:
                            info_name = next(
                                info.filename for info in shared.infolist()
                                if not info.is_dir()
                                and info.filename.casefold() == relative.casefold()
                            )
                            payload = shared.read(info_name)
                        if _sha256(payload).casefold() == expected_hash.casefold():
                            found = True
                    except (OSError, KeyError, StopIteration, RuntimeError, zipfile.BadZipFile):
                        found = False

                if not found:
                    payload, error = _read_matching(global_paths, relative, expected_hash)
                    if payload is not None:
                        recovered_shared[relative] = payload
                        found = True
                    else:
                        model_result["missing_shared_textures"].append({
                            "path": relative, "reason": error,
                        })
                if found:
                    available_shared[relative] = expected_hash

            if recovered_shared:
                mode = "a" if shared_path.is_file() else "w"
                with zipfile.ZipFile(shared_path, mode, compression=zipfile.ZIP_STORED) as shared:
                    existing = {
                        name.casefold() for name in shared.namelist()
                    }
                    for relative, payload in recovered_shared.items():
                        if relative.casefold() not in existing:
                            shared.writestr(relative, payload, compress_type=zipfile.ZIP_STORED)

            # Preserve only shared references whose exact payload and SHA-256 were
            # found. Missing shared files are recorded above; omitting those refs
            # only in this temporary diagnostic manifest lets us test the model
            # binaries without weakening the production converter.
            diagnostic_manifest = dict(manifest)
            diagnostic_manifest["shared_textures"] = available_shared
            _safe_target(source, "sha.json").write_text(
                json.dumps(diagnostic_manifest, ensure_ascii=False, sort_keys=True),
                encoding="utf-8",
            )

            if model_result["missing_files"]:
                model_result["conversion"] = {
                    "status": "not_run",
                    "reason": "one or more manifest-listed model files are missing or fail SHA-256",
                }
            else:
                if model_result["missing_shared_textures"]:
                    model_result["diagnostic_only"] = True
                    model_result["diagnostic_note"] = (
                        "The conversion ran with missing shared texture references omitted only "
                        "from the temporary diagnostic manifest. Such output is not a complete "
                        "game-ready vehicle until those exact textures are restored."
                    )
                conversion = _convert_one_vehicle(
                    str(extracted_dir), str(converted_dir), model_id, True
                )
                model_result["conversion"] = conversion
                report_file = converted_dir / "_reports" / f"{model_id}.json"
                if report_file.is_file():
                    try:
                        model_result["conversion_report"] = json.loads(
                            report_file.read_text(encoding="utf-8")
                        )
                    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                        pass

            result["vehicles"].append(model_result)
            print(json.dumps(model_result, ensure_ascii=False, sort_keys=True))

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Reassemble and audit representative models in Output/Bug bundles."
    )
    parser.add_argument("--bundles", type=Path, default=Path("Output/Bug"))
    parser.add_argument("--limit", type=int, default=4)
    parser.add_argument(
        "--report",
        type=Path,
        default=Path("bug-model-bundle-audit.json"),
    )
    args = parser.parse_args()
    result = audit(args.bundles, args.limit, args.report)
    print(json.dumps({
        "bundle_count": result["bundle_count"],
        "models_with_manifests": result["models_with_manifests"],
        "selected_model_ids": result["selected_model_ids"],
        "report": str(args.report),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
