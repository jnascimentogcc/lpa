"""Signed status events. The outbox contains no page data or approval credentials."""

import asyncio
import hashlib
import hmac
import json
import logging
import os
import secrets
import sqlite3
import time
from datetime import UTC, datetime
from urllib.parse import urlsplit

import httpx

from i18n import t

log = logging.getLogger(__name__)


class Webhooks:
    def __init__(self, path):
        self.path = path
        self.url = os.getenv("LPA_WEBHOOK_URL", "").strip()
        self.secret = os.getenv("LPA_WEBHOOK_SECRET", "").encode()
        self.destination = hashlib.sha256(self.url.encode()).hexdigest()
        self.ready = asyncio.Event()
        if self.url:
            parsed = urlsplit(self.url)
            local = parsed.scheme == "http" and parsed.hostname in {
                "127.0.0.1",
                "localhost",
                "::1",
            }
            if (
                not parsed.hostname
                or parsed.username
                or parsed.password
                or parsed.fragment
                or (parsed.scheme != "https" and not local)
                or len(self.secret) < 32
                or self.secret
                in (
                    os.getenv("LPA_API_KEY", "").encode(),
                    os.getenv("LPA_APPROVAL_KEY", "").encode(),
                )
            ):
                raise ValueError(
                    t(
                        "Configura LPA_WEBHOOK_URL com HTTPS (HTTP só local) e LPA_WEBHOOK_SECRET independente de pelo menos 32 bytes."
                    )
                )

    def initialize(self, db):
        db.execute("""CREATE TABLE IF NOT EXISTS webhook_outbox(
            id INTEGER PRIMARY KEY, destination TEXT NOT NULL, payload TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0, retry_at REAL NOT NULL DEFAULT 0)""")
        self.ready.set()

    def enqueue(self, db, data):
        if not self.url:
            return
        event = {
            "event_id": secrets.token_hex(16),
            "event": "run.status",
            "time": datetime.now(UTC).isoformat(),
            "run_id": data["id"],
            "status": data["status"],
            "site_slug": data.get("site_slug"),
            "action_slug": data.get("action_slug"),
        }
        db.execute(
            "INSERT INTO webhook_outbox(destination,payload) VALUES(?,?)",
            (self.destination, json.dumps(event)),
        )
        self.ready.set()

    async def deliver(self, client, payload):
        timestamp = str(int(time.time()))
        body = payload.encode()
        signature = hmac.new(
            self.secret, timestamp.encode() + b"." + body, hashlib.sha256
        ).hexdigest()
        try:
            async with (
                asyncio.timeout(8),
                client.stream(
                    "POST",
                    self.url,
                    content=body,
                    headers={
                        "Content-Type": "application/json",
                        "X-LPA-Timestamp": timestamp,
                        "X-LPA-Signature": "sha256=" + signature,
                    },
                ) as response,
            ):
                return response.is_success
        except (httpx.HTTPError, httpx.InvalidURL, TimeoutError):
            return False

    async def work(self):
        async with httpx.AsyncClient(
            timeout=5, follow_redirects=False, trust_env=False
        ) as client:
            while True:
                self.ready.clear()
                with sqlite3.connect(self.path) as db:
                    row = db.execute(
                        "SELECT id,payload,attempts,retry_at FROM webhook_outbox WHERE destination=? ORDER BY id LIMIT 1",
                        (self.destination,),
                    ).fetchone()
                if not row:
                    await self.ready.wait()
                    continue
                key, payload, attempts, retry_at = row
                await asyncio.sleep(max(0, retry_at - time.time()))
                delivered = await self.deliver(client, payload)
                with sqlite3.connect(self.path) as db:
                    if delivered or attempts >= 2:
                        if not delivered:
                            log.warning(
                                "Webhook %s sem entrega após 3 tentativas.", key
                            )
                        db.execute("DELETE FROM webhook_outbox WHERE id=?", (key,))
                    else:
                        db.execute(
                            "UPDATE webhook_outbox SET attempts=attempts+1,retry_at=? WHERE id=?",
                            (time.time() + 2 ** (attempts + 1), key),
                        )
