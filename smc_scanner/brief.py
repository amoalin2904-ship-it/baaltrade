"""Market brief: a chart image and the model's read for every market, sent to chat.

    python -m smc_scanner brief          (SMC_NOTES="XAUUSD: my own read" adds a human note)

Everything printed here comes from the same rules the scanner uses: each caption says what the
model sees, what it is waiting for and which rule stopped the recent structure breaks from
becoming trades. Nothing is invented; if no setup passes, the brief says so.
"""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pandas as pd

from .config import Params, price_decimals, universe
from .radar import (alert_rules, live_offsets, live_price, load_held, next_step, scan_symbol,
                    symbol_payload, usd_per_unit, why_not)
from .render import build_html
from .snapshot import SRC, screenshot_charts

CAPTION = 1000          # Telegram allows 1024 characters under a photo
MESSAGE = 4000          # ... and 4096 in a text message
DISCLAIMER = ("Backtests of this strategy showed no proven edge. Demo-account experiment, "
              "not advice.")

REASON = {
    "htf": "the 4H trend was not {w}",
    "leg": "price broke with no pullback first, so there was nothing to sweep or build an order block from",
    "sweep": "no liquidity sweep came before the break",
    "fvg": "the move left no fair value gap",
    "stale": "price had already revisited the order block",
    "risk": "the stop would have been {x:.1f} ATR away, outside the 0.3 to 4 ATR limit",
    "target": "no untouched liquidity at least {rr:g}R away to aim at",
    "mid": "the middle-timeframe trend was not {w}",
    "session": "it came outside the kill zones",
    "location": "the entry was on the wrong side of the higher-timeframe range",
}


# ---------------------------------------------------------------- helpers
def money(x: float) -> str:
    return f"{'-' if x < 0 else '+'}£{abs(x):,.0f}"


def parse_notes(text: str) -> tuple[list[str], dict[str, str]]:
    """'XAUUSD: text' lines (or '||'-separated) belong to that market, the rest to the overview."""
    general, per = [], {}
    for part in (text or "").replace("||", "\n").splitlines():
        part = part.strip()
        if not part:
            continue
        head, _, rest = part.partition(":")
        key = head.strip().upper()
        if rest.strip() and key in universe(True):
            per[key] = (per.get(key, "") + " " + rest.strip()).strip()
        else:
            general.append(part)
    return general, per


def held_status(sym: str, h: dict, df: pd.DataFrame, off: float, now: float, rates: dict,
                ext: tuple | None = None) -> dict:
    """How the user's own trade stands: floating result, and whether the feed shows it closed.
    `ext` = (high, low) of the hour still forming, which the closed candles do not include."""
    short = h["dir"] == "SHORT"
    sign = -1 if short else 1
    t0 = pd.Timestamp(h["fill"], tz="UTC")
    post = df[df.index >= t0]
    hi = float(post.high.max()) + off if len(post) else now
    lo = float(post.low.min()) + off if len(post) else now
    hi, lo = max(hi, now, *(ext[:1] if ext else ())), min(lo, now, *(ext[1:] if ext else ()))
    out = dict(pts=sign * (now - h["entry"]), risk=abs(h["sl"] - h["entry"]), state="open")
    if (hi >= h["sl"]) if short else (lo <= h["sl"]):
        out["state"] = "stopped"
    elif (lo <= h["tp"]) if short else (hi >= h["tp"]):
        out["state"] = "target"
    out["r"] = out["pts"] / out["risk"]
    lots = float(h.get("lots", 0) or 0)
    if lots:
        out["gbp"] = out["pts"] * lots * usd_per_unit(sym, rates) / rates.get("GBPUSD", 1.27)
    invalid = h.get("model_invalid")
    if invalid:
        out["invalid_hit"] = (hi >= invalid) if short else (lo <= invalid)
    pool = h.get("model_pool")
    if pool:
        out["pool_hit"] = (lo <= pool) if short else (hi >= pool)
    return out


