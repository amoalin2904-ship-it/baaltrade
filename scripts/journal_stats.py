"""Score the demo-test journal (docs/tjr_journal_template.csv) against the plan in docs/TJR_PLAN.md.

    python scripts/journal_stats.py my_journal.csv

One row per day.  A no-trade day has `no_trade_reason` filled and no result.  A trade day has `result_R_after_costs`
(profit or loss in units of the amount risked, after the real spread and slippage).  `followed_plan` is Y or N.
The checkpoints printed at the end are the ones agreed in section 7 of the plan.
"""
import sys

import numpy as np
import pandas as pd


def boot(r, n=4000, seed=1):
    r = np.asarray(r, float)
    rs = np.random.default_rng(seed)
    m = np.array([r[rs.integers(0, len(r), len(r))].mean() for _ in range(n)])
    return float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))


def summary(df):
    df = df.copy()
    df["res"] = pd.to_numeric(df.get("result_R_after_costs"), errors="coerce")
    tr = df[df.res.notna()]
    out = dict(days=len(df), trade_days=len(tr))
    out["no_trade_reasons"] = (df[df.res.isna()].get("no_trade_reason", pd.Series(dtype=str)).fillna("(blank)")
                               .astype(str).str.strip().str.lower().value_counts().to_dict())
    if tr.empty:
        return out
    r = tr.res.values
    out.update(n=len(r), win=100 * (r > 0).mean(), avg=r.mean(), total=r.sum(),
               avg_win=r[r > 0].mean() if (r > 0).any() else 0.0, avg_loss=r[r <= 0].mean() if (r <= 0).any() else 0.0)
    out["range"] = boot(r) if len(r) >= 5 else (np.nan, np.nan)
    ok = tr.get("followed_plan", pd.Series(dtype=str)).astype(str).str.strip().str.upper()
    out["adherence"] = 100 * (ok == "Y").sum() / max((ok != "NAN").sum(), 1) if len(ok) else np.nan
    sp, sl = (pd.to_numeric(tr.get(c), errors="coerce") for c in ("spread_points", "stop_points"))
    slip = pd.to_numeric(tr.get("slippage_points"), errors="coerce").fillna(0)
    cost = (sp + slip) / sl
    out["cost_r"] = float(cost.mean()) if cost.notna().any() else np.nan
    out["stop_points"] = (float(sl.median()), float(sl.min()), float(sl.max())) if sl.notna().any() else None
    groups = {}
    for col in ("tag", "entry_type", "sweep_type", "bias_4h"):
        if col in tr:
            g = tr.groupby(tr[col].astype(str).str.strip())["res"].agg(["size", "mean"])
            groups[col] = {k: (int(v["size"]), float(v["mean"])) for k, v in g.iterrows() if k not in ("", "nan")}
    out["groups"] = groups
    return out


def spread_check(df, stop_points=72.0):
    """Average spread over all journal days (trade or not) as R on the backtest's typical NAS100 stop."""
    sp = pd.to_numeric(df.get("spread_points"), errors="coerce").dropna()
    return len(sp), (float(sp.mean()) if len(sp) else np.nan), (float(sp.mean() / stop_points) if len(sp) else np.nan)


def checkpoints(s, days=None):
    n = s.get("n", 0)
    msgs = []
    if days is not None and days[0] >= 10:
        k, mean, r = days
        msgs.append(f"{k} journal days with a spread written down: average {mean:.1f} points = {r:.3f}R on a 72-point stop: "
                    + ("ABOVE the 0.10R limit (about 7 points): the plan as written cannot work on this account at this stop size." if r > 0.10
                       else "within the 0.10R limit."))
    if n >= 10:
        c = s.get("cost_r", np.nan)
        flag = "ABOVE the 0.10R limit: the plan as written cannot work at this stop size on this account" if np.isfinite(c) and c > 0.10 \
            else "within the 0.10R limit" if np.isfinite(c) else "not measurable (fill spread_points, stop_points, slippage_points)"
        msgs.append(f"10 trades reached: spread plus slippage cost {c:.3f}R per trade: {flag}.")
    if n >= 30:
        msgs.append("30 trades reached: average " + (f"{s['avg']:+.2f}R is BELOW -0.3R: stop and rethink." if s["avg"] < -0.3
                    else f"{s['avg']:+.2f}R: not below -0.3R, keep going. This still proves nothing positive."))
    if n >= 100:
        lo = s["range"][0]
        msgs.append("100 trades reached: live needs the 95% range wholly above zero (lower end now "
                    f"{lo:+.2f}R: {'passes' if lo > 0 else 'fails'}) and 90% or more trades that followed the plan "
                    f"(now {s['adherence']:.0f}%: {'passes' if s['adherence'] >= 90 else 'fails'}).")
    if n < 10 and not msgs:
        msgs.append(f"{n} trades so far; the first trade checkpoint is at 10 (the spread check needs 10 journal days with a spread written down).")
    return msgs


def show(s, days=None):
    print(f"days logged {s['days']}, trade days {s['trade_days']}")
    if s["no_trade_reasons"]:
        print("no-trade days by reason: " + ", ".join(f"{k} {v}" for k, v in s["no_trade_reasons"].items()))
    if not s.get("n"):
        print("no trades yet")
        for m in checkpoints(s, days):
            print("*", m)
        print("\nBacktests showed no proven edge; this is a demo-account experiment, not advice.")
        return
    lo, hi = s["range"]
    rng = f"(95% range {lo:+.2f} to {hi:+.2f}R)" if np.isfinite(lo) else "(95% range needs 5+ trades)"
    print(f"trades {s['n']}  win {s['win']:.0f}%  average {s['avg']:+.2f}R {rng}  total {s['total']:+.1f}R  "
          f"average win {s['avg_win']:+.2f}R, average loss {s['avg_loss']:+.2f}R")
    print(f"followed the plan on {s['adherence']:.0f}% of trades; spread + slippage {s['cost_r']:.3f}R per trade" if np.isfinite(s["cost_r"]) else
          f"followed the plan on {s['adherence']:.0f}% of trades")
    if s.get("stop_points"):
        print("stop size in points: median %.0f (min %.0f, max %.0f); backtest median for these trades: about 72" % s["stop_points"])
    for col, g in s["groups"].items():
        if g:
            print(f"by {col}: " + ", ".join(f"{k} {m:+.2f}R ({n})" for k, (n, m) in g.items()))
    print()
    for m in checkpoints(s, days):
        print("*", m)
    print("\nBacktests showed no proven edge; this is a demo-account experiment, not advice.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    journal = pd.read_csv(sys.argv[1])
    show(summary(journal), spread_check(journal))
