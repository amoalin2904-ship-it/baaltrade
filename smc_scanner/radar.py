"""Opportunity radar: live setups, the levels that could become one, tickets and alerts.

Prices are shown in *broker* terms: Yahoo feed price + a per-market offset. Gold uses a
fixed spot-vs-futures basis measured on the user's own quote; the two indices use the cash
index (^NDX, ^DJI) at the futures' last bar. FX needs no offset.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path

import numpy as np
import pandas as pd

from .config import INDICES, Params, price_decimals, universe
from .data import tf_offset
from .engine import simulate
from .smc import _long_setups, bias_summary, detect_setups, market_structure, mirror

GOLD_BASIS = float(os.environ.get("SMC_GOLD_BASIS", "-22.5"))   # broker spot minus GC=F
CASH = {"NAS100": "^NDX", "US30": "^DJI"}
ACCOUNT_GBP = float(os.environ.get("SMC_ACCOUNT_GBP", "100000"))
RISK_PCT = float(os.environ.get("SMC_RISK_PCT", "1.0"))


def live_offsets(gold_basis: float = GOLD_BASIS) -> dict:
    """Broker price minus Yahoo futures price for the markets where the feed differs."""
    import yfinance as yf
    off = {"XAUUSD": gold_basis}
    for sym, cash in CASH.items():
        try:
            # 2d, not 1d: Yahoo's 1d window starts at midnight New York time, so for the first ~10
            # minutes of each day the delayed futures feed returns nothing and the offset fell to 0.
            fut = yf.Ticker(INDICES[sym]).history(period="2d", interval="1m")["Close"]
            csh = yf.Ticker(cash).history(period="2d", interval="1m")["Close"]
            # Compare the two at the same minutes. Subtracting the futures' latest price from an older cash
            # close (cash is shut overnight) would fold the whole overnight move into the offset.
            both = pd.concat([csh.rename("c"), fut.rename("f")], axis=1, join="inner").dropna()
            off[sym] = float((both["c"] - both["f"]).tail(10).median())
        except Exception:
            off[sym] = 0.0
    return off


def live_price(sym: str, off: float = 0.0):
    """Latest 1-minute price in broker terms: (price, UTC time, high, low of the current hour),
    or None if the feed is empty. The hour's high/low cover the candle that is still forming.
    (Gold, NAS100 and US30 futures run about 10 minutes behind; the cash indices do not. While a cash
    index is shut, NAS100 and US30 come from the futures plus `off`, as the broker's quote follows them.)"""
    import yfinance as yf
    try:
        h, o = None, off
        if sym in CASH:
            h = yf.Ticker(CASH[sym]).history(period="2d", interval="1m")
            h = None if h is None or h.empty else h
            if h is not None:
                h.index = pd.to_datetime(h.index, utc=True)
                o = 0.0
                if pd.Timestamp.now(tz="UTC") - h.index[-1] > pd.Timedelta(minutes=30):
                    h = None          # the cash index is shut (nights, before the open): its last price is old
        if h is None:                 # gold, FX, and the indices while their cash market is shut
            h = yf.Ticker(universe(True)[sym]).history(period="2d", interval="1m")
            if h is None or h.empty:
                return None
            h.index = pd.to_datetime(h.index, utc=True)
            o = off
        cur = h[h.index >= h.index[-1].floor("h")]
        return (float(h["Close"].iloc[-1]) + o, h.index[-1],
                float(cur["High"].max()) + o, float(cur["Low"].min()) + o)
    except Exception:  # noqa: BLE001
        return None


def load_held(path=None) -> dict:
    """The user's own open trades in broker prices (held.json at the repo root), if any."""
    path = Path(path or os.environ.get("SMC_HELD") or Path(__file__).resolve().parents[1] / "held.json")
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, ValueError):
        return {}