# ---------------------------------------------------------------- analysis
def build_markets(data: dict, p: Params, offs: dict, rates: dict, held: dict | None = None,
                  lives: dict | None = None, min_score: int = 40) -> list[dict]:
    """One dict per market: chart payload plus everything the caption needs."""
    held, lives, out = held or {}, lives or {}, []
    for sym, df in data.items():
        if len(df) < 300:
            continue
        off = offs.get(sym, 0.0)
        res = scan_symbol(sym, df, p, off, lookback=60, min_score=min_score)
        sp = symbol_payload(sym, df, res, p, rates)
        last = len(df) - 1
        day = df.index[-1].normalize()
        prev = df.close[df.index < day]
        chg = float(df.close.iloc[-1] / prev.iloc[-1] - 1) * 100 if len(prev) else float("nan")
        live = lives.get(sym)
        px = live[0] if live else sp["price"]
        if live:
            sp["live"] = dict(p=round(px, sp["dec"]), t=f"{live[1]:%H:%M}")
        m = dict(sym=sym, df=df, off=off, res=res, sp=sp, chg=chg, live=live, px=px,
                 step=next_step(df, p, res["bias"]), why=why_not(df, p, 14), minrr=p.min_rr,
                 recent=[c for c in res["closed"] if c["score"] >= min_score and c["idx"] >= last - 36],
                 held=None)
        h = held.get(sym)
        if h:
            m["held"] = dict(h, **held_status(sym, h, df, off, px, rates,
                                              (live[2], live[3]) if live else None))
            t = pd.Timestamp(h["fill"], tz="UTC")
            sp["held"] = dict(h, i0=max(0, int((df.index[-len(sp["bars"]):] <= t).sum()) - 1))
        out.append(m)
    return out


def _f(m: dict, x: float) -> str:
    return f"{x:,.{price_decimals(m['sym'])}f}"


def _break_text(m: dict, r: dict) -> str:
    word = "bullish" if r["dir"] == "LONG" else "bearish"
    why = REASON[r["code"]].format(w=word, x=r["x"], rr=m.get("minrr", 1.0))
    way = "up" if r["dir"] == "LONG" else "down"
    return f"{r['time']:%H:%M} break {way} through {_f(m, r['level'])}: {why}."


