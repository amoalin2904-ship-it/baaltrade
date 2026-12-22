"""Lower-chart entries inside a 1H setup: "ENTER NOW" at market from the 1, 5 and 15 minute charts.

The 1H model (smc.py) finds a setup: a direction, an order-block entry, a stop and a liquidity target.
Its own order is a limit order that waits at the order block. On 22 Dec 2026 the owner asked for the
alert scan to run every 30 minutes and, when a scan shows a possible entry, to go down to the lower
charts and look for the entry there. This module is that step. The rules were written down before the
first run and are NOT tuned (they are the break-of-structure triggers of scripts/ltf_market_study.py):

  alive    the setup has not touched its 1H stop or its target since the signal candle closed, and the
           limit order's 24 hours are not over
  anchor   the minute price first traded back to the order-block entry ("tapped"); if it has not yet,
           the close of the 1H signal candle
  trigger  the first 1m / 5m / 15m candle after the anchor that CLOSES beyond the highest high (long) or
           the lowest low (short) of the previous N candles of that chart (N = 10 / 12 / 8), within
           60 / 60 / 120 minutes of the anchor
  stop     beyond the lowest low (long) since the anchor and under the N candles that made the break,
           0.05 1H-ATR further; never wider than the 1H setup's stop; never closer than the spread allows
           (the spread must be at most MAX_COST_R of the stop distance)
  target   the 1H setup's target (resting liquidity), unchanged
  alert    only when the trigger is at most FRESH_MIN minutes old, the price right now still pays at least
           `min_rr` from here, and the quote is not too old (gold and index futures run ~10 minutes late:
           they are allowed, with a line telling you to check the platform price)

One alert per setup, and one open lower-chart trade per market at a time. Later scans follow it up
(target / stop / time limit) so a forward record builds up in Telegram: that record is how this is
judged, because the backtests (README) found no proven edge on the lower charts.

`scan` is the one function used live and in scripts/ltf_replay.py, and it only reads candles that had
finished by the `wall` time it is given, so the replay measures what the alert does.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import COSTS, GOLD, INDICES, Params, price_decimals
from .data import resample
from .execnow import age_limit, execute_lines, market_view, side_word
from .smc import detect_setups

TFS = ("1m", "5m", "15m")
TFMIN = {"1m": 1, "5m": 5, "15m": 15}
NTRIG = {"1m": 10, "5m": 12, "15m": 8}            # trigger = close beyond the previous N candles
WINDOW_MIN = {"1m": 60, "5m": 60, "15m": 120}     # minutes after the anchor in which the trigger must print
FRESH_MIN = 40.0                                  # a trigger older than this is not sent (scans are 30 minutes apart)
MAX_COST_R = 0.10                                 # spread / stop distance: a closer stop is pushed out to this, and a market
                                                  # price closer to the stop than this is not entered. 0.10 is what the 1H
                                                  # entry costs on a typical stop (README: 0.09R); with no edge a trade costs
                                                  # spread / stop, so a tighter stop only adds cost
STOP_BUFFER_ATR = 0.05
HOLD_HOURS = 36.0                                 # a sent entry that has not resolved by then is closed at market
MIN = 60_000_000_000                              # one minute in nanoseconds
BIG = 10 ** 9


def _ns(idx) -> np.ndarray:
    return idx.values.astype("datetime64[ns]").astype("int64")


def _ts(ns: int) -> pd.Timestamp:
    return pd.Timestamp(int(ns), tz="UTC")


class Pack:
    """1-minute bars and the 5m / 15m charts built from them, as numpy arrays in "long space" for both
    directions (a short is a long on negated prices), with the break-of-structure flags worked out once."""

    def __init__(self, m1: pd.DataFrame):
        m1 = m1[~m1.index.duplicated()].sort_index()
        self.t1 = _ns(m1.index)
        self.tf = {}
        for tf in TFS:
            df = m1 if tf == "1m" else resample(m1, tf)
            o, h, l, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
            n, side = NTRIG[tf], {}
            for d, (O, H, L, C) in ((1, (o, h, l, c)), (-1, (-o, -l, -h, -c))):
                prev_hi = pd.Series(H).rolling(n).max().shift(1).to_numpy()
                base = pd.Series(L).rolling(n).min().to_numpy()
                side[d] = dict(o=O, h=H, l=L, c=C, brk=C > prev_hi, base=base)
            self.tf[tf] = dict(t=_ns(df.index), side=side)


def scan(s: dict, pk: Pack, wall: pd.Timestamp, p: Params, cost: float = 0.0, tfs=TFS) -> dict:
    """Look for a lower-chart entry inside the 1H setup `s`, using only candles finished by `wall`.

    Returns dict(status, entries, why?). status: 'waiting' (price has not come back yet, no trigger),
    'tapped' (it has, no trigger yet), 'trigger' (see entries), 'dead' (stop or target already touched),
    'expired' (the limit order's life is over). Each entry: tf, kind ('pullback' after the tap,
    'continuation' before it), anchor, trigger (when the trigger candle closed), price (that candle's
    close), sl, tp, risk, rr (from `price`), n, tapped, cost. Prices are in the same terms as `s`."""
    d = 1 if s["direction"] == "LONG" else -1
    e, st, tp = d * s["entry"], d * s["sl"], d * s["tp"]
    t1, wall_ns = pk.t1, int(wall.value)
    t0 = int((s["time"] + pd.Timedelta(hours=1)).value)                 # the 1H signal candle has closed
    i0 = int(np.searchsorted(t1, t0))
    iend = int(np.searchsorted(t1, wall_ns - MIN, side="right"))        # 1-minute bars finished by `wall`
    out = dict(status="waiting", entries=[])
    if iend <= i0:
        return out
    S1 = pk.tf["1m"]["side"][d]
    seg_l, seg_h = S1["l"][i0:iend], S1["h"][i0:iend]
    dead = np.flatnonzero((seg_l <= st) | (seg_h >= tp))
    if dead.size:
        j = i0 + int(dead[0])
        return dict(out, status="dead", at=_ts(t1[j]),
                    why="target reached" if S1["h"][j] >= tp else "stop touched")
    tap = np.flatnonzero(seg_l <= e)
    tapped = bool(tap.size)
    a_i = i0 + int(tap[0]) if tapped else i0
    if tapped and t1[a_i] > t0 + int(p.fill_window * 3600e9):
        return dict(out, status="expired", why="the limit order's 24 hours were over before price came back")
    a_t = int(t1[a_i])
    limit = min(wall_ns, int(t1[iend - 1]) + MIN)                       # nothing after the newest finished minute
    for tf in tfs:
        T, S, span = pk.tf[tf], pk.tf[tf]["side"][d], TFMIN[tf] * MIN
        kmax = int(np.searchsorted(T["t"], limit - span, side="right"))  # candles that are complete
        ks = int(np.searchsorted(T["t"], a_t))
        ke = min(kmax, int(np.searchsorted(T["t"], a_t + WINDOW_MIN[tf] * MIN)))
        hit = np.flatnonzero(S["brk"][ks:ke]) if ke > ks else np.array([], dtype=int)
        if not hit.size:
            continue
        k = ks + int(hit[0])
        tc = int(T["t"][k]) + span                                      # the trigger candle has closed
        px = float(S["c"][k])
        j = int(np.searchsorted(t1, tc))
        since = float(S1["l"][a_i:max(j, a_i + 1)].min())               # pullback low (long space)
        low = min(since, float(S["base"][k])) - STOP_BUFFER_ATR * s["atr"]
        min_dist = cost / MAX_COST_R if cost else 0.0
        stop = max(min(low, px - min_dist), st)                         # never wider than the 1H stop
        risk = px - stop
        if not (0 < risk and px < tp) or risk < min_dist * (1 - 1e-9):
            out.setdefault("skipped", []).append((tf, "stop would be closer than the spread allows"))
            continue
        out["entries"].append(dict(
            tf=tf, kind="pullback" if tapped else "continuation", anchor=_ts(a_t), trigger=_ts(tc),
            price=d * px, sl=d * stop, tp=s["tp"], risk=risk, rr=(tp - px) / risk, n=NTRIG[tf],
            tapped=tapped, cost=cost))
    out["status"] = "trigger" if out["entries"] else ("tapped" if tapped else "waiting")
    return out


def fresh(entries: list, wall: pd.Timestamp) -> list:
    """Entries whose trigger is recent enough to send, newest first (the smaller chart first on a tie)."""
    keep = [e for e in entries if (wall - e["trigger"]).total_seconds() / 60 <= FRESH_MIN]
    return sorted(keep, key=lambda e: (-e["trigger"].value, TFMIN[e["tf"]]))


def entry_view(sym: str, s: dict, ent: dict, off: float, q, p: Params, rates: dict) -> dict:
    """The market-order view of one lower-chart entry at the price right now (broker terms).
    `q` is (price in broker terms, quote age in minutes) or None."""
    from .radar import ticket_dist
    if (sym in GOLD or sym in INDICES) and off == 0.0:    # levels are in futures terms: no broker price to compare
        q = None
    price, age = q if q else (ent["price"] + off, None)
    cost = ent.get("cost") or 0.0
    m = market_view(s["direction"], s["entry"] + off, ent["sl"] + off, ent["tp"] + off, price, s["atr"],
                    p.min_rr, p.max_risk_atr, age, max_age_min=age_limit(sym),
                    min_risk=cost / MAX_COST_R if cost else 0.0)
    if m["ok"]:
        m.update(ticket_dist(sym, m["risk"], m["reward"], rates))
    return m


def ltf_key(sym: str, s: dict) -> str:
    """Alert-memory key; the time is the third part so alerts.check's 30-day clean-up handles it."""
    return f"{sym}|{s['direction']}|{s['time']:%Y-%m-%dT%H:%M}|ltf"


