from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings, loaded from the project-root `.env` (or backend/.env)."""

    # Look for .env in the repo root first (../.env when run from backend/),
    # then in the backend/ folder. Unknown keys are ignored.
    model_config = SettingsConfigDict(
        env_file=("../.env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ── App ───────────────────────────────────────────────────────────
    app_name: str = "Algotra"
    # Safety switch. When true, no real orders are ever sent to the broker.
    paper_trading: bool = True
    database_url: str = "sqlite:///./algotra.db"

    # ── Angel One SmartAPI ────────────────────────────────────────────
    angel_api_key: str = ""
    angel_client_code: str = ""
    angel_pin: str = ""
    angel_totp_secret: str = ""

    # ── Tragent research overlay (OFF by default) ─────────────────────
    # Tragent scores macro drivers into a per-sector stance. Its ranking is NOT
    # validated — its own walk-forward test found no predictive power — so this
    # stays off, and even when on defaults to `shadow`, which records what the
    # tilt would be without applying it.
    tragent_enabled: bool = False
    tragent_url: str = "http://localhost:8100"
    tragent_mode: str = "shadow"   # shadow | active
    # How far (Algotra score points, where 15 = 1 std) the tilt may move a score,
    # even at full conviction. The overlay is an unvalidated research signal, so
    # keep this small — it decorates the technical composite, never dominates it.
    tragent_max_tilt: float = 6.0
    # Decay/drop the tilt once Tragent's price-data cutoff is older than this many
    # days (or any series is flagged stale): stale macro must not tilt live prices.
    tragent_max_stale_days: int = 3

    # ── Login (username + password + 2FA) ────────────────────────────
    # Every /api route needs a signed-in session. Turn off only for tests.
    auth_enabled: bool = True
    # Require an authenticator-app code (TOTP) on every login; new accounts must
    # enrol before the app unlocks.
    auth_require_2fa: bool = True
    auth_session_idle_hours: float = 12.0   # signed out after this long idle
    auth_session_max_days: float = 7.0      # …and after this long regardless
    # Mark the session cookie Secure (HTTPS-only). Leave false on plain-http
    # localhost; set true once the site is served over HTTPS.
    auth_cookie_secure: bool = False

    # ── Deployment hardening ──────────────────────────────────────────
    # "development" (local) or "production" (internet-facing). Production
    # refuses to start without auth + a Secure cookie, hides /docs, and
    # trims /api/health. See DEPLOY.md.
    app_env: str = "development"
    # Interactive API docs (/docs, /redoc, /openapi.json). None = on in
    # development, off in production.
    docs_enabled: bool | None = None
    # Extra browser origins allowed to call the API directly (comma-separated).
    # Not needed when the frontend reaches /api through a same-origin proxy
    # (Vite in dev, a Vercel rewrite or Caddy in production).
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    # How many reverse proxies sit in front of uvicorn and append to
    # X-Forwarded-For: 0 = none (local), 1 = Caddy/nginx, 2 = Vercel → Caddy.
    # Used to find the real client IP for rate limiting. Never set this higher
    # than the real number of proxies, or clients can spoof their IP.
    forwarded_hops: int = 0
    # Sign-in attempts (password, 2FA code, setup, password change) allowed per
    # client IP, and in total across all IPs, per 15-minute window.
    login_attempts_per_ip: int = 10
    login_attempts_global: int = 100
    # Serve the built frontend (frontend/dist) from the backend itself, so one
    # process on one port is the whole site — handy on a phone or small box
    # without Caddy/nginx. Empty = off (Vite or Caddy serves it).
    frontend_dist: str = ""

    @property
    def is_production(self) -> bool:
        return self.app_env.strip().lower() in ("prod", "production")

    @property
    def show_docs(self) -> bool:
        return (not self.is_production) if self.docs_enabled is None else self.docs_enabled

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    # Public scrip-master file (no auth required to download).
    scrip_master_url: str = (
        "https://margincalculator.angelbroking.com"
        "/OpenAPI_File/files/OpenAPIScripMaster.json"
    )

    @property
    def angel_configured(self) -> bool:
        return all(
            [
                self.angel_api_key,
                self.angel_client_code,
                self.angel_pin,
                self.angel_totp_secret,
            ]
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
