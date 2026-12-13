import json

import pytest

from kindle_zotero_importer.delivery_registry import confirmed_overrides, FORMAT
from kindle_zotero_importer.cli import _reattempt_failed_with_alternate_attachments
from kindle_zotero_importer.import_plan import _choose_attachment
from kindle_zotero_importer.matcher import build_match_report


def _index():
    return {"items": [
        {"item_id": 10, "key": "ITEMA", "library_id": 1, "title": "Shared name",
         "fields": {"citationKey": "first"}, "creators": [],
         "attachments": [{"item_id": 11, "key": "FILEA", "content_type": "application/pdf"}]},
        {"item_id": 20, "key": "ITEMB", "library_id": 1, "title": "Shared name",
         "fields": {"citationKey": "second"}, "creators": [],
         "attachments": [{"item_id": 21, "key": "FILEB", "content_type": "application/pdf"}]},
    ]}


def _record(**changes):
    return {"status": "confirmed", "kindle_title": "Shared name", "item_key": "ITEMB",
            "library_id": 1, "attachment_key": "FILEB", **changes}


def _write(path, records):
    path.write_text(json.dumps({"format": FORMAT, "deliveries": records}))


def test_confirmed_title_selects_exact_item_and_attachment(tmp_path):
    path = tmp_path / "deliveries.json"
    _write(path, [_record()])
    overrides = confirmed_overrides(path, _index(), None)
    match = build_match_report({"clippings": [{"title": "Shared name"}]}, _index(), overrides)
    assert match["matches"][0]["candidates"][0]["key"] == "ITEMB"
    attachment, status, problems = _choose_attachment(_index()["items"][1], overrides["Shared name"])
    assert attachment["key"] == "FILEB"
    assert status == "ready-for-positioning"
    assert "selected attachment by delivery" in problems


@pytest.mark.parametrize("records", [
    [_record(), _record(item_key="ITEMA", attachment_key="FILEA")],
    [_record(attachment_key="DELETED")],
    [_record(item_key="DELETED")],
])
def test_collision_or_missing_target_never_falls_back_to_fuzzy(tmp_path, records):
    path = tmp_path / "deliveries.json"
    _write(path, records)
    overrides = confirmed_overrides(path, _index(), None)
    assert overrides["Shared name"] == {"zotero_key": "kanzi-unresolved-delivery"}
    match = build_match_report({"clippings": [{"title": "Shared name"}]}, _index(), overrides)
    assert match["matches"][0]["candidates"][0]["item_id"] == 0


def test_pending_does_not_map_and_manual_precedence(tmp_path):
    path = tmp_path / "deliveries.json"
    _write(path, [_record(status="pending")])
    assert confirmed_overrides(path, _index(), None) == {}
    _write(path, [_record()])
    manual = {"Shared name": {"zotero_key": "ITEMA"}}
    assert confirmed_overrides(path, _index(), manual) == manual


def test_smtp_auto_maps_new_exact_title_to_sent_attachment(tmp_path):
    path = tmp_path / "deliveries.json"
    record = _record(status="pending", route="smtp", kindle_title="",
                     prepared_at="2026-12-13T10:00:00+00:00",
                     file_name="Shared name.pdf")
    _write(path, [record])
    clippings = {"clippings": [
        {"title": "Shared Name", "added_on_iso": "2026-12-14T11:00:00"}
    ]}
    overrides = confirmed_overrides(path, _index(), None, clippings)
    assert overrides["Shared Name"] == {
        "zotero_item_id": 20, "attachment_key": "FILEB", "delivery": True,
    }


def test_smtp_does_not_remap_old_or_ambiguous_clippings(tmp_path):
    path = tmp_path / "deliveries.json"
    record = _record(status="pending", route="smtp", kindle_title="",
                     prepared_at="2026-12-13T10:00:00+00:00",
                     file_name="Shared name.pdf")
    _write(path, [record])
    old = {"clippings": [
        {"title": "Shared name", "added_on_iso": "2025-01-01T10:00:00"}
    ]}
    assert confirmed_overrides(path, _index(), None, old) == {}
    unknown_date = {"clippings": [{"title": "Shared name"}]}
    assert confirmed_overrides(path, _index(), None, unknown_date) == {}
    new = {"clippings": [
        {"title": "Shared name", "added_on_iso": "2026-12-14T11:00:00"}
    ]}
    _write(path, [record, record])  # repeated sends of same file are safe
    assert confirmed_overrides(path, _index(), None, new)["Shared name"]["attachment_key"] == "FILEB"
    _write(path, [record, {**record, "item_key": "ITEMA", "attachment_key": "FILEA"}])
    assert confirmed_overrides(path, _index(), None, new)["Shared name"] == {
        "zotero_key": "kanzi-unresolved-delivery",
    }
    _write(path, [record])
    assert confirmed_overrides(path, _index(), {"Shared name": {"zotero_key": "ITEMA"}}, new) == {
        "Shared name": {"zotero_key": "ITEMA"},
    }


def test_invalid_registry_is_not_silently_discarded(tmp_path):
    path = tmp_path / "deliveries.json"
    path.write_text("{}")
    with pytest.raises(ValueError):
        confirmed_overrides(path, _index(), None)


def test_registered_attachment_is_never_retried_on_sibling():
    item = {
        "status": "epub-text-not-found",
        "clipping": {"id": "clip"},
        "problems": ["selected attachment by delivery", "text not found"],
        "zotero": {"attachment": {"item_id": 1},
                   "attachment_choices": [{"item_id": 1}, {"item_id": 2}]},
    }
    plan = {"format": "test", "items": [item]}
    assert _reattempt_failed_with_alternate_attachments(plan) is plan
