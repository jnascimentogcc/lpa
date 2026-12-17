"""Policy for remote pages. The demo remains isolated from all network calls."""

import asyncio
import hashlib
import json
import re
from contextvars import ContextVar
from urllib.parse import parse_qsl, urlsplit

from playwright.async_api import Error as BrowserError
from pydantic import HttpUrl, ValidationError

network_policy = ContextVar("network_policy", default=None)
ORIGIN = "http://127.0.0.1:8765"
URL = ORIGIN + "/demo"
URLS = (URL, URL + "?v=2")


class Stop(Exception):
    pass


def valid_url(value):
    try:
        if not re.match(r"^https?://", value, re.IGNORECASE) or re.search(
            r"[\\\s\x00-\x1f]", value
        ):
            return False
        url = HttpUrl(value)
        if url.username or url.password or not url.host:
            return False
        if url.port == 8765 and value not in URLS:
            return url.host not in ("127.0.0.1", "localhost", "[::1]")
        return True
    except (ValueError, ValidationError):
        return False


def origin(url):
    parsed = urlsplit(url)
    return parsed.scheme + "://" + parsed.netloc


def display_url(url):
    return origin(url) + urlsplit(url).path


PRIVATE = re.compile(
    r"password|senha|passe|secret|credential|token|session|signature|auth|cookie|csrf|otp|api.?key|cvv|card|pin|código",
    re.IGNORECASE,
)


def preview(req):
    body = req.post_data_buffer or b""
    kind = req.headers.get("content-type", "").split(";")[0]
    fields = []

    def add(label, value):
        fields.append({"label": label, "value": str(value)[:500], "kind": "data"})

    def walk(key, value):
        if len(fields) >= 40:
            return
        if PRIVATE.search(key):
            add(key, "••••")
        elif isinstance(value, dict):
            for k, v in list(value.items())[:40]:
                walk(key + "." + k if key else k, v)
        elif isinstance(value, list):
            for i, v in enumerate(value[:40]):
                walk(f"{key}[{i}]", v)
        else:
            add(key, value)

    for k, v in parse_qsl(urlsplit(req.url).query)[:20]:
        walk(k, v)
    if body:
        add(
            "Corpo",
            f"{kind} · {len(body)} bytes · SHA-256 {hashlib.sha256(body).hexdigest()[:16]}",
        )
        if len(body) <= 32000:
            try:
                if "json" in kind:
                    walk("", json.loads(body))
                elif kind == "application/x-www-form-urlencoded":
                    for k, v in parse_qsl(body.decode(), keep_blank_values=True)[:40]:
                        walk(k, v)
            except (ValueError, RecursionError):
                pass
    return fields


def request_data(req):
    body = req.post_data_buffer or b""
    if len(body) > 16000:
        return None
    try:
        if not body:
            return {}
        if "application/x-www-form-urlencoded" in req.headers.get("content-type", ""):
            return dict(
                parse_qsl(body.decode(), keep_blank_values=True, strict_parsing=True)
            )
        value = json.loads(body)
        return value if isinstance(value, dict) else None
    except (ValueError, RecursionError):
        return None


def is_consent_request(req, site):
    if req.method not in {"POST", "PUT", "PATCH"} or origin(req.url) != site:
        return False
    url = urlsplit(req.url)
    if not re.search(
        r"/(?:cookies?|cookie[-_]?consent|cookie[-_]?preferences|consent)(?:/(?:accept(?:-all)?|save|consent|preferences))?/?$",
        url.path,
        re.IGNORECASE,
    ):
        return False
    data = request_data(req)
    if data is None:
        return False
    values = [*data.items(), *parse_qsl(url.query, keep_blank_values=True)]
    return all(
        re.fullmatch(
            r"accept(?:ed|all)?|all|allow|consent|cookies?|cookieconsent|necessary|analytics|marketing|preferences|functional|action|status",
            key,
            re.IGNORECASE,
        )
        and re.fullmatch(
            r"true|false|1|0|accept(?:ed|[-_]?all)?|all|allow|granted|yes|on",
            str(value),
            re.IGNORECASE,
        )
        for key, value in values
    )


def read_only(req):
    if req.method != "POST":
        return False
    url = urlsplit(req.url)
    data = request_data(req)
    if not data or url.query:
        return False
    if url.path.rstrip("/").endswith("/graphql"):
        query = data.get("query")
        return (
            set(data) <= {"query", "variables", "operationName"}
            and isinstance(query, str)
            and bool(re.match(r"^\s*query\b", query))
            and not re.search(r"\b(mutation|subscription)\b", query, re.IGNORECASE)
        )
    return (
        bool(
            re.search(
                r"/(search|autocomplete|suggestions|pesquisa)/?$",
                url.path,
                re.IGNORECASE,
            )
        )
        and set(data)
        <= {"q", "query", "term", "page", "limit", "offset", "search", "text", "size"}
        and all(isinstance(v, (str, int)) for v in data.values())
    )


def write_link(url):
    return bool(
        re.search(
            r"/(?:save|submit|delete|remove|send|publish|purchase|guardar|gravar|enviar|eliminar|apagar|submeter)(?:/|$)",
            urlsplit(url).path,
            re.IGNORECASE,
        )
    )


class Network:
    def __init__(self):
        from network_rules import Policy

        self.policy = network_policy.get() or Policy()
        self.queue = asyncio.Queue(maxsize=32)
        self.closed = False
        self.manual = False
        self.ready = asyncio.Event()
        self.consent_site = None

    async def route(self, route):
        req = route.request
        if self.closed or not valid_url(req.url) or origin(req.url) == ORIGIN:
            return await route.abort()
        if self.policy.blocked(req):
            return await route.abort("blockedbyclient")
        if self.manual or req.method in {"GET", "HEAD", "OPTIONS"}:
            return await route.continue_()
        elif self.consent_site and is_consent_request(req, self.consent_site):
            self.consent_site = None
            return await route.continue_()
        elif read_only(req):
            return await route.continue_()
        if self.queue.full():
            return await route.abort()
        # A queued route is held by Chromium. Only the exact intercepted request
        # can be released, once, after a decision from the dashboard.
        self.queue.put_nowait(route)
        self.ready.set()

    async def drain(self, approve):
        while not self.queue.empty():
            route = self.queue.get_nowait()
            req = route.request
            try:
                if self.policy.blocked(req):
                    await route.abort("blockedbyclient")
                    continue
                # The full binding lives only for the lifetime of this held route.
                binding = (
                    req.method,
                    req.url,
                    req.headers.copy(),
                    req.post_data_buffer,
                )
                committed = await approve(
                    f"Autorizar pedido {req.method}",
                    display_url(req.url),
                    preview(req),
                    "network",
                    request=req,
                )
                latest = route.request
                if binding != (
                    latest.method,
                    latest.url,
                    latest.headers,
                    latest.post_data_buffer,
                ):
                    raise Stop("Dados alterados. Aprovação invalidada.")
                if self.policy.blocked(req):
                    await route.abort("blockedbyclient")
                    continue
                if committed == "block":
                    self.policy.record(req, "blocked")
                    await route.abort("blockedbyclient")
                    continue
                await route.continue_()
                self.policy.record(req, getattr(committed, "decision", "manual"))
            except BaseException:
                try:
                    await route.abort()
                except BrowserError:
                    pass
                raise
            if committed:
                committed()
            await asyncio.sleep(0.25)
        self.ready.clear()

    async def close(self):
        self.closed = True
        while not self.queue.empty():
            try:
                await self.queue.get_nowait().abort()
            except BrowserError:
                pass
