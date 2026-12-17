import os

from playwright.async_api import async_playwright, expect

import server
from i18n import language, localized_prompt, run_view
from test_lpa import GOAL, web


def test_localized_snapshot():
    data = {
        "goal": "Página aberta no Chromium.",
        "events": [{"text": "Preencher texto · Cidade"}],
        "pending": {
            "mode": "network",
            "action": "Autorizar pedido POST",
            "fields": [{"label": "Cidade", "value": "Porto"}],
        },
    }
    assert language.get() == "en"
    assert "English" in localized_prompt("test")
    view = run_view(data)
    assert view["goal"] == data["goal"]
    assert view["events"][0]["text"] == "Fill in text · Cidade"
    assert view["pending"]["action"] == "Authorize request POST"
    assert view["pending"]["fields"] == data["pending"]["fields"]
    token = language.set("pt-PT")
    try:
        assert "Portuguese (Portugal)" in localized_prompt("test")
        assert run_view(data)["pending"]["action"] == "Autorizar pedido POST"
        assert data["events"][0]["text"] == "Preencher texto · Cidade"
    finally:
        language.reset(token)


async def test_language_switch(tmp_path, monkeypatch):
    monkeypatch.setenv("LPA_APPROVAL_KEY", "a" * 40)
    monkeypatch.setenv("LPA_API_KEY", "b" * 40)
    async with web(tmp_path, monkeypatch), async_playwright() as pw:
        browser = await pw.chromium.launch(channel=os.getenv("LPA_CHANNEL") or None)
        page = await browser.new_page(locale="pt-PT")
        page.set_default_timeout(8000)
        origin = server.ORIGIN
        await page.goto(origin)
        await expect(page.locator("html")).to_have_attribute("lang", "en")
        await expect(page.get_by_label("Approval key")).to_be_visible()
        await page.get_by_label("Language").select_option("pt-PT")
        await page.reload()
        await page.get_by_label("Chave de aprovação").fill("a" * 40)
        await page.get_by_role("button", name="Entrar").click()
        await expect(page.get_by_text("Ligado", exact=True)).to_be_visible()
        assert "Novo cliente" in await (await page.request.get(origin + "/demo")).text()
        for tag, expected in [
            (None, "Unknown run."),
            ("pt-PT", "Execução desconhecida."),
        ]:
            headers = {"X-API-Key": "b" * 40}
            if tag:
                headers["Accept-Language"] = tag
            res = await page.request.get(origin + "/api/runs/abc", headers=headers)
            assert (await res.json())["detail"] == expected
        await page.locator("#goal").fill("Rascunho")
        await page.get_by_label("Idioma").select_option("en")
        await expect(page.locator("#goal")).to_have_value("Rascunho")
        await expect(page.get_by_text("Connected", exact=True)).to_be_visible()
        await page.get_by_role("button", name="Rules", exact=True).click()
        await expect(page.get_by_text("Automatic approvals").first).to_be_visible()
        await page.goto(origin + "/demo")
        await expect(page.get_by_label("Full name")).to_be_visible()
        await browser.close()


async def test_switch_during_approval(tmp_path, monkeypatch, offline_validator):
    async with web(tmp_path, monkeypatch), async_playwright() as pw:
        browser = await pw.chromium.launch(channel=os.getenv("LPA_CHANNEL") or None)
        page = await browser.new_page()
        page.set_default_timeout(15000)
        await page.goto(server.ORIGIN)
        await page.locator("#goal").fill(GOAL)
        await page.get_by_role("button", name="Run task").click()
        await page.get_by_role("button", name="Approve submission").wait_for()
        before = server.current.data["pending"]["token"]
        await expect(page.locator(".activity")).to_contain_text("Waiting for approval.")
        await page.get_by_label("Language").select_option("pt-PT")
        await expect(page.locator(".activity")).to_contain_text(
            "A aguardar autorização."
        )
        assert server.current.data["pending"]["token"] == before
        await page.get_by_role("button", name="Rejeitar").click()
        await page.get_by_text("Rejeitada", exact=True).wait_for()
        await browser.close()
