import sqlite3
from contextlib import closing
from types import SimpleNamespace

import httpx
import pytest
from playwright.async_api import async_playwright, expect

import network_rules as rules
import server
from approval_rules import Scope
from test_exceptions import req
from test_integration import HUMAN, KEY, RUNNER, seed
from test_lpa import portuguese_page, web

ROOT = "/api/block-rules"
LOG = "/api/observed-requests"


@pytest.fixture(autouse=True)
def access(monkeypatch):
    monkeypatch.setenv("LPA_API_KEY", RUNNER)
    monkeypatch.setenv("LPA_APPROVAL_KEY", HUMAN)


async def test_rules(tmp_path, monkeypatch):
    async with (
        web(tmp_path, monkeypatch),
        httpx.AsyncClient(
            base_url=server.ORIGIN, trust_env=False, headers={"origin": server.ORIGIN}
        ) as c,
    ):
        body = await seed(c)
        assert (await c.get(ROOT, headers=KEY)).status_code == 403
        await c.post("/session", headers={"X-Panel-Key": HUMAN}, json={})
        original = (await c.get(ROOT)).json()
        google = next(r for r in original if r["domain"] == "www.google-analytics.com")
        path = ROOT + "/" + str(google["id"])
        with closing(sqlite3.connect(server.DB)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            definition = Scope.read(db, 1)
            scope = Scope(server.DB, 1, definition, set())
            policy = rules.Policy(db, SimpleNamespace(scope=scope, data={}))
            tracker = req(url="https://www.google-analytics.com/g/collect")
            assert policy.blocked(tracker)
            assert (await c.patch(path, json={"active": False})).status_code == 200
            assert not policy.blocked(tracker)
            rules.initialize(db)
            db.commit()
            assert not (await c.get(path)).json()["active"]
            assert (await c.post(path + "/restore", json={})).json()["active"]
            assert policy.blocked(tracker)
            assert (await c.delete(path)).status_code == 409
            data = {
                "name": "Métricas",
                "domain": "https://EXAMPLE.pt/metrics?abc=secret#frag",
                "method": "POST",
                "subdomains": True,
                "action_id": 1,
            }
            result = (await c.post(ROOT, json=data)).json()
            assert result["path"] == "/metrics" and result["domain"] == "example.pt"
            assert (await c.post(ROOT, json=data)).status_code == 409
            url = "https://sub.example.pt/metrics"
            assert (
                await c.post(
                    ROOT + "/preview", json={"rule": data, "url": url, "action_id": 1}
                )
            ).json()["matches"]
            assert policy.blocked(req(url=url))
            assert not policy.blocked(req(url=url + "/next"))
            assert not policy.blocked(req(url=url, method="PUT"))
            key = ROOT + "/" + str(result["id"])
            assert (
                await c.put(key, json={**data, "match": "prefix"})
            ).status_code == 200
            assert policy.blocked(req(url=url + "/users/900000000?token=private"))
            log = await c.get(LOG)
            assert "900000000" not in log.text and "private" not in log.text
            row = log.json()["items"][0]
            assert row["path"] is None and row["eligible"]
            approve = LOG + "/" + str(row["id"]) + "/approve"
            assert (await c.post(approve, json={})).status_code == 200
            approved = (await c.get("/api/approval-exceptions")).json()
            assert len(approved) == 1
            batch = "/api/approval-exceptions/batch"
            assert (
                await c.post(
                    batch, json={"ids": [approved[0]["id"]], "action": "Desativar"}
                )
            ).status_code == 200
            assert not (await c.get("/api/approval-exceptions")).json()[0]["active"]
            assert (await c.post(approve, json={})).status_code == 200
            assert policy.blocked(req(url=url))
            assert (await c.delete(key)).status_code == 204
            assert not policy.blocked(req(url=url))
            assert (
                await c.put("/api/actions/1", json={**body, "goal": "Nova intenção"})
            ).status_code == 200
            assert (await c.post(approve, json={})).status_code == 409
            assert not (await c.get("/api/approval-exceptions")).json()
            db.execute("UPDATE observed_requests SET seen=0")
            db.commit()
            assert not (await c.get(LOG)).json()["items"]


async def test_panel_rules(tmp_path, monkeypatch):
    async with web(tmp_path, monkeypatch), async_playwright() as pw:
        browser = await pw.chromium.launch()
        page = await portuguese_page(browser)
        page.set_default_timeout(8000)
        await page.goto(server.ORIGIN)
        await page.get_by_label("Chave de aprovação", exact=True).fill(HUMAN)

        def button(name):
            return page.get_by_role("button", name=name, exact=True)

        await button("Entrar").click()
        await button("Regras").click()
        await button("+ Novo bloqueio").click()
        await page.get_by_label("Nome", exact=True).fill("Métricas")
        await page.get_by_label("Domínio ou URL").fill(
            "https://example.pt/events?token=abc"
        )
        await expect(page.get_by_label("Caminho opcional")).to_have_value("/events")
        await button("Guardar regra").click()
        await page.get_by_label("Pesquisar domínio").fill("example.pt")
        await expect(page.locator(".rule-center article")).to_have_count(1)
        await button("Desativar").click()
        await expect(button("Ativar")).to_be_visible()
        await button("Pedidos observados").click()
        await expect(page.get_by_text("Sem registos para apresentar.")).to_be_visible()
        await browser.close()
