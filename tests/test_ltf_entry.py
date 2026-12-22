"""Lower-chart (1m / 5m / 15m) ENTER NOW entries inside a 1H setup."""
import numpy as np
import pandas as pd

from smc_scanner import ltf_entry as L
from smc_scanner.config import Params
from smc_scanner.data import synthetic
from smc_scanner.execnow import age_limit, execute_lines, market_view

P = Params()
T = pd.Timestamp("2026-12-22 07:00", tz="UTC")      # the 1H signal candle opens; it closes at 08:00
T0 = T + pd.Timedelta(hours=1)
U = 0.0001


def bars(legs, base=1.1000, unit=U, start=30.0, pre=180, seed=3, noise=0.15, t_start=None):
    """1-minute bars: `pre` flat minutes before the signal closes, then straight legs (minutes, level in units
    above `base`) with a little deterministic noise and wicks."""
    rng = np.random.default_rng(seed)
    closes, prev = [], start
    for n, tgt in [(pre, start)] + list(legs):
        closes += list(np.linspace(prev, tgt, n + 1)[1:] + rng.normal(0, noise * 0.3, n))
        prev = tgt
    c = base + unit * np.array(closes)
    o = np.r_[base + unit * start, c[:-1]]
    wick = unit * noise * rng.random((len(c), 2))
    idx = pd.date_range(t_start or T0 - pd.Timedelta(minutes=pre), periods=len(c), freq="1min", tz="UTC")
    return pd.DataFrame(dict(open=o, high=np.maximum(o, c) + wick[:, 0], low=np.minimum(o, c) - wick[:, 1], close=c), index=idx)


def setup(direction="LONG", base=1.1000, unit=U):
    s = dict(direction="LONG", entry=base, sl=base - 30 * unit, tp=base + 100 * unit, atr=10 * unit, time=T,
             grade="B", score=60, rr=3.3, idx=0, kind="CHoCH", tp1=base + 50 * unit)
    if direction == "SHORT":
        s.update(direction="SHORT", entry=2 * base - s["entry"], sl=2 * base - s["sl"], tp=2 * base - s["tp"],
                 tp1=2 * base - s["tp1"])
    return s


def mirror(m1, base=1.1000):
    return pd.DataFrame(dict(open=2 * base - m1.open, high=2 * base - m1.low, low=2 * base - m1.high,
                             close=2 * base - m1.close), index=m1.index)


PULLBACK = [(40, 4), (4, -3), (10, 3), (20, 45)]          # drift down, tap the order block (-3), recover, rally


def at(minutes):
    return T0 + pd.Timedelta(minutes=minutes)


def test_pullback_entry_after_the_zone_is_tapped_and_never_before():
    m1, s = bars(PULLBACK), setup()
    pk = L.Pack(m1)
    early = L.scan(s, pk, at(30), P, 0.00008)
    assert early["status"] == "waiting" and not early["entries"]            # price is still above the order block
    mid = L.scan(s, pk, at(50), P, 0.00008)
    assert mid["status"] == "tapped" and not mid["entries"]                 # it came back, nothing has broken yet
    res = L.scan(s, pk, at(60), P, 0.00008)
    assert res["status"] == "trigger"
    ent = res["entries"][0]
    assert ent["tf"] == "1m" and ent["kind"] == "pullback" and ent["tapped"]
    assert ent["anchor"] >= at(40) and ent["trigger"] > ent["anchor"]
    low = float(m1.low[(m1.index >= ent["anchor"]) & (m1.index < ent["trigger"])].min())
    assert s["sl"] <= ent["sl"] < low < ent["price"] < ent["tp"] == s["tp"]   # stop under the pullback low, inside the 1H stop
    assert abs(ent["sl"] - (low - 0.05 * s["atr"])) < 1e-9 or ent["sl"] < low - 0.05 * s["atr"] + 1e-12
    assert ent["rr"] > 5 and abs(ent["rr"] - (ent["tp"] - ent["price"]) / (ent["price"] - ent["sl"])) < 1e-9
    later = L.scan(s, pk, at(90), P, 0.00008)
    assert {e["tf"] for e in later["entries"]} >= {"1m", "5m"}              # the 5m chart breaks later, near the highs
    five = next(e for e in later["entries"] if e["tf"] == "5m")
    assert five["trigger"] > ent["trigger"] and five["rr"] < ent["rr"]      # a later break pays less


