import asyncio
import os
from functools import partial

import pytest

from agent import Run, decide
from browser import session
from webguard import valid_url

pytestmark = pytest.mark.usefixtures("offline_validator")


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "file:///tmp/x",
        "http://user:pass@localhost",
        "http://127.0.0.1:8765/api/runs",
        "data:text/plain,x",
        "https://",
    ],
)
def test_invalid(url):
    assert not valid_url(url)


async def test_link_change():
    async def serve(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\n\r\n<a target='_blank' href='/next?q=1'>Ver</a><a href='javascript:void(0)'>Ignorar</a>"
        )
        await writer.drain()
        writer.close()

    from webguard import Stop

    async with await asyncio.start_server(serve, "127.0.0.1", 0) as listener:
        url = f"http://127.0.0.1:{listener.sockets[0].getsockname()[1]}"
        async with session(url, headless=True) as bot:
            await bot.page.wait_for_load_state()
            state = await bot.observe()
            assert len(state["fields"]) == 1
            await bot.page.evaluate("document.links[0].href='/next?q=2'")
            with pytest.raises(Stop):
                await bot.execute("click", {"id": "e0"}, state)
            state = await bot.observe()
            await bot.page.evaluate(
                "document.body.insertAdjacentHTML('afterbegin','<button>Destaque</button>')"
            )
            await bot.execute("click", {"id": "e0"}, state)
            await bot.page.wait_for_url(url + "/next?q=2")


@pytest.mark.parametrize("decision", ["approve", "reject", "reject_save"])
async def test_remote(decision):
    await exercise(decision)


@pytest.mark.skipif(not os.getenv("OPENAI_API_KEY"), reason="Sem chave da OpenAI")
async def test_real_web():
    await exercise("approve", live=True)


async def exercise(decision, live=False):
    received = []
    approvals = []
    html = b"""<h1>Editor</h1>
    <input type=password value=PrivatePassword>
    <label>Nome<input oninput="fetch('/draft',{method:'PUT',body:JSON.stringify({name:this.value,token:'secret'}),headers:{'Content-Type':'application/json'}})"></label>
    <form method=post action=/save><button>Guardar</button></form>"""

    async def serve(reader, writer):
        head = await reader.readuntil(b"\r\n\r\n")
        method, path, _ = head.split(b" ", 2)
        body = html
        if method != b"GET":
            received.append(path)
            body = b"<h1>Guardado</h1>"
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\n\r\n"
            + body
        )
        await writer.drain()
        writer.close()

    async def model(payload):
        assert "PrivatePassword" not in str(payload)
        if live:
            return await decide(payload)
        fields = payload["page"]["fields"]
        if not fields:
            assert "Guardado" in payload["page"]["text"]
            return "finish", {"result": "Guardado"}
        if not fields[0]["value"]:
            return "fill", {"id": fields[0]["id"], "value": "Ana"}
        return "click", {"id": fields[1]["id"]}

    def send(data):
        if pending := data["pending"]:
            assert pending["url"].startswith(url.split("/form")[0] + "/")
            mode = pending["mode"]
            approvals.append(mode)
            assert "secret" not in str(pending)
            if mode == "network":
                assert len(received) == approvals.count("network") - 1
            reject = (mode == "network" and decision == "reject") or (
                decision == "reject_save" and len(approvals) == 2
            )
            run.reply.set_result("reject" if reject else "approve")

    async with await asyncio.start_server(serve, "127.0.0.1", 0) as listener:
        url = (
            f"http://127.0.0.1:{listener.sockets[0].getsockname()[1]}/form?token=secret"
        )
        run = Run(
            "Preenche o nome Ana e clica em Guardar. Confirma o resultado.",
            url,
            send,
            model,
            partial(session, headless=True),
        )
        await asyncio.wait_for(run.run(), 120 if live else 20)
        assert "secret" not in str(run.data)
        if decision == "approve":
            assert run.data["status"] == "done", run.data["events"]
            assert approvals == ["network", "network"]
            assert received == [b"/draft", b"/save"]
        else:
            assert run.data["status"] == "rejected", run.data["events"]
            assert received == ([b"/draft"] if decision == "reject_save" else [])
