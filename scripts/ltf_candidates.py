"""Read-only study: can any rule lift the lower-chart model's win rate AND its expectancy after the spread?

    DATA1M=<folder with SYMBOL.pkl 1-minute bars> python scripts/ltf_candidates.py [SYMBOLS|all] out.pkl

Same signals, same market-order entry (3 minutes after the signal bar closes), same costs and the same
stop-first rule as scripts/ltf_market_study.py (model "A").  For every signal it records, in long format
(one row per signal and variant):

 A        the model's own stop and nearest-liquidity target                       (reproduces the study)
 fade     the mirror trade: stop at the model's target, target at the model's stop
 fx0.5 .. fx3   the model's stop, but a FIXED target of 0.5R, 0.75R, 1R, 1.5R, 2R, 3R from the entry
                (this is the "win rate dial": it moves the win rate wherever you like)

and the features the candidate filters use, all known at the signal: t15 / t1d (is the 15 minute / daily
trend with the trade: +1 with, -1 against, 0 none), atr_rel (ATR against its own 500-bar average),
kind, swept, displaced, discount, kz.  Nothing here is tuned: the variants and cut-offs were written down
before the first run (see scripts/ltf_candidates_report.py).
"""
import os, sys, time, dataclasses, warnings
warnings.filterwarnings("ignore")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np, pandas as pd
from multiprocessing import Pool
from smc_scanner.config import COSTS, Params
from smc_scanner.data import resample
from smc_scanner.smc import atr, detect_setups, htf_context

D = os.environ.get("DATA1M", "data1m")
ALL = ["EURUSD", "GBPUSD", "USDJPY", "USDCHF", "AUDUSD", "USDCAD", "NZDUSD", "XAUUSD", "NAS100"]
SYMS = sys.argv[1].split(",") if len(sys.argv) > 1 and sys.argv[1] != "all" else ALL
OUT = sys.argv[2] if len(sys.argv) > 2 else "cand_rows.pkl"
TFS = ["1m", "3m", "5m", "10m", "15m"]
TFMIN = {"1m": 1, "3m": 3, "5m": 5, "10m": 10, "15m": 15}
DELAY = 3
MIN = 60_000_000_000
BIG = 10 ** 9
FIXED = (0.5, 0.75, 1.0, 1.5, 2.0, 3.0)


def ns(idx):
    return idx.values.astype("datetime64[ns]").astype("int64")


def first(mask):
    k = np.flatnonzero(mask)
    return int(k[0]) if len(k) else BIG


def touch(lw, hw, cl, e, st, tgt, risk, full):
    """First touch of stop / target (stop first when a bar touches both).  -> (status, R, offset) or None."""
    ks, kt = first(lw <= st), first(hw >= tgt)
    if ks < BIG and ks <= kt:
        return "loss", -1.0, ks
    if kt < BIG:
        return "win", (tgt - e) / risk, kt
    if not full:
        return None                                   # ran out of data before it resolved
    return "timeout", (cl[-1] - e) / risk, len(cl) - 1


def run(sym):
    t0 = time.time()
    m1 = pd.read_pickle(f"{D}/{sym}.pkl")
    m1 = m1[~m1.index.duplicated()].sort_index()
    cost = COSTS.get(sym, 0.0)
    t1 = ns(m1.index)
    o1, h1, l1, c1 = (m1[k].values for k in ("open", "high", "low", "close"))
    A1 = {1: (o1, h1, l1, c1), -1: (-o1, -l1, -h1, -c1)}
    rows = []
    for tf in TFS:
        df = m1 if tf == "1m" else resample(m1, tf)
        p = Params(ltf=tf, htf="4h", confirm_htf="1h")
        ts = ns(df.index)
        maxlen = p.max_hold * TFMIN[tf]
        a = atr(df, p.atr_len)
        rel = a / pd.Series(a).rolling(500, min_periods=100).mean().values
        tr15 = htf_context(df, dataclasses.replace(p, htf="15m"))["htf_trend"].values if tf != "15m" else None
        tr1d = htf_context(df, dataclasses.replace(p, htf="1d"))["htf_trend"].values
        for s in detect_setups(df, p):
            if s["score"] < p.min_score:
                continue
            sg = 1 if s["direction"] == "LONG" else -1
            b = s["idx"]
            T = int(ts[b]) + TFMIN[tf] * MIN
            i0 = int(np.searchsorted(t1, T + DELAY * MIN))
            if i0 >= len(t1) - 1 or t1[i0] - T > 30 * MIN:
                continue
            o, h, l, c = A1[sg]
            e, st, tp = o[i0], sg * s["sl"], sg * s["tp"]
            if not (st < e < tp):
                continue
            risk = e - st
            rr = (tp - e) / risk
            if rr < 1.0 or risk > p.max_risk_atr * s["atr"]:
                continue
            end = min(len(l), i0 + maxlen)
            full = end - i0 >= maxlen
            lw, hw, cl = l[i0:end], h[i0:end], c[i0:end]
            res = touch(lw, hw, cl, e, st, tp, risk, full)
            if res is None:
                continue
            cr = cost / risk
            feat = dict(sym=sym, tf=tf, delay=DELAY, t_sig=T, t_in=int(t1[i0]), dir=sg, grade=s["grade"],
                        score=s["score"], risk_atr=risk / s["atr"], cost_r=cr, rr=rr,
                        t15=int(sg * tr15[b]) if tr15 is not None else 9, t1d=int(sg * tr1d[b]),
                        atr_rel=float(rel[b]), kind=s["kind"], swept=bool(s["swept"]),
                        displaced=bool(s["displaced"]), discount=bool(s["discount"]), kz=bool(s["killzone"]))
            st_, r_, k_ = res
            tout = int(t1[i0 + k_])
            rows.append(dict(feat, model="A", t_out=tout, r_gross=r_, r_net=r_ - cr, exit=st_))
            # the mirror trade: wins when the model's stop is hit first, loses when its target is
            if st_ == "loss":
                fr, fe = 1.0 / rr, "win"
            elif st_ == "win":
                fr, fe = -1.0, "loss"
            else:
                fr, fe = -r_ / rr, "timeout"
            rows.append(dict(feat, model="fade", t_out=tout, r_gross=fr, r_net=fr - cr / rr, exit=fe))
            # fixed targets: the model's stop, the target K x risk away
            for K in FIXED:
                rk = touch(lw, hw, cl, e, st, e + K * risk, risk, full)
                if rk is None:
                    continue
                rows.append(dict(feat, model=f"fx{K:g}", t_out=int(t1[i0 + rk[2]]), r_gross=rk[1],
                                 r_net=rk[1] - cr, exit=rk[0]))
        del df
    out = pd.DataFrame(rows)
    print(f"{sym}: {len(out)} rows, {time.time() - t0:.0f}s", flush=True)
    return out


if __name__ == "__main__":
    t0 = time.time()
    with Pool(min(len(SYMS), 4)) as pool:
        parts = pool.map(run, SYMS, chunksize=1)
    d = pd.concat(parts, ignore_index=True)
    d.to_pickle(OUT)
    print(f"done {time.time() - t0:.0f}s, {len(d)} rows -> {OUT}")
