"""Build the historical candle cache from the terminal (no HTTP timeout).

Requires an Angel One login (creds in .env). Example:
    cd backend && .venv/bin/python scripts/build_cache.py --limit 300 --years 3 --exchange NSE
"""

import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from app.broker.angel import angel_client  # noqa: E402
from app.data import history  # noqa: E402
from app.database import SessionLocal, init_db  # noqa: E402
from app.services import instruments as inst_svc  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--years", type=float, default=3.0)
    ap.add_argument("--exchange", default="NSE", help="NSE | BSE | '' for both")
    ap.add_argument("--force", action="store_true", help="Re-fetch even if cached")
    ap.add_argument("--screened", action="store_true",
                    help="Only fetch symbols in the imported Screener.in universe")
    args = ap.parse_args()

    init_db()
    print("Connecting to Angel One…")
    status = angel_client.connect()
    if not status.get("connected"):
        print(f"  Login failed: {status.get('error')}")
        sys.exit(1)
    print(f"  Connected as {status.get('profile_name')}")

    db = SessionLocal()
    universe = inst_svc.tradable_universe(db)
    if args.exchange:
        universe = [i for i in universe if i.exchange == args.exchange]
    if args.screened:
        from app.services import screening  # noqa: E402
        allowed = screening.screened_symbols(db)
        if not allowed:
            print("  No screened universe imported. Run import_screener.py first.")
            sys.exit(1)
        universe = [i for i in universe if i.symbol in allowed]
        print(f"Restricted to {len(universe)} screened symbols.")
    n = min(args.limit, len(universe))
    print(f"Fetching {n} symbols × {args.years}y (throttled ~3 req/s)…")

    def progress(done: int, total: int, sym: str) -> None:
        if done % 10 == 0 or done == total:
            print(f"  {done}/{total}  {sym}")

    result = history.build_cache(
        db, universe, years=args.years, max_symbols=args.limit,
        force=args.force, progress=progress,
    )
    print("Done:", result)
    print("Cache status:", history.cache_status(db))
    db.close()


if __name__ == "__main__":
    main()
