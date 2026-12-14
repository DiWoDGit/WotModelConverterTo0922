from __future__ import annotations

import contextlib
import csv
import io
import json
import hashlib
import math
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import webbrowser
import zipfile
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qs, unquote, urlsplit

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ASSET_DIR = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules import config, extractor, conversion, packaging, model_converter, pack_engine
from modules.localization import read_po, write_po

VEHICLE_RES_DIR = config.OUTPUT_DIR / "VehicleRes"
PREPARED_DIR = config.OUTPUT_DIR / "Prepared"
LEGACY_VALIDATED_DIR = config.OUTPUT_DIR / "Validated"
VALIDATED_DIR = VEHICLE_RES_DIR  # Backwards-compatible name for the editable archive stage.
_LEGACY_VALIDATED_MIGRATED = False
ID_GRID_DIR = ASSET_DIR / "data" / "tech_trees"
SETTINGS_FILE = ASSET_DIR / "settings.json"
LOG_FILE = ASSET_DIR / "asset_editor.log"
EDITOR_MEMBER = "editor.json"
TIER_PRICE_DEFAULTS = {
    1: {"credits": 0, "gold": 2000, "crystal": 1000, "experience": 0},
    2: {"credits": 3000, "gold": 2500, "crystal": 1500, "experience": 500},
    3: {"credits": 12000, "gold": 3000, "crystal": 2000, "experience": 3000},
    4: {"credits": 60000, "gold": 3500, "crystal": 2500, "experience": 11000},
    5: {"credits": 300000, "gold": 4500, "crystal": 3000, "experience": 18000},
    6: {"credits": 560000, "gold": 6000, "crystal": 4500, "experience": 29000},
    7: {"credits": 1050000, "gold": 8000, "crystal": 6000, "experience": 44000},
    8: {"credits": 2100000, "gold": 11000, "crystal": 8000, "experience": 65000},
    9: {"credits": 3050000, "gold": 17500, "crystal": 12000, "experience": 77000},
    10: {"credits": 6100000, "gold": 25000, "crystal": 15000, "experience": 90000},
}
SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,100}$")
LOCAL_REF = re.compile(r"#([A-Za-z0-9_.-]+):([A-Za-z0-9_.-]+)")
NATIONS = [
    ("usa", "США"), ("germany", "Германия"), ("ussr", "СССР"),
    ("china", "Китай"), ("france", "Франция"), ("uk", "Великобритания"),
    ("japan", "Япония"), ("czech", "Чехословакия"), ("sweden", "Швеция"),
    ("poland", "Польша"), ("italy", "Италия"),
]
MODULE_CATEGORIES = {
    "hull": "Корпус", "chassis": "Шасси", "engines": "Двигатели",
    "fueltanks": "Топливные баки", "guns": "Орудия", "radios": "Радиостанции",
    "shells": "Снаряды", "turrets": "Башни",
}
ROLE_NAMES = {
    "lightTank": "Лёгкий танк", "mediumTank": "Средний танк",
    "heavyTank": "Тяжёлый танк", "AT-SPG": "ПТ-САУ", "SPG": "САУ",
}
LOCK = threading.RLock()
SOURCE_ICON_LOCK = threading.RLock()
SOURCE_ICON_CACHE: dict[tuple[str, str], dict] = {}
JOB = {
    "running": False, "name": "", "state": "idle", "started": None,
    "finished": None, "result": None, "error": None, "log": [],
}
SETTINGS = {
    "ru_client": str(config.RU_CLIENT_PATH),
    "eu_client": str(config.EU_CLIENT_PATH),
    "legacy_client": str(config.LEGACY_CLIENT_PATH),
    "priority": config.PRIORITY,
    "host": "127.0.0.1",
    "port": 8765,
}


def _safe_id(value: str) -> str:
    value = str(value or "").strip()
    if not SAFE_ID.fullmatch(value):
        raise ValueError(f"Недопустимый ID: {value!r}")
    return value


def _load_settings() -> None:
    global SETTINGS
    if SETTINGS_FILE.is_file():
        try:
            stored = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if isinstance(stored, dict):
                SETTINGS.update({key: value for key, value in stored.items() if key in SETTINGS})
        except (OSError, ValueError):
            pass
    _apply_settings()


def _apply_settings() -> None:
    config.RU_CLIENT_PATH = Path(SETTINGS["ru_client"]).expanduser()
    config.EU_CLIENT_PATH = Path(SETTINGS["eu_client"]).expanduser()
    config.PRIORITY = str(SETTINGS.get("priority", "RU")).upper()
    config.RU_PACKAGES_PATH = config.RU_CLIENT_PATH / config.PACKAGES_RELATIVE_PATH
    config.EU_PACKAGES_PATH = config.EU_CLIENT_PATH / config.PACKAGES_RELATIVE_PATH
    config.RU_LOCALIZATION_PATH = (
        config.RU_CLIENT_PATH / "res" / "text" / "ru" / "lc_messages"
    )
    config.EU_LOCALIZATION_PATH = (
        config.EU_CLIENT_PATH / "res" / "text" / "ru" / "lc_messages"
    )
    config.LEGACY_CLIENT_PATH = Path(SETTINGS["legacy_client"]).expanduser()
    config.LEGACY_RES_MODS_VERSION = (
        config.LEGACY_CLIENT_PATH / "res_mods" / "0.9.22.0.1"
    )


def _clear_source_icon_cache() -> None:
    with SOURCE_ICON_LOCK:
        SOURCE_ICON_CACHE.clear()


def _source_icon_index(client_name: str) -> dict:
    client_name = str(client_name or "").upper()
    if client_name not in {"RU", "EU"}:
        raise FileNotFoundError("Не удалось определить клиент-источник машины")
    client_path = config.RU_CLIENT_PATH if client_name == "RU" else config.EU_CLIENT_PATH
    cache_key = (client_name, str(client_path))
    with SOURCE_ICON_LOCK:
        cached = SOURCE_ICON_CACHE.get(cache_key)
        if cached is not None:
            return cached
        assignments = extractor.read_extract_sources(config.EXTRACT_CSV)
        model_ids = [
            model_id for model_id, assigned_client in assignments.values()
            if assigned_client == client_name
        ]
        packages = extractor._packages(client_path)
        if not packages:
            raise FileNotFoundError(
                f"Не найдены пакеты клиента {client_name}: {client_path}"
            )
        index = model_converter.build_vehicle_icon_index(packages, model_ids)
        SOURCE_ICON_CACHE[cache_key] = index
        return index


def _source_icon_payload(model_id: str) -> tuple[bytes, str]:
    assignments = extractor.read_extract_sources(config.EXTRACT_CSV)
    assignment = assignments.get(str(model_id).casefold())
    if not assignment:
        raise FileNotFoundError(f"{model_id}: отсутствует в extract.csv")
    canonical_id, client_name = assignment
    records = _source_icon_index(client_name).get(canonical_id.casefold(), [])
    kind_order = {"interface": 0, "small": 1, "contour": 2}
    records = sorted(
        records,
        key=lambda item: (
            kind_order.get(item[2], 3),
            len(item[1]),
            item[1].casefold(),
        ),
    )
    for package, member, _kind in records:
        try:
            with zipfile.ZipFile(package, "r") as archive:
                return archive.read(member), member
        except (OSError, KeyError, RuntimeError, zipfile.BadZipFile):
            continue
    raise FileNotFoundError(
        f"В пакетах клиента {client_name} не найдена иконка {canonical_id}"
    )


def _save_settings(data: dict) -> dict:
    allowed = {"ru_client", "eu_client", "legacy_client", "priority"}
    for key in allowed:
        if key in data and str(data[key]).strip():
            SETTINGS[key] = str(data[key]).strip()
    if SETTINGS["priority"] not in {"RU", "EU"}:
        raise ValueError("Приоритет клиента должен быть RU или EU")
    _apply_settings()
    _clear_source_icon_cache()
    SETTINGS_FILE.write_text(
        json.dumps(SETTINGS, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return SETTINGS.copy()


def _prices_for_tier(tier) -> dict:
    try:
        level = max(1, min(10, int(float(tier or 1))))
    except (TypeError, ValueError):
        level = 1
    return dict(TIER_PRICE_DEFAULTS[level])


def _normalise_editor_economy(editor: dict) -> dict:
    prices = _prices_for_tier(editor.get("tier"))
    stored = editor.get("prices")
    if isinstance(stored, dict):
        for currency in prices:
            try:
                prices[currency] = max(0, int(float(stored.get(currency, prices[currency]))))
            except (TypeError, ValueError):
                pass
    currency = str(editor.get("purchaseCurrency") or "experience").casefold()
    if currency not in prices:
        currency = "experience"
    editor["prices"] = prices
    editor["purchaseCurrency"] = currency
    editor["purchasePrice"] = prices[currency]
    try:
        editor["researchExperience"] = max(0, int(float(editor.get("researchExperience", prices["experience"]))))
    except (TypeError, ValueError):
        editor["researchExperience"] = prices["experience"]
    return editor


def _list_member(names, model_id: str) -> str:
    available = {str(name).casefold(): str(name) for name in names}
    preferred = f"_lists/{model_id}.xml".casefold()
    if preferred in available:
        return available[preferred]
    for name in names:
        path = PurePosixPath(str(name))
        if (len(path.parts) >= 2 and path.parent.name.casefold() == "_lists"
                and path.stem.casefold() == str(model_id).casefold()):
            return str(name)
    return available.get("list.xml", "")


def _vehicle_list_entry(root: ET.Element | None, model_id: str) -> ET.Element | None:
    if root is None:
        return None
    if _module_id(root).casefold() == str(model_id).casefold():
        return root
    for node in list(root):
        if _module_id(node).casefold() == str(model_id).casefold():
            return node
    children = list(root)
    if len(children) == 1 and _local_name(children[0].tag) != "nodes":
        return children[0]
    return root


def _set_purchase_price(entry: ET.Element | None, editor: dict) -> bool:
    if entry is None:
        return False
    currency = str(editor.get("purchaseCurrency") or "experience").casefold()
    if currency not in {"credits", "gold", "crystal", "experience"}:
        currency = "experience"
    prices = editor.get("prices")
    value = prices.get(currency) if isinstance(prices, dict) else editor.get("purchasePrice", 0)
    if currency == "experience":
        value = 0
    try:
        value = max(0, int(float(value or 0)))
    except (TypeError, ValueError):
        value = 0
    node = next((x for x in entry.iter() if _local_name(x.tag) == "price"), None)
    if node is None:
        node = ET.SubElement(entry, "price")
    node.text = str(value)
    for child in list(node):
        if _local_name(child.tag) in {"gold", "crystal"}:
            node.remove(child)
    if currency in {"gold", "crystal"}:
        ET.SubElement(node, currency)
    return True


def _read_manifest(archive: zipfile.ZipFile, member: str = "sha.json") -> dict:
    try:
        value = json.loads(archive.read(member).decode("utf-8"))
        return value if isinstance(value, dict) else {}
    except (KeyError, UnicodeDecodeError, ValueError):
        return {}


def _read_editor(archive: zipfile.ZipFile) -> dict:
    try:
        value = json.loads(archive.read(EDITOR_MEMBER).decode("utf-8"))
        return value if isinstance(value, dict) else {}
    except (KeyError, UnicodeDecodeError, ValueError):
        return {}


def _archive_files(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path, "r") as archive:
        files = {}
        for info in archive.infolist():
            if info.is_dir():
                continue
            member = PurePosixPath(info.filename)
            if member.is_absolute() or ".." in member.parts:
                raise ValueError(f"Небезопасный путь в архиве: {info.filename}")
            files[info.filename] = archive.read(info)
        return files


def _refresh_manifest(files: dict[str, bytes], manifest: dict | None = None) -> None:
    manifest = dict(manifest or {})
    manifest.setdefault("metadata", {})
    manifest["files"] = {
        name: hashlib.sha256(payload).hexdigest()
        for name, payload in files.items()
        if name != "sha.json"
    }
    files["sha.json"] = json.dumps(
        manifest, ensure_ascii=False, sort_keys=True, indent=2
    ).encode("utf-8")


def _write_stored_zip(target: Path, files: dict[str, bytes]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{target.stem}.", suffix=".tmp", dir=target.parent
    )
    os.close(fd)
    temporary = Path(temporary_name)
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_STORED) as archive:
            for name in sorted(files, key=str.casefold):
                safe = PurePosixPath(name)
                if safe.is_absolute() or ".." in safe.parts:
                    raise ValueError(f"Небезопасный путь: {name}")
                archive.writestr(name, files[name], compress_type=zipfile.ZIP_STORED)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def _xml_root(payload: bytes | None):
    if not payload:
        return None
    try:
        readable, _representation = extractor.xml.unpack_xml_with_namespace_recovery(payload)
        return ET.fromstring(readable)
    except Exception:
        try:
            return ET.fromstring(payload)
        except ET.ParseError:
            return None


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].split(":")[-1].casefold()


def _text_value(node: ET.Element, translations: dict) -> str:
    value = (node.text or "").strip()
    if not value:
        return ""
    match = LOCAL_REF.search(value)
    if match:
        translated = translations.get((match.group(1), match.group(2)))
        if translated:
            return str(translated).strip()
        # A localization reference is an identifier, not display text.
        return ""
    return value


def _find_text(roots, tags: set[str], translations: dict) -> str:
    for root in roots:
        if root is None:
            continue
        for node in root.iter():
            if _local_name(node.tag) in tags and not list(node):
                value = _text_value(node, translations)
                if value:
                    return value
    return ""


def _element_path(root: ET.Element, target: ET.Element) -> str:
    def walk(node: ET.Element, prefix: str):
        if node is target:
            return prefix
        for index, child in enumerate(list(node)):
            child_path = f"{prefix}/{index}" if prefix else str(index)
            found = walk(child, child_path)
            if found is not None:
                return found
        return None
    return walk(root, "") or ""


def _module_id(node: ET.Element) -> str:
    # Preserve case-sensitive XML tag IDs used for resource and module names.
    return node.tag.rsplit("}", 1)[-1].split(":")[-1]


def _module_name(node: ET.Element, translations: dict) -> str:
    for child in node.iter():
        if _local_name(child.tag) in {"userstring", "name", "shortname"} and child.text:
            value = _text_value(child, translations)
            if value:
                return value
    return _module_id(node)


def _inline_vehicle_documents(vehicle_root: ET.Element | None, translations: dict) -> dict:
    result: dict[str, list[dict]] = {}
    if vehicle_root is None:
        return result
    module_sections = {
        "chassis", "engines", "radios", "fueltanks",
        "turrets0", "turrets1", "turrets2", "turrets3",
    }
    hull_fields = [
        dict(field, path=f"vehicle/{field['path']}", xmlPath=f"vehicle-xml:{field['xmlPath']}")
        for field in _flatten_fields(vehicle_root, skip_root_children=module_sections)
    ]
    result["hull"] = [{
        "id": "hull", "name": "Параметры машины",
        "source": "vehicle", "fields": hull_fields,
        "links": {},
    }]
    for category, node in pack_engine._config_module_nodes(vehicle_root):
        category = str(category).casefold()
        prefix = _element_path(vehicle_root, node)
        if not prefix:
            continue
        fields = [
            dict(field, path=f"vehicle/{field['path']}", xmlPath=f"vehicle-xml:{field['xmlPath']}")
            for field in _flatten_fields(node, prefix)
        ]
        result.setdefault(category, []).append({
            "id": _module_id(node), "name": _module_name(node, translations),
            "source": "vehicle", "fields": fields,
            "links": _module_child_links(node, category),
        })
    return result

def _component_definition(
    component_files: dict[str, bytes] | None, category: str, module_id: str
) -> ET.Element | None:
    if not component_files or not module_id:
        return None
    member = f"components/{str(category).casefold()}.xml"
    root = _xml_root(component_files.get(member, b""))
    if root is None:
        return None
    shared = next(
        (node for node in list(root) if _local_name(node.tag) == "shared"),
        None,
    )
    candidates = list(shared) if shared is not None else [
        node for node in list(root)
        if _local_name(node.tag) not in {"ids", "icons", "xmlref"}
    ]
    match = next(
        (node for node in candidates
         if _module_id(node).casefold() == str(module_id).casefold()),
        None,
    )
    return match


def _vehicle_module_selections(
    vehicle_root: ET.Element | None,
    component_files: dict[str, bytes] | None = None,
) -> dict:
    selections = {}
    if vehicle_root is None:
        return selections

    def first_id(nodes):
        for node in nodes:
            if isinstance(node.tag, str):
                return _module_id(node)
        return ""

    def child_named(node: ET.Element | None, name: str):
        if node is None:
            return None
        return next(
            (child for child in list(node) if _local_name(child.tag) == name),
            None,
        )

    for section_name, category in (
        ("chassis", "chassis"), ("engines", "engines"),
        ("radios", "radios"), ("fuelTanks", "fueltanks"),
    ):
        section = next(
            (child for child in list(vehicle_root)
             if _local_name(child.tag) == section_name.casefold()),
            None,
        )
        if section is not None:
            module_id = first_id(list(section))
            if module_id:
                selections[category] = module_id

    for section_name in ("turrets0", "turrets1", "turrets2", "turrets3"):
        section = child_named(vehicle_root, section_name)
        if section is None or not list(section):
            continue
        turret_ref = list(section)[0]
        turret_id = _module_id(turret_ref)
        selections.setdefault("turrets", turret_id)
        turret_definition = _component_definition(
            component_files, "turrets", selections["turrets"]
        )
        if turret_definition is None or len(turret_definition) == 0:
            turret_definition = turret_ref
        guns = child_named(turret_definition, "guns")
        if guns is None or not list(guns):
            continue
        gun_ref = list(guns)[0]
        gun_id = _module_id(gun_ref)
        selections.setdefault("guns", gun_id)
        gun_definition = _component_definition(
            component_files, "guns", selections["guns"]
        )
        if gun_definition is None or len(gun_definition) == 0:
            gun_definition = gun_ref
        shell_section = child_named(gun_definition, "shells")
        if shell_section is not None and list(shell_section):
            selections.setdefault("shells", _module_id(list(shell_section)[0]))
    return selections



