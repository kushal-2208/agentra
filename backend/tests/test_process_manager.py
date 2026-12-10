"""Unit tests for backend/app/process_manager.py using a fast dummy sleep script."""

import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest

from app import config, process_manager


@pytest.fixture()
def dummy_agent_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point AGENT_SCRIPT_PATH to a tiny sleeping script and isolate logs in tmp_path."""
    script = tmp_path / "dummy_agent.py"
    script.write_text(
        "import sys, time\n"
        "name = sys.argv[1] if len(sys.argv) > 1 else 'Agent'\n"
        "print(f'dummy started: {name}', flush=True)\n"
        "time.sleep(60)\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(config, "AGENT_SCRIPT_PATH", script)
    monkeypatch.setattr(process_manager, "LOG_DIR", tmp_path / "logs")
    try:
        yield tmp_path
    finally:
        process_manager.stop_all()


def test_start_spawns_once_and_ignores_duplicate_start(dummy_agent_env: Path) -> None:
    """start() spawns one process and a second start() reuses it without spawning another."""
    pid1 = process_manager.start("Support Bot")
    assert pid1 is not None
    assert process_manager.is_running("Support Bot") is True
    assert psutil.pid_exists(pid1)

    pid2 = process_manager.start("Support Bot")
    assert pid2 == pid1
    assert len(process_manager._processes) == 1

    log_file = dummy_agent_env / "logs" / "support_bot.log"
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and not log_file.exists():
        time.sleep(0.05)
    assert log_file.exists()


def test_stop_terminates_process_and_stop_untracked_returns_false(
    dummy_agent_env: Path,
) -> None:
    """stop() terminates a tracked process (True) and returns False when nothing is running."""
    assert process_manager.stop("Support Bot") is False

    pid = process_manager.start("Support Bot")
    assert pid is not None
    assert process_manager.is_running("Support Bot") is True

    stopped = process_manager.stop("Support Bot")
    assert stopped is True
    assert process_manager.is_running("Support Bot") is False
    assert not psutil.pid_exists(pid)

    assert process_manager.stop("Support Bot") is False


def test_restart_replaces_running_process_with_new_one(dummy_agent_env: Path) -> None:
    """restart() stops the existing subprocess and starts a fresh one."""
    first_pid = process_manager.start("Data Analyzer")
    assert first_pid is not None
    first_proc = process_manager._processes["Data Analyzer"]

    second_pid = process_manager.restart("Data Analyzer")
    assert second_pid is not None
    assert process_manager.is_running("Data Analyzer") is True
    second_proc = process_manager._processes["Data Analyzer"]

    assert second_proc is not first_proc
    assert first_proc.poll() is not None
    assert second_proc.poll() is None


def test_stop_all_stops_every_running_agent(dummy_agent_env: Path) -> None:
    """stop_all() terminates all tracked subprocesses and leaves none running."""
    pids = [
        process_manager.start("Support Bot"),
        process_manager.start("Data Analyzer"),
        process_manager.start("Code Helper"),
    ]
    assert all(pid is not None for pid in pids)
    assert all(
        process_manager.is_running(name)
        for name in ("Support Bot", "Data Analyzer", "Code Helper")
    )

    process_manager.stop_all()

    assert process_manager._processes == {}
    for name in ("Support Bot", "Data Analyzer", "Code Helper"):
        assert process_manager.is_running(name) is False
    for pid in pids:
        assert pid is not None
        assert not psutil.pid_exists(pid)


def test_exited_process_is_cleaned_before_is_running_and_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A subprocess that exits on its own is cleaned from tracking automatically."""
    quick_script = tmp_path / "quick_exit.py"
    quick_script.write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
    monkeypatch.setattr(config, "AGENT_SCRIPT_PATH", quick_script)
    monkeypatch.setattr(process_manager, "LOG_DIR", tmp_path / "logs")

    try:
        pid = process_manager.start("Code Helper")
        assert pid is not None
        proc = process_manager._processes["Code Helper"]
        proc.wait(timeout=5)

        assert process_manager.is_running("Code Helper") is False
        assert "Code Helper" not in process_manager._processes
        assert process_manager.stop("Code Helper") is False
    finally:
        process_manager.stop_all()


def test_stop_kills_process_if_terminate_times_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If terminate() does not stop the process within timeout, stop() falls back to kill()."""
    calls: list[str] = []

    class _StubbornProc:
        pid = 424242

        def __init__(self) -> None:
            self._alive = True
            self._wait_calls = 0

        def poll(self) -> int | None:
            return None if self._alive else -9

        def terminate(self) -> None:
            calls.append("terminate")

        def kill(self) -> None:
            calls.append("kill")
            self._alive = False

        def wait(self, timeout: float | None = None) -> int:
            self._wait_calls += 1
            if self._wait_calls == 1:
                raise subprocess.TimeoutExpired(cmd="stubborn", timeout=timeout or 5.0)
            return -9

    stubborn = _StubbornProc()
    with process_manager._processes_lock:
        process_manager._processes["Stubborn Bot"] = stubborn  # type: ignore[assignment]

    try:
        assert process_manager.stop("Stubborn Bot") is True
        assert calls == ["terminate", "kill"]
        assert process_manager.is_running("Stubborn Bot") is False
    finally:
        process_manager.stop_all()


def test_start_uses_safe_popen_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """start() uses sys.executable, AGENT_SCRIPT_PATH, ROOT_DIR cwd, shell=False, and new group."""
    captured: dict[str, object] = {}

    class _FakeProc:
        pid = 12345

        def poll(self) -> int | None:
            return None

        def terminate(self) -> None:
            pass

        def wait(self, timeout: float | None = None) -> int:
            return 0

    def fake_popen(cmd: list[str], **kwargs: object) -> _FakeProc:
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        return _FakeProc()

    monkeypatch.setattr(process_manager, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(process_manager.subprocess, "Popen", fake_popen)

    try:
        pid = process_manager.start("Support Bot")
        assert pid == 12345
        assert captured["cmd"] == [
            sys.executable,
            str(config.AGENT_SCRIPT_PATH),
            "Support Bot",
        ]
        kwargs = captured["kwargs"]
        assert isinstance(kwargs, dict)
        assert kwargs["cwd"] == str(config.ROOT_DIR)
        assert kwargs["shell"] is False
        if sys.platform == "win32":
            assert kwargs["creationflags"] == subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            assert kwargs["start_new_session"] is True
    finally:
        with process_manager._processes_lock:
            process_manager._processes.clear()
