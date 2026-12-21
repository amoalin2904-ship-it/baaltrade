"""Read-only study: does any classic scalping rule earn more than the spread?

    DATA1M=<folder with SYMBOL.pkl 1-minute bars> python scripts/scalp_study.py [SYMBOLS|all] out.pkl
    python scripts/scalp_study.py report out.pkl

Two questions, answered on the same 1-minute data and the same round-trip spread table (COSTS) as the other studies:

 1. EVENT STUDY - after each signal, how far does price move in the next 1, 3, 5, 10, 15 and 30 minutes, in the signal's
    direction ("follow") and against it ("fade"), compared with the spread?  Any exit rule is a way of stopping that same
    move, so if the average move is smaller than the spread no stop/target combination can pay on average.
 2. BRACKET TRADES - stop and target in 5-minute ATRs (stop 1, target 0.5 / 1 / 2), 30-minute time stop: win rate against the
    win rate needed, expectancy before and after the spread.

Signals (fixed before the first run, nothing tuned), all known at the close of the signal bar:
 break20_1m / break20_5m   close beyond the previous 20 bars' high / low (first bar of the break)
 bb2_1m / bb2_5m           close more than 2 standard deviations from its 20-bar mean (first bar)
 orb                       first 1-minute close beyond the opening range (first 15 minutes after the 08:00 London or the
                           09:30 New York open, DST-aware), looked for in the next 60 minutes, once per session
 pullback_5m               5m trend (EMA20 vs EMA50, EMA50 rising over 6 bars) and a bar that touches EMA20 and closes back on the
                           trend side
 spike                     a 1-minute bar whose range is at least 3x the average of the previous 60 (news-like)
"follow" = trade the direction of the move that triggered (the trend direction for pullback_5m); "fade" = the opposite.
Entry at the open of the minute after the signal bar (auto-execution, latency 0) or 3 minutes later (a person), the
spread charged once per round trip.  A same-bar touch of stop and target counts as a loss (and, for the optimistic column, a win).
Two sets: every signal, and "best case" = only signals whose spread is at most 15% of a 5-minute ATR.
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
SYMS = sys.argv[1].split(",") if len(sys.argv) > 1 and sys.argv[1] not in ("all", "report") else ALL
OUT = sys.argv[2] if len(sys.argv) > 2 else "scalp_rows.pkl"
MIN = 60_000_000_000
BIG = 10 ** 9
HOR = (1, 3, 5, 10, 15, 30, 60, 120, 240)   # event study horizons, minutes after entry (bracket trades stop at 30)
LAT = (0, 3)                         # minutes between the signal bar's close and the order: auto-execution, a person
GEOMS = ((1.0, 0.5), (1.0, 1.0), (1.0, 2.0))    # (stop, target) in 5-minute ATRs
W = 30                               # bars a bracket trade may live
CAPS = (("all", 9e9), ("best", 0.15))


def ns(idx):
    return idx.values.astype("datetime64[ns]").astype("int64")


def first_idx(m):
    return np.where(m.any(axis=1), m.argmax(axis=1), BIG)


def first_cross(x):
    return x & ~np.r_[False, x[:-1]]


def session_opens(first_ns, last_ns, tz, hh, mm):
    d0 = pd.Timestamp(first_ns, tz="UTC").tz_convert(tz).normalize().tz_localize(None)
    d1 = pd.Timestamp(last_ns, tz="UTC").tz_convert(tz).normalize().tz_localize(None)
    days = pd.date_range(d0, d1, freq="D")
    days = days[days.dayofweek < 5]
    loc = (days + pd.Timedelta(hours=hh, minutes=mm)).tz_localize(tz, ambiguous="NaT", nonexistent="NaT")
    loc = loc[~loc.isna()]
    return loc.tz_convert("UTC").values.astype("datetime64[ns]").astype("int64")


def to_1m(t1, s5_start, k):
    """1-minute index of the last minute of each 5-minute bar k (-1 when that minute is missing)."""
    i = np.searchsorted(t1, s5_start[k] + 5 * MIN) - 1
    good = (i >= 0) & (t1[np.maximum(i, 0)] >= s5_start[k])
    return np.where(good, i, -1)


def build_events(m1, t1, o, h, l, c):
    """-> {family: (signal_index, direction of the triggering move)}; the index is the signal bar (known at its close)."""
    n = len(t1)
    fams = {}
    S = pd.Series

    def pack(up, dn):
        i = np.r_[np.flatnonzero(up), np.flatnonzero(dn)]
        d = np.r_[np.ones(up.sum(), int), -np.ones(dn.sum(), int)]
        order = np.argsort(i, kind="stable")
        return i[order], d[order]

    # ---- 1-minute families
    hh, ll = S(h).rolling(20).max().shift(1).values, S(l).rolling(20).min().shift(1).values
    fams["break20_1m"] = pack(first_cross(c > hh), first_cross(c < ll))
    ma, sd = S(c).rolling(20).mean().values, S(c).rolling(20).std(ddof=0).values
    z = (c - ma) / np.where(sd > 0, sd, np.nan)
    fams["bb2_1m"] = pack(first_cross(z > 2), first_cross(z < -2))
    pc = np.r_[c[0], c[:-1]]
    tr = np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc)))
    mtr = S(tr).rolling(60).mean().shift(1).values
    spike = (tr >= 3 * mtr) & (mtr > 0) & (c != o)
    fams["spike"] = pack(spike & (c > o), spike & (c < o))
    # ---- 5-minute families
    b5 = resample(m1, "5m")
    s5 = ns(b5.index)
    o5, h5, l5, c5 = (b5[k].values for k in ("open", "high", "low", "close"))
    hh5, ll5 = S(h5).rolling(20).max().shift(1).values, S(l5).rolling(20).min().shift(1).values
    up, dn = first_cross(c5 > hh5), first_cross(c5 < ll5)
    for name, (u, d_) in {"break20_5m": (up, dn)}.items():
        ku, kd = np.flatnonzero(u), np.flatnonzero(d_)
        fams[name] = _map5(t1, s5, ku, kd)
    ma5, sd5 = S(c5).rolling(20).mean().values, S(c5).rolling(20).std(ddof=0).values
    z5 = (c5 - ma5) / np.where(sd5 > 0, sd5, np.nan)
    fams["bb2_5m"] = _map5(t1, s5, np.flatnonzero(first_cross(z5 > 2)), np.flatnonzero(first_cross(z5 < -2)))
    e20, e50 = S(c5).ewm(span=20, adjust=False).mean().values, S(c5).ewm(span=50, adjust=False).mean().values
    e50_6 = np.r_[np.full(6, np.nan), e50[:-6]]
    pl = (e20 > e50) & (e50 > e50_6) & (l5 <= e20) & (c5 > e20)
    ps = (e20 < e50) & (e50 < e50_6) & (h5 >= e20) & (c5 < e20)
    fams["pullback_5m"] = _map5(t1, s5, np.flatnonzero(pl), np.flatnonzero(ps))
    # ---- opening-range breakouts
    ev_i, ev_d = [], []
    for tz, hh_, mm_ in (("Europe/London", 8, 0), ("America/New_York", 9, 30)):
        for t0 in session_opens(t1[0], t1[-1], tz, hh_, mm_):
            a, b = np.searchsorted(t1, [t0, t0 + 15 * MIN])
            if b - a < 10:
                continue
            top, bot = h[a:b].max(), l[a:b].min()
            ca, cb = np.searchsorted(t1, [t0 + 15 * MIN, t0 + 75 * MIN])
            cw = c[ca:cb]
            k = np.flatnonzero((cw > top) | (cw < bot))
            if len(k):
                ev_i.append(ca + int(k[0]))
                ev_d.append(1 if c[ca + int(k[0])] > top else -1)
    order = np.argsort(ev_i, kind="stable")
    fams["orb"] = (np.array(ev_i, int)[order], np.array(ev_d, int)[order])
    return fams


def _map5(t1, s5, ku, kd):
    iu, idn = to_1m(t1, s5, ku), to_1m(t1, s5, kd)
    iu, idn = iu[iu >= 0], idn[idn >= 0]
    i = np.r_[iu, idn]
    d = np.r_[np.ones(len(iu), int), -np.ones(len(idn), int)]
    order = np.argsort(i, kind="stable")
    return i[order], d[order]


def thin_by_time(te, gap):
    """Greedy: keep an event only when it starts at least `gap` after the last kept one (te sorted)."""
    keep, k, m = [], 0, len(te)
    while k < m:
        keep.append(k)
        k = int(np.searchsorted(te, te[k] + gap, side="left"))
    return np.array(keep, int)


def run(sym):
    t0 = time.time()
    m1 = pd.read_pickle(f"{D}/{sym}.pkl")
    m1 = m1[~m1.index.duplicated()].sort_index()
    cost = COSTS.get(sym, 0.0)
    t1 = ns(m1.index)
    n = len(t1)
    o, h, l, c = (m1[k].values for k in ("open", "high", "low", "close"))
    yr = t1.astype("datetime64[ns]").astype("datetime64[Y]").astype(int) + 1970
    # 5-minute ATR(14) of the last fully closed 5-minute bar, per minute
    b5 = resample(m1, "5m")
    close5 = ns(b5.index) + 5 * MIN
    a5_bar = atr(b5, 14)
    j = np.searchsorted(close5, t1 + MIN, side="right") - 1
    a5 = np.where(j >= 0, a5_bar[np.maximum(j, 0)], np.nan)
    fams = build_events(m1, t1, o, h, l, c)
    ev_rows, br_rows = [], []

    for fam, (idx, dr) in fams.items():
        good = np.isfinite(a5[idx]) & (a5[idx] > 0)
        idx, dr = idx[good], dr[good]
        a5v_all = a5[idx]
        for lat in LAT:
            te = t1[idx] + (1 + lat) * MIN
            i0 = np.searchsorted(t1, te)
            i0c = np.minimum(i0, n - 1)
            okE = (i0 < n) & (t1[i0c] - te <= 2 * MIN)
            # ---------------- event study
            for cap_name, cap in CAPS:
                okc = okE & (cost / a5v_all <= cap)
                for hz in HOR:
                    tx = t1[i0c] + hz * MIN
                    ie = np.searchsorted(t1, tx)
                    iec = np.minimum(ie, n - 1)
                    ok = okc & (ie < n) & (t1[iec] - tx <= 2 * MIN)
                    sel = np.flatnonzero(ok)
                    if not len(sel):
                        continue
                    keep = sel[thin_by_time(t1[i0c[sel]], hz * MIN)]
                    fwd = dr[keep] * (o[iec[keep]] - o[i0c[keep]])
                    g = fwd / a5v_all[keep]
                    cr = cost / a5v_all[keep]
                    ys = yr[i0c[keep]]
                    for y in np.unique(ys):
                        m = ys == y
                        net = g[m] - cr[m]
                        ev_rows.append((sym, fam, cap_name, lat, hz, int(y), int(m.sum()), float(g[m].sum()), float(cr[m].sum()),
                                        float(net.sum()), float((net ** 2).sum()), float(fwd[m].sum()),
                                        float(np.abs(g[m]).sum()), int((fwd[m] > 0).sum()), int((fwd[m] < 0).sum())))
            # ---------------- bracket trades, both directions
            for dirn, sgn in (("follow", 1), ("fade", -1)):
                d_ = dr * sgn
                for gs, gt in GEOMS:
                    sdist = gs * a5v_all
                    for cap_name, cap in CAPS:
                        ok = okE & (i0 + W < n) & (cost / sdist <= cap)
                        sel = np.flatnonzero(ok)
                        if not len(sel):
                            continue
                        sel = sel[t1[np.minimum(i0[sel] + W - 1, n - 1)] - t1[i0[sel]] <= (W + 5) * MIN]
                        if not len(sel):
                            continue
                        out = {k: [] for k in ("win_p", "loss_p", "win_o", "loss_o", "R_to", "kx")}
                        for a in range(0, len(sel), 40000):
                            s_ = sel[a:a + 40000]
                            ii = i0[s_][:, None] + np.arange(W)[None, :]
                            sg = d_[s_][:, None]
                            Hh = np.where(sg > 0, h[ii], -l[ii])
                            Ll = np.where(sg > 0, l[ii], -h[ii])
                            E = d_[s_] * o[i0[s_]]
                            sd_ = gs * a5v_all[s_]
                            ks = first_idx(Ll <= (E - sd_)[:, None])
                            kt = first_idx(Hh >= (E + gt * a5v_all[s_])[:, None])
                            wp, lp = (kt < BIG) & (kt < ks), (ks < BIG) & (ks <= kt)
                            wo, lo = (kt < BIG) & (kt <= ks), (ks < BIG) & (ks < kt)
                            out["win_p"].append(wp); out["loss_p"].append(lp)
                            out["win_o"].append(wo); out["loss_o"].append(lo)
                            out["R_to"].append((sg[:, 0] * c[ii[:, -1]] - E) / sd_)
                            out["kx"].append(np.where(wp, kt, np.where(lp, ks, W - 1)))
                        out = {k: np.concatenate(v) for k, v in out.items()}
                        Rw = gt / gs
                        R_p = np.where(out["win_p"], Rw, np.where(out["loss_p"], -1.0, out["R_to"]))
                        R_o = np.where(out["win_o"], Rw, np.where(out["loss_o"], -1.0, out["R_to"]))
                        cr = cost / (gs * a5v_all[sel])
                        # one position per market at a time (entries after the previous exit bar)
                        ent, ext = i0[sel], i0[sel] + out["kx"]
                        keep, k = [], 0
                        while k < len(sel):
                            keep.append(k)
                            k = int(np.searchsorted(ent, ext[k], side="right"))
                        keep = np.array(keep, int)
                        ys = yr[ent[keep]]
                        for y in np.unique(ys):
                            m = keep[ys == y]
                            netp, neto = R_p[m] - cr[m], R_o[m] - cr[m]
                            wp_, wo_ = out["win_p"][m], out["win_o"][m]
                            br_rows.append((sym, fam, dirn, f"{gs:g}:{gt:g}", cap_name, lat, int(y), len(m),
                                            int(wp_.sum()), int(out["loss_p"][m].sum()), int(wo_.sum()),
                                            float(R_p[m].sum()), float(cr[m].sum()), float(netp.sum()), float((netp ** 2).sum()),
                                            float(netp[wp_].sum()), float(neto.sum()), float((neto ** 2).sum()), float(neto[wo_].sum())))
    ev = pd.DataFrame(ev_rows, columns=["sym", "fam", "cap", "lat", "hz", "year", "n", "g_atr", "c_atr", "net_atr", "net2_atr", "g_px", "abs_atr", "up", "dn"])
    br = pd.DataFrame(br_rows, columns=["sym", "fam", "dirn", "geom", "cap", "lat", "year", "n", "win", "loss", "win_o", "gross", "cost",
                                        "net", "net2", "net_win", "net_o", "net2_o", "net_win_o"])
    print(f"{sym}: {len(ev)} event rows, {len(br)} bracket rows, {time.time() - t0:.0f}s", flush=True)
    return ev, br


# ------------------------------------------------------------------------------------------------ report
def _mean_ci(n, s, s2):
    m = s / n
    sd = np.sqrt(max(s2 / n - m * m, 0.0))
    return m, 1.96 * sd / np.sqrt(n)


def report(path):
    ev, br = pd.read_pickle(path)
    names = {"break20_1m": "Break of the 20-bar high/low, 1m", "break20_5m": "Break of the 20-bar high/low, 5m",
             "bb2_1m": "2-sigma Bollinger excursion, 1m", "bb2_5m": "2-sigma Bollinger excursion, 5m",
             "orb": "Opening-range breakout (London 08:00, New York 09:30)", "pullback_5m": "Trend pullback to the 20 EMA, 5m",
             "spike": "News-like spike bar (3x normal range), 1m"}
    # ---- 0. the toll
    print("## 0. What the spread demands: win rate needed to break even (EURUSD, 0.8 pip round trip)\n")
    print("| Stop | Spread as share of stop | Target 0.5x stop | Target 1x stop | Target 2x stop |\n|--:|--:|--:|--:|--:|")
    for pips in (3, 5, 8, 12, 20):
        c_ = 0.8 / pips
        print(f"| {pips} pips | {c_:.0%} | {(1 + c_) / 1.5:.0%} | {(1 + c_) / 2:.0%} | {(1 + c_) / 3:.0%} |")
    # ---- 1. event study
    for cap_name, label in (("all", "every signal"), ("best", "best case: spread at most 15% of a 5-minute ATR")):
        print(f"\n\n## 1. Event study, {label}: average move after entry, in 5-minute ATRs, 9 markets pooled\n")
        print("Latency 0 = order at the next minute's open; 3 = a person. 'Follow' = with the signal, 'fade' = against it. Spread = round trip.\n")
        for fam, nm in names.items():
            print(f"\n#### {nm}\n")
            print("| Minutes held | Events | Move with signal | Spread | Net if followed | 95% range | Net if faded | Followed, 3 min late | Followed 2020-23 | 2024-26 |")
            print("|--:|--:|--:|--:|--:|---|--:|--:|--:|--:|")
            for hz in HOR:
                x = ev[(ev.fam == fam) & (ev.cap == cap_name) & (ev.hz == hz)]
                x0, x3 = x[x.lat == 0], x[x.lat == 3]
                if x0.n.sum() < 30:
                    continue
                n = x0.n.sum()
                g, c_ = x0.g_atr.sum() / n, x0.c_atr.sum() / n
                m, hw = _mean_ci(n, x0.net_atr.sum(), x0.net2_atr.sum())
                n3 = x3.n.sum()
                late = (x3.net_atr.sum() / n3) if n3 else float("nan")
                ea, eb = x0[x0.year <= 2023], x0[x0.year >= 2024]
                ya = ea.net_atr.sum() / ea.n.sum() if ea.n.sum() else float("nan")
                yb = eb.net_atr.sum() / eb.n.sum() if eb.n.sum() else float("nan")
                print(f"| {hz} | {n:,} | {g:+.3f} | {c_:.3f} | **{m:+.3f}** | {m - hw:+.3f} to {m + hw:+.3f} | {-g - c_:+.3f} | {late:+.3f} | {ya:+.3f} | {yb:+.3f} |")
    # ---- 1b. how often must the direction call be right?
    print("\n\n## 1b. How often must the direction call be right just to pay the spread? (9 markets, all 7 signals pooled)\n")
    print("| Minutes held | Typical move (ATR) | Spread, every signal | Right-call rate needed | Spread, best case | Needed | Best actual (follow or fade, any signal) |")
    print("|--:|--:|--:|--:|--:|--:|--:|")
    for hz in HOR:
        row = []
        for cap_name in ("all", "best"):
            x = ev[(ev.cap == cap_name) & (ev.lat == 0) & (ev.hz == hz)]
            n = x.n.sum()
            mv, sp = x.abs_atr.sum() / n, x.c_atr.sum() / n
            gg = x.groupby("fam")[["n", "up", "dn"]].sum()
            best = max((gg.up / gg.n).max(), (gg.dn / gg.n).max())
            row.append((mv, sp, 0.5 + sp / (2 * mv), best))
        print(f"| {hz} | {row[0][0]:.2f} | {row[0][1]:.2f} | {row[0][2]:.0%} | {row[1][1]:.2f} | {row[1][2]:.0%} | {row[1][3]:.1%} |")
    # ---- 2. brackets
    for cap_name, label in (("all", "every signal"), ("best", "best case: spread at most 15% of the stop")):
        print(f"\n\n## 2. Bracket trades, {label} (stop 1 ATR; target 0.5 / 1 / 2 ATR; 30 minute time stop; one trade at a time)\n")
        print("| Strategy | Direction | Target | Trades | Win | Needed | Before spread | **After spread** | 95% range | If ties go our way | 3 min late | Years positive |")
        print("|---|---|--:|--:|--:|--:|--:|--:|---|--:|--:|--:|")
        for fam, nm in names.items():
            for dirn in ("follow", "fade"):
                for geom in ("1:0.5", "1:1", "1:2"):
                    x = br[(br.fam == fam) & (br.dirn == dirn) & (br.geom == geom) & (br.cap == cap_name)]
                    x0, x3 = x[x.lat == 0], x[x.lat == 3]
                    if x0.n.sum() < 30:
                        continue
                    n = x0.n.sum()
                    w, nw = x0.win.sum(), n - x0.win.sum()
                    W_ = x0.net_win.sum() / w if w else np.nan
                    N_ = (x0.net.sum() - x0.net_win.sum()) / nw if nw else np.nan
                    need = -N_ / (W_ - N_) if w and nw else np.nan
                    m, hw = _mean_ci(n, x0.net.sum(), x0.net2.sum())
                    gy = x0.groupby("year")[["net", "n"]].sum()
                    yy = gy.net / gy.n > 0
                    n3 = x3.n.sum()
                    late = x3.net.sum() / n3 if n3 else float("nan")
                    print(f"| {nm} | {dirn} | {geom.split(':')[1]}x | {n:,} | {w / n:.0%} | {need:.0%} | {x0.gross.sum() / n:+.2f} | **{m:+.2f}** | "
                          f"{m - hw:+.2f} to {m + hw:+.2f} | {x0.net_o.sum() / n:+.2f} | {late:+.2f} | {int(yy.sum())} of {len(yy)} |")
    # ---- 3. scorecard
    print("\n\n## 3. Scorecard\n")
    for cap_name in ("all", "best"):
        e = ev[(ev.cap == cap_name) & (ev.lat == 0)].groupby(["fam", "hz"]).agg(n=("n", "sum"), s=("net_atr", "sum"), s2=("net2_atr", "sum")).reset_index()
        e = e[e.n >= 30]
        stats = [_mean_ci(r.n, r.s, r.s2) for r in e.itertuples()]
        e["m"], e["hw"] = [s[0] for s in stats], [s[1] for s in stats]
        # both directions: followed (net = m) and faded (net = -gross - spread)
        g = ev[(ev.cap == cap_name) & (ev.lat == 0)].groupby(["fam", "hz"]).agg(n=("n", "sum"), g=("g_atr", "sum"), c=("c_atr", "sum")).reset_index()
        g["fade"] = -g.g / g.n - g.c / g.n
        print(f"- event study ({cap_name}): {len(e)} cells (signal x horizon); followed net above zero in {int((e.m > 0).sum())}, "
              f"95% range entirely above zero in {int((e.m - e.hw > 0).sum())}; faded net above zero in {int((g.fade > 0).sum())}")
        b = br[(br.cap == cap_name) & (br.lat == 0)].groupby(["fam", "dirn", "geom"]).agg(n=("n", "sum"), s=("net", "sum"), s2=("net2", "sum")).reset_index()
        b = b[b.n >= 30]
        st = [_mean_ci(r.n, r.s, r.s2) for r in b.itertuples()]
        b["m"], b["hw"] = [s[0] for s in st], [s[1] for s in st]
        print(f"- bracket trades ({cap_name}): {len(b)} cells; after-spread average above zero in {int((b.m > 0).sum())}, "
              f"95% range entirely above zero in {int((b.m - b.hw > 0).sum())}")
        top = b.sort_values("m", ascending=False).head(3)
        print("  - best three: " + "; ".join(f"{r.fam} {r.dirn} {r.geom}: {r.m:+.3f} ({r.m - r.hw:+.3f} to {r.m + r.hw:+.3f}, {r.n:,} trades)" for r in top.itertuples()))
    ex = ev[(ev.sym == "EURUSD") & (ev.cap == "all") & (ev.lat == 0) & (ev.hz == 5)].groupby("fam").agg(n=("n", "sum"), g=("g_px", "sum"))
    print("\nEURUSD example, average move with the signal over 5 minutes, in pips (spread 0.8): " +
          "; ".join(f"{k} {v.g / v.n / 0.0001:+.2f}" for k, v in ex.iterrows()))


def chart(path, outdir):
    """One phone-sized PNG: the share of right direction calls needed to pay the spread against the best any signal managed."""
    import textwrap
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    ev, _ = pd.read_pickle(path)
    need, best = [], []
    for hz in HOR:
        x = ev[(ev.cap == "best") & (ev.lat == 0) & (ev.hz == hz)]
        n = x.n.sum()
        mv, sp = x.abs_atr.sum() / n, x.c_atr.sum() / n
        gg = x.groupby("fam")[["n", "up", "dn"]].sum()
        need.append(100 * (0.5 + sp / (2 * mv)))
        best.append(100 * max((gg.up / gg.n).max(), (gg.dn / gg.n).max()))
    SURFACE, INK, INK2, GRID = "#ffffff", "#191919", "#666666", "#ececec"
    BLUE, ORANGE = "#257de0", "#f47230"
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 11, "axes.edgecolor": GRID, "axes.labelcolor": INK2,
                         "xtick.color": INK2, "ytick.color": INK2, "axes.spines.top": False, "axes.spines.right": False,
                         "axes.spines.left": False, "figure.facecolor": SURFACE, "axes.facecolor": SURFACE})
    os.makedirs(outdir, exist_ok=True)
    fig = plt.figure(figsize=(5.4, 5.7), dpi=220)
    ax = fig.add_axes([0.13, 0.2, 0.5, 0.53])
    xs = np.arange(len(HOR))
    ax.axvspan(-0.45, 4.45, color=GRID, alpha=0.55, lw=0, zorder=0)
    ax.text(2.0, 48.75, "scalping range", ha="center", va="bottom", fontsize=9.2, color=INK2)
    ax.axhline(50, color=INK2, lw=1.4, dashes=(6, 4), zorder=1)
    ax.text(5.0, 50.25, "coin flip", ha="left", va="bottom", fontsize=9.2, color=INK2)
    ax.plot(xs, need, color=ORANGE, lw=2.4, solid_capstyle="round", solid_joinstyle="round", zorder=3)
    ax.plot(xs, best, color=BLUE, lw=2.4, solid_capstyle="round", solid_joinstyle="round", zorder=4)
    for ys, col in ((need, ORANGE), (best, BLUE)):
        ax.plot([xs[0]], [ys[0]], marker="o", ms=7, color=col, mec=SURFACE, mew=1.6, zorder=5)
        ax.plot([xs[-1]], [ys[-1]], marker="o", ms=7, color=col, mec=SURFACE, mew=1.6, zorder=5)
    ax.text(xs[0] + 0.15, need[0] + 0.5, f"{need[0]:.0f}%", fontsize=10, color=INK, ha="left", va="bottom")
    ax.text(xs[0] + 0.15, best[0] + 0.55, f"{best[0]:.0f}%", fontsize=10, color=INK, ha="left", va="bottom")
    ax.set_xlim(-0.45, 8.45)
    ax.set_ylim(48.5, 70)
    ax.set_xticks(xs, ["1m", "3m", "5m", "10m", "15m", "30m", "1h", "2h", "4h"], fontsize=8.2)
    ax.set_yticks(range(50, 71, 5), [f"{v}%" for v in range(50, 71, 5)], fontsize=10)
    ax.yaxis.grid(True, color=GRID, lw=1)
    ax.set_axisbelow(True)
    ax.tick_params(axis="y", length=0)
    ax.set_xlabel("How long the trade is held", fontsize=10.2)
    def tag(y, text, col):
        ax.plot([8.62, 8.9], [y, y], color=col, lw=2.4, solid_capstyle="round", clip_on=False)
        ax.text(9.05, y, textwrap.fill(text, 19), ha="left", va="center", fontsize=9.6, color=INK, linespacing=1.25, clip_on=False)
    tag(57.0, "Right calls needed just to pay the spread", ORANGE)
    tag(52.0, "Best any of the 7 signals managed", BLUE)
    fig.text(0.04, 0.965, "The shorter the trade, the more\noften you have to be right", fontsize=14.2, color=INK,
             weight="bold", ha="left", va="top", linespacing=1.2)
    fig.text(0.04, 0.865, textwrap.fill("Share of price-direction calls that must be right for the average trade to cover the spread.", 62),
             fontsize=9.6, color=INK2, ha="left", va="top", linespacing=1.35)
    fig.text(0.04, 0.02, textwrap.fill("9 markets, 2020-2026, 1-minute data, order at the next minute, spread at most 15% of a "
                                        "5-minute ATR (the best case). Signals: breakouts, Bollinger, opening range, pullback, spike; "
                                        "followed or faded.", 64), fontsize=8.4, color=INK2, ha="left", va="bottom")
    fig.savefig(f"{outdir}/scalp_accuracy_vs_hold.png")
    plt.close(fig)
    print(f"chart written to {outdir}/scalp_accuracy_vs_hold.png  needed {[round(v, 1) for v in need]}  best {[round(v, 1) for v in best]}")


if __name__ == "__main__":
    if sys.argv[1] == "report":
        report(sys.argv[2])
        sys.exit()
    if sys.argv[1] == "chart":
        chart(sys.argv[2], sys.argv[3])
        sys.exit()
    t0 = time.time()
    with Pool(min(len(SYMS), 4)) as pool:
        parts = pool.map(run, SYMS, chunksize=1)
    ev = pd.concat([p[0] for p in parts], ignore_index=True)
    br = pd.concat([p[1] for p in parts], ignore_index=True)
    pd.to_pickle((ev, br), OUT)
    print(f"done {time.time() - t0:.0f}s, {len(ev)} event rows, {len(br)} bracket rows -> {OUT}")
