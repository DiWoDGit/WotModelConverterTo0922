# -*- coding: utf-8 -*-
"""Сканирует WoT .pkg и создаёт gen_input.csv со списком ID машин.

Запуск: двойной щелчок / python scan_vehicle_ids.py.
Путь к игре намеренно фиксирован: C:\\Games\\Tanki\\res\\packages.

В CSV попадают только ID танков: папки карт, общие текстуры, insignia,
inscriptions и расширения XML в ID не попадают.
"""
from __future__ import annotations

import csv
import re
import sys
import zipfile
from collections import Counter
from pathlib import Path, PurePosixPath

PACKAGES_PATH = Path(r"C:\Games\Tanki\res\packages")
OUTPUT_CSV = Path(__file__).resolve().with_name("gen_input.csv")

# Реальные WoT vehicle IDs имеют буквенный код нации/семейства и цифровой
# номер: R144_K_91, A103_T71E1, Ch19_121, Un02_Merkava_LP и т.п.
# Это намеренно не пропускает названия карт вроде 108_normandy_nom и общие
# каталоги ресурсов вроде 3Dst_shared_textures.
VEHICLE_ID_RE = re.compile(
    r"^[A-Za-z]{1,4}\d{1,5}(?:[_-][A-Za-z0-9][A-Za-z0-9_-]*)?$"
)

VEHICLE_BRANCHES = {"normal", "crash", "track", "collision_client"}
VEHICLE_RESOURCE_EXTENSIONS = {
    ".model", ".visual_processed", ".primitives_processed", ".havok",
    ".vt", ".track", ".dds", ".xml",
}
SKIN_COMPONENTS = {"_skins", "skin", "skins", "camouflage"}
GLOBAL_NON_VEHICLE_DIRS = {
    "maps", "map", "shared", "shared_textures", "3dst_shared_textures",
    "tracks", "inscriptions", "insignia", "environment", "gui", "interface",
    "scripts", "components", "list", "observer", "common",
}

# Ссылки на ресурсы в XML/DataSection вида vehicles/chinese/A103_T71E1/normal/...
VEHICLE_PATH_RE = re.compile(
    rb"(?i)(?:^|[^A-Za-z0-9_])vehicles[\\/][A-Za-z0-9_-]+[\\/]"
    rb"([A-Za-z]{1,4}\d{1,5}(?:[_-][A-Za-z0-9][A-Za-z0-9_-]*)?)(?=[\\/])"
)


def clean_parts(name: str) -> tuple[str, ...]:
    return tuple(p for p in name.replace("\\", "/").split("/") if p not in ("", "."))


def canonical_vehicle_id(value: str) -> str | None:
    """Return a clean extensionless vehicle ID, otherwise None."""
    candidate = value.strip().strip("\ufeff")
    if not VEHICLE_ID_RE.fullmatch(candidate):
        return None
    if candidate.casefold() in GLOBAL_NON_VEHICLE_DIRS:
        return None
    return candidate


def is_excluded_path(parts: tuple[str, ...]) -> bool:
    lowered = {p.casefold() for p in parts}
    return bool(lowered & SKIN_COMPONENTS)


def vehicle_id_from_resource_path(parts: tuple[str, ...]) -> set[str]:
    """Find only a tank root that owns a real vehicle-branch resource.

    Accepted layouts:
      vehicles/<nation>/<ID>/<normal|crash|track|collision_client>/...
      <ID>/<normal|crash|track|collision_client>/... (extracted tree)
      new/<ID>/<branch>/... (comparison archive)

    A token such as "normal" elsewhere in a map/shared directory is not enough:
    the parent component must also look exactly like a WoT vehicle ID.
    """
    if len(parts) < 3 or is_excluded_path(parts):
        return set()
    lowered_parts = tuple(p.casefold() for p in parts)
    if "vehicles" not in lowered_parts and lowered_parts[0] in GLOBAL_NON_VEHICLE_DIRS:
        return set()
    suffix = PurePosixPath(parts[-1]).suffix.casefold()
    if suffix not in VEHICLE_RESOURCE_EXTENSIONS:
        return set()

    result: set[str] = set()
    lowered = tuple(p.casefold() for p in parts)
    for index, component in enumerate(lowered[:-1]):
        if component not in VEHICLE_BRANCHES or index < 1:
            continue
        candidate = canonical_vehicle_id(parts[index - 1])
        if candidate is None:
            continue

        # When a "vehicles" root is present, require the normal nation/ID
        # hierarchy. This prevents unrelated trees from being misclassified.
        vehicle_root_indexes = [i for i, p in enumerate(lowered[:index]) if p == "vehicles"]
        if vehicle_root_indexes:
            vehicle_root = vehicle_root_indexes[-1]
            if index - 1 < vehicle_root + 2:
                continue
            nation = lowered[index - 2] if index >= 2 else ""
            if nation in GLOBAL_NON_VEHICLE_DIRS:
                continue
        result.add(candidate)
    return result


