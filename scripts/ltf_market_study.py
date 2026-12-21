"""Read-only study: the SMC model with MARKET-order entries on 1, 3, 5, 10 and 15 minute charts.

    DATA1M=<folder with SYMBOL.pkl 1-minute bars> python scripts/ltf_market_study.py [SYMBOLS] [out.csv]
    (get the bars with `python scripts/dl1m.py <folder> <symbols>`; SYMBOLS is comma separated)

Everything is net of the same round-trip spread table (COSTS) as every other study here; the stop and
target are always walked on real 1-minute bars (stop first when one bar touches both).  Models:

 V0     today's model: 1H setup, LIMIT order at the order block (the baseline we have been alerting on)
 B0     1H setup, market order right after the signal candle closes, the setup's own stop and target,
        only when the reward is still >= 1R from the market price      (= V1 of scripts/topdown_1m.py)
 A-lim  the whole SMC model run on the 1/3/5/10/15m chart itself (4H+1H bias stack), LIMIT order
 A      the same setups, MARKET order at the next bar's open, the setup's stop/target, RR >= 1 from there
 B      1H setup, then wait for the first break of structure on the 1/3/5/10/15m chart (close beyond the
        previous N bars, N fixed in advance), market order, the 1H stop/target, RR >= 1 from there
 C1     1H setup, wait until price pulls back INTO the 1H order block, then the first LTF break of
        structure, market order, the 1H stop (this is the textbook "refined entry")
 C2     = C1 but with a TIGHT stop under the pullback low (never wider than the 1H stop)

Entry delay (minutes from the signal bar's close to our market order) is 1, 3 and 5: a person reading a
Telegram message cannot act in under a minute.  Nothing here is tuned: N, the windows and the delays were
written down before the first run.
"""
import os, sys, time, warnings, collections
warnings.filterwarnings("ignore")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np, pandas as pd
from multiprocessing import Pool
from smc_scanner.config import COSTS, Params
from smc_scanner.data import resample
from smc_scanner.engine import simulate
from smc_scanner.smc import detect_setups

D = os.environ.get("DATA1M", "data1m")
ALL = ["EURUSD", "GBPUSD", "USDJPY", "USDCHF", "AUDUSD", "USDCAD", "NZDUSD", "XAUUSD", "NAS100"]
SYMS = sys.argv[1].split(",") if len(sys.argv) > 1 and sys.argv[1] != "all" else ALL
OUT = sys.argv[2] if len(sys.argv) > 2 else "ltf_rows.csv"
TFS = ["1m", "3m", "5m", "10m", "15m"]
TFMIN = {"1m": 1, "3m": 3, "5m": 5, "10m": 10, "15m": 15}
NTRIG = {"1m": 10, "3m": 8, "5m": 12, "10m": 6, "15m": 8}      # trigger = close beyond the previous N bars
WINDOW = {"1m": 60, "3m": 60, "5m": 60, "10m": 120, "15m": 120}  # minutes allowed to find the trigger
DELAYS = (1, 3, 5)
MIN = 60_000_000_000
BIG = 10 ** 9
P1H = Params()
# Stress-test switches; the defaults are the original, pessimistic and untuned set-up.
SAMEBAR = os.environ.get("SAMEBAR", "loss")     # 1-minute bar touching stop AND target: loss (default), win (best case), half (50/50)
PARTS = os.environ.get("PARTS", "all")          # "A" = only the model on the lower charts (skips the 1H set-up variants)
SWING = int(os.environ.get("SWING", "3"))       # swing length (bars each side) for the model on the lower charts
MINRISK = float(os.environ.get("MINRISK", "0.3"))   # smallest stop, in ATR, the model on the lower charts accepts


def ns(idx):
    return idx.values.astype("datetime64[ns]").astype("int64")


