
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BRANCH = "main"


def git(*args):
    return subprocess.run(
        ["git", *args],
        cwd=ROOT,
        check=True
    )


def main():
    # Проверяем текущую ветку
    result = subprocess.run(
        ["git", "branch", "--show-current"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True
    )

    if result.stdout.strip() != BRANCH:
        raise RuntimeError(
            f"Переключись на ветку {BRANCH}. "
            f"Текущая ветка: {result.stdout.strip()}"
        )

    # 1. Получаем обновления с GitHub
    print("\nReceiving updates from GitHub...")
    git("fetch", "origin")

    # 2. Добавляем все локальные изменения
    git("add", "-A")

    # Проверяем наличие изменений
    result = subprocess.run(
        ["git", "diff", "--cached", "--quiet"],
        cwd=ROOT
    )

    if result.returncode == 1:
        # Сохраняем локальные изменения в коммит
        print("\nSaving local changes...")
        git("commit", "-m", "Update project")

    elif result.returncode == 0:
        print("\nNo local changes to save.")

    else:
        raise RuntimeError("Failed to check local changes.")

    # 3. Объединяем локальные изменения с GitHub
    print("\nSynchronizing with GitHub...")
    git("rebase", f"origin/{BRANCH}")

    # 4. Выгружаем изменения на GitHub
    print("\nUploading changes to GitHub...")
    git("push", "origin", BRANCH)

    print("\nRepository successfully synchronized!")


if __name__ == "__main__":
    try:
        main()

    except subprocess.CalledProcessError as error:
        print(f"\nERROR: Git command failed: {error.cmd}")
        print("\nSynchronization failed.")
        sys.exit(1)

    except Exception as error:
        print(f"\nERROR: {error}")
        sys.exit(1)
