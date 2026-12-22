"""Read-only study: a "TJR-style" New York-open model, REBUILT FROM THE LESSON TITLES AND PUBLIC WRITE-UPS.

    DATA1M=<folder with SYMBOL.pkl 1-minute bars> python scripts/tjr_style_study.py [SYMBOLS|all] out.pkl
    python scripts/tjr_style_study.py report out.pkl

NOT checked against the videos: YouTube shows this server a bot wall, so the rules below are a reconstruction of the
sequence the Boot Camp lessons are named after (liquidity -> break of structure -> fair value gap -> daily bias ->
stop / target), not a transcript of what is taught.  Every rule was written down BEFORE the first run.  All variants
are reported, good or bad.

SUPERSEDED by scripts/tjr_rules_study.py, which codes ten of the lessons themselves.  One fix was made after the first
run, found with the coin-flip control built for that script: a limit order is skipped when the market is already at or
through its price when it goes live (it had been "filled" at a price that no longer existed).

 pool      "ovn": high / low of 17:00 ET the day before -> 08:00 ET (Asia + London).  "pd": the previous day's high / low
           (17:00 ET to 17:00 ET), used only if the overnight session has not already taken it.
 sweep     first bar on the trigger chart (1 or 5 minutes), 08:00-11:00 ET, that trades beyond the pool: high above ->
           SHORT, low below -> LONG.  A bar that does both skips the day.
 shift     after the sweep, the first bar (up to 11:30 ET) that CLOSES beyond the last swing point before the sweep
           extreme (3-bar fractal, known 3 bars later, not older than 3 hours when the sweep starts).
 gap       the newest fair value gap (three bars, size >= 0.10 ATR of the trigger chart) in the leg from the sweep
           extreme to the shift bar.  No gap = no trade ("the gap must be respected").
 entry     limit order, live 3 minutes after the shift bar closes (a person cannot be faster), at the near edge of the
           gap ("edge") or its middle ("mid"); lives 60 minutes (never past 12:30 ET); cancelled if the target trades first.
 stop      "swing": the sweep extreme +/- 0.1 ATR(1H);  "fvg": the far edge of the gap +/- 0.1 ATR(1H).
 target    "2R", "3R", or "liq" = the opposite end of the pool (needs >= 1R).
 bias      "none", "h4" = the 4H structure trend (last closed 4H bar) must agree with the trade, "disc" = the entry sits in the
           discount half (buys) or premium half (sells) of the leg from the sweep extreme to its top (the Equilibrium
           lessons), or both ("h4+disc").
 filters   stop distance 0.3 - 4 ATR(1H) (the model's own limits).
 exit      stop first when one minute touches both; the fill minute can only stop out; still open at 16:00 ET -> closed
           at that minute's close.
 costs     the COSTS table (round-trip spread), one setup per market, pool and chart per day.
 headline  named before the first run: pool ovn, 5m chart, edge entry, swing stop, 2R target, bias h4.
"""
import os, sys, time, warnings
warnings.filterwarnings("ignore")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np, pandas as pd
from numpy.lib.stride_tricks import sliding_window_view
from multiprocessing import Pool
from smc_scanner.config import COSTS
from smc_scanner.data import resample
from smc_scanner.smc import atr, market_structure

D = os.environ.get("DATA1M", "data1m")
ALL = ["EURUSD", "GBPUSD", "USDJPY", "USDCHF", "AUDUSD", "USDCAD", "NZDUSD", "XAUUSD", "NAS100"]
SYMS = sys.argv[1].split(",") if len(sys.argv) > 1 and sys.argv[1] != "all" else ALL
OUT = sys.argv[2] if len(sys.argv) > 2 else "tjr_rows.pkl"
TZ = "America/New_York"
TRIG = {"1m": 1, "5m": 5}
ENTRIES, STOPS, TARGETS = ("edge", "mid"), ("swing", "fvg"), ("2R", "3R", "liq")
MIN = 60_000_000_000
HOUR = 60 * MIN
BIG = 10 ** 9
DELAY = int(os.environ.get("TJR_DELAY", 3))   # minutes from the shift bar closing to the order being live
FILL_MIN = 60      # minutes the limit order lives
SW = int(os.environ.get("TJR_SW", 3))         # fractal length (same as the 1H model)
LOOK_MIN = 180     # the swing that must break is at most this old when the sweep starts
FVG_ATR = 0.10
BUF = 0.10
MIN_RISK, MAX_RISK = 0.3, 4.0
HEADLINE = ("ovn", "5m", "edge", "swing", "2R", "h4")


