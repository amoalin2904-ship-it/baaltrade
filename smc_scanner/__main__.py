"""Command line: python -m smc_scanner {scan,backtest,demo,alert,brief} [options]"""
from __future__ import annotations

import argparse
import os
import sys
import warnings

import numpy as np
import pandas as pd

from .config import COSTS, Params, price_decimals, universe
from .data import fetch_yahoo, load_dir, synthetic
from .engine import backtest_symbol, live_setups, stats
from .smc import bias_summary

warnings.filterwarnings("ignore")
pd.set_option("display.width", 250)
pd.set_option("display.max_columns", 30)
pd.set_option("display.max_rows", 500)


def build_params(a) -> Params:
    p = Params(ltf=a.ltf, htf=a.htf, min_rr=a.min_rr, min_score=a.min_score,
               entry_mode=a.entry, swing_len=a.swing)
    p.require_sweep = a.require_sweep and not a.no_sweep
    p.require_htf = not a.no_htf
    return p


def load_data(a, p: Params) -> dict:
    syms = universe(a.crosses)
    if a.symbols:
        want = [s.upper() for s in a.symbols.split(",")]
        syms = {k: v for k, v in universe(True).items() if k in want}
    if a.cmd == "demo":
        starts = {"USDJPY": 150.0, "XAUUSD": 2400.0, "NAS100": 20000.0, "US30": 42000.0}
        return {s: synthetic(s, a.bars, p.ltf, seed=i, start_price=starts.get(s, 1.1))
                for i, s in enumerate(syms)}
    if a.data_dir:
        data = load_dir(a.data_dir, syms, p.ltf, a.server_time)
        missing = sorted(set(syms) - set(data))
        if missing:
            print(f"(no CSV for: {', '.join(missing)})", file=sys.stderr)
        return data
    data = {}
    for sym, ticker in syms.items():
        try:
            data[sym] = fetch_yahoo(ticker, p.ltf)
            print(f"  {sym:7s} {ticker:10s} {len(data[sym]):6d} bars", file=sys.stderr)
        except Exception as e:  # noqa: BLE001
            print(f"  {sym:7s} {ticker:10s} FAILED: {e}", file=sys.stderr)
    return data


def fmt(sym, x):
    return "-" if x is None or (isinstance(x, float) and not np.isfinite(x)) \
        else f"{x:.{price_decimals(sym)}f}"


def cmd_scan(a, p, data):
    print(f"\n=== MARKET BIAS  (HTF {p.htf} / LTF {p.ltf}) ===")
    rows = []
    for sym, df in data.items():
        if len(df) < 200:
            continue
        b = bias_summary(df, p)
        rows.append(dict(symbol=sym, price=fmt(sym, b["price"]), htf_bias=b["htf"],
                         ltf_structure=b["ltf"], zone=b["zone"],
                         range_pos=f"{100 * b['pd_pos']:.0f}%" if np.isfinite(b["pd_pos"]) else "-",
                         last_bar=b["last_bar"].strftime("%Y-%m-%d %H:%M")))
    print(pd.DataFrame(rows).to_string(index=False))

    found = []
    for sym, df in data.items():
        if len(df) >= 200:
            found += live_setups(sym, df, p, a.lookback)
    print(f"\n=== SMC SETUPS  (min RR {p.min_rr}, min score {p.min_score}, "
          f"formed in last {a.lookback} bars) ===")
    if not found:
        print("No qualifying setups right now. That is normal: the filters are strict on purpose.")
        return
    found.sort(key=lambda s: (-s["score"], s["dist_atr"]))
    tbl = pd.DataFrame([dict(
        symbol=s["symbol"], dir=s["direction"], grade=s["grade"], score=s["score"],
        signal=s["kind"] + (" +sweep" if s["swept"] else ""),
        formed=s["time"].strftime("%m-%d %H:%M"), entry=fmt(s["symbol"], s["entry"]),
        stop=fmt(s["symbol"], s["sl"]), target=fmt(s["symbol"], s["tp"]),
        rr=f"1:{s['rr']:.1f}", first_liq=fmt(s["symbol"], s["tp1"]),
        price=fmt(s["symbol"], s["price"]), away=f"{s['dist_atr']:.1f}ATR", status=s["status"],
    ) for s in found])
    print(tbl.to_string(index=False))
    print("\nentry = limit at order-block; stop beyond swept liquidity; target = resting liquidity."
          "\nfirst_liq = nearest liquidity pool (optional partial / move stop to break-even).")
    if a.csv:
        pd.DataFrame(found).to_csv(a.csv, index=False)
        print(f"saved {a.csv}")


def cmd_backtest(a, p, data):
    all_t = []
    rows = []
    for sym, df in data.items():
        if len(df) < 300:
            continue
        cost = 0.0 if a.cmd == "demo" else COSTS.get(sym, 0.0)
        t = backtest_symbol(sym, df, p, cost)
        all_t.append(t)
        st = stats(t, a.risk)
        rows.append(dict(symbol=sym, **{k: v for k, v in st.items()},
                         period=f"{df.index[0]:%Y-%m-%d}..{df.index[-1]:%Y-%m-%d}"))
    trades = pd.concat(all_t, ignore_index=True) if all_t else pd.DataFrame()
    print(f"\n=== BACKTEST  HTF {p.htf} / LTF {p.ltf}  min RR {p.min_rr}  min score {p.min_score}"
          f"  entry {p.entry_mode}  costs {'off' if a.cmd == 'demo' else 'on'} ===")
    if trades.empty:
        print("no trades")
        return
    per = pd.DataFrame(rows).fillna(0)
    print(per.round(2).to_string(index=False))
    tot = stats(trades, a.risk)
    print("\nALL MARKETS: " + "  ".join(
        f"{k}={v:.2f}" if isinstance(v, float) else f"{k}={v}" for k, v in tot.items()))
    print("(return_pct assumes risking {:.1f}% per trade, compounded, trades in exit order)"
          .format(a.risk))
    print("\nBy grade:")
    g = trades.groupby("grade").r.agg(["count", "mean", lambda x: 100 * (x > 0).mean()])
    g.columns = ["trades", "expectancy_r", "win_rate"]
    print(g.round(2).to_string())
    if a.csv:
        trades.to_csv(a.csv, index=False)
        print(f"\nsaved trade list to {a.csv}")