def next_step(df: pd.DataFrame, p: Params, bias: dict) -> dict:
    """What has to happen next for an entry in the direction of the 4H trend."""
    d = {"Bearish": -1, "Bullish": 1}.get(bias["htf"], 0)
    if d == 0:
        return dict(kind="none")
    st = market_structure(df, p.swing_len)
    brk = float((st.last_lo if d == -1 else st.last_hi)[-1])
    if not np.isfinite(brk):
        return dict(kind="none")
    close = df.close.iloc[-1]
    spent = close <= brk if d == -1 else close >= brk
    return dict(kind="spent" if spent else "break", level=brk, dir="SHORT" if d == -1 else "LONG")


def why_not(df: pd.DataFrame, p: Params, bars: int = 14) -> list[dict]:
    """Recent 1H structure breaks that did NOT become a setup, with the rule that stopped them."""
    last, out = len(df) - 1, []
    for direction, frame, sign in (("LONG", df, 1), ("SHORT", mirror(df), -1)):
        rej: list = []
        _long_setups(frame, p, rej)
        out += [dict(r, dir=direction, level=sign * r["level"], time=df.index[r["idx"]])
                for r in rej if r["idx"] >= last - bars]
    return sorted(out, key=lambda r: -r["idx"])


def watch_levels(df: pd.DataFrame, p: Params, bias: dict, max_atr: float = 3.5, keep: int = 2):
    """Unswept liquidity on the side price must raid before an aligned setup can form."""
    d = {"Bearish": -1, "Bullish": 1}.get(bias["htf"], 0)
    if d == 0:
        return []
    st = market_structure(df, p.swing_len)
    h, l = df.high.values, df.low.values
    n, last, price, a = p.swing_len, len(df) - 1, df.close.iloc[-1], bias["atr"]
    out = []
    for q in np.flatnonzero(st.sh if d == -1 else st.sl)[::-1][:40]:
        if q + n > last:
            continue
        lvl = h[q] if d == -1 else l[q]
        later = h[q + 1:].max() if d == -1 else l[q + 1:].min()
        if (later > lvl) if d == -1 else (later < lvl):
            continue
        dist = (lvl - price) / a if d == -1 else (price - lvl) / a
        if 0 < dist <= max_atr and not any(abs(o["level"] - lvl) < 0.05 * a for o in out):
            out.append(dict(level=float(lvl), idx=int(q), dist_atr=float(dist),
                            dir="SHORT" if d == -1 else "LONG"))
    out.sort(key=lambda x: x["dist_atr"])
    return out[:keep]


def usd_per_unit(sym: str, rates: dict) -> float:
    """USD P/L per 1.00 of price movement per 1 lot (assumed standard contracts)."""
    if sym == "XAUUSD":
        return 100.0
    if sym in INDICES:
        return 1.0                      # CFD contract sizes vary by broker: check yours
    if sym in ("USDJPY", "USDCHF", "USDCAD"):
        return 100_000.0 / rates[sym]
    return 100_000.0


def ticket_dist(sym: str, risk: float, reward: float, rates: dict) -> dict:
    """Lots so that `risk` (price units from entry to stop) costs RISK_PCT of the account."""
    unit = usd_per_unit(sym, rates)
    gbpusd = rates["GBPUSD"]
    risk_usd = ACCOUNT_GBP * RISK_PCT / 100 * gbpusd
    lots = math.floor(risk_usd / (risk * unit) * 100) / 100
    return dict(lots=lots, risk_gbp=lots * risk * unit / gbpusd,
                reward_gbp=lots * reward * unit / gbpusd,
                account=ACCOUNT_GBP, risk_pct=RISK_PCT)


def ticket(sym: str, s: dict, rates: dict, off: float) -> dict:
    return ticket_dist(sym, abs(s["entry"] - s["sl"]), abs(s["tp"] - s["entry"]), rates)


