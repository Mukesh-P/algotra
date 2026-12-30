"""Login: username + password + authenticator-app 2FA (TOTP), cookie sessions.

Design, briefly:
- Passwords: scrypt (stdlib), per-user random salt; never stored or logged.
- 2FA: RFC 6238 TOTP (pyotp) — any authenticator app. A used time-step can't be
  replayed. Ten one-time recovery codes (stored hashed) cover a lost phone.
- Sessions: random 256-bit token in an HttpOnly, SameSite=Strict cookie; only
  its SHA-256 is stored. Idle and absolute expiry from settings.
- Lockout: 5 wrong passwords or 2FA codes → the account locks for 15 minutes.
- First account: needs a one-time setup code written to backend/.auth_setup_code
  (owner-only file) at startup, so whoever can merely reach the site can't claim
  the admin account first.
- Locked out entirely? `scripts/auth_admin.py` resets a password or 2FA from
  the machine itself.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import pyotp
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import AuthSession, User

COOKIE = "algotra_session"


def cookie_name() -> str:
    """`__Host-` prefix over HTTPS: browsers then insist the cookie is Secure,
    host-only (no Domain) and path=/, so a sibling subdomain can't plant or
    overwrite it. Plain-http localhost can't use the prefix."""
    return f"__Host-{COOKIE}" if get_settings().auth_cookie_secure else COOKIE
ISSUER = "Algotra"
MIN_PASSWORD = 10
MAX_FAILURES = 5            # wrong password/code tries per (account, client IP) …
LOCK_MINUTES = 15           # … before THAT IP is locked out of that account
ACCOUNT_MAX_FAILURES = 25   # backstop: failures from ALL IPs before the whole account locks
CHALLENGE_SECONDS = 300
RECOVERY_CODES = 10

_SETUP_FILE = Path(__file__).resolve().parents[2] / ".auth_setup_code"

# scrypt cost: n=2^15, r=8 → ~32 MiB and ~50–100 ms per hash.
_N, _R, _P = 2 ** 15, 8, 1


