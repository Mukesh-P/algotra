"""Nightly off-site backup of Algotra + Tragent to a PRIVATE Hugging Face dataset.

    hf_backup.py backup     # snapshot → integrity check → compress → upload → prune
    hf_backup.py list       # show stored backups
    hf_backup.py restore    # download the newest backup into DATA_DIR (app must be stopped)

Env (from /srv/algotra/backup.env): HF_TOKEN (fine-grained, write to the
dataset only), BACKUP_REPO (e.g. you/algotra-data). Optional: DATA_DIR
(default /srv/algotra/data), BACKUP_KEEP (default 3).

Files are stored as daily/<YYYY-MM-DD>/<name>.db.zst. After pruning, the
dataset's git history is squashed so deleted backups really free space.
Refuses to run if the dataset is public.
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from huggingface_hub import CommitOperationAdd, CommitOperationDelete, HfApi, hf_hub_download

DBS = ("algotra.db", "tragent.db")
DATA = Path(os.environ.get("DATA_DIR", "/srv/algotra/data"))
KEEP = int(os.environ.get("BACKUP_KEEP", "3"))


def log(msg: str) -> None:
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def api_repo() -> tuple[HfApi, str]:
    token, repo = os.environ.get("HF_TOKEN"), os.environ.get("BACKUP_REPO")
    if not token or not repo:
        sys.exit("HF_TOKEN and BACKUP_REPO must be set (see /srv/algotra/backup.env).")
    api = HfApi(token=token)
    if not api.repo_info(repo, repo_type="dataset").private:
        sys.exit(f"REFUSING: dataset {repo} is PUBLIC. It holds your account and holdings.")
    return api, repo


def snapshot(src: Path, dst: Path) -> None:
    """Consistent copy of a live SQLite DB (safe while the app is writing)."""
    s = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    d = sqlite3.connect(dst)
    try:
        s.backup(d)
    finally:
        d.close()
        s.close()
    ok = sqlite3.connect(dst).execute("PRAGMA integrity_check").fetchone()[0]
    if ok != "ok":
        raise RuntimeError(f"{src.name}: snapshot failed integrity check ({ok}) — NOT uploading")


def dated_dirs(api: HfApi, repo: str) -> list[str]:
    files = api.list_repo_files(repo, repo_type="dataset")
    return sorted({f.split("/")[1] for f in files if f.startswith("daily/") and f.count("/") == 2})


def backup() -> None:
    t0 = time.time()
    api, repo = api_repo()
    day = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")
    with tempfile.TemporaryDirectory(dir=DATA) as tmp:   # same disk; /tmp may be small
        ops = []
        for name in DBS:
            src = DATA / name
            if not src.exists():
                log(f"skip {name}: not found")
                continue
            snap, zst = Path(tmp) / name, Path(tmp) / f"{name}.zst"
            snapshot(src, snap)
            subprocess.run(["zstd", "-q", "-T0", "-10", "-f", str(snap), "-o", str(zst)], check=True)
            snap.unlink()
            log(f"{name}: {src.stat().st_size / 1e6:,.0f} MB → {zst.stat().st_size / 1e6:,.0f} MB compressed, integrity ok")
            ops.append(CommitOperationAdd(f"daily/{day}/{name}.zst", str(zst)))
        if not ops:
            sys.exit("nothing to back up")
        api.create_commit(repo, ops, repo_type="dataset", commit_message=f"backup {day}")

    days = dated_dirs(api, repo)
    old = days[:-KEEP] if len(days) > KEEP else []
    if old:
        files = api.list_repo_files(repo, repo_type="dataset")
        dels = [CommitOperationDelete(f) for f in files if any(f.startswith(f"daily/{d}/") for d in old)]
        api.create_commit(repo, dels, repo_type="dataset", commit_message=f"prune {', '.join(old)}")
    # Legacy top-level copies from the first manual upload
    legacy = [f for f in api.list_repo_files(repo, repo_type="dataset") if f in {f"{n}.zst" for n in DBS}]
    if legacy and len(dated_dirs(api, repo)) >= 2:
        api.create_commit(repo, [CommitOperationDelete(f) for f in legacy], repo_type="dataset",
                          commit_message="remove legacy copy")
    try:
        api.super_squash_history(repo, repo_type="dataset")   # actually free deleted space
    except Exception as e:  # noqa: BLE001
        log(f"history squash skipped: {e}")
    log(f"done in {time.time() - t0:.0f}s — kept {', '.join(dated_dirs(api, repo))}")


def list_backups() -> None:
    api, repo = api_repo()
    info = api.repo_info(repo, repo_type="dataset", files_metadata=True)
    for s in sorted(info.siblings, key=lambda s: s.rfilename):
        if s.rfilename.endswith(".zst"):
            print(f"{s.rfilename:45s} {(s.size or 0) / 1e6:8,.0f} MB")


def restore() -> None:
    api, repo = api_repo()
    days = dated_dirs(api, repo)
    if not days:
        sys.exit("no dated backups found")
    day = days[-1]
    if (DATA / "algotra.db").exists() and "--force" not in sys.argv:
        sys.exit(f"{DATA}/algotra.db exists. Stop the apps, then re-run with --force to overwrite (newest backup: {day}).")
    for name in DBS:
        p = hf_hub_download(repo, f"daily/{day}/{name}.zst", repo_type="dataset",
                            token=os.environ["HF_TOKEN"], cache_dir=str(DATA / ".hf-cache"))
        subprocess.run(["zstd", "-q", "-d", "-f", p, "-o", str(DATA / name)], check=True)
        log(f"restored {name} from {day}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    {"backup": backup, "list": list_backups, "restore": restore}.get(cmd, lambda: sys.exit(__doc__))()
