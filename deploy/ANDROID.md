# Running Algotra + Tragent 24/7 on a spare Android phone

Written for a Motorola Edge 60 Fusion (8 GB RAM, Android 17), but not yet tested
on it. Any phone with **6 GB+ RAM** and Android 9+ should work. On newer Android
versions, some menu names below may differ slightly. Search Settings for the
keyword if one is missing.

How it fits together:
- **Termux** runs **Ubuntu inside the phone** (`proot-distro`, no root needed).
  - The backend's packages (pandas, and yfinance's `curl_cffi`) won't install in plain Termux.
  - Inside Ubuntu they install normally.
- **Tailscale** makes the phone reachable from your own devices only.
- `start.sh` keeps everything running and restarts it after crashes and reboots.

You type almost everything **from your Mac over SSH**. The phone only needs
tapping through the setup screens.

Placeholders used below:
- `PHONE_IP`: the phone's **Tailscale** address, `100.x.y.z`. Find it in the Tailscale app.
- `TROOT`: `/data/data/com.termux/files/usr/var/lib/proot-distro/installed-rootfs/ubuntu/root`. This is where Ubuntu's `/root` folder lives, seen from Termux.

---

## 1. Phone setup (on the phone)

1. Finish the Android setup wizard and connect to **home Wi-Fi**.
2. Install **F-Droid** from f-droid.org. In F-Droid, install **Termux** and **Termux:Boot**. Don't use the Play Store versions of these: they're outdated and won't work.
3. Install **Tailscale** from the Play Store. Log in with **the same account as your Mac**.
4. In **Settings → Network → VPN → Tailscale ⚙**, turn on **Always-on VPN**.
5. **Battery:**
   - **Settings → Apps → Termux → Battery → Unrestricted**. Do the same for **Tailscale** and **Termux:Boot**.
   - Turn on **Settings → Battery → Charging protection** (Motorola: "Overcharge protection" or an 80% limit). A phone charging 24/7 at 100% swells.
6. **Developer options:**
   - Turn them on with **Settings → About phone →** tap **Build number** 7 times.
   - Then in **Settings → System → Developer options**, turn on **"Disable child process restrictions"**. Without it, Android 12+ kills background processes. If the toggle is missing, see Troubleshooting.
   - In the same menu, turn on **Stay awake** (while charging).
7. Open **Termux:Boot** once, then close it. Opening it once is what lets it run at boot.

## 2. Termux + SSH (on the phone, in Termux)

```bash
pkg update -y && pkg upgrade -y
pkg install -y openssh proot-distro termux-tools
passwd                 # temporary password, only for the next step
sshd                   # SSH server on port 8022
```

**On your Mac:**
```bash
ssh-copy-id -p 8022 PHONE_IP        # enter the temporary password once
ssh -p 8022 PHONE_IP                # you're now in Termux, from your Mac
```

Back in that SSH session, **turn off password login**:
```bash
echo "PasswordAuthentication no" >> $PREFIX/etc/ssh/sshd_config
pkill sshd; sshd
```

## 3. Ubuntu + code (over SSH)

```bash
proot-distro install ubuntu
proot-distro login ubuntu
# ── now inside Ubuntu ──
apt update && apt -y upgrade
apt -y install git python3 python3-venv python3-pip sqlite3 openssh-client
```

**Read-only deploy keys** (the repos are private):
```bash
ssh-keygen -t ed25519 -N "" -f ~/.ssh/algotra_key
ssh-keygen -t ed25519 -N "" -f ~/.ssh/tragent_key
cat ~/.ssh/algotra_key.pub    # → github.com/Mukesh-P/algotra → Settings → Deploy keys → Add (no write access)
cat ~/.ssh/tragent_key.pub    # → github.com/Mukesh-P/tragent → Settings → Deploy keys → Add (no write access)

cat >> ~/.ssh/config <<'EOF'
Host github-algotra
  HostName github.com
  IdentityFile ~/.ssh/algotra_key
Host github-tragent
  HostName github.com
  IdentityFile ~/.ssh/tragent_key
EOF

cd /root
git clone git@github-algotra:Mukesh-P/algotra.git algotra
git clone git@github-tragent:Mukesh-P/tragent.git tragent
```

**Python packages.** This takes 5–15 minutes:
```bash
cd /root/algotra/backend && python3 -m venv .venv && .venv/bin/pip install -U pip && .venv/bin/pip install -r requirements.txt
cd /root/tragent && python3 -m venv .venv && .venv/bin/pip install -U pip && .venv/bin/pip install -r requirements.txt
```

**Settings:**
```bash
cp /root/algotra/deploy/android/env.phone.example /root/algotra/.env
chmod 600 /root/algotra/.env
exit                                   # leave Ubuntu, back to Termux
```

