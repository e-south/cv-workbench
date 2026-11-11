"""
--------------------------------------------------------------------------------
cv-workbench
<repo-root>/tests/ops/test_document_relocation.py

Checks explicit library relocation while preserving immutable promotion evidence.

Module Author(s): Eric J. South
--------------------------------------------------------------------------------
"""

import json

import pytest

from cvworkbench.ops.documents.promotion import apply_promotion, plan_promotion
from cvworkbench.ops.documents.records import load_receipts
from cvworkbench.workspace.documents import inspect_documents
from tests.ops.test_document_promotion import manual_request


def library(tmp_path):
    root = tmp_path / "old-library"
    root.mkdir()
    request = manual_request(root)
    plan = plan_promotion(request_path=request, root=root)
    receipt = apply_promotion(plan, reviewed_sha256=plan.sha256)
    return root, receipt.relative_to(root), receipt.read_bytes()


def test_relocation_preserves_receipts_current_identity_and_source_location(tmp_path):
    from cvworkbench.ops.documents.location import resolve_recorded_path
    from cvworkbench.ops.documents.relocation import apply_relocation, plan_relocation

    old, receipt, original = library(tmp_path)
    target = tmp_path / "new-library"
    plan = plan_relocation(
        root=old, target=target, path_moves={"working/Unusual application name": "working/shared"}
    )
    assert not target.exists()
    old.rename(target)
    (target / "working/Unusual application name").rename(target / "working/shared")
    with pytest.raises(ValueError, match="receipt"):
        load_receipts(target)
    apply_relocation(plan, root=target, reviewed_sha256=plan.sha256)
    assert (target / receipt).read_bytes() == original
    tips, _ = load_receipts(target)
    assert tips["general-cv"]["root"] == str(old)
    assert (
        resolve_recorded_path(target, tips["general-cv"]["source"]["path"])
        == target / "working/shared/CV edited.docx"
    )
    current = next(
        item for item in inspect_documents(root=target)["items"] if item["location"] == "current"
    )
    assert current["state"] == "current"
    assert current["source_locations"]["path"] == str(target / "working/shared/CV edited.docx")
    assert current["source"]["path"].startswith(str(old))


def test_relocation_rejects_stale_artifacts_and_wrong_review_without_writing(tmp_path):
    from cvworkbench.ops.documents.relocation import apply_relocation, plan_relocation

    old, _, _ = library(tmp_path)
    target = tmp_path / "new-library"
    plan = plan_relocation(root=old, target=target)
    old.rename(target)
    with pytest.raises(ValueError, match="reviewed"):
        apply_relocation(plan, root=target, reviewed_sha256="0" * 64)
    current = target / "current/cv/application/cv.docx"
    current.write_bytes(b"later manual edit")
    with pytest.raises(ValueError, match="changed"):
        apply_relocation(plan, root=target, reviewed_sha256=plan.sha256)
    assert not (target / "records/library-location.json").exists()
    assert current.read_bytes() == b"later manual edit"


def test_location_cannot_authorize_an_unreviewed_foreign_receipt(tmp_path):
    from cvworkbench.ops.documents.relocation import apply_relocation, plan_relocation

    old, receipt, original = library(tmp_path)
    target = tmp_path / "new-library"
    plan = plan_relocation(root=old, target=target)
    old.rename(target)
    apply_relocation(plan, root=target, reviewed_sha256=plan.sha256)
    raw = json.loads(original)
    raw["plan"]["root"] = str(tmp_path / "foreign-library")
    (target / receipt).write_text(json.dumps(raw))
    with pytest.raises(ValueError):
        load_receipts(target)


def test_second_relocation_preserves_prior_path_projection(tmp_path):
    from cvworkbench.ops.documents.location import resolve_recorded_path
    from cvworkbench.ops.documents.relocation import apply_relocation, plan_relocation

    old, receipt, original = library(tmp_path)
    middle, target = tmp_path / "middle", tmp_path / "final"
    first = plan_relocation(root=old, target=middle)
    old.rename(middle)
    apply_relocation(first, root=middle, reviewed_sha256=first.sha256)
    second = plan_relocation(root=middle, target=target)
    middle.rename(target)
    apply_relocation(second, root=target, reviewed_sha256=second.sha256)
    assert (target / receipt).read_bytes() == original
    tips, _ = load_receipts(target)
    assert resolve_recorded_path(target, tips["general-cv"]["source"]["path"]).is_file()
    assert len(list((target / "records/relocations").glob("*.json"))) == 1


def test_inconsistent_receipt_root_is_rejected_before_location_write(tmp_path):
    from cvworkbench.ops.documents.location import LocationPlan
    from cvworkbench.ops.documents.relocation import apply_relocation, plan_relocation

    old, receipt, _ = library(tmp_path)
    target = tmp_path / "new-library"
    data = plan_relocation(root=old, target=target).model_dump()
    data["receipts"][str(receipt)]["root"] = str(tmp_path / "incorrect-root")
    altered = LocationPlan.model_validate(data)
    old.rename(target)
    with pytest.raises(ValueError):
        apply_relocation(altered, root=target, reviewed_sha256=altered.sha256)
    assert not (target / "records/library-location.json").exists()


def test_relocated_promoted_run_remains_protected_from_cleanup(tmp_path):
    from cvworkbench.config import read_config
    from cvworkbench.ops.documents.relocation import apply_relocation, plan_relocation
    from cvworkbench.ops.documents.retention import promotion_run_references
    from tests.ops.publication.test_native import native_workspace

    old, target = tmp_path / "old", tmp_path / "new"
    args = native_workspace(old)
    request = old / "promotion.json"
    request.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "document": {
                    "id": "native-cv",
                    "kind": "cv",
                    "edition": "shared",
                    "audience": "application",
                },
                "source": {
                    "kind": "native",
                    "config": str(args["config_path"]),
                    "path": str(args["sot_path"]),
                    "variant": "base",
                    "run": str(args["run_path"]),
                },
                "files": [
                    {"source": str(args["run_path"] / "cv.pdf"), "destination": "current/cv/cv.pdf"}
                ],
            }
        )
    )
    promotion = plan_promotion(request_path=request, root=old)
    apply_promotion(promotion, reviewed_sha256=promotion.sha256)
    args["config_path"].write_text(args["config_path"].read_text() + "\ndocuments:\n  root: ..\n")
    plan = plan_relocation(root=old, target=target)
    old.rename(target)
    apply_relocation(plan, root=target, reviewed_sha256=plan.sha256)
    moved_config = target / args["config_path"].relative_to(old)
    references = promotion_run_references(read_config(moved_config))
    assert target / args["run_path"].relative_to(old) in references


@pytest.mark.parametrize("relative", [".", "current", "records/promotions"])
def test_location_entries_must_name_files_before_any_write(tmp_path, relative):
    from cvworkbench.ops.documents.location import LocationPlan
    from cvworkbench.ops.documents.relocation import plan_relocation

    old, _, _ = library(tmp_path)
    value = plan_relocation(root=old, target=tmp_path / "new").model_dump()
    value["artifacts"] = {relative: "0" * 64}
    with pytest.raises(ValueError):
        LocationPlan.model_validate(value)
