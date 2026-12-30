# Live deployment: Azure VM + Tailscale

This is how the running instance is deployed. The VM has **no public ports**:
- SSH works only over Tailscale.
- The site is served by `tailscale serve`, made public with `tailscale funnel`.
- Apps listen only on `127.0.0.1`.

| Part | What it is |
|---|---|
| VM | Azure for Students, `B2s_v2` (2 vCPU, 8 GB), Ubuntu 24.04, 64 GB Standard SSD (LRS) |
| HTTPS + access | Tailscale. `tailscale serve` gives the `*.ts.net` certificate; `tailscale funnel` makes it public |
| Processes | systemd units in [`systemd/`](systemd/). They run as the unprivileged `algotra` user, sandboxed, and restart on failure |
| Website | The backend serves the built React app itself (`FRONTEND_DIST`), so no nginx/Caddy is needed |
| Backups | [`../backup/hf_backup.py`](../backup/hf_backup.py) runs nightly at 02:30 IST to a **private** Hugging Face dataset. It keeps 3 nights and checks integrity |
| Broker | **No Angel One credentials on the server**; `PAPER_TRADING=true` |

## Layout on the server
```
/srv/algotra/                 owned by user `algotra`
├── app/                      git clone of this repo  (+ frontend/dist copied in)
├── tragent/                  git clone of Tragent
├── data/                     algotra.db, tragent.db   (700)
├── backup-venv/              huggingface_hub for the backup job
├── backup.env                HF_TOKEN=…  (600, fine-grained: this dataset only)
└── app/.env                  production settings (600) — see below
```

## Build it from scratch
1. **Create the VM in the Azure portal.**
   - Settings: Ubuntu 24.04 x64, B2s_v2, SSH key (Ed25519), Standard SSD, auto-shutdown off, no managed identity.
   - Student subscriptions only allow some regions. Check under **Policy → Assignments → Allowed locations**.
   - Leave SSH (22) open **only until Tailscale works** (step 6).
2. **Base setup:**
   ```bash
   sudo apt update && sudo apt -y upgrade
   sudo apt -y install git python3-venv python3-pip sqlite3 zstd unattended-upgrades
   sudo dpkg-reconfigure -f noninteractive unattended-upgrades
   sudo adduser --system --group --home /srv/algotra algotra
   ```
3. **Code and Python environments.** The repos are public, so no deploy keys are needed:
   ```bash
   sudo -u algotra -H bash -c '
     cd /srv/algotra
     git clone --depth 1 https://github.com/Mukesh-P/algotra.git app
     git clone --depth 1 https://github.com/Mukesh-P/tragent.git tragent
     cd app/backend && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
     cd /srv/algotra/tragent && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
     cd /srv/algotra && python3 -m venv backup-venv && backup-venv/bin/pip install huggingface_hub'
   ```
4. **Data, website and settings.**
   - **Data:** restore the newest backup with `hf_backup.py restore` (`DATA_DIR=/srv/algotra/data`), or `scp` a `.backup` copy from another machine.
   - **Website:** build it on a machine with Node (`cd frontend && npm ci && npm run build`), then copy `frontend/dist/` to `/srv/algotra/app/frontend/dist/`.
   - **`/srv/algotra/app/.env`:**
     ```ini
     APP_ENV=production
     AUTH_ENABLED=true
     AUTH_REQUIRE_2FA=true
     AUTH_COOKIE_SECURE=true
     AUTH_SESSION_IDLE_HOURS=168
     AUTH_SESSION_MAX_DAYS=30
     FORWARDED_HOPS=1          # tailscale serve/funnel puts the real client IP in X-Forwarded-For
     CORS_ORIGINS=
     FRONTEND_DIST=/srv/algotra/app/frontend/dist
     PAPER_TRADING=true
     DATABASE_URL=sqlite:////srv/algotra/data/algotra.db
     TRAGENT_ENABLED=true
     TRAGENT_URL=http://127.0.0.1:8100
     TRAGENT_MODE=shadow
     ```
   - **Permissions:** `chown -R algotra:algotra /srv/algotra`; `chmod 700 data`; `chmod 600` on every `.env`, `backup.env` and `*.db`.
5. **Services.** Copy [`systemd/*`](systemd/) to `/etc/systemd/system/` and set `BACKUP_REPO` in `algotra-backup.service`. Then:
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now tragent tragent-watch algotra algotra-backup.timer
   ```
6. **Tailscale:**
   ```bash
   curl -fsSL https://tailscale.com/install.sh | sh
   sudo tailscale up --ssh --hostname=algotra-vm      # open the printed link to approve
   sudo tailscale serve --bg 8000                     # private HTTPS (enable HTTPS in admin → DNS)
   sudo tailscale funnel --bg 8000                    # OPTIONAL: public (enable Funnel when prompted)
   ```
   - In the Tailscale admin, **disable key expiry** for the VM.
   - Confirm `ssh <user>@<tailscale-ip>` works, then **delete the port 22 inbound rule** in Azure → VM → Networking.

## Day-to-day
| Task | Command (from your Mac, Tailscale on) |
|---|---|
| Deploy new code | `ssh algotra-vm 'sudo -u algotra -H git -C /srv/algotra/app pull --ff-only && sudo systemctl restart algotra'` |
| Logs | `ssh algotra-vm 'sudo journalctl -u algotra -f'` |
| Account admin | `ssh -t algotra-vm 'sudo -u algotra bash -c "set -a; . /srv/algotra/app/.env; set +a; cd /srv/algotra/app/backend && .venv/bin/python scripts/auth_admin.py list"'` (also `add-user`, `reset-password`, `unlock`, `revoke-sessions`) |
| Run a backup now | `ssh algotra-vm 'sudo systemctl start algotra-backup'` |
| Next backup time | `ssh algotra-vm 'systemctl list-timers algotra-backup.timer'` |
| Make private again | `ssh algotra-vm 'sudo tailscale funnel --https=443 off'` |

Frontend changes need a rebuild on the Mac and a fresh copy of `dist/`, because the server has no Node.

Keep an eye on Azure **Cost Management**. This setup costs about $1 a day.
