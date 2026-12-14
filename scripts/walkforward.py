"""Walk-forward test: choose settings on data before --split, then judge them only on data after.

python scripts/walkforward.py --data-dir mt5 --server-time ny-close --ltf 15m --split 2025-01-01
"""
import argparse
import dataclasses
import itertools
import os
import sys
import time

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from smc_scanner.config import COSTS, Params, universe  # noqa: E402
from smc_scanner.data import load_dir  # noqa: E402
from smc_scanner.engine import backtest_symbol, stats  # noqa: E402
from smc_scanner.smc import detect_setups  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--data-dir", required=True)
ap.add_argument("--server-time", default="ny-close")
ap.add_argument("--ltf", default="15m")
ap.add_argument("--split", default="2025-01-01")
ap.add_argument("--out", default="walkforward.csv")
a = ap.parse_args()

split = pd.Timestamp(a.split, tz="UTC")
data = load_dir(a.data_dir, universe(True), a.ltf, a.server_time)
for s, df in data.items():
    print(f"{s:7s} {len(df):7d} bars  {df.index[0]:%Y-%m-%d} .. {df.index[-1]:%Y-%m-%d}")

rows, t0 = [], time.time()
grid = list(itertools.product(["1h", "4h"], [2.0, 3.0, 4.0], ["ob_body", "ob_mid"], [True, False]))
for i, (htf, rr, entry, sweep) in enumerate(grid, 1):
    p = Params(ltf=a.ltf, htf=htf, min_rr=rr, entry_mode=entry, require_sweep=sweep, min_score=0)
    setups = {s: detect_setups(df, p) for s, df in data.items()}
    for ms in (0, 55, 70, 85):
        q = dataclasses.replace(p, min_score=ms)
        t = pd.concat([backtest_symbol(s, df, q, COSTS.get(s, 0.0), setups[s])
                       for s, df in data.items()])
        if t.empty:
            continue
        ins, oos = stats(t[t.time < split]), stats(t[t.time >= split])
        rows.append(dict(htf=htf, rr=rr, entry=entry, sweep=sweep, min_score=ms,
                         n_in=ins.get("trades", 0), exp_in=ins.get("expectancy_r", np.nan),
                         pf_in=ins.get("profit_factor", np.nan),
                         n_out=oos.get("trades", 0), exp_out=oos.get("expectancy_r", np.nan),
                         pf_out=oos.get("profit_factor", np.nan),
                         dd_out=oos.get("max_dd_r", np.nan)))
    print(f"  {i}/{len(grid)} configs, {time.time() - t0:.0f}s", flush=True)

res = pd.DataFrame(rows)
res.to_csv(a.out, index=False)
r = res[res.n_in >= 100].copy()
if r.empty:
    sys.exit("fewer than 100 in-sample trades for every config: need more history")
r["se_in"] = 2.2 / np.sqrt(r.n_in)
pd.set_option("display.width", 250)
print("\nTop 10 by in-sample expectancy (R/trade), with their out-of-sample result:")
print(r.sort_values("exp_in", ascending=False).head(10).round(3).to_string(index=False))
best = r.sort_values("exp_in", ascending=False).iloc[0]
print(f"\nPICKED (in-sample best): out-of-sample {best.n_out} trades, "
      f"{best.exp_out:+.3f} R/trade, PF {best.pf_out:.2f}")
print(f"median over all configs: in {r.exp_in.median():+.3f}  out {r.exp_out.median():+.3f}")
