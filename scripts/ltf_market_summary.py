"""Tables for scripts/ltf_market_study.py.

    python scripts/ltf_market_summary.py rows.csv [--delay 3] [--cap 0.15] [--by sym|grade|year MODEL TF] [--paired]

R is in units of the trade's own risk; "net" has the round-trip spread taken off (cost_r = spread / stop).
"One at a time" keeps a signal only if the previous trade in the same market (same model, timeframe, delay)
has already closed, so overlapping signals do not count twice.  Bootstrap = 95% interval of the mean net R
over 2,000 resamples of those trades.
"""
import sys
import numpy as np
import pandas as pd

path = sys.argv[1]
arg = lambda k, dflt: type(dflt)(sys.argv[sys.argv.index(k) + 1]) if k in sys.argv else dflt   # noqa: E731
DELAY, CAP = arg("--delay", 3), arg("--cap", 0.15)
SPLIT = pd.Timestamp("2025-01-01", tz="UTC")
ORDER = ["V0", "B0", "A-lim", "A", "B", "C1", "C2"]
TFO = {"-": 0, "1h": 0, "1m": 1, "3m": 2, "5m": 3, "10m": 4, "15m": 5}
NAMES = {"V0": "V0  1H limit (today's alerts)", "B0": "B0  1H signal, market at once",
         "A-lim": "A-lim  model on the LTF chart, limit", "A": "A  model on the LTF chart, market",
         "B": "B  1H setup + LTF break, market", "C1": "C1  1H setup, pullback + LTF break",
         "C2": "C2  = C1 with tight stop"}

d = pd.read_csv(path)
for c in ("t_in", "t_out", "t_sig"):
    d[c] = pd.to_datetime(d[c], unit="ns", utc=True)
d["year"] = d.t_in.dt.year
WEEKS = (d.t_in.max() - d.t_in.min()).days / 7


def one_at_a_time(g: pd.DataFrame) -> pd.DataFrame:
    keep, last = [], -2 ** 63
    for t_in, t_out in zip(g.t_in.values.astype("datetime64[ns]").astype("int64"),
                           g.t_out.values.astype("datetime64[ns]").astype("int64")):
        ok = t_in >= last
        keep.append(ok)
        if ok:
            last = t_out
    return g[np.array(keep)]


def thin(x: pd.DataFrame) -> pd.DataFrame:
    x = x.sort_values("t_in")
    return pd.concat([one_at_a_time(g) for _, g in x.groupby(["sym", "model", "tf", "delay"])]) if len(x) else x


def ci(v: np.ndarray, reps: int = 2000) -> tuple:
    if len(v) < 5:
        return (np.nan, np.nan)
    rng = np.random.default_rng(1)
    m = np.array([v[rng.integers(0, len(v), len(v))].mean() for _ in range(reps)]) if len(v) < 4000 else \
        np.array([rng.choice(v, len(v)).mean() for _ in range(300)])
    return tuple(np.percentile(m, [2.5, 97.5]))


def row(x: pd.DataFrame, cap: float | None = None):
    if cap is not None:
        x = x[x.cost_r <= cap]
    n = len(x)
    if not n:
        return None
    lo, hi = ci(x.r_net.values)
    a, b = x[x.t_in < SPLIT], x[x.t_in >= SPLIT]
    return dict(n=n, wk=n / WEEKS, win=(x["exit"] == "win").mean() * 100, cost=x.cost_r.mean(),
                gross=x.r_gross.mean(), net=x.r_net.mean(), med=x.r_net.median(), lo=lo, hi=hi,
                a=a.r_net.mean() if len(a) else np.nan, b=b.r_net.mean() if len(b) else np.nan,
                na=len(a), nb=len(b))


def fmt(v, p=3, plus=True):
    return "  -  " if v is None or v != v else (f"{v:+.{p}f}" if plus else f"{v:.{p}f}")


def table(cap: float | None, delay: int):
    print(f"\n### Delay {delay} min" + (f", only trades whose spread is at most {cap:.0%} of the stop" if cap else
                                         ", every trade, no cost filter") + "  (one position per market at a time)\n")
    print("| Variant | Chart | Trades | /week | Win % | Spread (R) | Gross R | Net R | 95% range | 2020-24 | 2025-26 |")
    print("|---|---|--:|--:|--:|--:|--:|--:|---|--:|--:|")
    for m in ORDER:
        sub = d[(d.model == m) & (d.delay.isin([0, delay]))]
        for tf in sorted(sub.tf.unique(), key=lambda t: TFO[t]):
            x = thin(sub[sub.tf == tf])
            r = row(x, cap)
            if r is None:
                continue
            print(f"| {NAMES[m]} | {tf.replace('-', '1H').replace('1h', '1H')} | {r['n']:,} | {r['wk']:.1f} | {r['win']:.0f} | "
                  f"{r['cost']:.2f} | {fmt(r['gross'])} | **{fmt(r['net'])}** | {fmt(r['lo'], 2)} to {fmt(r['hi'], 2)} | "
                  f"{fmt(r['a'], 2)} ({r['na']:,}) | {fmt(r['b'], 2)} ({r['nb']:,}) |")


