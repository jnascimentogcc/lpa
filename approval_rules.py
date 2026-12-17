"""Approval exceptions are computed from trusted browser observations only."""

import hashlib
import json
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from urllib.parse import parse_qsl, urlsplit

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, HttpUrl, StrictBool

import catalog

router = APIRouter(prefix="/api/approval-exceptions")


def initialize(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS approval_exceptions(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        action_id INTEGER NOT NULL REFERENCES actions(id) ON DELETE CASCADE,
        origin TEXT NOT NULL, operation_type TEXT NOT NULL, method TEXT NOT NULL,
        content_type TEXT NOT NULL, button TEXT NOT NULL, signature TEXT NOT NULL,
        field_names TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL, last_used_at TEXT, usage_count INTEGER NOT NULL DEFAULT 0,
        UNIQUE(action_id,origin,signature)
    );
    CREATE TRIGGER IF NOT EXISTS invalidate_action_rules AFTER UPDATE ON actions
    WHEN OLD.goal IS NOT NEW.goal OR OLD.criterion IS NOT NEW.criterion OR OLD.site_id IS NOT NEW.site_id
    BEGIN DELETE FROM approval_exceptions WHERE action_id=OLD.id; END;
    CREATE TRIGGER IF NOT EXISTS invalidate_site_rules AFTER UPDATE ON sites
    WHEN OLD.url IS NOT NEW.url
    BEGIN DELETE FROM approval_exceptions WHERE action_id IN
        (SELECT id FROM actions WHERE site_id=OLD.id); END;
    """)


def normalized_origin(url):
    parsed = HttpUrl(url)
    if parsed.username or parsed.password or not parsed.host:
        raise ValueError
    port = parsed.port
    default = 443 if parsed.scheme == "https" else 80
    return f"{parsed.scheme}://{parsed.host}" + (f":{port}" if port != default else "")


def safe_name(name):
    # Reject dynamic keys that look like values, URLs, credentials or opaque IDs.
    return bool(
        re.fullmatch(r"[^\W\d][\w .\[\]-]{0,79}", name)
        and not re.search(r"\d{6}|[a-fA-F0-9]{20}", name)
    )


def pairs(text):
    if re.search(r"%(?![a-fA-F0-9]{2})", text):
        raise ValueError
    return sorted(
        k
        for k, _ in parse_qsl(
            text,
            keep_blank_values=True,
            strict_parsing=True,
            errors="strict",
            max_num_fields=512,
        )
    )


def unique_object(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError
    return result


def json_fields(value, path=()):
    if isinstance(value, dict):
        if not value:
            raise ValueError
        for key, child in value.items():
            if not safe_name(key):
                raise ValueError
            yield from json_fields(child, (*path, key))
    elif isinstance(value, list):
        if not value:
            raise ValueError
        for index, child in enumerate(value):
            yield from json_fields(child, (*path, index))
    elif path:
        yield path
    else:
        raise ValueError


def operation(url, kind, method, content_type, button, names, structure):
    if not names or not all(safe_name(n) for n in names):
        return None
    if kind == "interface" and not safe_name(button):
        return None
    signature = hashlib.sha256(
        json.dumps(
            [kind, method, content_type, button, structure], sort_keys=True
        ).encode()
    ).hexdigest()
    return {
        "origin": normalized_origin(url),
        "operation_type": kind,
        "method": method,
        "content_type": content_type,
        "button": button,
        "field_names": sorted(set(names)),
        "signature": signature,
    }


def network_operation(req):
    # Never infer a permission from the redacted or abbreviated preview.
    try:
        body = req.post_data_buffer or b""
        if len(body) > 32000 or req.method not in {"POST", "PUT", "PATCH", "DELETE"}:
            return None
        headers = req.headers
        if headers.get("content-encoding", "identity") != "identity":
            return None
        if int(headers.get("content-length", len(body))) != len(body):
            return None
        mime = headers.get("content-type", "").split(";")[0].strip().lower()
        query = pairs(urlsplit(req.url).query)
        if not body:
            # A POST can carry every field in the query string. Distinguish it
            # from an opaque stream, and never store the query values.
            if (
                not query
                or "transfer-encoding" in headers
                or mime
                not in {
                    "",
                    "text/plain",
                    "application/json",
                    "application/x-www-form-urlencoded",
                }
            ):
                return None
            return operation(
                req.url, "network", req.method, mime, "", query, [query, []]
            )
        if mime == "application/json" or (
            mime.startswith("application/") and mime.endswith("+json")
        ):
            data = json.loads(
                body.decode("utf-8"),
                object_pairs_hook=unique_object,
                parse_constant=reject_constant,
            )
            if not isinstance(data, (dict, list)):
                return None
            paths = sorted(json_fields(data), key=json.dumps)
            fields = [".".join(map(str, p)) for p in paths]
        elif mime == "application/x-www-form-urlencoded":
            paths = fields = pairs(body.decode("utf-8"))
        else:
            return None
        return operation(
            req.url, "network", req.method, mime, "", fields, [query, paths]
        )
    except (ValueError, RecursionError, OverflowError):
        return None


def reject_constant(_):
    raise ValueError


def form_operation(url, field, names):
    if not names:
        return None
    try:
        return operation(
            url,
            "interface",
            field.get("submitMethod", ""),
            "",
            " ".join(field["label"].split()),
            names,
            sorted(names),
        )
    except ValueError:
        return None


def now():
    return datetime.now(UTC).isoformat()


class Scope:
    """Only rules enabled at launch can be used, subject to a fresh DB check."""

    def __init__(self, path, action_id, definition, ids):
        self.path = path
        self.action_id = action_id
        self.definition = definition
        self.ids = ids

    @staticmethod
    def read(db, key):
        row = db.execute(
            """SELECT a.site_id,s.url,a.goal,coalesce(a.criterion,'') AS criterion,
            s.name AS site_name,a.name AS action_name
            FROM actions a JOIN sites s ON s.id=a.site_id
            WHERE a.id=? AND a.active AND s.active""",
            (key,),
        ).fetchone()
        return dict(row) if row else None

    @classmethod
    def bind(cls, path, db, key, url, goal, criterion):
        row = cls.read(db, key)
        if not row or (row["url"], row["goal"], row["criterion"]) != (
            url,
            goal,
            criterion or "",
        ):
            return None
        ids = {
            r[0]
            for r in db.execute(
                "SELECT id FROM approval_exceptions WHERE action_id=? AND active",
                (key,),
            )
        }
        return cls(path, key, row, ids)

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            yield db

    def valid(self, db):
        row = self.read(db, self.action_id)
        return bool(
            row
            and all(
                row[k] == self.definition[k]
                for k in ("site_id", "url", "goal", "criterion")
            )
        )

    def match(self, op):
        with self.connect() as db:
            if not self.valid(db):
                return False, None
            row = db.execute(
                """SELECT id FROM approval_exceptions WHERE
                 action_id=? AND origin=? AND signature=? AND active""",
                (self.action_id, op["origin"], op["signature"]),
            ).fetchone()
            return True, row[0] if row and row[0] in self.ids else None

    def remember(self, op):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self.valid(db):
                return None
            return store_operation(db, self.action_id, op)

    def count(self, key):
        with self.connect() as db:
            db.execute(
                "UPDATE approval_exceptions SET usage_count=usage_count+1,last_used_at=? WHERE id=? AND action_id=?",
                (now(), key, self.action_id),
            )


def store_operation(db, action_id, op):
    return db.execute(
        """INSERT INTO approval_exceptions
        (action_id,origin,operation_type,method,content_type,button,signature,field_names,created_at)
        VALUES (:action_id,:origin,:operation_type,:method,:content_type,:button,:signature,:field_names,:created_at)
        ON CONFLICT(action_id,origin,signature) DO UPDATE SET active=1 RETURNING id""",
        {
            **op,
            "action_id": action_id,
            "field_names": json.dumps(op["field_names"]),
            "created_at": now(),
        },
    ).fetchone()[0]


SELECT = """SELECT e.*,a.name AS action_name,s.name AS site_name,s.id AS site_id
         FROM approval_exceptions e JOIN actions a ON a.id=e.action_id JOIN sites s ON s.id=a.site_id"""


def public(row):
    if not row:
        raise HTTPException(404, "Exceção inexistente.")
    data = dict(row)
    data.pop("signature")
    return {
        **data,
        "active": bool(data["active"]),
        "field_names": json.loads(data["field_names"]),
    }


def panel(request: Request):
    if (
        not request.app.state.access.enabled
        or request.state.role != "panel"
        or not request.app.state.access.panel(request)
    ):
        raise HTTPException(403, "Inicia sessão no painel para gerir exceções.")


@router.get("")
def listing(
    request: Request,
    db: catalog.DB,
    active: bool | None = None,
    action_id: int | None = None,
    site_id: int | None = None,
    q: str = "",
):
    panel(request)
    rows = db.execute(
        SELECT
        + """ WHERE (:active IS NULL OR e.active=:active)
        AND (:action IS NULL OR a.id=:action) AND (:site IS NULL OR s.id=:site) ORDER BY e.id DESC""",
        {"active": active, "action": action_id, "site": site_id},
    )
    return [
        public(r)
        for r in rows
        if q.casefold()
        in " ".join(
            r[k]
            for k in (
                "action_name",
                "site_name",
                "origin",
                "method",
                "button",
                "field_names",
            )
        ).casefold()
    ]


@router.get("/{key}")
def detail(key: int, request: Request, db: catalog.DB):
    panel(request)
    return public(db.execute(SELECT + " WHERE e.id=?", (key,)).fetchone())


class Switch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    active: StrictBool


@router.patch("/{key}")
def toggle(key: int, body: Switch, request: Request, db: catalog.DB):
    panel(request)
    with db:
        db.execute(
            "UPDATE approval_exceptions SET active=? WHERE id=?", (body.active, key)
        )
        return detail(key, request, db)


@router.delete("/{key}", status_code=204)
def remove(key: int, request: Request, db: catalog.DB):
    panel(request)
    with db:
        if not db.execute(
            "DELETE FROM approval_exceptions WHERE id=?", (key,)
        ).rowcount:
            raise HTTPException(404, "Exceção inexistente.")


class Batch(BaseModel):
    ids: list[int]
    action: str


@router.post("/batch")
def batch(body: Batch, request: Request, db: catalog.DB):
    panel(request)
    if body.action not in ("Ativar", "Desativar", "Eliminar") or not body.ids:
        raise HTTPException(422, "Operação inválida.")
    with db:
        db.execute("BEGIN IMMEDIATE")
        rows = [detail(key, request, db) for key in set(body.ids)]
        if len({(row["action_id"], row["origin"]) for row in rows}) != 1:
            raise HTTPException(409, "Grupo inválido.")
        for row in rows:
            if body.action == "Eliminar":
                db.execute("DELETE FROM approval_exceptions WHERE id=?", (row["id"],))
            else:
                db.execute(
                    "UPDATE approval_exceptions SET active=? WHERE id=?",
                    (body.action == "Ativar", row["id"]),
                )
    return {"ok": True}