_FIELD_METADATA = {
    "weight": ("Масса", "Масса модуля в килограммах. Учитывается при расчёте нагрузки и подвижности."),
    "power": ("Мощность двигателя", "Мощность двигателя в лошадиных силах."),
    "enginepower": ("Мощность двигателя", "Мощность двигателя в лошадиных силах."),
    "firechance": ("Вероятность возгорания", "Вероятность возгорания двигателя при его повреждении."),
    "aimingtime": ("Время сведения", "Время, необходимое прицелу для сведения разброса."),
    "aimtime": ("Время сведения", "Время, необходимое прицелу для сведения разброса."),
    "reloadtime": ("Время перезарядки", "Время перезарядки орудия между выстрелами, в секундах."),
    "clipcapacity": ("Размер барабана", "Количество снарядов в одном барабане. Пустое поле означает, что параметр не задан."),
    "clipsize": ("Размер барабана", "Количество снарядов в одном барабане."),
    "clipreloadtime": ("Перезарядка барабана", "Время полной перезарядки барабана, в секундах."),
    "clipreload": ("Перезарядка барабана", "Время полной перезарядки барабана, в секундах."),
    "shellsperclip": ("Снарядов в барабане", "Число снарядов, заряжаемых в барабан."),
    "inclipreloadtime": ("Интервал между снарядами", "Время перезарядки между выстрелами внутри барабана."),
    "dispersion": ("Разброс орудия", "Точность орудия: величина разброса на дистанции 100 метров."),
    "caliber": ("Калибр", "Калибр ствола в миллиметрах."),
    "firerate": ("Скорострельность", "Количество выстрелов в минуту."),
    "rateoffire": ("Скорострельность", "Количество выстрелов в минуту."),
    "damage": ("Урон", "Урон снаряда за одно попадание, в единицах прочности."),
    "penetration": ("Бронепробиваемость", "Пробитие снаряда в миллиметрах брони."),
    "damagetype": ("Тип урона", "Тип наносимого снарядом урона."),
    "type": ("Тип снаряда", "Тип снаряда; конкретная механика зависит от значения XML."),
    "maxammo": ("Боекомплект", "Максимальное количество снарядов, доступных машине."),
    "moveuparc": ("Угол возвышения", "Максимальный угол подъёма орудия относительно горизонта."),
    "movedownarc": ("Угол склонения", "Максимальный угол опускания орудия относительно горизонта."),
    "mingunelevation": ("Минимальный угол орудия", "Нижний предел вертикальной наводки орудия."),
    "maxgunelevation": ("Максимальный угол орудия", "Верхний предел вертикальной наводки орудия."),
    "minpitch": ("Минимальный угол орудия", "Нижний предел вертикальной наводки орудия."),
    "maxpitch": ("Максимальный угол орудия", "Верхний предел вертикальной наводки орудия."),
    "traversespeed": ("Скорость поворота", "Скорость поворота ходовой части или башни, в градусах в секунду."),
    "rotationalspeed": ("Скорость поворота", "Скорость вращения указанного узла, обычно в градусах в секунду."),
    "viewrange": ("Обзор", "Дальность обнаружения целей в метрах."),
    "signalrange": ("Дальность связи", "Дальность связи радиостанции в метрах."),
    "loadlimit": ("Грузоподъёмность", "Максимальная допустимая масса машины с установленными модулями."),
    "maxload": ("Грузоподъёмность", "Максимальная допустимая масса машины с установленными модулями."),
    "speedlimit": ("Ограничение скорости", "Максимальная скорость движения, заданная для данного направления."),
    "maxspeed": ("Максимальная скорость", "Максимальная скорость движения машины."),
    "speedforward": ("Скорость вперёд", "Ограничение максимальной скорости движения вперёд."),
    "speedbackward": ("Скорость назад", "Ограничение максимальной скорости движения назад."),
    "hitpoints": ("Прочность модуля", "Количество единиц прочности модуля."),
    "health": ("Прочность", "Количество единиц прочности указанного объекта."),
    "maxhealth": ("Максимальная прочность", "Максимальное количество единиц прочности."),
    "armor": ("Броня", "Толщина брони в миллиметрах; значение используется для соответствующей бронеплиты."),
    "thickness": ("Толщина", "Толщина элемента, обычно бронеплиты, в миллиметрах."),
    "gunposition": ("Положение орудия", "Координаты точки установки орудия относительно родительской модели."),
    "position": ("Положение", "Координаты элемента относительно родительского узла или модели."),
    "userstring": ("Название", "Локализуемое отображаемое название модуля."),
    "name": ("Имя", "Идентификатор или название XML-элемента."),
}

def _field_display_metadata(name: str) -> tuple[str, str]:
    raw = str(name or "").strip()
    is_attribute = raw.startswith("@")
    key = re.sub(r"[^a-z0-9]", "", raw.lstrip("@").casefold())
    if key in _FIELD_METADATA:
        label, description = _FIELD_METADATA[key]
        return (f"Атрибут · {label}" if is_attribute else label, description)
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", raw.lstrip("@"))
    spaced = re.sub(r"[_\-]+", " ", spaced).strip()
    label = " ".join(part for part in spaced.split() if part).capitalize() or "Параметр"
    if is_attribute:
        label = f"Атрибут · {label}"
    return label, (
        f"Параметр XML «{raw}». Точное назначение зависит от типа модуля и соседних узлов; "
        "исходное имя сохранено для проверки совместимости."
    )


def _flatten_fields(
    root: ET.Element,
    parent: str = "",
    skip_root_children: set[str] | None = None,
    xml_parent: str = "",
) -> list[dict]:
    result = []
    skipped = {str(value).casefold() for value in (skip_root_children or set())}
    for attribute, value in root.attrib.items():
        path = f"{parent}/@attr:{attribute}" if parent else f"@attr:{attribute}"
        xml_path = f"{xml_parent}/@attr:{attribute}" if xml_parent else f"@attr:{attribute}"
        label, description = _field_display_metadata(f"@{attribute}")
        result.append({
            "path": path, "xmlPath": xml_path, "name": attribute,
            "value": str(value), "label": label, "description": description,
        })
    siblings = list(root)
    for index, node in enumerate(siblings):
        if not isinstance(node.tag, str):
            continue
        name = node.tag.rsplit("}", 1)[-1].split(":")[-1]
        if not parent and name.casefold() in skipped:
            continue
        path = f"{parent}/{index}" if parent else str(index)
        same_name_index = sum(
            1 for previous in siblings[:index]
            if isinstance(previous.tag, str) and _local_name(previous.tag) == name.casefold()
        )
        xml_segment = f"{name}[{same_name_index}]"
        xml_path = f"{xml_parent}/{xml_segment}" if xml_parent else xml_segment
        for attribute, value in node.attrib.items():
            label, description = _field_display_metadata(f"@{attribute}")
            result.append({
                "path": f"{path}/@attr:{attribute}",
                "xmlPath": f"{xml_path}/@attr:{attribute}",
                "name": attribute, "value": str(value),
                "label": label, "description": description,
            })
        if list(node):
            result.extend(_flatten_fields(node, path, xml_parent=xml_path))
        elif node.text and node.text.strip():
            label, description = _field_display_metadata(name)
            result.append({
                "path": path, "xmlPath": xml_path, "name": name,
                "value": node.text.strip(), "label": label,
                "description": description,
            })
    return result

def _set_index_path(root: ET.Element, path: str, value) -> bool:
    try:
        node = root
        parts = str(path).split("/")
        for part in parts:
            if part.startswith("@attr:"):
                attribute = part[len("@attr:"):]
                node.set(attribute, str(value))
                return True
            node = list(node)[int(part)]
        node.text = str(value)
        return True
    except (ValueError, IndexError, TypeError):
        return False


def _module_child_links(node: ET.Element, category: str) -> dict:
    category = str(category).casefold()
    child_name = "guns" if category == "turrets" else "shells" if category == "guns" else ""
    if not child_name:
        return {}
    container = next(
        (child for child in list(node) if _local_name(child.tag).casefold() == child_name),
        None,
    )
    if container is None:
        return {}
    return {child_name: [_module_id(child) for child in list(container) if isinstance(child.tag, str)]}


def _component_documents(files: dict[str, bytes], translations: dict | None = None) -> dict:
    translations = translations or {}
    components = {}
    for filename, payload in files.items():
        path = PurePosixPath(filename)
        if len(path.parts) != 2 or path.parts[0].casefold() != "components":
            continue
        category = path.stem.casefold()
        root = _xml_root(payload)
        if root is None:
            continue
        ids_section = next(
            (node for node in list(root) if _local_name(node.tag).casefold() == "ids"),
            None,
        )
        shared_section = next(
            (node for node in list(root) if _local_name(node.tag).casefold() == "shared"),
            None,
        )
        numeric_ids = {}
        if ids_section is not None:
            for entry in list(ids_section):
                numeric_ids[_module_id(entry).casefold()] = (entry.text or "").strip()

        if shared_section is not None:
            module_nodes = list(shared_section)
            section_name = "shared"
        elif category == "shells":
            module_nodes = [
                node for node in list(root)
                if _local_name(node.tag).casefold() not in {"icons", "ids", "shared", "xmlref"}
            ]
            section_name = ""
        elif ids_section is None:
            module_nodes = [
                node for node in list(root)
                if _local_name(node.tag).casefold() not in {"icons", "ids", "shared", "xmlref"}
            ]
            section_name = ""
        else:
            # 0.9.22 chassis/turret catalogues have an ID map and an empty shared node.
            module_nodes = []
            section_name = ""

        records = []
        for node in module_nodes:
            module_id = _module_id(node)
            if not module_id or module_id.casefold() in {"ids", "shared", "icons", "xmlref"}:
                continue
            prefix = _element_path(root, node)
            fields = [
                dict(field, path=f"component/{field['path']}", xmlPath=f"component-xml:{field['xmlPath']}")
                for field in _flatten_fields(node, prefix)
            ]
            records.append({
                "id": module_id,
                "name": _module_name(node, translations),
                "numericId": numeric_ids.get(module_id.casefold(), ""),
                "source": "component",
                "fields": fields,
                "links": _module_child_links(node, category),
            })
        components[category] = {"root": root, "records": records}
    return components


def _combine_module_documents(component_docs: dict, inline_docs: dict) -> dict:
    result = {
        category: [dict(record) for record in item.get("records", [])]
        for category, item in component_docs.items()
    }
    for category, records in inline_docs.items():
        current = result.setdefault(category, [])
        by_id = {record["id"].casefold(): record for record in current}
        for inline in records:
            existing = by_id.get(inline["id"].casefold())
            if existing is None:
                current.append(dict(inline))
                by_id[inline["id"].casefold()] = current[-1]
                continue
            # Keep full shared-component properties; use inline values when the
            # current vehicle explicitly overrides a field with the same name.
            fields = {
                str(field.get("xmlPath") or field["name"]).split(":", 1)[-1]: field
                for field in existing.get("fields", [])
            }
            for field in inline.get("fields", []):
                fields[str(field.get("xmlPath") or field["name"]).split(":", 1)[-1]] = field
            existing["fields"] = list(fields.values())
            if inline.get("links"):
                existing["links"] = {**(existing.get("links") or {}), **inline["links"]}
            existing["name"] = inline.get("name") or existing.get("name")
    return result


def _default_editor(model_id: str, manifest: dict, list_root, vehicle_root, translations: dict) -> dict:
    entry = _vehicle_list_entry(list_root, model_id)
    name = _find_text((entry, vehicle_root), {"userstring", "name", "vehiclename"}, translations)
    short_name = _find_text(
        (entry, vehicle_root),
        {"shortuserstring", "userstringshort", "shortname", "short_name"},
        translations,
    )
    description = _find_text(
        (entry, vehicle_root),
        {"description", "userstringlong", "longdescription", "shortdescription"},
        translations,
    )
    level = _find_text((entry, vehicle_root), {"level", "tier"}, translations)
    tags = _find_text((entry, vehicle_root), {"tags"}, translations)
    role = next((tag for tag in ROLE_NAMES if tag.casefold() in tags.casefold()), "")
    metadata = manifest.get("metadata", {}) if isinstance(manifest, dict) else {}
    nation = str(metadata.get("nation") or "ussr").casefold()
    try:
        tier = int(float(level))
    except (TypeError, ValueError):
        tier = 1
    prices = _prices_for_tier(tier)
    return {
        "textId": model_id, "technicalId": model_id,
        "name": name, "shortName": short_name or name, "description": description,
        "role": role or "mediumTank", "tier": tier, "nation": nation,
        "purchaseCurrency": "experience", "purchasePrice": prices["experience"], "prices": prices,
        "researchExperience": prices["experience"], "nextVehicleId": "",
        "gridRow": tier, "gridColumn": 1,
        "sharedModules": {}, "moduleValues": {}, "appearanceOverrides": {},
        "gunSettings": {"minElevation": -5, "maxElevation": 20, "curve": []},
        "armorValues": {},
    }

def _migrate_legacy_validated_archives() -> None:
    """Keep archives created by older builds when moving the editor stage to VehicleRes."""
    global _LEGACY_VALIDATED_MIGRATED
    if _LEGACY_VALIDATED_MIGRATED:
        return
    if LEGACY_VALIDATED_DIR == VEHICLE_RES_DIR or not LEGACY_VALIDATED_DIR.is_dir():
        return
    try:
        for source in LEGACY_VALIDATED_DIR.glob("*.zip"):
            destination = VEHICLE_RES_DIR / source.name
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.exists():
                source.unlink()
            else:
                source.replace(destination)
        _LEGACY_VALIDATED_MIGRATED = True
    except OSError as exc:
        _write_asset_log(f"[VehicleRes migration] {type(exc).__name__}: {exc}")


def _source_display_defaults(model_id: str) -> dict:
    """Recover localized display text from Extracted for older Converted ZIPs."""
    source = config.EXTRACTED_DIR / f"{_safe_id(model_id)}.zip"
    if not source.is_file():
        return {}
    try:
        with zipfile.ZipFile(source, "r") as archive:
            names = set(archive.namelist())
            list_member = _list_member(names, model_id)
            list_root = _xml_root(archive.read(list_member)) if list_member else None
            vehicle_root = _xml_root(archive.read("vehicle.xml")) if "vehicle.xml" in names else None
            translations = {}
            if "text.po" in names:
                try:
                    translations = read_po(archive.read("text.po"))
                except Exception:
                    translations = {}
            manifest = _read_manifest(archive)
            return _default_editor(
                model_id, manifest, list_root, vehicle_root, translations
            )
    except (OSError, zipfile.BadZipFile, RuntimeError, KeyError, ValueError):
        return {}


def _vehicle_archive(stage: str, model_id: str) -> Path:
    model_id = _safe_id(model_id)
    if stage in {"vehicle-res", "vehicle_res", "validated"}:
        _migrate_legacy_validated_archives()
        return VALIDATED_DIR / f"{model_id}.zip"
    roots = {
        "extracted": config.EXTRACTED_DIR,
        "converted": config.CONVERTED_DIR,
    }
    if stage not in roots:
        raise ValueError("Неизвестный этап архива")
    return roots[stage] / f"{model_id}.zip"


def _read_vehicle_data(stage: str, model_id: str, include_collision: bool = False) -> dict:
    path = _vehicle_archive(stage, model_id)
    if not path.is_file():
        raise FileNotFoundError(f"Архив не найден: {path.name}")
    with zipfile.ZipFile(path, "r") as archive:
        manifest = _read_manifest(archive)
        editor = _read_editor(archive)
        names = set(archive.namelist())
        vehicle_payload = archive.read("vehicle.xml") if "vehicle.xml" in names else b""
        list_member = _list_member(names, model_id)
        list_payload = archive.read(list_member) if list_member else b""
        po_payload = archive.read("text.po") if "text.po" in names else b""
        translations = {}
        if po_payload:
            try:
                translations = read_po(po_payload)
            except Exception:
                translations = {}
        vehicle_root = _xml_root(vehicle_payload)
        list_root = _xml_root(list_payload)
        source_defaults = _default_editor(
            model_id, manifest, list_root, vehicle_root, translations
        )
        defaults = dict(source_defaults)
        if editor:
            defaults.update(editor)
        # Discard stale identifiers saved as display strings by older builds.
        for key in ("name", "shortName", "description"):
            value = str(defaults.get(key) or "").strip()
            source_value = str(source_defaults.get(key) or "").strip()
            if LOCAL_REF.search(value) or (
                value == model_id and source_value and source_value != model_id
            ):
                defaults[key] = source_value
        editor = defaults
        if stage != "extracted" and any(
            not str(editor.get(key) or "").strip() or str(editor.get(key)).strip() == model_id
            for key in ("name", "shortName", "description")
        ):
            original_text = _source_display_defaults(model_id)
            for key in ("name", "shortName", "description"):
                if (
                    not str(editor.get(key) or "").strip()
                    or str(editor.get(key)).strip() == model_id
                ) and original_text.get(key):
                    editor[key] = original_text[key]
        _normalise_editor_economy(editor)
        component_files = {
            name: archive.read(name)
            for name in names
            if name.casefold().startswith("components/") and name.casefold().endswith(".xml")
        }
        component_docs = _component_documents(component_files, translations)
        inline_docs = _inline_vehicle_documents(vehicle_root, translations)
        combined_docs = _combine_module_documents(component_docs, inline_docs)
        module_info = {
            category: records
            for category, records in combined_docs.items()
        }
        if not editor.get("moduleSelection"):
            editor["moduleSelection"] = _vehicle_module_selections(
                vehicle_root, component_files
            )
        image_names = [
            name for name in names
            if PurePosixPath(name).suffix.casefold() in {".png", ".jpg", ".jpeg", ".webp"}
        ]
        image_names.sort(key=lambda name: (
            0 if model_id.casefold() in name.casefold() else 1,
            0 if any(word in name.casefold() for word in ("hangar", "icon", "big", "preview")) else 1,
            len(name),
            name.casefold(),
        ))
        image = image_names[0] if image_names else ""
        armor_fields = []
        for root in (vehicle_root,):
            if root is None:
                continue
            for field in _flatten_fields(root):
                if "armor" in field["name"].casefold():
                    try:
                        number = float(field["value"].split()[0])
                    except (ValueError, IndexError):
                        continue
                    armor_fields.append({
                        "path": field["path"], "name": field["label"],
                        "value": number, "label": field["label"],
                    })
        result = {
            "id": model_id,
            "stage": stage,
            "editor": editor,
            "metadata": manifest.get("metadata", {}),
            "files": sorted(names),
            "listMember": list_member,
            "image": image,
            "components": module_info,
            "armor": armor_fields,
        }
    if include_collision and stage in {"converted", "validated"}:
        result["collision"] = _collision_mesh(path)
    return result


def _vehicle_summary(stage: str, model_id: str) -> dict:
    try:
        data = _read_vehicle_data(stage, model_id)
        editor = data["editor"]
        return {
            "id": model_id, "name": editor.get("name") or "",
            "shortName": editor.get("shortName") or "",
            "description": editor.get("description") or "",
            "textId": editor.get("textId") or model_id,
            "technicalId": editor.get("technicalId") or model_id,
            "role": editor.get("role") or "mediumTank",
            "nation": editor.get("nation") or data["metadata"].get("nation") or "ussr",
            "tier": editor.get("tier", ""),
            "purchasePrice": editor.get("purchasePrice", 0),
            "researchExperience": editor.get("researchExperience", 0),
            "nextVehicleId": editor.get("nextVehicleId", ""),
            "image": data.get("image", ""),
            "stage": stage,
        }
    except Exception:
        return {"id": model_id, "name": "", "shortName": "", "description": "", "stage": stage}


def _assigned_vehicle_ids() -> set[str]:
    assigned = set()
    for nation, _label in NATIONS:
        try:
            assigned.update(
                str(value).casefold()
                for value in _read_id_grid(nation)
                if value
            )
        except ValueError as exc:
            _write_asset_log(f"[ID GRID] {nation}: {exc}")
    return assigned


def _assigned_vehicle_count() -> int:
    total = 0
    for nation, _label in NATIONS:
        try:
            total += sum(1 for value in _read_id_grid(nation) if value)
        except ValueError as exc:
            _write_asset_log(f"[ID GRID] {nation}: {exc}")
    return total


def _id_rows() -> list[dict]:
    assigned_ids = _assigned_vehicle_ids()
    ids = []
    source = config.EXTRACT_CSV
    if source.is_file():
        with source.open("r", encoding="utf-8-sig", newline="") as stream:
            for row in csv.reader(stream):
                if not row or not row[0].strip():
                    continue
                model_id = row[0].strip()
                if model_id.casefold() in {"id", "model_id", "model"}:
                    continue
                if SAFE_ID.fullmatch(model_id):
                    ids.append(model_id)
    result = []
    for model_id in sorted(set(ids), key=str.casefold):
        extracted = (config.EXTRACTED_DIR / f"{model_id}.zip").is_file()
        converted = (config.CONVERTED_DIR / f"{model_id}.zip").is_file()
        vehicle_res = (VALIDATED_DIR / f"{model_id}.zip").is_file()
        result.append({
            "id": model_id, "extracted": extracted,
            "converted": converted, "vehicleRes": vehicle_res,
            "validated": model_id.casefold() in assigned_ids,
            "convert": extracted,
        })
    return result


def _stage_rows(stage: str) -> list[dict]:
    if stage in {"vehicle-res", "vehicle_res", "validated"}:
        _migrate_legacy_validated_archives()
        stage = "vehicle-res"
        directory = VALIDATED_DIR
    else:
        directory = {
            "extracted": config.EXTRACTED_DIR,
            "converted": config.CONVERTED_DIR,
        }[stage]
    if not directory.is_dir():
        return []
    ids = sorted(
        (path.stem for path in directory.glob("*.zip") if SAFE_ID.fullmatch(path.stem)),
        key=str.casefold,
    )
    return [_vehicle_summary("vehicle-res" if stage == "vehicle-res" else stage, model_id) for model_id in ids]


