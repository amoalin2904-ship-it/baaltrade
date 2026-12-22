import importlib.util
import os

import pandas as pd

_spec = importlib.util.spec_from_file_location(
    "watch", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "watch.py"))
W = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(W)


def T(s):
    return pd.Timestamp(s, tz="UTC")


def test_alert_run_is_due_three_minutes_after_every_half_hour():
    hour = T("2026-12-22 09:00")
    assert W.due(T("2026-12-22 09:02"), hour, {}) is None                       # candle only just closed
    assert W.due(T("2026-12-22 09:03"), hour, {}) == hour                       # :03 -> the 09:00 slot
    assert W.due(T("2026-12-22 09:33"), hour, {"slot": hour.isoformat()}) == T("2026-12-22 09:30")
    assert W.due(T("2026-12-22 09:32"), hour, {"slot": hour.isoformat()}) is None


def test_on_the_hour_it_waits_for_the_1h_scan_and_never_repeats_a_slot():
    hour = T("2026-12-22 09:00")
    assert W.due(T("2026-12-22 09:04"), T("2026-12-22 08:00"), {}) is None      # hourly scan not done yet
    assert W.due(T("2026-12-22 09:04"), hour, {"slot": hour.isoformat()}) is None
    # the half-hour slot does not depend on the hourly scan
    assert W.due(T("2026-12-22 09:40"), T("2026-12-22 08:00"), {}) == T("2026-12-22 09:30")
    assert W.due(T("2026-12-22 09:59"), hour, {"slot": T("2026-12-22 09:30").isoformat()}) is None
