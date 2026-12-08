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
        raise RuntimeError(f"Switch to branch {BRANCH} first.")

    # Проверяем локальные изменения
    result = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True
    )

    has_changes = bool(result.stdout.strip())

    # Временно сохраняем локальные изменения
    if has_changes:
        print("\nSaving local changes...")
        git("stash", "push", "--include-untracked", "-m", "Temporary update stash")

    # Получаем обновления
    print("\nReceiving updates from GitHub...")
    git("fetch", "origin", BRANCH)

    # Обновляем локальную ветку
    print("\nUpdating local repository...")
    git("rebase", f"origin/{BRANCH}")

    # Возвращаем локальные изменения
    if has_changes:
        print("\nRestoring local changes...")
        git("stash", "pop")

    print("\nRepository successfully updated!")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError:
        print("\nERROR: Update failed.")
        print("Check Git status. A stash may need to be restored manually.")
        sys.exit(1)
    except Exception as error:
        print(f"\nERROR: {error}")
        sys.exit(1)
