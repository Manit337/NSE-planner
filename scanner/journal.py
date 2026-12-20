"""Your trade journal: kept encrypted in the public repository as journal.enc.

The website writes it (through the GitHub API, with your token) and the daily job reads it with the
JOURNAL_KEY secret. Encryption is AES-256-GCM with a key from PBKDF2-SHA256, the same as the
browser's WebCrypto, so either side can read what the other wrote.

Journal (plain JSON, before encryption):
  {"v": 1, "start": 25000, "since": "2026-12-19",
   "cash":   [{"d": "2027-01-05", "amt": 10000, "note": "added money"}],
   "trades": [{"id": "t1", "sym": "GLENMARK", "setup": "Breakout", "d": "2026-12-22",
               "price": 3320.0, "qty": 2, "stop": 3115.1, "target": 3727.5, "hold": 20,
               "auto": true, "sell": null}]}
  sell is {"d": ..., "price": ...} once you sell by hand. With auto on, the daily job closes the
  trade itself on the first day after the buy that the stop-loss or target is hit.
"""
import base64
import gzip
import json
import os
from hashlib import pbkdf2_hmac

ITER = 250_000


def _key(passphrase, salt, it):
    return pbkdf2_hmac("sha256", passphrase.strip().encode("utf-8"), salt, it, 32)


def encrypt(obj, passphrase, gz=False):
    """gz: compress before encrypting (encrypted data can't be compressed afterwards). Used for the website's data."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    salt, iv = os.urandom(16), os.urandom(12)
    raw = json.dumps(obj, separators=(",", ":"), default=str).encode("utf-8")
    if gz:
        raw = gzip.compress(raw, 6, mtime=0)
    ct = AESGCM(_key(passphrase, salt, ITER)).encrypt(iv, raw, None)
    b = lambda x: base64.b64encode(x).decode("ascii")
    return json.dumps({"v": 1, "it": ITER, "salt": b(salt), "iv": b(iv), "ct": b(ct)} | ({"z": "gzip"} if gz else {}))


def decrypt(text, passphrase):
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    e = json.loads(text)
    d = base64.b64decode
    try:
        raw = AESGCM(_key(passphrase, d(e["salt"]), int(e["it"]))).decrypt(d(e["iv"]), d(e["ct"]), None)
    except InvalidTag:
        raise ValueError("JOURNAL_KEY does not match the passphrase the journal was saved with") from None
    if e.get("z") == "gzip":
        raw = gzip.decompress(raw)
    return json.loads(raw)


def _f(x, d=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return d


def derive(j, raw, asof, cost):
    """Work out each trade's status from NSE prices, and the money that sizes new trades.

    raw: {symbol: [(date, o, h, l, c, v), ...]} for every stock.  cost: % per round trip.
    """
    ch = cost / 200
    trades, realized, invested, unreal = [], 0.0, 0.0, 0.0
    for t in j.get("trades", []):
        sym, d = str(t.get("sym", "")).upper(), str(t.get("d", ""))
        price, qty = _f(t.get("price")), int(_f(t.get("qty")))
        stop, target, hold = _f(t.get("stop")), _f(t.get("target")), int(_f(t.get("hold")))
        auto = t.get("auto", True) is not False
        bars = raw.get(sym, [])
        after = [b for b in bars if b[0] > d]
        last = bars[-1] if bars else None
        o = {"id": t.get("id"), "used": {"sym": sym, "d": d, "price": price, "qty": qty, "stop": stop, "target": target, "auto": auto},
             "status": "open", "last": last[4] if last else None, "last_d": last[0] if last else None, "days": len(after), "alerts": []}
        sell = t.get("sell") or None
        if sell:
            o.update(status="closed", exit=_f(sell.get("price")), exit_d=str(sell.get("d", "")), why="sold")
            o["days"] = len([b for b in after if b[0] <= o["exit_d"]])
        elif auto and qty > 0:
            for n, (bd, bo, bh, bl, bc, bv) in enumerate(after, 1):
                if stop > 0 and bl <= stop:  # a day that hits both is counted as the stop, like the backtest
                    o.update(status="closed", exit=min(bo, stop), exit_d=bd, why="stop", days=n)
                    break
                if target > 0 and bh >= target:
                    o.update(status="closed", exit=max(bo, target), exit_d=bd, why="target", days=n)
                    break
        if o["status"] == "closed":
            o["pnl"] = qty * (o["exit"] * (1 - ch) - price * (1 + ch))
            realized += o["pnl"]
        else:
            invested += qty * price * (1 + ch)
            if o["last"] is not None:
                o["pnl"] = qty * (o["last"] * (1 - ch) - price * (1 + ch))
                unreal += o["pnl"]
            if not bars or o["last_d"] != asof:
                o["alerts"].append("noprice")
            if hold and o["days"] >= hold:
                o["alerts"].append("time")
        trades.append(o)
    adj = sum(_f(c.get("amt")) for c in j.get("cash", []))
    start = _f(j.get("start"))
    capital = start + adj + realized
    n_open = sum(1 for o in trades if o["status"] == "open")
    return {"asof": asof, "trades": trades,
            "money": {"start": start, "adj": adj, "realized": realized, "capital": capital, "invested": invested,
                      "open": n_open, "cash": capital - invested, "unreal": unreal, "value": capital + unreal}}
