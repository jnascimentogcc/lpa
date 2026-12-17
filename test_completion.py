import asyncio
import json
import os
from contextlib import asynccontextmanager
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import validation
from agent import Run
from browser import session
from validation import Assessment
from webguard import URL


async def test_sdk_roundtrip(monkeypatch):
    """Run the installed SDK against HTTP fixtures, including an executor call."""
    calls = []

    async def serve(reader, writer):
        headers = (await reader.readuntil(b"\r\n\r\n")).decode()
        length = next(
            int(h.split(":")[1])
            for h in headers.splitlines()
            if h.lower().startswith("content-length:")
        )
        request = json.loads(await reader.readexactly(length))
        calls.append(request)
        if "tools" in request:
            item = {
                "type": "function_call",
                "call_id": "c1",
                "name": "wait",
                "arguments": "{}",
            }
        else:
            fmt = request["text"]["format"]["name"]
            output = (
                {"criterion": "O telefone está visível."}
                if fmt == "Criterion"
                else (
                    assess("met", "@texto1")
                    if "Telefone vazio" in request["input"]
                    else assess()
                ).model_dump()
            )
            item = {
                "type": "message",
                "id": "msg",
                "role": "assistant",
                "status": "completed",
                "content": [
                    {
                        "type": "output_text",
                        "text": json.dumps(output),
                        "annotations": [],
                    }
                ],
            }
        body = json.dumps(
            {
                "id": "resp_fake",
                "object": "response",
                "created_at": 1,
                "model": "mock",
                "status": "completed",
                "output": [item],
                "usage": {"input_tokens": 11, "output_tokens": 5, "total_tokens": 16},
            }
        ).encode()
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n"
            + body
        )
        await writer.drain()
        writer.close()

    async with await asyncio.start_server(serve, "127.0.0.1", 0) as listener:
        monkeypatch.setenv(
            "OPENAI_BASE_URL",
            f"http://127.0.0.1:{listener.sockets[0].getsockname()[1]}/v1",
        )
        monkeypatch.setenv("OPENAI_API_KEY", "fake-test")
        run = Run(
            "Mostra o telefone",
            URL,
            lambda d: None,
            open_browser=Page().open,
            capture=False,
        )
        await run.run()
        assert run.data["status"] == "done", run.data["events"]
        assert ["tools" in r for r in calls] == [False, False, True, False]
        assert run.data["tokens"] == {"input": 44, "output": 20}


@pytest.mark.skipif(not os.getenv("OPENAI_API_KEY"), reason="Sem chave da OpenAI")
async def test_real_deduced_completion():
    def reject_unexpected(data):
        if data.get("pending"):
            run.reply.set_result("reject")

    run = Run(
        "Abre o formulário de novo cliente e para assim que o campo Email estiver visível, sem preencher nem enviar.",
        URL,
        reject_unexpected,
        open_browser=partial(session, headless=True),
        capture=False,
    )
    await run.run()
    assert run.data["status"] == "done", run.data["events"][-1]
    assert run.data["criterionSource"] == "inferred"
    assert run.data["step"] == 0 and run.data["tokens"]["output"] > 0


class Page:
    network = None

    def __init__(self):
        self.text = "Página inicial"
        self.actions = []

    async def observe(self):
        return {"fields": [], "url": URL, "accessibility": self.text}

    async def execute(self, name, args, state):
        self.actions.append(name)
        self.text = "Telefone vazio · Liguem-me grátis"

    @asynccontextmanager
    async def open(self, url):
        yield self


def assess(status="unmet", proof=None):
    return Assessment(
        status=status,
        evidence=[proof] if proof else [],
        explanation="Observação independente",
    )


def task(page, model, validator, **kwargs):
    return Run(
        "Abrir pedido de proposta",
        URL,
        lambda _: None,
        model,
        page.open,
        validator=validator,
        capture=False,
        **kwargs,
    )


async def test_manual_already_met():
    page = Page()
    infer = AsyncMock()
    execute = AsyncMock()
    validator = AsyncMock(return_value=assess("met", "Página inicial"))
    run = task(
        page, execute, validator, criterion="  Página inicial visível  ", infer=infer
    )
    await run.run()
    assert run.data["status"] == "done"
    assert run.data["criterionSource"] == "user"
    assert run.data["criterion"] == "Página inicial visível"
    infer.assert_not_awaited()
    execute.assert_not_awaited()


async def test_inference_once_and_early_finish():
    page = Page()
    infer = AsyncMock(return_value="Telefone visível")
    execute = AsyncMock(
        side_effect=[("finish", {"result": "Conclusão inventada"}), ("wait", {})]
    )
    validator = AsyncMock(
        side_effect=[assess(), assess(), assess("met", "Telefone vazio")]
    )
    run = task(page, execute, validator, criterion="   ", infer=infer)
    await run.run()
    infer.assert_awaited_once_with("Abrir pedido de proposta")
    assert run.data["criterionSource"] == "inferred"
    assert run.data["status"] == "done" and run.data["checks"] == 3
    assert page.actions == ["wait"]
    assert run.result == "Observação independente"
    assert "Conclusão inventada" not in str(validator.await_args_list)
    assert all(
        c.args[0]["criterion"] == "Telefone visível" for c in execute.await_args_list
    )
    assert run.screenshot is None


