import asyncio
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from playwright.async_api import async_playwright, expect

import approval_rules as rules
import catalog
import server
from network_rules import defaults
from test_integration import APPROVER, HUMAN, KEY, PATH, RUNNER, seed, wait_status
from test_lpa import EMAIL, portuguese_page, web
from webguard import Network, Stop

ROOT = "/api/approval-exceptions"
BASE = "https://operador.pt"
START = "/api/execute/operador/pedido"
BUTTON = "Aprovar e adicionar exceção"


def req(
    body=b'{"phone":"900000000"}',
    url=BASE + "/form?source=email",
    mime="application/json",
    method="POST",
):
    return SimpleNamespace(
        post_data_buffer=body, url=url, method=method, headers={"content-type": mime}
    )


def test_signatures():
    op = rules.network_operation(req())
    assert op["origin"] == BASE and op["field_names"] == ["phone"]
    assert op == rules.network_operation(
        req(b'{"phone":"900000001"}', BASE + ":443/outro?source=other#top")
    )
    assert all(
        x not in json.dumps(op) for x in ("/form", "source", "email", "900000000")
    )
    for other in (
        req(url="http://operador.pt/form"),
        req(url=BASE + ":9443/form"),
        req(url="https://api.operador.pt"),
        req(method="PATCH"),
        req(b'{"email":"x"}'),
        req(b"phone=a", mime="application/x-www-form-urlencoded"),
    ):
        assert rules.network_operation(other) and rules.network_operation(other) != op
    for other in (
        req(b"", BASE),
        req(b"{}"),
        req(b"bad"),
        req(b'{"x":1,"x":2}'),
        req(b'"text"'),
        req(mime="application/octet-stream"),
        req(b"a=%ZZ", mime="application/x-www-form-urlencoded"),
        req(b"x" * 32001),
    ):
        assert rules.network_operation(other) is None
    data = {f"field{i}": i for i in range(60)}
    before = rules.network_operation(req(json.dumps(data).encode()))
    data["extra"] = 123
    assert len(before["field_names"]) == 60 and before != rules.network_operation(
        req(json.dumps(data).encode())
    )
    assert (
        rules.normalized_origin("HTTP://Example.org:80/a?x=3") == "http://example.org"
    )
    assert rules.form_operation(
        BASE, {"label": "Guardar"}, ["nome"]
    ) != rules.form_operation(BASE, {"label": "Apagar"}, ["nome"])


def test_lifecycle(tmp_path):
    path = tmp_path / "rules.sqlite"
    op = rules.network_operation(req())
    site = catalog.Site(name="OPERADOR", url=BASE)
    action = catalog.Action(
        name="Pedido", site_id=1, goal="Preencher", criterion="Feito"
    )
    with sqlite3.connect(path) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        catalog.initialize(db)
        rules.initialize(db)
        catalog.save(db, site)
        catalog.save(db, action)
        catalog.save(db, action.model_copy(update={"name": "Outra"}))

        def scope(key=1):
            return rules.Scope.bind(path, db, key, BASE, action.goal, action.criterion)

        assert rules.Scope.bind(path, db, 1, BASE, "Alterado", "Feito") is None
        assert rules.Scope.bind(path, db, 1, BASE, "Preencher", "Outro") is None
        assert (
            rules.Scope.bind(path, db, 1, BASE + "/alt", "Preencher", "Feito") is None
        )
        first = scope()
        key = first.remember(op)
        assert key == first.remember(op)
        assert first.match(op) == (True, None)
        assert scope(2).match(op) == (True, None)
        catalog.save(db, action.model_copy(update={"name": "A", "slug": "novo"}), 1)
        catalog.save(db, site.model_copy(update={"name": "B", "slug": "nova"}), 1)
        assert scope().match(op) == (True, key)
        for update in ({"goal": "Novo"}, {"criterion": "Outro"}):
            current = scope()
            current.remember(op)
            catalog.save(db, action.model_copy(update=update), 1)
            assert current.match(op) == (False, None)
            assert current.remember(op) is None
            catalog.save(db, action, 1)
            assert scope().match(op) == (True, None)
        scope().remember(op)
        catalog.save(db, site.model_copy(update={"url": BASE + "/novo"}), 1)
        assert not db.execute("SELECT id FROM approval_exceptions").fetchall()
        catalog.save(db, site, 1)
        scope().remember(op)
        catalog.save(db, site.model_copy(update={"name": "Outro"}))
        catalog.save(db, action.model_copy(update={"site_id": 2}), 1)
        assert not db.execute("SELECT id FROM approval_exceptions").fetchall()
        catalog.save(db, action, 1)
        scope().remember(op)
        catalog.remove(db, "actions", 1)
        assert not db.execute("SELECT id FROM approval_exceptions").fetchall()


