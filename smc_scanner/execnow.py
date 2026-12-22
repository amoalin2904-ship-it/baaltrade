"""'ENTER NOW': is a MARKET order at the price right now still a trade the model would take?

A pending setup is normally a limit order waiting at the order block. This module answers the other
question: if you bought or sold at the current price instead, with the same stop and target, would
the trade still pay at least `min_rr` times what it risks? If yes (and the price is live), the alert
says ENTER NOW and gives the numbers for a market order; if not, it says why and the limit stands.

No network access here: callers pass the live price and how old it is. All prices must be in the same
terms (broker terms, i.e. feed + offset, as the alerts print them).
"""
from __future__ import annotations

MAX_AGE_MIN = 5.0           # a quote older than this is not "now" (it was 3 until 22 Dec 2026: Yahoo's own lag is 1 to 3)
DELAYED_MAX_AGE_MIN = 15.0  # ... except gold and the index futures, whose Yahoo feed runs ~10 min late: since 22 Dec 2026
                            # (owner's request) they get ENTER NOW too, with a line saying to check the platform price first
FRESH_QUOTE_MIN = 3.0       # above this age the alert adds a "check your platform" line with the price band


def age_limit(sym: str) -> float:
    """Oldest quote, in minutes, that still counts as "now" for this market."""
    from .config import GOLD, INDICES
    return DELAYED_MAX_AGE_MIN if sym in GOLD or sym in INDICES else MAX_AGE_MIN


def market_view(direction: str, entry: float, sl: float, tp: float, price: float, atr: float,
                min_rr: float = 1.0, max_risk_atr: float = 4.0, age_min: float | None = 0.0,
                max_age_min: float = MAX_AGE_MIN, min_risk: float = 0.0) -> dict:
    """Return dict(ok, reason, price, risk, reward, rr, skip_price, age_min, entry, sl, tp, direction).

    ok          True only when the quote is fresh, price is between stop and target, the reward left is at
                least `min_rr` times the risk from here, and the stop is no further than `max_risk_atr` ATR.
    skip_price  the worst price at which a market order still gives exactly `min_rr` (a long must not pay
                more than this, a short must not sell for less).
    min_risk    (optional) the closest the price may be to the stop, in price units: nearer than this the
                spread eats too much of what you risk. near_stop is the price at exactly that distance.
    """
    sg = 1 if direction == "LONG" else -1
    S, T, X = sg * sl, sg * tp, sg * price                    # "long space": stop below, target above
    skip = sg * ((T + min_rr * S) / (1.0 + min_rr))
    out = dict(ok=False, reason="", direction=direction, entry=entry, sl=sl, tp=tp, price=price,
               risk=float("nan"), reward=float("nan"), rr=float("nan"), skip_price=skip, age_min=age_min,
               near_stop=sg * (S + min_risk))
    if age_min is None:
        out["reason"] = "no live quote - check your platform"
        return out
    if age_min > max_age_min:
        out["reason"] = f"price feed is {age_min:.0f} min old - check your platform"
        return out
    if X >= T:
        out["reason"] = "price is already at or past the target"
        return out
    if X <= S:
        out["reason"] = "price is already at or past the stop"
        return out
    risk, reward = X - S, T - X
    out.update(risk=risk, reward=reward, rr=reward / risk)
    if out["rr"] < min_rr:
        out["reason"] = f"only 1:{out['rr']:.1f} left from here (needs 1:{min_rr:g}) - keep the limit"
    elif atr > 0 and risk > max_risk_atr * atr:
        out["reason"] = f"stop would be {risk / atr:.1f} ATR away (max {max_risk_atr:g})"
    elif risk < min_risk * (1 - 1e-9):
        out["reason"] = "price is too close to the stop: the spread would eat too much of what you risk"
    else:
        out["ok"] = True
    return out


def side_word(direction: str) -> str:
    return "BUY" if direction == "LONG" else "SELL"


def execute_lines(sym_fmt, m: dict, lots: float | None = None, risk_gbp: float | None = None,
                  limit_rr: float | None = None, closing: str | None = None) -> list[str]:
    """The block of lines for a market order (m from market_view with ok=True). `sym_fmt` formats a price.
    `closing` replaces the last line ("Or wait: ... LIMIT ...") for entries that are not about the limit order.
    (No angle brackets or ampersands: Telegram parses these messages as HTML.)"""
    w = side_word(m["direction"])
    beyond = "above" if m["direction"] == "LONG" else "below"
    lines = [f"ENTER NOW - {w} at market {sym_fmt(m['price'])}",
             f"Stop    {sym_fmt(m['sl'])}",
             f"Target  {sym_fmt(m['tp'])}   (1:{m['rr']:.1f} from here)"]
    if lots:
        lines.append(f"Lots    {lots:.2f}" + (f"  (risk GBP {risk_gbp:,.0f})" if risk_gbp else ""))
    lines.append(f"Skip it if price is already {beyond} {sym_fmt(m['skip_price'])}")
    age = m.get("age_min")
    if age is not None and age > FRESH_QUOTE_MIN:
        lo, hi = sorted((m.get("near_stop", m["sl"]), m["skip_price"]))
        lines.append(f"Quote   {age:.0f} min old (delayed feed): enter only if your platform shows "
                     f"{sym_fmt(lo)} to {sym_fmt(hi)}")
    if closing is not None:
        lines.append(closing)
    else:
        lines.append(f"Or wait: {w} LIMIT {sym_fmt(m['entry'])}" + (f"  (1:{limit_rr:.1f})" if limit_rr else ""))
    return lines


def not_now_line(m: dict) -> str:
    return f"Market  not now: {m['reason']}"
