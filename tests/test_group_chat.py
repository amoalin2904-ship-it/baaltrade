"""Group chats get the same messages as the private chat; the finder reports group ids privately."""
import importlib.util
from pathlib import Path

from smc_scanner import alerts
from smc_scanner.alerts import notifiers_from_env
from smc_scanner.config import Params


def test_group_chats_are_added_alongside_the_private_chat(monkeypatch):
    for k in ("SMTP_HOST", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "TELEGRAM_GROUP_CHAT_ID"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "T")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    ids = lambda: [n.chat_id for n in notifiers_from_env()[1:]]  # noqa: E731
    assert ids() == ["42"]                                        # no group set: as before
    monkeypatch.setenv("TELEGRAM_GROUP_CHAT_ID", " -100, -200 ,-100,42,")
    assert ids() == ["42", "-100", "-200"]                        # deduped


def test_run_sends_the_group_exactly_what_the_private_chat_gets(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "T")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    monkeypatch.setenv("TELEGRAM_GROUP_CHAT_ID", "-100")
    monkeypatch.delenv("SMTP_HOST", raising=False)
    png = tmp_path / "slip.png"
    png.write_bytes(b"png")

    def fake_check(data, p, state, min_grade, attach=None, offs=None, live=None):
        return [("SELL USDCHF", "Lots    7.89  (risk GBP 999)"), ("USDCHF: STOPPED OUT", "Entry 0.86602")]

    sent = []

    class R:
        status_code = 200

    def post(url, **kw):
        sent.append((kw["data"]["chat_id"], url.rsplit("/", 1)[1], kw["data"].get("caption") or kw["data"].get("text")))
        return R()

    monkeypatch.setattr("smc_scanner.alerts.requests.post", post)
    monkeypatch.setattr("smc_scanner.alerts.check", fake_check)
    monkeypatch.setattr("smc_scanner.alerts._images", lambda *a, **k: {0: (png, "SELL USDCHF", "Lots    7.89")})
    monkeypatch.setattr("smc_scanner.alerts._offsets", lambda: {})
    alerts.run(lambda: {}, Params(), str(tmp_path / "state.json"), "C", False, 30, ltf=False)
    mine = [x[1:] for x in sent if x[0] == "42"]
    group = [x[1:] for x in sent if x[0] == "-100"]
    assert mine == group and [m for m, _ in mine] == ["sendPhoto", "sendMessage"] and "Lots" in mine[0][1]


def test_finder_lists_groups_and_drops_left_or_upgraded_ones():
    spec = importlib.util.spec_from_file_location("tg", Path(__file__).parents[1] / "scripts" / "telegram_groups.py")
    tg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tg)
    grp = dict(id=-100, type="group", title="Signals")
    updates = [
        dict(update_id=1, message=dict(chat=dict(id=42, type="private"), text="hi")),
        dict(update_id=2, my_chat_member=dict(chat=grp, new_chat_member=dict(status="member"))),
        dict(update_id=3, message=dict(chat=dict(id=-5, type="group", title="Old"), text="/start")),
        dict(update_id=4, my_chat_member=dict(chat=dict(id=-5, type="group"),
                                              new_chat_member=dict(status="left"))),
        dict(update_id=5, message=dict(chat=grp, migrate_to_chat_id=-1001)),
        dict(update_id=6, message=dict(chat=dict(id=-1001, type="supergroup", title="Signals"),
                                       migrate_from_chat_id=-100)),
    ]
    assert tg.group_chats(updates[:4]) == {-100: "Signals"}
    assert tg.group_chats(updates) == {-1001: "Signals"}
    assert "-1001" in tg.message({-1001: "Signals"}, "my_bot")
    assert "TELEGRAM_GROUP_CHAT_ID" in tg.message({-1: "x"}, "b")
    assert "/start@my_bot" in tg.message({}, "my_bot")
