"""'आज का भारत' strip data: Sensex, Nifty, gold and silver rates -> docs/data/aaj.json

Runs from .github/workflows/aaj.yml (hourly). The website strip reads
https://stories.bijlinews.com/data/aaj.json; weather is fetched live in the browser (Open-Meteo).

Rules (same as the rest of the desk: never guess):
- Indices: BSE Sensex / NSE Nifty 50 closing-or-latest value from the Yahoo Finance chart feed.
- Gold / silver: IBJA (India Bullion and Jewellers Association) published rates, with their date.
- Every number passes a sanity range. A figure that fails, or a source that is down,
  keeps the last good value with its own old timestamp (the strip shows that date).
"""
import datetime as dt
import html
import json
import os
import re
import sys

import requests

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
OUT = os.path.join("docs", "data", "aaj.json")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"}
RANGES = {"sensex": (30000, 250000), "nifty": (8000, 80000),
          "gold24": (40000, 400000), "gold22": (35000, 380000), "silver": (30000, 800000)}


def _ok(key, v):
    lo, hi = RANGES[key]
    return isinstance(v, (int, float)) and lo <= v <= hi


def index(symbol, key):
    """Latest value + change vs previous close. Returns dict or None."""
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=5d&interval=1d"
    r = requests.get(url, headers=UA, timeout=25)
    r.raise_for_status()
    m = r.json()["chart"]["result"][0]["meta"]
    price = m.get("regularMarketPrice")
    prev = m.get("chartPreviousClose") or m.get("previousClose")
    ts = m.get("regularMarketTime")
    closes = r.json()["chart"]["result"][0].get("indicators", {}).get("quote", [{}])[0].get("close") or []
    closes = [c for c in closes if c]
    # previous trading day's close = second-last daily close when today's bar exists
    if len(closes) >= 2:
        prev = closes[-2]
    if not (_ok(key, price) and _ok(key, prev) and ts):
        return None
    ch = price - prev
    return {"value": round(price, 2), "change": round(ch, 2), "pct": round(ch / prev * 100, 2),
            "time": dt.datetime.fromtimestamp(ts, IST).isoformat(timespec="minutes"),
            "source": "BSE" if key == "sensex" else "NSE"}


def ibja():
    """Latest published IBJA rates (first row of the 'previous dates' table). Returns dict or None."""
    r = requests.get("https://ibjarates.com/", headers=UA, timeout=30)
    r.raise_for_status()
    t = r.text
    row = re.search(r"<tr>\s*<td[^>]*data-label=\"AM\"[^>]*>\s*<strong>(\d{2}/\d{2}/\d{4})</strong>\s*</td>(.*?)</tr>",
                    t, re.S)
    if not row:
        return None
    cells = {}
    for lab, val in re.findall(r"data-label=\"([^\"]+)\"[^>]*>\s*([\d,]+)\s*<", row.group(2)):
        cells[html.unescape(lab).strip()] = int(val.replace(",", ""))
    d = dt.datetime.strptime(row.group(1), "%d/%m/%Y").date()
    g24, g22, sil = cells.get("Gold 999"), cells.get("Gold 916"), cells.get("Silver 999")
    if not (_ok("gold24", g24) and _ok("gold22", g22) and _ok("silver", sil) and g22 < g24):
        return None
    if (dt.datetime.now(IST).date() - d).days > 10:
        return None
    return {"gold24": g24, "gold22": g22, "silver": sil, "date": d.isoformat(), "source": "IBJA"}


def main():
    try:
        with open(OUT, encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, ValueError):
        data = {}
    old = json.dumps(data, sort_keys=True)
    for sym, key in (("%5EBSESN", "sensex"), ("%5ENSEI", "nifty")):
        try:
            v = index(sym, key)
            if v:
                data[key] = v
            else:
                print(f"  ! {key}: value failed checks, keeping last good one")
        except Exception as e:  # noqa: BLE001
            print(f"  ! {key}: {e}")
    try:
        g = ibja()
        if g:
            data["metals"] = g
        else:
            print("  ! IBJA: rates not found or failed checks, keeping last good ones")
    except Exception as e:  # noqa: BLE001
        print(f"  ! IBJA: {e}")
    changed = json.dumps(data, sort_keys=True) != old
    if changed:
        data["updated"] = dt.datetime.now(IST).isoformat(timespec="minutes")
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
    print(json.dumps(data, ensure_ascii=False))
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            f.write(f"changed={'1' if changed else '0'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
