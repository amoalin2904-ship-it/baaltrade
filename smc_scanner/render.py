"""HTML rendering of the market markup and entry-slip pages."""
from __future__ import annotations

import json
from pathlib import Path

TEMPLATE = Path(__file__).with_name("template.html")


def build_html(payload: dict, title: str, desc: str) -> str:
    html = TEMPLATE.read_text()
    data = json.dumps(payload, separators=(",", ":"), default=str).replace("</", "<\\/")
    return html.replace("/*__DATA__*/null", data).replace("__TITLE__", title).replace("__DESC__", desc)
