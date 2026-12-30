"""Offline test of sign-in + 2FA. Uses a temp database and temp setup-code file,
so it never touches your real account.

Run:  cd backend && .venv/bin/python scripts/auth_test.py
"""

import os
import pathlib
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

_TMP = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_TMP.close()
os.environ["DATABASE_URL"] = f"sqlite:///{_TMP.name}"
os.environ["AUTH_ENABLED"] = "true"
os.environ["AUTH_REQUIRE_2FA"] = "true"
os.environ["LOGIN_ATTEMPTS_PER_IP"] = "1000"   # main flow; the limiter has its own test below

import pyotp  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.database import init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.services import auth  # noqa: E402

auth._SETUP_FILE = pathlib.Path(tempfile.mkdtemp()) / ".auth_setup_code"
init_db()
H = {"X-Requested-With": "algotra"}
PW = "correct horse battery"
results: list[tuple[str, bool]] = []


def check(name: str, cond: bool) -> None:
    results.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name)


def main() -> None:
    c = TestClient(app)   # no `with`: skips lifespan (no background refresher)

    check("health is public", c.get("/api/health").status_code == 200)
    check("data API needs sign-in", c.get("/api/scanner/scores").status_code == 401)
    check("state = setup when no users", c.get("/api/auth/state").json()["status"] == "setup")

    from app.database import SessionLocal
    db = SessionLocal()
    code = auth.ensure_setup_code(db)
    db.close()
    check("setup code file is owner-only", oct(auth._SETUP_FILE.stat().st_mode)[-3:] == "600")

    body = {"setup_code": code, "username": "owner", "password": PW}
    check("POST without X-Requested-With → 403",
          c.post("/api/auth/setup", json=body).status_code == 403)
    check("wrong setup code → 403",
          c.post("/api/auth/setup", json={**body, "setup_code": "nope"}, headers=H).status_code == 403)
    check("short password rejected",
          c.post("/api/auth/setup", json={**body, "password": "short"}, headers=H).status_code == 400)
    r = c.post("/api/auth/setup", json=body, headers=H)
    check("setup creates account → enroll", r.status_code == 200 and r.json()["step"] == "enroll")
    check("setup code file deleted", not auth._SETUP_FILE.exists())
    check("second setup refused", c.post("/api/auth/setup", json=body, headers=H).status_code == 409)

    check("state = enroll before 2FA", c.get("/api/auth/state").json()["status"] == "enroll")
    check("data API blocked until 2FA", c.get("/api/scanner/scores").status_code == 401)

    r = c.post("/api/auth/2fa/begin", headers=H).json()
    check("begin returns QR + secret", "<svg" in r["qr_svg"] and len(r["secret"]) >= 16)
    totp = pyotp.TOTP(r["secret"])
    check("wrong enrol code rejected",
          c.post("/api/auth/2fa/confirm", json={"code": "000000"}, headers=H).status_code == 401)
    r = c.post("/api/auth/2fa/confirm", json={"code": totp.now()}, headers=H)
    codes = r.json().get("recovery_codes", [])
    check("confirm → 10 recovery codes", r.status_code == 200 and len(codes) == 10)
    check("state = ok after 2FA", c.get("/api/auth/state").json()["status"] == "ok")
    check("data API open after 2FA", c.get("/api/broker/status").status_code == 200)

    c.post("/api/auth/logout", headers=H)
    check("logout → state login", c.get("/api/auth/state").json()["status"] == "login")

    r = c.post("/api/auth/login", json={"username": "owner", "password": PW}, headers=H)
    check("password → totp step", r.json().get("step") == "totp")
    ch = r.json()["challenge"]
    check("no session before TOTP", c.get("/api/auth/state").json()["status"] == "login")
    check("replayed enrol code refused",
          c.post("/api/auth/login/totp", json={"challenge": ch, "code": totp.now()}, headers=H).status_code == 401)
    nxt = totp.at(time.time() + 30)
    r = c.post("/api/auth/login/totp", json={"challenge": ch, "code": nxt}, headers=H)
    check("next TOTP code signs in", r.status_code == 200 and r.json()["step"] == "done")
    check("state ok", c.get("/api/auth/state").json()["status"] == "ok")

    c.post("/api/auth/logout", headers=H)
    ch = c.post("/api/auth/login", json={"username": "owner", "password": PW}, headers=H).json()["challenge"]
    check("same TOTP code can't be reused",
          c.post("/api/auth/login/totp", json={"challenge": ch, "code": nxt}, headers=H).status_code == 401)
    r = c.post("/api/auth/login/totp", json={"challenge": ch, "code": codes[0].upper()}, headers=H)
    check("recovery code signs in", r.status_code == 200 and r.json()["recovery_codes_left"] == 9)
    c.post("/api/auth/logout", headers=H)
    ch = c.post("/api/auth/login", json={"username": "owner", "password": PW}, headers=H).json()["challenge"]
    check("recovery code is single-use",
          c.post("/api/auth/login/totp", json={"challenge": ch, "code": codes[0]}, headers=H).status_code == 401)

    check("unknown user → 401",
          c.post("/api/auth/login", json={"username": "ghost", "password": PW}, headers=H).status_code == 401)
    statuses = [c.post("/api/auth/login", json={"username": "owner", "password": "wrong-password"},
                       headers=H).status_code for _ in range(5)]
    check("5 wrong passwords → locked (429)", statuses[-1] == 429)
    check("locked even with right password",
          c.post("/api/auth/login", json={"username": "owner", "password": PW}, headers=H).status_code == 429)

    # Lockout is per (account, IP): another IP can still sign in.
    from app.database import SessionLocal as _SL
    db = _SL()
    u = auth.get_user(db, "owner")
    auth._IP_FAILS.clear(); u.locked_until = None; u.failed_logins = 0; db.commit()
    for _ in range(5):
        try:
            auth.authenticate_password(db, "owner", "wrong-password", ip="6.6.6.6")
        except auth.AuthError:
            pass
    try:
        auth.authenticate_password(db, "owner", "wrong-password", ip="6.6.6.6"); bot_locked = False
    except auth.AuthError as e:
        bot_locked = e.status == 429
    check("attacker IP locked after 5 failures", bot_locked)
    try:
        check("owner on another IP not locked out", auth.authenticate_password(db, "owner", PW, ip="1.2.3.4").username == "owner")
    except auth.AuthError:
        check("owner on another IP not locked out", False)
    auth._IP_FAILS.clear()
    for i in range(auth.ACCOUNT_MAX_FAILURES):
        try:
            auth.authenticate_password(db, "owner", "wrong-password", ip=f"10.0.{i}.1")
        except auth.AuthError:
            pass
    try:
        auth.authenticate_password(db, "owner", PW, ip="1.2.3.4"); acct_locked = False
    except auth.AuthError as e:
        acct_locked = e.status == 429
    check(f"account backstop locks after {auth.ACCOUNT_MAX_FAILURES} failures from many IPs", acct_locked)
    db.close()

    c.cookies.set(auth.cookie_name(), "forged-token")
    check("forged cookie rejected", c.get("/api/scanner/scores").status_code == 401)

    hardening_checks(c)

    failed = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} passed")
    os.unlink(_TMP.name)
    sys.exit(1 if failed else 0)


