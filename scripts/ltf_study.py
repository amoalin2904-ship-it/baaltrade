"""15-minute variants on 7 years of HistData bars: signal frequency and results, costs in and out.

python scripts/ltf_study.py --data-dir data15 --out ltf_study.csv
"""
import argparse, itertools, os, sys, time, warnings
from multiprocessing import Pool
import numpy as np, pandas as pd
warnings.filterwarnings("ignore")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from smc_scanner.config import COSTS, Params, universe
from smc_scanner.data import load_dir
from smc_scanner.engine import backtest_symbol, stats
from smc_scanner.smc import detect_setups

SPLIT = pd.Timestamp("2025-01-01", tz="UTC")
ap = argparse.ArgumentParser()
ap.add_argument("--data-dir", default="data15")
ap.add_argument("--out", default="ltf_study.csv")
ARGS = ap.parse_args()
DATA = load_dir(ARGS.data_dir, universe(True), "15m", "utc")
WEEKS = {s: (df.index[-1] - df.index[0]).days / 7 for s, df in DATA.items()}
TOTAL_WEEKS = max(WEEKS.values())

def run_symbol(args):
    sym, p = args
    df = DATA[sym]
    setups = [s for s in detect_setups(df, p) if s["score"] >= p.min_score]
    cost = COSTS.get(sym, 0.0)
    n_sig = sum(1 for s in setups if cost / s["risk"] <= p.max_cost_r)
    t_net = backtest_symbol(sym, df, p, cost, setups)
    t_gross = backtest_symbol(sym, df, p, 0.0, setups)
    return sym, n_sig, t_net, t_gross

def evaluate(name, p, pool):
    res = pool.map(run_symbol, [(s, p) for s in DATA])
    n_sig = sum(r[1] for r in res)
    net = pd.concat([r[2] for r in res if len(r[2])]) if any(len(r[2]) for r in res) else pd.DataFrame()
    gross = pd.concat([r[3] for r in res if len(r[3])]) if any(len(r[3]) for r in res) else pd.DataFrame()
    if net.empty:
        return dict(name=name, signals_wk=n_sig / TOTAL_WEEKS, trades=0)
    a, b = stats(net[net.time < SPLIT]), stats(net[net.time >= SPLIT])
    g = stats(gross)
    s = stats(net)
    return dict(name=name, signals_wk=round(n_sig / TOTAL_WEEKS, 1), trades=s["trades"],
                trades_wk=round(s["trades"] / TOTAL_WEEKS, 1), win=round(s["win_rate"], 1),
                gross_R=round(g["expectancy_r"], 3), net_R=round(s["expectancy_r"], 3),
                net_in=round(a.get("expectancy_r", np.nan), 3), n_in=a.get("trades", 0),
                net_out=round(b.get("expectancy_r", np.nan), 3), n_out=b.get("trades", 0),
                hrs=round(s["avg_bars"] / 4, 1))

if __name__ == "__main__":
    base = dict(ltf="15m", min_rr=1.0, min_score=40)
    cfgs = [("A today's model, 15m entry / 1H bias", Params(**base, htf="1h")),
            ("B + bias stack 4H & 1H (OB entry)", Params(**base, htf="4h", confirm_htf="1h"))]
    for entry, kz, rr, cap in itertools.product(["fvg", "fvg_mid"], [False, True], [1.0, 2.0], [9.9, 0.15]):
        nm = f"C fvg-stop {entry} kz={'Y' if kz else 'n'} rr>={rr:g} costcap={'0.15' if cap < 9 else 'none'}"
        cfgs.append((nm, Params(ltf="15m", htf="4h", confirm_htf="1h", min_score=40, min_rr=rr,
                                entry_mode=entry, fvg_stop=True, min_risk_atr=0.5,
                                require_killzone=kz, max_cost_r=cap)))
    t0 = time.time(); rows = []
    with Pool(4) as pool:
        for nm, p in cfgs:
            rows.append(evaluate(nm, p, pool))
            print(f"{time.time()-t0:5.0f}s  {rows[-1]}", flush=True)
    pd.DataFrame(rows).to_csv(ARGS.out, index=False)
