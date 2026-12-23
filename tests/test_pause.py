from smc_scanner import alerts
from smc_scanner.config import Params


def test_paused_run_sends_nothing_and_drops_live_signals(tmp_path, monkeypatch, capsys):
    path = str(tmp_path / "state.json")
    alerts.save_state(path, {"EURUSD|LONG|2026-12-23T20:00": "pending", "XAUUSD|SHORT|2026-12-23T10:00": "open",
                             "US30|LONG|2026-12-22T10:00": "loss",
                             "NAS100|SHORT|2026-12-22T07:00|ltf": {"status": "open"}})
    monkeypatch.setenv("SMC_PAUSED_UNTIL", "2999-01-01T00:00:00Z")

    def load():
        raise AssertionError("no data should be fetched while paused")

    alerts.run(load, Params(), path, "C", loop=False, every_min=30)
    state = alerts.load_state(path)
    assert state["EURUSD|LONG|2026-12-23T20:00"] == state["XAUUSD|SHORT|2026-12-23T10:00"] == "stood_down"
    assert state["NAS100|SHORT|2026-12-22T07:00|ltf"]["status"] == "stood_down"
    assert state["US30|LONG|2026-12-22T10:00"] == "loss"
    assert "no signals" in capsys.readouterr().out


def test_pause_ends_by_itself(monkeypatch):
    monkeypatch.setenv("SMC_PAUSED_UNTIL", "2000-01-01T00:00:00Z")
    assert alerts.paused_until() is None
    monkeypatch.delenv("SMC_PAUSED_UNTIL")
    assert alerts.paused_until() is None
