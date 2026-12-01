"""Create a Windows Task Scheduler job for the daily report.

Run once with:
    python scripts/setup_scheduler.py
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

TASK_NAME = "MATS_DailyReport"
TASK_TIME = "08:00"


def main() -> None:
    """Create or replace the scheduled task."""
    python_path = Path(sys.executable).resolve()
    script_path = Path(__file__).resolve().parent / "daily_report.py"

    command = [
        "schtasks",
        "/create",
        "/tn",
        TASK_NAME,
        "/tr",
        f'"{python_path}" "{script_path}"',
        "/sc",
        "DAILY",
        "/st",
        TASK_TIME,
        "/f",
        "/ru",
        os.getenv("USERNAME", "pc"),
    ]

    result = subprocess.run(command, capture_output=True, text=True, check=False)

    if result.returncode == 0:
        print(f"Daily report scheduled for {TASK_TIME} every day.")
        print(f"Task name: {TASK_NAME}")
        return

    print(f"Scheduler setup failed: {result.stderr.strip()}")
    print("Manual alternative:")
    print(
        "  schtasks /create "
        f"/tn {TASK_NAME} "
        f'/tr "\\"{python_path}\\" \\"{script_path}\\"" '
        f"/sc DAILY /st {TASK_TIME} /f"
    )


if __name__ == "__main__":
    main()
