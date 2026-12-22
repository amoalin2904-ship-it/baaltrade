"""Checks and controls for scripts/tjr_rules_study.py (read-only).

    DATA1M=<1-minute bar folder> python scripts/tjr_rules_checks.py verify out.pkl     # re-compute 3,000 trades with a separate slow loop
    DATA1M=<1-minute bar folder> python scripts/tjr_rules_checks.py rungs out.pkl      # the entry ladder, one rung at a time
    DATA1M=<1-minute bar folder> python scripts/tjr_rules_checks.py controls out.pkl   # real trades against random-entry controls

`out.pkl` is the file written by `tjr_rules_study.py all out.pkl`.  Only trades with a stop of at least K=3 times the
recent 1-minute range are used (see the control in the study's docstring).

controls: the family tested is the simplest rung (market order after the sweep and break, 5m chart, 15m-liquidity sweep,
daily bias, 2R target).
  A  same day and direction as each real trade, entry at a random LATER minute (after the break, before 11:00 ET), same stop
     size in units of the recent 1-minute range.  Does the timing of the sweep and break add anything?
  B  random days, the daily-bias direction, a random minute 09:30-10:30 ET, stop sizes drawn from the real trades.  What
     does the daily trend alone give?
(A control that picks the day and direction from the completed setup and then enters at a random time BEFORE the break reads
+0.1R to +0.3R on every market, even USDCHF: it borrows the future.  Do not use that one.)
"""
import os, sys
_args = sys.argv[1:]
sys.argv = sys.argv[:1]                                   # the study module reads sys.argv at import
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np, pandas as pd
import tjr_rules_study as S

KMIN = 3.0


def load(path):
    d, _ = pd.read_pickle(path)
    for c in ("t_in", "t_out"):
        d[c] = pd.to_datetime(d[c], unit="ns", utc=True)
    return d[d.risk_noise >= KMIN]


def bars(sym):
    m = pd.read_pickle(f"{S.D}/{sym}.pkl")
    return m[~m.index.duplicated()].sort_index()


def verify(d, n=3000):
    """Slow minute-by-minute re-computation of r_gross for single-target rows (2R and liq1)."""
    d = d[d.target.isin(["2R", "liq1"])]
    rs = np.random.default_rng(5)
    sample = d.iloc[rs.choice(len(d), min(n, len(d)), replace=False)]
    cache, bad = {}, []
    for row in sample.itertuples():
        m = cache.setdefault(row.sym, bars(row.sym))
        sg, P, st = row.dir, row.P, row.st
        risk = abs(P - st)
        tp = P + sg * 2 * risk if row.target == "2R" else row.tp1_lv
        et = row.t_in.tz_convert(S.TZ)
        end = (et.normalize() + pd.Timedelta(hours=16)).tz_convert("UTC")
        seg = m.loc[row.t_in:end - pd.Timedelta(minutes=1)]
        hi, lo, cl = seg.high.values, seg.low.values, seg.close.values
        out = None
        for k in range(len(seg)):
            stop_hit = lo[k] <= st if sg == 1 else hi[k] >= st
            tp_hit = hi[k] >= tp if sg == 1 else lo[k] <= tp
            if stop_hit:
                out = -1.0
                break
            if k > 0 and tp_hit:
                out = sg * (tp - P) / risk
                break
        if out is None:
            out = sg * (cl[-1] - P) / risk
        if abs(out - row.r_gross) > 1e-6:
            bad.append((row.sym, row.t_in, row.entry, row.target, out, row.r_gross))
    print(f"checked {len(sample)} trades from {sample.sym.nunique()} markets: {len(sample) - len(bad)} identical, {len(bad)} different")
    for b in bad[:10]:
        print(b)


def rungs(d):
    rng = np.random.default_rng(2)

    def ci(v):
        m = np.array([rng.choice(v, len(v)).mean() for _ in range(300)])
        return np.percentile(m, [2.5, 97.5])

    for bias, label in (("none", "no daily-bias filter (first completed setup of the day)"), ("d1", "with the daily-structure bias")):
        sub = d[d["first"]] if bias == "none" else d[d.b_d1]
        sub = sub[(sub.tf == "5m") & (sub.pool == "htf")]
        rows = []
        for name, f in (("1 sweep + break, market entry", lambda x: x[x.entry == "bos"]), ("2 + order block retrace", lambda x: x[x.entry == "ob"]),
                        ("3 + fair value gap retrace", lambda x: x[x.entry == "fvg"]), ("4 + either, in the discount", lambda x: x[(x.entry == "any") & x.disc_ok])):
            for tg in ("2R", "liq1"):
                x = f(sub[sub.target == tg])
                lo, hi = ci(x.r_net.values)
                rows.append(dict(rung=name, target=tg, n=len(x), hit=round(x.tp1.mean(), 3), gross=round(x.r_gross.mean(), 3),
                                 net=round(x.r_net.mean(), 3), lo=round(lo, 3), hi=round(hi, 3), cost=round(x.cost_r.mean(), 3)))
        print(f"\n5-minute chart, 15m-liquidity sweep, {label}\n" + pd.DataFrame(rows).to_string(index=False))


