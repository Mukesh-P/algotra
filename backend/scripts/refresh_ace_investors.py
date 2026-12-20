"""Re-scrape ace / superstar investor holdings from Finology Ticker into the
`ace_holdings` table (public, no-login; sourced from the mandatory quarterly ≥1%
shareholding disclosures).

Run:      cd backend && .venv/bin/python scripts/refresh_ace_investors.py
Schedule: quarterly, a few weeks after each results season, when fresh
          shareholding patterns are filed. Holdings barely move intra-quarter.
"""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from app.database import SessionLocal, init_db  # noqa: E402
from app.services import ace_investors  # noqa: E402


def main() -> None:
    init_db()
    db = SessionLocal()
    try:
        res = ace_investors.refresh_from_source(db)
        print(f"ace holdings: wrote {res['written']} rows for "
              f"{res['investors_populated']} investors from {res['source']}")
        for inv, n in res["per_investor"].items():
            if isinstance(n, int) and n > 0:
                print(f"  {inv:24} {n}")
        misses = [inv for inv, n in res["per_investor"].items() if n == 0]
        if misses:
            print(f"no personal ≥1% filings / slug miss: {', '.join(misses)}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
