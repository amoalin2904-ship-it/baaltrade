"""Read-only study: a different strategy for the lower charts - the London-open sweep of the Asian range.

    DATA1M=<folder with SYMBOL.pkl 1-minute bars> python scripts/ltf_london_sweep.py [SYMBOLS|all] out.pkl

The idea (the "Judas swing" of the smart-money playbook): price spends the Asian session in a range, the
London open pokes through one side to take the stops resting there, closes back inside, and then travels
across the range.  Rules, written down BEFORE the first run and not tuned afterwards:

 range    high and low of the 00:00-07:00 UTC one-minute bars of the day (needs 300+ bars)
 sweep    first bar on the trigger chart, 07:00-10:00 UTC, whose high is above the range high (-> SHORT) or
          whose low is below the range low (-> LONG); a bar that breaks both sides skips the day
 trigger  the first bar, from the sweep bar on and starting before 10:30 UTC, that CLOSES back inside the range
          (trigger chart = 1, 5 or 15 minutes)
 entry    market order 3 minutes after the trigger bar closes (a person reading a message cannot act sooner)
 stop     the sweep extreme (highest high / lowest low from the sweep bar to the trigger bar) +/- 0.1 ATR(1H)
 target   "full" = the far end of the range, "half" = the middle of the range
 filters  skip if reward < 1R from the entry, or the stop is < 0.3 or > 4 ATR(1H) away (the model's own limits)
 exit     stop first when one bar touches both; still open at 12:00 UTC -> closed at that bar's close
 costs    the COSTS table (round-trip spread), one trade per market per day

Six variants (3 trigger charts x 2 targets).  All of them are reported, good or bad.
"""
import os, sys, time, warnings
warnings.filterwarnings("ignore")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np, pandas as pd
from multiprocessing import Pool
from smc_scanner.config import COSTS
from smc_scanner.data import resample
from smc_scanner.smc import atr

D = os.environ.get("DATA1M", "data1m")
ALL = ["EURUSD", "GBPUSD", "USDJPY", "USDCHF", "AUDUSD", "USDCAD", "NZDUSD", "XAUUSD", "NAS100"]
SYMS = sys.argv[1].split(",") if len(sys.argv) > 1 and sys.argv[1] != "all" else ALL
OUT = sys.argv[2] if len(sys.argv) > 2 else "sweep_rows.pkl"
TRIG = {"1m": 1, "5m": 5, "15m": 15}
TARGETS = ("full", "half")
DELAY = 3
MIN = 60_000_000_000
HOUR = 60 * MIN
DAY = 24 * HOUR
BIG = 10 ** 9


def ns(idx):
    return idx.values.astype("datetime64[ns]").astype("int64")


def first(mask):
    k = np.flatnonzero(mask)
    return int(k[0]) if len(k) else BIG


