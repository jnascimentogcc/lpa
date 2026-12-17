"""Local reusable instructions. No execution side effects."""

import re
import sqlite3
import unicodedata
from contextlib import closing
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from webguard import valid_url

router = APIRouter(prefix="/api")


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS sites(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL, slug TEXT NOT NULL UNIQUE,
            url TEXT NOT NULL, description TEXT NOT NULL,
            active INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS actions(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            site_id INTEGER NOT NULL REFERENCES sites(id) ON DELETE RESTRICT,
            name TEXT NOT NULL, slug TEXT NOT NULL,
            goal TEXT NOT NULL, criterion TEXT,
            active INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            UNIQUE(site_id, slug)
        );
    """)


class Entry(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    slug: str | None = Field(default=None, max_length=120)
    active: bool = True


class Site(Entry):
    url: str
    description: str = Field(default="", max_length=1000)


class Action(Entry):
    site_id: int
    goal: str = Field(min_length=1, max_length=3000)
    criterion: str | None = Field(default=None, max_length=2000)


def connection(request: Request):
    with closing(sqlite3.connect(request.app.state.db, check_same_thread=False)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        yield db


DB = Annotated[sqlite3.Connection, Depends(connection)]


def record(row):
    if not row:
        raise HTTPException(404, "Registo inexistente.")
    return {**row, "active": bool(row["active"])}


def find(db, table, key):
    return record(db.execute(f"SELECT * FROM {table} WHERE id=?", (key,)).fetchone())


def save(db, body, key=None):
    table = "sites" if isinstance(body, Site) else "actions"
    if table == "sites" and not valid_url(body.url):
        raise HTTPException(422, "URL inicial inválido ou não autorizado.")
    data = body.model_dump()
    now = datetime.now(UTC).isoformat()
    with db:
        db.execute("BEGIN IMMEDIATE")
        old = find(db, table, key) if key is not None else None
        source = (
            body.slug if body.slug is not None else (old["slug"] if old else body.name)
        )
        normalized = unicodedata.normalize("NFD", source.lower())
        slug = re.sub(
            "[^a-z0-9]+",
            "-",
            "".join(c for c in normalized if not unicodedata.combining(c)),
        ).strip("-")
        if not slug:
            raise HTTPException(422, "Indica um slug com letras ou números.")
        data.update(slug=slug, updated_at=now)
        try:
            if old:
                fields = ",".join(f"{k}=?" for k in data)
                db.execute(
                    f"UPDATE {table} SET {fields} WHERE id=?", (*data.values(), key)
                )
            else:
                data["created_at"] = now
                values = ",".join("?" for _ in data)
                key = db.execute(
                    f"INSERT INTO {table} ({','.join(data)}) VALUES ({values})",
                    tuple(data.values()),
                ).lastrowid
        except sqlite3.IntegrityError as exc:
            if exc.sqlite_errorname == "SQLITE_CONSTRAINT_FOREIGNKEY":
                raise HTTPException(422, "Escolhe um site existente.") from exc
            raise HTTPException(409, "Já existe um registo com este slug.") from exc
        return find(db, table, key)


def remove(db, table, key):
    with db:
        try:
            if not db.execute(f"DELETE FROM {table} WHERE id=?", (key,)).rowcount:
                raise HTTPException(404, "Registo inexistente.")
        except sqlite3.IntegrityError as exc:
            raise HTTPException(
                409, "Remove ou transfere primeiro as ações deste site."
            ) from exc


@router.get("/sites")
def sites(db: DB):
    return [
        record(row)
        for row in db.execute("SELECT * FROM sites ORDER BY name COLLATE NOCASE")
    ]


@router.get("/sites/{id}")
def site(id: int, db: DB):
    return find(db, "sites", id)


@router.post("/sites", status_code=201)
def create_site(body: Site, db: DB):
    return save(db, body)


@router.put("/sites/{id}")
def update_site(id: int, body: Site, db: DB):
    return save(db, body, id)


@router.delete("/sites/{id}", status_code=204)
def delete_site(id: int, db: DB):
    remove(db, "sites", id)


@router.get("/actions")
def actions(db: DB, site_id: int | None = None):
    rows = db.execute(
        "SELECT * FROM actions WHERE ? IS NULL OR site_id=? ORDER BY name COLLATE NOCASE",
        (site_id, site_id),
    )
    return [record(row) for row in rows]


@router.get("/actions/{id}")
def action(id: int, db: DB):
    return find(db, "actions", id)


@router.post("/actions", status_code=201)
def create_action(body: Action, db: DB):
    return save(db, body)


@router.put("/actions/{id}")
def update_action(id: int, body: Action, db: DB):
    return save(db, body, id)


@router.delete("/actions/{id}", status_code=204)
def delete_action(id: int, db: DB):
    remove(db, "actions", id)


@router.get("/catalog/{site_slug}/{action_slug}")
def resolve(site_slug: str, action_slug: str, db: DB):
    with db:
        db.execute("BEGIN")
        row = db.execute(
            """SELECT a.* FROM actions a JOIN sites s ON a.site_id=s.id
          WHERE s.slug=? AND a.slug=? AND s.active AND a.active""",
            (site_slug, action_slug),
        ).fetchone()
        if not row:
            raise HTTPException(404, "O site ou a ação não existe ou está inativo.")
        return {"site": find(db, "sites", row["site_id"]), "action": record(row)}
