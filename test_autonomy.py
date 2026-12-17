import asyncio
from functools import partial

import pytest

from agent import Run
from browser import session

pytestmark = pytest.mark.usefixtures("offline_validator")


@pytest.mark.parametrize(
    "cookie_label", ["Aceitar todos", "Aceitar Cookies", "Accept all cookies"]
)
async def test_cookie_and_navigation(cookie_label):
    calls = []
    prompts = []
    html = f"""
    <div role=dialog>Usamos cookies
      <button id="accept-cookies" onclick="fetch('/cookie-consent',{{method:'POST',body:JSON.stringify({{accepted:true}})}});this.parentNode.remove()">{cookie_label}</button>
    </div>
    <button onclick="this.innerText='Aberto'">Abrir</button>
    <button onclick="fetch('/search',{{method:'POST',body:JSON.stringify({{q:'Ana'}})}});this.innerText='Resultados'">Pesquisar</button>
    <form method="get" action="/process">
    <label>Nome<input name="nome"></label><button>Enviar</button></form>
    <button onclick="fetch('/delete',{{method:'POST'}})">Aceitar</button>
    """

    async def serve(reader, writer):
        head = await reader.readuntil(b"\r\n\r\n")
        calls.append(head.split(b" ")[1].decode())
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nConnection: close\r\n\r\n"
            + html.encode()
        )
        await writer.drain()
        writer.close()

    async def model(payload):
        fields = {f["label"]: f for f in payload["page"]["fields"]}
        assert cookie_label not in fields
        assert "/cookie-consent" in calls
        for label in ["Abrir", "Pesquisar"]:
            if label in fields:
                return "click", {"id": fields[label]["id"]}
        if not fields["Nome"]["value"]:
            return "fill", {"id": fields["Nome"]["id"], "value": "Ana"}
        return "click", {"id": fields["Enviar"]["id"]}

    def send(data):
        if pending := data["pending"]:
            prompts.append(pending)
            run.reply.set_result("reject")

    async with await asyncio.start_server(serve, "127.0.0.1", 0) as listener:
        url = f"http://127.0.0.1:{listener.sockets[0].getsockname()[1]}"
        run = Run(
            "Procura Ana e envia", url, send, model, partial(session, headless=True)
        )
        await asyncio.wait_for(run.run(), 20)
        assert run.data["status"] == "rejected", run.data["events"]
        assert [p["url"] for p in prompts] == [url + "/process"]
        assert prompts[0]["fields"][0]["value"] == "Ana"
        assert "/search" in calls and "/delete" not in calls
        assert not any(c.startswith("/process") for c in calls)


async def test_cookie_click_cannot_authorize_other_writes():
    calls = []
    prompts = []

    async def serve(reader, writer):
        head = await reader.readuntil(b"\r\n\r\n")
        calls.append(head.split(b" ")[1])
        writer.write(
            b"""HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\n\r\n<button onclick="fetch('/save',{method:'POST',body:'data'})">Accept cookies</button>"""
        )
        await writer.drain()
        writer.close()

    def send(data):
        if pending := data["pending"]:
            prompts.append(pending["url"])
            run.reply.set_result("reject")

    async def unexpected(payload):
        raise AssertionError("Cookie handling should precede model execution")

    async with await asyncio.start_server(serve, "127.0.0.1", 0) as listener:
        url = f"http://127.0.0.1:{listener.sockets[0].getsockname()[1]}"
        run = Run("Lê a página", url, send, unexpected, partial(session, headless=True))
        await asyncio.wait_for(run.run(), 15)
        assert prompts == [url + "/save"]
        assert b"/save" not in calls
