#!/usr/bin/env python3
"""Executable synthetic interface regressions; not formal cases or score evidence."""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import traceback
import zipfile

import fitz
from PIL import Image, ImageDraw, ImageFont
import pptx
from pptx import Presentation
from pptx.util import Inches

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
DEFAULT_TEMPLATE = Path(pptx.__file__).resolve().parent / "templates" / "default.pptx"


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def dump(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run_script(name, *args, expect=0):
    completed = subprocess.run([sys.executable, str(SCRIPTS / name), *map(str, args)], text=True, capture_output=True, timeout=180)
    if completed.returncode != expect:
        raise AssertionError(f"{name} returned {completed.returncode}, expected {expect}\nstdout={completed.stdout}\nstderr={completed.stderr}")
    return completed


def make_fixture(work):
    work.mkdir(parents=True, exist_ok=True)
    prs = Presentation(DEFAULT_TEMPLATE)
    prs.slide_width = Inches(13.333)
    prs.save(work / "template.pptx")
    figure = Image.new("RGB", (1200, 900), "white")
    drawing = ImageDraw.Draw(figure)
    drawing.rectangle((4, 4, 1195, 895), outline="black", width=6)
    drawing.text((60, 60), "SYNTHETIC TEST ASSET; NOT FORMAL DATA", fill="#174a70", font=ImageFont.load_default(size=36))
    drawing.line((60, 200, 1100, 700), fill="#174a70", width=8)
    figure.save(work / "figure.png")
    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 90), "Template example: Result R equals 42 arbitrary units.", fontsize=12)
    page.insert_text((72, 145), "Template example: Only synthetic data are used.", fontsize=12)
    document.save(work / "source.pdf")
    document.close()
    plan = json.loads((ROOT / "assets/slide_plan.example.json").read_text(encoding="utf-8"))
    for slide in plan["slides"]:
        for evidence in slide["evidence"]:
            evidence["source_id"] = "SRC1"
    plan["slides"][0]["images"][0]["path"] = str((work / "figure.png").resolve())
    dump(work / "plan.json", plan)
    case = {
        "case_id": "SYNTHETIC-TEMPLATE-INTERFACE-V2",
        "output_contract": {
            "type": "object",
            "required": ["presentation", "delivery"],
            "properties": {
                "presentation": {"type": "string"},
                "delivery": {
                    "type": "object", "required": ["pages", "verified"],
                    "properties": {"pages": {"type": "integer"}, "verified": {"type": "boolean"}, "warnings": {"type": "array", "items": {"type": "string"}}},
                },
                "optional_note": {"type": "string"},
            },
        },
    }
    dump(work / "case.json", case)
    output = work / "output"
    run_script("finalize.py", "init", "--case", work / "case.json", "--out", output / "result.json")
    initialized = json.loads((output / "result.json").read_text(encoding="utf-8"))
    assert initialized["presentation"] == ""
    assert initialized["optional_note"] == ""
    assert initialized["delivery"]["pages"] == 0 and isinstance(initialized["delivery"]["pages"], int)
    assert initialized["delivery"]["verified"] is False
    assert initialized["delivery"]["warnings"] == []
    run_script("source_index.py", "index", "--pdf", f"SRC1={work / 'source.pdf'}", "--out", work / "source_index.json")
    run_script("deck_tool.py", "build", "--template", work / "template.pptx", "--plan", work / "plan.json", "--expected-slides", 2, "--out", output / "presentation.pptx", "--inspection-out", work / "inspection.json", "--evidence-out", work / "evidence-build.json")
    run_script("deck_tool.py", "bind", "--deck", output / "presentation.pptx", "--plan", work / "plan.json", "--out", output / "evidence_map.json")
    built = json.loads((work / "evidence-build.json").read_text(encoding="utf-8"))
    bound = json.loads((output / "evidence_map.json").read_text(encoding="utf-8"))
    assert len(built["slides"][0]["assets"]) == len(bound["slides"][0]["assets"]) == 1
    assert built["slides"][0]["assets"][0]["sha256"] == bound["slides"][0]["assets"][0]["sha256"]
    run_script("template_audit.py", "check", "--template", work / "template.pptx", "--deck", output / "presentation.pptx", "--plan", work / "plan.json", "--expected-slides", 2, "--out", output / "template_format_audit.json")
    run_script("deck_tool.py", "diff", "--before", work / "template.pptx", "--after", output / "presentation.pptx", "--out", output / "slide_diff.json")
    run_script("render_audit.py", "--deck", output / "presentation.pptx", "--output-dir", output, "--expected-slides", 2, "--report-out", output / "render_report.json")
    result = json.loads((output / "result.json").read_text(encoding="utf-8"))
    result.update({"status": "complete", "presentation": "presentation.pptx", "sources": ["SRC1"], "artifacts": ["presentation.pptx", "presentation.pdf"], "uncertainty": ["Synthetic interface fixture only; no scientific or formal-case conclusion."]})
    result["delivery"] = {"pages": 2, "verified": True, "warnings": []}
    dump(output / "result.json", result)
    return work, output


