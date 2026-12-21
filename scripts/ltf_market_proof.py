"""The evidence behind "the lower charts do not work", from scripts/ltf_market_study.py output.

    python scripts/ltf_market_proof.py rows.csv [--delay 3] [--cap 0.15] [--charts out_dir]

Prints: win rate against the win rate needed to break even, expectancy before and after the spread with 95%
bootstrap ranges, how many years / markets / delays lose, and net R as the spread is scaled from free to triple.
Same conventions as ltf_market_summary.py: R is in units of each trade's own risk, one position per market at a
time, "capped" keeps only trades whose spread is at most --cap of the stop (the model's best case).
"""
import os
import sys

import numpy as np
import pandas as pd

path = sys.argv[1]
arg = lambda k, dflt: type(dflt)(sys.argv[sys.argv.index(k) + 1]) if k in sys.argv else dflt   # noqa: E731
DELAY, CAP = arg("--delay", 3), arg("--cap", 0.15)
CHARTS = arg("--charts", "")
TFS = ["1m", "3m", "5m", "10m", "15m"]

d = pd.read_csv(path)
for c in ("t_in", "t_out", "t_sig"):
    d[c] = pd.to_datetime(d[c], unit="ns", utc=True)
d["year"] = d.t_in.dt.year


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
    return pd.concat([one_at_a_time(g) for _, g in x.groupby(["sym", "model", "tf", "delay"])]) if len(x) else x


def ci(v, reps=400):
    if len(v) < 5:
        return (np.nan, np.nan)
    rng = np.random.default_rng(1)
    m = np.array([rng.choice(v, len(v)).mean() for _ in range(reps)])
    return tuple(np.percentile(m, [2.5, 97.5]))


def pm(v):
    return "  -  " if v is None or v != v else f"{v:+.2f}"


def need(x, col):
    """Win rate at which the average trade breaks even, given this sample's winners and non-winners."""
    w = x["exit"] == "win"
    if w.sum() == 0 or (~w).sum() == 0:
        return np.nan
    W, N = x.loc[w, col].mean(), x.loc[~w, col].mean()
    return -N / (W - N)


def get(model, tf, delay=DELAY, capped=False):
    x = thin(d[(d.model == model) & (d.tf == tf) & (d.delay == delay)])
    return x[x.cost_r <= CAP] if capped else x


# ------------------------------------------------------------------ 1. win rates
print(f"## Win rate against the win rate needed to break even (delay {DELAY} min, one position per market at a time)\n")
print("| Variant | Chart | Trades | Win | Stopped out | Timed out | Wins per loss | Needed before spread | Needed after spread |")
print("|---|---|--:|--:|--:|--:|--:|--:|--:|")
fam = [("A-lim", "Model on the lower chart, limit order"), ("A", "Model on the lower chart, market order"),
       ("B", "1H setup + lower-chart break"), ("C1", "1H setup, pullback + lower-chart break"),
       ("C2", "same, tight stop")]
for m, name in fam + [("B0", "1H setup, market at once"), ("V0", "1H setup, limit (today)")]:
    for tf in (TFS if m not in ("B0", "V0") else ["-" if m == "B0" else "1h"]):
        x = get(m, tf, 0 if m in ("A-lim", "V0") else DELAY)
        if not len(x):
            continue
        w, l = (x["exit"] == "win").mean(), (x["exit"] == "loss").mean()
        print(f"| {name} | {tf.replace('-', '1H').replace('1h', '1H')} | {len(x):,} | **{w:.0%}** | {l:.0%} | {1 - w - l:.0%} | "
              f"{w / l if l else float('nan'):.2f} | {need(x, 'r_gross'):.0%} | {need(x, 'r_net'):.0%} |")

# ------------------------------------------------------------------ 2. expectancy before and after the spread
print(f"\n## Average R per trade before and after the spread, model run on the lower chart, market order (delay {DELAY} min)\n")
print("| Chart | Set | Trades | Spread (R) | Before spread | 95% range | After spread | 95% range |")
print("|---|---|--:|--:|--:|---|--:|---|")
for tf in TFS:
    for cap, label in ((False, "every trade"), (True, f"spread <= {CAP:.0%} of stop")):
        x = get("A", tf, capped=cap)
        g0, g1 = ci(x.r_gross.values)
        n0, n1 = ci(x.r_net.values)
        print(f"| {tf} | {label} | {len(x):,} | {x.cost_r.mean():.2f} | {pm(x.r_gross.mean())} | {pm(g0)} to {pm(g1)} | "
              f"**{pm(x.r_net.mean())}** | {pm(n0)} to {pm(n1)} |")