def explain(sym: str, s: dict, df: pd.DataFrame, off: float, p: Params) -> list[dict]:
    """The working out: every rule the setup passed and the score points it earned."""
    dec = price_decimals(sym)
    P = lambda x: f"{x + off:,.{dec}f}"           # noqa: E731
    T = lambda i: df.index[i].strftime("%a %H:%M")  # noqa: E731
    short = s["direction"] == "SHORT"
    word = "bearish" if short else "bullish"
    res = lambda ok, label, pts, mx, detail: dict(ok=bool(ok), label=label, pts=pts, max=mx,  # noqa: E731
                                                  detail=detail)
    swept = s["sweep_idx"] >= 0
    side = "high" if short else "low"
    out = [res(s["htf_trend"] == (-1 if short else 1), f"4H structure {word}", 40, 40,
               f"Last 4-hour break was {'down' if short else 'up'}, so trade with it.")]
    out.append(res(swept, "Liquidity sweep", 20 if swept else 0, 20,
                   (f"Swing {side} {P(s['sweep_level'])} ({T(s['sweep_idx'])}) was taken out by "
                    f"{P(s['leg_price'])} ({T(s['leg_idx'])}): stops run, then price reversed.")
                   if swept else "No prior swing taken."))
    out.append(res(True, f"{s['kind']} (structure break)", 5 if s["kind"] == "CHoCH" else 0, 5,
                   f"{T(s['idx'])} candle closed {'below' if short else 'above'} {P(s['brk_level'])}."
                   + (" Reversal break." if s["kind"] == "CHoCH" else " Continuation break (no bonus).")))
    z = s["fvg_zones"][0] if s["fvg_zones"] else None
    out.append(res(s["displaced"], "Displacement + FVG", 10 if s["displaced"] else 0, 10,
                   (f"{s['fvgs']} fair value gap(s); first {P(z[1])} to {P(z[2])}. " if z else "")
                   + ("Impulse candle of 1.2+ ATR." if s["displaced"] else "No 1.2 ATR impulse candle.")))
    pos = s["pd_pos"]
    zone = "premium" if short else "discount"
    out.append(res(s["discount"], f"Entry in {zone} of 4H range", 10 if s["discount"] else 0, 10,
                   f"Entry sits {pos:.0%} of the way up the 4-hour range" if np.isfinite(pos)
                   else "Range unknown"))
    out.append(res(s["killzone"], "Killzone (07-10, 12-15 UTC)", 10 if s["killzone"] else 0, 10,
                   f"Signal candle opened {df.index[s['idx']].strftime('%H:%M')} UTC."))
    out.append(res(s["rr"] >= 4, "Reward:risk 4 or better", 5 if s["rr"] >= 4 else 0, 5,
                   f"{s['rr']:.1f}R to the target."))
    return out


def scan_symbol(sym: str, df: pd.DataFrame, p: Params, off: float = 0.0, lookback: int = 60,
                min_score: int = 40) -> dict:
    bias = bias_summary(df, p)
    out = dict(sym=sym, bias=bias, off=off, setups=[], closed=[], watch=watch_levels(df, p, bias))
    last = len(df) - 1
    for s in detect_setups(df, p):
        if s["idx"] < last - lookback or s["score"] < min_score:
            continue
        r = simulate(df, s, p)
        if r["status"] not in ("pending", "open"):
            if r["status"] in ("win", "loss", "timeout"):       # already played out: context only
                out["closed"].append(dict(s, status=r["status"], r_now=float(r["r"]),
                                          exit_idx=r["exit_idx"]))
            continue
        s = dict(s, status=r["status"], r_now=None if r["status"] == "pending" else float(r["r"]),
                 fill_idx=r["fill_idx"],
                 expires=df.index[s["idx"]] + (p.fill_window + 1) * tf_offset(p.ltf))
        out["setups"].append(s)
    out["setups"].sort(key=lambda x: -x["score"])
    return out