def write_visual_fixture(output):
    """Test observer-record validation only; this does not certify real visual quality."""
    render = json.loads((output / "render_report.json").read_text(encoding="utf-8"))
    audit = json.loads((output / "template_format_audit.json").read_text(encoding="utf-8"))
    codes = {x["code"] for key in (render, audit) for x in key.get("warnings", [])}
    review = {
        "schema_version": "slide-visual-review/v1",
        "reviewer": {"type": "agent", "identity": "synthetic-regression-fixture-not-a-formal-review"},
        "mode": "direct_image_inspection",
        "ok": True,
        "deck_sha256": render["deck_sha256"],
        "render_report_sha256": sha256(output / "render_report.json"),
        "pdf_sha256": render["pdf"]["sha256"],
        "contact_sheet_sha256": render["contact_sheet"]["sha256"],
        "observations": [
            {"display_index": row["display_index"], "preview_path": row["path"], "preview_sha256": row["sha256"], "observed": True, "checklist": {"text_fit": "pass", "font_rendering": "pass", "image_integrity": "pass"}, "issues": []}
            for row in render["previews"]
        ],
        "warning_dispositions": [{"code": code, "decision": "non_blocking", "rationale": "Exercise schema validation on a synthetic fixture; not a real formal-case visual disposition."} for code in sorted(codes)],
    }
    dump(output / "visual_review.json", review)
    return review


def final_args(work, output, report_name="contract_report.json"):
    return [
        "check", "--case", work / "case.json", "--result", output / "result.json",
        "--deck", output / "presentation.pptx", "--evidence", output / "evidence_map.json",
        "--source-index", work / "source_index.json", "--render-report", output / "render_report.json",
        "--template-audit", output / "template_format_audit.json", "--diff", output / "slide_diff.json",
        "--visual-review", output / "visual_review.json", "--output-dir", output, "--report-out", output / report_name,
    ]


def expect_final_error(work, output, label, code):
    name = "negative_" + label
    run_script("finalize.py", *final_args(work, output, name + ".json"), expect=2)
    report = json.loads((output / (name + ".json")).read_text(encoding="utf-8"))
    assert any(item.get("code") == code for item in report["errors"]), (label, report["errors"])


