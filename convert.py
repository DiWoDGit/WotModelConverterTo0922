#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Convert only changed vehicles; use --model-id to limit the run."""

from __future__ import annotations

import argparse

from modules.conversion import convert_all


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Incrementally convert selected World of Tanks vehicle archives."
    )
    parser.add_argument(
        "--model-id",
        action="append",
        dest="model_ids",
        help="Vehicle ID to convert. Repeat the option or separate IDs with commas.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Reconvert selected vehicles even when their source SHA is unchanged.",
    )
    parser.add_argument(
        "--workers",
        type=int,
        help="Parallel conversion workers (default: WOT_CONVERT_WORKERS or up to 4).",
    )
    args = parser.parse_args()
    model_ids = None
    if args.model_ids:
        model_ids = [
            value.strip()
            for item in args.model_ids
            for value in item.split(",")
            if value.strip()
        ]

    summary = convert_all(
        model_ids=model_ids,
        force=args.force,
        workers=args.workers,
    )
    print(
        "[CONVERT] "
        f"converted={summary['converted']}; unchanged={summary['unchanged']}; "
        f"partial={len(summary['partial'])}; missing={len(summary['missing'])}; "
        f"failed={len(summary['failed'])}"
    )
    return 1 if summary["failed"] or summary["partial"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
