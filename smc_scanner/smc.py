"""Smart Money Concepts primitives and the setup model.

Everything here is causal: a value at bar i only uses bars <= i, so the same code
drives the live scanner and the backtest without look-ahead.

Setup model (long; shorts are the exact mirror):
  1. HTF bias       - higher-timeframe structure is bullish (last break was up).
  2. Liquidity sweep- the pullback leg trades below a prior swing low (sell-side
                      liquidity taken / stop hunt).
  3. CHoCH / BOS    - price then closes above the last swing high: shift in
                      structure confirmed.
  4. Displacement   - the up-leg leaves at least one bullish fair-value gap (FVG).
  5. Order block    - last down-close candle before the displacement. A limit buy
                      is placed at its body top (or mid / FVG, configurable).
  6. Stop           - below the swept low / OB low plus an ATR buffer.
  7. Target         - nearest resting buy-side liquidity (unswept swing high, LTF
                      or HTF) that is at least `min_rr` R away.
Confluence (sweep, CHoCH, displacement, discount vs HTF range, kill zone, RR)
is scored 0-100 and graded A+/A/B/C.
"""
from __future__ import annotations

import dataclasses

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .config import Params
from .data import resample, tf_offset


def atr(df: pd.DataFrame, n: int = 14) -> np.ndarray:
    h, l, c = df.high.values, df.low.values, df.close.values
    pc = np.r_[c[0], c[:-1]]
    tr = np.maximum.reduce([h - l, np.abs(h - pc), np.abs(l - pc)])
    return pd.Series(tr).ewm(alpha=1 / n, adjust=False).mean().values


def find_swings(h: np.ndarray, l: np.ndarray, n: int):
    """Fractal pivots. A pivot at i is only *known* at bar i + n."""
    N = len(h)
    sh = np.zeros(N, bool)
    sl = np.zeros(N, bool)
    for i in range(n, N - n):
        if h[i] >= h[i + 1:i + n + 1].max() and h[i] > h[i - n:i].max():
            sh[i] = True
        if l[i] <= l[i + 1:i + n + 1].min() and l[i] < l[i - n:i].min():
            sl[i] = True
    return sh, sl


@dataclass
class Structure:
    sh: np.ndarray          # swing-high pivot flags
    sl: np.ndarray          # swing-low pivot flags
    trend: np.ndarray       # +1 / -1 / 0 after each bar's close
    last_hi: np.ndarray     # last confirmed swing-high price as of each bar
    last_lo: np.ndarray     # last confirmed swing-low price as of each bar
    events: list            # (bar, direction, kind, level, pivot_bar)


def market_structure(df: pd.DataFrame, n: int) -> Structure:
    h, l, c = df.high.values, df.low.values, df.close.values
    N = len(c)
    sh, sl = find_swings(h, l, n)
    trend = np.zeros(N, int)
    last_hi = np.full(N, np.nan)
    last_lo = np.full(N, np.nan)
    events = []
    t = 0
    hi_p = lo_p = None
    hi_broken = lo_broken = True
    for i in range(N):
        j = i - n
        if j >= 0:
            if sh[j]:
                hi_p, hi_broken = j, False
            if sl[j]:
                lo_p, lo_broken = j, False
        if hi_p is not None and not hi_broken and c[i] > h[hi_p]:
            events.append((i, 1, "BOS" if t == 1 else "CHoCH", h[hi_p], hi_p))
            t, hi_broken = 1, True
        if lo_p is not None and not lo_broken and c[i] < l[lo_p]:
            events.append((i, -1, "BOS" if t == -1 else "CHoCH", l[lo_p], lo_p))
            t, lo_broken = -1, True
        trend[i] = t
        if hi_p is not None:
            last_hi[i] = h[hi_p]
        if lo_p is not None:
            last_lo[i] = l[lo_p]
    return Structure(sh, sl, trend, last_hi, last_lo, events)


def mirror(df: pd.DataFrame) -> pd.DataFrame:
    """Flip prices so a bearish setup becomes a bullish one (and back)."""
    return pd.DataFrame({"open": -df.open, "high": -df.low, "low": -df.high,
                         "close": -df.close}, index=df.index)


