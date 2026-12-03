"""Heartbeat simulator script for testing POST /heartbeat without importing app code."""

import argparse
import os
import random
import sys
import time
import requests

DEFAULT_AGENTS = ["Support Bot", "Data Analyzer", "Code Helper"]


def build_payload(agent_name: str, status: str, message: str | None) -> dict:
    """Build a realistic heartbeat JSON payload."""
    cpu = round(random.uniform(25.0, 85.0) if status == "error" else random.uniform(5.0, 45.0), 1)
    memory = round(random.uniform(20.0, 75.0), 1)
    payload: dict = {
        "name": agent_name,
        "status": status,
        "cpu": cpu,
        "memory": memory,
    }
    if status == "error" and message is not None:
        payload["error"] = message
    return payload


def main() -> int:
    """Send simulated heartbeats to the Agentra backend."""
    parser = argparse.ArgumentParser(description="Send simulated heartbeats to Agentra.")
    parser.add_argument(
        "name",
        nargs="?",
        help='Agent name (e.g. "Support Bot"). Omit when using --all.',
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Send heartbeats for all 3 default agents each cycle.",
    )
    parser.add_argument(
        "--status",
        choices=["ok", "error"],
        default="ok",
        help="Heartbeat status to send (default: ok).",
    )
    parser.add_argument(
        "--message",
        default=None,
        help="Optional error reason when --status error is used.",
    )
    parser.add_argument(
        "--count",
        type=int,
        default=1,
        help="Number of heartbeat cycles to send (default: 1).",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=1.0,
        help="Seconds to wait between cycles (default: 1.0).",
    )
    args = parser.parse_args()

    if args.all and args.name:
        parser.error("Specify either an agent name OR --all, not both.")
    if not args.all and (not args.name or not args.name.strip()):
        parser.error("Provide an agent name or pass --all.")
    if args.count < 1:
        parser.error("--count must be at least 1.")
    if args.interval < 0:
        parser.error("--interval must be 0 or greater.")

    targets = DEFAULT_AGENTS if args.all else [args.name.strip()]
    base_url = os.getenv("MONITOR_URL", "http://127.0.0.1:8000").rstrip("/")
    endpoint = f"{base_url}/heartbeat"

    for cycle in range(1, args.count + 1):
        for agent_name in targets:
            payload = build_payload(agent_name, args.status, args.message)
            try:
                response = requests.post(endpoint, json=payload, timeout=5)
            except requests.exceptions.ConnectionError:
                print(
                    f"Could not connect to Agentra backend at {base_url}. "
                    "Is uvicorn running?",
                    file=sys.stderr,
                )
                return 1
            except requests.exceptions.Timeout:
                print(
                    f"Timed out waiting for Agentra backend at {base_url}.",
                    file=sys.stderr,
                )
                return 1
            except requests.exceptions.RequestException as exc:
                print(f"Request failed: {exc}", file=sys.stderr)
                return 1

            try:
                body_text = response.json()
            except ValueError:
                body_text = response.text

            print(
                f"[{cycle}/{args.count}] {agent_name} "
                f"(status={args.status}, cpu={payload['cpu']}%, mem={payload['memory']}%) "
                f"-> HTTP {response.status_code} {body_text}"
            )

        if cycle < args.count and args.interval > 0:
            time.sleep(args.interval)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
