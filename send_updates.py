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

    # Получаем сообщение коммита
    commit_message = input("Enter commit message: ").strip()

    if not commit_message:
        raise RuntimeError("Commit message cannot be empty.")

    # Добавляем все локальные изменения
    print("\nAdding local changes...")
    git("add", "-A")

    # Проверяем наличие изменений
    result = subprocess.run(
        ["git", "diff", "--cached", "--quiet"],
        cwd=ROOT
    )

    if result.returncode == 0:
        print("\nNo local changes to upload.")
        return

    if result.returncode != 1:
        raise RuntimeError("Failed to check local changes.")

    # Создаём коммит
    print("\nCreating commit...")
    git("commit", "-m", commit_message)

    # Получаем актуальные изменения GitHub
    print("\nChecking GitHub updates...")
    git("fetch", "origin", BRANCH)

    # Объединяем удалённые изменения со своим коммитом
    print("\nSynchronizing...")
    git("rebase", f"origin/{BRANCH}")

    # Отправляем изменения
    print("\nUploading changes...")
    git("push", "origin", BRANCH)

    print("\nChanges successfully uploaded!")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError:
        print("\nERROR: Upload failed.")
        print("Check Git status for details.")
        sys.exit(1)
    except Exception as error:
        print(f"\nERROR: {error}")
        sys.exit(1)