def hardening_checks(c: TestClient) -> None:
    from app import main as app_main
    from app.config import get_settings

    s = get_settings()

    r = c.get("/api/health")
    check("security headers on API", r.headers.get("x-frame-options") == "DENY"
          and r.headers.get("x-content-type-options") == "nosniff"
          and r.headers.get("cache-control") == "no-store")
    check("no HSTS on plain-http dev", "strict-transport-security" not in r.headers)
    check("docs on in development", c.get("/docs").status_code == 200)
    check("CORS rejects unknown origin", "access-control-allow-origin" not in c.options(
        "/api/health", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"}).headers)

    # Per-IP limiter
    s.login_attempts_per_ip = 3
    auth._HITS.clear()
    bad = {"username": "nobody", "password": "x" * 12}
    codes = [c.post("/api/auth/login", json=bad, headers=H) for _ in range(4)]
    check("per-IP limit: 4th attempt → 429", [x.status_code for x in codes] == [401, 401, 401, 429]
          and int(codes[-1].headers.get("retry-after", 0)) > 0)
    check("limit also covers 2FA code endpoint",
          c.post("/api/auth/login/totp", json={"challenge": "x", "code": "123456"}, headers=H).status_code == 429)
    auth._HITS.clear()
    s.login_attempts_per_ip = 1000
    s.login_attempts_global = 2
    for _ in range(2):
        auth.rate_limited("10.0.0.1")
    check("global cap blocks a fresh IP", auth.rate_limited("10.0.0.99") > 0)
    auth._HITS.clear()
    s.login_attempts_global = 100

    # Real client IP behind proxies
    s.forwarded_hops = 0
    check("hops=0 ignores X-Forwarded-For", auth.client_ip("1.1.1.1", "6.6.6.6") == "1.1.1.1")
    s.forwarded_hops = 1
    check("hops=1 (Caddy) takes last XFF entry", auth.client_ip("127.0.0.1", "6.6.6.6, 2.2.2.2") == "2.2.2.2")
    s.forwarded_hops = 2
    check("hops=2 (Vercel→Caddy) ignores spoofed left entries",
          auth.client_ip("127.0.0.1", "6.6.6.6, 3.3.3.3, 76.76.21.1") == "3.3.3.3")
    s.forwarded_hops = 0

    # Production refuses unsafe settings
    s.app_env, s.auth_cookie_secure = "production", False
    try:
        app_main._check_production_config()
        refused = False
    except app_main.InsecureConfig:
        refused = True
    check("production refuses insecure cookie", refused)
    s.auth_cookie_secure = True
    try:
        app_main._check_production_config()
        ok = True
    except app_main.InsecureConfig:
        ok = False
    check("production accepts safe config", ok)
    check("__Host- cookie over HTTPS", auth.cookie_name() == "__Host-algotra_session")
    check("production health reveals nothing", c.get("/api/health").json() == {"status": "ok"})
    s.app_env, s.auth_cookie_secure = "development", False

    from fastapi.testclient import TestClient as TC
    s.app_env, s.auth_cookie_secure = "production", True
    prod = TC(app_main.create_app())
    check("docs hidden in production", prod.get("/docs").status_code == 404
          and prod.get("/openapi.json").status_code == 404)
    check("HSTS sent when cookie is Secure", "strict-transport-security" in prod.get("/api/health").headers)
    s.app_env, s.auth_cookie_secure = "development", False


if __name__ == "__main__":
    main()