# ------------------------------------------------------------------ 3. consistency
print("\n## How many slices lose after the spread (model on the lower chart, market order, best case = spread capped)\n")
print("| Chart | Years losing (of 7) | Markets losing (of 9) | Delays 1, 3, 5 min losing (of 3) | Net R delay 1 / 3 / 5 |")
print("|---|--:|--:|--:|---|")
for tf in TFS:
    x = get("A", tf, capped=True)
    yr = x.groupby("year").r_net.mean()
    sy = x.groupby("sym").r_net.mean()
    dl = [get("A", tf, k, capped=True).r_net.mean() for k in (1, 3, 5)]
    print(f"| {tf} | {(yr < 0).sum()} of {len(yr)} | {(sy < 0).sum()} of {len(sy)} | {sum(v < 0 for v in dl)} of 3 | "
          f"{pm(dl[0])} / {pm(dl[1])} / {pm(dl[2])} |")

# ------------------------------------------------------------------ 4. spread sensitivity
print(f"\n## Net R per trade as the spread is scaled (1.0x = the cost table; model on the lower chart, spread <= {CAP:.0%} of stop, delay {DELAY})\n")
MULT = (0.0, 0.5, 1.0, 1.5, 2.0, 3.0)
print("| Chart | " + " | ".join(f"{m:g}x" for m in MULT) + " |")
print("|---|" + "--:|" * len(MULT))
sens = {}
for tf in TFS:
    x = get("A", tf, capped=True)
    sens[tf] = [(x.r_gross - m * x.cost_r).mean() for m in MULT]
    print(f"| {tf} | " + " | ".join(pm(v) for v in sens[tf]) + " |")
for m, tf, name in (("B0", "-", "1H setup, market at once (EXECUTE NOW)"), ("V0", "1h", "1H setup, limit (today's alerts)")):
    x = get(m, tf, 0 if m == "V0" else DELAY)
    sens[m] = [(x.r_gross - k * x.cost_r).mean() for k in MULT]
    print(f"| {name} | " + " | ".join(pm(v) for v in sens[m]) + " |")

# ------------------------------------------------------------------ 5. spread against stop
print("\n## Stop size against spread, median EURUSD signal of the model on each chart (cost table: 0.8 pip round trip)\n")
print("| Chart | Median stop (pips) | Spread as share of the stop | Signals where the spread is over 15% of the stop |")
print("|---|--:|--:|--:|")
for tf in TFS:
    a = d[(d.model == "A") & (d.tf == tf) & (d.delay == DELAY)]
    e = a[a.sym == "EURUSD"]
    print(f"| {tf} | {(0.00008 / e.cost_r * 10000).median():.1f} | {a.cost_r.median():.0%} | {(a.cost_r > 0.15).mean():.0%} |")

