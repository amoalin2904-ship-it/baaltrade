"""Read-only study: TJR's "Boot Camp" execution plan, coded from ten of his lessons (trading plan, execution x3,
daily bias x3, taking profits, stop losses, backtesting), as pasted in by the owner.

    DATA1M=<folder with SYMBOL.pkl 1-minute bars> python scripts/tjr_rules_study.py [SYMBOLS|all] out.pkl
    TJR_K=3 python scripts/tjr_rules_study.py report out.pkl
    TJR_K=3 python scripts/tjr_rules_study.py chart out.pkl DIR
    DATA1M=... python scripts/tjr_rules_study.py placebo EURUSD,XAUUSD,NAS100 control.pkl      # coin-flip control

What the lessons say (paraphrased) and how each rule is coded.  The rules below were written before the first full run.
Afterwards three things were changed, each because a check showed an ERROR IN THE SIMULATOR, not to improve a result,
and each made the strategy look better, not worse: (1) the stop must be at least K=3 x the recent 1-minute range (see
"control"); (2) a limit order is skipped if the market is already through it when it goes live; (3) a setup is dead if the
stop level traded after the break.  The headline's sweep type was changed from "swing" to "htf" before any full-run
result.  Every variant is reported, good or bad.

 bias     Daily-bias lessons: the bias is the daily market structure (the last daily break of structure), read top-down from
          the weekly; the 4H and 1H should agree where possible; higher charts hold higher power; trade only with the bias.
          -> "none" (both ways), "d1" = daily structure (2-bar fractals on 17:00-17:00 ET daily candles, last CLOSED candle),
          "d1+h4" = the 4H structure agrees too, "d1+w1" = the weekly structure (2-bar fractals) agrees too.
 window   Trading-plan lesson: "I take a trade within the first hour and a half of the New York Stock Exchange open."
          -> the entry (market order or limit fill) must come 09:30-11:00 ET; the sweep and the break may come from 08:00 ET.
 sweep    Execution lessons: a liquidity sweep = a high or low taken out, including the highs and lows of a higher chart.
          -> "htf": a bar trades beyond the last confirmed 3-bar swing low (long) / high (short) of the chart one above the
          execution chart (the same chart the first target uses), not older than 24 h.  "swing": the same on the execution
          chart itself (on a 1-minute chart that is a micro level).  "ovn": beyond the overnight range (17:00-08:00 ET).
 break    a close beyond the last swing point before the sweep extreme (3-bar fractal, known 3 bars later, not older than
          3 hours when the sweep starts), before 11:00 ET.
 invalid  A setup is dead once price trades through the stop level after the break and before the order is live.
 entry    The four entries of the execution lessons: "bos" = market order 3 minutes after the break bar closes; "ob" = limit
          at the top of the order block (body of the last down candle in the 4 bars ending at the sweep extreme); "fvg" =
          limit at the near edge of the newest fair value gap (>= 0.10 ATR of the chart) in the leg; "any" = the nearer of
          the two.  "+disc" = only when the entry sits in the discount half (longs) / premium half (shorts) of the leg from
          the sweep extreme to its top (equilibrium).  A limit order is live from 09:30 (or the break + 3 minutes) to 11:00
          ET and is cancelled if the first target trades first.  It only counts if the market is still above it (below it
          for shorts) when it goes live: the first version "filled" already-marketable orders at a price that was no longer
          there, a bug found with the control.
 stop     Stop-loss lesson: above the liquidity sweep plus the spread.  -> the sweep extreme -/+ one round-trip spread.
 target   Taking-profits lesson: the first target is the next draw on liquidity on the chart one above the execution chart,
          at least 1R away; "three or four take profits", "I take partials".  "liq1" = all at the first draw; "liq3" =
          thirds at the first three draws (0.5R apart at least, within 10R, stop never moved); "2R" = fixed, for comparison.
          Draws = untouched 3-bar swing highs / lows of the higher chart (last 48 h) and the previous day's high / low.
 trades   Trading-plan lesson: one trade a day -> the first completed setup per market, chart and sweep type; with a bias,
          the setup in the bias direction.
 filters  stop at least 2 spreads and at most 4 ATR(1H) wide; and at least K times the average 1-minute high-low range of
          the 60 minutes before the order (K=3, from the control).
 control  The first run on EURUSD showed a simulator bias: with tight stops most trades were "stopped" in their own fill
          minute.  A coin-flip control runs random orders (random time in the window, stop = K x the noise, 2R target, limit
          0.5-3 stops below the price or a market order) through the same walk(); a fair simulator reads 0R.  K is the
          smallest value where the control reads 0R within +-0.03R (market orders always did; limit orders from K=3), chosen
          WITHOUT looking at any strategy result.
 exit     stop first when one minute touches both; the fill minute can only stop out; open at 16:00 ET -> closed.
 costs    the COSTS table (round-trip spread).
 headline named before the full run: 5m chart, "htf" sweep (15m highs/lows), bias d1, entry any+disc, target liq3.
Not testable here: the news rules (no calendar), the judgement calls in the lessons, US30 and the S&P 500 (no data).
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
SYMS = sys.argv[1].split(",") if len(sys.argv) > 1 and sys.argv[1] not in ("all", "report", "chart") else ALL
OUT = sys.argv[2] if len(sys.argv) > 2 else "rules_rows.pkl"
TZ = "America/New_York"
TFS = {"1m": 1, "5m": 5, "15m": 15}
HTF = {"1m": "5m", "5m": "15m", "15m": "1h"}              # the chart one above the execution chart
MIN = 60_000_000_000
HOUR = 60 * MIN
BIG = 10 ** 9
DELAY = int(os.environ.get("TJR_DELAY", 3))               # minutes from the break bar closing to the order
SW = 3                                                     # fractal length (same as the 1H model)
DAILY_N = int(os.environ.get("TJR_DN", 2))                 # daily / weekly fractal length
BUF_MODE = os.environ.get("TJR_BUF", "spread")             # stop buffer: one spread, or "atr" = 0.1 ATR(1H)
WIN0 = tuple(int(x) for x in os.environ.get("TJR_WIN", "09:30").split(":"))   # entry window start (ET)
FVG_ATR = 0.10
LOOK_MIN = 180
AGE_MIN = 24 * 60
LIQ_HOURS = 48
MAX_RR = 10.0
GAP_R = 0.5
MIN_RISK_SPREADS = 2.0
MAX_RISK_ATR = 4.0
ENTRIES = ("bos", "ob", "fvg", "any")
TARGETS = ("2R", "liq1", "liq3")
HEADLINE = ("5m", "htf", "d1", "any+disc", "liq3")
KMIN = float(os.environ.get("TJR_K", 0))                   # stop >= KMIN x recent 1-minute range (set from the control)
POOLS = ("htf", "swing", "ovn")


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


def latest(flag, N):
    """Index of the newest pivot already confirmed (pivot bar + SW <= t) at every bar t; -1 before the first."""
    idx = np.flatnonzero(flag)
    arr = np.full(N, -1, dtype=np.int64)
    conf = idx + SW
    keep = conf < N
    arr[conf[keep]] = idx[keep]
    return np.maximum.accumulate(arr)


def local_ns(days, hh, mm, shift=0):
    """UTC ns of hh:mm New York time on each date (+ shift calendar days); NaT -> negative number."""
    loc = (days + pd.Timedelta(days=shift) + pd.Timedelta(hours=hh, minutes=mm)).tz_localize(TZ, ambiguous="NaT", nonexistent="NaT")
    return loc.tz_convert("UTC").values.astype("datetime64[ns]").astype("int64")


def make_bt(b, mins):
    bo, bh, bl, bc = (b[k].values for k in ("open", "high", "low", "close"))
    N = len(bo)
    M = {1: (bo, bh, bl, bc), -1: (-bo, -bl, -bh, -bc)}
    P = {}
    for sg in (1, -1):
        sh, sl = pivots(M[sg][1], M[sg][2])
        P[sg] = dict(ph=np.flatnonzero(sh), lph=latest(sh, N), lpl=latest(sl, N))
    ts = ns(b.index)
    return dict(ts=ts, close=ts + mins * MIN, mins=mins, a=atr(b, 14), M=M, P=P)


def day_week_structure(m1):
    """Daily (17:00-17:00 ET) and weekly structure trends with the time each candle closes."""
    loc = m1[["open", "high", "low", "close"]].copy()
    loc.index = loc.index.tz_convert(TZ)
    agg = {"open": "first", "high": "max", "low": "min", "close": "last"}
    d = loc.resample("1D", offset="17h").agg(agg).dropna()
    d_end = ns(d.index + pd.Timedelta(days=1))
    tr_d = market_structure(d, DAILY_N).trend
    w = d.copy()
    w.index = w.index + pd.Timedelta(hours=7)
    w = w.resample("W-FRI").agg(agg).dropna()
    w_end = ns(w.index + pd.Timedelta(hours=17))
    tr_w = market_structure(w, DAILY_N).trend
    return d_end, tr_d, w_end, tr_w


def tr_at(T, end_ns, tr):
    j = int(np.searchsorted(end_ns, T, side="right")) - 1
    return int(tr[j]) if j >= 0 else 0


def htf_levels(bt, hb, sg):
    """Per execution bar: level of the newest confirmed swing low (long space) of the higher chart, NaN if older than 24 h."""
    n = len(hb["ts"])
    kc = np.searchsorted(hb["close"], bt["ts"], side="right") - 1          # last higher bar fully closed when the bar opens
    p = hb["P"][sg]["lpl"][np.clip(kc, 0, n - 1)]
    pc = np.clip(p, 0, n - 1)
    lv = hb["M"][sg][2][pc].astype(float)
    lv[(kc < 0) | (p < 0) | (bt["ts"] - hb["ts"][pc] > AGE_MIN * MIN)] = np.nan
    return lv


def find_setup(bt, sg, pool, k0, k1, Lp):
    """First sweep -> break of structure on the execution chart, in 'long space' (shorts are mirrored)."""
    o, h, l, c = bt["M"][sg]
    ph, lpl = bt["P"][sg]["ph"], bt["P"][sg]["lpl"]
    look, age = LOOK_MIN // bt["mins"], AGE_MIN // bt["mins"]
    ext_i, ext_v, ks = -1, 0.0, -1
    for t in range(k0, k1):
        if ext_i < 0:
            if pool == "htf":
                lv = bt["LV"][sg][t]
                if lv != lv:
                    continue
            elif pool == "swing":
                p = lpl[t - 1]
                if p < 0 or t - p > age:
                    continue
                lv = l[p]
            else:
                lv = Lp
            if l[t] < lv:
                ext_i, ext_v, ks = t, l[t], t
            continue
        if l[t] < ext_v:
            ext_i, ext_v = t, l[t]
            continue
        n_ = int(np.searchsorted(ph, min(ext_i - 1, t - SW), side="right"))
        if n_ == 0:
            continue
        p = ph[n_ - 1]
        if p >= ks - look and c[t] > h[p]:
            return dict(ks=ks, ext_i=ext_i, ext_v=ext_v, kb=t)
    return None


def find_gap(bt, sg, ext_i, kb):
    o, h, l, c = bt["M"][sg]
    a = bt["a"]
    for j in range(kb, ext_i + 1, -1):
        g = l[j] - h[j - 2]
        if g > 0 and g >= FVG_ATR * a[j]:
            return j
    return -1


def find_ob(bt, sg, ext_i):
    o, h, l, c = bt["M"][sg]
    for i in range(ext_i, max(ext_i - 4, -1), -1):
        if c[i] < o[i]:
            return o[i]
    return None


def tp_levels(hb, sg, T, P):
    """Untouched swing highs (long space) of the higher chart above P, known at time T, last 48 hours."""
    kc = int(np.searchsorted(hb["close"], T, side="right")) - 1
    if kc < 0:
        return []
    ph = hb["P"][sg]["ph"]
    H = hb["M"][sg][1]
    a = int(np.searchsorted(ph, max(kc - LIQ_HOURS * 60 // hb["mins"], 0), side="left"))
    b = int(np.searchsorted(ph, kc - SW, side="right"))
    out = []
    for p in ph[a:b]:
        lv = H[p]
        if lv > P and H[p + 1:kc + 1].max() < lv:
            out.append(lv)
    return out


def pick_legs(levels, P, risk, n):
    legs, thr = [], P + 1.0 * risk
    for lv in levels:
        if lv < thr:
            continue
        if lv - P > MAX_RR * risk:
            break
        legs.append(lv)
        thr = lv + GAP_R * risk
        if len(legs) == n:
            break
    return legs


def walk(h1, l1, c1, P, st, legs, risk, i_o, fe, end, market):
    """Enter at P (market at minute i_o, or a limit order live from i_o to fe), then manage the legs.  None = no trade."""
    if market:
        i_f = i_o
    else:
        kf = first(l1[i_o:fe] <= P)
        if kf == BIG or first(h1[i_o:fe] >= legs[0]) <= kf:     # never filled, or the first target traded first
            return None
        i_f = i_o + kf
    if i_f >= end - 1:
        return None
    k_stop = first(l1[i_f:end] <= st)
    w, tot, k_last = 1.0 / len(legs), 0.0, 0
    k_tp = []
    for tp in legs:
        k = first(h1[i_f + 1:end] >= tp)
        k_tp.append(k + 1 if k != BIG else BIG)
    for tp, k in zip(legs, k_tp):
        if k < k_stop:                                          # reached before the stop (a tie goes to the stop)
            tot += w * (tp - P) / risk
            k_last = max(k_last, k)
        elif k_stop < BIG:
            tot -= w
            k_last = max(k_last, k_stop)
        else:
            tot += w * (c1[end - 1] - P) / risk
            k_last = end - 1 - i_f
    hit1 = k_tp[0] < k_stop
    status = "win" if hit1 else ("loss" if k_stop < BIG else "timeout")
    return status, tot, i_f, k_last, hit1


def trade_rows(X, bt, hb, name, pool, s):
    sg, kb, ext_i, ext_v = s["sg"], s["kb"], s["ext_i"], s["ext_v"]
    o, h, l, c = bt["M"][sg]
    t1, (oo, hh, ll, cc), cost, a1h = X["t1"], X["A1"][sg], X["cost"], X["a1h"]
    T_ord = int(bt["ts"][kb]) + bt["mins"] * MIN + DELAY * MIN
    j = find_gap(bt, sg, ext_i, kb)
    P_ob = find_ob(bt, sg, ext_i)
    cands = {"fvg": l[j] if j >= 0 else None, "ob": P_ob}
    have = [v for v in cands.values() if v is not None]
    cands["any"] = max(have) if have else None
    eq = (ext_v + h[ext_i:kb + 1].max()) / 2
    st = ext_v - (cost if BUF_MODE == "spread" else 0.1 * a1h)
    i_t = int(np.searchsorted(t1, T_ord))
    i_b = int(np.searchsorted(t1, T_ord - DELAY * MIN))
    pd_lv = None
    if np.isfinite(X["PDH"]):
        pd_lv = X["PDH"] if sg == 1 else -X["PDL"]
    out = []
    for en in ENTRIES:
        market = en == "bos"
        if market:
            if not (X["T930"] <= T_ord < X["T11"]):
                continue
            i_o, fe = i_t, i_t + 1
            if i_o >= X["end1"] - 30 or t1[i_o] - T_ord > 30 * MIN:
                continue
            P = oo[i_o]
        else:
            P = cands[en]
            if P is None:
                continue
            t_live = max(T_ord, X["T930"])
            i_o, fe = int(np.searchsorted(t1, t_live)), X["i_w1"]
            if i_o >= fe or i_o >= X["end1"] - 30 or t1[i_o] - t_live > 30 * MIN:
                continue
            if cc[i_o - 1] <= P:                      # the market is already at or through the limit: it cannot rest, skip
                continue
        risk = P - st
        if risk < MIN_RISK_SPREADS * cost or risk > MAX_RISK_ATR * a1h or i_o < 60:
            continue
        if i_o > i_b and ll[i_b:i_o].min() <= st:     # the stop level already traded after the break: the setup is dead
            continue
        noise = (X["cs"][i_o] - X["cs"][i_o - 60]) / 60
        if not noise > 0:
            continue
        levels = tp_levels(hb, sg, T_ord, P)
        if pd_lv is not None and pd_lv > P and hh[X["ip1"]:i_t].max() < pd_lv:
            levels.append(pd_lv)
        levels = sorted(set(levels))
        for tg in TARGETS:
            legs = [P + 2.0 * risk] if tg == "2R" else pick_legs(levels, P, risk, 1 if tg == "liq1" else 3)
            if not legs:
                continue
            res = walk(hh, ll, cc, P, st, legs, risk, i_o, fe, X["end1"], market)
            if res is None:
                continue
            status, r, i_f, k, tp1 = res
            out.append(dict(sym=X["sym"], tf=name, pool=pool, dir=sg, first=s["first"], b_d1=X["bd"] == sg, b_h4=X["b4"] == sg,
                            b_w1=X["bw"] == sg, entry=en, disc_ok=bool(P <= eq), target=tg, day=int(X["T8"]),
                            t_in=int(t1[i_f]), t_out=int(t1[i_f + k]), risk_atr=risk / a1h, risk_noise=risk / noise, cost_r=cost / risk,
                            rr1=(legs[0] - P) / risk, n_legs=len(legs), r_gross=r, r_net=r - cost / risk, exit=status, tp1=bool(tp1),
                            t_sweep=int(bt["ts"][s["ks"]]), t_bos=int(bt["ts"][kb]), ext=sg * ext_v, P=sg * P, st=sg * st,
                            tp1_lv=sg * legs[0], eq=sg * eq))
    return out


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
    d_end, tr_d, w_end, tr_w = day_week_structure(m1)
    cs = np.concatenate([[0.0], np.cumsum(h1_ - l1_)])
    B = {"1m": make_bt(m1, 1), "5m": make_bt(resample(m1, "5m"), 5), "15m": make_bt(resample(m1, "15m"), 15), "1h": make_bt(hr, 60)}
    for name in TFS:
        B[name]["LV"] = {sg: htf_levels(B[name], B[HTF[name]], sg) for sg in (1, -1)}
    d0 = pd.Timestamp(t1[0], tz="UTC").tz_convert(TZ).normalize().tz_localize(None)
    d1 = pd.Timestamp(t1[-1], tz="UTC").tz_convert(TZ).normalize().tz_localize(None)
    days = pd.date_range(d0, d1, freq="D")
    days = days[days.dayofweek < 5]
    T17p, T17c = local_ns(days, 17, 0, -1), local_ns(days, 17, 0)
    T08, T930, T11, T16 = local_ns(days, 8, 0), local_ns(days, *WIN0), local_ns(days, 11, 0), local_ns(days, 16, 0)
    rows, fun = [], {}
    for i in range(1, len(days)):
        if min(T17p[i], T17p[i - 1], T17c[i - 1], T08[i], T930[i], T11[i], T16[i]) < 0:
            continue
        ia0, ia1 = np.searchsorted(t1, [T17p[i], T08[i]])
        if ia1 - ia0 < 300:
            continue
        H0, L0 = h1_[ia0:ia1].max(), l1_[ia0:ia1].min()
        ip0, ip1 = (int(x) for x in np.searchsorted(t1, [T17p[i - 1], T17c[i - 1]]))
        PDH, PDL = (h1_[ip0:ip1].max(), l1_[ip0:ip1].min()) if ip1 - ip0 >= 600 else (np.nan, np.nan)
        jh = int(np.searchsorted(hr_close, T930[i], side="right")) - 1
        if jh < 20 or not np.isfinite(a_hr[jh]):
            continue
        X = dict(sym=sym, t1=t1, A1=A1, cs=cs, cost=cost, a1h=a_hr[jh], PDH=PDH, PDL=PDL, ip1=ip1, T8=T08[i], T930=T930[i], T11=T11[i],
                 i_w1=int(np.searchsorted(t1, T11[i])), end1=int(np.searchsorted(t1, T16[i])),
                 bd=tr_at(T930[i], d_end, tr_d), b4=tr_at(T930[i], h4_close, tr4), bw=tr_at(T930[i], w_end, tr_w))
        for name in TFS:
            bt = B[name]
            k0, k1 = (int(x) for x in np.searchsorted(bt["ts"], [T08[i], T11[i]]))
            for pool in POOLS:
                f = fun.setdefault((pool, name), dict(days=0, setups=0))
                f["days"] += 1
                cands = []
                for sg in (1, -1):
                    s = find_setup(bt, sg, pool, k0, k1, L0 if sg == 1 else -H0)
                    if s:
                        s["sg"] = sg
                        cands.append(s)
                f["setups"] += len(cands)
                for s in cands:
                    s["first"] = len(cands) == 1 or bt["ts"][s["kb"]] < min(bt["ts"][x["kb"]] for x in cands if x is not s)
                    rows += trade_rows(X, bt, B[HTF[name]], name, pool, s)
    out = pd.DataFrame(rows)
    fun = pd.DataFrame([dict(sym=sym, pool=k[0], tf=k[1], **v) for k, v in fun.items()])
    print(f"{sym}: {len(out)} rows, {time.time() - t0:.0f}s", flush=True)
    return out, fun


def placebo(args):
    """Coin-flip control: random orders through the same walk().  Mean gross R should be 0 if the simulator is unbiased."""
    sym, seed = args
    m1 = pd.read_pickle(f"{D}/{sym}.pkl")
    m1 = m1[~m1.index.duplicated()].sort_index()
    t1 = ns(m1.index)
    o1, h1_, l1_, c1_ = (m1[k].values for k in ("open", "high", "low", "close"))
    cs = np.concatenate([[0.0], np.cumsum(h1_ - l1_)])
    d0 = pd.Timestamp(t1[0], tz="UTC").tz_convert(TZ).normalize().tz_localize(None)
    d1 = pd.Timestamp(t1[-1], tz="UTC").tz_convert(TZ).normalize().tz_localize(None)
    days = pd.date_range(d0, d1, freq="D")
    days = days[days.dayofweek < 5]
    T930, T11, T16 = local_ns(days, 9, 30), local_ns(days, 11, 0), local_ns(days, 16, 0)
    rs = np.random.default_rng(seed)
    rows = []
    for i in range(len(days)):
        if min(T930[i], T11[i], T16[i]) < 0:
            continue
        i0, i1, ie = (int(x) for x in np.searchsorted(t1, [T930[i], T11[i], T16[i]]))
        if i0 < 120 or i1 - i0 < 60 or ie - i1 < 60:
            continue
        for _ in range(4):
            io = int(rs.integers(i0, i0 + 60))
            noise = (cs[io] - cs[io - 60]) / 60
            if not noise > 0:
                continue
            u = rs.uniform(0.5, 3.0)
            for K in (1, 2, 3, 4, 6, 8, 12, 16):
                r = K * noise
                for kind in ("market", "limit"):
                    P = o1[io] if kind == "market" else c1_[io - 1] - u * r
                    res = walk(h1_, l1_, c1_, P, P - r, [P + 2 * r], r, io, io + 1 if kind == "market" else i1, ie, kind == "market")
                    if res is not None:
                        rows.append((sym, K, kind, res[1], res[0] == "loss" and res[3] == 0, res[0]))
    return pd.DataFrame(rows, columns=["sym", "K", "kind", "r_gross", "same_min", "exit"])


def summarise(d, split, rng):
    def ci(v):
        m = np.array([rng.choice(v, len(v)).mean() for _ in range(300)])
        return np.percentile(m, [2.5, 97.5])

    def need(x):
        w = x.tp1
        if w.all() or not w.any():
            return np.nan
        W, N = x.loc[w, "r_net"].mean(), x.loc[~w, "r_net"].mean()
        return -N / (W - N)

    lo, hi = ci(d.r_net.values)
    a, b = d[d.t_in < split], d[d.t_in >= split]
    single = d.n_legs.max() == 1
    return dict(n=len(d), win=d.tp1.mean(), need=need(d) if single else np.nan, gross=d.r_gross.mean(), net=d.r_net.mean(),
                lo=lo, hi=hi, a=a.r_net.mean() if len(a) else np.nan, na=len(a), b=b.r_net.mean() if len(b) else np.nan,
                nb=len(b), cost=d.cost_r.mean())


def bias_sets(d):
    return {"none": d[d["first"]], "d1": d[d.b_d1], "d1+h4": d[d.b_d1 & d.b_h4], "d1+w1": d[d.b_d1 & d.b_w1]}


def load(path):
    d, fun = pd.read_pickle(path)
    for c in ("t_in", "t_out"):
        d[c] = pd.to_datetime(d[c], unit="ns", utc=True)
    return d, fun


def variants(d, min_n, split, rng):
    res = []
    for bname, bd in bias_sets(d).items():
        for (tf, pool, en, tg), g in bd.groupby(["tf", "pool", "entry", "target"], sort=False):
            vs = [(en, g)] + ([(en + "+disc", g[g.disc_ok])] if en != "bos" else [])
            for label, x in vs:
                for sname, sub in (("every", x), ("best", x[x.cost_r <= 0.15])):
                    if len(sub) >= min_n:
                        res.append(dict(tf=tf, pool=pool, bias=bname, entry=label, target=tg, set=sname, **summarise(sub, split, rng)))
    return pd.DataFrame(res)


def report(path, min_n=100):
    d, fun = load(path)
    raw = d
    print("Real trades, 2R target, one trade a day, no bias filter: gross R (before spread) by stop size in units of the recent 1-minute range\n"
          "(compare the coin-flip control: market -0.01..+0.01, limit -0.06 at K 1-2, about 0 from K 3):")
    g = raw[(raw.target == "2R") & raw["first"]].copy()
    g["K"] = pd.cut(g.risk_noise, [0, 1, 2, 3, 4, 6, 10, 1e9], labels=["<1", "1-2", "2-3", "3-4", "4-6", "6-10", "10+"])
    g["kind"] = np.where(g.entry == "bos", "market", "limit")
    print(g.groupby(["kind", "K"], observed=True).agg(n=("r_gross", "size"), win=("tp1", "mean"), gross=("r_gross", "mean")).round(3).unstack("kind").to_string())
    d = d[d.risk_noise >= KMIN]
    print(f"\nNoise filter: stop >= {KMIN:g} x the recent 1-minute range keeps {len(d):,} of {len(raw):,} rows")
    split = pd.Timestamp("2024-01-01", tz="UTC")
    rng = np.random.default_rng(1)
    print("Funnel (market-days -> completed sweep + break of structure, both directions counted):")
    print(fun.groupby(["pool", "tf"])[["days", "setups"]].sum().to_string())
    r = variants(d, min_n, split, rng)
    r.to_pickle(path.replace(".pkl", "_summary.pkl"))
    for label in ("every", "best"):
        s = r[r.set == label]
        print(f"\n[{label} trade] {len(s)} variants with >= {min_n} trades: net above zero {int((s.net > 0).sum())}, "
              f"95% range above zero {int((s.lo > 0).sum())}, positive in BOTH halves {int(((s.a > 0) & (s.b > 0)).sum())}; "
              f"gross above zero {int((s.gross > 0).sum())}; net range {s.net.min():+.3f} to {s.net.max():+.3f}")
    ht, hp, hb, he, hg = HEADLINE
    print("\nHEADLINE (named before the first run):", HEADLINE)
    h = r[(r.tf == ht) & (r.pool == hp) & (r.bias == hb) & (r.entry == he) & (r.target == hg)]
    print(h.round(3).to_string(index=False))
    cols = ["tf", "pool", "bias", "entry", "target", "n", "win", "need", "gross", "net", "lo", "hi", "a", "na", "b", "nb", "cost"]
    for label in ("every", "best"):
        s = r[r.set == label].sort_values("net", ascending=False)
        print(f"\nTop 10 by net R, {label} trade:\n" + s[cols].head(10).round(3).to_string(index=False))
        print(f"\nBottom 3 by net R, {label} trade:\n" + s[cols].tail(3).round(3).to_string(index=False))
    # selection test
    print()
    for label in ("every", "best"):
        s = r[(r.set == label) & (r.na >= 50) & (r.nb >= 50)]
        top = s.sort_values("a", ascending=False).head(5)
        print(f"[selection test, {label}] {len(s)} variants with >=50 trades in both halves; rank correlation of the halves "
              f"{s.a.rank().corr(s.b.rank()):.2f}; top 5 picked on 2020-23: {top.a.mean():+.3f} then, {top.b.mean():+.3f} in 2024-26; "
              f"all variants {s.a.mean():+.3f} then, {s.b.mean():+.3f} later")
    # what each rule adds: matched variants, every-trade set
    e = r[r.set == "every"].set_index(["tf", "pool", "bias", "entry", "target"]).net
    def paired(name, a, b, level):
        pairs = []
        for k, v in e.items():
            if k[level] == a:
                k2 = list(k); k2[level] = b; k2 = tuple(k2)
                if k2 in e.index:
                    pairs.append(e[k2] - v)
        if pairs:
            print(f"  {name:<42} {np.mean(pairs):+.3f}R  ({len(pairs)} matched pairs, {np.mean(np.array(pairs) > 0):.0%} better)")
    print("\nWhat each rule adds (average change in net R per trade over matched versions, every-trade set):")
    paired("daily bias d1 instead of none", "none", "d1", 2)
    paired("d1+h4 instead of d1", "d1", "d1+h4", 2)
    paired("d1+w1 instead of d1", "d1", "d1+w1", 2)
    for en in ("ob", "fvg", "any"):
        paired(f"discount filter on {en}", en, en + "+disc", 3)
    for en in ("ob", "fvg", "any"):
        paired(f"{en} retrace instead of market entry", "bos", en, 3)
    paired("liq1 target instead of 2R", "2R", "liq1", 4)
    paired("liq3 (thirds) instead of liq1", "liq1", "liq3", 4)
    paired("5m chart instead of 1m", "1m", "5m", 0)
    paired("15m chart instead of 5m", "5m", "15m", 0)
    paired("overnight pool instead of swing sweep", "swing", "ovn", 1)
    # headline detail
    x = bias_sets(d)[hb]
    x = x[(x.tf == ht) & (x.pool == hp) & (x.target == hg) & (x.entry == he.split("+")[0])]
    x = x[x.disc_ok] if "+disc" in he else x
    print("\nHeadline by market:\n" + x.groupby("sym").agg(trades=("r_net", "size"), tp1=("tp1", "mean"), gross=("r_gross", "mean"),
                                                          net=("r_net", "mean")).round(3).to_string())
    yr = x.groupby(x.t_in.dt.year)
    print("\nHeadline by year: " + ", ".join(f"{y} {v:+.2f} ({n})" for (y, v), n in zip(yr.r_net.mean().items(), yr.size())))
    dr = x.groupby("dir")
    print("Long vs short (headline): " + ", ".join(f"{('long' if k == 1 else 'short')} {v:+.3f} ({n})" for (k, v), n in zip(dr.r_net.mean().items(), dr.size())))


def chart(path, outdir):
    """One picture: every version's average result per trade after the spread, with its 95% range."""
    import textwrap
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    r = pd.read_pickle(path.replace(".pkl", "_summary.pkl"))
    s = r[(r.set == "every") & (r.n >= 150)].sort_values("net").reset_index(drop=True)
    ht, hp, hb, he, hg = HEADLINE
    hi = s.index[(s.tf == ht) & (s.pool == hp) & (s.bias == hb) & (s.entry == he) & (s.target == hg)]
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
    lw = 1.5 if n < 150 else 0.9
    ax.hlines(y, s.lo, s.hi, color="#c9c9c9", lw=lw, zorder=2)
    ax.scatter(s.net, y, s=15 if n < 150 else 7, color=BLUE, zorder=3, linewidths=0)
    if len(hi):
        k = hi[0]
        ax.hlines([k], [s.lo[k]], [s.hi[k]], color=ORANGE, lw=2.6, zorder=4)
        ax.scatter([s.net[k]], [k], s=60, color=ORANGE, edgecolors=SURFACE, linewidths=1.4, zorder=5)
        ax.text(0.30, k, "the rule set I named\nbefore the first run", fontsize=8.6, color=INK, ha="left", va="center", linespacing=1.25)
        ax.plot([max(s.hi[k], s.net[k]) + 0.012, 0.285], [k, k], color=INK2, lw=0.8)
    ax.text(0.015, n - 0.2, "break-even after spread", fontsize=8.6, color=INK2, ha="left", va="bottom")
    top = s.iloc[-1]
    ax.text(top.lo - 0.02, n - 1, f"best of {n}: {top.net:+.2f}R", fontsize=8.6, color=INK, ha="right", va="center")
    ax.text(0.03, 0.4, f"worst: {s.net[0]:+.2f}R", fontsize=8.6, color=INK, ha="left", va="center")
    ax.set_ylim(-1.5, n + 1.5)
    lim = max(0.75, float(np.ceil(max(abs(s.lo.min()), abs(s.hi.max())) * 5) / 5) + 0.05)
    ax.set_xlim(-lim, lim)
    ax.set_yticks([])
    ticks = [v for v in np.arange(-1.6, 1.61, 0.2) if abs(v) <= lim]
    ax.set_xticks(ticks, ["0" if abs(v) < 1e-9 else f"{v:+.1f}" for v in ticks], fontsize=9.4)
    ax.xaxis.grid(True, color=GRID, lw=1)
    ax.set_axisbelow(True)
    ax.tick_params(length=0)
    ax.set_xlabel("Average result per trade after the spread (R, the amount risked)", fontsize=9.4)
    above = int((s.lo > 0).sum())
    pos = int((s.net > 0).sum())
    title = (f"None of {n} versions of his\nplan reliably beats the spread" if above == 0 else f"{above} of {n} versions of his plan\nclear the spread")
    fig.text(0.05, 0.968, title, fontsize=14.2, color=INK, ha="left", va="top", linespacing=1.2)
    fig.text(0.05, 0.875, textwrap.fill(f"Each line is one version of his plan: chart (1, 5 or 15 minutes), sweep type, daily bias "
                                        f"or not, four entry types, discount rule or not, three target styles. Dot = average, line = "
                                        f"95% range. {pos} of {n} average a little above zero; {above} have a range wholly above zero.", 72),
             fontsize=8.8, color=INK2, ha="left", va="top", linespacing=1.35)
    fig.text(0.05, 0.022, textwrap.fill("Coded from ten of his Boot Camp lessons (trading plan, execution, daily bias, taking profits, "
                                        "stop losses, backtesting). New York open, first 90 minutes, stop above the sweep, targets at the "
                                        "next liquidity. 9 markets, 2020-2026, 1-minute data, retail spread. A backtest, not advice.", 84),
             fontsize=7.7, color=INK2, ha="left", va="bottom")
    os.makedirs(outdir, exist_ok=True)
    fig.savefig(f"{outdir}/tjr_rules_variants_vs_spread.png")


if __name__ == "__main__":
    if sys.argv[1] == "placebo":
        syms = sys.argv[2].split(",")
        with Pool(min(len(syms), 4)) as pool_:
            res = pool_.map(placebo, [(x, 11 + k) for k, x in enumerate(syms)], chunksize=1)
        c = pd.concat(res, ignore_index=True)
        c.to_pickle(sys.argv[3])
        g = c.groupby(["kind", "K"]).agg(n=("r_gross", "size"), gross=("r_gross", "mean"), se=("r_gross", lambda v: v.std() / np.sqrt(len(v))),
                                          same_min=("same_min", "mean"), win=("exit", lambda v: (v == "win").mean()),
                                          timeout=("exit", lambda v: (v == "timeout").mean()))
        print("Coin-flip control (all markets pooled): mean gross R of random orders, 2R target. A fair simulator reads 0.\n")
        print(g.round(3).to_string())
        print("\nBy market:")
        print(c.groupby(["sym", "kind", "K"]).r_gross.mean().unstack("K").round(3).to_string())
        sys.exit()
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