## 4. Copy data + website from the Mac (on the Mac)

```bash
cd ~/Desktop/"College Projects"
TROOT=/data/data/com.termux/files/usr/var/lib/proot-distro/installed-rootfs/ubuntu/root

# Consistent copies of the databases, safe while the apps run
sqlite3 Algotra/backend/algotra.db ".backup /tmp/algotra.db"
sqlite3 Tragent/tragent.db ".backup /tmp/tragent.db"
scp -P 8022 /tmp/algotra.db PHONE_IP:$TROOT/algotra/backend/
scp -P 8022 /tmp/tragent.db  PHONE_IP:$TROOT/tragent/
scp -P 8022 Tragent/.env     PHONE_IP:$TROOT/tragent/.env      # Tragent's settings/keys

# Built website. The phone doesn't need Node.
(cd Algotra/frontend && npm run build)
scp -P 8022 -r Algotra/frontend/dist PHONE_IP:$TROOT/algotra/frontend/
```

Your account, password and 2FA app come along with the database. In
`$TROOT/tragent/.env` on the phone, check that any Algotra URL points at
`http://127.0.0.1:8000`.

## 5. Start it (over SSH, in Termux)

```bash
cp $PREFIX/var/lib/proot-distro/installed-rootfs/ubuntu/root/algotra/deploy/android/start.sh ~/start.sh
echo "PHONE_IP" > ~/.algotra_bind               # the 100.x.y.z address
mkdir -p ~/.termux/boot && printf '#!/data/data/com.termux/files/usr/bin/bash\nbash ~/start.sh\n' > ~/.termux/boot/start && chmod +x ~/.termux/boot/start
bash ~/start.sh
tail -f ~/algotra-logs/algotra.log              # wait for "Application startup complete"; Ctrl+C
```

Open **http://PHONE_IP:8000** on your Mac or phone, with Tailscale on, and sign
in with your usual password and 2FA code.

Reboot the phone once to test: about a minute after unlocking, the site should come back on its own.

## 6. After it works

- **Pick one main copy.**
  - The phone now holds the live data and does the daily price updates.
  - Stop the Mac backend, or use the Mac only for Angel One (Holdings and Live), which stays Mac-only on purpose.
  - Two running copies drift apart.
- **Updating the code:**
  ```bash
  ssh -p 8022 PHONE_IP
  proot-distro login ubuntu -- bash -c "cd /root/algotra && git pull && backend/.venv/bin/pip install -r backend/requirements.txt"
  bash ~/start.sh stop && bash ~/start.sh
  ```
  If the frontend changed, rebuild it on the Mac and `scp` `dist/` again.
- **Backups.** Run this weekly, from the Mac:
  ```bash
  ssh -p 8022 PHONE_IP "proot-distro login ubuntu -- sqlite3 /root/algotra/backend/algotra.db '.backup /root/backup.db'"
  scp -P 8022 PHONE_IP:/data/data/com.termux/files/usr/var/lib/proot-distro/installed-rootfs/ubuntu/root/backup.db ~/algotra-backup-$(date +%F).db
  ```

## Security notes
- Algotra listens **only on the Tailscale address**, so devices on your home Wi-Fi can't reach it.
- Termux SSH (port 8022) is **key-only**.
- Traffic is encrypted end to end by Tailscale. The site uses plain `http://`
  because the Android Tailscale app can't issue HTTPS certificates. That's why
  the phone runs in development mode, with `/docs` off and the cookie not marked Secure.
- **No Angel One credentials on the phone.** Keep `PAPER_TRADING=true`.
- Turn on a **screen lock** on the phone. Anyone holding the unlocked phone has full access to Termux.

## Troubleshooting
| Symptom | Fix |
|---|---|
| Site unreachable | Is Tailscale on, on **both** devices? Run `tail ~/algotra-logs/algotra.log` on the phone |
| `Cannot assign requested address` in the log | Tailscale wasn't up yet. `start.sh` retries every 15 s. If it keeps failing, check `~/.algotra_bind` matches the app's IP |
| Everything dies after a few hours | Battery isn't set to Unrestricted, or child-process restrictions are on. If the toggle is missing, from a Mac with `adb`: `adb shell device_config set_sync_disabled_for_tests persistent && adb shell device_config put activity_manager max_phantom_processes 2147483647` |
| Doesn't start after a reboot | Open Termux:Boot once. Check that `~/.termux/boot/start` is executable |
| `pip install` fails on a package | Paste the error. Usually `apt install build-essential python3-dev` fixes it |
| Phone gets hot | Remove the case, keep it out of the sun, and check that charging protection is on |
