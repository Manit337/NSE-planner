"""Scan and backtest engine. A line-by-line port of site/engine.js: keep the two in step.

Setups, conditions and rankings use the same JSON shape as the planner's "Copy setups".
"""
import math
from collections import deque
from datetime import date

NAN = float("nan")
IND = {
    "close": {}, "open": {}, "high": {}, "low": {}, "volume": {}, "tov": {},
    "sma": {"n": 20}, "ema": {"n": 20}, "rsi": {"n": 14}, "atr": {"n": 14}, "atrp": {"n": 14},
    "hh": {"n": 20}, "ll": {"n": 20}, "hc": {"n": 20}, "avgvol": {"n": 20}, "ret": {"n": 63},
    "macd": {}, "macds": {}, "macdh": {}, "bbu": {"n": 20}, "bbl": {"n": 20},
    "pe": {}, "epsg": {}, "watch": {}, "num": {},
}


def num(x, default=0.0):
    """JavaScript's `+x || default`."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return default
    return default if (v != v or v == 0) else v


def isnan(x):
    return x != x


up = lambda x: math.ceil(x / 0.05 - 1e-9) * 0.05
dn = lambda x: math.floor(x / 0.05 + 1e-9) * 0.05


def rnd(x):
    # JavaScript Math.round rounds .5 up; Python's round() would round to even.
    return math.floor(x / 0.05 + 0.5) * 0.05


# ---------- indicators ----------
def ema_of(a, p, frm=0):
    o = [NAN] * len(a)
    if len(a) < frm + p:
        return o
    o[frm + p - 1] = sum(a[frm:frm + p]) / p
    k = 2 / (p + 1)
    for i in range(frm + p, len(a)):
        o[i] = a[i] * k + o[i - 1] * (1 - k)
    return o


def wilder(src, p):
    o = [NAN] * len(src)
    s = 0.0
    for i in range(1, len(src)):
        if i <= p:
            s += src[i]
            if i == p:
                o[i] = s / p
        else:
            o[i] = (o[i - 1] * (p - 1) + src[i]) / p
    return o


def roll(a, n, f, excl):
    """Max, min or mean over the n bars ending at i (or at i-1 when excl)."""
    n = int(n)
    o = [NAN] * len(a)
    if n < 1:
        return o
    if f == "sum":
        cs = [0.0]
        for x in a:
            cs.append(cs[-1] + x)
        for i in range(len(a)):
            e = i - 1 if excl else i
            s = e - n + 1
            if s >= 0:
                o[i] = (cs[e + 1] - cs[s]) / n
        return o
    dq = deque()
    better = (lambda x, y: x >= y) if f == "max" else (lambda x, y: x <= y)
    for e in range(len(a)):
        while dq and better(a[e], a[dq[-1]]):
            dq.pop()
        dq.append(e)
        while dq[0] <= e - n:
            dq.popleft()
        i = e + 1 if excl else e
        if e - n + 1 >= 0 and i < len(a):
            o[i] = a[dq[0]]
    return o


def series(d, k, n):
    key = f"{k}:{n}"
    if key in d["m"]:
        return d["m"][key]
    c, h, l, v = d["c"], d["h"], d["l"], d["v"]
    n = int(n) if n else 0
    if k in ("close", "open", "high", "low", "volume"):
        s = {"close": c, "open": d["o"], "high": h, "low": l, "volume": v}[k]
    elif k == "tov":
        s = [c[i] * v[i] / 1e7 for i in range(len(c))]
    elif k == "sma":
        s = roll(c, n, "sum", False)
    elif k == "ema":
        s = ema_of(c, n)
    elif k == "rsi":
        g = [max(c[i] - c[i - 1], 0) if i else 0 for i in range(len(c))]
        ls = [max(c[i - 1] - c[i], 0) if i else 0 for i in range(len(c))]
        ag, al = wilder(g, n), wilder(ls, n)
        s = [NAN if isnan(x) else (100 if al[i] == 0 else 100 - 100 / (1 + x / al[i])) for i, x in enumerate(ag)]
    elif k == "atr":
        tr = [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) if i else 0 for i in range(len(c))]
        s = wilder(tr, n)
    elif k == "atrp":
        a = series(d, "atr", n)
        s = [a[i] / c[i] * 100 for i in range(len(c))]
    elif k == "hh":
        s = roll(h, n, "max", True)
    elif k == "ll":
        s = roll(l, n, "min", True)
    elif k == "hc":
        s = roll(c, n, "max", True)
    elif k == "avgvol":
        s = roll(v, n, "sum", True)
    elif k == "ret":
        s = [(c[i] / c[i - n] - 1) * 100 if i >= n else NAN for i in range(len(c))]
    elif k == "macd":
        a, b = ema_of(c, 12), ema_of(c, 26)
        s = [a[i] - b[i] for i in range(len(c))]
    elif k == "macds":
        s = ema_of(series(d, "macd", 0), 9, 25)
    elif k == "macdh":
        m, g = series(d, "macd", 0), series(d, "macds", 0)
        s = [m[i] - g[i] for i in range(len(c))]
    elif k in ("bbu", "bbl"):
        mid, sg = series(d, "sma", n), (1 if k == "bbu" else -1)
        s = []
        for i in range(len(c)):
            if i < n - 1:
                s.append(NAN)
                continue
            q = sum((c[j] - mid[i]) ** 2 for j in range(i - n + 1, i + 1))
            s.append(mid[i] + sg * 2 * math.sqrt(q / n))
    elif k in ("pe", "epsg", "watch"):
        s, j, F = [], -1, d["fund"]  # F: [(date, eps, growth, watch)], see fund.py
        for i in range(len(c)):
            while j + 1 < len(F) and F[j + 1][0] <= d["dt"][i]:
                j += 1
            x = F[j][{"pe": 1, "epsg": 2, "watch": 3}[k]] if j >= 0 else None
            s.append(NAN if x is None or (k == "pe" and x <= 0) else c[i] / x if k == "pe" else x)
    else:
        s = [NAN] * len(c)
    d["m"][key] = s
    return s


def val(d, o, i):
    if o.get("k") == "num":
        v = o.get("v")
        if v == "":
            return 0.0
        try:
            return float(v)
        except (TypeError, ValueError):
            return NAN
    j = i - int(num(o.get("ago"), 0))
    if j < 0:
        return NAN
    k = o.get("k")
    if k not in IND:
        return NAN
    x = series(d, k, int(num(o.get("n"), IND[k].get("n", 0))))[j]
    m = o.get("m")
    return x * (1 if m in ("", None) else float(m))


def test(d, c, i):
    a, b = val(d, c["l"], i), val(d, c["r"], i)
    if isnan(a) or isnan(b):
        return False
    op = c.get("op")
    if op == "gt": return a > b
    if op == "lt": return a < b
    if op == "ge": return a >= b
    if op == "le": return a <= b
    if op in ("xa", "xb"):
        pa, pb = val(d, c["l"], i - 1), val(d, c["r"], i - 1)
        if isnan(pa) or isnan(pb):
            return False
        return (a > b and pa <= pb) if op == "xa" else (a < b and pa >= pb)
    return False


def all_(d, cs, i):
    return len(cs) > 0 and all(test(d, c, i) for c in cs)


def any_(d, cs, i):
    return any(test(d, c, i) for c in cs)


# ---------- levels ----------
def plan(d, st, i):
    if not all_(d, st["conds"], i):
        return None
    a = series(d, "atr", 14)[i]
    if not (a > 0):
        return None
    en, sp, tg = st["entry"], st["stop"], st["target"]
    entry = d["c"][i] if en.get("type") == "open" else up(d["h"][i] + num(en.get("buf"), 0) * a)
    if sp.get("type") == "atr":
        dist = num(sp.get("k"), 2) * a
    elif sp.get("type") == "pct":
        dist = entry * num(sp.get("p"), 5) / 100
    else:
        n = max(1, int(num(sp.get("n"), 5)))
        lo = min(d["l"][max(0, i - n + 1):i + 1])
        dist = entry - (lo - 0.1 * a)
    if num(sp.get("lo"), 0) > 0:
        dist = max(dist, num(sp.get("lo"), 0) * a)
    if num(sp.get("hi"), 0) > 0:
        dist = min(dist, num(sp.get("hi"), 0) * a)
    if not (dist > 0) or dist >= entry * 0.9:
        return None
    v = num(tg.get("v"), 2)
    td = entry * v / 100 if tg.get("type") == "pct" else v * a if tg.get("type") == "atr" else v * dist
    return {"setup": st["name"], "st": st, "type": en.get("type"), "entry": entry, "stop": dn(entry - dist),
            "target": rnd(entry + td), "dist": dist, "td": td, "atr": a}


def fill_at(d, p, j):
    if p["type"] == "open":
        f = d["o"][j]
        return {"fill": f, "stop": dn(f - p["dist"]), "target": rnd(f + p["td"])}
    if d["h"][j] < p["entry"]:
        return None
    f = max(p["entry"], d["o"][j])
    if f >= p["target"]:
        return None
    return {"fill": f, "stop": p["stop"], "target": p["target"]}


def exit_at(d, P, j):
    o = d["o"][j]
    if j > P["fi"] and o <= P["stop"]: return (o, "Stop (gap)")
    if d["l"][j] <= P["stop"]: return (P["stop"], "Stop")
    if j > P["fi"] and o >= P["target"]: return (o, "Target (gap)")
    if d["h"][j] >= P["target"]: return (P["target"], "Target")
    if P["st"]["exits"] and any_(d, P["st"]["exits"], j): return (d["c"][j], "Exit rule")
    if j - P["fi"] + 1 >= num(P["st"].get("hold"), 20): return (d["c"][j], "Time")
    return None


# ---------- data prep ----------
def prep(sym, bars, fund=()):
    """bars: [(date, o, h, l, c, v)] sorted. Cuts history before a one-day drop of more than 30% (split/bonus)."""
    cut = 0
    for i in range(1, len(bars)):
        if bars[i][4] < 0.7 * bars[i - 1][4]:
            cut = i
    bars = bars[cut:]
    d = {"sym": sym, "dt": [b[0] for b in bars], "o": [b[1] for b in bars], "h": [b[2] for b in bars],
         "l": [b[3] for b in bars], "c": [b[4] for b in bars], "v": [b[5] for b in bars], "m": {}, "cut": cut > 0, "fund": fund}
    d["ix"] = {x: i for i, x in enumerate(d["dt"])}
    return d


def cutoff(asof, months):
    """First date kept when loading `months` of history: same arithmetic as the site."""
    y, m = asof.year, asof.month - int(months)
    while m < 1:
        m += 12
        y -= 1
    return date(y, m, min(asof.day, 28)).isoformat()


def stats_universe(bars):
    """Last close, 20-day average turnover (₹ crore) and 52-week high for the universe filters."""
    last = bars[-20:]
    tov = sum(b[4] * b[5] for b in last) / len(last) / 1e7
    hi = max(b[2] for b in bars[-250:])
    return bars[-1][4], tov, hi


def pick_universe(data, scan, extra):
    """data: {sym: bars}. Same ordering as the site: my list first, then by turnover."""
    rows = []
    for sym, bars in data.items():
        if not bars:
            continue
        p, tov, hi = stats_universe(bars)
        if p < num(scan.get("minp"), 0): continue
        if num(scan.get("maxp"), 0) and p > num(scan.get("maxp"), 0): continue
        if tov < num(scan.get("mintov"), 0): continue
        if num(scan.get("near52"), 0) and p < hi * (1 - num(scan.get("near52"), 0) / 100): continue
        rows.append((sym, tov))
    rows.sort(key=lambda r: (-r[1], r[0]))
    out = [s for s in extra if s in data]
    for s, _ in rows[:int(num(scan.get("uni"), 150))]:
        if s not in out:
            out.append(s)
    return out


# ---------- backtests ----------
def signals_for(d, setups):
    sig = {}
    for i in range(30, len(d["c"])):
        for st in setups:
            p = plan(d, st, i)
            if p:
                sig[i] = p
                break
    return sig


def stat(L):
    n = len(L)
    if not n:
        return {"n": 0, "w": 0, "avg": 0}
    return {"n": n, "w": sum(1 for x in L if x["r"] > 0) / n, "avg": sum(x["r"] for x in L) / n}


def every_signal(d, setups):
    out = []
    n = len(d["c"])
    for st in setups:
        k = 30
        while k < n - 1:
            p = d["sig"].get(k)
            if not p or p["st"] is not st:
                k += 1
                continue
            f = fill_at(d, p, k + 1)
            if not f:
                k += 1
                continue
            P = dict(st=st, fi=k + 1, **f)
            x, j = None, k + 1
            while j < n:
                x = exit_at(d, P, j)
                if x:
                    break
                j += 1
            if not x:
                break
            out.append({"setup": st["name"], "r": (x[0] - f["fill"]) / (f["fill"] - f["stop"])})
            k = j + 1
    return out


def rank_key(r):
    return -math.inf if isnan(r) else r


def portfolio(stocks, f, nifty, rank):
    dates = sorted({t for d in stocks for t in d["dt"]})
    by_sig = {}
    for d in stocks:
        for i, p in d["sig"].items():
            by_sig.setdefault(d["dt"][i], []).append({"d": d, "p": p, "rank": val(d, rank, i)})
    cost_h = f["cost"] / 200
    st = {"cash": f["capital"]}
    pos, pend, trades, curve, started, prev = [], [], [], [], False, None

    def equity():
        return st["cash"] + sum(P["q"] * P["lc"] for P in pos)

    def close(P, x, t):
        st["cash"] += P["q"] * x[0] * (1 - cost_h)
        pnl = P["q"] * (x[0] * (1 - cost_h) - P["fill"] * (1 + cost_h))
        trades.append({"sym": P["d"]["sym"], "setup": P["st"]["name"], "in": P["t0"], "out": t,
                       "days": P["d"]["ix"][t] - P["fi"] + 1, "q": P["q"], "buy": P["fill"], "sell": x[0], "why": x[1],
                       "pnl": pnl, "r": (x[0] - P["fill"]) / (P["fill"] - P["stop"])})

    for t in dates:
        keep = []
        for P in pos:
            j = P["d"]["ix"].get(t)
            if j is None:
                keep.append(P)
                continue
            P["lc"] = P["d"]["c"][j]
            x = exit_at(P["d"], P, j)
            if x:
                close(P, x, t)
            else:
                keep.append(P)
        pos[:] = keep
        weak = bool(nifty and prev and nifty["weak"].get(prev))
        if not (weak and f["mkt"] == "block"):
            pend.sort(key=lambda o: -rank_key(o["rank"]))
            for o in pend:
                if len(pos) >= f["maxtr"]:
                    break
                j = o["d"]["ix"].get(t)
                if j is None or any(P["d"] is o["d"] for P in pos):
                    continue
                fl = fill_at(o["d"], o["p"], j)
                if not fl:
                    continue
                eq = equity()
                rs = eq * f["risk"] / 100 * (0.5 if weak and f["mkt"] == "halve" else 1)
                q = math.floor(min(rs / (fl["fill"] - fl["stop"]), eq * f["maxpos"] / 100 / fl["fill"],
                                   st["cash"] / (fl["fill"] * (1 + cost_h))))
                if q < 1:
                    continue
                st["cash"] -= q * fl["fill"] * (1 + cost_h)
                P = dict(d=o["d"], st=o["p"]["st"], fi=j, t0=t, q=q, lc=o["d"]["c"][j], **fl)
                x = exit_at(o["d"], P, j)
                if x:
                    close(P, x, t)
                else:
                    pos.append(P)
        pend = [o for o in by_sig.get(t, []) if not any(P["d"] is o["d"] for P in pos)]
        if pend or pos:
            started = True
        if started:
            curve.append({"t": t, "eq": equity(), "n": nifty["close"].get(t) if nifty else None})
        prev = t
    return {"trades": trades, "curve": curve, "open": len(pos), "final": equity()}
