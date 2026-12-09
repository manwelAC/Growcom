"""
Growcom Ecosystem Launcher (Local & Cloud Ready).
Starts the Central Data API (FastAPI) and automatically launches the Growcom Events Discord bot
inside a single unified process tree (allowing 100% free single-container hosting on Render,
Koyeb, or Hugging Face Spaces!).
"""

from __future__ import annotations

import os
import secrets
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

PYTHON_EXE = sys.executable


def _wait_for_api_health(api_port: str, timeout_seconds: float = 20.0) -> None:
    """Wait until Uvicorn has bound $PORT and answers /api/v1/health before spawning bots."""
    health_url = f"http://127.0.0.1:{api_port}/api/v1/health"
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(health_url, timeout=1.5) as resp:
                if resp.status == 200:
                    print(f"[1/2] Central Data API is live on port {api_port}!")
                    return
        except Exception:
            pass
        time.sleep(0.5)
    print(f"[WARN] Central Data API did not respond within {timeout_seconds:.0f}s; proceeding to launch bots.")


def main() -> None:
    os.environ["PYTHONUTF8"] = "1"
    processes: list[tuple[str, subprocess.Popen]] = []

    print("=" * 68)
    print(" [Growcom] Starting Growcom Events by Manwel Ecosystem")
    print("=" * 68)

    # Support cloud platforms (Render / Koyeb / HF Spaces) that inject $PORT
    cloud_port = os.getenv("PORT", "").strip()
    api_host = "0.0.0.0" if cloud_port else os.getenv("CENTRAL_API_HOST", "127.0.0.1")
    api_port = cloud_port or os.getenv("CENTRAL_API_PORT", "8000")

    # Ensure bots connect to the local FastAPI instance on the active port
    os.environ["CENTRAL_API_URL"] = f"http://127.0.0.1:{api_port}"

    # Ensure a strong INTERNAL_API_KEY is shared between FastAPI and child bots
    # so public cloud deployments (Render) never expose unauthenticated /api/v1/* routes.
    current_key = os.getenv("INTERNAL_API_KEY", "").strip()
    if not current_key or current_key == "growcom-dev-internal-key":
        os.environ["INTERNAL_API_KEY"] = secrets.token_urlsafe(32)

    api_cmd = [
        PYTHON_EXE,
        "-m",
        "uvicorn",
        "app.main:app",
        "--host",
        api_host,
        "--port",
        api_port,
    ]
    print(f"[1/2] Launching Central Data API on http://{api_host}:{api_port} ...")
    api_proc = subprocess.Popen(api_cmd, cwd=str(ROOT / "services" / "central-data-api"))
    processes.append(("central-data-api", api_proc))
    _wait_for_api_health(api_port, timeout_seconds=20.0)

    # Launch Growcom Events Bot ( plus any optional extra bots if tokens are provided)
    bot_configs = [
        ("event-bot", "EVENT_BOT_TOKEN", ROOT / "bots" / "event-bot" / "src" / "bot.py"),
        ("parser-bot", "PARSER_BOT_TOKEN", ROOT / "bots" / "parser-bot" / "src" / "bot.py"),
        ("converter-bot", "CONVERTER_BOT_TOKEN", ROOT / "bots" / "converter-bot" / "src" / "bot.py"),
    ]

    for name, env_var, script_path in bot_configs:
        token = os.getenv(env_var, "").strip()
        if token and script_path.exists():
            print(f"[2/2] Launching {name} ...")
            proc = subprocess.Popen([PYTHON_EXE, str(script_path)], cwd=str(ROOT))
            processes.append((name, proc))

    # Track process health and exponential restart backoff (5s -> 10s -> 20s ... max 300s)
    # so Discord 429 / outage restarts never hammer Discord in a tight loop.
    now = time.time()
    proc_started_at: dict[str, float] = {name: now for name, _ in processes}
    restart_backoff: dict[str, float] = {name: 5.0 for name, _ in processes}
    next_restart_at: dict[str, float] = {}
    script_map = {b[0]: b[2] for b in bot_configs}

    print("\n[OK] Growcom Events by Manwel is online! Press Ctrl+C to stop.\n")
    try:
        while True:
            now = time.time()
            # Self-healing check with exponential backoff
            for idx, (name, proc) in enumerate(processes):
                if proc is not None and proc.poll() is not None:
                    uptime = now - proc_started_at.get(name, now)
                    if uptime >= 120.0:
                        restart_backoff[name] = 5.0
                    # Exit code 42 signals a Discord 429 IP block; start with a longer cooldown
                    if proc.returncode == 42:
                        restart_backoff[name] = max(restart_backoff.get(name, 60.0), 60.0)
                    delay = restart_backoff.get(name, 5.0)
                    print(
                        f"[WARN] Process {name} exited with code {proc.returncode} "
                        f"(uptime {uptime:.0f}s). Restarting in {delay:.0f}s..."
                    )
                    processes[idx] = (name, None)  # type: ignore[assignment]
                    next_restart_at[name] = now + delay
                    restart_backoff[name] = min(delay * 2.0, 600.0)
                elif proc is None and now >= next_restart_at.get(name, 0.0):
                    print(f"[INFO] Restarting {name} ...")
                    if name == "central-data-api":
                        new_proc = subprocess.Popen(api_cmd, cwd=str(ROOT / "services" / "central-data-api"))
                    else:
                        new_proc = subprocess.Popen([PYTHON_EXE, str(script_map[name])], cwd=str(ROOT))
                    processes[idx] = (name, new_proc)
                    proc_started_at[name] = now
                    next_restart_at.pop(name, None)
            time.sleep(3.0)
    except KeyboardInterrupt:
        print("\nShutting down Growcom services...")
        for _, proc in processes:
            if proc is not None:
                proc.terminate()
        for _, proc in processes:
            if proc is not None:
                proc.wait(timeout=5)


if __name__ == "__main__":
    main()
