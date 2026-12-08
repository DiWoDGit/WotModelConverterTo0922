import os
import sys
import shutil
import subprocess
from pathlib import Path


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


def main():
    if not shutil.which("git"):
        raise RuntimeError("Git is not installed.")

    result = run_git("rev-parse", "--show-toplevel", capture=True)

    if Path(result.stdout.strip()).resolve() != ROOT.resolve():
        raise RuntimeError("Script must be in the Git repository root.")

    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        raise RuntimeError("LOCALAPPDATA not found.")

    reports_dir = Path(local_app_data) / "WoTOfflineBattles" / "reports"

    if not reports_dir.is_dir():
        raise RuntimeError(f"Reports directory not found: {reports_dir}")

    reports = [p for p in reports_dir.rglob("*") if p.is_file()]

    if not reports:
        raise RuntimeError("No report files found.")

    # Find newest report by creation time
    latest = max(reports, key=lambda p: p.stat().st_ctime_ns)

    print(f"Latest report: {latest.name}")

    # Clean errors directory
    ERRORS_DIR.mkdir(parents=True, exist_ok=True)

    for item in ERRORS_DIR.iterdir():
        if item.is_symlink() or item.is_file():
            item.unlink()
        else:
            shutil.rmtree(item)

    # Copy report
    shutil.copy2(latest, ERRORS_DIR / latest.name)

    print(f"Copied to: {ERRORS_DIR / latest.name}")

    # Configure remote
    remote = run_git(
        "remote", "get-url", "origin",
        check=False,
        capture=True
    )

    if remote.returncode != 0:
        run_git("remote", "add", "origin", REPO_URL)
    else:
        run_git("remote", "set-url", "origin", REPO_URL)

    # Stage only errors
    run_git("add", "-A", "--", "errors")

    # Commit only errors
    changes = run_git(
        "diff", "--cached", "--quiet", "--", "errors",
        check=False
    )

    if changes.returncode == 1:
        run_git(
            "commit",
            "--only",
            "-m", latest.name,
            "--", "errors"
        )
        print(f"Commit created: {latest.name}")

    elif changes.returncode == 0:
        print("No changes to commit.")

    else:
        raise RuntimeError("Failed to inspect staged changes.")

    # Fetch remote changes
    print("\nFetching GitHub changes...")
    run_git("fetch", "origin", BRANCH)

    # Check that histories have a common ancestor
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

    # Rebase local commits onto remote
    print("Rebasing local commits...")
    run_git("rebase", "--autostash", "FETCH_HEAD")

    # Push
    print("\nUploading to GitHub...")
    run_git("push", "-u", "origin", f"HEAD:{BRANCH}")

    print("\nSuccessfully uploaded report!")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        print(f"\nGIT ERROR: {error}")
        print("Check git status. A rebase conflict may require resolution.")
        sys.exit(1)
    except Exception as error:
        print(f"\nERROR: {error}")
        sys.exit(1)
    finally:
        if sys.stdin.isatty():
            input("\nPress Enter to exit...")