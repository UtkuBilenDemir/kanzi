"""Bind Kindle clipping titles to the exact Zotero attachments sent by Kanzi."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from .matcher import _normalize_title

FORMAT = "kanzi.deliveries.v1"


def confirmed_overrides(
    path: Path, index: dict[str, Any], manual: dict[str, dict[str, Any]] | None,
    clippings: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return dict(manual or {})
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("format") != FORMAT or not isinstance(payload.get("deliveries"), list):
        raise ValueError(f"Invalid delivery registry: {path}")
    overrides = dict(manual or {})
    by_title: dict[str, list[dict[str, Any]]] = {}
    clippings_by_title: dict[str, list[dict[str, Any]]] = {}
    if clippings:
        for clipping in clippings.get("clippings", []):
            title = clipping.get("title")
            if isinstance(title, str):
                clippings_by_title.setdefault(title, []).append(clipping)
    for delivery in payload["deliveries"]:
        if delivery.get("status") == "confirmed":
            title = delivery.get("kindle_title")
            if isinstance(title, str) and title.strip():
                by_title.setdefault(title, []).append(delivery)
        elif (delivery.get("status") == "pending" and
              delivery.get("route") == "smtp" and clippings):
            # SMTP acceptance records the exact attachment, but not Amazon's
            # eventual book title. Match only a complete normalized title or
            # filename stem, never a partial/fuzzy similarity.
            items = [
                item for item in index["items"]
                if item.get("key") == delivery.get("item_key")
                and item.get("library_id") == delivery.get("library_id")
            ]
            if len(items) != 1:
                continue
            item = items[0]
            names = {
                _normalize_title(item.get("title") or ""),
                _normalize_title(Path(delivery.get("file_name") or "").stem),
            } - {""}
            for title, entries in clippings_by_title.items():
                # The clippings file is cumulative. Never remap annotations
                # that predate this send (or whose dates cannot be checked).
                if (_normalize_title(title) in names and
                    _all_after_delivery(entries, delivery.get("prepared_at"))):
                    by_title.setdefault(title, []).append(delivery)
    for title, records in by_title.items():
        if title in overrides:
            continue
        # Repeated sends of the SAME attachment are not ambiguous. Different
        # attachments with the same title are: never silently select one.
        targets = {
            (record.get("library_id"), record.get("item_key"),
             record.get("attachment_key"))
            for record in records
        }
        if len(targets) != 1:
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


def _all_after_delivery(clippings: list[dict[str, Any]], prepared_at: str | None) -> bool:
    try:
        sent = datetime.fromisoformat(prepared_at).astimezone()
        return all(
            datetime.fromisoformat(clipping["added_on_iso"]).astimezone() >= sent
            for clipping in clippings
        )
    except (KeyError, TypeError, ValueError):
        return False