def ltf_message(sym: str, s: dict, ent: dict, m: dict, off: float, wall: pd.Timestamp):
    side, long_ = side_word(s["direction"]), s["direction"] == "LONG"
    dec = price_decimals(sym)

    def fmt(x):
        return f"{x:.{dec}f}"
    lim = fmt(s["entry"] + off)
    title = f"[{s['grade']} {s['score']}] {side} {sym} - ENTER NOW at market  1:{m['rr']:.1f}  ({ent['tf']} entry)"
    closing = (f"Your 1H limit {side} {lim} filled when price touched it: this is instead of it, not on top"
               if ent["tapped"] else f"Your 1H limit {side} {lim} has not filled: cancel it if you take this")
    lines = execute_lines(fmt, m, m.get("lots"), m.get("risk_gbp"), None, closing)
    ago = (wall - ent["trigger"]).total_seconds() / 60
    brk = (f"{ent['tf']} candle closed {'above' if long_ else 'below'} its last {ent['n']} candles at "
           f"{ent['trigger']:%H:%M} UTC ({ago:.0f} min ago)")
    lines.append(f"Why     {brk}, after price came back to the order block at {ent['anchor']:%H:%M}" if ent["tapped"]
                 else f"Why     {brk}; price has not come back to the order block, so this follows the move")
    lines.append(f"Setup   1H {s['grade']} {s['score']} {side} formed {s['time']:%a %d %b %H:%M} UTC")
    if ent["cost"] and m["risk"] > 0:
        lines.append(f"Spread  about {ent['cost'] / m['risk']:.2f}R of the stop (cost table; check your platform)")
    if off:
        lines.append(f"Prices are broker-adjusted (feed {off:+.2f}); check your platform.")
    return title, "\n".join(lines)


