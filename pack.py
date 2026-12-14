import argparse

from modules.packaging import pack_all


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Pack converted World of Tanks resources")
    parser.add_argument(
        "--xml-only",
        action="store_true",
        help="update XML resources without clearing or replacing installed model binaries",
    )
    arguments = parser.parse_args()
    raise SystemExit(pack_all(xml_only=arguments.xml_only))
