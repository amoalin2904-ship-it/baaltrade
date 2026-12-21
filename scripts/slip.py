#!/usr/bin/env python
"""Full rescan of one market, then an entry-slip page + PNG.

    python scripts/slip.py XAUUSD --why "alert A12 hit"
Prints the verdict and slip as text; writes out/slip_<SYM>_<HHMM>.png for the chat.
"""
import argparse
import contextlib
import io
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from smc_scanner.config import Params, price_decimals, universe  # noqa: E402
from smc_scanner.data import fetch_yahoo  # noqa: E402
from smc_scanner.radar import live_offsets, scan_symbol, symbol_payload  # noqa: E402
from smc_scanner.render import build_html  # noqa: E402
from smc_scanner.smc import market_structure  # noqa: E402

OUT = ROOT / "out"
SRC = {"XAUUSD": "GC=F futures", "NAS100": "NQ=F futures", "US30": "YM=F futures"}


def fetch(tk, ltf):
    with contextlib.redirect_stderr(io.StringIO()):
        return fetch_yahoo(tk, ltf)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("sym")
    ap.add_argument("--why", default="manual rescan")
    ap.add_argument("--min-score", type=int, default=40, help="lowest score to show (40 = grade C, as the alert job sends)")
    ap.add_argument("--asof", help="replay: only use candles up to this UTC time")
    a = ap.parse_args()
    sym = a.sym.upper()
    OUT.mkdir(exist_ok=True)
    p = Params()
    uni = universe()
    df = fetch(uni[sym], p.ltf)
    if a.asof:
        df = df[df.index <= pd.Timestamp(a.asof, tz="UTC")]
    rates = {sym: float(df.close.iloc[-1])}
    rates["GBPUSD"] = rates[sym] if sym == "GBPUSD" else float(fetch(uni["GBPUSD"], p.ltf).close.iloc[-1])
    # Live offsets, the ones the alert job uses. The copy stored in alerts.json dates from the last mark-up run
    # and drifts (US30 moved 18 points in six days), which put this slip's levels off the Telegram alert's.
    try:
        off = live_offsets().get(sym, 0.0)
    except Exception:  # noqa: BLE001
        try:
            off = json.loads((OUT / "alerts.json").read_text())["offsets"].get(sym, 0.0)
        except Exception:  # noqa: BLE001
            off = 0.0
    res = scan_symbol(sym, df, p, off, lookback=60, min_score=a.min_score)
    sp = symbol_payload(sym, df, res, p, rates)
    dec = price_decimals(sym)
    pend = [s for s in sp["setups"] if s["status"] == "pending"]
    best = pend[0] if pend else None
    now = pd.Timestamp.now(tz="UTC")
    stamp = f"{now:%H%M}"
    title = f"Entry slip: {sym}" if best else f"Rescan: {sym}, no entry yet"
    payload = dict(
        sub=f"Triggered by: {a.why}. Full rescan at {now:%a %d %b %H:%M} UTC on completed 1-hour candles "
            f"(last candle {sp['last']} UTC).",
        foot="Backtests of this strategy showed no proven edge. This is a demo-account experiment, not advice. "
             "Prices are Yahoo data shifted to broker terms" + (f" (feed {off:+.2f})" if off else "") + "; confirm on your platform.",
        syms=[sp], alerts=[], src={sym: SRC.get(sym, "Yahoo spot FX")}, start=sym, sel=(best["id"] if best else "all"))
    html = OUT / f"slip_{sym}_{stamp}.html"
    png = OUT / f"slip_{sym}_{stamp}.png"
    html.write_text(build_html(payload, title, f"Entry slip and full rescan for {sym}: the setup drawn on a 1-hour chart with its working out."))
    subprocess.run(["node", str(ROOT / "scripts/shot.js"), str(html), str(png), "", "1100"], check=True)

    b = sp["bias"]
    live = ""
    try:
        from smc_scanner.radar import live_price
        with contextlib.redirect_stderr(io.StringIO()):
            lp = live_price(sym, off)
        if lp:
            live = f" | LIVE {lp[0]:.{dec}f} at {lp[1]:%H:%M} UTC"
    except Exception:  # noqa: BLE001
        pass
    print(f"RESCAN {sym} {now:%H:%M} UTC | 4H {b['htf']}, 1H {b['ltf']}, {b['zone']} | last closed candle {sp['price']}{live}")
    if best:
        t = best["ticket"]
        sh = best["dir"] == "SHORT"
        print(f"VERDICT: ENTRY VALID. {best['dir']} {best['grade']} {best['score']}")
        print("ENTRY SLIP")
        print(f"  Order    : {'SELL' if sh else 'BUY'} LIMIT {sym} @ {best['entry']}")
        print(f"  Stop     : {best['sl']}   Target: {best['tp']}   First pool: {best['tp1']}")
        print(f"  Risk/Rew : {best['risk']} pts, 1:{best['rr']}")
        print(f"  Lots     : {t['lots']:.2f} ({t['risk_pct']}% of GBP {t['account']:,.0f}); risk GBP {t['risk_gbp']:,.0f}, reward GBP {t['reward_gbp']:,.0f}")
        print(f"  Valid til: {best['expiresTxt']}  | formed {best['formed']} UTC")
        for c in best["checks"]:
            print(f"  [{'x' if c['pts'] else ' '}] {c['label']} {c['pts']}/{c['max']}: {c['detail']}")
    else:
        runs = [s for s in sp["setups"] if s["status"] == "open"]
        st = market_structure(df, p.swing_len)
        d = {"Bearish": -1, "Bullish": 1}.get(b["htf"], 0)
        brk = (st.last_lo[-1] if d == -1 else st.last_hi[-1]) if d else np.nan
        print("VERDICT: NO ENTRY YET.")
        if runs:
            print(f"  A model trade is already running: {runs[0]['dir']} {runs[0]['entry']} ({runs[0]['rNow']:+.1f}R at the feed price). No new entry.")
        if d and np.isfinite(brk):
            gone = df.close.iloc[-1] <= brk if d == -1 else df.close.iloc[-1] >= brk
            if gone:
                print(f"  Structure already broke {'down' if d == -1 else 'up'} through {brk + off:.{dec}f}. A new entry needs a bounce, a fresh break after it, then a fair value gap and an unrevisited order block.")
            else:
                print(f"  Needs a 1H close {'below' if d == -1 else 'above'} {brk + off:.{dec}f}, then a fair value gap and a fresh order block.")
        for w in sp["watch"]:
            print(f"  Still-unswept liquidity: {w['level']} ({w['dist']} ATR away)")
    print(f"PNG {png}")


if __name__ == "__main__":
    main()