def symbol_payload(sym: str, df: pd.DataFrame, res: dict, p: Params, rates: dict,
                   nbars: int = 130) -> dict:
    off, dec = res["off"], price_decimals(sym)
    start = max(0, len(df) - nbars)
    d = df.iloc[start:]
    R = lambda x: round(float(x) + off, dec)       # noqa: E731
    L = lambda i: max(0, int(i) - start)           # noqa: E731
    b = res["bias"]
    setups = []
    for n, s in enumerate(res["setups"], 1):
        z = s["fvg_zones"]
        tk = ticket(sym, s, rates, off)
        setups.append(dict(
            id=f"{sym}-{n}", dir=s["direction"], grade=s["grade"], score=s["score"],
            status=s["status"], rNow=None if s["r_now"] is None else round(s["r_now"], 2),
            entry=R(s["entry"]), sl=R(s["sl"]), tp=R(s["tp"]), tp1=R(s["tp1"]) if np.isfinite(s["tp1"]) else None,
            rr=round(s["rr"], 1), risk=round(abs(s["entry"] - s["sl"]), dec), atr=round(float(s["atr"]), dec),
            i0=L(s["idx"]), formed=s["time"].strftime("%a %d %b %H:%M"),
            fillI=None if s["fill_idx"] is None else L(s["fill_idx"]),
            ob=dict(i=L(s["ob_idx"]), lo=R(s["ob_lo"]), hi=R(s["ob_hi"])),
            fvg=[[L(k - 1), R(min(lo, hi)), R(max(lo, hi))] for k, lo, hi in z],
            sweep=None if s["sweep_idx"] < 0 else dict(level=R(s["sweep_level"]), i0=L(s["sweep_idx"]),
                                                       i1=L(s["leg_idx"]), ext=R(s["leg_price"])),
            brk=dict(level=R(s["brk_level"]), i0=L(s["brk_pivot"]), i1=L(s["idx"])),
            checks=explain(sym, s, df, off, p), ticket=tk,
            expires=int(s["expires"].timestamp()),
            expiresTxt=s["expires"].strftime("%a %d %b %H:%M UTC"),
        ))
    watch = [dict(level=R(w["level"]), i=L(w["idx"]), dir=w["dir"], dist=round(w["dist_atr"], 1))
             for w in res["watch"]]
    hi, lo = df.close.iloc[-1], df.close.iloc[-1]
    from .smc import htf_context
    ctx = htf_context(df, p)
    rng = [R(ctx.htf_lo.iloc[-1]), R(ctx.htf_hi.iloc[-1])] if np.isfinite(ctx.htf_hi.iloc[-1]) else None
    return dict(sym=sym, dec=dec, off=round(off, 2), minrr=p.min_rr, price=R(df.close.iloc[-1]),
                atr=round(float(b["atr"]), dec),
                bias=dict(htf=b["htf"], ltf=b["ltf"], zone=b["zone"],
                          pos=None if not np.isfinite(b["pd_pos"]) else round(float(b["pd_pos"]), 2)),
                bars=[[int(t.timestamp()), R(r.open), R(r.high), R(r.low), R(r.close)]
                      for t, r in d.iterrows()],
                range=rng, setups=setups, watch=watch, last=d.index[-1].strftime("%a %d %b %H:%M"))


def alert_rules(payloads: list[dict], held: dict | None = None) -> list[dict]:
    """Price alerts: entry touches, liquidity-sweep watch levels and levels on a held trade."""
    rules = []
    for sp in payloads:
        px = sp["price"]
        for s in sp["setups"]:
            if s["status"] == "pending":
                rules.append(dict(sym=sp["sym"], kind="entry", level=s["entry"], setup=s["id"],
                                  trig="up" if s["entry"] > px else "down",
                                  note=f"{s['dir']} {s['grade']} {s['score']} entry zone touched"))
        for w in sp["watch"]:
            rules.append(dict(sym=sp["sym"], kind="sweep", level=w["level"], setup=None,
                              trig="up" if w["dir"] == "SHORT" else "down",
                              note=f"{w['dir']} idea: {'buy' if w['dir'] == 'SHORT' else 'sell'} stops at {w['level']} get run"))
    for sym, h in (held or {}).items():
        sp = next((x for x in payloads if x["sym"] == sym), None)
        if not sp:
            continue
        up_is_bad = h["dir"] == "SHORT"
        rules.append(dict(sym=sym, kind="manage", level=h["invalid"], setup=None,
                          trig="up" if up_is_bad else "down", note=f"{sym} held trade: setup invalidation"))
        rules.append(dict(sym=sym, kind="manage", level=h["pool"], setup=None,
                          trig="down" if up_is_bad else "up", note=f"{sym} held trade: first liquidity pool"))
    for i, r in enumerate(rules):
        r["id"] = f"A{i + 1}"
    return rules
