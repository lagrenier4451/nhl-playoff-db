"""
scheduler/setup_task.py

Registers the daily update as a Windows Task Scheduler job.

Run ONCE as administrator (or it will prompt for elevation):
  python scheduler/setup_task.py

What it creates:
  Task name:  NHL_Playoff_Daily_Update
  Schedule:   Every day at 07:00 AM
  Action:     Run scheduler\run_daily.bat
  Conditions: Run whether user is logged on or not
              Wake the computer to run (optional)

HOW WINDOWS TASK SCHEDULER WORKS:
  Task Scheduler is Windows' built-in cron-equivalent.  It stores
  task definitions in an XML format and triggers them on a schedule.
  We use the 'schtasks' command-line tool to create tasks without
  needing to open the GUI.

  Key concepts:
    /SC DAILY        → frequency (DAILY, WEEKLY, MONTHLY, ONCE, etc.)
    /ST 07:00        → start time (24-hour HH:MM format)
    /RU SYSTEM       → run as the SYSTEM account (no login needed)
    /RL HIGHEST      → run with highest privilege level
    /F               → force-overwrite if task already exists
"""

import subprocess
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).parent.parent
BAT_FILE    = PROJECT_DIR / "scheduler" / "run_daily.bat"
TASK_NAME   = "NHL_Playoff_Daily_Update"
RUN_TIME    = "07:00"  # 7:00 AM daily


def create_task():
    """Register the scheduled task using schtasks.exe."""

    cmd = [
        "schtasks", "/Create",
        "/TN", TASK_NAME,
        "/TR", str(BAT_FILE),
        "/SC", "DAILY",
        "/ST", RUN_TIME,
        "/F",  # overwrite if already exists
        # Runs as the current logged-in user — no admin required.
        # Downside: only runs when you are logged in (fine for a personal machine).
        # If you want it to run when logged off, re-run as Admin and add:
        #   "/RU", "SYSTEM", "/RL", "HIGHEST"
    ]

    print(f"Registering task: {TASK_NAME}")
    print(f"  Action:   {BAT_FILE}")
    print(f"  Schedule: Every day at {RUN_TIME}")
    print(f"  Command:  {' '.join(cmd)}\n")

    result = subprocess.run(cmd, capture_output=True, text=True)

    if result.returncode == 0:
        print("Task registered successfully.")
        print("\nTo verify, open Task Scheduler and look for:")
        print(f"  Task Scheduler Library > {TASK_NAME}")
        print("\nOr run this to check from the terminal:")
        print(f"  schtasks /Query /TN {TASK_NAME} /FO LIST")
    else:
        print(f"ERROR registering task (exit code {result.returncode}):")
        print(result.stderr)
        print("\nTry running this script as Administrator:")
        print("  Right-click on your terminal > 'Run as administrator'")
        print("  Then re-run: python scheduler/setup_task.py")
        sys.exit(1)


def delete_task():
    """Remove the scheduled task (use if you want to stop automation)."""
    cmd = ["schtasks", "/Delete", "/TN", TASK_NAME, "/F"]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode == 0:
        print(f"Task '{TASK_NAME}' deleted.")
    else:
        print(f"Could not delete task: {result.stderr}")


def query_task():
    """Show the current task status."""
    cmd = ["schtasks", "/Query", "/TN", TASK_NAME, "/FO", "LIST"]
    result = subprocess.run(cmd, capture_output=True, text=True)
    print(result.stdout if result.returncode == 0 else f"Task not found: {result.stderr}")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--delete", action="store_true", help="Remove the scheduled task")
    parser.add_argument("--query",  action="store_true", help="Show task status")
    args = parser.parse_args()

    if args.delete:
        delete_task()
    elif args.query:
        query_task()
    else:
        create_task()
