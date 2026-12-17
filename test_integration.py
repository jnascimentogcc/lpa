import asyncio
import hashlib
import hmac
import json
import time

import httpx
import pytest
from fastapi import HTTPException
from playwright.async_api import async_playwright, expect

import agent
import server
from integration import Access, render
from notifications import Webhooks
from test_lpa import EMAIL, GOAL, URL, portuguese_page, web

RUNNER = "r" * 40
HUMAN = "a" * 40
SECRET = "s" * 40
KEY = {"X-API-Key": RUNNER}
APPROVER = {"X-API-Key": HUMAN}
PATH = "/api/execute/demo/cliente"


def test_variables():
    assert render("{{nome}} {{ nome }}", "{{id}}", {"nome": "Luís", "id": 9}) == [
        "Luís Luís",
        "9",
    ]
    for goal, values in [
        ("{{a}}", {}),
        ("{{a}}", {"a": " "}),
        ("abc", {"x": 3}),
        ("{{not valid}}", {}),
        ("{{a}}", {"a": "{{b}}"}),
        ("{{a}}" * 4, {"a": "x" * 800}),
    ]:
        with pytest.raises(HTTPException):
            render(goal, "", values)


def test_invalid_config(monkeypatch, tmp_path):
    monkeypatch.setenv("LPA_API_KEY", RUNNER)
    with pytest.raises(ValueError):
        Access()
    monkeypatch.setenv("LPA_APPROVAL_KEY", RUNNER)
    with pytest.raises(ValueError):
        Access()
    monkeypatch.setenv("LPA_WEBHOOK_URL", "http://example.org/hook")
    monkeypatch.setenv("LPA_WEBHOOK_SECRET", SECRET)
    with pytest.raises(ValueError):
        Webhooks(tmp_path / "test.sqlite")


async def seed(c):
    origin = {"origin": server.ORIGIN}
    assert (
        await c.post("/session", headers={**origin, "X-Panel-Key": RUNNER}, json={})
    ).status_code == 401
    assert (
        await c.post("/session", headers={**origin, "X-Panel-Key": HUMAN}, json={})
    ).status_code == 200
    site = (
        await c.post("/api/sites", headers=origin, json={"name": "Demo", "url": URL})
    ).json()
    body = {
        "name": "Cliente",
        "site_id": site["id"],
        "goal": GOAL.replace(EMAIL, "{{email}}"),
        "criterion": "Confirma o registo de {{email}}",
    }
    assert (await c.post("/api/actions", headers=origin, json=body)).status_code == 201
    c.cookies.clear()
    return body


async def wait_status(c, path, status):
    async with asyncio.timeout(20):
        while True:
            result = (await c.get(path, headers=APPROVER)).json()
            if result["status"] == status:
                return result
            assert result["status"] in ("running", "question", "approval"), result[
                "events"
            ]
            await asyncio.sleep(0.075)


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setenv("LPA_API_KEY", RUNNER)
    monkeypatch.setenv("LPA_APPROVAL_KEY", HUMAN)


@pytest.mark.usefixtures("offline_validator", "keys")
async def test_api_approval_and_webhooks(tmp_path, monkeypatch):
    events = []

    async def receive(reader, writer):
        head = (await reader.readuntil(b"\r\n\r\n")).decode()
        headers = {
            k.lower(): v.strip()
            for k, v in (
                line.split(":", 1) for line in head.splitlines()[1:] if ":" in line
            )
        }
        raw = await reader.readexactly(int(headers["content-length"]))
        signed = headers["x-lpa-timestamp"].encode() + b"." + raw
        assert (
            headers["x-lpa-signature"]
            == "sha256=" + hmac.new(SECRET.encode(), signed, hashlib.sha256).hexdigest()
        )
        events.append(json.loads(raw))
        code = b"503 Retry" if len(events) == 1 else b"204 No Content"
        writer.write(
            b"HTTP/1.1 " + code + b"\r\nConnection: close\r\nContent-Length: 0\r\n\r\n"
        )
        await writer.drain()
        writer.close()

    async with await asyncio.start_server(receive, "127.0.0.1", 0) as listener:
        monkeypatch.setenv(
            "LPA_WEBHOOK_URL",
            f"http://127.0.0.1:{listener.sockets[0].getsockname()[1]}/events",
        )
        monkeypatch.setenv("LPA_WEBHOOK_SECRET", SECRET)
        async with (
            web(tmp_path, monkeypatch),
            httpx.AsyncClient(base_url=server.ORIGIN, trust_env=False) as c,
        ):
            await seed(c)
            for path in ["/api/sites", "/api/runs", "/api/actions"]:
                assert (
                    await c.get(path, headers={"origin": server.ORIGIN})
                ).status_code == 401
                assert (await c.get(path, headers=KEY)).status_code == 403
            data = {"parameters": {"email": EMAIL}, "capture": False}
            for headers, code in [
                ({}, 401),
                ({"X-API-Key": "bad"}, 401),
                (APPROVER, 403),
            ]:
                assert (
                    await c.post(PATH, headers=headers, json=data)
                ).status_code == code
            assert (await c.post(PATH, headers=KEY, json={})).status_code == 422
            assert (await c.post(PATH + "2", headers=KEY, json=data)).status_code == 404
            res = await c.post(PATH, headers=KEY, json=data)
            assert res.status_code == 202 and res.json()["status"] == "running"
            path = "/api/runs/" + res.json()["run_id"]
            assert (await c.post(PATH, headers=KEY, json=data)).status_code == 409
            run = await wait_status(c, path, "approval")
            assert run["goal"] == GOAL and EMAIL in run["criterion"]
            assert time.time() < run["pending"]["expires_at"] <= time.time() + 600
            assert "token" not in (await c.get(path, headers=KEY)).json()["pending"]
            reply = {"decision": "approve", "token": run["pending"]["token"]}
            assert (
                await c.post(path + "/reply", headers=KEY, json=reply)
            ).status_code == 403
            assert (
                await c.post(
                    path + "/reply", headers=APPROVER, json=dict(reply, token="bad")
                )
            ).status_code == 409
            assert (
                await c.post(path + "/reply", headers=APPROVER, json=reply)
            ).status_code == 200
            assert (
                await c.post(path + "/reply", headers=APPROVER, json=reply)
            ).status_code == 409
            done = await wait_status(c, path, "done")
            assert done["decisions"][0]["channel"] == "api"
            async with asyncio.timeout(10):
                while len(events) < 5:
                    await asyncio.sleep(0.1)
            assert events[0] == events[1]
            assert [e["status"] for e in events] == [
                "running",
                "running",
                "approval",
                "running",
                "done",
            ]
            for secret in [EMAIL, reply["token"], HUMAN, RUNNER]:
                assert (
                    secret not in json.dumps(events)
                    and secret.encode() not in (tmp_path / "test.sqlite").read_bytes()
                )