def _set_named_xml_path(root: ET.Element, path: str, value) -> bool:
    if root is None:
        return False
    node = root
    parts = [part for part in str(path).split("/") if part]
    if not parts:
        return False
    for part_index, part in enumerate(parts):
        if part.startswith("@attr:"):
            attribute = part[len("@attr:"):]
            if value in (None, ""):
                node.attrib.pop(attribute, None)
            else:
                node.set(attribute, str(value))
            return True
        match = re.fullmatch(r"(.+?)\[(\d+)\]", part)
        if not match:
            return False
        tag_name, occurrence_text = match.groups()
        occurrence = int(occurrence_text)
        matches = [
            child for child in list(node)
            if isinstance(child.tag, str) and _local_name(child.tag) == tag_name.casefold()
        ]
        while len(matches) <= occurrence:
            qualified = tag_name
            if isinstance(node.tag, str) and "}" in node.tag:
                qualified = node.tag.split("}", 1)[0] + "}" + tag_name
            matches.append(ET.SubElement(node, qualified))
        selected = matches[occurrence]
        if part_index == len(parts) - 1:
            if value in (None, ""):
                node.remove(selected)
            else:
                selected.text = str(value)
            return True
        node = selected
    return False


def _find_parent_node(root: ET.Element, target: ET.Element):
    if root is None:
        return None
    for parent in root.iter():
        if target in list(parent):
            return parent
    return None


def _component_member_name(files: dict[str, bytes], category: str) -> str:
    wanted = f"components/{str(category).casefold()}.xml".casefold()
    return next(
        (name for name in files if name.casefold() == wanted),
        f"components/{str(category).casefold()}.xml",
    )


def _module_record_location(files: dict[str, bytes], vehicle_root: ET.Element | None,
                            category: str, module_id: str):
    category = str(category).casefold()
    module_key = str(module_id or "").casefold()
    if not module_key or category == "hull":
        return None
    member = _component_member_name(files, category)
    component_root = _xml_root(files.get(member, b""))
    if component_root is not None:
        shared = next(
            (child for child in list(component_root)
             if _local_name(child.tag).casefold() == "shared"),
            None,
        )
        candidates = list(shared) if shared is not None else [
            child for child in list(component_root)
            if _local_name(child.tag).casefold() not in {"ids", "icons", "xmlref"}
        ]
        for node in candidates:
            if _module_id(node).casefold() == module_key:
                parent = shared if shared is not None and node in list(shared) else component_root
                return member, component_root, parent, node
    if vehicle_root is not None:
        for module_category, node in pack_engine._config_module_nodes(vehicle_root):
            if str(module_category).casefold() != category:
                continue
            if _module_id(node).casefold() == module_key:
                parent = _find_parent_node(vehicle_root, node)
                if parent is not None:
                    return "vehicle.xml", vehicle_root, parent, node
    return None


def _write_component_overrides(files: dict[str, bytes], editor: dict) -> None:
    overrides = editor.get("moduleValues", {})
    if not isinstance(overrides, dict):
        return
    component_roots = {}
    vehicle_root = _xml_root(files.get("vehicle.xml"))
    vehicle_changed = False
    for category, field_values in overrides.items():
        if not isinstance(field_values, dict):
            continue
        category = str(category).casefold()
        for path, value in field_values.items():
            path = str(path)
            if path.startswith("component-xml:"):
                _, module_id, named_path = path.split(":", 2)
                location = _module_record_location(files, vehicle_root, category, module_id)
                if location is None:
                    continue
                filename, root, _parent, module_node = location
                if _set_named_xml_path(module_node, named_path, value):
                    if filename == "vehicle.xml":
                        vehicle_root, vehicle_changed = root, True
                    else:
                        component_roots[filename] = root
            elif path.startswith("vehicle-xml:"):
                _, module_id, named_path = path.split(":", 2)
                if module_id.casefold() == "hull":
                    filename, root, target = "vehicle.xml", vehicle_root, vehicle_root
                else:
                    location = _module_record_location(files, vehicle_root, category, module_id)
                    if location is None:
                        continue
                    filename, root, _parent, target = location
                if _set_named_xml_path(target, named_path, value):
                    if filename == "vehicle.xml":
                        vehicle_root, vehicle_changed = root, True
                    else:
                        component_roots[filename] = root
            elif path.startswith("vehicle/"):
                if _set_index_path(vehicle_root, path[len("vehicle/"):], value):
                    vehicle_changed = True
            else:
                filename = _component_member_name(files, category)
                component_root = component_roots.setdefault(
                    filename, _xml_root(files.get(filename, b""))
                )
                relative_path = path[len("component/"):] if path.startswith("component/") else path
                _set_index_path(component_root, relative_path, value)
    for filename, root in component_roots.items():
        if root is not None:
            ET.indent(root, space="  ")
            files[filename] = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    if vehicle_changed and vehicle_root is not None:
        ET.indent(vehicle_root, space="  ")
        files["vehicle.xml"] = ET.tostring(vehicle_root, encoding="utf-8", xml_declaration=True)


def _replace_text_field(root, tags: set[str], value: str, translations: dict) -> bool:
    if root is None or value is None:
        return False
    updated = False
    for node in root.iter():
        if _local_name(node.tag) not in tags or list(node):
            continue
        current = (node.text or "").strip()
        match = LOCAL_REF.search(current)
        if match:
            translations[(match.group(1), match.group(2))] = str(value)
        elif current:
            node.text = str(value)
        else:
            node.text = str(value)
        updated = True
        break
    return updated


def _replace_vector_field(root, names: set[str], values: dict) -> bool:
    if root is None:
        return False
    coordinates = {
        axis: str(values.get(axis, 0))
        for axis in ("x", "y", "z")
    }
    text_value = " ".join(coordinates[axis] for axis in ("x", "y", "z"))
    for node in root.iter():
        if _local_name(node.tag) not in names:
            continue
        children = {_local_name(child.tag): child for child in list(node)}
        if all(axis in children for axis in ("x", "y", "z")):
            for axis in ("x", "y", "z"):
                children[axis].text = coordinates[axis]
        else:
            node.text = text_value
        return True
    for axis, value in coordinates.items():
        _replace_numeric_field(
            root,
            {f"gunmount{axis}", f"gunposition{axis}", f"gunpos{axis}"},
            value,
        )
    return False


def _replace_numeric_field(root, names: set[str], value) -> bool:
    if root is None or value is None:
        return False
    for node in root.iter():
        if _local_name(node.tag) in names and not list(node):
            node.text = str(value)
            return True
    return False


def _set_module_appearance(record: ET.Element, appearance: str) -> bool:
    changed = False
    for node in record.iter():
        if _local_name(node.tag) in {
            "undamaged", "damaged", "destroyed", "model",
            "visual", "appearance", "modelname", "visualname",
        } and not list(node):
            node.text = appearance
            changed = True
    return changed


def _apply_appearance_overrides(files: dict[str, bytes], editor: dict) -> None:
    overrides = editor.get("appearanceOverrides", {})
    selections = editor.get("moduleSelection", {})
    if not isinstance(overrides, dict) or not isinstance(selections, dict):
        return
    vehicle_root = _xml_root(files.get("vehicle.xml"))
    vehicle_changed = False
    for category in ("chassis", "guns", "turrets"):
        appearance = str(overrides.get(category) or "").strip()
        if not appearance:
            continue
        selected_id = str(selections.get(category) or "").casefold()
        if category == "chassis":
            if vehicle_root is None:
                continue
            _parent, records = _module_reference_nodes(vehicle_root, category)
            record = next(
                (node for node in records
                 if _module_id(node).casefold() == selected_id),
                records[0] if not selected_id and records else None,
            )
            if record is not None and _set_module_appearance(record, appearance):
                vehicle_changed = True
            continue

        filename = _component_member_name(files, category)
        if filename not in files:
            continue
        root = _xml_root(files[filename])
        if root is None:
            continue
        shared_section = next(
            (node for node in list(root)
             if _local_name(node.tag).casefold() == "shared"),
            None,
        )
        records = list(shared_section) if shared_section is not None else [
            node for node in list(root)
            if _local_name(node.tag).casefold() not in {"ids", "icons", "xmlref"}
        ]
        record = next(
            (node for node in records
             if _module_id(node).casefold() == selected_id),
            records[0] if not selected_id and records else None,
        )
        if record is not None and _set_module_appearance(record, appearance):
            ET.indent(root, space="  ")
            files[filename] = ET.tostring(
                root, encoding="utf-8", xml_declaration=True
            )
    if vehicle_changed and vehicle_root is not None:
        ET.indent(vehicle_root, space="  ")
        files["vehicle.xml"] = ET.tostring(
            vehicle_root, encoding="utf-8", xml_declaration=True
        )


def _apply_editor_to_files(files: dict[str, bytes], editor: dict, original_id: str) -> None:
    vehicle_root = _xml_root(files.get("vehicle.xml"))
    list_member = _list_member(files, original_id)
    list_root = _xml_root(files.get(list_member, b"")) if list_member else None
    list_entry = _vehicle_list_entry(list_root, original_id)
    translations = {}
    if "text.po" in files:
        try:
            translations = read_po(files["text.po"])
        except Exception:
            translations = {}

    name = str(editor.get("name") or "")
    short_name = str(editor.get("shortName") or "")
    description = str(editor.get("description") or "")
    _replace_text_field(vehicle_root, {"userstring", "name", "vehiclename"}, name, translations)
    _replace_text_field(list_entry, {"userstring", "name", "vehiclename"}, name, translations)
    _replace_text_field(vehicle_root, {"userstringshort", "shortuserstring", "shortname"}, short_name, translations)
    _replace_text_field(list_entry, {"userstringshort", "shortuserstring", "shortname"}, short_name, translations)
    _replace_text_field(vehicle_root, {"description", "userstringlong", "longdescription"}, description, translations)
    _replace_text_field(list_entry, {"description", "userstringlong", "longdescription"}, description, translations)

    tier = editor.get("tier")
    _replace_numeric_field(vehicle_root, {"level", "tier"}, tier)
    _replace_numeric_field(list_entry, {"level", "tier"}, tier)
    _set_purchase_price(list_entry, editor)
    _replace_numeric_field(
        list_entry, {"xp", "xpcost", "researchexperience"},
        editor.get("researchExperience"),
    )

    role = str(editor.get("role") or "")
    if list_entry is not None and role:
        for node in list_entry.iter():
            if _local_name(node.tag) == "tags" and not list(node):
                tags = set((node.text or "").replace(",", " ").split())
                tags = {tag for tag in tags if tag.casefold() not in {x.casefold() for x in ROLE_NAMES}}
                tags.add(role)
                node.text = " ".join(sorted(tags))
                break

    text_id = str(editor.get("textId") or original_id).strip()
    if text_id and text_id != original_id:
        text_id = _safe_id(text_id)
        if list_entry is not None:
            for node in list_entry.iter():
                if node.tag.rsplit("}", 1)[-1].casefold() == original_id.casefold():
                    node.tag = text_id
    technical_id = str(editor.get("technicalId") or original_id).strip()
    if technical_id:
        technical_id = _safe_id(technical_id)
    if technical_id and technical_id != original_id:
        for root in (vehicle_root, list_entry):
            if root is None:
                continue
            for node in root.iter():
                if _local_name(node.tag) in {"technicalid", "vehicleid", "modelid"} and not list(node):
                    if (node.text or "").strip() == original_id:
                        node.text = technical_id

    gun = editor.get("gunSettings", {})
    if isinstance(gun, dict):
        _replace_numeric_field(vehicle_root, {"mingunelevation", "minpitch", "minangle"}, gun.get("minElevation"))
        _replace_numeric_field(vehicle_root, {"maxgunelevation", "maxpitch", "maxangle"}, gun.get("maxElevation"))
        mount = gun.get("mount", {})
        if isinstance(mount, dict):
            _replace_vector_field(vehicle_root, {"gunposition", "gunmountposition", "gunmount", "gunpos"}, mount)
        curve = gun.get("curve")
        if isinstance(curve, list):
            serialized_curve = json.dumps(curve, ensure_ascii=False, separators=(",", ":"))
            for node in vehicle_root.iter() if vehicle_root is not None else []:
                if _local_name(node.tag) in {"gunelevationcurve", "gunpitchcurve", "pitchlimits", "elevationcurve"} and not list(node):
                    node.text = serialized_curve
                    break

    armor_values = editor.get("armorValues", {})
    if isinstance(armor_values, dict) and vehicle_root is not None:
        for node in vehicle_root.iter():
            if _local_name(node.tag) in armor_values and not list(node):
                node.text = str(armor_values[_local_name(node.tag)])

    for filename, root in (("vehicle.xml", vehicle_root), (list_member, list_root)):
        if root is not None and filename:
            ET.indent(root, space="  ")
            files[filename] = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    if translations:
        files["text.po"] = write_po(translations)
        messages = {}
        for key, value in translations.items():
            msgid = str(key[-1]) if isinstance(key, tuple) and len(key) >= 2 else str(key)
            if msgid:
                messages[msgid] = str(value)
        if messages:
            files["text.mo"] = conversion.xml_converter._write_gnu_mo_catalog(messages)
    _write_component_overrides(files, editor)

def _find_module_in_archive(archive_path: Path, category: str, module_id: str):
    if not archive_path.is_file():
        return None
    category = str(category).casefold()
    with zipfile.ZipFile(archive_path, "r") as archive:
        names = set(archive.namelist())
        # Chassis and turret definitions live inline in vehicle.xml in 0.9.22.
        if "vehicle.xml" in names:
            vehicle_root = _xml_root(archive.read("vehicle.xml"))
            if vehicle_root is not None and category in {"chassis", "turrets"}:
                for module_category, node in pack_engine._config_module_nodes(vehicle_root):
                    if module_category == category and _module_id(node).casefold() == module_id.casefold():
                        return ET.fromstring(ET.tostring(node, encoding="utf-8"))
        member = f"components/{category}.xml"
        if member in names:
            root = _xml_root(archive.read(member))
            if root is not None:
                shared = next(
                    (node for node in list(root) if _local_name(node.tag).casefold() == "shared"),
                    None,
                )
                candidates = list(shared) if shared is not None else [
                    node for node in list(root)
                    if _local_name(node.tag).casefold() not in {"ids", "shared", "icons", "xmlref"}
                ]
                for node in candidates:
                    if _module_id(node).casefold() == module_id.casefold():
                        return ET.fromstring(ET.tostring(node, encoding="utf-8"))
        # Some modules are present only as inline definitions in vehicle.xml.
        if "vehicle.xml" in names:
            vehicle_root = _xml_root(archive.read("vehicle.xml"))
            if vehicle_root is not None:
                for module_category, node in pack_engine._config_module_nodes(vehicle_root):
                    if module_category == category and _module_id(node).casefold() == module_id.casefold():
                        return ET.fromstring(ET.tostring(node, encoding="utf-8"))
    return None


def _module_reference_locations(vehicle_root: ET.Element, category: str):
    category = str(category).casefold()
    direct_sections = {
        "chassis": "chassis",
        "engines": "engines",
        "radios": "radios",
        "fueltanks": "fuelTanks",
    }
    if category in direct_sections:
        section_name = direct_sections[category]
        section = next(
            (child for child in list(vehicle_root)
             if _local_name(child.tag).casefold() == section_name.casefold()),
            None,
        )
        return [(section, list(section))] if section is not None else []

    locations = []
    for section_name in ("turrets0", "turrets1", "turrets2", "turrets3"):
        section = next(
            (child for child in list(vehicle_root)
             if _local_name(child.tag).casefold() == section_name.casefold()),
            None,
        )
        if section is None:
            continue
        if category == "turrets":
            if list(section):
                locations.append((section, list(section)))
        elif category in {"guns", "shells"}:
            for turret in list(section):
                guns = next(
                    (child for child in list(turret)
                     if _local_name(child.tag).casefold() == "guns"),
                    None,
                )
                if guns is None:
                    continue
                if category == "guns":
                    locations.append((guns, list(guns)))
                else:
                    for gun in list(guns):
                        shells = next(
                            (child for child in list(gun)
                             if _local_name(child.tag).casefold() == "shells"),
                            None,
                        )
                        if shells is not None:
                            locations.append((shells, list(shells)))
    return locations


def _module_reference_nodes(vehicle_root: ET.Element, category: str):
    locations = _module_reference_locations(vehicle_root, category)
    return locations[0] if locations else (None, [])


def _replace_vehicle_module_reference(
    vehicle_root: ET.Element,
    category: str,
    target_id: str,
    source_id: str,
    source_node: ET.Element,
    inline_definition: bool,
) -> None:
    locations = _module_reference_locations(vehicle_root, category)
    if not locations:
        raise ValueError(f"В vehicle.xml не найдена секция модулей: {category}")

    target_key = str(target_id or "").casefold()
    chosen_parent = None
    chosen_candidates = []
    chosen_index = -1
    for parent, candidates in locations:
        index = next(
            (i for i, node in enumerate(candidates)
             if _module_id(node).casefold() == target_key),
            -1,
        )
        if index >= 0:
            chosen_parent, chosen_candidates, chosen_index = parent, candidates, index
            break

    if chosen_parent is None:
        chosen_parent, chosen_candidates = next(
            (item for item in locations if item[1]),
            locations[0],
        )
        chosen_index = 0 if chosen_candidates else -1

    source_copy = ET.fromstring(ET.tostring(source_node, encoding="utf-8"))
    replacement = source_copy if inline_definition else ET.Element(source_id)
    if not inline_definition:
        replacement.text = "shared"

    if chosen_index >= 0:
        chosen_parent.remove(chosen_candidates[chosen_index])
        chosen_parent.insert(chosen_index, replacement)
    else:
        chosen_parent.append(replacement)


def _write_shared_component(
    files: dict[str, bytes], category: str, source_id: str, source_node: ET.Element
) -> None:
    member = f"components/{str(category).casefold()}.xml"
    root = _xml_root(files.get(member, b"<root/>"))
    if root is None:
        root = ET.Element("root")
    shared = next(
        (node for node in list(root) if _local_name(node.tag) == "shared"),
        None,
    )
    if shared is None:
        shared = ET.SubElement(root, "shared")
    for existing in list(shared):
        if _module_id(existing).casefold() == source_id.casefold():
            shared.remove(existing)
    shared.append(ET.fromstring(ET.tostring(source_node, encoding="utf-8")))
    ET.indent(root, space="  ")
    files[member] = ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _replace_nested_shared_reference(
    files: dict[str, bytes],
    parent_category: str,
    parent_id: str,
    child_category: str,
    target_id: str,
    source_id: str,
) -> None:
    member = f"components/{str(parent_category).casefold()}.xml"
    root = _xml_root(files.get(member, b""))
    if root is None:
        raise ValueError(f"В архиве отсутствует {member}")
    shared = next(
        (node for node in list(root) if _local_name(node.tag) == "shared"),
        None,
    )
    parents = list(shared) if shared is not None else [
        node for node in list(root)
        if _local_name(node.tag) not in {"ids", "icons", "xmlref"}
    ]
    parent = next(
        (node for node in parents
         if _module_id(node).casefold() == str(parent_id).casefold()),
        parents[0] if parents else None,
    )
    if parent is None:
        raise ValueError(f"В {member} не найден модуль {parent_id or parent_category}")

    container = next(
        (node for node in list(parent) if _local_name(node.tag) == child_category),
        None,
    )
    if container is None:
        container = ET.SubElement(parent, child_category)

    candidates = list(container)
    target_index = next(
        (index for index, node in enumerate(candidates)
         if _module_id(node).casefold() == str(target_id).casefold()),
        0 if candidates else -1,
    )
    replacement = ET.Element(source_id)
    replacement.text = "shared"
    if target_index >= 0:
        container.remove(candidates[target_index])
        container.insert(target_index, replacement)
    else:
        container.append(replacement)

    ET.indent(root, space="  ")
    files[member] = ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _replace_shared_shell(files: dict[str, bytes], source_id: str, source_node: ET.Element) -> None:
    _write_shared_component(files, "shells", source_id, source_node)


