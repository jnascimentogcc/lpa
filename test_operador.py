"""Regression for a changing homepage and a contact modal. Live access is opt-in."""

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from agent import Run, decide
from browser import session
from validation import Assessment, assess
from webguard import Network, Stop

GOAL = "Abra a página de alertas para apartamento e peça uma proposta. Pare assim que abrir o formulário de pedido de proposta. Não preencha nem submeta dados."
DETAIL = "/alarmes/alarme-apartamento"


@pytest.mark.parametrize("method", ["POST", "GET"])
async def test_ad_collection_aborted(method):
    guard = Network()
    route = AsyncMock()
    route.request.url = "https://pagead2.googlesyndication.com/ccm/collect?en=page_view"
    route.request.method = method
    route.request.post_data_buffer = b""
    await guard.route(route)
    route.abort.assert_awaited_once_with("blockedbyclient")
    route.continue_.assert_not_awaited()
    assert not guard.ready.is_set()
    route.request.url = "https://operador.pt/ccm/collect"
    route.request.method = "POST"
    await guard.route(route)
    assert guard.ready.is_set()
    await guard.close()


async def test_dynamic_proposal():
    requests = []
    pages = {
        "/": """<div role="dialog">Usamos cookies<button onclick="this.parentNode.remove()">Aceitar todos</button></div>
        <button id="slider">Campanha</button><a href="/alarmes">Alarmes</a>
        <script>setInterval(()=>slider.innerText=String(Date.now()),30)</script>""",
        "/alarmes": """<a href="/alarmes/moradia">Ver detalhe</a>
        <a href="/alarmes/alarme-apartamento">Ver detalhe</a>""",
        DETAIL: """<a href="#popup" onclick="document.querySelector('dialog').showModal()">Pedir proposta</a>
        <dialog><form method="post" action="/call"><input type="tel" placeholder="Insere o teu telefone"><button>Liguem-me grátis</button></form></dialog>""",
    }

    async def serve(reader, writer):
        head = await reader.readuntil(b"\r\n\r\n")
        method, path, _ = head.decode().split(" ", 2)
        requests.append((method, path))
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nConnection: close\r\n\r\n"
            + pages.get(path, "").encode()
        )
        await writer.drain()
        writer.close()

    async def simulated(payload):
        await asyncio.sleep(0.15)
        fields = payload["page"]["fields"]
        assert not any(x.get("cookieConsent") for x in fields)
        candidate = next(
            f
            for f in fields
            if f["label"] in ("Alarmes", "Pedir proposta")
            or f.get("destination", "").endswith(DETAIL)
        )
        return "click", {"id": candidate["id"]}

    async with await asyncio.start_server(serve, "127.0.0.1", 0) as listener:
        base = f"http://127.0.0.1:{listener.sockets[0].getsockname()[1]}"
        await exercise(base, simulated)
        assert [x for x in requests if x[1] != "/favicon.ico"] == [
            ("GET", path) for path in pages
        ]


@pytest.mark.skipif(
    os.getenv("LPA_TEST_OPERADOR") != "1", reason="Opt-in live OPERADOR test"
)
async def test_operador_live():
    base = os.getenv("LPA_TEST_OPERADOR_URL", "").strip().rstrip("/")
    if not base:
        pytest.fail("Define LPA_TEST_OPERADOR_URL com o endereço do site a testar.")
    await exercise(base, decide)


async def exercise(base, model):
    reached = False
    unexpected = []

    @asynccontextmanager
    async def open_browser(url):
        async with session(url, headless=True) as bot:
            nonlocal current
            current = bot
            yield bot

    current = None

    async def verify(payload):
        nonlocal reached
        state = payload["page"]
        if state["url"].rstrip("/") == base + DETAIL:
            phone = (
                current.page.get_by_placeholder("Insere o teu telefone")
                .or_(current.page.locator('input[type="tel"]'))
                .filter(visible=True)
            )
            button = current.page.get_by_role("button", name="Liguem-me grátis").filter(
                visible=True
            )
            if await phone.count() and await button.count():
                assert await phone.first.input_value() == ""
                reached = True
                if model is decide:
                    Path(".cache").mkdir(exist_ok=True)
                    await current.page.screenshot(path=".cache/operador-proposta.png")
        if model is decide:
            return await assess(payload)
        return Assessment(
            status="met" if reached else "unmet",
            evidence=["Liguem-me grátis"] if reached else [],
            explanation="Formulário aberto." if reached else "Falta o formulário.",
        )

    async def guarded(payload):
        state = payload["page"]
        if reached:
            raise Stop("O validador não confirmou o formulário observado.")
        name, args = await model(payload)
        if name == "click":
            target = next(f for f in state["fields"] if f["id"] == args["id"])
            if (
                target.get("submitMethod")
                or target["kind"] != "link"
                or not target.get("destination", "").startswith(base + "/")
            ):
                raise Stop("Clique fora do teste de navegação.")
        elif name not in ("scroll", "wait", "finish"):
            raise Stop("O teste só permite navegação.")
        return name, args

    def send(data):
        if pending := data["pending"]:
            unexpected.append(pending.get("url", "question"))
            run.reply.set_result("reject")

    run = Run(
        GOAL,
        base + "/",
        send,
        guarded,
        open_browser,
        validator=verify,
        criterion="Na página de alarme para apartamento estão visíveis o campo de telefone vazio e o botão Liguem-me grátis.",
    )
    await asyncio.wait_for(run.run(), 180)
    assert reached and not unexpected and run.data["status"] == "done", (
        unexpected,
        run.data["events"][-3:],
    )


