# -*- coding: utf-8 -*-
"""Disable one SPECIAL vehicle without removing other active vehicles."""

import argparse
from pathlib import Path

from special_converter import CLIENT_DIR, TARGET_VERSION, deactivate_res_mods


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Disable exactly one SPECIAL vehicle and retain all other active vehicles."
    )
    parser.add_argument("--vehicle", required=True, help="Vehicle directory ID, for example A00_T110E5")
    parser.add_argument("--client-dir", type=Path, default=CLIENT_DIR)
    parser.add_argument("--version", default=TARGET_VERSION)
    args = parser.parse_args()
    return deactivate_res_mods(
        args.client_dir, Path(__file__).resolve().parent, args.version, args.vehicle
    )


if __name__ == "__main__":
    raise SystemExit(main())