@pytest.mark.usefixtures("offline_validator", "keys")
async def test_panel_rejects_api_run(tmp_path, monkeypatch):
    async with (
        web(tmp_path, monkeypatch),
        httpx.AsyncClient(base_url=server.ORIGIN, trust_env=False) as c,
        async_playwright() as pw,
    ):
        await seed(c)
        browser = await pw.chromium.launch()
        page = await portuguese_page(browser)
        page.set_default_timeout(12000)
        await page.goto(server.ORIGIN + "/executar/demo/cliente")
        await page.get_by_label("Chave de aprovação", exact=True).fill(HUMAN)
        await page.get_by_role("button", name="Entrar").click()
        await expect(page.get_by_label("email", exact=True)).to_be_visible()
        res = await c.post(PATH, headers=KEY, json={"parameters": {"email": EMAIL}})
        path = "/api/runs/" + res.json()["run_id"]
        await expect(page.get_by_text("Pedido via API", exact=True)).to_be_visible(
            timeout=20000
        )
        await page.get_by_role("button", name="Rejeitar").click()
        result = await wait_status(c, path, "rejected")
        assert result["decisions"][0]["channel"] == "panel"
        await browser.close()


@pytest.mark.usefixtures("offline_validator", "keys")
async def test_expired_approval(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "REPLY_TIMEOUT", 0.1)
    async with (
        web(tmp_path, monkeypatch),
        httpx.AsyncClient(base_url=server.ORIGIN, trust_env=False) as c,
    ):
        await seed(c)
        res = await c.post(PATH, headers=KEY, json={"parameters": {"email": EMAIL}})
        path = "/api/runs/" + res.json()["run_id"]
        run = await wait_status(c, path, "cancelled")
        assert run["decisions"][0]["decision"] == "expired" and run["pending"] is None


def test_provision_preserves_local_configuration(tmp_path):
    from dotenv import dotenv_values

    from setup_api import provision

    path = tmp_path / ".env"
    path.write_text("OTHER=test", encoding="utf-8")
    assert len(provision(path)) == 3
    saved = path.read_bytes()
    assert not provision(path)
    assert path.read_bytes() == saved
    values = dotenv_values(path)
    assert values.pop("OTHER") == "test"
    assert len(set(values.values())) == 3


@pytest.mark.usefixtures("offline_validator", "keys")
async def test_question_and_cancel(tmp_path, monkeypatch):
    async with (
        web(tmp_path, monkeypatch),
        httpx.AsyncClient(base_url=server.ORIGIN, trust_env=False) as c,
    ):
        await seed(c)
        res = await c.post(
            PATH, headers=KEY, json={"parameters": {"email": "pergunta-me"}}
        )
        path = "/api/runs/" + res.json()["run_id"]
        await wait_status(c, path, "question")
        question = (await c.get(path, headers=KEY)).json()["pending"]
        assert question["question"]
        answer = {"token": question["token"], "decision": "answer", "answer": EMAIL}
        assert (
            await c.post(path + "/reply", headers=KEY, json=answer)
        ).status_code == 200
        await wait_status(c, path, "approval")
        assert (await c.post(path + "/cancel", headers=KEY, json={})).status_code == 200
        cancelled = await wait_status(c, path, "cancelled")
        assert cancelled["decisions"][0]["decision"] == "answer"
        assert not cancelled["pending"]