def htf_context(df: pd.DataFrame, p: Params) -> pd.DataFrame:
    """HTF trend and dealing range, aligned to LTF bars using only *closed* HTF bars."""
    hdf = resample(df, p.htf)
    st = market_structure(hdf, p.htf_swing_len)
    ctx = pd.DataFrame({"htf_trend": st.trend, "htf_hi": st.last_hi, "htf_lo": st.last_lo},
                       index=hdf.index + tf_offset(p.htf))          # HTF close time
    ltf_close = pd.DataFrame(index=df.index + tf_offset(p.ltf))
    ltf_close["k"] = np.arange(len(df))
    m = pd.merge_asof(ltf_close.sort_index(), ctx.sort_index(), left_index=True,
                      right_index=True, direction="backward")
    m = m.set_index("k").sort_index()
    m.index = df.index
    m["htf_trend"] = m["htf_trend"].fillna(0).astype(int)
    return m


def in_killzone(ts: pd.Timestamp, p: Params) -> bool:
    return any(a <= ts.hour < b for a, b in p.killzones)


def grade(score: int) -> str:
    return "A+" if score >= 85 else "A" if score >= 70 else "B" if score >= 55 else "C"


def _long_setups(df: pd.DataFrame, p: Params, rej: list | None = None) -> list[dict]:
    o, h, l, c = (df[k].values for k in ("open", "high", "low", "close"))
    a = atr(df, p.atr_len)
    n = p.swing_len
    st = market_structure(df, n)
    ctx = htf_context(df, p)
    htf_trend, htf_hi, htf_lo = (ctx[k].values for k in ("htf_trend", "htf_hi", "htf_lo"))
    mid_trend = (htf_context(df, dataclasses.replace(p, htf=p.confirm_htf))["htf_trend"].values
                 if p.confirm_htf else None)
    sh_piv = np.flatnonzero(st.sh)
    sl_piv = np.flatnonzero(st.sl)
    out = []

    def skip(b, code, level, kind, x=float("nan")):
        """Diagnostics only: remember why the structure break at bar b did not become a setup."""
        if rej is not None:
            rej.append(dict(idx=int(b), code=code, level=float(level), kind=kind, x=float(x)))

    for b, d, kind, level, s in st.events:
        if d != 1 or b < p.atr_len:
            continue
        if p.require_htf and htf_trend[b] != 1:
            skip(b, "htf", level, kind)
            continue
        if mid_trend is not None and mid_trend[b] != 1:
            skip(b, "mid", level, kind)
            continue
        atr_b = a[b]
        # 1) the pullback leg low between the broken swing high and the break
        leg_low = s + int(np.argmin(l[s:b + 1]))
        if leg_low >= b - 1:
            skip(b, "leg", level, kind)
            continue
        # 2) liquidity sweep: leg low traded through the most recent swing low known at that time
        prior = sl_piv[(sl_piv + n <= leg_low) & (sl_piv < leg_low) &
                       (sl_piv >= leg_low - p.sweep_lookback)]
        swept = bool(len(prior)) and l[leg_low] < l[prior[-1]]
        if p.require_sweep and not swept:
            skip(b, "sweep", level, kind)
            continue
        # 3) displacement: bullish FVGs inside the up-leg
        fvgs = [k for k in range(leg_low + 1, b)
                if l[k + 1] - h[k - 1] >= p.min_fvg_atr * atr_b]
        if not fvgs:
            skip(b, "fvg", level, kind)
            continue
        f0 = fvgs[0]
        body_max = np.max(np.abs(c[leg_low:b + 1] - o[leg_low:b + 1]))
        displaced = body_max >= p.disp_atr * atr_b
        # 4) order block: last down-close candle before the first FVG
        ob = next((k for k in range(f0 - 1, max(leg_low - 6, -1), -1) if c[k] < o[k]), leg_low)
        if p.entry_mode == "ob_mid":
            entry = (h[ob] + l[ob]) / 2
        elif p.entry_mode == "fvg":
            entry = l[f0 + 1]                       # near edge of the gap
        elif p.entry_mode == "fvg_mid":
            entry = (h[f0 - 1] + l[f0 + 1]) / 2     # middle of the gap
        else:
            entry = max(o[ob], c[ob])
        # zone must still be fresh (not retraced into since the displacement)
        if p.entry_mode.startswith("fvg"):
            after = l[f0 + 2:b + 1]                  # candles after the gap formed
            stale = bool(after.size and after.min() <= entry) or c[b] <= entry
        else:
            stale = l[f0 + 1:b + 1].min() <= entry or c[b] <= entry
        if stale:
            skip(b, "stale", level, kind)
            continue
        if p.fvg_stop:
            stop = h[f0 - 1] - p.sl_buffer_atr * atr_b   # far edge of the gap
        else:
            stop = min(l[leg_low], l[ob]) - p.sl_buffer_atr * atr_b
        risk = entry - stop
        if not (p.min_risk_atr * atr_b <= risk <= p.max_risk_atr * atr_b):
            skip(b, "risk", level, kind, risk / atr_b)
            continue
        # 5) targets: unswept buy-side liquidity known at bar b
        piv = sh_piv[(sh_piv + n <= b)]
        levels = []
        for q in piv[::-1][:60]:
            if h[q] > entry and h[q] > h[q + 1:b + 1].max():
                levels.append(h[q])
        if np.isfinite(htf_hi[b]) and htf_hi[b] > h[leg_low:b + 1].max():
            levels.append(htf_hi[b])
        levels = sorted(set(levels))
        tp1 = levels[0] - p.tp_frontrun_atr * atr_b if levels else np.nan
        tp = None
        for lv in levels:
            t = lv - p.tp_frontrun_atr * atr_b
            rr = (t - entry) / risk
            if rr > p.max_rr:
                break
            if rr >= p.min_rr:
                tp = t
                break
        if tp is None:
            skip(b, "target", level, kind)
            continue
        rr = (tp - entry) / risk
        # 6) confluence score
        rng = htf_hi[b] - htf_lo[b]
        pd_pos = (entry - htf_lo[b]) / rng if np.isfinite(rng) and rng > 0 else np.nan
        discount = bool(np.isfinite(pd_pos) and pd_pos <= 0.5)
        kz = in_killzone(df.index[b], p)
        if p.require_killzone and not kz:
            skip(b, "session", level, kind)
            continue
        if p.require_discount and not discount:
            skip(b, "location", level, kind)
            continue
        score = 40 if htf_trend[b] == 1 else 25
        score += 20 if swept else 0
        score += 5 if kind == "CHoCH" else 0
        score += 10 if displaced else 0
        score += 10 if discount else 0
        score += 10 if kz else 0
        score += 5 if rr >= 4 else 0
        out.append(dict(
            idx=int(b), time=df.index[b], kind=kind, entry=entry, sl=stop, tp=tp, tp1=tp1,
            rr=rr, risk=risk, atr=atr_b, ob_idx=int(ob), ob_time=df.index[ob],
            swept=swept, displaced=displaced, discount=discount, killzone=kz,
            pd_pos=pd_pos, htf_trend=int(htf_trend[b]), score=int(score),
            grade=grade(int(score)), fvgs=len(fvgs),
            sweep_level=float(l[prior[-1]]) if swept else float("nan"),
            sweep_idx=int(prior[-1]) if swept else -1, leg_idx=int(leg_low),
            leg_price=float(l[leg_low]), brk_level=float(level), brk_pivot=int(s),
            ob_hi=float(h[ob]), ob_lo=float(l[ob]),
            fvg_zones=[(int(k), float(h[k - 1]), float(l[k + 1])) for k in fvgs[:3]],
        ))
    return out