@pytest.mark.parametrize("retry", [False, True])
async def test_proposal_phone_in_custom_modal(retry):
    """A fixed overlay with no ARIA role, repeated links and a background phone."""
    calls = []
    html = """
    <h1>Alarme para apartamento</h1>
    <a href="#popup" onclick="popup.hidden=false">Pedir proposta</a>
    <a href="#popup" style="opacity:0">Pedir proposta</a>
    <input type="tel" placeholder="Telefone de outro serviço">
    <div id="popup" hidden class="c2c-modal variant-simple-popup open"
         style="position:fixed;inset:0;background:white">
      <form method="post" action="/call">
        <h2>Queres saber mais?</h2>
        <input type="tel" placeholder="Insere o teu telefone" required>
        <input type="checkbox" aria-label="Comunicações">
        <button>Liguem-me grátis</button>
      </form>
    </div>"""

    async def serve(reader, writer):
        head = await reader.readuntil(b"\r\n\r\n")
        calls.append(head.split(b" ")[:2])
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nConnection: close\r\n\r\n"
            + html.encode()
        )
        await writer.drain()
        writer.close()

    phone = "900000000"
    seen = []

    async def model(payload):
        page = payload["page"]
        fields = page["fields"]
        if not page["dialogOpen"]:
            links = [f for f in fields if f["label"] == "Pedir proposta"]
            assert len(links) == 1
            return "click", {"id": links[0]["id"]}
        target = next(f for f in fields if f["kind"] == "tel")
        assert not target["value"]
        return "fill", {"id": target["id"], "value": phone}

    async def validate(payload):
        page = payload["page"]
        if page["dialogOpen"]:
            assert "Queres saber mais?" in page["text"]
            fields = {f["label"]: f["value"] for f in page["fields"]}
            assert set(fields) == {
                "Insere o teu telefone",
                "Comunicações",
                "Liguem-me grátis",
            }
            assert fields["Comunicações"] is False
            seen.append(fields["Insere o teu telefone"])
            if seen[-1] == phone:
                if retry and seen.count(phone) == 1:
                    return Assessment(
                        status="met",
                        evidence=["Telefone já preenchido"],
                        explanation="Proposta pronta.",
                    )
                if retry:
                    assert payload["review"]
                    index = next(
                        i for i, f in enumerate(page["fields"], 1) if f["kind"] == "tel"
                    )
                    return Assessment(
                        status="met",
                        evidence=["@dialog", f"@campo{index}", "Liguem-me grátis"],
                        explanation="Telefone confirmado na proposta.",
                    )
                return Assessment(
                    status="met",
                    evidence=["Insere o teu telefone", phone],
                    explanation="Telefone preenchido.",
                )
        return Assessment(status="unmet", evidence=[], explanation="Falta preencher.")

    def publish(data):
        if data["pending"]:
            run.reply.set_result("reject")

    @asynccontextmanager
    async def headless(url):
        async with session(url, headless=True) as bot:
            yield bot
            assert (
                await bot.page.get_by_placeholder(
                    "Telefone de outro serviço"
                ).input_value()
                == ""
            )

    async with await asyncio.start_server(serve, "127.0.0.1", 0) as listener:
        url = f"http://127.0.0.1:{listener.sockets[0].getsockname()[1]}{DETAIL}"
        run = Run(
            "Pede proposta e insere o telefone " + phone,
            url,
            publish,
            model,
            headless,
            validator=validate,
            criterion="Diálogo de proposta aberto e com o telefone preenchido",
        )
        await run.run()
        assert run.data["status"] == "done", run.data["events"]
        assert seen == (["", phone, phone] if retry else ["", phone])
        assert all(method == b"GET" and path != b"/call" for method, path in calls)
