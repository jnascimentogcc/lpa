"""Network blocks and redacted observations for the local panel."""

import json
import re
import sqlite3
import time
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

import approval_rules as approvals
import catalog
from webguard import valid_url

router = APIRouter(prefix="/api", dependencies=[Depends(approvals.panel)])
catalog_data = json.loads(
    Path(__file__).with_name("block_catalog.json").read_text(encoding="utf8")
)


def safe_path(path):
    if len(path) > 300 or re.search(
        r"[^a-zA-Z0-9._/-]|\d{5}|[a-fA-F0-9]{8}-[a-fA-F0-9]{4}-|[a-fA-F0-9]{12}|[A-Za-z0-9_-]{30}|/(token|session|reset|users?|clientes?|accounts?|auth|password|invite|secret|email|profile|telefone|api-key|bearer|login|contactos?)/.",
        path,
        re.IGNORECASE,
    ):
        return None
    return path or "/"


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=150)
    domain: str
    path: str = ""
    match: Literal["exact", "prefix"] = "exact"
    subdomains: bool = False
    category: str = Field(default="Outro", min_length=1, max_length=60)
    method: str = Field(default="*", pattern=r"^(\*|[A-Z]{1,20})$")
    description: str = Field(default="", max_length=500)
    site_id: int | None = None
    action_id: int | None = None
    active: bool = True

    @model_validator(mode="after")
    def normalize(self):
        url = self.domain if "://" in self.domain else "https://" + self.domain
        if not valid_url(url) or not urlsplit(url).hostname:
            raise ValueError("Domínio inválido")
        parsed = urlsplit(url)
        self.domain = parsed.hostname.encode("idna").decode().rstrip(".")
        if (
            not re.fullmatch(r"[a-z0-9.-]+", self.domain)
            or ".." in self.domain
            or (self.subdomains and "." not in self.domain)
        ):
            raise ValueError("Domínio inválido")
        self.path = self.path or parsed.path
        if self.path and (not self.path.startswith("/") or not safe_path(self.path)):
            raise ValueError("Caminho inválido ou sensível")
        if self.match == "exact" and self.path:
            self.path = self.path.rstrip("/") or "/"
        if not self.path:
            self.match = "exact"
        if self.site_id is not None and self.action_id is not None:
            raise ValueError("Âmbito inválido")
        return self

    def matches(self, host, path, method, site, action):
        return (
            (self.site_id is None or self.site_id == site)
            and (self.action_id is None or self.action_id == action)
            and self.method in ("*", method)
            and (
                self.domain == host
                or self.subdomains
                and host.endswith("." + self.domain)
            )
            and (
                not self.path
                or (
                    path.startswith(self.path)
                    if self.match == "prefix"
                    else (path.rstrip("/") or "/") == self.path
                )
            )
        )

    def identity(self):
        return self.model_dump_json(
            exclude={"active", "description", "name", "category"}
        )


defaults = {}
for item in catalog_data["rules"]:
    rule = Rule(name=item["domain"], **item)
    defaults[rule.identity()] = rule