@pytest.mark.usefixtures("offline_validator")
async def test_local_contact_modal(monkeypatch, tmp_path):
    monkeypatch.setenv("LPA_API_KEY", RUNNER)
    monkeypatch.setenv("LPA_APPROVAL_KEY", HUMAN)
    calls = []
    destination = "/contacto"
    extra = ""

    async def serve(reader, writer):
        head = (await reader.readuntil(b"\r\n\r\n")).decode()
        method, path, _ = head.split(" ", 2)
        size = next(
            (
                int(s.split(":")[1])
                for s in head.splitlines()
                if s.lower().startswith("content-length:")
            ),
            0,
        )
        body = await reader.readexactly(size)
        if method == "POST":
            calls.append((path, body))
            html = "<h1>Guardado</h1>"
        else:
            html = f"""<dialog open><form method="post" action="{destination}">
            <input type="tel" placeholder="Telefone" name="telefone">{extra}
            <button>Liguem-me grátis</button></form></dialog>"""
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nConnection: close\r\n\r\n"
            + html.encode()
        )
        await writer.drain()
        writer.close()

    async def model(payload):
        fields = {f["label"]: f for f in payload["page"]["fields"]}
        if not fields["Telefone"]["value"]:
            return "fill", {
                "id": fields["Telefone"]["id"],
                "value": payload["goal"].split()[-1],
            }
        return "click", {"id": fields["Liguem-me grátis"]["id"]}

    async with (
        await asyncio.start_server(serve, "127.0.0.1", 0) as listener,
        web(tmp_path, monkeypatch, model),
        async_playwright() as pw,
        httpx.AsyncClient(base_url=server.ORIGIN, trust_env=False) as c,
    ):
        url = f"http://127.0.0.1:{listener.sockets[0].getsockname()[1]}"
        origin = {"origin": server.ORIGIN}
        await c.post("/session", headers={**origin, "X-Panel-Key": HUMAN}, json={})
        await c.post(
            "/api/sites", headers=origin, json={"name": "OPERADOR", "url": url}
        )
        await c.post(
            "/api/actions",
            headers=origin,
            json={
                "site_id": 1,
                "name": "Pedido",
                "goal": "Enviar {{telefone}}",
                "criterion": "Guardado",
            },
        )
        browser = await pw.chromium.launch()
        page = await portuguese_page(browser)
        page.set_default_timeout(15000)
        await page.goto(server.ORIGIN + "/executar/operador/pedido")
        await page.get_by_label("Chave de aprovação", exact=True).fill(HUMAN)

        def button(name):
            return page.get_by_role("button", name=name, exact=True)

        await button("Entrar").click()
        await page.get_by_label("telefone", exact=True).wait_for()

        async def launch(phone):
            res = await c.post(
                START, headers=KEY, json={"parameters": {"telefone": phone}}
            )
            assert res.status_code == 202, res.text
            return "/api/runs/" + res.json()["run_id"]

        first = await launch("900000001")
        pending = (await wait_status(c, first, "approval"))["pending"]
        assert pending["exception"]["origin"] == url
        assert not calls
        for key in (KEY, APPROVER):
            assert (await c.get(ROOT, headers=key)).status_code == 403
            assert (
                await c.post(
                    first + "/reply",
                    headers=key,
                    json={
                        "token": pending["token"],
                        "decision": "approve_and_remember",
                    },
                )
            ).status_code == 403
        await button("Aprovar uma vez").click()
        await wait_status(c, first, "done")
        assert (await c.get(ROOT)).json() == []
        second = await launch("900000002")
        await button(BUTTON).click()
        await wait_status(c, second, "done")
        rows = (await c.get(ROOT + "?active=true&action_id=1&q=operador")).json()
        assert (
            len(rows) == 1
            and rows[0]["usage_count"] == 0
            and rows[0]["field_names"] == ["telefone"]
        )
        endpoint = ROOT + "/" + str(rows[0]["id"])
        destination = "/outra-rota"
        third = await launch("900000003")
        result = await wait_status(c, third, "done")
        assert [x["decision"] for x in result["decisions"]] == ["automatic"]
        assert calls[-1] == (destination, b"telefone=900000003")
        await page.get_by_label("telefone", exact=True).fill("900000004")
        async with page.expect_response(server.ORIGIN + "/api/runs") as started:
            await button("Executar tarefa").click()
        assert (await started.value).status == 200
        run = server.current.data
        assert run["source"] == "panel"
        await wait_status(c, "/api/runs/" + run["id"], "done")
        await expect(page.get_by_text("Concluída", exact=True)).to_be_visible(
            timeout=18000
        )
        await expect(
            page.get_by_text("Aprovação automática", exact=False)
        ).to_be_visible()
        assert calls[-1] == (destination, b"telefone=900000004")
        row = (await c.get(endpoint)).json()
        assert row["usage_count"] == 2 and row["last_used_at"]
        extra = '<input name="email">'
        fourth = await launch("900000005")
        await wait_status(c, fourth, "approval")
        await (
            page.locator("section.attention")
            .get_by_text("Interromper execução", exact=True)
            .click()
        )
        await wait_status(c, fourth, "rejected")
        extra = ""
        await button("Regras").click()
        await button("Aprovações automáticas").click()
        await button("Desativar").click()
        await button("Reativar").wait_for()
        fifth = await launch("900000006")
        await wait_status(c, fifth, "approval")
        await button("Voltar ao painel").click()
        await (
            page.locator("section.attention")
            .get_by_text("Interromper execução", exact=True)
            .click()
        )
        await wait_status(c, fifth, "rejected")
        assert len(calls) == 4
        await button("Regras").click()
        await button("Aprovações automáticas").click()
        await button("Reativar").click()
        await button("Desativar").wait_for()
        page.on("dialog", lambda dialog: dialog.accept())
        await button("Eliminar exceção 1").click()
        await expect(page.locator(".rules article")).to_have_count(0)
        assert (await c.get(endpoint)).status_code == 404
        await browser.close()


