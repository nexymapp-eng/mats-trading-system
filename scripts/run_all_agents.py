"""Run all MATS agents simultaneously.

Development convenience script that starts all 7 agents as subprocesses.
Each agent runs on its own port (8000-8006).

Usage:
    python scripts/run_all_agents.py

Stop all agents: Ctrl+C
"""

from __future__ import annotations

import signal
import subprocess
import sys
import time
from pathlib import Path

# ---------------------------------------------------------------------------
# Agent definitions: (name, module_path, port)
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent.parent

# Allow both `python scripts/run_all_agents.py` (script mode puts scripts/ on
# sys.path, not the repo root) and `python -m scripts.run_all_agents`.
sys.path.insert(0, str(ROOT))

# Ports come from shared.config — the single source of configuration — so
# this script can never drift from the ports the agents actually bind.
from shared.config import (  # noqa: E402
    BROKER_PORT,
    MONITORING_PORT,
    NEWS_PORT,
    ORCHESTRATOR_PORT,
    RISK_PORT,
    SHARIAH_PORT,
    TECHNICAL_PORT,
)

AGENTS = [
    ("shariah_compliance", "agents.shariah_compliance.main:app", SHARIAH_PORT),
    ("technical_analysis", "agents.technical_analysis.main:app", TECHNICAL_PORT),
    ("news_sentiment", "agents.news_sentiment.main:app", NEWS_PORT),
    ("monitoring", "agents.monitoring.main:app", MONITORING_PORT),
    ("risk_management", "agents.risk_management.main:app", RISK_PORT),
    ("broker_execution", "agents.broker_execution.main:app", BROKER_PORT),
    ("orchestrator", "agents.orchestrator.main:app", ORCHESTRATOR_PORT),
]

COLORS = {
    "orchestrator": "\033[95m",  # magenta
    "shariah_compliance": "\033[94m",  # blue
    "technical_analysis": "\033[96m",  # cyan
    "news_sentiment": "\033[92m",  # green
    "monitoring": "\033[93m",  # yellow
    "risk_management": "\033[91m",  # red
    "broker_execution": "\033[96m",  # cyan
    "reset": "\033[0m",
}


def color(name: str, text: str) -> str:
    c = COLORS.get(name, "")
    r = COLORS["reset"]
    return f"{c}{text}{r}"


def main() -> None:
    print("\n" + "=" * 60)
    print("  MATS — Multi-Agent Trading System")
    print("  Starting all 7 agents...")
    print("=" * 60 + "\n")

    processes: list[subprocess.Popen[bytes]] = []

    python = sys.executable

    for name, module, port in AGENTS:
        cmd = [
            python,
            "-m",
            "uvicorn",
            module,
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ]
        print(color(name, f"  ▶ Starting {name:25s}  →  http://127.0.0.1:{port}"))
        proc = subprocess.Popen(
            cmd,
            cwd=str(ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        processes.append(proc)
        time.sleep(0.5)  # stagger startup

    print("\n" + "-" * 60)
    print("  All agents launched. Health check endpoints:")
    for name, _, port in AGENTS:
        print(color(name, f"    http://127.0.0.1:{port}/health"))
    print("-" * 60)
    print("  Press Ctrl+C to stop all agents.\n")

    # Handle Ctrl+C — terminate all children
    def shutdown(sig: int, frame: object) -> None:
        print("\n\nShutting down all agents...")
        for proc in processes:
            proc.terminate()
        for proc in processes:
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            print("All agents stopped. Goodbye!\n")
            sys.exit(0)

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    # Wait forever (subprocesses run in background)
    while True:
        time.sleep(1)
        # Check if any process died unexpectedly
        for i, (name, module, port) in enumerate(AGENTS):
            proc = processes[i]
            ret = proc.poll()
            if ret is not None:
                print(
                    color(
                        name,
                        f"  ⚠ {name} (port {port}) exited with code {ret} — restarting...",
                    )
                )
                cmd = [
                    python,
                    "-m",
                    "uvicorn",
                    module,
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "--log-level",
                    "warning",
                ]
                processes[i] = subprocess.Popen(
                    cmd,
                    cwd=str(ROOT),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )


if __name__ == "__main__":
    main()