def ns(idx):
    return idx.values.astype("datetime64[ns]").astype("int64")


def first(mask):
    k = np.flatnonzero(mask)
    return int(k[0]) if len(k) else BIG


def pivots(h, l, n=SW):
    """Same fractal rule as smc.find_swings, vectorised: flags at the pivot bar (known n bars later)."""
    N = len(h)
    sh, sl = np.zeros(N, bool), np.zeros(N, bool)
    W = sliding_window_view(h, 2 * n + 1)
    sh[n:N - n] = (W[:, n] >= W[:, n + 1:].max(axis=1)) & (W[:, n] > W[:, :n].max(axis=1))
    W = sliding_window_view(l, 2 * n + 1)
    sl[n:N - n] = (W[:, n] <= W[:, n + 1:].min(axis=1)) & (W[:, n] < W[:, :n].min(axis=1))
    return sh, sl


def local_ns(days, hh, mm, shift=0):
    """UTC ns of hh:mm New York time on each date (+ shift calendar days); NaT -> negative number."""
    loc = (days + pd.Timedelta(days=shift) + pd.Timedelta(hours=hh, minutes=mm)).tz_localize(TZ, ambiguous="NaT", nonexistent="NaT")
    return loc.tz_convert("UTC").values.astype("datetime64[ns]").astype("int64")


def walk(h1, l1, c1, P, st, tp, risk, i_o, fe, end):
    """Limit order at P live from minute i_o to fe, then the trade until minute `end`.  None = no trade."""
    kf = first(l1[i_o:fe] <= P)
    if kf == BIG:
        return None
    if first(h1[i_o:fe] >= tp) <= kf:                     # target first (or the same minute): order cancelled / ambiguous
        return None
    i_f = i_o + kf
    if i_f >= end - 1:
        return None
    k_stop = first(l1[i_f:end] <= st)                      # the fill minute can stop out ...
    k_tp = first(h1[i_f + 1:end] >= tp)                    # ... but cannot reach the target
    k_tp = k_tp + 1 if k_tp != BIG else BIG
    if k_stop < BIG and k_stop <= k_tp:
        return "loss", -1.0, i_f, k_stop
    if k_tp < BIG:
        return "win", (tp - P) / risk, i_f, k_tp
    return "timeout", (c1[end - 1] - P) / risk, i_f, end - 1 - i_f