def _apply_shared_modules(files: dict[str, bytes], editor: dict, original_id: str) -> None:
    shared = editor.get("sharedModules", {})
    if not isinstance(shared, dict) or not shared:
        return
    vehicle_root = _xml_root(files.get("vehicle.xml"))
    if vehicle_root is None:
        raise ValueError("Нельзя заменить модуль: vehicle.xml отсутствует или повреждён")

    selections = editor.get("moduleSelection", {})
    if not isinstance(selections, dict):
        selections = {}

    # Parent modules are replaced before their dependent guns and shells.
    for category in ("chassis", "turrets", "engines", "radios", "fueltanks", "guns", "shells"):
        selected = shared.get(category)
        if not isinstance(selected, dict):
            continue
        category = str(category).casefold()
        source_id = str(selected.get("moduleId") or "").strip()
        source_vehicle = str(selected.get("vehicleId") or "").strip()
        if category not in MODULE_CATEGORIES or not source_id or not source_vehicle:
            continue

        source = None
        for directory in (VALIDATED_DIR, config.CONVERTED_DIR):
            source_path = directory / f"{_safe_id(source_vehicle)}.zip"
            source = _find_module_in_archive(source_path, category, source_id)
            if source is not None:
                break
        if source is None:
            raise ValueError(
                f"Shared-модуль {source_id} не найден в архиве {source_vehicle}"
            )

        target_id = str(selections.get(category) or "")
        if category == "chassis":
            # The running gear remains a full inline definition in vehicle.xml.
            _replace_vehicle_module_reference(
                vehicle_root, category, target_id, source_id, source,
                inline_definition=True,
            )
        elif category == "shells":
            _replace_shared_shell(files, source_id, source)
            _replace_nested_shared_reference(
                files, "guns", str(selections.get("guns") or ""),
                "shells", target_id, source_id,
            )
        elif category == "guns":
            _write_shared_component(files, "guns", source_id, source)
            _replace_nested_shared_reference(
                files, "turrets", str(selections.get("turrets") or ""),
                "guns", target_id, source_id,
            )
        else:
            _write_shared_component(files, category, source_id, source)
            _replace_vehicle_module_reference(
                vehicle_root, category, target_id, source_id, source,
                inline_definition=False,
            )
        editor.setdefault("moduleSelection", {})[category] = source_id

    ET.indent(vehicle_root, space="  ")
    files["vehicle.xml"] = ET.tostring(
        vehicle_root, encoding="utf-8", xml_declaration=True
    )


def _apply_module_links(files: dict[str, bytes], editor: dict) -> None:
    links = editor.get("moduleLinks", {})
    if not isinstance(links, dict) or not links:
        return
    vehicle_root = _xml_root(files.get("vehicle.xml"))
    changed_components = {}
    vehicle_changed = False
    for parent_category, child_category in (("turrets", "guns"), ("guns", "shells")):
        selected_by_parent = links.get(parent_category, {})
        if not isinstance(selected_by_parent, dict):
            continue
        for parent_id, relation in selected_by_parent.items():
            parent_id = _safe_id(parent_id)
            if isinstance(relation, dict):
                child_ids = relation.get(child_category, [])
            elif isinstance(relation, list):
                child_ids = relation
            else:
                continue
            if not isinstance(child_ids, list):
                continue
            location = _module_record_location(files, vehicle_root, parent_category, parent_id)
            if location is None:
                raise ValueError(f"Не найден модуль {parent_category}/{parent_id} для назначения {child_category}")
            filename, root, _parent, module_node = location
            container = next(
                (child for child in list(module_node)
                 if _local_name(child.tag).casefold() == child_category),
                None,
            )
            if container is None:
                container = ET.SubElement(module_node, child_category)
            for child in list(container):
                container.remove(child)
            seen = set()
            for child_id in child_ids:
                child_id = _safe_id(child_id)
                if child_id.casefold() in seen:
                    continue
                if _module_record_location(files, vehicle_root, child_category, child_id) is None:
                    raise ValueError(
                        f"Не найден дочерний модуль {child_category}/{child_id}"
                    )
                seen.add(child_id.casefold())
                ET.SubElement(container, child_id).text = "shared"
            if filename == "vehicle.xml":
                vehicle_root, vehicle_changed = root, True
            else:
                changed_components[filename] = root
    for filename, root in changed_components.items():
        ET.indent(root, space="  ")
        files[filename] = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    if vehicle_changed and vehicle_root is not None:
        ET.indent(vehicle_root, space="  ")
        files["vehicle.xml"] = ET.tostring(vehicle_root, encoding="utf-8", xml_declaration=True)


