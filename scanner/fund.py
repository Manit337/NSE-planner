"""Company fundamentals from NSE's daily archive: P/E (last 4 quarters), profit growth and watch lists.

One file per week is enough, because earnings change once a quarter. Every value is dated by the file it
came from, so the backtest only sees what was known on that day. Earnings per share = price / P/E.
Also looks up announced results dates, which are a warning and not a rule.
"""
import csv
import gzip
import io
import json
import os
import time
from datetime import date, datetime, timedelta

import nse

FIRST = date(2024, 5, 1)  # NSE's P/E archive starts around here
KEYS = ("pe", "epsg", "watch")
PE_URL = "https://nsearchives.nseindia.com/content/equities/peDetail/PE_{d:%d%m%y}.csv"
REG_URL = "https://nsearchives.nseindia.com/content/cm/REG_IND{d:%d%m%y}.csv"
OLD_URL = "https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{d:%d%m%Y}.csv"
CAL_URLS = ("https://www.nseindia.in/api/event-calendar",
            "https://www.nseindia.in/api/corporate-board-meetings?index=equities")
# Columns of the surveillance file that count as a red flag (100 = not flagged). Matched by how they start.
FLAGS = ("GSM", "Long_Term_Additional", "Insolvency", "Short_Term_Additional", "Default", "ICA", "Pledge",
         "Total Pledge", "ESM", "Loss making", "The Overall encumbered")


def _closes(d):
    p = nse._path("bhav", d, "csv.gz")
    if os.path.exists(p):
        with gzip.open(p, "rt", newline="") as f:
            return {r[0]: float(r[5]) for r in csv.reader(f)}
    raw = nse._get(OLD_URL.format(d=d))
    if raw is None:
        return None
    rows = csv.DictReader(io.StringIO(raw.decode("utf-8", "replace")), skipinitialspace=True)
    return {r["SYMBOL"].strip(): float(r["CLOSE_PRICE"]) for r in rows if r["SERIES"].strip() in nse.SERIES}


def fetch(d, today):
    """Cache day d as rows of symbol, close, P/E ('' = losses, '?' = not published), watch-list flag."""
    p, none = nse._path("fund", d, "csv.gz"), nse._path("fund", d, "none")
    if os.path.exists(p):
        return True
    if os.path.exists(none):
        return False
    pe_raw = nse._get(PE_URL.format(d=d))
    reg_raw = nse._get(REG_URL.format(d=d)) if pe_raw else None
    cl = _closes(d) if reg_raw else None
    time.sleep(0.25)
    if not cl:
        if d < today - timedelta(days=10):
            open(none, "w").close()
        return False
    pe = {r["SYMBOL"].strip(): r["ADJUSTED P/E"].strip() for r in csv.DictReader(io.StringIO(pe_raw.decode("utf-8-sig", "replace")))}
    rd = csv.reader(io.StringIO(reg_raw.decode("utf-8-sig", "replace")))
    head = [h.strip() for h in next(rd)]
    cols = [i for i, h in enumerate(head) if h.startswith(FLAGS)]
    if len(cols) < len(FLAGS) or "Symbol" not in head:
        raise ValueError(f"NSE changed the layout of its surveillance file ({d})")
    si, se = head.index("Symbol"), head.index("Series")
    flag = {r[si].strip(): int(any(r[i].strip() not in ("100", "") for i in cols)) for r in rd if len(r) > max(cols) and r[se].strip() in nse.SERIES}
    with gzip.open(p + ".tmp", "wt", newline="") as f:
        w = csv.writer(f)
        for s, c in cl.items():
            w.writerow([s, c, pe.get(s, "?"), flag.get(s, "?")])
    os.replace(p + ".tmp", p)
    return True


