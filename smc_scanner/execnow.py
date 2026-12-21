"""'EXECUTE NOW': is a MARKET order at the price right now still a trade the model would take?

A pending setup is normally a limit order waiting at the order block. This module answers the other
question: if you bought or sold at the current price instead, with the same stop and target, would
the trade still pay at least `min_rr` times what it risks? If yes (and the price is live), the alert
says EXECUTE NOW and gives the numbers for a market order; if not, it says why and the limit stands.

No network access here: callers pass the live price and how old it is. All prices must be in the same
terms (broker terms, i.e. feed + offset, as the alerts print them).
"""
from __future__ import annotations

MAX_AGE_MIN = 3.0          # a quote older than this is not "now" (gold/index futures feeds run ~10 min late)


def market_view(direction: str, entry: float, sl: float, tp: float, price: float, atr: float,
                min_rr: float = 1.0, max_risk_atr: float = 4.0, age_min: float | None = 0.0,
                max_age_min: float = MAX_AGE_MIN) -> dict:
    """Return dict(ok, reason, price, risk, reward, rr, skip_price, age_min, entry, sl, tp, direction).

    ok          True only when the quote is fresh, price is between stop and target, the reward left is at
                least `min_rr` times the risk from here, and the stop is no further than `max_risk_atr` ATR.
    skip_price  the worst price at which a market order still gives exactly `min_rr` (a long must not pay
                more than this, a short must not sell for less).
    """
    sg = 1 if direction == "LONG" else -1
    S, T, X = sg * sl, sg * tp, sg * price                    # "long space": stop below, target above
    skip = sg * ((T + min_rr * S) / (1.0 + min_rr))
    out = dict(ok=False, reason="", direction=direction, entry=entry, sl=sl, tp=tp, price=price,
               risk=float("nan"), reward=float("nan"), rr=float("nan"), skip_price=skip, age_min=age_min)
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
    else:
        out["ok"] = True
    return out


def side_word(direction: str) -> str:
    return "BUY" if direction == "LONG" else "SELL"


def execute_lines(sym_fmt, m: dict, lots: float | None = None, risk_gbp: float | None = None,
                  limit_rr: float | None = None) -> list[str]:
    """The block of lines for a market order (m from market_view with ok=True). `sym_fmt` formats a price.
    (No angle brackets or ampersands: Telegram parses these messages as HTML.)"""
    w = side_word(m["direction"])
    beyond = "above" if m["direction"] == "LONG" else "below"
    lines = [f"EXECUTE NOW - {w} at market {sym_fmt(m['price'])}",
             f"Stop    {sym_fmt(m['sl'])}",
             f"Target  {sym_fmt(m['tp'])}   (1:{m['rr']:.1f} from here)"]
    if lots:
        lines.append(f"Lots    {lots:.2f}" + (f"  (risk GBP {risk_gbp:,.0f})" if risk_gbp else ""))
    lines.append(f"Skip it if price is already {beyond} {sym_fmt(m['skip_price'])}")
    lines.append(f"Or wait: {w} LIMIT {sym_fmt(m['entry'])}" + (f"  (1:{limit_rr:.1f})" if limit_rr else ""))
    return lines


def not_now_line(m: dict) -> str:
    return f"Market  not now: {m['reason']}"