async def test_request_cannot_change_after_approval():
    network = Network()
    route = AsyncMock()
    route.request = req()
    network.queue.put_nowait(route)
    committed = []

    async def approve(*args, **kwargs):
        route.request.post_data_buffer = b'{"phone":"900000002"}'
        return lambda: committed.append(True)

    with pytest.raises(Stop, match="invalidada"):
        await network.drain(approve)
    route.abort.assert_awaited_once()
    route.continue_.assert_not_awaited()
    assert not committed


@pytest.mark.usefixtures("offline_validator")
async def test_interface_restart_and_edited_draft(tmp_path, monkeypatch):
    monkeypatch.setenv("LPA_API_KEY", RUNNER)
    monkeypatch.setenv("LPA_APPROVAL_KEY", HUMAN)
    params = {"parameters": {"email": EMAIL}, "capture": False}
    async with (
        web(tmp_path, monkeypatch),
        httpx.AsyncClient(base_url=server.ORIGIN, trust_env=False) as c,
    ):
        body = await seed(c)
        origin = {"origin": server.ORIGIN}
        await c.post("/session", headers={**origin, "X-Panel-Key": HUMAN}, json={})
        response = await c.post(PATH, headers=KEY, json=params)
        path = "/api/runs/" + response.json()["run_id"]
        pending = (await wait_status(c, path, "approval"))["pending"]
        assert pending["exception"]["button"] == "Register customer"
        assert "Email" in pending["exception"]["field_names"]
        reply = {"token": pending["token"], "decision": "approve_and_remember"}
        assert (
            await c.post(
                path + "/reply", headers=origin, json={**reply, "origin": BASE}
            )
        ).status_code == 422
        assert (
            await c.post(path + "/reply", headers=origin, json=reply)
        ).status_code == 200
        await wait_status(c, path, "done")
    async with (
        web(tmp_path, monkeypatch),
        httpx.AsyncClient(base_url=server.ORIGIN, trust_env=False) as c,
    ):
        response = await c.post(PATH, headers=KEY, json=params)
        path = "/api/runs/" + response.json()["run_id"]
        run = await wait_status(c, path, "done")
        assert run["decisions"][0]["decision"] == "automatic"
        origin = {"origin": server.ORIGIN}
        await c.post("/session", headers={**origin, "X-Panel-Key": HUMAN}, json={})
        site = (await c.get("/api/sites/1")).json()
        for overrides in ({}, {"action_id": 1, "goal": body["goal"] + " Agora"}):
            draft = {
                **params,
                "url": site["url"],
                "goal": body["goal"],
                "criterion": body["criterion"],
                **overrides,
            }
            res = await c.post("/api/runs", headers=origin, json=draft)
            path = "/api/runs/" + res.json()["id"]
            pending = (await wait_status(c, path, "approval"))["pending"]
            assert "exception" not in pending
            reply = {"decision": "approve_and_remember", "token": pending["token"]}
            assert (
                await c.post(path + "/reply", headers=origin, json=reply)
            ).status_code == 403
            reply["decision"] = "reject"
            assert (
                await c.post(path + "/reply", headers=origin, json=reply)
            ).status_code == 200
            await wait_status(c, path, "rejected")