def walk(l, h, c, i0, e, s_, t, maxlen):
    """First touch of stop / target from 1-minute index i0 (stop first when one bar touches both)."""
    end = min(len(l), i0 + maxlen)
    if i0 >= end:
        return None
    ks = np.flatnonzero(l[i0:end] <= s_)
    kt = np.flatnonzero(h[i0:end] >= t)
    ks = ks[0] if len(ks) else BIG
    kt = kt[0] if len(kt) else BIG
    if ks < BIG and ks <= kt:
        if ks == kt and SAMEBAR != "loss":          # ambiguous bar: only tick data could say who came first
            rr = (t - e) / (e - s_)
            return ("win", rr, i0 + int(kt)) if SAMEBAR == "win" else ("half", 0.5 * rr - 0.5, i0 + int(kt))
        return "loss", -1.0, i0 + int(ks)
    if kt < BIG:
        return "win", (t - e) / (e - s_), i0 + int(kt)
    if end - i0 < maxlen:
        return None                                   # ran out of data before it resolved
    return "timeout", (c[end - 1] - e) / (e - s_), end - 1


def take(arr, i0, st, tp, maxlen, min_rr=1.0, max_risk=None):
    """Market buy (in 'long space') at the open of 1-minute bar i0."""
    o, h, l, c = arr
    e = o[i0]
    if not (st < e < tp):
        return "geometry"
    risk = e - st
    if (tp - e) / risk < min_rr:
        return "rr<1"
    if max_risk is not None and risk > max_risk:
        return "risk>4atr"
    w = walk(l, h, c, i0, e, st, tp, maxlen)
    if w is None:
        return "nodata"
    return dict(status=w[0], r=w[1], risk=risk, j=w[2])


