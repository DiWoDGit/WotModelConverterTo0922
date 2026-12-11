from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]

RU_CLIENT_PATH = Path(r"C:\Games\Tanki")
EU_CLIENT_PATH = Path(r"D:\World_of_Tanks_EU")
PRIORITY = "RU"

LEGACY_CLIENT_PATH = Path(r"C:\Tanki0922\Client")
LEGACY_RES_MODS_VERSION = LEGACY_CLIENT_PATH / "res_mods" / "0.9.22.0.1"

PACKAGES_RELATIVE_PATH = Path("res") / "packages"
RU_PACKAGES_PATH = RU_CLIENT_PATH / PACKAGES_RELATIVE_PATH
EU_PACKAGES_PATH = EU_CLIENT_PATH / PACKAGES_RELATIVE_PATH
RU_LOCALIZATION_PATH = RU_CLIENT_PATH / "res" / "text" / "ru" / "lc_messages"
EU_LOCALIZATION_PATH = EU_CLIENT_PATH / "res" / "text" / "ru" / "lc_messages"

INPUT_CSV = PROJECT_ROOT / "input.csv"
EXTRACT_CSV = PROJECT_ROOT / "extract.csv"
TECHTREE_ROOT = PROJECT_ROOT / "hook" / "techtree"
ORIGINAL_TECHTREE_DIR = TECHTREE_ROOT / "original"
MODIFIED_TECHTREE_DIR = TECHTREE_ROOT / "modified"

OUTPUT_DIR = PROJECT_ROOT / "Output"
EXTRACTED_DIR = OUTPUT_DIR / "Extracted"
CONVERTED_DIR = OUTPUT_DIR / "Converted"
LOG_DIR = OUTPUT_DIR / "logs"

EXTRACTED_SHA_NAME = "sha.json"
CONVERTED_SHA_NAME = "sha.json"
