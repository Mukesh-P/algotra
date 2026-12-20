"""Screener.in company-page fetch + parse — shared by scripts/scrape_screener.py
(bulk, by hand) and by any app code that needs a single company page.

⚠️  Screener.in prohibits automated access in its terms, can IP-block you, and can
change its HTML at any time (which would silently break parsing). Treat this data
as UNVERIFIED, and never let a scraped screen silently gate LIVE orders.
"""

from __future__ import annotations

import re
import time

import requests
from bs4 import BeautifulSoup

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
_NUM = re.compile(r"^-?\d+(\.\d+)?$")


def _parse_top_ratios(soup: BeautifulSoup) -> dict:
    """P/E, ROE, ROCE from the top-ratios list."""
    out: dict = {}
    ul = soup.find(id="top-ratios")
    if not ul:
        return out
    for li in ul.find_all("li"):
        name = li.find("span", class_="name")
        num = li.find("span", class_="number")
        if not (name and num):
            continue
        label = name.get_text(strip=True).upper()
        v = num.get_text(strip=True).replace(",", "")
        if not _NUM.match(v):
            continue
        val = float(v)
        if "P/E" in label:
            out["pe"] = val
        elif "ROCE" in label:
            out["roce"] = val
        elif "ROE" in label:
            out["roe"] = val
    return out


def _parse_growth(soup: BeautifulSoup) -> dict:
    """3-year compounded sales & profit growth from the ranges tables."""
    out: dict = {}
    for tbl in soup.find_all("table", class_="ranges-table"):
        head = tbl.find("th")
        if not head:
            continue
        h = head.get_text(strip=True).lower()
        key = "sales_growth" if "sales" in h else ("profit_growth" if "profit" in h else None)
        if not key:
            continue
        for tr in tbl.find_all("tr"):
            tds = tr.find_all("td")
            if len(tds) == 2 and "3 year" in tds[0].get_text(strip=True).lower():
                v = tds[1].get_text(strip=True).replace("%", "").replace(",", "")
                m = re.match(r"-?[0-9]+(\.[0-9]+)?", v)
                if m:
                    out[key] = float(m.group())
    return out


def _parse_pledge(soup: BeautifulSoup) -> float:
    """Screener flags pledge in the cons ('Promoters have pledged X% of their
    holding'). No warning → treat as 0 (no meaningful pledge)."""
    text = soup.get_text(" ", strip=True)
    m = re.search(r"pledged\s+([\d.]+)\s*%\s*of their holding", text, re.I)
    return float(m.group(1)) if m else 0.0


def _parse_identity(soup: BeautifulSoup) -> dict:
    """Full company name (the page <h1>) and the sector / industry breadcrumb
    (links titled 'Sector' and 'Industry') — what maps a stock onto Tragent."""
    out: dict = {}
    for h1 in soup.find_all("h1"):
        spans = h1.find_all("span")
        text = (spans[-1] if spans else h1).get_text(" ", strip=True)
        if text:
            out["company_name"] = text
            break
    for a in soup.select("a[href^='/market/'][title]"):
        t = a.get("title", "").strip().lower()
        if t == "sector":
            out["sector"] = a.get_text(strip=True)
        elif t == "industry":
            out["industry"] = a.get_text(strip=True)
    return out


def parse_company(html: str) -> dict:
    """Latest promoter/FII/DII + Stock P/E + 3yr growth + promoter pledge %,
    plus company_name / sector / industry."""
    soup = BeautifulSoup(html, "html.parser")
    out: dict = _parse_identity(soup)
    out.update(_parse_top_ratios(soup))  # pe, roe, roce
    out["pledge"] = _parse_pledge(soup)
    out.update(_parse_growth(soup))

    sec = soup.find(id="shareholding")
    table = sec.find("table") if sec else None
    if table is not None:
        for tr in table.select("tbody tr"):
            cells = tr.find_all("td")
            if len(cells) < 2:
                continue
            label = cells[0].get_text(" ", strip=True).lower()
            vals = [c.get_text(strip=True).replace("%", "").replace(",", "") for c in cells[1:]]
            vals = [v for v in vals if _NUM.match(v)]
            if not vals:
                continue
            latest = float(vals[-1])
            if label.startswith("promoter"):
                out["promoter_pct"] = latest
            elif label.startswith("fii"):
                out["fii_pct"] = latest
            elif label.startswith("dii"):
                out["dii_pct"] = latest
            elif label.startswith("public"):
                out["public_pct"] = latest
            elif label.startswith(("government", "others")):
                # Government + Others get folded into one "others" bucket.
                out["others_pct"] = round(out.get("others_pct", 0.0) + latest, 2)
    return out


#: HTTP status of the most recent fetch() (None = network error), so callers can
#: tell "no such company page" (404 — ETFs, fund units) from "we're blocked".
LAST_STATUS: dict = {"code": None}


def fetch(code: str, session: requests.Session, retries: int = 2) -> dict | None:
    url = f"https://www.screener.in/company/{code}/"
    LAST_STATUS["code"] = None
    for attempt in range(retries + 1):
        try:
            r = session.get(url, timeout=25)
            LAST_STATUS["code"] = r.status_code
            if r.status_code == 200:
                return parse_company(r.text)
            if r.status_code in (403, 429):  # blocked / rate-limited
                time.sleep(6 * (attempt + 1))
                continue
            return None
        except requests.RequestException:
            LAST_STATUS["code"] = None
            time.sleep(3 * (attempt + 1))
    return None


