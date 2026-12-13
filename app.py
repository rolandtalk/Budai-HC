"""Budai event monitor: receives HC2 reports, previews, and forwards flow deltas."""
from __future__ import annotations

import asyncio
import http.client
import hmac
import json
import os
import re
import sqlite3
import time
import urllib.error
import urllib.request
from contextlib import asynccontextmanager, contextmanager
from html import escape
from pathlib import Path
from typing import Literal
from urllib.parse import urlencode

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from operator_auth import (
    GoogleOperatorAuth, LOGIN_COOKIE, LOGIN_SECONDS, OWNER_COOKIE, SESSION_SECONDS, SITE_ORIGIN,
)


ROOT = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("BUDAI_HC_DB", ROOT / "budai-hc.db")).expanduser()
PREVIEW_DIR = Path(os.environ.get("BUDAI_PREVIEW_DIR", ROOT / "previews")).expanduser()
STAT_URL = os.environ.get("BUDAI_STAT_URL", "http://127.0.0.1:8310").rstrip("/")
EDGE_KEYS = json.loads(os.environ.get("BUDAI_EDGE_KEYS_JSON", "{}"))
STAT_KEYS = json.loads(os.environ.get("BUDAI_STAT_KEYS_JSON", "{}"))
ALLOWED_SOURCES = ("ropi-ccb3", "ropione-ccb2", "ropitwo")
SOURCE_ID_PATTERN = "^(?:" + "|".join(re.escape(source_id) for source_id in ALLOWED_SOURCES) + ")$"
MAX_PREVIEW_BYTES = 2_500_000
TRAFFIC_SCRIPTS = {"chart.umd.min.js", "chartjs-adapter.min.js", "traffic.js"}
STAT_RESPONSE_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
OPERATOR_CACHE_HEADERS = {"Cache-Control": "private, no-store", "Vary": "Cookie"}
COOKIE_OPTIONS = {"secure": True, "httponly": True, "samesite": "lax", "path": "/"}
OPERATOR_BLOCK = re.compile(r"<!-- OPERATOR:START -->(.*?)<!-- OPERATOR:END -->", re.DOTALL)
INDEX_TEMPLATE = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
PUBLIC_INDEX = OPERATOR_BLOCK.sub("", INDEX_TEMPLATE)
OPERATOR_INDEX = OPERATOR_BLOCK.sub(r"\1", INDEX_TEMPLATE)
LOGIN_PAGE = (ROOT / "static" / "operator.html").read_text(encoding="utf-8")
operator_auth = GoogleOperatorAuth.from_environment()


class NoStatRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


stat_reader = urllib.request.build_opener(NoStatRedirect)

SCHEMA = """
CREATE TABLE IF NOT EXISTS reports (
    event_id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    observed_at INTEGER NOT NULL,
    received_at INTEGER NOT NULL,
    a_to_b INTEGER NOT NULL,
    b_to_a INTEGER NOT NULL,
    a_to_b_delta INTEGER NOT NULL,
    b_to_a_delta INTEGER NOT NULL,
    people INTEGER NOT NULL,
    fps REAL NOT NULL,
    processing_ms REAL,
    camera_online INTEGER NOT NULL,
    hc2_online INTEGER NOT NULL,
    accelerator TEXT,
    model TEXT,
    camera TEXT,
    forwarded INTEGER NOT NULL DEFAULT 0,
    forward_error TEXT
);
CREATE INDEX IF NOT EXISTS reports_pending ON reports(forwarded, observed_at);
CREATE TABLE IF NOT EXISTS latest (
    source_id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL,
    observed_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS previews (
    source_id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL,
    captured_at INTEGER NOT NULL,
    size INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS preview_rotations (
    source_id TEXT PRIMARY KEY,
    rotation INTEGER NOT NULL CHECK(rotation IN (0, 90, 180, 270)),
    observed_at INTEGER NOT NULL
);
"""


@contextmanager
def db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DB_PATH, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    try:
        yield connection
        connection.commit()
    finally:
        connection.close()


with db() as connection:
    connection.executescript(SCHEMA)
PREVIEW_DIR.mkdir(parents=True, exist_ok=True)


