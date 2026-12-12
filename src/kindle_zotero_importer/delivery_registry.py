"""Confirmed Kindle titles bound to one Zotero item and one attachment.

The title in My Clippings.txt is the only identifier Kindle returns. A delivery
record is therefore never authoritative until the user confirms that title.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

FORMAT = "kanzi.deliveries.v1"


def confirmed_overrides(
    path: Path, index: dict[str, Any], manual: dict[str, dict[str, Any]] | None
) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return dict(manual or {})
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("format") != FORMAT or not isinstance(payload.get("deliveries"), list):
        raise ValueError(f"Invalid delivery registry: {path}")
    overrides = dict(manual or {})
    by_title: dict[str, list[dict[str, Any]]] = {}
    for delivery in payload["deliveries"]:
        if delivery.get("status") != "confirmed":
            continue
        title = delivery.get("kindle_title")
        if isinstance(title, str) and title.strip():
            by_title.setdefault(title, []).append(delivery)
    for title, records in by_title.items():
        # Never guess when two sent copies produce the same Kindle title.
        if title in overrides:
            continue
        if len(records) != 1:
            overrides[title] = {"zotero_key": "kanzi-unresolved-delivery"}
            continue
        record = records[0]
        matches = [
            item for item in index["items"]
            if item.get("key") == record.get("item_key")
            and item.get("library_id") == record.get("library_id")
        ]
        if len(matches) != 1:
            overrides[title] = {"zotero_key": "kanzi-unresolved-delivery"}
            continue
        attachment = [
            a for a in matches[0].get("attachments", [])
            if a.get("key") == record.get("attachment_key")
        ]
        if len(attachment) != 1:
            overrides[title] = {"zotero_key": "kanzi-unresolved-delivery"}
            continue
        overrides[title] = {
            "zotero_item_id": matches[0]["item_id"],
            "attachment_key": attachment[0]["key"],
            "delivery": True,
        }
    return overrides
