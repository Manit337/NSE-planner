"""Daily job: update NSE data, run the setups in config.json, build the website, email the picks.

Run locally:   python3 scanner/run.py            (writes out/, emails only if mail settings are set)
Environment:   GMAIL_USER, GMAIL_APP_PASSWORD, MAIL_TO   send the email through Gmail
               SITE_URL      link to the website in the email
               CAPITAL       overrides money.capital in config.json (keep your capital private)
               FORCE_EMAIL=1 send even if no email is due (see timing.py)
               JOURNAL_KEY   passphrase of journal.enc (your trades); its capital overrides config.json
               SITE_KEY      makes the website private: its data is encrypted with this key, and only
                             the link in your email (which carries the key after #) opens it
"""
import html
import json
import math
import os
import shutil
import smtplib
import sys
import time
from urllib.parse import quote
from datetime import date, datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import engine as E  # noqa: E402
import fund  # noqa: E402
import journal  # noqa: E402
import nse  # noqa: E402
import timing  # noqa: E402

ROOT = nse.ROOT
OUT = os.path.join(ROOT, "out")
IST = timezone(timedelta(hours=5, minutes=30))


def inr(n):
    s = f"{abs(round(n)):,}"
    # Indian grouping: 12,34,567
    whole = str(abs(round(n)))
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts) + "," + tail
    return ("−₹" if n < 0 else "₹") + s


def months_back(d, m):
    y, mo = d.year, d.month - m
    while mo < 1:
        mo += 12
        y -= 1
    return date(y, mo, 1)


def load_config():
    cfg = json.load(open(os.environ.get("CONFIG") or os.path.join(ROOT, "config.json")))
    if os.environ.get("CAPITAL"):
        cfg["money"]["capital"] = float(os.environ["CAPITAL"])
    return cfg