def resolve(rec: dict, pk: Pack, wall: pd.Timestamp):
    """Walk an entry that was sent forward on finished 1-minute bars (stop first when one bar touches
    both). Returns dict(status, r, at) once it has ended, else None. r is net of the cost table."""
    d = 1 if rec["dir"] == "LONG" else -1
    off, sent = rec.get("off", 0.0), pd.Timestamp(rec["sent"])
    e, st, tp = d * (rec["price"] - off), d * (rec["sl"] - off), d * (rec["tp"] - off)
    risk = e - st
    if risk <= 0:
        return None
    t1 = pk.t1
    i0 = int(np.searchsorted(t1, int(sent.ceil("min").value)))
    iend = int(np.searchsorted(t1, int(wall.value) - MIN, side="right"))
    if iend <= i0:
        return None
    S = pk.tf["1m"]["side"][d]
    l, h = S["l"][i0:iend], S["h"][i0:iend]
    ks, kt = np.flatnonzero(l <= st), np.flatnonzero(h >= tp)
    ks, kt = int(ks[0]) if ks.size else BIG, int(kt[0]) if kt.size else BIG
    cost_r = rec.get("cost", 0.0) / risk
    if ks < BIG and ks <= kt:
        return dict(status="loss", r=-1.0 - cost_r, at=_ts(t1[i0 + ks]).isoformat())
    if kt < BIG:
        return dict(status="win", r=(tp - e) / risk - cost_r, at=_ts(t1[i0 + kt]).isoformat())
    if (t1[iend - 1] - int(sent.value)) / 3.6e12 >= HOLD_HOURS:
        return dict(status="timeout", r=(float(S["c"][iend - 1]) - e) / risk - cost_r, at=_ts(t1[iend - 1]).isoformat())
    return None


def record_line(state: dict) -> str:
    done = [v for v in state.values() if isinstance(v, dict) and v.get("status") in ("win", "loss", "timeout")]
    if not done:
        return "Lower-chart record: no closed trades yet"
    w = sum(v["status"] == "win" for v in done)
    x = sum(v["status"] == "loss" for v in done)
    return (f"Lower-chart record (last 30 days): {len(done)} closed, {w} target, {x} stop, "
            f"net {sum(v['r'] for v in done):+.1f}R after spread")