def run(sym):
    t0 = time.time()
    m1 = pd.read_pickle(f"{D}/{sym}.pkl")
    m1 = m1[~m1.index.duplicated()].sort_index()
    cost = COSTS.get(sym, 0.0)
    t1 = ns(m1.index)
    o1, h1_, l1_, c1_ = (m1[k].values for k in ("open", "high", "low", "close"))
    A1 = {1: (o1, h1_, l1_, c1_), -1: (-o1, -l1_, -h1_, -c1_)}
    hr = resample(m1, "1h")
    a_hr = atr(hr, 14)
    hr_close = ns(hr.index) + HOUR
    h4 = resample(m1, "4h")
    tr4 = market_structure(h4, 3).trend
    h4_close = ns(h4.index) + 4 * HOUR
    B = {}
    for name, mins in TRIG.items():
        b = m1 if mins == 1 else resample(m1, name)
        bo, bh, bl, bc = (b[k].values for k in ("open", "high", "low", "close"))
        sh, sl = pivots(bh, bl)
        B[name] = dict(ts=ns(b.index), a=atr(b, 14), mins=mins,
                       M={1: (bo, bh, bl, bc), -1: (-bo, -bl, -bh, -bc)},
                       ph={1: np.flatnonzero(sh), -1: np.flatnonzero(sl)})   # swing highs in "long space"
    d0 = pd.Timestamp(t1[0], tz="UTC").tz_convert(TZ).normalize().tz_localize(None)
    d1 = pd.Timestamp(t1[-1], tz="UTC").tz_convert(TZ).normalize().tz_localize(None)
    days = pd.date_range(d0, d1, freq="D")
    days = days[days.dayofweek < 5]
    T17p, T17c = local_ns(days, 17, 0, -1), local_ns(days, 17, 0)
    T08, T11, T1130, T1230, T16 = (local_ns(days, *x) for x in ((8, 0), (11, 0), (11, 30), (12, 30), (16, 0)))
    rows, fun = [], {}
    for i in range(1, len(days)):
        if min(T17p[i], T17c[i - 1], T08[i], T11[i], T1130[i], T1230[i], T16[i]) < 0:
            continue
        ia0, ia1 = np.searchsorted(t1, [T17p[i], T08[i]])
        if ia1 - ia0 < 300:
            continue
        pools = {"ovn": (h1_[ia0:ia1].max(), l1_[ia0:ia1].min())}
        ip0, ip1 = np.searchsorted(t1, [T17p[i - 1], T17c[i - 1]])
        if ip1 - ip0 >= 600:
            PH, PL = h1_[ip0:ip1].max(), l1_[ip0:ip1].min()
            if pools["ovn"][0] <= PH and pools["ovn"][1] >= PL:
                pools["pd"] = (PH, PL)
        end = int(np.searchsorted(t1, T16[i]))
        for pool, (H0, L0) in pools.items():
            for name, bt in B.items():
                key = (pool, name)
                f = fun.setdefault(key, dict(days=0, sweep=0, shift=0, gap=0))
                f["days"] += 1
                ts, a_tf, mins = bt["ts"], bt["a"], bt["mins"]
                k0, k1, kmss = np.searchsorted(ts, [T08[i], T11[i], T1130[i]])
                up, dn = bt["M"][1][1][k0:k1] > H0, bt["M"][1][2][k0:k1] < L0
                ks = first(up | dn)
                if ks == BIG:
                    continue
                if up[ks] and dn[ks]:
                    continue
                ks += k0
                f["sweep"] += 1
                sg = 1 if dn[ks - k0] else -1                  # a swept low is bought, a swept high is sold
                o, h, l, c = bt["M"][sg]
                far = H0 if sg == 1 else -L0                   # opposite end of the pool, in long space
                piv = bt["ph"][sg]
                look = LOOK_MIN // mins
                ext_i, ext_v, kb = ks, l[ks], BIG
                for t in range(ks, kmss):
                    if l[t] < ext_v:
                        ext_i, ext_v = t, l[t]
                    if t == ext_i:
                        continue
                    n_ = int(np.searchsorted(piv, min(ext_i - 1, t - SW), side="right"))
                    if n_ == 0:
                        continue
                    p = piv[n_ - 1]
                    if p >= ks - look and c[t] > h[p]:
                        kb = t
                        break
                if kb == BIG:
                    continue
                f["shift"] += 1
                j = -1
                for jj in range(kb, ext_i + 1, -1):
                    gsz = l[jj] - h[jj - 2]
                    if gsz > 0 and gsz >= FVG_ATR * a_tf[jj]:
                        j = jj
                        break
                if j < 0:
                    continue
                f["gap"] += 1
                g_top, g_bot = l[j], h[j - 2]
                T_close = int(ts[kb]) + mins * MIN
                T_order = T_close + DELAY * MIN
                jh = int(np.searchsorted(hr_close, T_order, side="right")) - 1
                if jh < 20 or not np.isfinite(a_hr[jh]):
                    continue
                a1h = a_hr[jh]
                jb = int(np.searchsorted(h4_close, T_close, side="right")) - 1
                h4_ok = bool(jb >= 0 and tr4[jb] == sg)
                i_o = int(np.searchsorted(t1, T_order))
                fe = int(np.searchsorted(t1, min(T_order + FILL_MIN * MIN, T1230[i])))
                if i_o >= fe or i_o >= end - 30 or t1[i_o] - T_order > 30 * MIN:
                    continue
                oo, hh, ll, cc = A1[sg]
                eq = (ext_v + h[ext_i:kb + 1].max()) / 2          # middle of the leg from the sweep extreme to its top
                for en in ENTRIES:
                    P = g_top if en == "edge" else (g_top + g_bot) / 2
                    for sp in STOPS:
                        st = ext_v - BUF * a1h if sp == "swing" else g_bot - BUF * a1h
                        risk = P - st
                        if not (MIN_RISK * a1h <= risk <= MAX_RISK * a1h) or oo[i_o] <= P:     # market already at or through the limit: cannot rest
                            continue
                        for tg in TARGETS:
                            tp = far if tg == "liq" else P + (2.0 if tg == "2R" else 3.0) * risk
                            if tp - P < 1.0 * risk:
                                continue
                            res = walk(hh, ll, cc, P, st, tp, risk, i_o, fe, end)
                            if res is None:
                                continue
                            status, r, i_f, k = res
                            rows.append(dict(sym=sym, pool=pool, tf=name, entry=en, stop=sp, target=tg, day=int(T08[i]),
                                             dir=sg, t_in=int(t1[i_f]), t_out=int(t1[i_f + k]), h4_ok=h4_ok, disc_ok=bool(P <= eq),
                                             risk_atr=risk / a1h, cost_r=cost / risk, rr=(tp - P) / risk,
                                             r_gross=r, r_net=r - cost / risk, exit=status,
                                             t_sweep=int(ts[ks]), t_shift=int(ts[kb]), ext=sg * ext_v, g_top=sg * g_top,
                                             g_bot=sg * g_bot, P=sg * P, st=sg * st, tp=sg * tp, pool_hi=H0, pool_lo=L0))
    out = pd.DataFrame(rows)
    fun = pd.DataFrame([dict(sym=sym, pool=k[0], tf=k[1], **v) for k, v in fun.items()])
    print(f"{sym}: {len(out)} rows, {time.time() - t0:.0f}s", flush=True)
    return out, fun


