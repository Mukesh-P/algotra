from contextlib import asynccontextmanager

import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from .api import (
    routes_auth,
    routes_backtest,
    routes_broker,
    routes_data,
    routes_global,
    routes_health,
    routes_holdings,
    routes_instruments,
    routes_live,
    routes_overview,
    routes_paper,
    routes_prebreakout,
    routes_scanner,
)
from .config import get_settings
from .database import init_db


def _start_score_refresher() -> None:
    """Background thread that keeps the full-universe scores warm, and freshens
    the candle cache once a day (or on startup if stale) so scores reflect the
    latest daily bars."""
    import threading
    import time
    from datetime import date

    from .database import SessionLocal
    from .services import news_intel, prebreakout, scoring, tragent, updater

    def loop() -> None:
        last_data_update: str | None = None
        while True:
            try:
                db = SessionLocal()
                scoring.refresh_all(db)   # instant warm scores from current candles
                prebreakout.maybe_refresh(db)  # warm coiled-spring cache (own 10-min TTL)
                tragent.maybe_refresh()        # pull+persist sector overlay (own 15-min TTL, fail-open)
                news_intel.maybe_refresh()     # keep the BSE news feed live (own 5-min TTL, fail-open)
                today = date.today().isoformat()
                stale = updater.is_stale(db)
                db.close()                # release this connection before the long update
                # Freshen daily bars once a day (and on the first pass if stale).
                if last_data_update != today and stale:
                    updater.update_recent_candles()   # owns its own session
                    db = SessionLocal()
                    scoring.refresh_all(db)           # rescore on fresh data
                    db.close()
                    last_data_update = today
            except Exception:  # noqa: BLE001
                pass
            time.sleep(180)  # refresh every 3 minutes

    threading.Thread(target=loop, daemon=True).start()


log = logging.getLogger("algotra.auth")

#: Reachable without signing in.
_PUBLIC = ("/api/health", "/api/auth/")
_MUTATING = {"POST", "PUT", "PATCH", "DELETE"}


def _announce_setup_code() -> None:
    """No account yet → make sure a one-time setup code exists and say where."""
    if not get_settings().auth_enabled:
        log.warning("AUTH IS DISABLED (AUTH_ENABLED=false) — anyone who can reach the API can use it.")
        return
    from .database import SessionLocal
    from .services import auth

    db = SessionLocal()
    try:
        code = auth.ensure_setup_code(db)
    finally:
        db.close()
    if code:
        msg = (f"No Algotra account yet. Open the site and create one with setup code: {code}  "
               f"(also saved in backend/.auth_setup_code)")
        log.warning(msg)
        print(msg, flush=True)


class InsecureConfig(RuntimeError):
    """Refuse to start an internet-facing server that's configured unsafely."""


def _check_production_config() -> None:
    s = get_settings()
    if not s.is_production:
        return
    problems = []
    if not s.auth_enabled:
        problems.append("AUTH_ENABLED must be true")
    if not s.auth_require_2fa:
        problems.append("AUTH_REQUIRE_2FA must be true")
    if not s.auth_cookie_secure:
        problems.append("AUTH_COOKIE_SECURE must be true (serve over HTTPS)")
    if "*" in s.cors_origin_list:
        problems.append("CORS_ORIGINS must not be '*' (cookies are sent with credentials)")
    if problems:
        raise InsecureConfig("APP_ENV=production but: " + "; ".join(problems))
    if s.angel_configured and not s.paper_trading:
        log.warning("PRODUCTION WITH LIVE TRADING: Angel One credentials are on this server and "
                    "PAPER_TRADING=false. A server compromise could place real orders. "
                    "Strongly consider keeping broker credentials off internet-facing servers.")
    elif s.angel_configured:
        log.warning("Angel One credentials are present on a production server. They grant full "
                    "account access if the server is compromised — remove them unless needed.")


def _session_state(token: str | None) -> str:
    """'ok' | 'mfa' (signed in, 2FA still owed) | 'none'."""
    from .database import SessionLocal
    from .services import auth

    db = SessionLocal()
    try:
        hit = auth.session_for_token(db, token)
        if hit is None:
            return "none"
        return "ok" if auth.session_ok(*hit) else "mfa"
    finally:
        db.close()


