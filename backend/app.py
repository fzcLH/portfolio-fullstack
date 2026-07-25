"""Backend for Finn Chen's personal website.

A small FastAPI service that adds the dynamic layer on top of the static site:
  - a working contact form (validated, spam-guarded, rate-limited, stored)
  - project "likes" visitors can leave
  - a page-view counter and a small public stats endpoint
  - and it serves the static frontend itself

Design notes:
  - The frontend works with or without this backend; every dynamic feature
    degrades gracefully on the client. This server just enriches it.
  - Storage is SQLite (see db.py). No external services required to run.
  - Optional SMTP: if SMTP_* env vars are set, contact messages are emailed;
    otherwise they are stored in the database and readable via /api/messages
    with the admin token.
"""
from __future__ import annotations

import os
import smtplib
import time
import hashlib
import hmac
import logging
from collections import defaultdict, deque
from email.message import EmailMessage
from pathlib import Path

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, EmailStr, Field

import db

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN", "")
ALLOWED_ORIGINS = [o.strip() for o in os.environ.get("ALLOWED_ORIGINS", "").split(",") if o.strip()]
MAX_BODY_BYTES = 16 * 1024
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    conn = db.connect()
    try:
        db.init(conn)
    finally:
        conn.close()
    yield


app = FastAPI(title="finn.chen — site API", version="1.0.0", lifespan=lifespan)
if ALLOWED_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=ALLOWED_ORIGINS,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "X-Admin-Token"],
    )


@app.middleware("http")
async def protect_requests(request: Request, call_next):
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > MAX_BODY_BYTES:
                return JSONResponse({"detail": "Request body is too large."}, status_code=413)
        except ValueError:
            return JSONResponse({"detail": "Invalid Content-Length."}, status_code=400)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "connect-src 'self'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
    )
    return response


def get_conn():
    conn = db.connect()
    try:
        yield conn
    finally:
        conn.close()


def client_ip(request: Request) -> str:
    # Honor a single proxy hop (Render/Railway/Fly set X-Forwarded-For).
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def visitor_key(request: Request) -> str:
    """Stable pseudonymous key; raw network addresses never reach storage."""
    secret = ADMIN_TOKEN or "portfolio-local-development"
    identity = f"{client_ip(request)}\n{request.headers.get('user-agent', '')}"
    return hmac.new(secret.encode(), identity.encode(), hashlib.sha256).hexdigest()


# ---- simple in-memory rate limiter (per-IP sliding window) ----
_HITS: dict[str, deque] = defaultdict(deque)


def rate_limit(ip: str, *, limit: int, window: int) -> bool:
    now = time.time()
    q = _HITS[ip]
    while q and now - q[0] > window:
        q.popleft()
    if len(q) >= limit:
        return False
    q.append(now)
    return True


# ---- schemas ----
class ContactIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    message: str = Field(min_length=1, max_length=4000)
    # Honeypot: real users never fill this hidden field; bots do.
    website: str = Field(default="", max_length=0)


# ---- API ----
@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/projects")
def projects(conn=Depends(get_conn)):
    likes = db.all_likes(conn)
    return [
        {**p, "likes": likes.get(p["id"], 0)} for p in db.load_projects()
    ]


@app.post("/api/projects/{project_id}/like")
def like(project_id: str, request: Request, conn=Depends(get_conn)):
    key = visitor_key(request)
    if not rate_limit(f"like:{key}", limit=10, window=60):
        raise HTTPException(429, "Too many likes — slow down a moment.")
    result = db.like_project(conn, project_id, key)
    if result is None:
        raise HTTPException(404, "Unknown project.")
    new_count, added = result
    return {"id": project_id, "likes": new_count, "liked": added}


@app.post("/api/view")
def view(request: Request, conn=Depends(get_conn)):
    # Best-effort counter; rate-limited so one client can't inflate it fast.
    if rate_limit(f"view:{client_ip(request)}", limit=1, window=1800):
        views = db.bump_counter(conn, "views")
    else:
        views = db.get_counter(conn, "views")
    return {"views": views}


@app.get("/api/stats")
def stats(conn=Depends(get_conn)):
    return {
        "views": db.get_counter(conn, "views"),
        "messages": db.message_count(conn),
        "top_liked": db.top_liked(conn),
    }


@app.post("/api/contact", status_code=201)
def contact(body: ContactIn, request: Request, conn=Depends(get_conn)):
    key = visitor_key(request)
    if not rate_limit(f"contact:{key}", limit=5, window=600):
        raise HTTPException(429, "You've sent a few already — try again shortly.")
    msg_id = db.add_message(conn, body.name, str(body.email), body.message, key)
    delivery = _maybe_email(body)
    return {"ok": True, "id": msg_id, "delivery": delivery}


@app.get("/api/messages")
def messages(
    conn=Depends(get_conn),
    x_admin_token: str = Header(default=""),
    limit: int = 100,
):
    if not ADMIN_TOKEN or x_admin_token != ADMIN_TOKEN:
        raise HTTPException(401, "Admin token required.")
    return db.list_messages(conn, limit=min(limit, 500))


def _maybe_email(body: ContactIn) -> str:
    host = os.environ.get("SMTP_HOST")
    to_addr = os.environ.get("CONTACT_TO")
    if not (host and to_addr):
        return "stored"
    try:
        em = EmailMessage()
        em["Subject"] = f"[portfolio] message from {body.name}"
        em["From"] = os.environ.get("SMTP_FROM", os.environ.get("SMTP_USER", to_addr))
        em["To"] = to_addr
        em["Reply-To"] = str(body.email)
        em.set_content(f"From: {body.name} <{body.email}>\n\n{body.message}")
        timeout = float(os.environ.get("SMTP_TIMEOUT", "10"))
        with smtplib.SMTP(host, int(os.environ.get("SMTP_PORT", "587")), timeout=timeout) as s:
            s.starttls()
            user = os.environ.get("SMTP_USER")
            pwd = os.environ.get("SMTP_PASS")
            if user and pwd:
                s.login(user, pwd)
            s.send_message(em)
        return "sent"
    except Exception:
        # Never fail the request because email delivery hiccuped — it's stored.
        logger.exception("Contact message from %r was stored but email delivery failed", body.email)
        return "stored"


# ---- serve the static frontend (mounted last so /api/* wins) ----
if FRONTEND_DIR.is_dir():
    @app.get("/")
    def index():
        return FileResponse(FRONTEND_DIR / "index.html")

    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="static")
