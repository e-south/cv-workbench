"""
--------------------------------------------------------------------------------
cv-workbench
<repo-root>/src/cvworkbench/ops/documents/relocation.py

Plans and registers reviewed library relocation after a caller-controlled file move.

Module Author(s): Eric J. South
--------------------------------------------------------------------------------
"""

from datetime import datetime, timezone
from pathlib import Path

from cvworkbench.ops.documents.location import (
    LOCATION,
    LocationPlan,
    LocationRecord,
    ReceiptLocation,
    load_history,
)
from cvworkbench.ops.documents.locking import promotion_lock
from cvworkbench.ops.documents.records import (
    DocumentError,
    digest,
    encode,
    load_receipts,
    read_json,
    regular_path,
    validate_receipts,
)
from cvworkbench.storage import replace_files_atomically


def _inventory(
    tips: dict[str, dict], contents: dict[str, bytes]
) -> tuple[dict[str, ReceiptLocation], dict[str, str]]:
    """Derive the complete inventory from verified receipts, never the saved plan."""
    receipts = {}
    artifacts = {
        item["destination"]: item["sha256"] for tip in tips.values() for item in tip["files"]
    }
    for relative, content in contents.items():
        record = read_json(content)
        receipts[relative] = ReceiptLocation(sha256=digest(content), root=record["plan"]["root"])
        for item in record["previous_files"]:
            artifacts[item["archive"]] = item["sha256"]
    return receipts, artifacts


def plan_relocation(
    *, root: Path, target: Path, path_moves: dict[str, str] | None = None
) -> LocationPlan:
    root = root.resolve(strict=True)
    target = target.parent.resolve() / target.name
    if target.exists() or target.is_symlink():
        raise DocumentError("Relocation target must be absent")
    moves = {str(root): str(target)}
    for old, new in (path_moves or {}).items():
        for value in [old, new]:
            path = Path(value)
            if (
                path.is_absolute()
                or str(path) != value
                or ".." in path.parts
                or len(path.parts) < 2
                or path.parts[0] != "working"
            ):
                raise DocumentError(
                    "Internal relocation must name normalized paths beneath working"
                )
        moves[str(root / old)] = str(target / new)
    receipts, artifacts = _inventory(*load_receipts(root))
    for relative, expected in artifacts.items():
        if digest(regular_path(root / relative).read_bytes()) != expected:
            raise DocumentError("Current or archived artifact changed; reconcile before relocation")
    location_path = root / LOCATION
    return LocationPlan(
        schema_version=1,
        source_root=str(root),
        target_root=str(target),
        path_moves=moves,
        receipts=receipts,
        artifacts=artifacts,
        previous_location_sha256=digest(location_path.read_bytes())
        if location_path.exists()
        else None,
    )


def apply_relocation(plan: LocationPlan, *, root: Path, reviewed_sha256: str) -> Path:
    # Revalidate parsed payloads, including callers that constructed a model unsafely.
    plan = LocationPlan.model_validate(plan.model_dump())
    if reviewed_sha256 != plan.sha256:
        raise DocumentError("Relocation does not match the reviewed plan hash")
    root = root.resolve(strict=True)
    source = Path(plan.source_root)
    if str(root) != plan.target_root or source.exists() or source.is_symlink():
        raise DocumentError(
            "Move the source library to the exact planned target before registering relocation"
        )
    with promotion_lock(root):
        path = regular_path(root / LOCATION, missing=True)
        before = path.read_bytes() if path.exists() else None
        if before:
            existing = LocationRecord.model_validate(read_json(before))
            if existing.plan_sha256 == plan.sha256 and existing.plan == plan:
                load_receipts(root)
                return path
        if (digest(before) if before else None) != plan.previous_location_sha256:
            raise DocumentError("Previous location record changed after relocation planning")
        history = load_history(root, expected_root=source)
        previous = history[-1] if history else None
        receipts, artifacts = _inventory(*validate_receipts(root, previous, expected_root=source))
        if receipts != plan.receipts:
            raise DocumentError("Promotion receipts changed after relocation planning")
        if artifacts != plan.artifacts:
            raise DocumentError("Artifact inventory differs from the promotion receipts")
        for relative, expected in artifacts.items():
            if digest(regular_path(root / relative).read_bytes()) != expected:
                raise DocumentError(
                    "Promoted or archived artifacts changed after relocation planning"
                )
        for destination in plan.path_moves.values():
            if not Path(destination).is_dir():
                raise DocumentError("A planned relocated source directory is missing")
            regular_path(Path(destination) / ".relocation-probe", missing=True)
        record = LocationRecord(
            schema_version=1,
            plan=plan,
            plan_sha256=plan.sha256,
            applied_at=datetime.now(timezone.utc).isoformat(),
        )
        writes, expected_contents = [(path, encode(record.model_dump()))], {path: before}
        if before:
            archived = regular_path(
                root / f"records/relocations/{digest(before)}.json", missing=True
            )
            writes.append((archived, before))
            expected_contents[archived] = None
        replace_files_atomically(
            writes,
            expected_contents=expected_contents,
            file_modes={target: 0o600 for target, _ in writes},
        )
    load_receipts(root)
    return path