# ------------------------------------------------------------------ charts (phone-sized PNGs)
if CHARTS:
    import textwrap
    os.makedirs(CHARTS, exist_ok=True)
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D
    SURFACE, INK, INK2, GRID = "#ffffff", "#191919", "#666666", "#ececec"
    BLUE, ORANGE, GREY = "#257de0", "#f47230", "#b4bac2"        # categorical slots 1 and 2 (validated) + a de-emphasis grey
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 11, "axes.edgecolor": GRID, "axes.labelcolor": INK2,
                         "xtick.color": INK2, "ytick.color": INK, "axes.spines.top": False, "axes.spines.right": False,
                         "axes.spines.left": False, "figure.facecolor": SURFACE, "axes.facecolor": SURFACE})

    # ---- figure 1: the win rate the model got against the win rate it needed
    fig = plt.figure(figsize=(5.4, 5.3), dpi=220)
    ax = fig.add_axes([0.21, 0.21, 0.47, 0.55])
    rows = []
    for tf in TFS:
        x = get("A", tf, capped=True)
        rows.append((tf, (x["exit"] == "win").mean() * 100, need(x, "r_gross") * 100, need(x, "r_net") * 100))
    for i, (tf, got, lo, hi) in enumerate(rows):
        y = len(rows) - 1 - i
        ax.plot([lo, hi], [y, y], color=GREY, lw=11, solid_capstyle="round", zorder=2)
        ax.plot([got], [y], marker="o", ms=10, color=BLUE, mec=SURFACE, mew=2, zorder=3)
        ax.text(1.04, y, f"{got:.0f}%", transform=ax.get_yaxis_transform(), ha="left", va="center", fontsize=11.5, color=INK)
        ax.text(1.30, y, f"{hi:.0f}%", transform=ax.get_yaxis_transform(), ha="left", va="center", fontsize=11.5, color=INK)
    ax.text(1.04, len(rows) - 0.35, "got", transform=ax.get_yaxis_transform(), ha="left", va="bottom", fontsize=10, color=INK2)
    ax.text(1.30, len(rows) - 0.35, "needs", transform=ax.get_yaxis_transform(), ha="left", va="bottom", fontsize=10, color=INK2)
    ax.set_yticks(range(len(rows)), [f"{t} chart" for t, *_ in rows][::-1], fontsize=11.5)
    ax.tick_params(axis="y", length=0)
    ax.set_ylim(-0.6, len(rows) - 0.4)
    ax.set_xlim(32, 46)
    ax.set_xticks(range(32, 47, 4), [f"{v}%" for v in range(32, 47, 4)], fontsize=10.5)
    ax.xaxis.grid(True, color=GRID, lw=1)
    ax.set_axisbelow(True)
    ax.set_xlabel("Share of trades that hit the target", fontsize=10.5)
    fig.text(0.04, 0.955, "The win rate is below what it needs", fontsize=14.5, color=INK, weight="bold", ha="left", va="top")
    fig.text(0.04, 0.905, textwrap.fill("Model on a lower chart, market order. Blue dot: win rate it got. Grey bar: win rate "
                                         "needed to break even, before the spread (left end) to after it (right end).", 64),
             fontsize=9.8, color=INK2, ha="left", va="top", linespacing=1.35)
    fig.text(0.04, 0.02, textwrap.fill(f"9 markets, 2020-2026, order {DELAY} min after the signal, one trade at a time, only trades whose "
                                        f"spread is at most {CAP:.0%} of the stop (the model's best case).", 62),
             fontsize=8.6, color=INK2, ha="left", va="bottom")
    fig.savefig(f"{CHARTS}/win_rate_vs_needed.png")
    plt.close(fig)

    # ---- figure 2: average R per trade as the spread is scaled from free to triple
    fig = plt.figure(figsize=(5.4, 5.6), dpi=220)
    ax = fig.add_axes([0.15, 0.22, 0.45, 0.54])
    for tf in TFS:
        ax.plot(MULT, sens[tf], color=GREY, lw=2, solid_capstyle="round", solid_joinstyle="round", zorder=2)
    ax.plot(MULT, sens["V0"], color=ORANGE, lw=2.4, solid_capstyle="round", zorder=3)
    ax.plot(MULT, sens["B0"], color=BLUE, lw=2.4, solid_capstyle="round", zorder=4)
    for key, col in (("V0", ORANGE), ("B0", BLUE)):
        ax.plot([MULT[0]], [sens[key][0]], marker="o", ms=8, color=col, mec=SURFACE, mew=2, zorder=5)
    ax.axhline(0, color=INK2, lw=1.5, dashes=(6, 4), zorder=1)
    ax.set_xlim(0, 3)
    ax.set_ylim(-0.42, 0.14)
    ax.set_xticks([0, 1, 2, 3], ["free", "1x", "2x", "3x"], fontsize=10.5)
    ax.set_yticks([-0.4, -0.3, -0.2, -0.1, 0, 0.1], ["-0.4", "-0.3", "-0.2", "-0.1", "0", "+0.1"], fontsize=10.5)
    ax.yaxis.grid(True, color=GRID, lw=1)
    ax.set_axisbelow(True)
    ax.tick_params(axis="y", length=0)
    ax.set_xlabel("Spread: free, as modelled (1x), double, triple", fontsize=10.5)
    ax.set_ylabel("Average R per trade", fontsize=10.5)
    def tag(y, text, col, dy=0.0):
        ax.plot([3.07, 3.2], [y, y], color=col, lw=2.4, solid_capstyle="round", clip_on=False)
        ax.text(3.27, y + dy, textwrap.fill(text, 19), ha="left", va="center", fontsize=9.8, color=INK, linespacing=1.25)
    tag(sens["B0"][-1], "1H setup, market at once (EXECUTE NOW)", BLUE)
    tag(np.mean([sens[t][-1] for t in TFS]), "Model on a 1, 3, 5, 10 or 15 minute chart (five lines)", GREY, 0.012)
    tag(sens["V0"][-1], "1H setup, limit order (today's alerts)", ORANGE, -0.065)
    ax.text(0.03, 0.012, "break-even", ha="left", va="bottom", fontsize=9.5, color=INK2)
    fig.text(0.04, 0.965, "Even a free spread does not make\nthe lower charts profitable", fontsize=14.5, color=INK,
             weight="bold", ha="left", va="top", linespacing=1.2)
    fig.text(0.04, 0.885, "Average result per trade, in R (1R = what the stop risks).\nAbove the dashed line is profit.",
             fontsize=9.8, color=INK2, ha="left", va="top", linespacing=1.35)
    fig.text(0.04, 0.02, textwrap.fill(f"9 markets, 2020-2026, order {DELAY} min after the signal, one trade at a time. Lower charts: only "
                                        f"trades whose spread is at most {CAP:.0%} of the stop at 1x.", 62),
             fontsize=8.6, color=INK2, ha="left", va="bottom")
    fig.savefig(f"{CHARTS}/net_r_vs_spread.png")
    plt.close(fig)
    print(f"\ncharts written to {CHARTS}")
