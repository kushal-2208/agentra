"""Agent subprocess lifecycle manager for starting, stopping, and restarting agents."""

import logging
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from app import config

logger = logging.getLogger("agentra.process_manager")

STOP_TIMEOUT_SECONDS = 5.0
LOG_DIR: Path | None = None

_processes_lock = threading.Lock()
_processes: dict[str, subprocess.Popen[bytes]] = {}
_agent_locks: dict[str, threading.RLock] = {}


def _get_log_dir() -> Path:
    """Return the directory where agent subprocess stdout/stderr logs are stored."""
    if LOG_DIR is not None:
        return LOG_DIR
    return config.ROOT_DIR / "logs" / "agents"


def _safe_log_filename(agent_name: str) -> str:
    """Build a filesystem-safe lowercase log filename for an agent name."""
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", agent_name.strip()).strip("_").lower()
    return f"{cleaned or 'agent'}.log"


def _get_agent_lock(agent_name: str) -> threading.RLock:
    """Return the per-agent reentrant lock serializing start/stop/restart transitions."""
    with _processes_lock:
        lock = _agent_locks.get(agent_name)
        if lock is None:
            lock = threading.RLock()
            _agent_locks[agent_name] = lock
        return lock


def _cleanup_finished_locked() -> None:
    """Remove any subprocesses that have already exited (caller holds _processes_lock)."""
    finished = [name for name, proc in _processes.items() if proc.poll() is not None]
    for name in finished:
        _processes.pop(name, None)


def _terminate_process(
    agent_name: str,
    proc: subprocess.Popen[bytes],
    timeout: float = STOP_TIMEOUT_SECONDS,
) -> None:
    """Terminate a child process and force-kill it if it does not exit before timeout."""
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
    except OSError:
        if proc.poll() is not None:
            return
        raise

    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        logger.warning(
            "Agent '%s' (pid=%s) did not exit within %.1fs; killing process",
            agent_name,
            proc.pid,
            timeout,
        )
        try:
            proc.kill()
        except OSError:
            if proc.poll() is not None:
                return
            raise
        proc.wait(timeout=timeout)


def is_running(agent_name: str) -> bool:
    """Return True if a tracked subprocess for agent_name is currently alive."""
    with _processes_lock:
        _cleanup_finished_locked()
        return agent_name in _processes


def start(agent_name: str) -> int | None:
    """Start an agent subprocess if not already running and return its PID."""
    agent_lock = _get_agent_lock(agent_name)
    with agent_lock:
        with _processes_lock:
            _cleanup_finished_locked()
            existing = _processes.get(agent_name)
            if existing is not None:
                logger.info(
                    "Agent '%s' is already running (pid=%s)",
                    agent_name,
                    existing.pid,
                )
                return existing.pid

        log_path = _get_log_dir() / _safe_log_filename(agent_name)
        log_path.parent.mkdir(parents=True, exist_ok=True)

        popen_kwargs: dict[str, Any] = {
            "cwd": str(config.ROOT_DIR),
            "stdin": subprocess.DEVNULL,
            "stderr": subprocess.STDOUT,
            "shell": False,
        }
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            popen_kwargs["start_new_session"] = True

        with open(log_path, "a", encoding="utf-8") as log_file:
            proc = subprocess.Popen(
                [sys.executable, str(config.AGENT_SCRIPT_PATH), agent_name],
                stdout=log_file,
                **popen_kwargs,
            )

        with _processes_lock:
            _processes[agent_name] = proc

        logger.info("Started agent '%s' (pid=%s)", agent_name, proc.pid)
        return proc.pid


def stop(agent_name: str) -> bool:
    """Stop a running agent subprocess, returning True if one was terminated."""
    agent_lock = _get_agent_lock(agent_name)
    with agent_lock:
        with _processes_lock:
            _cleanup_finished_locked()
            proc = _processes.pop(agent_name, None)

        if proc is None:
            return False

        _terminate_process(agent_name, proc)
        logger.info("Stopped agent '%s' (pid=%s)", agent_name, proc.pid)
        return True


def restart(agent_name: str) -> int | None:
    """Stop any running subprocess for agent_name and start a fresh one."""
    agent_lock = _get_agent_lock(agent_name)
    with agent_lock:
        stop(agent_name)
        return start(agent_name)


def stop_all() -> None:
    """Terminate all tracked agent subprocesses cleanly on server shutdown."""
    with _processes_lock:
        _cleanup_finished_locked()
        running = list(_processes.items())
        _processes.clear()

    if not running:
        return

    for agent_name, proc in running:
        if proc.poll() is not None:
            continue
        try:
            proc.terminate()
        except OSError:
            if proc.poll() is None:
                logger.warning(
                    "Failed to terminate agent '%s' (pid=%s)",
                    agent_name,
                    proc.pid,
                )

    deadline = time.monotonic() + STOP_TIMEOUT_SECONDS
    for agent_name, proc in running:
        if proc.poll() is not None:
            continue
        remaining = max(0.05, deadline - time.monotonic())
        try:
            proc.wait(timeout=remaining)
        except subprocess.TimeoutExpired:
            logger.warning(
                "Agent '%s' (pid=%s) did not exit on shutdown; killing process",
                agent_name,
                proc.pid,
            )
            try:
                proc.kill()
            except OSError:
                if proc.poll() is not None:
                    continue
            try:
                proc.wait(timeout=STOP_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                logger.error(
                    "Agent '%s' (pid=%s) remained alive after kill",
                    agent_name,
                    proc.pid,
                )

    logger.info("Stopped %d agent subprocess(es) during shutdown", len(running))