def test_continuation_entry_when_price_runs_away_without_coming_back():
    m1, s = bars([(45, 60)]), setup()
    res = L.scan(s, L.Pack(m1), at(30), P, 0.00008)
    assert res["status"] == "trigger"
    ent = res["entries"][0]
    assert ent["kind"] == "continuation" and not ent["tapped"] and ent["anchor"] == at(0)
    assert s["sl"] <= ent["sl"] < ent["price"] < s["tp"]
    m = L.entry_view("EURUSD", s, ent, 0.0, (ent["price"], 0.5), P, {"GBPUSD": 1.27, "EURUSD": 1.1})
    assert m["ok"] and m["lots"] > 0
    title, body = L.ltf_message("EURUSD", s, ent, m, 0.0, at(30))
    assert "price has not come back to the order block, so this follows the move" in body
    assert "Your 1H limit BUY 1.10000 has not filled: cancel it if you take this" in body


def test_short_is_the_exact_mirror_of_long():
    m1, s = bars(PULLBACK), setup()
    ms, ss = mirror(m1), setup("SHORT")
    a = L.scan(s, L.Pack(m1), at(90), P, 0.00008)
    b = L.scan(ss, L.Pack(ms), at(90), P, 0.00008)
    assert [e["tf"] for e in a["entries"]] == [e["tf"] for e in b["entries"]] and a["entries"]
    for x, y in zip(a["entries"], b["entries"]):
        assert x["trigger"] == y["trigger"] and x["anchor"] == y["anchor"]
        for k in ("price", "sl", "tp"):
            assert abs(x[k] + y[k] - 2.2) < 1e-9
        assert abs(x["rr"] - y["rr"]) < 1e-9


def test_setup_is_dead_once_its_stop_or_target_is_touched():
    s = setup()
    stopped = L.scan(s, L.Pack(bars([(30, 4), (10, -35), (30, 20)])), at(80), P, 0.00008)
    assert stopped["status"] == "dead" and stopped["why"] == "stop touched" and not stopped["entries"]
    done = L.scan(s, L.Pack(bars([(30, 60), (20, 108), (30, 50)])), at(80), P, 0.00008)
    assert done["status"] == "dead" and done["why"] == "target reached"
    # but before the stop was touched the same path still showed a live setup
    assert L.scan(s, L.Pack(bars([(30, 4), (10, -35), (30, 20)])), at(30), P, 0.00008)["status"] != "dead"


def test_the_limit_orders_24_hours_end_the_wait_for_a_tap():
    s = setup()
    m1 = bars([(25 * 60, 40), (30, -3), (40, 20)])
    assert L.scan(s, L.Pack(m1), at(25 * 60 + 100), P, 0.00008)["status"] == "expired"


def test_only_finished_candles_count_and_the_future_changes_nothing():
    m1, s = bars(PULLBACK), setup()
    full = L.Pack(m1)
    ent = next(e for e in L.scan(s, full, at(90), P, 0.00008)["entries"] if e["tf"] == "5m")
    # one minute before its last minute has finished, the 5m trigger candle is not complete: no 5m entry
    before = L.scan(s, full, ent["trigger"] - pd.Timedelta(minutes=1), P, 0.00008)
    assert all(e["tf"] != "5m" or e["trigger"] != ent["trigger"] for e in before["entries"])
    now = L.scan(s, full, ent["trigger"], P, 0.00008)
    assert any(e["tf"] == "5m" and e["trigger"] == ent["trigger"] for e in now["entries"])
    # the same answer from data that stops at `wall` (what a live run has)
    cut = L.Pack(m1[m1.index < ent["trigger"]])
    live = L.scan(s, cut, ent["trigger"], P, 0.00008)
    key = lambda r: [(e["tf"], e["trigger"], round(e["price"], 9), round(e["sl"], 9)) for e in r["entries"]]  # noqa: E731
    assert key(live) == key(now)