def summarise(d, split, rng):
    def ci(v):
        m = np.array([rng.choice(v, len(v)).mean() for _ in range(300)])
        return np.percentile(m, [2.5, 97.5])

    def need(x):
        w = x["exit"] == "win"
        if w.all() or not w.any():
            return np.nan
        W, N = x.loc[w, "r_net"].mean(), x.loc[~w, "r_net"].mean()
        return -N / (W - N)

    lo, hi = ci(d.r_net.values)
    a, b = d[d.t_in < split], d[d.t_in >= split]
    return dict(n=len(d), win=(d["exit"] == "win").mean(), need=need(d), gross=d.r_gross.mean(), net=d.r_net.mean(),
                lo=lo, hi=hi, a=a.r_net.mean() if len(a) else np.nan, na=len(a),
                b=b.r_net.mean() if len(b) else np.nan, nb=len(b), cost=d.cost_r.mean())


def report(path, min_n=100):
    d, fun = pd.read_pickle(path)
    for c in ("t_in", "t_out"):
        d[c] = pd.to_datetime(d[c], unit="ns", utc=True)
    split = pd.Timestamp("2024-01-01", tz="UTC")
    rng = np.random.default_rng(1)
    print("Funnel (market-days): swept the pool -> shifted structure -> found a gap")
    print(fun.groupby(["pool", "tf"])[["days", "sweep", "shift", "gap"]].sum().to_string())
    res = []
    for bias in ("none", "h4", "disc", "h4+disc"):
        x = {"none": d, "h4": d[d.h4_ok], "disc": d[d.disc_ok], "h4+disc": d[d.h4_ok & d.disc_ok]}[bias]
        for (pool, tf, en, sp, tg), g in x.groupby(["pool", "tf", "entry", "stop", "target"], sort=False):
            for label, sub in (("every", g), ("best", g[g.cost_r <= 0.15])):
                if len(sub) >= min_n:
                    res.append(dict(pool=pool, tf=tf, entry=en, stop=sp, target=tg, bias=bias, set=label, **summarise(sub, split, rng)))
    r = pd.DataFrame(res)
    r.to_pickle(path.replace(".pkl", "_summary.pkl"))
    for label in ("every", "best"):
        s = r[r.set == label]
        print(f"\n[{label} trade] {len(s)} variants with >= {min_n} trades: net above zero {int((s.net > 0).sum())}, "
              f"95% range above zero {int((s.lo > 0).sum())}, positive in BOTH halves {int(((s.a > 0) & (s.b > 0)).sum())}; "
              f"gross above zero {int((s.gross > 0).sum())}; net range {s.net.min():+.3f} to {s.net.max():+.3f}")
    hp, ht, he, hs, hg, hb = HEADLINE
    print("\nHEADLINE (named before the first run):", HEADLINE)
    h = r[(r.pool == hp) & (r.tf == ht) & (r.entry == he) & (r.stop == hs) & (r.target == hg) & (r.bias == hb)]
    print(h.round(3).to_string(index=False))
    fmt = lambda s: s.round(3).to_string(index=False)
    cols = ["pool", "tf", "entry", "stop", "target", "bias", "n", "win", "need", "gross", "net", "lo", "hi", "a", "na", "b", "nb", "cost"]
    for label in ("every", "best"):
        s = r[r.set == label].sort_values("net", ascending=False)
        print(f"\nTop 8 by net R, {label} trade:\n" + fmt(s[cols].head(8)))
        print(f"\nBottom 3 by net R, {label} trade:\n" + fmt(s[cols].tail(3)))
    g = d[(d.pool == hp) & (d.tf == ht) & (d.entry == he) & (d.stop == hs) & (d.target == hg)]
    g = g[g.h4_ok] if hb == "h4" else g
    print("\nHeadline by market:\n" + g.groupby("sym").agg(trades=("r_net", "size"), win=("exit", lambda s: (s == "win").mean()),
                                                           gross=("r_gross", "mean"), net=("r_net", "mean")).round(3).to_string())
    print("\nHeadline by year: " + ", ".join(f"{y} {v:+.2f} ({n})" for (y, v), n in
                                            zip(g.groupby(g.t_in.dt.year).r_net.mean().items(), g.groupby(g.t_in.dt.year).size())))
    print("\nLong vs short (headline): " + ", ".join(f"{('long' if k == 1 else 'short')} {v:+.3f} ({n})" for (k, v), n in
                                                 zip(g.groupby("dir").r_net.mean().items(), g.groupby("dir").size())))