class EdgeReport(BaseModel):
    source_id: str = Field(pattern=SOURCE_ID_PATTERN)
    event_id: str = Field(min_length=8, max_length=180)
    observed_at: int
    a_to_b: int = Field(ge=0)
    b_to_a: int = Field(ge=0)
    a_to_b_delta: int = Field(ge=0, le=100_000)
    b_to_a_delta: int = Field(ge=0, le=100_000)
    people: int = Field(ge=0)
    fps: float = Field(ge=0)
    processing_ms: float | None = Field(default=None, ge=0)
    camera_online: bool = True
    hc2_online: bool = True
    accelerator: str = "Hailo-8"
    model: str = "YOLOv8s"
    camera: str = "Camera carrier"
    preview_rotation: Literal[0, 90, 180, 270] | None = None


def authorize(source_id: str, api_key: str) -> None:
    expected = str(EDGE_KEYS.get(source_id, ""))
    if not expected or not hmac.compare_digest(expected, api_key):
        raise HTTPException(401, "Invalid source API key")


def forward_one(row: sqlite3.Row) -> None:
    key = str(STAT_KEYS.get(row["source_id"], ""))
    if not key:
        raise RuntimeError(f"No statistics key configured for {row['source_id']}")
    payload = json.dumps({
        "event_id": row["event_id"],
        "a_to_b": row["a_to_b_delta"],
        "b_to_a": row["b_to_a_delta"],
        "ts": row["observed_at"],
    }).encode()
    request = urllib.request.Request(
        f"{STAT_URL}/api/ingest",
        data=payload,
        headers={"Content-Type": "application/json", "X-API-Key": key},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        if response.status != 200:
            raise RuntimeError(f"Budai Stats returned HTTP {response.status}")


async def forwarding_loop() -> None:
    while True:
        with db() as connection:
            pending = connection.execute(
                "SELECT * FROM reports WHERE forwarded = 0 ORDER BY observed_at LIMIT 100"
            ).fetchall()
        for row in pending:
            try:
                await asyncio.to_thread(forward_one, row)
            except Exception as error:
                with db() as connection:
                    connection.execute(
                        "UPDATE reports SET forward_error = ? WHERE event_id = ?",
                        (f"{type(error).__name__}: {error}"[:500], row["event_id"]),
                    )
            else:
                with db() as connection:
                    connection.execute(
                        "UPDATE reports SET forwarded = 1, forward_error = NULL WHERE event_id = ?",
                        (row["event_id"],),
                    )
        await asyncio.sleep(5)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    task = asyncio.create_task(forwarding_loop())
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


app = FastAPI(title="Budai Human Counts", docs_url=None, redoc_url=None, lifespan=lifespan)


@app.post("/api/edge/report")
def edge_report(body: EdgeReport, x_api_key: str = Header(default="")):
    authorize(body.source_id, x_api_key)
    now = int(time.time())
    if body.observed_at > now + 300 or body.observed_at < now - 30 * 86400:
        raise HTTPException(400, "observed_at outside accepted window")
    values = body.model_dump()
    with db() as connection:
        inserted = connection.execute(
            """INSERT OR IGNORE INTO reports(
                event_id, source_id, observed_at, received_at, a_to_b, b_to_a,
                a_to_b_delta, b_to_a_delta, people, fps, processing_ms,
                camera_online, hc2_online, accelerator, model, camera
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                body.event_id, body.source_id, body.observed_at, now, body.a_to_b, body.b_to_a,
                body.a_to_b_delta, body.b_to_a_delta, body.people, body.fps, body.processing_ms,
                int(body.camera_online), int(body.hc2_online), body.accelerator, body.model, body.camera,
            ),
        ).rowcount
        if inserted and body.source_id in ("ropione-ccb2", "ropi-ccb3") and body.preview_rotation is not None:
            connection.execute(
                """INSERT INTO preview_rotations(source_id, rotation, observed_at) VALUES(?,?,?)
                   ON CONFLICT(source_id) DO UPDATE SET rotation=excluded.rotation, observed_at=excluded.observed_at
                   WHERE excluded.observed_at >= preview_rotations.observed_at""",
                (body.source_id, body.preview_rotation, body.observed_at),
            )
        latest = connection.execute(
            "SELECT observed_at FROM latest WHERE source_id = ?", (body.source_id,)
        ).fetchone()
        if latest is None or body.observed_at >= latest["observed_at"]:
            connection.execute(
                """INSERT INTO latest(source_id, event_id, observed_at) VALUES(?,?,?)
                   ON CONFLICT(source_id) DO UPDATE SET event_id=excluded.event_id, observed_at=excluded.observed_at""",
                (body.source_id, body.event_id, body.observed_at),
            )
    return {"ok": True, "duplicate": not bool(inserted), "event_id": values["event_id"]}


@app.post("/api/edge/preview")
async def edge_preview(
    request: Request,
    source_id: str = Query(pattern=SOURCE_ID_PATTERN),
    event_id: str = Query(min_length=8, max_length=180),
    x_api_key: str = Header(default=""),
):
    authorize(source_id, x_api_key)
    content = await request.body()
    if not content.startswith(b"\xff\xd8") or not content.endswith(b"\xff\xd9"):
        raise HTTPException(400, "Preview must be a JPEG")
    if len(content) > MAX_PREVIEW_BYTES:
        raise HTTPException(413, "Preview is too large")
    destination = PREVIEW_DIR / f"{source_id}.jpg"
    temporary = destination.with_suffix(".tmp")
    temporary.write_bytes(content)
    temporary.replace(destination)
    now = int(time.time())
    with db() as connection:
        connection.execute(
            """INSERT INTO previews(source_id, event_id, captured_at, size) VALUES(?,?,?,?)
               ON CONFLICT(source_id) DO UPDATE SET event_id=excluded.event_id,
                 captured_at=excluded.captured_at, size=excluded.size""",
            (source_id, event_id, now, len(content)),
        )
    return {"ok": True, "source_id": source_id, "size": len(content)}


@app.get("/api/status")
def status():
    now = int(time.time())
    output = {}
    with db() as connection:
        rotations = dict(connection.execute("SELECT source_id, rotation FROM preview_rotations"))
        for source_id in ALLOWED_SOURCES:
            report = connection.execute(
                """SELECT r.* FROM latest l JOIN reports r ON r.event_id = l.event_id
                   WHERE l.source_id = ?""",
                (source_id,),
            ).fetchone()
            preview = connection.execute(
                "SELECT * FROM previews WHERE source_id = ?", (source_id,)
            ).fetchone()
            pending = connection.execute(
                "SELECT count(*) FROM reports WHERE source_id = ? AND forwarded = 0", (source_id,)
            ).fetchone()[0]
            if report is None:
                output[source_id] = {"source_id": source_id, "ready": False, "pending": pending}
                continue
            item = dict(report)
            item.update({
                "ready": True,
                "age_s": max(0, now - report["observed_at"]),
                "fresh": now - report["observed_at"] <= 90,
                "preview_ready": preview is not None,
                "preview_rotation": rotations.get(source_id),
                "preview_at": preview["captured_at"] if preview else None,
                "preview_url": f"/api/preview/{source_id}.jpg?v={preview['captured_at']}" if preview else None,
                "pending": pending,
            })
            output[source_id] = item
    combined = {
        "people": sum(item.get("people", 0) for item in output.values()),
        "a_to_b": sum(item.get("a_to_b", 0) for item in output.values()),
        "b_to_a": sum(item.get("b_to_a", 0) for item in output.values()),
    }
    combined["total"] = combined["a_to_b"] + combined["b_to_a"]
    return JSONResponse({"ok": True, "now": now, "combined": combined, "sources": output}, headers={"Cache-Control": "no-store"})


@app.get("/api/preview/{source_id}.jpg")
def preview(source_id: str):
    if source_id not in ALLOWED_SOURCES:
        raise HTTPException(404, "Unknown source")
    path = PREVIEW_DIR / f"{source_id}.jpg"
    if not path.is_file():
        raise HTTPException(404, "No preview yet")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "no-cache"})


def read_stat_json(resource: str, request: Request) -> Response:
    query = urlencode(request.query_params.multi_items())
    url = f"{STAT_URL}/api/{resource}" + (f"?{query}" if query else "")
    upstream_request = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
    try:
        try:
            upstream = stat_reader.open(upstream_request, timeout=5)
        except urllib.error.HTTPError as error:
            upstream = error
        with upstream:
            content_type = upstream.headers.get("Content-Type", "")
            if not 300 <= upstream.status < 400 and upstream.headers.get_content_type() == "application/json":
                return Response(upstream.read(), status_code=upstream.status, media_type=content_type,
                                headers=STAT_RESPONSE_HEADERS)
    except (OSError, ValueError, http.client.HTTPException):
        pass
    return JSONResponse({"detail": "Traffic statistics unavailable"}, status_code=502, headers=STAT_RESPONSE_HEADERS)


@app.get("/api/stat/series")
def stat_series(request: Request):
    return read_stat_json("series", request)


@app.get("/api/stat/sources")
def stat_sources(request: Request):
    return read_stat_json("sources", request)


@app.get("/assets/traffic/{name}", include_in_schema=False)
def traffic_script(name: str):
    path = ROOT / "static" / "traffic" / name
    if name not in TRAFFIC_SCRIPTS or not path.is_file():
        raise HTTPException(404, "Unknown traffic script")
    return FileResponse(path, media_type="application/javascript",
                        headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"})


@app.get("/health")
def health():
    with db() as connection:
        reports = connection.execute("SELECT count(*) FROM reports").fetchone()[0]
        pending = connection.execute("SELECT count(*) FROM reports WHERE forwarded = 0").fetchone()[0]
    return {"ok": True, "service": "budai-hc", "reports": reports, "pending": pending}


@app.get("/")
def index(request: Request):
    if operator_auth.has_owner_session(request.cookies.get(OWNER_COOKIE)):
        content = OPERATOR_INDEX
    else:
        content = PUBLIC_INDEX
    return HTMLResponse(content, headers=OPERATOR_CACHE_HEADERS)


@app.get("/operator", include_in_schema=False)
def operator(request: Request):
    if operator_auth.has_owner_session(request.cookies.get(OWNER_COOKIE)):
        return RedirectResponse("/", status_code=303, headers=OPERATOR_CACHE_HEADERS)
    if not operator_auth.configured:
        return HTMLResponse("<p>Owner sign-in is unavailable.</p>", status_code=503, headers=OPERATOR_CACHE_HEADERS)
    nonce, challenge = operator_auth.create_challenge()
    content = LOGIN_PAGE.replace("<!-- GOOGLE_CLIENT_ID -->", escape(operator_auth.client_id, quote=True))
    content = content.replace("<!-- GOOGLE_NONCE -->", escape(nonce, quote=True))
    response = HTMLResponse(content, headers={**OPERATOR_CACHE_HEADERS,
                                            "Cross-Origin-Opener-Policy": "same-origin-allow-popups"})
    response.set_cookie(LOGIN_COOKIE, challenge, max_age=LOGIN_SECONDS, **COOKIE_OPTIONS)
    return response


@app.post("/operator/login", include_in_schema=False)
async def operator_login(request: Request):
    if request.headers.getlist("origin") != [SITE_ORIGIN]:
        return Response(status_code=403, headers=OPERATOR_CACHE_HEADERS)
    if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
        return Response(status_code=415, headers=OPERATOR_CACHE_HEADERS)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 16_384:
            return Response(status_code=413, headers=OPERATOR_CACHE_HEADERS)
        body.extend(chunk)
    try:
        payload = json.loads(body)
    except ValueError:
        return Response(status_code=400, headers=OPERATOR_CACHE_HEADERS)
    credential = payload.get("credential") if isinstance(payload, dict) else None
    if not isinstance(credential, str) or not credential:
        return Response(status_code=400, headers=OPERATOR_CACHE_HEADERS)
    session = await asyncio.to_thread(operator_auth.authenticate, credential, request.cookies.get(LOGIN_COOKIE))
    if session is None:
        return Response(status_code=403, headers=OPERATOR_CACHE_HEADERS)
    response = Response(status_code=204, headers=OPERATOR_CACHE_HEADERS)
    response.set_cookie(OWNER_COOKIE, session, max_age=SESSION_SECONDS, **COOKIE_OPTIONS)
    response.delete_cookie(LOGIN_COOKIE, **COOKIE_OPTIONS)
    return response


@app.post("/operator/logout", include_in_schema=False)
def operator_logout(request: Request):
    if request.headers.getlist("origin") != [SITE_ORIGIN]:
        return Response(status_code=403, headers=OPERATOR_CACHE_HEADERS)
    response = RedirectResponse("/", status_code=303, headers=OPERATOR_CACHE_HEADERS)
    response.delete_cookie(OWNER_COOKIE, **COOKIE_OPTIONS)
    response.delete_cookie(LOGIN_COOKIE, **COOKIE_OPTIONS)
    return response

