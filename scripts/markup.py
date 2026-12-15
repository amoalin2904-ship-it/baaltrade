#!/usr/bin/env python
"""Mark up every market, arm price alerts, write out/markup.html + out/alerts.json (+ PNGs).

    python scripts/markup.py [--png] [--min-score 40]
"""
import argparse
import contextlib
import io
import json
import subprocess
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from smc_scanner.config import Params, universe  # noqa: E402
from smc_scanner.data import fetch_yahoo  # noqa: E402
from smc_scanner.radar import alert_rules, live_offsets, scan_symbol, symbol_payload  # noqa: E402
from smc_scanner.render import build_html  # noqa: E402

OUT = ROOT / "out"
# The user's own demo order (broker prices). Edit if it changes.
HELD = {"XAUUSD": dict(dir="SHORT", entry=3711.60, sl=3741.64, tp=3595.77,
                       fill="2026-12-15 13:16", label="YOUR DEMO ORDER 3,711.60")}


def load(p):
    data = {}
    for sym, tk in universe().items():
        with contextlib.redirect_stderr(io.StringIO()):
            try:
                data[sym] = fetch_yahoo(tk, p.ltf)
            except Exception as e:  # noqa: BLE001
                print("skip", sym, e)
    return data


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--png", action="store_true")
    ap.add_argument("--min-score", type=int, default=40)
    a = ap.parse_args()
    OUT.mkdir(exist_ok=True)
    p = Params()
    data = load(p)
    off = live_offsets()
    rates = {s: float(d.close.iloc[-1]) for s, d in data.items()}
    payloads = []
    for sym, df in data.items():
        res = scan_symbol(sym, df, p, off.get(sym, 0.0), lookback=60, min_score=a.min_score)
        sp = symbol_payload(sym, df, res, p, rates)
        if sym in HELD:
            h = HELD[sym]
            t = pd.Timestamp(h["fill"], tz="UTC")
            idx = max(0, int((df.index[-len(sp["bars"]):] <= t).sum()) - 1)
            sp["held"] = dict(h, i0=idx)
        payloads.append(sp)
    held_rules = {}
    for sp in payloads:
        if sp["sym"] in HELD:
            run = next((s for s in sp["setups"] if s["status"] == "open" and s["dir"] == HELD[sp["sym"]]["dir"]), None)
            if run:
                held_rules[sp["sym"]] = dict(dir=run["dir"], invalid=run["sl"], pool=run["tp1"] or run["tp"])
    alerts = alert_rules(payloads, held_rules)
    last_bar = max(d.index[-1] for d in data.values())
    now = pd.Timestamp.now(tz="UTC")
    src = {s: ("GC=F futures" if s == "XAUUSD" else "NQ=F futures" if s == "NAS100" else
               "YM=F futures" if s == "US30" else "Yahoo spot FX") for s in data}
    payload = dict(
        sub=f"All 10 markets on the 1-hour chart, drawn {now:%a %d %b %H:%M} UTC. Dots mark markets with a live setup. "
            "Gold dashed box is your demo order; the solid box is where the model's own limit sat.",
        foot="Prices are Yahoo data shifted to broker terms (gold: -22.5 spot basis measured on your MT5 quote; NAS100 and US30: "
             "cash index at the futures' last bar; FX unadjusted). Confirm against your platform before placing anything. "
             "Backtests of this strategy showed no proven edge, so treat every entry as an experiment on a demo account.",
        syms=payloads, alerts=alerts, src=src,
        start=next((sp["sym"] for sp in sorted(payloads, key=lambda x: -max([s["score"] for s in x["setups"]] or [0]))), "XAUUSD"))
    title = "SMC opportunity map"
    desc = ("Interactive 1-hour candlestick charts of all major forex pairs, gold, NASDAQ 100 and Dow Jones with smart money "
            "setups drawn on them: liquidity sweep, break of structure, fair value gaps, order block, entry, stop and target, "
            "plus the price alerts armed on each market.")
    (OUT / "markup.html").write_text(build_html(payload, title, desc))
    (OUT / "alerts.json").write_text(json.dumps(dict(
        armed_from=(last_bar + pd.Timedelta("1h")).isoformat(), generated=now.isoformat(),
        offsets=off, rules=alerts), indent=1))
    print(f"generated {now:%H:%M} UTC, last 1H bar {last_bar:%a %H:%M}; offsets { {k: round(v, 1) for k, v in off.items()} }\n")
    print(f"{'market':7} {'4H':8} {'1H':8} {'zone':11} setups")
    for sp in payloads:
        b = sp["bias"]
        ss = "; ".join(f"{s['dir']} {s['grade']}{s['score']} {s['entry']} sl {s['sl']} tp {s['tp']} ({s['status']})" for s in sp["setups"])
        ws = " | watch " + ", ".join(f"{w['level']} ({w['dist']} ATR)" for w in sp["watch"]) if sp["watch"] else ""
        print(f"{sp['sym']:7} {b['htf']:8} {b['ltf']:8} {b['zone']:11} {ss or '-'}{ws}")
    print(f"\n{len(alerts)} alerts armed")
    for r in alerts:
        print(f"  {r['id']:4} {r['sym']:7} {r['kind']:6} {r['trig']:4} {r['level']:>10}  {r['note']}")
    if a.png:
        for sp in payloads:
            if sp["setups"] or sp["sym"] == "XAUUSD":
                png = OUT / f"markup_{sp['sym']}.png"
                subprocess.run(["node", str(ROOT / "scripts/shot.js"), str(OUT / "markup.html"), str(png), sp["sym"]], check=True)
                print("png", png)


if __name__ == "__main__":
    main()
