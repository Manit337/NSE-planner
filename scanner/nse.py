"""Download and cache NSE end-of-day files (bhavcopy for stocks, index closes for Nifty 50).

Files are cached under cache/ so each daily run only downloads the newest day.
Only the standard library is used.
"""
import csv
import gzip
import io
import os
import time
import urllib.error
import urllib.request
import zipfile
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, "cache")
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Accept": "*/*", "Referer": "https://www.nseindia.com/"}
BHAV_URL = "https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{d:%Y%m%d}_F_0000.csv.zip"
INDEX_URL = "https://nsearchives.nseindia.com/content/indices/ind_close_all_{d:%d%m%Y}.csv"
SERIES = {"EQ", "BE"}


def _get(url, tries=3):
    """Return bytes, or None when NSE has no file for that day (404 = holiday or not published yet)."""
    for k in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if k == tries - 1:
                raise
        except (urllib.error.URLError, TimeoutError):
            if k == tries - 1:
                raise
        time.sleep(2 + 3 * k)
    return None


def _path(kind, d, ext):
    folder = os.path.join(CACHE, kind)
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, f"{d:%Y%m%d}.{ext}")


def fetch_day(d, today):
    """Make sure day d is cached. Returns True if NSE had data that day."""
    bp, bn = _path("bhav", d, "csv.gz"), _path("bhav", d, "none")
    ip = _path("idx", d, "csv")
    if os.path.exists(bn):
        return False
    if not os.path.exists(bp):
        raw = _get(BHAV_URL.format(d=d))
        if raw is None:
            # Mark as a holiday only once the day is safely in the past; today's file may come later.
            if d < today - timedelta(days=3):
                open(bn, "w").close()
            return False
        z = zipfile.ZipFile(io.BytesIO(raw))
        rows = csv.DictReader(io.TextIOWrapper(z.open(z.namelist()[0]), encoding="utf-8"))
        with gzip.open(bp, "wt", newline="") as f:
            w = csv.writer(f)
            for r in rows:
                if r["SctySrs"] in SERIES:
                    w.writerow([r["TckrSymb"], r["SctySrs"], r["OpnPric"], r["HghPric"], r["LwPric"], r["ClsPric"], r["TtlTradgVol"]])
        time.sleep(0.25)
    if not os.path.exists(ip):
        raw = _get(INDEX_URL.format(d=d))
        if raw is not None:
            for r in csv.reader(io.StringIO(raw.decode("utf-8", "replace"))):
                if r and r[0].strip().lower() == "nifty 50":
                    with open(ip, "w") as f:
                        f.write(r[5])
                    break
        time.sleep(0.25)
    return True


def update(start, today, log=print):
    """Cache every weekday from start to today. Returns the sorted list of trading days.

    A day NSE refuses or times out on is skipped (and retried on the next run) instead of
    stopping the whole scan. After 5 failures in a row NSE is treated as unreachable.
    """
    days, d, n, bad, failed = [], start, 0, 0, []
    while d <= today:
        if d.weekday() < 5:
            had = os.path.exists(_path("bhav", d, "csv.gz"))
            try:
                ok = fetch_day(d, today)
                bad = 0
            except Exception as e:  # network error, 403, bad zip...
                ok, bad = False, bad + 1
                failed.append(d)
                log(f"  could not download {d}: {e}")
                if bad >= 5:
                    raise RuntimeError(f"NSE refused 5 days in a row (last error: {e}). "
                                       "NSE may be blocking this server.") from e
            if ok:
                days.append(d)
                if not had:
                    n += 1
                    if n % 25 == 0:
                        log(f"  downloaded {n} new days (at {d})")
        d += timedelta(days=1)
    log(f"  {n} new days downloaded, {len(days)} trading days cached")
    if failed:
        log(f"::warning title=Some NSE days missing::Could not download {', '.join(map(str, failed))}. They will be retried on the next run.")
    return days


def load(days):
    """Read cached days into {symbol: [(date, o, h, l, c, v), ...]} and {date: nifty_close}."""
    stocks, nifty = {}, {}
    for d in days:
        ds = d.isoformat()
        with gzip.open(_path("bhav", d, "csv.gz"), "rt", newline="") as f:
            for sym, ser, o, h, l, c, v in csv.reader(f):
                if ser != "EQ":
                    continue
                try:
                    stocks.setdefault(sym, []).append((ds, float(o), float(h), float(l), float(c), int(float(v))))
                except ValueError:
                    pass
        ip = _path("idx", d, "csv")
        if os.path.exists(ip):
            try:
                nifty[ds] = float(open(ip).read().strip())
            except ValueError:
                pass
    return stocks, nifty
