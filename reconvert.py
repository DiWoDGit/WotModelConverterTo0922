#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Refresh XML in existing Converted and VehicleRes archives without rebuilding models."""

from __future__ import annotations

import argparse
import json

from modules.conversion import reconvert_archives


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Переконвертировать XML в существующих архивах Converted/VehicleRes, "
            "сохранив модели и все остальные бинарные файлы."
        )
    )
    parser.add_argument(
        "--model-id",
        action="append",
        dest="model_ids",
        help="ID техники; параметр можно повторять. Без него обрабатываются все архивы.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Проверить и подготовить обновлённые ZIP, но не сохранять их.",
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

    summary = reconvert_archives(
        model_ids=model_ids,
        dry_run=args.dry_run,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 1 if summary["failed"] or summary["missing_archives"] or summary["missing_sources"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
