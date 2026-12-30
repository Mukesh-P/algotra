"""Account admin from the machine itself (works even when you can't sign in).

Only someone with a shell on the server can run this — there is deliberately
no way to create accounts from the website.

    cd backend
    .venv/bin/python scripts/auth_admin.py list
    .venv/bin/python scripts/auth_admin.py add-user <username>         # sets up 2FA at first sign-in
    .venv/bin/python scripts/auth_admin.py reset-password <username>
    .venv/bin/python scripts/auth_admin.py reset-2fa <username>      # re-enrol at next sign-in
    .venv/bin/python scripts/auth_admin.py unlock <username>
    .venv/bin/python scripts/auth_admin.py revoke-sessions <username>
    .venv/bin/python scripts/auth_admin.py delete-user <username>
"""

import getpass
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.database import SessionLocal, init_db  # noqa: E402
from app.models import AuthSession, User  # noqa: E402
from app.services import auth  # noqa: E402


def _user(db, name: str) -> User:
    u = auth.get_user(db, name)
    if u is None:
        sys.exit(f"No user named {name!r}.")
    return u


def main(argv: list[str]) -> None:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return
    cmd, args = argv[0], argv[1:]
    init_db()
    db = SessionLocal()
    try:
        if cmd == "list":
            users = db.scalars(select(User).order_by(User.id)).all()
            if not users:
                print("No accounts yet. Setup code:", auth.ensure_setup_code(db))
            for u in users:
                n = len(db.scalars(select(AuthSession.id).where(AuthSession.user_id == u.id)).all())
                lock = f" LOCKED until {u.locked_until:%H:%M} UTC" if auth._locked(u) else ""
                print(f"{u.username:20s} 2FA={'on ' if u.totp_enabled else 'off'} "
                      f"recovery_left={auth.recovery_codes_left(u)} sessions={n} "
                      f"last_login={u.last_login_at or '-'}{lock}")
            return
        if not args:
            sys.exit(f"Usage: auth_admin.py {cmd} <username>")
        if cmd == "add-user":
            if auth.user_count(db) == 0:
                sys.exit("No accounts yet — create the first one on the website with the setup code.")
            if auth.get_user(db, args[0]):
                sys.exit(f"{args[0]!r} already exists.")
            print("Note: every account sees and controls the SAME data (paper trades, holdings, watchlist).")
            pw = getpass.getpass(f"Password for {args[0]} (10+ characters): ")
            if pw != getpass.getpass("Repeat: "):
                sys.exit("Passwords differ.")
            try:
                u = auth.create_user(db, args[0], pw)
            except auth.AuthError as e:
                sys.exit(str(e))
            print(f"Created {u.username!r}. At first sign-in they must set up an authenticator app (2FA) "
                  "before anything unlocks.")
            return
        u = _user(db, args[0])
        if cmd == "reset-password":
            pw = getpass.getpass("New password: ")
            if pw != getpass.getpass("Repeat: "):
                sys.exit("Passwords differ.")
            try:
                auth.check_password_policy(pw, u.username)
            except auth.AuthError as e:
                sys.exit(str(e))
            u.password_hash, u.failed_logins, u.locked_until = auth.hash_password(pw), 0, None
            db.commit()
            auth.end_all_sessions(db, u.id)
            print("Password changed; all sessions signed out.")
        elif cmd == "reset-2fa":
            u.totp_secret = u.totp_pending_secret = None
            u.totp_enabled, u.totp_last_step, u.recovery_codes = False, 0, "[]"
            db.commit()
            auth.end_all_sessions(db, u.id)
            print("2FA removed; you'll be asked to set it up again after your password.")
        elif cmd == "unlock":
            u.failed_logins, u.locked_until = 0, None
            db.commit()
            print("Unlocked.")
        elif cmd == "revoke-sessions":
            print(f"Signed out {auth.end_all_sessions(db, u.id)} session(s).")
        elif cmd == "delete-user":
            if input(f"Type {u.username} to delete it: ") != u.username:
                sys.exit("Cancelled.")
            auth.end_all_sessions(db, u.id)
            db.delete(u)
            db.commit()
            print("Deleted.", "Setup code for a new account:", auth.ensure_setup_code(db) or "-")
        else:
            sys.exit(f"Unknown command {cmd!r}. Try --help.")
    finally:
        db.close()


if __name__ == "__main__":
    main(sys.argv[1:])
