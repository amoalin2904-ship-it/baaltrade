"""Report for scripts/ltf_candidates.py: does any rule lift the win rate to the level that pays after the spread?

    python scripts/ltf_candidates_report.py cand_rows.pkl [--cap 0.15]

Rules, fixed before the first run:
  * one position per market at a time, applied AFTER a filter (a filtered-out signal does not block the next one)
  * "best case" = only signals whose round-trip spread is at most --cap (15%) of the stop
  * win rate needed to break even = (1 + spread in R) / (1 + average winner in R), from the sample itself
  * a candidate counts as a find only if its 95% range is entirely above zero AND it is positive in both
    2020-23 and 2024-26; with this many slices a few lucky ones are expected by chance, so a single
    positive slice is a lead for more data, not an edge
"""
import sys

import numpy as np
import pandas as pd

path = sys.argv[1]
CAP = float(sys.argv[sys.argv.index("--cap") + 1]) if "--cap" in sys.argv else 0.15
TFS = ["1m", "3m", "5m", "10m", "15m"]
SPLIT = pd.Timestamp("2024-01-01", tz="UTC")

d = pd.read_pickle(path)
for c in ("t_in", "t_out", "t_sig"):
    d[c] = pd.to_datetime(d[c], unit="ns", utc=True)
d = d[d.cost_r <= CAP]                                           # the best-case set


def one_at_a_time(g):
    keep, last = [], -2 ** 63
    for t_in, t_out in zip(g.t_in.values.astype("datetime64[ns]").astype("int64"),
                           g.t_out.values.astype("datetime64[ns]").astype("int64")):
        ok = t_in >= last
        keep.append(ok)
        if ok:
            last = t_out
    return g[np.array(keep)]


def thin(x):
    x = x.sort_values("t_in")
    return pd.concat([one_at_a_time(g) for _, g in x.groupby(["sym", "model", "tf"])]) if len(x) else x


def ci(v, reps=400):
    if len(v) < 5:
        return (np.nan, np.nan)
    rng = np.random.default_rng(1)
    m = np.array([rng.choice(v, len(v)).mean() for _ in range(reps)])
    return tuple(np.percentile(m, [2.5, 97.5]))


def need(x):
    w = x["exit"] == "win"
    if w.sum() == 0 or (~w).sum() == 0:
        return np.nan
    W, N = x.loc[w, "r_net"].mean(), x.loc[~w, "r_net"].mean()
    return -N / (W - N)


def stats(x):
    lo, hi = ci(x.r_net.values)
    a, b = x[x.t_in < SPLIT], x[x.t_in >= SPLIT]
    return dict(n=len(x), win=(x["exit"] == "win").mean(), need=need(x), gross=x.r_gross.mean(), net=x.r_net.mean(),
                lo=lo, hi=hi, a=a.r_net.mean() if len(a) > 20 else np.nan, na=len(a),
                b=b.r_net.mean() if len(b) > 20 else np.nan, nb=len(b))


def fmt(s, name):
    if s["n"] < 30:
        return f"| {name} | {s['n']} | - | - | - | - | - | - | - |"
    return (f"| {name} | {s['n']:,} | {s['win']:.0%} | {s['need']:.0%} | {s['gross']:+.2f} | **{s['net']:+.2f}** | "
            f"{s['lo']:+.2f} to {s['hi']:+.2f} | {s['a']:+.2f} ({s['na']:,}) | {s['b']:+.2f} ({s['nb']:,}) |")


HDR = ("| {first} | Trades | Win | Needed | Gross R | Net R | 95% range | 2020-23 | 2024-26 |\n"
       "|---|--:|--:|--:|--:|--:|---|--:|--:|")

# ---------------------------------------------------------------------------- 1. the win-rate dial
print(f"## 1. The win rate is a dial: same entries and stops, only the target distance changes (spread <= {CAP:.0%} of stop)\n")
dial = [("A", "model's own target (nearest liquidity)"), ("fx0.5", "fixed target 0.5R"), ("fx0.75", "fixed target 0.75R"),
        ("fx1", "fixed target 1R"), ("fx1.5", "fixed target 1.5R"), ("fx2", "fixed target 2R"), ("fx3", "fixed target 3R"),
        ("fade", "the mirror trade (stop at the model's target, target at its stop)")]
found = []
for tf in TFS:
    print(f"\n#### {tf} chart\n" + HDR.format(first="Target"))
    for m, name in dial:
        s = stats(thin(d[(d.model == m) & (d.tf == tf)]))
        print(fmt(s, name))
        found.append((f"{m} {tf}", s))

# ---------------------------------------------------------------------------- 2. rules on the model's own trades
print(f"\n\n## 2. Pre-declared rules on the model's own trades (spread <= {CAP:.0%} of stop)\n")
A = d[d.model == "A"]
rules = [
    ("every signal", lambda x: x.t1d > -99),
    ("daily trend agrees", lambda x: x.t1d == 1),
    ("15m trend agrees", lambda x: x.t15 == 1),
    ("daily AND 15m agree (4-timeframe stack)", lambda x: (x.t1d == 1) & (x.t15 == 1)),
    ("volatility above normal (ATR >= 1.25x its 500-bar average)", lambda x: x.atr_rel >= 1.25),
    ("volatility below normal (ATR <= 0.8x)", lambda x: x.atr_rel <= 0.8),
    ("liquidity sweep AND displacement", lambda x: x.swept & x.displaced),
    ("change of character only (CHoCH)", lambda x: x.kind == "CHoCH"),
    ("discount buys / premium sells only", lambda x: x.discount),
    ("kill zone AND grade A or better", lambda x: x.kz & (x.score >= 70)),
    ("grade A+ only", lambda x: x.score >= 85),
]
rule_stats = []
for tf in TFS:
    print(f"\n#### {tf} chart\n" + HDR.format(first="Rule"))
    for name, f in rules:
        x = A[A.tf == tf]
        x = x[f(x)]
        s = stats(thin(x))
        print(fmt(s, name))
        rule_stats.append((f"{name} {tf}", s))

# ---------------------------------------------------------------------------- 3. scorecard
print("\n\n## 3. Scorecard\n")
for label, items in (("fixed targets, mirror trade and the model's own target", found), ("rules on the model's trades", rule_stats)):
    ok = [(k, s) for k, s in items if s["n"] >= 30]
    pos = [k for k, s in ok if s["net"] > 0]
    sure = [k for k, s in ok if s["lo"] > 0]
    both = [k for k, s in ok if s["a"] > 0 and s["b"] > 0 and s["lo"] > 0]
    print(f"- {label}: {len(ok)} slices with 30+ trades; average R after spread above zero in {len(pos)}; "
          f"95% range entirely above zero in {len(sure)}; and positive in both halves as well in {len(both)}")
    if pos:
        print("  - above zero: " + "; ".join(f"{k} ({s['net']:+.2f})" for k, s in ok if s["net"] > 0))
