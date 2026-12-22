"""The project's SMC model on 4-hour and daily charts (22 Dec 2026), against the spread and against shuffled prices.

    DATA1M=<folder of 1-minute SYMBOL.pkl files> python scripts/htf_study.py run   out.pkl          # every pair x market x variant
    DATA1M=...                                   python scripts/htf_study.py shuffle out_sh.pkl 100  # day-shuffled prices, headline setting
    DATA1M=...                                   python scripts/htf_study.py detrend out_dt.pkl      # drift removed, headline setting
    python scripts/htf_study.py report out.pkl [out_sh.pkl] [out_dt.pkl] [chart_dir]

What is tested: the model exactly as the scanner runs it (`smc_scanner.smc.detect_setups`, `engine.backtest_symbol`, the
COSTS table), on three chart pairs built from the same 1-minute data: 1h entry / 4h bias (the live setting), 4h entry /
daily bias, daily entry / weekly bias.  Bars roll at 17:00 New York time, like MT5 and TradingView forex charts (4h bars open
at 17, 21, 01, 05, 09, 13 New York time; daily bars at 17:00; weekly bars Sunday 17:00 to Friday 17:00).  Weekend clock
changes fall while the market is closed, so every bar is exactly 1, 4 or 24 hours (the weekly bar 120 hours).  The model's
own `htf_context` is swapped for one that uses these bars; it still reads only HTF bars that have closed.

Written down BEFORE the first run:
  * Headline = the scanner's defaults (entry ob_body, target >= 1R, score >= 40, hold <= 150 bars, fill window 24 bars),
    with the kill-zone bonus off (it is a time-of-day idea with no meaning on a 4-hour or daily bar).  One headline per pair.
  * Variants for sensitivity, not for picking a winner: entry {ob_body, fvg_mid} x target >= {1R, 2R} x score >= {40, 55, 70}
    x hold <= {40, 150} bars x swing length {3 (default), 2} = 48 per pair and market.  The 2-bar swings were added after
    a single-market trial showed the daily/weekly version trades only about five times per market in seven years.
  * Markets: the nine in the 1-minute data (EURUSD GBPUSD USDJPY USDCHF AUDUSD USDCAD NZDUSD XAUUSD NAS100); US30 has no data.
    Halves: 2020-2023 and 2024-Nov 2026.  Costs: the COSTS table (a guess; the report also shows double).
  * Worth a forward test only if the headline's 95% range is wholly above zero after the spread, it is positive in both
    halves and on at least six of nine markets, and it beats 95 of 100 day-shuffled price histories.  Otherwise: no proven edge.
  * Not modelled: swap/financing on trades held for days or weeks, and slippage.

Controls.  `shuffle`: the order of whole trading days is permuted (each day's moves, gaps included, stay together; 4h bars
keep their slot in the day), then the same model is run on the result.  Drift and volatility are untouched, the order of
days (trends, swing structure that carries across days) is destroyed, so a model that only harvests drift or volatility
earns as much there as on the real chart.  `detrend`: the market's average drift over the whole sample is removed.
"""
import dataclasses
import itertools
import multiprocessing as mp
import os
import sys
import time

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import smc_scanner.smc as SM  # noqa: E402
from smc_scanner.config import COSTS, Params  # noqa: E402
from smc_scanner.data import tf_offset  # noqa: E402
from smc_scanner.engine import backtest_symbol  # noqa: E402
from smc_scanner.smc import detect_setups, market_structure, mirror  # noqa: E402

D = os.environ.get("DATA1M", "")
SYMS = ["EURUSD", "GBPUSD", "USDJPY", "USDCHF", "AUDUSD", "USDCAD", "NZDUSD", "XAUUSD", "NAS100"]
NY = "America/New_York"
AGG = {"open": "first", "high": "max", "low": "min", "close": "last"}
PAIRS = {"1h/4h": ("1h", "4h"), "4h/1d": ("4h", "1d"), "1d/1w": ("1d", "1w")}
HTF_LEN = {"4h": pd.Timedelta(hours=4), "1d": pd.Timedelta(days=1), "1w": pd.Timedelta(days=5)}
HEAD = dict(entry="ob_body", min_rr=1.0, min_score=40, max_hold=150, swing=3)
GRID = dict(entry=["ob_body", "fvg_mid"], min_rr=[1.0, 2.0], min_score=[40, 55, 70], max_hold=[40, 150], swing=[3, 2])
SPLIT = pd.Timestamp("2024-01-01", tz="UTC")


