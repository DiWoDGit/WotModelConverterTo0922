# -*- coding: utf-8 -*-
"""Enable one isolated SPECIAL vehicle in the selected WoT client."""

import argparse
from pathlib import Path

from special_converter import CLIENT_DIR, TARGET_VERSION, activate_res_mods


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Enable all SPECIAL vehicles, or one vehicle selected with --vehicle."
    )
    parser.add_argument("--vehicle", help="Enable only this vehicle; omit to enable every completed SPECIAL bundle")
    parser.add_argument("--client-dir", type=Path, default=CLIENT_DIR)
    parser.add_argument("--version", default=TARGET_VERSION)
    args = parser.parse_args()
    return activate_res_mods(
        args.client_dir, Path(__file__).resolve().parent, args.version, args.vehicle
    )


if __name__ == "__main__":
    raise SystemExit(main())
