"""Concurrent heartbeat soak test and boundary-race exerciser against live Agentra API."""

import argparse
import os
import random
import sys
import threading
import time
from collections import Counter
from pathlib import Path

import requests

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from scripts.check_invariants import run_invariants_check  # noqa: E402


def _percentile(sorted_values: list[float], pct: float) -> float:
    """Compute percentile linearly from an already sorted non-empty list."""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    rank = (pct / 100.0) * (len(sorted_values) - 1)
    lower = int(rank)
    upper = min(lower + 1, len(sorted_values) - 1)
    weight = rank - lower
    return sorted_values[lower] + weight * (sorted_values[upper] - sorted_values[lower])


def _send_once(
    http: requests.Session,
    endpoint: str,
    agent_name: str,
    status_value: str,
    lock: threading.Lock,
    status_counts: Counter[int],
    latencies_ms: list[float],
    exceptions: list[str],
) -> None:
    """Send a single heartbeat request and record latency, status code, or exception."""
    payload: dict[str, object] = {
        "name": agent_name,
        "status": status_value,
        "cpu": round(
            random.uniform(35.0, 90.0)
            if status_value == "error"
            else random.uniform(5.0, 45.0),
            1,
        ),
        "memory": round(random.uniform(20.0, 80.0), 1),
    }
    if status_value == "error":
        payload["error"] = "Soak test simulated error"

    start = time.perf_counter()
    try:
        resp = http.post(endpoint, json=payload, timeout=10)
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        with lock:
            status_counts[resp.status_code] += 1
            latencies_ms.append(elapsed_ms)
    except Exception as exc:
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        with lock:
            latencies_ms.append(elapsed_ms)
            exceptions.append(f"{type(exc).__name__}: {exc}")


def _worker_loop(
    worker_id: int,
    endpoint: str,
    agents: list[str],
    per_worker_rate: float,
    stop_at: float,
    stop_event: threading.Event,
    lock: threading.Lock,
    status_counts: Counter[int],
    latencies_ms: list[float],
    exceptions: list[str],
) -> None:
    """Send 85% ok / 15% error heartbeats across shared agents to provoke concurrency."""
    interval = 1.0 / per_worker_rate if per_worker_rate > 0 else 0.1
    next_tick = time.monotonic() + (worker_id % 2) * 0.005
    with requests.Session() as http:
        while not stop_event.is_set() and time.monotonic() < stop_at:
            agent_name = random.choice(agents)
            hb_status = "error" if random.random() < 0.15 else "ok"
            _send_once(
                http,
                endpoint,
                agent_name,
                hb_status,
                lock,
                status_counts,
                latencies_ms,
                exceptions,
            )
            next_tick += interval
            sleep_for = next_tick - time.monotonic()
            if sleep_for > 0:
                stop_event.wait(min(sleep_for, max(0.0, stop_at - time.monotonic())))


def _boundary_loop(
    endpoint: str,
    boundary_agent: str,
    stop_at: float,
    stop_event: threading.Event,
    lock: threading.Lock,
    status_counts: Counter[int],
    latencies_ms: list[float],
    exceptions: list[str],
) -> None:
    """Ping one agent every 13-17 seconds to race the 15s background checker."""
    with requests.Session() as http:
        # Activate the boundary agent immediately so subsequent waits race the 15s timeout.
        _send_once(
            http,
            endpoint,
            boundary_agent,
            "ok",
            lock,
            status_counts,
            latencies_ms,
            exceptions,
        )
        while not stop_event.is_set():
            remaining = stop_at - time.monotonic()
            if remaining <= 0:
                break
            delay = random.uniform(13.0, 17.0)
            if stop_event.wait(min(delay, remaining)):
                break
            if time.monotonic() >= stop_at:
                break
            _send_once(
                http,
                endpoint,
                boundary_agent,
                "ok",
                lock,
                status_counts,
                latencies_ms,
                exceptions,
            )


