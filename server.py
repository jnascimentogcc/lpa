import asyncio
import json
import os
import re
import secrets
import sqlite3
import time
from contextlib import asynccontextmanager, closing
from typing import Literal

from fastapi import (
    FastAPI,
    HTTPException,
    Request,
    Security,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.security import APIKeyHeader
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

import approval_rules
import assistant
import catalog
import network_rules
from agent import MODEL, Run
from browser import demo_html
from i18n import language, preferred_language, run_view, t
from integration import COOKIE, SESSION_SECONDS, Access, Execute, render
from notifications import Webhooks
from webguard import ORIGIN, URLS, network_policy, valid_url

DB = "lpa.sqlite"
AGENT_VERSION = "1.8.0"
current = None
task = None
listeners = set()


def persist(data):
    safe = {
        k: data[k]
        for k in (
            "id",
            "url",
            "status",
            "step",
            "events",
            "criterionSource",
            "checks",
            "tokens",
            "seconds",
            "site_slug",
            "action_slug",
            "source",
            "decisions",
            "blocked",
        )
        if k in data
    }
    safe["pending"] = None
    with closing(sqlite3.connect(DB)) as db, db:
        previous = db.execute(
            "SELECT json_extract(data,'$.status') FROM runs WHERE id=?", (data["id"],)
        ).fetchone()
        if not previous or previous[0] != data["status"]:
            app.state.hooks.enqueue(db, data)
        db.execute(
            "INSERT OR REPLACE INTO runs VALUES(?,?)", (data["id"], json.dumps(safe))
        )
    for queue in listeners:
        queue.put_nowait(1)


@asynccontextmanager
async def lifespan(app):
    app.state.db = DB
    app.state.access = Access()
    hooks = app.state.hooks = Webhooks(DB)
    with closing(sqlite3.connect(DB)) as db, db:
        catalog.initialize(db)
        approval_rules.initialize(db)
        network_rules.initialize(db)
        hooks.initialize(db)
        db.execute("CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,data TEXT)")
        interrupted = db.execute("""UPDATE runs SET data=json_set(data,'$.status','cancelled')
        WHERE json_extract(data,'$.status') IN ('running','approval','question') RETURNING data""").fetchall()
        for row in interrupted:
            hooks.enqueue(db, json.loads(row[0]))
    worker = asyncio.create_task(hooks.work()) if hooks.url else None
    try:
        yield
    finally:
        if task and not task.done():
            task.cancel()
            await task
        if worker:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)


app = FastAPI(lifespan=lifespan, title="LPA", version=AGENT_VERSION)
api_security = [Security(APIKeyHeader(name="X-API-Key", auto_error=False))]
app.include_router(assistant.router)
app.include_router(catalog.router)
app.include_router(approval_rules.router)
app.include_router(network_rules.router)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "testserver"])


@app.exception_handler(HTTPException)
async def local_error(request, exc):
    detail = t(exc.detail) if isinstance(exc.detail, str) else exc.detail
    return JSONResponse({"detail": detail}, exc.status_code, headers=exc.headers)


@app.middleware("http")
async def local(request: Request, call_next):
    token = language.set(preferred_language(request))
    try:
        return await handle_request(request, call_next)
    finally:
        language.reset(token)


async def handle_request(request, call_next):
    path = request.url.path
    access = app.state.access
    key = request.headers.get("x-api-key")
    role = access.role(key)
    request.state.role = role or "panel"
    if path.startswith("/api/"):
        if key is not None and not role:
            return JSONResponse({"detail": t("Chave inválida.")}, 401)
        if role:
            allowed = (
                (request.method == "GET" and re.fullmatch(r"/api/runs/[a-f0-9]+", path))
                or (
                    request.method == "POST"
                    and re.fullmatch(r"/api/runs/[a-f0-9]+/reply", path)
                )
                or (
                    role == "runner"
                    and request.method == "POST"
                    and (
                        path.startswith("/api/execute/")
                        or re.fullmatch(r"/api/runs/[a-f0-9]+/cancel", path)
                    )
                )
            )
            if not allowed:
                return JSONResponse(
                    {"detail": t("Sem permissão para esta operação.")}, 403
                )
        elif path.startswith("/api/execute/") or not access.panel(request):
            return JSONResponse({"detail": t("Autenticação necessária.")}, 401)
    if request.method != "GET":
        origin = request.headers.get("origin")
        if (origin != ORIGIN and (not role or origin is not None)) or (
            request.method != "DELETE"
            and request.headers.get("content-type", "").split(";")[0].strip().lower()
            != "application/json"
        ):
            return JSONResponse({"detail": t("Pedido inválido.")}, 403)
    response = await call_next(request)
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/health")
def health(request: Request):
    return {
        "agentVersion": AGENT_VERSION,
        "urls": URLS,
        "current": {"status": current.data["status"]} if current else None,
        "loginRequired": not app.state.access.panel(request),
    }


