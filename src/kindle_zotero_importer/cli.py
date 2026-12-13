from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path

from .clippings import clippings_to_jsonable, load_clippings
from .delivery_registry import confirmed_overrides
from .epub_position import add_epub_positions
from .final_plan import FINAL_FORMAT, build_final_writer_plan
from .import_plan import (
    DEFAULT_COLOUR_MAP,
    _attach_notes_to_highlights,
    _related_items_for_citekeys,
    build_import_plan,
)
from .matcher import build_match_report, load_json
from .mismatch_review import build_mismatch_review
from .overrides import generate_override_skeleton, load_overrides
from .pdf_position import add_pdf_positions
from .zotero_index import build_zotero_index


def _load_colour_map(workdir: Path) -> dict[str, str] | None:
    # 1) workdir/colour-map.json (editable via Settings)
    p = workdir / "colour-map.json"
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {str(k).lower(): str(v) for k, v in data.items()}
        except Exception:
            pass
    # 2) plugin-config.json colourMap field
    cfg = workdir / "plugin-config.json"
    if cfg.exists():
        try:
            data = json.loads(cfg.read_text(encoding="utf-8"))
            m = data.get("colourMap") or data.get("colorMap")
            if isinstance(m, dict):
                return {str(k).lower(): str(v) for k, v in m.items()}
        except Exception:
            pass
    return None


def _validate_previous_final_plan(payload: object) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("final plan must be a JSON object")
    history = payload.get("all_annotations", payload.get("annotations"))
    if not isinstance(history, list) or any(
        not isinstance(entry, dict) or not entry.get("clipping_id")
        for entry in history
    ):
        raise ValueError("final plan must contain an annotation history list")
    for key in (
        "discarded_clipping_ids",
        "deferred_clipping_ids",
        "delete_failed_ids",
        "deletion_candidates",
        "pending_deletion_candidates",
    ):
        if key in payload and not isinstance(payload[key], list):
            raise ValueError(f"final plan field {key} must be a list")
    return payload


def _validate_previous_clippings(payload: object) -> list[dict]:
    if not isinstance(payload, dict) or not isinstance(payload.get("clippings"), list):
        raise ValueError("clipping state must contain a clippings list")
    clippings = payload["clippings"]
    if any(
        not isinstance(clipping, dict) or not clipping.get("id")
        for clipping in clippings
    ):
        raise ValueError("every saved clipping must have an id")
    return clippings


def _merge_annotation_history(
    previous_plan: dict | None, current_annotations: list[dict], deletions: list[str]
) -> list[dict]:
    previous = []
    if previous_plan:
        previous = previous_plan.get("all_annotations") or previous_plan.get("annotations") or []
    deleted = set(deletions)
    by_id = {
        annotation["clipping_id"]: annotation
        for annotation in previous
        if annotation.get("clipping_id") and annotation["clipping_id"] not in deleted
    }
    for annotation in current_annotations:
        clipping_id = annotation.get("clipping_id")
        if clipping_id:
            by_id[clipping_id] = annotation
    return sorted(
        by_id.values(),
        key=lambda annotation: (
            annotation.get("attachment_item_id") or 0,
            annotation.get("annotation", {}).get("sortIndex") or "",
            annotation.get("clipping_id") or "",
        ),
    )


def _refresh_history_relations(
    annotations: list[dict], zotero_index: dict
) -> None:
    """Resolve citekeys for old annotations without re-positioning them."""
    items_by_id = {item["item_id"]: item for item in zotero_index.get("items", [])}
    for entry in annotations:
        annotation = entry.get("annotation") or {}
        parent = items_by_id.get(entry.get("parent_item_id")) or {}
        parent_fields = parent.get("fields") or {}
        for key, value in {
            "parent_key": parent.get("key"),
            "parent_title": parent.get("title"),
            "library_id": parent.get("library_id"),
            "group_id": parent.get("group_id"),
            "citation_key": parent_fields.get("citationKey"),
        }.items():
            if entry.get(key) is None and value is not None:
                entry[key] = value
        ambiguous_citekeys: list[str] = []
        entry["related_items"] = _related_items_for_citekeys(
            (annotation.get("text") or "", annotation.get("comment") or ""),
            entry.get("parent_item_id"),
            items_by_id,
            ambiguous_citekeys,
        )
        entry["ambiguous_citekeys"] = ambiguous_citekeys


def _changed_note_clipping_ids(
    current_clippings: list[dict], previous_annotations: list[dict]
) -> set[str]:
    previous_by_id = {
        annotation.get("clipping_id"): annotation
        for annotation in previous_annotations
        if annotation.get("clipping_id")
    }
    return {
        clipping["id"]
        for clipping in current_clippings
        if clipping["id"] in previous_by_id
        and previous_by_id[clipping["id"]].get("note_ids", [])
        != clipping.get("note_ids", [])
    }


def _merge_positioned_history(
    previous_plan: dict | None, current_plan: dict, source_ids: set[str]
) -> dict:
    by_id = {
        item.get("clipping", {}).get("id"): item
        for item in (previous_plan or {}).get("items", [])
        if item.get("clipping", {}).get("id") in source_ids
    }
    for item in current_plan.get("items", []):
        clipping_id = item.get("clipping", {}).get("id")
        if clipping_id:
            by_id[clipping_id] = item
    merged = dict(current_plan)
    merged["items"] = list(by_id.values())
    status_counts: dict[str, int] = {}
    for item in merged["items"]:
        status = item.get("status", "unknown")
        status_counts[status] = status_counts.get(status, 0) + 1
    merged["status_counts"] = status_counts
    return merged