def test_stop_is_never_closer_than_the_spread_allows_nor_wider_than_the_1h_stop():
    s = setup()
    m1 = bars([(40, 4), (4, -3), (10, 3), (20, 45)])
    cost = 0.0030                                   # 30 pips round trip (absurd): the stop would have to be 200 pips away
    res = L.scan(s, L.Pack(m1), at(60), P, cost)
    assert not res["entries"] and res["skipped"][0][1].startswith("stop would be closer")      # the 1H stop is only 30 pips
    cost = 0.0002                                   # 2 pips: the stop must be at least 20 pips away; the pullback stop is ~6
    ent = L.scan(s, L.Pack(m1), at(60), P, cost)["entries"][0]
    assert abs(ent["risk"] - cost / L.MAX_COST_R) < 1e-9 and ent["sl"] >= s["sl"] and ent["cost"] == cost
    ent = L.scan(s, L.Pack(m1), at(60), P, 0.00008)["entries"][0]
    assert ent["risk"] < 0.0010 and ent["sl"] > s["sl"]               # a normal spread leaves the structure stop alone


def test_fresh_keeps_recent_triggers_newest_first():
    m1, s = bars(PULLBACK), setup()
    res = L.scan(s, L.Pack(m1), at(90), P, 0.00008)
    assert [e["tf"] for e in L.fresh(res["entries"], at(90))] == ["5m", "1m"]
    assert L.fresh(res["entries"], at(90 + 120)) == []


# ---------------------------------------------------------------- the alert run's lower-chart step
def _setup_env(monkeypatch, direction="LONG", sym="EURUSD", base=1.1000, unit=U, legs=PULLBACK):
    df = synthetic("EURUSD", 400, seed=1)
    s = setup(direction, base, unit)
    s["idx"] = len(df) - 3
    s["time"] = T
    monkeypatch.setattr(L, "detect_setups", lambda d, p: [s])
    m1 = bars(legs, base=base, unit=unit)
    return {sym: df}, s, m1


def _feed(m1, wall, age=1.0, off=0.0):
    cut = m1[m1.index + pd.Timedelta(minutes=1) <= wall]
    return (lambda sym: cut), (lambda sym: (float(cut.close.iloc[-1]) + off, age))


def test_check_ltf_sends_once_then_follows_the_trade_to_its_target(monkeypatch):
    data, s, m1 = _setup_env(monkeypatch, legs=PULLBACK + [(30, 60), (40, 110)])
    state, wall = {}, at(60)
    get, live = _feed(m1, wall)
    msgs = L.check_ltf(data, P, state, "C", {}, get, live, wall)
    assert len(msgs) == 1
    title, body = msgs[0]
    assert title.startswith("[B 60] BUY EURUSD - ENTER NOW at market  1:") and "(1m entry)" in title
    assert body.startswith("ENTER NOW - BUY at market") and "Lots    " in body and "Skip it if price is already above" in body
    assert "Why     1m candle closed above its last 10 candles" in body and "after price came back to the order block" in body
    assert "filled when price touched it: this is instead of it, not on top" in body and "Spread  about" in body
    assert not any(ch in title + body for ch in "<>&") and len(title + body) < 900
    rec = state[L.ltf_key("EURUSD", s)]
    assert rec["status"] == "open" and rec["tf"] == "1m" and rec["dir"] == "LONG" and rec["sl"] < rec["price"] < rec["tp"]
    # same scan again, and a scan 5 minutes later: nothing new (one alert per setup, one trade per market)
    assert L.check_ltf(data, P, state, "C", {}, get, live, wall) == []
    get, live = _feed(m1, at(65))
    assert L.check_ltf(data, P, state, "C", {}, get, live, at(65)) == []
    # much later the price has gone to the target: one follow-up with the record, once
    get, live = _feed(m1, at(60 + 140))
    out = L.check_ltf(data, P, state, "C", {}, get, live, at(60 + 140))
    assert len(out) == 1 and "TARGET HIT" in out[0][0] and "1 closed, 1 target, 0 stop" in out[0][1]
    assert state[L.ltf_key("EURUSD", s)]["status"] == "win" and state[L.ltf_key("EURUSD", s)]["r"] > 2
    assert L.check_ltf(data, P, state, "C", {}, get, live, at(60 + 140)) == []