def chart(path, outdir):
    """One picture: every rule variant's average result per trade after the spread, with its 95% range."""
    import textwrap
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    r = pd.read_pickle(path.replace(".pkl", "_summary.pkl"))
    s = r[r.set == "every"].sort_values("net").reset_index(drop=True)
    hp, ht, he, hs, hg, hb = HEADLINE
    hi = s.index[(s.pool == hp) & (s.tf == ht) & (s.entry == he) & (s.stop == hs) & (s.target == hg) & (s.bias == hb)][0]
    SURFACE, INK, INK2, GRID = "#ffffff", "#191919", "#666666", "#ececec"
    BLUE, ORANGE = "#257de0", "#f47230"
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 11, "axes.edgecolor": GRID, "axes.labelcolor": INK2,
                         "xtick.color": INK2, "ytick.color": INK2, "axes.spines.top": False, "axes.spines.right": False,
                         "axes.spines.left": False, "figure.facecolor": SURFACE, "axes.facecolor": SURFACE})
    n = len(s)
    fig = plt.figure(figsize=(5.4, 6.6), dpi=220)
    ax = fig.add_axes([0.07, 0.185, 0.89, 0.575])
    y = np.arange(n)
    ax.axvline(0, color=INK2, lw=1.3, dashes=(6, 4), zorder=1)
    ax.hlines(y, s.lo, s.hi, color="#c9c9c9", lw=1.5, zorder=2)
    ax.scatter(s.net, y, s=15, color=BLUE, zorder=3, linewidths=0)
    ax.hlines([hi], [s.lo[hi]], [s.hi[hi]], color=ORANGE, lw=2.6, zorder=4)
    ax.scatter([s.net[hi]], [hi], s=60, color=ORANGE, edgecolors=SURFACE, linewidths=1.4, zorder=5)
    ax.text(0.12, hi, "the rule set I named\nbefore the first run", fontsize=8.6, color=INK, ha="left", va="center", linespacing=1.25)
    ax.plot([s.hi[hi] + 0.012, 0.105], [hi, hi], color=INK2, lw=0.8)
    ax.text(0.015, n - 0.2, "break-even after spread", fontsize=8.6, color=INK2, ha="left", va="bottom")
    top = s.iloc[-1]
    ax.text(top.lo - 0.02, n - 1, f"best of {n}: {top.net:+.2f}R", fontsize=8.6, color=INK, ha="right", va="center")
    ax.text(0.03, 0.4, f"worst: {s.net[0]:+.2f}R", fontsize=8.6, color=INK, ha="left", va="center")
    ax.set_ylim(-1.5, n + 1.5)
    ax.set_xlim(-0.85, 0.75)
    ax.set_yticks([])
    ax.set_xticks([-0.8, -0.6, -0.4, -0.2, 0, 0.2, 0.4, 0.6], ["-0.8", "-0.6", "-0.4", "-0.2", "0", "+0.2", "+0.4", "+0.6"], fontsize=9.4)
    ax.xaxis.grid(True, color=GRID, lw=1)
    ax.set_axisbelow(True)
    ax.tick_params(length=0)
    ax.set_xlabel("Average result per trade after the spread (R, the amount risked)", fontsize=9.4)
    above = int((s.lo > 0).sum())
    fig.text(0.05, 0.968, f"None of {n} versions of the rules\nreliably beats the spread", fontsize=14.2, color=INK, ha="left", va="top", linespacing=1.2)
    fig.text(0.05, 0.875, textwrap.fill(f"Each line is one version: 1- or 5-minute chart, gap edge or middle, two stop styles, three "
                                        f"targets, with or without the 4H trend and the discount rule. Dot = average, line = 95% range. "
                                        f"{above} of {n} have a range wholly above zero.", 72),
             fontsize=8.8, color=INK2, ha="left", va="top", linespacing=1.35)
    fig.text(0.05, 0.022, textwrap.fill("Rebuilt from the lesson titles and public write-ups, not from the videos. Sweep of the overnight "
                                        "range at the New York open, structure shift, fair value gap. 9 markets, 2020-2026, 1-minute "
                                        "data, retail spread. A backtest, not advice.", 84), fontsize=7.7, color=INK2, ha="left", va="bottom")
    os.makedirs(outdir, exist_ok=True)
    fig.savefig(f"{outdir}/tjr_style_variants_vs_spread.png")


if __name__ == "__main__":
    if sys.argv[1] == "report":
        report(sys.argv[2])
        sys.exit()
    if sys.argv[1] == "chart":
        chart(sys.argv[2], sys.argv[3])
        sys.exit()
    t0 = time.time()
    with Pool(min(len(SYMS), 4)) as pool_:
        parts = pool_.map(run, SYMS, chunksize=1)
    d = pd.concat([p[0] for p in parts], ignore_index=True)
    fun = pd.concat([p[1] for p in parts], ignore_index=True)
    pd.to_pickle((d, fun), OUT)
    print(f"done {time.time() - t0:.0f}s, {len(d)} rows -> {OUT}")
