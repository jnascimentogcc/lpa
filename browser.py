import os
import re
from contextlib import asynccontextmanager
from pathlib import Path

from playwright.async_api import Error as BrowserError
from playwright.async_api import TimeoutError as BrowserTimeout
from playwright.async_api import async_playwright

from i18n import language, t
from webguard import (
    ORIGIN,
    URLS,
    Network,
    Stop,
    display_url,
    origin,
    valid_url,
    write_link,
)

HTML = Path(__file__).with_name("demo.html").read_text(encoding="utf-8")


def demo_html():
    return re.sub(
        r"{{([^{}]+)}}",
        lambda match: language.get() if match[1] == "language" else t(match[1]),
        HTML,
    )


SCAN = (
    Path(__file__)
    .with_name("observe.js")
    .read_text(encoding="utf-8")
    .strip()
    .removesuffix(";")
)


class StaleTarget(Stop):
    """The intended element changed before dispatch. No action was taken."""


class Browser:
    def __init__(self, page, network=None):
        self.page = page
        self.network = network
        self.snapshot = None

    async def observe(self):
        for attempt in range(3):
            try:
                return await self._observe()
            except BrowserError as exc:
                if attempt == 2 or "context was destroyed" not in str(exc):
                    raise
                await self.page.wait_for_timeout(200)

    async def capture(self):
        return await self.page.screenshot(
            type="jpeg",
            quality=75,
            timeout=3000,
            mask=[
                self.page.locator(
                    "input:not([type=button]):not([type=submit]),textarea,select,[contenteditable=true],iframe"
                )
            ],
            mask_color="#374151",
        )

    async def _observe(self):
        if self.network:
            try:
                await self.page.wait_for_load_state("domcontentloaded", timeout=2000)
            except BrowserTimeout:
                pass
        url = self.page.url
        if (
            not valid_url(url)
            or (not self.network and url not in URLS)
            or (self.network and origin(url) == ORIGIN)
        ):
            raise Stop("Página fora do âmbito autorizado.")
        if self.snapshot:
            await self.snapshot.dispose()
        self.snapshot = await self.page.evaluate_handle(SCAN)
        data = await self.snapshot.evaluate(
            "s=>({fields:s.fields,text:s.text,login:s.login,dialogOpen:s.dialogOpen})"
        )
        if self.network:
            return dict(
                url=display_url(url),
                **data,
                accessibility="\n".join(
                    f"- {f['kind']} {f['label']}" for f in data["fields"]
                ),
            )
        return {
            "url": url,
            "fields": data["fields"],
            "accessibility": await self.page.locator("body").aria_snapshot(),
        }

    async def form_names(self, field_id):
        return await self.snapshot.evaluate(
            "(s,id)=>s.approvalFields[s.fields.findIndex(f=>f.id===id)]", field_id
        )

    async def execute(self, name, args, state):
        page = self.page
        if name == "navigate":
            url = args["url"]
            if (
                not valid_url(url)
                or (not self.network and url not in URLS)
                or (self.network and origin(url) == ORIGIN)
            ):
                raise Stop("Destino não autorizado.")
            await page.goto(url, wait_until="commit")
            return
        if name == "wait":
            await page.wait_for_timeout(600)
            return
        if name == "scroll":
            await page.mouse.wheel(0, 500 if args["down"] else -500)
            return
        index = next(
            (i for i, f in enumerate(state["fields"]) if f["id"] == args["id"]), None
        )
        if index is None:
            raise Stop("Elemento desconhecido.")
        kind = state["fields"][index]["kind"]
        if name == "click" and kind not in ("button", "link"):
            raise Stop("Clique inválido.")
        field = state["fields"][index]
        strict = not self.network or (
            name == "click"
            and (field.get("submitMethod") or write_link(field.get("destination", "")))
        )
        handle = await self.snapshot.evaluate_handle(
            """(previous,[i,click,strict])=>{
            const current=("""
            + SCAN
            + """)()
            const el=previous.nodes[i], j=current.nodes.indexOf(el)
            if(current.href!==previous.href || j<0) return null
            const same=(a,b)=>JSON.stringify(a)===JSON.stringify(b)
            if(!same(previous.bindings[i],current.bindings[j]) ||
                !same(previous.fields[i],{...current.fields[j],id:previous.fields[i].id})) return null
            if(strict && (!same(previous.formData[i],current.formData[j]) ||
                !same(previous.approvalFields[i],current.approvalFields[j]) ||
                !same(previous.fields,current.fields) || !same(previous.bindings,current.bindings)
                || current.nodes.some((n,k)=>n!==previous.nodes[k]))) return null
            if(click) {
                if(el.tagName==="A" && el.target==="_blank") el.target="_self"
                el.click()
            }
            return el
        }""",
            [index, name == "click", bool(strict)],
        )
        element = handle.as_element()
        if not element:
            if not strict:
                raise StaleTarget("O elemento mudou. A observar novamente.")
            raise Stop("Dados alterados. Aprovação invalidada.")
        if name == "click":
            return
        if name == "fill" and kind in (
            "text",
            "email",
            "textarea",
            "tel",
            "search",
            "number",
            "url",
            "date",
            "datetime-local",
            "month",
            "time",
            "editable",
        ):
            await element.fill(args["value"])
        elif (
            name == "select"
            and kind == "select-one"
            and args["value"] in state["fields"][index]["options"]
        ):
            await element.select_option(label=args["value"])
        elif name == "check" and kind in ("checkbox", "radio"):
            await element.set_checked(args["checked"], no_wait_after=True)
        else:
            raise Stop("Ação incompatível com o elemento.")


@asynccontextmanager
async def session(url, headless=False):
    if not valid_url(url):
        raise Stop("URL inválido.")
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=headless, channel=os.getenv("LPA_CHANNEL") or None
        )
        try:
            ctx = await browser.new_context(
                service_workers="block",
                accept_downloads=False,
                locale=language.get() if url in URLS else None,
            )
            ctx.set_default_timeout(4000)

            demo_page = demo_html()

            async def restrict(route):
                req = route.request
                if (
                    req.url in URLS
                    and req.resource_type == "document"
                    and req.method == "GET"
                ):
                    await route.fulfill(
                        content_type="text/html; charset=utf-8", body=demo_page
                    )
                else:
                    await route.abort()

            network = Network() if url not in URLS else None
            await ctx.route("**/*", network.route if network else restrict)
            await ctx.route_web_socket("**/*", lambda socket: socket.close())
            page = await ctx.new_page()
            if network:
                page.on("popup", lambda p: p.close())
            await page.goto(
                url, wait_until="commit" if network else "load", timeout=30000
            )
            try:
                yield Browser(page, network)
            finally:
                if network:
                    await network.close()
        finally:
            await browser.close()