def test_check_ltf_follows_a_losing_entry_to_its_stop(monkeypatch):
    data, s, m1 = _setup_env(monkeypatch, legs=PULLBACK[:3] + [(5, 8), (20, -20)])
    state, wall = {}, at(60)
    get, live = _feed(m1, wall)
    first = L.check_ltf(data, P, state, "C", {}, get, live, wall)
    assert len(first) == 1 and "ENTER NOW" in first[0][0]
    get, live = _feed(m1, at(120))
    out = L.check_ltf(data, P, state, "C", {}, get, live, at(120))
    assert len(out) == 1 and "STOPPED OUT" in out[0][0] and "(-1." in out[0][0] and "0 target, 1 stop" in out[0][1]


def test_check_ltf_stays_quiet_without_a_trigger_a_stale_trigger_or_a_dead_setup(monkeypatch, capsys):
    data, s, m1 = _setup_env(monkeypatch)
    for minutes in (30, 50):                                         # no trigger yet
        get, live = _feed(m1, at(minutes))
        assert L.check_ltf(data, P, {}, "C", {}, get, live, at(minutes)) == []
    get, live = _feed(m1, at(60 + 130))                               # the only trigger is 2 hours old
    assert L.check_ltf(data, P, {}, "C", {}, get, live, at(190)) == []
    data, s, m1 = _setup_env(monkeypatch, legs=PULLBACK[:2] + [(10, -40), (30, 20)])   # stopped out first
    get, live = _feed(m1, at(80))
    assert L.check_ltf(data, P, {}, "C", {}, get, live, at(80)) == []
    # a quote that is too old, or no quote at all: nothing is sent, and the reason is printed
    data, s, m1 = _setup_env(monkeypatch)
    get, live = _feed(m1, at(60), age=9.0)
    assert L.check_ltf(data, P, {}, "C", {}, get, live, at(60)) == []
    assert "price feed is 9 min old" in capsys.readouterr().out
    assert L.check_ltf(data, P, {}, "C", {}, get, lambda sym: None, at(60)) == []


def test_a_failing_minute_feed_never_stops_the_other_markets(monkeypatch, capsys):
    data, s, m1 = _setup_env(monkeypatch)

    def boom(sym):
        raise RuntimeError("yahoo down")
    assert L.check_ltf(data, P, {}, "C", {}, boom, lambda sym: (1.1, 1.0), at(60)) == []
    assert "[ltf] EURUSD: yahoo down" in capsys.readouterr().out


def test_gold_on_a_delayed_feed_still_gets_enter_now_with_a_price_band(monkeypatch):
    data, s, m1 = _setup_env(monkeypatch, sym="XAUUSD", base=3700.0, unit=1.0)
    s["atr"] = 10.0
    wall = at(60)
    get, live = _feed(m1, wall, age=10.0, off=-22.5)
    msgs = L.check_ltf(data, P, {}, "C", {"XAUUSD": -22.5}, get, live, wall)
    assert len(msgs) == 1
    title, body = msgs[0]
    assert "ENTER NOW at market" in title and "Quote   10 min old (delayed feed): enter only if your platform shows" in body
    assert "Prices are broker-adjusted (feed -22.50)" in body and "36" in body.split("ENTER NOW - BUY at market ")[1][:6]
    # without a broker offset there is no price to compare with: no alert
    assert L.check_ltf(data, P, {}, "C", {}, get, live, wall) == []