# ---------------------------------------------------------------- bars that roll at 17:00 New York time
def _starts(idx_utc, kind):
    """Opening time (naive, on a clock shifted back 17 h so a trading day starts at midnight) of the bar each stamp is in.

    In some weeks the vendor's data starts about an hour before the Sunday 17:00 New York open (e.g. 20:00 UTC instead of
    21:00 in March).  Those minutes would form a 1-hour 'Saturday' bar of their own; they are put into the Sunday bar."""
    sh = idx_utc.tz_convert(NY).tz_localize(None) - pd.Timedelta(hours=17)
    day = sh.floor("D")
    sat = np.asarray(day.dayofweek == 5)
    day = day + pd.to_timedelta(sat.astype(int), unit="D")
    if kind == "4h":
        slot = (sh - sh.floor("D")) // pd.Timedelta(hours=4)
        start = sh.floor("D") + pd.to_timedelta(np.asarray(slot) * 4, unit="h")
        return pd.DatetimeIndex(np.where(sat, day, start))
    if kind == "1d":
        return day
    if kind == "1w":
        return day - pd.to_timedelta((day.dayofweek + 1) % 7, unit="D")
    raise ValueError(kind)


def _open_utc(starts):
    wall = pd.DatetimeIndex(starts) + pd.Timedelta(hours=17)
    return wall.tz_localize(NY, ambiguous=True, nonexistent="shift_forward").tz_convert("UTC").as_unit("ns")