@pytest.mark.parametrize(
    "verdict,status",
    [
        (assess("partial", "Página inicial"), "partial"),
        (assess(), "error"),
        (assess("met", "não existe"), "error"),
        (assess("met"), "error"),
    ],
)
async def test_fail_closed(verdict, status):
    page = Page()
    execute = AsyncMock(return_value=("finish", {}))
    run = task(
        page,
        execute,
        AsyncMock(return_value=verdict),
        criterion="Ver a página e o telefone",
    )
    await run.run()
    assert run.data["status"] == status
    assert not page.actions
    if verdict.status == "met":
        execute.assert_not_awaited()


async def test_stale_evidence():
    page = Page()

    async def assess_change(payload):
        if payload["page"]["text"] == "Página inicial":
            page.text = "Página em atualização"
            return assess("met", "Página inicial")
        return assess()

    run = task(
        page,
        AsyncMock(return_value=("finish", {})),
        assess_change,
        criterion="Página inicial",
    )
    await run.run()
    assert run.data["checks"] >= 2 and run.data["status"] == "error"


async def test_retry_evidence_without_repeating_action():
    page = Page()
    execute = AsyncMock(return_value=("wait", {}))
    validator = AsyncMock(
        side_effect=[
            assess(),
            assess("met", "Telefone vazio e botão disponível"),
            assess("met", "Liguem-me\u00a0grátis"),
        ]
    )
    run = task(page, execute, validator, criterion="Abrir proposta")
    await run.run()
    assert run.data["status"] == "done"
    assert run.data["checks"] == 3 and page.actions == ["wait"]
    assert validator.await_args.args[0]["review"]


def test_field_proof_bound_to_observed_value():
    page = {
        "url": URL,
        "dialogOpen": True,
        "text": "",
        "fields": [
            {"kind": "tel", "label": "Telefone", "value": "900000000", "error": ""}
        ],
    }
    proof = Assessment(
        status="met", evidence=["@dialog", "@campo1"], explanation="Preenchido"
    )
    result = validation.grounded(proof, page)
    assert result["evidence"][-1] == "Telefone · 900000000"
    for invalid in ("90000000", "900000001", "@campo2"):
        with pytest.raises(validation.EvidenceMismatch):
            validation.grounded(assess("met", invalid), page)
    page["dialogOpen"] = False
    with pytest.raises(validation.EvidenceMismatch):
        validation.grounded(proof, page)


async def test_operador_schema_limits_evidence_to_current_observation(monkeypatch):
    page = {
        "url": "https://operador.pt/alarmes",
        "dialogOpen": True,
        "text": "Queres saber mais?",
        "fields": [
            {"kind": "tel", "label": "Telefone", "value": "900000000", "error": ""},
            {"kind": "button", "label": "Liguem-me grátis"},
        ],
    }

    async def simulate(prompt, payload, schema):
        options = schema.model_json_schema()["properties"]["evidence"]["items"]["enum"]
        assert (
            set(options)
            == set(payload["page"])
            == {"@url", "@dialog", "@campo1", "@campo2", "@texto1"}
        )
        assert "900000000" not in json.dumps(schema.model_json_schema())
        for invalid in ("@campo3", "Telefone já preenchido", "@campo1: 900000000"):
            with pytest.raises(validation.ValidationError):
                schema(status="met", evidence=[invalid], explanation="Pronto")
        return schema(
            status="met",
            evidence=["@dialog", "@campo1", "@campo2"],
            explanation="Pronto",
        )

    monkeypatch.setattr(validation, "structured", simulate)
    verdict = await validation.assess({"page": page})
    proof = validation.grounded(verdict, page)
    assert proof["evidence"][-2:] == ["Telefone · 900000000", "Liguem-me grátis"]
    page["fields"][0]["value"] = ""
    assert validation.grounded(verdict, page) != proof
    page["dialogOpen"] = False
    with pytest.raises(validation.EvidenceMismatch):
        validation.grounded(verdict, page)


async def test_structured_calls_and_token_usage(monkeypatch):
    client = AsyncMock()
    client.__aenter__.return_value = client
    monkeypatch.setattr(validation, "AsyncOpenAI", lambda **kwargs: client)
    monkeypatch.setenv("OPENAI_VALIDATOR_MODEL", "mock-validator")

    def response(data):
        return SimpleNamespace(
            status="completed",
            output_parsed=data,
            usage=SimpleNamespace(input_tokens=12, output_tokens=6),
        )

    client.responses.parse.side_effect = [
        response(validation.Criterion(criterion="Página inicial aberta")),
        response(assess("met", "@texto1")),
    ]
    run = task(Page(), AsyncMock(), validation.assess, infer=validation.infer)
    await run.run()
    assert run.data["status"] == "done", run.data
    assert run.data["tokens"] == {"input": 24, "output": 12}
    requests = [c.kwargs for c in client.responses.parse.await_args_list]
    assert requests[0]["text_format"] is validation.Criterion
    assert issubclass(requests[1]["text_format"], Assessment)
    assert run.verdict["evidence"] == ["Página inicial"]
    assert all(
        "tools" not in r and r["model"] == "mock-validator" and not r["store"]
        for r in requests
    )