def detect_setups(df: pd.DataFrame, p: Params) -> list[dict]:
    """All long and short setups. Prices are real (un-mirrored) values."""
    setups = []
    for s in _long_setups(df, p):
        s["direction"] = "LONG"
        setups.append(s)
    for s in _long_setups(mirror(df), p):
        for k in ("entry", "sl", "tp", "tp1", "sweep_level", "leg_price", "brk_level"):
            s[k] = -s[k]
        s["ob_hi"], s["ob_lo"] = -s["ob_lo"], -s["ob_hi"]
        s["fvg_zones"] = [(k, -hi, -lo) for k, lo, hi in s["fvg_zones"]]
        s["pd_pos"] = 1 - s["pd_pos"] if np.isfinite(s["pd_pos"]) else np.nan
        s["htf_trend"] = -s["htf_trend"]
        s["direction"] = "SHORT"
        setups.append(s)
    setups.sort(key=lambda x: (x["idx"], x["direction"]))
    return setups


def bias_summary(df: pd.DataFrame, p: Params) -> dict:
    st = market_structure(df, p.swing_len)
    ctx = htf_context(df, p)
    last = len(df) - 1
    hi, lo = ctx.htf_hi.iloc[-1], ctx.htf_lo.iloc[-1]
    price = df.close.iloc[-1]
    pos = (price - lo) / (hi - lo) if np.isfinite(hi) and np.isfinite(lo) and hi > lo else np.nan
    lab = {1: "Bullish", -1: "Bearish", 0: "Neutral"}
    return dict(price=price, htf=lab[int(ctx.htf_trend.iloc[-1])], ltf=lab[int(st.trend[last])],
                zone=("n/a" if not np.isfinite(pos) else "Above range" if pos > 1 else
                      "Below range" if pos < 0 else
                      "Premium" if pos > 0.5 else "Discount"), pd_pos=pos,
                atr=atr(df, p.atr_len)[-1], last_bar=df.index[-1])
