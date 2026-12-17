"""Restart only the local, idle LPA instance belonging to this checkout."""

import json
import subprocess
import sys
import time
from http.client import HTTPConnection, HTTPException
from pathlib import Path

import psutil

from i18n import cli_language, language, t

ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"
PORT = 8765
PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"
ARGS = ["server:app", "--host", HOST, "--port", str(PORT)]


def listener():
    matches = [
        item
        for item in psutil.net_connections(kind="tcp")
        if item.status == psutil.CONN_LISTEN and item.laddr.port == PORT
    ]
    if not matches:
        return None
    if len(matches) != 1 or matches[0].laddr.ip != HOST or not matches[0].pid:
        raise RuntimeError(t("Porta 8765 ocupada por outro serviço."))
    return psutil.Process(matches[0].pid)


def belongs_to_checkout(process):
    args = process.cmdline()
    if args[-len(ARGS) :] != ARGS or Path(process.cwd()) != ROOT:
        return False
    entry = args[: -len(ARGS)]
    if not entry or not (
        entry[-2:] == ["-m", "uvicorn"] or Path(entry[-1]).name.lower() == "uvicorn.exe"
    ):
        return False
    parent = process.parent()
    allowed = {PYTHON, PYTHON.with_name("uvicorn.exe")}
    return any(Path(p.exe()).absolute() in allowed for p in (process, parent) if p)


def status():
    connection = HTTPConnection(HOST, PORT, timeout=3)
    try:
        connection.request("GET", "/health")
        response = connection.getresponse()
        if response.status == 404:
            response.read()
            connection.request("GET", "/api/runs")
            response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError(
                t("O serviço na porta 8765 não respondeu como esperado.")
            )
        return json.load(response)
    finally:
        connection.close()


def stop_idle():
    process = listener()
    if process is None:
        return
    if not belongs_to_checkout(process):
        raise RuntimeError(
            t(
                "O processo na porta 8765 não pertence a este projeto. Não foi interrompido."
            )
        )
    data = status()
    if "current" not in data or not data.get("urls"):
        raise RuntimeError(t("Não foi possível identificar a API do LPA."))
    current = data["current"]
    if current and current.get("status") not in {
        "done",
        "cancelled",
        "error",
        "rejected",
        "partial",
    }:
        raise RuntimeError(t("Existe uma tarefa ativa. Termina-a antes de reiniciar."))
    if listener() != process or not process.is_running():
        raise RuntimeError(t("O processo mudou. Repete o comando."))
    process.terminate()
    process.wait(timeout=10)


def main():
    if not (ROOT / "dist" / "index.html").is_file():
        raise RuntimeError(t("Compila o painel com npm.cmd run build."))
    # Import the new backend before taking the previous one offline.
    from server import AGENT_VERSION

    log = ROOT / ".cache" / "server.log"
    log.parent.mkdir(exist_ok=True)
    with log.open("ab") as output:
        stop_idle()
        child = subprocess.Popen(
            [str(PYTHON), "-m", "uvicorn", *ARGS],
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline and child.poll() is None:
        time.sleep(0.4)
        try:
            if status().get("agentVersion") == AGENT_VERSION:
                owner = listener()
                if (
                    owner
                    and child.pid in (owner.pid, owner.ppid())
                    and belongs_to_checkout(owner)
                ):
                    print(f"LPA {AGENT_VERSION} {t('pronto em')} http://{HOST}:{PORT}/")
                    return
        except (ConnectionError, TimeoutError, HTTPException, psutil.NoSuchProcess):
            continue
    raise RuntimeError(
        t("Não foi possível confirmar o arranque. Consulta {log}.").format(log=log)
    )


if __name__ == "__main__":
    language.set(cli_language())
    try:
        main()
    except (RuntimeError, OSError, ValueError, psutil.Error, HTTPException) as exc:
        sys.exit(f"LPA: {exc}")