@app.post("/session")
def login(request: Request):
    access = app.state.access
    if access.role(request.headers.get("x-panel-key")) != "approver":
        raise HTTPException(401, "Chave de aprovação inválida.")
    response = JSONResponse({"ok": True})
    response.set_cookie(
        COOKIE,
        access.issue(),
        max_age=SESSION_SECONDS,
        httponly=True,
        samesite="strict",
    )
    return response


class Start(Execute):
    action_id: int | None = None
    site_id: int | None = None
    goal: str = Field(min_length=1, max_length=3000)
    url: str
    manual: bool = False
    criterion: str | None = Field(default=None, max_length=2000)


class Reply(BaseModel):
    model_config = {"extra": "forbid"}
    token: str
    decision: Literal[
        "approve",
        "reject",
        "answer",
        "approve_and_remember",
        "block",
        "block_and_remember",
    ]
    extent: Literal["path", "domain", "subdomains"] = "path"
    scope: Literal["global", "site", "action"] = "global"
    answer: str = Field(default="", max_length=1000)


@app.get("/executar/{site_slug}/{action_slug}", include_in_schema=False)
def execution_panel(site_slug: str, action_slug: str):
    return FileResponse("dist/index.html")


@app.get("/demo", response_class=HTMLResponse)
def demo():
    return demo_html()


@app.get("/api/runs")
async def runs():
    with closing(sqlite3.connect(DB)) as db, db:
        history = [
            run_view(json.loads(r[0]))
            for r in db.execute("SELECT data FROM runs ORDER BY rowid DESC LIMIT 50")
        ]
    return {
        "agentVersion": AGENT_VERSION,
        "model": MODEL,
        "exceptionsEnabled": app.state.access.enabled,
        "configured": bool(os.getenv("OPENAI_API_KEY")),
        "urls": URLS,
        "history": history,
        "current": run_view(current.data) if current else None,
    }


@app.get("/api/runs/{key}", dependencies=api_security)
async def get_run(key: str, request: Request):
    if current and current.data["id"] == key:
        data = current.data
    else:
        with closing(sqlite3.connect(DB)) as db, db:
            row = db.execute("SELECT data FROM runs WHERE id=?", (key,)).fetchone()
        if not row:
            raise HTTPException(404, "Execução desconhecida.")
        data = json.loads(row[0])
    if request.state.role == "runner":
        if data.get("source") != "api":
            raise HTTPException(403, "Execução do painel.")
        if data["status"] == "approval":
            return {
                **run_view(data),
                "pending": {"expires_at": data["pending"]["expires_at"]},
            }
    return run_view(data)


@app.post("/api/runs")
async def start(body: Start, db: catalog.DB):
    return run_view(launch(body, db))


@app.post(
    "/api/execute/{site_slug}/{action_slug}", status_code=202, dependencies=api_security
)
async def execute(
    site_slug: str, action_slug: str, body: Execute, db: catalog.DB, request: Request
):
    if request.state.role != "runner":
        raise HTTPException(403, "Chave de execução necessária.")
    entry = catalog.resolve(site_slug, action_slug, db)
    action = entry["action"]
    data = launch(
        Start(
            action_id=action["id"],
            url=entry["site"]["url"],
            goal=action["goal"],
            criterion=action["criterion"],
            **body.model_dump(),
        ),
        db,
        site_slug,
        action_slug,
    )
    return {"run_id": data["id"], "status": data["status"]}


def launch(body, db, site_slug=None, action_slug=None):
    global current, task
    if task and not task.done():
        raise HTTPException(409, "Já existe uma execução ativa.")
    if not valid_url(body.url) or not body.goal.strip():
        raise HTTPException(400, "Verifica a instrução e o endereço.")
    if not os.getenv("OPENAI_API_KEY"):
        raise HTTPException(
            503, "Configura OPENAI_API_KEY no .env e reinicia o servidor."
        )
    scope = None
    if body.action_id is not None and app.state.access.enabled:
        scope = approval_rules.Scope.bind(
            DB, db, body.action_id, body.url, body.goal, body.criterion
        )
    goal, criterion = render(body.goal, body.criterion, body.parameters)
    current = Run(goal, body.url, persist, criterion=criterion, capture=body.capture)
    current.scope = scope
    current.data.update(
        source="api" if site_slug else "panel",
        site_slug=site_slug,
        action_slug=action_slug,
    )
    current.manual = body.manual
    persist(current.data)
    site_id = None
    if (
        body.site_id
        and db.execute(
            "SELECT 1 FROM sites WHERE id=? AND url=? AND active",
            (body.site_id, body.url),
        ).fetchone()
    ):
        site_id = body.site_id
    task = asyncio.create_task(run_with_rules(current, site_id))
    return current.data


