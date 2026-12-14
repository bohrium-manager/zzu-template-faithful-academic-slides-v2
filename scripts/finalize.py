#!/usr/bin/env python3
"""Initialize a partial result and fail closed on the complete delivery chain."""
import argparse
import importlib.metadata
import json
from pathlib import Path
import re

import fitz

from deck_tool import inspect_file, sha256, write_json


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def contract_properties(contract):
    if isinstance(contract, dict):
        if isinstance(contract.get("properties"), dict):
            return contract["properties"]
        if isinstance(contract.get("fields"), list):
            return {str(x.get("name")): x for x in contract["fields"] if isinstance(x, dict) and x.get("name")}
        metadata = {"$schema", "title", "description", "type", "required", "additionalProperties"}
        return {k: v for k, v in contract.items() if k not in metadata}
    if isinstance(contract, list):
        result = {}
        for item in contract:
            if isinstance(item, str):
                result[item] = ""
            elif isinstance(item, dict) and item.get("name"):
                result[str(item["name"])] = item
        return result
    return {}


def empty_value(spec):
    if isinstance(spec, list):
        return []
    if isinstance(spec, bool):
        return False
    if isinstance(spec, (int, float)) and not isinstance(spec, bool):
        return 0
    if not isinstance(spec, dict):
        return ""
    kind = spec.get("type")
    if isinstance(kind, list):
        return None if "null" in kind else empty_value({**spec, "type": kind[0]} if kind else spec)
    if kind == "object" or (kind is None and isinstance(spec.get("properties"), dict)):
        return {key: empty_value(child) for key, child in contract_properties(spec).items()}
    if kind == "array":
        return []
    if kind == "boolean":
        return False
    if kind in ("number", "integer"):
        return 0
    if kind == "null":
        return None
    return ""


def matches_json_type(value, expected):
    types = {
        "string": lambda x: isinstance(x, str),
        "array": lambda x: isinstance(x, list),
        "object": lambda x: isinstance(x, dict),
        "boolean": lambda x: isinstance(x, bool),
        "integer": lambda x: isinstance(x, int) and not isinstance(x, bool),
        "number": lambda x: isinstance(x, (int, float)) and not isinstance(x, bool),
        "null": lambda x: x is None,
    }
    return expected not in types or types[expected](value)


def validate_contract_value(value, spec, path, errors):
    if not isinstance(spec, dict):
        return
    expected = spec.get("type")
    expected_types = expected if isinstance(expected, list) else ([expected] if expected else [])
    if expected_types and not any(matches_json_type(value, kind) for kind in expected_types):
        errors.append({"code": "output_field_type_mismatch", "field": path, "expected": expected})
        return
    if isinstance(value, dict):
        required = spec.get("required", [])
        if isinstance(required, list):
            for key in required:
                if key not in value:
                    errors.append({"code": "missing_nested_required_field", "field": f"{path}.{key}"})
        for key, child in contract_properties(spec).items():
            if key in value:
                validate_contract_value(value[key], child, f"{path}.{key}", errors)
    if isinstance(value, list) and isinstance(spec.get("items"), dict):
        for index, item in enumerate(value):
            validate_contract_value(item, spec["items"], f"{path}[{index}]", errors)


def is_empty(value):
    return value is None or value == "" or value == [] or value == {}