def test_query_only_operation():
    address = BASE + "/collect?cdb=AQIT&asc=G"
    operation = rules.network_operation(req(None, address, ""))
    assert operation["field_names"] == ["asc", "cdb"]
    assert operation["origin"] == BASE and "AQIT" not in json.dumps(operation)
    assert (
        rules.network_operation(req(b"", BASE + "/other?asc=K&cdb=B", "")) == operation
    )
    assert rules.network_operation(req(b"", address + "&new=1", "")) != operation
    assert rules.network_operation(req(b"", address, "text/plain")) != operation
    assert (
        rules.network_operation(req(b"", address, "application/octet-stream")) is None
    )
    assert rules.network_operation(req(b"", address + "&missing", "")) is None
    assert rules.network_operation(req(b"opaque", address, "text/plain")) is None
    for headers in ({"content-length": "123"}, {"transfer-encoding": "chunked"}):
        incomplete = req(None, address, "")
        incomplete.headers.update(headers)
        assert rules.network_operation(incomplete) is None


TRACKERS = [
    "https://bat.bing.com/action/0",
    "https://px.ads.linkedin.com/wa/?medium=fetch&fmt=g",
    "https://bf38790fod.bf.dynatrace.com/bf",
    "https://nostechnology.germany-2.evergage.com/pr",
    "https://n2n5o3nlb661.cloud.run/events",
    "https://bzr.openai.com/v1/sdk/events?st=oaiq-web",
    "https://adobedc.demdex.net/ee/v1/privacy/set-consent?configId=test",
    "https://e1-0850197d5e074be58352ddc860645af6.ecs.us-east-1.on.aws/events?cee=no",
    "https://analytics-ipv6.tiktokw.us/ipv6/enrich_ipv6",
    "https://analytics.tiktokw.us/api/v2/pixel",
    "https://analytics.tiktok.com/api/v2/pixel",
    "https://ad.doubleclick.net/activity/",
    "https://region1.analytics.google.com/g/collect",
    "https://www.facebook.com/tr/",
    *(
        f"https://{rule.domain}/collect"
        for rule in defaults.values()
        if rule.domain.startswith("tr.cdp.")
    ),
]