def run(sym):
    t0 = time.time()
    m1 = pd.read_pickle(f"{D}/{sym}.pkl")
    m1 = m1[~m1.index.duplicated()].sort_index()
    cost = COSTS.get(sym, 0.0)
    t1 = ns(m1.index)
    o1, h1_, l1_, c1 = (m1[k].values for k in ("open", "high", "low", "close"))
    A1 = {1: (o1, h1_, l1_, c1), -1: (-o1, -l1_, -h1_, -c1)}
    rows, skips = [], collections.Counter()

    def rec(model, tf, d, s, sg, j_in, res, atr, base_t):
        r = res["r"]
        rows.append(dict(sym=sym, model=model, tf=tf, delay=d, t_sig=base_t, t_in=int(t1[j_in]),
                         t_out=int(t1[res["j"]]), dir=sg, grade=s["grade"], score=s["score"],
                         risk_atr=res["risk"] / atr, cost_r=cost / res["risk"], r_gross=r,
                         r_net=r - cost / res["risk"], exit=res["status"]))

    # ---------------- A: the whole model on the 1/3/5/10/15 minute chart ----------------------------
    for tf in TFS:
        df = m1 if tf == "1m" else resample(m1, tf)
        p = Params(ltf=tf, htf="4h", confirm_htf="1h", swing_len=SWING, min_risk_atr=MINRISK)
        ts = ns(df.index)
        maxlen = p.max_hold * TFMIN[tf]
        for s in detect_setups(df, p):
            if s["score"] < p.min_score:
                continue
            sg = 1 if s["direction"] == "LONG" else -1
            b = s["idx"]
            T = int(ts[b]) + TFMIN[tf] * MIN                      # the signal bar has closed
            # same setup as a LIMIT order on the same chart (slice so negating the arrays stays cheap)
            r0 = simulate(df.iloc[b: b + p.fill_window + p.max_hold + 4], {**s, "idx": 0}, p, cost)
            if r0["status"] in ("pending", "open"):
                continue
            filled = r0["status"] in ("win", "loss", "timeout")
            if filled:
                rows.append(dict(sym=sym, model="A-lim", tf=tf, delay=0, t_sig=T, t_in=int(ts[b + r0["fill_idx"]]),
                                 t_out=int(ts[b + r0["exit_idx"]]) + TFMIN[tf] * MIN, dir=sg,
                                 grade=s["grade"], score=s["score"], risk_atr=s["risk"] / s["atr"],
                                 cost_r=cost / s["risk"], r_gross=r0["r"] + cost / s["risk"], r_net=r0["r"],
                                 exit=r0["status"]))
            else:
                skips[("A-lim", tf, 0, r0["status"])] += 1
            for d in DELAYS:
                i0 = int(np.searchsorted(t1, T + d * MIN))
                if i0 >= len(t1) - 1 or t1[i0] - T > 30 * MIN:
                    skips[("A", tf, d, "nodata")] += 1
                    continue
                res = take(A1[sg], i0, sg * s["sl"], sg * s["tp"], maxlen, P1H.min_rr, p.max_risk_atr * s["atr"])
                if isinstance(res, str):
                    skips[("A", tf, d, res)] += 1
                    continue
                rec("A", tf, d, s, sg, i0, res, s["atr"], T)
        del df

    if PARTS == "A":
        df = pd.DataFrame(rows)
        sk = pd.DataFrame([dict(sym=sym, model=k[0], tf=k[1], delay=k[2], why=k[3], n=v) for k, v in skips.items()])
        print(f"{sym}: {len(df)} trades, {time.time() - t0:.0f}s", flush=True)
        return df, sk

    # ---------------- 1H setup, then a lower-timeframe trigger -------------------------------------
    h1 = resample(m1, "1h")
    ts1h = ns(h1.index)
    S = [s for s in detect_setups(h1, P1H) if s["score"] >= P1H.min_score]
    ltf = {}
    for tf in TFS:
        dfl = m1 if tf == "1m" else resample(m1, tf)
        tl = ns(dfl.index)
        arr = {1: tuple(dfl[k].values for k in ("open", "high", "low", "close"))}
        o, h, l, c = arr[1]
        arr[-1] = (-o, -l, -h, -c)
        n = NTRIG[tf]
        brk = {sg: arr[sg][3] > pd.Series(arr[sg][1]).rolling(n).max().shift(1).values for sg in (1, -1)}
        ltf[tf] = (tl, brk)
    maxlen = P1H.max_hold * 60
    for s in S:
        sg = 1 if s["direction"] == "LONG" else -1
        b = s["idx"]
        T = int(ts1h[b]) + 60 * MIN                              # the 1H signal bar has closed
        atr = s["atr"]
        r0 = simulate(h1.iloc[b: b + P1H.fill_window + P1H.max_hold + 4], {**s, "idx": 0}, P1H, cost)
        if r0["status"] in ("pending", "open"):
            continue
        if r0["status"] in ("win", "loss", "timeout"):
            rows.append(dict(sym=sym, model="V0", tf="1h", delay=0, t_sig=T, t_in=int(ts1h[b + r0["fill_idx"]]),
                             t_out=int(ts1h[b + r0["exit_idx"]]) + 60 * MIN, dir=sg,
                             grade=s["grade"], score=s["score"], risk_atr=s["risk"] / atr,
                             cost_r=cost / s["risk"], r_gross=r0["r"] + cost / s["risk"], r_net=r0["r"],
                             exit=r0["status"]))
        else:
            skips[("V0", "1h", 0, r0["status"])] += 1
        o, h, l, c = A1[sg]
        st, tp, e_lim = sg * s["sl"], sg * s["tp"], sg * s["entry"]
        iT0 = int(np.searchsorted(t1, T))
        # the limit order's life: up to fill_window 1H bars after the signal
        iEnd_bar = min(b + P1H.fill_window, len(ts1h) - 1)
        for d in DELAYS:
            # ---- B0: market order right after the close
            i0 = int(np.searchsorted(t1, T + d * MIN))
            if i0 >= len(t1) - 1 or t1[i0] - T > 30 * MIN:
                skips[("B0", "-", d, "nodata")] += 1
            else:
                res = take(A1[sg], i0, st, tp, maxlen)
                if isinstance(res, str):
                    skips[("B0", "-", d, res)] += 1
                else:
                    rec("B0", "-", d, s, sg, i0, res, atr, T)
            for tf in TFS:
                tl, brk = ltf[tf]
                W = WINDOW[tf] * MIN
                # ---- B: first LTF break of structure after the signal
                ks, ke = int(np.searchsorted(tl, T)), int(np.searchsorted(tl, T + W))
                cand = np.flatnonzero(brk[sg][ks:ke])
                if not len(cand):
                    skips[("B", tf, d, "notrig")] += 1
                else:
                    k = ks + int(cand[0])
                    i0 = int(np.searchsorted(t1, tl[k] + (TFMIN[tf] + d) * MIN))
                    if i0 >= len(t1) - 1 or t1[i0] - tl[k] > 30 * MIN:
                        skips[("B", tf, d, "nodata")] += 1
                    elif i0 > iT0 and l[iT0:i0].min() <= st:
                        skips[("B", tf, d, "stopped first")] += 1
                    elif i0 > iT0 and h[iT0:i0].max() >= tp:
                        skips[("B", tf, d, "missed")] += 1
                    else:
                        res = take(A1[sg], i0, st, tp, maxlen)
                        if isinstance(res, str):
                            skips[("B", tf, d, res)] += 1
                        else:
                            rec("B", tf, d, s, sg, i0, res, atr, T)
                # ---- C: pull back into the order block, then the first LTF break of structure
                if b + P1H.fill_window >= len(ts1h) - 1:
                    skips[("C", tf, d, "nodata")] += 1
                    continue
                iEnd = int(np.searchsorted(t1, ts1h[iEnd_bar] + 60 * MIN))
                touch = np.flatnonzero(l[iT0:iEnd] <= e_lim)
                if not len(touch):
                    skips[("C", tf, d, "never pulled back")] += 1
                    continue
                j = iT0 + int(touch[0])
                if j > iT0 and h[iT0:j].max() >= tp:
                    skips[("C", tf, d, "missed before pullback")] += 1
                    continue
                if l[j] <= st:
                    skips[("C", tf, d, "stopped first")] += 1
                    continue
                tl, brk = ltf[tf]
                ks, ke = int(np.searchsorted(tl, t1[j])), int(np.searchsorted(tl, t1[j] + W))
                cand = np.flatnonzero(brk[sg][ks:ke])
                if not len(cand):
                    skips[("C", tf, d, "notrig")] += 1
                    continue
                k = ks + int(cand[0])
                i0 = int(np.searchsorted(t1, tl[k] + (TFMIN[tf] + d) * MIN))
                if i0 >= len(t1) - 1 or t1[i0] - tl[k] > 30 * MIN:
                    skips[("C", tf, d, "nodata")] += 1
                    continue
                if i0 > j and l[j:i0].min() <= st:
                    skips[("C", tf, d, "stopped first")] += 1
                    continue
                if i0 > j and h[j:i0].max() >= tp:
                    skips[("C", tf, d, "missed after pullback")] += 1
                    continue
                res = take(A1[sg], i0, st, tp, maxlen)
                if isinstance(res, str):
                    skips[("C1", tf, d, res)] += 1
                else:
                    rec("C1", tf, d, s, sg, i0, res, atr, T)
                st2 = max(l[j:max(i0, j + 1)].min() - 0.05 * atr, st)
                res = take(A1[sg], i0, st2, tp, maxlen)
                if isinstance(res, str):
                    skips[("C2", tf, d, res)] += 1
                else:
                    rec("C2", tf, d, s, sg, i0, res, atr, T)
    df = pd.DataFrame(rows)
    sk = pd.DataFrame([dict(sym=sym, model=k[0], tf=k[1], delay=k[2], why=k[3], n=v) for k, v in skips.items()])
    print(f"{sym}: {len(df)} trades, {time.time() - t0:.0f}s", flush=True)
    return df, sk


if __name__ == "__main__":
    t0 = time.time()
    with Pool(min(len(SYMS), 4)) as pool:
        out = pool.map(run, SYMS, chunksize=1)
    d = pd.concat([o[0] for o in out])
    d.to_csv(OUT, index=False)
    pd.concat([o[1] for o in out]).to_csv(OUT.replace(".csv", "_skips.csv"), index=False)
    print(f"done {time.time() - t0:.0f}s, {len(d)} rows -> {OUT}")
