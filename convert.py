from modules.conversion import convert_all


if __name__ == "__main__":
    summary = convert_all()
    raise SystemExit(1 if summary["failed"] else 0)