def test_one_lower_chart_trade_per_market_at_a_time(monkeypatch):
    data, s, m1 = _setup_env(monkeypatch)
    wall = at(60)
    get, live = _feed(m1, wall)
    state = {"EURUSD|SHORT|2026-12-20T07:00|ltf": dict(status="open", sent=(wall - pd.Timedelta(hours=5)).isoformat(),
                                                       dir="SHORT", price=1.2, sl=1.5, tp=0.5, off=0.0, cost=0.0)}
    assert L.check_ltf(data, P, state, "C", {}, get, live, wall) == []


def test_enter_now_block_and_the_quote_age_rules():
    m = market_view("LONG", 1.1000, 1.0990, 1.1040, 1.1010, 0.0010, age_min=8.0, max_age_min=15.0)
    assert m["ok"] and m["age_min"] == 8.0
    lines = execute_lines(lambda x: f"{x:.4f}", m, 0.5, 100.0, 3.0, closing="custom closing line")
    assert lines[0].startswith("ENTER NOW - BUY at market 1.1010") and lines[-1] == "custom closing line"
    assert any(x.startswith("Quote   8 min old") and "1.0990 to 1.1015" in x for x in lines)
    assert not any("Quote   " in x for x in execute_lines(lambda x: f"{x:.4f}", dict(m, age_min=1.0)))
    assert execute_lines(lambda x: f"{x:.4f}", dict(m, age_min=1.0))[-1].startswith("Or wait: BUY LIMIT 1.1000")
    assert age_limit("EURUSD") == 5.0 and age_limit("XAUUSD") == age_limit("NAS100") == age_limit("US30") == 15.0
    assert not market_view("LONG", 1.1, 1.099, 1.104, 1.101, 0.001, age_min=6.0)["ok"]      # default limit: 5 minutes
    # the spread floor: too close to the stop is not enterable, and the price band starts one floor above the stop
    near = market_view("LONG", 1.1000, 1.0990, 1.1040, 1.0992, 0.0010, min_risk=0.0003)
    assert not near["ok"] and "too close to the stop" in near["reason"] and abs(near["near_stop"] - 1.0993) < 1e-9
    assert market_view("LONG", 1.1000, 1.0990, 1.1040, 1.0994, 0.0010, min_risk=0.0003)["ok"]
    shn = market_view("SHORT", 1.1000, 1.1010, 1.0960, 1.1008, 0.0010, min_risk=0.0003)
    assert not shn["ok"] and abs(shn["near_stop"] - 1.1007) < 1e-9
    band = execute_lines(lambda x: f"{x:.4f}", dict(m, age_min=8.0, near_stop=1.0993))
    assert any("1.0993 to 1.1015" in x for x in band)


def test_run_adds_the_lower_chart_step_after_the_1h_alerts(monkeypatch, capsys, tmp_path):
    from smc_scanner import alerts, radar
    data, s, m1 = _setup_env(monkeypatch)
    wall = at(60)
    monkeypatch.setattr(pd.Timestamp, "now", staticmethod(lambda tz=None: wall))
    get, live = _feed(m1, wall)
    monkeypatch.setattr(alerts, "_offsets", lambda: {})
    monkeypatch.setattr(alerts, "check", lambda *a, **k: [("1H TITLE", "1H BODY")])
    monkeypatch.setattr(alerts, "live_quotes", lambda offs: live)
    for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "SMTP_HOST"):
        monkeypatch.delenv(k, raising=False)
    alerts.run(lambda: data, P, str(tmp_path / "state.json"), "C", loop=False, every_min=30, get_m1=get)
    out = capsys.readouterr().out
    assert out.index("1H TITLE") < out.index("ENTER NOW at market") and "2 alert(s)" in out
    saved = alerts.load_state(str(tmp_path / "state.json"))
    assert any(k.endswith("|ltf") and v["status"] == "open" for k, v in saved.items())
    # --no-ltf style: the step is skipped
    alerts.run(lambda: data, P, str(tmp_path / "state2.json"), "C", loop=False, every_min=30, ltf=False, get_m1=get)
    assert "ENTER NOW at market" not in capsys.readouterr().out
