import os
import sqlite3

import pytest
from fastapi.testclient import TestClient
from playwright.async_api import async_playwright, expect

import server
from test_lpa import GOAL, URL, portuguese_page, web


def test_catalog(tmp_path, monkeypatch):
    db = str(tmp_path / "existing.sqlite")
    monkeypatch.setattr(server, "DB", db)
    monkeypatch.setattr(server, "task", None)
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE runs(id TEXT PRIMARY KEY,data TEXT)")
        conn.execute("""INSERT INTO runs VALUES('old','{"status":"done"}')""")
    headers = {"origin": server.ORIGIN}
    site = {"name": "Açores & São João", "url": "https://example.org"}
    with TestClient(server.app, headers=headers) as c:
        assert (
            c.post("/api/sites", json=dict(site, url="javascript:alert(1)")).status_code
            == 422
        )
        first = c.post("/api/sites", json=site).json()
        assert first["slug"] == "acores-sao-joao"
        assert c.post("/api/sites", json=site).status_code == 409
        assert (
            c.put("/api/sites/1", json=dict(site, name="Outro nome")).json()["slug"]
            == first["slug"]
        )
        assert c.get("/api/sites/1").json()["created_at"] == first["created_at"]
        assert (
            c.post("/api/sites", json=dict(site, slug="Outro Sitío")).json()["slug"]
            == "outro-sitio"
        )
        action = {"site_id": 1, "name": "Pedir Proposta", "goal": "Abrir formulário"}
        assert c.post("/api/actions", json=action).status_code == 201
        assert c.post("/api/actions", json=action).status_code == 409
        assert c.post("/api/actions", json=dict(action, site_id=2)).status_code == 201
        assert c.post("/api/actions", json=dict(action, site_id=99)).status_code == 422
        assert len(c.get("/api/actions?site_id=1").json()) == 1
        assert c.delete("/api/sites/1").status_code == 409
        assert (
            c.delete(
                "/api/actions/1", headers={"origin": "https://example.org"}
            ).status_code
            == 403
        )
    with TestClient(server.app, headers=headers) as c:
        assert c.get("/api/runs/old").json()["status"] == "done"
        link = "/api/catalog/acores-sao-joao/pedir-proposta"
        assert c.get(link).json()["action"]["criterion"] is None
        assert (
            c.put("/api/actions/1", json=dict(action, active=False)).status_code == 200
        )
        assert c.get(link).status_code == 404
        assert (
            c.put("/api/actions/1", json=dict(action, criterion="Feito")).status_code
            == 200
        )
        assert c.get(link).json()["action"]["criterion"] == "Feito"
        assert c.put("/api/sites/1", json=dict(site, active=False)).status_code == 200
        assert c.get(link).status_code == 404
        assert c.delete("/api/actions/1").status_code == 204
        assert c.get("/api/actions/1").status_code == 404
        assert c.delete("/api/sites/1").status_code == 204
        assert len(c.get("/api/sites").json()) == 1


@pytest.mark.usefixtures("offline_validator")
async def test_catalog_panel(tmp_path, monkeypatch):
    async with web(tmp_path, monkeypatch), async_playwright() as pw:
        browser = await pw.chromium.launch(channel=os.getenv("LPA_CHANNEL") or None)
        page = await portuguese_page(
            browser, permissions=["clipboard-read", "clipboard-write"]
        )
        page.set_default_timeout(10000)
        await page.goto(server.ORIGIN)

        def button(name):
            return page.get_by_role("button", name=name, exact=True)

        await button("Sites").click()
        for name, url in [("Demonstração", URL), ("OPERADOR", "https://operador.pt/")]:
            await button("Novo site").click()
            await page.locator("#name").fill(name)
            await page.locator("#initial").fill(url)
            await button("Guardar").click()
            await page.get_by_text(name, exact=True).wait_for()
        await page.get_by_placeholder("Pesquisar por nome ou slug").fill("demo")
        await expect(page.locator("article")).to_have_count(1)
        await button("Editar").click()
        await page.locator("#name").fill("Demo")
        await expect(page.locator("#slug")).to_have_value("demonstracao")
        await button("Guardar").click()
        await page.get_by_text("Demo", exact=True).wait_for()
        await button("Ações").click()
        await button("Nova ação").click()
        await page.locator("#parent").select_option(label="Demo")
        await page.locator("#name").fill("Criar cliente")
        await page.locator("#instructions").fill(GOAL)
        await button("Guardar").click()
        await button("Copiar link").click()
        link = await page.evaluate("navigator.clipboard.readText()")
        assert link == server.ORIGIN + "/executar/demonstracao/criar-cliente"
        await button("Painel").click()
        await page.locator("#site").select_option(label="Demo")
        await page.locator("#action").select_option(label="Criar cliente")
        await expect(page.locator("#goal")).to_have_value(GOAL)
        await page.locator("#goal").fill("Alteração temporária")
        await page.locator("#site").select_option(label="OPERADOR")
        await expect(page.locator("#action option")).to_have_count(1)
        await expect(page.locator("#goal")).to_have_value("")
        await page.goto(link)
        await expect(page.locator("#goal")).to_have_value(GOAL)
        assert server.current is None
        await button("Executar tarefa").click()
        await button("Aprovar envio").wait_for()
        assert server.current.data["criterionSource"] == "inferred"
        await button("Aprovar envio").click()
        await page.get_by_text("Concluída", exact=True).wait_for()
        await button("Ações").click()
        await button("Editar").click()
        await page.get_by_label("Ativo", exact=True).uncheck()
        await button("Guardar").click()
        await page.get_by_text("Inativo", exact=True).wait_for()
        await page.goto(link)
        await expect(page.get_by_role("alert")).to_contain_text("inativo")
        await expect(button("Executar tarefa")).to_be_disabled()
        await button("Ações").click()
        page.on("dialog", lambda d: d.accept())
        await button("Eliminar Criar cliente").click()
        await expect(page.locator("article")).to_have_count(0)
        await browser.close()


async def test_operador_catalog_link(tmp_path, monkeypatch):
    async with web(tmp_path, monkeypatch), async_playwright() as pw:
        browser = await pw.chromium.launch(channel=os.getenv("LPA_CHANNEL") or None)
        page = await portuguese_page(browser, viewport={"width": 390, "height": 844})
        headers = {"origin": server.ORIGIN}
        site = {"name": "OPERADOR", "url": "https://operador.pt/"}
        sites = server.ORIGIN + "/api/sites"
        result = await page.request.post(sites, headers=headers, data=site)
        site_id = (await result.json())["id"]
        goal = (
            "Abrir a proposta de alarme de apartamento, sem preencher nem enviar dados."
        )
        criterion = (
            "Formulário aberto com telefone vazio e botão «Liguem-me grátis» visível."
        )
        body = {
            "site_id": site_id,
            "name": "Pedir proposta alarme",
            "goal": goal,
            "criterion": criterion,
        }
        response = await page.request.post(
            server.ORIGIN + "/api/actions", headers=headers, data=body
        )
        assert response.status == 201
        await page.goto(server.ORIGIN + "/executar/operador/pedir-proposta-alarme")
        await expect(page.locator("#criterion")).to_have_value(criterion)
        await expect(page.locator("#url")).to_have_value(site["url"])
        await expect(page.locator("#goal")).to_have_value(goal)
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert server.current is None
        response = await page.request.put(
            f"{sites}/{site_id}", headers=headers, data=dict(site, active=False)
        )
        assert response.ok
        await page.get_by_text("Executar tarefa", exact=True).click()
        await expect(page.get_by_role("alert")).to_contain_text("inativo")
        assert server.current is None
        await browser.close()