def normalize(text):
    table = str.maketrans({"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "–": "-", "—": "-", "−": "-"})
    return re.sub(r"\s+", " ", str(text).translate(table)).strip().casefold()


def same_path(left, right):
    try:
        return Path(left).resolve() == Path(right).resolve()
    except (TypeError, ValueError):
        return False


def command_init(args):
    case = load_json(args.case)
    out = Path(args.out)
    if out.exists() and not args.force:
        raise FileExistsError(f"refusing to overwrite existing result: {out}")
    case_id = case.get("case_id", case.get("id"))
    if case_id is None:
        raise ValueError("case JSON has no case_id or id")
    if "output_contract" not in case:
        raise ValueError("case JSON has no output_contract")
    properties = contract_properties(case["output_contract"])
    result = {
        "case_id": case_id, "status": "partial", "sources": [],
        "uncertainty": [args.note], "artifacts": [], "change_records": [],
    }
    for key, spec in properties.items():
        if key not in result:
            result[key] = empty_value(spec)
    write_json(out, result)
    print(json.dumps({"out": str(out), "case_id": case_id, "status": "partial", "contract_fields": sorted(properties)}, ensure_ascii=False))


def source_pages(source_index, errors):
    pages, source_hashes = {}, {}
    for source in source_index.get("sources", []):
        source_id = source.get("source_id")
        source_hashes[source_id] = source.get("sha256")
        path = source.get("path")
        if not path or not Path(path).is_file():
            errors.append({"code": "source_file_missing", "source_id": source_id, "path": path})
        elif sha256(path) != source.get("sha256"):
            errors.append({"code": "source_file_changed_since_index", "source_id": source_id})
    for page in source_index.get("pages", []):
        pages[(page.get("source_id"), int(page.get("pdf_page", -1)))] = page
    return pages, source_hashes


def check_file_record(record, label, output_dir, errors):
    if not isinstance(record, dict):
        errors.append({"code": "missing_file_record", "artifact": label})
        return None
    raw_path = record.get("path")
    if not raw_path:
        errors.append({"code": "missing_artifact_path", "artifact": label})
        return None
    path = Path(raw_path).resolve()
    try:
        path.relative_to(output_dir.resolve())
    except ValueError:
        errors.append({"code": "artifact_outside_output_directory", "artifact": label, "path": str(path)})
    if not path.is_file():
        errors.append({"code": "render_artifact_missing", "artifact": label, "path": str(path)})
        return None
    if not record.get("sha256") or sha256(path) != record.get("sha256"):
        errors.append({"code": "render_artifact_hash_mismatch", "artifact": label, "path": str(path)})
    return path


def check_visual_review(visual, deck_hash, render, render_path, output_dir, deck_info, errors):
    if visual.get("schema_version") != "slide-visual-review/v1":
        errors.append({"code": "invalid_visual_review_schema"})
    reviewer = visual.get("reviewer", {})
    if reviewer.get("type") not in ("agent", "human") or visual.get("mode") != "direct_image_inspection":
        errors.append({"code": "visual_review_must_be_direct_agent_or_human_inspection"})
    if visual.get("deck_sha256") != deck_hash:
        errors.append({"code": "stale_visual_review_deck_hash"})
    if visual.get("render_report_sha256") != sha256(render_path):
        errors.append({"code": "stale_visual_review_render_hash"})
    pdf = check_file_record(render.get("pdf"), "pdf", output_dir, errors)
    if visual.get("pdf_sha256") != (render.get("pdf") or {}).get("sha256"):
        errors.append({"code": "visual_review_pdf_hash_mismatch"})
    contact = render.get("contact_sheet") or {}
    check_file_record(contact, "contact_sheet", output_dir, errors)
    if visual.get("contact_sheet_sha256") != contact.get("sha256"):
        errors.append({"code": "visual_review_contact_sheet_hash_mismatch"})
    if visual.get("ok") is not True:
        errors.append({"code": "visual_review_not_passed"})
    observations = visual.get("observations", [])
    if not isinstance(observations, list):
        errors.append({"code": "invalid_visual_observations"})
        return
    preview_rows = render.get("previews", [])
    preview_indices = [int(x.get("display_index", -1)) for x in preview_rows]
    if sorted(preview_indices) != list(range(1, render.get("slide_count", 0) + 1)) or len(preview_indices) != len(set(preview_indices)):
        errors.append({"code": "render_preview_indices_incomplete_or_duplicate", "actual": preview_indices})
    expected_previews = {int(x.get("display_index", -1)): x for x in preview_rows}
    seen = set()
    for observation in observations:
        index = int(observation.get("display_index", -1))
        if index in seen:
            errors.append({"code": "duplicate_visual_observation", "display_index": index})
            continue
        seen.add(index)
        preview = expected_previews.get(index)
        if preview is None:
            errors.append({"code": "visual_observation_unknown_slide", "display_index": index})
            continue
        path = check_file_record(preview, f"slide-{index:03d}.png", output_dir, errors)
        if observation.get("preview_sha256") != preview.get("sha256") or not same_path(observation.get("preview_path"), preview.get("path")):
            errors.append({"code": "stale_visual_preview_binding", "display_index": index})
        if observation.get("observed") is not True:
            errors.append({"code": "visual_page_not_observed", "display_index": index})
        checklist = observation.get("checklist", {})
        for field in ("text_fit", "font_rendering", "image_integrity"):
            if checklist.get(field) not in ("pass", "issue"):
                errors.append({"code": "incomplete_visual_checklist", "display_index": index, "field": field})
        issues = observation.get("issues", [])
        if not isinstance(issues, list) or any(checklist.get(x) == "issue" for x in checklist) and not issues:
            errors.append({"code": "visual_issue_without_description", "display_index": index})
        if path is not None:
            observation["preview_path"] = str(path)
    missing = sorted(set(expected_previews) - seen)
    if missing:
        errors.append({"code": "visual_review_missing_slides", "display_indexes": missing})
    if pdf is not None:
        with fitz.open(pdf) as document:
            if len(document) != len(expected_previews) or len(document) != deck_info["slide_count"]:
                errors.append({"code": "pdf_preview_count_mismatch", "pdf_pages": len(document), "previews": len(expected_previews)})
            deck_ratio = deck_info["slide_width_emu"] / deck_info["slide_height_emu"]
            for index, page in enumerate(document, 1):
                ratio = page.rect.width / page.rect.height
                if abs(ratio - deck_ratio) / deck_ratio > 0.01:
                    errors.append({"code": "pdf_page_aspect_ratio_mismatch", "display_index": index})


def command_check(args):
    result = load_json(args.result)
    case = load_json(args.case)
    evidence = load_json(args.evidence)
    render = load_json(args.render_report)
    source_index = load_json(args.source_index)
    template_audit = load_json(args.template_audit)
    diff = load_json(args.diff)
    visual = load_json(args.visual_review)
    errors, warnings = [], []
    case_id = case.get("case_id", case.get("id"))
    if result.get("case_id") != case_id:
        errors.append({"code": "case_id_mismatch", "expected": case_id, "actual": result.get("case_id")})
    if result.get("status") not in ("complete", "partial", "failed"):
        errors.append({"code": "invalid_result_status", "status": result.get("status")})
    if "output_contract" not in case:
        errors.append({"code": "output_contract_missing"})
    contract = case.get("output_contract", {})
    properties = contract_properties(contract)
    required = contract.get("required") if isinstance(contract, dict) else None
    for key, spec in properties.items():
        if key not in result:
            errors.append({"code": "missing_output_contract_field", "field": key})
            continue
        should_be_nonempty = not isinstance(required, list) or key in required
        if result.get("status") == "complete" and should_be_nonempty and is_empty(result[key]):
            errors.append({"code": "empty_required_field_on_complete", "field": key})
        validate_contract_value(result[key], spec, key, errors)
    deck_info = inspect_file(args.deck)
    deck_hash = deck_info["sha256"]
    deck_path = Path(args.deck).resolve()
    output_dir = Path(args.output_dir).resolve()

    for label, report in (("evidence", evidence), ("render", render), ("template_audit", template_audit)):
        if report.get("deck_sha256") != deck_hash:
            errors.append({"code": f"stale_{label}_deck_hash"})
        if not same_path(report.get("deck_path"), deck_path):
            errors.append({"code": f"{label}_deck_path_mismatch"})
    if evidence.get("schema_version") != "slide-evidence/v1":
        errors.append({"code": "invalid_evidence_schema"})
    if render.get("schema_version") != "render-audit/v1" or render.get("status") not in ("passed", "warnings"):
        errors.append({"code": "render_not_passed", "status": render.get("status")})
    if render.get("inspection_sha256_source") != deck_hash or render.get("slide_count") != deck_info["slide_count"]:
        errors.append({"code": "stale_render_inspection_binding"})
    if render.get("errors"):
        errors.append({"code": "render_errors_present", "items": render["errors"]})
    if template_audit.get("schema_version") != "template-format-audit/v1":
        errors.append({"code": "invalid_template_audit_schema"})
    if template_audit.get("status") not in ("passed", "warnings") or template_audit.get("errors"):
        errors.append({"code": "template_audit_not_passed", "status": template_audit.get("status"), "items": template_audit.get("errors", [])})
    if template_audit.get("existing_template_parts_unchanged") is not True or template_audit.get("slide_count") != deck_info["slide_count"]:
        errors.append({"code": "template_inheritance_or_slide_count_rejected"})
    template_path = template_audit.get("template_path")
    if not template_path or not Path(template_path).is_file() or sha256(template_path) != template_audit.get("template_sha256"):
        errors.append({"code": "template_audit_source_missing_or_changed"})
    if diff.get("schema_version") != "slide-diff/v1" or not same_path(diff.get("after_path"), deck_path) or diff.get("after_sha256") != deck_hash:
        errors.append({"code": "stale_or_invalid_slide_diff"})
    if diff.get("existing_protected_parts_unchanged") is not True or diff.get("slide_size_unchanged") is not True:
        errors.append({"code": "slide_diff_rejected_protected_part_or_size_change"})
    before_path = diff.get("before_path")
    if not before_path or not Path(before_path).is_file() or sha256(before_path) != diff.get("before_sha256"):
        errors.append({"code": "slide_diff_baseline_missing_or_changed"})

    check_visual_review(visual, deck_hash, render, args.render_report, output_dir, deck_info, errors)
    warning_codes = {str(x.get("code")) for x in list(render.get("warnings", [])) + list(template_audit.get("warnings", []))}
    dispositions = visual.get("warning_dispositions", [])
    for code in sorted(warning_codes):
        matching = [x for x in dispositions if isinstance(x, dict) and x.get("code") == code]
        if not matching:
            errors.append({"code": "warning_disposition_missing", "warning_code": code})
        else:
            for item in matching:
                if item.get("decision") != "non_blocking" or not str(item.get("rationale", "")).strip():
                    errors.append({"code": "warning_disposition_not_resolved", "warning_code": code})
    for item in render.get("warnings", []):
        warnings.append({"code": "render_warning_reviewed_by_disposition", "item": item})
    for item in template_audit.get("warnings", []):
        warnings.append({"code": "template_warning_reviewed_by_disposition", "item": item})

    evidence_slides = evidence.get("slides", [])
    if len(evidence_slides) != deck_info["slide_count"]:
        errors.append({"code": "evidence_slide_count_mismatch"})
    actual_by_index = {x["display_index"]: x for x in deck_info["slides"]}
    indices = [int(x.get("display_index", -1)) for x in evidence_slides]
    if sorted(indices) != list(range(1, deck_info["slide_count"] + 1)) or len(set(indices)) != len(indices):
        errors.append({"code": "evidence_display_indices_incomplete_or_duplicate", "actual": indices})
    pages, source_hashes = source_pages(source_index, errors)
    numeric_pattern = re.compile(r"(?<![\w])[-+±]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?%?")
    for row in evidence_slides:
        index = int(row.get("display_index", -1))
        actual = actual_by_index.get(index)
        if not actual:
            errors.append({"code": "evidence_display_index_missing", "display_index": index})
            continue
        if int(row.get("slide_id", -1)) != int(actual["slide_id"]):
            errors.append({"code": "slide_id_mismatch", "display_index": index})
        if row.get("slide_part") != actual.get("slide_part"):
            errors.append({"code": "slide_part_mismatch", "display_index": index})
        actual_text = "\n".join(x["text"] for x in actual["shapes"])
        if normalize(row.get("actual_slide_text", "")) != normalize(actual_text):
            errors.append({"code": "stale_slide_text_binding", "display_index": index})
        if normalize(row.get("actual_notes", "")) != normalize(actual["notes"]):
            errors.append({"code": "stale_notes_binding", "display_index": index})
        actual_images = {x["name"]: x for x in actual["shapes"] if x.get("image_sha256")}
        assets = row.get("assets", [])
        if len(assets) != len(actual_images):
            errors.append({"code": "evidence_image_asset_count_mismatch", "display_index": index})
        for asset in assets:
            shape = actual_images.get(asset.get("target_shape"))
            if not shape:
                errors.append({"code": "evidence_image_target_missing", "display_index": index, "shape": asset.get("target_shape")})
                continue
            if asset.get("sha256") != shape["image_sha256"]:
                errors.append({"code": "evidence_image_hash_mismatch", "display_index": index, "shape": shape["name"]})
            if any(abs(float(a) - float(b)) > 1e-8 for a, b in zip(asset.get("crop", []), shape.get("crop", []))) or len(asset.get("crop", [])) != 4:
                errors.append({"code": "evidence_image_crop_mismatch", "display_index": index, "shape": shape["name"]})
        evidence_by_id = {x.get("id"): x for x in row.get("evidence", [])}
        for item in row.get("evidence", []):
            source_id = item.get("source_id")
            if source_id in ("task_instruction", "structural", "presenter_inference"):
                continue
            if source_id not in source_hashes:
                errors.append({"code": "unknown_source_id", "display_index": index, "source_id": source_id})
                continue
            if item.get("source_sha256") and item["source_sha256"] != source_hashes[source_id]:
                errors.append({"code": "source_hash_mismatch", "display_index": index, "evidence_id": item.get("id")})
            quote = item.get("quote", "")
            locator = item.get("locator", {})
            page_no = item.get("pdf_page", locator.get("pdf_page") if isinstance(locator, dict) else None)
            if quote and page_no is not None:
                page = pages.get((source_id, int(page_no)))
                if not page:
                    errors.append({"code": "source_page_missing", "evidence_id": item.get("id")})
                elif normalize(quote) not in normalize(page.get("text", "")):
                    errors.append({"code": "quote_not_found_on_source_page", "display_index": index, "evidence_id": item.get("id")})
            elif not quote:
                warnings.append({"code": "evidence_without_verbatim_quote", "display_index": index, "evidence_id": item.get("id")})
        for claim in row.get("claims", []):
            text = claim.get("claim_text", "")
            ids = claim.get("evidence_ids", [])
            if not text.strip():
                continue
            if normalize(text) not in normalize(actual_text):
                errors.append({"code": "claim_not_on_final_slide", "display_index": index, "claim": text[:120]})
            unknown = [x for x in ids if x not in evidence_by_id]
            if unknown:
                errors.append({"code": "unresolved_claim_evidence_id", "display_index": index, "ids": unknown})
            if not ids and claim.get("target_shape") == "body":
                errors.append({"code": "unmapped_body_claim", "display_index": index, "claim": text[:120]})
            numbers = numeric_pattern.findall(text)
            if numbers and ids:
                quotes = " ".join(str(evidence_by_id[x].get("quote", "")) for x in ids if x in evidence_by_id)
                normalized_quotes = normalize(quotes).replace(" ", "")
                absent = [x for x in numbers if normalize(x).replace(" ", "") not in normalized_quotes]
                if absent:
                    warnings.append({"code": "numeric_tokens_need_manual_check", "display_index": index, "claim": text[:120], "tokens": absent, "message": "Derived values/rounding must be documented; do not alter values merely to satisfy this check."})
        if row.get("actual_notes") and not row.get("notes_evidence_ids"):
            warnings.append({"code": "notes_without_evidence_ids", "display_index": index})
    if result.get("status") == "complete" and errors:
        warnings.append({"code": "complete_status_rejected_until_errors_fixed"})
    report = {
        "schema_version": "contract-check/v2", "case_id": case_id,
        "result_status": result.get("status"), "final_deck_sha256": deck_hash,
        "template_audit_checked": True, "visual_review_checked": True,
        "status": "failed" if errors else ("warnings" if warnings else "passed"),
        "errors": errors, "warnings": warnings, "contract_fields_checked": sorted(properties),
    }
    write_json(args.report_out, report)
    artifacts = []
    for path in sorted(output_dir.rglob("*")):
        if path.is_file() and path.name != "run_manifest.json":
            artifacts.append({"path": str(path.relative_to(output_dir)), "bytes": path.stat().st_size, "sha256": sha256(path)})
    versions = {}
    for package in ("python-pptx", "PyMuPDF", "Pillow"):
        try:
            versions[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            versions[package] = None
    manifest = {
        "schema_version": "run-manifest/v2", "case_id": case_id,
        "final_deck_sha256": deck_hash, "result_sha256": sha256(args.result),
        "contract_report": str(Path(args.report_out).resolve()), "artifacts": artifacts,
        "python_packages": versions,
        "note": "Hashes bind delivered files. Direct visual observations remain reviewer-authored evidence; technical checks do not certify scientific quality.",
    }
    write_json(output_dir / "run_manifest.json", manifest)
    print(json.dumps({"status": report["status"], "errors": len(errors), "warnings": len(warnings), "contract_report": args.report_out, "run_manifest": str(output_dir / "run_manifest.json")}, ensure_ascii=False))
    if errors:
        raise SystemExit(2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init")
    init.add_argument("--case", required=True)
    init.add_argument("--out", required=True)
    init.add_argument("--note", default="Initialization only; materials and outputs have not yet been verified.")
    init.add_argument("--force", action="store_true")
    init.set_defaults(func=command_init)
    check = sub.add_parser("check")
    for name in ("case", "result", "deck", "evidence", "source-index", "render-report", "template-audit", "diff", "visual-review", "output-dir", "report-out"):
        check.add_argument("--" + name, required=True)
    check.set_defaults(func=command_check)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
