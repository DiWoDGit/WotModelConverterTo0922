
import os
import sys
import shutil
import zipfile
import subprocess
from pathlib import Path, PurePosixPath, PureWindowsPath


REPO_URL = "https://github.com/DiWoDGit/WotModelConverterTo0922.git"
BRANCH = "main"

ROOT = Path(__file__).resolve().parent
ERRORS_DIR = ROOT / "errors"


def run_git(*args, check=True, capture=False):
    return subprocess.run(
        ["git", *args],
        cwd=ROOT,
        check=check,
        capture_output=capture,
        text=True,
        encoding="utf-8",
        errors="replace"
    )


def clean_errors_directory():
    """Remove report payloads while retaining convert.log/merge.log and other logs."""
    ERRORS_DIR.mkdir(parents=True, exist_ok=True)

    for item in list(ERRORS_DIR.rglob("*")):
        if item.is_symlink():
            item.unlink()
        elif item.is_file() and item.suffix.casefold() != ".log":
            item.unlink()

    # Remove empty folders only. Directories containing retained .log files stay.
    for item in sorted(ERRORS_DIR.rglob("*"),
                       key=lambda path: len(path.parts), reverse=True):
        if item.is_dir() and not item.is_symlink():
            try:
                item.rmdir()
            except OSError:
                pass


def rename_log_files_to_txt(directory: Path) -> int:
    """Rename every .log file under directory to .txt without overwriting files."""
    directory = Path(directory)
    renamed_count = 0

    for source in sorted(directory.rglob("*"), key=lambda path: path.as_posix().casefold()):
        if not source.is_file() or source.suffix.casefold() != ".log":
            continue

        target = source.with_suffix(".txt")
        if target.exists():
            raise RuntimeError(
                f"Cannot rename LOG file because TXT destination already exists: {target}"
            )

        source.rename(target)
        renamed_count += 1

    return renamed_count


def extract_zip(archive_path):
    extracted_count = 0
    renamed_count = 0
    root = ERRORS_DIR.resolve()
    extracted_paths = set()

    print(f"\nExtracting ZIP: {archive_path.name}")

    with zipfile.ZipFile(archive_path, "r") as archive:
        for info in archive.infolist():
            name = info.filename.replace("\\", "/")

            windows_path = PureWindowsPath(name)
            member_path = PurePosixPath(name)

            if (
                windows_path.is_absolute()
                or windows_path.drive
                or member_path.is_absolute()
                or ".." in member_path.parts
            ):
                raise RuntimeError(
                    f"Unsafe ZIP entry: {info.filename}"
                )

            if info.is_dir():
                continue

            if not member_path.parts:
                continue

            # Пропускаем вложенные ZIP
            if member_path.suffix.lower() == ".zip":
                print(f"Skipping ZIP: {info.filename}")
                continue

            # Convert all .log members in the uploaded ZIP to .txt. Existing
            # local errors/*.log files remain untouched by the cleanup step.
            if member_path.suffix.lower() == ".log":
                member_path = member_path.with_suffix(".txt")
                renamed_count += 1

            target = (
                ERRORS_DIR / Path(*member_path.parts)
            ).resolve()

            try:
                target.relative_to(root)
            except ValueError:
                raise RuntimeError(
                    f"Unsafe ZIP entry: {info.filename}"
                )

            # Проверяем совпадение имён файлов
            if target in extracted_paths or target.exists():
                raise RuntimeError(
                    f"File name collision: {target}"
                )

            extracted_paths.add(target)

            target.parent.mkdir(parents=True, exist_ok=True)

            with archive.open(info, "r") as source:
                with target.open("wb") as destination:
                    shutil.copyfileobj(source, destination)

            extracted_count += 1

    if extracted_count == 0:
        raise RuntimeError(
            "ZIP archive contains no files to extract."
        )

    print(f"Extracted files: {extracted_count}")
    print(f"LOG files renamed to TXT: {renamed_count}")


def main():
    if not shutil.which("git"):
        raise RuntimeError("Git is not installed.")

    result = run_git(
        "rev-parse", "--show-toplevel",
        capture=True
    )

    if Path(result.stdout.strip()).resolve() != ROOT.resolve():
        raise RuntimeError(
            "Script must be in the Git repository root."
        )

    local_app_data = os.environ.get("LOCALAPPDATA")

    if not local_app_data:
        raise RuntimeError("LOCALAPPDATA not found.")

    reports_dir = (
        Path(local_app_data)
        / "WoTOfflineBattles"
        / "reports"
    )

    if not reports_dir.is_dir():
        raise RuntimeError(
            f"Reports directory not found: {reports_dir}"
        )

    # Ищем все ZIP-архивы
    zip_files = [
        p for p in reports_dir.rglob("*")
        if p.is_file() and p.suffix.lower() == ".zip"
    ]

    if not zip_files:
        raise RuntimeError("No ZIP archives found.")

    # Выбираем самый новый ZIP
    latest = max(
        zip_files,
        key=lambda p: p.stat().st_ctime_ns
    )

    print(f"Latest ZIP: {latest.name}")

    # Очищаем errors
    clean_errors_directory()

    # Распаковываем ZIP, затем переименовываем все оставшиеся LOG в errors/**.
    extract_zip(latest)
    local_renamed_count = rename_log_files_to_txt(ERRORS_DIR)
    print(f"Local LOG files renamed to TXT: {local_renamed_count}")

    commit_message = latest.stem

    # Настраиваем remote
    remote = run_git(
        "remote", "get-url", "origin",
        check=False,
        capture=True
    )

    if remote.returncode != 0:
        run_git("remote", "add", "origin", REPO_URL)
    else:
        run_git("remote", "set-url", "origin", REPO_URL)

    # Добавляем только errors
    run_git("add", "-A", "--", "errors")

    # Проверяем изменения
    changes = run_git(
        "diff", "--cached", "--quiet", "--", "errors",
        check=False
    )

    if changes.returncode == 1:
        run_git(
            "commit",
            "--only",
            "-m", commit_message,
            "--", "errors"
        )

        print(f"Commit created: {commit_message}")

    elif changes.returncode == 0:
        print("No changes to commit.")

    else:
        raise RuntimeError(
            "Failed to inspect staged changes."
        )

    # Получаем обновления GitHub
    print("\nFetching GitHub changes...")
    run_git("fetch", "origin", BRANCH)

    # Проверяем общую историю
    merge_base = run_git(
        "merge-base", "HEAD", "FETCH_HEAD",
        check=False,
        capture=True
    )

    if merge_base.returncode != 0:
        raise RuntimeError(
            "Local and remote histories are unrelated. "
            "Automatic rebase stopped to protect your files."
        )

    # Синхронизация
    print("\nRebasing local commits...")
    run_git("rebase", "--autostash", "FETCH_HEAD")

    # Отправка на GitHub
    print("\nUploading to GitHub...")
    run_git(
        "push", "-u", "origin",
        f"HEAD:{BRANCH}"
    )

    print("\nSuccessfully uploaded report!")


if __name__ == "__main__":
    try:
        main()

    except subprocess.CalledProcessError as error:
        print(f"\nGIT ERROR: {error}")
        print(
            "Check git status. "
            "A rebase conflict may require resolution."
        )
        sys.exit(1)

    except Exception as error:
        print(f"\nERROR: {error}")
        sys.exit(1)

    finally:
        if sys.stdin.isatty():
            input("\nPress Enter to exit...")