@pytest.mark.usefixtures("offline_validator")
async def test_alarm_query_button(tmp_path, monkeypatch):
    """Run the slug API with a real panel and intercept every browser request locally."""
    import os

    from playwright.async_api import Route

    monkeypatch.setenv("LPA_API_KEY", RUNNER)
    monkeypatch.setenv("LPA_APPROVAL_KEY", HUMAN)
    use_saved = os.getenv("LPA_TEST_SAVED_ALARM") == "1"
    site = {"slug": "operador", "name": "OPERADOR", "url": "https://operador.pt"}
    action = {
        "slug": "pedido-de-alarme",
        "name": "Pedido de Alarme",
        "site_id": 1,
        "goal": "Abre o pedido para {{tipo_imovel}} e preenche {{telefone}} sem submeter.",
        "criterion": "Formulário aberto com {{telefone}}.",
    }
    if use_saved:
        with sqlite3.connect("file:lpa.sqlite?mode=ro", uri=True) as db:
            slug = os.getenv("LPA_TEST_SITE_SLUG")
            rows = db.execute(
                """SELECT a.goal,a.criterion FROM sites s JOIN actions a ON s.id=a.site_id
                WHERE (:site IS NULL OR s.slug=:site) AND a.slug=:action AND s.active AND a.active""",
                {"site": slug, "action": action["slug"]},
            ).fetchall()
            assert len(rows) == 1, (
                "Indica LPA_TEST_SITE_SLUG para identificar uma ação ativa."
            )
            action["goal"], action["criterion"] = rows[0]

    original = Network.route
    sent = []
    trackers = TRACKERS
    unknown = "https://tracker.example.org/metrics"
    blocked = []
    original_abort = Route.abort

    async def record_abort(self, *args, **kwargs):
        if self.request.url in trackers:
            blocked.append(self.request.url)
        await original_abort(self, *args, **kwargs)

    async def block(self, **kwargs):
        sent.append(self.request.method)
        await self.abort()

    async def simulate(self, route):
        r = route.request
        if r.resource_type == "document" and r.method == "GET":
            await route.fulfill(
                content_type="text/html",
                body="""<h1>Simulação local</h1>
             <script>const urls="""
                + json.dumps(trackers)
                + """;
             Promise.all(urls.map(url=>fetch(url,{method:'POST',mode:'no-cors'}).catch(()=>{})))
             .then(()=>fetch('https://once.example.org/log',{method:'POST',mode:'no-cors',body:'opaque'}).catch(()=>{}))
             .then(()=>Promise.all([1,2].map(n=>fetch('https://tracker.example.org/metrics?id='+n,{method:'POST',mode:'no-cors',body:'opaque'}).catch(()=>{}))))
             .then(()=>fetch('/simulacao-local?cdb=AQIT&asc=G',{method:'POST'}).catch(()=>{}));</script>""",
            )
        elif r.method == "POST":
            await original(self, route)
        else:
            await route.abort()

    async def no_model(payload):
        raise AssertionError("Unexpected action before approval")

    monkeypatch.setattr(Network, "route", simulate)
    monkeypatch.setattr(Route, "continue_", block)
    monkeypatch.setattr(Route, "abort", record_abort)
    async with (
        web(tmp_path, monkeypatch, no_model),
        async_playwright() as pw,
        httpx.AsyncClient(base_url=server.ORIGIN, trust_env=False) as c,
    ):
        origin = {"origin": server.ORIGIN}
        assert (
            await c.post("/session", headers={**origin, "X-Panel-Key": HUMAN}, json={})
        ).status_code == 200
        assert (
            await c.post("/api/sites", headers=origin, json=site)
        ).status_code == 201
        assert (
            await c.post("/api/actions", headers=origin, json=action)
        ).status_code == 201
        browser = await pw.chromium.launch()
        page = await portuguese_page(browser, viewport={"width": 1440, "height": 1080})
        await page.goto(server.ORIGIN)
        await page.get_by_label("Chave de aprovação", exact=True).fill(HUMAN)
        await page.get_by_role("button", name="Entrar").click()
        await page.get_by_text("Ligado", exact=True).wait_for()
        result = await c.post(
            "/api/execute/operador/pedido-de-alarme",
            headers=KEY,
            json={
                "parameters": {"tipo_imovel": "apartamento", "telefone": "900000000"},
                "capture": False,
            },
        )
        assert result.status_code == 202
        path = "/api/runs/" + result.json()["run_id"]
        try:
            run = await wait_status(c, path, "approval")
            assert run["pending"]["target"]["domain"] == "once.example.org"
            await page.get_by_role(
                "button", name="Bloquear e continuar", exact=True
            ).click()
            await expect(
                page.get_by_text("POST · tracker.example.org", exact=True)
            ).to_be_visible(timeout=12000)
            run = await wait_status(c, path, "approval")
            assert run["pending"]["target"]["domain"] == "tracker.example.org"
            assert "exception" not in run["pending"]
            denied = await c.post(
                path + "/reply",
                headers=APPROVER,
                json={
                    "decision": "block_and_remember",
                    "token": run["pending"]["token"],
                },
            )
            assert denied.status_code == 403
            await page.get_by_role("button", name="Bloquear sempre e continuar").click()
            await page.get_by_role(
                "button", name="Confirmar bloqueio e continuar"
            ).click()
            await expect(
                page.get_by_role("button", name=BUTTON, exact=True)
            ).to_be_visible(timeout=12000)
            run = await wait_status(c, path, "approval")
            log = (await c.get("/api/observed-requests")).json()
            assert log["counts"]["blocked"] == len(set(trackers)) + 3
            assert any(
                r["origin"] + "/metrics" == unknown and r["occurrences"] == 2
                for r in log["items"]
            )
            assert run["step"] == 0 and run["action_slug"] == "pedido-de-alarme"
            assert run["pending"]["exception"]["field_names"] == ["asc", "cdb"]
            button = page.get_by_role("button", name=BUTTON, exact=True)
            await expect(button).to_be_visible()
            await expect(button).to_be_enabled()
            if use_saved:
                await page.locator("section.attention").screenshot(
                    path=".cache/pedido-de-alarme-aprovacao.png"
                )
        finally:
            await c.post(path + "/cancel", headers=KEY, json={})
            await browser.close()
        await wait_status(c, path, "cancelled")
        assert sent == [] and (await c.get(ROOT)).json() == []
        assert set(blocked) == set(trackers)