def run(sym):
    t0 = time.time()
    m1 = pd.read_pickle(f"{D}/{sym}.pkl")
    m1 = m1[~m1.index.duplicated()].sort_index()
    cost = COSTS.get(sym, 0.0)
    t1 = ns(m1.index)
    o1, h1_, l1_, c1 = (m1[k].values for k in ("open", "high", "low", "close"))
    A1 = {1: (o1, h1_, l1_, c1), -1: (-o1, -l1_, -h1_, -c1)}
    hr = resample(m1, "1h")
    a_hr = atr(hr, 14)
    hr_close = ns(hr.index) + HOUR
    bars = {}
    for name, mins in TRIG.items():
        b = m1 if mins == 1 else resample(m1, name)
        bars[name] = (ns(b.index), b.open.values, b.high.values, b.low.values, b.close.values)
    rows = []
    for d0 in range(int(t1[0] // DAY) * DAY, int(t1[-1] // DAY + 1) * DAY, DAY):
        ia0, ia1 = np.searchsorted(t1, [d0, d0 + 7 * HOUR])
        if ia1 - ia0 < 300:
            continue
        AH, AL = h1_[ia0:ia1].max(), l1_[ia0:ia1].min()
        j = int(np.searchsorted(hr_close, d0 + 7 * HOUR, side="right")) - 1
        if j < 20 or not np.isfinite(a_hr[j]):
            continue
        atr_ = a_hr[j]
        end = int(np.searchsorted(t1, d0 + 12 * HOUR))
        for name, mins in TRIG.items():
            ts, bo, bh, bl, bc = bars[name]
            k0, k1 = np.searchsorted(ts, [d0 + 7 * HOUR, d0 + 10 * HOUR])
            k2 = int(np.searchsorted(ts, d0 + 10 * HOUR + 30 * MIN))
            up, dn = bh[k0:k1] > AH, bl[k0:k1] < AL
            ks = first(up | dn)
            if ks == BIG:
                continue
            ks += k0
            if up[ks - k0] and dn[ks - k0]:
                continue
            sg = -1 if up[ks - k0] else 1                       # upside sweep -> SHORT, downside sweep -> LONG
            inside = (bc[ks:k2] < AH) & (bc[ks:k2] > AL)
            kt = first(inside)
            if kt == BIG:
                continue
            kt += ks
            ext = bh[ks:kt + 1].max() if sg == -1 else bl[ks:kt + 1].min()
            T = int(ts[kt]) + mins * MIN                         # the trigger bar has closed
            i0 = int(np.searchsorted(t1, T + DELAY * MIN))
            if i0 >= end - 30 or t1[i0] - T > 30 * MIN:
                continue
            o, h, l, c = A1[sg]
            e = o[i0]
            st = sg * ext - 0.1 * atr_                           # in "long space" the stop is below the entry
            far = AH if sg == 1 else -AL                         # far end of the range (a short is walked mirrored, so -low)
            mid = sg * (AH + AL) / 2
            risk = e - st
            if not (0.3 * atr_ <= risk <= 4.0 * atr_):
                continue
            lw, hw, cw = l[i0:end], h[i0:end], c[i0:end]
            for tg in TARGETS:
                tp = far if tg == "full" else mid
                if not (st < e < tp) or (tp - e) < 1.0 * risk:
                    continue
                ks_, kt_ = first(lw <= st), first(hw >= tp)
                if ks_ < BIG and ks_ <= kt_:
                    status, r, k = "loss", -1.0, ks_
                elif kt_ < BIG:
                    status, r, k = "win", (tp - e) / risk, kt_
                else:
                    status, r, k = "timeout", (cw[-1] - e) / risk, len(cw) - 1
                rows.append(dict(sym=sym, tf=name, target=tg, day=d0, dir=sg, t_in=int(t1[i0]), t_out=int(t1[i0 + k]),
                                 risk_atr=risk / atr_, width_atr=(AH - AL) / atr_, cost_r=cost / risk,
                                 rr=(tp - e) / risk, r_gross=r, r_net=r - cost / risk, exit=status))
    out = pd.DataFrame(rows)
    print(f"{sym}: {len(out)} rows, {time.time() - t0:.0f}s", flush=True)
    return out


def report(path):
    d = pd.read_pickle(path)
    for c in ("t_in", "t_out"):
        d[c] = pd.to_datetime(d[c], unit="ns", utc=True)
    split = pd.Timestamp("2024-01-01", tz="UTC")
    rng = np.random.default_rng(1)

    def ci(v):
        m = np.array([rng.choice(v, len(v)).mean() for _ in range(400)])
        return np.percentile(m, [2.5, 97.5])

    def need(x):
        w = x["exit"] == "win"
        W, N = x.loc[w, "r_net"].mean(), x.loc[~w, "r_net"].mean()
        return -N / (W - N)

    print("| Trigger chart | Target | Set | Trades | Win | Needed | Gross R | Net R | 95% range | 2020-23 | 2024-26 | Spread (R) |")
    print("|---|---|---|--:|--:|--:|--:|--:|---|--:|--:|--:|")
    for (tf, tg), g in d.groupby(["tf", "target"], sort=False):
        for label, x in (("every trade", g), ("spread <= 15% of stop", g[g.cost_r <= 0.15])):
            lo, hi = ci(x.r_net.values)
            a, b = x[x.t_in < split], x[x.t_in >= split]
            print(f"| {tf} | {tg} | {label} | {len(x):,} | {(x['exit'] == 'win').mean():.0%} | {need(x):.0%} | {x.r_gross.mean():+.2f} | "
                  f"**{x.r_net.mean():+.2f}** | {lo:+.2f} to {hi:+.2f} | {a.r_net.mean():+.2f} ({len(a):,}) | "
                  f"{b.r_net.mean():+.2f} ({len(b):,}) | {x.cost_r.mean():.2f} |")
    print("\nBy market, 5m trigger, full target (every trade):")
    g = d[(d.tf == "5m") & (d.target == "full")]
    print(g.groupby("sym").agg(trades=("r_net", "size"), win=("exit", lambda s: (s == "win").mean()),
                               gross=("r_gross", "mean"), net=("r_net", "mean")).round(3).to_string())
    print("\nBy year, 5m trigger, full target (every trade): " +
          ", ".join(f"{y} {v:+.2f}" for y, v in g.groupby(g.t_in.dt.year).r_net.mean().items()))


if __name__ == "__main__":
    if sys.argv[1] == "report":
        report(sys.argv[2])
        sys.exit()
    t0 = time.time()
    with Pool(min(len(SYMS), 4)) as pool:
        parts = pool.map(run, SYMS, chunksize=1)
    d = pd.concat(parts, ignore_index=True)
    d.to_pickle(OUT)
    print(f"done {time.time() - t0:.0f}s, {len(d)} rows -> {OUT}")
