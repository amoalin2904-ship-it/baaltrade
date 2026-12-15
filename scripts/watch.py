#!/usr/bin/env python
"""Price-alert watcher. Prints one line per event (so a Monitor can wake the assistant).

    ALERT <id> <sym> <kind> <dir> <level>: <note> | hit <price> at <HH:MM> UTC
    SETUP <sym> <DIR> <grade> <score> entry <e> stop <s> target <t> | formed <time>

Reads out/alerts.json (re-read when it changes), remembers fired alerts in out/fired.json.
Gold is checked on GC=F plus the spot basis; NAS100/US30 on the real-time cash indices.
"""
import contextlib
import io
import json
import sys
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from smc_scanner.config import Params, universe  # noqa: E402
from smc_scanner.data import fetch_yahoo  # noqa: E402
from smc_scanner.radar import CASH, live_offsets, scan_symbol  # noqa: E402

OUT = ROOT / "out"
RULES, FIRED, SEEN = OUT / "alerts.json", OUT / "fired.json", OUT / "seen.json"
EVERY = 60


def jload(path, default):
    try:
        return json.loads(path.read_text())
    except Exception:  # noqa: BLE001
        return default


def feed_ticker(sym):
    return CASH.get(sym) or universe()[sym]


def history(tk):
    import yfinance as yf
    with contextlib.redirect_stderr(io.StringIO()):
        h = yf.Ticker(tk).history(period="1d", interval="1m")
    h.index = pd.to_datetime(h.index, utc=True)
    return h


def poll(cfg, fired):
    rules = [r for r in cfg["rules"] if f"{r['sym']}|{r['kind']}|{r['level']}" not in fired]
    armed = pd.Timestamp(cfg["armed_from"])
    for sym in sorted({r["sym"] for r in rules}):
        off = 0.0 if sym in CASH else cfg["offsets"].get(sym, 0.0)
        try:
            h = history(feed_ticker(sym))
        except Exception:  # noqa: BLE001
            continue
        h = h[h.index >= armed]
        if h.empty:
            continue
        for r in [x for x in rules if x["sym"] == sym]:
            hit = h[(h.High + off >= r["level"])] if r["trig"] == "up" else h[(h.Low + off <= r["level"])]
            if hit.empty:
                continue
            row = hit.iloc[0]
            px = (row.High if r["trig"] == "up" else row.Low) + off
            fired[f"{sym}|{r['kind']}|{r['level']}"] = hit.index[0].isoformat()
            print(f"ALERT {r['id']} {sym} {r['kind']} {r['trig']} {r['level']}: {r['note']} | hit {px:.5g} at {hit.index[0]:%H:%M} UTC", flush=True)


def hourly(seen):
    p = Params()
    off = live_offsets()
    for sym, tk in universe().items():
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                df = fetch_yahoo(tk, p.ltf)
            res = scan_symbol(sym, df, p, off.get(sym, 0.0), lookback=4, min_score=55)
        except Exception:  # noqa: BLE001
            continue
        for s in res["setups"]:
            k = f"{sym}|{s['direction']}|{s['time']:%Y-%m-%dT%H}"
            if s["status"] == "pending" and k not in seen:
                seen[k] = True
                o = res["off"]
                print(f"SETUP {sym} {s['direction']} {s['grade']} {s['score']} entry {s['entry'] + o:.5g} stop {s['sl'] + o:.5g} "
                      f"target {s['tp'] + o:.5g} | formed {s['time']:%a %H:%M} UTC", flush=True)


def main():
    fired, seen = jload(FIRED, {}), jload(SEEN, {})
    last_hour = pd.Timestamp.now(tz="UTC").floor("h")
    while True:
        cfg = jload(RULES, None)
        if cfg:
            poll(cfg, fired)
            FIRED.write_text(json.dumps(fired))
        now = pd.Timestamp.now(tz="UTC")
        if now.floor("h") > last_hour and now.minute >= 3:
            last_hour = now.floor("h")
            hourly(seen)
            SEEN.write_text(json.dumps(seen))
        time.sleep(EVERY)


if __name__ == "__main__":
    main()
