"""Trade simulation, backtest statistics and live-scan status."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import Params
from .smc import detect_setups


def simulate(df: pd.DataFrame, s: dict, p: Params, cost: float = 0.0) -> dict:
    """Walk a setup forward bar by bar. Conservative: when a bar touches both stop
    and target, it counts as a loss; no target hit counts on the fill bar."""
    o, h, l, c = (df[k].values for k in ("open", "high", "low", "close"))
    sign = 1 if s["direction"] == "LONG" else -1
    # work in "long space"
    if sign == -1:
        h, l, c = -l, -h, -c
    entry, sl, tp = sign * s["entry"], sign * s["sl"], sign * s["tp"]
    risk = entry - sl
    N, b = len(c), s["idx"]
    res = dict(status="pending", fill_idx=None, exit_idx=None, r=np.nan, exit=np.nan)

    k, fill = b + 1, None
    while k < N and k <= b + p.fill_window:
        if h[k] >= tp:
            return {**res, "status": "missed", "exit_idx": k}
        if l[k] <= entry:
            fill = k
            break
        k += 1
    if fill is None:
        return res if k >= N else {**res, "status": "expired", "exit_idx": k}

    res["fill_idx"] = fill
    cost_r = cost / risk
    if l[fill] <= sl:
        return {**res, "status": "loss", "exit_idx": fill, "r": -1 - cost_r, "exit": sign * sl}
    for k in range(fill + 1, min(N, fill + p.max_hold + 1)):
        if l[k] <= sl:
            return {**res, "status": "loss", "exit_idx": k, "r": -1 - cost_r, "exit": sign * sl}
        if h[k] >= tp:
            return {**res, "status": "win", "exit_idx": k, "r": (tp - entry) / risk - cost_r,
                    "exit": sign * tp}
    last = min(N - 1, fill + p.max_hold)
    r = (c[last] - entry) / risk - cost_r
    if last == N - 1 and fill + p.max_hold > N - 1:
        return {**res, "status": "open", "r": r, "exit": sign * c[last]}
    return {**res, "status": "timeout", "exit_idx": last, "r": r, "exit": sign * c[last]}


def backtest_symbol(symbol: str, df: pd.DataFrame, p: Params, cost: float = 0.0,
                    setups: list | None = None) -> pd.DataFrame:
    """One position (or pending order) per symbol at a time."""
    rows, busy_until = [], -1
    for s in (detect_setups(df, p) if setups is None else setups):
        if s["score"] < p.min_score or s["idx"] <= busy_until:
            continue
        if cost / s["risk"] > p.max_cost_r:       # the spread would eat too much of the stop
            continue
        r = simulate(df, s, p, cost)
        if r["status"] in ("pending", "open"):
            continue
        busy_until = r["exit_idx"]
        if r["status"] in ("missed", "expired"):
            continue
        rows.append(dict(symbol=symbol, time=s["time"], direction=s["direction"],
                         grade=s["grade"], score=s["score"], kind=s["kind"],
                         swept=s["swept"], killzone=s["killzone"], discount=s["discount"],
                         displaced=s["displaced"],
                         entry=s["entry"], sl=s["sl"], tp=s["tp"], planned_rr=s["rr"],
                         status=r["status"], r=r["r"],
                         bars_held=r["exit_idx"] - r["fill_idx"],
                         exit_time=df.index[r["exit_idx"]]))
    return pd.DataFrame(rows)


def stats(trades: pd.DataFrame, risk_pct: float = 1.0) -> dict:
    if trades.empty:
        return dict(trades=0)
    t = trades.sort_values("exit_time")
    r = t.r.values
    eq = np.cumsum(r)
    dd = (np.maximum.accumulate(np.r_[0, eq]) - np.r_[0, eq]).max()
    wins, losses = r[r > 0], r[r <= 0]
    growth = np.prod(1 + r * risk_pct / 100) - 1
    return dict(
        trades=len(r),
        win_rate=100 * len(wins) / len(r),
        avg_win_r=wins.mean() if len(wins) else 0.0,
        expectancy_r=r.mean(),
        total_r=r.sum(),
        profit_factor=(wins.sum() / -losses.sum()) if losses.sum() < 0 else np.inf,
        max_dd_r=dd,
        avg_bars=t.bars_held.mean(),
        return_pct=100 * growth,
    )


def live_setups(symbol: str, df: pd.DataFrame, p: Params, lookback: int) -> list[dict]:
    """Setups formed in the last `lookback` bars that are still actionable or running."""
    out = []
    last = len(df) - 1
    price = df.close.iloc[-1]
    for s in detect_setups(df, p):
        if s["idx"] < last - lookback or s["score"] < p.min_score:
            continue
        r = simulate(df, s, p)
        if r["status"] == "pending":
            status = "WAITING (limit)"
        elif r["status"] == "open":
            status = f"IN TRADE ({r['r']:+.1f}R)"
        else:
            continue
        out.append({**s, "symbol": symbol, "status": status, "price": price,
                    "dist_atr": abs(price - s["entry"]) / s["atr"]})
    return out
