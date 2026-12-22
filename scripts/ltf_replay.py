"""Replay of the live lower-chart ENTER NOW rule on past 1-minute data, scan by scan.

    DATA1M=<folder with SYMBOL.pkl 1-minute bars> python scripts/ltf_replay.py [SYMBOLS] [out.csv]
    (get the bars with `python scripts/dl1m.py <folder> <symbols>`; SYMBOLS is comma separated)

It calls the same `ltf_entry.scan / fresh` and the same `market_view` as the alert job, at the same
moments the job runs (3 minutes after every :00 and :30), and every candle it reads has finished by
that moment. For each 1H setup (detect_setups, grade C and up, as the alerts) it walks the 30-minute
scans forward from the signal; the first scan at which the lower-chart rule would have sent ENTER NOW
(trigger fresh, price right now still pays at least 1R from the entry's stop, stop not wider than 4 ATR)
is the alert. One alert per setup, one open trade per market at a time, as live.

You then act on it: the market order fills at the OPEN of the 1-minute bar DELAY minutes after the scan
(Actions run time + Telegram + a person: 5 minutes by default, 3 as a sensitivity run). The trade is
walked on real 1-minute bars, stop first when one bar touches both, ended by its stop or target, or
closed at market after HOLD_HOURS. Costs: the same round-trip spread table (COSTS) as every study here.

Besides the rule itself it records, for the very same entries:
  wide   the same entry with the 1H setup's own (wide) stop instead of the tight lower-chart stop
  mirror the same entry in the OPPOSITE direction with the same stop and target distances (a coin-flip
         control: if the rule had a directional edge, the mirror would lose by the same amount)
Nothing here is tuned: the rule's numbers (N = 10 / 12 / 8, windows, spread share 0.15, freshness 40
minutes) were written down before the first run.
"""
import os
import sys
import time
import warnings

warnings.filterwarnings("ignore")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
import pandas as pd
from multiprocessing import Pool

from smc_scanner.config import COSTS, Params
from smc_scanner.data import resample
from smc_scanner.execnow import market_view
from smc_scanner.ltf_entry import HOLD_HOURS, MAX_COST_R, MIN, Pack, TFS, fresh, scan
from smc_scanner.smc import detect_setups

D = os.environ.get("DATA1M", "data1m")
ALL = ["EURUSD", "GBPUSD", "USDJPY", "USDCHF", "AUDUSD", "USDCAD", "NZDUSD", "XAUUSD", "NAS100"]
SYMS = sys.argv[1].split(",") if len(sys.argv) > 1 and sys.argv[1] != "all" else ALL
OUT = sys.argv[2] if len(sys.argv) > 2 else "ltf_replay.csv"
DELAYS = (5, 3)
P = Params()
BIG = 10 ** 9
SLOT = 30 * MIN
RANGE_HOURS = P.fill_window + 3          # how long after the signal candle closes the scans keep looking


def ns(idx):
    return idx.values.astype("datetime64[ns]").astype("int64")


def walk(S, i0, e, st, tp, maxlen):
    """Market buy (long space) at the open of 1-minute bar i0; returns (status, r_gross, exit index) or None."""
    end = min(len(S["l"]), i0 + maxlen)
    if i0 >= end:
        return None
    ks = np.flatnonzero(S["l"][i0:end] <= st)
    kt = np.flatnonzero(S["h"][i0:end] >= tp)
    ks, kt = int(ks[0]) if ks.size else BIG, int(kt[0]) if kt.size else BIG
    risk = e - st
    if ks < BIG and ks <= kt:
        return "loss", -1.0, i0 + ks
    if kt < BIG:
        return "win", (tp - e) / risk, i0 + kt
    if end - i0 < maxlen:
        return None                                  # ran out of data before it resolved
    return "timeout", (float(S["c"][end - 1]) - e) / risk, end - 1