def update(days, today, log=print):
    """Cache one day per week, plus the newest trading day. Returns the cached days, oldest first."""
    want, got, bad = {}, [], 0
    for d in days:
        want[d.isocalendar()[:2]] = [d]
    d = FIRST + timedelta(days=(4 - FIRST.weekday()) % 7)
    while d < days[0]:
        want.setdefault(d.isocalendar()[:2], [d, d - timedelta(days=1), d - timedelta(days=2)])
        d += timedelta(days=7)
    # The newest file can come out after the prices: until then use the day before.
    want["new"] = [days[-1]] + ([days[-2]] if len(days) > 1 else [])
    for tries in want.values():
        for d in tries:
            try:
                if fetch(d, today):
                    got.append(d)
                    bad = 0
                    break
            except Exception as e:
                bad += 1
                log(f"  no fundamentals for {d}: {type(e).__name__}: {e}")
                if bad >= 5:
                    log("::warning title=Fundamentals not updated::NSE refused 5 files in a row. Older data is used.")
                    return sorted(set(got))
                break
    return sorted(set(got))


def load(days):
    """{symbol: [(date, eps, growth %, watch)]}, one entry per change. None = not known.

    eps is 0 for a company with losses over the last 4 quarters. growth compares eps with a year earlier:
    999 = turned from loss to profit, -100 = losses now.
    """
    rows = {}
    for d in days:
        with gzip.open(nse._path("fund", d, "csv.gz"), "rt", newline="") as f:
            for s, c, pe, w in csv.reader(f):
                c = float(c)
                try:
                    eps = 0.0 if pe == "" or float(pe) <= 0 else c / float(pe)
                except ValueError:
                    eps = None
                rows.setdefault(s, []).append((d, c, eps, None if w == "?" else int(w)))
    out = {}
    for s, L in rows.items():
        adj, a = [], 1.0  # multiply an old eps by a_now / a_then to undo splits and bonuses in between
        for i, (d, c, eps, w) in enumerate(L):
            if i:
                r, e0 = c / L[i - 1][1], L[i - 1][2]
                # A split or bonus moves price and eps together; a normal fall leaves eps alone.
                if r < 0.7 or (r < 0.87 and eps and e0 and abs(eps / e0 / r - 1) < 0.05):
                    a *= r
            adj.append(a)
        steps, j = [], -1
        for i, (d, c, eps, w) in enumerate(L):
            while j + 1 < i and (d - L[j + 1][0]).days >= 364:
                j += 1
            g = None
            if j >= 0 and (d - L[j][0]).days <= 385 and eps is not None and L[j][2] is not None:
                old = L[j][2] * adj[i] / adj[j]
                g = -100.0 if eps == 0 else 999.0 if old == 0 else min(999.0, round((eps / old - 1) * 100, 1))
            p = steps[-1] if steps else None
            same = p and p[3] == w and (p[1] is None) == (eps is None) and (p[2] is None) == (g is None) \
                and (eps is None or abs(eps - p[1]) <= 0.01 * p[1]) and (g is None or abs(g - p[2]) <= 1)
            if not same:
                steps.append((d.isoformat(), None if eps is None else round(eps, 4), g, w))
        out[s] = steps
    return out


def uses(setups):
    return any(o.get("k") in KEYS for s in setups for c in s["conds"] + s.get("exits", []) for o in (c["l"], c["r"]))


def without(setups):
    """The same setups with the fundamental conditions taken out, for when there is no data at all."""
    ok = lambda c: c["l"].get("k") not in KEYS and c["r"].get("k") not in KEYS
    return [dict(s, conds=[c for c in s["conds"] if ok(c)], exits=[c for c in s.get("exits", []) if ok(c)]) for s in setups]


def results_dates(today):
    """{symbol: next announced results date}, or None if NSE's calendar could not be read."""
    out, read = {}, 0
    for url in CAL_URLS:
        try:
            for x in json.loads(nse._get(url, tries=1) or b"null"):
                sym, when = x.get("symbol") or x.get("bm_symbol"), x.get("date") or x.get("bm_date")
                if "financial result" not in f"{x.get('purpose') or x.get('bm_purpose')} {x.get('bm_desc')}".lower():
                    continue
                d = datetime.strptime(when, "%d-%b-%Y").date()
                if d >= today and (sym not in out or d < out[sym]):
                    out[sym] = d
            read += 1
        except Exception as e:
            print(f"  results calendar not read: {type(e).__name__}: {e}")
    return {s: d.isoformat() for s, d in out.items()} if read else None
