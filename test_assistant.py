import json
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import OpenAIError
from playwright.async_api import async_playwright, expect
from pydantic import ValidationError

import assistant
import server
import validation
from test_lpa import portuguese_page, web

SITE = {"name": "OPERADOR", "url": "https://example.org/", "description": "Alarmes"}
DRAFT = {"site_id": 1, "name": "Pedido de alarme"}
ENDPOINT = "/api/actions/suggest"
PROPOSAL = assistant.Proposal(
    goal="Abre a proposta e preenche o telefone sem submeter.",
    criterion="O telefone está preenchido sem erros visíveis.",
)
QUESTIONS = assistant.Clarifications(
    questions=[
        assistant.Question(
            question="Quando deve parar?",
            options=["Ao abrir", "Ao preencher", "Após submeter com aprovação"],
        ),
        assistant.Question(
            question="Para que imóvel?", options=["Moradia", "Apartamento"]
        ),
    ]
)


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "DB", str(tmp_path / "assistant.sqlite"))
    monkeypatch.setattr(server, "current", None)
    monkeypatch.setattr(server, "task", None)
    with TestClient(server.app, headers={"origin": server.ORIGIN}) as c:
        assert c.post("/api/sites", json=SITE).status_code == 201
        yield c
        assert c.get("/api/actions").json() == []
        assert c.get("/api/runs").json()["current"] is None
        assert c.get("/api/runs").json()["history"] == []


def test_assistant_round_trip(client, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("OPENAI_VALIDATOR_MODEL", "validator")
    monkeypatch.setenv("OPENAI_MODEL", "base")
    monkeypatch.delenv("OPENAI_ASSISTANT_MODEL", raising=False)
    sdk = AsyncMock()
    sdk.__aenter__.return_value = sdk
    monkeypatch.setattr(validation, "AsyncOpenAI", lambda **kwargs: sdk)
    sdk.responses.parse.side_effect = [
        SimpleNamespace(status="completed", output_parsed=r, usage=None)
        for r in (
            assistant.Analysis(result=QUESTIONS),
            PROPOSAL,
            assistant.Analysis(result=PROPOSAL),
            assistant.Analysis(result=QUESTIONS),
        )
    ]
    assert client.post(ENDPOINT, json=DRAFT).json() == QUESTIONS.model_dump()
    monkeypatch.setenv("OPENAI_ASSISTANT_MODEL", "assistant")
    answers = [
        {"question": q.question, "answer": q.options[1]} for q in QUESTIONS.questions
    ]
    assert (
        client.post(ENDPOINT, json=dict(DRAFT, answers=answers)).json()
        == PROPOSAL.model_dump()
    )
    assert (
        client.post(ENDPOINT, json=dict(DRAFT, goal=PROPOSAL.goal)).json()
        == PROPOSAL.model_dump()
    )
    conflict = dict(DRAFT, goal="Só abrir", criterion="Proposta enviada")
    assert client.post(ENDPOINT, json=conflict).json() == QUESTIONS.model_dump()
    calls = [c.kwargs for c in sdk.responses.parse.await_args_list]
    assert [c["model"] for c in calls] == [
        "base",
        "assistant",
        "assistant",
        "assistant",
    ]
    assert all(not c["store"] and "tools" not in c for c in calls)
    assert json.loads(calls[0]["input"])["site"] == SITE
    assert json.loads(calls[1]["input"])["answers"] == answers
    assert calls[1]["text_format"] is assistant.Proposal
    assert json.loads(calls[-1]["input"])["criterion"] == conflict["criterion"]


def test_assistant_sdk(client, monkeypatch):
    """Exercise Responses API serialization and parsing without an external request."""
    outputs = iter(
        [
            {"result": QUESTIONS.model_dump()},
            PROPOSAL.model_dump(),
            {"result": {"goal": "Abrir", "criterion": "x" * 2001}},
            {"result": {"questions": QUESTIONS.model_dump()["questions"] * 2}},
        ]
    )

    def respond(request):
        body = json.loads(request.content)
        assert body["text"]["format"]["strict"] and not body["store"]
        return httpx.Response(
            200,
            json={
                "id": "resp_fake",
                "object": "response",
                "created_at": 1,
                "model": "mock",
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "id": "msg",
                        "role": "assistant",
                        "status": "completed",
                        "content": [
                            {
                                "type": "output_text",
                                "text": json.dumps(next(outputs)),
                                "annotations": [],
                            }
                        ],
                    }
                ],
            },
        )

    sdk = validation.AsyncOpenAI
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setattr(
        validation,
        "AsyncOpenAI",
        lambda **kw: sdk(
            **kw, http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond))
        ),
    )
    assert client.post(ENDPOINT, json=DRAFT).json() == QUESTIONS.model_dump()
    answers = [
        {"question": q.question, "answer": q.options[0]} for q in QUESTIONS.questions
    ]
    assert (
        client.post(ENDPOINT, json=dict(DRAFT, answers=answers)).json()
        == PROPOSAL.model_dump()
    )
    assert client.post(ENDPOINT, json=DRAFT).status_code == 502
    assert client.post(ENDPOINT, json=DRAFT).status_code == 502