def sim_market(oo, hh, ll, cc, cs, io, ie, K, cost):
    noise = (cs[io] - cs[io - 60]) / 60
    if not noise > 0:
        return None
    risk = K * noise
    P = oo[io]
    res = S.walk(hh, ll, cc, P, P - risk, [P + 2 * risk], risk, io, io + 1, ie, True)
    return None if res is None else res[1] - cost / risk


def controls(d, M=20):
    rng = np.random.default_rng(21)
    fam = d[(d.tf == "5m") & (d.pool == "htf") & d.b_d1 & (d.target == "2R") & (d.entry == "bos")]
    print("Real = market entry right after sweep + break.  A = random LATER minute, same day and direction.  "
          "B = random days, daily-bias direction, random minute 09:30-10:30.  Net R per trade after the spread.\n")
    tot = {"real": [], "A": [], "B": []}
    for sym in ALL_ORDER(fam):
        m1 = bars(sym)
        t1 = S.ns(m1.index)
        cost = S.COSTS[sym]
        o, h, l, c = (m1[k].values for k in ("open", "high", "low", "close"))
        A_ = {1: (o, h, l, c), -1: (-o, -l, -h, -c)}
        cs = np.concatenate([[0.0], np.cumsum(h - l)])
        x = fam[fam.sym == sym]
        sims_in, real_in = [], []
        for row in x.itertuples():
            ia = int(np.searchsorted(t1, int(row.t_bos.value if hasattr(row.t_bos, "value") else row.t_bos) + 8 * S.MIN))
            i11 = int(np.searchsorted(t1, row.day + 180 * S.MIN))
            ie = int(np.searchsorted(t1, row.day + 480 * S.MIN))
            if i11 - ia < 10 or ia < 120:
                continue
            oo, hh, ll, cc = A_[row.dir]
            v = np.array([np.nan if z is None else z for z in (sim_market(oo, hh, ll, cc, cs, int(rng.integers(ia, i11)), ie, row.risk_noise, cost) for _ in range(M))])
            if not np.isnan(v).all():
                sims_in.append(v)
                real_in.append(row.r_net)
        mA = np.mean([np.nanmean(v) for v in sims_in])
        d_end, tr_d, _, _ = S.day_week_structure(m1)
        d0 = pd.Timestamp(t1[0], tz="UTC").tz_convert(S.TZ).normalize().tz_localize(None)
        d1 = pd.Timestamp(t1[-1], tz="UTC").tz_convert(S.TZ).normalize().tz_localize(None)
        days = pd.date_range(d0, d1, freq="D")
        days = days[days.dayofweek < 5]
        T930, T16 = S.local_ns(days, 9, 30), S.local_ns(days, 16, 0)
        Ks = x.risk_noise.values
        vals = []
        for i in range(len(days)):
            if min(T930[i], T16[i]) < 0:
                continue
            sg = S.tr_at(T930[i], d_end, tr_d)
            i0, ie = int(np.searchsorted(t1, T930[i])), int(np.searchsorted(t1, T16[i]))
            if sg == 0 or i0 < 120 or ie - i0 < 200:
                continue
            oo, hh, ll, cc = A_[sg]
            for _ in range(4):
                z = sim_market(oo, hh, ll, cc, cs, int(rng.integers(i0, i0 + 60)), ie, float(rng.choice(Ks)), cost)
                if z is not None:
                    vals.append(z)
        vals = np.array(vals)
        print(f"{sym:7s} real {np.mean(real_in):+.3f} ({len(real_in)})  |  A {mA:+.3f}  |  B {vals.mean():+.3f} +-{1.96 * vals.std() / np.sqrt(len(vals)):.3f} ({len(vals)})", flush=True)
        tot["real"].append(np.mean(real_in)); tot["A"].append(mA); tot["B"].append(vals.mean())
    print(f"\naverage over markets: real {np.mean(tot['real']):+.3f}  A {np.mean(tot['A']):+.3f}  B {np.mean(tot['B']):+.3f}")


def ALL_ORDER(fam):
    return [s for s in ("XAUUSD", "NAS100", "EURUSD", "GBPUSD", "USDCHF", "USDJPY", "AUDUSD", "USDCAD", "NZDUSD") if s in set(fam.sym)]


if __name__ == "__main__":
    cmd, path = _args[0], _args[1]
    data = load(path)
    {"verify": verify, "rungs": rungs, "controls": controls}[cmd](data)
