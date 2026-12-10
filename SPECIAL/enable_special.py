# -*- coding: utf-8 -*-
"""Enable the isolated SPECIAL overlay in the selected WoT client."""

import argparse
from pathlib import Path

from special_converter import CLIENT_DIR, TARGET_VERSION, activate_res_mods


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Copy SPECIAL resources into res_mods and merge vehicle-only catalogue entries."
    )
    parser.add_argument("--client-dir", type=Path, default=CLIENT_DIR)
    parser.add_argument("--version", default=TARGET_VERSION)
    args = parser.parse_args()
    return activate_res_mods(args.client_dir, Path(__file__).resolve().parent, args.version)


if __name__ == "__main__":
    raise SystemExit(main())
