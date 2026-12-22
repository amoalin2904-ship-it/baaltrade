#!/usr/bin/env python
"""Price-alert watcher. Prints one line per event (so a Monitor can wake the assistant).

    ALERT <id> <sym> <kind> <dir> <level>: <note> | hit <price> at <HH:MM> UTC
    SETUP <sym> <DIR> <grade> <score> entry <e> stop <s> target <t> | formed <time>
    GHFAIL <slot>: <why>      (the half-hourly GitHub alert run could not be started)

Reads out/alerts.json (re-read when it changes), remembers fired alerts in out/fired.json.
Gold is checked on GC=F plus the spot basis; NAS100/US30 on the real-time cash indices.

Telegram timing: the alert job rescans every 30 minutes (22 Dec 2026; it was hourly): at :05 and :35 by its
own cron, but GitHub's cron is 20 to 55 minutes late, so this watcher starts the "SMC alerts" workflow itself
3 minutes after every :00 and :30 and retries every minute if that fails. On the hour it first scans the new
1H candle (so a SETUP line comes before the run). A duplicate run (the cron arriving later) is harmless, the
job remembers what it has sent; a missed half hour is not.
"""
import contextlib
import io
import json
import subprocess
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
REPO, WORKFLOW = "amoalin2904-ship-it/baaltrade", "455234884"
DISPATCHED = OUT / "dispatched.json"
SLOT_MIN = 30                      # minutes between alert runs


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
        h = yf.Ticker(tk).history(period="2d", interval="1m")   # 1d is empty right after midnight New York time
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


def gh(*args):
    try:
        return subprocess.run(["gh", *args], capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 1, "", "timed out")


def due(now, last_hour, sent):
    """The half-hour slot an alert run is due for, or None. A run is due 3 minutes after each :00 and :30
    (a 30-minute candle has closed by then); on the hour it also waits for this watcher's own 1H scan."""
    if now.minute % SLOT_MIN < 3:
        return None
    slot = now.floor(f"{SLOT_MIN}min")
    if slot.minute == 0 and now.floor("h") != last_hour:
        return None
    return None if sent.get("slot") == slot.isoformat() else slot


def dispatch(sent, slot):
    """Start the alert workflow for this half-hour slot."""
    now = pd.Timestamp.now(tz="UTC")
    slot = slot.isoformat()
    if sent.get("slot") == slot:
        return
    r = gh("api", "-X", "POST", f"repos/{REPO}/actions/workflows/{WORKFLOW}/dispatches", "-f", "ref=main")
    if r.returncode == 0:
        sent.update(slot=slot, how="dispatched", at=now.isoformat(), fails=0)
        return
    n = sent.get("fails", 0) + 1 if sent.get("fail_slot") == slot else 1
    sent.update(fail_slot=slot, fails=n)
    if n >= 5:                                   # give up on this hour, say so once
        sent["slot"] = slot
        print(f"GHFAIL {slot}: {(r.stderr or r.stdout).strip()[:150]}", flush=True)


def hourly(seen):
    p = Params()
    off = live_offsets()
    for sym, tk in universe().items():
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                df = fetch_yahoo(tk, p.ltf)
            res = scan_symbol(sym, df, p, off.get(sym, 0.0), lookback=4, min_score=p.min_score)
        except Exception:  # noqa: BLE001
            continue
        for s in res["setups"]:
            k = f"{sym}|{s['direction']}|{s['time']:%Y-%m-%dT%H}"
            if s["status"] == "pending" and k not in seen:
                seen[k] = True
                o = res["off"]
                print(f"SETUP {sym} {s['direction']} {s['grade']} {s['score']} entry {s['entry'] + o:.5g} stop {s['sl'] + o:.5g} "
                      f"target {s['tp'] + o:.5g} | formed {s['time']:%a %H:%M} UTC", flush=True)


def start_hour(seen, now):
    """The hour counted as already scanned when the watcher starts. It scans when the hour changes, so a
    restart after :00 (the Monitor is renewed every 30 minutes) would skip that hour's scan, and with it the
    SETUP line, even though the alert run still sends the setup. Whether the hour was scanned is kept in
    `seen` under "_scanned", so a restart scans an hour that nobody has scanned yet and not one that is done."""
    h = now.floor("h")
    return h if seen.get("_scanned") == h.isoformat() else h - pd.Timedelta(hours=1)


def main():
    fired, seen, sent = jload(FIRED, {}), jload(SEEN, {}), jload(DISPATCHED, {})
    last_hour = start_hour(seen, pd.Timestamp.now(tz="UTC"))
    while True:
        cfg = jload(RULES, None)
        if cfg:
            poll(cfg, fired)
            FIRED.write_text(json.dumps(fired))
        now = pd.Timestamp.now(tz="UTC")
        if now.floor("h") > last_hour and now.minute >= 3:
            last_hour = now.floor("h")
            hourly(seen)
            seen["_scanned"] = last_hour.isoformat()
            SEEN.write_text(json.dumps(seen))
            now = pd.Timestamp.now(tz="UTC")
        # Start the alert run for this half hour (about :03 and :33). On the hour the job reads the same
        # Yahoo 1H bars this watcher just scanned, so a SETUP line here means it will send that setup.
        # Retried every minute on failure; GHFAIL is printed after 5 failures.
        slot = due(now, last_hour, sent)
        if slot is not None:
            dispatch(sent, slot)
            DISPATCHED.write_text(json.dumps(sent))
        time.sleep(EVERY)


if __name__ == "__main__":
    main()
