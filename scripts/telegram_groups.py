"""Send the ids of the groups your bot is in to your own Telegram chat.

Run it from the repo's Actions tab ("Telegram group id"), so the bot token stays in GitHub secrets.
The ids and group names go only to TELEGRAM_CHAT_ID: this repo is public, so its logs are too.
"""
from __future__ import annotations

import os
import sys

import requests

API = "https://api.telegram.org/bot{}/{}"


def group_chats(updates: list) -> dict:
    """{chat id: title} of the groups in getUpdates results, oldest first; drops groups the bot has
    left and the old id of a group Telegram has upgraded to a supergroup."""
    found = {}
    for u in updates:
        for v in u.values():
            if not isinstance(v, dict):
                continue
            chat = v.get("chat") or (v.get("message") or {}).get("chat") or {}
            if chat.get("type") not in ("group", "supergroup"):
                continue
            status = (v.get("new_chat_member") or {}).get("status")
            if status in ("left", "kicked") or v.get("migrate_to_chat_id"):
                found.pop(chat["id"], None)
                continue
            if v.get("migrate_from_chat_id"):
                found.pop(v["migrate_from_chat_id"], None)
            found[chat["id"]] = chat.get("title", "?")
    return found


def message(found: dict, bot: str) -> str:
    if not found:
        return (f"I don't see a group yet. In the group, send /start@{bot} and then run the "
                "\"Telegram group id\" workflow again.")
    rows = "\n".join(f"{title}: {cid}" for cid, title in found.items())
    return (f"Groups your bot is in:\n{rows}\n\nNext: GitHub, your repo, Settings, Secrets and variables, "
            "Actions, New repository secret. Name: TELEGRAM_GROUP_CHAT_ID. Value: the number above, "
            "including the minus sign (several groups: separate with commas).")


def main():
    token, me = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (token and me):
        sys.exit("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are needed")

    def call(method: str, **data):
        try:
            r = requests.post(API.format(token, method), data=data, timeout=30).json()
        except Exception as e:  # noqa: BLE001  (the full message would carry the token's URL)
            sys.exit(f"{method} failed: {type(e).__name__}")
        if not r.get("ok"):
            sys.exit(f"{method} failed: {r.get('description')}")
        return r["result"]

    bot = call("getMe").get("username", "your_bot")
    found = group_chats(call("getUpdates", limit=100))
    call("sendMessage", chat_id=me, text=message(found, bot))
    print(f"found {len(found)} group(s); the details went to your Telegram chat", flush=True)


if __name__ == "__main__":
    main()
