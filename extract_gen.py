from modules.extractor import generate_extract_csv


def main() -> int:
    summary = generate_extract_csv()
    print(
        f"Готово: {summary['generated']} ID, исключено: {summary.get('excluded', 0)} "
        f"(RU: {summary['clients']['RU']}, EU: {summary['clients']['EU']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