def _deletion_ids(
    previous_integrated_ids: set[str], source_ids: set[str], previous_plan: dict | None
) -> set[str]:
    deleted = set(previous_integrated_ids - source_ids)
    deleted.update((previous_plan or {}).get("delete_failed_ids", []))
    return deleted


def _clipping_lineage_key(clipping: dict) -> tuple:
    """Stable source identity used only to pair old/new clipping revisions."""
    raw_detail = clipping.get("raw_detail")
    if raw_detail:
        return (clipping.get("title"), clipping.get("kind"), raw_detail)
    return (
        clipping.get("title"),
        clipping.get("kind"),
        clipping.get("page"),
        clipping.get("location"),
        clipping.get("added_on_iso") or clipping.get("added_on"),
    )


def _replacement_clipping_ids(
    previous_clippings: list[dict], current_clippings: list[dict]
) -> dict[str, str]:
    """Map an old clipping ID to one unambiguous current source revision."""
    current_by_id = {clipping.get("id"): clipping for clipping in current_clippings}
    current_by_lineage: dict[tuple, list[dict]] = {}
    for clipping in current_clippings:
        current_by_lineage.setdefault(_clipping_lineage_key(clipping), []).append(clipping)
    replacements = {}
    for previous in previous_clippings:
        old_id = previous.get("id")
        if not old_id:
            continue
        if old_id in current_by_id:
            replacements[old_id] = old_id
            continue
        candidates = current_by_lineage.get(_clipping_lineage_key(previous), [])
        if len(candidates) == 1 and candidates[0].get("id"):
            replacements[old_id] = candidates[0]["id"]
    return replacements


def _build_deletion_candidates(
    deletion_ids: list[str] | set[str],
    previous_plan: dict | None,
    previous_clippings: list[dict],
    current_clippings: list[dict],
    current_annotation_ids: set[str],
) -> list[dict]:
    """Describe deletions and their replacement dependency for review."""
    previous_annotations = {
        entry.get("clipping_id"): entry
        for entry in (
            (previous_plan or {}).get("all_annotations")
            or (previous_plan or {}).get("annotations", [])
        )
        if entry.get("clipping_id")
    }
    previous_by_id = {
        clipping.get("id"): clipping
        for clipping in previous_clippings
        if clipping.get("id")
    }
    replacements = _replacement_clipping_ids(previous_clippings, current_clippings)
    current_ids = {
        clipping.get("id") for clipping in current_clippings if clipping.get("id")
    }
    current_by_lineage: dict[tuple, list[dict]] = {}
    for clipping in current_clippings:
        current_by_lineage.setdefault(_clipping_lineage_key(clipping), []).append(
            clipping
        )
    prior_candidates = {
        candidate.get("clipping_id"): candidate
        for key in ("deletion_candidates", "pending_deletion_candidates")
        for candidate in (previous_plan or {}).get(key, [])
        if candidate.get("clipping_id")
    }
    previous_failures = set((previous_plan or {}).get("delete_failed_ids", []))
    previous_integrated_ids = set(previous_annotations)
    candidates = []
    for clipping_id in sorted(set(deletion_ids)):
        previous = previous_annotations.get(clipping_id, {})
        source = previous_by_id.get(clipping_id, {})
        replacement_id = replacements.get(clipping_id)
        prior_candidate = prior_candidates.get(clipping_id, {})
        prior_replacement_id = prior_candidate.get("replacement_clipping_id")
        if (
            not replacement_id
            and prior_replacement_id
            and (
                prior_replacement_id in current_ids
                or prior_replacement_id in previous_integrated_ids
            )
        ):
            replacement_id = prior_replacement_id
        ambiguous_revision = bool(
            source
            and clipping_id not in current_ids
            and len(current_by_lineage.get(_clipping_lineage_key(source), [])) > 1
        )
        if clipping_id in previous_failures:
            reason = "retry"
        elif ambiguous_revision:
            reason = "ambiguous-source-revision"
        elif replacement_id == clipping_id:
            reason = "override-remap"
        elif replacement_id:
            reason = "source-revision"
        else:
            reason = "source-removed"
        annotation = previous.get("annotation") or {}
        candidates.append(
            {
                "candidate_id": f"delete:{clipping_id}",
                "clipping_id": clipping_id,
                "clipping_title": previous.get("clipping_title")
                or source.get("title")
                or "",
                "text": annotation.get("text") or source.get("text") or "",
                "attachment_item_id": previous.get("attachment_item_id"),
                "parent_item_id": previous.get("parent_item_id"),
                "citation_key": previous.get("citation_key"),
                "reason": reason,
                "replacement_clipping_id": replacement_id,
                "blocked": bool(
                    ambiguous_revision
                    or (
                        replacement_id == clipping_id
                        and replacement_id not in current_annotation_ids
                    )
                    or (
                        replacement_id
                        and replacement_id != clipping_id
                        and replacement_id not in current_annotation_ids
                        and replacement_id not in previous_integrated_ids
                    )
                ),
            }
        )
    return candidates


def _deferred_clipping_ids(
    previous_plan: dict | None, current_ids: set[str]
) -> set[str]:
    return {
        clipping_id
        for clipping_id in (previous_plan or {}).get("deferred_clipping_ids", [])
        if clipping_id in current_ids
    }


def _discarded_clipping_ids(previous_plan: dict | None) -> set[str]:
    """Clips the user permanently discarded in Conflicts (e.g. standalone notes)."""
    return {
        str(clipping_id)
        for clipping_id in (previous_plan or {}).get("discarded_clipping_ids", [])
        if clipping_id
    }