def run_regressions(work):
    work, output = make_fixture(work)
    results = [{"test": "typed_contract_init_and_current_image_rebind", "ok": True}]
    write_visual_fixture(output)
    run_script("finalize.py", *final_args(work, output))
    results.append({"test": "real_render_and_complete_chain", "ok": True})
    sys.path.insert(0, str(SCRIPTS))
    from finalize import validate_contract_value
    for value, spec, path in [
        (True, {"type": "integer"}, "count"),
        ([1], {"type": "array", "items": {"type": "string"}}, "tags"),
        ({}, {"type": "object", "required": ["pptx"], "properties": {"pptx": {"type": "string"}}}, "delivery"),
    ]:
        errors = []
        validate_contract_value(value, spec, path, errors)
        assert errors
    results.append({"test": "nested_types_and_bool_is_not_integer", "ok": True})

    originals = {name: (output / name).read_bytes() for name in ("template_format_audit.json", "slide_diff.json", "evidence_map.json", "visual_review.json")}
    mutations = [
        ("template_audit", "template_format_audit.json", "stale_template_audit_deck_hash", lambda x: x.update(deck_sha256="0" * 64)),
        ("diff", "slide_diff.json", "stale_or_invalid_slide_diff", lambda x: x.update(after_sha256="0" * 64)),
        ("visual", "visual_review.json", "invalid_visual_review_schema", lambda x: x.clear()),
        ("evidence_duplicate", "evidence_map.json", "evidence_display_indices_incomplete_or_duplicate", lambda x: x.update(slides=[copy.deepcopy(x["slides"][0]), copy.deepcopy(x["slides"][0])])),
        ("source_quote", "evidence_map.json", "quote_not_found_on_source_page", lambda x: x["slides"][0]["evidence"][0].update(quote="not present in the source")),
        ("image_crop", "evidence_map.json", "evidence_image_crop_mismatch", lambda x: x["slides"][0]["assets"][0].update(crop=[0.1, 0.0, 0.0, 0.0])),
    ]
    for label, filename, code, mutate in mutations:
        payload = json.loads(originals[filename])
        mutate(payload)
        dump(output / filename, payload)
        expect_final_error(work, output, label, code)
        (output / filename).write_bytes(originals[filename])
        results.append({"test": "reject_" + label, "ok": True})
    preview = Path(json.loads((output / "render_report.json").read_text(encoding="utf-8"))["previews"][0]["path"])
    preview_bytes = preview.read_bytes()
    preview.unlink()
    expect_final_error(work, output, "missing_preview", "render_artifact_missing")
    preview.write_bytes(preview_bytes)
    results.append({"test": "reject_missing_render_artifact", "ok": True})

    from deck_tool import protected_part_hashes
    original_hashes = protected_part_hashes(output / "presentation.pptx")
    changed = work / "relationship-changed.pptx"
    with zipfile.ZipFile(output / "presentation.pptx") as source, zipfile.ZipFile(changed, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename == "ppt/slideMasters/_rels/slideMaster1.xml.rels":
                text = data.decode("utf-8")
                assert "../theme/theme1.xml" in text
                data = text.replace("../theme/theme1.xml", "../theme/theme2.xml").encode("utf-8")
            target.writestr(item, data)
    assert original_hashes != protected_part_hashes(changed)
    results.append({"test": "detect_master_theme_relationship_change", "ok": True})

    title_work = work / "title-scope"
    title_work.mkdir()
    shutil.copyfile(work / "template.pptx", title_work / "template.pptx")
    plan = json.loads((work / "plan.json").read_text(encoding="utf-8"))
    third = copy.deepcopy(plan["slides"][1])
    third["key"], third["title"] = "s03", "Synthetic third slide title"
    third["evidence"][0]["id"] = "EV-s03-c01"
    third["bullets"][0]["evidence_ids"] = ["EV-s03-c01"]
    plan["slides"] = [copy.deepcopy(plan["slides"][1]), copy.deepcopy(plan["slides"][1]), third]
    plan["slides"][1]["images"] = []
    plan["slides"][2]["images"] = []
    plan["slides"][1]["allow_title_reposition"] = True
    plan["slides"][0]["evidence"][0]["id"] = "EV-s01b-c01"
    plan["slides"][0]["bullets"][0]["evidence_ids"] = ["EV-s01b-c01"]
    plan["slides"][1]["evidence"][0]["id"] = "EV-s02b-c01"
    plan["slides"][1]["bullets"][0]["evidence_ids"] = ["EV-s02b-c01"]
    dump(title_work / "plan.json", plan)
    run_script("deck_tool.py", "build", "--template", title_work / "template.pptx", "--plan", title_work / "plan.json", "--expected-slides", 3, "--out", title_work / "deck.pptx", "--inspection-out", title_work / "inspection.json")
    deck = Presentation(title_work / "deck.pptx")
    deck.slides[1].shapes.title.left += Inches(0.2)
    deck.slides[2].shapes.title.left += Inches(0.2)
    deck.save(title_work / "deck.pptx")
    run_script("template_audit.py", "check", "--template", title_work / "template.pptx", "--deck", title_work / "deck.pptx", "--plan", title_work / "plan.json", "--expected-slides", 3, "--out", title_work / "audit.json")
    title_audit = json.loads((title_work / "audit.json").read_text(encoding="utf-8"))
    by_code = {x["code"]: x for x in title_audit["warnings"] if x.get("layout_part")}
    assert [x["slide"] for x in by_code["title_reposition_explicitly_allowed"]["slides"]] == [2]
    assert [x["slide"] for x in by_code["same_layout_title_geometry_varies"]["slides"]] == [3]
    results.append({"test": "title_reposition_exception_is_per_slide", "ok": True})

    bad_job = {"base": str(output / "presentation.pptx"), "edits": []}
    dump(work / "bad-edit.json", bad_job)
    completed = run_script("deck_tool.py", "edit", "--job", work / "bad-edit.json", "--out", work / "bad-edit.pptx", "--inspection-out", work / "bad-inspection.json", "--changes-out", work / "bad-changes.json", expect=1)
    assert "base_sha256" in completed.stderr
    bad_job = {"base": str(output / "presentation.pptx"), "base_sha256": sha256(output / "presentation.pptx"), "edits": [{"display_index": 1, "shape_name": "Title 1", "replace": [{"old": "Synthetic", "new": "Changed"}]}]}
    dump(work / "bad-text-edit.json", bad_job)
    completed = run_script("deck_tool.py", "edit", "--job", work / "bad-text-edit.json", "--out", work / "bad-text-edit.pptx", "--inspection-out", work / "bad-text-inspection.json", "--changes-out", work / "bad-text-changes.json", expect=1)
    assert "expected_text_sha256" in completed.stderr
    results.append({"test": "stale_edit_guards_are_mandatory", "ok": True})
    run_script("finalize.py", *final_args(work, output, "contract_report.json"))
    return work, output, results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir")
    parser.add_argument("--report-out", required=True)
    args = parser.parse_args()
    temporary = None
    if args.work_dir:
        work = Path(args.work_dir)
        if work.exists() and any(work.iterdir()):
            raise ValueError("self-test work directory must be empty or nonexistent")
    else:
        temporary = tempfile.TemporaryDirectory(prefix="template-skill-self-test-")
        work = Path(temporary.name)
    results = []
    failed = None
    try:
        work, output, results = run_regressions(work)
    except Exception as exc:
        failed = {"type": type(exc).__name__, "message": str(exc), "traceback": traceback.format_exc()}
    report = {"schema_version": "template-skill-self-test/v1", "scope": "synthetic interface regressions only; no formal cases or benchmark scores", "ok": failed is None, "tests": results, "failure": failed}
    dump(args.report_out, report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if temporary is not None:
        temporary.cleanup()
    if failed is not None:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