class AuthError(Exception):
    """A login/enrolment failure with a user-facing message and HTTP status."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# ── Passwords ─────────────────────────────────────────────────────────


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P,
                        maxmem=64 * 1024 * 1024, dklen=64)
    b = lambda x: base64.b64encode(x).decode()  # noqa: E731
    return f"scrypt${_N}${_R}${_P}${b(salt)}${b(dk)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _algo, n, r, p, salt, dk = stored.split("$")
        got = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n),
                             r=int(r), p=int(p), maxmem=64 * 1024 * 1024,
                             dklen=len(base64.b64decode(dk)))
        return hmac.compare_digest(got, base64.b64decode(dk))
    except Exception:  # noqa: BLE001 — malformed hash = no match
        return False


#: Burned on unknown usernames so response time doesn't reveal which exist.
_DUMMY_HASH = hash_password(secrets.token_hex(16))


def check_password_policy(password: str, username: str = "") -> None:
    if len(password) < MIN_PASSWORD:
        raise AuthError(f"Password must be at least {MIN_PASSWORD} characters.")
    if username and username.lower() in password.lower():
        raise AuthError("Password must not contain the username.")


# ── Users ─────────────────────────────────────────────────────────────


def user_count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(User)) or 0


def get_user(db: Session, username: str) -> User | None:
    return db.scalars(select(User).where(
        func.lower(User.username) == username.strip().lower())).first()


def create_user(db: Session, username: str, password: str) -> User:
    username = username.strip()
    if not (3 <= len(username) <= 40) or not username.replace("_", "").replace(".", "").replace("-", "").isalnum():
        raise AuthError("Username: 3–40 letters, digits, '.', '_' or '-'.")
    if get_user(db, username):
        raise AuthError("That username is taken.")
    check_password_policy(password, username)
    u = User(username=username, password_hash=hash_password(password))
    db.add(u)
    db.commit()
    return u


# Failures per (account, client IP), in memory. A bot hammering your username
# only locks ITSELF out; you can still sign in from your own devices. The
# account-wide lock (in the DB) is a backstop against many IPs at once.
_IP_FAILS: dict[tuple[int, str], list[float]] = {}


def _ip_fails(u: User, ip: str) -> list[float]:
    cutoff = time.time() - LOCK_MINUTES * 60
    key = (u.id, ip or "unknown")
    hits = [t for t in _IP_FAILS.get(key, []) if t > cutoff]
    _IP_FAILS[key] = hits
    return hits


def _locked(u: User, ip: str = "") -> bool:
    if u.locked_until and u.locked_until > datetime.utcnow():
        return True
    with _HITS_LOCK:
        return len(_ip_fails(u, ip)) >= MAX_FAILURES


def _fail(db: Session, u: User, ip: str = "") -> None:
    with _HITS_LOCK:
        _ip_fails(u, ip).append(time.time())
        if len(_IP_FAILS) > 10_000:
            cutoff = time.time() - LOCK_MINUTES * 60
            for k in [k for k, v in _IP_FAILS.items() if not v or v[-1] < cutoff]:
                _IP_FAILS.pop(k, None)
    u.failed_logins = (u.failed_logins or 0) + 1
    if u.failed_logins >= ACCOUNT_MAX_FAILURES:
        u.locked_until = datetime.utcnow() + timedelta(minutes=LOCK_MINUTES)
        u.failed_logins = 0
    db.commit()


def _succeed(db: Session, u: User, ip: str = "") -> None:
    with _HITS_LOCK:
        _IP_FAILS.pop((u.id, ip or "unknown"), None)
    u.failed_logins = 0
    db.commit()


def _locked_error(u: User, ip: str = "") -> AuthError:
    if u.locked_until and u.locked_until > datetime.utcnow():
        mins = max(1, int((u.locked_until - datetime.utcnow()).total_seconds() // 60) + 1)
    else:
        with _HITS_LOCK:
            oldest = min(_ip_fails(u, ip) or [time.time()])
        mins = max(1, int((oldest + LOCK_MINUTES * 60 - time.time()) // 60) + 1)
    return AuthError(f"Too many failed attempts — try again in {mins} min.", 429)


def authenticate_password(db: Session, username: str, password: str, ip: str = "") -> User:
    u = get_user(db, username)
    if u is None:
        verify_password(password, _DUMMY_HASH)   # same timing as a real check
        time.sleep(0.3)
        raise AuthError("Wrong username or password.", 401)
    if _locked(u, ip):
        raise _locked_error(u, ip)
    if not verify_password(password, u.password_hash):
        _fail(db, u, ip)
        time.sleep(0.3)
        if _locked(u, ip):
            raise _locked_error(u, ip)
        raise AuthError("Wrong username or password.", 401)
    return u


# ── Setup code (first account) ────────────────────────────────────────


def ensure_setup_code(db: Session) -> str | None:
    """While no account exists, keep a one-time setup code in an owner-only
    file next to the database. Returns it (or None once an account exists)."""
    if user_count(db) > 0:
        try:
            _SETUP_FILE.unlink()
        except FileNotFoundError:
            pass
        return None
    try:
        code = _SETUP_FILE.read_text().strip()
        if code:
            return code
    except FileNotFoundError:
        pass
    code = "-".join(secrets.token_hex(3) for _ in range(3))   # e.g. 3f9a1c-…
    _SETUP_FILE.write_text(code + "\n")
    os.chmod(_SETUP_FILE, 0o600)
    return code


def setup_first_user(db: Session, setup_code: str, username: str, password: str) -> User:
    if user_count(db) > 0:
        raise AuthError("Setup is already done — sign in instead.", 409)
    expected = ensure_setup_code(db) or ""
    if not hmac.compare_digest(setup_code.strip().lower(), expected.lower()):
        time.sleep(0.5)
        raise AuthError("Wrong setup code. It's in backend/.auth_setup_code on the server.", 403)
    u = create_user(db, username, password)
    ensure_setup_code(db)   # deletes the file now an account exists
    return u


# ── TOTP (authenticator app) ──────────────────────────────────────────


def _step(t: float | None = None) -> int:
    return int((t or time.time()) // 30)


def _totp_step_match(secret: str, code: str) -> int | None:
    """The 30-s time step `code` is valid for (±1 step for clock drift), or None."""
    code = code.strip().replace(" ", "")
    if not (code.isdigit() and len(code) == 6):
        return None
    totp = pyotp.TOTP(secret)
    now = time.time()
    for off in (0, -1, 1):
        if hmac.compare_digest(totp.at(now + off * 30), code):
            return _step(now) + off
    return None


def _hash_code(code: str) -> str:
    return hashlib.sha256(code.strip().lower().replace("-", "").encode()).hexdigest()


def _new_recovery_codes() -> list[str]:
    return [f"{secrets.token_hex(2)}-{secrets.token_hex(2)}-{secrets.token_hex(2)}"
            for _ in range(RECOVERY_CODES)]


def verify_second_factor(db: Session, u: User, code: str, ip: str = "") -> str:
    """Accept a current TOTP code (each time step once) or an unused recovery
    code. Returns 'totp' or 'recovery'; raises AuthError and counts failures."""
    if _locked(u, ip):
        raise _locked_error(u, ip)
    step = _totp_step_match(u.totp_secret or "", code) if u.totp_secret else None
    if step is not None and step > (u.totp_last_step or 0):
        u.totp_last_step = step
        _succeed(db, u, ip)
        return "totp"
    hashes = json.loads(u.recovery_codes or "[]")
    h = _hash_code(code)
    if h in hashes:
        hashes.remove(h)
        u.recovery_codes = json.dumps(hashes)
        _succeed(db, u, ip)
        return "recovery"
    _fail(db, u, ip)
    if _locked(u, ip):
        raise _locked_error(u, ip)
    raise AuthError("That code didn't work — check the app and try the current code.", 401)


def begin_totp_enrollment(db: Session, u: User) -> dict:
    """New pending secret + otpauth URI + QR (SVG). Not active until confirmed."""
    import segno

    secret = pyotp.random_base32()
    u.totp_pending_secret = secret
    db.commit()
    uri = pyotp.TOTP(secret).provisioning_uri(name=u.username, issuer_name=ISSUER)
    qr = segno.make(uri, error="m")
    svg = qr.svg_inline(scale=5, dark="#0f172a", light="#ffffff", border=2)
    return {"secret": secret, "uri": uri, "qr_svg": svg}


def confirm_totp_enrollment(db: Session, u: User, code: str) -> list[str]:
    """Activate the pending secret once the user proves their app has it.
    Returns fresh recovery codes (shown once)."""
    if not u.totp_pending_secret:
        raise AuthError("Start 2FA setup first.")
    step = _totp_step_match(u.totp_pending_secret, code)
    if step is None:
        raise AuthError("That code didn't match — make sure you scanned the latest QR code.", 401)
    codes = _new_recovery_codes()
    u.totp_secret, u.totp_pending_secret = u.totp_pending_secret, None
    u.totp_enabled, u.totp_last_step = True, step
    u.recovery_codes = json.dumps([_hash_code(c) for c in codes])
    db.commit()
    return codes


def recovery_codes_left(u: User) -> int:
    return len(json.loads(u.recovery_codes or "[]"))


# ── Login challenges (password OK, waiting for the 2FA code) ──────────

_CHALLENGES: dict[str, tuple[int, float]] = {}


def new_challenge(u: User) -> str:
    now = time.time()
    for k in [k for k, (_uid, exp) in _CHALLENGES.items() if exp < now]:
        _CHALLENGES.pop(k, None)
    token = secrets.token_urlsafe(24)
    _CHALLENGES[token] = (u.id, now + CHALLENGE_SECONDS)
    return token


def take_challenge_user(db: Session, token: str) -> User:
    hit = _CHALLENGES.get(token or "")
    if not hit or hit[1] < time.time():
        _CHALLENGES.pop(token or "", None)
        raise AuthError("Sign-in timed out — enter your password again.", 401)
    u = db.get(User, hit[0])
    if u is None:
        raise AuthError("Sign-in timed out — enter your password again.", 401)
    return u


def drop_challenge(token: str) -> None:
    _CHALLENGES.pop(token or "", None)


# ── Sessions ──────────────────────────────────────────────────────────


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(db: Session, u: User, mfa: bool, ip: str | None, ua: str | None) -> str:
    s = get_settings()
    token = secrets.token_urlsafe(32)
    now = datetime.utcnow()
    db.add(AuthSession(token_hash=_token_hash(token), user_id=u.id, mfa=mfa,
                       created_at=now, last_seen_at=now,
                       expires_at=now + timedelta(days=s.auth_session_max_days),
                       ip=(ip or "")[:64], user_agent=(ua or "")[:200]))
    u.last_login_at = now
    u.failed_logins = 0
    db.commit()
    return token


def session_for_token(db: Session, token: str | None) -> tuple[AuthSession, User] | None:
    """The live session for a cookie token (touching last-seen), or None."""
    if not token:
        return None
    sess = db.scalars(select(AuthSession).where(
        AuthSession.token_hash == _token_hash(token))).first()
    if sess is None:
        return None
    now = datetime.utcnow()
    idle = timedelta(hours=get_settings().auth_session_idle_hours)
    if sess.expires_at <= now or sess.last_seen_at + idle <= now:
        db.delete(sess)
        db.commit()
        return None
    u = db.get(User, sess.user_id)
    if u is None:
        return None
    if (now - sess.last_seen_at).total_seconds() > 60:
        sess.last_seen_at = now
        db.commit()
    return sess, u


def end_session(db: Session, token: str | None) -> None:
    if token:
        db.execute(delete(AuthSession).where(AuthSession.token_hash == _token_hash(token)))
        db.commit()


def end_all_sessions(db: Session, user_id: int, keep_token: str | None = None) -> int:
    q = delete(AuthSession).where(AuthSession.user_id == user_id)
    if keep_token:
        q = q.where(AuthSession.token_hash != _token_hash(keep_token))
    n = db.execute(q).rowcount or 0
    db.commit()
    return n


# ── Sign-in rate limit (per client IP + global) ───────────────────────

RATE_WINDOW = 15 * 60
_HITS: dict[str, list[float]] = {}
_HITS_LOCK = threading.Lock()


def client_ip(peer: str | None, forwarded_for: str | None) -> str:
    """The real client IP. With N trusted proxies in front, each appends the
    address it received from, so the client is the Nth entry from the right of
    X-Forwarded-For. Anything further left is client-supplied and ignored."""
    hops = max(0, get_settings().forwarded_hops)
    if hops == 0 or not forwarded_for:
        return peer or "unknown"
    chain = [p.strip() for p in forwarded_for.split(",") if p.strip()]
    # The last proxy's own peer address isn't in the header; it's `peer`.
    chain.append(peer or "unknown")
    return chain[-(hops + 1)] if len(chain) > hops else chain[0]


def rate_limited(ip: str) -> int:
    """Count one sign-in attempt from `ip`. Returns 0 if allowed, else the
    seconds to wait. A global cap backstops IP spoofing / botnets."""
    s = get_settings()
    now = time.time()
    with _HITS_LOCK:
        for key, cap in ((f"ip:{ip}", s.login_attempts_per_ip), ("global", s.login_attempts_global)):
            hits = [t for t in _HITS.get(key, []) if t > now - RATE_WINDOW]
            _HITS[key] = hits
            if len(hits) >= cap:
                return int(hits[0] + RATE_WINDOW - now) + 1
        for key in (f"ip:{ip}", "global"):
            _HITS[key].append(now)
        if len(_HITS) > 10_000:   # bound memory under a flood of distinct IPs
            for k in [k for k, v in _HITS.items() if not v or v[-1] < now - RATE_WINDOW]:
                _HITS.pop(k, None)
    return 0


def session_ok(sess: AuthSession, u: User) -> bool:
    """Fully signed in: 2FA passed, or 2FA not required by config."""
    return sess.mfa or not get_settings().auth_require_2fa