def read_market(m: dict, note: str = "") -> list[tuple[int, str]]:
    """The model's read as (priority, line) pairs; low priority numbers survive trimming."""
    b, sp, d = m["res"]["bias"], m["sp"], price_decimals(m["sym"])
    L: list[tuple[int, str]] = []
    chg = f", {m['chg']:+.2f}% today" if np.isfinite(m["chg"]) else ""
    when = f"live {m['live'][1]:%H:%M} UTC" if m["live"] else f"last 1H close {sp['last']} UTC"
    L.append((0, f"{m['sym']}  {m['px']:,.{d}f}{chg}  ({when})"))
    pos = f" ({b['pd_pos']:.0%} of the 4H range)" if np.isfinite(b["pd_pos"]) else ""
    zone = {"Above range": "price above the 4H range", "Below range": "price below the 4H range",
            "n/a": "4H range unknown"}.get(b["zone"], f"price in {b['zone'].lower()}{pos}")
    L.append((0, f"4H {b['htf'].lower()} · 1H {b['ltf'].lower()} · {zone}"))
    if note:
        L.append((0, f"Claude's read: {note}"))

    h = m["held"]
    if h:
        side = h["dir"].lower()
        if h["state"] == "open":
            gbp = f", {money(h['gbp'])}" if "gbp" in h else ""
            L.append((0, f"YOUR {h['dir']} {_f(m, h['entry'])}: {h['pts']:+.{d}f} pts, {h['r']:+.2f}R{gbp}. "
                         f"Stop {_f(m, h['sl'])} ({abs(h['sl'] - m['px']):,.{d}f} pts away), "
                         f"target {_f(m, h['tp'])}."))
            if h.get("invalid_hit"):
                L.append((1, f"The model's {side} idea is invalid above {_f(m, h['model_invalid'])} and price is "
                             f"through it. Your stop is wider and still intact, but the reason for the entry "
                             f"is damaged."))
            elif h.get("model_invalid"):
                L.append((1, f"Idea is invalidated above {_f(m, h['model_invalid'])}."))
            if h.get("model_pool"):
                L.append((2, f"First liquidity pool {_f(m, h['model_pool'])} has been taken." if h.get("pool_hit")
                          else f"First liquidity pool on the way: {_f(m, h['model_pool'])}."))
        else:
            word = "stopped out" if h["state"] == "stopped" else "target reached"
            L.append((0, f"YOUR {h['dir']} {_f(m, h['entry'])}: the feed shows it {word}. "
                         f"Check your platform and update held.json."))

    for u in m["sp"]["setups"][:2]:
        sh = u["dir"] == "SHORT"
        if u["status"] == "pending":
            L.append((0, f"SETUP {'SELL' if sh else 'BUY'} LIMIT {_f(m, u['entry'])} · stop {_f(m, u['sl'])} · "
                         f"target {_f(m, u['tp'])} (1:{u['rr']}) · grade {u['grade']} {u['score']} · "
                         f"{u['ticket']['lots']:.2f} lots · valid until {u['expiresTxt']}"))
        else:
            r_live = (-1 if sh else 1) * (m["px"] - u["entry"]) / (abs(u["entry"] - u["sl"]) or 1.0)
            who = f"Model {u['dir'].lower()} {_f(m, u['entry'])} ({u['grade']} {u['score']})"
            if r_live <= -1:
                L.append((1, f"{who} had filled and the live price has now run through its stop (-1R). "
                             f"No new entry."))
            elif r_live >= u["rr"]:
                L.append((1, f"{who} had filled and the live price has reached its target (+{u['rr']}R)."))
            else:
                L.append((1, f"{who} is already filled, now {r_live:+.1f}R. No new entry."))
    if not m["sp"]["setups"]:
        L.append((1, "No setup passes every rule."))
    for c in m["recent"][-1:]:
        res = {"win": "hit its target", "loss": "was stopped out", "timeout": "timed out"}[c["status"]]
        L.append((2, f"Model {c['direction'].lower()} from {c['time']:%a %H:%M} ({c['grade']} {c['score']}) "
                     f"{res} ({c['r_now']:+.1f}R)."))

    ws = m["res"]["watch"][:2]
    if ws:
        sh, atr_ = ws[0]["dir"] == "SHORT", m["res"]["bias"]["atr"]
        lvls = [w["level"] + m["off"] for w in ws]
        gone = lambda x: (m["px"] >= x) if sh else (m["px"] <= x)   # noqa: E731
        todo = [f"{_f(m, x)} ({abs(x - m['px']) / atr_:.1f} ATR {'above' if sh else 'below'})"
                for x in lvls if not gone(x)]
        done = [_f(m, x) for x in lvls if gone(x)]
        side, idea = ("buy", "short") if sh else ("sell", "long")
        if todo:
            L.append((1, f"Watching {side} stops at {' and '.join(todo)}: if price spikes through one and "
                         f"closes back, that is the sweep a {idea} needs."))
        if done:
            L.append((1, f"{side.capitalize()} stops at {' and '.join(done)} already traded at the live price. "
                         f"If the 1H candle closes back {'under' if sh else 'over'} it, that was the sweep; "
                         f"if it closes {'above' if sh else 'below'} it, the level broke and the {idea} idea "
                         f"is off for now."))
    if not m["sp"]["setups"]:
        st = m["step"]
        if st["kind"] == "break":
            L.append((1, f"Next: a 1H close {'below' if st['dir'] == 'SHORT' else 'above'} "
                         f"{_f(m, st['level'] + m['off'])}, then a fair value gap and an untouched order block."))
        elif st["kind"] == "spent":
            L.append((1, f"Structure already broke {'down' if st['dir'] == 'SHORT' else 'up'} through "
                         f"{_f(m, st['level'] + m['off'])} with no pullback. I want a bounce, a fresh break "
                         f"after it, then a gap and an untouched order block. Chasing is not in the rules."))
        else:
            L.append((1, "4H structure has no clear direction, so no entries are allowed."))
    seen = set()
    for r in m["why"]:
        if (r["code"], r["dir"]) in seen or len(seen) >= 2:
            continue
        seen.add((r["code"], r["dir"]))
        L.append((2, "Skipped: " + _break_text(m, dict(r, level=r["level"] + m["off"]))))
    return L


def trim(lines: list[tuple[int, str]], limit: int = CAPTION) -> str:
    """Join lines; if too long, drop the lowest-priority lines first."""
    keep = list(range(len(lines)))
    size = lambda ks: sum(len(lines[k][1]) + 1 for k in ks)  # noqa: E731
    while size(keep) > limit and len(keep) > 1:
        worst = max(keep, key=lambda k: (lines[k][0], k))
        if lines[worst][0] == 0:
            break
        keep.remove(worst)
    text = "\n".join(lines[k][1] for k in keep)
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def caption(m: dict, note: str = "") -> str:
    return trim(read_market(m, note))


