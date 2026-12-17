import socket
import subprocess
from unittest.mock import Mock

import psutil
import pytest

import restart
from server import AGENT_VERSION


@pytest.mark.parametrize("busy", ["approval", "question", "running"])
def test_busy(monkeypatch, busy):
    proc = Mock()
    monkeypatch.setattr(restart, "listener", lambda: proc)
    monkeypatch.setattr(restart, "belongs_to_checkout", lambda p: True)
    monkeypatch.setattr(
        restart, "status", lambda: {"urls": ["demo"], "current": {"status": busy}}
    )
    with pytest.raises(RuntimeError, match="task is running"):
        restart.stop_idle()
    proc.terminate.assert_not_called()


def test_other_project(monkeypatch, tmp_path):
    proc = Mock()
    proc.cmdline.return_value = ["python", "-m", "uvicorn", *restart.ARGS]
    proc.cwd.return_value = str(tmp_path)
    monkeypatch.setattr(restart, "listener", lambda: proc)
    with pytest.raises(RuntimeError, match="another project"):
        restart.stop_idle()
    proc.terminate.assert_not_called()


def test_restart_isolated(monkeypatch, tmp_path):
    # Only track processes spawned by this test, never the desktop server.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    monkeypatch.setattr(restart, "PORT", port)
    monkeypatch.setattr(restart, "ARGS", [*restart.ARGS[:-1], str(port)])
    monkeypatch.setattr(restart, "ROOT", tmp_path)
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist/index.html").touch()
    (tmp_path / "server.py").write_text(
        f"from fastapi import FastAPI\napp=FastAPI()\n@app.get('/api/runs')\ndef status():return dict(agentVersion={AGENT_VERSION!r},urls=['demo'],current=None)\n"
    )
    children = []
    launch = subprocess.Popen

    def spawn(*args, **kwargs):
        child = launch(*args, **kwargs)
        children.append(child)
        return child

    def owner():
        if not children:
            return None
        parent = psutil.Process(children[-1].pid)
        return next(
            (p for p in parent.children() if p.name().lower() == "python.exe"), parent
        )

    monkeypatch.setattr(restart.subprocess, "Popen", spawn)
    monkeypatch.setattr(restart, "listener", owner)
    try:
        restart.main()
        first = owner().pid
        restart.main()
        assert owner().pid != first
        assert children[0].wait(timeout=5) is not None
        assert restart.status()["agentVersion"] == AGENT_VERSION
    finally:
        for child in children:
            if child.poll() is None:
                for proc in psutil.Process(child.pid).children():
                    if proc.is_running() and proc.name().lower() == "python.exe":
                        proc.terminate()
                if child.poll() is None:
                    child.terminate()
                child.wait(timeout=5)
