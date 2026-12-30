"""Sign-in endpoints. Everything here is reachable without a session; the
middleware in main.py guards every other /api route."""

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db
from ..services import auth

router = APIRouter(prefix="/auth", tags=["auth"])


class SetupIn(BaseModel):
    setup_code: str
    username: str
    password: str


class LoginIn(BaseModel):
    username: str
    password: str


class TotpIn(BaseModel):
    challenge: str
    code: str


class CodeIn(BaseModel):
    code: str


class PasswordIn(BaseModel):
    current_password: str
    new_password: str


def _err(e: auth.AuthError):
    raise HTTPException(status_code=e.status, detail=str(e))


def _set_cookie(resp: Response, token: str) -> None:
    s = get_settings()
    resp.set_cookie(auth.cookie_name(), token, httponly=True, samesite="strict",
                    secure=s.auth_cookie_secure, path="/",
                    max_age=int(s.auth_session_max_days * 86400))


def _ip(req: Request) -> str:
    return auth.client_ip(req.client.host if req.client else None, req.headers.get("x-forwarded-for"))


def _client(req: Request) -> tuple[str | None, str | None]:
    return _ip(req), req.headers.get("user-agent")


def _throttle(req: Request) -> None:
    """Per-IP + global cap on sign-in attempts (password, code, setup)."""
    wait = auth.rate_limited(_ip(req))
    if wait:
        raise HTTPException(status_code=429, headers={"Retry-After": str(wait)},
                            detail=f"Too many sign-in attempts — try again in {max(1, wait // 60)} min.")


def _current(req: Request, db: Session):
    hit = auth.session_for_token(db, req.cookies.get(auth.cookie_name()))
    if hit is None:
        raise HTTPException(status_code=401, detail="Not signed in.")
    return hit


def _user_view(u, sess) -> dict:
    return {"username": u.username, "totp_enabled": bool(u.totp_enabled),
            "mfa": bool(sess.mfa), "recovery_codes_left": auth.recovery_codes_left(u)}


@router.get("/state")
def state(request: Request, db: Session = Depends(get_db)):
    """What the sign-in screen should show."""
    s = get_settings()
    base = {"enabled": s.auth_enabled, "require_2fa": s.auth_require_2fa}
    if not s.auth_enabled:
        return {**base, "status": "open"}
    if auth.user_count(db) == 0:
        return {**base, "status": "setup"}
    hit = auth.session_for_token(db, request.cookies.get(auth.cookie_name()))
    if hit is None:
        return {**base, "status": "login"}
    sess, u = hit
    if not auth.session_ok(sess, u):
        return {**base, "status": "enroll", "user": _user_view(u, sess)}
    return {**base, "status": "ok", "user": _user_view(u, sess)}


@router.post("/setup")
def setup(body: SetupIn, request: Request, response: Response, db: Session = Depends(get_db)):
    """Create the first (owner) account. Needs the one-time setup code."""
    _throttle(request)
    try:
        u = auth.setup_first_user(db, body.setup_code, body.username, body.password)
    except auth.AuthError as e:
        _err(e)
    ip, ua = _client(request)
    _set_cookie(response, auth.create_session(db, u, mfa=False, ip=ip, ua=ua))
    return {"step": "enroll" if get_settings().auth_require_2fa else "done"}


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    _throttle(request)
    try:
        u = auth.authenticate_password(db, body.username, body.password, _ip(request))
    except auth.AuthError as e:
        _err(e)
    if u.totp_enabled:
        return {"step": "totp", "challenge": auth.new_challenge(u)}
    # Password OK but no 2FA yet: a limited session that can only enrol.
    ip, ua = _client(request)
    _set_cookie(response, auth.create_session(db, u, mfa=False, ip=ip, ua=ua))
    return {"step": "enroll" if get_settings().auth_require_2fa else "done"}


@router.post("/login/totp")
def login_totp(body: TotpIn, request: Request, response: Response, db: Session = Depends(get_db)):
    _throttle(request)
    try:
        u = auth.take_challenge_user(db, body.challenge)
        kind = auth.verify_second_factor(db, u, body.code, _ip(request))
    except auth.AuthError as e:
        if e.status == 429:
            auth.drop_challenge(body.challenge)
        _err(e)
    auth.drop_challenge(body.challenge)
    ip, ua = _client(request)
    _set_cookie(response, auth.create_session(db, u, mfa=True, ip=ip, ua=ua))
    return {"step": "done", "used_recovery_code": kind == "recovery",
            "recovery_codes_left": auth.recovery_codes_left(u)}


@router.post("/2fa/begin")
def totp_begin(request: Request, db: Session = Depends(get_db)):
    """Start (or restart) authenticator setup. If 2FA is already on, only a
    fully signed-in session may replace it."""
    sess, u = _current(request, db)
    if u.totp_enabled and not sess.mfa:
        raise HTTPException(status_code=403, detail="Sign in with your current code first.")
    return auth.begin_totp_enrollment(db, u)


@router.post("/2fa/confirm")
def totp_confirm(body: CodeIn, request: Request, db: Session = Depends(get_db)):
    _throttle(request)
    sess, u = _current(request, db)
    if u.totp_enabled and not sess.mfa:
        raise HTTPException(status_code=403, detail="Sign in with your current code first.")
    try:
        codes = auth.confirm_totp_enrollment(db, u, body.code)
    except auth.AuthError as e:
        _err(e)
    sess.mfa = True
    db.commit()
    # Any other (older) sessions were signed in before this 2FA existed.
    auth.end_all_sessions(db, u.id, keep_token=request.cookies.get(auth.cookie_name()))
    return {"recovery_codes": codes}


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    auth.end_session(db, request.cookies.get(auth.cookie_name()))
    response.delete_cookie(auth.cookie_name(), path="/")
    return {"ok": True}


@router.post("/logout-all")
def logout_all(request: Request, response: Response, db: Session = Depends(get_db)):
    _sess, u = _current(request, db)
    n = auth.end_all_sessions(db, u.id)
    response.delete_cookie(auth.cookie_name(), path="/")
    return {"ok": True, "ended": n}


@router.post("/password")
def change_password(body: PasswordIn, request: Request, db: Session = Depends(get_db)):
    _throttle(request)
    sess, u = _current(request, db)
    if not auth.session_ok(sess, u):
        raise HTTPException(status_code=403, detail="Finish 2FA setup first.")
    if not auth.verify_password(body.current_password, u.password_hash):
        raise HTTPException(status_code=401, detail="Current password is wrong.")
    try:
        auth.check_password_policy(body.new_password, u.username)
    except auth.AuthError as e:
        _err(e)
    u.password_hash = auth.hash_password(body.new_password)
    db.commit()
    ended = auth.end_all_sessions(db, u.id, keep_token=request.cookies.get(auth.cookie_name()))
    return {"ok": True, "other_sessions_ended": ended}
