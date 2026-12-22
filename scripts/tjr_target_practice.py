"""Target-practice pack: the coded TJR rules' most recent examples on one market, ten per entry type, as chart pages.

    DATA1M=<1-minute bar folder> python scripts/tjr_target_practice.py rules_all.pkl NAS100 out.pdf [per_rung=10]

`rules_all.pkl` is the file written by `python scripts/tjr_rules_study.py all rules_all.pkl`.  His homework (Boot Camp, putting
the pieces together 2 and 3, and the backtesting lesson) is to find ten examples of each entry and look at what price did next.
This builds that set from the rules as coded: the LAST ten per entry type, wins and losses alike (nothing is picked for how it
turned out), 5-minute chart, daily bias in the trade's direction, stop at least 3x the recent 1-minute range, three targets,
spread charged.  Times are printed in UTC and New York time (MT5 on IC Markets shows New York time + 7 hours).

Entry types: 1 sweep + break (market order), 2 + order block retrace, 3 + fair value gap retrace, 4 + either one in the
discount half of the leg (equilibrium).  Only the first target is drawn; the result in R includes all three thirds, and later targets are not drawn.
"""
import os
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.backends.backend_pdf import PdfPages  # noqa: E402

TZ = "America/New_York"
BLUE, ORANGE, INK, MUTED, GRID, GREEN, RED = "#257de0", "#f47230", "#1f2937", "#6b7280", "#e5e7eb", "#1a7f4b", "#c0392b"
RUNGS = [("bos", False, "1  Sweep + break, market order"), ("ob", False, "2  + order block retrace"),
         ("fvg", False, "3  + fair value gap retrace"), ("any", True, "4  + either one, in the discount (equilibrium)")]


def pick(d, sym, per):
    d = d[(d.sym == sym) & (d.tf == "5m") & (d["first"]) & (d.target == "liq3") & (d.risk_noise >= 3) & (d.b_d1)].copy()
    for c in ("t_in", "t_out", "t_sweep", "t_bos", "day"):
        d[c] = pd.to_datetime(d[c], unit="ns", utc=True)
    sets = {}
    for ent, disc, label in RUNGS:
        x = d[d.entry == ent]
        if disc:
            x = x[x.disc_ok]
        x = x.sort_values("t_bos").drop_duplicates("day", keep="first")          # one per day, the earliest completed setup
        sets[label] = x.sort_values("day").tail(per).iloc[::-1]                  # the last N, newest first
    return sets


def candles(ax, b, t0):
    x = (b.index - t0).total_seconds() / 60.0
    up = b.close.values >= b.open.values
    col = np.where(up, GREEN, RED)
    ax.vlines(x, b.low.values, b.high.values, color=col, lw=0.8, zorder=2)
    for xi, o, c, cl in zip(x, b.open.values, b.close.values, col):
        ax.add_patch(plt.Rectangle((xi - 1.7, min(o, c)), 3.4, max(abs(c - o), 1e-9), color=cl, zorder=3))
    return x


def page(pdf, m5, r, title_rung, k):
    sg = int(r.dir)
    et = lambda t: t.tz_convert(TZ).strftime("%H:%M")
    ut = lambda t: t.strftime("%H:%M")
    a = r.t_sweep - pd.Timedelta(minutes=75)
    b_end = min(r.t_out + pd.Timedelta(minutes=45), r.day.tz_convert(TZ).normalize().tz_convert("UTC") + pd.Timedelta(hours=21))
    b = m5.loc[a:b_end]
    fig, ax = plt.subplots(figsize=(8.2, 5.6))
    x = candles(ax, b, r.t_sweep)
    tx = lambda t: (t - r.t_sweep).total_seconds() / 60.0
    # entry window 09:30-11:00 ET
    d_et = r.day.tz_convert(TZ).normalize()
    w0, w1 = (d_et + pd.Timedelta(hours=9, minutes=30)).tz_convert("UTC"), (d_et + pd.Timedelta(hours=11)).tz_convert("UTC")
    ax.axvspan(tx(w0), tx(w1), color="#eef4fc", zorder=0)
    lv = [("sweep extreme", r.ext, "#6b7280", "--"), ("stop", r.st, RED, "-"), ("entry", r.P, BLUE, "-"), ("first target", r.tp1_lv, GREEN, "-"),
          ("equilibrium", r.eq, ORANGE, ":")]
    xr = x.max()
    for name, v, c, ls in lv:
        ax.axhline(v, color=c, lw=1.3, ls=ls, zorder=1)
    ylo, yhi = ax.get_ylim()
    ax.set_ylim(ylo, yhi)
    sep, last = (yhi - ylo) * 0.04, None
    for name, v, c, ls in sorted(lv, key=lambda t: t[1]):             # keep neighbouring labels (stop and sweep extreme) apart
        y = v if last is None else max(v, last + sep)
        ax.text(xr + 1.5, y, f" {name}  {v:,.1f}", color=c, va="center", fontsize=8.5, clip_on=False)
        last = y
    for t, lab in ((r.t_sweep, "sweep"), (r.t_bos, "break")):
        ax.axvline(tx(t), color=MUTED, lw=0.9, ls=(0, (2, 3)), zorder=1)
        ax.text(tx(t), yhi, lab, rotation=90, va="top", ha="right", fontsize=8.5, color=MUTED)
    ax.plot([tx(r.t_in)], [r.P], marker="^" if sg == 1 else "v", color=BLUE, ms=10, zorder=5, mec="white")
    ax.set_xlim(x.min() - 2, x.max() + 2)
    half = (x.max() - x.min()) / 60 <= 4.5                      # half-hourly ticks on short windows, hourly on long ones
    ticks = [t for t in b.index if t.tz_convert(TZ).minute == 0 or (half and t.tz_convert(TZ).minute == 30)]
    ax.set_xticks([tx(t) for t in ticks])
    ax.set_xticklabels([et(t) for t in ticks], fontsize=8.5, color=INK)
    ax.set_xlabel("New York time (shaded = 09:30 to 11:00 entry window)", color=MUTED, fontsize=9)
    ax.tick_params(colors=INK, labelsize=8.5)
    ax.grid(axis="y", color=GRID, lw=0.6)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(GRID)
    res = f"{r.r_net:+.2f}R"
    why = {"win": "first target reached before the stop", "loss": "stopped out before the first target",
           "timeout": "neither reached, closed at 16:00 ET"}.get(r.exit, r.exit)
    side = "BUY" if sg == 1 else "SELL"
    fig.suptitle(f"{r.sym}  {r.day.tz_convert(TZ):%a %d %b %Y}  {side}   {res}", x=0.015, y=0.985, ha="left",
                 fontsize=12.5, color=INK, fontweight="bold")
    fig.text(0.015, 0.925, f"{why.capitalize()}.  Entry type {title_rung}.  Sweep type: "
             f"{dict(htf='15m swing', swing='5m swing', ovn='overnight range')[r.pool]}.  Daily bias {'up' if sg == 1 else 'down'}.",
             fontsize=9, color=MUTED)
    stop_pts = abs(r.P - r.st)
    fig.text(0.015, 0.025, f"UTC: sweep {ut(r.t_sweep)}, break {ut(r.t_bos)}, filled {ut(r.t_in)}, out {ut(r.t_out)}   |   NY: sweep {et(r.t_sweep)}, "
             f"break {et(r.t_bos)}, filled {et(r.t_in)}.   Stop {stop_pts:,.1f} pts; first target {abs(r.tp1_lv - r.P) / stop_pts:.1f}R away; "
             f"cost {r.cost_r:.3f}R.   #{k}", fontsize=8, color=MUTED)
    fig.subplots_adjust(left=0.075, right=0.80, top=0.89, bottom=0.12)
    pdf.savefig(fig)
    plt.close(fig)


