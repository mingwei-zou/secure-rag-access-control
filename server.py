"""Single-worker access control lab. All identities, documents and grants are synthetic."""
from contextlib import asynccontextmanager, contextmanager
import base64
import hashlib
import json
import os
from pathlib import Path
import time
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
import uvicorn

import answering
from identity import Identity, USERS, credentials
from lab import ROOT
import ranking
from store import Store, alerts, change_grant, eligible, event, events, record_search, roles


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Login(Input):
    username: str = Field(pattern=r"^[a-z]{1,32}$")
    password: str = Field(min_length=1, max_length=128)


class Grant(Input):
    user_id: str = Field(pattern=r"^[a-z]{1,32}$")
    doc_id: str = Field(pattern=r"^[A-Z]{3}-[0-9]{2}$")
    ttl_seconds: int = Field(ge=0, le=3600)


class Search(Input):
    query: str = Field(min_length=1, max_length=300)
    k: int = Field(default=2, ge=1, le=20)
    mode: Literal["keyword", "vector"] = "vector"


def utc_now():
    return int(time.time())


def create_app(passwords, *, path=":memory:", clock=utc_now, model=None):
    style = (ROOT / "replay.html").read_text("utf-8").split("<style>")[1].split("</style>")[0]
    style_hash = base64.b64encode(hashlib.sha256(style.encode()).digest()).decode()
    store = Store(path, clock())
    identities = Identity(passwords)

    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            store.db.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store = store

    @app.middleware("http")
    async def privacy(request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
            "form-action 'self'; connect-src 'self'"
        )
        if request.url.path == "/replay":
            # The standalone replay has a single, fixed stylesheet and no scripts.
            response.headers["Content-Security-Policy"] = (
                f"default-src 'none'; style-src 'sha256-{style_hash}'; frame-ancestors 'none'; base-uri 'none'"
            )
        return response

    @app.exception_handler(RequestValidationError)
    async def reject_input(request, exc):
        # The default validation detail may echo a password or private query.
        return JSONResponse({"detail": "Check the request fields and limits."}, 422)

    @contextmanager
    def authorized(request, role=None):
        """Check fresh account state in the same transaction as the protected work."""
        with store.transaction() as db:
            now = clock()
            claims = identities.verify(request.headers.get("Authorization", ""), now)
            current = roles(db, claims["sub"]) if claims else []
            if not current:
                raise HTTPException(401, "Sign in again.")
            if role is None or role in current:
                yield db, claims, now
                return
            event(db, now, claims["sub"], "forbidden", "denied", required_role=role)
        raise HTTPException(403, "Insufficient privileges.")

    app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")

    @app.get("/")
    def index():
        return FileResponse(ROOT / "static" / "index.html")

    @app.get("/replay")
    def replay():
        return FileResponse(ROOT / "replay.html")

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.post("/api/login")
    def login(form: Login):
        actor = form.username if form.username in USERS else "unknown"
        with store.transaction() as db:
            now = clock()
            failures = db.execute("""
                SELECT COUNT(*) FROM events WHERE ts BETWEEN ? AND ?
                AND actor=? AND action='login' AND outcome='denied'
            """, (now - 60, now, actor)).fetchone()[0]
            if failures >= 5:
                event(db, now, actor, "login", "throttled")
            elif identities.matches(form.username, form.password) and (groups := roles(db, actor)):
                token, end = identities.issue(actor, now)
                event(db, now, actor, "login")
                return {"token": token, "username": actor, "roles": groups, "expires_at": end}
            else:
                event(db, now, actor, "login", "denied")
        if failures >= 5:
            raise HTTPException(429, "Try again in one minute.")
        raise HTTPException(401, "Invalid credentials.")

    @app.post("/api/logout")
    def logout(request: Request):
        with authorized(request) as (db, claims, now):
            identities.revoke(claims, now)
            event(db, now, claims["sub"], "logout")
        return Response(status_code=204)

    @app.get("/api/grants")
    def grants(request: Request):
        with authorized(request, "admin") as (db, _, now):
            active = db.execute("SELECT * FROM grants WHERE starts<=? AND ends>?", (now, now))
            docs = db.execute("SELECT doc_id,title FROM documents ORDER BY doc_id")
            return {"users": [u for u in USERS if "staff" in roles(db, u)],
                    "documents": [dict(d) for d in docs], "grants": [dict(g) for g in active]}

    @app.post("/api/grants")
    def update_grant(request: Request, body: Grant):
        with authorized(request, "admin") as (db, claims, now):
            if 0 < body.ttl_seconds < 10:
                raise HTTPException(422, "Use 0 to revoke or 10–3600 seconds to grant.")
            if not change_grant(db, claims["sub"], body.user_id, body.doc_id, body.ttl_seconds, now):
                raise HTTPException(422, "Unknown document or ineligible employee.")
        return Response(status_code=204)

    @app.post("/api/search")
    def search(request: Request, body: Search):
        if not body.query.strip():
            raise HTTPException(422, "Enter a search term.")
        with authorized(request, "staff") as (db, claims, now):
            actor = claims["sub"]
            scoped = eligible(db, actor, now)
            hits = ranking.rank(scoped, body.query, body.k, body.mode)

        # Never hold the DB lock over inference. Another request may revoke access.
        try:
            selected = answering.choose(body.query, hits, model)
        except answering.AnswerError:
            with store.transaction() as db:
                event(db, clock(), actor, "search", "error")
            raise HTTPException(503, "Source selection failed.") from None

        with authorized(request, "staff") as (db, _, now):
            fresh = eligible(db, actor, now)
            current = ranking.rank(fresh, body.query, body.k, body.mode)
            if current != hits:
                event(db, now, actor, "search", "invalidated")
            else:
                try:
                    answers = answering.render(current, selected)
                except answering.AnswerError:
                    event(db, now, actor, "search", "error")
                else:
                    rid, end = record_search(db, now, actor, body.mode, current, answers)
                    return {
                        "request_id": rid, "answers": answers, "valid_until": end,
                        "engine": body.mode + (" / local selector" if model else " / extractive"),
                        "results": [{"citation": h["doc_id"], "title": h["title"],
                                     "excerpt": h["body"][:100]} for h in current],
                    }
        raise HTTPException(409, "Sources changed or failed validation. Search again.")

    @app.get("/api/audit")
    def audit(request: Request):
        with authorized(request, "analyst") as (db, _, now):
            return {"events": events(db, 100), "alerts": alerts(db, now)}

    @app.get("/api/audit/export")
    def export(request: Request):
        with authorized(request, "analyst") as (db, claims, now):
            event(db, now, claims["sub"], "export")
            data = "".join(json.dumps(e) + "\n" for e in events(db, 10000))
        return Response(data, media_type="application/x-ndjson",
                        headers={"Content-Disposition": 'attachment; filename="securerag-audit.ndjson"'})

    return app


if __name__ == "__main__":
    # Keep demo secrets out of source control, container logs and API responses.
    os.umask(0o077)
    secrets_path = os.getenv("SECURERAG_PASSWORD_FILE")
    if secrets_path:
        passwords = json.loads(Path(secrets_path).read_text("utf-8"))
        if any(not isinstance(passwords.get(u), str) or not 16 <= len(passwords[u]) <= 128 for u in USERS):
            raise SystemExit("Supply a 16–128 character demo password per fixture user.")
    else:
        passwords = credentials()
        print("Local demo passwords (rotate on restart). Keep this terminal private.")
        for username in ("alex", "robin", "jo", "pat"):
            print(f"{username:>6}  {passwords[username]}", flush=True)
    app = create_app(passwords, path=os.getenv("SECURERAG_DB", ":memory:"),
                     model=os.getenv("SECURERAG_MODEL") or None)
    del passwords
    uvicorn.run(app, host=os.getenv("SECURERAG_BIND", "127.0.0.1"), port=8000,
                access_log=False, proxy_headers=False, server_header=False)