def _quiet(fn, *args):
    import contextlib
    import io
    with contextlib.redirect_stderr(io.StringIO()):
        return fn(*args)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="smc_scanner",
                                 description="Smart Money Concepts scanner: FX majors, Gold, NAS100, US30")
    ap.add_argument("cmd", choices=["scan", "backtest", "demo", "alert", "brief", "announce"],
                    help="scan = live setups; backtest = historical test; demo = offline backtest on synthetic "
                         "data; alert = setup alerts; brief = chart + the model's read for every market, to chat; "
                         "announce = send the text in SMC_ANNOUNCE to the chats")
    ap.add_argument("--ltf", default="1h", help="entry timeframe: 5m 15m 30m 1h 2h 4h (default 1h)")
    ap.add_argument("--htf", default="4h", help="bias timeframe: 1h 2h 4h 1d (default 4h)")
    ap.add_argument("--min-rr", type=float, default=Params.min_rr,
                    help=f"minimum reward:risk (default {Params.min_rr:g})")
    ap.add_argument("--min-score", type=int, default=Params.min_score,
                    help=f"minimum confluence score 0-100 (default {Params.min_score})")
    ap.add_argument("--entry", default="ob_body", choices=["ob_body", "ob_mid", "fvg"])
    ap.add_argument("--swing", type=int, default=3, help="fractal length for swings (default 3)")
    ap.add_argument("--require-sweep", action="store_true", help="only take setups that follow a liquidity sweep")
    ap.add_argument("--no-sweep", action="store_true", help=argparse.SUPPRESS)   # the old flag; now the default
    ap.add_argument("--no-htf", action="store_true", help="don't require HTF alignment")
    ap.add_argument("--symbols", help="comma list, e.g. EURUSD,XAUUSD,NAS100")
    ap.add_argument("--crosses", action="store_true", help="also scan major crosses (EURJPY, GBPJPY, ...)")
    ap.add_argument("--data-dir", help="read SYMBOL.csv files from here instead of Yahoo Finance")
    ap.add_argument("--server-time", default="utc",
                    help="clock of CSV times: utc (default), ny-close (most MT4/MT5 brokers: GMT+2/+3), or an offset like +2")
    ap.add_argument("--lookback", type=int, default=30, help="scan: bars back to look for fresh setups")
    ap.add_argument("--risk", type=float, default=1.0, help="backtest: %% equity risked per trade")
    ap.add_argument("--bars", type=int, default=8000, help="demo: synthetic bars per market")
    ap.add_argument("--csv", help="write results to this CSV")
    ap.add_argument("--loop", action="store_true", help="alert: keep running, check after every bar")
    ap.add_argument("--every", type=int, default=60, help="alert --loop: minutes between checks (default 60)")
    ap.add_argument("--min-grade", default="C", choices=["A+", "A", "B", "C"],
                    help="alert: lowest grade to alert on (default C, so every grade)")
    ap.add_argument("--state", default="alerts_state.json", help="alert: file remembering sent alerts")
    ap.add_argument("--no-ltf", action="store_true",
                    help="alert: skip the lower-chart (1m/5m/15m) ENTER NOW step")
    ap.add_argument("--test", action="store_true",
                    help="alert: send one sample image alert (replay of a past setup) to verify Telegram")
    ap.add_argument("--notes", default=os.environ.get("SMC_NOTES", ""),
                    help="brief: your own read; a line 'XAUUSD: text' goes under that market's chart")
    a = ap.parse_args(argv)
    p = build_params(a)
    if a.cmd == "announce":
        from .alerts import announce, notifiers_from_env
        text = os.environ.get("SMC_ANNOUNCE", "").strip()
        notifiers = notifiers_from_env()
        print(f"announce -> {', '.join(type(n).__name__ for n in notifiers)}", flush=True)
        if not text or not announce(text, notifiers):
            raise SystemExit("announcement not sent")
        return
    if a.cmd == "brief":
        from .alerts import notifiers_from_env
        from .brief import run as run_brief
        run_brief(lambda: _quiet(load_data, a, p), p, notifiers_from_env(), notes=a.notes)
        return
    if a.cmd == "alert":
        from .alerts import run
        quiet = lambda: _quiet(load_data, a, p)  # noqa: E731
        run(quiet, p, a.state, a.min_grade, a.loop, a.every, a.test, ltf=not a.no_ltf)
        return
    data = load_data(a, p)
    if not data:
        sys.exit("no market data loaded")
    if a.cmd == "scan":
        cmd_scan(a, p, data)
    else:
        cmd_backtest(a, p, data)


if __name__ == "__main__":
    main()