def cover(pdf, sets, sym):
    fig = plt.figure(figsize=(8.2, 5.6))
    fig.text(0.04, 0.93, f"{sym}: target practice, ten examples of each entry", fontsize=16, fontweight="bold", color=INK, va="top")
    lines = [
        "His homework: find ten of each, look at what price did next, until it is robotic.",
        "These are the LAST ten of each entry type the coded rules found (up to 13 Nov 2026), wins and losses alike.",
        "5-minute chart, daily bias in the trade's direction, stop at least 3x the recent 1-minute range, three targets,",
        "spread charged. Find the same candles on your MT5 chart: New York time + 7 hours = server time.",
        "A sweep time of exactly 08:00 ET means price was already beyond the level when the daily scan started.",
        "",
        "What the pages show: the swept low (grey dashed), the break (dotted line), the entry, the stop, the first",
        "target and the leg's midpoint (equilibrium, orange). Ask of each page: where was the liquidity, which",
        "candle closed beyond the swing, where was the order block or gap, and would you have taken it?",
        "",
        "Results of these 40 (R after spread; ten per line is a tiny sample: read nothing into it, either way):",
    ]
    for i, t in enumerate(lines):
        fig.text(0.04, 0.84 - i * 0.045, t, fontsize=9.6, color=INK, va="top")
    y = 0.84 - len(lines) * 0.045 - 0.01
    for label, x in sets.items():
        if len(x):
            fig.text(0.06, y, f"{label}:  {len(x)} trades, average {x.r_net.mean():+.2f}R, first target first {100 * x.tp1.mean():.0f}%, "
                     f"stopped first {100 * (x.exit == 'loss').mean():.0f}%", fontsize=9.6, color=INK, va="top")
            y -= 0.045
    fig.text(0.04, 0.045, "Backtests showed no proven edge; this is a demo-account experiment, not advice.", fontsize=9, color=MUTED)
    pdf.savefig(fig)
    plt.close(fig)


def main():
    path, sym, out = sys.argv[1], sys.argv[2], sys.argv[3]
    per = int(sys.argv[4]) if len(sys.argv) > 4 else 10
    d, _ = pd.read_pickle(path)
    sets = pick(d, sym, per)
    m = pd.read_pickle(f"{os.environ['DATA1M']}/{sym}.pkl")
    m = m[~m.index.duplicated()].sort_index()
    m5 = m.resample("5min").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    with PdfPages(out) as pdf:
        cover(pdf, sets, sym)
        n = 0
        for label, x in sets.items():
            for k, r in enumerate(x.itertuples(), 1):
                page(pdf, m5, r, label, f"{label[0]}.{k}")
                n += 1
    print(f"{n} example pages -> {out}")
    for label, x in sets.items():
        print(f"  {label}: {len(x)}  newest {x.day.max():%Y-%m-%d}  oldest {x.day.min():%Y-%m-%d}  avg {x.r_net.mean():+.2f}R  tp1 {100 * x.tp1.mean():.0f}%")


if __name__ == "__main__":
    main()
