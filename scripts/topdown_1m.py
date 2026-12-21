"""Read-only study (needs `python scripts/dl1m.py data1m <symbols>` first):

    python scripts/topdown_1m.py EURUSD,GBPUSD,... [delay_minutes] [out.csv]    (folder from env DATA1M, default data1m)

 1H setup -> optional 15m BoS+FVG confluence -> market entry at 1m resolution.
Variants (all net of the same spread table as every other study here):
 V0 limit at the order block (today's model, 1H simulation)
 V1 market order right after the signal candle closes, setup's own stop
 V2 market right after the signal, TIGHT stop = beyond the last 2h low/high (never wider than the setup stop), needs RR >= 1
 V3 = V2 but only when 15m confluence exists (15m BoS + respected 15m FVG in the same direction)
 V4 = V3 but entry waits for a 1m break (close beyond the last 10 one-minute bars) within 60 min
 V5 = V2 with the same 1m break trigger but no 15m confluence
"""
import os, sys, warnings, time
warnings.filterwarnings("ignore")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np, pandas as pd
from multiprocessing import Pool
from smc_scanner.config import COSTS, Params
from smc_scanner.data import resample
from smc_scanner.engine import simulate
from smc_scanner.smc import detect_setups

D = os.environ.get("DATA1M", "data1m")
SPLIT = pd.Timestamp("2025-01-01", tz="UTC")
SYMS = sys.argv[1].split(",") if len(sys.argv) > 1 else ["EURUSD","GBPUSD","USDJPY","USDCHF","AUDUSD","USDCAD","NZDUSD","XAUUSD","NAS100"]
DELAY = int(sys.argv[2]) if len(sys.argv) > 2 else 1        # minutes from the candle close to our market order
OUT = sys.argv[3] if len(sys.argv) > 3 else "td_rows.csv"
P = Params()
MIN = 60_000_000_000

def walk(l, h, c, i0, e, s_, t, maxlen=9000):
    end = min(len(l), i0 + maxlen)
    if i0 >= end: return None
    ll, hh = l[i0:end], h[i0:end]
    ks, kt = np.flatnonzero(ll <= s_), np.flatnonzero(hh >= t)
    ks = ks[0] if len(ks) else 10**9; kt = kt[0] if len(kt) else 10**9
    if ks < 10**9 and ks <= kt: return "loss", -1.0
    if kt < 10**9: return "win", (t - e) / (e - s_)
    if end - i0 < maxlen: return None
    return "timeout", (c[end - 1] - e) / (e - s_)

def run(sym):
    m1 = pd.read_pickle(f"{D}/{sym}.pkl"); m1 = m1[~m1.index.duplicated()].sort_index()
    h1, m15 = resample(m1, "1h"), resample(m1, "15m")
    setups = [s for s in detect_setups(h1, P) if s["score"] >= P.min_score]
    cost = COSTS.get(sym, 0.0)
    t1 = m1.index.values.astype("datetime64[ns]").astype("int64"); t15 = m15.index.values.astype("datetime64[ns]").astype("int64")
    A1 = {1: tuple(m1[k].values for k in ("open","high","low","close"))}
    o, h, l, c = A1[1]; A1[-1] = (-o, -l, -h, -c)
    A15 = {1: tuple(m15[k].values for k in ("open","high","low","close"))}
    o, h, l, c = A15[1]; A15[-1] = (-o, -l, -h, -c)
    rows = []
    for s in setups:
        sg = 1 if s["direction"] == "LONG" else -1
        T = (h1.index[s["idx"]] + pd.Timedelta("1h")).value
        base = dict(symbol=sym, time=h1.index[s["idx"]], grade=s["grade"], score=s["score"])
        # V0: limit order, 1H simulation
        r0 = simulate(h1, s, P, cost)
        if r0["status"] in ("pending", "open"): continue
        filled = r0["status"] in ("win", "loss", "timeout")
        rows.append({**base, "v": "V0", "traded": filled, "r_net": r0["r"] if filled else np.nan,
                     "r_gross": (r0["r"] + cost / s["risk"]) if filled else np.nan, "risk_atr": s["risk"] / s["atr"], "skip": "" if filled else r0["status"]})
        o, h, l, c = A1[sg]; o15, h15, l15, c15 = A15[sg]
        sl1, tp = sg * s["sl"], sg * s["tp"]; atr = s["atr"]
        iT = int(np.searchsorted(t1, T + DELAY * MIN))
        if iT >= len(t1) - 1 or t1[iT] - T > 30 * MIN: continue
        # 15m confluence at signal time
        j = int(np.searchsorted(t15, T)) - 1
        bos = any(m >= 8 and c15[m] > h15[m-8:m].max() for m in range(j - 7, j + 1))
        fvg = False
        for i in range(max(2, j - 7), j + 1):
            if l15[i] > h15[i-2] and l15[i] - h15[i-2] >= 0.1 * atr and (i == j or (c15[i+1:j+1] >= h15[i-2]).all()):
                fvg = True; break
        conf = bos and fvg
        def trade(v, i0, tight):
            e = o[i0]
            if tight == 'lt':
                s2 = l[max(0, i0 - 20):i0].min() - 0.05 * atr
                st = max(s2, sl1)
            elif tight:
                s2 = l[max(0, i0 - 120):i0].min() - 0.05 * atr
                st = max(s2, sl1)
            else:
                st = sl1
            if not (st < e < tp): return dict(v=v, traded=False, skip="geometry")
            risk = e - st
            if (tp - e) / risk < 1.0: return dict(v=v, traded=False, skip="rr<1")
            w = walk(l, h, c, i0, e, st, tp)
            if w is None: return dict(v=v, traded=False, skip="nodata")
            cr = cost / risk
            return dict(v=v, traded=True, r_net=w[1] - cr, r_gross=w[1], risk_atr=risk / atr, skip="")
        def trig(i_from):
            # first 1m close above the highest high of the previous 10 bars, within 60 min; returns entry index (next open)
            for k in range(i_from, min(len(c) - 2, i_from + 60)):
                if c[k] > h[k-10:k].max(): return k + 1
            return None
        res = [trade("V1", iT, False), trade("V2", iT, True)]
        res.append(trade("V3", iT, True) if conf else dict(v="V3", traded=False, skip="no15m"))
        k = trig(iT)
        res.append(trade("V4", k, True) if (conf and k) else dict(v="V4", traded=False, skip="no15m" if not conf else "notrig"))
        res.append(trade("V5", k, True) if k else dict(v="V5", traded=False, skip="notrig"))
        res.append(trade("V6", k, 'lt') if k else dict(v="V6", traded=False, skip="notrig"))
        res.append(trade("V7", k, 'lt') if (conf and k) else dict(v="V7", traded=False, skip="no15m" if not conf else "notrig"))
        for r in res: rows.append({**base, **r})
    return pd.DataFrame(rows)

if __name__ == "__main__":
    t0 = time.time()
    with Pool(min(len(SYMS), 6)) as pool: out = pool.map(run, SYMS)
    d = pd.concat(out); d.to_csv(OUT, index=False)
    print(f"done {time.time()-t0:.0f}s, rows {len(d)}")