def main():
    cfg = load_config()
    money, scan, mkt, site = cfg["money"], cfg["scan"], cfg["market"], cfg["site"]
    today = datetime.now(IST).date()
    months = max(int(site["months"]), int(scan["months"]))
    print(f"Updating NSE data ({months} months + warm-up)…")
    days = nse.update(months_back(today, months + 1), today)
    if not days:
        print("::error title=No NSE data::No NSE data could be downloaded.")
        sys.exit(1)
    raw, nifty_raw = nse.load(days)
    asof = days[-1]
    asof_s = asof.isoformat()
    print(f"Latest trading day: {asof_s}")
    fdays = fund.update(days, today)
    funds = fund.load(fdays)
    print(f"Fundamentals: {len(fdays)} weeks, newest {fdays[-1] if fdays else 'none'}")

    # ----- website data set: the most traded stocks still trading today -----
    site_cut = E.cutoff(asof, site["months"])
    extra = [s.strip().upper() for s in scan.get("extra", []) if s.strip()]
    cand = []
    for sym, bars in raw.items():
        if bars[-1][0] != asof_s or bars[-1][4] < 20:
            continue
        bars = [b for b in bars if b[0] >= site_cut]
        if len(bars) < 40:
            continue
        cand.append((sym, E.stats_universe(bars)[1], bars))
    cand.sort(key=lambda r: (-r[1], r[0]))
    keep = {s for s, _, _ in cand[:int(site["stocks"])]} | set(extra)
    site_data = {s: b for s, _, b in cand if s in keep}
    print(f"Website data: {len(site_data)} stocks from {site_cut}")

    nifty_dates = sorted(nifty_raw)
    ncl = [nifty_raw[t] for t in nifty_dates]
    nema = E.ema_of(ncl, int(mkt.get("n", 50)))
    nifty = {"close": dict(zip(nifty_dates, ncl)),
             "weak": {t: (not E.isnan(nema[i]) and ncl[i] < nema[i]) for i, t in enumerate(nifty_dates)}}
    weak_now = bool(nifty_dates) and nifty["weak"][nifty_dates[-1]]

    # ----- scan -----
    setups = [s for s in cfg["setups"] if s.get("on", True) and s.get("conds")]
    rank = cfg["rank"]
    fnote = ""
    if fund.uses(setups):
        if not fdays:
            setups = fund.without(setups)
            fnote = "Company fundamentals could not be downloaded, so these picks are technical only."
        elif (asof - fdays[-1]).days > 14:
            fnote = f"Company fundamentals are old (from {fdays[-1]:%d %b %Y}): NSE's newer files could not be downloaded."
        if fnote:
            print(f"::warning title=Fundamentals::{fnote}")
    syms = E.pick_universe(site_data, scan, extra)
    scan_cut = E.cutoff(asof, scan["months"])
    stocks = []
    for s in syms:
        bars = [b for b in site_data[s] if b[0] >= scan_cut]
        if len(bars) >= 40:
            d = E.prep(s, bars, funds.get(s, []))
            if len(d["c"]) >= 40:
                d["sig"] = E.signals_for(d, setups)
                stocks.append(d)
    every = []
    for d in stocks:
        d["bt"] = E.every_signal(d, setups)
        every += d["bt"]
    print(f"Scanned {len(stocks)} stocks")

    # ----- your trade journal (encrypted): real capital, open trades and automatic exits -----
    jstate, jerr = None, None
    jkey = os.environ.get("JOURNAL_KEY", "").strip()
    jpath = os.path.join(ROOT, "journal.enc")
    if os.path.exists(jpath) and jkey:
        try:
            with open(jpath) as fh:
                jstate = journal.derive(journal.decrypt(fh.read(), jkey), raw, asof_s, float(money["cost"]))
            jm = jstate["money"]
            money = dict(money, capital=jm["capital"], invested=jm["invested"], open=jm["open"])
            print(f"Trade journal: {len(jstate['trades'])} trades, {jm['open']} open")
        except Exception as e:
            jerr = f"Your trade journal could not be read ({e}). Picks are sized from config.json instead."
            print(f"::error title=Trade journal not read::{jerr}")
    elif os.path.exists(jpath):
        jerr = "Add the JOURNAL_KEY secret on GitHub so the daily scan can use your trades. Picks are sized from config.json."
        print(f"::warning title=Trade journal not read::{jerr}")
    held = {t["used"]["sym"] for t in jstate["trades"] if t["status"] == "open"} if jstate else set()

    f = {"capital": float(money["capital"]), "risk": float(money["risk"]), "maxpos": E.num(money["maxpos"], 100),
         "maxtr": int(E.num(money["maxtr"], 1)), "cost": float(money["cost"]), "mkt": mkt["mode"]}
    risk_rs = f["capital"] * f["risk"] / 100 * (0.5 if weak_now and f["mkt"] == "halve" else 1)
    sigs = []
    for d in stocks:
        i = len(d["c"]) - 1
        p = d["sig"].get(i)
        if p:
            fv = {k: None if E.isnan(x) else round(x, 1) for k in fund.KEYS for x in [E.val(d, {"k": k}, i)]}
            sigs.append({**p, "sym": d["sym"], "date": d["dt"][i], "close": d["c"][i], "rank": E.val(d, rank, i), "bt": E.stat(d["bt"]), "fund": fv})
    due = fund.results_dates(today) if sigs else {}
    for s in sigs:
        s["fund"]["results"] = due.get(s["sym"]) if due is not None else None
    sigs.sort(key=lambda s: -E.rank_key(s["rank"]))

    def allocate(sigs):
        cash = f["capital"] - float(money.get("invested", 0))
        slots = 0 if (weak_now and f["mkt"] == "block") else max(0, f["maxtr"] - int(money.get("open", 0)))
        picks, rest = [], []
        for s in sigs:
            q = math.floor(min(risk_rs / (s["entry"] - s["stop"]), f["capital"] * f["maxpos"] / 100 / s["entry"], max(cash, 0) / s["entry"]))
            if slots > 0 and q >= 1:
                picks.append({**s, "qty": q})
                cash -= q * s["entry"]
                slots -= 1
            else:
                rest.append(s)
        return picks, rest
    picks, rest = allocate(sigs)                                   # public: the website re-sizes for each visitor
    my_picks, my_rest = allocate([s for s in sigs if s["sym"] not in held])  # email: skips stocks you already hold

    bt = E.portfolio(stocks, f, nifty, rank)
    T, c = bt["trades"], bt["curve"]
    ret = (bt["final"] / f["capital"] - 1) * 100
    peak, mdd = -math.inf, 0.0
    for x in c:
        peak = max(peak, x["eq"])
        mdd = min(mdd, x["eq"] / peak - 1)
    days_n = (date.fromisoformat(c[-1]["t"]) - date.fromisoformat(c[0]["t"])).days if len(c) > 1 else 0
    cagr = ((bt["final"] / f["capital"]) ** (365 / days_n) - 1) * 100 if days_n > 30 else None
    n0 = next((x["n"] for x in c if x["n"]), None)
    n1 = next((x["n"] for x in reversed(c) if x["n"]), None)
    nret = (n1 / n0 - 1) * 100 if n0 and n1 else None
    gp = sum(t["pnl"] for t in T if t["pnl"] > 0)
    gl = -sum(t["pnl"] for t in T if t["pnl"] < 0)
    st = E.stat(T)

    def clean(p):
        # No quantities or rupee amounts: the website is public and those would reveal your capital.
        o = {k: p[k] for k in ("sym", "setup", "type", "entry", "stop", "target", "date", "close", "rank", "bt", "fund") if k in p}
        if E.isnan(o["rank"]):
            o["rank"] = None  # NaN is not valid JSON
        return o
    step = max(1, len(c) // 400)
    latest = {
        "fund_note": fnote, "results_read": due is not None,
        "asof": asof_s, "generated": datetime.now(IST).isoformat(timespec="minutes"), "weak": weak_now,
        "risk_pct": f["risk"] * (0.5 if weak_now and f["mkt"] == "halve" else 1), "scanned": len(stocks),
        "picks": [clean(p) for p in picks], "rest": [clean(p) for p in rest],
        "backtest": {"ret": ret, "nret": nret, "cagr": cagr, "mdd": mdd * 100, "trades": len(T),
                     "win": st["w"], "avg": st["avg"], "pf": (gp / gl) if gl else None, "open": bt["open"],
                     "from": c[0]["t"] if c else None, "to": c[-1]["t"] if c else None,
                     "setups": [{"name": s["name"], **E.stat([t for t in T if t["setup"] == s["name"]]),
                                 "every": E.stat([t for t in every if t["setup"] == s["name"]])} for s in setups]},
        # Equity as % of starting capital (100 = start).
        "curve": [{"t": x["t"], "eq": round(x["eq"] / f["capital"] * 100, 2), "n": x["n"]} for x in c[::step] + ([c[-1]] if c else [])],
        "trades": [{k: t[k] for k in ("sym", "setup", "in", "out", "days", "buy", "sell", "why", "r")} for t in T[-200:][::-1]],
        "config": {k: v for k, v in cfg.items() if k != "money"} | {"money": {k: money[k] for k in ("risk", "maxpos", "maxtr", "cost") if k in money}},
    }
    latest["rank_label"] = rank["k"] + (f" {rank.get('n')}" if E.IND.get(rank["k"], {}).get("n") else "")

    # ----- write the website -----
    if os.path.isdir(OUT):
        shutil.rmtree(OUT)
    shutil.copytree(os.path.join(ROOT, "site"), OUT)
    os.makedirs(os.path.join(OUT, "data"), exist_ok=True)
    dates = sorted({b[0] for bars in site_data.values() for b in bars})
    di = {t: i for i, t in enumerate(dates)}
    hist = {"asof": asof_s, "months": site["months"], "dates": dates,
            "nifty": [[t, nifty_raw[t]] for t in nifty_dates],
            "stocks": {s: [[di[b[0]], b[1], b[2], b[3], b[4], b[5]] for b in bars] for s, bars in site_data.items()},
            "fund": {s: funds[s] for s in site_data if s in funds}}
    site_key = os.environ.get("SITE_KEY", "").strip()
    for name, obj in (("history", hist), ("latest", latest)):
        if site_key:  # private website: only the link in your email (it carries the key) opens it
            with open(os.path.join(OUT, "data", name + ".enc"), "w") as fh:
                fh.write(journal.encrypt(obj, site_key, gz=True))
        else:
            with open(os.path.join(OUT, "data", name + ".json"), "w") as fh:
                json.dump(obj, fh, separators=(",", ":"), default=str)
    if not site_key:
        print("::warning title=Website is public::Anyone can open it. Add a SITE_KEY secret to make it private (see README).")
    if jstate:  # only readable with your passphrase
        with open(os.path.join(OUT, "data", "portfolio.enc"), "w") as fh:
            fh.write(journal.encrypt(jstate, jkey))
    hist_p = os.path.join(OUT, "data", "history.enc" if site_key else "history.json")
    print(f"Website written to out/ ({os.path.getsize(hist_p) / 1e6:.1f} MB of history{', private' if site_key else ''})")

    # ----- email -----
    state_p = os.path.join(nse.CACHE, "state.json")
    try:
        with open(state_p) as fh:
            state = json.load(fh)
    except (OSError, ValueError):
        state = {}
    mail = dict(latest, picks=[dict(clean(p), qty=p["qty"]) for p in my_picks], rest=[clean(p) for p in my_rest], risk_rs=risk_rs)
    site_url = os.environ.get("SITE_URL", "")
    if site_url and site_key:  # the key goes after #, which browsers never send to any server
        site_url += "#k=" + quote(site_key, safe="")
    body = email_html(mail, f, site_url, jstate, jerr, timing.news_since(state, asof_s))
    with open(os.path.join(ROOT, "email-preview.html"), "w", encoding="utf-8") as fh:
        fh.write(body)
    # Two emails per trading day: in the evening when its data is out, and at 7 am before the next session.
    now = datetime.now(IST)
    slot = timing.email_slot(now, asof_s, state, os.environ.get("FORCE_EMAIL") == "1")
    fail_p = os.path.join(ROOT, "mail-failed.txt")
    if os.path.exists(fail_p):
        os.remove(fail_p)
    missing = [k for k, v in zip(("GMAIL_USER", "GMAIL_APP_PASSWORD", "MAIL_TO"), mail_settings()) if not v]
    if missing:
        print(f"::warning title=Email not set up::Missing secret(s): {', '.join(missing)}. The website was still updated.")
    elif not slot:
        print(f"No email due: picks for {asof_s} were already emailed and there is no newer NSE data yet.")
    else:
        try:
            send(body, mail, slot)
            state = timing.mark_sent(state, slot, now, asof_s)
            os.makedirs(nse.CACHE, exist_ok=True)
            with open(state_p, "w") as fh:
                json.dump(state, fh)
        except smtplib.SMTPAuthenticationError:
            mail_failed(fail_p, "Gmail says: Username and Password not accepted. GMAIL_USER must be the full "
                        "Gmail address the app password was made in, and GMAIL_APP_PASSWORD a 16-letter app "
                        "password from myaccount.google.com/apppasswords, not your normal password.")
        except Exception as e:
            mail_failed(fail_p, f"Could not send the email. {type(e).__name__}: {e}")


def mail_failed(path, msg):
    """Show the problem on the run's summary page, and let the workflow fail after the website is deployed."""
    print(f"::error title=Email not sent::{msg}")
    import textwrap
    with open(path, "w") as fh:  # short lines, so the whole message fits on a phone screen
        for part in msg.split(" | "):
            fh.write("\n".join(textwrap.wrap(part, 38)) + "\n")


def fmt(x):
    return f"{x:,.2f}"


def fund_text(x):
    """'Profit +32% in a year · P/E 28', and a list of warnings, for one pick."""
    v, g = x.get("fund") or {}, []
    if v.get("epsg") is not None:
        g.append("Turned to profit" if v["epsg"] >= 999 else f"Profit {v['epsg']:+.0f}% in a year")
    if v.get("pe") is not None:
        g.append(f"P/E {v['pe']:.0f}")
    warn = []
    if v.get("results"):
        warn.append(f"Results due {datetime.fromisoformat(v['results']).strftime('%d %b')}")
    if v.get("watch"):
        warn.append("On an NSE watch list")
    return " · ".join(g), warn


def portfolio_html(J, jerr, since):
    """Your money, trades closed since the last email, things to act on, and open trades."""
    if not J:
        return f"<p style='color:#9a6200'>{html.escape(jerr)}</p>" if jerr else ""
    m = J["money"]
    sgn = lambda n: ("+" if n >= 0 else "−") + inr(abs(n))
    col = lambda n: "#007a47" if n >= 0 else "#c0362c"
    td = 'style="padding:6px 8px;border-bottom:1px solid #e3e7e5;text-align:right;white-space:nowrap"'
    tl = 'style="padding:6px 8px;border-bottom:1px solid #e3e7e5;text-align:left;white-space:nowrap"'
    out = [f"<h3 style='margin:22px 0 6px'>Your portfolio</h3><p style='margin:0 0 8px'>Value <b>{inr(m['value'])}</b> · "
           f"booked profit <b style='color:{col(m['realized'])}'>{sgn(m['realized'])}</b> · open profit "
           f"<b style='color:{col(m['unreal'])}'>{sgn(m['unreal'])}</b> · free cash {inr(m['cash'])}. "
           f"New trades are sized from {inr(m['capital'])}.</p>"]
    closed = [t for t in J["trades"] if t["status"] == "closed" and t["why"] != "sold" and t.get("exit_d", "") > since]
    for t in closed:
        u = t["used"]
        word = "hit its target" if t["why"] == "target" else "hit its stop-loss"
        out.append(f"<p style='margin:4px 0;padding:8px 10px;border-radius:8px;background:{'#eafaf2' if t['pnl'] >= 0 else '#fdecea'}'>"
                   f"<b>{html.escape(u['sym'])}</b> {word} on {datetime.fromisoformat(t['exit_d']).strftime('%d %b')} at ₹{fmt(t['exit'])}: "
                   f"<b style='color:{col(t['pnl'])}'>{sgn(t['pnl'])}</b>. Marked as sold.</p>")
    for t in J["trades"]:
        if t["status"] != "open":
            continue
        u = t["used"]
        if "time" in t["alerts"]:
            out.append(f"<p style='margin:4px 0;color:#9a6200'><b>{html.escape(u['sym'])}</b>: held {t['days']} trading days, your time limit. Consider selling.</p>")
        if "noprice" in t["alerts"] and u["d"] < J["asof"]:
            out.append(f"<p style='margin:4px 0;color:#9a6200'><b>{html.escape(u['sym'])}</b>: no NSE price on {J['asof']}. Check it is still trading.</p>")
    opn = [t for t in J["trades"] if t["status"] == "open"]
    if opn:
        head = "".join(f"<th {tl if i == 0 else td}>{h}</th>" for i, h in enumerate(["Open trade", "Qty", "Bought", "Last", "Profit", "Stop", "Target"]))
        rows = "".join(
            f"<tr><td {tl}><b>{html.escape(t['used']['sym'])}</b></td><td {td}>{t['used']['qty']:,}</td><td {td}>{fmt(t['used']['price'])}</td>"
            f"<td {td}>{fmt(t['last']) if t['last'] is not None else '–'}</td>"
            f"<td {td} style='color:{col(t.get('pnl', 0))}'>{sgn(t['pnl']) if 'pnl' in t else '–'}</td>"
            f"<td {td}>{fmt(t['used']['stop']) if t['used']['stop'] else '–'}</td><td {td}>{fmt(t['used']['target']) if t['used']['target'] else '–'}</td></tr>"
            for t in opn)
        out.append(f"<table style='border-collapse:collapse;font-size:14px;width:100%;margin-top:8px'><thead><tr style='color:#5a5f6a'>{head}</tr></thead><tbody>{rows}</tbody></table>")
    return "".join(out)


def email_html(L, f, site_url, J=None, jerr=None, since=""):
    p = L["picks"]
    d = datetime.fromisoformat(L["asof"]).strftime("%d %b %Y")
    b = L["backtest"]
    td = 'style="padding:8px 10px;border-bottom:1px solid #e3e7e5;text-align:right;white-space:nowrap"'
    tl = 'style="padding:8px 10px;border-bottom:1px solid #e3e7e5;text-align:left;white-space:nowrap"'
    def fcell(x):
        t, warn = fund_text(x)
        return (f"<br><span style='color:#5a5f6a;font-size:13px'>{html.escape(t)}</span>" if t else "") + \
            "".join(f"<br><span style='color:#9a6200;font-size:13px'>{html.escape(w)}</span>" for w in warn)
    rows = "".join(
        f"<tr><td {tl}><b>{html.escape(x['sym'])}</b><br><span style='color:#5a5f6a;font-size:13px'>{html.escape(x['setup'])}</span>{fcell(x)}</td>"
        f"<td {td}>{'Buy near' if x['type'] == 'open' else 'Above'} {fmt(x['entry'])}</td>"
        f"<td {td} style='color:#c0362c'>{fmt(x['stop'])}</td><td {td}>{fmt(x['target'])}</td>"
        f"<td {td}><b>{x['qty']:,}</b></td><td {td}>{inr(x['qty'] * x['entry'])}</td><td {td}>{inr(x['qty'] * (x['entry'] - x['stop']))}</td></tr>"
        for x in p)
    head = "".join(f"<th {tl if i == 0 else td}>{h}</th>" for i, h in enumerate(["Stock", "Buy", "Stop-loss", "Target", "Qty", "Needs", "Risk"]))
    table = (f"<table style='border-collapse:collapse;font-size:14px;width:100%'><thead><tr style='color:#5a5f6a'>{head}</tr></thead><tbody>{rows}</tbody></table>"
             if p else f"<p style='background:#eafaf2;padding:14px;border-radius:8px'>{len(L['rest'])} stock{'s' if len(L['rest']) != 1 else ''} met your setups, but none fits your money settings: "
             f"no free slot or cash, or one share risks more than {inr(L['risk_rs'])}.</p>" if L["rest"]
             else "<p style='background:#eafaf2;padding:14px;border-radius:8px'>No stock met your setups today. No trade is a valid answer: don't force one.</p>")
    more = ""
    if L["rest"]:
        more = "<p style='color:#5a5f6a;font-size:14px'>Also qualified, but didn't fit your slots, cash or risk per trade: " + ", ".join(html.escape(x["sym"]) for x in L["rest"][:15]) + "</p>"
    bt = ""
    if b["trades"]:
        bt = (f"<p style='color:#5a5f6a;font-size:14px'>Backtest of these rules on {L['scanned']} stocks, {b['from']} to {b['to']}: "
              f"{b['ret']:+.1f}% vs Nifty 50 {b['nret']:+.1f}%, {b['trades']} trades, {b['win'] * 100:.0f}% won, "
              f"worst drawdown {b['mdd']:.1f}%.</p>" if b["nret"] is not None else "")
    link = f"<p><a href='{html.escape(site_url)}' style='color:#007a47;font-weight:600'>Open the planner</a></p>" if site_url else ""
    notes = [L["fund_note"]] if L.get("fund_note") else []
    if p and not L.get("results_read", True):
        notes.append("NSE's results calendar could not be read. Check each stock's next results date yourself.")
    fnote = "".join(f"<p style='color:#9a6200'>{html.escape(n)}</p>" for n in notes)
    weak = "<p style='color:#9a6200'>Nifty 50 is below its average, so risk per trade is halved.</p>" if L["weak"] and f["mkt"] == "halve" else ""
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"></head><body style="margin:0;background:#fff;color:#0b0b10;font:15px/1.5 Arial,sans-serif">
<div style="max-width:680px;margin:0 auto;padding:20px">
<div style="background:#00a862;color:#fff;padding:18px 20px;border-radius:10px">
<div style="font-size:14px;opacity:.9">NSE swing trade plan · {d}</div>
<div style="font-size:28px;font-weight:700">{len(p)} trade{'s' if len(p) != 1 else ''} · risk {inr(L['risk_rs'])} each</div></div>
{weak}{fnote}<p>Place each as a buy stop-limit order for the next session. Once filled, set the stop-loss and target with your broker straight away.</p>
{table}{more}{portfolio_html(J, jerr, since)}{bt}{link}
<p style="color:#5a5f6a;font-size:12px">Mechanical rule output for education and research, not investment advice or a recommendation from a SEBI-registered adviser. Prices are unadjusted NSE bhavcopy data.</p>
</div></body></html>"""


def mail_settings():
    """Read the Gmail secrets, forgiving stray spaces, line breaks and quotes from copy-pasting."""
    def tidy(k):
        return os.environ.get(k, "").replace("\u00a0", " ").strip().strip("'\"").strip()
    user = tidy("GMAIL_USER")
    pw = "".join(tidy("GMAIL_APP_PASSWORD").split())  # Google shows it as "abcd efgh ijkl mnop"
    to = [x.strip() for x in tidy("MAIL_TO").replace(";", ",").replace("\n", ",").split(",") if x.strip()]
    return user, pw, to


def send(body, L, slot):
    user, pw, to = mail_settings()
    if "@" not in user:
        raise ValueError("GMAIL_USER must be your full Gmail address, like name@gmail.com")
    if len(pw) != 16 or not pw.isascii():
        print(f"::warning title=App password looks wrong::GMAIL_APP_PASSWORD has {len(pw)} letters "
              "after removing spaces; a Gmail app password has 16.")
    m = MIMEMultipart("alternative")
    d = datetime.fromisoformat(L["asof"]).strftime("%d %b %Y")
    m["Subject"] = f"NSE picks {d}{' (7 am)' if slot == 'morning' else ''}: " + (", ".join(p["sym"] for p in L["picks"]) if L["picks"] else "no trades today")
    m["From"], m["To"] = user, ", ".join(to)
    text = "\n".join(f"{p['sym']} ({p['setup']}): buy above {p['entry']:.2f}, stop {p['stop']:.2f}, target {p['target']:.2f}, qty {p['qty']}. " + ". ".join([t for t in [fund_text(p)[0]] if t] + fund_text(p)[1]) for p in L["picks"]) or "No trades today."
    m.attach(MIMEText(text, "plain", "utf-8"))
    m.attach(MIMEText(body, "html", "utf-8"))
    msg = m.as_string()

    # Try Gmail's two ports (465 SSL, then 587 STARTTLS), twice each. Auth errors are not retried.
    errors = []
    for attempt in range(2):
        for port in (465, 587):
            stage = "connect"
            try:
                if port == 465:
                    s = smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30)
                else:
                    s = smtplib.SMTP("smtp.gmail.com", 587, timeout=30)
                with s:
                    s.ehlo()
                    if port == 587:
                        stage = "starttls"
                        s.starttls()
                        s.ehlo()
                    stage = "login"
                    # One method only: smtplib's login() falls back to AUTH LOGIN after a refusal,
                    # Gmail hangs up on that, and the real "password not accepted" error is lost.
                    s.user, s.password = user, pw
                    s.auth("PLAIN", s.auth_plain)
                    stage = "send"
                    s.sendmail(user, to, msg)
                print(f"Email sent to {len(to)} address(es) (port {port}).")
                return
            except smtplib.SMTPAuthenticationError:
                raise
            except Exception as e:
                errors.append(f"port {port}, {stage}: {type(e).__name__}: {e}")
                print(f"  email attempt failed ({errors[-1]})")
        time.sleep(10)
    raise RuntimeError("Gmail closed the connection every time. " + " | ".join(errors))


if __name__ == "__main__":
    main()