async def run_with_rules(run, site_id):
    with closing(sqlite3.connect(DB)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        run.policy = network_rules.Policy(db, run, site_id)
        network_policy.set(run.policy)
        await run.run()


@app.get("/api/runs/{key}/screenshot")
async def screenshot(key: str):
    if not current or current.data["id"] != key or not current.screenshot:
        raise HTTPException(404, "Captura indisponível.")
    return Response(
        current.screenshot,
        media_type="image/jpeg",
        headers={"Cross-Origin-Resource-Policy": "same-origin"},
    )


def require_active(key):
    if not task or task.done() or current.data["id"] != key:
        raise HTTPException(409, "Execução inativa.")


@app.post("/api/runs/{key}/cancel", dependencies=api_security)
async def cancel(key: str, request: Request):
    require_active(key)
    if request.state.role == "runner" and current.data.get("source") != "api":
        raise HTTPException(403, "Execução do painel.")
    if current.submitted:
        raise HTTPException(409, "Registo já concluído.")
    task.cancel()
    return {"ok": True}


@app.post("/api/runs/{key}/reply", dependencies=api_security)
async def reply(key: str, body: Reply, request: Request):
    if body.decision in ("approve_and_remember", "block_and_remember"):
        approval_rules.panel(request)
    require_active(key)
    role = request.state.role
    if role == "runner" and (
        current.data.get("source") != "api" or current.data["status"] != "question"
    ):
        raise HTTPException(403, "A aprovação requer a chave do responsável.")
    pending = current.data["pending"]
    if (
        not pending
        or not body.token.isascii()
        or not secrets.compare_digest(pending["token"], body.token)
        or current.reply.done()
        or time.time() >= pending["expires_at"]
    ):
        raise HTTPException(409, "Pedido expirado.")
    if current.data["status"] == "question":
        if body.decision != "answer" or not body.answer.strip():
            raise HTTPException(400, "Resposta necessária.")
        current.reply.set_result(body.answer)
    elif body.decision == "approve_and_remember":
        if not current.scope or not pending.get("exception") or not current.candidate:
            raise HTTPException(403, "Operação sem exceção disponível.")
        if not current.scope.match(current.candidate)[0]:
            raise HTTPException(
                409, "Configuração alterada. A exceção já não é válida."
            )
        current.reply.set_result(body.decision)
    elif body.decision in ("block", "block_and_remember"):
        if pending.get("mode") != "network" or not pending.get("target"):
            raise HTTPException(400, "Apenas pedidos de rede podem ser bloqueados.")
        if body.decision == "block_and_remember":
            current.policy.remember(pending["target"], body.extent, body.scope)
        current.reply.set_result("block")
    elif body.decision in ("approve", "reject"):
        current.reply.set_result(body.decision)
    else:
        raise HTTPException(400, "Decisão inválida.")
    current.data.setdefault("decisions", []).append(
        {
            "decision": body.decision,
            "channel": "panel" if role == "panel" else "api",
            "time": int(time.time()),
            "step": current.data["step"],
        }
    )
    persist(current.data)
    return {"ok": True}


@app.websocket("/ws")
async def stream(ws: WebSocket):
    if ws.headers.get("origin") != ORIGIN or not app.state.access.panel(ws):
        return await ws.close()
    language.set(preferred_language(ws))
    await ws.accept()
    queue = asyncio.Queue()
    listeners.add(queue)

    async def watch_disconnect():
        while (await ws.receive())["type"] != "websocket.disconnect":
            pass
        queue.put_nowait(None)

    monitor = asyncio.create_task(watch_disconnect())
    try:
        while app.state.access.panel(ws):
            await ws.send_json(await runs())
            try:
                if await asyncio.wait_for(queue.get(), 10) is None:
                    return
            except TimeoutError:
                pass
    except (OSError, RuntimeError, WebSocketDisconnect):
        pass
    finally:
        listeners.remove(queue)
        monitor.cancel()
        await asyncio.gather(monitor, return_exceptions=True)


app.mount("/", StaticFiles(directory="dist", html=True, check_dir=False))