def _save_validated(model_id: str, editor: dict) -> dict:
    model_id = _safe_id(model_id)
    target = VALIDATED_DIR / f"{model_id}.zip"
    if not target.is_file():
        raise FileNotFoundError(f"VehicleRes/{model_id}.zip не найден")
    files = _archive_files(target)
    manifest = {}
    try:
        manifest = json.loads(files.get("sha.json", b"{}").decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        manifest = {}
    existing = {}
    try:
        existing = json.loads(files.get(EDITOR_MEMBER, b"{}").decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        existing = {}
    allowed = {
        "textId", "technicalId", "name", "shortName", "description", "role",
        "tier", "nation", "purchasePrice", "purchaseCurrency", "prices",
        "researchExperience", "nextVehicleId", "gridRow", "gridColumn",
        "treeCoordinatesSet", "sharedModules", "moduleValues", "appearanceOverrides",
        "moduleSelection", "moduleLinks", "moduleUnlocks", "gunSettings", "armorValues",
    }
    old_tier = existing.get("tier")
    tier_changed = "tier" in editor and str(editor.get("tier")) != str(old_tier)
    existing.update({key: value for key, value in editor.items() if key in allowed})
    if tier_changed and "prices" not in editor:
        existing["prices"] = _prices_for_tier(existing.get("tier"))
        existing["purchaseCurrency"] = "experience"
        existing["researchExperience"] = existing["prices"]["experience"]
    _normalise_editor_economy(existing)
    existing["archiveId"] = model_id
    _apply_shared_modules(files, existing, model_id)
    _apply_module_links(files, existing)
    _apply_appearance_overrides(files, existing)
    _apply_editor_to_files(files, existing, model_id)
    files[EDITOR_MEMBER] = json.dumps(
        existing, ensure_ascii=False, indent=2
    ).encode("utf-8")
    _refresh_manifest(files, manifest)
    _write_stored_zip(target, files)
    return existing


def _module_library(category: str) -> list[dict]:
    category = str(category).casefold()
    if category not in MODULE_CATEGORIES:
        raise ValueError("Неизвестная категория модулей")
    if category == "hull":
        return []
    result = []
    seen = set()
    for directory in (VALIDATED_DIR, config.CONVERTED_DIR):
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.zip"), key=lambda item: item.name.casefold()):
            try:
                with zipfile.ZipFile(path, "r") as archive:
                    names = set(archive.namelist())
                    component_files = {
                        name: archive.read(name)
                        for name in names
                        if name.casefold().startswith("components/")
                        and name.casefold().endswith(".xml")
                    }
                    translations = {}
                    if "text.po" in names:
                        try:
                            translations = read_po(archive.read("text.po"))
                        except Exception:
                            translations = {}
                    component_docs = _component_documents(
                        component_files, translations
                    )
                    vehicle_root = (
                        _xml_root(archive.read("vehicle.xml"))
                        if "vehicle.xml" in names else None
                    )
                    inline_docs = _inline_vehicle_documents(
                        vehicle_root, translations
                    )
                    combined = _combine_module_documents(
                        component_docs, inline_docs
                    )
                    for record in combined.get(category, []):
                        module_id = str(record.get("id") or "")
                        if not module_id:
                            continue
                        key = (module_id.casefold(), path.stem.casefold())
                        if key in seen:
                            continue
                        seen.add(key)
                        result.append({
                            "vehicleId": path.stem,
                            "moduleId": module_id,
                            "name": record.get("name") or module_id,
                            "category": category,
                        })
            except (OSError, zipfile.BadZipFile, RuntimeError):
                continue
    return sorted(
        result,
        key=lambda item: (
            item["name"].casefold(), item["moduleId"].casefold()
        ),
    )


def _model_visual_primitive_pairs(names: set[str]) -> list[tuple[str, str]]:
    visuals = [
        name for name in names
        if PurePosixPath(name).suffix.casefold() in {".visual_processed", ".visual"}
        and "normal" in {part.casefold() for part in PurePosixPath(name).parts}
        and not any(part.casefold().startswith("collision") for part in PurePosixPath(name).parts)
    ]
    visuals.sort(key=lambda name: (
        0 if "lod1" in {part.casefold() for part in PurePosixPath(name).parts} else
        1 if "lod0" in {part.casefold() for part in PurePosixPath(name).parts} else 2,
        0 if "hull" in PurePosixPath(name).name.casefold() else 1,
        0 if PurePosixPath(name).suffix.casefold() == ".visual_processed" else 1,
        len(name), name.casefold(),
    ))
    best_by_asset = {}
    for visual in visuals:
        suffix = PurePosixPath(visual).suffix.casefold()
        primitive_suffixes = ((".primitives_processed", ".primitives")
                              if suffix == ".visual_processed"
                              else (".primitives", ".primitives_processed"))
        path = PurePosixPath(visual)
        primitive = next((str(path.with_suffix(suffix))
                          for suffix in primitive_suffixes
                          if str(path.with_suffix(suffix)) in names), "")
        if not primitive:
            continue
        parts = list(path.parts)
        lod_index = next(
            (index for index, part in enumerate(parts)
             if part.casefold() in {"lod0", "lod1", "lod2", "lod3"}),
            None,
        )
        lod_name = parts[lod_index].casefold() if lod_index is not None else ""
        if lod_index is not None:
            del parts[lod_index]
        asset_key = "/".join(parts).casefold()
        rank = 0 if lod_name == "lod1" else 1 if lod_name == "lod0" else 2
        current = best_by_asset.get(asset_key)
        if current is None or rank < current[0]:
            best_by_asset[asset_key] = (rank, visual, primitive)
    selected = [
        (visual, primitive)
        for _rank, visual, primitive in best_by_asset.values()
    ]
    selected.sort(key=lambda pair: (
        0 if "hull" in PurePosixPath(pair[0]).name.casefold() else 1,
        pair[0].casefold(),
    ))
    return selected

def _model_mesh(archive_path: Path) -> dict:
    """Decode verified BigWorld render vertex/index streams for a lightweight preview."""
    try:
        from modules import model_converter as models
        import struct
        with zipfile.ZipFile(archive_path, "r") as archive:
            names = set(archive.namelist())
            visual_pairs = _model_visual_primitive_pairs(names)
            triangles = []
            sources = []
            if not visual_pairs:
                _write_asset_log(f"[MODEL] {archive_path.name}: normal visual/primitive file pairs were not found.")
            for visual_name, primitive_name in visual_pairs[:8]:
                try:
                    visual_root = models.decode_datasection(
                        archive.read(visual_name), preserve_types=True
                    )
                    required_refs = models.visual_geometry_refs(
                        visual_root, allow_opaque=True
                    )
                    source_sections = models.parse_primitive_file(
                        archive.read(primitive_name)
                    )
                    selected_sections, errors = models.select_referenced_sections(
                        source_sections, required_refs
                    )
                    if errors:
                        continue
                    materials = models.visual_material_ids(visual_root) or ["default"]
                    sections = {
                        section.name.casefold(): section
                        for section in selected_sections
                    }
                    vertex_sections = {}
                    index_sections = {}
                    for section in selected_sections:
                        info = models.section_suffix(section.name)
                        if info is None:
                            continue
                        base, kind = info
                        if kind == "vertices":
                            vertex_sections[base.casefold()] = section.data
                        elif kind == "indices":
                            index_sections[base.casefold()] = section.data

                    for base, index_payload in index_sections.items():
                        vertex_payload = vertex_sections.get(base)
                        if vertex_payload is None:
                            continue
                        fmt, _subtype, vertex_count = models.validate_vertex_section(
                            vertex_payload
                        )
                        if fmt.startswith("BPVT"):
                            vertex_offset = 136
                            vertex_stride = 32 if fmt == "BPVTxyznuvtb" else 40
                        else:
                            vertex_offset = 68
                            vertex_stride = {"xyznuv": 32, "xyznuvi": 36, "xyznuvtb": 48}[fmt]
                        vertices = [
                            struct.unpack_from(
                                "<3f", vertex_payload,
                                vertex_offset + index * vertex_stride,
                            )
                            for index in range(vertex_count)
                        ]
                        index_fmt, index_count, group_count, index_values = models.validate_index_section(
                            index_payload
                        )
                        width = 4 if index_fmt == "list32" else 2
                        group_offset = 72 + index_count * width
                        groups = []
                        for group_index in range(group_count):
                            start_index, triangle_count, _start_vertex, _vertex_count = struct.unpack_from(
                                "<4I", index_payload, group_offset + group_index * 16
                            )
                            groups.append((start_index, triangle_count, group_index))
                        if not groups:
                            groups = [(0, index_count // 3, 0)]
                        for start_index, triangle_count, material_index in groups:
                            material_name = materials[material_index] if material_index < len(materials) else materials[0]
                            for triangle_index in range(triangle_count):
                                if len(triangles) >= 6000:
                                    break
                                offset = start_index + triangle_index * 3
                                indices = index_values[offset:offset + 3]
                                if len(indices) != 3 or max(indices) >= len(vertices):
                                    continue
                                points = [list(vertices[index]) for index in indices]
                                if not all(
                                    math.isfinite(value)
                                    for point in points for value in point
                                ):
                                    continue
                                triangles.append({
                                    "points": points,
                                    "material": material_name,
                                    "materialIndex": material_index,
                                })
                            if len(triangles) >= 6000:
                                break
                    if triangles:
                        sources.append(visual_name)
                    if len(triangles) >= 6000:
                        break
                except Exception as exc:
                    _write_asset_log(
                        f"[MODEL] {archive_path.name} · {visual_name}: {type(exc).__name__}: {exc}"
                    )
                    continue
            if triangles:
                return {
                    "available": True, "triangles": triangles,
                    "materials": sorted({row["material"] for row in triangles}),
                    "sources": sources, "triangleCount": len(triangles),
                }
    except Exception as exc:
        _write_asset_log(f"[MODEL] {archive_path.name}: {type(exc).__name__}: {exc}")
        return {
            "available": False,
            "reason": f"{type(exc).__name__}: {exc}",
            "triangles": [], "materials": [],
        }
    reason = "В архиве не найдены валидные normal visual / primitives пары с геометрией."
    _write_asset_log(f"[MODEL] {archive_path.name}: {reason}")
    return {
        "available": False,
        "reason": reason,
        "triangles": [], "materials": [],
    }


def _collision_mesh(archive_path: Path) -> dict:
    try:
        from modules import model_converter as models
    except Exception as exc:
        return {"available": False, "reason": str(exc), "triangles": [], "materials": []}
    try:
        with zipfile.ZipFile(archive_path, "r") as archive:
            names = set(archive.namelist())
            try:
                editor_values = json.loads(archive.read(EDITOR_MEMBER).decode("utf-8")).get("armorValues", {})
            except (KeyError, UnicodeDecodeError, ValueError, AttributeError):
                editor_values = {}
            armor_fields = []
            if "vehicle.xml" in names:
                vehicle_root = _xml_root(archive.read("vehicle.xml"))
                for field in _flatten_fields(vehicle_root) if vehicle_root is not None else []:
                    if "armor" not in field["name"].casefold():
                        continue
                    try:
                        armor_fields.append((
                            re.sub(r"[^a-z0-9]", "", field["name"].casefold()),
                            float(field["value"].split()[0]),
                        ))
                    except (ValueError, IndexError):
                        continue
            primitive_paths = sorted(
                name for name in names
                if PurePosixPath(name).suffix.casefold() in {".primitives_processed", ".primitives"}
                and ("collision" in name.casefold())
            )
            for primitive_name in primitive_paths:
                visual_name = str(PurePosixPath(primitive_name).with_suffix(".visual_processed"))
                if visual_name not in names:
                    visual_name = str(PurePosixPath(primitive_name).with_suffix(".visual"))
                if visual_name not in names:
                    continue
                primitive_payload = archive.read(primitive_name)
                visual_payload = archive.read(visual_name)
                sections = {}
                for section in models.parse_primitive_file(primitive_payload):
                    sections[section.name.casefold()] = section.data
                bsp = sections.get("bsp2")
                material_payload = sections.get("bsp2_materials")
                if bsp is None or material_payload is None:
                    continue
                summary = models.validate_bsp2_v2(bsp)
                if summary.get("triangles", 0) <= 0:
                    continue
                material_root = ET.fromstring(material_payload.split(b"\0", 1)[0])
                material_ids = [(node.text or "").strip() for node in material_root.findall("id")]
                visual_root, _effects, _properties = models.validate_visual_payload(visual_payload)
                visual_ids = models.visual_material_ids(visual_root)
                if material_ids != visual_ids:
                    continue
                groups = visual_root.findall(".//primitiveGroup")
                materials = []
                for index, material_id in enumerate(material_ids):
                    material = groups[index].find("material") if index < len(groups) else None
                    raw_kind = material.findtext("materialKind") if material is not None else "0"
                    try:
                        material_kind = int((raw_kind or "0").strip())
                    except ValueError:
                        material_kind = 0
                    armor_value = editor_values.get(material_id) if isinstance(editor_values, dict) else None
                    if armor_value is None:
                        material_key = re.sub(r"[^a-z0-9]", "", material_id.casefold())
                        matches = [
                            value for field_name, value in armor_fields
                            if material_key and (material_key in field_name or field_name in material_key)
                        ]
                        # Do not invent a material thickness when the source
                        # XML cannot be mapped to this collision material. Keep it
                        # at zero so the editor can be populated explicitly.
                        armor_value = sum(matches) / len(matches) if matches else 0.0
                    try:
                        armor_value = float(armor_value)
                    except (TypeError, ValueError):
                        armor_value = 0.0
                    materials.append({"name": material_id, "materialKind": material_kind, "armor": armor_value})
                triangles = []
                count = min(int(summary["triangles"]), 12000)
                import struct
                for index in range(count):
                    record = struct.unpack_from("<9fHH", bsp, 60 + index * 40)
                    material_index = int(record[9])
                    if material_index >= len(materials):
                        continue
                    triangles.append({
                        "points": [
                            [float(record[0]), float(record[1]), float(record[2])],
                            [float(record[3]), float(record[4]), float(record[5])],
                            [float(record[6]), float(record[7]), float(record[8])],
                        ],
                        "material": materials[material_index]["name"],
                        "materialKind": materials[material_index]["materialKind"],
                    })
                if triangles:
                    return {
                        "available": True, "source": primitive_name,
                        "triangles": triangles, "materials": materials,
                        "summary": summary,
                    }
    except Exception as exc:
        _write_asset_log(f"[COLLISION] {archive_path.name}: {type(exc).__name__}: {exc}")
        return {"available": False, "reason": f"{type(exc).__name__}: {exc}", "triangles": [], "materials": []}
    reason = "В архиве не найдена валидная пара collision *.primitives_processed + *.visual_processed."
    _write_asset_log(f"[COLLISION] {archive_path.name}: {reason}")
    return {
        "available": False,
        "reason": reason,
        "triangles": [], "materials": [],
    }


def _tech_tree_source_path(nation: str) -> Path:
    nation_id = str(nation or "").casefold()
    if nation_id not in {key for key, _label in NATIONS}:
        raise ValueError(f"Неизвестная нация: {nation_id}")
    filename = f"{nation_id}-tree.xml"
    modified = config.MODIFIED_TECHTREE_DIR / filename
    original = config.ORIGINAL_TECHTREE_DIR / filename
    return modified if modified.is_file() else original


def _tree_xml_nodes(nation: str) -> dict[str, dict]:
    """Read modified tech tree when present, otherwise the untouched original."""
    source = _tech_tree_source_path(nation)
    if not source.is_file():
        _write_asset_log(f"[TECH TREE] source file not found: {source.name}")
        return {}
    try:
        root = _xml_root(source.read_bytes())
    except OSError as exc:
        _write_asset_log(f"[TECH TREE] cannot read {source}: {exc}")
        return {}
    if root is None:
        _write_asset_log(f"[TECH TREE] cannot parse XML: {source}")
        return {}
    nodes = next((node for node in root.iter() if _local_name(node.tag) == "nodes"), None)
    if nodes is None:
        _write_asset_log(f"[TECH TREE] <nodes> section not found: {source}")
        return {}
    result = {}
    for node in list(nodes):
        if not isinstance(node.tag, str):
            continue
        technical_id = node.tag.rsplit("}", 1)[-1].split(":")[-1]
        row_node = next((child for child in list(node) if _local_name(child.tag) == "row"), None)
        column_node = next((child for child in list(node) if _local_name(child.tag) == "column"), None)
        try:
            grid_row = max(1, int(float(row_node.text))) if row_node is not None and row_node.text else 1
        except (TypeError, ValueError):
            grid_row = 1
        try:
            grid_column = max(1, int(float(column_node.text))) if column_node is not None and column_node.text else 1
        except (TypeError, ValueError):
            grid_column = 1
        lines = next((child for child in list(node) if _local_name(child.tag) == "lines"), None)
        children = [child.tag.rsplit("}", 1)[-1].split(":")[-1] for child in (list(lines) if lines is not None else []) if isinstance(child.tag, str)]
        result[technical_id.casefold()] = {
            "technicalId": technical_id, "gridRow": grid_row,
            "gridColumn": grid_column, "treeChildren": children,
        }
    for item in result.values():
        for child_id in item["treeChildren"]:
            child = result.get(child_id.casefold())
            if child is not None:
                child.setdefault("treeParents", []).append(item["technicalId"])
    for item in result.values():
        item.setdefault("treeParents", [])
        item["treeChildrenXml"] = list(item.get("treeChildren") or [])
        item["treeParentsXml"] = list(item.get("treeParents") or [])
    return result


def _save_tech_tree(nation: str, nodes_payload) -> dict:
    """Save coordinates and vehicle progression links only under hook/techtree/modified."""
    nation_id = str(nation or "").casefold()
    if nation_id not in {key for key, _label in NATIONS}:
        raise ValueError(f"Неизвестная нация: {nation_id}")
    if not isinstance(nodes_payload, list) or not nodes_payload:
        raise ValueError("Ожидался непустой список узлов дерева")
    if len(nodes_payload) > 4000:
        raise ValueError("Слишком много узлов дерева")

    normalised = {}
    for item in nodes_payload:
        if not isinstance(item, dict):
            raise ValueError("Каждый узел дерева должен быть объектом")
        technical_id = _safe_id(item.get("technicalId", ""))
        key = technical_id.casefold()
        if key in normalised:
            raise ValueError(f"Узел {technical_id} повторяется")
        try:
            row = max(1, min(999, int(float(item.get("gridRow", 1)))))
            column = max(1, min(999, int(float(item.get("gridColumn", 1)))))
        except (TypeError, ValueError):
            raise ValueError(f"Некорректная позиция узла {technical_id}")
        raw_children = item.get("treeChildren", [])
        if not isinstance(raw_children, list):
            raise ValueError(f"Связи узла {technical_id} должны быть массивом")
        children = []
        seen_children = set()
        for value in raw_children:
            child_id = _safe_id(value)
            child_key = child_id.casefold()
            if child_key == key:
                raise ValueError(f"Узел {technical_id} не может ссылаться на самого себя")
            if child_key not in seen_children:
                seen_children.add(child_key)
                children.append(child_id)
        normalised[key] = {
            "technicalId": technical_id,
            "gridRow": row,
            "gridColumn": column,
            "treeChildren": children,
        }

    available = set(normalised)
    for item in normalised.values():
        for child_id in item["treeChildren"]:
            if child_id.casefold() not in available:
                raise ValueError(
                    f"Связь {item['technicalId']} → {child_id}: узел отсутствует в дереве"
                )

    filename = f"{nation_id}-tree.xml"
    source = _tech_tree_source_path(nation_id)
    target = config.MODIFIED_TECHTREE_DIR / filename
    config.MODIFIED_TECHTREE_DIR.mkdir(parents=True, exist_ok=True)

    # First edit creates a working copy; the original file is never written.
    if not target.is_file() and source.is_file():
        shutil.copy2(source, target)
    if target.is_file():
        root = _xml_root(target.read_bytes())
        if root is None:
            raise ValueError(f"Не удалось прочитать XML дерева {target}")
    else:
        root = ET.Element("root")
    nodes = next(
        (child for child in list(root) if _local_name(child.tag) == "nodes"),
        None,
    )
    if nodes is None:
        nodes = ET.SubElement(root, "nodes")

    existing = {
        _module_id(node).casefold(): node
        for node in list(nodes)
        if isinstance(node.tag, str)
    }
    for key, item in normalised.items():
        node = existing.get(key)
        if node is None:
            node = ET.SubElement(nodes, item["technicalId"])
            existing[key] = node
        for tag_name, value in (
            ("row", item["gridRow"]),
            ("column", item["gridColumn"]),
        ):
            child = next(
                (part for part in list(node) if _local_name(part.tag) == tag_name),
                None,
            )
            if child is None:
                child = ET.SubElement(node, tag_name)
            child.text = str(value)

        old_lines = next(
            (part for part in list(node) if _local_name(part.tag) == "lines"),
            None,
        )
        if old_lines is None and item["treeChildren"]:
            old_lines = ET.Element("lines")
            node.append(old_lines)
        if old_lines is not None:
            previous = {
                _module_id(child).casefold(): child
                for child in list(old_lines)
                if isinstance(child.tag, str)
            }
            replacements = []
            for child_id in item["treeChildren"]:
                child = previous.get(child_id.casefold())
                if child is None:
                    child = ET.Element(child_id)
                replacements.append(child)
            if replacements:
                old_lines[:] = replacements
            else:
                node.remove(old_lines)

    ET.indent(root, space="    ")
    payload = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    temporary = target.with_suffix(target.suffix + ".tmp")
    try:
        temporary.write_bytes(payload)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    edge_count = sum(len(item["treeChildren"]) for item in normalised.values())
    _write_asset_log(
        f"[TECH TREE] saved {nation_id}: nodes={len(normalised)}, edges={edge_count}, path={target}"
    )
    return {
        "nation": nation_id,
        "nodes": len(normalised),
        "edges": edge_count,
        "path": str(target),
        "source": "modified",
    }


def _tree_archive_summary(stage: str, archive_path: Path, nation: str) -> dict | None:
    """Read only the manifest, editor metadata and display XML needed for one tree node."""
    model_id = archive_path.stem
    try:
        with zipfile.ZipFile(archive_path, "r") as archive:
            manifest = _read_manifest(archive)
            editor = _read_editor(archive)
            metadata = manifest.get("metadata", {}) if isinstance(manifest, dict) else {}
            actual_nation = str(
                editor.get("nation") or metadata.get("nation") or "ussr"
            ).casefold()
            if actual_nation != nation.casefold():
                return None

            # Converted archives do not yet have editor.json. Extract only the
            # two small definition XMLs and PO file rather than loading all modules.
            if not editor.get("name") or not editor.get("description"):
                names = set(archive.namelist())
                list_member = _list_member(names, model_id)
                list_root = _xml_root(archive.read(list_member)) if list_member else None
                vehicle_root = _xml_root(archive.read("vehicle.xml")) if "vehicle.xml" in names else None
                translations = {}
                if "text.po" in names:
                    try:
                        translations = read_po(archive.read("text.po"))
                    except Exception:
                        translations = {}
                defaults = _default_editor(
                    model_id, manifest, list_root, vehicle_root, translations
                )
                for key, value in defaults.items():
                    if editor.get(key) in (None, ""):
                        editor[key] = value

            if stage != "extracted" and (not editor.get("name") or not editor.get("description")):
                original_text = _source_display_defaults(model_id)
                for key in ("name", "shortName", "description"):
                    if not editor.get(key) and original_text.get(key):
                        editor[key] = original_text[key]

            editor.setdefault("technicalId", model_id)
            editor.setdefault("name", model_id)
            editor.setdefault("shortName", "")
            editor.setdefault("description", "")
            editor.setdefault("tier", 1)
            editor.setdefault("gridRow", editor.get("tier") or 1)
            editor.setdefault("gridColumn", 1)
            editor.setdefault("purchasePrice", 0)
            editor.setdefault("researchExperience", 0)
            editor.setdefault("nextVehicleId", "")
            editor["nation"] = actual_nation
            return {
                "id": model_id,
                "name": editor.get("name") or model_id,
                "shortName": editor.get("shortName") or "",
                "description": editor.get("description") or "",
                "technicalId": editor.get("technicalId") or model_id,
                "nation": actual_nation,
                "tier": editor.get("tier") or 1,
                "gridRow": editor.get("gridRow") or editor.get("tier") or 1,
                "gridColumn": editor.get("gridColumn") or 1,
                "treeCoordinatesSet": bool(editor.get("treeCoordinatesSet")),
                "purchasePrice": editor.get("purchasePrice") or 0,
                "researchExperience": editor.get("researchExperience") or 0,
                "nextVehicleId": editor.get("nextVehicleId") or "",
                "moduleUnlocks": editor.get("moduleUnlocks") or {},
                "stage": stage,
            }
    except (OSError, zipfile.BadZipFile, RuntimeError, KeyError, ValueError):
        return None


def _stage_index(stage: str, nation: str) -> tuple[dict[str, dict], dict[str, dict]]:
    by_technical_id: dict[str, dict] = {}
    by_archive_id: dict[str, dict] = {}
    if stage == "extracted":
        directory = config.EXTRACTED_DIR
    elif stage == "converted":
        directory = config.CONVERTED_DIR
    elif stage in {"vehicle-res", "vehicle_res", "validated"}:
        _migrate_legacy_validated_archives()
        directory = VALIDATED_DIR
        stage = "vehicle-res"
    else:
        raise ValueError(f"Unknown tree archive stage: {stage}")

    if not directory.is_dir():
        return by_technical_id, by_archive_id
    for archive_path in sorted(directory.glob("*.zip"), key=lambda item: item.name.casefold()):
        if not SAFE_ID.fullmatch(archive_path.stem):
            continue
        summary = _tree_archive_summary(stage, archive_path, nation)
        if summary is None:
            continue
        by_archive_id[summary["id"].casefold()] = summary
        technical_id = str(summary.get("technicalId") or summary["id"]).casefold()
        by_technical_id.setdefault(technical_id, summary)
    return by_technical_id, by_archive_id


def _nation_archives(nation: str) -> dict:
    stages = {
        stage: _stage_index(stage, nation)
        for stage in ("extracted", "converted", "vehicle-res")
    }
    extracted_by_tech, extracted_by_archive = stages["extracted"]
    converted_by_tech, converted_by_archive = stages["converted"]
    vehicle_res_by_tech, vehicle_res_by_archive = stages["vehicle-res"]
    return {
        "extracted_by_tech": extracted_by_tech, "extracted_by_archive": extracted_by_archive,
        "converted_by_tech": converted_by_tech, "converted_by_archive": converted_by_archive,
        "vehicle_res_by_tech": vehicle_res_by_tech, "vehicle_res_by_archive": vehicle_res_by_archive,
    }


def _id_grid_path(nation: str) -> Path:
    nation_id = str(nation or "").casefold()
    if nation_id not in {key for key, _label in NATIONS}:
        raise ValueError(f"Неизвестная нация: {nation_id}")
    return ID_GRID_DIR / f"{nation_id}.json"


def _read_id_grid(nation: str) -> list[str | None]:
    path = _id_grid_path(nation)
    if not path.is_file():
        return [None] * 256
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"Не удалось прочитать таблицу ID {path}: {exc}") from exc
    slots = payload.get("slots") if isinstance(payload, dict) else None
    if not isinstance(slots, list) or len(slots) != 256:
        raise ValueError(f"Таблица {path.name} должна содержать ровно 256 ячеек")
    normalised, used = [], set()
    for value in slots:
        vehicle_id = str(value).strip() if value not in (None, "") else None
        if vehicle_id:
            vehicle_id = _safe_id(vehicle_id)
            if vehicle_id.casefold() in used:
                raise ValueError(f"Машина {vehicle_id} назначена в таблице повторно")
            used.add(vehicle_id.casefold())
        normalised.append(vehicle_id)
    return normalised


def _save_id_grid(nation: str, slots) -> dict:
    path = _id_grid_path(nation)
    if not isinstance(slots, list) or len(slots) != 256:
        raise ValueError("Для каждой нации необходимо ровно 256 ячеек (ID 0–255)")
    normalised, used = [], set()
    for value in slots:
        vehicle_id = str(value).strip() if value not in (None, "") else None
        if vehicle_id:
            vehicle_id = _safe_id(vehicle_id)
            if vehicle_id.casefold() in used:
                raise ValueError(f"Машина {vehicle_id} назначена в таблице повторно")
            used.add(vehicle_id.casefold())
        normalised.append(vehicle_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps({
        "nation": str(nation).casefold(), "slots": normalised
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)
    return {"nation": str(nation).casefold(), "assigned": len(used), "path": str(path)}


def _add_tree_to_id_grid(nation: str) -> dict:
    nation_id = str(nation or "").casefold()
    if nation_id not in {key for key, _label in NATIONS}:
        raise ValueError(f"Неизвестная нация: {nation_id}")

    rows = sorted(
        _tree_data(nation_id),
        key=lambda row: (
            int(row.get("gridRow") or 1),
            int(row.get("gridColumn") or 1),
            str(row.get("technicalId") or "").casefold(),
        ),
    )
    tree_vehicles = []
    missing_archives = []
    seen = set()

    for row in rows:
        technical_id = str(row.get("technicalId") or row.get("id") or "")
        archive_id = str(row.get("archiveId") or "").strip()
        key = archive_id.casefold()
        if not archive_id or not row.get("converted"):
            missing_archives.append(technical_id)
            continue
        if key in seen:
            continue
        seen.add(key)
        tree_vehicles.append(archive_id)

    if missing_archives:
        raise ValueError(
            "Нельзя записать всё дерево: нет готового архива Converted/VehicleRes для: "
            + ", ".join(missing_archives[:40])
        )
    if len(tree_vehicles) > 256:
        raise ValueError(
            f"В дереве {len(tree_vehicles)} машин, но таблица ID вмещает только 256"
        )

    slots = [None] * 256
    for index, archive_id in enumerate(tree_vehicles):
        slots[index] = archive_id

    result = _save_id_grid(nation_id, slots)
    return {
        "nation": nation_id,
        "addedCount": len(tree_vehicles),
        "assignedTotal": len(tree_vehicles),
        "assigned": tree_vehicles,
        "replacedPreviousAssignments": True,
        "path": result["path"],
    }


def _tree_data(nation: str | None = None) -> list[dict]:
    """Return the nation tree plus any ID-assigned vehicles missing from its XML."""

    nation_id = str(nation or "ussr").casefold()
    if nation_id not in {key for key, _label in NATIONS}:
        raise ValueError(f"Неизвестная нация: {nation_id}")
    stock_nodes = _tree_xml_nodes(nation_id)
    archives = _nation_archives(nation_id)
    assigned_archive_ids = {
        str(value).casefold(): str(value)
        for value in _read_id_grid(nation_id) if value
    }
    assigned_archives = set(assigned_archive_ids)
    rows, seen = [], set()

    def add_row(technical_id: str, stock: dict | None, archive_item: dict | None):
        key = technical_id.casefold()
        if key in seen:
            return
        seen.add(key)
        extracted = archives["extracted_by_tech"].get(key) or archives["extracted_by_archive"].get(key)
        converted = archives["converted_by_tech"].get(key) or archives["converted_by_archive"].get(key)
        vehicle_res = archives["vehicle_res_by_tech"].get(key) or archives["vehicle_res_by_archive"].get(key)
        archive = vehicle_res or converted or extracted or archive_item or {}
        archive_id = str(archive.get("id") or "")
        if not archive_id:
            archive_id = str((vehicle_res or converted or extracted or archive_item or {}).get("id") or "")
        has_stock_node = stock is not None
        stock = stock or {
            "gridRow": (vehicle_res or converted or archive_item or {}).get("gridRow", 1),
            "gridColumn": (vehicle_res or converted or archive_item or {}).get("gridColumn", 1),
            "treeChildren": [], "treeParents": [],
            "treeChildrenXml": [], "treeParentsXml": [],
        }
        if vehicle_res and vehicle_res.get("treeCoordinatesSet"):
            position = vehicle_res
        elif has_stock_node:
            position = stock
        else:
            position = vehicle_res or converted or stock
        row_num = max(1, int(position.get("gridRow") or stock.get("gridRow") or 1))
        column_num = max(1, int(position.get("gridColumn") or stock.get("gridColumn") or 1))
        children = stock.get("treeChildren", [])
        parents = stock.get("treeParents", [])
        has_slot = bool(archive_id and archive_id.casefold() in assigned_archives)
        is_converted = bool(converted or vehicle_res)
        if not is_converted:
            status = "missing"
        elif has_slot:
            status = "ready"
        elif not parents and (row_num != 1 or column_num != 1):
            status = "orphan"
        elif children:
            status = "module"
        else:
            status = "building"
        main = vehicle_res or converted or extracted or archive_item or {}
        source_stage = "vehicle-res" if vehicle_res else ("converted" if converted else ("extracted" if extracted else ""))
        rows.append({
            "id": archive_id or technical_id, "archiveId": archive_id,
            "extractId": (extracted or {}).get("id", ""),
            "technicalId": technical_id, "name": main.get("name") or technical_id,
            "shortName": main.get("shortName", ""), "description": main.get("description", ""),
            "nation": nation_id, "tier": main.get("tier", 1),
            "purchasePrice": main.get("purchasePrice", 0),
            "researchExperience": main.get("researchExperience", 0),
            "nextVehicleId": main.get("nextVehicleId", ""),
            "gridRow": row_num, "gridColumn": column_num,
            "treeChildren": list(children), "treeParents": list(parents),
            "treeChildrenXml": list(stock["treeChildrenXml"]) if "treeChildrenXml" in stock else list(children),
            "treeParentsXml": list(stock["treeParentsXml"]) if "treeParentsXml" in stock else list(parents),
            "moduleUnlocks": main.get("moduleUnlocks", {}),
            "converted": is_converted, "validated": has_slot,
            "vehicleRes": bool(vehicle_res), "sourceStage": source_stage,
            "hasIdSlot": has_slot, "status": status, "image": main.get("image", ""),
        })

    for key, stock in stock_nodes.items():
        add_row(stock["technicalId"], stock, None)

    assigned_archive_sources = (
        archives["vehicle_res_by_archive"],
        archives["converted_by_archive"],
        archives["extracted_by_archive"],
    )
    for archive_key in sorted(assigned_archives):
        archive_id = assigned_archive_ids[archive_key]
        archive_item = next(
            (items.get(archive_key) for items in assigned_archive_sources if items.get(archive_key)),
            None,
        )
        technical_id = str(
            (archive_item or {}).get("technicalId")
            or (archive_item or {}).get("id")
            or archive_id
        )
        if technical_id.casefold() not in seen:
            add_row(
                technical_id,
                stock_nodes.get(technical_id.casefold()),
                archive_item or {"id": archive_id, "technicalId": technical_id, "name": technical_id},
            )

    by_technical_id = {
        row["technicalId"].casefold(): row for row in rows
    }
    for row in rows:
        unlocks = row.get("moduleUnlocks", {})
        if not isinstance(unlocks, dict):
            continue
        for _category, module_targets in unlocks.items():
            if not isinstance(module_targets, dict):
                continue
            for _module_id, target_id in module_targets.items():
                target = by_technical_id.get(str(target_id or "").casefold())
                if not target or target is row:
                    continue
                if target["technicalId"].casefold() not in {
                    value.casefold() for value in row["treeChildren"]
                }:
                    row["treeChildren"].append(target["technicalId"])
                if row["technicalId"].casefold() not in {
                    value.casefold() for value in target["treeParents"]
                }:
                    target["treeParents"].append(row["technicalId"])

    for row in rows:
        next_id = str(row.get("nextVehicleId") or "").casefold()
        target = by_technical_id.get(next_id)
        if not target or target is row:
            continue
        if next_id not in {value.casefold() for value in row["treeChildren"]}:
            row["treeChildren"].append(target["technicalId"])
        if row["technicalId"].casefold() not in {
            value.casefold() for value in target["treeParents"]
        }:
            target["treeParents"].append(row["technicalId"])

    return sorted(rows, key=lambda item: (
        int(item.get("gridRow") or 1), int(item.get("gridColumn") or 1),
        item["technicalId"].casefold()
    ))


def _id_grid_data(nation: str) -> dict:
    nation_id = str(nation or "ussr").casefold()
    if nation_id not in {key for key, _label in NATIONS}:
        raise ValueError(f"Неизвестная нация: {nation_id}")
    slots = _read_id_grid(nation_id)
    archives = _nation_archives(nation_id)
    by_archive = {}
    # The 16x16 ID assignment pool is intentionally broader than the visible
    # nation tree: every converted archive for this nation remains selectable.
    for stage_name in ("converted", "vehicle_res"):
        for key, item in archives[f"{stage_name}_by_archive"].items():
            current = by_archive.get(key)
            if current is None or stage_name == "vehicle_res":
                by_archive[key] = dict(item)
                by_archive[key]["stage"] = (
                    "vehicle-res" if stage_name == "vehicle_res" else "converted"
                )
    assigned = {str(value).casefold() for value in slots if value}
    vehicles = []
    for archive_key, row in sorted(
        by_archive.items(), key=lambda item: (
            int(item[1].get("tier") or 1),
            str(item[1].get("name") or item[1].get("id") or "").casefold(),
        )
    ):
        archive_id = str(row.get("id") or archive_key)
        technical_id = str(row.get("technicalId") or archive_id)
        grid_row = max(1, int(row.get("gridRow") or row.get("tier") or 1))
        grid_column = max(1, int(row.get("gridColumn") or 1))
        has_slot = archive_id.casefold() in assigned
        vehicles.append({
            "id": archive_id,
            "technicalId": technical_id,
            "name": row.get("name") or technical_id,
            "nation": nation_id,
            "converted": True,
            "validated": has_slot,
            "orphan": (grid_row != 1 or grid_column != 1) and not has_slot,
            "sourceStage": row["stage"],
            "vehicleRes": row["stage"] == "vehicle-res",
            "assigned": has_slot,
            "gridRow": grid_row,
            "gridColumn": grid_column,
        })
    return {"nation": nation_id, "slots": slots, "vehicles": vehicles}


def _build_techtrees(include_all_converted: bool = False) -> dict:
    converted_ids = {
        path.stem.casefold()
        for path in config.CONVERTED_DIR.glob("*.zip")
        if path.is_file()
    } if include_all_converted else set()
    rows = [
        row for nation, _label in NATIONS
        for row in _tree_data(nation)
        if (
            (row.get("converted") and str(row.get("id") or "").casefold() in converted_ids)
            if include_all_converted else row.get("hasIdSlot")
        )
    ]
    if include_all_converted:
        existing_keys = {
            (row["nation"], str(row["technicalId"]).casefold())
            for row in rows
        }
        for nation, _label in NATIONS:
            archives = _nation_archives(nation)
            converted_by_archive = archives["converted_by_archive"]
            vehicle_res_by_archive = archives["vehicle_res_by_archive"]
            for archive_id in converted_ids:
                summary = (
                    vehicle_res_by_archive.get(archive_id)
                    or converted_by_archive.get(archive_id)
                )
                if not summary:
                    continue
                technical_id = str(summary.get("technicalId") or summary.get("id") or "")
                key = (nation, technical_id.casefold())
                if not technical_id or key in existing_keys:
                    continue
                rows.append({
                    "id": str(summary.get("id") or archive_id),
                    "archiveId": str(summary.get("id") or archive_id),
                    "technicalId": technical_id,
                    "nation": nation,
                    "name": summary.get("name") or technical_id,
                    "tier": summary.get("tier") or 1,
                    "gridRow": summary.get("gridRow") or summary.get("tier") or 1,
                    "gridColumn": summary.get("gridColumn") or 1,
                    "treeChildren": [],
                    "nextVehicleId": summary.get("nextVehicleId") or "",
                })
                existing_keys.add(key)

    grouped = {}
    for row in rows:
        grouped.setdefault(row["nation"], []).append(row)
    modified_dir = config.MODIFIED_TECHTREE_DIR
    modified_dir.mkdir(parents=True, exist_ok=True)
    built = []
    for nation, _label in NATIONS:
        vehicles = grouped.get(nation, [])
        if nation not in {key for key, _label in NATIONS}:
            continue
        filename = f"{nation}-tree.xml"
        modified_source = modified_dir / filename
        original_source = config.ORIGINAL_TECHTREE_DIR / filename
        source = modified_source if modified_source.is_file() else original_source
        if source.is_file():
            try:
                root = ET.fromstring(source.read_bytes())
            except ET.ParseError:
                root = ET.Element("root")
        else:
            root = ET.Element("root")
        nodes = root.find("nodes")
        if nodes is None:
            nodes = ET.SubElement(root, "nodes")
        if include_all_converted and modified_source.is_file() and original_source.is_file():
            try:
                stock_root = ET.fromstring(original_source.read_bytes())
                stock_nodes = stock_root.find("nodes")
            except ET.ParseError:
                stock_nodes = None
            if stock_nodes is not None:
                existing_keys = {
                    child.tag.rsplit("}", 1)[-1].casefold()
                    for child in list(nodes)
                    if isinstance(child.tag, str)
                }
                for stock_node in list(stock_nodes):
                    if not isinstance(stock_node.tag, str):
                        continue
                    stock_key = stock_node.tag.rsplit("}", 1)[-1].casefold()
                    if stock_key not in existing_keys:
                        nodes.append(ET.fromstring(ET.tostring(stock_node, encoding="utf-8")))
                        existing_keys.add(stock_key)
        # Retain original metadata for stock nodes and clone the stock template
        # when a technical ID was overridden. Only IDs assigned in the 16x16
        # nation table are written to the output tree.
        original_nodes = {
            child.tag.rsplit("}", 1)[-1].casefold(): child
            for child in list(nodes)
        }
        all_targets = {str(row["technicalId"]).casefold() for row in vehicles}
        if include_all_converted:
            all_targets.update(original_nodes)
        for row in vehicles:
            tech_id = _safe_id(row["technicalId"])
            node = original_nodes.get(tech_id.casefold())
            if node is None:
                template = original_nodes.get(str(row["id"]).casefold())
                if template is not None:
                    node = ET.fromstring(ET.tostring(template, encoding="utf-8"))
                    node.tag = tech_id
                    nodes.append(node)
                    original_nodes[tech_id.casefold()] = node
                else:
                    node = ET.SubElement(nodes, tech_id)
                    original_nodes[tech_id.casefold()] = node
            row_node = node.find("row")
            if row_node is None:
                row_node = ET.SubElement(node, "row")
            row_node.text = str(max(1, int(row.get("gridRow") or row.get("tier") or 1)))
            column_node = node.find("column")
            if column_node is None:
                column_node = ET.SubElement(node, "column")
            column_node.text = str(max(1, int(row.get("gridColumn") or 1)))
            old_lines = node.find("lines")
            stock_children = list(dict.fromkeys(
                [child.tag.rsplit("}", 1)[-1] for child in list(old_lines or []) if isinstance(child.tag, str)]
                + list(row.get("treeChildren") or [])
            ))
            if old_lines is not None:
                node.remove(old_lines)
            next_id = str(row.get("nextVehicleId") or "").strip()
            child_ids = [child for child in stock_children if child.casefold() in all_targets]
            if next_id and next_id.casefold() in all_targets and next_id.casefold() not in {value.casefold() for value in child_ids}:
                child_ids.append(next_id)
            if child_ids:
                lines = ET.SubElement(node, "lines")
                for child_id in child_ids:
                    ET.SubElement(lines, _safe_id(child_id))
        if not include_all_converted:
            for old_node in list(nodes):
                if old_node.tag.rsplit("}", 1)[-1].casefold() not in all_targets:
                    nodes.remove(old_node)
        grid = root.find("grid")
        if grid is None:
            grid = ET.SubElement(root, "grid")
        if grid.text is None or not grid.text.strip():
            grid.text = "grid_1"
        rows_node = grid.find("rows")
        if rows_node is None:
            rows_node = ET.SubElement(grid, "rows")
        columns_node = grid.find("columns")
        if columns_node is None:
            columns_node = ET.SubElement(grid, "columns")
        existing_rows = [
            int(node.findtext("row") or 1)
            for node in list(nodes)
            if include_all_converted and node.find("row") is not None
        ]
        rows_node.text = str(max(
            [int(row.get("gridRow") or row.get("tier") or 1) for row in vehicles]
            + existing_rows + [1]
        ))
        existing_columns = [
            int(node.findtext("column") or 1)
            for node in list(nodes)
            if include_all_converted and node.find("column") is not None
        ]
        columns_node.text = str(max(
            [int(row.get("gridColumn") or 1) for row in vehicles]
            + existing_columns + [1]
        ))
        ET.indent(root, space="    ")
        target = modified_dir / filename
        target.write_bytes(ET.tostring(root, encoding="utf-8", xml_declaration=True))
        built.append(str(target))
    return {"files": built, "vehicles": len(rows)}


def _run_extract():
    generated = None
    if not config.EXTRACT_CSV.is_file():
        generated = extractor.generate_extract_csv()
    _clear_source_icon_cache()
    extracted = extractor.extract_all()
    return {"ids": generated, "extraction": extracted}


def _run_convert(ids: list[str]):
    selected = []
    available = {row["id"].casefold() for row in _id_rows()}
    for value in ids:
        model_id = _safe_id(value)
        if model_id.casefold() not in available:
            raise ValueError(f"{model_id}: ID отсутствует в extract.csv")
        if not (config.EXTRACTED_DIR / f"{model_id}.zip").is_file():
            raise ValueError(f"{model_id}: сначала выполните извлечение")
        selected.append(model_id)
    if not selected:
        return {"requested": 0, "converted": 0, "message": "Нет новых отмеченных машин"}
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", newline="", suffix=".csv", delete=False
    ) as stream:
        writer = csv.writer(stream)
        writer.writerow(["model_id"])
        writer.writerows([[value] for value in selected])
        selected_csv = Path(stream.name)
    try:
        return conversion.convert_all(
            extracted_dir=config.EXTRACTED_DIR,
            converted_dir=config.CONVERTED_DIR,
            input_csv=selected_csv,
            clean_output=False,
            force=False,
        )
    finally:
        selected_csv.unlink(missing_ok=True)


def _auto_assign_tree_to_id_grid(
    nation: str, tree_nodes: dict, archive_ids: list[str]
) -> dict:
    """Assign ready branch archives to internal IDs in tree row/column order."""
    nation_id = str(nation or "").casefold()
    eligible = {}
    for value in archive_ids:
        archive_id = _safe_id(value)
        eligible.setdefault(archive_id.casefold(), archive_id)

    ordered = []
    seen = set()
    for node in tree_nodes.values():
        if not isinstance(node, dict):
            continue
        technical_id = str(node.get("technicalId") or "").strip()
        model_id = model_converter.canonical_vehicle_id(technical_id)
        if not model_id:
            continue
        archive_id = eligible.get(str(model_id).casefold())
        if not archive_id or archive_id.casefold() in seen:
            continue
        seen.add(archive_id.casefold())
        try:
            row = max(1, int(float(node.get("gridRow") or 1)))
            column = max(1, int(float(node.get("gridColumn") or 1)))
        except (TypeError, ValueError):
            raise ValueError(f"Некорректные координаты узла {technical_id}")
        ordered.append((row, column, technical_id.casefold(), archive_id))

    ordered.sort(key=lambda item: (item[0], item[1], item[2]))
    slots = _read_id_grid(nation_id)
    original_slots = slots[:]
    previous_slots = {
        str(value).casefold(): index
        for index, value in enumerate(slots)
        if value
    }
    branch_ids = {item[3].casefold() for item in ordered}
    available_for_branch = sum(
        1 for value in slots
        if value is None or str(value).casefold() in branch_ids
    )
    reorder_existing = len(ordered) <= available_for_branch

    if reorder_existing:
        for index, value in enumerate(slots):
            if value and str(value).casefold() in branch_ids:
                slots[index] = None

    newly_assigned = []
    reordered = []
    already_in_order = []
    no_space = []
    entries = []
    next_slot = 0

    for row, column, _technical_key, archive_id in ordered:
        key = archive_id.casefold()
        previous_slot = previous_slots.get(key)
        if previous_slot is not None and not reorder_existing:
            already_in_order.append(archive_id)
            entries.append({
                "id": archive_id, "slot": previous_slot,
                "row": row, "column": column,
            })
            continue

        while next_slot < len(slots) and slots[next_slot] is not None:
            next_slot += 1
        if next_slot >= len(slots):
            no_space.append(archive_id)
            continue

        slots[next_slot] = archive_id
        entry = {
            "id": archive_id, "slot": next_slot,
            "row": row, "column": column,
        }
        entries.append(entry)
        if previous_slot is None:
            newly_assigned.append(archive_id)
        elif previous_slot != next_slot:
            reordered.append({
                "id": archive_id, "from": previous_slot, "to": next_slot,
            })
        else:
            already_in_order.append(archive_id)
        next_slot += 1

    saved = _save_id_grid(nation_id, slots) if slots != original_slots else {}
    return {
        "assigned": len(newly_assigned),
        "reordered": reordered,
        "alreadyInOrder": len(already_in_order),
        "notAssigned": no_space,
        "entries": entries,
        "tableAssigned": sum(1 for value in slots if value),
        "path": saved.get("path"),
    }


def _run_tree_extract_valid(nation: str) -> dict:
    nation_id = str(nation or "").casefold()
    tree_nodes = _tree_xml_nodes(nation_id)
    if not tree_nodes:
        raise ValueError(f"В дереве {nation_id} нет узлов для обработки")

    requested = []
    excluded = []
    invalid = []
    for node in tree_nodes.values():
        raw_id = str(node.get("technicalId") or "").strip()
        model_id = model_converter.canonical_vehicle_id(raw_id)
        if not model_id:
            invalid.append(raw_id)
            continue
        if model_converter.is_excluded_vehicle_id(model_id):
            excluded.append(model_id)
            continue
        requested.append(model_id)
    requested = sorted(set(requested), key=str.casefold)
    if not requested:
        raise ValueError("В выбранном дереве нет подходящих ресурсов машин")

    if not config.EXTRACT_CSV.is_file():
        print("[TREE BULK] extract.csv отсутствует — определяю источники RU/EU")
        extractor.generate_extract_csv()

    source_map = extractor.read_extract_sources(config.EXTRACT_CSV)
    priority = str(config.PRIORITY or "RU").upper()
    if priority not in {"RU", "EU"}:
        priority = "RU"
    alternate = "EU" if priority == "RU" else "RU"

    def run_extraction(model_ids, fallback_client):
        if not model_ids:
            return None
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", newline="", suffix=".csv", delete=False
        ) as stream:
            writer = csv.writer(stream)
            writer.writerow(["ID", "Client"])
            for model_id in model_ids:
                source = source_map.get(model_id.casefold())
                client = source[1] if source else fallback_client
                writer.writerow([model_id, client])
            source_csv = Path(stream.name)
        try:
            return extractor.extract_all(
                extracted_dir=config.EXTRACTED_DIR,
                input_csv=source_csv,
            )
        finally:
            source_csv.unlink(missing_ok=True)

    print(
        f"[TREE BULK] {nation_id}: requested={len(requested)}, "
        f"excluded={len(excluded)}, invalid={len(invalid)}"
    )
    first_extraction = run_extraction(requested, priority)
    extracted_ids = [
        model_id for model_id in requested
        if (config.EXTRACTED_DIR / f"{model_id}.zip").is_file()
        or (config.EXTRACTED_DIR / model_id).is_dir()
    ]
    missing_after_first = [
        model_id for model_id in requested if model_id not in extracted_ids
    ]
    fallback_extraction = None
    if missing_after_first:
        print(
            f"[TREE BULK] {len(missing_after_first)} ID не найдены в назначенном клиенте; "
            f"пробую второй клиент ({alternate})"
        )
        # Retry all IDs missing from their first selected source in the opposite client.
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", newline="", suffix=".csv", delete=False
        ) as stream:
            writer = csv.writer(stream)
            writer.writerow(["ID", "Client"])
            for model_id in missing_after_first:
                source = source_map.get(model_id.casefold())
                preferred_client = source[1] if source else priority
                retry_client = alternate if preferred_client == priority else priority
                writer.writerow([model_id, retry_client])
            retry_csv = Path(stream.name)
        try:
            fallback_extraction = extractor.extract_all(
                extracted_dir=config.EXTRACTED_DIR,
                input_csv=retry_csv,
            )
        finally:
            retry_csv.unlink(missing_ok=True)

    extracted_ids = [
        model_id for model_id in requested
        if (config.EXTRACTED_DIR / f"{model_id}.zip").is_file()
        or (config.EXTRACTED_DIR / model_id).is_dir()
    ]
    if not extracted_ids:
        return {
            "nation": nation_id, "requested": len(requested),
            "extracted": 0, "converted": 0, "markedValid": 0,
            "missing": requested, "excluded": excluded, "invalid": invalid,
            "message": "Не найдено ни одного набора ресурсов в RU/EU",
        }

    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", newline="", suffix=".csv", delete=False
    ) as stream:
        writer = csv.writer(stream)
        writer.writerow(["model_id"])
        writer.writerows([[value] for value in extracted_ids])
        selected_csv = Path(stream.name)
    try:
        conversion_result = conversion.convert_all(
            extracted_dir=config.EXTRACTED_DIR,
            converted_dir=config.CONVERTED_DIR,
            input_csv=selected_csv,
            clean_output=False,
            force=False,
        )
    finally:
        selected_csv.unlink(missing_ok=True)

    converted_ids = [
        model_id for model_id in extracted_ids
        if (config.CONVERTED_DIR / f"{model_id}.zip").is_file()
    ]
    marked_valid = []
    already_valid = []
    validation_errors = []
    for model_id in converted_ids:
        try:
            result = _copy_validated(model_id, overwrite=False)
            if result.get("exists"):
                already_valid.append(model_id)
            else:
                marked_valid.append(model_id)
        except Exception as exc:
            validation_errors.append({
                "id": model_id,
                "error": f"{type(exc).__name__}: {exc}",
            })

    id_grid_result = _auto_assign_tree_to_id_grid(
        nation_id, tree_nodes, marked_valid + already_valid
    )
    print(
        f"[TREE BULK] ID table: added={id_grid_result['assigned']}, "
        f"reordered={len(id_grid_result['reordered'])}, "
        f"already in order={id_grid_result['alreadyInOrder']}, "
        f"no free slots={len(id_grid_result['notAssigned'])}"
    )

    missing = [
        model_id for model_id in requested
        if model_id not in extracted_ids
    ]
    failed_conversion = [
        item.get("model_id") for item in (conversion_result.get("failed") or [])
    ]
    print(
        f"[TREE BULK] finished: extracted={len(extracted_ids)}/{len(requested)}, "
        f"converted={len(converted_ids)}, new VehicleRes={len(marked_valid)}, "
        f"already VehicleRes={len(already_valid)}, missing={len(missing)}, "
        f"conversion failures={len(failed_conversion)}"
    )
    return {
        "nation": nation_id,
        "requested": len(requested),
        "extracted": len(extracted_ids),
        "converted": len(converted_ids),
        "markedValid": len(marked_valid),
        "alreadyValid": len(already_valid),
        "missing": missing,
        "excluded": excluded,
        "invalid": invalid,
        "failedConversion": conversion_result.get("failed", []),
        "validationErrors": validation_errors,
        "idGrid": id_grid_result,
        "extraction": {
            "first": first_extraction,
            "fallback": fallback_extraction,
        },
        "conversion": conversion_result,
    }


def _assigned_pack_records() -> list[dict]:
    _migrate_legacy_validated_archives()
    records = []
    seen_technical_ids = {}
    for nation, _label in NATIONS:
        for internal_id, archive_value in enumerate(_read_id_grid(nation)):
            if not archive_value:
                continue
            archive_id = _safe_id(archive_value)
            validated_path = VALIDATED_DIR / f"{archive_id}.zip"
            converted_path = config.CONVERTED_DIR / f"{archive_id}.zip"
            if validated_path.is_file():
                stage, source = "vehicle-res", validated_path
            elif converted_path.is_file():
                stage, source = "converted", converted_path
            else:
                records.append({
                    "nation": nation, "internalId": internal_id,
                    "archiveId": archive_id, "technicalId": "",
                    "name": archive_id, "stage": "missing", "source": None,
                    "error": "Архив отсутствует в Converted и VehicleRes",
                })
                continue
            try:
                data = _read_vehicle_data(stage, archive_id)
                editor = data["editor"]
                actual_nation_value = (
                    editor.get("nation") or data["metadata"].get("nation") or ""
                )
                actual_nation = str(actual_nation_value).casefold()
                if actual_nation and actual_nation != nation:
                    raise ValueError(
                        f"Архив относится к нации {actual_nation}, а назначен в {nation}"
                    )
                technical_id = _safe_id(editor.get("technicalId") or archive_id)
                key = technical_id.casefold()
                previous = seen_technical_ids.get(key)
                if previous is not None:
                    raise ValueError(
                        f"Technical ID {technical_id} уже назначен: "
                        f"{previous['nation']} / ячейка {previous['internalId']}"
                    )
                record = {
                    "nation": nation, "internalId": internal_id,
                    "archiveId": archive_id, "technicalId": technical_id,
                    "name": editor.get("name") or technical_id,
                    "stage": stage, "source": source, "error": "",
                }
                seen_technical_ids[key] = record
                records.append(record)
            except Exception as exc:
                records.append({
                    "nation": nation, "internalId": internal_id,
                    "archiveId": archive_id, "technicalId": "",
                    "name": archive_id, "stage": "error", "source": None,
                    "error": f"{type(exc).__name__}: {exc}",
                })
    return records


def _pack_preview() -> dict:
    entries = [
        {key: value for key, value in record.items() if key != "source"}
        for record in _assigned_pack_records()
    ]
    return {
        "entries": entries,
        "assigned": len(entries),
        "ready": sum(1 for entry in entries if entry["stage"] in {"converted", "vehicle-res"}),
        "errors": sum(1 for entry in entries if entry["stage"] not in {"converted", "vehicle-res"}),
    }


def _prepared_list_path(nation: str) -> Path:
    return PREPARED_DIR / "scripts" / "item_defs" / "vehicles" / str(nation).casefold() / "list.xml"


def _merge_prepared_nation_list(nation: str, entries: list[ET.Element], package_index=None) -> dict:
    nation_id = str(nation).casefold()
    target = _prepared_list_path(nation_id)
    member = f"scripts/item_defs/vehicles/{nation_id}/list.xml"
    if target.is_file():
        root = _xml_root(target.read_bytes())
        if root is None:
            raise ValueError(f"Не удалось прочитать подготовленный лист {target}")
    else:
        raw = package_index.read(member) if package_index is not None else None
        root = pack_engine._parse_xml(raw, member) if raw is not None else ET.Element("root")

    added = updated = unchanged = 0
    reassigned = 0
    for entry in entries:
        requested_id = pack_engine._numeric_id(
            pack_engine._first_child_text(entry, "id")
        )
        entry_key = _local_name(entry.tag)
        if requested_id is not None:
            owner = next(
                (
                    node for node in list(root)
                    if isinstance(node.tag, str)
                    and _local_name(node.tag).casefold() != entry_key.casefold()
                    and pack_engine._numeric_id(
                        pack_engine._first_child_text(node, "id")
                    ) == requested_id
                ),
                None,
            )
            if owner is not None:
                used_ids = {
                    value for node in list(root)
                    if isinstance(node.tag, str)
                    for value in [
                        pack_engine._numeric_id(
                            pack_engine._first_child_text(node, "id")
                        )
                    ]
                    if value is not None
                }
                replacement_id = max(used_ids, default=-1) + 1
                while replacement_id in used_ids:
                    replacement_id += 1
                pack_engine._set_child_text(owner, "id", str(replacement_id))
                reassigned += 1

        status, _assigned_id = pack_engine._merge_list_entry(root, entry)
        if status == "added":
            added += 1
        elif status == "updated":
            updated += 1
        else:
            unchanged += 1
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(pack_engine._serialize_xml(root))
    return {
        "nation": nation_id, "entries": len(list(root)),
        "added": added, "updated": updated, "unchanged": unchanged,
        "reassignedIds": reassigned,
        "path": str(target),
    }


def _converted_archive_inventory() -> list[dict]:
    return [
        {"name": path.name, "size": path.stat().st_size, "mtimeNs": path.stat().st_mtime_ns}
        for path in sorted(config.CONVERTED_DIR.glob("*.zip"), key=lambda item: item.name.casefold())
        if path.is_file()
    ] if config.CONVERTED_DIR.is_dir() else []


def _vehicle_res_archive_inventory() -> list[dict]:
    return [
        {"name": path.name, "size": path.stat().st_size, "mtimeNs": path.stat().st_mtime_ns}
        for path in sorted(VALIDATED_DIR.glob("*.zip"), key=lambda item: item.name.casefold())
        if path.is_file()
    ] if VALIDATED_DIR.is_dir() else []


def _pack_prepare_preview() -> dict:
    inventory = _converted_archive_inventory()
    manifest_path = PREPARED_DIR / "manifest.json"
    manifest = {}
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            manifest = {}
    prepared = bool(manifest and manifest.get("nations"))
    stale = (
        not prepared
        or manifest.get("sourceArchives") != inventory
        or manifest.get("vehicleResArchives") != _vehicle_res_archive_inventory()
    )
    return {
        "convertedArchives": len(inventory),
        "prepared": prepared,
        "stale": stale,
        "preparedEntries": sum(int(item.get("entries") or 0) for item in (manifest.get("nations") or [])),
        "preparedAt": manifest.get("preparedAt", ""),
        "nations": manifest.get("nations", []),
        "missingLists": manifest.get("missingLists", []),
        "skipped": manifest.get("skipped", []),
    }


def _run_prepare_pack(records: list[dict] | None = None) -> dict:
    records = list(records if records is not None else _assigned_pack_records())
    print(f"[PREPARE] Старт подготовки list.xml: назначено архивов={len(records)}")
    if not records:
        print("[PREPARE][ERROR] Таблицы ID пусты")
        raise ValueError("Таблицы ID пусты. Сначала назначьте машины в таблице 16×16.")

    unavailable = [
        item for item in records
        if item.get("stage") not in {"converted", "vehicle-res"} or not item.get("source")
    ]
    if unavailable:
        for item in unavailable:
            print(
                f"[PREPARE][ERROR] {item.get('nation')}/ID {item.get('internalId')} "
                f"{item.get('archiveId')}: {item.get('error') or 'архив отсутствует'}"
            )
        details = "; ".join(
            f"{item.get('nation')}/{item.get('archiveId')}: {item.get('error') or 'архив отсутствует'}"
            for item in unavailable[:20]
        )
        raise ValueError(
            "В таблице ID есть машины без готового архива: " + details
        )

    entries_by_nation = {nation: [] for nation, _label in NATIONS}
    missing_lists = []
    skipped = []
    source_inventory = []
    vehicle_res_inventory = []

    ordered_records = sorted(
        records,
        key=lambda item: (
            str(item.get("nation") or "").casefold(),
            int(item.get("internalId") or 0),
            str(item.get("technicalId") or "").casefold(),
        ),
    )
    for position, record in enumerate(ordered_records, 1):
        archive_id = _safe_id(record["archiveId"])
        technical_id = _safe_id(record["technicalId"])
        nation = str(record["nation"]).casefold()
        source_path = Path(record["source"])
        print(
            f"[PREPARE][{position}/{len(ordered_records)}] {nation} "
            f"ID={record['internalId']} archive={archive_id} technical={technical_id} "
            f"stage={record['stage']} source={source_path}"
        )

        try:
            with zipfile.ZipFile(source_path, "r") as archive:
                manifest = _read_manifest(archive)
                metadata = manifest.get("metadata", {}) if isinstance(manifest, dict) else {}
                if not isinstance(metadata, dict):
                    metadata = {}

                names = set(archive.namelist())
                list_member = _list_member(names, archive_id)
                if not list_member:
                    missing_lists.append(archive_id)
                    print(f"[PREPARE][ERROR] {archive_id}: list.xml не найден в архиве")
                    continue

                list_root = _xml_root(archive.read(list_member))
                entry = _vehicle_list_entry(list_root, archive_id)
                if entry is None:
                    missing_lists.append(archive_id)
                    print(f"[PREPARE][ERROR] {archive_id}: запись машины не найдена в {list_member}")
                    continue

                entry = ET.fromstring(ET.tostring(entry, encoding="utf-8"))
                entry.tag = technical_id
                resource_root = str(metadata.get("resource_root") or "")
                entry_payload = packaging._rewrite_resource_references(
                    ET.tostring(entry, encoding="utf-8"),
                    resource_root,
                    technical_id,
                )
                entry = _xml_root(entry_payload)
                if entry is None:
                    raise ValueError("Не удалось прочитать запись list.xml после обновления путей")

                # The ID table is the only source of the in-game numeric ID.
                pack_engine._set_child_text(entry, "id", str(int(record["internalId"])))
                entries_by_nation[nation].append((
                    int(record["internalId"]),
                    technical_id.casefold(),
                    entry,
                ))
                print(
                    f"[PREPARE][OK] {archive_id}: {list_member} -> "
                    f"{nation}/list.xml, game ID={record['internalId']}"
                )

                stat = source_path.stat()
                source_info = {
                    "nation": nation,
                    "archive": archive_id,
                    "stage": record["stage"],
                    "size": stat.st_size,
                    "mtimeNs": stat.st_mtime_ns,
                }
                source_inventory.append(source_info)
                if record["stage"] == "vehicle-res":
                    vehicle_res_inventory.append(source_info)
        except (OSError, zipfile.BadZipFile, RuntimeError, KeyError, ValueError) as exc:
            print(f"[PREPARE][ERROR] {archive_id}: {type(exc).__name__}: {exc}")
            skipped.append({
                "id": archive_id,
                "reason": f"{type(exc).__name__}: {exc}",
            })

    if missing_lists or skipped:
        print(
            f"[PREPARE][ERROR] подготовка остановлена: "
            f"без list.xml={len(missing_lists)}, ошибок={len(skipped)}"
        )
        details = []
        if missing_lists:
            details.append("нет list.xml: " + ", ".join(missing_lists))
        if skipped:
            details.append("; ".join(
                f"{item['id']}: {item['reason']}" for item in skipped[:20]
            ))
        raise ValueError(
            "Не удалось подготовить национальные листы для всех машин из таблицы ID. "
            + " | ".join(details)
        )

    selected_nations = {
        str(record.get("nation") or "").casefold()
        for record in ordered_records
    }
    nation_results = []
    for nation, label in NATIONS:
        if nation not in selected_nations:
            continue
        entries = [
            item[2]
            for item in sorted(
                entries_by_nation[nation],
                key=lambda item: (item[0], item[1]),
            )
        ]
        # Rebuild from an empty list on every pack. The ID table is the
        # complete source: no legacy or previous Prepared entries may linger.
        target_path = _prepared_list_path(nation)
        target_path.unlink(missing_ok=True)
        print(f"[PREPARE][NATION] {nation} ({label}): записей={len(entries)} -> {target_path}")
        result = _merge_prepared_nation_list(nation, entries)
        result["name"] = label
        nation_results.append(result)
        print(
            f"[PREPARE][NATION][OK] {nation}: "
            f"added={result.get('added', 0)}, updated={result.get('updated', 0)}, "
            f"unchanged={result.get('unchanged', 0)}"
        )

    prepared_archives = sum(len(values) for values in entries_by_nation.values())
    manifest = {
        "source": "ID_GRID",
        "preparedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "sourceArchives": source_inventory,
        "vehicleResArchives": vehicle_res_inventory,
        "selectedArchives": len(records),
        "preparedArchives": prepared_archives,
        "nations": nation_results,
        "missingLists": [],
        "skipped": [],
        "tree": "Tree files are installed separately from hook/techtree; not generated from the ID table.",
    }
    PREPARED_DIR.mkdir(parents=True, exist_ok=True)
    temporary = PREPARED_DIR / "manifest.json.tmp"
    temporary.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(PREPARED_DIR / "manifest.json")
    print(
        f"[PREPARE][DONE] ID table vehicles={len(records)}; "
        f"national list entries={prepared_archives}; "
        f"manifest={PREPARED_DIR / 'manifest.json'}"
    )
    return manifest


def _run_pack(xml_only: bool = False):
    mode_label = "ТОЛЬКО XML" if xml_only else "ПОЛНАЯ УПАКОВКА"
    print("=" * 72)
    print(f"[PACK][START] {time.strftime('%Y-%m-%d %H:%M:%S')} · {mode_label}")
    print(f"[PACK][PATH] Legacy client: {config.LEGACY_CLIENT_PATH}")
    print(f"[PACK][PATH] res_mods: {config.LEGACY_RES_MODS_VERSION}")
    print(f"[PACK][PATH] Converted: {config.CONVERTED_DIR}")
    print(f"[PACK][PATH] VehicleRes: {VALIDATED_DIR}")
    print(f"[PACK][PATH] old packages: {config.LEGACY_CLIENT_PATH / 'res' / 'packages'}")

    records = _assigned_pack_records()
    print(f"[PACK][ID GRID] записей в таблицах всех наций: {len(records)}")
    for item in records:
        print(
            f"[PACK][ASSIGNMENT] {item.get('nation')} · ID={item.get('internalId')} · "
            f"archive={item.get('archiveId')} · technical={item.get('technicalId') or '—'} · "
            f"stage={item.get('stage')} · source={item.get('source') or 'ОТСУТСТВУЕТ'}"
        )
    if not records:
        print("[PACK][ERROR] все таблицы ID пусты")
        raise ValueError("Таблицы ID пусты. Сначала назначьте машины в таблице 16×16.")

    unavailable = [
        item for item in records
        if item.get("stage") not in {"converted", "vehicle-res"} or not item.get("source")
    ]
    if unavailable:
        print(f"[PACK][ERROR] неподготовленных архивов: {len(unavailable)}")
        for item in unavailable:
            print(
                f"[PACK][ERROR] {item.get('nation')}/ID {item.get('internalId')} "
                f"{item.get('archiveId')}: {item.get('error') or 'архив отсутствует'}"
            )
        details = "; ".join(
            f"{item.get('nation')}/{item.get('archiveId')}: {item.get('error') or 'архив отсутствует'}"
            for item in unavailable[:20]
        )
        raise ValueError("Не все машины из таблицы ID готовы к упаковке: " + details)

    print("[PACK][STAGE 1/4] проверка источников завершена; подготовка национальных list.xml")
    prepared = _run_prepare_pack(records)
    print(
        f"[PACK][LISTS][OK] подготовлено записей={prepared.get('preparedArchives', 0)} "
        f"по нациям={len(prepared.get('nations', []))}"
    )
    archives = sorted(
        records,
        key=lambda item: (
            str(item.get("nation") or "").casefold(),
            int(item.get("internalId") or 0),
            str(item.get("archiveId") or "").casefold(),
        ),
    )
    internal_ids = {
        str(item["technicalId"]).casefold(): int(item["internalId"])
        for item in archives
    }
    vehicle_res_count = sum(
        1 for item in archives if item.get("stage") == "vehicle-res"
    )

    pack_input_dir = config.OUTPUT_DIR / "PackInput"
    print(f"[PACK][STAGE 2/4] подготовка входных архивов: {pack_input_dir}")
    if pack_input_dir.exists():
        print(f"[PACK][CLEAN] удаляю предыдущий PackInput: {pack_input_dir}")
        shutil.rmtree(pack_input_dir)
    package_dir = pack_input_dir / "archives"
    package_dir.mkdir(parents=True, exist_ok=True)
    selected_csv = pack_input_dir / "selected.csv"
    try:
        for position, record in enumerate(archives, 1):
            source = Path(record["source"])
            archive_id = _safe_id(record["archiveId"])
            target = package_dir / f"{archive_id}.zip"
            shutil.copy2(source, target)
            print(
                f"[PACK][INPUT][{position}/{len(archives)}] {record['nation']} "
                f"ID={record['internalId']} {archive_id}: {source.stat().st_size} bytes -> {target}"
            )

        with selected_csv.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["model_id"])
            writer.writerows([[_safe_id(item["archiveId"])] for item in archives])
        print(f"[PACK][INPUT][OK] selected.csv: {len(archives)} машин -> {selected_csv}")
        print(f"[PACK][IDS] технических ID для записи в list.xml: {len(internal_ids)}")
        print("[PACK][STAGE 3/4] запуск упаковщика legacy-ресурсов")

        result = packaging.pack_all(
            converted_dir=package_dir,
            res_mods_version=config.LEGACY_RES_MODS_VERSION,
            old_packages_dir=config.LEGACY_CLIENT_PATH / "res" / "packages",
            input_csv=selected_csv,
            internal_ids=internal_ids,
            check_sha=False,
            prepared_lists_dir=PREPARED_DIR / "scripts" / "item_defs" / "vehicles",
            xml_only=xml_only,
        )
        print(f"[PACK][ENGINE][DONE] код результата: {result}")
    finally:
        print(f"[PACK][CLEAN] удаляю рабочую папку PackInput: {pack_input_dir}")
        shutil.rmtree(pack_input_dir, ignore_errors=True)

    summary = {
        "packResult": result,
        "selectedArchives": len(archives),
        "convertedArchives": len(archives) - vehicle_res_count,
        "vehicleRes": vehicle_res_count,
        "preparedLists": prepared["preparedArchives"],
    }
    print(
        f"[PACK][DONE] архивов={summary['selectedArchives']} · "
        f"Converted={summary['convertedArchives']} · VehicleRes={summary['vehicleRes']} · "
        f"list.xml entries={summary['preparedLists']} · результат={summary['packResult']}"
    )
    print(f"[PACK][DESTINATION] {config.LEGACY_RES_MODS_VERSION}")
    print("=" * 72)
    return summary