RESULT_TEXT = {"win": "TARGET HIT", "loss": "STOPPED OUT", "timeout": "CLOSED (time limit)"}


def result_message(sym: str, rec: dict, state: dict):
    side = "BUY" if rec["dir"] == "LONG" else "SELL"
    dec = price_decimals(sym)

    def fmt(x):
        return f"{x:.{dec}f}"
    title = (f"[{rec.get('grade', '?')} {rec.get('score', '')}] {sym} {side} lower-chart entry: "
             f"{RESULT_TEXT[rec['status']]}  ({rec['r']:+.1f}R)")
    body = (f"The {rec.get('tf', '?')} entry the ENTER NOW alert described, not necessarily your own trade.\n"
            f"Entry {fmt(rec['price'])}  Stop {fmt(rec['sl'])}  Target {fmt(rec['tp'])}\n"
            f"Alert sent {pd.Timestamp(rec['sent']):%a %d %b %H:%M} UTC\n" + record_line(state))
    return title, body


def check_ltf(data: dict, p: Params, state: dict, min_grade: str, offs: dict, get_m1, live,
              wall: pd.Timestamp | None = None) -> list:
    """The lower-chart step of an alert run. `data` are the 1H candles per market, `get_m1(sym)` returns that
    market's 1-minute bars (same price terms as `data`) or None, `live(sym)` is as in alerts.check.
    `state` is mutated. Returns the (title, body) messages: results of earlier entries, then new ENTER NOWs."""
    from .alerts import GRADES, _rates
    wall = pd.Timestamp.now(tz="UTC") if wall is None else wall
    rates, packs, msgs = _rates(data), {}, []

    def pack(sym):
        if sym not in packs:
            try:
                m1 = get_m1(sym)
                packs[sym] = Pack(m1) if m1 is not None and len(m1) > 50 else None
            except Exception as e:  # noqa: BLE001  (the 1H alerts must go out whatever happens here)
                print(f"[ltf] {sym}: {e}", flush=True)
                packs[sym] = None
        return packs[sym]

    for k, rec in list(state.items()):                       # 1. follow up what was sent earlier
        if isinstance(rec, dict) and rec.get("status") == "open":
            pk = pack(k.split("|")[0])
            res = resolve(rec, pk, wall) if pk is not None else None
            if res:
                rec.update(res)
                msgs.append(result_message(k.split("|")[0], rec, state))
    for sym, df in data.items():                              # 2. new entries
        if len(df) < 300:
            continue
        off, last = offs.get(sym, 0.0), len(df) - 1
        cands = [s for s in detect_setups(df, p)
                 if s["idx"] >= last - p.fill_window and GRADES[s["grade"]] >= GRADES[min_grade]
                 and ltf_key(sym, s) not in state]
        if not cands or any(isinstance(v, dict) and v.get("status") == "open" and k.startswith(sym + "|")
                            for k, v in state.items()):
            continue                                          # nothing alive, or a lower-chart trade is running
        pk = pack(sym)
        if pk is None:
            continue
        q, best = None, None
        for s in sorted(cands, key=lambda x: (-x["score"], -x["idx"])):
            res = scan(s, pk, wall, p, COSTS.get(sym, 0.0))
            for ent in fresh(res["entries"], wall):
                if q is None:
                    try:
                        q = live(sym) if live is not None else None
                    except Exception as e:  # noqa: BLE001
                        print(f"[ltf] {sym}: quote failed: {e}", flush=True)
                    q = q or False
                m = entry_view(sym, s, ent, off, q or None, p, rates)
                if m["ok"]:
                    best = (s, ent, m)
                    break
                print(f"[ltf] {sym} {s['direction']} {ent['tf']}: no entry now - {m['reason']}", flush=True)
            if best:
                break
            if res["status"] in ("tapped", "waiting"):
                print(f"[ltf] {sym} {s['direction']} {s['time']:%d %b %H:%M}: {res['status']}, no trigger yet", flush=True)
        if best:
            s, ent, m = best
            msgs.append(ltf_message(sym, s, ent, m, off, wall))
            state[ltf_key(sym, s)] = dict(
                status="open", sent=wall.isoformat(), tf=ent["tf"], kind=ent["kind"], dir=s["direction"],
                grade=s["grade"], score=int(s["score"]), price=float(m["price"]), sl=float(m["sl"]), tp=float(m["tp"]),
                off=float(off), cost=float(ent["cost"]))
    return msgs