if "--by" in sys.argv:
    i = sys.argv.index("--by")
    key, model, tf = sys.argv[i + 1], sys.argv[i + 2], sys.argv[i + 3]
    x = thin(d[(d.model == model) & (d.tf == tf) & (d.delay.isin([0, DELAY]))])
    if CAP < 1 and "--cap" in sys.argv:
        x = x[x.cost_r <= CAP]
    print(f"\n{model} {tf}, delay {DELAY}, by {key}\n")
    for k, g in x.groupby({"sym": "sym", "grade": "grade", "year": "year"}[key]):
        print(f"{str(k):>8}  n={len(g):5d}  win {(g['exit']=='win').mean()*100:3.0f}%  gross {g.r_gross.mean():+.3f}  net {g.r_net.mean():+.3f}")
    sys.exit()

if "--compact" in sys.argv:
    print(f"\nDelay {DELAY} min, one position per market at a time; second net column keeps only trades whose "
          f"spread is at most {CAP:.0%} of the stop\n")
    print("| Variant | Chart | Trades | /week | Win | Gross R | Net R | 95% range | Net R, spread <= "
          f"{CAP:.0%} of stop (trades) |")
    print("|---|---|--:|--:|--:|--:|--:|---|--:|")
    for m in ORDER:
        sub = d[(d.model == m) & (d.delay.isin([0, DELAY]))]
        for tf in sorted(sub.tf.unique(), key=lambda t: TFO[t]):
            x = thin(sub[sub.tf == tf])
            r, rc = row(x), row(x, CAP)
            if r is None:
                continue
            capped = f"{fmt(rc['net'], 2)} ({rc['n']:,})" if rc else "-"
            print(f"| {NAMES[m]} | {tf.replace('-', '1H').replace('1h', '1H')} | {r['n']:,} | {r['wk']:.1f} | {r['win']:.0f}% | "
                  f"{fmt(r['gross'], 2)} | **{fmt(r['net'], 2)}** | {fmt(r['lo'], 2)} to {fmt(r['hi'], 2)} | {capped} |")
    sys.exit()

if "--paired" in sys.argv:
    # Does waiting for a lower-timeframe trigger beat entering at once?  Same 1H setups, same delay.
    b0 = d[(d.model == "B0") & (d.delay == DELAY)].set_index(["sym", "t_sig"])
    print(f"\nB0 (market at once) took {len(b0):,} setups at delay {DELAY} min: net {b0.r_net.mean():+.3f}R\n")
    print("| Variant | Chart | Setups both took | B0 on those | Variant on those | Difference | 95% range | "
          "Setups only B0 took | B0 on those |")
    print("|---|---|--:|--:|--:|--:|---|--:|--:|")
    for m in ("B", "C1", "C2"):
        for tf in ("1m", "3m", "5m", "10m", "15m"):
            x = d[(d.model == m) & (d.tf == tf) & (d.delay == DELAY)].set_index(["sym", "t_sig"])
            both = x.index.intersection(b0.index)
            only = b0.index.difference(x.index)
            if len(both) < 5:
                continue
            diff = (x.loc[both, "r_net"] - b0.loc[both, "r_net"]).values
            lo, hi = ci(diff)
            print(f"| {m} | {tf} | {len(both):,} | {fmt(b0.loc[both, 'r_net'].mean())} | {fmt(x.loc[both, 'r_net'].mean())} | "
                  f"**{fmt(diff.mean())}** | {fmt(lo, 2)} to {fmt(hi, 2)} | {len(only):,} | {fmt(b0.loc[only, 'r_net'].mean())} |")
    sys.exit()

print(f"{len(d):,} trade rows, {d.sym.nunique()} markets, {d.t_in.min():%Y-%m-%d} to {d.t_in.max():%Y-%m-%d} ({WEEKS:.0f} weeks)")
for dl in sorted({DELAY, 1, 5}):
    table(None, dl)
table(CAP, DELAY)