def test_assistant_errors(client, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert client.post(ENDPOINT, json=DRAFT).status_code == 503
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    fake = AsyncMock(side_effect=OpenAIError("secret"))
    monkeypatch.setattr(assistant, "structured", fake)
    assert client.post(ENDPOINT, json=dict(DRAFT, site_id=2)).status_code == 404
    assert client.post(ENDPOINT, json=dict(DRAFT, name="  ")).status_code == 422
    assert (
        client.post(
            ENDPOINT, json=dict(DRAFT, answers=[{"question": "Q", "answer": "A"}] * 4)
        ).status_code
        == 422
    )
    assert (
        client.post(
            ENDPOINT, json=DRAFT, headers={"origin": "https://example.org"}
        ).status_code
        == 403
    )
    fake.assert_not_awaited()
    res = client.post(ENDPOINT, json=DRAFT)
    assert res.status_code == 502 and "secret" not in res.text
    for goal, criterion in [("X" * 3001, "yes"), ("yes", "X" * 2001), (" ", "yes")]:
        with pytest.raises(ValidationError):
            assistant.Proposal(goal=goal, criterion=criterion)


async def test_assistant_ui(tmp_path, monkeypatch):
    direct = assistant.Analysis(result=PROPOSAL)
    alternative = assistant.Proposal(goal="Nova redação", criterion="Novo critério")
    fake = AsyncMock(
        side_effect=[
            assistant.Analysis(result=QUESTIONS),
            PROPOSAL,
            alternative,
            direct,
            OpenAIError("secret"),
            direct,
            direct,
            direct,
        ]
    )
    monkeypatch.setattr(assistant, "structured", fake)
    async with web(tmp_path, monkeypatch), async_playwright() as pw:
        browser = await pw.chromium.launch(channel=os.getenv("LPA_CHANNEL") or None)
        page = await portuguese_page(browser)
        page.set_default_timeout(6000)
        origin = server.ORIGIN
        res = await page.request.post(
            origin + "/api/sites", headers={"origin": origin}, data=SITE
        )
        assert res.status == 201
        await page.goto(origin)

        def button(name):
            return page.get_by_role("button", name=name, exact=True)

        async def click(name):
            await button(name).click()

        await click("Ações")
        await click("Nova ação")
        trigger = button("Sugerir com IA")
        await expect(trigger).to_be_disabled()
        await page.locator("#name").fill(DRAFT["name"])
        await trigger.click()
        await expect(button("Gerar sugestões")).to_be_disabled()
        await page.get_by_label("Ao preencher", exact=True).check()
        await page.get_by_label("Resposta livre 2").fill("Estúdio")
        await click("Gerar sugestões")
        await click("Gerar novamente")
        await page.get_by_text("Nova redação", exact=True).wait_for()
        assert fake.await_args.args[1]["regenerate"]
        assert [x["answer"] for x in fake.await_args.args[1]["answers"]] == [
            "Ao preencher",
            "Estúdio",
        ]
        await click("Descartar")
        goal = page.locator("#instructions")
        criterion = page.locator("#completion")
        await expect(goal).to_have_value("")
        await expect(criterion).to_have_value("")
        await criterion.fill("Original")
        await trigger.click()
        await click("Aplicar instruções")
        await expect(goal).to_have_value(PROPOSAL.goal)
        await expect(criterion).to_have_value("Original")
        assert await (await page.request.get(origin + "/api/actions")).json() == []
        await click("Guardar")
        await click("Editar")
        await goal.fill("Texto em edição")
        await trigger.click()
        await expect(page.get_by_role("alert")).to_contain_text("Não foi possível")
        await expect(goal).to_have_value("Texto em edição")
        await click("Tentar novamente")
        await click("Aplicar critério")
        await expect(goal).to_have_value("Texto em edição")
        await expect(criterion).to_have_value(PROPOSAL.criterion)
        await trigger.click()
        await click("Aplicar ambos")
        await expect(goal).to_have_value(PROPOSAL.goal)
        await expect(criterion).to_have_value(PROPOSAL.criterion)
        assert (await (await page.request.get(origin + "/api/actions/1")).json())[
            "criterion"
        ] == "Original"
        await page.set_viewport_size({"width": 390, "height": 844})
        await trigger.click()
        await button("Aplicar ambos").wait_for()
        assert await page.locator("dialog").evaluate(
            "el=>el.scrollWidth<=el.clientWidth"
        )
        await page.keyboard.press("Escape")
        await expect(page.get_by_role("dialog")).to_have_count(0)
        assert server.current is None
        await browser.close()


@pytest.mark.skipif(
    not os.getenv("OPENAI_API_KEY") or os.getenv("LPA_TEST_ASSISTANT") != "1",
    reason="Opt-in OpenAI",
)
def test_real_assistant(client):
    res = client.post(
        ENDPOINT,
        json=dict(
            DRAFT,
            goal="Abre o pedido de alarme para apartamento, pergunta o telefone durante a execução e preenche-o. Para sem submeter.",
            criterion="Formulário aberto com telefone preenchido e sem submissão.",
        ),
    )
    assert res.status_code == 200, res.text
    proposal = assistant.Proposal.model_validate(res.json())
    assert "telefone" in proposal.criterion.lower()
