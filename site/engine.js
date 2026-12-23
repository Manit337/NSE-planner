/* Scan and backtest engine for the website. scanner/engine.py is a line-by-line port: keep the two in step. */
(function (G) {
const up = x => Math.ceil(x / 0.05 - 1e-9) * 0.05;
const dn = x => Math.floor(x / 0.05 + 1e-9) * 0.05;
const rnd = x => Math.round(x / 0.05) * 0.05;

const IND = {
  close: {l: "Close"}, open: {l: "Open"}, high: {l: "High"}, low: {l: "Low"}, volume: {l: "Volume"},
  tov: {l: "Turnover (₹ cr)"},
  sma: {l: "SMA", n: 20}, ema: {l: "EMA", n: 20},
  rsi: {l: "RSI", n: 14}, atr: {l: "ATR", n: 14}, atrp: {l: "ATR % of price", n: 14},
  hh: {l: "Highest high of past", n: 20}, ll: {l: "Lowest low of past", n: 20},
  hc: {l: "Highest close of past", n: 20},
  avgvol: {l: "Avg volume of past", n: 20},
  ret: {l: "% return over", n: 63},
  macd: {l: "MACD line"}, macds: {l: "MACD signal"}, macdh: {l: "MACD histogram"},
  bbu: {l: "Bollinger upper", n: 20}, bbl: {l: "Bollinger lower", n: 20},
  pe: {l: "P/E (0 or less = never true)"}, epsg: {l: "Profit growth in a year, %"}, watch: {l: "On an NSE watch list (1 = yes)"},
  num: {l: "Number"}
};
const OPS = {gt: ">", lt: "<", ge: "≥", le: "≤", xa: "crosses above", xb: "crosses below"};

function emaOf(a, p, from = 0) {
  const o = new Array(a.length).fill(NaN);
  if (a.length < from + p) return o;
  let s = 0; for (let i = from; i < from + p; i++) s += a[i];
  o[from + p - 1] = s / p; const k = 2 / (p + 1);
  for (let i = from + p; i < a.length; i++) o[i] = a[i] * k + o[i-1] * (1 - k);
  return o;
}
function wilder(src, p) {
  const o = new Array(src.length).fill(NaN); let s = 0;
  for (let i = 1; i < src.length; i++) {
    if (i <= p) { s += src[i]; if (i === p) o[i] = s / p; } else o[i] = (o[i-1] * (p - 1) + src[i]) / p;
  }
  return o;
}
function roll(a, n, f, excl) {
  const o = new Array(a.length).fill(NaN);
  if (n < 1) return o;
  if (f === "sum") {
    const cs = [0]; for (const x of a) cs.push(cs[cs.length - 1] + x);
    for (let i = 0; i < a.length; i++) { const e = excl ? i - 1 : i, s = e - n + 1; if (s >= 0) o[i] = (cs[e + 1] - cs[s]) / n; }
    return o;
  }
  const dq = [], better = f === "max" ? (x, y) => x >= y : (x, y) => x <= y; let h = 0;
  for (let e = 0; e < a.length; e++) {
    while (dq.length > h && better(a[e], a[dq[dq.length - 1]])) dq.pop();
    dq.push(e);
    while (dq[h] <= e - n) h++;
    const i = excl ? e + 1 : e;
    if (e - n + 1 >= 0 && i < a.length) o[i] = a[dq[h]];
  }
  return o;
}
function series(d, k, n) {
  const key = k + ":" + n;
  if (d.m[key]) return d.m[key];
  let s;
  switch (k) {
    case "close": s = d.c; break; case "open": s = d.o; break; case "high": s = d.h; break; case "low": s = d.l; break; case "volume": s = d.v; break;
    case "tov": s = d.c.map((c, i) => c * d.v[i] / 1e7); break;
    case "sma": s = roll(d.c, n, "sum", false); break;
    case "ema": s = emaOf(d.c, n); break;
    case "rsi": {
      const g = d.c.map((c, i) => i ? Math.max(c - d.c[i-1], 0) : 0), l = d.c.map((c, i) => i ? Math.max(d.c[i-1] - c, 0) : 0);
      const ag = wilder(g, n), al = wilder(l, n);
      s = ag.map((x, i) => isNaN(x) ? NaN : al[i] === 0 ? 100 : 100 - 100 / (1 + x / al[i])); break;
    }
    case "atr": s = wilder(d.c.map((c, i) => i ? Math.max(d.h[i] - d.l[i], Math.abs(d.h[i] - d.c[i-1]), Math.abs(d.l[i] - d.c[i-1])) : 0), n); break;
    case "atrp": { const a = series(d, "atr", n); s = a.map((x, i) => x / d.c[i] * 100); break; }
    case "hh": s = roll(d.h, n, "max", true); break;
    case "ll": s = roll(d.l, n, "min", true); break;
    case "hc": s = roll(d.c, n, "max", true); break;
    case "avgvol": s = roll(d.v, n, "sum", true); break;
    case "ret": s = d.c.map((c, i) => i >= n ? (c / d.c[i-n] - 1) * 100 : NaN); break;
    case "macd": { const a = emaOf(d.c, 12), b = emaOf(d.c, 26); s = a.map((x, i) => x - b[i]); break; }
    case "macds": { const m = series(d, "macd", 0); s = emaOf(m, 9, 25); break; }
    case "macdh": { const m = series(d, "macd", 0), g = series(d, "macds", 0); s = m.map((x, i) => x - g[i]); break; }
    case "bbu": case "bbl": {
      const mid = series(d, "sma", n), sg = k === "bbu" ? 1 : -1;
      s = d.c.map((_, i) => { if (i < n - 1) return NaN; let q = 0; for (let j = i - n + 1; j <= i; j++) q += (d.c[j] - mid[i]) ** 2; return mid[i] + sg * 2 * Math.sqrt(q / n); });
      break;
    }
    case "pe": case "epsg": case "watch": {  // d.fund: [[date, eps, growth, watch], ...], see scanner/fund.py
      const F = d.fund, at = {pe: 1, epsg: 2, watch: 3}[k]; let j = -1;
      s = d.c.map((c, i) => {
        while (j + 1 < F.length && F[j+1][0] <= d.dt[i]) j++;
        const x = j >= 0 ? F[j][at] : null;
        return x == null || (k === "pe" && x <= 0) ? NaN : k === "pe" ? c / x : x;
      });
      break;
    }
    default: s = d.c.map(() => NaN);
  }
  return (d.m[key] = s);
}
function val(d, o, i) {
  if (o.k === "num") return +o.v;
  const j = i - (+o.ago || 0);
  if (j < 0 || !IND[o.k]) return NaN;
  const x = series(d, o.k, Math.trunc(+o.n || IND[o.k].n || 0))[j];
  return x * (o.m === "" || o.m == null ? 1 : +o.m);
}
function test(d, c, i) {
  const a = val(d, c.l, i), b = val(d, c.r, i);
  if (isNaN(a) || isNaN(b)) return false;
  switch (c.op) {
    case "gt": return a > b; case "lt": return a < b; case "ge": return a >= b; case "le": return a <= b;
    case "xa": case "xb": {
      const pa = val(d, c.l, i - 1), pb = val(d, c.r, i - 1);
      if (isNaN(pa) || isNaN(pb)) return false;
      return c.op === "xa" ? a > b && pa <= pb : a < b && pa >= pb;
    }
  }
  return false;
}
const all = (d, cs, i) => cs.length > 0 && cs.every(c => test(d, c, i));
const any = (d, cs, i) => cs.some(c => test(d, c, i));

function plan(d, st, i) {
  if (!all(d, st.conds, i)) return null;
  const a = series(d, "atr", 14)[i];
  if (!(a > 0)) return null;
  const entry = st.entry.type === "open" ? d.c[i] : up(d.h[i] + (+st.entry.buf || 0) * a);
  let dist;
  if (st.stop.type === "atr") dist = (+st.stop.k || 2) * a;
  else if (st.stop.type === "pct") dist = entry * (+st.stop.p || 5) / 100;
  else { let lo = Infinity; const n = Math.max(1, Math.trunc(+st.stop.n || 5)); for (let j = Math.max(0, i - n + 1); j <= i; j++) lo = Math.min(lo, d.l[j]); dist = entry - (lo - 0.1 * a); }
  if (+st.stop.lo > 0) dist = Math.max(dist, +st.stop.lo * a);
  if (+st.stop.hi > 0) dist = Math.min(dist, +st.stop.hi * a);
  if (!(dist > 0) || dist >= entry * 0.9) return null;
  const v = +st.target.v || 2;
  const td = st.target.type === "pct" ? entry * v / 100 : st.target.type === "atr" ? v * a : v * dist;
  return {setup: st.name, st, type: st.entry.type, entry, stop: dn(entry - dist), target: rnd(entry + td), dist, td, atr: a};
}
function fillAt(d, p, j) {
  if (p.type === "open") { const f = d.o[j]; return {fill: f, stop: dn(f - p.dist), target: rnd(f + p.td)}; }
  if (d.h[j] < p.entry) return null;
  const f = Math.max(p.entry, d.o[j]);
  if (f >= p.target) return null;
  return {fill: f, stop: p.stop, target: p.target};
}
function exitAt(d, P, j) {
  const o = d.o[j];
  if (j > P.fi && o <= P.stop) return [o, "Stop (gap)"];
  if (d.l[j] <= P.stop) return [P.stop, "Stop"];
  if (j > P.fi && o >= P.target) return [o, "Target (gap)"];
  if (d.h[j] >= P.target) return [P.target, "Target"];
  if (P.st.exits.length && any(d, P.st.exits, j)) return [d.c[j], "Exit rule"];
  if (j - P.fi + 1 >= (+P.st.hold || 20)) return [d.c[j], "Time"];
  return null;
}

/* bars: [[date, o, h, l, c, v], ...] sorted. Cuts history before a one-day drop over 30% (split/bonus). */
function prep(sym, bars, fund = []) {
  let cut = 0;
  for (let i = 1; i < bars.length; i++) if (bars[i][4] < 0.7 * bars[i-1][4]) cut = i;
  bars = bars.slice(cut);
  const d = {sym, dt: bars.map(b => b[0]), o: bars.map(b => b[1]), h: bars.map(b => b[2]), l: bars.map(b => b[3]), c: bars.map(b => b[4]), v: bars.map(b => b[5]), m: {}, cut: cut > 0, fund};
  d.ix = new Map(d.dt.map((x, i) => [x, i]));
  return d;
}
function cutoff(asof, months) {
  let y = +asof.slice(0, 4), m = +asof.slice(5, 7) - months; const day = Math.min(+asof.slice(8, 10), 28);
  while (m < 1) { m += 12; y--; }
  return `${y}-${String(m).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
}
function statsUniverse(bars) {
  const last = bars.slice(-20);
  let t = 0; for (const b of last) t += b[4] * b[5];
  let hi = -Infinity; for (const b of bars.slice(-250)) hi = Math.max(hi, b[2]);
  return {p: bars[bars.length - 1][4], tov: t / last.length / 1e7, hi};
}
function pickUniverse(data, scan, extra) {
  const rows = [];
  for (const [sym, bars] of Object.entries(data)) {
    if (!bars.length) continue;
    const s = statsUniverse(bars);
    if (s.p < (+scan.minp || 0)) continue;
    if (+scan.maxp && s.p > +scan.maxp) continue;
    if (s.tov < (+scan.mintov || 0)) continue;
    if (+scan.near52 && s.p < s.hi * (1 - +scan.near52 / 100)) continue;
    rows.push([sym, s.tov]);
  }
  rows.sort((a, b) => (b[1] - a[1]) || (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0));
  const out = extra.filter(s => s in data);
  for (const [s] of rows.slice(0, Math.trunc(+scan.uni || 150))) if (!out.includes(s)) out.push(s);
  return out;
}
function signalsFor(d, setups) {
  const sig = new Map();
  for (let i = 30; i < d.c.length; i++) for (const st of setups) { const p = plan(d, st, i); if (p) { sig.set(i, p); break; } }
  return sig;
}
const stat = L => { const n = L.length; return n ? {n, w: L.filter(x => x.r > 0).length / n, avg: L.reduce((a, x) => a + x.r, 0) / n} : {n: 0, w: 0, avg: 0}; };
function everySignal(d, setups) {
  const out = [];
  for (const st of setups) {
    let k = 30;
    while (k < d.c.length - 1) {
      const p = d.sig.get(k);
      if (!p || p.st !== st) { k++; continue; }
      const f = fillAt(d, p, k + 1);
      if (!f) { k++; continue; }
      const P = {st, fi: k + 1, ...f};
      let x = null, j = k + 1;
      for (; j < d.c.length; j++) if ((x = exitAt(d, P, j))) break;
      if (!x) break;
      out.push({setup: st.name, r: (x[0] - f.fill) / (f.fill - f.stop)});
      k = j + 1;
    }
  }
  return out;
}
const rk = r => (r == null || isNaN(r)) ? -Infinity : r;
function portfolio(stocks, f, nifty, rank) {
  const dates = [...new Set(stocks.flatMap(d => d.dt))].sort();
  const bySig = new Map();
  stocks.forEach(d => d.sig.forEach((p, i) => { const t = d.dt[i]; if (!bySig.has(t)) bySig.set(t, []); bySig.get(t).push({d, p, rank: val(d, rank, i)}); }));
  const costH = f.cost / 200;
  let cash = f.capital, pos = [], pend = [], trades = [], curve = [], started = false, prev = null;
  const equity = () => cash + pos.reduce((a, p) => a + p.q * p.lc, 0);
  const close = (P, x, t) => {
    cash += P.q * x[0] * (1 - costH);
    const pnl = P.q * (x[0] * (1 - costH) - P.fill * (1 + costH));
    trades.push({sym: P.d.sym, setup: P.st.name, in: P.t0, out: t, days: P.d.ix.get(t) - P.fi + 1, q: P.q, buy: P.fill, sell: x[0], why: x[1], pnl, r: (x[0] - P.fill) / (P.fill - P.stop)});
  };
  for (const t of dates) {
    pos = pos.filter(P => { const j = P.d.ix.get(t); if (j == null) return true; P.lc = P.d.c[j]; const x = exitAt(P.d, P, j); if (x) { close(P, x, t); return false; } return true; });
    const weak = !!(nifty && prev && nifty.weak.get(prev));
    if (!(weak && f.mkt === "block")) {
      pend.sort((a, b) => rk(b.rank) === rk(a.rank) ? 0 : rk(b.rank) > rk(a.rank) ? 1 : -1);
      for (const o of pend) {
        if (pos.length >= f.maxtr) break;
        const j = o.d.ix.get(t);
        if (j == null || pos.some(P => P.d === o.d)) continue;
        const fl = fillAt(o.d, o.p, j);
        if (!fl) continue;
        const eq = equity(), rs = eq * f.risk / 100 * (weak && f.mkt === "halve" ? 0.5 : 1);
        const q = Math.floor(Math.min(rs / (fl.fill - fl.stop), eq * f.maxpos / 100 / fl.fill, cash / (fl.fill * (1 + costH))));
        if (q < 1) continue;
        cash -= q * fl.fill * (1 + costH);
        const P = {d: o.d, st: o.p.st, fi: j, t0: t, q, lc: o.d.c[j], ...fl};
        const x = exitAt(o.d, P, j);
        if (x) close(P, x, t); else pos.push(P);
      }
    }
    pend = (bySig.get(t) || []).filter(o => !pos.some(P => P.d === o.d));
    if (pend.length || pos.length) started = true;
    if (started) curve.push({t, eq: equity(), n: nifty ? nifty.close.get(t) : undefined});
    prev = t;
  }
  return {trades, curve, open: pos.length, final: equity()};
}
function niftyFrom(rows, n) {
  const cl = rows.map(r => r[1]), e = emaOf(cl, n);
  const nf = {close: new Map(rows.map((r, i) => [r[0], cl[i]])), weak: new Map(rows.map((r, i) => [r[0], !isNaN(e[i]) && cl[i] < e[i]]))};
  nf.last = rows.length ? nf.weak.get(rows[rows.length - 1][0]) : false;
  return nf;
}
/* Allocate today's signals to slots and cash, in rank order. sigs must already be sorted. */
function allocate(sigs, f, weakNow) {
  const riskRs = f.capital * f.risk / 100 * (weakNow && f.mkt === "halve" ? 0.5 : 1);
  let cash = f.capital - f.invested, slots = weakNow && f.mkt === "block" ? 0 : Math.max(0, f.maxtr - f.open);
  const picks = [], rest = [];
  for (const s of sigs) {
    const q = Math.floor(Math.min(riskRs / (s.entry - s.stop), f.capital * f.maxpos / 100 / s.entry, cash / s.entry));
    if (slots > 0 && q >= 1) { picks.push({...s, qty: q}); cash -= q * s.entry; slots--; } else rest.push(s);
  }
  return {picks, rest, riskRs};
}
G.Engine = {IND, OPS, emaOf, series, val, test, plan, fillAt, exitAt, prep, cutoff, statsUniverse, pickUniverse, signalsFor, everySignal, stat, portfolio, niftyFrom, allocate, rk};
})(window);
