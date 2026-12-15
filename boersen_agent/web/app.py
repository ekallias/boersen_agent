"""FastAPI app for the web view: JSON API and HTML pages on one origin, read-only except login, logout, the
Settings form (#68), the notice acknowledgement (#269, a file in the data folder) and the signed-in Record and Edit trade forms (#69), which are the only paths that open
the database for writing.

Secrets come from the environment: BOERSEN_WEB_PASSWORD_HASH (required to sign in) and BOERSEN_WEB_SECRET
(optional; a random key is used when unset, so sessions end when the service restarts).
"""
from __future__ import annotations

import logging
import os
import secrets

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .. import __version__, i18n
from . import api, auth, market_strip, notice_pages, pages, settings, symbol_queue, track_record
from . import trades as web_trades

log = logging.getLogger(__name__)
PASSWORD_ENV = "BOERSEN_WEB_PASSWORD_HASH"
SECRET_ENV = "BOERSEN_WEB_SECRET"


def create_app(cfg, password_hash: str | None = None, secret: bytes | None = None,
               cookie_secure: bool | None = None) -> FastAPI:
    app = FastAPI(title="Börsen Agent web view", version=__version__,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.cfg = cfg
    app.state.password_hash = password_hash if password_hash is not None else os.environ.get(PASSWORD_ENV)
    if not app.state.password_hash:
        log.warning("%s is not set: sign-in is disabled until it is", PASSWORD_ENV)
    secret_bytes = secret or os.environ.get(SECRET_ENV, "").encode() or secrets.token_bytes(32)
    app.state.sessions = auth.Sessions(secret_bytes, revoked_path=cfg.data_dir / auth.REVOKED_FILENAME)
    app.state.limiter = auth.LoginLimiter()
    app.state.market_cache = market_strip.Cache(cfg.market_items)  # the Overview's market closes, in this process only (#190, #252)
    app.state.cookie_secure = auth.cookie_secure_from_env() if cookie_secure is None else cookie_secure

    @app.middleware("http")
    async def use_report_language(request: Request, call_next):
        # Read per request from the current config, so a saved Settings change applies without a restart.
        i18n.set_lang(request.app.state.cfg.report_language)
        return await call_next(request)

    @app.exception_handler(api.ApiError)
    async def api_error(_request: Request, exc: api.ApiError):
        return api.error_response(exc.code, exc.message)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        if exc.status_code == 404:
            return api.error_response("not_found", "Not found.")
        if request.url.path.startswith("/api/") or request.url.path == "/healthz":
            return api.error_response("bad_request", str(exc.detail))
        return JSONResponse(status_code=exc.status_code,
                            content={"error": "bad_request", "message": str(exc.detail)})

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, _exc: RequestValidationError):
        return api.error_response("bad_request", "Invalid request.")

    @app.exception_handler(Exception)
    async def unexpected(_request: Request, exc: Exception):
        log.exception("web request failed: %s", exc)
        return api.error_response("internal", "Internal error.")

    app.include_router(api.router)
    app.include_router(pages.router)
    app.include_router(settings.router)
    app.include_router(notice_pages.router)
    app.include_router(web_trades.router)
    app.include_router(symbol_queue.router)
    app.include_router(track_record.router)
    return app