def overview(markets: list[dict], now: pd.Timestamp, general: list[str]) -> str:
    L = [f"SMC market brief · {now:%a %d %b %H:%M} UTC", ""]
    live = [m for m in markets if m["sp"]["setups"]]
    pend = [(m, u) for m in live for u in m["sp"]["setups"] if u["status"] == "pending"]
    if pend:
        L.append("Setups waiting for a fill:")
        L += [f"  {m['sym']} {u['dir']} {u['grade']} {u['score']} @ {_f(m, u['entry'])}" for m, u in pend]
    else:
        L.append("No setup passes every rule on any of the 10 markets right now.")
    for g, word in (("Bearish", "bearish"), ("Bullish", "bullish"), ("Neutral", "no clear direction")):
        names = [m["sym"] for m in markets if m["res"]["bias"]["htf"] == g]
        if names:
            L.append(f"4H {word}: {', '.join(names)}")
    moves = sorted((m for m in markets if np.isfinite(m["chg"])), key=lambda m: -abs(m["chg"]))[:3]
    if moves:
        L.append("Biggest moves today: " + ", ".join(f"{m['sym']} {m['chg']:+.2f}%" for m in moves))
    for m in markets:
        h = m["held"]
        if h:
            L.append("")
            if h["state"] == "open":
                gbp = f" ({money(h['gbp'])})" if "gbp" in h else ""
                L.append(f"Your {m['sym']} {h['dir'].lower()} from {_f(m, h['entry'])}: "
                         f"{h['pts']:+.{price_decimals(m['sym'])}f} pts, {h['r']:+.2f}R{gbp}.")
            else:
                L.append(f"Your {m['sym']} {h['dir'].lower()}: feed shows it "
                         f"{'stopped out' if h['state'] == 'stopped' else 'at target'}.")
    if general:
        L += ["", "Claude's read:"] + [f"  {g}" for g in general]
    L += ["", "Charts follow, one per market, each with what the model is thinking. "
          "Gold and the indices come from futures (about 10 minutes delayed), shifted to broker prices.",
          DISCLAIMER]
    return "\n".join(L)


def order(markets: list[dict]) -> list[dict]:
    key = lambda m: (0 if (m["held"] or m["sp"]["setups"]) else 1,   # noqa: E731
                     0 if m["sym"] in ("XAUUSD", "NAS100", "US30") else 1)
    return sorted(markets, key=key)


def page(markets: list[dict], now: pd.Timestamp) -> str:
    sps = [m["sp"] for m in markets]
    payload = dict(
        sub=f"Market brief {now:%a %d %b %H:%M} UTC.", foot=DISCLAIMER,
        syms=sps, alerts=alert_rules(sps), src={m["sym"]: SRC.get(m["sym"], "Yahoo spot FX") for m in markets},
        start=sps[0]["sym"])
    return build_html(payload, "SMC market brief", "Every market on the 1-hour chart with the model's read.")


# ---------------------------------------------------------------- run
def send(notifiers: list, text: str, images: list[tuple[Path | None, str]], pause: float = 1.2):
    """Overview text first, then one photo per market (text only if its chart could not be drawn)."""
    for n in notifiers:
        if hasattr(n, "send_text"):
            n.send_text(text)
    for png, cap in images:
        time.sleep(pause)
        for n in notifiers:
            if png is not None and hasattr(n, "send_image"):
                if n.send_image(png, cap):
                    continue
            if hasattr(n, "send_text"):
                n.send_text(cap)


def run(load, p: Params, notifiers: list, out_dir: str = "brief_images", notes: str = ""):
    data = load()
    try:
        offs = live_offsets()
    except Exception:  # noqa: BLE001
        offs = {}
    rates = {s: float(d.close.iloc[-1]) for s, d in data.items()}
    rates.setdefault("GBPUSD", 1.27)
    held = load_held()
    lives = {s: live_price(s, offs.get(s, 0.0)) for s in data}
    markets = order(build_markets(data, p, offs, rates, held, {k: v for k, v in lives.items() if v}))
    if not markets:
        raise RuntimeError("no market data loaded")
    now = pd.Timestamp.now(tz="UTC")
    general, per = parse_notes(notes)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    html = out / "brief.html"
    html.write_text(page(markets, now))
    try:
        pngs = screenshot_charts(html, [m["sym"] for m in markets], out)
    except Exception as e:  # noqa: BLE001
        print(f"[brief] charts could not be drawn: {e}", flush=True)
        pngs = {}
    items = [(pngs.get(m["sym"]), caption(m, per.get(m["sym"], ""))) for m in markets]
    send(notifiers, overview(markets, now, general), items)
    print(f"brief sent: {len(markets)} markets, {len(pngs)} charts", flush=True)