def ids_from_script_xml_path(parts: tuple[str, ...]) -> set[str]:
    """A tank definition such as scripts/A103_T71E1.xml contributes its stem."""
    if len(parts) < 2:
        return set()
    lowered = tuple(p.casefold() for p in parts)
    if "scripts" not in lowered[:-1]:
        return set()
    stem = PurePosixPath(parts[-1]).stem
    candidate = canonical_vehicle_id(stem)
    return {candidate} if candidate else set()


def ids_from_xml_payload(payload: bytes) -> set[str]:
    """Extract extensionless tank IDs from explicit vehicle-resource paths."""
    result: set[str] = set()
    for match in VEHICLE_PATH_RE.findall(payload):
        try:
            raw_id = match.decode("ascii", errors="strict")
        except UnicodeDecodeError:
            continue
        candidate = canonical_vehicle_id(raw_id)
        if candidate:
            result.add(candidate)
    return result


def scan_packages(packages_dir: Path) -> tuple[set[str], Counter[str]]:
    packages = sorted(
        (p for p in packages_dir.rglob("*") if p.is_file() and p.suffix.casefold() == ".pkg"),
        key=lambda p: p.as_posix().casefold(),
    )
    if not packages:
        raise FileNotFoundError(f"В папке не найдены *.pkg: {packages_dir}")

    # Keep one canonical spelling per case-insensitive ID.
    found_ids: dict[str, str] = {}
    counts: Counter[str] = Counter()

    for package in packages:
        try:
            with zipfile.ZipFile(package, "r") as archive:
                for info in archive.infolist():
                    if info.is_dir():
                        continue
                    member = info.filename.replace("\\", "/").lstrip("/")
                    parts = clean_parts(member)
                    if not parts or is_excluded_path(parts):
                        continue

                    suffix = PurePosixPath(member).suffix.casefold()
                    path_ids = vehicle_id_from_resource_path(parts)
                    if path_ids:
                        for model_id in path_ids:
                            found_ids.setdefault(model_id.casefold(), model_id)
                        if suffix == ".model":
                            counts["model_resources"] += 1
                        elif suffix == ".track":
                            counts["track_resources"] += 1
                        else:
                            counts["vehicle_branch_resources"] += 1

                    if suffix == ".xml":
                        # Tank XML definition paths and packed DataSection payloads
                        # both contribute the same extensionless vehicle ID.
                        xml_ids = ids_from_script_xml_path(parts)
                        try:
                            payload = archive.read(info)
                        except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
                            print(
                                f"[WARN] Не удалось прочитать XML {package.name}::{member}: {exc}",
                                file=sys.stderr,
                            )
                        else:
                            xml_ids |= ids_from_xml_payload(payload)
                        if xml_ids:
                            for model_id in xml_ids:
                                found_ids.setdefault(model_id.casefold(), model_id)
                            counts["xml_files_with_ids"] += 1
                            counts["xml_ids"] += len(xml_ids)
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            print(f"[WARN] Не удалось просканировать {package}: {exc}", file=sys.stderr)

    counts["packages"] = len(packages)
    counts["unique_ids"] = len(found_ids)
    return set(found_ids.values()), counts


def main() -> int:
    if not PACKAGES_PATH.is_dir():
        raise SystemExit(
            "Не найдена папка с игровыми пакетами:\n"
            f"{PACKAGES_PATH}\n\n"
            "Проверь, что игра установлена в C:\\Games\\Tanki."
        )

    model_ids, counts = scan_packages(PACKAGES_PATH)
    with OUTPUT_CSV.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["model_id"])
        for model_id in sorted(model_ids, key=str.casefold):
            writer.writerow([model_id])

    print(f"Пакеты: {counts['packages']}")
    print(f"Ресурсы .model: {counts['model_resources']}")
    print(f"Ресурсы track: {counts['track_resources']}")
    print(f"Другие ресурсы в ветках машин: {counts['vehicle_branch_resources']}")
    print(f"XML-файлы с ID машин: {counts['xml_files_with_ids']}")
    print(f"Найдено ID по XML: {counts['xml_ids']}")
    print(f"Всего уникальных ID: {counts['unique_ids']}")
    print(f"Создан файл: {OUTPUT_CSV}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