def _changed_override_titles(
    previous_snapshot: dict | None, current_overrides: dict
) -> set[str]:
    if previous_snapshot is None:
        return set(current_overrides)
    return {
        title
        for title in set(previous_snapshot) | set(current_overrides)
        if previous_snapshot.get(title) != current_overrides.get(title)
    }


def _clipping_ids_for_titles(
    clippings: list[dict], titles: set[str]
) -> set[str]:
    return {clipping["id"] for clipping in clippings if clipping["title"] in titles}


def _reattempt_failed_with_alternate_attachments(positioned_plan: dict) -> dict:
    """Retry text/rect failures against another attachment of the same item.

    `_choose_attachment` commits to one file (e.g. the sole EPUB) without
    comparing text. When that file lacks the quote but a sibling PDF/EPUB
    has it (e.g. Dostoyevsky EPUB vs PDF), re-anchor the clone there and
    keep the winner, tagged `positioned-via-alternate-attachment`.
    Partial shingle anchors are also upgraded when a sibling holds the
    full quote.
    """
    retryable = {"epub-text-not-found", "pdf-text-not-found", "pdf-rects-not-found"}
    retries: list[dict] = []
    upgrade_ids: set[str] = set()
    for item in positioned_plan.get("items", []):
        if "selected attachment by delivery" in (item.get("problems") or []):
            continue
        if item.get("status") in retryable:
            pass
        elif item.get("status") == "positioned" and "partial-text-match" in (
            item.get("problems") or []
        ):
            clipping_id = (item.get("clipping") or {}).get("id")
            if clipping_id:
                upgrade_ids.add(clipping_id)
        else:
            continue
        zotero = item.get("zotero") or {}
        current = zotero.get("attachment") or {}
        choices = zotero.get("attachment_choices") or []
        alternates = [
            choice
            for choice in choices
            if choice.get("item_id") != current.get("item_id")
        ]
        if not alternates:
            continue
        alternates.sort(
            key=lambda choice: 0
            if choice.get("content_type") != current.get("content_type")
            else 1
        )
        clone = copy.deepcopy(item)
        clone_zotero = dict(clone.get("zotero") or {})
        clone_zotero["attachment"] = alternates[0]
        clone["zotero"] = clone_zotero
        clone["status"] = "ready-for-positioning"
        clone["problems"] = []
        retries.append(clone)
    if not retries:
        return positioned_plan
    mini = {"format": positioned_plan.get("format"), "items": retries}
    mini = add_epub_positions(mini)
    mini = add_pdf_positions(mini)
    winners = {}
    for attempt in mini.get("items", []):
        clipping_id = (attempt.get("clipping") or {}).get("id")
        if clipping_id and attempt.get("status") == "positioned":
            winners[clipping_id] = attempt
    if not winners:
        return positioned_plan
    merged = []
    for item in positioned_plan.get("items", []):
        clipping_id = (item.get("clipping") or {}).get("id")
        if clipping_id in winners:
            won = winners[clipping_id]
            if clipping_id in upgrade_ids and "partial-text-match" in (
                won.get("problems") or []
            ):
                merged.append(item)
                continue
            won = dict(won)
            carried = [
                problem
                for problem in item.get("problems", [])
                if problem != "partial-text-match"
                or "partial-text-match" in (won.get("problems") or [])
            ]
            won["problems"] = [
                *carried,
                "positioned-via-alternate-attachment",
            ]
            merged.append(won)
        else:
            merged.append(item)
    updated = dict(positioned_plan)
    updated["items"] = merged
    status_counts: dict[str, int] = {}
    for entry in merged:
        status = entry.get("status", "unknown")
        status_counts[status] = status_counts.get(status, 0) + 1
    updated["status_counts"] = status_counts
    return updated


def _add_previous_imported_comments(
    annotations: list[dict], previous_plan: dict | None
) -> None:
    previous_by_id = {
        annotation.get("clipping_id"): annotation
        for annotation in ((previous_plan or {}).get("all_annotations") or (previous_plan or {}).get("annotations", []))
        if annotation.get("clipping_id")
    }
    for annotation in annotations:
        previous = previous_by_id.get(annotation.get("clipping_id"))
        if previous:
            annotation["previous_imported_comment"] = previous.get("annotation", {}).get(
                "comment", ""
            )


