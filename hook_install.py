from modules import config
from modules.packaging import install_hook_files


def main():
    installed = install_hook_files(config.LEGACY_RES_MODS_VERSION)
    print("[HOOK] installed={} files into {}".format(
        installed, config.LEGACY_RES_MODS_VERSION
    ))


if __name__ == "__main__":
    main()