def main() -> int:
    """Run the Agentra soak test, check database invariants, and report summary stats."""
    parser = argparse.ArgumentParser(description="Run Agentra concurrent heartbeat soak test.")
    parser.add_argument(
        "--seconds",
        type=float,
        default=60.0,
        help="Total duration in seconds (default: 60).",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=6,
        help="Number of concurrent worker threads (default: 6).",
    )
    parser.add_argument(
        "--rate",
        type=float,
        default=15.0,
        help="Target overall worker heartbeats per second (default: 15).",
    )
    args = parser.parse_args()

    if args.seconds <= 0:
        parser.error("--seconds must be > 0")
    if args.workers < 1:
        parser.error("--workers must be >= 1")
    if args.rate <= 0:
        parser.error("--rate must be > 0")

    base_url = os.getenv("MONITOR_URL", "http://127.0.0.1:8000").rstrip("/")
    try:
        agents_resp = requests.get(f"{base_url}/agents", timeout=5)
        agents_resp.raise_for_status()
        agent_names = [item["name"] for item in agents_resp.json()]
    except Exception as exc:
        print(
            f"Could not fetch agents from {base_url}/agents. Is uvicorn running? ({exc})",
            file=sys.stderr,
        )
        return 1

    if not agent_names:
        print("No agents found in backend; cannot run soak test.", file=sys.stderr)
        return 1

    if len(agent_names) >= 2:
        boundary_agent = "Code Helper" if "Code Helper" in agent_names else agent_names[-1]
        worker_agents = [name for name in agent_names if name != boundary_agent]
    else:
        boundary_agent = agent_names[0]
        worker_agents = agent_names

    endpoint = f"{base_url}/heartbeat"
    print(
        f"Starting soak test for {args.seconds:.1f}s against {base_url} "
        f"(workers={args.workers}, target_rate={args.rate:.1f}/s, "
        f"worker_agents={worker_agents}, boundary_agent='{boundary_agent}')",
        flush=True,
    )

    lock = threading.Lock()
    status_counts: Counter[int] = Counter()
    latencies_ms: list[float] = []
    exceptions: list[str] = []
    stop_event = threading.Event()
    stop_at = time.monotonic() + args.seconds

    per_worker_rate = args.rate / args.workers
    threads: list[threading.Thread] = [
        threading.Thread(
            target=_worker_loop,
            args=(
                idx,
                endpoint,
                worker_agents,
                per_worker_rate,
                stop_at,
                stop_event,
                lock,
                status_counts,
                latencies_ms,
                exceptions,
            ),
            daemon=True,
        )
        for idx in range(args.workers)
    ]
    threads.append(
        threading.Thread(
            target=_boundary_loop,
            args=(
                endpoint,
                boundary_agent,
                stop_at,
                stop_event,
                lock,
                status_counts,
                latencies_ms,
                exceptions,
            ),
            daemon=True,
        )
    )

    started = time.monotonic()
    for thread in threads:
        thread.start()

    try:
        while time.monotonic() < stop_at:
            time.sleep(min(0.5, max(0.0, stop_at - time.monotonic())))
    except KeyboardInterrupt:
        print("\nSoak test interrupted by user; finishing in-flight requests...")
    finally:
        stop_event.set()
        for thread in threads:
            thread.join(timeout=15)

    elapsed = time.monotonic() - started
    sorted_lat = sorted(latencies_ms)
    median_ms = _percentile(sorted_lat, 50.0)
    p95_ms = _percentile(sorted_lat, 95.0)
    max_ms = sorted_lat[-1] if sorted_lat else 0.0
    total_reqs = sum(status_counts.values()) + len(exceptions)
    five_xx = sum(cnt for code, cnt in status_counts.items() if 500 <= code < 600)

    print("\n=== SOAK TEST REPORT ===")
    print(f"Elapsed: {elapsed:.2f}s | Total attempts: {total_reqs}")
    print("HTTP status counts:")
    for code, count in sorted(status_counts.items()):
        print(f"  HTTP {code}: {count}")
    if not status_counts:
        print("  (none)")
    print(
        f"Latency (ms): median={median_ms:.2f} | p95={p95_ms:.2f} | max={max_ms:.2f}"
    )
    print(f"Exceptions: {len(exceptions)}")
    for item in exceptions[:10]:
        print(f"  - {item}")

    print("\n=== DATA INVARIANT CHECK ===")
    try:
        invariants_ok, _ = run_invariants_check()
    except Exception as exc:
        print(f"Failed to run invariant checker: {exc}", file=sys.stderr)
        invariants_ok = False

    print(
        "\nReminder: This soak test wrote many history and alert rows to your main "
        "database. Run '.\\venv\\Scripts\\python.exe scripts\\reset_db.py --yes' "
        "to reset it."
    )

    failed = (five_xx > 0) or (len(exceptions) > 0) or (total_reqs == 0) or (not invariants_ok)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