_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    # Private app on a public URL: ask search engines not to index it.
    "X-Robots-Tag": "noindex, nofollow",
}


_CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; font-src 'self'; object-src 'none'; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


async def _security_headers(request: Request, call_next):
    resp = await call_next(request)
    for k, v in _SECURITY_HEADERS.items():
        resp.headers.setdefault(k, v)
    if request.url.path.startswith("/api/"):
        # API responses carry personal/financial data: never cache them.
        resp.headers.setdefault("Cache-Control", "no-store")
    else:
        # The SPA itself (when FRONTEND_DIST is set): lock down what it may load.
        resp.headers.setdefault("Content-Security-Policy", _CSP)
    if get_settings().auth_cookie_secure:
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return resp


async def _auth_guard(request: Request, call_next):
    path = request.url.path
    if request.method == "OPTIONS" or not path.startswith("/api/") or not get_settings().auth_enabled:
        return await call_next(request)
    # CSRF: browsers won't send a custom header cross-site without a CORS
    # preflight, which only allows our own dev origins. Applies to auth too.
    if request.method in _MUTATING and request.headers.get("x-requested-with") != "algotra":
        return JSONResponse({"detail": "Missing X-Requested-With header."}, status_code=403)
    if path.startswith(_PUBLIC) or path == "/api/health":
        return await call_next(request)
    from .services import auth

    state = await run_in_threadpool(_session_state, request.cookies.get(auth.cookie_name()))
    if state == "none":
        return JSONResponse({"detail": "Not signed in."}, status_code=401)
    if state == "mfa":
        return JSONResponse({"detail": "Set up two-factor authentication first."}, status_code=401)
    return await call_next(request)


@asynccontextmanager
async def lifespan(app: FastAPI):
    _check_production_config()
    init_db()
    _announce_setup_code()
    _start_score_refresher()
    yield


def create_app() -> FastAPI:
    s = get_settings()
    docs = s.show_docs
    app = FastAPI(title=s.app_name, version="0.1.0", lifespan=lifespan,
                  docs_url="/docs" if docs else None,
                  redoc_url="/redoc" if docs else None,
                  openapi_url="/openapi.json" if docs else None)

    # Sign-in guard. Registered before CORS so CORS wraps it (Starlette puts
    # later-added middleware outermost) and 401s still carry CORS headers.
    app.middleware("http")(_auth_guard)
    app.middleware("http")(_security_headers)

    # The Vite dev server runs on :5173 and proxies /api, but allow direct
    # cross-origin calls too for convenience.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=s.cors_origin_list,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "X-Requested-With"],
        allow_credentials=True,
    )

    app.include_router(routes_auth.router, prefix="/api")

    app.include_router(routes_health.router, prefix="/api")
    app.include_router(routes_broker.router, prefix="/api")
    app.include_router(routes_instruments.router, prefix="/api")
    app.include_router(routes_backtest.router, prefix="/api")
    app.include_router(routes_paper.router, prefix="/api")
    app.include_router(routes_live.router, prefix="/api")
    app.include_router(routes_overview.router, prefix="/api")
    app.include_router(routes_scanner.router, prefix="/api")
    app.include_router(routes_holdings.router, prefix="/api")
    app.include_router(routes_global.router, prefix="/api")
    app.include_router(routes_data.router, prefix="/api")
    app.include_router(routes_prebreakout.router, prefix="/api")
    _mount_frontend(app, s.frontend_dist)
    return app


def _mount_frontend(app: FastAPI, dist: str) -> None:
    """Optionally serve the built SPA at / (mounted last, so /api and /docs win)."""
    if not dist:
        return
    from pathlib import Path

    from fastapi.staticfiles import StaticFiles

    root = Path(dist).expanduser().resolve()
    if not (root / "index.html").is_file():
        log.warning("FRONTEND_DIST=%s has no index.html — run `npm run build` first. Not serving it.", root)
        return
    app.mount("/", StaticFiles(directory=root, html=True), name="frontend")


app = create_app()