def make_bars(m, kind):
    """OHLC bars of `kind` (1h, 4h, 1d, 1w) from any finer bars; index = opening time in UTC."""
    if kind == "1h":
        out = m.resample("1h").agg(AGG).dropna()
        out.index = out.index.as_unit("ns")
        return out
    st = np.asarray(_starts(m.index, kind))
    out = m.groupby(st).agg(open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last"))
    out.index = _open_utc(out.index)
    return out


def load1m(sym):
    m = pd.read_pickle(f"{D}/{sym}.pkl")[["open", "high", "low", "close"]]
    m = m[~m.index.duplicated()].sort_index()
    m.index = m.index.tz_convert("UTC") if m.index.tz is not None else m.index.tz_localize("UTC")
    return m


def detrended(m):
    """The same bars with the market's average drift over the whole sample taken out (a diagnostic, not a strategy)."""
    lc = np.log(m.close.values)
    mu = (lc[-1] - lc[0]) / (len(lc) - 1)
    f = np.exp(-mu * np.arange(len(lc)))
    return m.mul(f, axis=0)


# ---------------------------------------------------------------- the model's higher-timeframe context, on those bars
REG = {}


def register(ltf):
    """Remember the higher-timeframe frame for this lower-timeframe frame (looked up by the model through `htf_context`)."""
    return (ltf.index[0], ltf.index[-1], len(ltf))


def htf_context_ny(df, p):
    """Same as smc_scanner.smc.htf_context, but the HTF bars come from the registry and close at their true time."""
    hdf = REG[register(df)]
    if df.close.iloc[0] < 0:                 # the mirrored copy used for shorts
        hdf = mirror(hdf)
    st = market_structure(hdf, p.htf_swing_len)
    hclose = hdf.index + HTF_LEN[p.htf]
    ctx = pd.DataFrame({"htf_trend": st.trend, "htf_hi": st.last_hi, "htf_lo": st.last_lo}, index=hclose)
    ltf_close = pd.DataFrame(index=df.index + tf_offset(p.ltf))
    ltf_close["k"] = np.arange(len(df))
    m = pd.merge_asof(ltf_close.sort_index(), ctx.sort_index(), left_index=True, right_index=True, direction="backward")
    m = m.set_index("k").sort_index()
    m.index = df.index
    m["htf_trend"] = m["htf_trend"].fillna(0).astype(int)
    return m


SM.htf_context = htf_context_ny


def params(**kw):
    return Params(killzones=(), **kw)


# ---------------------------------------------------------------- one market, one chart pair, every variant
_CACHE = {}


def base_bars(sym, ltf_k, detrend):
    """The real (or drift-free) bars of one market and timeframe, built once per process."""
    k = (sym, ltf_k, detrend)
    if k not in _CACHE:
        m1 = load1m(sym)
        if detrend:
            m1 = detrended(m1)
        b = make_bars(m1, ltf_k)
        _CACHE[k] = b[(b.high >= b.low) & (b.high > 0)]
    return _CACHE[k]


def run_market(task):
    pair, sym, mode, seed = task
    ltf_k, htf_k = PAIRS[pair]
    ltf = base_bars(sym, ltf_k, mode == "detrend")
    if mode == "shuffle":
        ltf = shuffle_days(ltf, ltf_k, np.random.default_rng(seed))
    htf = make_bars(ltf, htf_k)
    REG[register(ltf)] = htf
    rows = []
    heads_only = mode != "real"
    entries = [HEAD["entry"]] if heads_only else GRID["entry"]
    rrs = [HEAD["min_rr"]] if heads_only else GRID["min_rr"]
    swings = [HEAD["swing"]] if heads_only else GRID["swing"]
    for ent, rr, sw in itertools.product(entries, rrs, swings):
        p0 = params(ltf=ltf_k, htf=htf_k, entry_mode=ent, min_rr=rr, min_score=0, swing_len=sw, htf_swing_len=sw)
        setups = detect_setups(ltf, p0)
        scores = [HEAD["min_score"]] if heads_only else GRID["min_score"]
        holds = [HEAD["max_hold"]] if heads_only else GRID["max_hold"]
        for sc, hold in itertools.product(scores, holds):
            p = dataclasses.replace(p0, min_score=sc, max_hold=hold)
            t = backtest_symbol(sym, ltf, p, COSTS.get(sym, 0.0), setups)
            if len(t):
                t = t.assign(pair=pair, entry_mode=ent, min_rr=rr, min_score=sc, max_hold=hold, swing=sw, seed=seed)
                t["time"] = pd.to_datetime(t["time"], utc=True).dt.as_unit("ns")
                t["exit_time"] = pd.to_datetime(t["exit_time"], utc=True).dt.as_unit("ns")
                rows.append(t)
    return pd.concat(rows) if rows else pd.DataFrame()


# ---------------------------------------------------------------- day-shuffled prices
def shuffle_days(df, kind, rng):
    """Permute whole trading days of price moves (each day's bars, gaps included, stay together)."""
    o, h, l, c = (np.log(df[k].values) for k in ("open", "high", "low", "close"))
    prev = np.r_[o[0], c[:-1]]
    rel = np.stack([o - prev, h - prev, l - prev, c - prev], axis=1)
    day = np.asarray(_starts(df.index, "1d"))
    _, first, counts = np.unique(day, return_index=True, return_counts=True)
    per = {"4h": 6, "1h": 24, "1d": 1}[kind]
    ok = np.where(counts == per)[0]
    starts = first[ok]
    take = starts[rng.permutation(len(starts))]
    new = rel.copy()
    for k in range(per):
        new[starts + k] = rel[take + k]
    lc = o[0] + np.cumsum(new[:, 3])
    pl = np.r_[o[0], lc[:-1]]
    out = pd.DataFrame({"open": np.exp(pl + new[:, 0]), "high": np.exp(pl + new[:, 1]),
                        "low": np.exp(pl + new[:, 2]), "close": np.exp(lc)}, index=df.index)
    out["high"] = out[["open", "high", "low", "close"]].max(axis=1)
    out["low"] = out[["open", "high", "low", "close"]].min(axis=1)
    return out


# ---------------------------------------------------------------- statistics
def boot(r, n=4000, seed=1):
    r = np.asarray(r, float)
    if len(r) < 5:
        return np.nan, np.nan
    rs = np.random.default_rng(seed)
    means = np.array([r[rs.integers(0, len(r), len(r))].mean() for _ in range(n)])
    return float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def add_cols(t):
    t = t.copy()
    risk = (t.entry - t.sl).abs()
    t["cost_r"] = [COSTS[s] for s in t.symbol] / risk
    t["gross"] = t.r + t.cost_r
    t["net2"] = t.r - t.cost_r                       # twice the spread
    t["year"] = t.time.dt.year
    t["half"] = np.where(t.time < SPLIT, "2020-23", "2024-26")
    return t


def summ(t, col="r", rng=True):
    r = t[col].values
    n = len(r)
    if n == 0:
        return dict(n=0)
    w, ls = r[r > 0], r[r <= 0]
    be = (-ls.mean() / (w.mean() - ls.mean())) * 100 if len(w) and len(ls) else np.nan
    lo, hi = boot(r) if rng else (np.nan, np.nan)
    eq = np.cumsum(r[np.argsort(t.exit_time.values, kind="stable")])
    dd = float((np.maximum.accumulate(np.r_[0, eq]) - np.r_[0, eq]).max())
    return dict(n=n, win=100 * len(w) / n, be=be, avg_win=w.mean() if len(w) else 0, avg_loss=ls.mean() if len(ls) else 0,
                exp=r.mean(), lo=lo, hi=hi, total=r.sum(), dd=dd, hold=t.bars_held.mean())


def head(t):
    return t[(t.entry_mode == HEAD["entry"]) & (t.min_rr == HEAD["min_rr"]) & (t.min_score == HEAD["min_score"])
             & (t.max_hold == HEAD["max_hold"]) & (t.swing == HEAD["swing"])]


def fmt(x, d=3, sign=True):
    return "   n/a" if x is None or not np.isfinite(x) else f"{x:{'+' if sign else ''}.{d}f}"


def report(path, sh_path=None, dt_path=None, chart_dir=None):
    t = add_cols(pd.read_pickle(path))
    print(f"trades in file: {len(t):,}  pairs {sorted(t.pair.unique())}")
    for pair in PAIRS:
        h = head(t[t.pair == pair])
        if h.empty:
            continue
        s, sg = summ(h), summ(h, "gross", False)
        s2 = summ(h, "net2", False)
        yrs = (h.time.max() - h.time.min()).days / 365.25
        print(f"\n===== {pair}   headline (defaults, score>=40, target>=1R)")
        print(f"trades {s['n']}  ({s['n'] / yrs:.0f}/yr over 9 markets)  win {s['win']:.1f}% vs {s['be']:.1f}% needed  "
              f"avg win {s['avg_win']:+.2f}R avg loss {s['avg_loss']:+.2f}R  held {s['hold']:.1f} bars  max drawdown {s['dd']:.1f}R")
        print(f"expectancy: gross {sg['exp']:+.3f}R | after spread {s['exp']:+.3f}R  (95% range {s['lo']:+.3f} to {s['hi']:+.3f})"
              f" | after DOUBLE spread {s2['exp']:+.3f}R | total {s['total']:+.1f}R")
        for lab, sub in (("2020-23", h[h.half == "2020-23"]), ("2024-26", h[h.half == "2024-26"]),
                         ("longs", h[h.direction == "LONG"]), ("shorts", h[h.direction == "SHORT"])):
            q = summ(sub, rng=True)
            print(f"   {lab:8s} n={q['n']:4d}  net {fmt(q.get('exp'))}  range {fmt(q.get('lo'))} to {fmt(q.get('hi'))}")
        print("   by market (net after spread, n):  " + "  ".join(
            f"{sy} {h[h.symbol == sy].r.mean():+.3f}({(h.symbol == sy).sum()})" for sy in SYMS if (h.symbol == sy).any()))
        pos = sum(h[h.symbol == sy].r.mean() > 0 for sy in SYMS if (h.symbol == sy).sum() >= 5)
        print(f"   markets positive: {pos} of {sum((h.symbol == sy).sum() >= 5 for sy in SYMS)}")
        print("   by year: " + "  ".join(f"{y} {g.r.mean():+.2f}({len(g)})" for y, g in h.groupby('year')))
        print("   by grade: " + "  ".join(f"{g_} {x.r.mean():+.3f}({len(x)})" for g_, x in h.groupby('grade')))
        print("   exits: " + "  ".join(f"{k} {v}" for k, v in h.status.value_counts().items()))
        # all variants
        key = ["entry_mode", "min_rr", "min_score", "max_hold", "swing"]
        rows = []
        for k, g in t[t.pair == pair].groupby(key):
            if len(g) < (50 if pair == "1d/1w" else 100):
                continue
            a, b = g[g.half == "2020-23"].r.mean(), g[g.half == "2024-26"].r.mean()
            lo, hi = boot(g.r.values, 1500)
            rows.append(dict(k=k, n=len(g), exp=g.r.mean(), gross=g.gross.mean(), lo=lo, hi=hi, h1=a, h2=b))
        v = pd.DataFrame(rows)
        if len(v):
            print(f"   all variants with >={50 if pair == '1d/1w' else 100} trades: {len(v)}; net above zero {int((v.exp > 0).sum())}, "
                  f"95% range wholly above zero {int((v.lo > 0).sum())}, positive in both halves {int(((v.h1 > 0) & (v.h2 > 0)).sum())}; "
                  f"net from {v.exp.min():+.3f} to {v.exp.max():+.3f}; gross above zero {int((v.gross > 0).sum())}")
            top = v.sort_values("h1", ascending=False).head(5)
            print(f"   picked on 2020-23 (top 5): {top.h1.mean():+.3f} then -> {top.h2.mean():+.3f} in 2024-26;  all variants {v.h1.mean():+.3f} -> {v.h2.mean():+.3f}")
            b = v.sort_values("exp", ascending=False).head(3)
            for r_ in b.itertuples():
                print(f"      best {r_.k}: n={r_.n} net {r_.exp:+.3f} ({r_.lo:+.3f} to {r_.hi:+.3f}) halves {r_.h1:+.3f}/{r_.h2:+.3f}")
    for lab, p_ in (("DAY-SHUFFLED PRICES", sh_path), ("DRIFT REMOVED", dt_path)):
        if not p_ or not os.path.exists(p_):
            continue
        s_ = add_cols(pd.read_pickle(p_))
        print(f"\n===== {lab}  (headline setting)")
        for pair in PAIRS:
            real = head(t[t.pair == pair])
            x = s_[s_.pair == pair]
            if x.empty or real.empty:
                continue
            if lab.startswith("DAY"):
                per = x.groupby("seed").agg(n=("r", "size"), net=("r", "mean"), gross=("gross", "mean"))
                rn, rg = real.r.mean(), real.gross.mean()
                print(f"{pair}: real net {rn:+.3f} gross {rg:+.3f} (n={len(real)}) | {len(per)} shuffled histories: net mean {per.net.mean():+.3f} "
                      f"(5th-95th {per.net.quantile(.05):+.3f} to {per.net.quantile(.95):+.3f}), gross mean {per.gross.mean():+.3f}, "
                      f"trades/history {per.n.mean():.0f} | real net beats {100 * (per.net < rn).mean():.0f}% of them, gross {100 * (per.gross < rg).mean():.0f}%")
            else:
                q, qg = summ(x), summ(x, "gross", False)
                print(f"{pair}: drift-free net {q['exp']:+.3f} ({q['lo']:+.3f} to {q['hi']:+.3f}) gross {qg['exp']:+.3f} n={q['n']}  "
                      f"[real: net {real.r.mean():+.3f} n={len(real)}]  longs {x[x.direction == 'LONG'].r.mean():+.3f} shorts {x[x.direction == 'SHORT'].r.mean():+.3f}")
    if chart_dir:
        chart(t, sh_path, chart_dir)


def chart(t, sh_path, outdir):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    os.makedirs(outdir, exist_ok=True)
    BLUE, ORANGE, INK, GRID_, MUTED = "#257de0", "#f47230", "#1f2937", "#d9dde3", "#4b5563"
    fig, ax = plt.subplots(figsize=(10.5, 5.0), dpi=200)
    sh = add_cols(pd.read_pickle(sh_path)) if sh_path and os.path.exists(sh_path) else None
    fm = lambda x: f"{x:+.3f}".replace("-", "\u2212")
    ypos, XR = {}, 0.50
    for i, pair in enumerate(PAIRS):
        h = head(t[t.pair == pair])
        if h.empty:
            continue
        y = len(PAIRS) - 1 - i
        s = summ(h)
        yo, yb = y + 0.13, y - 0.17
        ax.plot([s["lo"], s["hi"]], [yo, yo], color=ORANGE, lw=3.2, solid_capstyle="round", zorder=3)
        ax.plot([s["exp"]], [yo], "o", color=ORANGE, ms=9, mec="white", mew=1.5, zorder=4)
        ax.text(XR, yo, f"{fm(s['exp'])}R on the real prices  ({s['n']:,} trades)", va="center", color=INK, fontsize=10)
        if sh is not None and not sh[sh.pair == pair].empty:
            per = sh[sh.pair == pair].groupby("seed").r.mean()
            ax.plot([per.quantile(.05), per.quantile(.95)], [yb, yb], color=BLUE, lw=3.2, solid_capstyle="round", zorder=2)
            ax.plot([per.mean()], [yb], "o", color=BLUE, ms=8, mec="white", mew=1.2, zorder=3)
            ax.text(XR, yb, f"{fm(per.mean())}R on day-shuffled prices", va="center", color=MUTED, fontsize=10)
        ypos[pair] = y
    ax.axvline(0, color=INK, lw=1)
    ax.set_yticks(list(ypos.values()))
    ax.set_yticklabels([f"{k.split('/')[0]} entries,\n{k.split('/')[1]} bias" for k in ypos], fontsize=11, color=INK)
    ax.set_xlabel("average result per trade after the spread, in R (1R = the amount risked)", color=INK, fontsize=10.5)
    ax.set_xlim(-0.65, 1.05)
    ax.set_xticks([-0.6, -0.4, -0.2, 0, 0.2, 0.4])
    ax.set_xticklabels(["\u22120.6", "\u22120.4", "\u22120.2", "0", "+0.2", "+0.4"])
    ax.grid(axis="x", color=GRID_, lw=0.8)
    ax.set_axisbelow(True)
    for sp in ("top", "right", "left"):
        ax.spines[sp].set_visible(False)
    ax.spines["bottom"].set_color(GRID_)
    ax.tick_params(colors=INK, length=0)
    fig.suptitle("The same model on slower charts: still no proven edge after the spread", x=0.012, y=0.975, ha="left",
                 fontsize=14, color=INK, fontweight="bold")
    fig.text(0.012, 0.905, "Orange: real prices (dot = average per trade, bar = 95% range).  Blue: the same model run on 100 histories with the order of\n"
             "trading days shuffled (dot = average, bar = middle 90%).  The real results sit at or below the shuffled ones: nothing here beats a shuffle.",
             fontsize=9.2, color=MUTED, va="top")
    fig.tight_layout(rect=(0, 0, 1, 0.86))
    fig.savefig(os.path.join(outdir, "htf_model_vs_shuffled.png"), facecolor="white")
    print("chart ->", outdir)


# ---------------------------------------------------------------- command line
def main():
    cmd = sys.argv[1]
    if cmd == "report":
        a = sys.argv[2:]
        chart_dir = a[-1] if a and os.path.isdir(a[-1]) else None
        a = [x for x in a if x != chart_dir]
        report(a[0], a[1] if len(a) > 1 else None, a[2] if len(a) > 2 else None, chart_dir)
        return
    out = sys.argv[2]
    t0 = time.time()
    if cmd == "run":
        tasks = [(pr, sy, "real", 0) for pr in PAIRS for sy in SYMS]
    elif cmd == "detrend":
        tasks = [(pr, sy, "detrend", 0) for pr in PAIRS for sy in SYMS]
    elif cmd == "shuffle":
        nsh = int(sys.argv[3])
        tasks = [(pr, sy, "shuffle", 1000 + k) for k in range(nsh) for pr in PAIRS for sy in SYMS]
    else:
        sys.exit(__doc__)
    res = []
    with mp.get_context("fork").Pool(4) as pool:
        for i, r in enumerate(pool.imap_unordered(run_market, tasks), 1):
            res.append(r)
            if i % 20 == 0 or i == len(tasks):
                print(f"  {i}/{len(tasks)} tasks, {time.time() - t0:.0f}s", flush=True)
    df = pd.concat([r for r in res if len(r)], ignore_index=True)
    df.to_pickle(out)
    print(f"{len(df):,} trades -> {out}  ({time.time() - t0:.0f}s)")


if __name__ == "__main__":
    main()