@pytest.mark.parametrize(
    "url",
    TRACKERS,
)
@pytest.mark.parametrize("method", ["POST", "GET"])
async def test_tracking_blocked_before_approval(url, method):
    from unittest.mock import AsyncMock

    route = AsyncMock()
    route.request.url = url
    route.request.method = method
    guard = Network()
    guard.manual = True
    await guard.route(route)
    route.abort.assert_awaited_once_with("blockedbyclient")
    route.continue_.assert_not_awaited()
    assert not guard.ready.is_set()


@pytest.mark.parametrize(
    "url",
    [
        "https://operador.pt/api/proposta",
        "https://api.openai.com/v1/responses",
        "https://www.linkedin.com/login",
        "https://other.ecs.us-east-1.on.aws/events",
        "https://other.cloud.run/events",
        "https://n2n5o3nlb661.cloud.run/api/proposta",
        "https://bf38790fod.bf.dynatrace.com/api/proposta",
        "https://nostechnology.germany-2.evergage.com/api/proposta",
        "https://other.germany-2.evergage.com/pr",
        "https://e1-0850197d5e074be58352ddc860645af6.ecs.us-east-1.on.aws/api/proposta",
        "https://www.google.com/search?q=operador",
        "https://www.facebook.com/login/",
        "https://bat.bing.com.example.org/action/0",
        "https://www.tiktok.com/login",
        "https://analytics-ipv6.tiktokw.us.example.org/ipv6/enrich_ipv6",
    ],
)
async def test_functional_writes_still_require_approval(url):
    from unittest.mock import AsyncMock

    route = AsyncMock()
    route.request.url = url
    route.request.method = "POST"
    route.request.post_data_buffer = b""
    guard = Network()
    await guard.route(route)
    assert guard.ready.is_set()
    route.abort.assert_not_awaited()
    route.continue_.assert_not_awaited()
    await guard.close()


async def test_grouped_rules(tmp_path, monkeypatch):
    monkeypatch.setenv("LPA_API_KEY", RUNNER)
    monkeypatch.setenv("LPA_APPROVAL_KEY", HUMAN)
    async with (
        web(tmp_path, monkeypatch),
        httpx.AsyncClient(base_url=server.ORIGIN, trust_env=False) as c,
        async_playwright() as pw,
    ):
        await seed(c)
        with sqlite3.connect(server.DB) as db:
            db.row_factory = sqlite3.Row
            row = db.execute(
                "select s.url,a.goal,a.criterion from sites s join actions a on s.id=a.site_id"
            ).fetchone()
            scope = rules.Scope.bind(server.DB, db, 1, *row)
            scope.remember(rules.network_operation(req()))
            scope.remember(rules.network_operation(req(b'{"phone":"1","email":"a"}')))
        browser = await pw.chromium.launch()
        page = await portuguese_page(browser)
        await page.goto(server.ORIGIN)
        await page.get_by_label("Chave de aprovação", exact=True).fill(HUMAN)
        await page.get_by_role("button", name="Entrar").click()
        await page.get_by_role("button", name="Regras", exact=True).click()
        await page.get_by_role(
            "button", name="Aprovações automáticas", exact=True
        ).click()
        await expect(page.locator(".exception-group")).to_have_count(1)
        await expect(page.locator(".exception-group article")).to_have_count(2)
        await expect(page.locator(".exception-group > summary")).to_contain_text(
            "2 operações"
        )
        await page.get_by_label("Pesquisar exceções").fill("email")
        await expect(page.locator(".exception-group article")).to_have_count(1)
        await page.get_by_label("Pesquisar exceções").fill("")
        await page.get_by_role("button", name="Desativar", exact=True).first.click()
        await expect(
            page.get_by_role("button", name="Reativar", exact=True)
        ).to_be_visible()
        await expect(page.locator(".exception-group")).to_have_count(1)
        assert (
            len(
                (
                    await c.post(
                        "/session",
                        headers={"origin": server.ORIGIN, "X-Panel-Key": HUMAN},
                        json={},
                    )
                ).cookies
            )
            > 0
        )
        assert len((await c.get(ROOT)).json()) == 2
        await page.screenshot(path=".cache/excecoes-agrupadas.png", full_page=True)
        await browser.close()