def run(sym):
    t_start = time.time()
    m1 = pd.read_pickle(f"{D}/{sym}.pkl")
    m1 = m1[~m1.index.duplicated()].sort_index()
    cost = COSTS.get(sym, 0.0)
    h1 = resample(m1, "1h")
    pk = Pack(m1)
    t1 = pk.t1
    setups = [s for s in detect_setups(h1, P) if s["score"] >= P.min_score]
    maxlen = int(HOLD_HOURS * 60)
    rows, busy = [], {d: -1 for d in DELAYS}        # per delay: when the previous replayed trade ended
    n_alert = 0
    for s in sorted(setups, key=lambda x: x["time"]):
        d = 1 if s["direction"] == "LONG" else -1
        t0 = s["time"] + pd.Timedelta(hours=1)
        first = (t0 + pd.Timedelta(minutes=3)).ceil("min")
        while first.minute % 30 != 3:
            first += pd.Timedelta(minutes=1)
        alerted = False
        for k in range(int(RANGE_HOURS * 2)):
            wall = first + pd.Timedelta(minutes=30 * k)
            if wall.value > t1[-1]:
                break
            if wall.value < busy[DELAYS[0]]:
                continue                              # a lower-chart trade is still running in this market: no new alert
            res = scan(s, pk, wall, P, cost)
            if res["status"] in ("dead", "expired"):
                break
            iend = int(np.searchsorted(t1, wall.value - MIN, side="right"))
            S1 = pk.tf["1m"]["side"][d]
            for ent in fresh(res["entries"], wall):
                price = float(S1["c"][iend - 1]) * d
                m = market_view(s["direction"], s["entry"], ent["sl"], ent["tp"], price, s["atr"],
                                P.min_rr, P.max_risk_atr, 0.0, min_risk=cost / MAX_COST_R)
                if not m["ok"]:
                    continue
                alerted = True
                n_alert += 1
                for delay in DELAYS:
                    if wall.value < busy[delay]:
                        continue                      # one lower-chart trade per market at a time
                    i0 = int(np.searchsorted(t1, wall.value + delay * MIN))
                    if i0 >= len(t1) - 1 or t1[i0] - wall.value > 30 * MIN:
                        continue
                    e = float(S1["o"][i0])
                    st, tp, st1h = d * ent["sl"], d * ent["tp"], d * s["sl"]
                    if not (st < e < tp):
                        rows.append(dict(sym=sym, delay=delay, why="price moved away before the order", t_alert=wall.value))
                        continue
                    risk = e - st
                    if (tp - e) / risk < P.min_rr or risk > P.max_risk_atr * s["atr"] or risk < cost / MAX_COST_R:
                        rows.append(dict(sym=sym, delay=delay, why="outside the price band at the fill", t_alert=wall.value))
                        continue
                    w = walk(S1, i0, e, st, tp, maxlen)
                    if w is None:
                        continue
                    busy[delay] = int(t1[w[2]])
                    cr = cost / risk
                    wide = walk(S1, i0, e, st1h, tp, maxlen) if st1h < e else None
                    # mirror: opposite direction, same stop and target distances (short in long space = long on negated bars)
                    Sm = pk.tf["1m"]["side"][-d]
                    em = float(Sm["o"][i0])
                    mir = walk(Sm, i0, em, em - risk, em + (tp - e), maxlen)
                    rows.append(dict(
                        sym=sym, delay=delay, why="traded", t_alert=wall.value, t_trigger=ent["trigger"].value, t_fill=int(t1[i0]),
                        t_exit=int(t1[w[2]]), dir=s["direction"], grade=s["grade"], score=s["score"], tf=ent["tf"],
                        kind=ent["kind"], risk_atr=risk / s["atr"], cost_r=cr, rr_fill=(tp - e) / risk,
                        exit=w[0], r_gross=w[1], r_net=w[1] - cr,
                        r_net_wide=(wide[1] - cost / (e - st1h)) if wide else np.nan,
                        r_net_mirror=(mir[1] - cr) if mir else np.nan))
                break
            if alerted:
                break
    df = pd.DataFrame(rows)
    print(f"{sym}: {len(setups)} setups, {n_alert} alerts, {int((df.get('why') == 'traded').sum()) if len(df) else 0} "
          f"trades (both delays), {time.time() - t_start:.0f}s", flush=True)
    return df


def summarize(df):
    t = df[df["why"] == "traded"].copy()
    if t.empty:
        print("no trades")
        return

    def line(g):
        n = len(g)
        r = g.r_net
        se = r.std(ddof=1) / np.sqrt(n) if n > 1 else float("nan")
        return pd.Series(dict(n=n, win=(g.exit == "win").mean() * 100, mean_R=r.mean(), lo=r.mean() - 1.96 * se,
                              hi=r.mean() + 1.96 * se, wide_R=g.r_net_wide.mean(), mirror_R=g.r_net_mirror.mean(),
                              cost_R=g.cost_r.mean(), rr=g.rr_fill.median()))
    pd.options.display.float_format = "{:.2f}".format
    pd.options.display.width = 200
    for delay in DELAYS:
        d = t[t.delay == delay]
        print(f"\n=== market order {delay} minutes after the scan ===")
        print("all trades:\n", line(d).to_frame().T.to_string(index=False))
        for col in ("tf", "kind", "sym", "grade"):
            print(f"\nby {col}:\n", d.groupby(col).apply(line).to_string())
        d = d.assign(year=pd.to_datetime(d.t_alert).dt.year)
        print("\nby year:\n", d.groupby("year").apply(line).to_string())
        weeks = (d.t_alert.max() - d.t_alert.min()) / (7 * 24 * 3600e9)
        print(f"\nabout {len(d) / weeks:.2f} trades a week across {d.sym.nunique()} markets")


if __name__ == "__main__":
    t0 = time.time()
    with Pool(min(len(SYMS), 4)) as pool:
        out = pool.map(run, SYMS, chunksize=1)
    df = pd.concat(out, ignore_index=True)
    df.to_csv(OUT, index=False)
    summarize(df)
    print(f"\ndone {time.time() - t0:.0f}s -> {OUT}")