def _unresolved_clipping_ids(
    previous_plan: dict | None, source_ids: set[str]
) -> set[str]:
    return {
        item.get("clipping", {}).get("id")
        for item in (previous_plan or {}).get("items", [])
        if item.get("status") not in {
            "positioned",
            "ignored-title",
            "pdf-position-skipped-non-highlight",
            "epub-position-skipped-non-highlight",
        }
        and item.get("clipping", {}).get("id") in source_ids
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="kindle-zotero-importer",
        description="Minimalist Kindle → Zotero importer. Primary command is `run`; others are developer utilities.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    parse_parser = subparsers.add_parser(
        "parse", help="Parse a Kindle My Clippings.txt file"
    )
    parse_parser.add_argument("clippings_file", help="Path to Kindle My Clippings.txt")
    parse_parser.add_argument(
        "--output", "-o", help="Write JSON to this file instead of stdout"
    )
    parse_parser.add_argument(
        "--pretty", action="store_true", help="Pretty-print JSON output"
    )

    index_parser = subparsers.add_parser(
        "index-zotero", help="Index Zotero items and attachments read-only"
    )
    index_parser.add_argument(
        "--db", default=str(Path.home() / "Zotero" / "zotero.sqlite"), help="Path to zotero.sqlite"
    )
    index_parser.add_argument(
        "--storage-root",
        default=str(Path.home() / "Zotero" / "storage"),
        help="Path to Zotero storage directory for storage: attachments",
    )
    index_parser.add_argument(
        "--output", "-o", help="Write JSON to this file instead of stdout"
    )
    index_parser.add_argument(
        "--pretty", action="store_true", help="Pretty-print JSON output"
    )

    match_parser = subparsers.add_parser(
        "match", help="Match parsed Kindle clipping titles to Zotero items"
    )
    match_parser.add_argument("clippings_json", help="Path to parsed clippings JSON")
    match_parser.add_argument("zotero_index_json", help="Path to Zotero index JSON")
    match_parser.add_argument(
        "--output", "-o", help="Write JSON to this file instead of stdout"
    )
    match_parser.add_argument(
        "--overrides", help="Path to reusable match overrides JSON"
    )
    match_parser.add_argument(
        "--pretty", action="store_true", help="Pretty-print JSON output"
    )

    overrides_parser = subparsers.add_parser(
        "generate-overrides",
        help="Generate a reusable override skeleton from ambiguous/unmatched matches",
    )
    overrides_parser.add_argument("matches_json", help="Path to match report JSON")
    overrides_parser.add_argument(
        "--output", "-o", help="Write JSON to this file instead of stdout"
    )
    overrides_parser.add_argument(
        "--pretty", action="store_true", help="Pretty-print JSON output"
    )

    plan_parser = subparsers.add_parser(
        "plan", help="Generate a preliminary Zotero annotation import plan"
    )
    plan_parser.add_argument("clippings_json", help="Path to parsed clippings JSON")
    plan_parser.add_argument("zotero_index_json", help="Path to Zotero index JSON")
    plan_parser.add_argument("matches_json", help="Path to match report JSON")
    plan_parser.add_argument(
        "--output", "-o", help="Write JSON to this file instead of stdout"
    )
    plan_parser.add_argument(
        "--pretty", action="store_true", help="Pretty-print JSON output"
    )

    epub_parser = subparsers.add_parser(
        "position-epub", help="Add EPUB CFI positions to an import plan"
    )
    epub_parser.add_argument(
        "import_plan_json", help="Path to preliminary import plan JSON"
    )
    epub_parser.add_argument(
        "--output", "-o", help="Write JSON to this file instead of stdout"
    )
    epub_parser.add_argument(
        "--pretty", action="store_true", help="Pretty-print JSON output"
    )

    pdf_parser = subparsers.add_parser(
        "position-pdf", help="Add PDF page/rect positions to an import plan"
    )
    pdf_parser.add_argument("import_plan_json", help="Path to import plan JSON")
    pdf_parser.add_argument(
        "--output", "-o", help="Write JSON to this file instead of stdout"
    )
    pdf_parser.add_argument(
        "--pretty", action="store_true", help="Pretty-print JSON output"
    )

    final_parser = subparsers.add_parser(
        "finalize",
        help="Export positioned annotations for the Zotero JavaScript writer",
    )
    final_parser.add_argument(
        "positioned_plan_json", help="Path to positioned import plan JSON"
    )
    final_parser.add_argument(
        "--output", "-o", help="Write JSON to this file instead of stdout"
    )
    final_parser.add_argument(
        "--pretty", action="store_true", help="Pretty-print JSON output"
    )

    review_parser = subparsers.add_parser(
        "review-mismatches",
        help="Generate a copy-friendly mismatch review Markdown file",
    )
    review_parser.add_argument(
        "positioned_plan_json", help="Path to positioned import plan JSON"
    )
    review_parser.add_argument("matches_json", help="Path to match report JSON")
    review_parser.add_argument(
        "--output", "-o", help="Write Markdown to this file instead of stdout"
    )

    run_parser = subparsers.add_parser(
        "run", help="Run the full importer pipeline for a Kindle My Clippings.txt file"
    )
    run_parser.add_argument("clippings_file", help="Path to Kindle My Clippings.txt")
    run_parser.add_argument(
        "--workdir",
        default=".",
        help="Directory for generated importer artifacts",
    )
    run_parser.add_argument(
        "--db", default=str(Path.home() / "Zotero" / "zotero.sqlite"), help="Path to zotero.sqlite"
    )
    run_parser.add_argument(
        "--storage-root",
        default=str(Path.home() / "Zotero" / "storage"),
        help="Path to Zotero storage directory for storage: attachments",
    )
    run_parser.add_argument(
        "--overrides",
        default="match-overrides.json",
        help="Path to reusable match overrides JSON, relative to workdir unless absolute",
    )
    run_parser.add_argument(
        "--summary-output",
        help="Write pipeline summary JSON to this path instead of stdout",
    )
    run_parser.add_argument(
        "--progress-output",
        help="Write machine-readable pipeline progress JSON to this path",
    )
    run_parser.add_argument(
        "--pretty", action="store_true", help="Pretty-print JSON artifacts"
    )
    run_parser.add_argument(
        "--full",
        action="store_true",
        help="Force full re-import from scratch, ignoring incremental state (processes all clippings)",
    )
    run_parser.add_argument(
        "--retry-unresolved",
        action="store_true",
        help="Retry previously unresolved positioning and attachment cases",
    )

    args = parser.parse_args(argv)

    if args.command == "parse":
        payload = clippings_to_jsonable(load_clippings(args.clippings_file))
        json_text = json.dumps(
            payload, ensure_ascii=False, indent=2 if args.pretty else None
        )
        if args.output:
            with open(args.output, "w", encoding="utf-8") as file:
                file.write(json_text)
                file.write("\n")
        else:
            sys.stdout.write(json_text)
            sys.stdout.write("\n")
        return 0

    if args.command == "index-zotero":
        payload = build_zotero_index(args.db, args.storage_root)
        json_text = json.dumps(
            payload, ensure_ascii=False, indent=2 if args.pretty else None
        )
        if args.output:
            with open(args.output, "w", encoding="utf-8") as file:
                file.write(json_text)
                file.write("\n")
        else:
            sys.stdout.write(json_text)
            sys.stdout.write("\n")
        return 0

    if args.command == "match":
        overrides = (
            load_overrides(load_json(args.overrides)) if args.overrides else None
        )
        payload = build_match_report(
            load_json(args.clippings_json), load_json(args.zotero_index_json), overrides
        )
        json_text = json.dumps(
            payload, ensure_ascii=False, indent=2 if args.pretty else None
        )
        if args.output:
            with open(args.output, "w", encoding="utf-8") as file:
                file.write(json_text)
                file.write("\n")
        else:
            sys.stdout.write(json_text)
            sys.stdout.write("\n")
        return 0

    if args.command == "generate-overrides":
        payload = generate_override_skeleton(load_json(args.matches_json))
        json_text = json.dumps(
            payload, ensure_ascii=False, indent=2 if args.pretty else None
        )
        if args.output:
            with open(args.output, "w", encoding="utf-8") as file:
                file.write(json_text)
                file.write("\n")
        else:
            sys.stdout.write(json_text)
            sys.stdout.write("\n")
        return 0

    if args.command == "plan":
        payload = build_import_plan(
            load_json(args.clippings_json),
            load_json(args.zotero_index_json),
            load_json(args.matches_json),
        )
        json_text = json.dumps(
            payload, ensure_ascii=False, indent=2 if args.pretty else None
        )
        if args.output:
            with open(args.output, "w", encoding="utf-8") as file:
                file.write(json_text)
                file.write("\n")
        else:
            sys.stdout.write(json_text)
            sys.stdout.write("\n")
        return 0

    if args.command == "position-epub":
        payload = add_epub_positions(load_json(args.import_plan_json))
        json_text = json.dumps(
            payload, ensure_ascii=False, indent=2 if args.pretty else None
        )
        if args.output:
            with open(args.output, "w", encoding="utf-8") as file:
                file.write(json_text)
                file.write("\n")
        else:
            sys.stdout.write(json_text)
            sys.stdout.write("\n")
        return 0

    if args.command == "position-pdf":
        payload = add_pdf_positions(load_json(args.import_plan_json))
        json_text = json.dumps(
            payload, ensure_ascii=False, indent=2 if args.pretty else None
        )
        if args.output:
            with open(args.output, "w", encoding="utf-8") as file:
                file.write(json_text)
                file.write("\n")
        else:
            sys.stdout.write(json_text)
            sys.stdout.write("\n")
        return 0

    if args.command == "finalize":
        payload = build_final_writer_plan(load_json(args.positioned_plan_json))
        json_text = json.dumps(
            payload, ensure_ascii=False, indent=2 if args.pretty else None
        )
        if args.output:
            with open(args.output, "w", encoding="utf-8") as file:
                file.write(json_text)
                file.write("\n")
        else:
            sys.stdout.write(json_text)
            sys.stdout.write("\n")
        return 0

    if args.command == "review-mismatches":
        text = build_mismatch_review(
            load_json(args.positioned_plan_json), load_json(args.matches_json)
        )
        if args.output:
            with open(args.output, "w", encoding="utf-8") as file:
                file.write(text)
        else:
            sys.stdout.write(text)
        return 0

    if args.command == "run":
        workdir = Path(args.workdir).expanduser().resolve()
        workdir.mkdir(parents=True, exist_ok=True)

        progress_path = (
            Path(args.progress_output).expanduser().resolve()
            if args.progress_output
            else None
        )

        def report_progress(percent: int, stage: str, detail: str) -> None:
            if not progress_path:
                return
            temporary_path = progress_path.with_suffix(progress_path.suffix + ".tmp")
            temporary_path.write_text(
                json.dumps(
                    {"percent": percent, "stage": stage, "detail": detail},
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )
            temporary_path.replace(progress_path)

        def artifact(name: str) -> Path:
            return workdir / name

        overrides_path = Path(args.overrides).expanduser()
        if not overrides_path.is_absolute():
            overrides_path = workdir / overrides_path
        colour_map = _load_colour_map(workdir)

        report_progress(2, "Reading clippings", "Parsing My Clippings.txt")
        new_clippings_list = load_clippings(args.clippings_file)
        new_clippings = clippings_to_jsonable(new_clippings_list)
        source_clippings = new_clippings.get("clippings", [])
        source_ids = {c["id"] for c in source_clippings}
        effective_clippings = _attach_notes_to_highlights(source_clippings)
        new_ids = {c["id"] for c in effective_clippings}

        # Incremental state: previous clippings and previous integrated ids
        is_incremental = not args.full
        prev_clippings_ids: set[str] = set()
        prev_effective_ids: set[str] = set()
        prev_integrated_ids: set[str] = set()
        prev_final_plan = None
        prev_positioned_plan = None
        previous_clippings: list[dict] = []
        prev_final_path = artifact("import-plan.final.json")
        if prev_final_path.exists():
            try:
                prev_final_plan = _validate_previous_final_plan(
                    load_json(str(prev_final_path))
                )
                previous_annotations = prev_final_plan.get("all_annotations") or prev_final_plan.get("annotations", [])
                prev_integrated_ids = {a.get("clipping_id") for a in previous_annotations if a.get("clipping_id")}
            except Exception as error:
                raise ValueError(
                    f"Existing import state is unreadable: {prev_final_path}. "
                    "Restore the file from backup or move it aside before importing."
                ) from error
        prev_clippings_path = artifact("clippings.json")
        if prev_clippings_path.exists():
            try:
                previous_clippings = _validate_previous_clippings(
                    load_json(str(prev_clippings_path))
                )
                prev_clippings_ids = {c["id"] for c in previous_clippings}
                prev_effective_ids = {
                    c["id"] for c in _attach_notes_to_highlights(previous_clippings)
                }
            except Exception as error:
                raise ValueError(
                    f"Existing clipping state is unreadable: {prev_clippings_path}."
                ) from error
        if is_incremental:
            prev_positioned_path = artifact("import-plan.positioned.json")
            if prev_positioned_path.exists():
                try:
                    prev_positioned_plan = load_json(str(prev_positioned_path))
                except Exception:
                    prev_positioned_plan = None
            # If no previous state, fall back to full
            if not prev_clippings_ids and not prev_integrated_ids:
                is_incremental = False

        registry_path = workdir / "deliveries.json"
        zotero_index = (
            build_zotero_index(args.db, args.storage_root)
            if registry_path.exists() else None
        )
        discarded_ids = _discarded_clipping_ids(prev_final_plan)
        processable_source_clippings = [
            clipping
            for clipping in source_clippings
            if clipping.get("id") not in discarded_ids
        ]
        processable_effective_clippings = _attach_notes_to_highlights(
            processable_source_clippings
        )
        processable_ids = {
            clipping["id"] for clipping in processable_effective_clippings
        }
        processable_clippings = {
            "format": new_clippings.get("format"),
            "count": len(processable_source_clippings),
            "clippings": processable_source_clippings,
        }

        if is_incremental:
            # Only source entries not seen on the preceding run need positioning.
            # Previously unresolved entries are re-queued when their override changes.
            to_process_ids = set(processable_ids - prev_effective_ids)
            # Deletions: previously integrated but now absent (removed or changed text)
            deletions_ids = _deletion_ids(prev_integrated_ids, new_ids, prev_final_plan)
            # Also re-queue any previously integrated clippings whose title now has an override
            # (mapping may have changed, need to move annotation). We need overrides dict for this.
            # Load overrides early for this check (already loaded later, but do here for incremental decision)
            # We will reload overrides here if not yet loaded
            try:
                _ov_for_inc = load_overrides(load_json(str(overrides_path))) if overrides_path.exists() else {}
            except Exception:
                _ov_for_inc = {}
            if zotero_index is not None:
                _ov_for_inc = confirmed_overrides(
                    registry_path, zotero_index, _ov_for_inc, processable_clippings
                )
            changed_override_titles = _changed_override_titles(
                (prev_final_plan or {}).get("overrides_snapshot"), _ov_for_inc
            )
            to_process_ids.update(
                _clipping_ids_for_titles(
                    processable_effective_clippings, changed_override_titles
                )
            )
            previous_annotations = (prev_final_plan or {}).get("all_annotations") or (prev_final_plan or {}).get("annotations", [])
            for annotation in previous_annotations:
                if annotation.get("clipping_title") in changed_override_titles and annotation.get("clipping_id"):
                    deletions_ids.add(annotation["clipping_id"])
            newly_added_source_ids = source_ids - prev_clippings_ids
            for c in processable_effective_clippings:
                if set(c.get("note_ids", [])) & newly_added_source_ids:
                    to_process_ids.add(c["id"])
            to_process_ids.update(
                _changed_note_clipping_ids(
                    processable_effective_clippings, previous_annotations
                )
            )
            to_process_ids.update(
                clipping_id
                for clipping_id in (prev_final_plan or {}).get("write_failed_ids", [])
                if clipping_id in new_ids
            )
            to_process_ids.update(_deferred_clipping_ids(prev_final_plan, new_ids))
            if args.retry_unresolved and prev_positioned_plan:
                to_process_ids.update(
                    _unresolved_clipping_ids(prev_positioned_plan, new_ids)
                )
            # If colourMap itself changed since last run, re-queue all prev integrated (so Settings change recolours)
            try:
                prev_map = (prev_final_plan or {}).get("colourMap") or (prev_final_plan or {}).get("colorMap")
                if colour_map is not None and prev_map is not None and dict(colour_map) != dict(prev_map):
                    to_process_ids.update(prev_integrated_ids)
                elif colour_map is not None and prev_map is None and len(colour_map) != len(DEFAULT_COLOUR_MAP):
                    # custom map added where previously default — re-queue to apply
                    to_process_ids.update(prev_integrated_ids)
            except Exception:
                pass
            # Permanent tombstones are the final filter after every requeue source.
            to_process_ids.difference_update(discarded_ids)
            deletions_ids = sorted(deletions_ids)
            # Also handle deleted overrides: if a previously integrated title's override was deleted,
            # its annotations should be deleted. Detect via previous final plan's titles vs current overrides.
            # For incremental, we don't have previous overrides, so we handle deletions via the main deletions list
            # (IDs no longer present). For deleted overrides where ID still present but now unmatched,
            # the match report will make them not positioned, and they will be in to_process but then skipped;
            # we need to ensure they are deleted. We do this by checking if a previously integrated clipping's
            # title is now not in overrides and would be unmatched -> treat as to_delete.
            # Simplify: any prev_integrated clipping whose title is not in current new match's "matched" will be
            # handled as not in to_process_ids? Actually it is still in new_ids, but we re-queued it above only if title in overrides.
            # For now, rely on full re-import for deleted-override cleanup.
            # Build filtered clippings for this delta run
            filtered_list = [
                c
                for c in processable_effective_clippings
                if c["id"] in to_process_ids
            ]
            # If nothing to do and no deletions, still need to report but skip expensive steps
            if not filtered_list and not deletions_ids:
                report_progress(15, "Matching titles", "No new highlights — incremental skip")
                # Still need to generate artifacts for consistency (empty delta)
                zotero_index = zotero_index or build_zotero_index(args.db, args.storage_root)
                overrides = None
                if overrides_path.exists():
                    overrides = load_overrides(load_json(str(overrides_path)))
                overrides = confirmed_overrides(
                    registry_path, zotero_index, overrides, processable_clippings
                )
                clippings = new_clippings
                matches = build_match_report(
                    processable_clippings, zotero_index, overrides
                )
                override_skeleton = generate_override_skeleton(matches)
                plan = {"format": "kindle-zotero-importer.import-plan.v1", "items": []}
                epub_plan = {"format": plan["format"], "items": []}
                positioned_plan = {"format": plan["format"], "items": []}
                final_plan = {"format": FINAL_FORMAT, "source_format": positioned_plan.get("format"), "annotation_count": 0, "skipped_counts": {}, "annotations": [], "deletions": [], "is_incremental": True, "incremental_stats": {"new_clippings": len(new_ids), "prev_integrated": len(prev_integrated_ids), "to_process": 0, "deletions": 0}}
                final_plan["colourMap"] = colour_map if colour_map is not None else DEFAULT_COLOUR_MAP
                final_plan["colorMap"] = final_plan["colourMap"]
                mismatch_review = build_mismatch_review(positioned_plan, matches)
                # Will write artifacts below with empty delta
            else:
                report_progress(8, "Indexing Zotero", "Reading library items and attachments (incremental)")
                zotero_index = zotero_index or build_zotero_index(args.db, args.storage_root)
                overrides = None
                if overrides_path.exists():
                    overrides = load_overrides(load_json(str(overrides_path)))
                overrides = confirmed_overrides(
                    registry_path, zotero_index, overrides, processable_clippings
                )
                # Only the delta clippings go through matching/positioning
                delta_clippings = {
                    "format": new_clippings.get("format"),
                    "count": len(filtered_list),
                    "clippings": filtered_list,
                }
                report_progress(15, "Matching titles", f"Matching {len(filtered_list)} new/pending highlights (incremental)")
                matches = build_match_report(delta_clippings, zotero_index, overrides)
                override_skeleton = generate_override_skeleton(matches)
                # For artifact completeness, also build full matches for summary? Use delta matches for now
                # But we need full matches for review? Keep delta
                report_progress(22, "Building plan", "Selecting attachments (incremental)")
                plan = build_import_plan(delta_clippings, zotero_index, matches, colour_map)
                report_progress(30, "Positioning EPUB highlights", "Locating highlights in EPUB files (incremental)")
                epub_plan = add_epub_positions(plan)
                report_progress(55, "Positioning PDF highlights", "Locating highlights in PDF files (incremental)")
                positioned_plan = add_pdf_positions(epub_plan)
                positioned_plan = _reattempt_failed_with_alternate_attachments(positioned_plan)
                report_progress(90, "Finalizing", "Preparing Zotero annotations and mismatch report")
                final_plan = build_final_writer_plan(positioned_plan)
                # Attach deletions for writer
                final_plan["deletions"] = deletions_ids
                final_plan["is_incremental"] = True
                final_plan["incremental_stats"] = {
                    "new_clippings": len(new_ids),
                    "prev_integrated": len(prev_integrated_ids),
                    "to_process": len(to_process_ids),
                    "deletions": len(deletions_ids),
                }
                final_plan["colourMap"] = colour_map if colour_map is not None else DEFAULT_COLOUR_MAP
                final_plan["colorMap"] = final_plan["colourMap"]
                mismatch_review = build_mismatch_review(positioned_plan, matches)
                # For outputs, clippings should be the full new set (for next diff), but plan artifacts are delta
                clippings = new_clippings
        else:
            # Full re-import
            report_progress(8, "Indexing Zotero", "Reading library items and attachments")
            zotero_index = zotero_index or build_zotero_index(args.db, args.storage_root)
            overrides = None
            if overrides_path.exists():
                overrides = load_overrides(load_json(str(overrides_path)))
            overrides = confirmed_overrides(
                registry_path, zotero_index, overrides, processable_clippings
            )
            clippings = new_clippings
            report_progress(15, "Matching titles", "Matching Kindle titles to Zotero items")
            matches = build_match_report(
                processable_clippings, zotero_index, overrides
            )
            override_skeleton = generate_override_skeleton(matches)
            report_progress(22, "Building plan", "Selecting attachments")
            plan = build_import_plan(
                processable_clippings, zotero_index, matches, colour_map
            )
            report_progress(30, "Positioning EPUB highlights", "Locating highlights in EPUB files")
            epub_plan = add_epub_positions(plan)
            report_progress(55, "Positioning PDF highlights", "Locating highlights in PDF files; this is usually the longest stage")
            positioned_plan = add_pdf_positions(epub_plan)
            positioned_plan = _reattempt_failed_with_alternate_attachments(positioned_plan)
            report_progress(90, "Finalizing", "Preparing Zotero annotations and mismatch report")
            final_plan = build_final_writer_plan(positioned_plan)
            full_deletion_ids = _deletion_ids(
                prev_integrated_ids, new_ids, prev_final_plan
            )
            changed_override_titles = _changed_override_titles(
                (prev_final_plan or {}).get("overrides_snapshot"), overrides or {}
            )
            for annotation in (
                (prev_final_plan or {}).get("all_annotations")
                or (prev_final_plan or {}).get("annotations", [])
            ):
                if (
                    annotation.get("clipping_title") in changed_override_titles
                    and annotation.get("clipping_id")
                ):
                    full_deletion_ids.add(annotation["clipping_id"])
            final_plan["deletions"] = sorted(full_deletion_ids)
            final_plan["is_incremental"] = False
            final_plan["colourMap"] = colour_map if colour_map is not None else DEFAULT_COLOUR_MAP
            final_plan["colorMap"] = final_plan["colourMap"]
            mismatch_review = build_mismatch_review(positioned_plan, matches)

        if is_incremental:
            positioned_plan = _merge_positioned_history(
                prev_positioned_plan, positioned_plan, processable_ids
            )
            matches = build_match_report(
                processable_clippings, zotero_index, overrides
            )
            override_skeleton = generate_override_skeleton(matches)
            mismatch_review = build_mismatch_review(positioned_plan, matches)

        _add_previous_imported_comments(
            final_plan.get("annotations", []), prev_final_plan
        )

        final_plan["deletion_candidates"] = _build_deletion_candidates(
            final_plan.get("deletions", []),
            prev_final_plan,
            previous_clippings,
            effective_clippings,
            {
                entry.get("clipping_id")
                for entry in final_plan.get("annotations", [])
                if entry.get("clipping_id")
            },
        )

        delta_annotation_count = len(final_plan.get("annotations", []))
        if is_incremental:
            final_plan["all_annotations"] = _merge_annotation_history(
                prev_final_plan,
                final_plan.get("annotations", []),
                final_plan.get("deletions", []),
            )
        else:
            final_plan["all_annotations"] = _merge_annotation_history(
                prev_final_plan,
                final_plan.get("annotations", []),
                final_plan.get("deletions", []),
            )
        _refresh_history_relations(final_plan["all_annotations"], zotero_index)
        final_plan["annotation_count"] = len(final_plan["all_annotations"])
        final_plan["delta_annotation_count"] = delta_annotation_count
        final_plan["processed_clipping_ids"] = sorted(new_ids)
        final_plan["overrides_snapshot"] = overrides or {}
        final_plan["discarded_clipping_ids"] = sorted(discarded_ids)

        indent = 2 if args.pretty else None
        outputs = {
            "clippings": artifact("clippings.json"),
            "zotero_index": artifact("zotero-index.json"),
            "matches": artifact("matches.json"),
            "generated_overrides": artifact("match-overrides.generated.json"),
            "import_plan": artifact("import-plan.json"),
            "epub_plan": artifact("import-plan.epub.json"),
            "positioned_plan": artifact("import-plan.positioned.json"),
            "final_plan": artifact("import-plan.final.json"),
            "mismatch_review": workdir / "docs" / "mismatch-review.md",
        }
        outputs["mismatch_review"].parent.mkdir(parents=True, exist_ok=True)

        report_progress(95, "Saving results", "Writing import artifacts")
        for key, payload in [
            ("clippings", clippings),
            ("zotero_index", zotero_index),
            ("matches", matches),
            ("generated_overrides", override_skeleton),
            ("import_plan", plan),
            ("epub_plan", epub_plan),
            ("positioned_plan", positioned_plan),
            ("final_plan", final_plan),
        ]:
            with open(outputs[key], "w", encoding="utf-8") as file:
                json.dump(payload, file, ensure_ascii=False, indent=indent)
                file.write("\n")

        with open(outputs["mismatch_review"], "w", encoding="utf-8") as file:
            file.write(mismatch_review)

        status_counts: dict[str, int] = {}
        for item in positioned_plan.get("items", []):
            status = item.get("status", "unknown")
            status_counts[status] = status_counts.get(status, 0) + 1

        match_counts: dict[str, int] = {}
        for match in matches.get("matches", []):
            status = match.get("status", "unknown")
            match_counts[status] = match_counts.get(status, 0) + 1

        summary = {
            "format": "kindle-zotero-importer.pipeline-summary.v1",
            "workdir": str(workdir),
            "overrides_path": str(overrides_path),
            "outputs": {key: str(path) for key, path in outputs.items()},
            "counts": {
                "clippings": len(clippings.get("clippings", [])),
                "unique_titles": len(matches.get("matches", [])),
                "final_annotations": final_plan.get("delta_annotation_count", 0),
                "integrated_annotations": final_plan.get("annotation_count", 0),
                "match_statuses": match_counts,
                "plan_statuses": status_counts,
                "skipped_final": final_plan.get("skipped_counts", {}),
                "is_incremental": final_plan.get("is_incremental", False),
                "incremental_stats": final_plan.get("incremental_stats", {}),
                "deletions": len(final_plan.get("deletions", [])),
            },
        }
        json_text = json.dumps(summary, ensure_ascii=False, indent=2)
        if args.summary_output:
            with open(args.summary_output, "w", encoding="utf-8") as file:
                file.write(json_text)
                file.write("\n")
        else:
            sys.stdout.write(json_text)
            sys.stdout.write("\n")
        report_progress(100, "Pipeline complete", "Ready to import annotations into Zotero")
        return 0

    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