def _clear_asset_log() -> None:
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        LOG_FILE.write_text("", encoding="utf-8")
    except OSError:
        pass


def _write_asset_log(message: str) -> None:
    lines = str(message).splitlines() or [""]
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        with LOCK:
            LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            with LOG_FILE.open("a", encoding="utf-8") as stream:
                for line in lines:
                    stream.write(f"[{timestamp}] {line}\n")
    except OSError:
        pass


def _append_log(message: str) -> None:
    lines = str(message).splitlines() or [""]
    _write_asset_log("\n".join(lines))
    with LOCK:
        JOB["log"].extend(lines)
        JOB["log"] = JOB["log"][-5000:]


class _JobLogWriter:
    def __init__(self):
        self.pending = ""

    def write(self, value):
        text = str(value)
        self.pending += text
        while "\n" in self.pending:
            line, self.pending = self.pending.split("\n", 1)
            if line:
                _append_log(line)
        return len(text)

    def flush(self):
        if self.pending:
            _append_log(self.pending)
            self.pending = ""


def _start_job(name: str, operation) -> bool:
    with LOCK:
        if JOB["running"]:
            return False
        JOB.update({
            "running": True, "name": name, "state": "running",
            "started": time.time(), "finished": None,
            "result": None, "error": None, "log": [],
        })

    def worker():
        logger = _JobLogWriter()
        try:
            with contextlib.redirect_stdout(logger), contextlib.redirect_stderr(logger):
                result = operation()
            logger.flush()
            with LOCK:
                JOB["state"] = "done"
                JOB["result"] = result
        except Exception as exc:
            logger.flush()
            _append_log(f"[JOB][ERROR] {type(exc).__name__}: {exc}")
            for trace_line in traceback.format_exc().rstrip().splitlines():
                _append_log("[TRACE] " + trace_line)
            with LOCK:
                JOB["state"] = "error"
                JOB["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            with LOCK:
                JOB["running"] = False
                JOB["finished"] = time.time()

    threading.Thread(target=worker, name=f"asset-editor-{name}", daemon=True).start()
    return True


def _job_snapshot() -> dict:
    with LOCK:
        return dict(JOB)


def _api_status() -> dict:
    _migrate_legacy_validated_archives()
    ids = _id_rows()
    vehicle_res_count = len(list(VALIDATED_DIR.glob("*.zip"))) if VALIDATED_DIR.is_dir() else 0
    return {
        "project": str(PROJECT_ROOT),
        "vehicleRes": vehicle_res_count,
        "validated": _assigned_vehicle_count(),
        "extracted": sum(1 for row in ids if row["extracted"]),
        "converted": sum(1 for row in ids if row["converted"]),
        "ids": len(ids),
        "extractCsvExists": config.EXTRACT_CSV.is_file(),
        "job": _job_snapshot(),
        "settings": SETTINGS.copy(),
    }


def _copy_validated(model_id: str, overwrite: bool = False) -> dict:
    model_id = _safe_id(model_id)
    source = config.CONVERTED_DIR / f"{model_id}.zip"
    destination = VALIDATED_DIR / f"{model_id}.zip"
    if not source.is_file():
        raise FileNotFoundError(f"Converted/{model_id}.zip не найден")
    if destination.exists() and not overwrite:
        return {"exists": True, "id": model_id, "path": str(destination)}
    files = _archive_files(source)
    manifest = {}
    try:
        manifest = json.loads(files.get("sha.json", b"{}").decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        pass
    list_member = _list_member(files, model_id)
    list_root = _xml_root(files.get(list_member, b"")) if list_member else None
    vehicle_root = _xml_root(files.get("vehicle.xml"))
    translations = {}
    try:
        translations = read_po(files.get("text.po", b""))
    except Exception:
        pass
    editor = _default_editor(model_id, manifest, list_root, vehicle_root, translations)
    original_text = _source_display_defaults(model_id)
    for key in ("name", "shortName", "description"):
        if not editor.get(key) and original_text.get(key):
            editor[key] = original_text[key]
    files[EDITOR_MEMBER] = json.dumps(editor, ensure_ascii=False, indent=2).encode("utf-8")
    _refresh_manifest(files, manifest)
    _write_stored_zip(destination, files)
    return {"exists": False, "id": model_id, "path": str(destination), "compression": "ZIP_STORED"}


_copy_vehicle_res = _copy_validated


def _edit_module_record(model_id: str, category: str, module_id: str,
                        action: str, new_module_id: str = "") -> dict:
    model_id = _safe_id(model_id)
    category = str(category or "").casefold()
    if category not in MODULE_CATEGORIES or category == "hull":
        raise ValueError("Для этой категории нельзя добавлять или удалять отдельные модули")
    module_id = _safe_id(module_id)
    target = VALIDATED_DIR / f"{model_id}.zip"
    if not target.is_file():
        raise FileNotFoundError(f"VehicleRes/{model_id}.zip не найден")
    files = _archive_files(target)
    vehicle_root = _xml_root(files.get("vehicle.xml"))
    location = _module_record_location(files, vehicle_root, category, module_id)
    if location is None:
        raise ValueError(f"Модуль {category}/{module_id} не найден")
    filename, root, parent, node = location
    try:
        editor = json.loads(files.get(EDITOR_MEMBER, b"{}").decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        editor = {}
    if not isinstance(editor, dict):
        editor = {}
    xml_roots = {}

    if action == "add":
        new_module_id = _safe_id(new_module_id)
        if new_module_id.casefold() == module_id.casefold():
            raise ValueError("Новый модуль должен иметь другой ID")
        if _module_record_location(files, vehicle_root, category, new_module_id):
            raise ValueError(f"Модуль {new_module_id} уже существует")
        clone = ET.fromstring(ET.tostring(node, encoding="utf-8"))
        clone.tag = new_module_id
        parent.insert(list(parent).index(node) + 1, clone)
        ids_section = next(
            (child for child in list(root)
             if _local_name(child.tag).casefold() == "ids"),
            None,
        )
        if ids_section is not None:
            if any(_module_id(entry).casefold() == new_module_id.casefold()
                   for entry in list(ids_section)):
                raise ValueError(f"ID модуля {new_module_id} уже зарегистрирован")
            numeric_values = []
            for entry in list(ids_section):
                try:
                    numeric_values.append(int((entry.text or "").strip()))
                except ValueError:
                    continue
            ET.SubElement(ids_section, new_module_id).text = str(max(numeric_values + [0]) + 1)
        editor.setdefault("moduleSelection", {})[category] = new_module_id
        xml_roots[filename] = root
        result_id = new_module_id
    elif action == "delete":
        parent.remove(node)
        ids_section = next(
            (child for child in list(root)
             if _local_name(child.tag).casefold() == "ids"),
            None,
        )
        if ids_section is not None:
            for entry in list(ids_section):
                if _module_id(entry).casefold() == module_id.casefold():
                    ids_section.remove(entry)
        xml_roots[filename] = root
        reference_containers = {
            "chassis", "engines", "radios", "fueltanks", "turrets0",
            "turrets1", "turrets2", "turrets3", "guns", "shells",
        }
        for member, payload in list(files.items()):
            if member.casefold().endswith(".xml") and (
                member.casefold().startswith("components/") or member == "vehicle.xml"
            ):
                parsed = xml_roots.get(member)
                if parsed is None:
                    parsed = vehicle_root if member == "vehicle.xml" else _xml_root(payload)
                if parsed is None:
                    continue
                for container in list(parsed.iter()):
                    if _local_name(container.tag).casefold() not in reference_containers:
                        continue
                    for child in list(container):
                        if (
                            _module_id(child).casefold() == module_id.casefold()
                            and (not list(child) or (child.text or "").strip().casefold() == "shared")
                        ):
                            container.remove(child)
                xml_roots[member] = parsed
                if member == "vehicle.xml":
                    vehicle_root = parsed
        selection = editor.get("moduleSelection", {})
        if isinstance(selection, dict) and str(selection.get(category) or "").casefold() == module_id.casefold():
            selection.pop(category, None)
        for key in ("moduleLinks", "moduleUnlocks", "sharedModules"):
            mapping = editor.get(key, {})
            if not isinstance(mapping, dict):
                continue
            for _parent_category, category_mapping in list(mapping.items()):
                if not isinstance(category_mapping, dict):
                    continue
                category_mapping.pop(module_id, None)
                for parent_id, value in list(category_mapping.items()):
                    if isinstance(value, dict):
                        if str(value.get("moduleId") or "").casefold() == module_id.casefold():
                            category_mapping.pop(parent_id, None)
                            continue
                        for child_key, child_value in list(value.items()):
                            if isinstance(child_value, list):
                                value[child_key] = [
                                    item for item in child_value
                                    if str(item).casefold() != module_id.casefold()
                                ]
                            elif str(child_value).casefold() == module_id.casefold():
                                value.pop(child_key, None)
                    elif isinstance(value, list):
                        category_mapping[parent_id] = [
                            item for item in value
                            if str(item).casefold() != module_id.casefold()
                        ]
        result_id = module_id
    else:
        raise ValueError("Неизвестное действие с модулем")

    for member, parsed in xml_roots.items():
        if parsed is None:
            continue
        ET.indent(parsed, space="  ")
        files[member] = ET.tostring(parsed, encoding="utf-8", xml_declaration=True)
    files[EDITOR_MEMBER] = json.dumps(editor, ensure_ascii=False, indent=2).encode("utf-8")
    manifest = {}
    try:
        manifest = json.loads(files.get("sha.json", b"{}").decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        manifest = {}
    _refresh_manifest(files, manifest)
    _write_stored_zip(target, files)
    return {"action": action, "category": category, "moduleId": result_id, "archiveId": model_id}


def _save_vehicle_res(model_id: str, editor: dict) -> dict:
    model_id = _safe_id(model_id)
    target = VALIDATED_DIR / f"{model_id}.zip"
    if not target.is_file():
        _copy_vehicle_res(model_id)
    return _save_validated(model_id, editor)


def _delete_vehicle_archive(stage: str, model_id: str) -> dict:
    model_id = _safe_id(model_id)
    archive_path = _vehicle_archive(stage, model_id)
    if not archive_path.is_file():
        raise FileNotFoundError(f"{stage}/{model_id}.zip не найден")
    archive_path.unlink()
    if stage == "extracted":
        shared = extractor.rebuild_shared_textures(config.EXTRACTED_DIR)
    elif stage not in {"converted", "vehicle-res", "validated"}:
        raise ValueError("Можно удалить архив только из Extracted, Converted или VehicleRes")
    else:
        shared = None
    return {"deleted": True, "id": model_id, "stage": stage, "shared": shared}


def _launch_moderngl(model_id: str) -> dict:
    model_id = _safe_id(model_id)
    try:
        import glfw  # noqa: F401
        import moderngl  # noqa: F401
        import numpy  # noqa: F401
    except ImportError as exc:
        raise RuntimeError(
            'Для ModernGL установите зависимости: python -m pip install -r "ASSET EDITOR/requirements.txt"'
        ) from exc
    mesh = _collision_mesh(VALIDATED_DIR / f"{model_id}.zip")
    if not mesh.get("available"):
        raise ValueError(mesh.get("reason", "Коллизия не найдена"))
    preview_file = VALIDATED_DIR / f".{model_id}.collision-preview.json"
    preview_file.write_text(json.dumps(mesh, ensure_ascii=False), encoding="utf-8")
    viewer = ASSET_DIR / "moderngl_viewer.py"
    if not viewer.is_file():
        raise FileNotFoundError("ModernGL viewer не найден")
    process = subprocess.Popen(
        [sys.executable, str(viewer), str(preview_file)],
        cwd=PROJECT_ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return {"pid": process.pid, "preview": str(preview_file)}


class EditorHandler(BaseHTTPRequestHandler):
    server_version = "WotAssetEditor/1.0"

    def log_message(self, fmt, *args):
        _write_asset_log(f"[HTTP] {self.address_string()} {fmt % args}")

    def _json(self, value, status=200):
        payload = json.dumps(value, ensure_ascii=False, default=str).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True

    def _file(self, payload: bytes, content_type: str):
        try:
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True

    def _body(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length > 8 * 1024 * 1024:
            raise ValueError("Слишком большой запрос")
        payload = self.rfile.read(length) if length else b"{}"
        value = json.loads(payload.decode("utf-8"))
        if not isinstance(value, dict):
            raise ValueError("Ожидался JSON-объект")
        return value

    def do_GET(self):
        request = urlsplit(self.path)
        query = parse_qs(request.query)
        route = request.path
        try:
            if route == "/":
                self._file((ASSET_DIR / "index.html").read_bytes(), "text/html; charset=utf-8")
            elif route == "/app.css":
                self._file((ASSET_DIR / "app.css").read_bytes(), "text/css; charset=utf-8")
            elif route == "/app.js":
                self._file((ASSET_DIR / "app.js").read_bytes(), "text/javascript; charset=utf-8")
            elif route.startswith("/template/"):
                relative = unquote(route[len("/template/"):])
                path = (ASSET_DIR / "template html" / relative).resolve()
                root = (ASSET_DIR / "template html").resolve()
                if root not in path.parents or not path.is_file():
                    self._json({"error": "Файл не найден"}, 404)
                    return
                self._file(path.read_bytes(), mimetypes.guess_type(path.name)[0] or "application/octet-stream")
            elif route == "/api/status":
                self._json(_api_status())
            elif route == "/api/settings":
                self._json(SETTINGS)
            elif route == "/api/job":
                self._json(_job_snapshot())
            elif route == "/api/vehicles":
                stage = query.get("stage", ["extracted"])[0]
                if stage == "all":
                    self._json(_id_rows())
                elif stage in {"extracted", "converted", "vehicle-res", "validated"}:
                    self._json(_stage_rows(stage) if stage != "extracted" else _id_rows())
                else:
                    self._json({"error": "unknown stage"}, 400)
            elif route == "/api/detail":
                model_id = query.get("id", [""])[0]
                stage = query.get("stage", ["vehicle-res"])[0]
                include_collision = query.get("collision", ["0"])[0] == "1"
                self._json(_read_vehicle_data(stage, model_id, include_collision))
            elif route == "/api/modules":
                category = query.get("category", ["guns"])[0]
                self._json(_module_library(category))
            elif route == "/api/tech":
                self._json({
                    "nations": [{"id": key, "name": label} for key, label in NATIONS],
                    "vehicles": _tree_data(query.get("nation", ["ussr"])[0]),
                })
            elif route == "/api/id-grid":
                self._json(_id_grid_data(query.get("nation", ["ussr"])[0]))
            elif route == "/api/pack-preview":
                self._json(_pack_preview())
            elif route == "/api/pack-prepare-preview":
                self._json(_pack_prepare_preview())
            elif route == "/api/image":
                model_id = _safe_id(query.get("id", [""])[0])
                stage = query.get("stage", ["converted"])[0]
                path = _vehicle_archive(stage, model_id)
                requested_member = query.get("member", [""])[0]
                payload = None
                member = ""
                if path.is_file():
                    with zipfile.ZipFile(path, "r") as archive:
                        names = set(archive.namelist())
                        candidates = [
                            name for name in names
                            if PurePosixPath(name).suffix.casefold() in {".png", ".jpg", ".jpeg", ".webp"}
                        ]
                        candidates.sort(key=lambda name: (
                            0 if model_id.casefold() in name.casefold() else 1,
                            0 if any(word in name.casefold() for word in ("hangar", "icon", "big", "preview")) else 1,
                            len(name),
                        ))
                        if requested_member:
                            if requested_member not in names or requested_member not in candidates:
                                self._json({"error": "image member not found"}, 404)
                                return
                            member = requested_member
                        elif candidates:
                            member = candidates[0]
                        if member:
                            payload = archive.read(member)
                if payload is None:
                    # Decompress only the selected vehicle's image from its source package.
                    payload, member = _source_icon_payload(model_id)
                self._file(
                    payload,
                    mimetypes.guess_type(member)[0] or "application/octet-stream",
                )
            elif route == "/api/collision":
                model_id = _safe_id(query.get("id", [""])[0])
                self._json(_collision_mesh(VALIDATED_DIR / f"{model_id}.zip"))
            elif route == "/api/model":
                model_id = _safe_id(query.get("id", [""])[0])
                self._json(_model_mesh(VALIDATED_DIR / f"{model_id}.zip"))
            else:
                self._json({"error": "not found"}, 404)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True
            return
        except FileNotFoundError as exc:
            self._json({"error": str(exc)}, 404)
        except Exception as exc:
            _write_asset_log(
                f"[GET {route}] {type(exc).__name__}: {exc}\n{traceback.format_exc()}"
            )
            self._json({"error": f"{type(exc).__name__}: {exc}"}, 400)

    def do_POST(self):
        route = urlsplit(self.path).path
        try:
            data = self._body()
            if route == "/api/log":
                message = str(data.get("message") or "Browser error")[:12000]
                stack = str(data.get("stack") or "")[:12000]
                user_agent = str(data.get("userAgent") or "")[:500]
                _write_asset_log(
                    f"[CLIENT] {message}\n{stack}\nUser-Agent: {user_agent}"
                )
                self._json({"logged": True})
            elif route == "/api/settings":
                self._json(_save_settings(data))
            elif route == "/api/run/extract":
                if not _start_job("extract", _run_extract):
                    self._json({"error": "Операция уже выполняется"}, 409)
                    return
                self._json({"started": True})
            elif route == "/api/run/convert":
                ids = data.get("ids", [])
                if not isinstance(ids, list):
                    raise ValueError("ids должен быть массивом")
                if not _start_job("convert", lambda: _run_convert(ids)):
                    self._json({"error": "Операция уже выполняется"}, 409)
                    return
                self._json({"started": True})
            elif route == "/api/run/tree-extract-valid":
                nation = str(data.get("nation") or "ussr").casefold()
                if not _start_job(
                    "tree-extract-valid",
                    lambda: _run_tree_extract_valid(nation),
                ):
                    self._json({"error": "Операция уже выполняется"}, 409)
                    return
                self._json({"started": True})
            elif route == "/api/tech/save":
                self._json(_save_tech_tree(
                    data.get("nation", ""),
                    data.get("nodes"),
                ))
            elif route == "/api/run/prepare-pack":
                if not _start_job("prepare-pack", _run_prepare_pack):
                    self._json({"error": "Операция уже выполняется"}, 409)
                    return
                self._json({"started": True})
            elif route == "/api/run/pack":
                mode = str(data.get("mode") or "full").casefold()
                if mode not in {"full", "xml-only"}:
                    raise ValueError("Неизвестный режим упаковки")
                xml_only = mode == "xml-only"
                job_name = "pack-xml" if xml_only else "pack"
                if not _start_job(job_name, lambda: _run_pack(xml_only=xml_only)):
                    self._json({"error": "Операция уже выполняется"}, 409)
                    return
                self._json({"started": True})
            elif route in {"/api/vehicle-res/copy", "/api/validated/copy"}:
                result = _copy_vehicle_res(data.get("id", ""), bool(data.get("overwrite")))
                status = 409 if result.get("exists") else 200
                self._json(result, status)
            elif route == "/api/vehicle/delete":
                stage = str(data.get("stage") or "").casefold()
                if stage not in {"extracted", "converted", "vehicle-res", "validated"}:
                    raise ValueError("Можно удалить архив только из Extracted, Converted или VehicleRes")
                self._json(_delete_vehicle_archive(stage, data.get("id", "")))
            elif route in {"/api/vehicle-res/save", "/api/validated/save"}:
                editor = data.get("editor", {})
                if not isinstance(editor, dict):
                    raise ValueError("editor должен быть объектом")
                self._json({"editor": _save_vehicle_res(data.get("id", ""), editor)})
            elif route == "/api/module/edit":
                self._json(_edit_module_record(
                    data.get("id", ""), data.get("category", ""),
                    data.get("moduleId", ""), data.get("action", ""),
                    data.get("newModuleId", ""),
                ))
            elif route == "/api/id-grid/save":
                self._json(_save_id_grid(data.get("nation", ""), data.get("slots")))
            elif route == "/api/id-grid/add-tree":
                self._json(_add_tree_to_id_grid(data.get("nation", "")))
            elif route == "/api/collision/open":
                self._json(_launch_moderngl(data.get("id", "")))
            else:
                self._json({"error": "not found"}, 404)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True
            return
        except FileNotFoundError as exc:
            self._json({"error": str(exc)}, 404)
        except Exception as exc:
            _write_asset_log(
                f"[POST {route}] {type(exc).__name__}: {exc}\n{traceback.format_exc()}"
            )
            self._json({"error": f"{type(exc).__name__}: {exc}"}, 400)


def main():
    _clear_asset_log()
    _load_settings()
    host = str(SETTINGS.get("host") or "127.0.0.1")
    port = int(SETTINGS.get("port") or 8765)
    server = ThreadingHTTPServer((host, port), EditorHandler)
    _write_asset_log(f"Server started: http://{host}:{port}")
    print(f"Wot Asset Editor: http://{host}:{port}")
    print(f"Project: {PROJECT_ROOT}")
    print("Press Ctrl+C to stop.")
    try:
        webbrowser.open(f"http://{host}:{port}")
    except Exception:
        pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
