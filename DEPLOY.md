# Deploying Algotra to the internet

> **The live instance runs on an Azure VM behind Tailscale. See [deploy/azure/README.md](deploy/azure/README.md).**
> The options below are the general guide. [deploy/ANDROID.md](deploy/ANDROID.md) covers a spare-phone host.

Vercel can host the **frontend only**. The backend needs four things Vercel's
serverless functions don't provide:
- an always-on process
- background threads for score refresh, the daily update and Tragent
- a writable 2.4 GB SQLite file
- requests that run for minutes

Run the backend on a small always-on server (any Linux VPS, about 2 GB RAM) behind Caddy.

## Pick a layout

| | Option A (recommended) | Option B |
|---|---|---|
| Frontend | Caddy on the VPS serves `frontend/dist` | Vercel |
| API | Same domain, `/api` | Vercel rewrites `/api/*` to `api.your-domain` |
| `FORWARDED_HOPS` | `1` | `2` |
| Why | One origin and one place to secure. The real client IP is reliable | Vercel's CDN. Someone who calls `api.your-domain` directly can fake their IP, but the global cap still limits them |

In both layouts the browser only ever talks to **one origin**. That's required:
the login cookie is `SameSite=Strict` and won't be sent across sites.

## 1. Server basics
- Allow **SSH keys only**: set `PasswordAuthentication no`.
- Turn on automatic security updates (`unattended-upgrades`).
- Use a firewall that allows only 22, 80 and 443. For example, with `ufw`:
  ```bash
  ufw default deny incoming
  ufw allow 22,80,443/tcp
  ufw enable
  ```
- Create an unprivileged user: `adduser --system --group algotra`. Put the code in `/srv/algotra`, owned by that user.

## 2. Secrets
- Put `.env` at `/srv/algotra/.env` and lock it down: `chmod 600`, owned by `algotra`. Never commit it.
- **Keep Angel One credentials off the server** unless you really need Holdings or live orders there. `ANGEL_PIN` plus `ANGEL_TOTP_SECRET` give full access to your account. The app warns at startup if they're present in production.
- Keep `PAPER_TRADING=true`.
- **On Vercel, never create a `VITE_*` variable containing a secret.** Vite copies those into the public JavaScript. The frontend needs no variables.
- If a secret ever reaches git, deleting it isn't enough. **Change it**: regenerate the API key and TOTP secret, and change the PIN.

## 3. Production `.env`
```ini
APP_ENV=production          # refuses to start if any setting below is unsafe
AUTH_ENABLED=true
AUTH_REQUIRE_2FA=true
AUTH_COOKIE_SECURE=true     # needs HTTPS; the cookie becomes __Host-algotra_session
FORWARDED_HOPS=1            # 2 for Option B
CORS_ORIGINS=               # empty: same-origin only
PAPER_TRADING=true
DATABASE_URL=sqlite:////srv/algotra/backend/algotra.db
```

`APP_ENV=production` also:
- turns off `/docs`, `/redoc` and `/openapi.json`
- reduces `/api/health` to `{"status":"ok"}`
- refuses `CORS_ORIGINS=*`

## 4. Run it
1. Copy [deploy/algotra.service](deploy/algotra.service) into systemd. It runs **one** uvicorn worker on `127.0.0.1:8000` as the `algotra` user, sandboxed. One worker is required: sign-in challenges and rate limits are kept in memory.
2. Copy [deploy/Caddyfile](deploy/Caddyfile) to `/etc/caddy/` and set your domains. Caddy gets HTTPS certificates automatically.
3. For Option A, run `cd frontend && npm ci && npm run build`. Caddy serves `dist/`.
4. For Option B, import `frontend/` into Vercel (framework: Vite). Edit the domain in [frontend/vercel.json](frontend/vercel.json).
5. **Create your account straight away.** Read `backend/.auth_setup_code` on the server and finish setup and 2FA before you share the URL anywhere.

Tragent, if you run it there: start it with `--host 127.0.0.1`, which is uvicorn's default. **Never expose port 8100**, because it has no login.

## 5. What's protected, and where

| Threat | Defence |
|---|---|
| Password guessing | 10 attempts per IP and 100 in total per 15 min. Each account locks after 5 failures. scrypt hashes |
| Stolen password | Mandatory TOTP 2FA. A code can't be reused. Recovery codes are stored hashed |
| Session theft | Cookie flags: `__Host-`, HttpOnly, Secure, SameSite=Strict. Only a token hash is stored. Sessions expire after 12 h idle or 7 days at most |
| CSRF | `SameSite=Strict`, plus a required `X-Requested-With` header on every change |
| XSS | React escaping, a CSP (`script-src 'self'`), and only `http(s)` links from scraped data |
| Clickjacking | `X-Frame-Options: DENY` and CSP `frame-ancestors 'none'` |
| Leaking API data | `Cache-Control: no-store` on `/api`. No public docs. Health shows nothing |
| Big or slow requests | Caddy limits bodies to 1 MB and times out after 120 s |
| A hacked app process | Runs as a non-root user under the systemd sandbox, with nothing exposed except Caddy |

## 6. Ongoing
- Back up `algotra.db`, encrypted. It holds your holdings, orders and login data.
- Run `pip-audit` and `npm audit` now and then. Keep Caddy and the OS updated.
- Run `scripts/auth_admin.py list` occasionally to check active sessions.
- The data comes from Screener.in scraping and Yahoo. Keep the site **private to
  you**. Republishing that data, or showing buy ratings to other people, raises
  terms-of-service issues, and in India showing buy ratings may need a SEBI registration.