def initialize(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS network_block_rules(
      id INTEGER PRIMARY KEY AUTOINCREMENT, system_key TEXT UNIQUE, version INTEGER,
      identity TEXT UNIQUE NOT NULL, config TEXT NOT NULL,
      site_id INTEGER REFERENCES sites(id) ON DELETE CASCADE,
      action_id INTEGER REFERENCES actions(id) ON DELETE CASCADE,
      usage_count INTEGER DEFAULT 0, last_used_at REAL);
    CREATE TABLE IF NOT EXISTS observed_requests(
      id INTEGER PRIMARY KEY AUTOINCREMENT, seen REAL NOT NULL, origin TEXT NOT NULL,
      path TEXT, method TEXT, decision TEXT, rule_id INTEGER,
      action_id INTEGER REFERENCES actions(id) ON DELETE CASCADE, operation TEXT);
    CREATE INDEX IF NOT EXISTS observed_time ON observed_requests(seen);
    CREATE TRIGGER IF NOT EXISTS clear_observed_action AFTER UPDATE ON actions
    WHEN OLD.goal IS NOT NEW.goal OR OLD.criterion IS NOT NEW.criterion OR OLD.site_id IS NOT NEW.site_id
    BEGIN DELETE FROM observed_requests WHERE action_id=OLD.id; END;
    CREATE TRIGGER IF NOT EXISTS clear_observed_site AFTER UPDATE ON sites WHEN OLD.url IS NOT NEW.url
    BEGIN DELETE FROM observed_requests WHERE action_id IN (SELECT id FROM actions WHERE site_id=OLD.id); END;
    """)
    db.executemany(
        "INSERT OR IGNORE INTO network_block_rules(system_key,version,identity,config) VALUES(?,?,?,?)",
        [
            (key, catalog_data["version"], key, r.model_dump_json())
            for key, r in defaults.items()
        ],
    )
    prune(db)


def prune(db):
    db.execute(
        "DELETE FROM observed_requests WHERE seen < ?", (time.time() - 30 * 86400,)
    )


def public(row):
    if not row:
        raise HTTPException(404, "Bloqueio inexistente.")
    return dict(
        **json.loads(row["config"]),
        id=row["id"],
        system=bool(row["system_key"]),
        usage_count=row["usage_count"],
        last_used_at=row["last_used_at"],
    )


def save(db, rule, key=None, reuse=False):
    existing = db.execute(
        "SELECT * FROM network_block_rules WHERE identity=?", (rule.identity(),)
    ).fetchone()
    if existing and existing["id"] != key:
        if not reuse:
            raise HTTPException(
                409,
                f"Já existe o bloqueio #{existing['id']} · {json.loads(existing['config'])['name']}.",
            )
        rule = Rule.model_validate_json(existing["config"])
        rule.active = True
        key = existing["id"]
    values = (rule.model_dump_json(), rule.identity(), rule.site_id, rule.action_id)
    try:
        if key is None:
            key = db.execute(
                "INSERT INTO network_block_rules(config,identity,site_id,action_id) VALUES(?,?,?,?)",
                values,
            ).lastrowid
        else:
            db.execute(
                "UPDATE network_block_rules SET config=?,identity=?,site_id=?,action_id=? WHERE id=?",
                (*values, key),
            )
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Verifica o âmbito e as regras existentes.")
    return detail(key, db)


@router.get("/block-rules")
def listing(db: catalog.DB):
    return [
        public(r)
        for r in db.execute("SELECT * FROM network_block_rules ORDER BY id DESC")
    ]


@router.post("/block-rules", status_code=201)
def create(body: Rule, db: catalog.DB):
    with db:
        db.execute("BEGIN IMMEDIATE")
        return save(db, body)


class Preview(BaseModel):
    rule: Rule
    url: str
    method: str = "POST"
    site_id: int | None = None
    action_id: int | None = None


@router.post("/block-rules/preview")
def preview(body: Preview):
    if not valid_url(body.url):
        raise HTTPException(422, "URL inválido.")
    url = urlsplit(body.url)
    return {
        "matches": body.rule.matches(
            url.hostname.rstrip("."),
            url.path or "/",
            body.method,
            body.site_id,
            body.action_id,
        )
    }


@router.get("/block-rules/{key}")
def detail(key: int, db: catalog.DB):
    return public(
        db.execute("SELECT * FROM network_block_rules WHERE id=?", (key,)).fetchone()
    )


@router.put("/block-rules/{key}")
def update(key: int, body: Rule, db: catalog.DB):
    with db:
        db.execute("BEGIN IMMEDIATE")
        detail(key, db)
        return save(db, body, key)


@router.patch("/block-rules/{key}")
def toggle(key: int, body: approvals.Switch, db: catalog.DB):
    with db:
        db.execute("BEGIN IMMEDIATE")
        detail(key, db)
        db.execute(
            "UPDATE network_block_rules SET config=json_set(config,'$.active',json(?)) WHERE id=?",
            (json.dumps(body.active), key),
        )
        return detail(key, db)


@router.delete("/block-rules/{key}", status_code=204)
def delete(key: int, db: catalog.DB):
    with db:
        db.execute("BEGIN IMMEDIATE")
        if detail(key, db)["system"]:
            raise HTTPException(409, "Desativa a regra de sistema.")
        db.execute("DELETE FROM network_block_rules WHERE id=?", (key,))


@router.post("/block-rules/{key}/restore")
def restore(key: int, db: catalog.DB):
    with db:
        db.execute("BEGIN IMMEDIATE")
        if not detail(key, db)["system"]:
            raise HTTPException(409, "A regra é manual.")
        original = db.execute(
            "SELECT system_key FROM network_block_rules WHERE id=?", (key,)
        ).fetchone()[0]
        return save(db, defaults[original], key)


@router.get("/observed-requests")
def observed(db: catalog.DB):
    with db:
        prune(db)
    counts = dict(
        db.execute(
            "SELECT decision,count(*) FROM observed_requests WHERE seen>=? GROUP BY decision",
            (time.time() - 86400,),
        )
    )
    items = []
    for row in db.execute("""SELECT max(o.id) id, max(seen) last_seen,count(*) occurrences, origin,path,method,
        decision,rule_id,o.action_id,operation,a.name action_name,s.name site_name,a.active AND s.active eligible
        FROM observed_requests o LEFT JOIN actions a ON a.id=o.action_id LEFT JOIN sites s ON s.id=a.site_id
        GROUP BY origin,path,method,decision,rule_id,o.action_id,operation ORDER BY last_seen DESC"""):
        item = dict(row)
        op = json.loads(item.pop("operation") or "{}")
        item["eligible"] = bool(item["eligible"] and op)
        item["field_names"] = op.get("field_names", [])
        item["content_type"] = op.get("content_type", "")
        items.append(item)
    return {"counts": counts, "items": items}


@router.post("/observed-requests/{key}/approve")
def authorize(key: int, db: catalog.DB):
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT * FROM observed_requests WHERE id=? AND seen>=?",
            (key, time.time() - 30 * 86400),
        ).fetchone()
        if (
            not row
            or not row["operation"]
            or not approvals.Scope.read(db, row["action_id"])
        ):
            raise HTTPException(409, "Operação indisponível para aprovação automática.")
        return {
            "id": approvals.store_operation(
                db, row["action_id"], json.loads(row["operation"])
            )
        }


def target(req, scope):
    parsed = urlsplit(req.url)
    data = {
        "domain": parsed.hostname.rstrip("."),
        "path": safe_path(parsed.path),
        "method": req.method,
    }
    if scope:
        data.update(
            site_name=scope.definition["site_name"],
            action_name=scope.definition["action_name"],
        )
    return data


class Policy:
    def __init__(self, db=None, run=None, site_id=None):
        self.db = db
        self.run = run
        self.scope = run.scope if run else None
        self.site_id = self.scope.definition["site_id"] if self.scope else site_id
        self.action_id = self.scope.action_id if self.scope else None
        self.rules = list(enumerate(defaults.values(), 1))
        self.version = None
        self.pending = None

    def blocked(self, req):
        # data_version changes when the panel writes through another connection.
        if self.db:
            version = self.db.execute("PRAGMA data_version").fetchone()[0]
            if version != self.version:
                self.rules = [
                    (key, Rule.model_validate_json(config))
                    for key, config in self.db.execute(
                        "SELECT id,config FROM network_block_rules WHERE json_extract(config,'$.active') ORDER BY action_id IS NOT NULL DESC,site_id IS NOT NULL DESC,id DESC"
                    )
                ]
                self.version = version
        url = urlsplit(req.url)
        for key, rule in self.rules:
            if rule.matches(
                url.hostname.rstrip("."),
                url.path or "/",
                req.method,
                self.site_id,
                self.action_id,
            ):
                self.record(req, "blocked", key)
                return True
        return False

    def remember(self, data, extent, scope):
        if extent == "path" and not data["path"]:
            raise HTTPException(422, "Escolhe o domínio para este caminho oculto.")
        if ":" in data["domain"] or (
            extent == "subdomains" and "." not in data["domain"]
        ):
            raise HTTPException(422, "Escolhe um domínio válido para o bloqueio.")
        rule = Rule(
            name=data["domain"],
            domain=data["domain"],
            path=data["path"] if extent == "path" else "",
            subdomains=extent == "subdomains",
            site_id=self.site_id if scope == "site" else None,
            action_id=self.action_id if scope == "action" else None,
        )
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if scope != "global" and not (self.scope and self.scope.valid(self.db)):
                raise HTTPException(409, "Âmbito indisponível.")
            save(self.db, rule, reuse=True)
        self.version = None

    def record(self, req, decision, key=None):
        if not self.db:
            return
        now = time.time()
        data = target(req, self.scope)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            prune(self.db)
            action = (
                self.action_id if self.scope and self.scope.valid(self.db) else None
            )
            op = approvals.network_operation(req) if action else None
            if key:
                self.db.execute(
                    "UPDATE network_block_rules SET usage_count=usage_count+1,last_used_at=? WHERE id=?",
                    (now, key),
                )
            if self.pending and self.pending[0] is req:
                self.db.execute(
                    "UPDATE observed_requests SET decision=?,rule_id=?,seen=? WHERE id=?",
                    (decision, key, now, self.pending[1]),
                )
                self.pending = None
            else:
                cursor = self.db.execute(
                    """INSERT INTO observed_requests(seen,origin,path,method,decision,rule_id,action_id,operation)
                    VALUES(?,?,?,?,?,?,?,?)""",
                    (
                        now,
                        approvals.normalized_origin(req.url),
                        data["path"],
                        req.method,
                        decision,
                        key,
                        action,
                        json.dumps(op) if op else None,
                    ),
                )
                if decision == "review":
                    self.pending = (req, cursor.lastrowid)
        if decision == "blocked":
            summary = self.run.data.setdefault("blocked", {})
            label = data["domain"] + (f" · #{key}" if key else " · Manual")
            summary[label] = summary.get(label, 0) + 1
