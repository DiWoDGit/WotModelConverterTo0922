# -*- coding: utf-8 -*-
"""Disable SPECIAL and restore files that existed before enabling it."""

import argparse
from pathlib import Path

from special_converter import CLIENT_DIR, TARGET_VERSION, deactivate_res_mods


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Restore the pre-SPECIAL res_mods files and remove files created by the installer."
    )
    parser.add_argument("--client-dir", type=Path, default=CLIENT_DIR)
    parser.add_argument("--version", default=TARGET_VERSION)
    args = parser.parse_args()
    return deactivate_res_mods(args.client_dir, Path(__file__).resolve().parent, args.version)


if __name__ == "__main__":
    raise SystemExit(main())
